"""IndexTTS 2.5 optional plugin (Bilibili Model Use License Agreement, multilingual cloning)."""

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

from .engine import INDEX_VOICES, IndexTTSEngine, is_available

PLUGIN_MANIFEST = PluginManifest(
    id="index_tts",
    name="IndexTTS 2.5",
    version="2.5.0",
    api_version="1.0",
    description="Bilibili IndexTTS 2.5 (Bilibili Model Use License Agreement, multilingual voice cloning & emotion strength)",
    author="IndexTTS Team",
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
        parameters=(
            ParameterManifest(
                id="emo_text",
                name="Emotion / Style Direction",
                description="Optional text describing the target emotion or delivery style for the cloned voice.",
                type="string",
                default="",
            ),
            ParameterManifest(
                id="emotion_strength",
                name="Emotion Strength",
                description="Guidance strength for expressive delivery (0.0 to 1.0)",
                type="float",
                default=0.6,
                min=0.0,
                max=1.0,
                step=0.05,
            ),
        ),
        audioFormats=(AudioFormatManifest(mime="audio/wav", extension="wav"),),
    ),
    voices=INDEX_VOICES,
)

MODEL_REQUIREMENTS: list[ModelManifest] = [
    ModelManifest(id="indextts-2.5", name="IndexTTS 2.5", size="3.5GB"),
]


def create_engine(
    context: HostContext,
    model_path: Path | None,
    config: EngineConfig,
) -> Engine:
    """Create an IndexTTSEngine instance with lazy runtime loading."""
    del context
    resolved = model_path if model_path is not None else (Path(config.model) if config.model and Path(config.model).exists() else None)
    return IndexTTSEngine(device=config.device, model_dir=resolved)


__all__ = ["MODEL_REQUIREMENTS", "PLUGIN_MANIFEST", "create_engine", "is_available"]
