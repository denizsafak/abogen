"""Load and cache audio.cpp model specs for dynamic engine metadata.

Abogen ships a snapshot of the audio.cpp v0.9.9 model specs under
``abogen/resources/audiocpp_model_specs`` so the Models and Voices surfaces
work offline before any runtime or model is installed. An operator can point
``ABOGEN_AUDIOCPP_SPECS_DIR`` at a newer ``model_specs`` directory, and specs
returned by a running ``audiocpp_server`` (``GET /v1/models?include_spec=true``)
can be merged through :meth:`AudioCppSpecProvider.refresh_from_server`.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence, Tuple

from abogen.domain.audiocpp_specs import (
    AudioCppModelSpec,
    bundled_specs_dir,
    configured_spec_dirs,
    env_spec_dirs,
    load_model_specs_with_sources,
    merge_spec_payloads,
    parse_model_spec,
)

_log = logging.getLogger("abogen.audiocpp.specs")


def _invalidate_catalog_cache() -> None:
    try:
        from abogen.domain import audiocpp_catalog

        cache_clear = getattr(audiocpp_catalog.catalog_families, "cache_clear", None)
        if callable(cache_clear):
            cache_clear()
    except Exception:
        pass
    try:
        from abogen.domain import gguf_registry

        reload_fn = getattr(gguf_registry, "reload_catalog", None)
        if callable(reload_fn):
            reload_fn()
    except Exception:
        pass
    try:
        from abogen.domain import engine_manifest

        reload_fn = getattr(engine_manifest, "reload_catalog", None)
        if callable(reload_fn):
            reload_fn()
    except Exception:
        pass


class AudioCppSpecProvider:
    """In-memory cache of audio.cpp model specs keyed by ``family``."""

    def __init__(self, spec_dirs: Optional[Sequence[Path | str]] = None) -> None:
        self._explicit_dirs = (
            tuple(Path(item).expanduser() for item in spec_dirs)
            if spec_dirs is not None
            else None
        )
        self._lock = threading.RLock()
        self._specs: dict[str, AudioCppModelSpec] = {}
        self._loaded = False
        self._sources: dict[str, str] = {}
        self._revision = 0

    def _iter_dirs(self) -> Tuple[Path, ...]:
        if self._explicit_dirs is not None:
            return self._explicit_dirs
        # Lower precedence first: environment overrides replace bundled data.
        return configured_spec_dirs()

    def _load_locked(self) -> None:
        if self._loaded:
            return
        self._specs.clear()
        self._sources.clear()
        directories = self._iter_dirs()
        loaded, sources = load_model_specs_with_sources(directories)
        self._specs.update(loaded)
        self._sources.update(sources)
        self._loaded = True

    @property
    def revision(self) -> int:
        with self._lock:
            return self._revision

    def reload(self) -> None:
        with self._lock:
            self._loaded = False
            self._specs.clear()
            self._sources.clear()
            self._revision += 1
        _invalidate_catalog_cache()

    def clear_runtime_specs(self) -> None:
        """Reload file-backed specs while discarding server-provided overrides."""
        self.reload()

    def all_specs(self) -> Mapping[str, AudioCppModelSpec]:
        with self._lock:
            self._load_locked()
            return dict(self._specs)

    def get_spec(self, family: str) -> Optional[AudioCppModelSpec]:
        key = str(family or "").strip()
        if not key:
            return None
        with self._lock:
            self._load_locked()
            return self._specs.get(key)

    def spec_source(self, family: str) -> str:
        key = str(family or "").strip()
        with self._lock:
            self._load_locked()
            return self._sources.get(key, "")

    def refresh_from_payload(self, payload: Any) -> int:
        """Merge resolved specs from an already-fetched ``list_models`` payload."""
        entries: list[Any] = []
        if isinstance(payload, Mapping):
            for key in ("data", "models", "entries"):
                value = payload.get(key)
                if isinstance(value, list):
                    entries.extend(value)
                    break
            else:
                values = payload.values()
                if values and all(isinstance(item, Mapping) for item in values):
                    entries.extend(values)
        elif isinstance(payload, list):
            entries.extend(payload)
        updated = 0
        with self._lock:
            self._load_locked()
            for entry in entries:
                if not isinstance(entry, Mapping):
                    continue
                raw_spec = entry.get("spec")
                if not isinstance(raw_spec, Mapping):
                    raw_spec = entry if entry.get("family") else None
                if not isinstance(raw_spec, Mapping):
                    continue
                family = str(raw_spec.get("family") or "").strip()
                baseline = self._specs.get(family)
                merged_spec = (
                    merge_spec_payloads(raw_spec, baseline.raw)
                    if baseline is not None and baseline.raw
                    else raw_spec
                )
                parsed = parse_model_spec(merged_spec)
                if parsed is None:
                    continue
                self._specs[parsed.family] = parsed
                self._sources[parsed.family] = "server"
                updated += 1
        if updated:
            self._revision += 1
            _invalidate_catalog_cache()
            _log.info("Merged %d audio.cpp model spec(s) from the runtime server.", updated)
        return updated

    def refresh_from_server(self, client: Any) -> int:
        """Merge resolved specs returned by an audio.cpp server response."""
        try:
            payload = client.list_models(
                include_params=True,
                include_session_params=True,
                include_session_options=True,
                include_spec=True,
            )
        except TypeError:
            payload = client.list_models()
        return self.refresh_from_payload(payload)


_provider: Optional[AudioCppSpecProvider] = None
_provider_env: Optional[Tuple[str, ...]] = None
_provider_lock = threading.RLock()


def get_audiocpp_spec_provider() -> AudioCppSpecProvider:
    global _provider, _provider_env
    current_env = tuple(str(item) for item in env_spec_dirs())
    with _provider_lock:
        if _provider is None or _provider_env != current_env:
            _provider = AudioCppSpecProvider()
            _provider_env = current_env
        return _provider


def reset_audiocpp_spec_provider() -> None:
    global _provider, _provider_env
    with _provider_lock:
        _provider = None
        _provider_env = None


__all__ = [
    "AudioCppSpecProvider",
    "bundled_specs_dir",
    "get_audiocpp_spec_provider",
    "reset_audiocpp_spec_provider",
]
