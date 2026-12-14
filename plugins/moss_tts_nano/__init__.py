"""MOSS-TTS-Nano optional plugin (Apache-2.0, 20 languages, fast cloning)."""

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

from .engine import (
    MOSS_NANO_DEFAULT_MODEL,
    MOSS_NANO_VOICES,
    MossTTSNanoEngine,
    is_available,
)

PLUGIN_MANIFEST = PluginManifest(
    id="moss_tts_nano",
    name="MOSS-TTS-Nano",
    version="1.0.0",
    api_version="1.0",
    description="MOSS-TTS-Nano 100M (Apache-2.0, 20 languages, 48 kHz fast cloning)",
    author="OpenMOSS Team",
    capabilities=("voice_list", "voice_cloning"),
    requires=RequirementManifest(internet=False),
    engine=EngineManifest(
        voiceSources=(
            VoiceSourceManifest(
                id="builtin",
                name="Built-in Voice",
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
        parameters=(),
        audioFormats=(AudioFormatManifest(mime="audio/wav", extension="wav"),),
    ),
    voices=MOSS_NANO_VOICES,
)

MODEL_REQUIREMENTS: list[ModelManifest] = [
    ModelManifest(id="moss-tts-nano-100m", name="MOSS-TTS-Nano 100M", size="400MB"),
]


def create_engine(
    context: HostContext,
    model_path: Path | None,
    config: EngineConfig,
) -> Engine:
    """Create a MossTTSNanoEngine instance with lazy runtime loading."""
    del context
    target = str(config.model or "").strip() if model_path is None else ""
    return MossTTSNanoEngine(
        model_id=target or MOSS_NANO_DEFAULT_MODEL,
        model_path=model_path,
        config=config,
    )


__all__ = [
    "MODEL_REQUIREMENTS",
    "PLUGIN_MANIFEST",
    "create_engine",
    "is_available",
]
