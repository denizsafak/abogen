"""Kokoro TTS Plugin for the TTS Plugin Architecture.

This plugin provides a Kokoro-based TTS engine that implements the
Plugin API contract. It wraps the existing Kokoro backend in the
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

from .engine import KokoroEngine


def _apply_host_spacy_fallback() -> None:
    """Resolve host-installed spaCy models inside the isolated Kokoro runtime."""
    import json
    import os

    raw = os.environ.get("ABOGEN_HOST_SPACY_MODELS", "").strip()
    if not raw:
        return
    try:
        mapping = json.loads(raw)
    except Exception:
        return
    if not isinstance(mapping, dict) or not mapping:
        return
    host_models = {
        str(k): str(v)
        for k, v in mapping.items()
        if isinstance(k, str) and isinstance(v, str) and Path(v).is_dir()
    }
    if not host_models:
        return

    try:
        import spacy
        import spacy.util as spacy_util
    except Exception:
        return

    if getattr(spacy.load, "_abogen_host_spacy_patched", False):
        return

    orig_is_package = spacy_util.is_package
    orig_load = spacy.load

    def _is_package(name: str, *args: Any, **kwargs: Any) -> bool:
        if orig_is_package(name, *args, **kwargs):
            return True
        return isinstance(name, str) and name in host_models

    def _load(name: Any, *args: Any, **kwargs: Any) -> Any:
        if (
            isinstance(name, str)
            and name in host_models
            and not orig_is_package(name)
        ):
            return orig_load(host_models[name], *args, **kwargs)
        return orig_load(name, *args, **kwargs)

    _load._abogen_host_spacy_patched = True  # type: ignore[attr-defined]
    spacy_util.is_package = _is_package  # type: ignore[assignment]
    spacy.load = _load  # type: ignore[assignment]


def _load_kpipeline() -> Any:
    """Lazy-load Kokoro dependencies."""
    # Transformers 5.x moved AlbertModel out of top-level imports.
    # Monkey-patch before kokoro imports it.
    import transformers
    if not hasattr(transformers, "AlbertModel"):
        from transformers.models.albert import AlbertModel as _AlbertModel
        transformers.AlbertModel = _AlbertModel

    # Allow Kokoro's isolated venv to load host-installed spaCy models without
    # crossing Strict Offline Mode to the network.
    _apply_host_spacy_fallback()

    # misaki's English G2P calls spacy.cli.download directly when the model is
    # missing. Guard that path when the user enabled Strict Offline Mode.
    from abogen.offline_mode import block_spacy_downloads, is_offline_mode

    if is_offline_mode():
        block_spacy_downloads()

    from kokoro import KPipeline  # type: ignore[import-not-found]
    return KPipeline


PLUGIN_MANIFEST = PluginManifest(
    id="kokoro",
    name="Kokoro",
    version="0.9.4",
    api_version="1.0",
    description="Kokoro TTS engine - high quality multilingual text-to-speech",
    author="Kokoro Team",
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
        # Speed is the one global setting; the engine clamps it to 0.5-2.0.
        parameters=(),
        audioFormats=(
            AudioFormatManifest(mime="audio/wav", extension="wav"),
        ),
    ),
    voices=(
        VoiceManifest(id="af_alloy", name="Alloy", tags=("en", "female")),
        VoiceManifest(id="af_aoede", name="Aoede", tags=("en", "female")),
        VoiceManifest(id="af_bella", name="Bella", tags=("en", "female")),
        VoiceManifest(id="af_heart", name="Heart", tags=("en", "female")),
        VoiceManifest(id="af_jessica", name="Jessica", tags=("en", "female")),
        VoiceManifest(id="af_kore", name="Kore", tags=("en", "female")),
        VoiceManifest(id="af_nicole", name="Nicole", tags=("en", "female")),
        VoiceManifest(id="af_nova", name="Nova", tags=("en", "female")),
        VoiceManifest(id="af_river", name="River", tags=("en", "female")),
        VoiceManifest(id="af_sarah", name="Sarah", tags=("en", "female")),
        VoiceManifest(id="af_sky", name="Sky", tags=("en", "female")),
        VoiceManifest(id="am_adam", name="Adam", tags=("en", "male")),
        VoiceManifest(id="am_echo", name="Echo", tags=("en", "male")),
        VoiceManifest(id="am_eric", name="Eric", tags=("en", "male")),
        VoiceManifest(id="am_fenrir", name="Fenrir", tags=("en", "male")),
        VoiceManifest(id="am_liam", name="Liam", tags=("en", "male")),
        VoiceManifest(id="am_michael", name="Michael", tags=("en", "male")),
        VoiceManifest(id="am_onyx", name="Onyx", tags=("en", "male")),
        VoiceManifest(id="am_puck", name="Puck", tags=("en", "male")),
        VoiceManifest(id="am_santa", name="Santa", tags=("en", "male")),
        VoiceManifest(id="bf_alice", name="Alice", tags=("en", "female")),
        VoiceManifest(id="bf_emma", name="Emma", tags=("en", "female")),
        VoiceManifest(id="bf_isabella", name="Isabella", tags=("en", "female")),
        VoiceManifest(id="bf_lily", name="Lily", tags=("en", "female")),
        VoiceManifest(id="bm_daniel", name="Daniel", tags=("en", "male")),
        VoiceManifest(id="bm_fable", name="Fable", tags=("en", "male")),
        VoiceManifest(id="bm_george", name="George", tags=("en", "male")),
        VoiceManifest(id="bm_lewis", name="Lewis", tags=("en", "male")),
        VoiceManifest(id="ef_dora", name="Dora", tags=("es", "female")),
        VoiceManifest(id="em_alex", name="Alex", tags=("es", "male")),
        VoiceManifest(id="em_santa", name="Santa", tags=("es", "male")),
        VoiceManifest(id="ff_siwis", name="Siwis", tags=("fr", "female")),
        VoiceManifest(id="hf_alpha", name="Alpha", tags=("hi", "female")),
        VoiceManifest(id="hf_beta", name="Beta", tags=("hi", "female")),
        VoiceManifest(id="hm_omega", name="Omega", tags=("hi", "male")),
        VoiceManifest(id="hm_psi", name="Psi", tags=("hi", "male")),
        VoiceManifest(id="if_sara", name="Sara", tags=("it", "female")),
        VoiceManifest(id="im_nicola", name="Nicola", tags=("it", "male")),
        VoiceManifest(id="jf_alpha", name="Alpha", tags=("ja", "female")),
        VoiceManifest(id="jf_gongitsune", name="Gongitsune", tags=("ja", "female")),
        VoiceManifest(id="jf_nezumi", name="Nezumi", tags=("ja", "female")),
        VoiceManifest(id="jf_tebukuro", name="Tebukuro", tags=("ja", "female")),
        VoiceManifest(id="jm_kumo", name="Kumo", tags=("ja", "male")),
        VoiceManifest(id="pf_dora", name="Dora", tags=("pt", "female")),
        VoiceManifest(id="pm_alex", name="Alex", tags=("pt", "male")),
        VoiceManifest(id="pm_santa", name="Santa", tags=("pt", "male")),
        VoiceManifest(id="zf_xiaobei", name="Xiaobei", tags=("zh", "female")),
        VoiceManifest(id="zf_xiaoni", name="Xiaoni", tags=("zh", "female")),
        VoiceManifest(id="zf_xiaoxiao", name="Xiaoxiao", tags=("zh", "female")),
        VoiceManifest(id="zf_xiaoyi", name="Xiaoyi", tags=("zh", "female")),
        VoiceManifest(id="zm_yunjian", name="Yunjian", tags=("zh", "male")),
        VoiceManifest(id="zm_yunxi", name="Yunxi", tags=("zh", "male")),
        VoiceManifest(id="zm_yunxia", name="Yunxia", tags=("zh", "female")),
        VoiceManifest(id="zm_yunyang", name="Yunyang", tags=("zh", "male")),
    ),
)

MODEL_REQUIREMENTS: list[ModelManifest] = []


def create_engine(
    context: HostContext,
    model_path: Path | None,
    config: EngineConfig,
) -> Engine:
    """Create a Kokoro engine instance.

    This function is the plugin entry point. It must be atomic:
    succeed fully or raise EngineError and clean up.

    Args:
        context: Host services (config dir, logger, http client).
        model_path: Resolved model path, or None for default.
        config: Engine initialization settings (device, etc.).

    Returns:
        A fully initialized KokoroEngine instance.

    Raises:
        EngineError: On failure. Cleans up partially created resources.
    """
    try:
        KPipeline = _load_kpipeline()
        from plugins.kokoro.engine import engine_language

        # Determine repo_id from model_path or use default
        repo_id = "hexgrad/Kokoro-82M"
        local_dir: Path | None = None
        if model_path is not None:
            candidate = Path(model_path).expanduser()
            if candidate.is_dir() and (candidate / "config.json").is_file():
                local_dir = candidate
            else:
                repo_id = str(model_path)

        if local_dir is None and repo_id == "hexgrad/Kokoro-82M":
            # Upstream KPipeline (kokoro 0.9.4) has no revision
            # parameter and resolves the mutable main branch. Fetch
            # the pinned revision first so the cache-first HF tracker
            # serves those exact files to KPipeline's own downloads.
            try:
                from huggingface_hub import hf_hub_download

                from abogen.domain.model_paths import (
                    KOKORO_REPO_REVISION,
                    resolve_hf_hub_cache,
                )

                hub_cache = str(resolve_hf_hub_cache())
                for _fname in ("config.json", "kokoro-v1_0.pth"):
                    hf_hub_download(
                        repo_id=repo_id,
                        filename=_fname,
                        revision=KOKORO_REPO_REVISION,
                        cache_dir=hub_cache,
                    )
            except Exception:
                pass  # KPipeline below surfaces the real load error

        kokoro_code = engine_language(config.language)
        if local_dir is not None:
            from kokoro import KModel  # type: ignore[import-not-found]

            voices_dir = local_dir / "voices"

            class _LocalVoicePipeline(KPipeline):
                """KPipeline that reads weights and voices from the install path."""

                def load_single_voice(self, voice: str):
                    if not str(voice).endswith(".pt"):
                        candidate = voices_dir / f"{voice}.pt"
                        if candidate.is_file():
                            voice = str(candidate)
                    return super().load_single_voice(voice)

            model = KModel(
                config=str(local_dir / "config.json"),
                model=str(local_dir / "kokoro-v1_0.pth"),
            )
            # KPipeline.__init__ keeps a pre-built KModel where it was created,
            # and KModel always loads on the CPU. Move the weights before the
            # pipeline is built so GPU inference and batching actually engage
            # on the normal ModelStore install path.
            device = str(config.device or "").strip()
            if device and hasattr(model, "to"):
                model = model.to(device)
                model.eval()
            pipeline = _LocalVoicePipeline(
                lang_code=kokoro_code,
                repo_id="hexgrad/Kokoro-82M",
                model=model,
                device=config.device,
            )
        else:
            pipeline = KPipeline(
                lang_code=kokoro_code,
                repo_id=repo_id,
                device=config.device,
            )

        engine = KokoroEngine(pipeline)
        return engine
    except Exception as e:
        from abogen.tts_plugin.errors import EngineError as EngineErrorClass
        raise EngineErrorClass(f"Failed to create Kokoro engine: {e}") from e
