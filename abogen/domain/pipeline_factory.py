"""Pipeline creation, caching and lifecycle management.

Provides a unified interface for creating and managing TTS pipelines
across all UI layers (WebUI, PyQt, CLI).

Language handling: the engine owns the mapping between Language enum
and its internal format. Callers pass Language enum; the engine
converts internally. No engine-specific codes leak outside the engine.
"""

from __future__ import annotations

import contextlib
import logging
from typing import Any, Dict

from abogen.domain.device import select_device
from abogen.domain.enums import Language
from abogen.tts_plugin.utils import create_pipeline, is_plugin_registered

_log = logging.getLogger("abogen.pipeline.pool")


def _application_module(name: str) -> Any:
    """Import an application-layer module without a domain -> app import.

    The architecture keeps ``domain`` independent of ``application`` at the
    module level. The pipeline pool only needs the residency layer when a job
    actually starts, so the dependency is resolved at call time.
    """
    import importlib

    return importlib.import_module(f"abogen.application.{name}")


def resolve_device(use_gpu: bool) -> str:
    """Determine compute device from job and global config flags."""
    from abogen.utils import load_config

    cfg = load_config()
    if use_gpu and cfg.get("use_gpu", True):
        return select_device()
    return "cpu"


def create_pipeline_for_job(
    provider: str,
    language: Language,
    use_gpu: bool,
    *,
    model: str | None = None,
) -> Any:
    """Create a TTS pipeline with proper device selection.

    Args:
        provider: TTS provider name (e.g., "kokoro", "supertonic", or an API/user plugin).
        language: Language enum (app-layer type, not engine-specific).
        use_gpu: Whether GPU acceleration is requested.
        model: Optional model ID for multi-model providers.
    """
    provider = str(provider or "kokoro").strip().lower() or "kokoro"
    if not is_plugin_registered(provider):
        provider = "kokoro"

    if provider == "supertonic":
        if model:
            return create_pipeline(
                "supertonic",
                language=language,
                device=resolve_device(use_gpu),
                model=model,
            )
        if not use_gpu:
            return create_pipeline("supertonic", language=language, device="cpu")
        return create_pipeline("supertonic", language=language)

    device = resolve_device(use_gpu)
    if model:
        return create_pipeline(provider, language=language, device=device, model=model)
    return create_pipeline(provider, language=language, device=device)


def dispose_pipelines(pipelines: Dict[str, Any]) -> None:
    """Dispose all pipelines in a dict and clear it."""
    for p in pipelines.values():
        try:
            p.dispose()
        except Exception:
            pass
    pipelines.clear()


class PipelinePool:
    """Cache and manage TTS pipelines by provider.

    Usage::

        pool = PipelinePool()
        backend = pool.get("kokoro", Language.EN_US, use_gpu=True)
        # ... use backend ...
        pool.dispose_all()
    """

    def __init__(self) -> None:
        self._pipelines: Dict[str, Any] = {}
        # Residency-backed pipelines hold a lease that is released (not
        # disposed) at the end of the job, keeping the warm model usable.
        self._leases: Dict[str, Any] = {}

    def _create_resident_pipeline(
        self,
        provider: str,
        language: Language,
        use_gpu: bool,
        *,
        model: str | None,
        request: Any,
        cache_key: str,
        voice: str = "",
    ) -> Any:
        """Share the residency-managed warm worker for a conversion job."""
        from abogen.domain.engine_manifest import get_engine
        from abogen.tts_plugin.utils import Pipeline

        resolve_variant_for_voice = _application_module(
            "engines.selection"
        ).resolve_variant_for_voice
        get_residency_manager = _application_module(
            "engines.residency"
        ).get_residency_manager
        get_audiocpp_manager = _application_module(
            "engines.audiocpp_manager"
        ).get_audiocpp_manager

        engine_manifest = get_engine(provider)
        if engine_manifest is None:
            raise RuntimeError("not a manifest engine")
        if not get_audiocpp_manager().status(provider).installed:
            raise RuntimeError("audio.cpp runtime is not installed")

        effective_voice = str(
            voice or (getattr(request, "voice", "") if request is not None else "") or ""
        )
        selection = resolve_variant_for_voice(
            provider, effective_voice, model or "", language=language
        )
        device = resolve_device(use_gpu)
        language_value = language.value if hasattr(language, "value") else str(language)
        stack = contextlib.ExitStack()
        try:
            loaded = stack.enter_context(
                get_residency_manager().acquire(
                    provider,
                    selection.variant.id,
                    selection.path,
                    selection.capability,
                    device,
                    priority="job",
                    language=language_value,
                    timeout=300.0,
                )
            )
        except Exception:
            stack.close()
            raise
        if loaded is None:
            stack.close()
            raise RuntimeError("the model could not be loaded")
        self._leases[cache_key] = stack
        return Pipeline(loaded)

    def _create_pipeline(
        self,
        provider: str,
        language: Language,
        use_gpu: bool,
        *,
        model: str | None,
        request: Any,
        cache_key: str,
        voice: str = "",
    ) -> Any:
        try:
            return self._create_resident_pipeline(
                provider,
                language,
                use_gpu,
                model=model,
                request=request,
                cache_key=cache_key,
                voice=voice,
            )
        except Exception as exc:
            # Engines without an isolated runtime, and a residency that cannot
            # admit the model, keep the classic per-job pipeline path.
            _log.debug("Residency unavailable for %s: %s", provider, exc)
        if model:
            return create_pipeline_for_job(provider, language, use_gpu, model=model)
        return create_pipeline_for_job(provider, language, use_gpu)

    def get(
        self,
        provider: str,
        language: Language,
        use_gpu: bool,
        *,
        model: str | None = None,
        voice: str = "",
        request: Any = None,
        events: Any = None,
    ) -> Any:
        """Get or create a cached pipeline for the given provider.

        Args:
            provider: TTS provider name (e.g., "kokoro", "supertonic", or API/user plugin).
            language: Language enum (app-layer type).
            use_gpu: Whether GPU acceleration is requested.
            model: Optional model ID for multi-model providers.
            voice: Optional voice spec for capability-aware variant caching.
            request: ConversionRequest for voice cache initialization.
            events: ConversionEvents for logging during cache init.
        """
        provider = str(provider or "kokoro").strip().lower() or "kokoro"
        if not is_plugin_registered(provider):
            provider = "kokoro"

        effective_voice = str(
            voice or (getattr(request, "voice", "") if request is not None else "") or ""
        ).strip()
        cap_tag = ""
        low_voice = effective_voice.lower()
        if low_voice.startswith("clone:"):
            cap_tag = "clone"
        elif low_voice.startswith("design:"):
            cap_tag = "design"
        elif "(" in low_voice or "+" in low_voice:
            cap_tag = "blend"
        lang_key = str(getattr(language, "value", language) or "").strip().lower()
        dev_key = "gpu" if use_gpu else "cpu"
        cache_key = f"{provider}::{model or ''}::{cap_tag}::{lang_key}::{dev_key}"
        existing = self._pipelines.get(cache_key)
        if existing is not None:
            return existing

        pipeline = self._create_pipeline(
            provider,
            language,
            use_gpu,
            model=model,
            request=request,
            cache_key=cache_key,
            voice=effective_voice,
        )
        self._pipelines[cache_key] = pipeline
        return pipeline

    def cancel_all(self) -> None:
        """Best-effort abort of any active synthesis on cached pipelines."""
        for pipeline in list(self._pipelines.values()):
            cancel_fn = getattr(pipeline, "cancel", None)
            if callable(cancel_fn):
                try:
                    cancel_fn()
                except Exception:
                    pass

    def dispose_all(self) -> None:
        """Release leases and dispose pipelines that are not residency-managed."""
        owned = {
            key: pipeline
            for key, pipeline in self._pipelines.items()
            if key not in self._leases
        }
        dispose_pipelines(owned)
        self._pipelines.clear()
        for stack in list(self._leases.values()):
            try:
                stack.close()
            except Exception:
                pass
        self._leases.clear()
