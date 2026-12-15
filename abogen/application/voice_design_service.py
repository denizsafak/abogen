"""Voice design studio service: audition takes, anchors, and locking.

Takes are ephemeral by design: they live in a bounded in-memory cache and are
never written to disk. Only a locked voice and its optional anchor recording
are persisted, through the designed voice and cloned voice domain modules.
"""

from __future__ import annotations

import io
import random
import re
import threading
import time
import uuid
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import soundfile as sf

from abogen.application.engines.selection import resolve_variant_path
from abogen.domain.cloned_voices import analyze_audio_bytes
from abogen.domain.designed_voices import (
    ANCHOR_AUDIO_FILENAME,
    DesignedVoiceRecord,
    audit_designed_voice,
    get_designed_voice,
    save_designed_voice,
    save_designed_voice_anchor,
    serialize_designed_voice,
    validate_omnivoice_instruct,
)
from abogen.domain.engine_manifest import (
    CAPABILITY_VOICE_DESIGN,
    EngineManifest,
    get_engine,
    variant_supports,
)
from abogen.tts_plugin.seeding import SEED_MASK, normalize_seed
from abogen.tts_plugin.utils import accepts_keyword

#: Bounded, process-local audition cache. Nothing here is ever written to disk.
MAX_CACHED_TAKES = 24
TAKE_CACHE_TTL_SECONDS = 600.0

#: The shortest anchor clip that still carries a usable voice identity.
MIN_ANCHOR_SECONDS = 3.0

#: Reading passages used to generate anchor reference clips. Each is sized to
#: produce roughly 15 to 25 seconds of clean speech at a normal pace.
ANCHOR_PASSAGES: Dict[str, str] = {
    "en": (
        "The evening train moved slowly through the valley, and the last light "
        "rested on the quiet fields. A steady voice can carry a long story "
        "without hurry, letting each sentence settle before the next one "
        "begins. Read these lines at a natural pace, keep the tone even, and "
        "let the room stay silent around you."
    ),
    "zh": (
        "傍晚的列车缓缓穿过山谷，最后一缕光落在安静的田野上。"
        "平稳的声音可以讲完一个很长的故事，不必匆忙，让每一句话都自然落下，"
        "再开始下一句。请用平常的语速读这段文字，保持音量均匀，"
        "并让房间保持安静。"
    ),
    "es": (
        "El tren de la tarde avanzaba despacio por el valle, y la última luz "
        "descansaba sobre los campos tranquilos. Una voz serena puede contar "
        "una historia larga sin prisa, dejando que cada frase se asiente antes "
        "de la siguiente. Lee estas líneas con un ritmo natural, mantén un "
        "tono parejo y deja que la habitación permanezca en silencio."
    ),
    "fr": (
        "Le train du soir avançait lentement dans la vallée, et la dernière "
        "lumière reposait sur les champs tranquilles. Une voix posée peut "
        "raconter une longue histoire sans se presser, en laissant chaque "
        "phrase se déposer avant la suivante. Lisez ces lignes à un rythme "
        "naturel, gardez un ton régulier et laissez la pièce silencieuse."
    ),
    "de": (
        "Der Abendzug fuhr langsam durch das Tal, und das letzte Licht lag auf "
        "den stillen Feldern. Eine ruhige Stimme kann eine lange Geschichte "
        "ohne Eile erzählen und jeden Satz erst wirken lassen, bevor der "
        "nächste beginnt. Lies diese Zeilen in natürlichem Tempo, halte die "
        "Lautstärke gleichmäßig und lass den Raum still bleiben."
    ),
    "ja": (
        "夕方の列車は谷をゆっくりと進み、最後の光が静かな畑に残っていました。"
        "落ち着いた声なら、長い物語を急がずに語り、一つの文が自然に落ち着いてから"
        "次の文へ進むことができます。この文章を普段の速さで読み、"
        "声の大きさを一定に保ち、部屋を静かにしておいてください。"
    ),
    "ko": (
        "저녁 기차는 계곡을 천천히 지나갔고, 마지막 빛이 조용한 들판 위에 "
        "머물렀습니다. 차분한 목소리는 긴 이야기를 서두르지 않고 전할 수 있으며, "
        "한 문장이 자연스럽게 가라앉은 뒤 다음 문장으로 이어집니다. "
        "이 글을 평소의 속도로 읽고, 목소리의 크기를 일정하게 유지하며, "
        "방 안을 조용하게 해 주세요."
    ),
    "ru": (
        "Вечерний поезд медленно шёл через долину, и последний свет лежал на "
        "тихих полях. Спокойный голос может рассказать долгую историю без "
        "спешки, позволяя каждой фразе осесть, прежде чем начнётся следующая. "
        "Прочитайте эти строки в обычном темпе, держите ровную громкость и "
        "оставьте комнату тихой."
    ),
    "pt": (
        "O trem da tarde seguia devagar pelo vale, e a última luz repousava "
        "sobre os campos tranquilos. Uma voz serena pode contar uma história "
        "longa sem pressa, deixando cada frase assentar antes da seguinte. Leia "
        "estas linhas num ritmo natural, mantenha o tom constante e deixe a "
        "sala em silêncio."
    ),
    "it": (
        "Il treno della sera avanzava lentamente nella valle, e l'ultima luce "
        "posava sui campi tranquilli. Una voce calma può raccontare una storia "
        "lunga senza fretta, lasciando che ogni frase si posi prima della "
        "successiva. Leggi queste righe con un ritmo naturale, mantieni un tono "
        "uniforme e lascia la stanza in silenzio."
    ),
}

_takes: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
_takes_lock = threading.Lock()

#: Cancel flags of take batches that are generating right now, keyed by engine
#: id. Closing the studio modal or pressing Cancel must stop the active batch
#: instead of letting a wedged worker drive the GPU until it times out.
_active_takes: Dict[str, List[threading.Event]] = {}
_active_takes_lock = threading.Lock()


def _register_take_cancel(engine_id: str) -> threading.Event:
    """Track one running take batch so it can be cancelled by engine id."""
    event = threading.Event()
    key = (engine_id or "").strip().lower()
    with _active_takes_lock:
        _active_takes.setdefault(key, []).append(event)
    return event


def _unregister_take_cancel(engine_id: str, event: threading.Event) -> None:
    key = (engine_id or "").strip().lower()
    with _active_takes_lock:
        events = _active_takes.get(key)
        if not events:
            return
        try:
            events.remove(event)
        except ValueError:
            return
        if not events:
            _active_takes.pop(key, None)


def cancel_designed_takes(engine_id: str = "") -> bool:
    """Cancel running take generations and release their GPU worker.

    Every matching cancel flag is set, and the residency manager force-unloads
    the affected engine so a worker stuck inside a long generation is stopped
    and its VRAM is freed immediately. Returns True when something was
    cancelled.
    """
    target = (engine_id or "").strip().lower()
    with _active_takes_lock:
        keys = [
            key
            for key, events in _active_takes.items()
            if events and (not target or key == target)
        ]
        events = [
            event for key in keys for event in _active_takes.get(key, [])
        ]
    for event in events:
        event.set()
    cancelled = bool(events)
    try:
        from abogen.application.engines.residency import get_residency_manager

        manager = get_residency_manager()
        # Only the engines this cancel really concerns are force-unloaded: an
        # unfiltered request must never stop an unrelated running conversion.
        for key in keys or ([target] if target else []):
            if manager.unload(engine_id=key, force=True):
                cancelled = True
    except Exception:
        # Cancellation is best effort: a missing or closing manager must never
        # turn a cancel request into an error.
        pass
    return cancelled


def clear_take_cache() -> None:
    """Drop every cached audition take (used on shutdown and in tests)."""
    with _takes_lock:
        _takes.clear()


def _prune_takes_locked(now: Optional[float] = None) -> None:
    if not _takes:
        return
    current = time.time() if now is None else float(now)
    ttl = float(TAKE_CACHE_TTL_SECONDS)
    expired = [
        key
        for key, entry in _takes.items()
        if ttl >= 0 and current - float(entry.get("_cached_at") or 0.0) >= ttl
    ]
    for key in expired:
        _takes.pop(key, None)


def cleanup_take_cache(now: Optional[float] = None) -> int:
    """Drop expired audition takes and return how many were removed."""
    with _takes_lock:
        before = len(_takes)
        _prune_takes_locked(now)
        return before - len(_takes)


def _store_take(entry: Dict[str, Any]) -> None:
    take_id = str(entry.get("take_id") or "")
    if not take_id:
        return
    stored = dict(entry)
    stored["_cached_at"] = time.time()
    with _takes_lock:
        _prune_takes_locked(stored["_cached_at"])
        _takes[take_id] = stored
        _takes.move_to_end(take_id)
        while len(_takes) > MAX_CACHED_TAKES:
            _takes.popitem(last=False)


def get_take_audio(take_id: str) -> Optional[bytes]:
    """Return the WAV bytes of a cached take, or None when it has expired."""
    key = (take_id or "").strip()
    if not key:
        return None
    with _takes_lock:
        _prune_takes_locked()
        entry = _takes.get(key)
        if entry is None:
            return None
        _takes.move_to_end(key)
        data = entry.get("wav_bytes")
    return bytes(data) if data else None


def _language_key(*candidates: Any) -> str:
    for raw in candidates:
        code = str(raw or "").strip().lower()
        if not code:
            continue
        base = re.split(r"[-_]", code)[0]
        if base in ANCHOR_PASSAGES:
            return base
    return "en"


def _resolve_language(raw: Any) -> Any:
    from abogen.domain.enums import Language

    if isinstance(raw, Language):
        return raw
    try:
        return Language.from_str(str(raw or "en-US"))
    except ValueError:
        return Language.EN_US


def _random_seed() -> int:
    return random.SystemRandom().randint(0, SEED_MASK)


def _wav_duration(wav_bytes: bytes) -> float:
    if not wav_bytes:
        return 0.0
    try:
        info = sf.info(io.BytesIO(wav_bytes))
        if info.samplerate:
            return round(float(info.frames) / float(info.samplerate), 2)
    except Exception:
        return 0.0
    return 0.0


def _design_variant(
    engine: EngineManifest,
    variant_id: str = "",
) -> Optional[Any]:
    """Return the requested variant, else the engine's preferred design one."""
    target = (variant_id or "").strip()
    if target:
        variant = engine.variant(target)
        if variant is not None:
            return variant
    for variant in engine.variants:
        if variant.is_default and variant_supports(variant, CAPABILITY_VOICE_DESIGN):
            return variant
    for variant in engine.variants:
        if variant_supports(variant, CAPABILITY_VOICE_DESIGN):
            return variant
    return engine.variants[0] if engine.variants else None


def _model_path(engine_id: str, variant_id: str) -> str:
    if not variant_id:
        return ""
    try:
        path = resolve_variant_path(engine_id, variant_id)
    except Exception:
        return ""
    return str(path) if path is not None else ""


def _generate_wav(
    *,
    engine_id: str,
    instruct: str,
    text: str,
    language: Any,
    speed: float,
    use_gpu: bool,
    seed: Optional[int],
    variant_id: str,
    activity_registry: Any = None,
    allow_cpu_fallback: bool = False,
    max_seconds: float = 30.0,
    cancel_event: Optional[threading.Event] = None,
) -> bytes:
    """Generate one take through the shared preview path.

    Going through ``generate_preview_wav`` keeps residency, device fallback and
    the selected variant in one place instead of speaking to a pipeline here.
    """
    from abogen.application.voice_preview import generate_preview_wav

    provider_params = (
        {"instruct": instruct, "design": instruct}
        if instruct
        else {"design": "1"}
    )
    kwargs: Dict[str, Any] = {}
    if cancel_event is not None and accepts_keyword(generate_preview_wav, "cancel_event"):
        # Forward the studio cancel flag when the preview path supports one, so
        # an abandoned batch stops at the next engine checkpoint.
        kwargs["cancel_event"] = cancel_event
    return generate_preview_wav(
        text=text,
        voice_spec="design:__draft__",
        language=_resolve_language(language),
        speed=float(speed or 1.0),
        use_gpu=bool(use_gpu),
        tts_provider=engine_id,
        tts_model=variant_id or _model_path(engine_id, variant_id),
        max_seconds=max_seconds,
        provider_params=provider_params,
        seed=seed,
        allow_cpu_fallback=allow_cpu_fallback,
        # The studio owns the single activity for the whole take batch; the
        # preview path must not open a second nested one.
        activity_registry=None,
        **kwargs,
    )


def _activity_start(registry: Any, title: str, metadata: Optional[Dict[str, Any]] = None) -> Optional[str]:
    if registry is None:
        return None
    try:
        try:
            record = registry.start(
                kind="voice_design",
                title=title,
                metadata=metadata or {},
                ephemeral=True,
            )
        except TypeError:
            record = registry.start(kind="voice_design", title=title, metadata=metadata or {})
        return str(getattr(record, "id", "") or "")
    except Exception:
        return None


def _activity_finish(
    registry: Any,
    activity_id: Optional[str],
    *,
    error: str = "",
    cancelled: bool = False,
) -> None:
    if registry is None or not activity_id:
        return
    try:
        if cancelled:
            if hasattr(registry, "cancel"):
                registry.cancel(activity_id)
            else:
                registry.complete(activity_id, message="Cancelled")
        elif error:
            registry.fail(activity_id, message=error)
        else:
            registry.complete(activity_id, message="Preview ready")
    except Exception:
        pass


def generate_takes(
    engine_id: str,
    instruct: str,
    text: str,
    *,
    language: str = "en-US",
    speed: float = 1.0,
    count: int = 3,
    seeds: Optional[List[int]] = None,
    variant_id: str = "",
    use_gpu: bool = True,
    allow_cpu_fallback: bool = False,
    activity_registry: Any = None,
) -> List[Dict[str, Any]]:
    """Generate several candidate takes with distinct seeds.

    The WAV bytes stay in the in-memory cache; the returned metadata is what
    the studio needs to preview a take and carry its seed into locking.
    """
    engine = get_engine(engine_id)
    if engine is None:
        raise ValueError(f"Unknown TTS engine: {engine_id}")
    clean_text = (text or "").strip()
    if not clean_text:
        raise ValueError("Preview text is required.")

    clean_instruct = (instruct or "").strip()
    if engine.id == "omnivoice":
        clean_instruct = validate_omnivoice_instruct(clean_instruct)

    try:
        take_count = int(count)
    except (TypeError, ValueError):
        take_count = 3
    take_count = max(1, min(take_count, 8))

    seed_list: List[int] = []
    for raw in seeds or []:
        value = normalize_seed(raw)
        if value is not None and value not in seed_list:
            seed_list.append(value)
    while len(seed_list) < take_count:
        candidate = _random_seed()
        if candidate not in seed_list:
            seed_list.append(candidate)
    seed_list = seed_list[:take_count]

    variant = _design_variant(engine, variant_id)
    use_variant_id = variant.id if variant is not None else (variant_id or "").strip()
    activity_id = _activity_start(
        activity_registry,
        "Designing voice takes",
        {"engine_id": engine.id, "variant_id": use_variant_id},
    )

    takes: List[Dict[str, Any]] = []
    cancel_event = _register_take_cancel(engine.id)
    cancelled = False
    try:
        for seed in seed_list:
            if cancel_event.is_set():
                cancelled = True
                break
            try:
                wav_bytes = _generate_wav(
                    engine_id=engine.id,
                    instruct=clean_instruct,
                    text=clean_text,
                    language=language,
                    speed=speed,
                    use_gpu=use_gpu,
                    seed=seed,
                    variant_id=use_variant_id,
                    activity_registry=activity_registry,
                    allow_cpu_fallback=allow_cpu_fallback,
                    cancel_event=cancel_event,
                )
            except Exception:
                # A cancelled batch stops quietly: the worker was stopped on
                # purpose, so its error is not a user-visible failure.
                if cancel_event.is_set():
                    cancelled = True
                    break
                raise
            if cancel_event.is_set():
                cancelled = True
                break
            take_id = uuid.uuid4().hex
            duration = _wav_duration(wav_bytes)
            _store_take(
                {
                    "take_id": take_id,
                    "engine_id": engine.id,
                    "variant_id": use_variant_id,
                    "instruct": clean_instruct,
                    "seed": seed,
                    "language": str(language or "en-US"),
                    "speed": float(speed or 1.0),
                    "wav_bytes": wav_bytes,
                    "duration_seconds": duration,
                    "created_at": datetime.now(timezone.utc).isoformat(),
                }
            )
            takes.append(
                {
                    "take_id": take_id,
                    "seed": seed,
                    "duration_seconds": duration,
                    "variant_id": use_variant_id,
                }
            )
    except Exception as exc:
        if cancel_event.is_set():
            cancelled = True
        else:
            from abogen.tts_plugin.errors import GpuFallbackRequiredError

            if isinstance(exc, GpuFallbackRequiredError):
                # The UI will ask whether to retry on the CPU; this is not a
                # hard failure, so cancel the activity instead of showing red.
                _activity_finish(activity_registry, activity_id, cancelled=True)
            else:
                _activity_finish(activity_registry, activity_id, error=str(exc)[:300])
            raise
    finally:
        _unregister_take_cancel(engine.id, cancel_event)
    if cancelled:
        _activity_finish(activity_registry, activity_id, cancelled=True)
        return takes
    _activity_finish(activity_registry, activity_id)
    return takes


def check_anchor_quality(wav_bytes: bytes) -> Tuple[bool, float, str]:
    """Return ``(ok, rms_db, message)`` for a generated anchor clip."""
    try:
        metrics = analyze_audio_bytes(wav_bytes)
    except Exception:
        return False, -96.0, "The generated anchor audio could not be read."

    duration = float(metrics.get("duration_seconds") or 0.0)
    rms_db = float(metrics.get("rms_db") or -96.0)
    peak_db = float(metrics.get("peak_db") or -96.0)
    peak_linear = 10.0 ** (peak_db / 20.0)
    noise_warning = str(metrics.get("noise_warning") or "").strip()

    problems: List[str] = []
    if duration < MIN_ANCHOR_SECONDS:
        problems.append(
            f"The generated anchor is too short ({duration:.1f}s); "
            f"at least {MIN_ANCHOR_SECONDS:.0f}s is needed."
        )
    if rms_db <= -45.0:
        problems.append("The generated anchor is silent or too quiet.")
    if peak_linear >= 0.995:
        problems.append("The generated anchor clips at full volume.")
    if problems:
        if noise_warning:
            problems.append(noise_warning)
        return False, rms_db, " ".join(problems)
    return True, rms_db, noise_warning


def _anchor_clip(
    *,
    engine_id: str,
    instruct: str,
    passage: str,
    language: Any,
    speed: float,
    use_gpu: bool,
    seed: int,
    anchor_variant_id: str,
    activity_registry: Any = None,
) -> Tuple[bytes, int, str]:
    """Generate an anchor clip, retrying once with ``seed + 1`` if needed."""
    wav_bytes = _generate_wav(
        engine_id=engine_id,
        instruct=instruct,
        text=passage,
        language=language,
        speed=speed,
        use_gpu=use_gpu,
        seed=seed,
        variant_id=anchor_variant_id,
        activity_registry=activity_registry,
    )
    ok, _rms, message = check_anchor_quality(wav_bytes)
    if ok:
        return wav_bytes, seed, ""

    retry_seed = (seed + 1) & SEED_MASK
    try:
        retry = _generate_wav(
            engine_id=engine_id,
            instruct=instruct,
            text=passage,
            language=language,
            speed=speed,
            use_gpu=use_gpu,
            seed=retry_seed,
            variant_id=anchor_variant_id,
            activity_registry=activity_registry,
        )
    except Exception:
        return wav_bytes, seed, message
    ok_retry, _rms_retry, retry_message = check_anchor_quality(retry)
    if ok_retry:
        return retry, retry_seed, ""
    return retry, retry_seed, retry_message or message


def _upgrade_available(
    engine: EngineManifest,
    anchor_variant_id: str,
) -> Optional[Dict[str, Any]]:
    if not anchor_variant_id:
        return None
    variant = engine.variant(anchor_variant_id)
    return {
        "engine_id": engine.id,
        "variant_id": anchor_variant_id,
        "variant_name": variant.name if variant is not None else anchor_variant_id,
    }


def _derive_attributes(provider_id: str, instruct: str, attributes: Optional[Dict[str, str]]) -> Dict[str, str]:
    if attributes:
        return dict(attributes)
    audit = audit_designed_voice(
        DesignedVoiceRecord(
            id="design_preview",
            provider_id=provider_id,
            name="preview",
            instruct=instruct,
        )
    )
    return dict(audit.get("repaired_attributes") or {})


def lock_and_save_designed_voice(
    *,
    engine_id: str,
    name: str,
    instruct: str,
    seed: Optional[int] = None,
    language_mode: str = "en",
    attributes: Optional[Dict[str, str]] = None,
    voice_id: Optional[str] = None,
    variant_id: str = "",
    language: str = "en-US",
    speed: float = 1.0,
    use_gpu: bool = True,
    takes_history: Optional[List[Dict[str, Any]]] = None,
    generate_anchor: bool = True,
    activity_registry: Any = None,
) -> Dict[str, Any]:
    """Lock a designed voice, saving its seed and, when possible, an anchor."""
    engine = get_engine(engine_id)
    if engine is None:
        raise ValueError(f"Unknown TTS engine: {engine_id}")

    clean_instruct = (instruct or "").strip()
    if engine.id == "omnivoice":
        clean_instruct = validate_omnivoice_instruct(clean_instruct)
    if not clean_instruct:
        raise ValueError("Design prompt or attributes must not be empty.")

    final_seed = normalize_seed(seed)
    if final_seed is None:
        final_seed = _random_seed()
    clean_attributes = _derive_attributes(engine.id, clean_instruct, attributes)

    variant = _design_variant(engine, variant_id)
    record_variant_id = variant.id if variant is not None else (variant_id or "").strip()

    record = save_designed_voice(
        provider_id=engine.id,
        name=name,
        instruct=clean_instruct,
        language_mode=language_mode,
        attributes=clean_attributes,
        voice_id=voice_id,
        variant_id=record_variant_id,
        seed=final_seed,
        locked=True,
        consistency_method="seed",
        takes_history=takes_history,
    )

    anchor_variant_id = variant.anchor_variant_id if variant is not None else ""
    if (
        not generate_anchor
        or variant is None
        or not variant.supports_reference_anchor
        or not anchor_variant_id
    ):
        return {
            "voice": serialize_designed_voice(record),
            "anchor_upgrade_available": None,
        }

    if _model_path(engine.id, anchor_variant_id) == "":
        return {
            "voice": serialize_designed_voice(record),
            "anchor_upgrade_available": _upgrade_available(engine, anchor_variant_id),
        }

    passage_key = _language_key(language_mode, language)
    passage = ANCHOR_PASSAGES[passage_key]
    try:
        wav_bytes, used_seed, warning = _anchor_clip(
            engine_id=engine.id,
            instruct=clean_instruct,
            passage=passage,
            language=_resolve_language(language),
            speed=speed,
            use_gpu=use_gpu,
            seed=final_seed,
            anchor_variant_id=anchor_variant_id,
            activity_registry=activity_registry,
        )
    except Exception as exc:
        return {
            "voice": serialize_designed_voice(record),
            "anchor_upgrade_available": None,
            "anchor_error": str(exc),
        }

    duration = _wav_duration(wav_bytes)
    save_designed_voice_anchor(
        record.id,
        wav_bytes,
        passage,
        anchor_variant_id,
        duration,
        quality_warning=warning,
    )
    record = save_designed_voice(
        provider_id=engine.id,
        name=record.name,
        instruct=record.instruct,
        language_mode=record.language_mode,
        attributes=record.attributes,
        voice_id=record.id,
        variant_id=record.variant_id,
        seed=used_seed,
        locked=True,
        consistency_method="anchor",
        anchor_audio_filename=ANCHOR_AUDIO_FILENAME,
        anchor_transcript=passage,
        anchor_variant_id=anchor_variant_id,
        anchor_duration_seconds=duration,
        anchor_quality_warning=warning,
        takes_history=record.takes_history,
    )
    return {
        "voice": serialize_designed_voice(record),
        "anchor_upgrade_available": None,
    }


def upgrade_designed_voice_anchor(
    voice_id: str,
    *,
    seed: Optional[int] = None,
    language_mode: str = "",
    language: str = "",
    speed: float = 1.0,
    use_gpu: bool = True,
    activity_registry: Any = None,
) -> Dict[str, Any]:
    """Generate and attach an anchor recording to an existing designed voice."""
    record = get_designed_voice(voice_id)
    if record is None:
        raise ValueError(f"Designed voice '{voice_id}' not found.")
    engine = get_engine(record.provider_id)
    if engine is None:
        raise ValueError(f"Unknown TTS engine: {record.provider_id}")

    variant = _design_variant(engine, record.variant_id)
    anchor_variant_id = record.anchor_variant_id or (
        variant.anchor_variant_id if variant is not None else ""
    )
    anchor_variant = variant
    if not anchor_variant_id:
        for candidate in engine.variants:
            if (
                variant_supports(candidate, CAPABILITY_VOICE_DESIGN)
                and candidate.supports_reference_anchor
                and candidate.anchor_variant_id
            ):
                anchor_variant = candidate
                anchor_variant_id = candidate.anchor_variant_id
                break
    if (
        not anchor_variant_id
        or anchor_variant is None
        or not anchor_variant.supports_reference_anchor
        or _model_path(engine.id, anchor_variant_id) == ""
    ):
        return {
            "voice": serialize_designed_voice(record),
            "anchor_upgrade_available": _upgrade_available(engine, anchor_variant_id),
        }

    used_seed = normalize_seed(seed)
    if used_seed is None:
        used_seed = normalize_seed(record.seed)
    if used_seed is None:
        used_seed = _random_seed()

    passage_key = _language_key(
        language_mode or record.language_mode,
        language,
    )
    passage = ANCHOR_PASSAGES[passage_key]
    wav_bytes, used_seed, warning = _anchor_clip(
        engine_id=engine.id,
        instruct=record.instruct,
        passage=passage,
        language=_resolve_language(language or record.language_mode),
        speed=speed,
        use_gpu=use_gpu,
        seed=used_seed,
        anchor_variant_id=anchor_variant_id,
        activity_registry=activity_registry,
    )
    duration = _wav_duration(wav_bytes)
    save_designed_voice_anchor(
        record.id,
        wav_bytes,
        passage,
        anchor_variant_id,
        duration,
        quality_warning=warning,
    )
    updated = save_designed_voice(
        provider_id=engine.id,
        name=record.name,
        instruct=record.instruct,
        language_mode=record.language_mode,
        attributes=record.attributes,
        voice_id=record.id,
        variant_id=record.variant_id,
        seed=used_seed,
        locked=record.locked,
        consistency_method="anchor",
        anchor_audio_filename=ANCHOR_AUDIO_FILENAME,
        anchor_transcript=passage,
        anchor_variant_id=anchor_variant_id,
        anchor_duration_seconds=duration,
        anchor_quality_warning=warning,
        takes_history=record.takes_history,
    )
    return {
        "voice": serialize_designed_voice(updated),
        "anchor_upgrade_available": None,
    }


__all__ = [
    "ANCHOR_PASSAGES",
    "MAX_CACHED_TAKES",
    "TAKE_CACHE_TTL_SECONDS",
    "cleanup_take_cache",
    "cancel_designed_takes",
    "check_anchor_quality",
    "clear_take_cache",
    "generate_takes",
    "get_take_audio",
    "lock_and_save_designed_voice",
    "upgrade_designed_voice_anchor",
]
