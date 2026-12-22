"""Cross-platform native runtime provisioning for ``0xShug0/audio.cpp``.

Every local TTS engine and the shared forced aligner use one native runner.
Release assets are discovered from the GitHub Releases API, classified into
runnable binaries and companion CUDA runtime archives, verified by size and
SHA-256, extracted safely and published atomically.  Nothing here creates a
Python environment or installs PyTorch.
"""

from __future__ import annotations

import ctypes.util
import datetime as _dt
import hashlib
import json
import os
import platform
import posixpath
import re
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import threading
import urllib.error
import urllib.request
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import urlsplit

from abogen.application.engines.errors import AudioCppInstallCancelled
from abogen.domain.path_utils import atomic_write_text, is_path_within, sha256_file

AUDIOCPP_GH_REPO = "0xShug0/audio.cpp"
AUDIOCPP_RELEASE_TAG = "v0.9.9"
AUDIOCPP_VERSION = AUDIOCPP_RELEASE_TAG
AUDIOCPP_PINNED_VERSION = AUDIOCPP_RELEASE_TAG.lstrip("v")
AUDIOCPP_VERSION_DIR = AUDIOCPP_PINNED_VERSION
AUDIOCPP_PINNED_VERSION_TUPLE: Tuple[int, int, int] = tuple(
    int(part) for part in AUDIOCPP_PINNED_VERSION.split(".", 2)[:3]
)  # type: ignore[assignment]
AUDIOCPP_RELEASES_API_URL = (
    f"https://api.github.com/repos/{AUDIOCPP_GH_REPO}/releases/tags/{AUDIOCPP_RELEASE_TAG}"
)
AUDIOCPP_RELEASE_DOWNLOAD_BASE = (
    f"https://github.com/{AUDIOCPP_GH_REPO}/releases/download"
)
AUDIOCPP_DEFAULT_BACKEND: Dict[str, str] = {
    "linux-x64": "vulkan",
    "windows-x64": "vulkan",
    "darwin-arm64": "metal",
    "darwin-x64": "cpu",
}
AUDIOCPP_GPU_PREFERENCE: Tuple[str, ...] = ("metal", "cuda", "vulkan", "hip")
AUDIOCPP_BACKEND_ORDER: Tuple[str, ...] = ("metal", "cuda", "vulkan", "rocm", "cpu")
INSTALL_METADATA_FILENAME = "install.json"
RUNTIME_CACHE_FILENAME = "release-catalog.json"

_DOWNLOAD_CHUNK_BYTES = 256 * 1024
_DEVICE_LINE = re.compile(
    r"^\s*(?P<backend>Vulkan|Metal|CUDA|HIP|ROCm|CPU)\s*:\s*(?P<device>\d+)"
    r"\s*(?:\"(?P<quoted>[^\"]*)\"|(?P<bare>[^\s\[]+))?"
    r"\s*(?:\[(?P<kind>GPU|CPU)\])?",
    re.IGNORECASE,
)
_GLIBC_LINE = re.compile(r"(GLIBCXX?_\d+(?:\.\d+)+)[^\n]*not found", re.IGNORECASE)
_MISSING_SHARED_LIBRARY_LINE = re.compile(
    r"(?:error while loading shared libraries:\s*(?P<library>[^:\s]+):\s*"
    r"cannot open shared object file|"
    r"The code execution cannot proceed because (?P<windows_library>[^.\s][^:]*?) "
    r"was not found)",
    re.IGNORECASE,
)
_VERSION_LINE = re.compile(r"v?(\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?)")
_SEMVER_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)")
_BINARY_ASSET_RE = re.compile(
    r"^(?P<prefix>.+?)-bin-(?P<os>ubuntu|windows|macos)-(?P<arch>x64|arm64)-"
    r"(?P<variant>.+?)\.(?P<ext>tar\.gz|zip)$",
    re.IGNORECASE,
)
_CUDART_ASSET_RE = re.compile(
    r"^(?P<prefix>.+?)-cudart-(?P<os>ubuntu|windows)-(?P<arch>x64)-"
    r"cuda(?P<version>\d+(?:\.\d+)*)\.(?P<ext>tar\.gz|zip)$",
    re.IGNORECASE,
)
_CUDA_VERSION_RE = re.compile(r"^cuda(?P<version>\d+(?:\.\d+)*)(?:-(?P<suffix>.+))?$")
_LIBRARY_ASSET_RE = re.compile(r"^(?:.+?-)?lib-(?P<rest>.+)\.(?:tar\.gz|zip)$", re.IGNORECASE)
_EXAMPLE_ASSET_RE = re.compile(r"server-config-examples", re.IGNORECASE)
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

_OS_SLUGS = {"ubuntu": "linux", "windows": "windows", "macos": "darwin"}
_SOFTWARE_VULKAN_MARKERS = ("llvmpipe", "lavapipe", "swiftshader")

#: Minimal bootstrap metadata so status and backend selection work offline
#: before the GitHub Releases API has been queried.  Actual installs always
#: refresh the catalog from the API (or an explicitly supplied catalog).
_BOOTSTRAP_RELEASE_TAG = AUDIOCPP_RELEASE_TAG
_BOOTSTRAP_ASSET_NAMES: Tuple[str, ...] = (
    "audio-v0.9.9-bin-macos-arm64-metal.tar.gz",
    "audio-v0.9.9-bin-macos-x64-cpu.tar.gz",
    "audio-v0.9.9-bin-ubuntu-x64-cpu-portable.tar.gz",
    "audio-v0.9.9-bin-ubuntu-x64-cpu.tar.gz",
    "audio-v0.9.9-bin-ubuntu-x64-cuda12.8-colab.tar.gz",
    "audio-v0.9.9-bin-ubuntu-x64-rocm10.0.0-rocblas-test.tar.gz",
    "audio-v0.9.9-bin-ubuntu-x64-rocm10.0.0-test.tar.gz",
    "audio-v0.9.9-bin-ubuntu-x64-vulkan-portable.tar.gz",
    "audio-v0.9.9-bin-ubuntu-x64-vulkan.tar.gz",
    "audio-v0.9.9-bin-windows-x64-cpu-portable.zip",
    "audio-v0.9.9-bin-windows-x64-cpu.zip",
    "audio-v0.9.9-bin-windows-x64-cuda12.4.zip",
    "audio-v0.9.9-bin-windows-x64-cuda13.3.zip",
    "audio-v0.9.9-bin-windows-x64-rocm10.0.0-rocblas-test.zip",
    "audio-v0.9.9-bin-windows-x64-rocm10.0.0-test.zip",
    "audio-v0.9.9-bin-windows-x64-vulkan-portable.zip",
    "audio-v0.9.9-bin-windows-x64-vulkan.zip",
    "audio-v0.9.9-cudart-ubuntu-x64-cuda12.8.tar.gz",
    "audio-v0.9.9-cudart-ubuntu-x64-cuda13.3.tar.gz",
    "audio-v0.9.9-cudart-windows-x64-cuda12.4.zip",
    "audio-v0.9.9-cudart-windows-x64-cuda13.3.zip",
    "audio-v0.9.9-lib-macos-arm64-metal.tar.gz",
    "audio-v0.9.9-lib-macos-x64-cpu.tar.gz",
    "audio-v0.9.9-lib-ubuntu-x64-cpu-portable.tar.gz",
    "audio-v0.9.9-lib-ubuntu-x64-cpu.tar.gz",
    "audio-v0.9.9-lib-ubuntu-x64-cuda12.8.tar.gz",
    "audio-v0.9.9-lib-ubuntu-x64-cuda13.3.tar.gz",
    "audio-v0.9.9-lib-ubuntu-x64-vulkan-portable.tar.gz",
    "audio-v0.9.9-lib-ubuntu-x64-vulkan.tar.gz",
    "audio-v0.9.9-lib-windows-x64-cpu-portable.zip",
    "audio-v0.9.9-lib-windows-x64-cpu.zip",
    "audio-v0.9.9-lib-windows-x64-cuda12.4.zip",
    "audio-v0.9.9-lib-windows-x64-cuda13.3.zip",
    "audio-v0.9.9-lib-windows-x64-vulkan-portable.zip",
    "audio-v0.9.9-lib-windows-x64-vulkan.zip",
    "audio-v0.9.9-server-config-examples.zip",
)

#: Linux CUDA 12 runtime SONAMEs required by the published CUDA build.
LINUX_CUDA12_RUNTIME_LIBRARIES: Tuple[str, ...] = (
    "libcublas.so.12",
    "libcublasLt.so.12",
    "libcudart.so.12",
    "libcufft.so.11",
)

_CUDA_RUNTIME_LIBRARIES: Dict[Tuple[int, int], Dict[str, Tuple[str, ...]]] = {
    (12, 12): {
        "linux-x64": LINUX_CUDA12_RUNTIME_LIBRARIES,
        "windows-x64": (
            "cublas64_12.dll",
            "cublasLt64_12.dll",
            "cudart64_12.dll",
            "cufft64_11.dll",
        ),
    },
    (13, 13): {
        "linux-x64": (
            "libcublas.so.13",
            "libcublasLt.so.13",
            "libcudart.so.13",
            "libcufft.so.12",
        ),
        "windows-x64": (
            "cublas64_13.dll",
            "cublasLt64_13.dll",
            "cudart64_13.dll",
            "cufft64_12.dll",
        ),
    },
}


_MAX_ARCHIVE_MEMBERS = 10_000
_MAX_ARCHIVE_BYTES = 4 * 1024 * 1024 * 1024  # 4 GB
_ALLOWED_API_HOSTS = frozenset({"api.github.com"})
_ALLOWED_GITHUB_DOWNLOAD_HOSTS = frozenset(
    {"github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com"}
)


class _SafeHttpsRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Reject non-HTTPS redirects and strip Authorization on cross-host hops."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        parsed = urlsplit(str(newurl or ""))
        if (parsed.scheme or "").lower() != "https" or not parsed.hostname:
            raise urllib.error.URLError(f"Refusing non-HTTPS redirect to {newurl!r}")
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is not None:
            orig_host = (urlsplit(req.full_url).hostname or "").lower()
            next_host = parsed.hostname.lower()
            if orig_host != next_host and next_host not in _ALLOWED_API_HOSTS:
                for hdr in list(new_req.headers.keys()):
                    if hdr.lower() == "authorization":
                        del new_req.headers[hdr]
                for hdr in list(new_req.unredirected_hdrs.keys()):
                    if hdr.lower() == "authorization":
                        del new_req.unredirected_hdrs[hdr]
        return new_req


def _validate_https_url(url: str, *, allowed_hosts: Optional[frozenset[str]] = None) -> str:
    parsed = urlsplit(str(url or "").strip())
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if scheme != "https" or not host:
        raise ValueError(f"Refusing non-HTTPS or invalid URL: {url!r}")
    if allowed_hosts is not None and host not in allowed_hosts:
        raise ValueError(f"Refusing unexpected host {host!r} in URL: {url!r}")
    return url.strip()


def _safe_urlopen(request_or_url: Any, *, timeout: float):
    opener = urllib.request.build_opener(_SafeHttpsRedirectHandler())
    return opener.open(request_or_url, timeout=timeout)


class AudioCppVersionError(RuntimeError):
    """Raised when a binary is older than the required minimum version."""


class UnsupportedAudioCppPlatformError(RuntimeError):
    """Raised when no prebuilt audio.cpp archive exists for this platform."""


class ReleaseCatalogError(RuntimeError):
    """Raised when the GitHub release catalog cannot be loaded or parsed."""


@dataclass(frozen=True)
class ReleaseAsset:
    """One release asset classified by its exact archive family."""

    filename: str
    kind: str  # binary | cudart | library | examples
    size: int = 0
    sha256: str = ""
    url: str = ""
    release_tag: str = ""
    platform_slug: str = ""
    os_name: str = ""
    arch: str = ""
    backend: str = ""
    variant: str = ""
    cuda_version: str = ""
    portable: bool = False
    is_test: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "filename": self.filename,
            "kind": self.kind,
            "size": int(self.size),
            "sha256": self.sha256,
            "url": self.url,
            "release_tag": self.release_tag,
            "platform_slug": self.platform_slug,
            "os_name": self.os_name,
            "arch": self.arch,
            "backend": self.backend,
            "variant": self.variant,
            "cuda_version": self.cuda_version,
            "portable": self.portable,
            "is_test": self.is_test,
        }

    # Historically callers consumed small mappings; keep this explicit helper.
    def as_mapping(self) -> Dict[str, Any]:
        data = self.to_dict()
        return {
            "filename": data["filename"],
            "sha256": data["sha256"],
            "size": data["size"],
            "backend": data["backend"],
            "variant": data["variant"],
            "cuda_version": data["cuda_version"],
            "portable": data["portable"],
            "url": data["url"],
            "release_tag": data["release_tag"],
            "platform_slug": data["platform_slug"],
        }


@dataclass(frozen=True)
class ReleaseCatalog:
    """Classified assets for one audio.cpp GitHub release."""

    tag: str
    assets: Tuple[ReleaseAsset, ...]
    source: str = "api"

    def binaries(
        self,
        platform_slug: Optional[str] = None,
    ) -> Tuple[ReleaseAsset, ...]:
        return tuple(
            asset
            for asset in self.assets
            if asset.kind == "binary"
            and (platform_slug is None or asset.platform_slug == platform_slug)
        )

    def cudarts(self, platform_slug: Optional[str] = None) -> Tuple[ReleaseAsset, ...]:
        return tuple(
            asset
            for asset in self.assets
            if asset.kind == "cudart"
            and (platform_slug is None or asset.platform_slug == platform_slug)
        )

    def binaries_for_backend(
        self,
        platform_slug: str,
        backend: str,
    ) -> Tuple[ReleaseAsset, ...]:
        requested = normalize_backend(backend)
        return tuple(
            asset
            for asset in self.binaries(platform_slug)
            if asset.backend == requested
        )

    def cudart_for(
        self,
        platform_slug: str,
        cuda_version: str,
    ) -> Optional[ReleaseAsset]:
        wanted = str(cuda_version or "").strip()
        if not wanted:
            return None
        matches = [
            asset
            for asset in self.cudarts(platform_slug)
            if asset.cuda_version == wanted
        ]
        return matches[0] if matches else None

    def to_payload(self) -> Dict[str, Any]:
        return {
            "tag_name": self.tag,
            "assets": [
                {
                    "name": asset.filename,
                    "size": int(asset.size),
                    "digest": f"sha256:{asset.sha256}" if asset.sha256 else "",
                    "browser_download_url": asset.url,
                }
                for asset in self.assets
            ],
        }


@dataclass(frozen=True)
class BuildCandidate:
    """One ranked install candidate for a host and requested backend."""

    requested: str
    backend: str
    platform_slug: str
    asset: ReleaseAsset
    variant: str = ""
    cuda_version: str = ""
    portable: bool = False
    cudart_asset: Optional[ReleaseAsset] = None
    reason: str = ""
    fallback: bool = False

    @property
    def asset_filename(self) -> str:
        return self.asset.filename

    @property
    def cudart_filename(self) -> str:
        return self.cudart_asset.filename if self.cudart_asset else ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "requested": self.requested,
            "backend": self.backend,
            "platform_slug": self.platform_slug,
            "asset_filename": self.asset.filename,
            "cudart_asset_filename": self.cudart_filename,
            "variant": self.variant,
            "cuda_version": self.cuda_version,
            "portable": self.portable,
            "reason": self.reason,
            "fallback": self.fallback,
        }


def _parse_digest(value: Any) -> str:
    text = str(value or "").strip().lower()
    if text.startswith("sha256:"):
        text = text[len("sha256:") :]
    return text if _SHA256_RE.fullmatch(text) else ""


def _safe_filename(value: Any) -> str:
    name = str(value or "").strip()
    if not name or "/" in name or "\\" in name or name in {".", ".."}:
        return ""
    return name


def _release_tag_for_prefix(prefix: str, fallback: str) -> str:
    match = re.search(r"(?:^|-)audio-(v[0-9][^\s-]*(?:-[^\s]+)*)$", prefix)
    if match:
        return match.group(1)
    audio = prefix.find("audio-")
    if audio >= 0:
        return prefix[audio + len("audio-") :]
    return fallback


def _classify_asset(
    filename: str,
    *,
    size: int = 0,
    sha256: str = "",
    url: str = "",
    release_tag: str = "",
) -> Optional[ReleaseAsset]:
    name = _safe_filename(filename)
    if not name:
        return None
    tag = str(release_tag or "")
    if _EXAMPLE_ASSET_RE.search(name) or (
        name.lower().endswith("examples.zip")
        and "-lib-" not in name
        and "-bin-" not in name
        and "-cudart-" not in name
    ):
        return ReleaseAsset(
            filename=name,
            kind="examples",
            size=max(0, int(size or 0)),
            sha256=sha256,
            url=url,
            release_tag=tag,
        )
    binary_match = _BINARY_ASSET_RE.match(name)
    if binary_match:
        os_key = binary_match.group("os").lower()
        arch = binary_match.group("arch").lower()
        platform_slug = f"{_OS_SLUGS.get(os_key, os_key)}-{arch}"
        variant = binary_match.group("variant")
        backend = ""
        cuda_version = ""
        portable = False
        is_test = False
        lowered = variant.lower()
        if lowered.startswith("cuda"):
            cuda_match = _CUDA_VERSION_RE.match(variant)
            if cuda_match:
                backend = "cuda"
                cuda_version = cuda_match.group("version")
        elif lowered.startswith("vulkan"):
            backend = "vulkan"
            portable = "portable" in lowered.split("-")
        elif lowered.startswith("cpu"):
            backend = "cpu"
            portable = "portable" in lowered.split("-")
        elif lowered.startswith("metal"):
            backend = "metal"
        elif lowered.startswith("rocm") or lowered.startswith("hip"):
            backend = "rocm"
            is_test = "test" in lowered.split("-")
        asset_tag = tag or _release_tag_for_prefix(
            binary_match.group("prefix"), _BOOTSTRAP_RELEASE_TAG
        )
        return ReleaseAsset(
            filename=name,
            kind="binary",
            size=max(0, int(size or 0)),
            sha256=sha256,
            url=url,
            release_tag=asset_tag,
            platform_slug=platform_slug,
            os_name=os_key,
            arch=arch,
            backend=backend,
            variant=variant,
            cuda_version=cuda_version,
            portable=portable,
            is_test=is_test,
        )
    cudart_match = _CUDART_ASSET_RE.match(name)
    if cudart_match:
        os_key = cudart_match.group("os").lower()
        arch = cudart_match.group("arch").lower()
        platform_slug = f"{_OS_SLUGS.get(os_key, os_key)}-{arch}"
        asset_tag = tag or _release_tag_for_prefix(
            cudart_match.group("prefix"), _BOOTSTRAP_RELEASE_TAG
        )
        return ReleaseAsset(
            filename=name,
            kind="cudart",
            size=max(0, int(size or 0)),
            sha256=sha256,
            url=url,
            release_tag=asset_tag,
            platform_slug=platform_slug,
            os_name=os_key,
            arch=arch,
            backend="cudart",
            variant=f"cuda{cudart_match.group('version')}",
            cuda_version=cudart_match.group("version"),
        )
    lib_match = _LIBRARY_ASSET_RE.match(name)
    if lib_match or (
        "-lib-" in name and name.lower().endswith((".tar.gz", ".zip"))
    ):
        return ReleaseAsset(
            filename=name,
            kind="library",
            size=max(0, int(size or 0)),
            sha256=sha256,
            url=url,
            release_tag=tag,
        )
    return None


def parse_release_payload(payload: Mapping[str, Any], *, source: str = "api") -> ReleaseCatalog:
    """Parse a GitHub Releases API payload into a classified catalog."""
    if not isinstance(payload, Mapping):
        raise ReleaseCatalogError("The audio.cpp release catalogue is not a JSON object.")
    tag = str(payload.get("tag_name") or payload.get("tag") or "").strip()
    raw_assets = payload.get("assets")
    if not isinstance(raw_assets, (list, tuple)):
        raise ReleaseCatalogError("The audio.cpp release catalogue has no asset list.")
    assets: List[ReleaseAsset] = []
    for raw in raw_assets:
        if not isinstance(raw, Mapping):
            continue
        name = _safe_filename(raw.get("name") or raw.get("filename"))
        if not name:
            continue
        size_raw = raw.get("size") or 0
        try:
            size = max(0, int(size_raw))
        except (TypeError, ValueError):
            size = 0
        digest = _parse_digest(raw.get("digest"))
        url = str(
            raw.get("browser_download_url")
            or raw.get("url")
            or (
                f"{AUDIOCPP_RELEASE_DOWNLOAD_BASE}/{tag}/{name}" if tag else ""
            )
        ).strip()
        asset = _classify_asset(
            name, size=size, sha256=digest, url=url, release_tag=tag
        )
        if asset is not None:
            assets.append(asset)
    return ReleaseCatalog(tag=tag, assets=tuple(assets), source=source)


def parse_release_assets(
    payload: Mapping[str, Any],
    *,
    source: str = "api",
) -> ReleaseCatalog:
    """Alias with an explicit name for tests and external callers."""
    return parse_release_payload(payload, source=source)


def _bootstrap_catalog() -> ReleaseCatalog:
    payload = {
        "tag_name": _BOOTSTRAP_RELEASE_TAG,
        "assets": [
            {
                "name": name,
                "size": 0,
                "digest": "",
                "browser_download_url": (
                    f"{AUDIOCPP_RELEASE_DOWNLOAD_BASE}/{_BOOTSTRAP_RELEASE_TAG}/{name}"
                ),
            }
            for name in _BOOTSTRAP_ASSET_NAMES
        ],
    }
    return parse_release_payload(payload, source="bootstrap")


_BOOTSTRAP_CACHE: Optional[ReleaseCatalog] = None
_RELEASE_CACHE: Optional[ReleaseCatalog] = None
_RELEASE_CACHE_LOCK = threading.RLock()

_PROBE_CACHE_LOCK = threading.RLock()
_VERSION_CACHE: Dict[Tuple[str, Optional[int], Optional[int]], str] = {}
_BINARY_CACHE: Dict[Tuple[str, str, Tuple[Tuple[str, Optional[int]], ...]], Optional[Path]] = {}


def invalidate_probe_cache() -> None:
    """Clear cached binary discovery and version probe results."""
    with _PROBE_CACHE_LOCK:
        _VERSION_CACHE.clear()
        _BINARY_CACHE.clear()


def bundled_release_catalog() -> ReleaseCatalog:
    global _BOOTSTRAP_CACHE
    with _RELEASE_CACHE_LOCK:
        if _BOOTSTRAP_CACHE is None:
            _BOOTSTRAP_CACHE = _bootstrap_catalog()
        return _BOOTSTRAP_CACHE


def reset_release_cache() -> None:
    global _RELEASE_CACHE
    with _RELEASE_CACHE_LOCK:
        _RELEASE_CACHE = None


def _default_release_fetcher(url: str, timeout: float) -> Mapping[str, Any]:
    safe_url = _validate_https_url(url, allowed_hosts=_ALLOWED_API_HOSTS)
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "Abogen-audio.cpp-runtime",
    }
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(safe_url, headers=headers)
    with _safe_urlopen(request, timeout=timeout) as response:
        raw = response.read()
    try:
        payload = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise ReleaseCatalogError(
            f"The audio.cpp release API returned invalid JSON: {exc}"
        ) from exc
    if not isinstance(payload, Mapping):
        raise ReleaseCatalogError("The audio.cpp release API returned a non-object payload.")
    return payload


def fetch_release_catalog(
    *,
    url: str = AUDIOCPP_RELEASES_API_URL,
    timeout: float = 20.0,
    refresh: bool = False,
    fetcher: Optional[Callable[[str, float], Mapping[str, Any]]] = None,
    cache_path: Optional[Path | str] = None,
) -> ReleaseCatalog:
    """Load and classify the pinned audio.cpp release from the GitHub API."""
    global _RELEASE_CACHE
    expected_tag = AUDIOCPP_RELEASE_TAG if url == AUDIOCPP_RELEASES_API_URL else ""
    with _RELEASE_CACHE_LOCK:
        if not refresh and _RELEASE_CACHE is not None:
            if not expected_tag or _RELEASE_CACHE.tag == expected_tag:
                return _RELEASE_CACHE
            _RELEASE_CACHE = None

    cache_file = Path(cache_path).expanduser() if cache_path else None
    cached_payload: Optional[Mapping[str, Any]] = None
    if cache_file is not None and cache_file.is_file():
        try:
            raw = json.loads(cache_file.read_text(encoding="utf-8"))
            if isinstance(raw, Mapping):
                cached_tag = str(raw.get("tag_name") or "").strip()
                if expected_tag and cached_tag != expected_tag:
                    cached_payload = None
                else:
                    cached_payload = raw
                    if not refresh:
                        catalog = parse_release_payload(raw, source="cache")
                        with _RELEASE_CACHE_LOCK:
                            _RELEASE_CACHE = catalog
                        return catalog
        except Exception:
            cached_payload = None

    try:
        if fetcher is not None:
            payload = fetcher(url, timeout)
        else:
            payload = _default_release_fetcher(url, timeout)
        catalog = parse_release_payload(payload, source="api")
    except Exception as exc:
        if cached_payload is not None:
            catalog = parse_release_payload(cached_payload, source="cache")
            with _RELEASE_CACHE_LOCK:
                _RELEASE_CACHE = catalog
            return catalog
        raise ReleaseCatalogError(
            "Could not read the audio.cpp release catalogue from GitHub: "
            f"{exc}. Check the network connection and retry."
        ) from exc

    with _RELEASE_CACHE_LOCK:
        _RELEASE_CACHE = catalog
    if cache_file is not None:
        try:
            atomic_write_text(
                cache_file,
                json.dumps(catalog.to_payload(), ensure_ascii=False, indent=2),
                encoding="utf-8",
                mode=0o644,
            )
        except OSError:
            pass
    return catalog


def platform_slug_for(system: str, machine: str) -> Optional[str]:
    """Return the release slug for an OS/machine pair, or ``None``."""
    system_key = str(system or "").strip().lower()
    machine_key = str(machine or "").strip().lower()
    if system_key == "linux":
        if machine_key in {"x86_64", "amd64"}:
            return "linux-x64"
        return None
    if system_key in {"win32", "windows"}:
        if machine_key in {"amd64", "x86_64"}:
            return "windows-x64"
        return None
    if system_key == "darwin":
        if machine_key in {"arm64", "aarch64"}:
            return "darwin-arm64"
        if machine_key in {"x86_64", "amd64"}:
            return "darwin-x64"
        return None
    return None


def current_platform_slug() -> Optional[str]:
    """Return the release slug for this computer, or ``None`` if unsupported."""
    return platform_slug_for(sys.platform, platform.machine())


def supported_platform_description(system: Optional[str] = None, machine: Optional[str] = None) -> str:
    return (
        "Supported audio.cpp targets are Linux x86_64, Windows x86_64, "
        "macOS arm64 and macOS x86_64 "
        f"(detected {system or sys.platform}/{machine or platform.machine()})."
    )


def require_supported_platform(
    system: Optional[str] = None,
    machine: Optional[str] = None,
) -> str:
    actual_system = system if system is not None else sys.platform
    actual_machine = machine if machine is not None else platform.machine()
    slug = platform_slug_for(actual_system, actual_machine)
    if slug is None:
        raise UnsupportedAudioCppPlatformError(
            "The audio.cpp native runtime has no prebuilt archive for this computer. "
            + supported_platform_description(actual_system, actual_machine)
            + " Install a custom audio.cpp binary and set audiocpp_binary_path in Settings."
        )
    return slug


def audiocpp_server_binary_name() -> str:
    return "audiocpp_server.exe" if os.name == "nt" else "audiocpp_server"


def audiocpp_cli_binary_name() -> str:
    return "audiocpp_cli.exe" if os.name == "nt" else "audiocpp_cli"


def normalize_backend(value: str) -> str:
    """Normalize backend aliases to audio.cpp asset keys."""
    raw = str(value or "").strip().lower()
    if raw in {"", "auto"}:
        return "auto"
    if raw in {"rocm", "hip"}:
        return "rocm"
    if raw in {"nv", "nvidia"}:
        return "cuda"
    if raw in {"gpu"}:
        return "vulkan"
    return raw


def _ordered_unique(values: Iterable[str]) -> Tuple[str, ...]:
    seen: set[str] = set()
    ordered: List[str] = []
    for value in values:
        if value and value not in seen:
            seen.add(value)
            ordered.append(value)
    return tuple(ordered)


def available_backends(
    platform_slug: Optional[str] = None,
    *,
    catalog: Optional[ReleaseCatalog] = None,
) -> Tuple[str, ...]:
    """Return backend keys with a runnable archive for this computer."""
    slug = platform_slug or current_platform_slug()
    if not slug:
        return ()
    source = catalog or bundled_release_catalog()
    present = {asset.backend for asset in source.binaries(slug) if asset.backend}
    return tuple(backend for backend in AUDIOCPP_BACKEND_ORDER if backend in present)


def choose_asset_for_backend(
    backend: str,
    *,
    platform_slug: Optional[str] = None,
    catalog: Optional[ReleaseCatalog] = None,
    avx512_supported: bool = False,
) -> Optional[ReleaseAsset]:
    """Pick the safest runnable asset for a backend without ranking hardware."""
    slug = platform_slug or current_platform_slug()
    if not slug:
        return None
    source = catalog or bundled_release_catalog()
    requested = normalize_backend(backend)
    if requested == "auto":
        requested = AUDIOCPP_DEFAULT_BACKEND.get(slug, "cpu")
    assets = list(source.binaries_for_backend(slug, requested))
    if not assets:
        if slug == "darwin-arm64" and requested == "cpu":
            assets = list(source.binaries_for_backend(slug, "metal"))
        else:
            return None
    if slug in {"linux-x64", "windows-x64"} and requested in {"cpu", "vulkan"}:
        ordered = _variant_assets(assets, avx512_supported=avx512_supported)
        return ordered[0] if ordered else None
    assets.sort(key=lambda asset: (_cuda_version_tuple(asset.cuda_version) or (0,), asset.filename), reverse=True)
    return assets[0]


def asset_for_backend(
    backend: str,
    *,
    platform_slug: Optional[str] = None,
    catalog: Optional[ReleaseCatalog] = None,
    avx512_supported: bool = False,
) -> Optional[Dict[str, Any]]:
    """Return the release asset mapping for ``backend`` or ``None``."""
    asset = choose_asset_for_backend(
        backend,
        platform_slug=platform_slug,
        catalog=catalog,
        avx512_supported=avx512_supported,
    )
    return asset.as_mapping() if asset is not None else None


def audiocpp_asset(
    platform_slug: Optional[str] = None,
    backend: str = "auto",
    *,
    catalog: Optional[ReleaseCatalog] = None,
) -> Optional[Dict[str, Any]]:
    return asset_for_backend(backend, platform_slug=platform_slug, catalog=catalog)


def audiocpp_asset_url(
    platform_slug: Optional[str] = None,
    backend: str = "auto",
    *,
    catalog: Optional[ReleaseCatalog] = None,
) -> str:
    asset = audiocpp_asset(platform_slug, backend=backend, catalog=catalog)
    if asset is None:
        return ""
    if asset.get("url"):
        return str(asset["url"])
    source = catalog or bundled_release_catalog()
    return f"{AUDIOCPP_RELEASE_DOWNLOAD_BASE}/{source.tag}/{asset['filename']}"


def parse_version(value: Any) -> Optional[Tuple[int, int, int]]:
    """Parse the first semantic version in ``value``."""
    text = str(value or "").strip()
    match = _SEMVER_RE.search(text)
    if match is None:
        return None
    try:
        return int(match.group(1)), int(match.group(2)), int(match.group(3))
    except (TypeError, ValueError):
        return None


def _cuda_version_tuple(value: Any) -> Optional[Tuple[int, ...]]:
    text = str(value or "").strip()
    if not text:
        return None
    parts = text.split(".")
    if not all(part.isdigit() for part in parts):
        return None
    return tuple(int(part) for part in parts)


def version_at_least(
    value: Any,
    minimum: Tuple[int, int, int] = AUDIOCPP_PINNED_VERSION_TUPLE,
) -> bool:
    parsed = parse_version(value)
    return bool(parsed is not None and parsed >= minimum)


def version_matches_pinned(
    value: Any,
    pinned: Tuple[int, int, int] = AUDIOCPP_PINNED_VERSION_TUPLE,
) -> bool:
    parsed = parse_version(value)
    return bool(parsed is not None and parsed == pinned)


def require_pinned_version(
    value: Any,
    *,
    source: str = "audio.cpp",
    custom_path: bool = False,
) -> str:
    """Raise an actionable error when a binary does not match the pinned release."""
    text = str(value or "").strip()
    parsed = parse_version(text)
    if parsed is None:
        raise AudioCppVersionError(
            f"Could not read the {source} version from its output. "
            f"Install {AUDIOCPP_RELEASE_TAG} from Models."
        )
    if parsed != AUDIOCPP_PINNED_VERSION_TUPLE:
        if custom_path:
            raise AudioCppVersionError(
                f"The custom {source} binary reports version {text}, but this version of "
                f"Abogen is pinned to audio.cpp {AUDIOCPP_RELEASE_TAG}. "
                f"Update the custom binary to {AUDIOCPP_RELEASE_TAG} or switch to the "
                "managed runtime in Models."
            )
        if parsed < AUDIOCPP_PINNED_VERSION_TUPLE:
            raise AudioCppVersionError(
                f"{source} reports version {text}, but this version of Abogen requires "
                f"the pinned audio.cpp {AUDIOCPP_RELEASE_TAG} runtime. "
                f"Update audio.cpp to {AUDIOCPP_RELEASE_TAG} from Models."
            )
        raise AudioCppVersionError(
            f"{source} reports version {text}, but this version of Abogen is pinned "
            f"to audio.cpp {AUDIOCPP_RELEASE_TAG}. Reinstall audio.cpp "
            f"{AUDIOCPP_RELEASE_TAG} from Models or update Abogen."
        )
    return text


def compute_capability_number(value: str) -> float:
    text = str(value or "").strip()
    match = re.match(r"(\d+)\.(\d+)", text)
    if not match:
        return 0.0
    return float(f"{int(match.group(1))}.{int(match.group(2))}")


def _driver_version_tuple(value: str) -> Optional[Tuple[int, int]]:
    match = re.match(r"(\d+)(?:\.(\d+))?", str(value or "").strip())
    if not match:
        return None
    return int(match.group(1)), int(match.group(2) or 0)


def _cuda_min_driver(
    version: Tuple[int, ...],
    platform_slug: str = "",
) -> Tuple[int, int]:
    """Return the minimum NVIDIA driver major/minor for a CUDA build.

    CUDA 13.x requires Blackwell-era drivers and Turing (7.5) or newer GPUs.
    CUDA 12.x keeps older GPU support; newer 12.x releases require newer
    drivers, with Windows thresholds slightly higher than Linux.
    """
    major = version[0] if version else 12
    minor = version[1] if len(version) > 1 else 0
    windows = str(platform_slug or "").startswith("windows")
    if major >= 13:
        return 580, 0
    if major == 12:
        if minor >= 8:
            return (571, 0) if windows else (570, 0)
        if minor >= 4:
            return (551, 0) if windows else (550, 0)
        return (527, 0) if windows else (525, 0)
    return 0, 0


def _cuda_asset_compatible(
    asset: ReleaseAsset,
    *,
    driver_version: str,
    compute_capability: str,
    platform_slug: str = "",
) -> bool:
    version = _cuda_version_tuple(asset.cuda_version)
    if not version:
        return False
    major = version[0]
    cc_value = compute_capability_number(compute_capability)
    if major >= 13:
        if cc_value and cc_value < 7.5:
            return False
        if not cc_value:
            # Cannot confirm Turing+ support; prefer CUDA 12.x when present.
            return False
        driver = _driver_version_tuple(driver_version)
        min_driver = _cuda_min_driver(version, platform_slug)
        return bool(driver is not None and driver >= min_driver)
    if cc_value and cc_value < 5.0:
        return False
    driver = _driver_version_tuple(driver_version)
    if driver is None:
        # A working nvidia-smi without a parsable driver version is unusual;
        # allow CUDA 12.x only, never the newer major.
        return major <= 12
    return driver >= _cuda_min_driver(version, platform_slug)


def _variant_assets(
    assets: Sequence[ReleaseAsset],
    *,
    avx512_supported: bool,
) -> List[ReleaseAsset]:
    """Order CPU/Vulkan assets with AVX-512 safety (portable first unless confirmed)."""
    portable = sorted(
        (asset for asset in assets if asset.portable), key=lambda item: item.filename
    )
    standard = sorted(
        (asset for asset in assets if not asset.portable), key=lambda item: item.filename
    )
    if avx512_supported:
        return standard + portable
    return portable + standard


def _build_candidate(
    asset: ReleaseAsset,
    *,
    requested: str,
    catalog: ReleaseCatalog,
    fallback: bool = False,
    reason: str = "",
) -> BuildCandidate:
    cudart_asset = None
    if asset.backend == "cuda" and asset.cuda_version:
        cudart_asset = catalog.cudart_for(asset.platform_slug, asset.cuda_version)
    return BuildCandidate(
        requested=requested,
        backend=asset.backend,
        platform_slug=asset.platform_slug,
        asset=asset,
        variant=asset.variant,
        cuda_version=asset.cuda_version,
        portable=asset.portable,
        cudart_asset=cudart_asset,
        reason=reason,
        fallback=fallback,
    )


def rank_build_candidates(
    *,
    system: str,
    machine: str,
    catalog: Optional[ReleaseCatalog] = None,
    requested_backend: str = "auto",
    cuda_available: bool = False,
    cuda_driver_version: str = "",
    cuda_compute_capability: str = "",
    vulkan_available: bool = False,
    rocm_available: bool = False,
    rocm_runtime_available: bool = False,
    apple_silicon: bool = False,
    avx512_supported: bool = False,
) -> List[BuildCandidate]:
    """Return the deterministic ranked audio.cpp build candidates for a host."""
    slug = require_supported_platform(system, machine)
    source = catalog or bundled_release_catalog()
    requested = normalize_backend(requested_backend)
    if requested not in {"auto", "cuda", "vulkan", "rocm", "metal", "cpu"}:
        requested = "auto"
    binaries = list(source.binaries(slug))

    def backend_assets(backend: str) -> List[ReleaseAsset]:
        return [asset for asset in binaries if asset.backend == backend and asset.backend]

    def add_variant_candidates(backend: str, *, reason: str = "") -> List[BuildCandidate]:
        assets = backend_assets(backend)
        if not assets:
            return []
        if slug in {"linux-x64", "windows-x64"} and backend in {"cpu", "vulkan"}:
            ordered = _variant_assets(assets, avx512_supported=avx512_supported)
        else:
            ordered = sorted(assets, key=lambda item: item.filename)
        return [
            _build_candidate(
                asset,
                requested=requested,
                catalog=source,
                fallback=(requested != "auto" and backend != requested),
                reason=reason,
            )
            for asset in ordered
        ]

    cuda_candidates: List[BuildCandidate] = []
    if cuda_available:
        cuda_assets = [
            asset
            for asset in backend_assets("cuda")
            if _cuda_asset_compatible(
                asset,
                driver_version=cuda_driver_version,
                compute_capability=cuda_compute_capability,
                platform_slug=slug,
            )
        ]
        cuda_assets.sort(
            key=lambda item: _cuda_version_tuple(item.cuda_version) or (0,),
            reverse=True,
        )
        for asset in cuda_assets:
            cuda_candidates.append(
                _build_candidate(asset, requested=requested, catalog=source)
            )

    vulkan_candidates = (
        add_variant_candidates("vulkan") if vulkan_available else []
    )
    cpu_candidates = add_variant_candidates("cpu")
    metal_candidates = add_variant_candidates("metal")

    rocm_candidates: List[BuildCandidate] = []
    if requested == "rocm" and rocm_available and rocm_runtime_available:
        rocm_assets = [
            asset
            for asset in backend_assets("rocm")
            if asset.is_test is False or requested == "rocm"
        ]
        rocm_assets.sort(
            key=lambda item: (
                1 if item.is_test else 0,
                1 if "rocblas" in item.variant else 0,
                item.filename,
            )
        )
        for asset in rocm_assets:
            rocm_candidates.append(
                _build_candidate(asset, requested=requested, catalog=source)
            )

    if slug == "darwin-arm64":
        # The Apple Silicon release archive is the Metal build only.  It also
        # serves CPU execution because no separate CPU archive is published.
        if metal_candidates:
            if requested == "cpu":
                return [
                    BuildCandidate(
                        requested=requested,
                        backend="metal",
                        platform_slug=slug,
                        asset=candidate.asset,
                        variant=candidate.asset.variant,
                        reason="Apple Silicon uses the macOS Metal archive.",
                        fallback=True,
                    )
                    for candidate in metal_candidates
                ]
            if requested not in {"auto", "metal"}:
                return [
                    BuildCandidate(
                        requested=requested,
                        backend="metal",
                        platform_slug=slug,
                        asset=candidate.asset,
                        variant=candidate.asset.variant,
                        reason="Only the Metal archive is published for Apple Silicon.",
                        fallback=True,
                    )
                    for candidate in metal_candidates
                ]
            return metal_candidates
        return cpu_candidates

    if slug == "darwin-x64":
        if requested not in {"auto", "cpu"}:
            return [
                BuildCandidate(
                    requested=requested,
                    backend=candidate.backend,
                    platform_slug=candidate.platform_slug,
                    asset=candidate.asset,
                    variant=candidate.variant,
                    cuda_version=candidate.cuda_version,
                    portable=candidate.portable,
                    cudart_asset=candidate.cudart_asset,
                    reason="Only the CPU archive is published for Intel macOS.",
                    fallback=True,
                )
                for candidate in cpu_candidates
            ]
        return cpu_candidates

    if requested == "cpu":
        return cpu_candidates
    if requested == "metal":
        fallback = cuda_candidates + vulkan_candidates + cpu_candidates
        reason = "Metal is only available on Apple Silicon macOS builds."
        return [_replace_candidate_reason(c, reason) for c in fallback]
    if requested == "rocm":
        if not rocm_candidates:
            reason = (
                "No supported ROCm GPU/runtime was detected; ROCm test builds are "
                "never selected automatically."
            )
            if rocm_available and not rocm_runtime_available:
                reason = (
                    "ROCm libraries were not found on the system loader path; "
                    "install the ROCm runtime or select another backend."
                )
            ordered = vulkan_candidates + cpu_candidates
            return [
                BuildCandidate(
                    requested=candidate.requested,
                    backend=candidate.backend,
                    platform_slug=candidate.platform_slug,
                    asset=candidate.asset,
                    variant=candidate.variant,
                    cuda_version=candidate.cuda_version,
                    portable=candidate.portable,
                    cudart_asset=candidate.cudart_asset,
                    reason=reason,
                    fallback=True,
                )
                for candidate in ordered
            ]
        return rocm_candidates + [
            _replace_candidate_reason(
                c,
                "Fallback if the ROCm build fails its runtime smoke test.",
            )
            for c in (vulkan_candidates + cpu_candidates)
        ]
    if requested == "cuda":
        if not cuda_available:
            reason = "No NVIDIA CUDA GPU was detected; using another available audio.cpp backend."
            return [
                _replace_candidate_reason(c, reason)
                for c in (vulkan_candidates + cpu_candidates)
            ]
        if not cuda_candidates:
            reason = (
                "The NVIDIA GPU, driver or compute capability is not compatible "
                "with any published CUDA audio.cpp build; using another backend."
            )
            return [
                _replace_candidate_reason(c, reason)
                for c in (vulkan_candidates + cpu_candidates)
            ]
        return cuda_candidates + [
            _replace_candidate_reason(
                c,
                "Fallback if the CUDA build fails its runtime smoke test.",
            )
            for c in (vulkan_candidates + cpu_candidates)
        ]
    if requested == "vulkan":
        if not vulkan_available:
            reason = "No hardware Vulkan GPU was detected; using another available backend."
            fallback = cuda_candidates + cpu_candidates
            return [_replace_candidate_reason(c, reason) for c in fallback]
        ordered = vulkan_candidates + [
            _replace_candidate_reason(
                c,
                "Fallback if the Vulkan build fails its runtime smoke test.",
            )
            for c in (cuda_candidates + cpu_candidates)
        ]
        return ordered
    # auto: CUDA -> Vulkan -> CPU (never ROCm test builds implicitly).
    return cuda_candidates + vulkan_candidates + cpu_candidates


def _replace_candidate_reason(candidate: BuildCandidate, reason: str) -> BuildCandidate:
    return BuildCandidate(
        requested=candidate.requested,
        backend=candidate.backend,
        platform_slug=candidate.platform_slug,
        asset=candidate.asset,
        variant=candidate.variant,
        cuda_version=candidate.cuda_version,
        portable=candidate.portable,
        cudart_asset=candidate.cudart_asset,
        reason=candidate.reason or reason,
        fallback=True,
    )


# ---------------------------------------------------------------------------
# CUDA runtime discovery
# ---------------------------------------------------------------------------


def cuda_major_version(cuda_version: str) -> int:
    version = _cuda_version_tuple(cuda_version)
    return version[0] if version else 12


def cuda_runtime_library_names(
    cuda_version: str,
    *,
    platform_slug: Optional[str] = None,
) -> Tuple[str, ...]:
    """Return the CUDA runtime shared libraries for a release version."""
    slug = platform_slug or current_platform_slug() or "linux-x64"
    major = cuda_major_version(cuda_version)
    key = (major, major)
    table = _CUDA_RUNTIME_LIBRARIES.get(key)
    if table is None:
        # Unknown future major: keep the major-matching naming convention.
        if slug.startswith("windows"):
            return (
                f"cublas64_{major}.dll",
                f"cublasLt64_{major}.dll",
                f"cudart64_{major}.dll",
                f"cufft64_{major + 1}.dll",
            )
        return (
            f"libcublas.so.{major}",
            f"libcublasLt.so.{major}",
            f"libcudart.so.{major}",
            f"libcufft.so.{major - 1 if major == 12 else major + 1}",
        )
    names = table.get(slug)
    if names is None:
        # Fallback to Linux naming if called for an unsupported platform key.
        names = table.get("linux-x64", ())
    return tuple(names)


def _loader_library_names() -> set[str]:
    """Return shared-library file names visible to the Linux dynamic loader."""
    found: set[str] = set()
    try:
        proc = subprocess.run(
            ["ldconfig", "-p"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        for line in (proc.stdout or "").splitlines():
            if "=>" not in line:
                continue
            left = line.split("=>", 1)[0].strip()
            if left:
                found.add(left.split()[0])
    except Exception:
        pass
    for raw in (os.environ.get("LD_LIBRARY_PATH") or "").split(os.pathsep):
        directory = raw.strip()
        if not directory or not os.path.isdir(directory):
            continue
        try:
            found.update(os.listdir(directory))
        except OSError:
            continue
    return found


def _extra_library_search_dirs(
    platform_slug: str,
    extra_dirs: Iterable[Path | str] = (),
) -> List[Path]:
    directories: List[Path] = []
    for item in extra_dirs or ():
        if item is None:
            continue
        path = Path(str(item)).expanduser()
        if path.is_dir():
            directories.append(path)
    if platform_slug.startswith("linux"):
        env_dirs = (os.environ.get("LD_LIBRARY_PATH") or "").split(os.pathsep)
        for item in env_dirs:
            if item.strip() and os.path.isdir(item.strip()):
                directories.append(Path(item.strip()))
        patterns = (
            "/usr/local/cuda*/lib64",
            "/usr/local/cuda*/lib",
            "/opt/cuda*/lib64",
            "/opt/cuda*/lib",
            "/usr/local/cuda/lib64",
            "/usr/lib/x86_64-linux-gnu",
            "/usr/lib64",
            "/usr/lib",
        )
        for pattern in patterns:
            for candidate in sorted(Path("/").glob(pattern.lstrip("/"))):
                if candidate.is_dir():
                    directories.append(candidate)
    elif platform_slug.startswith("windows"):
        path_dirs = (os.environ.get("PATH") or "").split(os.pathsep)
        for item in path_dirs:
            if item.strip() and os.path.isdir(item.strip()):
                directories.append(Path(item.strip()))
        for root_name in ("ProgramFiles", "ProgramFiles(x86)"):
            root = os.environ.get(root_name, "")
            if not root:
                continue
            toolkit = Path(root) / "NVIDIA GPU Computing Toolkit" / "CUDA"
            if toolkit.is_dir():
                try:
                    for child in sorted(toolkit.iterdir()):
                        if (child / "bin").is_dir():
                            directories.append(child / "bin")
                except OSError:
                    pass
    elif platform_slug.startswith("darwin"):
        for candidate in ("/opt/homebrew/lib", "/usr/local/lib", "/opt/local/lib"):
            if os.path.isdir(candidate):
                directories.append(Path(candidate))
    seen: set[str] = set()
    unique: List[Path] = []
    for directory in directories:
        try:
            key = str(directory.resolve())
        except OSError:
            key = str(directory)
        if key in seen:
            continue
        seen.add(key)
        unique.append(directory)
    return unique


def missing_cuda_runtime_libraries(
    cuda_version: str = "12.8",
    *,
    platform_slug: Optional[str] = None,
    extra_dirs: Iterable[Path | str] = (),
) -> Tuple[str, ...]:
    """Return CUDA runtime libraries missing for ``cuda_version`` on this host."""
    slug = platform_slug or current_platform_slug()
    if not slug:
        return ()
    names = cuda_runtime_library_names(cuda_version, platform_slug=slug)
    if not names:
        return ()
    directories = _extra_library_search_dirs(slug, extra_dirs)
    found: set[str] = set()
    if slug.startswith("linux"):
        found.update(_loader_library_names())
    for directory in directories:
        for name in names:
            if name in found:
                continue
            if os.path.lexists(directory / name):
                found.add(name)
    if slug.startswith("linux") and not found:
        # Fall back to ctypes lookup only when no filesystem evidence exists.
        for name in names:
            component = name.split(".so", 1)[0][3:] if name.startswith("lib") else name
            hit = ctypes.util.find_library(component)
            if hit:
                found.add(name)
    return tuple(name for name in names if name not in found)


def missing_linux_cuda_runtime_libraries() -> Tuple[str, ...]:
    """Return CUDA 12 runtime libraries missing on Linux (empty elsewhere)."""
    if sys.platform != "linux":
        return ()
    return missing_cuda_runtime_libraries("12.8", platform_slug="linux-x64")


def discover_library_dirs(
    root: Path,
    library_names: Sequence[str],
) -> List[Path]:
    """Find directories below ``root`` containing any of ``library_names``."""
    base = Path(root).expanduser()
    if not base.is_dir():
        return []
    wanted = {str(name) for name in library_names if str(name)}
    found: List[Path] = []
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        dirnames.sort()
        if wanted.intersection(filenames):
            found.append(Path(dirpath))
    found.sort(key=lambda path: (len(path.relative_to(base).parts), str(path)))
    return found


def load_install_metadata(install_dir: Path) -> Optional[Dict[str, Any]]:
    path = Path(install_dir).expanduser() / INSTALL_METADATA_FILENAME
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def install_metadata_path(server_binary: Path) -> Path:
    return Path(server_binary).expanduser().parent / INSTALL_METADATA_FILENAME


def runtime_library_dirs_for_binary(binary: Path) -> List[Path]:
    """Return ordered directories that must be on the loader path for ``binary``."""
    target = Path(binary).expanduser()
    parent = target.parent
    result: List[Path] = [parent]
    metadata = load_install_metadata(parent)
    if metadata:
        for raw in metadata.get("runtime_library_dirs") or ():
            relative = Path(str(raw))
            candidate = (parent / relative).resolve(strict=False)
            try:
                candidate.relative_to(parent.resolve())
            except ValueError:
                continue
            if candidate.is_dir() and candidate not in result:
                result.append(candidate)
    else:
        # A custom/unmanaged binary may sit beside CUDA libraries in lib/ or lib64/.
        for name in (
            "cudart",
            "lib",
            "lib64",
            "bin",
            "runtime",
        ):
            candidate = parent / name
            if candidate.is_dir() and candidate not in result:
                result.append(candidate)
    return result


def runtime_library_env(
    library_dirs: Sequence[Path | str],
    *,
    platform_slug: Optional[str] = None,
    base_env: Optional[Mapping[str, str]] = None,
) -> Dict[str, str]:
    """Return the subprocess-scoped loader environment for ``library_dirs``."""
    slug = platform_slug or current_platform_slug() or ""
    env = dict(base_env if base_env is not None else os.environ)
    if slug.startswith("windows") or (not slug and os.name == "nt"):
        key = "PATH"
        separator = ";"
    elif slug.startswith("darwin") or (not slug and sys.platform == "darwin"):
        key = "DYLD_LIBRARY_PATH"
        separator = ":"
    else:
        key = "LD_LIBRARY_PATH"
        separator = ":"
    entries: List[str] = []
    for item in library_dirs or ():
        if item is None:
            continue
        text = str(Path(str(item)).expanduser())
        if text and text not in entries:
            entries.append(text)
    existing_key = key
    if os.name == "nt" or slug.startswith("windows"):
        for candidate_key in env:
            if str(candidate_key).lower() == key.lower():
                existing_key = str(candidate_key)
                break
    existing = str(env.get(existing_key) or "")
    for item in existing.split(separator):
        if item.strip() and item not in entries:
            entries.append(item)
    return {existing_key: separator.join(entries)} if entries else {}


def compute_hardware_signature(fields: Mapping[str, Any]) -> str:
    """Return a stable hash for the hardware signature recorded at install."""
    canonical = json.dumps(
        {str(k): fields[k] for k in sorted(fields)},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]


# ---------------------------------------------------------------------------
# Download, verification and safe extraction
# ---------------------------------------------------------------------------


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
    destination.parent.mkdir(parents=True, exist_ok=True)
    _log(log_handle, f"Downloading {url}")
    _report(progress, 0.02, "Downloading the audio.cpp runtime")
    written = 0
    try:
        safe_url = _validate_https_url(url)
        with _safe_urlopen(safe_url, timeout=180) as response, open(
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
                        f"Downloading the audio.cpp runtime ({written // (1024 * 1024)} MB)",
                    )
    except AudioCppInstallCancelled:
        destination.unlink(missing_ok=True)
        raise
    except Exception as exc:
        destination.unlink(missing_ok=True)
        raise RuntimeError(f"Could not download the audio.cpp runtime {url}: {exc}") from exc
    _report(progress, 0.56, "Download finished")


def _verify_asset(
    archive: Path,
    *,
    expected_size: int = 0,
    expected_sha256: str = "",
    log_handle: Any = None,
) -> None:
    actual_size = archive.stat().st_size if archive.is_file() else -1
    if expected_size > 0 and actual_size != expected_size:
        archive.unlink(missing_ok=True)
        raise RuntimeError(
            f"The audio.cpp runtime download has the wrong size: expected "
            f"{expected_size} bytes, received {actual_size}. Nothing was installed."
        )
    expected_digest = _parse_digest(expected_sha256)
    if expected_digest:
        actual_sha = sha256_file(archive)
        if actual_sha.lower() != expected_digest:
            archive.unlink(missing_ok=True)
            raise RuntimeError(
                "The audio.cpp runtime download failed its SHA-256 check and was "
                "discarded. Nothing was installed."
            )
        _log(log_handle, f"Verified SHA-256 {actual_sha}")
    elif expected_sha256:
        archive.unlink(missing_ok=True)
        raise RuntimeError(
            "The audio.cpp runtime download has an invalid SHA-256 digest. "
            "Nothing was installed."
        )
    elif actual_size >= 0:
        _log(log_handle, f"Verified size {actual_size} (no SHA-256 digest published)")


def _safe_relative_path(name: str, archive_name: str) -> Path:
    text = str(name or "").replace("\\", "/")
    if text.startswith("/") or (len(text) > 1 and text[1] == ":"):
        raise RuntimeError(f"Refusing an absolute path in {archive_name}: {name}")
    parts = [part for part in text.split("/") if part not in {"", "."}]
    if ".." in parts:
        raise RuntimeError(f"Refusing a path traversal in {archive_name}: {name}")
    return Path(*parts) if parts else Path()


def _safe_symlink_target(member_name: str, linkname: str) -> bool:
    target = str(linkname or "")
    if not target or target.startswith("/") or (len(target) > 1 and target[1] == ":"):
        return False
    member = str(member_name or "").replace("\\", "/")
    base = posixpath.dirname(member)
    combined = posixpath.normpath(posixpath.join(base, target.replace("\\", "/")))
    return combined not in {"", "."} and not combined.startswith("../") and combined != ".."


def _assert_safe_extract_target(destination: Path, relative: Path, archive_name: str) -> Path:
    dest_root = destination.resolve()
    target = destination / relative
    # Reject any pre-existing symlink inside destination along the parent chain.
    cursor = destination
    for part in relative.parts[:-1]:
        cursor = cursor / part
        if cursor.is_symlink():
            raise RuntimeError(f"Refusing symlink parent in {archive_name}: {relative}")
    resolved_target = target.resolve(strict=False)
    if not is_path_within(resolved_target, dest_root):
        raise RuntimeError(f"Refusing path escaping destination in {archive_name}: {relative}")
    return target


def _extract_tarball(archive: Path, destination: Path) -> None:
    archive_name = archive.name
    total_bytes = 0
    member_count = 0
    with tarfile.open(archive, "r:*") as bundle:
        for member in bundle.getmembers():
            member_count += 1
            if member_count > _MAX_ARCHIVE_MEMBERS:
                raise RuntimeError(f"Archive {archive_name} exceeds maximum member limit.")
            relative = _safe_relative_path(member.name, archive_name)
            if not relative.parts:
                continue
            target = _assert_safe_extract_target(destination, relative, archive_name)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            if member.issym():
                if not _safe_symlink_target(member.name, member.linkname):
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                try:
                    if target.exists() or target.is_symlink():
                        target.unlink()
                    os.symlink(member.linkname, target)
                except OSError:
                    continue
                continue
            if member.islnk():
                # Hard links are unnecessary for runtime archives; skip safely.
                continue
            if not member.isfile():
                if member.isdev():
                    raise RuntimeError(
                        f"Refusing a device entry in {archive_name}: {member.name}"
                    )
                continue
            total_bytes += max(0, int(member.size or 0))
            if total_bytes > _MAX_ARCHIVE_BYTES:
                raise RuntimeError(f"Archive {archive_name} exceeds maximum extracted size limit.")
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.is_symlink():
                target.unlink(missing_ok=True)
            source = bundle.extractfile(member)
            if source is None:
                continue
            with source, open(target, "wb") as handle:
                shutil.copyfileobj(source, handle)
            try:
                mode = int(member.mode or 0)
                if mode:
                    os.chmod(target, mode & 0o755)
            except OSError:
                pass


def _extract_zip(archive: Path, destination: Path) -> None:
    archive_name = archive.name
    total_bytes = 0
    member_count = 0
    with zipfile.ZipFile(archive) as bundle:
        for info in bundle.infolist():
            member_count += 1
            if member_count > _MAX_ARCHIVE_MEMBERS:
                raise RuntimeError(f"Archive {archive_name} exceeds maximum member limit.")
            relative = _safe_relative_path(info.filename, archive_name)
            if not relative.parts:
                continue
            mode = (info.external_attr >> 16) & 0xFFFF
            if mode and stat.S_ISLNK(mode):
                # Zip symlinks are not used by the Windows archives; ignore to
                # avoid creating links from untrusted archive content.
                continue
            target = _assert_safe_extract_target(destination, relative, archive_name)
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            if mode and not stat.S_ISREG(mode):
                continue
            total_bytes += max(0, int(info.file_size or 0))
            if total_bytes > _MAX_ARCHIVE_BYTES:
                raise RuntimeError(f"Archive {archive_name} exceeds maximum extracted size limit.")
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.is_symlink():
                target.unlink(missing_ok=True)
            with bundle.open(info) as source, open(target, "wb") as handle:
                shutil.copyfileobj(source, handle)
            try:
                permissions = (mode & 0o755) if mode else 0
                if permissions:
                    os.chmod(target, permissions)
            except OSError:
                pass


def _extract_archive(archive: Path, destination: Path, log_handle: Any = None) -> None:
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


def _locate_server(extracted: Path) -> Tuple[Path, Optional[Path]]:
    """Locate the runtime server and, when present, its companion CLI."""
    server_name = audiocpp_server_binary_name()
    cli_name = audiocpp_cli_binary_name()
    candidates = [
        path for path in extracted.rglob(server_name) if path.is_file()
    ]
    if not candidates:
        raise RuntimeError(
            f"The audio.cpp runtime archive did not contain {server_name}."
        )
    candidates.sort(key=lambda path: (len(path.relative_to(extracted).parts), str(path)))
    server = candidates[0]
    cli = server.with_name(cli_name)
    return server, cli if cli.is_file() else None


def _make_executable(path: Path) -> None:
    try:
        mode = path.stat().st_mode
        os.chmod(path, mode | 0o111 | 0o600)
    except OSError:
        pass


def _parse_device_json(output: str) -> List[Dict[str, Any]]:
    text = str(output or "").strip()
    if not text:
        return []
    payload: Any = None
    try:
        payload = json.loads(text)
    except Exception:
        start = text.find("{")
        end = text.rfind("}")
        if start >= 0 and end > start:
            try:
                payload = json.loads(text[start : end + 1])
            except Exception:
                payload = None
    if not isinstance(payload, Mapping):
        return []
    devices: List[Dict[str, Any]] = []
    raw_devices = payload.get("devices")
    if not isinstance(raw_devices, list):
        return []
    for item in raw_devices:
        if not isinstance(item, Mapping):
            continue
        backend = str(item.get("backend") or "").strip().lower()
        if backend in {"rocm", "hip"}:
            backend = "hip"
        kind = str(item.get("type") or ("cpu" if backend == "cpu" else "gpu")).lower()
        devices.append(
            {
                "backend": backend or "cpu",
                "device": int(item.get("index") or 0),
                "name": str(item.get("description") or item.get("name") or ""),
                "kind": "CPU" if kind in {"cpu"} else "GPU",
                "memory": item.get("memory") or {},
            }
        )
    return devices


def _is_software_vulkan_name(name: str) -> bool:
    lowered = str(name or "").lower()
    return any(marker in lowered for marker in _SOFTWARE_VULKAN_MARKERS)


def _device_matches_backend(
    devices: Sequence[Mapping[str, Any]],
    backend: str,
) -> bool:
    wanted = str(backend or "").strip().lower()
    if wanted in {"rocm", "hip"}:
        accepted = {"hip", "rocm"}
    else:
        accepted = {wanted}
    expected_kind = "CPU" if wanted == "cpu" else "GPU"
    for item in devices:
        if str(item.get("kind") or "").upper() != expected_kind:
            continue
        if str(item.get("backend") or "").lower() not in accepted:
            continue
        if wanted == "vulkan" and _is_software_vulkan_name(str(item.get("name") or "")):
            continue
        return True
    return False


def _run_self_check(
    server: Path,
    cli: Optional[Path],
    log_handle: Any,
    *,
    env: Optional[Mapping[str, str]] = None,
    expected_backend: str = "",
) -> List[Dict[str, Any]]:
    """Run the release JSON device probe using the runtime subprocess env."""
    probe = cli if cli is not None and cli.is_file() else server
    probe_name = probe.name
    _log(log_handle, f"Running {probe_name} --list-devices --json")
    try:
        proc = subprocess.run(
            [str(probe), "--list-devices", "--json"],
            capture_output=True,
            text=True,
            timeout=25,
            check=False,
            env=dict(env) if env is not None else None,
        )
    except FileNotFoundError as exc:
        raise RuntimeError(
            f"The audio.cpp runtime binary {probe_name} could not be started."
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(
            "The audio.cpp runtime did not answer its device check within 25 seconds."
        ) from exc
    output = (proc.stdout or "") + ("\n" + (proc.stderr or "") if proc.stderr else "")
    returncode = int(proc.returncode or 0)
    if returncode != 0:
        match = _GLIBC_LINE.search(output)
        if match:
            raise RuntimeError(
                "The audio.cpp runtime cannot start because this system is missing "
                f"{match.group(1)}. Update the system C library (glibc) or the "
                "C++ runtime (libstdc++) and try again."
            )
        missing_library = _MISSING_SHARED_LIBRARY_LINE.search(output)
        if missing_library:
            library = (
                missing_library.group("library")
                or missing_library.group("windows_library")
                or "a runtime library"
            )
            raise RuntimeError(
                "The audio.cpp runtime cannot start because this system is missing "
                f"the shared library {library}. Repair the audio.cpp runtime to "
                "restore its paired CUDA runtime files, or select Vulkan or CPU."
            )
        if returncode in {-int(signal.SIGILL), 128 + int(signal.SIGILL)}:
            raise RuntimeError(
                "The audio.cpp runtime crashed with an illegal CPU instruction "
                "(SIGILL). This build requires AVX-512 or newer instructions than "
                "this CPU supports; Abogen will use a portable build instead."
            )
        tail = " ".join(output.strip().splitlines()[-3:])[:400]
        raise RuntimeError(
            f"The audio.cpp runtime self-check failed (exit code {returncode})."
            + (f" Details: {tail}" if tail else "")
        )
    devices = _parse_device_json(proc.stdout or "")
    if str(expected_backend or "").strip():
        if not _device_matches_backend(devices, expected_backend):
            device_summary = ", ".join(
                f"{item.get('backend')}:{item.get('name')}" for item in devices
            ) or "no devices"
            raise RuntimeError(
                f"The {expected_backend} audio.cpp build did not enumerate a hardware "
                f"{expected_backend} GPU during its smoke test (found: {device_summary})."
            )
    _log(log_handle, (proc.stdout or "").strip() or "Self-check passed")
    return devices


def _runtime_env_for_dirs(
    library_dirs: Sequence[Path],
    *,
    platform_slug: str,
) -> Dict[str, str]:
    merged = dict(os.environ)
    merged.update(runtime_library_env(library_dirs, platform_slug=platform_slug, base_env=os.environ))
    return merged


def _copy_tree(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Preserve SONAME symlinks in the release payloads.
    shutil.copytree(source, destination, symlinks=True, dirs_exist_ok=True)


def _stage_library_dirs(
    staging: Path,
    *,
    backend: str,
    cuda_version: str,
    platform_slug: str,
) -> List[str]:
    relative_dirs: List[str] = []
    if backend == "cuda" and cuda_version:
        names = cuda_runtime_library_names(cuda_version, platform_slug=platform_slug)
        directories = discover_library_dirs(staging, names)
        for directory in directories:
            relative = directory.relative_to(staging)
            text = str(relative) if str(relative) not in {"", "."} else "."
            if text not in relative_dirs:
                relative_dirs.append(text)
    if "." not in relative_dirs:
        relative_dirs.insert(0, ".")
    return relative_dirs


def _write_install_metadata(
    staging: Path,
    *,
    catalog_tag: str,
    candidate: BuildCandidate,
    cudart_asset: Optional[ReleaseAsset],
    cudart_source: str,
    runtime_library_dirs: Sequence[str],
    hardware_signature: str,
) -> None:
    metadata = {
        "schema_version": 1,
        "release_tag": catalog_tag,
        "pinned_version": AUDIOCPP_PINNED_VERSION,
        "backend": candidate.backend,
        "variant": candidate.variant,
        "cuda_version": candidate.cuda_version,
        "portable": bool(candidate.portable),
        "binary_asset": candidate.asset.to_dict(),
        "cudart_asset": cudart_asset.to_dict() if cudart_asset is not None else None,
        "cudart_source": cudart_source,
        "runtime_library_dirs": list(runtime_library_dirs),
        "hardware_signature": str(hardware_signature or ""),
        "installed_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
    }
    (staging / INSTALL_METADATA_FILENAME).write_text(
        json.dumps(metadata, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def _asset_download_url(asset: ReleaseAsset, catalog_tag: str) -> str:
    url = str(asset.url or "").strip()
    if not url:
        url = f"{AUDIOCPP_RELEASE_DOWNLOAD_BASE}/{catalog_tag}/{asset.filename}"
    trusted_prefix = f"https://github.com/{AUDIOCPP_GH_REPO}/releases/download/"
    if not url.startswith(trusted_prefix):
        raise RuntimeError(
            f"Refusing an audio.cpp runtime download from an untrusted host: {url}"
        )
    return url


def _download_and_verify(
    asset: ReleaseAsset,
    *,
    catalog_tag: str,
    destination: Path,
    progress: Optional[Callable[[float, str], None]],
    cancel_event: Any,
    log_handle: Any,
    progress_span: Tuple[float, float] = (0.0, 1.0),
) -> None:
    url = _asset_download_url(asset, catalog_tag)

    def scaled_progress(ratio: float, message: str) -> None:
        if progress is None:
            return
        start, end = progress_span
        progress(start + (end - start) * max(0.0, min(1.0, ratio)), message)

    _download_asset(
        url,
        destination,
        expected_size=int(asset.size),
        progress=scaled_progress if progress is not None else None,
        cancel_event=cancel_event,
        log_handle=log_handle,
    )
    _verify_asset(
        destination,
        expected_size=int(asset.size),
        expected_sha256=asset.sha256,
        log_handle=log_handle,
    )


def install_build_candidate(
    target_root: Path,
    *,
    temp_root: Path,
    candidate: BuildCandidate,
    catalog_tag: str = "",
    needs_cudart: bool = False,
    reuse_cudart_dir: Optional[Path] = None,
    hardware_signature: str = "",
    progress: Optional[Callable[[float, str], None]] = None,
    cancel_event: Any = None,
    log_handle: Any = None,
) -> Path:
    """Download, verify, extract, smoke-test and publish one ranked candidate."""
    asset = candidate.asset
    cudart_asset = candidate.cudart_asset
    release_tag = catalog_tag or asset.release_tag or _BOOTSTRAP_RELEASE_TAG
    platform_slug = candidate.platform_slug
    target_root = Path(target_root).expanduser()
    temp_root = Path(temp_root).expanduser()
    work_dir = temp_root / f".audiocpp-{uuid.uuid4().hex[:10]}"
    work_dir.mkdir(parents=True, exist_ok=True)
    archive = work_dir / asset.filename
    extracted = work_dir / "extracted"
    final_dir = (
        target_root
        / "audio-cpp"
        / AUDIOCPP_VERSION_DIR
        / platform_slug
        / candidate.backend
    )
    staging = final_dir.with_name(f".{candidate.backend}.tmp-{uuid.uuid4().hex[:8]}")
    backup = final_dir.with_name(f".{candidate.backend}.old-{uuid.uuid4().hex[:8]}")
    published: Optional[Path] = None
    try:
        _raise_if_cancelled(cancel_event)
        _download_and_verify(
            asset,
            catalog_tag=release_tag,
            destination=archive,
            progress=progress,
            cancel_event=cancel_event,
            log_handle=log_handle,
            progress_span=(0.0, 0.55),
        )
        _raise_if_cancelled(cancel_event)
        _report(progress, 0.58, "Extracting the audio.cpp runtime")
        _extract_archive(archive, extracted, log_handle)
        server, cli = _locate_server(extracted)

        _report(progress, 0.68, "Preparing the audio.cpp runtime")
        shutil.rmtree(staging, ignore_errors=True)
        staging.parent.mkdir(parents=True, exist_ok=True)
        _copy_tree(server.parent, staging)
        staged_server = staging / server.name
        staged_cli = staging / cli.name if cli is not None else None
        _make_executable(staged_server)
        if staged_cli is not None:
            _make_executable(staged_cli)

        cudart_used = False
        cudart_source = "none"
        if candidate.backend == "cuda" and candidate.cuda_version:
            if needs_cudart:
                cudart_dest = staging / "cudart"
                reused = False
                if reuse_cudart_dir is not None:
                    existing = Path(reuse_cudart_dir).expanduser()
                    if existing.is_dir():
                        candidate_existing = existing / "cudart"
                        if candidate_existing.is_dir():
                            existing_dirs = discover_library_dirs(
                                candidate_existing,
                                cuda_runtime_library_names(
                                    candidate.cuda_version,
                                    platform_slug=platform_slug,
                                ),
                            )
                            if existing_dirs:
                                _log(log_handle, f"Reusing managed CUDA runtime at {candidate_existing}")
                                _copy_tree(candidate_existing, cudart_dest)
                                reused = True
                if not reused:
                    if cudart_asset is None:
                        raise RuntimeError(
                            f"The {candidate.backend} audio.cpp build needs CUDA "
                            f"{candidate.cuda_version} runtime libraries, but the release "
                            "does not publish a matching cudart archive."
                        )
                    cudart_archive = work_dir / cudart_asset.filename
                    _download_and_verify(
                        cudart_asset,
                        catalog_tag=release_tag,
                        destination=cudart_archive,
                        progress=progress,
                        cancel_event=cancel_event,
                        log_handle=log_handle,
                        progress_span=(0.55, 0.85),
                    )
                    _raise_if_cancelled(cancel_event)
                    _report(progress, 0.86, "Extracting the CUDA runtime")
                    _extract_archive(cudart_archive, cudart_dest, log_handle)
                cudart_used = True
                cudart_source = "managed-reused" if reused else "paired"
            else:
                cudart_source = "system"
        else:
            cudart_used = bool(cudart_asset and candidate.backend == "cuda")

        relative_library_dirs = _stage_library_dirs(
            staging,
            backend=candidate.backend,
            cuda_version=candidate.cuda_version,
            platform_slug=platform_slug,
        )
        if candidate.backend == "cuda" and cudart_used:
            names = cuda_runtime_library_names(
                candidate.cuda_version, platform_slug=platform_slug
            )
            if not discover_library_dirs(staging, names):
                raise RuntimeError(
                    "The extracted CUDA runtime archive did not contain the expected "
                    f"libraries for CUDA {candidate.cuda_version}: {', '.join(names)}."
                )
        _write_install_metadata(
            staging,
            catalog_tag=release_tag,
            candidate=candidate,
            cudart_asset=cudart_asset if cudart_source in {"paired", "managed-reused"} else None,
            cudart_source=cudart_source,
            runtime_library_dirs=relative_library_dirs,
            hardware_signature=hardware_signature,
        )

        library_dirs = [staging]
        for relative in relative_library_dirs:
            candidate_dir = (staging / relative).resolve(strict=False)
            if candidate_dir.is_dir() and candidate_dir not in library_dirs:
                library_dirs.append(candidate_dir)
        probe_env = _runtime_env_for_dirs(library_dirs, platform_slug=platform_slug)
        _raise_if_cancelled(cancel_event)
        _report(progress, 0.90, "Checking the audio.cpp runtime")
        _run_self_check(
            staged_server,
            staged_cli,
            log_handle,
            env=probe_env,
            expected_backend="cuda" if candidate.backend == "cuda" else candidate.backend,
        )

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
        if cli is not None:
            _make_executable(final_dir / cli.name)
        published = final_dir / server.name
        invalidate_probe_cache()
        _report(progress, 0.98, "audio.cpp runtime is ready")
        return published
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
        try:
            if temp_root.is_dir() and not any(temp_root.iterdir()):
                temp_root.rmdir()
        except OSError:
            pass
        if published is None:
            shutil.rmtree(staging, ignore_errors=True)
            shutil.rmtree(backup, ignore_errors=True)


def install_audiocpp_runtime(
    target_root: Path,
    *,
    temp_root: Path,
    backend: str = "auto",
    platform_slug: Optional[str] = None,
    catalog: Optional[ReleaseCatalog] = None,
    catalog_cache_path: Optional[Path | str] = None,
    candidate: Optional[BuildCandidate] = None,
    needs_cudart: Optional[bool] = None,
    reuse_cudart_dir: Optional[Path] = None,
    hardware_signature: str = "",
    progress: Optional[Callable[[float, str], None]] = None,
    cancel_event: Any = None,
    log_handle: Any = None,
) -> Path:
    """Install one backend of audio.cpp (compatibility wrapper around ranked install)."""
    slug = platform_slug or current_platform_slug()
    if slug is None:
        raise UnsupportedAudioCppPlatformError(
            "The audio.cpp native runtime has no build for this computer "
            f"({sys.platform}/{platform.machine()}). "
            + supported_platform_description()
        )
    source = catalog
    if source is None:
        source = fetch_release_catalog(
            cache_path=Path(catalog_cache_path) if catalog_cache_path else None,
            refresh=True,
        )
    if candidate is None:
        normalized = normalize_backend(backend)
        if normalized == "auto":
            normalized = AUDIOCPP_DEFAULT_BACKEND.get(slug, "cpu")
        asset = choose_asset_for_backend(
            normalized,
            platform_slug=slug,
            catalog=source,
            avx512_supported=False,
        )
        if asset is None:
            raise RuntimeError(
                f"No verified audio.cpp {AUDIOCPP_VERSION} asset is available for "
                f"{slug}/{normalized}. Available backends: "
                f"{', '.join(available_backends(slug, catalog=source)) or 'none'}."
            )
        candidate = _build_candidate(
            asset,
            requested=normalized,
            catalog=source,
        )
    if needs_cudart is None and candidate.backend == "cuda":
        needs_cudart = bool(
            missing_cuda_runtime_libraries(
                candidate.cuda_version, platform_slug=candidate.platform_slug
            )
        )
    return install_build_candidate(
        target_root,
        temp_root=temp_root,
        candidate=candidate,
        catalog_tag=source.tag,
        needs_cudart=bool(needs_cudart),
        reuse_cudart_dir=reuse_cudart_dir,
        hardware_signature=hardware_signature,
        progress=progress,
        cancel_event=cancel_event,
        log_handle=log_handle,
    )


# ---------------------------------------------------------------------------
# Installed binary discovery and probing
# ---------------------------------------------------------------------------


def _dir_mtime_ns(path: Path) -> Optional[int]:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


def find_installed_audiocpp_binary(
    runtime_root: Path,
    backend: str = "",
) -> Optional[Path]:
    """Return the installed server binary for ``runtime_root``, when present.

    Results are cached against directory mtimes and cleared on
    :func:`invalidate_probe_cache` so repeated catalog/status checks do not
    walk disk recursively for every engine.
    """
    root = Path(runtime_root).expanduser()
    slug = current_platform_slug()
    requested = normalize_backend(backend)
    version_dir = root / "audio-cpp" / AUDIOCPP_VERSION_DIR
    slug_dir = version_dir / slug if slug else None
    stamp_paths: List[Path] = [root, root / "audio-cpp", version_dir]
    if slug_dir is not None:
        stamp_paths.append(slug_dir)
        if slug_dir.is_dir():
            try:
                for child in slug_dir.iterdir():
                    if child.is_dir():
                        stamp_paths.append(child)
            except OSError:
                pass
    stamps = tuple((str(p), _dir_mtime_ns(p)) for p in stamp_paths)
    cache_key = (str(root), requested, stamps)
    with _PROBE_CACHE_LOCK:
        if cache_key in _BINARY_CACHE:
            return _BINARY_CACHE[cache_key]
    found = _scan_installed_audiocpp_binary(root, requested, slug)
    with _PROBE_CACHE_LOCK:
        if len(_BINARY_CACHE) > 64:
            _BINARY_CACHE.clear()
        _BINARY_CACHE[cache_key] = found
    return found


def _scan_installed_audiocpp_binary(
    root: Path,
    requested: str,
    slug: Optional[str],
) -> Optional[Path]:
    server_name = audiocpp_server_binary_name()
    if requested and requested != "auto":
        if slug:
            candidate = root / "audio-cpp" / AUDIOCPP_VERSION_DIR / slug / requested / server_name
            if candidate.is_file():
                return candidate
        candidate = root / "audio-cpp" / AUDIOCPP_VERSION_DIR / requested / server_name
        if candidate.is_file():
            return candidate
    if slug:
        slug_dir = root / "audio-cpp" / AUDIOCPP_VERSION_DIR / slug
        if slug_dir.is_dir():
            preferred = AUDIOCPP_DEFAULT_BACKEND.get(slug, "cpu")
            direct = [
                slug_dir / requested / server_name,
                slug_dir / preferred / server_name,
                slug_dir / server_name,
            ] if requested and requested not in {"auto"} else [
                slug_dir / preferred / server_name,
                slug_dir / server_name,
            ]
            matches = [path for path in slug_dir.rglob(server_name) if path.is_file()]
            if matches:
                def _rank(path: Path) -> Tuple[str, int, int, str]:
                    metadata = load_install_metadata(path.parent)
                    installed_at = ""
                    has_metadata = 0
                    if metadata:
                        has_metadata = 1
                        installed_at = str(metadata.get("installed_at") or "")
                    return (
                        # Newest verified install wins over an older sibling backend.
                        installed_at,
                        has_metadata,
                        -len(path.relative_to(slug_dir).parts),
                        str(path),
                    )

                matches.sort(key=_rank, reverse=True)
                for candidate in direct:
                    if candidate.is_file():
                        # If another backend has strictly newer metadata, honor it
                        # so fallback installs (for example Vulkan after CUDA)
                        # are actually selected.
                        candidate_meta = load_install_metadata(candidate.parent)
                        candidate_at = (
                            str(candidate_meta.get("installed_at") or "")
                            if candidate_meta
                            else ""
                        )
                        best = matches[0]
                        best_meta = load_install_metadata(best.parent)
                        best_at = (
                            str(best_meta.get("installed_at") or "")
                            if best_meta
                            else ""
                        )
                        if not best_at or not candidate_at or candidate_at >= best_at:
                            return candidate
                        return best
                return matches[0]
    base = root / "audio-cpp"
    if not base.is_dir():
        return None
    matches = [path for path in base.rglob(server_name) if path.is_file()]
    if not matches:
        return None
    matches.sort(key=lambda path: (len(path.relative_to(base).parts), str(path)))
    return matches[0]


def find_reusable_cudart_dir(
    runtimes_dirs: Iterable[Path] | Path,
    *,
    platform_slug: str,
    cuda_version: str,
) -> Optional[Path]:
    """Find an existing managed CUDA directory with matching ``cudart`` libraries.

    Checks the pinned version directory first, then sibling version directories
    under ``audio-cpp/`` so upgrades do not re-download ~500 MB CUDA libraries
    when the CUDA version is unchanged.
    """
    slug = str(platform_slug or "").strip()
    cuda_ver = str(cuda_version or "").strip()
    if not slug or not cuda_ver:
        return None
    roots: List[Path] = (
        [Path(runtimes_dirs)]
        if isinstance(runtimes_dirs, (Path, str))
        else [Path(item) for item in runtimes_dirs]
    )
    required_names = cuda_runtime_library_names(cuda_ver, platform_slug=slug)
    if not required_names:
        return None

    def _matches(cuda_dir: Path) -> bool:
        cudart_sub = cuda_dir / "cudart"
        if not cudart_sub.is_dir():
            return False
        metadata = load_install_metadata(cuda_dir)
        if metadata is not None:
            meta_cuda = str(metadata.get("cuda_version") or "").strip()
            if meta_cuda and meta_cuda != cuda_ver:
                return False
        return bool(discover_library_dirs(cudart_sub, required_names))

    # Prefer the current pinned version directory first.
    for root in roots:
        current = root.expanduser() / "audio-cpp" / AUDIOCPP_VERSION_DIR / slug / "cuda"
        if current.is_dir() and _matches(current):
            return current

    # Then inspect sibling version directories (newest mtime first).
    siblings: List[Tuple[int, Path]] = []
    for root in roots:
        base = root.expanduser() / "audio-cpp"
        if not base.is_dir():
            continue
        try:
            for child in base.iterdir():
                if not child.is_dir() or child.name.startswith("."):
                    continue
                if child.name == AUDIOCPP_VERSION_DIR:
                    continue
                candidate = child / slug / "cuda"
                if candidate.is_dir():
                    try:
                        mtime = candidate.stat().st_mtime_ns
                    except OSError:
                        mtime = 0
                    siblings.append((mtime, candidate))
        except OSError:
            continue
    siblings.sort(key=lambda item: item[0], reverse=True)
    for _mtime, candidate in siblings:
        if _matches(candidate):
            return candidate
    return None


def prune_superseded_runtime_versions(
    runtimes_dirs: Iterable[Path],
    *,
    keep_version_dir: str = AUDIOCPP_VERSION_DIR,
) -> List[Path]:
    """Delete old managed ``audio-cpp/<version>`` folders after a verified upgrade."""
    removed: List[Path] = []
    server_name = audiocpp_server_binary_name()
    seen: set[str] = set()
    for root in runtimes_dirs:
        base = Path(root).expanduser() / "audio-cpp"
        if not base.is_dir():
            continue
        try:
            resolved_base = str(base.resolve())
        except OSError:
            resolved_base = str(base)
        if resolved_base in seen:
            continue
        seen.add(resolved_base)
        try:
            children = list(base.iterdir())
        except OSError:
            continue
        for child in children:
            if not child.is_dir() or child.name.startswith("."):
                continue
            if child.name == keep_version_dir:
                continue
            is_version_dir = parse_version(child.name) is not None
            has_runtime_files = False
            if not is_version_dir:
                try:
                    has_runtime_files = any(
                        child.rglob(INSTALL_METADATA_FILENAME)
                    ) or any(child.rglob(server_name))
                except OSError:
                    has_runtime_files = False
            if not (is_version_dir or has_runtime_files):
                continue
            shutil.rmtree(child, ignore_errors=True)
            removed.append(child)
    return removed


def find_installed_audiocpp_cli(runtime_root: Path) -> Optional[Path]:
    server = find_installed_audiocpp_binary(runtime_root)
    if server is None:
        return None
    cli = server.with_name(audiocpp_cli_binary_name())
    return cli if cli.is_file() else None


def probe_audiocpp_devices(
    server_bin: Path,
    *,
    env: Optional[Mapping[str, str]] = None,
    timeout: float = 10.0,
) -> List[Dict[str, Any]]:
    """Return devices listed by ``audiocpp_server --list-devices``."""
    try:
        proc = subprocess.run(
            [str(server_bin), "--list-devices"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=dict(env) if env is not None else None,
        )
    except FileNotFoundError as exc:
        raise RuntimeError(f"The audio.cpp binary {server_bin} was not found.") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("The audio.cpp binary did not list devices within 10 seconds.") from exc
    json_devices = _parse_device_json(proc.stdout or "")
    if json_devices:
        return json_devices
    devices: List[Dict[str, Any]] = []
    for line in (proc.stdout or "").splitlines():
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
    """Pick the best device in Metal, CUDA, Vulkan, HIP order, else CPU."""
    if prefer_gpu:
        gpus = [
            item
            for item in devices or ()
            if str(item.get("kind") or "").upper() == "GPU"
            and not _is_software_vulkan_name(str(item.get("name") or ""))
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


def query_binary_version(
    binary: Path,
    *,
    timeout: float = 10.0,
    env: Optional[Mapping[str, str]] = None,
) -> str:
    """Run ``binary --version`` and return the version string (cached by file stat)."""
    try:
        resolved = str(Path(binary).expanduser().resolve())
        info = os.stat(resolved)
        cache_key: Tuple[str, Optional[int], Optional[int]] = (
            resolved,
            info.st_mtime_ns,
            info.st_size,
        )
    except OSError:
        resolved = str(binary)
        cache_key = (resolved, None, None)

    with _PROBE_CACHE_LOCK:
        if cache_key in _VERSION_CACHE:
            return _VERSION_CACHE[cache_key]
    try:
        proc = subprocess.run(
            [str(binary), "--version"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=dict(env) if env is not None else None,
        )
    except Exception:
        return ""
    output = "\n".join(
        part for part in ((proc.stdout or ""), (proc.stderr or "")) if part
    )
    match = _VERSION_LINE.search(output)
    version = match.group(1) if match is not None else ""
    if cache_key[1] is not None:
        with _PROBE_CACHE_LOCK:
            if len(_VERSION_CACHE) > 64:
                _VERSION_CACHE.clear()
            _VERSION_CACHE[cache_key] = version
    return version


def probe_runtime_spec_families(binary: Path) -> set[str]:
    """Return model families shipped in the runtime's ``model_specs`` folder.

    Server-only release archives (for example the official Colab CUDA build)
    omit ``audiocpp_cli``, so ``--list-loaders`` cannot be probed. Those
    archives still ship the exact ``model_specs`` tree compiled into that
    runtime. Reading its ``family`` fields gives the manager a reliable
    preflight family list instead of letting the server reject an unsupported
    family with a raw load error later.
    """
    try:
        target = Path(binary).expanduser()
    except (TypeError, ValueError):
        return set()
    candidate_dirs = (
        target.parent / "model_specs",
        target.parent.parent / "model_specs",
        target.parent / "share" / "audio.cpp" / "model_specs",
    )
    for directory in candidate_dirs:
        if not directory.is_dir():
            continue
        families: set[str] = set()
        for path in directory.glob("*.json"):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(payload, Mapping):
                continue
            family = str(payload.get("family") or "").strip().lower()
            if family:
                families.add(family)
        if families:
            return families
    return set()


def probe_supported_families(
    cli_binary: Path,
    *,
    timeout: float = 15.0,
    env: Optional[Mapping[str, str]] = None,
) -> set[str]:
    """Probe model families compiled into a binary via ``--list-loaders``."""
    try:
        proc = subprocess.run(
            [str(cli_binary), "--list-loaders"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=dict(env) if env is not None else None,
        )
    except Exception:
        return set()
    if proc.returncode != 0:
        return set()
    output = "\n".join(
        part for part in ((proc.stdout or ""), (proc.stderr or "")) if part
    )
    families: set[str] = set()
    for line in output.splitlines():
        text = line.strip()
        if not text or text.startswith(("=", "-", "#", "Usage", "Available")):
            continue
        token = re.split(r"[\s,:|>]+", text, maxsplit=1)[0].strip().lower()
        if re.fullmatch(r"[a-z][a-z0-9_]*", token):
            families.add(token)
        for match in re.findall(r"\b[a-z][a-z0-9]*_[a-z0-9_]+\b", text.lower()):
            families.add(match)
    return families


__all__ = [
    "AUDIOCPP_BACKEND_ORDER",
    "AUDIOCPP_DEFAULT_BACKEND",
    "AUDIOCPP_GH_REPO",
    "AUDIOCPP_GPU_PREFERENCE",
    "AUDIOCPP_PINNED_VERSION",
    "AUDIOCPP_PINNED_VERSION_TUPLE",
    "AUDIOCPP_RELEASES_API_URL",
    "AUDIOCPP_RELEASE_DOWNLOAD_BASE",
    "AUDIOCPP_RELEASE_TAG",
    "AUDIOCPP_VERSION",
    "AUDIOCPP_VERSION_DIR",
    "AudioCppInstallCancelled",
    "AudioCppVersionError",
    "BuildCandidate",
    "INSTALL_METADATA_FILENAME",
    "LINUX_CUDA12_RUNTIME_LIBRARIES",
    "ReleaseAsset",
    "ReleaseCatalog",
    "ReleaseCatalogError",
    "RUNTIME_CACHE_FILENAME",
    "UnsupportedAudioCppPlatformError",
    "asset_for_backend",
    "audiocpp_asset",
    "audiocpp_asset_url",
    "audiocpp_cli_binary_name",
    "audiocpp_server_binary_name",
    "available_backends",
    "bundled_release_catalog",
    "choose_asset_for_backend",
    "compute_capability_number",
    "compute_hardware_signature",
    "cuda_major_version",
    "cuda_runtime_library_names",
    "current_platform_slug",
    "discover_library_dirs",
    "fetch_release_catalog",
    "find_installed_audiocpp_binary",
    "find_installed_audiocpp_cli",
    "find_reusable_cudart_dir",
    "install_audiocpp_runtime",
    "install_build_candidate",
    "install_metadata_path",
    "load_install_metadata",
    "missing_cuda_runtime_libraries",
    "missing_linux_cuda_runtime_libraries",
    "normalize_backend",
    "parse_release_assets",
    "parse_release_payload",
    "parse_version",
    "platform_slug_for",
    "probe_audiocpp_devices",
    "probe_runtime_spec_families",
    "probe_supported_families",
    "prune_superseded_runtime_versions",
    "query_binary_version",
    "rank_build_candidates",
    "require_pinned_version",
    "require_supported_platform",
    "reset_release_cache",
    "runtime_library_dirs_for_binary",
    "runtime_library_env",
    "select_audiocpp_device",
    "supported_platform_description",
    "version_at_least",
    "version_matches_pinned",
]
