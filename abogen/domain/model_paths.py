"""Unified model cache path resolution shared by legacy PyQt, Web/Desktop, and CLI.

All entry points (including legacy PyQt) resolve Hugging Face Hub, Supertonic,
and legacy cache directories through this module so models installed in either
the canonical app-owned cache or standard Hugging Face / Supertonic user cache
folders are detected without re-downloading.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable, List, Optional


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
    result: List[Path] = []
    seen: set[str] = set()
    for raw in paths:
        try:
            resolved = str(Path(raw).expanduser().resolve())
        except Exception:
            resolved = str(raw)
        if resolved in seen:
            continue
        seen.add(resolved)
        result.append(Path(raw).expanduser())
    return result


def resolve_settings_dir() -> Path:
    """Return Abogen's settings directory without importing app dependencies.

    Engine workers run in isolated virtual environments that do not install
    the app's own dependencies. ``abogen.utils`` imports ``python-dotenv`` at
    module import, so workers silently fell back to ``~/.abogen`` and could
    not see designed or cloned voices. This resolver depends only on the
    standard library and ``platformdirs`` when it happens to be installed.
    """
    override = os.environ.get("ABOGEN_SETTINGS_DIR", "").strip()
    if override:
        path = Path(override).expanduser()
    else:
        data_root = os.environ.get("ABOGEN_DATA") or os.environ.get("ABOGEN_DATA_DIR")
        if data_root:
            path = Path(data_root).expanduser() / "settings"
        elif os.path.isdir("/data"):
            path = Path("/data/settings")
        else:
            legacy = Path.home() / ".config" / "abogen"
            if os.name != "nt" and legacy.exists():
                path = legacy
            else:
                try:
                    from platformdirs import user_config_dir

                    path = Path(
                        user_config_dir(
                            "abogen", appauthor=False, roaming=True, ensure_exists=True
                        )
                    )
                except Exception:
                    if os.name == "nt":
                        path = Path(
                            os.environ.get("APPDATA")
                            or (Path.home() / "AppData" / "Roaming")
                        ) / "abogen"
                    else:
                        path = legacy
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return path.resolve()


def resolve_hf_home(settings_dir: Optional[Path] = None) -> Path:
    """Return the canonical Hugging Face home directory for Abogen."""
    explicit_app = os.environ.get("ABOGEN_HF_HOME", "").strip()
    if explicit_app:
        return Path(explicit_app).expanduser()
    env_hf = os.environ.get("HF_HOME", "").strip()
    auto_hf = os.environ.get("ABOGEN_HF_HOME_AUTO", "").strip()
    if env_hf and env_hf != auto_hf:
        return Path(env_hf).expanduser()

    if settings_dir is not None:
        return Path(settings_dir).expanduser() / "huggingface"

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

    return _user_home_dir() / ".config" / "abogen" / "huggingface"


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


def iter_hf_hub_cache_dirs(settings_dir: Optional[Path] = None) -> List[Path]:
    """Return ordered candidate Hugging Face Hub cache directories (canonical + legacy)."""
    canonical_hub = resolve_hf_hub_cache(settings_dir)
    hf_home = resolve_hf_home(settings_dir)
    candidates: List[Path] = [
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
    """Return the unified models root shared by Web UI, CLI, and legacy PyQt."""
    return resolve_hf_home(settings_dir)


def format_size_bytes(num_bytes: int) -> str:
    """Format byte counts into concise human-readable labels."""
    size = float(max(0, int(num_bytes)))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024.0 or unit == "TB":
            return f"{size:.0f} {unit}" if unit in {"B", "KB", "MB"} else f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{num_bytes} B"


__all__ = [
    "KOKORO_REPO_ID",
    "KOKORO_REPO_REVISION",
    "find_cached_hf_file",
    "find_cached_supertonic_dir",
    "format_size_bytes",
    "is_supertonic_dir_populated",
    "iter_hf_hub_cache_dirs",
    "iter_supertonic_cache_dirs",
    "resolve_hf_home",
    "resolve_hf_hub_cache",
    "resolve_models_dir",
    "resolve_supertonic_cache_dir",
]
