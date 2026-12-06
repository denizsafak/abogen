from __future__ import annotations

from typing import Callable, Optional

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


from huggingface_hub import hf_hub_download


def tracked_hf_hub_download(*args, **kwargs):
    try:
        local_kwargs = dict(kwargs)
        local_kwargs["local_files_only"] = True
        return hf_hub_download(*args, **local_kwargs)
    except Exception:
        repo_id = kwargs.get("repo_id", "<unknown repo>")
        filename = kwargs.get("filename", "<unknown file>")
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
    return hf_hub_download(*args, **kwargs)


import huggingface_hub

huggingface_hub.hf_hub_download = tracked_hf_hub_download
