"""Breeze-TTS-2 Local optional engine (PyTorch package or GGUF CLI runtime)."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable, Optional, Tuple

import numpy as np
import soundfile as sf

from abogen.domain.model_paths import find_cached_hf_file, resolve_models_dir
from abogen.tts_plugin.errors import ModelLoadError, ModelNotFoundError
from abogen.tts_plugin.manifest import VoiceManifest
from abogen.tts_plugin.optional_engine import OptionalLocalEngine, is_package_installed

BREEZE_VOICES: tuple[VoiceManifest, ...] = (
    VoiceManifest(id="default", name="Breeze Narrator", tags=("en", "zh")),
    VoiceManifest(id="narrator_warm", name="Breeze Warm Studio", tags=("en", "zh", "warm")),
    VoiceManifest(id="narrator_clear", name="Breeze Crisp Documentary", tags=("en", "zh", "clear")),
)

BREEZE_GGUF_REPO = "HoppouAI/Breeze-TTS-2.cpp"
BREEZE_GGUF_FILE = "breeze-tts-2-q8_0.gguf"
BREEZE_SAMPLE_RATE = 24000


def _find_gguf_cli() -> Optional[str]:
    for candidate in ("breeze-tts-2-cli", "breeze-tts-2"):
        found = shutil.which(candidate)
        if found:
            return found
    models_dir = resolve_models_dir()
    for candidate in ("breeze-tts-2-cli", "breeze-tts-2", "breeze-tts-2-cli.exe"):
        local_bin = models_dir / "bin" / candidate
        if local_bin.is_file():
            return str(local_bin)
    return None


def is_available() -> bool:
    """Return True when PyTorch ``breeze_tts`` or the GGUF CLI is installed."""
    return (
        (is_package_installed("breeze_tts") and is_package_installed("torch"))
        or (_find_gguf_cli() is not None)
    )


class _GgufCliRuntime:
    """Subprocess adapter invoking ``breeze-tts-2-cli`` cleanly per utterance."""

    def __init__(self, cli_path: str, model_path: Path) -> None:
        self.cli_path = cli_path
        self.model_path = model_path

    def generate(
        self,
        *,
        text: str,
        ref_audio: Optional[str] = None,
        ref_text: str = "",
    ) -> Tuple[np.ndarray, int]:
        with tempfile.TemporaryDirectory(prefix="abogen_breeze_") as tmp_dir:
            out_wav = Path(tmp_dir) / "out.wav"
            cmd = [
                self.cli_path,
                "-m",
                str(self.model_path),
                "-t",
                text,
                "-o",
                str(out_wav),
            ]
            if ref_audio:
                cmd.extend(["--ref-audio", ref_audio])
            if ref_text:
                cmd.extend(["--ref-text", ref_text])
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180, check=False)
            if proc.returncode != 0 or not out_wav.is_file():
                msg = (proc.stderr or proc.stdout or "breeze-tts-2-cli failed").strip()
                raise ModelLoadError(f"Breeze-TTS-2 GGUF synthesis failed: {msg}")
            audio, sr = sf.read(str(out_wav), dtype="float32")
            if getattr(audio, "ndim", 1) > 1:
                audio = np.mean(audio, axis=1)
            return np.asarray(audio, dtype=np.float32), int(sr)


def _resolve_breeze_gguf(model_id: str, model_path: Optional[Path]) -> Optional[Path]:
    if model_path is not None and model_path.is_file():
        return model_path
    if "::" in model_id:
        repo, _, fname = model_id.partition("::")
        return find_cached_hf_file(repo.strip(), fname.strip())
    return find_cached_hf_file(model_id or BREEZE_GGUF_REPO, BREEZE_GGUF_FILE)


def _default_runtime_factory(model_id: str, model_path: Optional[Path] = None) -> Any:
    cli_path = _find_gguf_cli()
    if cli_path is not None:
        gguf = _resolve_breeze_gguf(model_id, model_path)
        if gguf is not None and gguf.is_file():
            return _GgufCliRuntime(cli_path, gguf)

    if is_package_installed("breeze_tts") and is_package_installed("torch"):
        try:
            import breeze_tts  # type: ignore[import-not-found]

            target = str(model_path) if model_path is not None else model_id.partition("::")[0]
            loader = getattr(breeze_tts, "BreezeTTSModel", None) or getattr(breeze_tts, "load_model", None)
            if callable(loader):
                return loader(target)
        except Exception as exc:
            raise ModelLoadError(f"Failed to load Breeze-TTS-2 runtime: {exc}") from exc

    raise ModelNotFoundError(
        "Breeze-TTS-2 runtime is not installed. Install it from Models in the sidebar "
        "and accept its Personal / Non-Commercial license."
    )


class BreezeTTS2Engine(OptionalLocalEngine):
    """Breeze-TTS-2 Local optional engine (Non-Commercial v1.1 weights)."""

    plugin_id = "breeze_tts_2"
    default_voice = "default"
    default_language = "en-US"
    speed_range = None

    def __init__(
        self,
        *,
        model_id: str = BREEZE_GGUF_REPO,
        model_path: Optional[Path] = None,
        runtime_factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        self.model_id = model_id
        self.model_path = model_path
        super().__init__(
            voices=BREEZE_VOICES,
            runtime_factory=runtime_factory or (lambda: _default_runtime_factory(self.model_id, self.model_path)),
        )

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
        del language, speed, parameters
        if callable(getattr(runtime, "generate", None)):
            result = runtime.generate(
                text=text,
                voice=voice_key,
                ref_audio=str(clone_wav) if clone_wav is not None else None,
                ref_text=clone_transcript,
            )
            if isinstance(result, tuple) and len(result) == 2:
                return np.asarray(result[0], dtype=np.float32), int(result[1])
            return np.asarray(result, dtype=np.float32), int(
                getattr(runtime, "sample_rate", BREEZE_SAMPLE_RATE) or BREEZE_SAMPLE_RATE
            )
        raise ModelLoadError("Breeze-TTS-2 runtime does not expose a generate() entry point.")
