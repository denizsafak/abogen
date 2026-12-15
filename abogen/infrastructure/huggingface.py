from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

try:
    from abogen.bootstrap import bootstrap_process

    bootstrap_process(register_shutdown=False)
except Exception:
    pass

import huggingface_hub
from huggingface_hub import hf_hub_download, snapshot_download

from abogen.domain.model_paths import find_cached_hf_file, find_cached_supertonic_dir

_ORIG_HF_HUB_DOWNLOAD = hf_hub_download
_ORIG_SNAPSHOT_DOWNLOAD = snapshot_download

log_callback = None
show_warning_signal_emitter = None  # Renamed for clarity
_download_observer: Optional[Callable[[str, str, str], None]] = None


def set_log_callback(cb):
    global log_callback
    log_callback = cb


def set_show_warning_signal_emitter(emitter):  # Renamed for clarity
    global show_warning_signal_emitter
    show_warning_signal_emitter = emitter


def set_download_observer(cb: Optional[Callable[[str, str, str], None]]) -> None:
    """Register a UI-agnostic callback ``cb(kind, repo_id, filename)``.

    Called when a file is not already cached locally and must be fetched from
    Hugging Face Hub. ``kind`` is ``"model"`` for ``.pth`` checkpoints and
    ``"file"`` otherwise.
    """
    global _download_observer
    _download_observer = cb


def _notify_download(repo_id: str, filename: str) -> None:
    if filename == "<snapshot>":
        msg = f"\nDownloading model snapshot from Hugging Face ({repo_id}). This may take a while. Please wait..."
        if show_warning_signal_emitter:
            show_warning_signal_emitter.emit(
                "Downloading Model",
                f"Downloading model snapshot from Hugging Face repository '{repo_id}'. This may take a while, please wait.",
            )
        if log_callback:
            print(msg, flush=True)
            log_callback(msg)
        else:
            print(msg, flush=True)
        return

    kind = "model" if str(filename).endswith(".pth") else "file"
    if _download_observer is not None:
        try:
            _download_observer(kind, str(repo_id), str(filename))
        except Exception:
            pass
    if kind == "model":
        msg = f"\nDownloading model '{filename}' from Hugging Face ({repo_id}). This may take a while. Please wait..."
        if show_warning_signal_emitter:  # Check if the emitter is set
            show_warning_signal_emitter.emit(
                "Downloading Model",
                f"Downloading model '{filename}' from Hugging Face repository '{repo_id}'. This may take a while, please wait.",
            )
    else:
        msg = f"\nDownloading '{filename}' from Hugging Face ({repo_id}). Please wait..."
    if log_callback:
        print(msg, flush=True)
        log_callback(msg)
    else:
        print(msg, flush=True)


def tracked_hf_hub_download(*args, **kwargs):
    """Download a Hub file, checking all known local caches without any network call.

    ``huggingface_hub.hf_hub_download`` always performs an ETag ``HEAD`` request
    unless ``local_files_only=True``. We try the active cache first, then check
    canonical and legacy cache locations so models installed by either the
    legacy PyQt app or the current app are never re-downloaded.
    """
    if kwargs.get("local_files_only"):
        return hf_hub_download(*args, **kwargs)

    repo_id = kwargs.get("repo_id") or (args[0] if len(args) > 0 else None)
    filename = kwargs.get("filename") or (args[1] if len(args) > 1 else None)
    revision = kwargs.get("revision")

    local_kwargs = dict(kwargs)
    local_kwargs["local_files_only"] = True
    try:
        return hf_hub_download(*args, **local_kwargs)
    except Exception:
        # Only check cross-location disk caches when not intercepted by a test mock
        if hf_hub_download is _ORIG_HF_HUB_DOWNLOAD and repo_id and filename and not kwargs.get("cache_dir"):
            cached = find_cached_hf_file(
                str(repo_id),
                str(filename),
                revision=str(revision) if revision else None,
            )
            if cached is not None:
                return str(cached)
        _notify_download(str(repo_id or "<unknown repo>"), str(filename or "<unknown file>"))

    return hf_hub_download(*args, **kwargs)


def tracked_snapshot_download(*args, **kwargs):
    """Snapshot download that uses any existing local cache before any network call."""
    if kwargs.get("local_files_only"):
        return snapshot_download(*args, **kwargs)

    repo_id = kwargs.get("repo_id") or (args[0] if len(args) > 0 else None)

    local_kwargs = dict(kwargs)
    local_kwargs["local_files_only"] = True
    try:
        return snapshot_download(*args, **local_kwargs)
    except Exception:
        if (
            snapshot_download is _ORIG_SNAPSHOT_DOWNLOAD
            and repo_id
            and "supertonic" in str(repo_id).lower()
        ):
            existing_supertonic = find_cached_supertonic_dir()
            if existing_supertonic is not None:
                return str(existing_supertonic)
        _notify_download(str(repo_id or "<unknown repo>"), "<snapshot>")

    return snapshot_download(*args, **kwargs)


if not getattr(huggingface_hub, "_abogen_local_first", False):
    huggingface_hub.hf_hub_download = tracked_hf_hub_download
    huggingface_hub.snapshot_download = tracked_snapshot_download
    huggingface_hub._abogen_local_first = True
