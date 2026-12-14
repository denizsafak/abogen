"""Breeze-TTS-2 Local optional plugin (Apache-2.0 audio.cpp runtime / Non-Commercial v1.1 weights)."""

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

from .engine import BreezeTTS2Engine, is_available

PLUGIN_MANIFEST = PluginManifest(
    id="breeze_tts_2",
    name="Breeze-TTS-2 Local",
    version="2.0.0",
    api_version="1.0",
    description=(
        "Expressive EN/ZH speech, voice cloning, voice design and voice direction "
        "through the bundled audio.cpp runtime (Research & Non-Commercial weights)"
    ),
    author="BreezeBlue / Resonia",
    capabilities=("voice_cloning", "voice_design"),
    requires=RequirementManifest(internet=False),
    engine=EngineManifest(
        voiceSources=(
            VoiceSourceManifest(
                id="clone",
                name="Cloned Voices",
                type="clone",
                config={
                    "requiresAudio": True,
                    "requiresTranscript": True,
                    "maxDuration": 30,
                },
            ),
        ),
        parameters=(
            ParameterManifest(
                id="instruct",
                name="Voice Direction",
                description=(
                    "Style or delivery instruction, for example 'warm, close "
                    "microphone, slow pace'. Works alone for voice design and "
                    "alongside a reference clip for voice direction."
                ),
                type="string",
                default="",
                group="Delivery",
            ),
            ParameterManifest(
                id="guidance_scale",
                name="Guidance Scale",
                description=(
                    "Prompt adherence strength (1.0 default for voice design and "
                    "cloning; higher values increase prompt strength but can add "
                    "artifacts)"
                ),
                type="float",
                default=1.0,
                min=0.5,
                max=4.0,
                step=0.1,
                group="Sampling",
            ),
            ParameterManifest(
                id="temperature",
                name="Sampling Temperature",
                description="Speech variation vs stability (0.9 default)",
                type="float",
                default=0.9,
                min=0.1,
                max=2.0,
                step=0.05,
                group="Sampling",
            ),
            ParameterManifest(
                id="seed",
                name="Seed",
                description="Fixed sampling seed for repeatable takes (0 default)",
                type="int",
                default=0,
                min=0,
                max=4294967295,
                group="Sampling",
            ),
        ),
        audioFormats=(AudioFormatManifest(mime="audio/wav", extension="wav"),),
    ),
    voices=(),
)

MODEL_REQUIREMENTS: list[ModelManifest] = [
    ModelManifest(id="breeze-tts-2", name="Breeze-TTS-2", size="9.5GB"),
]


def create_engine(
    context: HostContext,
    model_path: Path | None,
    config: EngineConfig,
) -> Engine:
    """Create a BreezeTTS2Engine instance with a lazily started server runtime."""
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
