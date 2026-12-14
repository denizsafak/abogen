"""CosyVoice 3 optional plugin (Apache-2.0, 9 languages, zero-shot cloning)."""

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

from .engine import (
    COSYVOICE_DEFAULT_MODEL,
    COSYVOICE_VOICES,
    CosyVoiceEngine,
    is_available,
)

PLUGIN_MANIFEST = PluginManifest(
    id="cosyvoice",
    name="CosyVoice 3",
    version="3.0.0",
    api_version="1.0",
    description="CosyVoice 3 0.5B (Apache-2.0, 9 languages, zero-shot and cross-lingual cloning)",
    author="FunAudioLLM",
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
                config={
                    "requiresAudio": True,
                    "requiresTranscript": False,
                    "maxDuration": 30,
                },
            ),
        ),
        parameters=(
            ParameterManifest(
                id="instruct",
                name="Delivery Instruction",
                description=(
                    "Optional style direction for cloned voices, for example "
                    "'speak warmly and slowly'"
                ),
                type="string",
                default="",
                group="Delivery",
            ),
        ),
        audioFormats=(AudioFormatManifest(mime="audio/wav", extension="wav"),),
    ),
    voices=COSYVOICE_VOICES,
)

MODEL_REQUIREMENTS: list[ModelManifest] = [
    ModelManifest(id="cosyvoice-3-0.5b", name="CosyVoice 3 0.5B", size="1.5GB"),
]


def create_engine(
    context: HostContext,
    model_path: Path | None,
    config: EngineConfig,
) -> Engine:
    """Create a CosyVoiceEngine instance with lazy runtime loading."""
    del context
    target = str(config.model or "").strip() if model_path is None else ""
    return CosyVoiceEngine(
        device=config.device,
        model_id=target or COSYVOICE_DEFAULT_MODEL,
        model_path=model_path,
        config=config,
    )


__all__ = [
    "MODEL_REQUIREMENTS",
    "PLUGIN_MANIFEST",
    "create_engine",
    "is_available",
]
