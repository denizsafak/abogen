"""Dot.TTS optional plugin (Apache-2.0, 48 kHz zero-shot voice cloning)."""

from __future__ import annotations

from pathlib import Path

from abogen.tts_plugin.engine import Engine
from abogen.tts_plugin.host_context import HostContext
from abogen.tts_plugin.manifest import (
    AudioFormatManifest,
    EngineManifest,
    ModelManifest,
    PluginManifest,
    RequirementManifest,
    VoiceSourceManifest,
)
from abogen.tts_plugin.types import EngineConfig

from .engine import DOTS_VOICES, DotsTTSEngine, is_available

PLUGIN_MANIFEST = PluginManifest(
    id="dots_tts",
    name="Dot.TTS",
    version="0.3.1",
    api_version="1.0",
    description="Dot.TTS 2B 48 kHz zero-shot voice cloning (Apache-2.0, CUDA recommended)",
    author="studio-dots-ai",
    capabilities=("voice_list", "voice_cloning"),
    requires=RequirementManifest(internet=False),
    engine=EngineManifest(
        voiceSources=(
            VoiceSourceManifest(
                id="clone",
                name="Cloned Voices",
                type="clone",
                config={"requiresAudio": True, "maxDuration": 30},
            ),
        ),
        parameters=(),
        audioFormats=(AudioFormatManifest(mime="audio/wav", extension="wav"),),
    ),
    voices=DOTS_VOICES,
)

MODEL_REQUIREMENTS: list[ModelManifest] = [
    ModelManifest(id="dots-tts-soar", name="Dot.TTS Soar (48 kHz)", size="4.2GB"),
]


def create_engine(
    context: HostContext,
    model_path: Path | None,
    config: EngineConfig,
) -> Engine:
    """Create a DotsTTSEngine instance with lazy runtime loading."""
    del context
    target = str(config.model or "").strip() if model_path is None else ""
    return DotsTTSEngine(
        device=config.device,
        model_id=target or "rednote-hilab/dots.tts-soar",
        model_path=model_path,
    )


__all__ = ["MODEL_REQUIREMENTS", "PLUGIN_MANIFEST", "create_engine", "is_available"]
