"""Unified model cache path resolution shared by legacy PyQt, Web/Desktop, and CLI.

All entry points (including legacy PyQt) resolve Hugging Face Hub, Supertonic,
and legacy cache directories through this module so models installed in either
the canonical app-owned cache or standard Hugging Face / Supertonic user cache
folders are detected without re-downloading.
"""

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


# Pinned Kokoro weights revision (hexgrad/Kokoro-82M main as of
# 2025-04-10). Abogen's own downloads always pass this revision so a
# later upstream change cannot silently swap model/config/voice files
# for existing installs. Bump deliberately, with a changelog note.
KOKORO_REPO_ID = "hexgrad/Kokoro-82M"
KOKORO_REPO_REVISION = "f3ff3571791e39611d31c381e3a41a3af07b4987"


def _user_home_dir() -> Path:
    home = os.environ.get("HOME")
    if home:
        return Path(home).expanduser()
    return Path.home()


def _dedupe_paths(paths: Iterable[Path]) -> List[Path]:
    return dedupe_paths(paths)


def resolve_settings_dir() -> Path:
    """Return Abogen's settings directory without importing app dependencies.

    The shared resolver in ``abogen.domain.path_utils`` uses only the standard
    library and ``platformdirs`` when installed, so isolated engine workers
    and the app agree on the settings directory.
    """
    return _resolve_settings_dir()


def _cache_data_dir() -> Path:
    """Return a cache/data root for models, never a settings/config folder.

    Model weights and engine runtimes are large, rebuildable payloads. When the
    user has not chosen a storage folder they belong in the user cache area,
    not in ``~/.config/abogen`` where settings live.
    """
    try:
        from platformdirs import user_cache_dir

        return Path(user_cache_dir("abogen", appauthor=False, ensure_exists=True))
    except Exception:
        xdg_cache = os.environ.get("XDG_CACHE_HOME", "").strip()
        if xdg_cache:
            return Path(xdg_cache).expanduser() / "abogen"
        return _user_home_dir() / ".cache" / "abogen"


def _explicit_hf_home_override() -> Optional[Path]:
    """Return a user-set Hugging Face home override, if one exists.

    ``ABOGEN_HF_HOME_AUTO`` records the value Abogen itself wrote. A matching
    ``HF_HOME`` is therefore an automatic choice, not a user override, and may
    be moved when the models folder changes.
    """
    explicit_app = os.environ.get("ABOGEN_HF_HOME", "").strip()
    if explicit_app:
        try:
            return Path(explicit_app).expanduser()
        except (OSError, ValueError):
            return None
    env_hf = os.environ.get("HF_HOME", "").strip()
    auto_hf = os.environ.get("ABOGEN_HF_HOME_AUTO", "").strip()
    if env_hf and env_hf != auto_hf:
        try:
            return Path(env_hf).expanduser()
        except (OSError, ValueError):
            return None
    return None


def resolve_hf_home(settings_dir: Optional[Path] = None) -> Path:
    """Return the canonical Hugging Face home directory for Abogen.

    A configured models folder (including a persisted ``active_model_folder``)
    always wins when no explicit Hugging Face override is present, so downloads
    and caches land on the drive the user chose. Without a chosen folder the
    cache area is used, never ``~/.config/abogen``: model weights are
    rebuildable data, not settings. Passing ``settings_dir`` explicitly keeps
    the historical ``<settings>/huggingface`` location for callers that need
    the settings-local cache.
    """
    override = _explicit_hf_home_override()
    if override is not None:
        return override

    if settings_dir is not None:
        return Path(settings_dir).expanduser() / "huggingface"

    folder = configured_model_folder()
    if folder is not None:
        return folder / "huggingface"

    env_settings = os.environ.get("ABOGEN_SETTINGS_DIR", "").strip()
    if env_settings:
        return Path(env_settings).expanduser() / "huggingface"

    data_root = (
        os.environ.get("ABOGEN_DATA")
        or os.environ.get("ABOGEN_DATA_DIR")
        or ""
    ).strip()
    if data_root:
        return Path(data_root).expanduser() / "settings" / "huggingface"

    return _cache_data_dir() / "huggingface"


def resolve_hf_hub_cache(settings_dir: Optional[Path] = None) -> Path:
    """Return the canonical Hugging Face Hub cache directory (``.../hub``)."""
    explicit_hub = (
        os.environ.get("HF_HUB_CACHE")
        or os.environ.get("HUGGINGFACE_HUB_CACHE")
        or ""
    ).strip()
    if explicit_hub:
        return Path(explicit_hub).expanduser()
    return resolve_hf_home(settings_dir) / "hub"


def _standard_user_hf_hub_dirs() -> List[Path]:
    """Return standard Hugging Face Hub cache directories used by legacy PyQt / HF defaults."""
    candidates: List[Path] = []
    xdg_cache = os.environ.get("XDG_CACHE_HOME", "").strip()
    if xdg_cache:
        candidates.append(Path(xdg_cache).expanduser() / "huggingface" / "hub")
    candidates.append(_user_home_dir() / ".cache" / "huggingface" / "hub")
    # Legacy _configure_cache_env() sometimes wrote directly to ~/.cache/abogen/huggingface
    app_temp = os.environ.get("ABOGEN_TEMP_DIR", "").strip()
    if app_temp:
        candidates.append(Path(app_temp).expanduser() / "huggingface" / "hub")
        candidates.append(Path(app_temp).expanduser() / "huggingface")
    candidates.append(_user_home_dir() / ".cache" / "abogen" / "huggingface" / "hub")
    candidates.append(_user_home_dir() / ".cache" / "abogen" / "huggingface")
    return candidates


def standard_hf_hub_cache_dirs() -> List[Path]:
    """Return the standard user Hugging Face cache dirs (never ``.config``)."""
    return _dedupe_paths(_standard_user_hf_hub_dirs())


def iter_hf_hub_cache_dirs(settings_dir: Optional[Path] = None) -> List[Path]:
    """Return ordered candidate Hugging Face Hub cache directories (canonical + legacy).

    When the user configured a models folder, only that folder's
    ``huggingface/hub`` is scanned. Caches elsewhere (the standard Hugging Face
    home, ``~/.cache/abogen``, ``~/.config/abogen``) must never resurface a
    model as installed in the user's chosen folder. Without a configured folder
    the canonical cache directory and the standard legacy user caches are
    scanned so existing installs keep loading.
    """
    folder = configured_model_folder()
    if folder is not None:
        return _dedupe_paths([folder / "huggingface" / "hub"])

    canonical_hub = resolve_hf_hub_cache(settings_dir)
    hf_home = resolve_hf_home(settings_dir)
    candidates = [
        canonical_hub,
        hf_home / "hub",
        *_standard_user_hf_hub_dirs(),
    ]
    # Also include <settings_dir>/huggingface/hub explicitly even when HF_HOME was overridden
    if settings_dir is not None:
        candidates.append(Path(settings_dir).expanduser() / "huggingface" / "hub")
    return _dedupe_paths(candidates)


def _repo_cache_folder_name(repo_id: str) -> str:
    return f"models--{repo_id.replace('/', '--')}"


def _direct_hf_snapshot_lookup(
    cache_dir: Path,
    repo_id: str,
    filename: str,
    revision: Optional[str] = None,
) -> Optional[Path]:
    """Fallback lookup inside a Hugging Face ``models--...`` directory."""
    repo_dir = cache_dir / _repo_cache_folder_name(repo_id)
    if not repo_dir.is_dir():
        return None
    snapshots_dir = repo_dir / "snapshots"
    if not snapshots_dir.is_dir():
        return None

    rel = Path(*[p for p in filename.replace("\\", "/").split("/") if p])
    if revision:
        rev_path = snapshots_dir / revision / rel
        if rev_path.is_file():
            return rev_path

    refs_main = repo_dir / "refs" / "main"
    if refs_main.is_file():
        try:
            rev = refs_main.read_text(encoding="utf-8").strip()
            if rev:
                ref_path = snapshots_dir / rev / rel
                if ref_path.is_file():
                    return ref_path
        except OSError:
            pass

    try:
        for snap in sorted(snapshots_dir.iterdir(), reverse=True):
            if not snap.is_dir():
                continue
            candidate = snap / rel
            if candidate.is_file():
                return candidate
    except OSError:
        pass
    return None


def find_cached_hf_file(
    repo_id: str,
    filename: str,
    *,
    revision: Optional[str] = None,
    cache_dirs: Optional[Iterable[Path]] = None,
    settings_dir: Optional[Path] = None,
) -> Optional[Path]:
    """Search all canonical and legacy Hugging Face caches for a cached file.

    Safely handles ``huggingface_hub._CACHED_NO_EXIST`` sentinel objects by
    requiring a real ``str`` path pointing to an existing file.
    """
    dirs = list(cache_dirs) if cache_dirs is not None else iter_hf_hub_cache_dirs(settings_dir)
    try:
        from huggingface_hub import try_to_load_from_cache
    except Exception:
        try_to_load_from_cache = None

    for cache_dir in dirs:
        if not cache_dir.is_dir():
            continue
        if try_to_load_from_cache is not None:
            try:
                hit = try_to_load_from_cache(
                    repo_id=repo_id,
                    filename=filename,
                    cache_dir=str(cache_dir),
                    revision=revision,
                )
                if isinstance(hit, str):
                    hit_path = Path(hit)
                    if hit_path.is_file():
                        return hit_path
            except Exception:
                pass
        direct = _direct_hf_snapshot_lookup(cache_dir, repo_id, filename, revision=revision)
        if direct is not None:
            return direct
    return None


def is_supertonic_dir_populated(path: Path) -> bool:
    """Return True if ``path`` appears to hold a downloaded Supertonic model."""
    p = Path(path).expanduser()
    if not p.is_dir():
        return False
    onnx_dir = p / "onnx"
    if onnx_dir.is_dir() and any(onnx_dir.glob("*.onnx")):
        return True
    if any(p.glob("*.onnx")):
        return True
    styles_dir = p / "voice_styles"
    if styles_dir.is_dir() and any(styles_dir.glob("*.json")):
        return True
    return False


def iter_supertonic_cache_dirs(settings_dir: Optional[Path] = None) -> List[Path]:
    """Return ordered candidate directories for Supertonic models (canonical + legacy)."""
    candidates: List[Path] = []
    folder = configured_model_folder()
    if folder is not None:
        candidates.append(folder / "huggingface" / "supertonic")
    env_dir = os.environ.get("SUPERTONIC_CACHE_DIR", "").strip()
    if env_dir:
        candidates.append(Path(env_dir).expanduser())
    hf_home = resolve_hf_home(settings_dir)
    candidates.append(hf_home / "supertonic")
    if settings_dir is not None:
        candidates.append(Path(settings_dir).expanduser() / "huggingface" / "supertonic")
    xdg_cache = os.environ.get("XDG_CACHE_HOME", "").strip()
    if xdg_cache:
        candidates.append(Path(xdg_cache).expanduser() / "supertonic3")
    candidates.append(_user_home_dir() / ".cache" / "supertonic3")
    candidates.append(_user_home_dir() / ".cache" / "abogen" / "supertonic3")
    return _dedupe_paths(candidates)


def find_cached_supertonic_dir(
    *,
    cache_dirs: Optional[Iterable[Path]] = None,
    settings_dir: Optional[Path] = None,
) -> Optional[Path]:
    """Return the first populated Supertonic cache directory, if any exists."""
    dirs = list(cache_dirs) if cache_dirs is not None else iter_supertonic_cache_dirs(settings_dir)
    for candidate in dirs:
        if is_supertonic_dir_populated(candidate):
            return candidate
    return None


def resolve_supertonic_cache_dir(settings_dir: Optional[Path] = None) -> Path:
    """Resolve the Supertonic cache directory without losing existing installs.

    If ``SUPERTONIC_CACHE_DIR`` is explicitly set, honours it. Otherwise, uses an
    already-populated legacy directory if the canonical directory is empty, or
    returns the canonical ``<hf_home>/supertonic`` directory for fresh installs.
    """
    explicit = os.environ.get("SUPERTONIC_CACHE_DIR", "").strip()
    if explicit:
        return Path(explicit).expanduser()

    canonical = resolve_hf_home(settings_dir) / "supertonic"
    if is_supertonic_dir_populated(canonical):
        return canonical

    existing = find_cached_supertonic_dir(settings_dir=settings_dir)
    if existing is not None:
        return existing
    return canonical


def resolve_models_dir(settings_dir: Optional[Path] = None) -> Path:
    """Return the unified models root shared by Web UI, CLI, and legacy PyQt.

    The configured model folder and an explicit Hugging Face home win. Without
    either, the cache/data home is used (``<cache>/abogen/models``), never
    ``~/.config/abogen``. An explicit settings directory keeps the historical
    ``<settings>/huggingface`` root so existing settings-local installs keep
    loading.
    """
    if settings_dir is None:
        folder = configured_model_folder()
        if folder is not None:
            return folder
    resolved = resolve_hf_home(settings_dir)
    if settings_dir is None and _explicit_hf_home_override() is None:
        cache_root = _cache_data_dir()
        if resolved == cache_root / "huggingface":
            return cache_root / "models"
    return resolved


def sync_hf_env_for_active_folder() -> Path:
    """Point Hugging Face environment variables at the active models folder.

    Automatic values Abogen wrote itself (``ABOGEN_HF_HOME_AUTO``) may be
    replaced when the models folder changes. An explicit ``ABOGEN_HF_HOME`` or
    an external non-automatic ``HF_HOME`` is always respected and returned
    unchanged.
    """
    hf_home = resolve_hf_home()
    override = _explicit_hf_home_override()
    if override is not None:
        return override
    hub_cache = hf_home / "hub"
    os.environ["HF_HOME"] = str(hf_home)
    os.environ["HF_HUB_CACHE"] = str(hub_cache)
    os.environ["HUGGINGFACE_HUB_CACHE"] = str(hub_cache)
    os.environ["TRANSFORMERS_CACHE"] = str(hub_cache)
    os.environ["ABOGEN_HF_HOME_AUTO"] = str(hf_home)
    return hf_home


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

    Workers and legacy PyQt/CLI entry points call the storage resolvers, so
    this helper must never import ``abogen.utils`` (which imports
    ``python-dotenv``) and must never raise on a missing or corrupt file. The
    parsed document is cached by file revision so repeated path resolution in
    previews and sentence loops does not hit disk every time.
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
    """Return every configured model storage folder.

    Falls back to the canonical Hugging Face home so callers that never
    configured a folder keep their legacy layout exactly as before.
    """
    folders = _configured_folder_paths(_read_model_storage_config())
    if folders:
        return folders
    return [resolve_hf_home()]


def resolve_active_model_folder() -> Path:
    """Return the folder new model and runtime installs should go to."""
    folder = configured_model_folder()
    if folder is not None:
        return folder
    return resolve_hf_home()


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
    data_root = (
        os.environ.get("ABOGEN_DATA")
        or os.environ.get("ABOGEN_DATA_DIR")
        or ""
    ).strip()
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
    "KOKORO_REPO_ID",
    "KOKORO_REPO_REVISION",
    "MODEL_FOLDERS_KEY",
    "clear_model_storage_cache",
    "configured_model_folder",
    "find_cached_hf_file",
    "find_cached_supertonic_dir",
    "format_size_bytes",
    "has_configured_model_folder",
    "is_supertonic_dir_populated",
    "iter_hf_hub_cache_dirs",
    "iter_supertonic_cache_dirs",
    "load_configured_model_folders",
    "resolve_active_model_folder",
    "resolve_hf_home",
    "resolve_hf_hub_cache",
    "resolve_models_dir",
    "resolve_runtimes_dir",
    "resolve_supertonic_cache_dir",
    "standard_hf_hub_cache_dirs",
    "storage_usage_by_category",
    "sync_hf_env_for_active_folder",
    "validate_model_folder",
]
