"""Audio8 TTS 0.6B optional plugin (Apache-2.0, 44.1 kHz multilingual cloning)."""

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

from .engine import AUDIO8_VOICES, Audio8TTSEngine, is_available

PLUGIN_MANIFEST = PluginManifest(
    id="audio8_tts",
    name="Audio8 TTS",
    version="0.6.0",
    api_version="1.0",
    description="Audio8 0.6B 44.1 kHz multilingual zero-shot voice cloning (Apache-2.0)",
    author="Edge0 AI",
    capabilities=("voice_list", "voice_clone"),
    requires=RequirementManifest(internet=False),
    engine=EngineManifest(
        voiceSources=(
            VoiceSourceManifest(
                id="clone",
                name="Cloned Voices",
                type="clone",
                config={"requiresAudio": True, "requiresTranscript": True, "maxDuration": 30},
            ),
        ),
        parameters=(),
        audioFormats=(AudioFormatManifest(mime="audio/wav", extension="wav"),),
    ),
    voices=AUDIO8_VOICES,
)

MODEL_REQUIREMENTS: list[ModelManifest] = [
    ModelManifest(id="audio8-tts-0.6b", name="Audio8 TTS 0.6B", size="1.4GB"),
]


def create_engine(
    context: HostContext,
    model_path: Path | None,
    config: EngineConfig,
) -> Engine:
    """Create an Audio8TTSEngine instance with lazy runtime loading."""
    del context
    target = str(model_path or config.model or "").strip()
    if target:
        return Audio8TTSEngine(device=config.device, model_id=target)
    return Audio8TTSEngine(device=config.device)


__all__ = ["MODEL_REQUIREMENTS", "PLUGIN_MANIFEST", "create_engine", "is_available"]
