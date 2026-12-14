"""Breeze-TTS-2 Local optional plugin (Apache-2.0 code / Non-Commercial v1.1 weights)."""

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

from .engine import BREEZE_VOICES, BreezeTTS2Engine, is_available

PLUGIN_MANIFEST = PluginManifest(
    id="breeze_tts_2",
    name="Breeze-TTS-2 Local",
    version="1.1.0",
    api_version="1.0",
    description="Expressive EN/ZH speech & voice cloning (Research & Non-Commercial local weights)",
    author="BreezeBlue / Resonia",
    capabilities=("voice_list", "voice_cloning", "voice_design"),
    requires=RequirementManifest(internet=False),
    engine=EngineManifest(
        voiceSources=(
            VoiceSourceManifest(
                id="builtin",
                name="Built-in Voices",
                type="list",
                config={"voices": "See listVoices()"},
            ),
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
    voices=BREEZE_VOICES,
)

MODEL_REQUIREMENTS: list[ModelManifest] = [
    ModelManifest(id="breeze-tts-2", name="Breeze-TTS-2", size="9.5GB"),
]


def create_engine(
    context: HostContext,
    model_path: Path | None,
    config: EngineConfig,
) -> Engine:
    """Create a BreezeTTS2Engine instance with lazy runtime loading."""
    del context
    target = str(model_path or config.model or "").strip()
    if target or model_path is not None:
        return BreezeTTS2Engine(
            model_id=target or "BreezeBlue/breeze-tts-2",
            model_path=model_path,
            device=config.device,
        )
    return BreezeTTS2Engine(device=config.device)


__all__ = ["MODEL_REQUIREMENTS", "PLUGIN_MANIFEST", "create_engine", "is_available"]
