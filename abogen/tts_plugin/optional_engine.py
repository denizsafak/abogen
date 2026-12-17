"""Shared base classes for optional local TTS engine plugins.

Handles lazy optional-dependency loading, Strict Offline Mode guards,
thread-safe session/engine disposal, global speed mapping (``split_speed``
+ ``apply_tempo``), and local cloned voice resolution without pulling any
heavy ML wheels into Abogen's default installation.
"""

from __future__ import annotations

import gc
import importlib.util
import io
import os
import sys
import threading
import wave
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

import numpy as np

from abogen.domain.audio_helpers import to_float32
from abogen.domain.voice_direction import (
    filter_provider_direction_params,
    normalize_voice_directions,
)
from abogen.tts_plugin.capabilities import VoiceLister
from abogen.tts_plugin.engine import Engine, EngineSession
from abogen.tts_plugin.errors import EngineError, ModelNotFoundError
from abogen.tts_plugin.manifest import VoiceManifest
from abogen.tts_plugin.offload import empty_torch_cuda_cache
from abogen.tts_plugin.speed import SpeedRange, apply_tempo, split_speed
from abogen.tts_plugin.types import (
    AudioFormat,
    AudioSegment,
    Duration,
    SynthesisRequest,
    SynthesizedAudio,
)


def is_package_installed(module_name: str) -> bool:
    """Return True when ``module_name`` is importable without importing it."""
    try:
        return importlib.util.find_spec(module_name) is not None
    except Exception:
        return False


def _voice_kind(voice_key: str) -> str:
    """Weight family a voice key needs (preset, clone, design or blend)."""
    raw = str(voice_key or "").strip().lower()
    if raw.startswith("clone:"):
        return "clone"
    if raw.startswith("design:"):
        return "design"
    if "*" in raw or "+" in raw:
        return "blend"
    return "preset"


#: Keys in stored provider_params that point at host paths or can override
#: reference inputs. Saved settings must never smuggle those into an engine.
_UNTRUSTED_PROVIDER_PARAM_KEYS = frozenset(
    {
        "clone_audio_path",
        "clone_transcript",
        "model_path",
        "model_dir",
        "weights_path",
        "reference_audio_path",
        "ref_audio",
        "audio_path",
        "anchor_audio_path",
        "voice_path",
        "design_path",
        "config_path",
    }
)


def _is_unsafe_saved_param_key(key: Any) -> bool:
    lowered = str(key or "").strip().lower()
    if not lowered:
        return True
    if lowered in _UNTRUSTED_PROVIDER_PARAM_KEYS:
        return True
    if lowered in {"path", "file", "dir", "directory", "reference_audio", "clone_audio"}:
        return True
    return lowered.endswith(("_path", "_dir", "_file", "_directory"))


def _sanitize_saved_provider_params(params: Any) -> Dict[str, Any]:
    if not isinstance(params, dict):
        return {}
    return {
        str(key): value
        for key, value in params.items()
        if not _is_unsafe_saved_param_key(key)
    }


def _detect_clone_transcript(
    plugin_id: str, clone_wav: Path, clone_id: str
) -> str:
    """Best-effort local transcript for a saved clone that has none.

    Engines such as Breeze-TTS-2 and Qwen3-TTS base need the reference text.
    Detecting it once and storing it on the saved voice keeps later previews
    and syntheses instant. Any failure is ignored: the engine still receives
    the empty transcript exactly as before.
    """
    try:
        from abogen.application.whisper_transcribe import (
            engine_requires_clone_transcript,
            transcribe_audio_file,
        )
    except Exception:
        return ""
    try:
        if not engine_requires_clone_transcript(plugin_id):
            return ""
        detected = transcribe_audio_file(clone_wav)
        text = str((detected or {}).get("text") or "").strip()
    except Exception:
        return ""
    if not text:
        return ""
    try:
        from abogen.domain.cloned_voices import update_cloned_voice

        update_cloned_voice(clone_id, transcript=text)
    except Exception:
        pass
    return text


def encode_wav_and_segment(
    samples: np.ndarray,
    sample_rate: int,
    text: str,
) -> Tuple[bytes, AudioSegment, float]:
    """Package mono float32 ``samples`` into WAV bytes + AudioSegment + duration."""
    pcm = to_float32(samples).reshape(-1)
    if pcm.size == 0:
        raise EngineError("Engine produced empty audio")
    buf = io.BytesIO()
    try:
        import soundfile as sf

        sf.write(buf, pcm, int(sample_rate), format="WAV", subtype="PCM_16")
    except ImportError:
        pcm_i16 = np.clip(np.round(pcm * 32767.0), -32768, 32767).astype("<i2")
        with wave.open(buf, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(int(sample_rate))
            wav.writeframes(pcm_i16.tobytes())
    wav_bytes = buf.getvalue()
    duration = float(pcm.shape[0]) / float(sample_rate)
    segment = AudioSegment(
        graphemes=text,
        audio=pcm.tobytes(),
        sample_rate=int(sample_rate),
        tokens=(),
    )
    return wav_bytes, segment, duration


class OptionalLocalSession(EngineSession):
    """Session wrapper delegating synthesis to a lazily loaded local runtime."""

    def __init__(self, engine: "OptionalLocalEngine") -> None:
        self._engine = engine
        self._disposed = False

    def synthesize(self, request: SynthesisRequest) -> SynthesizedAudio:
        if self._disposed or self._engine._disposed:
            raise EngineError("Session or engine has been disposed")

        text = str(request.text or "").strip()
        if not text:
            raise EngineError("Synthesis text must not be empty")

        raw_voice = str(request.voice.key or self._engine.default_voice)
        req_params_early = (
            request.parameters.values
            if hasattr(request.parameters, "values")
            else (request.parameters or {})
        )
        explicit_clone = str(req_params_early.get("clone_audio_path") or "").strip()
        explicit_design = str(req_params_early.get("design") or "").strip()
        clone_wav: Optional[Path] = None
        clone_transcript: str = ""
        clone_instruct: str = ""
        design_instruct: str = ""
        design_seed: Optional[int] = None
        if explicit_clone:
            candidate = Path(explicit_clone).expanduser()
            if not candidate.is_file():
                raise ModelNotFoundError(f"Reference audio was not found: {candidate.name}")
            clone_wav = candidate
            clone_transcript = str(req_params_early.get("clone_transcript") or "")
        elif raw_voice.lower().startswith("clone:"):
            from abogen.domain.cloned_voices import get_cloned_voice

            resolved = get_cloned_voice(raw_voice)
            if resolved is None:
                raise ModelNotFoundError(f"Cloned reference voice not found: {raw_voice}")
            record, clone_wav = resolved
            clone_transcript = record.transcript
            clone_instruct = str(record.instruct or "").strip()
            if not str(clone_transcript or "").strip():
                clone_transcript = _detect_clone_transcript(
                    self._engine.plugin_id, clone_wav, record.id
                )
        elif raw_voice.lower() in {"design:__draft__", "design:__preload__"}:
            design_instruct = (
                str(req_params_early.get("instruct") or "").strip()
                or (explicit_design if explicit_design != "1" else "")
            )
        elif raw_voice.lower().startswith("design:"):
            from abogen.domain.designed_voices import (
                resolve_designed_voice_generation,
            )

            generation = resolve_designed_voice_generation(raw_voice)
            if generation is None:
                raise ModelNotFoundError(f"Designed voice not found: {raw_voice}")
            design_seed = generation.get("seed")
            anchor_path = str(generation.get("anchor_audio_path") or "").strip()
            if anchor_path:
                candidate = Path(anchor_path).expanduser()
                if candidate.is_file():
                    # A locked design voice is reproduced by cloning its saved
                    # anchor clip, so long books keep the exact same voice.
                    clone_wav = candidate
                    clone_transcript = str(
                        generation.get("anchor_transcript") or ""
                    )
            if clone_wav is None:
                design_instruct = str(generation.get("instruct") or "").strip()

        # An explicit reference clip or draft design prompt selects the right
        # capability weights even when the voice key itself is neutral.
        selection_key = raw_voice
        if clone_wav is not None and not raw_voice.lower().startswith("clone:"):
            selection_key = "clone:__explicit__"
        elif explicit_design and not raw_voice.lower().startswith("design:"):
            selection_key = "design:__draft__"
            if not design_instruct:
                design_instruct = (
                    str(req_params_early.get("instruct") or "").strip()
                    or (explicit_design if explicit_design != "1" else "")
                )
        runtime = self._engine.ensure_runtime_for_voice(selection_key)

        merged_params: dict[str, Any] = {}
        saved_directions: Dict[str, Dict[str, str]] = {}
        try:
            from abogen.utils import load_config

            saved_cfg = load_config() or {}
            saved_all = saved_cfg.get("provider_params")
            if isinstance(saved_all, dict):
                saved_engine = saved_all.get(self._engine.plugin_id)
                if isinstance(saved_engine, dict):
                    # Engines with per-voice directions ignore a legacy
                    # model-wide direction so it cannot override every voice.
                    merged_params.update(
                        filter_provider_direction_params(
                            self._engine.plugin_id,
                            _sanitize_saved_provider_params(saved_engine),
                        )
                    )
            saved_directions = normalize_voice_directions(
                saved_cfg.get("voice_directions")
            )
        except Exception:
            pass

        req_params = (
            request.parameters.values
            if hasattr(request.parameters, "values")
            else (request.parameters or {})
        )
        merged_params.update(dict(req_params))
        # Reference audio/transcript are passed through the dedicated
        # clone_wav/clone_transcript arguments, not as arbitrary parameters.
        for unsafe_key in ("clone_audio_path", "clone_transcript"):
            merged_params.pop(unsafe_key, None)
        explicit_instruct = str(req_params.get("instruct") or "").strip()
        if (
            not clone_wav
            and not design_instruct
            and not raw_voice.lower().startswith(("clone:", "design:"))
            and not explicit_instruct
        ):
            preset_direction = saved_directions.get(
                self._engine.plugin_id, {}
            ).get(raw_voice.strip(), "")
            if preset_direction:
                merged_params["instruct"] = preset_direction
        if clone_instruct and not explicit_instruct:
            # The saved voice carries its own direction; an explicit request
            # value still wins so a one-off preview can override it.
            merged_params["instruct"] = clone_instruct
        if (
            self._engine.plugin_id == "index_tts"
            and not str(merged_params.get("emo_text") or "").strip()
            and str(merged_params.get("instruct") or "").strip()
        ):
            # IndexTTS reads its direction from emo_text, so a clone
            # direction forwarded as instruct must also reach emo_text.
            merged_params["emo_text"] = str(merged_params["instruct"]).strip()
        if design_instruct and not merged_params.get("instruct"):
            merged_params["instruct"] = design_instruct
        # A designed voice's saved seed is its identity. An explicit request
        # seed (for example a one-off designer take) still wins; otherwise
        # every preview, chapter and replay uses the saved seed.
        if design_seed is not None and req_params.get("seed") is None:
            merged_params["seed"] = design_seed

        requested_speed = float(merged_params.get("speed", 1.0) or 1.0)
        native_speed, residual_tempo = split_speed(requested_speed, self._engine.speed_range)
        language = str(merged_params.get("language") or self._engine.default_language)

        audio, sr = self._engine.synthesize_with_runtime(
            runtime,
            text=text,
            voice_key=selection_key,
            language=language,
            speed=native_speed,
            clone_wav=clone_wav,
            clone_transcript=clone_transcript,
            parameters=merged_params,
        )
        pcm = to_float32(audio).reshape(-1)
        if abs(residual_tempo - 1.0) >= 0.01:
            pcm = apply_tempo(pcm, residual_tempo, int(sr))
        wav_bytes, segment, duration = encode_wav_and_segment(pcm, int(sr), text)
        return SynthesizedAudio(
            data=wav_bytes,
            format=AudioFormat(mime="audio/wav", extension="wav"),
            duration=Duration(seconds=duration),
            segments=(segment,),
        )

    def dispose(self) -> None:
        self._disposed = True


class OptionalLocalEngine(Engine, VoiceLister):
    """Base Engine for optional local TTS engines with lazy runtime loading."""

    plugin_id: str = ""
    default_voice: str = "default"
    default_language: str = "en-US"
    speed_range: SpeedRange = None

    def __init__(
        self,
        *,
        voices: Iterable[VoiceManifest],
        runtime_factory: Optional[Callable[[], Any]] = None,
        runtime_selector: Optional[Callable[[str], Any]] = None,
        dispose_runtime: Optional[Callable[[Any], None]] = None,
        runtime_key_for_voice: Optional[Callable[[str], str]] = None,
    ) -> None:
        self._voices = tuple(voices)
        self._runtime_factory = runtime_factory
        self._runtime_selector = runtime_selector
        self._dispose_runtime = dispose_runtime
        #: Optional key predictor for engines whose selector returns
        #: ``(runtime, key)`` and has to load before it can answer. When it is
        #: provided, OptionalLocalEngine resolves the key first, so a switch to
        #: a different variant frees the old runtime BEFORE the new one loads.
        self._runtime_key_for_voice = runtime_key_for_voice
        self._runtime: Any = None
        self._runtime_key: str = ""
        self._runtime_voice_key: str = ""
        self._runtime_voice_kind: str = ""
        self._lock = threading.RLock()
        self._disposed = False

    def listVoices(self, sourceId: str) -> List[VoiceManifest]:
        del sourceId
        return list(self._voices)

    @property
    def alive(self) -> bool:
        """True while the engine's active runtime process (if any) is alive.

        A lazy engine that has not created its runtime yet is considered alive;
        once a subprocess-backed runtime exists, the residency manager can drop
        the entry and retry when that runtime dies unexpectedly.
        """
        runtime = self._runtime
        if runtime is None:
            return True
        alive = getattr(runtime, "alive", None)
        if alive is None:
            return True
        try:
            return bool(alive() if callable(alive) else alive)
        except Exception:
            return False

    @property
    def last_memory_stats(self) -> Dict[str, int]:
        """Best-effort memory reading for native/in-process runtimes.

        Worker-backed engines report their own VRAM/RSS; a native server
        runtime keeps its weights in a child process, so read that child's
        resident set when it can be found.
        """
        runtime = self._runtime
        stats = getattr(runtime, "last_memory_stats", None)
        if callable(stats):
            try:
                stats = stats()
            except Exception:
                stats = None
        if isinstance(stats, dict):
            return dict(stats)
        pid = getattr(runtime, "pid", 0)
        if not pid:
            proc = getattr(runtime, "_proc", None)
            pid = getattr(proc, "pid", 0)
        rss = 0
        try:
            if pid and sys.platform.startswith("linux"):
                with open(f"/proc/{int(pid)}/statm", "r", encoding="ascii") as handle:
                    fields = handle.read().split()
                if len(fields) >= 2:
                    rss = int(fields[1]) * int(os.sysconf("SC_PAGE_SIZE"))
        except Exception:
            rss = 0
        if not rss:
            try:
                import psutil  # type: ignore[import-not-found]

                if pid:
                    rss = int(psutil.Process(int(pid)).memory_info().rss)
            except Exception:
                rss = 0
        return {"vram_bytes": 0, "rss_bytes": max(0, int(rss))}

    def ensure_runtime(self) -> Any:
        with self._lock:
            if self._disposed:
                raise EngineError(f"{self.plugin_id} engine has been disposed")
            if self._runtime is None:
                if self._runtime_factory is None:
                    raise EngineError(
                        f"{self.plugin_id} has no runtime factory configured"
                    )
                self._runtime = self._runtime_factory()
                self._runtime_key = ""
                self._runtime_voice_key = ""
                self._runtime_voice_kind = ""
            return self._runtime

    def _release_runtime(self, runtime: Any) -> None:
        """Free one runtime's weights and drop any cached CUDA memory."""
        if runtime is None:
            return
        dispose = self._dispose_runtime
        if dispose is not None:
            try:
                dispose(runtime)
            except Exception:
                pass
        else:
            # Subprocess-backed or resource-owning runtimes often expose a
            # ``close``/``dispose`` method even when the plugin did not pass a
            # custom disposer. Call it so unloading an engine cannot leak a
            # native server process that still holds GPU memory.
            closer = getattr(runtime, "close", None)
            if not callable(closer):
                closer = getattr(runtime, "dispose", None)
            if callable(closer):
                try:
                    closer()
                except Exception:
                    pass
        try:
            gc.collect()
        except Exception:
            pass
        empty_torch_cuda_cache()

    def _dispose_current_runtime_locked(self) -> None:
        """Dispose the warm runtime while the lock is held."""
        previous = self._runtime
        self._runtime = None
        self._runtime_key = ""
        self._runtime_voice_key = ""
        self._runtime_voice_kind = ""
        if previous is not None:
            self._release_runtime(previous)

    def ensure_runtime_for_voice(self, voice_key: str) -> Any:
        """Load the runtime matching a voice, switching variants when needed.

        Engines with several weight sets (Qwen3-TTS) override the selector so
        a cloned voice always loads the cloning weights and a designed voice
        always loads the design weights. Only one heavy runtime is kept loaded
        by default, and the previous one is released BEFORE the selector can
        load another variant: holding both at once doubles VRAM and OOMs on
        8 GB cards during a variant switch.

        A selector that must load before it knows the key can declare
        ``runtime_key_for_voice``; without it the engine reuses the warm
        runtime for the same voice and for the same weight family (preset,
        clone, design) and only pre-releases when the family changes.
        """
        selector = self._runtime_selector
        if selector is None:
            return self.ensure_runtime()
        key_text = str(voice_key or "")
        kind = _voice_kind(key_text)
        with self._lock:
            if self._disposed:
                raise EngineError(f"{self.plugin_id} engine has been disposed")
            predictor = self._runtime_key_for_voice
            wanted_key = ""
            if predictor is not None:
                try:
                    wanted_key = str(predictor(voice_key) or "")
                except Exception:
                    wanted_key = ""
            if self._runtime is not None:
                if wanted_key:
                    if wanted_key == self._runtime_key:
                        self._runtime_voice_key = key_text
                        self._runtime_voice_kind = kind
                        return self._runtime
                    dispose_first = True
                elif self._runtime_voice_key and self._runtime_voice_key == key_text:
                    # The same request again: the warm runtime already matches,
                    # no need to ask a selector that would reload it.
                    self._runtime_voice_kind = kind
                    return self._runtime
                else:
                    # Unknown key: a different weight family is the only switch
                    # we can prove, so release only then. Same-family voices
                    # share one variant and the selector reuses it.
                    dispose_first = bool(
                        self._runtime_voice_kind
                        and self._runtime_voice_kind != kind
                    )
                if dispose_first:
                    self._dispose_current_runtime_locked()
            runtime, key = selector(voice_key)
            resolved_key = str(key or "")
            previous = self._runtime
            if previous is not None and runtime is not previous:
                # A selector that ignored the cleared slot returned new weights
                # anyway; release the old runtime so only one stays loaded.
                self._runtime = None
                self._runtime_key = ""
                self._release_runtime(previous)
            self._runtime = runtime
            self._runtime_key = resolved_key
            self._runtime_voice_key = key_text
            self._runtime_voice_kind = kind
            return self._runtime

    def synthesize_with_runtime(
        self,
        runtime: Any,
        *,
        text: str,
        voice_key: str,
        language: str,
        speed: float,
        clone_wav: Optional[Path],
        clone_transcript: str,
        parameters: Any,
    ) -> Tuple[np.ndarray, int]:
        raise NotImplementedError

    def createSession(self) -> EngineSession:
        with self._lock:
            if self._disposed:
                raise EngineError(f"{self.plugin_id} engine has been disposed")
            return OptionalLocalSession(self)

    def dispose(self) -> None:
        with self._lock:
            if self._disposed:
                return
            self._disposed = True
            rt = self._runtime
            self._runtime = None
            self._runtime_key = ""
            self._runtime_voice_key = ""
            self._runtime_voice_kind = ""
        self._release_runtime(rt)


__all__ = [
    "OptionalLocalEngine",
    "OptionalLocalSession",
    "encode_wav_and_segment",
    "is_package_installed",
]
