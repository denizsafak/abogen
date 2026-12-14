"""Local reference voice storage, normalization, and safety validation for voice cloning."""

from __future__ import annotations

import io
import json
import math
import os
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import soundfile as sf

CLONE_SAMPLE_RATE = 24000
CLONE_MIN_SECONDS = 3.0
CLONE_MAX_SECONDS = 30.0
#: Longest accepted voice direction prompt stored with a cloned voice.
CLONE_INSTRUCT_MAX_CHARS = 500
_VALID_CLONE_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{1,47}$")

#: A frame at or below this level counts as silence for trimming and metrics.
SILENCE_THRESHOLD_DB = -45.0


@dataclass(frozen=True)
class ClonedVoiceRecord:
    """Metadata for a locally stored reference voice prompt."""

    id: str
    name: str
    transcript: str
    duration_seconds: float
    sample_rate: int
    consent_confirmed: bool
    created_at: str
    noise_warning: str = ""
    rms_db: float = -24.0
    peak_db: float = -3.0
    audio_filename: str = "reference.wav"
    engine_id: str = ""
    variant_id: str = ""
    #: Optional delivery or emotion direction used together with this voice.
    instruct: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @property
    def is_legacy_unassigned(self) -> bool:
        """True for a saved clone that is not bound to an engine yet.

        Clones saved before model-specific cloning existed have no
        ``engine_id``. They stay valid and readable; assigning one to a model
        is the only thing needed to make it usable there.
        """
        return not self.engine_id

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> "ClonedVoiceRecord":
        return cls(
            id=str(raw.get("id") or "").strip(),
            name=str(raw.get("name") or "").strip(),
            transcript=str(raw.get("transcript") or "").strip(),
            duration_seconds=float(raw.get("duration_seconds") or 0.0),
            sample_rate=int(raw.get("sample_rate") or CLONE_SAMPLE_RATE),
            consent_confirmed=bool(raw.get("consent_confirmed", False)),
            created_at=str(raw.get("created_at") or ""),
            noise_warning=str(raw.get("noise_warning") or ""),
            rms_db=float(raw.get("rms_db") or -24.0),
            peak_db=float(raw.get("peak_db") or -3.0),
            audio_filename=str(raw.get("audio_filename") or "reference.wav"),
            engine_id=str(raw.get("engine_id") or "").strip().lower(),
            variant_id=str(raw.get("variant_id") or "").strip(),
            instruct=_clean_clone_instruct(raw.get("instruct")),
        )


def _clean_clone_instruct(value: Optional[str]) -> str:
    """Strip a voice direction prompt and cap it at the stored maximum."""
    text = str(value or "").strip()
    if not text:
        return ""
    return text[:CLONE_INSTRUCT_MAX_CHARS].strip()


def resolve_cloned_voices_dir(base_dir: Optional[Path] = None) -> Path:
    """Return the local directory storing cloned reference voices."""
    if base_dir is not None:
        return Path(base_dir).expanduser().resolve()
    env_dir = os.environ.get("ABOGEN_CLONED_VOICES_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    from abogen.domain.model_paths import resolve_settings_dir

    return (resolve_settings_dir() / "cloned_voices").resolve()


def _write_clone_meta(voice_dir: Path, metadata: Dict[str, Any]) -> None:
    """Write metadata for one saved clone with private user permissions."""
    meta_path = voice_dir / "meta.json"
    meta_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    try:
        os.chmod(meta_path, 0o600)
    except OSError:
        pass


def _slugify_voice_name(name: str) -> str:
    raw = re.sub(r"[^a-z0-9_-]+", "_", (name or "").strip().lower()).strip("_-")
    if not raw or not raw[0].isalpha():
        raw = f"voice_{raw}" if raw else "voice_clone"
    slug = raw[:48].strip("_-")
    if not _VALID_CLONE_ID_RE.match(slug):
        raise ValueError("Voice name must contain letters or digits.")
    return slug


def _validate_clone_id(voice_id: str) -> str:
    cleaned = (voice_id or "").strip().lower()
    if cleaned.startswith("clone:"):
        cleaned = cleaned[len("clone:") :].strip()
    if not _VALID_CLONE_ID_RE.match(cleaned):
        raise ValueError(f"Invalid cloned voice ID: {voice_id!r}")
    return cleaned


def _decode_audio_to_mono_24k(audio_bytes: bytes, filename: str = "") -> Tuple[np.ndarray, int]:
    """Decode WAV/FLAC/OGG/MP3 bytes into mono float32 PCM at 24 kHz."""
    if not audio_bytes:
        raise ValueError("Reference audio file is empty.")
    samples: Optional[np.ndarray] = None
    sr: int = 0
    try:
        data, read_sr = sf.read(io.BytesIO(audio_bytes), dtype="float32", always_2d=False)
        samples = np.asarray(data, dtype=np.float32)
        sr = int(read_sr)
    except Exception:
        samples = None

    if samples is None:
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise ValueError(
                "Could not decode audio file directly and FFmpeg is unavailable to transcode it."
            )
        ext = Path(filename).suffix.lower() if filename else ".bin"
        if ext not in {".wav", ".mp3", ".flac", ".ogg", ".m4a", ".webm", ".opus"}:
            ext = ".bin"
        proc = subprocess.run(
            [
                ffmpeg,
                "-v",
                "error",
                "-i",
                "pipe:0",
                "-f",
                "f32le",
                "-ac",
                "1",
                "-ar",
                str(CLONE_SAMPLE_RATE),
                "pipe:1",
            ],
            input=audio_bytes,
            capture_output=True,
            timeout=30,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout:
            raise ValueError("Unsupported or corrupted audio recording.")
        samples = np.frombuffer(proc.stdout, dtype="<f4").copy()
        sr = CLONE_SAMPLE_RATE

    if samples.ndim > 1:
        samples = np.mean(samples, axis=1, dtype=np.float32)
    samples = np.asarray(samples, dtype=np.float32).reshape(-1)
    if samples.size == 0 or sr <= 0:
        raise ValueError("Reference audio contains no audio frames.")

    if sr != CLONE_SAMPLE_RATE:
        target_len = max(1, int(round(samples.shape[0] * (CLONE_SAMPLE_RATE / float(sr)))))
        x_old = np.linspace(0.0, 1.0, num=samples.shape[0], endpoint=False)
        x_new = np.linspace(0.0, 1.0, num=target_len, endpoint=False)
        samples = np.interp(x_new, x_old, samples).astype(np.float32)
        sr = CLONE_SAMPLE_RATE

    return samples, sr


def analyze_reference_audio(samples: np.ndarray, sample_rate: int = CLONE_SAMPLE_RATE) -> Tuple[float, float, str]:
    """Compute RMS dB, peak dB, and a human-readable quality/noise warning if needed."""
    if samples.size == 0:
        return -96.0, -96.0, "Recording is empty."
    rms = float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))
    peak = float(np.max(np.abs(samples)))
    rms_db = round(20.0 * math.log10(max(rms, 1e-6)), 1)
    peak_db = round(20.0 * math.log10(max(peak, 1e-6)), 1)

    warnings: List[str] = []
    if rms_db < -38.0:
        warnings.append("Recording level is very quiet; move closer to the microphone or raise input gain.")
    if peak >= 0.99:
        warnings.append("Audio clips at maximum volume; reduce input gain to avoid distortion.")

    # Estimate simple background floor from the quietest 10% of 50ms windows.
    frame = max(1, int(sample_rate * 0.05))
    trimmed = samples[: (samples.size // frame) * frame]
    if trimmed.size >= frame * 4:
        blocks = trimmed.reshape(-1, frame)
        block_rms = np.sqrt(np.mean(np.square(blocks, dtype=np.float64), axis=1))
        floor_rms = float(np.percentile(block_rms, 15))
        if rms > 1e-5 and (floor_rms / rms) > 0.35 and rms_db > -35.0:
            warnings.append("Background noise appears high; a quieter recording will produce cleaner clones.")

    return rms_db, peak_db, " ".join(warnings)


def _frame_levels_db(samples: np.ndarray, sr: int, frame_ms: int = 20) -> Tuple[np.ndarray, int]:
    """Return per-frame RMS dBFS for the leading whole frames of ``samples``."""
    frame = max(1, int(sr * frame_ms / 1000.0))
    usable = (samples.size // frame) * frame
    if usable <= 0:
        return np.empty(0, dtype=np.float64), frame
    blocks = samples[:usable].reshape(-1, frame)
    rms = np.sqrt(np.mean(np.square(blocks, dtype=np.float64), axis=1))
    return 20.0 * np.log10(np.maximum(rms, 1e-9)), frame


def _silence_bounds(samples: np.ndarray, sr: int) -> Tuple[float, float]:
    """Return the leading and trailing silence length in seconds."""
    levels, frame = _frame_levels_db(samples, sr)
    duration = samples.size / float(sr) if sr > 0 else 0.0
    if levels.size == 0:
        return 0.0, 0.0
    active = np.nonzero(levels > SILENCE_THRESHOLD_DB)[0]
    if active.size == 0:
        return round(duration, 2), 0.0
    leading = (int(active[0]) * frame) / float(sr)
    trailing = ((levels.size - (int(active[-1]) + 1)) * frame) / float(sr)
    return round(leading, 2), round(trailing, 2)


def _analyze_samples(samples: np.ndarray, sr: int) -> Dict[str, Any]:
    """Return the full reference-audio report for decoded mono PCM."""
    duration = round(samples.size / float(sr), 2) if sr > 0 else 0.0
    rms_db, peak_db, noise_warning = analyze_reference_audio(samples, sr)
    peak_linear = float(np.max(np.abs(samples))) if samples.size else 0.0
    leading, trailing = _silence_bounds(samples, sr)

    issues: List[str] = []
    if duration < CLONE_MIN_SECONDS:
        issues.append(
            f"Reference audio is shorter than {CLONE_MIN_SECONDS:.0f} seconds; "
            "use a longer sample before saving."
        )
    if duration > CLONE_MAX_SECONDS:
        issues.append(
            f"Reference audio is longer than {CLONE_MAX_SECONDS:.0f} seconds; "
            "trim it to the clearest speech."
        )
    if samples.size == 0 or rms_db <= -60.0:
        issues.append("Recording appears silent; check the microphone and input level.")
    elif rms_db < SILENCE_THRESHOLD_DB:
        issues.append("Recording is very quiet; raise the input level before cloning.")
    if peak_linear >= 0.995:
        issues.append("Audio clips at full volume; lower the input gain to avoid distortion.")
    if leading >= 0.5:
        issues.append(f"Recording starts with {leading:.2f} seconds of silence; trim the start.")
    if trailing >= 0.5:
        issues.append(f"Recording ends with {trailing:.2f} seconds of silence; trim the end.")

    return {
        "duration_seconds": duration,
        "sample_rate": int(sr),
        "rms_db": rms_db,
        "peak_db": peak_db,
        "noise_warning": noise_warning,
        "silence_leading_sec": leading,
        "silence_trailing_sec": trailing,
        "issues": issues,
    }


def analyze_audio_bytes(audio_bytes: bytes, filename: str = "") -> Dict[str, Any]:
    """Decode reference audio and report length, level, silence and issues."""
    samples, sr = _decode_audio_to_mono_24k(audio_bytes, filename=filename)
    return _analyze_samples(samples, sr)


def trim_silence_pcm(
    samples: np.ndarray,
    sr: int,
    threshold_db: float = -40.0,
    pad_sec: float = 0.15,
) -> np.ndarray:
    """Trim silent frames from both ends while keeping ``pad_sec`` of margin."""
    audio = np.asarray(samples, dtype=np.float32).reshape(-1)
    if audio.size == 0 or sr <= 0:
        return audio.copy()

    levels, frame = _frame_levels_db(audio, sr)
    if levels.size == 0:
        return audio.copy()
    active = np.nonzero(levels > float(threshold_db))[0]
    if active.size == 0:
        # Never return an empty clip: an all-silent sample is left untouched so
        # the caller can surface the issue instead of saving nothing.
        return audio.copy()

    pad = int(round(max(0.0, float(pad_sec)) * sr))
    start = max(0, int(active[0]) * frame - pad)
    end = min(audio.size, (int(active[-1]) + 1) * frame + pad)
    if end <= start:
        return audio.copy()
    return np.ascontiguousarray(audio[start:end], dtype=np.float32)


def normalize_loudness_pcm(
    samples: np.ndarray,
    target_rms_db: float = -20.0,
    peak_limit: float = 0.92,
) -> np.ndarray:
    """Scale PCM toward ``target_rms_db`` without exceeding ``peak_limit``."""
    audio = np.asarray(samples, dtype=np.float32).reshape(-1)
    if audio.size == 0:
        return audio.copy()

    rms = float(np.sqrt(np.mean(np.square(audio, dtype=np.float64))))
    if rms <= 1e-8:
        return audio.copy()

    target = 10.0 ** (float(target_rms_db) / 20.0)
    gain = target / rms
    peak = float(np.max(np.abs(audio)))
    limit = min(max(0.01, float(peak_limit)), 0.999)
    if peak > 0.0:
        gain = min(gain, limit / peak)
    return np.clip(audio * gain, -1.0, 1.0).astype(np.float32)


def process_audio_bytes(
    audio_bytes: bytes,
    filename: str = "",
    *,
    trim_start: float = 0.0,
    trim_end: Optional[float] = None,
    trim_silence: bool = False,
    normalize: bool = False,
) -> Tuple[bytes, Dict[str, Any]]:
    """Trim, optionally clean, and re-encode reference audio as 24 kHz WAV.

    Returns:
        ``(wav_bytes, analysis)`` where ``analysis`` describes the processed
        clip with the same keys as :func:`analyze_audio_bytes`.
    """
    samples, sr = _decode_audio_to_mono_24k(audio_bytes, filename=filename)
    total_seconds = samples.size / float(sr)

    start_sec = max(0.0, float(trim_start or 0.0))
    end_sec = (
        total_seconds
        if trim_end is None or float(trim_end) <= 0
        else min(total_seconds, float(trim_end))
    )
    if end_sec <= start_sec:
        raise ValueError("Trim end time must be greater than trim start time.")

    start_idx = int(round(start_sec * sr))
    end_idx = int(round(end_sec * sr))
    samples = samples[start_idx:end_idx]
    if samples.size == 0:
        raise ValueError("Trimmed audio contains no frames.")

    if trim_silence:
        samples = trim_silence_pcm(samples, sr)
    if normalize:
        samples = normalize_loudness_pcm(samples)

    analysis = _analyze_samples(samples, sr)
    buffer = io.BytesIO()
    sf.write(buffer, samples, sr, format="WAV", subtype="PCM_16")
    return buffer.getvalue(), analysis


def save_cloned_voice(
    *,
    name: str,
    audio_bytes: bytes,
    filename: str = "reference.wav",
    transcript: str = "",
    trim_start: float = 0.0,
    trim_end: Optional[float] = None,
    consent_confirmed: bool = False,
    base_dir: Optional[Path] = None,
    engine_id: str = "",
    variant_id: str = "",
    instruct: str = "",
) -> ClonedVoiceRecord:
    """Validate, trim, analyze, and persist a local reference voice prompt."""
    if not consent_confirmed:
        raise ValueError(
            "You must confirm you have permission and consent to clone this voice."
        )
    clean_name = (name or "").strip()
    if not clean_name:
        raise ValueError("Voice name is required.")

    samples, sr = _decode_audio_to_mono_24k(audio_bytes, filename=filename)
    total_secs = samples.shape[0] / float(sr)

    start_sec = max(0.0, float(trim_start or 0.0))
    end_sec = total_secs if trim_end is None or trim_end <= 0 else min(total_secs, float(trim_end))
    if end_sec <= start_sec:
        raise ValueError("Trim end time must be greater than trim start time.")

    start_idx = int(round(start_sec * sr))
    end_idx = int(round(end_sec * sr))
    samples = samples[start_idx:end_idx]

    duration = round(samples.shape[0] / float(sr), 2)
    if duration < CLONE_MIN_SECONDS:
        raise ValueError(
            f"Reference audio must be at least {CLONE_MIN_SECONDS:.0f} seconds long (got {duration:.1f}s)."
        )
    if duration > CLONE_MAX_SECONDS:
        raise ValueError(
            f"Reference audio must be at most {CLONE_MAX_SECONDS:.0f} seconds long (got {duration:.1f}s)."
        )

    metrics = _analyze_samples(samples, sr)
    rms_db = metrics["rms_db"]
    peak_db = metrics["peak_db"]
    noise_warning = metrics["noise_warning"]

    root = resolve_cloned_voices_dir(base_dir)
    root.mkdir(parents=True, exist_ok=True)
    base_slug = _slugify_voice_name(clean_name)
    voice_id = base_slug
    suffix = 2
    while (root / voice_id).exists():
        candidate = f"{base_slug[:42]}_{suffix}"
        voice_id = candidate
        suffix += 1

    voice_dir = (root / voice_id).resolve()
    if voice_dir.parent != root:
        raise ValueError("Invalid cloned voice storage path.")
    voice_dir.mkdir(parents=True, exist_ok=True)

    wav_path = voice_dir / "reference.wav"
    sf.write(str(wav_path), samples, sr, subtype="PCM_16")
    try:
        os.chmod(wav_path, 0o600)
    except OSError:
        pass

    record = ClonedVoiceRecord(
        id=voice_id,
        name=clean_name,
        transcript=(transcript or "").strip(),
        duration_seconds=duration,
        sample_rate=sr,
        consent_confirmed=True,
        created_at=datetime.now(timezone.utc).isoformat(),
        noise_warning=noise_warning,
        rms_db=rms_db,
        peak_db=peak_db,
        audio_filename="reference.wav",
        engine_id=(engine_id or "").strip().lower(),
        variant_id=(variant_id or "").strip(),
        instruct=_clean_clone_instruct(instruct),
    )
    meta_path = voice_dir / "meta.json"
    meta_path.write_text(json.dumps(record.to_dict(), indent=2), encoding="utf-8")
    try:
        os.chmod(meta_path, 0o600)
    except OSError:
        pass
    return record


def list_cloned_voices(base_dir: Optional[Path] = None) -> List[ClonedVoiceRecord]:
    """Return all locally saved cloned reference voices in creation/name order."""
    root = resolve_cloned_voices_dir(base_dir)
    if not root.is_dir():
        return []
    records: List[ClonedVoiceRecord] = []
    for entry in sorted(root.iterdir(), key=lambda p: p.name):
        if not entry.is_dir():
            continue
        meta_path = entry / "meta.json"
        if not meta_path.is_file():
            continue
        try:
            raw = json.loads(meta_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                rec = ClonedVoiceRecord.from_dict(raw)
                if rec.id and (entry / rec.audio_filename).is_file():
                    records.append(rec)
        except Exception:
            continue
    return records


def get_cloned_voice(
    voice_id: str,
    base_dir: Optional[Path] = None,
) -> Optional[Tuple[ClonedVoiceRecord, Path]]:
    """Resolve a cloned voice ID (or ``clone:<id>``) to ``(record, wav_path)``."""
    try:
        slug = _validate_clone_id(voice_id)
    except ValueError:
        return None
    root = resolve_cloned_voices_dir(base_dir)
    voice_dir = (root / slug).resolve()
    if voice_dir.parent != root or not voice_dir.is_dir():
        return None
    meta_path = voice_dir / "meta.json"
    if not meta_path.is_file():
        return None
    try:
        raw = json.loads(meta_path.read_text(encoding="utf-8"))
        rec = ClonedVoiceRecord.from_dict(raw)
    except Exception:
        return None
    wav_path = (voice_dir / rec.audio_filename).resolve()
    if wav_path.parent != voice_dir or not wav_path.is_file():
        return None
    return rec, wav_path


def migrate_cloned_voices(base_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Make the model binding fields explicit on every saved clone.

    Clones saved before model-specific cloning existed have no ``engine_id`` or
    ``variant_id`` keys on disk. They already load safely through
    :meth:`ClonedVoiceRecord.from_dict` (both fields default to an empty
    string), so this migration never removes or rewrites audio, transcripts,
    metrics, consent or any other metadata: it only adds the two missing keys
    with empty values. Records that still have no engine are reported as
    ``legacy_unassigned`` so callers can offer to bind them to a model.

    Returns:
        ``{"migrated": [ids], "legacy_unassigned": [ids], "total": count}``
    """
    root = resolve_cloned_voices_dir(base_dir)
    migrated: List[str] = []
    legacy_unassigned: List[str] = []
    total = 0
    if not root.is_dir():
        return {"migrated": migrated, "legacy_unassigned": legacy_unassigned, "total": total}

    for entry in sorted(root.iterdir(), key=lambda p: p.name):
        if not entry.is_dir():
            continue
        meta_path = entry / "meta.json"
        if not meta_path.is_file():
            continue
        try:
            raw = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(raw, dict):
            continue
        record = ClonedVoiceRecord.from_dict(raw)
        if not record.id:
            continue
        total += 1
        if record.is_legacy_unassigned:
            legacy_unassigned.append(record.id)
        if "engine_id" in raw and "variant_id" in raw:
            continue
        # Keep every existing key as it is and add only the missing binding
        # fields, so unknown metadata from a newer version is never lost.
        raw.setdefault("engine_id", "")
        raw.setdefault("variant_id", "")
        try:
            _write_clone_meta(entry, raw)
        except OSError:
            continue
        migrated.append(record.id)

    return {"migrated": migrated, "legacy_unassigned": legacy_unassigned, "total": total}


def migrate_legacy_cloned_voice(
    voice_id: str,
    engine_id: str,
    variant_id: str = "",
    base_dir: Optional[Path] = None,
) -> Optional[ClonedVoiceRecord]:
    """Bind a saved clone to a model without changing its audio or identity.

    Used when a legacy (unassigned) clone is adopted by a model-specific voice
    studio. The reference recording, name, transcript, consent flag, creation
    time and quality metrics are preserved; only ``engine_id`` and
    ``variant_id`` are written.
    """
    engine = (engine_id or "").strip().lower()
    if not engine:
        raise ValueError("Choose an engine before assigning this voice.")

    resolved = get_cloned_voice(voice_id, base_dir=base_dir)
    if resolved is None:
        return None
    record, wav_path = resolved
    voice_dir = wav_path.parent
    updated = replace(
        record,
        engine_id=engine,
        variant_id=(variant_id or "").strip(),
    )
    meta_path = voice_dir / "meta.json"
    try:
        raw: Dict[str, Any] = json.loads(meta_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raw = {}
    except Exception:
        raw = {}
    raw.update(updated.to_dict())
    _write_clone_meta(voice_dir, raw)
    return updated


def update_cloned_voice(
    voice_id: str,
    *,
    name: Optional[str] = None,
    transcript: Optional[str] = None,
    engine_id: Optional[str] = None,
    variant_id: Optional[str] = None,
    instruct: Optional[str] = None,
    base_dir: Optional[Path] = None,
) -> Optional[ClonedVoiceRecord]:
    """Update display name and/or reference transcript for an existing cloned voice."""
    resolved = get_cloned_voice(voice_id, base_dir=base_dir)
    if resolved is None:
        return None
    record, wav_path = resolved
    voice_dir = wav_path.parent
    next_name = (name or "").strip() if name is not None else record.name
    if not next_name:
        raise ValueError("Voice name is required.")
    next_transcript = (transcript or "").strip() if transcript is not None else record.transcript
    updated = ClonedVoiceRecord(
        id=record.id,
        name=next_name,
        transcript=next_transcript,
        duration_seconds=record.duration_seconds,
        sample_rate=record.sample_rate,
        consent_confirmed=record.consent_confirmed,
        created_at=record.created_at,
        noise_warning=record.noise_warning,
        rms_db=record.rms_db,
        peak_db=record.peak_db,
        audio_filename=record.audio_filename,
        engine_id=(
            record.engine_id if engine_id is None else (engine_id or "").strip().lower()
        ),
        variant_id=(
            record.variant_id if variant_id is None else (variant_id or "").strip()
        ),
        instruct=(
            record.instruct if instruct is None else _clean_clone_instruct(instruct)
        ),
    )
    meta_path = voice_dir / "meta.json"
    meta_path.write_text(json.dumps(updated.to_dict(), indent=2), encoding="utf-8")
    try:
        os.chmod(meta_path, 0o600)
    except OSError:
        pass
    return updated


def duplicate_cloned_voice(
    voice_id: str,
    *,
    name: Optional[str] = None,
    base_dir: Optional[Path] = None,
) -> Optional[ClonedVoiceRecord]:
    """Copy a saved cloned voice (audio and metadata) under a new name."""
    resolved = get_cloned_voice(voice_id, base_dir=base_dir)
    if resolved is None:
        return None
    record, wav_path = resolved
    root = resolve_cloned_voices_dir(base_dir)
    target_name = (name or f"{record.name} copy").strip()
    if not target_name:
        raise ValueError("Voice name is required.")
    slug = _slugify_voice_name(target_name)
    target_id = slug
    suffix = 2
    while (root / target_id).exists():
        target_id = f"{slug[:44]}_{suffix}"
        suffix += 1
    target_dir = root / target_id
    target_dir.mkdir(parents=True, exist_ok=False)
    audio_filename = f"reference{wav_path.suffix or '.wav'}"
    shutil.copy2(wav_path, target_dir / audio_filename)
    duplicated = ClonedVoiceRecord(
        id=target_id,
        name=target_name,
        transcript=record.transcript,
        duration_seconds=record.duration_seconds,
        sample_rate=record.sample_rate,
        consent_confirmed=record.consent_confirmed,
        created_at=datetime.now(timezone.utc).isoformat(),
        noise_warning=record.noise_warning,
        rms_db=record.rms_db,
        peak_db=record.peak_db,
        audio_filename=audio_filename,
        engine_id=record.engine_id,
        variant_id=record.variant_id,
        instruct=record.instruct,
    )
    meta_path = target_dir / "meta.json"
    meta_path.write_text(json.dumps(duplicated.to_dict(), indent=2), encoding="utf-8")
    try:
        os.chmod(meta_path, 0o600)
    except OSError:
        pass
    return duplicated


def replace_cloned_voice_audio(
    voice_id: str,
    audio_bytes: bytes,
    filename: str = "",
    *,
    trim_start: float = 0.0,
    trim_end: Optional[float] = None,
    base_dir: Optional[Path] = None,
) -> Optional[ClonedVoiceRecord]:
    """Replace the recording of a saved clone and refresh its metrics.

    The record keeps its id, name, transcript, consent flag and creation time.
    Duration bounds match :func:`save_cloned_voice`, so a replacement can never
    leave a saved clone in an unusable state.
    """
    resolved = get_cloned_voice(voice_id, base_dir=base_dir)
    if resolved is None:
        return None
    record, wav_path = resolved

    wav_bytes, metrics = process_audio_bytes(
        audio_bytes,
        filename=filename,
        trim_start=trim_start,
        trim_end=trim_end,
    )
    duration = float(metrics["duration_seconds"])
    if duration < CLONE_MIN_SECONDS:
        raise ValueError(
            f"Reference audio must be at least {CLONE_MIN_SECONDS:.0f} seconds long "
            f"(got {duration:.1f}s)."
        )
    if duration > CLONE_MAX_SECONDS:
        raise ValueError(
            f"Reference audio must be at most {CLONE_MAX_SECONDS:.0f} seconds long "
            f"(got {duration:.1f}s)."
        )

    wav_path.write_bytes(wav_bytes)
    try:
        os.chmod(wav_path, 0o600)
    except OSError:
        pass

    updated = replace(
        record,
        duration_seconds=duration,
        sample_rate=int(metrics["sample_rate"]),
        rms_db=float(metrics["rms_db"]),
        peak_db=float(metrics["peak_db"]),
        noise_warning=str(metrics["noise_warning"]),
    )
    meta_path = wav_path.parent / "meta.json"
    meta_path.write_text(json.dumps(updated.to_dict(), indent=2), encoding="utf-8")
    try:
        os.chmod(meta_path, 0o600)
    except OSError:
        pass
    return updated


def delete_cloned_voice(voice_id: str, base_dir: Optional[Path] = None) -> bool:
    """Permanently delete a locally saved cloned reference voice."""
    slug = _validate_clone_id(voice_id)
    root = resolve_cloned_voices_dir(base_dir)
    voice_dir = (root / slug).resolve()
    if voice_dir.parent != root or not voice_dir.exists():
        return False
    shutil.rmtree(voice_dir)
    return True


__all__ = [
    "CLONE_INSTRUCT_MAX_CHARS",
    "CLONE_MAX_SECONDS",
    "CLONE_MIN_SECONDS",
    "CLONE_SAMPLE_RATE",
    "SILENCE_THRESHOLD_DB",
    "ClonedVoiceRecord",
    "analyze_audio_bytes",
    "analyze_reference_audio",
    "delete_cloned_voice",
    "get_cloned_voice",
    "list_cloned_voices",
    "migrate_cloned_voices",
    "migrate_legacy_cloned_voice",
    "normalize_loudness_pcm",
    "process_audio_bytes",
    "replace_cloned_voice_audio",
    "resolve_cloned_voices_dir",
    "save_cloned_voice",
    "trim_silence_pcm",
    "update_cloned_voice",
]
