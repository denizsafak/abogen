"""Local speech detection for reference voice clips.

Some cloning engines (for example Breeze-TTS-2 and Qwen3-TTS base) need the
exact transcript of the reference recording. Typing it by hand is slow and
error prone, so this module runs a small local Whisper model over the clip and
returns the detected text.

Everything here is optional. ``faster-whisper`` may be missing, or the model
may fail to load offline; callers must treat every error as "no transcript"
and keep the manual transcript field available. The model and its download
cache always live inside the user's configured models folder, never inside a
settings or cache directory.
"""

from __future__ import annotations

import importlib.util
import logging
import shutil
import tempfile
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from abogen.application.cleanup import register_temp_dir
from abogen.domain.audio_decode import decode_audio_to_mono
from abogen.domain.cloned_voices import process_audio_bytes
from abogen.domain.model_paths import resolve_gguf_models_dir

_log = logging.getLogger("abogen.whisper")

#: Small multilingual checkpoint. Large enough for clear reference clips,
#: small enough to load on a CPU in a few seconds.
WHISPER_MODEL_SIZE = "base"

#: Resolved lazily so the app never imports the heavy dependency at start-up.
#: Tests may replace this attribute with a fake class.
WhisperModel: Any = None

_lock = threading.RLock()
_model_instance: Any = None

#: Language tags that mean "let Whisper detect it" instead of a real code.
_AUTO_LANGUAGE_TAGS = {
    "",
    "auto",
    "automatic",
    "auto-detect",
    "autodetect",
    "detect",
    "multilingual",
    "unknown",
    "na",
}


def is_whisper_available() -> bool:
    """Return True when ``faster-whisper`` can be imported."""
    try:
        return importlib.util.find_spec("faster_whisper") is not None
    except Exception:
        return False


def _whisper_models_dir() -> Path:
    """Cache folder for Whisper weights inside the configured models root.

    ``resolve_gguf_models_dir`` is the same resolver ``ModelStore`` and the engine
    runtime installer use, so a removable or external model drive receives the
    weights instead of the settings drive.
    """
    return (Path(resolve_gguf_models_dir()).expanduser() / "whisper").resolve()


def _whisper_model_class() -> Any:
    """Import ``WhisperModel`` on first use; raise a clean error when absent."""
    global WhisperModel
    if WhisperModel is not None:
        return WhisperModel
    if not is_whisper_available():
        raise RuntimeError(
            "Speech detection needs the faster-whisper package, which is not "
            "installed. Type the reference transcript manually instead."
        )
    try:
        from faster_whisper import WhisperModel as _WhisperModel

        WhisperModel = _WhisperModel
    except Exception as exc:  # pragma: no cover - depends on the install
        raise RuntimeError(
            f"Speech detection could not load faster-whisper: {exc}"
        ) from exc
    return WhisperModel


def _get_model() -> Any:
    """Return the shared Whisper model, loading it once across threads."""
    global _model_instance
    with _lock:
        if _model_instance is not None:
            return _model_instance
        model_class = _whisper_model_class()
        download_root = _whisper_models_dir()
        try:
            download_root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise RuntimeError(
                f"Speech detection could not create its model folder "
                f"({download_root}): {exc}"
            ) from exc
        _model_instance = model_class(
            WHISPER_MODEL_SIZE,
            device="cpu",
            compute_type="int8",
            download_root=str(download_root),
        )
        return _model_instance


def _base_language(language: Optional[str]) -> Optional[str]:
    """Normalize a UI language tag to a Whisper language code.

    ``en-US`` becomes ``en``, ``pt-BR`` becomes ``pt`` and ``auto`` or an
    empty value means "detect it".
    """
    text = str(language or "").strip().lower()
    if text in _AUTO_LANGUAGE_TAGS:
        return None
    base = text.replace("_", "-").split("-", 1)[0].strip()
    if base in _AUTO_LANGUAGE_TAGS:
        return None
    if len(base) not in (2, 3) or not base.isalpha():
        return None
    return base


def _is_cjk(char: str) -> bool:
    code = ord(char)
    return (
        0x3000 <= code <= 0x9FFF
        or 0xF900 <= code <= 0xFAFF
        or 0xFF00 <= code <= 0xFFEF
    )


def _join_segment_texts(chunks: List[str]) -> str:
    """Join segment strings with one space, but not between CJK characters."""
    parts: List[str] = []
    previous = ""
    for chunk in chunks:
        text = " ".join(str(chunk or "").split())
        if not text:
            continue
        if parts and previous and not (
            _is_cjk(previous[-1]) and _is_cjk(text[0])
        ):
            parts.append(" ")
        parts.append(text)
        previous = text
    return "".join(parts).strip()


def _load_mono_16k_audio(path: Path) -> Any:
    """Decode ``path`` to mono 16 kHz float32 samples without PyAV.

    ``faster-whisper`` passes ``metadata_errors="ignore"`` to ``av.open()`` when
    given a file path, which breaks on PyAV 19+. Passing a 16 kHz float32
    NumPy array directly bypasses PyAV completely. If local decoding fails,
    return the path so faster-whisper can try its own decoder; callers treat
    an error here as a missing transcript, never a hard failure.
    """
    try:
        return decode_audio_to_mono(path, 16000, ffmpeg_fallback=False)
    except Exception:
        return str(path)


def transcribe_audio_file(
    wav_path: Path,
    *,
    language: Optional[str] = None,
) -> Dict[str, Any]:
    """Transcribe one local WAV file and return text plus detection info."""
    path = Path(wav_path).expanduser()
    if not path.is_file():
        raise RuntimeError(f"Reference audio was not found: {path.name}")
    model = _get_model()
    audio_input = _load_mono_16k_audio(path)
    segments, info = model.transcribe(
        audio_input,
        language=_base_language(language),
        vad_filter=True,
        beam_size=3,
    )
    text = _join_segment_texts(
        [str(getattr(segment, "text", "") or "") for segment in segments]
    )
    detected = str(getattr(info, "language", "") or "").strip().lower()
    try:
        probability = float(getattr(info, "language_probability", 0.0) or 0.0)
    except (TypeError, ValueError):
        probability = 0.0
    return {
        "text": text,
        "language": detected,
        "language_probability": round(probability, 3),
        "model": WHISPER_MODEL_SIZE,
    }


def transcribe_audio_bytes(
    audio_bytes: bytes,
    *,
    filename: str = "",
    trim_start: float = 0.0,
    trim_end: float = 0.0,
    language: Optional[str] = None,
) -> Dict[str, Any]:
    """Trim an uploaded clip, then transcribe it from a temporary WAV file."""
    wav_bytes, _analysis = process_audio_bytes(
        audio_bytes,
        filename=filename,
        trim_start=trim_start,
        trim_end=trim_end if trim_end > 0 else None,
    )
    from abogen.application.cache_temp_service import get_cache_temp_service

    with get_cache_temp_service().managed_temp_dir("whisper", category="whisper") as temp_dir:
        wav_path = temp_dir / "reference.wav"
        wav_path.write_bytes(wav_bytes)
        return transcribe_audio_file(wav_path, language=language)


def engine_requires_clone_transcript(engine_id: str) -> bool:
    """Return True when any cloning variant of the engine needs a transcript."""
    from abogen.domain.engine_manifest import (
        CAPABILITY_VOICE_CLONING,
        get_engine,
    )

    engine = get_engine(str(engine_id or "").strip().lower())
    if engine is None:
        return False
    return any(
        bool(variant.clone_requires_transcript)
        for variant in engine.variants
        if CAPABILITY_VOICE_CLONING in variant.capabilities
    )


__all__ = [
    "WHISPER_MODEL_SIZE",
    "engine_requires_clone_transcript",
    "is_whisper_available",
    "transcribe_audio_bytes",
    "transcribe_audio_file",
]
