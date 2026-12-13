"""Kyutai Pocket TTS optional plugin (MIT code / CC-BY-4.0 weights, CPU-first + cloning)."""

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

from .engine import POCKET_VOICES, PocketTTSEngine, is_available

PLUGIN_MANIFEST = PluginManifest(
    id="pocket_tts",
    name="Pocket TTS",
    version="4.0.1",
    api_version="1.0",
    description="Kyutai 100M CPU-first TTS with 6x+ realtime synthesis and zero-shot voice cloning",
    author="Kyutai",
    capabilities=("voice_list", "voice_cloning"),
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
        parameters=(
            ParameterManifest(
                id="lsd_decode_steps",
                name="Decode Steps",
                description="Flow matching decode steps (1 to 10; higher refines texture at slight CPU cost)",
                type="int",
                default=1,
                min=1,
                max=10,
                step=1,
            ),
            ParameterManifest(
                id="temperature",
                name="Sampling Temperature",
                description="Speech naturalness & variation (0.7 default)",
                type="float",
                default=0.7,
                min=0.1,
                max=1.5,
                step=0.05,
            ),
        ),
        audioFormats=(AudioFormatManifest(mime="audio/wav", extension="wav"),),
    ),
    voices=POCKET_VOICES,
)

MODEL_REQUIREMENTS: list[ModelManifest] = [
    ModelManifest(id="pocket-tts-b6369a24", name="Pocket TTS 100M", size="236MB"),
]


def create_engine(
    context: HostContext,
    model_path: Path | None,
    config: EngineConfig,
) -> Engine:
    """Create a PocketTTSEngine instance with lazy runtime loading."""
    del context
    target = str(config.variant_id or "").strip()
    if not target and model_path is None:
        target = str(config.model or "").strip()
    return PocketTTSEngine(variant=target or "b6369a24", model_path=model_path)


__all__ = ["MODEL_REQUIREMENTS", "PLUGIN_MANIFEST", "create_engine", "is_available"]
