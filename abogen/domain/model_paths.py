"""Unified model, storage and runtime path resolution for every host."""

from __future__ import annotations

import copy
import json
import os
import shutil
import stat
import tempfile
import threading
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from abogen.domain.path_utils import (
    dedupe_paths,
    is_path_within,
    is_path_within_any,
    resolve_settings_dir as _resolve_settings_dir,
)


def _user_home_dir() -> Path:
    home = os.environ.get("HOME")
    if home:
        return Path(home).expanduser()
    return Path.home()


def _dedupe_paths(paths: Iterable[Path]) -> List[Path]:
    return dedupe_paths(paths)


def resolve_settings_dir() -> Path:
    """Return Abogen's settings directory without importing app dependencies."""
    return _resolve_settings_dir()


def _cache_data_dir() -> Path:
    """Return a cache/data root for models, never a settings/config folder."""
    try:
        from platformdirs import user_cache_dir

        return Path(user_cache_dir("abogen", appauthor=False, ensure_exists=True))
    except Exception:
        xdg_cache = os.environ.get("XDG_CACHE_HOME", "").strip()
        if xdg_cache:
            return Path(xdg_cache).expanduser() / "abogen"
        return _user_home_dir() / ".cache" / "abogen"


def resolve_models_dir(settings_dir: Optional[Path] = None) -> Path:
    """Return the default models root for the current host configuration.

    A configured model storage folder wins. Without one, model data lives
    under the user cache area (or the ABOGEN_DATA data root) rather than beside
    settings.
    """
    folder = configured_model_folder()
    if settings_dir is None and folder is not None:
        return folder
    if settings_dir is not None:
        return Path(settings_dir).expanduser() / "models"
    data_root = os.environ.get("ABOGEN_DATA", "").strip()
    if data_root:
        return Path(data_root).expanduser() / "settings" / "models"
    return _cache_data_dir() / "models"


def resolve_gguf_models_dir() -> Path:
    """Return the one folder that stores downloaded GGUF model files.

    Honours ``ABOGEN_AUDIOCPP_MODELS_DIR``, then the ``audiocpp_models_dir``
    setting in ``config.json``, and finally the active model storage folder.
    """
    env_value = os.environ.get("ABOGEN_AUDIOCPP_MODELS_DIR", "").strip()
    if env_value:
        return Path(env_value).expanduser()
    raw_config = _read_model_storage_config()
    configured = str(raw_config.get("audiocpp_models_dir") or "").strip()
    if configured:
        try:
            return Path(configured).expanduser()
        except (OSError, ValueError):
            pass
    return resolve_active_model_folder()


# -- Configurable model storage folders -------------------------------

MODEL_FOLDERS_KEY = "model_folders"
ACTIVE_MODEL_FOLDER_KEY = "active_model_folder"

_CLOUD_SYNC_MARKERS = (
    "onedrive",
    "one drive",
    "dropbox",
    "google drive",
    "googledrive",
    "google-drive",
    "icloud",
    "my drive",
)

_TEMP_MOUNT_ROOTS = (
    "/",
    "/media",
    "/mnt",
    "/run/media",
    "/Volumes",
)


_MODEL_STORAGE_CONFIG_LOCK = threading.RLock()
_MODEL_STORAGE_CONFIG_CACHE: Dict[
    str, Tuple[Tuple[Any, ...], Dict[str, Any]]
] = {}


def clear_model_storage_cache() -> None:
    """Drop the mtime-keyed model storage config cache."""
    with _MODEL_STORAGE_CONFIG_LOCK:
        _MODEL_STORAGE_CONFIG_CACHE.clear()


def _storage_config_stamp(path: Path) -> Tuple[Any, ...]:
    try:
        info = path.stat()
        return (
            str(path),
            info.st_mtime_ns,
            info.st_ctime_ns,
            info.st_size,
            info.st_ino,
        )
    except OSError:
        return (str(path), None)


def _read_model_storage_config() -> Dict[str, Any]:
    """Read ``config.json`` without importing the app or its dependencies.

    Entry points call the storage resolvers, so this helper must never import
    ``abogen.utils`` (which imports ``python-dotenv``) and must never raise on
    a missing or corrupt file. The parsed document is cached by file revision
    so repeated path resolution in previews and sentence loops does not hit
    disk every time.
    """
    path = resolve_settings_dir() / "config.json"
    stamp = _storage_config_stamp(path)
    key = str(path)
    with _MODEL_STORAGE_CONFIG_LOCK:
        cached = _MODEL_STORAGE_CONFIG_CACHE.get(key)
        if cached is not None and cached[0] == stamp:
            return copy.deepcopy(cached[1])
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    with _MODEL_STORAGE_CONFIG_LOCK:
        if len(_MODEL_STORAGE_CONFIG_CACHE) > 16:
            _MODEL_STORAGE_CONFIG_CACHE.clear()
        _MODEL_STORAGE_CONFIG_CACHE[key] = (stamp, copy.deepcopy(raw))
    return raw


def _configured_folder_paths(config: Dict[str, Any]) -> List[Path]:
    raw = config.get(MODEL_FOLDERS_KEY)
    items: List[Any]
    if isinstance(raw, str):
        items = [raw]
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        items = []
    folders: List[Path] = []
    for item in items:
        if not isinstance(item, str):
            continue
        text = item.strip()
        if not text:
            continue
        try:
            folders.append(Path(text).expanduser())
        except (OSError, ValueError):
            continue
    return _dedupe_paths(folders)


def configured_model_folder() -> Optional[Path]:
    """Return the folder configured in ``config.json``, if any."""
    return _configured_model_folder(_read_model_storage_config())


def has_configured_model_folder() -> bool:
    """Return True when the user configured a model storage folder."""
    return configured_model_folder() is not None


def _configured_model_folder(config: Dict[str, Any]) -> Optional[Path]:
    active = config.get(ACTIVE_MODEL_FOLDER_KEY)
    if isinstance(active, str) and active.strip():
        try:
            return Path(active.strip()).expanduser()
        except (OSError, ValueError):
            pass
    folders = _configured_folder_paths(config)
    if folders:
        return folders[0]
    return None


def load_configured_model_folders() -> List[Path]:
    """Return every configured model storage folder, or the default root."""
    folders = _configured_folder_paths(_read_model_storage_config())
    if folders:
        return folders
    return [resolve_models_dir()]


def resolve_active_model_folder() -> Path:
    """Return the folder new model installs should go to."""
    folder = configured_model_folder()
    if folder is not None:
        return folder
    return resolve_models_dir()


def resolve_runtimes_dir() -> Path:
    """Return the primary folder for engine runtimes.

    An explicit ``ABOGEN_RUNTIMES_DIR`` always wins. When the user configured a
    model storage folder (including a persisted ``active_model_folder`` with an
    empty folder list), runtimes live in ``<folder>/runtimes`` so a large
    installation does not have to share the settings drive. Without a
    configured folder the user cache area is used, never ``~/.config/abogen``:
    a runtime is rebuildable data and must not live beside settings.
    """
    env = os.environ.get("ABOGEN_RUNTIMES_DIR", "").strip()
    if env:
        return Path(env).expanduser()
    folder = configured_model_folder()
    if folder is not None:
        return folder / "runtimes"
    env_settings = os.environ.get("ABOGEN_SETTINGS_DIR", "").strip()
    if env_settings:
        return Path(env_settings).expanduser() / "runtimes"
    data_root = os.environ.get("ABOGEN_DATA", "").strip()
    if data_root:
        return Path(data_root).expanduser() / "settings" / "runtimes"
    return _cache_data_dir() / "runtimes"


def _existing_ancestor(path: Path) -> Path:
    probe = Path(path).expanduser()
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    return probe


def _has_traversal(raw: str) -> bool:
    try:
        parts = Path(raw).parts
    except (OSError, ValueError):
        return True
    return any(part == ".." for part in parts)


def _symlink_escape(raw: str) -> Optional[str]:
    """Return a rejected symlink component, if one escapes its parent.

    A configured folder must not reach the outside world through a symlink
    whose target lives outside the directory that contains the link. This
    blocks ``models -> /`` style redirections while still allowing normal
    symlinked system paths (for example ``/tmp`` on macOS).
    """
    try:
        lexical = Path(raw).expanduser()
        if not lexical.is_absolute():
            lexical = Path.cwd() / lexical
        # Walk from the root down so the first redirected component wins.
        components = [lexical, *lexical.parents]
        for component in reversed(components):
            try:
                if not component.is_symlink():
                    continue
            except OSError:
                continue
            try:
                target = component.resolve()
                parent = component.parent.resolve()
            except OSError:
                return str(component)
            if is_path_within(target, parent):
                continue
            return str(component)
    except (OSError, ValueError):
        return raw
    return None


def validate_model_folder(
    path_str: str,
    *,
    required_bytes: int = 0,
    create: bool = True,
) -> Dict[str, Any]:
    """Validate a user-selected model storage folder.

    Returns a plain dictionary (never raises) with ``ok``, ``path``,
    ``writable``, ``free_bytes``, ``warning`` and ``error``. ``create=False``
    inspects the folder without creating it, which is what the storage list
    uses so an unplugged drive is not recreated as an empty directory.
    """
    result: Dict[str, Any] = {
        "ok": False,
        "available": False,
        "path": "",
        "writable": False,
        "free_bytes": 0,
        "warning": "",
        "error": "",
    }
    raw = str(path_str or "").strip()
    if not raw:
        result["error"] = "Choose a folder for model storage."
        return result
    if "\x00" in raw:
        result["error"] = "The folder path contains an invalid character."
        return result
    if _has_traversal(raw):
        result["error"] = "The folder path must not contain '..' segments."
        return result

    escaped = _symlink_escape(raw)
    if escaped:
        result["error"] = (
            f"The folder '{escaped}' is a link that points outside its parent "
            "directory. Choose the real folder instead."
        )
        return result

    expanded = Path(raw).expanduser()
    if not expanded.is_absolute():
        expanded = Path.cwd() / expanded
    try:
        resolved = expanded.resolve()
    except OSError as exc:
        result["error"] = f"Cannot resolve the folder: {exc}"
        return result

    result["path"] = str(resolved)
    if resolved == Path(resolved.anchor):
        result["error"] = "Choose a folder inside the drive, not the drive root."
        return result

    if not resolved.exists():
        if not create:
            probe = _existing_ancestor(resolved)
            try:
                result["free_bytes"] = int(shutil.disk_usage(probe).free)
            except OSError:
                result["free_bytes"] = 0
            result["error"] = "The storage folder is not available."
            return result
        try:
            resolved.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            result["error"] = f"Cannot create the folder: {exc}"
            return result

    if not resolved.is_dir():
        result["error"] = "The selected path is not a folder."
        return result

    probe_file = resolved / f".abogen-write-test-{os.getpid()}"
    try:
        probe_file.write_bytes(b"abogen")
        probe_file.unlink()
        result["writable"] = True
    except OSError as exc:
        result["error"] = f"The folder is not writable: {exc}"
        try:
            probe_file.unlink(missing_ok=True)
        except OSError:
            pass
        return result

    try:
        result["free_bytes"] = int(shutil.disk_usage(resolved).free)
    except OSError:
        result["free_bytes"] = 0

    required = max(0, int(required_bytes or 0))
    if required and result["free_bytes"] and result["free_bytes"] < required:
        result["error"] = (
            f"Not enough free space: need about {format_size_bytes(required)}, "
            f"only {format_size_bytes(result['free_bytes'])} available."
        )
        return result

    warnings: List[str] = []
    lowered = str(resolved).lower().replace("\\", "/")
    for marker in _CLOUD_SYNC_MARKERS:
        if marker in lowered:
            warnings.append(
                "This folder is inside a cloud sync area. Sync clients can lock "
                "or evict multi-gigabyte model files; choose a local drive if "
                "installations fail."
            )
            break

    repo_root = Path(__file__).resolve().parents[2]
    temp_roots = {Path(tempfile.gettempdir())}
    app_temp = os.environ.get("ABOGEN_TEMP_DIR", "").strip()
    if app_temp:
        temp_roots.add(Path(app_temp).expanduser())
    try:
        if is_path_within(resolved, repo_root):
            warnings.append(
                "This folder is inside the Abogen program folder. Updates can "
                "replace it; choose a separate data drive."
            )
        elif is_path_within_any(resolved, temp_roots):
            warnings.append(
                "This folder is a temporary directory. The operating system can "
                "delete it, including installed models."
            )
    except OSError:
        pass

    result["warning"] = " ".join(warnings)
    result["ok"] = True
    result["available"] = True
    return result


def format_size_bytes(num_bytes: int) -> str:
    """Format byte counts into concise human-readable labels."""
    size = float(max(0, int(num_bytes)))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024.0 or unit == "TB":
            return f"{size:.0f} {unit}" if unit in {"B", "KB", "MB"} else f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{num_bytes} B"


def storage_usage_by_category(
    categories: Mapping[str, Iterable[Path]],
) -> Dict[str, int]:
    """Measure storage folders once per real file, grouped by category.

    Model weights, runtimes and caches live in overlapping locations (an
    installed snapshot is inside the Hugging Face cache, a record path can
    point into the active folder) and may be reached through symlinks or
    hardlinks. Walking every root while de-duplicating directories and files
    by device/inode counts each byte exactly once and avoids symlink loops or
    double counting shared snapshots.
    """
    totals: Dict[str, int] = {key: 0 for key in categories}
    seen_files: set[Tuple[int, int]] = set()
    visited_dirs: set[Tuple[int, int]] = set()

    def _visit_path(path: Path, category: str, stack: List[Path]) -> None:
        try:
            info = path.stat()
        except OSError:
            return
        mode = info.st_mode
        if stat.S_ISREG(mode):
            key = (int(info.st_dev), int(info.st_ino))
            if key not in seen_files:
                seen_files.add(key)
                totals[category] += int(info.st_size)
            return
        if stat.S_ISDIR(mode):
            dir_key = (int(info.st_dev), int(info.st_ino))
            if dir_key not in visited_dirs:
                stack.append(path)

    for category, roots in categories.items():
        stack: List[Path] = []
        for raw in roots:
            if raw is None or not str(raw).strip():
                continue
            _visit_path(Path(raw).expanduser(), category, stack)
        while stack:
            directory = stack.pop()
            try:
                dir_info = directory.stat()
            except OSError:
                continue
            dir_key = (int(dir_info.st_dev), int(dir_info.st_ino))
            if dir_key in visited_dirs:
                continue
            visited_dirs.add(dir_key)
            try:
                with os.scandir(directory) as iterator:
                    entries = list(iterator)
            except OSError:
                continue
            for entry in entries:
                try:
                    info = entry.stat(follow_symlinks=True)
                except OSError:
                    continue
                if stat.S_ISDIR(info.st_mode):
                    child_key = (int(info.st_dev), int(info.st_ino))
                    if child_key not in visited_dirs:
                        stack.append(Path(entry.path))
                elif stat.S_ISREG(info.st_mode):
                    file_key = (int(info.st_dev), int(info.st_ino))
                    if file_key not in seen_files:
                        seen_files.add(file_key)
                        totals[category] += int(info.st_size)
    return totals


__all__ = [
    "ACTIVE_MODEL_FOLDER_KEY",
    "MODEL_FOLDERS_KEY",
    "clear_model_storage_cache",
    "configured_model_folder",
    "format_size_bytes",
    "has_configured_model_folder",
    "load_configured_model_folders",
    "resolve_active_model_folder",
    "resolve_gguf_models_dir",
    "resolve_models_dir",
    "resolve_runtimes_dir",
    "resolve_settings_dir",
    "storage_usage_by_category",
    "validate_model_folder",
]
