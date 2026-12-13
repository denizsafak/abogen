"""Qwen3-TTS optional plugin (Apache-2.0, 10 languages, CustomVoice & cloning)."""

from __future__ import annotations

from pathlib import Path

from abogen.tts_plugin.engine import Engine
from abogen.tts_plugin.host_context import HostContext
from abogen.tts_plugin.manifest import (
    AudioFormatManifest,
    EngineManifest,
    ModelManifest,
    ParameterManifest,
    PluginManifest,
    RequirementManifest,
    VoiceSourceManifest,
)
from abogen.tts_plugin.types import EngineConfig

from .engine import QWEN3_CUSTOM_MODEL, QWEN3_VOICES, Qwen3TTSEngine, is_available

PLUGIN_MANIFEST = PluginManifest(
    id="qwen3_tts",
    name="Qwen3-TTS",
    version="1.7.0",
    api_version="1.0",
    description="Qwen3-TTS 12Hz 1.7B (Apache-2.0, 10 languages, cloning & voice design)",
    author="Qwen Team",
    capabilities=("voice_list", "voice_cloning", "voice_design"),
    requires=RequirementManifest(internet=False),
    engine=EngineManifest(
        voiceSources=(
            VoiceSourceManifest(
                id="builtin",
                name="CustomVoice Presets",
                type="list",
                config={"voices": "See listVoices()"},
            ),
            VoiceSourceManifest(
                id="clone",
                name="Cloned Voices",
                type="clone",
                config={"requiresAudio": True, "requiresTranscript": True, "maxDuration": 30},
            ),
        ),
        parameters=(
            ParameterManifest(
                id="temperature",
                name="Sampling Temperature",
                description="Randomness of expressive acoustic tokens (0.9 default)",
                type="float",
                default=0.9,
                min=0.2,
                max=1.5,
                step=0.05,
            ),
            ParameterManifest(
                id="top_p",
                name="Nucleus Top-p",
                description="Probability mass threshold for token sampling (1.0 default)",
                type="float",
                default=1.0,
                min=0.5,
                max=1.0,
                step=0.05,
            ),
        ),
        audioFormats=(AudioFormatManifest(mime="audio/wav", extension="wav"),),
    ),
    voices=QWEN3_VOICES,
)

MODEL_REQUIREMENTS: list[ModelManifest] = [
    ModelManifest(id="qwen3-tts-1.7b-customvoice", name="Qwen3-TTS 1.7B CustomVoice", size="4.5GB"),
]


def create_engine(
    context: HostContext,
    model_path: Path | None,
    config: EngineConfig,
) -> Engine:
    """Create a Qwen3TTSEngine instance with lazy runtime loading."""
    del context
    target = str(model_path or config.model or "").strip()
    return Qwen3TTSEngine(
        device=config.device,
        model_id=target or QWEN3_CUSTOM_MODEL,
        variant_id=config.variant_id,
        capability=config.capability,
    )


__all__ = ["MODEL_REQUIREMENTS", "PLUGIN_MANIFEST", "create_engine", "is_available"]
