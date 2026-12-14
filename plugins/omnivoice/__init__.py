"""OmniVoice Local optional plugin (Apache-2.0 code / CC-BY-NC-4.0 weights)."""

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

from .engine import OMNIVOICE_VOICES, OmniVoiceEngine, is_available

PLUGIN_MANIFEST = PluginManifest(
    id="omnivoice",
    name="OmniVoice Local",
    version="0.2.1",
    api_version="1.0",
    description="k2-fsa 0.6B 600+ language zero-shot cloning & voice design (Non-Commercial CC-BY-NC weights)",
    author="k2-fsa / Next-gen Kaldi",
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
        parameters=(
            ParameterManifest(
                id="num_step",
                name="Sampling Steps",
                description="Diffusion generation steps (higher improves acoustic clarity; 32 default)",
                type="int",
                default=32,
                min=8,
                max=64,
                step=4,
            ),
            ParameterManifest(
                id="guidance_scale",
                name="Guidance Scale",
                description="Classifier-free guidance strength (higher follows prompt more tightly)",
                type="float",
                default=2.0,
                min=0.5,
                max=5.0,
                step=0.1,
            ),
            ParameterManifest(
                id="t_shift",
                name="Time Shift",
                description="Diffusion noise schedule shift (0.1 default)",
                type="float",
                default=0.1,
                min=0.05,
                max=1.0,
                step=0.05,
            ),
            ParameterManifest(
                id="denoise",
                name="Reference Denoise",
                description="Denoise reference audio prompts automatically during voice cloning",
                type="boolean",
                default=True,
            ),
        ),
        audioFormats=(AudioFormatManifest(mime="audio/wav", extension="wav"),),
    ),
    voices=OMNIVOICE_VOICES,
)

MODEL_REQUIREMENTS: list[ModelManifest] = [
    ModelManifest(id="omnivoice-0.6b", name="OmniVoice 0.6B", size="3.3GB"),
]


def create_engine(
    context: HostContext,
    model_path: Path | None,
    config: EngineConfig,
) -> Engine:
    """Create an OmniVoiceEngine instance pinned to ``config.device``."""
    del context
    target = str(config.model or "").strip() if model_path is None else ""
    return OmniVoiceEngine(
        device=config.device,
        model_id=target or "k2-fsa/OmniVoice",
        model_path=model_path,
    )


__all__ = ["MODEL_REQUIREMENTS", "PLUGIN_MANIFEST", "create_engine", "is_available"]
