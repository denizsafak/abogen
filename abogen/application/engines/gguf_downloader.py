"""Direct, resumable GGUF downloads from Hugging Face.

Models are downloaded as individual files straight from the repository into
one configurable models directory. Partial transfers live in ``.part`` files,
resume with HTTP Range requests, report progress/speed/ETA and are published
with an atomic rename only after size (and optional SHA-256) verification.
"""

from __future__ import annotations

import fnmatch
import inspect
import os
import shutil
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import urlsplit

from abogen.application.engines.errors import DownloadCancelled
from abogen.domain.gguf_registry import parse_quant_from_filename
from abogen.domain.model_paths import format_size_bytes
from abogen.domain.path_utils import disk_free_bytes, is_path_within, sha256_file

GgufDownloadCancelled = DownloadCancelled

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class HuggingFaceDownloadError(RuntimeError):
    """Structured network, authentication or disk error for a GGUF download."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 0,
        category: str = "network",
        filename: str = "",
    ) -> None:
        super().__init__(message)
        self.status_code = int(status_code or 0)
        self.category = category
        self.filename = filename


@dataclass(frozen=True)
class DownloadFile:
    """One file to fetch from a Hugging Face repository."""

    path: str
    size_bytes: int = 0
    sha256: str = ""


@dataclass(frozen=True)
class DownloadResult:
    path: Path
    size_bytes: int
    sha256: str
    resumed_bytes: int = 0


def _validate_download_url(raw_url: str, *, label: str = "download URL") -> str:
    parsed = urlsplit(str(raw_url or "").strip())
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if scheme == "https" and host:
        return raw_url.strip()
    if scheme == "http" and host in _LOOPBACK_HOSTS:
        return raw_url.strip()
    raise HuggingFaceDownloadError(
        f"Refusing insecure or invalid {label}: {raw_url!r}",
        category="security",
    )


def _is_trusted_hf_host(url: str) -> bool:
    try:
        target_host = (urlsplit(url).hostname or "").lower()
        endpoint_host = (urlsplit(hf_endpoint()).hostname or "").lower()
        if not target_host:
            return False
        if endpoint_host and target_host == endpoint_host:
            return True
        return target_host == "huggingface.co" or target_host.endswith(".huggingface.co")
    except Exception:
        return False


def hf_endpoint() -> str:
    raw = str(os.environ.get("HF_ENDPOINT") or "https://huggingface.co").strip().rstrip("/")
    parsed = urlsplit(raw)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if scheme == "https" and host:
        return raw
    if scheme == "http" and host in _LOOPBACK_HOSTS:
        return raw
    raise HuggingFaceDownloadError(
        f"Refusing insecure HF_ENDPOINT: {raw!r} (HTTPS required).",
        category="security",
    )


def hf_download_url(
    repo_id: str,
    filename: str,
    *,
    revision: Optional[str] = None,
) -> str:
    """Return the direct Hugging Face resolve URL for one repository file."""
    clean_repo = str(repo_id or "").strip().strip("/")
    clean_file = str(filename or "").strip().lstrip("/")
    rev = str(revision or "main").strip() or "main"
    return f"{hf_endpoint()}/{clean_repo}/resolve/{rev}/{clean_file}"


def _safe_relative_destination(destination: Path, filename: str) -> Path:
    rel = Path(str(filename or "").replace("\\", "/"))
    if rel.is_absolute() or ".." in rel.parts or not rel.parts:
        raise ValueError(f"Unsafe GGUF filename: {filename!r}")
    target = (Path(destination) / rel).resolve()
    root = Path(destination).resolve()
    if not is_path_within(target, root):
        raise ValueError(f"GGUF filename escapes destination: {filename!r}")
    return target


def _build_progress_reporter(
    callback: Optional[Callable[..., Any]],
) -> Optional[Callable[[float, str, float, Optional[float]], None]]:
    """Inspect ``callback`` once and return a fast reporting wrapper."""
    if callback is None:
        return None
    send_speed = False
    send_eta = False
    try:
        parameters = inspect.signature(callback).parameters
        accepts_kwargs = any(
            p.kind is inspect.Parameter.VAR_KEYWORD for p in parameters.values()
        )
        send_speed = accepts_kwargs or "speed_bps" in parameters
        send_eta = accepts_kwargs or "eta_seconds" in parameters
    except (TypeError, ValueError):
        pass

    def _emit(
        ratio: float,
        message: str,
        speed_bps: float = 0.0,
        eta_seconds: Optional[float] = None,
    ) -> None:
        value = max(0.0, min(1.0, float(ratio)))
        try:
            if send_speed or send_eta:
                kwargs: Dict[str, Any] = {}
                if send_speed:
                    kwargs["speed_bps"] = float(speed_bps)
                if send_eta:
                    kwargs["eta_seconds"] = eta_seconds
                callback(value, message, **kwargs)
            else:
                callback(value, message)
        except Exception:
            # Progress callbacks must never break a verified download.
            pass

    return _emit


def _report_progress(
    callback: Optional[Callable[..., Any]],
    ratio: float,
    message: str,
    *,
    speed_bps: float = 0.0,
    eta_seconds: Optional[float] = None,
) -> None:
    reporter = _build_progress_reporter(callback)
    if reporter is not None:
        reporter(ratio, message, speed_bps, eta_seconds)


def _format_bytes(value: float) -> str:
    return format_size_bytes(int(value or 0))


def _format_eta(seconds: Optional[float]) -> str:
    if seconds is None or seconds < 0 or seconds != seconds or seconds == float("inf"):
        return ""
    total = int(round(seconds))
    minutes, secs = divmod(total, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


def _response_status(response: Any) -> int:
    try:
        return int(getattr(response, "status_code", 200) or 0)
    except (TypeError, ValueError):
        return 200


def _response_headers(response: Any) -> Dict[str, str]:
    raw = getattr(response, "headers", {}) or {}
    try:
        return {str(k).lower(): str(v) for k, v in dict(raw).items()}
    except Exception:
        return {}


def _iter_response_chunks(response: Any, chunk_size: int) -> Iterable[bytes]:
    iterator = getattr(response, "iter_bytes", None)
    if callable(iterator):
        for chunk in iterator(chunk_size):
            if chunk:
                yield bytes(chunk)
        return
    raw_iter = getattr(response, "iter_raw", None)
    if callable(raw_iter):
        for chunk in raw_iter(chunk_size):
            if chunk:
                yield bytes(chunk)
        return
    data = getattr(response, "content", None)
    if data is None and callable(getattr(response, "read", None)):
        data = response.read()
    if data:
        yield bytes(data)


class GgufDownloader:
    """Download individual GGUF files from Hugging Face into one models dir."""

    def __init__(
        self,
        *,
        models_dir: Optional[Path] = None,
        token: Optional[str] = None,
        chunk_size: int = 1024 * 1024,
        timeout: float = 120.0,
        client_factory: Optional[Callable[[], Any]] = None,
        max_retries: int = 0,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._models_dir = Path(models_dir).expanduser() if models_dir is not None else None
        self._token = str(token or "").strip()
        self._chunk_size = max(16 * 1024, int(chunk_size))
        self._timeout = float(timeout)
        self._client_factory = client_factory
        self._max_retries = max(0, int(max_retries))
        self._sleep = sleep
        self._clock = clock
        self._lock = threading.RLock()
        self.last_speed_bps = 0.0
        self.last_eta_seconds: Optional[float] = None
        self.last_progress: float = 0.0
        self.last_resumed_bytes: int = 0
        self._tree_cache: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = {}

    # -- paths / disk ---------------------------------------------------

    @property
    def models_dir(self) -> Path:
        if self._models_dir is not None:
            return self._models_dir
        from abogen.domain.model_paths import resolve_gguf_models_dir

        return resolve_gguf_models_dir()

    def _root(self) -> Path:
        return self.models_dir.expanduser().resolve()

    def check_disk_space(self, target: Path, required_bytes: int) -> Tuple[bool, int]:
        """Return ``(ok, free_bytes)`` for the filesystem holding ``target``."""
        free = disk_free_bytes(target)
        if free <= 0:
            return True, 0
        required = max(0, int(required_bytes or 0))
        return free >= required, free

    # -- client helpers -------------------------------------------------

    def _token_for(self, token: Optional[str]) -> str:
        value = str(token if token is not None else self._token or "").strip()
        if value:
            return value
        try:
            from abogen.domain import huggingface_token

            return str(huggingface_token.read_token() or "").strip()
        except Exception:
            return ""

    def _headers(
        self,
        token: Optional[str],
        *,
        url: str = "",
        range_start: int = 0,
    ) -> Dict[str, str]:
        headers = {"Accept": "application/octet-stream", "Accept-Encoding": "identity"}
        if range_start > 0:
            headers["Range"] = f"bytes={int(range_start)}-"
        token_value = self._token_for(token)
        if token_value and (not url or _is_trusted_hf_host(url)):
            headers["Authorization"] = f"Bearer {token_value}"
        return headers

    def _client(self) -> Tuple[Any, bool]:
        if self._client_factory is not None:
            return self._client_factory(), True
        import httpx

        client = httpx.Client(
            follow_redirects=True,
            timeout=self._timeout,
        )
        return client, True

    # -- single file ----------------------------------------------------

    def download_file(
        self,
        repo_id: str,
        filename: str,
        destination: Path,
        *,
        revision: Optional[str] = None,
        expected_size: int = 0,
        expected_sha256: str = "",
        token: Optional[str] = None,
        progress: Optional[Callable[..., Any]] = None,
        cancel_event: Any = None,
        pause_event: Any = None,
        url: Optional[str] = None,
    ) -> DownloadResult:
        """Download one repository file to ``destination`` atomically."""
        destination = Path(destination).expanduser()
        destination.parent.mkdir(parents=True, exist_ok=True)
        part = destination.with_name(destination.name + ".part")
        download_url = _validate_download_url(
            url or hf_download_url(repo_id, filename, revision=revision),
            label="GGUF download URL",
        )
        reporter = _build_progress_reporter(progress)

        if destination.is_file() and expected_size > 0:
            actual = destination.stat().st_size
            if actual == expected_size:
                if expected_sha256 and sha256_file(destination).lower() != expected_sha256.lower():
                    # Remove corrupt local file and re-download cleanly.
                    destination.unlink(missing_ok=True)
                else:
                    with self._lock:
                        self.last_progress = 1.0
                    if reporter is not None:
                        reporter(1.0, f"{destination.name} already downloaded", 0.0, None)
                    return DownloadResult(
                        path=destination,
                        size_bytes=actual,
                        sha256=expected_sha256.lower(),
                        resumed_bytes=0,
                    )

        existing_part = part.stat().st_size if part.is_file() else 0
        if expected_size > 0 and existing_part == expected_size:
            try:
                if expected_sha256 and sha256_file(part).lower() != expected_sha256.lower():
                    part.unlink(missing_ok=True)
                else:
                    os.replace(part, destination)
                    with self._lock:
                        self.last_progress = 1.0
                    if reporter is not None:
                        reporter(1.0, f"{destination.name} downloaded", 0.0, None)
                    return DownloadResult(
                        path=destination,
                        size_bytes=existing_part,
                        sha256=expected_sha256.lower(),
                        resumed_bytes=existing_part,
                    )
            except OSError:
                pass
        remaining = max(0, int(expected_size) - existing_part) if expected_size > 0 else 0
        if remaining > 0:
            ok, free = self.check_disk_space(destination, remaining)
            if not ok:
                raise HuggingFaceDownloadError(
                    f"Not enough disk space to download {filename}: need "
                    f"{_format_bytes(remaining)} more, only {_format_bytes(free)} free.",
                    category="disk",
                    filename=filename,
                )

        attempts = self._max_retries + 1
        last_error: Optional[BaseException] = None
        for attempt in range(attempts):
            try:
                while True:
                    result = self._download_file_once(
                        download_url=download_url,
                        destination=destination,
                        part=part,
                        filename=filename,
                        expected_size=int(expected_size or 0),
                        expected_sha256=str(expected_sha256 or ""),
                        token=token,
                        reporter=reporter,
                        cancel_event=cancel_event,
                        pause_event=pause_event,
                    )
                    if result is not None:
                        return result
                    # Stream closed cleanly for pause; wait until unpaused, then resume via Range.
                    self._check_controls(cancel_event, pause_event)
            except GgufDownloadCancelled:
                # Cancelling removes the partial transfer so a later attempt
                # starts cleanly; pause keeps it for resume.
                try:
                    part.unlink(missing_ok=True)
                except OSError:
                    pass
                raise
            except HuggingFaceDownloadError as exc:
                last_error = exc
                if exc.category in {"auth", "not_found", "disk", "integrity", "cancelled", "security"}:
                    raise
                if attempt + 1 >= attempts:
                    raise
            except Exception as exc:
                last_error = exc
                if attempt + 1 >= attempts:
                    raise HuggingFaceDownloadError(
                        f"Could not download {filename} from {repo_id}: {exc}",
                        category="network",
                        filename=filename,
                    ) from exc
        if isinstance(last_error, HuggingFaceDownloadError):
            raise last_error
        raise HuggingFaceDownloadError(
            f"Could not download {filename} from {repo_id}",
            filename=filename,
        )

    @staticmethod
    def _check_http_status(status: int, filename: str) -> None:
        if status in {401, 403}:
            raise HuggingFaceDownloadError(
                f"Hugging Face denied access to {filename} (HTTP {status}). "
                "Add a Hugging Face token with access to this repository, "
                "accept the model terms, then retry.",
                status_code=status,
                category="auth",
                filename=filename,
            )
        if status == 404:
            raise HuggingFaceDownloadError(
                f"{filename} was not found in the Hugging Face repository.",
                status_code=status,
                category="not_found",
                filename=filename,
            )
        if status == 429:
            raise HuggingFaceDownloadError(
                f"Hugging Face rate-limited the download of {filename} "
                "(HTTP 429). Wait a moment and retry.",
                status_code=status,
                category="rate_limit",
                filename=filename,
            )
        if status >= 400:
            raise HuggingFaceDownloadError(
                f"Hugging Face returned HTTP {status} for {filename}.",
                status_code=status,
                category="network",
                filename=filename,
            )

    def _download_file_once(
        self,
        *,
        download_url: str,
        destination: Path,
        part: Path,
        filename: str,
        expected_size: int,
        expected_sha256: str,
        token: Optional[str],
        reporter: Optional[Callable[[float, str, float, Optional[float]], None]],
        cancel_event: Any,
        pause_event: Any,
    ) -> Optional[DownloadResult]:
        existing = part.stat().st_size if part.is_file() else 0
        if expected_size > 0 and existing > expected_size:
            part.unlink(missing_ok=True)
            existing = 0
        resumed = existing
        headers = self._headers(token, url=download_url, range_start=existing)
        with self._lock:
            self.last_resumed_bytes = resumed
            self.last_speed_bps = 0.0
            self.last_eta_seconds = None
        started_at = self._clock()

        client, should_close = self._client()
        try:
            stream_cm = client.stream("GET", download_url, headers=headers)
            with stream_cm as response:
                status = _response_status(response)
                if status == 416 and existing > 0:
                    # Server rejected the resume range. Restart once from zero.
                    part.unlink(missing_ok=True)
                    existing = 0
                    resumed = 0
                    headers = self._headers(token, url=download_url, range_start=0)
                    if hasattr(response, "close"):
                        response.close()
                    stream_cm = client.stream("GET", download_url, headers=headers)
                    with stream_cm as retry_response:
                        retry_status = _response_status(retry_response)
                        self._check_http_status(retry_status, filename)
                        return self._consume_stream(
                            retry_response,
                            destination=destination,
                            part=part,
                            filename=filename,
                            expected_size=expected_size,
                            expected_sha256=expected_sha256,
                            initial_bytes=0,
                            resumed_bytes=0,
                            started_at=self._clock(),
                            reporter=reporter,
                            cancel_event=cancel_event,
                            pause_event=pause_event,
                        )
                self._check_http_status(status, filename)
                resp_headers = _response_headers(response)
                initial_bytes = 0
                if status == 206 and existing > 0:
                    content_range = resp_headers.get("content-range", "").strip().lower()
                    if content_range and not content_range.startswith(f"bytes {existing}-"):
                        # Range offset mismatch; restart cleanly from zero.
                        part.unlink(missing_ok=True)
                        resumed = 0
                        initial_bytes = 0
                        raise HuggingFaceDownloadError(
                            f"Server returned unexpected Content-Range {content_range!r} for {filename}.",
                            status_code=status,
                            category="network",
                            filename=filename,
                        )
                    initial_bytes = existing
                elif status == 200 and existing > 0:
                    resumed = 0
                return self._consume_stream(
                    response,
                    destination=destination,
                    part=part,
                    filename=filename,
                    expected_size=expected_size,
                    expected_sha256=expected_sha256,
                    initial_bytes=initial_bytes,
                    resumed_bytes=resumed,
                    started_at=started_at,
                    reporter=reporter,
                    cancel_event=cancel_event,
                    pause_event=pause_event,
                )
        except HuggingFaceDownloadError:
            raise
        except Exception as exc:
            if _is_httpx_timeout(exc) or _is_network_error(exc):
                raise HuggingFaceDownloadError(
                    f"Network error while downloading {filename}: {exc}",
                    category="network",
                    filename=filename,
                ) from exc
            raise
        finally:
            if should_close:
                try:
                    client.close()
                except Exception:
                    pass

    def _consume_stream(
        self,
        response: Any,
        *,
        destination: Path,
        part: Path,
        filename: str,
        expected_size: int,
        expected_sha256: str,
        initial_bytes: int,
        resumed_bytes: int,
        started_at: float,
        reporter: Optional[Callable[[float, str, float, Optional[float]], None]],
        cancel_event: Any,
        pause_event: Any,
    ) -> Optional[DownloadResult]:
        mode = "ab" if initial_bytes > 0 else "wb"
        written = int(initial_bytes)
        received = 0
        last_report = 0.0
        target_size = int(expected_size or 0)
        if target_size <= 0:
            resp_headers = _response_headers(response)
            raw_len = resp_headers.get("content-length", "")
            if raw_len.isdigit():
                target_size = int(initial_bytes) + int(raw_len)
        with open(part, mode) as handle:
            for chunk in _iter_response_chunks(response, self._chunk_size):
                if cancel_event is not None and cancel_event.is_set():
                    raise GgufDownloadCancelled("GGUF download cancelled.")
                if pause_event is not None and pause_event.is_set():
                    handle.flush()
                    return None
                handle.write(chunk)
                written += len(chunk)
                received += len(chunk)
                now = self._clock()
                elapsed = max(1e-6, now - started_at)
                speed = received / elapsed
                remaining = max(0, target_size - written) if target_size > 0 else 0
                eta = (remaining / speed) if speed > 0 and target_size > 0 else None
                ratio = (
                    min(0.99, written / float(target_size))
                    if target_size > 0
                    else 0.0
                )
                with self._lock:
                    self.last_speed_bps = speed
                    self.last_eta_seconds = eta
                    self.last_progress = ratio
                if reporter is not None and (now - last_report >= 0.15 or (target_size > 0 and written >= target_size)):
                    last_report = now
                    suffix = []
                    if speed > 0:
                        suffix.append(f"{_format_bytes(speed)}/s")
                    if eta is not None:
                        suffix.append(f"ETA {_format_eta(eta)}")
                    extra = f" ({', '.join(suffix)})" if suffix else ""
                    reporter(
                        ratio,
                        f"Downloading {Path(filename).name} ({_format_bytes(written)}{extra})",
                        speed,
                        eta,
                    )
        self._check_controls(cancel_event, pause_event)
        final_size = part.stat().st_size if part.is_file() else 0
        if target_size > 0 and final_size != target_size:
            part.unlink(missing_ok=True)
            raise HuggingFaceDownloadError(
                f"Downloaded {filename} has the wrong size: expected "
                f"{target_size} bytes, received {final_size}.",
                category="integrity",
                filename=filename,
            )
        actual_sha = ""
        if expected_sha256:
            actual_sha = sha256_file(part)
            if actual_sha.lower() != expected_sha256.lower():
                part.unlink(missing_ok=True)
                raise HuggingFaceDownloadError(
                    f"Downloaded {filename} failed its SHA-256 check.",
                    category="integrity",
                    filename=filename,
                )
        os.replace(part, destination)
        with self._lock:
            self.last_progress = 1.0
            self.last_eta_seconds = 0.0
        if reporter is not None:
            reporter(1.0, f"{Path(filename).name} downloaded", 0.0, 0.0)
        return DownloadResult(
            path=destination,
            size_bytes=final_size,
            sha256=actual_sha,
            resumed_bytes=int(resumed_bytes),
        )

    def _check_controls(self, cancel_event: Any, pause_event: Any) -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise GgufDownloadCancelled("GGUF download cancelled.")
        if pause_event is not None and pause_event.is_set():
            while pause_event.is_set():
                if cancel_event is not None and cancel_event.is_set():
                    raise GgufDownloadCancelled("GGUF download cancelled.")
                self._sleep(0.05)

    # -- repository tree / multi-file ----------------------------------

    def list_repository_files(
        self,
        repo_id: str,
        folder: str = "",
        *,
        revision: Optional[str] = None,
        token: Optional[str] = None,
        timeout: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        """List repository files with paths and sizes (cached per process)."""
        key = (str(repo_id), str(folder or ""), str(revision or ""))
        with self._lock:
            cached = self._tree_cache.get(key)
        if cached is not None:
            return [dict(item) for item in cached]
        base = hf_endpoint()
        rev = str(revision or "main").strip() or "main"
        url = f"{base}/api/models/{repo_id}/tree/{rev}"
        if folder:
            url += "/" + str(folder).strip("/")
        headers = {"Accept": "application/json"}
        token_value = self._token_for(token)
        if token_value and _is_trusted_hf_host(url):
            headers["Authorization"] = f"Bearer {token_value}"
        client, should_close = self._client()
        try:
            response = client.get(
                url,
                params={"recursive": "true"},
                headers=headers,
                timeout=timeout or self._timeout,
            )
            status = _response_status(response)
            if status == 404:
                return []
            if status >= 400:
                raise HuggingFaceDownloadError(
                    f"Hugging Face returned HTTP {status} while listing {repo_id}.",
                    status_code=status,
                    category="network",
                )
            payload = response.json()
        except HuggingFaceDownloadError:
            raise
        except Exception as exc:
            raise HuggingFaceDownloadError(
                f"Could not list files for {repo_id}: {exc}",
                category="network",
            ) from exc
        finally:
            if should_close:
                try:
                    client.close()
                except Exception:
                    pass
        files: List[Dict[str, Any]] = []
        if isinstance(payload, list):
            for item in payload:
                if not isinstance(item, dict) or item.get("type") != "file":
                    continue
                path = str(item.get("path") or "")
                if path:
                    files.append(
                        {
                            "path": path,
                            "size_bytes": int(item.get("size") or 0),
                            "sha256": str(item.get("lfs", {}).get("oid") or "").removeprefix("sha256:")
                            if isinstance(item.get("lfs"), dict)
                            else "",
                        }
                    )
        with self._lock:
            self._tree_cache[key] = [dict(item) for item in files]
        return files

    def expand_patterns(
        self,
        repo_id: str,
        patterns: Sequence[str],
        *,
        revision: Optional[str] = None,
        token: Optional[str] = None,
    ) -> List[DownloadFile]:
        """Expand exact paths and glob patterns into repository files."""
        resolved: List[DownloadFile] = []
        seen: set[str] = set()
        cached_tree: Optional[List[Dict[str, Any]]] = None
        for raw in patterns:
            pattern = str(raw or "").strip().replace("\\", "/").lstrip("/")
            if not pattern:
                continue
            if "*" not in pattern and "?" not in pattern and "[" not in pattern:
                if pattern not in seen:
                    seen.add(pattern)
                    resolved.append(DownloadFile(path=pattern))
                continue
            if cached_tree is None:
                cached_tree = self.list_repository_files(
                    repo_id, revision=revision, token=token
                )
            matches = [
                item for item in cached_tree
                if fnmatch.fnmatch(str(item.get("path") or ""), pattern)
            ]
            for item in sorted(matches, key=lambda entry: str(entry.get("path") or "")):
                path = str(item.get("path") or "")
                if not path or path in seen:
                    continue
                seen.add(path)
                resolved.append(
                    DownloadFile(
                        path=path,
                        size_bytes=int(item.get("size_bytes") or 0),
                        sha256=str(item.get("sha256") or ""),
                    )
                )
        return resolved

    def download_patterns(
        self,
        repo_id: str,
        patterns: Sequence[str],
        destination: Path,
        *,
        revision: Optional[str] = None,
        token: Optional[str] = None,
        progress: Optional[Callable[..., Any]] = None,
        cancel_event: Any = None,
        pause_event: Any = None,
        known_sizes: Optional[Mapping[str, int]] = None,
    ) -> List[Path]:
        """Download every file matching ``patterns`` under ``destination``."""
        destination = Path(destination).expanduser()
        root = destination.resolve()
        files = self.expand_patterns(
            repo_id, patterns, revision=revision, token=token
        )
        if not files:
            raise HuggingFaceDownloadError(
                f"No files matched the model patterns for {repo_id}.",
                category="not_found",
            )
        sizes = dict(known_sizes or {})
        total_expected = 0
        for item in files:
            expected = int(item.size_bytes or sizes.get(item.path) or 0)
            total_expected += expected
        if total_expected > 0:
            existing_total = 0
            for item in files:
                target = _safe_relative_destination(root, item.path)
                if target.is_file():
                    existing_total += target.stat().st_size
            remaining = max(0, total_expected - existing_total)
            if remaining > 0:
                ok, free = self.check_disk_space(destination, remaining)
                if not ok:
                    raise HuggingFaceDownloadError(
                        f"Not enough disk space to download {repo_id}: need "
                        f"{_format_bytes(remaining)}, only {_format_bytes(free)} free.",
                        category="disk",
                    )

        downloaded: List[Path] = []
        done_bytes = 0
        for index, item in enumerate(files, start=1):
            self._check_controls(cancel_event, pause_event)
            target = _safe_relative_destination(root, item.path)
            target.parent.mkdir(parents=True, exist_ok=True)
            expected = int(item.size_bytes or sizes.get(item.path) or 0)
            before = done_bytes

            def _file_progress(
                ratio: float,
                message: str,
                *,
                _before: int = before,
                _expected: int = expected,
                _index: int = index,
                _total: int = len(files),
                speed_bps: float = 0.0,
                eta_seconds: Optional[float] = None,
            ) -> None:
                overall = 0.0
                if total_expected > 0:
                    overall = min(
                        0.995,
                        (_before + max(0.0, min(1.0, ratio)) * _expected)
                        / float(total_expected),
                    )
                elif _total:
                    overall = (_index - 1 + max(0.0, min(1.0, ratio))) / _total
                _report_progress(
                    progress,
                    overall,
                    message,
                    speed_bps=speed_bps,
                    eta_seconds=eta_seconds,
                )

            result = self.download_file(
                repo_id,
                item.path,
                target,
                revision=revision,
                expected_size=expected,
                expected_sha256=item.sha256,
                token=token,
                progress=_file_progress if progress is not None else None,
                cancel_event=cancel_event,
                pause_event=pause_event,
            )
            done_bytes = before + result.size_bytes
            downloaded.append(result.path)
        if progress is not None:
            _report_progress(progress, 1.0, f"{repo_id} download complete")
        return downloaded

    # -- deletion -------------------------------------------------------

    def delete_file(self, path: Path, *, root: Optional[Path] = None) -> int:
        """Delete one model file inside the managed models directory."""
        base = (root or self._root()).expanduser().resolve()
        candidate = Path(path).expanduser().resolve()
        try:
            candidate.relative_to(base)
        except ValueError as exc:
            raise ValueError(
                f"Refusing to delete a file outside the models directory: {candidate}"
            ) from exc
        if not candidate.exists():
            return 0
        if candidate.is_dir():
            size = 0
            for item in candidate.rglob("*"):
                try:
                    if item.is_file() and not item.is_symlink():
                        size += item.stat().st_size
                except OSError:
                    continue
            shutil.rmtree(candidate)
        else:
            try:
                size = candidate.stat().st_size if not candidate.is_symlink() else 0
            except OSError:
                size = 0
            candidate.unlink(missing_ok=True)
        # Remove now-empty parent directories up to the models root.
        parent = candidate.parent
        while parent != base and parent.is_dir():
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent
        return int(size)


def _is_httpx_timeout(exc: BaseException) -> bool:
    return type(exc).__name__ in {"TimeoutException", "ReadTimeout", "ConnectTimeout"}


def _is_network_error(exc: BaseException) -> bool:
    name = type(exc).__name__
    if name in {"ConnectError", "NetworkError", "RemoteProtocolError", "ReadError", "RequestError"}:
        return True
    module = type(exc).__module__ or ""
    return module.startswith("httpx") and "Error" in name


_DISCOVERY_CACHE: Dict[Tuple[str, str, str], Tuple[float, List[Dict[str, Any]]]] = {}
_DISCOVERY_LOCK = threading.RLock()
_DISCOVERY_TTL_SECONDS = 600.0


def hf_repo_tree_files(
    repo_id: str,
    folder: str = "",
    *,
    revision: Optional[str] = None,
    token: Optional[str] = None,
    timeout: float = 20.0,
    client: Any = None,
) -> List[Dict[str, Any]]:
    """List GGUF files under a Hugging Face repository folder via the HTTP API."""
    base = hf_endpoint()
    path = f"{base}/api/models/{repo_id}/tree/{revision or 'main'}"
    if folder:
        path += "/" + str(folder).strip("/")
    params = {"recursive": "true"}
    headers = {"Accept": "application/json"}
    if token and _is_trusted_hf_host(path):
        headers["Authorization"] = f"Bearer {token}"
    try:
        if client is not None:
            response = client.get(path, params=params, headers=headers, timeout=timeout)
        else:
            import httpx

            with httpx.Client(follow_redirects=True) as local_client:
                response = local_client.get(path, params=params, headers=headers, timeout=timeout)
        status = int(getattr(response, "status_code", 200))
        if status == 404:
            return []
        if status >= 400:
            raise RuntimeError(f"Hugging Face returned HTTP {status}")
        payload = response.json()
    except Exception as exc:
        raise RuntimeError(f"Could not list GGUF files for {repo_id}: {exc}") from exc
    files: List[Dict[str, Any]] = []
    if isinstance(payload, list):
        for item in payload:
            if not isinstance(item, dict):
                continue
            rel = str(item.get("path") or "")
            if item.get("type") != "file" or not rel.lower().endswith(".gguf"):
                continue
            quant = parse_quant_from_filename(rel)
            files.append(
                {
                    "path": rel,
                    "filename": Path(rel).name,
                    "size_bytes": int(item.get("size") or 0),
                    "quant": quant,
                    "label": quant or Path(rel).stem,
                }
            )
    files.sort(key=lambda entry: (entry["quant"], entry["filename"]))
    return files


def discover_repo_ggufs(
    repo_id: str,
    folder: str = "",
    *,
    revision: Optional[str] = None,
    token: Optional[str] = None,
    timeout: float = 20.0,
    client: Any = None,
    use_cache: bool = True,
) -> List[Dict[str, Any]]:
    """Discover available ``.gguf`` files with sizes and parsed quant labels."""
    key = (str(repo_id), str(folder or ""), str(revision or ""))
    now = time.time()
    if use_cache:
        with _DISCOVERY_LOCK:
            cached = _DISCOVERY_CACHE.get(key)
            if cached is not None and now - cached[0] < _DISCOVERY_TTL_SECONDS:
                return [dict(item) for item in cached[1]]
    files = hf_repo_tree_files(
        repo_id,
        folder,
        revision=revision,
        token=token,
        timeout=timeout,
        client=client,
    )
    if use_cache:
        with _DISCOVERY_LOCK:
            _DISCOVERY_CACHE[key] = (now, [dict(item) for item in files])
    return files


def clear_gguf_discovery_cache() -> None:
    with _DISCOVERY_LOCK:
        _DISCOVERY_CACHE.clear()


def download_gguf(
    repo_id: str,
    filename: str,
    destination: Path,
    *,
    revision: Optional[str] = None,
    expected_size: int = 0,
    token: Optional[str] = None,
    progress: Optional[Callable[..., Any]] = None,
    cancel_event: Any = None,
) -> Path:
    """Convenience wrapper downloading one GGUF file."""
    downloader = GgufDownloader(token=token)
    result = downloader.download_file(
        repo_id,
        filename,
        Path(destination),
        revision=revision,
        expected_size=expected_size,
        token=token,
        progress=progress,
        cancel_event=cancel_event,
    )
    return result.path


__all__ = [
    "DownloadCancelled",
    "DownloadFile",
    "DownloadResult",
    "GgufDownloadCancelled",
    "GgufDownloader",
    "HuggingFaceDownloadError",
    "clear_gguf_discovery_cache",
    "discover_repo_ggufs",
    "download_gguf",
    "hf_download_url",
    "hf_endpoint",
    "hf_repo_tree_files",
]
