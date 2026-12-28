"""TTS provider manager.

Built-in local engines are synthesized dynamically from the audio.cpp model
specs and the curated GGUF/engine catalog. User plugin directories and
configured API providers supply additional providers alongside those built-ins.

Usage:
    from abogen.tts_plugin.plugin_manager import get_plugin_manager

    manager = get_plugin_manager()
    engine = manager.create_engine("kokoro", language=Language.EN_US, device="cpu")
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from abogen.tts_plugin.engine import Engine
from abogen.tts_plugin.manifest import PluginManifest

_log = logging.getLogger("abogen.plugins")


def get_user_plugins_dir() -> Path:
    """Return the writable user-plugins directory inside abogen settings."""
    try:
        from abogen.utils import get_user_settings_dir

        return (Path(get_user_settings_dir()) / "plugins").resolve()
    except Exception:
        return (Path.home() / ".abogen" / "plugins").resolve()


def get_plugin_search_dirs(extra_dir: Optional[str] = None) -> List[tuple[Path, str]]:
    """Return ``(directory, source_kind)`` pairs searched when discovering plugins."""
    dirs: List[tuple[Path, str]] = []
    seen: set[Path] = set()

    def _add(path: Path, source: str) -> None:
        try:
            resolved = path.expanduser().resolve()
        except Exception:
            resolved = path
        if resolved in seen:
            return
        seen.add(resolved)
        dirs.append((resolved, source))

    if extra_dir is not None:
        _add(Path(extra_dir), "user")
        return dirs

    _add(get_user_plugins_dir(), "user")

    env_dirs = os.environ.get("ABOGEN_PLUGINS_DIR", "")
    for item in env_dirs.split(os.pathsep):
        if item.strip():
            _add(Path(item.strip()), "user")

    return dirs


class PluginManager:
    """Manages TTS plugins across built-in and user plugin directories."""

    def __init__(self) -> None:
        self._plugins: Dict[str, dict] = {}
        self._engines: Dict[str, Engine] = {}
        self._load_errors: List[Dict[str, str]] = []
        self._loaded = False
        self._loading = False
        self._registry: Any = None

    def _engine_registry(self) -> Any:
        if self._registry is None:
            from abogen.application.engines.audiocpp_registry import (
                get_audiocpp_engine_registry,
            )

            self._registry = get_audiocpp_engine_registry()
        return self._registry

    def _register_builtin_engines(self) -> None:
        registry = self._engine_registry()
        for plugin_id, manifest, create_engine, module in registry.builtin_entries():
            if plugin_id in self._plugins:
                continue
            self._plugins[plugin_id] = {
                "manifest": manifest,
                "create_engine": create_engine,
                "module": module,
                "model_requirements": registry.model_requirements(plugin_id),
                "source": "builtin",
                "path": None,
            }

    def discover(self, plugins_dir: Optional[str] = None) -> None:
        """Discover and load all plugins from built-in/user dirs or explicit ``plugins_dir``."""
        if self._loading:
            return
        self._loading = True
        try:
            self._discover_locked(plugins_dir)
        finally:
            self._loading = False

    def _discover_locked(self, plugins_dir: Optional[str] = None) -> None:
        from abogen.tts_plugin.loader import load_plugin_from_dir

        self._plugins.clear()
        self._engines.clear()
        self._load_errors.clear()

        if plugins_dir is None:
            self._register_builtin_engines()

        for search_path, source_kind in get_plugin_search_dirs(plugins_dir):
            if not search_path.exists() or not search_path.is_dir():
                continue

            for entry in sorted(search_path.iterdir(), key=lambda p: p.name.lower()):
                if not entry.is_dir() or not (entry / "__init__.py").exists():
                    continue
                try:
                    if source_kind == "user":
                        _log.info(
                            "Loading user plugin %s from %s (plugins are trusted local code)",
                            entry.name,
                            entry,
                        )
                    result = load_plugin_from_dir(entry)
                    if result.success and result.manifest is not None:
                        plugin_id = result.manifest.id
                        self._plugins[plugin_id] = {
                            "manifest": result.manifest,
                            "create_engine": result.create_engine,
                            "module": result.module,
                            "source": source_kind,
                            "path": str(entry.resolve()),
                        }
                    else:
                        err = result.error or "Invalid plugin manifest or entry point"
                        _log.warning("Skipped plugin %s: %s", entry.name, err)
                        self._load_errors.append(
                            {
                                "dir": str(entry),
                                "name": entry.name,
                                "source": source_kind,
                                "error": err,
                            }
                        )
                except Exception as exc:
                    _log.warning("Failed to load plugin from %s: %s", entry, exc)
                    self._load_errors.append(
                        {
                            "dir": str(entry),
                            "name": entry.name,
                            "source": source_kind,
                            "error": str(exc),
                        }
                    )

        if plugins_dir is None:
            self._discover_api_providers()

        self._loaded = True

    def _discover_api_providers(self) -> None:
        """Register enabled API TTS providers from api_providers.json."""
        try:
            from abogen.tts_plugin.api_providers import (
                ApiProviderStore,
                build_api_provider_factory,
                build_api_provider_manifest,
            )

            store = ApiProviderStore()
            for cfg in store.list_providers(enabled_only=True):
                if not cfg.base_url:
                    continue
                if cfg.id in self._plugins and self._plugins[cfg.id].get("source") == "builtin":
                    continue
                self._plugins[cfg.id] = {
                    "manifest": build_api_provider_manifest(cfg),
                    "create_engine": build_api_provider_factory(cfg),
                    "module": None,
                    "source": "api",
                    "path": str(store.path),
                    "api_config": cfg,
                }
        except Exception as exc:
            _log.warning("Failed to load API providers: %s", exc)

    def reload(self, plugins_dir: Optional[str] = None) -> None:
        """Dispose cached engines and refresh built-in and user providers."""
        self.dispose_all()
        self._loaded = False
        if plugins_dir is None:
            try:
                self._engine_registry().reload()
            except Exception:
                pass
        self.discover(plugins_dir)

    def _ensure_loaded(self) -> None:
        """Ensure plugins have been discovered."""
        if not self._loaded:
            self.discover()

    def list_plugins(self) -> List[PluginManifest]:
        """Return manifests for all loaded plugins."""
        self._ensure_loaded()
        return [info["manifest"] for info in self._plugins.values()]

    def list_load_errors(self) -> List[Dict[str, str]]:
        """Return plugin load errors recorded during the last discovery pass."""
        self._ensure_loaded()
        return list(self._load_errors)

    def get_plugin_source(self, plugin_id: str) -> str:
        """Return ``'builtin'`` or ``'user'`` for a loaded plugin."""
        info = self.get_plugin(plugin_id)
        if not info:
            return "builtin"
        return str(info.get("source") or "builtin")

    def get_plugin_path(self, plugin_id: str) -> Optional[str]:
        """Return filesystem path of a loaded plugin directory."""
        info = self.get_plugin(plugin_id)
        return str(info["path"]) if info and info.get("path") else None

    def get_plugin(self, plugin_id: str) -> Optional[dict]:
        """Get plugin info by ID."""
        self._ensure_loaded()
        return self._plugins.get(plugin_id)

    def has_plugin(self, plugin_id: str) -> bool:
        """Check if a plugin is loaded."""
        self._ensure_loaded()
        return plugin_id in self._plugins

    def create_engine(self, plugin_id: str, **kwargs: Any) -> Engine:
        """Create an engine instance for the given plugin."""
        self._ensure_loaded()

        if plugin_id not in self._plugins:
            raise KeyError(f"Plugin not found: {plugin_id}")

        plugin_info = self._plugins[plugin_id]
        create_engine_func = plugin_info["create_engine"]
        return create_engine_func(**kwargs)

    def get_or_create_engine(self, plugin_id: str, **kwargs: Any) -> Engine:
        """Get an existing engine or create a new one cached by ``plugin_id``."""
        self._ensure_loaded()

        if plugin_id in self._engines:
            return self._engines[plugin_id]

        engine = self.create_engine(plugin_id, **kwargs)
        self._engines[plugin_id] = engine
        return engine

    def dispose_all(self) -> None:
        """Dispose all cached engines."""
        for engine in self._engines.values():
            try:
                engine.dispose()
            except Exception:
                pass
        self._engines.clear()


_manager: Optional[PluginManager] = None


def get_plugin_manager() -> PluginManager:
    """Get the global PluginManager instance."""
    global _manager
    if _manager is None:
        _manager = PluginManager()
    return _manager


def reset_plugin_manager() -> None:
    """Reset the global PluginManager (for testing)."""
    global _manager
    if _manager is not None:
        _manager.dispose_all()
    _manager = None


__all__ = [
    "PluginManager",
    "get_plugin_manager",
    "get_plugin_search_dirs",
    "get_user_plugins_dir",
    "reset_plugin_manager",
]
