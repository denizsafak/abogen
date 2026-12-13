"""One backend activity registry for every long-running operation.

Jobs, model downloads, runtime installs, repairs, Hugging Face downloads,
voice cloning/design previews and imports report here. Records contain only
metadata (titles, ids, states, sizes, times); book text and audio never enter
activity history.

The registry persists a capped history so items survive page reloads and app
restarts. Running items found after a restart are marked interrupted instead of
pretending to still run.
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

from abogen.application.events import ActivityEvent

ACTIVITY_KINDS = (
    "audiobook",
    "model_download",
    "runtime_install",
    "runtime_repair",
    "huggingface",
    "voice_clone",
    "voice_design",
    "import_export",
    "library_scan",
    "system",
)

STATE_QUEUED = "queued"
STATE_RUNNING = "running"
STATE_PAUSED = "paused"
STATE_COMPLETED = "completed"
STATE_FAILED = "failed"
STATE_CANCELLED = "cancelled"
STATE_NEEDS_ATTENTION = "needs_attention"

_ACTIVE_STATES = {STATE_QUEUED, STATE_RUNNING, STATE_PAUSED}
_ATTENTION_STATES = {STATE_FAILED, STATE_NEEDS_ATTENTION}

#: Metadata keys that are safe to keep. Anything else is dropped so book text
#: or audio content can never be persisted by accident.
_SAFE_METADATA_KEYS = {
    "job_id",
    "engine_id",
    "variant_id",
    "model_id",
    "voice_id",
    "provider_id",
    "size_bytes",
    "downloaded_bytes",
    "total_bytes",
    "progress",
    "speed_bps",
    "eta_seconds",
    "filename",
    "path",
    "url",
    "error_category",
    "remediation",
    "action_hint",
    "setup_steps",
}

#: Metadata keys that carry a small, capped list of dictionaries instead of a
#: single primitive value. Install setup steps are the only such key.
_STRUCTURED_METADATA_KEYS = {"setup_steps"}

_SETUP_STEP_STATES = {"pending", "running", "done", "failed", "skipped"}


def _safe_setup_steps(value: Any) -> List[Dict[str, str]]:
    """Return a sanitized copy of an install ``setup_steps`` list."""
    if not isinstance(value, (list, tuple)):
        return []
    steps: List[Dict[str, str]] = []
    for item in value[:16]:
        if not isinstance(item, dict):
            continue
        step_id = str(item.get("id") or "").strip()[:60]
        if not step_id:
            continue
        state = str(item.get("state") or "pending")
        if state not in _SETUP_STEP_STATES:
            state = "pending"
        steps.append(
            {
                "id": step_id,
                "label": str(item.get("label") or "")[:120],
                "state": state,
                "detail": str(item.get("detail") or "")[:300],
            }
        )
    return steps


def _safe_metadata(metadata: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Keep only the documented, content-free metadata keys."""
    safe: Dict[str, Any] = {}
    for key, value in dict(metadata or {}).items():
        name = str(key)
        if name not in _SAFE_METADATA_KEYS:
            continue
        if name in _STRUCTURED_METADATA_KEYS:
            steps = _safe_setup_steps(value)
            if steps:
                safe[name] = steps
            continue
        if isinstance(value, (str, int, float, bool, type(None))):
            safe[name] = value
    return safe


@dataclass
class ActivityRecord:
    """A single activity item."""

    id: str
    kind: str
    title: str
    state: str = STATE_QUEUED
    subtitle: str = ""
    progress: Optional[float] = None
    speed_bps: Optional[float] = None
    eta_seconds: Optional[float] = None
    started_at: float = 0.0
    finished_at: Optional[float] = None
    updated_at: float = 0.0
    result_summary: str = ""
    error: str = ""
    log_path: str = ""
    route: str = ""
    actions: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        payload = asdict(self)
        payload["active"] = self.state in _ACTIVE_STATES
        payload["needs_attention"] = self.state in _ATTENTION_STATES
        payload["finished"] = self.state in {
            STATE_COMPLETED,
            STATE_CANCELLED,
            STATE_FAILED,
            STATE_NEEDS_ATTENTION,
        }
        return payload

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> "ActivityRecord":
        return cls(
            id=str(raw.get("id") or ""),
            kind=str(raw.get("kind") or "system"),
            title=str(raw.get("title") or ""),
            state=str(raw.get("state") or STATE_QUEUED),
            subtitle=str(raw.get("subtitle") or "")[:300],
            progress=float(raw["progress"]) if raw.get("progress") is not None else None,
            speed_bps=float(raw["speed_bps"]) if raw.get("speed_bps") is not None else None,
            eta_seconds=float(raw["eta_seconds"]) if raw.get("eta_seconds") is not None else None,
            started_at=float(raw.get("started_at") or 0.0),
            finished_at=float(raw["finished_at"]) if raw.get("finished_at") is not None else None,
            updated_at=float(raw.get("updated_at") or 0.0),
            result_summary=str(raw.get("result_summary") or "")[:300],
            error=str(raw.get("error") or "")[:1200],
            log_path=str(raw.get("log_path") or ""),
            route=str(raw.get("route") or ""),
            actions=[str(a) for a in raw.get("actions") or [] if str(a)],
            metadata=_safe_metadata(raw.get("metadata")),
        )


def _default_activity_path() -> Path:
    env = os.environ.get("ABOGEN_ACTIVITY_PATH", "").strip()
    if env:
        return Path(env).expanduser()
    try:
        from abogen.utils import get_user_settings_dir

        return Path(get_user_settings_dir()) / "activity.json"
    except Exception:
        return Path.home() / ".config" / "abogen" / "activity.json"


class ActivityRegistry:
    """Thread-safe activity store with persistence and cancel callbacks."""

    def __init__(
        self,
        *,
        path: Optional[Path] = None,
        event_bus: Any = None,
        max_history: int = 60,
        clock: Callable[[], float] = time.time,
        title_provider: Optional[Callable[[str], str]] = None,
        persist: bool = True,
    ) -> None:
        self._path = Path(path) if path is not None else _default_activity_path()
        self._persist = bool(persist)
        self._bus = event_bus
        self._max_history = max(10, int(max_history))
        self._clock = clock
        self._title_provider = title_provider
        self._lock = threading.RLock()
        self._records: Dict[str, ActivityRecord] = {}
        self._cancel_callbacks: Dict[str, Callable[[], Any]] = {}
        self._load()

    # -- persistence ---------------------------------------------------

    def _load(self) -> None:
        if not self._persist or not self._path.is_file():
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except Exception:
            return
        items = raw.get("items") if isinstance(raw, dict) else raw
        if not isinstance(items, list):
            return
        changed = False
        for item in items:
            if not isinstance(item, dict):
                continue
            record = ActivityRecord.from_dict(item)
            if not record.id or not record.title:
                continue
            if record.state in _ACTIVE_STATES:
                record.state = STATE_NEEDS_ATTENTION
                record.error = record.error or (
                    "Abogen closed while this task was running. Retry it from its page."
                )
                record.finished_at = record.finished_at or self._clock()
                record.actions = ["retry", "dismiss", "open"]
                changed = True
            self._records[record.id] = record
        self._trim()
        if changed:
            self._save()

    def _save(self) -> None:
        if not self._persist:
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "version": 1,
                "updated_at": self._clock(),
                "items": [record.to_dict() for record in self._records.values()],
            }
            tmp = self._path.with_name(f".{self._path.name}.tmp")
            tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            os.replace(tmp, self._path)
            try:
                os.chmod(self._path, 0o600)
            except OSError:
                pass
        except OSError:
            pass

    def _trim(self) -> None:
        if len(self._records) <= self._max_history:
            return
        finished = [
            record
            for record in self._records.values()
            if record.state not in _ACTIVE_STATES and record.state not in _ATTENTION_STATES
        ]
        finished.sort(key=lambda record: record.finished_at or record.updated_at)
        for record in finished[: max(0, len(self._records) - self._max_history)]:
            self._records.pop(record.id, None)

    # -- notifications -------------------------------------------------

    def _notify(self, record: ActivityRecord) -> None:
        if self._bus is not None:
            try:
                self._bus.publish(
                    ActivityEvent(
                        activity_id=record.id,
                        kind=record.kind,
                        state=record.state,
                        title=record.title,
                        progress=record.progress,
                    )
                )
            except Exception:
                pass

    def _resolve_title(self, title: str, kind: str, metadata: Dict[str, Any]) -> str:
        if title:
            return title[:200]
        job_id = str(metadata.get("job_id") or "")
        if job_id and self._title_provider is not None:
            try:
                resolved = self._title_provider(job_id)
                if resolved:
                    return resolved[:200]
            except Exception:
                pass
        return kind.replace("_", " ").title()

    # -- public API ----------------------------------------------------

    def start(
        self,
        *,
        kind: str,
        title: str,
        subtitle: str = "",
        route: str = "",
        actions: Optional[Iterable[str]] = None,
        metadata: Optional[Dict[str, Any]] = None,
        activity_id: Optional[str] = None,
        log_path: str = "",
        state: str = STATE_RUNNING,
    ) -> ActivityRecord:
        """Create an activity and return its record.

        ``state`` lets the engine service register queued installs before
        their worker starts; the default keeps every other caller running.
        """
        now = self._clock()
        safe_meta = _safe_metadata(metadata)
        record = ActivityRecord(
            id=activity_id or uuid.uuid4().hex[:16],
            kind=kind if kind in ACTIVITY_KINDS else "system",
            title=self._resolve_title(title, kind, safe_meta),
            state=state if state in _ACTIVE_STATES or state in {
                STATE_COMPLETED,
                STATE_FAILED,
                STATE_CANCELLED,
                STATE_NEEDS_ATTENTION,
            } else STATE_RUNNING,
            subtitle=subtitle[:300],
            started_at=now,
            updated_at=now,
            route=route[:300],
            actions=list(actions or []),
            metadata=safe_meta,
            log_path=log_path,
        )
        with self._lock:
            self._records[record.id] = record
            self._trim()
            self._save()
        self._notify(record)
        return record

    def update(
        self,
        activity_id: str,
        *,
        state: Optional[str] = None,
        message: Optional[str] = None,
        progress: Optional[float] = None,
        speed_bps: Optional[float] = None,
        eta_seconds: Optional[float] = None,
        result_summary: Optional[str] = None,
        error: Optional[str] = None,
        title: Optional[str] = None,
        actions: Optional[Iterable[str]] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Optional[ActivityRecord]:
        """Update an activity. Unknown ids return None (never raise)."""
        now = self._clock()
        with self._lock:
            record = self._records.get(activity_id)
            if record is None:
                return None
            if title:
                record.title = title[:200]
            if message is not None:
                record.subtitle = message[:300]
            if progress is not None:
                value = float(progress)
                record.progress = max(0.0, min(1.0, value))
            if speed_bps is not None:
                record.speed_bps = float(speed_bps)
            if eta_seconds is not None:
                record.eta_seconds = max(0.0, float(eta_seconds))
            if result_summary is not None:
                record.result_summary = result_summary[:300]
            if error is not None:
                record.error = error[:1200]
            if actions is not None:
                record.actions = list(actions)
            if metadata:
                for key, value in _safe_metadata(metadata).items():
                    record.metadata[key] = value
            if state is not None:
                record.state = state
                if state in {STATE_COMPLETED, STATE_FAILED, STATE_CANCELLED, STATE_NEEDS_ATTENTION}:
                    record.finished_at = now
                    if state == STATE_COMPLETED:
                        record.progress = 1.0 if record.progress is not None else record.progress
            record.updated_at = now
            self._trim()
            self._save()
            snapshot = ActivityRecord.from_dict(record.to_dict())
        self._notify(snapshot)
        return snapshot

    def complete(
        self,
        activity_id: str,
        *,
        message: str = "",
        result_summary: str = "",
        actions: Optional[Iterable[str]] = None,
    ) -> Optional[ActivityRecord]:
        return self.update(
            activity_id,
            state=STATE_COMPLETED,
            message=message or "Finished",
            progress=1.0,
            eta_seconds=0.0,
            result_summary=result_summary,
            actions=actions or ["dismiss", "open"],
        )

    def fail(
        self,
        activity_id: str,
        *,
        message: str,
        error: str = "",
        actions: Optional[Iterable[str]] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Optional[ActivityRecord]:
        return self.update(
            activity_id,
            state=STATE_FAILED,
            message=message,
            error=error or message,
            actions=actions or ["retry", "details", "dismiss"],
            metadata=metadata,
        )
    def cancel(self, activity_id: str) -> bool:
        """Mark an activity cancelled and invoke its registered callback."""
        with self._lock:
            record = self._records.get(activity_id)
            callback = self._cancel_callbacks.get(activity_id)
        if record is None:
            return False
        if callback is not None:
            try:
                callback()
            except Exception:
                pass
        self.update(
            activity_id,
            state=STATE_CANCELLED,
            message="Cancelled",
            error="",
            actions=["dismiss", "open"],
        )
        return True

    def register_cancel(self, activity_id: str, callback: Callable[[], Any]) -> None:
        with self._lock:
            self._cancel_callbacks[activity_id] = callback

    def unregister_cancel(self, activity_id: str) -> None:
        with self._lock:
            self._cancel_callbacks.pop(activity_id, None)

    def get(self, activity_id: str) -> Optional[ActivityRecord]:
        with self._lock:
            record = self._records.get(activity_id)
            return ActivityRecord.from_dict(record.to_dict()) if record else None

    def list(
        self,
        *,
        kinds: Optional[Iterable[str]] = None,
        states: Optional[Iterable[str]] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        kind_set = {k for k in (kinds or ()) if k}
        state_set = {s for s in (states or ()) if s}
        with self._lock:
            records = [
                record
                for record in self._records.values()
                if (not kind_set or record.kind in kind_set)
                and (not state_set or record.state in state_set)
            ]
            records.sort(key=lambda record: (record.state not in _ACTIVE_STATES, -record.updated_at))
            return [record.to_dict() for record in records[: max(1, limit)]]

    def summary(self) -> Dict[str, Any]:
        with self._lock:
            items = list(self._records.values())
        running = sum(1 for item in items if item.state == STATE_RUNNING)
        attention = sum(1 for item in items if item.state in _ATTENTION_STATES)
        return {
            "running": running,
            "needs_attention": attention,
            "total": len(items),
            "badge": running + attention,
        }

    def dismiss(self, activity_id: str) -> bool:
        removed: Optional[ActivityRecord] = None
        with self._lock:
            record = self._records.get(activity_id)
            if record is None:
                return False
            if record.state in _ACTIVE_STATES:
                return False
            removed = self._records.pop(activity_id, None)
            self._cancel_callbacks.pop(activity_id, None)
            self._save()
        if removed is not None:
            # Broadcast the removal so SSE clients and badges refresh now.
            self._notify(removed)
        return True

    def clear_finished(self) -> int:
        with self._lock:
            removable = [
                key
                for key, record in self._records.items()
                if record.state
                in {
                    STATE_COMPLETED,
                    STATE_CANCELLED,
                    STATE_FAILED,
                    STATE_NEEDS_ATTENTION,
                }
            ]
            removed = [self._records[key] for key in removable]
            for key in removable:
                self._records.pop(key, None)
            if removable:
                self._save()
        for record in removed:
            # One change event per removed record keeps SSE clients and
            # badges in sync immediately after a bulk clear.
            self._notify(record)
        return len(removed)

    def read_log(self, activity_id: str, *, max_chars: int = 200_000) -> str:
        record = self.get(activity_id)
        if record is None or not record.log_path:
            return ""
        path = Path(record.log_path).expanduser()
        if not path.is_file():
            return ""
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        if len(text) > max_chars:
            text = text[-max_chars:]
        return text

    def bind_job_events(self, event_bus: Any) -> Callable[[], None]:
        """Mirror job events into activity records.

        Conversion code already publishes job.* events. Binding here keeps
        progress in one registry instead of adding a second jobs UI store.
        """
        from abogen.application.events import ProgressEvent, StatusEvent

        def _handle(envelope: Any) -> None:
            job_id = getattr(envelope, "job_id", None)
            if not job_id:
                return
            activity_id = f"job:{job_id}"
            data = getattr(envelope, "data", {}) or {}
            if envelope.type == "job.status":
                status = str(data.get("status") or "")
                if status == "running":
                    if self.get(activity_id) is None:
                        self.start(
                            kind="audiobook",
                            title="",
                            subtitle="Converting audiobook",
                            route=f"/books/{job_id}",
                            actions=["cancel", "open", "details"],
                            metadata={"job_id": job_id},
                            activity_id=activity_id,
                        )
                elif status == "completed":
                    self.complete(activity_id, message="Audiobook ready", actions=["dismiss", "open"])
                elif status == "failed":
                    self.fail(
                        activity_id,
                        message="Audiobook conversion failed",
                        error=str(data.get("error") or "Conversion failed."),
                        actions=["retry", "details", "open", "dismiss"],
                    )
                elif status in {"cancelled", "deleted"}:
                    self.update(activity_id, state=STATE_CANCELLED, message="Cancelled")
                elif status == "paused":
                    self.update(activity_id, state=STATE_PAUSED, message="Paused")
            elif envelope.type == "job.progress":
                record = self.get(activity_id)
                if record is None:
                    self.start(
                        kind="audiobook",
                        title="",
                        subtitle="Converting audiobook",
                        route=f"/books/{job_id}",
                        actions=["cancel", "open", "details"],
                        metadata={"job_id": job_id},
                        activity_id=activity_id,
                    )
                self.update(
                    activity_id,
                    progress=float(data.get("percent") or 0) / 100.0,
                    eta_seconds=self._parse_etr(str(data.get("etr") or "")),
                    message=str(data.get("current_chapter") or "Converting audiobook"),
                )

        return event_bus.subscribe(_handle)

    @staticmethod
    def _parse_etr(text: str) -> Optional[float]:
        raw = text.strip()
        if not raw:
            return None
        parts = raw.split(":")
        try:
            numbers = [int(part) for part in parts]
        except ValueError:
            return None
        seconds = 0
        for number in numbers:
            seconds = seconds * 60 + number
        return float(seconds)


__all__ = [
    "ACTIVITY_KINDS",
    "ActivityRecord",
    "ActivityRegistry",
    "STATE_CANCELLED",
    "STATE_COMPLETED",
    "STATE_FAILED",
    "STATE_NEEDS_ATTENTION",
    "STATE_PAUSED",
    "STATE_QUEUED",
    "STATE_RUNNING",
]
