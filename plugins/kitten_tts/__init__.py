"""KittenTTS optional plugin (Apache-2.0, CPU ONNX, 8 English voices)."""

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

from .engine import KITTEN_VOICES, KittenTTSEngine, is_available

PLUGIN_MANIFEST = PluginManifest(
    id="kitten_tts",
    name="KittenTTS",
    version="0.8.0",
    api_version="1.0",
    description="Lightweight CPU-first English neural TTS (~80 MB mini ONNX)",
    author="KittenML",
    capabilities=("voice_list",),
    requires=RequirementManifest(internet=False),
    engine=EngineManifest(
        voiceSources=(
            VoiceSourceManifest(
                id="builtin",
                name="Built-in Voices",
                type="list",
                config={"voices": "See listVoices()"},
            ),
        ),
        parameters=(),
        audioFormats=(AudioFormatManifest(mime="audio/wav", extension="wav"),),
    ),
    voices=KITTEN_VOICES,
)

MODEL_REQUIREMENTS: list[ModelManifest] = [
    ModelManifest(id="kitten-tts-mini-0.8", name="KittenTTS Mini 0.8", size="80MB"),
]


def create_engine(
    context: HostContext,
    model_path: Path | None,
    config: EngineConfig,
) -> Engine:
    """Create a KittenTTSEngine instance with lazy runtime loading."""
    del context
    target = str(model_path or config.model or "").strip()
    if model_path is not None:
        return KittenTTSEngine(model_path=model_path)
    if target:
        return KittenTTSEngine(model_id=target)
    return KittenTTSEngine()


__all__ = ["MODEL_REQUIREMENTS", "PLUGIN_MANIFEST", "create_engine", "is_available"]
