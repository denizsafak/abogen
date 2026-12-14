"""VoxCPM optional plugin (Apache-2.0, English/Chinese voice cloning)."""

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

from .engine import VOXCPM_VOICES, VoxCPMEngine, is_available

PLUGIN_MANIFEST = PluginManifest(
    id="voxcpm",
    name="VoxCPM",
    version="2.0.3",
    api_version="1.0",
    description="OpenBMB VoxCPM 2 (Apache-2.0, 48 kHz EN/ZH cloning & voice design)",
    author="OpenBMB",
    capabilities=("voice_list", "voice_cloning", "voice_design"),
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
                id="instruct",
                name="Voice Direction",
                description="Optional delivery or style direction combined with the cloned reference voice.",
                type="string",
                default="",
            ),
            ParameterManifest(
                id="cfg_value",
                name="Guidance Scale (CFG)",
                description="Conditional adherence strength (2.0 default)",
                type="float",
                default=2.0,
                min=1.0,
                max=5.0,
                step=0.2,
            ),
            ParameterManifest(
                id="inference_timesteps",
                name="Inference Steps",
                description="Latent diffusion denoising steps (10 default)",
                type="int",
                default=10,
                min=4,
                max=30,
                step=1,
            ),
        ),
        audioFormats=(AudioFormatManifest(mime="audio/wav", extension="wav"),),
    ),
    voices=VOXCPM_VOICES,
)

MODEL_REQUIREMENTS: list[ModelManifest] = [
    ModelManifest(id="voxcpm-2-q8", name="VoxCPM 2 Q8_0 (Recommended)", size="2.96GB"),
]


def create_engine(
    context: HostContext,
    model_path: Path | None,
    config: EngineConfig,
) -> Engine:
    """Create a VoxCPMEngine instance with lazy runtime loading."""
    del context
    target = str(config.model or "").strip() if model_path is None else ""
    return VoxCPMEngine(
        model_id=target or "NANI-Nithin/VoxCPM2-GGUF",
        model_path=model_path,
        device=config.device,
    )


__all__ = ["MODEL_REQUIREMENTS", "PLUGIN_MANIFEST", "create_engine", "is_available"]
