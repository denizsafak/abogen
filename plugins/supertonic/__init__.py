"""SuperTonic TTS Plugin for the TTS Plugin Architecture.

This plugin provides a SuperTonic-based TTS engine that implements the
Plugin API contract. It wraps the existing SuperTonic backend in the
new Engine/EngineSession architecture.

Exports:
    - PLUGIN_MANIFEST: PluginManifest
    - MODEL_REQUIREMENTS: list[ModelManifest]
    - create_engine: Factory function
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from abogen.tts_plugin.engine import Engine
from abogen.tts_plugin.host_context import HostContext
from abogen.tts_plugin.manifest import (
    AudioFormatManifest,
    EngineManifest,
    ModelManifest,
    ParameterManifest,
    PluginManifest,
    RequirementManifest,
    VoiceManifest,
    VoiceSourceManifest,
)
from abogen.tts_plugin.types import EngineConfig

from .engine import SuperTonicEngine


def _load_supertonic_pipeline(language: Any = None) -> Any:
    """Lazy-load Supertonic 3 dependencies and create native 44.1 kHz pipeline."""
    from abogen.offline_mode import is_offline_mode
    from plugins.supertonic.pipeline import (
        SUPERTONIC_DEFAULT_STEPS,
        SUPERTONIC_NATIVE_SAMPLE_RATE,
        SupertonicPipeline,
    )

    return SupertonicPipeline(
        language=language,
        sample_rate=SUPERTONIC_NATIVE_SAMPLE_RATE,
        auto_download=not is_offline_mode(),
        total_steps=SUPERTONIC_DEFAULT_STEPS,
    )


PLUGIN_MANIFEST = PluginManifest(
    id="supertonic",
    name="SuperTonic",
    version="3.0.0",
    api_version="1.0",
    description="Supertonic 3 multilingual ONNX TTS (44.1 kHz, 31 languages, offline)",
    author="SuperTonic Team",
    capabilities=("voice_list",),
    requires=RequirementManifest(
        internet=False,
    ),
    engine=EngineManifest(
        voiceSources=(
            VoiceSourceManifest(
                id="builtin",
                name="Built-in Voices",
                type="list",
                config={"voices": "See listVoices()"},
            ),
        ),
        parameters=(
            ParameterManifest(
                id="speed",
                name="Speed",
                description="Speech speed multiplier (recommended 0.9 to 1.5)",
                type="float",
                default=1.05,
                min=0.7,
                max=2.0,
                step=0.05,
            ),
            ParameterManifest(
                id="total_steps",
                name="Quality Steps",
                description="Denoising steps (higher = better quality, slower; 8 recommended)",
                type="int",
                default=8,
                min=2,
                max=15,
                step=1,
            ),
        ),
        audioFormats=(
            AudioFormatManifest(mime="audio/wav", extension="wav"),
        ),
    ),
    voices=(
        VoiceManifest(id="M1", name="Male 1", tags=("male", "multilingual")),
        VoiceManifest(id="M2", name="Male 2", tags=("male", "multilingual")),
        VoiceManifest(id="M3", name="Male 3", tags=("male", "multilingual")),
        VoiceManifest(id="M4", name="Male 4", tags=("male", "multilingual")),
        VoiceManifest(id="M5", name="Male 5", tags=("male", "multilingual")),
        VoiceManifest(id="F1", name="Female 1", tags=("female", "multilingual")),
        VoiceManifest(id="F2", name="Female 2", tags=("female", "multilingual")),
        VoiceManifest(id="F3", name="Female 3", tags=("female", "multilingual")),
        VoiceManifest(id="F4", name="Female 4", tags=("female", "multilingual")),
        VoiceManifest(id="F5", name="Female 5", tags=("female", "multilingual")),
    ),
)

MODEL_REQUIREMENTS: list[ModelManifest] = []


def create_engine(
    context: HostContext,
    model_path: Path | None,
    config: EngineConfig,
) -> Engine:
    """Create a SuperTonic engine instance.

    This function is the plugin entry point. It must be atomic:
    succeed fully or raise EngineError and clean up.

    Args:
        context: Host services (config dir, logger, http client).
        model_path: Resolved model path, or None for default.
        config: Engine initialization settings (device, etc.).

    Returns:
        A fully initialized SuperTonicEngine instance.

    Raises:
        EngineError: On failure. Cleans up partially created resources.
    """
    try:
        pipeline = _load_supertonic_pipeline(language=config.language)
        engine = SuperTonicEngine(pipeline)
        return engine
    except Exception as e:
        from abogen.tts_plugin.errors import EngineError as EngineErrorClass
        raise EngineErrorClass(f"Failed to create SuperTonic engine: {e}") from e
