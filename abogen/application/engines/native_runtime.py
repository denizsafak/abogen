"""Cross-platform native runtimes shipped as prebuilt release archives.

Some engines no longer need an isolated Python environment. Their inference
code is compiled into a native server that runs on Vulkan, Metal or the CPU,
so the only install work is downloading one verified archive and unpacking it
next to its shared libraries.

This module is deliberately small and dependency free. It knows the exact
release assets for ``audio.cpp``, verifies them before extracting anything,
and publishes a runtime atomically. Nothing here imports PyTorch, CUDA or the
engine plugins.
"""

from __future__ import annotations

import hashlib
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import urllib.request
import uuid
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

AUDIOCPP_VERSION = "v0.9.7"
AUDIOCPP_GH_REPO = "0xShug0/audio.cpp"
AUDIOCPP_RELEASE_BASE_URL = (
    f"https://github.com/{AUDIOCPP_GH_REPO}/releases/download/{AUDIOCPP_VERSION}"
)

#: Directory name used inside a runtime root (without the leading ``v``).
AUDIOCPP_VERSION_DIR = AUDIOCPP_VERSION[1:] if AUDIOCPP_VERSION.startswith("v") else AUDIOCPP_VERSION

_DOWNLOAD_CHUNK_BYTES = 256 * 1024
_DEVICE_LINE = re.compile(
    r"^\s*(?P<backend>Vulkan|Metal|CUDA|HIP|ROCm|CPU)\s*:\s*(?P<device>\d+)"
    r"\s*(?:\"(?P<quoted>[^\"]*)\"|(?P<bare>[^\s\[]+))?"
    r"\s*(?:\[(?P<kind>GPU|CPU)\])?",
    re.IGNORECASE,
)
_GLIBC_LINE = re.compile(r"(GLIBCXX?_\d+(?:\.\d+)+)[^\n]*not found", re.IGNORECASE)


class AudioCppInstallCancelled(RuntimeError):
    """Raised when the caller cancels a native runtime install."""


#: Verified release assets for every supported platform slug.
#:
#: Sizes are exact byte counts from the published releases. The SHA-256 digest
#: and the size are both checked before an archive is extracted, so a partial
#: download or a swapped asset can never reach the filesystem.
AUDIOCPP_ASSETS: Dict[str, Dict[str, Any]] = {
    "linux-x64": {
        "filename": "audio-v0.9.7-bin-ubuntu-x64-vulkan-portable.tar.gz",
        "sha256": "31b238ae41289fd72829fd0bf83c0813eef9e4ba99dcb407baf64161875eb91a",
        "size": 87_567_326,
    },
    "windows-x64": {
        "filename": "audio-v0.9.7-bin-windows-x64-vulkan.zip",
        "sha256": "cb0ba56ec98371c535703a1f2b86ea295a1298edfcd6aadb3d6d1fd468d992be",
        "size": 88_370_681,
    },
    "darwin-arm64": {
        "filename": "audio-v0.9.7-bin-macos-arm64-metal.tar.gz",
        "sha256": "10a56675e169c68a3c61fbf87d9243e3cb549352e74babc919cdf93ab86f215f",
        "size": 42_090_031,
    },
    "darwin-x64": {
        "filename": "audio-v0.9.7-bin-macos-x64-metal.tar.gz",
        "sha256": "0f9a802e43ac100f62704e50858c2d1373b4e7d4803c0f1f7cbdc3485ae3779c",
        "size": 44_567_786,
    },
}

AUDIOCPP_GPU_PREFERENCE: Tuple[str, ...] = ("metal", "cuda", "vulkan", "hip")


def current_platform_slug() -> Optional[str]:
    """Return the release slug for this computer, or ``None`` if unsupported."""
    system = sys.platform
    machine = platform.machine().lower()
    if system == "linux":
        if machine in {"x86_64", "amd64"}:
            return "linux-x64"
        return None
    if system == "win32":
        if machine in {"amd64", "x86_64"}:
            return "windows-x64"
        return None
    if system == "darwin":
        if machine in {"arm64", "aarch64"}:
            return "darwin-arm64"
        if machine in {"x86_64", "amd64"}:
            return "darwin-x64"
        return None
    return None


def audiocpp_server_binary_name() -> str:
    """Return the native server executable name for this computer."""
    return "audiocpp_server.exe" if os.name == "nt" else "audiocpp_server"


def audiocpp_cli_binary_name() -> str:
    """Return the native command line tool name for this computer."""
    return "audiocpp_cli.exe" if os.name == "nt" else "audiocpp_cli"


def audiocpp_asset(platform_slug: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Return the verified release asset for ``platform_slug``."""
    slug = platform_slug or current_platform_slug()
    if not slug:
        return None
    asset = AUDIOCPP_ASSETS.get(slug)
    return dict(asset) if asset else None


def audiocpp_asset_url(platform_slug: Optional[str] = None) -> str:
    """Return the release download URL for ``platform_slug``."""
    asset = audiocpp_asset(platform_slug)
    if asset is None:
        return ""
    return f"{AUDIOCPP_RELEASE_BASE_URL}/{asset['filename']}"


def find_installed_audiocpp_binary(runtime_root: Path) -> Optional[Path]:
    """Return the installed server binary for ``runtime_root``, when present.

    The canonical location is
    ``<runtime_root>/audio-cpp/0.9.7/<slug>/audiocpp_server``. A fallback scan
    keeps a runtime locatable after a user moves the folder or when an older
    layout put the server one level deeper.
    """
    root = Path(runtime_root).expanduser()
    slug = current_platform_slug()
    server_name = audiocpp_server_binary_name()
    if slug:
        candidate = root / "audio-cpp" / AUDIOCPP_VERSION_DIR / slug / server_name
        if candidate.is_file():
            return candidate
    base = root / "audio-cpp"
    if not base.is_dir():
        return None
    matches = [path for path in base.rglob(server_name) if path.is_file()]
    if not matches:
        return None
    matches.sort(key=lambda path: (len(path.relative_to(base).parts), str(path)))
    return matches[0]


def _log(log_handle: Any, message: str) -> None:
    if log_handle is None:
        return
    try:
        log_handle.write(message.rstrip() + "\n")
        log_handle.flush()
    except Exception:
        pass


def _report(progress: Optional[Callable[[float, str], None]], ratio: float, message: str) -> None:
    if progress is None:
        return
    try:
        progress(max(0.0, min(1.0, float(ratio))), message)
    except Exception:
        pass


def _raise_if_cancelled(cancel_event: Any) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise AudioCppInstallCancelled("Native runtime install cancelled.")


def _download_asset(
    url: str,
    destination: Path,
    *,
    expected_size: int,
    progress: Optional[Callable[[float, str], None]],
    cancel_event: Any,
    log_handle: Any,
) -> None:
    """Stream ``url`` to ``destination`` in bounded chunks."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    _log(log_handle, f"Downloading {url}")
    _report(progress, 0.02, "Downloading the native runtime")
    written = 0
    try:
        with urllib.request.urlopen(url, timeout=180) as response, open(
            destination, "wb"
        ) as handle:
            while True:
                _raise_if_cancelled(cancel_event)
                chunk = response.read(_DOWNLOAD_CHUNK_BYTES)
                if not chunk:
                    break
                handle.write(chunk)
                written += len(chunk)
                if expected_size > 0:
                    _report(
                        progress,
                        0.02 + 0.53 * min(1.0, written / float(expected_size)),
                        f"Downloading the native runtime ({written // (1024 * 1024)} MB)",
                    )
    except AudioCppInstallCancelled:
        destination.unlink(missing_ok=True)
        raise
    except Exception as exc:
        destination.unlink(missing_ok=True)
        raise RuntimeError(f"Could not download the native runtime {url}: {exc}") from exc
    _report(progress, 0.56, "Download finished")


def _verify_asset(
    archive: Path,
    *,
    expected_size: int,
    expected_sha256: str,
    log_handle: Any,
) -> None:
    """Reject an archive whose exact size or SHA-256 does not match."""
    actual_size = archive.stat().st_size if archive.is_file() else -1
    if actual_size != expected_size:
        archive.unlink(missing_ok=True)
        raise RuntimeError(
            f"The native runtime download has the wrong size: expected "
            f"{expected_size} bytes, received {actual_size}. Nothing was installed."
        )
    digest = hashlib.sha256()
    with open(archive, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    actual_sha = digest.hexdigest()
    if actual_sha.lower() != expected_sha256.strip().lower():
        archive.unlink(missing_ok=True)
        raise RuntimeError(
            "The native runtime download failed its SHA-256 check and was "
            "discarded. Nothing was installed."
        )
    _log(log_handle, f"Verified SHA-256 {actual_sha}")


def _safe_relative_path(name: str, archive_name: str) -> Path:
    text = str(name or "").replace("\\", "/")
    if text.startswith("/") or (len(text) > 1 and text[1] == ":"):
        raise RuntimeError(f"Refusing an absolute path in {archive_name}: {name}")
    parts = Path(text).parts
    if ".." in parts:
        raise RuntimeError(f"Refusing a path traversal in {archive_name}: {name}")
    return Path(*parts)


def _extract_tarball(archive: Path, destination: Path) -> None:
    archive_name = archive.name
    with tarfile.open(archive, "r:*") as bundle:
        members: List[tarfile.TarInfo] = []
        for member in bundle.getmembers():
            _safe_relative_path(member.name, archive_name)
            if member.issym() or member.islnk():
                continue
            if member.isdev():
                raise RuntimeError(
                    f"Refusing a device entry in {archive_name}: {member.name}"
                )
            members.append(member)
        args: Dict[str, Any] = {"members": members, "path": destination}
        try:
            bundle.extractall(**args, filter="data")
        except TypeError:
            bundle.extractall(**args)


def _extract_zip(archive: Path, destination: Path) -> None:
    archive_name = archive.name
    with zipfile.ZipFile(archive) as bundle:
        for info in bundle.infolist():
            relative = _safe_relative_path(info.filename, archive_name)
            mode = (info.external_attr >> 16) & 0xFFFF
            if mode and stat.S_ISLNK(mode):
                continue
            target = destination / relative
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            if mode and not stat.S_ISREG(mode):
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(info) as source, open(target, "wb") as handle:
                shutil.copyfileobj(source, handle)


def _extract_archive(archive: Path, destination: Path, log_handle: Any) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    _log(log_handle, f"Extracting {archive.name}")
    try:
        if archive.name.lower().endswith(".zip"):
            _extract_zip(archive, destination)
        else:
            _extract_tarball(archive, destination)
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(f"Could not extract {archive.name}: {exc}") from exc


def _locate_server(extracted: Path) -> Tuple[Path, Path]:
    server_name = audiocpp_server_binary_name()
    cli_name = audiocpp_cli_binary_name()
    candidates = [
        path for path in extracted.rglob(server_name) if path.is_file()
    ]
    if not candidates:
        raise RuntimeError(
            f"The native runtime archive did not contain {server_name}."
        )
    candidates.sort(key=lambda path: (len(path.relative_to(extracted).parts), str(path)))
    server = candidates[0]
    cli = server.with_name(cli_name)
    if not cli.is_file():
        raise RuntimeError(
            f"The native runtime archive is missing {cli_name} next to {server_name}."
        )
    return server, cli


def _make_executable(path: Path) -> None:
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass


def _run_self_check(server: Path, cli: Path, log_handle: Any) -> None:
    """Run ``--list-devices`` and diagnose a too-old C library cleanly."""
    _log(log_handle, f"Running {server.name} --list-devices")
    try:
        proc = subprocess.run(
            [str(server), "--list-devices"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except FileNotFoundError as exc:
        raise RuntimeError(
            f"The native runtime binary {server.name} could not be started."
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(
            "The native runtime did not answer its self-check within 20 seconds."
        ) from exc
    output = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode != 0:
        match = _GLIBC_LINE.search(output)
        if match:
            raise RuntimeError(
                "The native runtime cannot start because this system is missing "
                f"{match.group(1)}. Update the system C library (glibc) or the "
                "C++ runtime (libstdc++) and try again."
            )
        tail = " ".join(output.strip().splitlines()[-3:])[:400]
        raise RuntimeError(
            f"The native runtime self-check failed (exit code {proc.returncode})."
            + (f" Details: {tail}" if tail else "")
        )
    _log(log_handle, output.strip() or "Self-check passed")


def install_audiocpp_runtime(
    target_root: Path,
    *,
    temp_root: Path,
    progress: Optional[Callable[[float, str], None]] = None,
    cancel_event: Any = None,
    log_handle: Any = None,
) -> Path:
    """Download, verify, extract and publish the native runtime.

    Args:
        target_root: Engine runtime folder. The archive is published under
            ``<target_root>/audio-cpp/0.9.7/<slug>/``.
        temp_root: Folder for the download and extraction workspace.
        progress: Optional ``(ratio, message)`` callback.
        cancel_event: Optional event checked while downloading.
        log_handle: Optional writable text stream for install diagnostics.

    Returns:
        The published ``audiocpp_server`` path.

    Raises:
        AudioCppInstallCancelled: ``cancel_event`` was set.
        RuntimeError: the platform is unsupported, the download failed its
            size or SHA-256 check, extraction was unsafe or the self-check
            failed. Nothing is published in that case.
    """
    slug = current_platform_slug()
    if slug is None:
        raise RuntimeError(
            "The audio.cpp native runtime has no build for this computer "
            f"({sys.platform}/{platform.machine()})."
        )
    asset = AUDIOCPP_ASSETS.get(slug)
    if asset is None:
        raise RuntimeError(f"No verified audio.cpp asset is pinned for {slug}.")
    url = f"{AUDIOCPP_RELEASE_BASE_URL}/{asset['filename']}"
    if not url.startswith("https://github.com/"):
        raise RuntimeError("Refusing a native runtime download from an untrusted host.")

    target_root = Path(target_root).expanduser()
    temp_root = Path(temp_root).expanduser()
    work_dir = temp_root / f".audiocpp-{uuid.uuid4().hex[:10]}"
    work_dir.mkdir(parents=True, exist_ok=True)
    archive = work_dir / str(asset["filename"])
    extracted = work_dir / "extracted"
    final_dir = target_root / "audio-cpp" / AUDIOCPP_VERSION_DIR / slug
    staging = final_dir.with_name(f".{slug}.tmp-{uuid.uuid4().hex[:8]}")
    backup = final_dir.with_name(f".{slug}.old-{uuid.uuid4().hex[:8]}")
    published: Optional[Path] = None
    try:
        _download_asset(
            url,
            archive,
            expected_size=int(asset["size"]),
            progress=progress,
            cancel_event=cancel_event,
            log_handle=log_handle,
        )
        _verify_asset(
            archive,
            expected_size=int(asset["size"]),
            expected_sha256=str(asset["sha256"]),
            log_handle=log_handle,
        )
        _raise_if_cancelled(cancel_event)
        _report(progress, 0.60, "Extracting the native runtime")
        _extract_archive(archive, extracted, log_handle)
        server, cli = _locate_server(extracted)

        _report(progress, 0.78, "Preparing the native runtime")
        shutil.rmtree(staging, ignore_errors=True)
        staging.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(server.parent, staging)
        staged_server = staging / server.name
        staged_cli = staging / cli.name
        _make_executable(staged_server)
        _make_executable(staged_cli)

        _raise_if_cancelled(cancel_event)
        _report(progress, 0.88, "Checking the native runtime")
        _run_self_check(staged_server, staged_cli, log_handle)

        _raise_if_cancelled(cancel_event)
        if final_dir.exists():
            os.replace(final_dir, backup)
        try:
            os.replace(staging, final_dir)
        except Exception:
            if backup.exists():
                os.replace(backup, final_dir)
            raise
        shutil.rmtree(backup, ignore_errors=True)
        _make_executable(final_dir / server.name)
        _make_executable(final_dir / cli.name)
        published = final_dir / server.name
        _report(progress, 0.97, "Native runtime is ready")
        return published
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
        if published is None:
            shutil.rmtree(staging, ignore_errors=True)
            shutil.rmtree(backup, ignore_errors=True)


def probe_audiocpp_devices(server_bin: Path) -> List[Dict[str, Any]]:
    """Return the devices listed by ``audiocpp_server --list-devices``."""
    try:
        proc = subprocess.run(
            [str(server_bin), "--list-devices"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except FileNotFoundError as exc:
        raise RuntimeError(f"The native runtime binary {server_bin} was not found.") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("The native runtime did not list devices within 10 seconds.") from exc
    stdout = proc.stdout or ""
    devices: List[Dict[str, Any]] = []
    for line in stdout.splitlines():
        match = _DEVICE_LINE.match(line)
        if not match:
            continue
        backend = match.group("backend").lower()
        if backend == "rocm":
            backend = "hip"
        name = (match.group("quoted") or match.group("bare") or "").strip()
        kind = (match.group("kind") or ("CPU" if backend == "cpu" else "GPU")).upper()
        try:
            device_index = int(match.group("device"))
        except (TypeError, ValueError):
            device_index = 0
        devices.append(
            {
                "backend": backend,
                "device": device_index,
                "name": name or ("CPU" if kind == "CPU" else f"{match.group('backend')} {device_index}"),
                "kind": kind,
            }
        )
    return devices


def select_audiocpp_device(
    devices: List[Dict[str, Any]], *, prefer_gpu: bool = True
) -> Tuple[str, int, str]:
    """Pick the best device from a probe result.

    GPUs are preferred in the order Metal, CUDA, Vulkan, HIP. Any other
    situation falls back to the CPU, which every native build supports.
    """
    if prefer_gpu:
        gpus = [
            item
            for item in devices or ()
            if str(item.get("kind") or "").upper() == "GPU"
        ]
        for backend in AUDIOCPP_GPU_PREFERENCE:
            for item in gpus:
                if str(item.get("backend") or "").lower() == backend:
                    try:
                        index = int(item.get("device") or 0)
                    except (TypeError, ValueError):
                        index = 0
                    name = str(item.get("name") or backend.upper())
                    return backend, index, name
    return "cpu", 0, "CPU"


__all__ = [
    "AUDIOCPP_ASSETS",
    "AUDIOCPP_GH_REPO",
    "AUDIOCPP_GPU_PREFERENCE",
    "AUDIOCPP_RELEASE_BASE_URL",
    "AUDIOCPP_VERSION",
    "AUDIOCPP_VERSION_DIR",
    "AudioCppInstallCancelled",
    "audiocpp_asset",
    "audiocpp_asset_url",
    "audiocpp_cli_binary_name",
    "audiocpp_server_binary_name",
    "current_platform_slug",
    "find_installed_audiocpp_binary",
    "install_audiocpp_runtime",
    "probe_audiocpp_devices",
    "select_audiocpp_device",
]
