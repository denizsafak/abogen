"""Chatterbox optional plugin (MIT license + PerTh neural watermark)."""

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

from .engine import CHATTERBOX_VOICES, ChatterboxEngine, is_available

PLUGIN_MANIFEST = PluginManifest(
    id="chatterbox",
    name="Chatterbox",
    version="0.1.7",
    api_version="1.0",
    description="Resemble AI Chatterbox TTS (MIT, PerTh watermarked, cloning & paralinguistic tags)",
    author="Resemble AI",
    capabilities=("voice_list", "voice_cloning"),
    requires=RequirementManifest(internet=False),
    engine=EngineManifest(
        voiceSources=(
            VoiceSourceManifest(
                id="builtin",
                name="Default Voice",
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
        parameters=(
            ParameterManifest(
                id="exaggeration",
                name="Emotion Exaggeration",
                description="Expressiveness intensity (0.0 to 1.5; default 0.5, non-turbo models)",
                type="float",
                default=0.5,
                min=0.0,
                max=1.5,
                step=0.05,
            ),
            ParameterManifest(
                id="cfg_weight",
                name="Guidance / Pacing Weight",
                description="Guidance adherence (set near 0.0 for cross-language cloning; default 0.5)",
                type="float",
                default=0.5,
                min=0.0,
                max=1.0,
                step=0.05,
            ),
            ParameterManifest(
                id="temperature",
                name="Sampling Temperature",
                description="Speech variation vs stability (0.8 default)",
                type="float",
                default=0.8,
                min=0.2,
                max=1.5,
                step=0.05,
            ),
        ),
        audioFormats=(AudioFormatManifest(mime="audio/wav", extension="wav"),),
    ),
    voices=CHATTERBOX_VOICES,
)

MODEL_REQUIREMENTS: list[ModelManifest] = [
    ModelManifest(id="chatterbox-turbo", name="Chatterbox Turbo 350M", size="1.5GB"),
]


def create_engine(
    context: HostContext,
    model_path: Path | None,
    config: EngineConfig,
) -> Engine:
    """Create a ChatterboxEngine with the selected variant and local weights."""
    del context
    variant = str(config.variant_id or "").strip()
    if not variant and model_path is None:
        # Older callers pass the repository id as the model when no variant is
        # set. A local weights path always means the engine's default variant.
        variant = str(config.model or "").strip()
    return ChatterboxEngine(
        device=config.device,
        variant=variant or "chatterbox-turbo",
        model_path=model_path,
    )


__all__ = ["MODEL_REQUIREMENTS", "PLUGIN_MANIFEST", "create_engine", "is_available"]
