"""Ports / interfaces for the conversion service.

These protocols define how the conversion service communicates with
the outside world (UI, TTS backends, voice resolvers).

The service ONLY depends on these interfaces, never on concrete
implementations (PyQt signals, Flask Job, etc.).
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any, Callable, Optional, Protocol

from abogen.application.events import EventBus, LogEvent, ProgressEvent


class ConversionCancelled(Exception):
    """Raised when conversion is cancelled by user."""
    pass


class ConversionEvents(Protocol):
    """UI-specific actions the conversion service delegates back to the caller.

    Implementations:
    - PyQt: emits signals (log_updated, progress_updated, etc.)
    - WebUI: updates Job attributes (job.add_log, job.progress, etc.)
    - Core EventBus: EventBusConversionEvents
    """

    def log(self, message: str, level: str = "info") -> None:
        """Log a message to the UI."""
        ...

    def progress(self, pct: int, etr: str) -> None:
        """Update progress display."""
        ...

    def check_cancelled(self) -> None:
        """Check if conversion was cancelled.

        Should raise ConversionCancelled (or UI-specific exception)
        if cancellation is requested. Normal return means "continue".
        """
        ...

    def register_cancel_hook(self, callback: Callable[[], None]) -> None:
        """Optional hook called immediately when cancellation is requested."""
        ...


def check_conversion_control(
    events: Any,
    check_cancelled: Optional[Callable[[], None]] = None,
) -> None:
    """Check cancellation and cooperatively pause if requested.

    Must ONLY be called between chapters/segments (never inside a TTS
    engine generator). If ``events`` provides ``wait_if_paused()``, blocks
    until resumed, then re-checks cancellation so cancelling while paused
    immediately raises ``ConversionCancelled``.
    """
    cancel_fn = check_cancelled if check_cancelled is not None else getattr(events, "check_cancelled", None)
    if callable(cancel_fn):
        cancel_fn()

    wait_fn = getattr(events, "wait_if_paused", None)
    if callable(wait_fn):
        wait_fn()
        if callable(cancel_fn):
            cancel_fn()


class EventBusConversionEvents:
    """ConversionEvents implementation backed by a core EventBus."""

    def __init__(
        self,
        bus: EventBus,
        job_id: str,
        cancel_event: threading.Event,
        pause_event: Optional[threading.Event] = None,
    ) -> None:
        self._bus = bus
        self._job_id = job_id
        self._cancel_event = cancel_event
        self._pause_event = pause_event

    def log(self, message: str, level: str = "info") -> None:
        self._bus.publish(LogEvent(job_id=self._job_id, message=message, level=level))

    def progress(self, pct: int, etr: str) -> None:
        self._bus.publish(ProgressEvent(job_id=self._job_id, percent=int(pct), etr=str(etr)))

    def check_cancelled(self) -> None:
        if self._cancel_event.is_set():
            raise ConversionCancelled("Job cancelled")

    def wait_if_paused(self) -> None:
        if self._pause_event is not None and not self._pause_event.is_set():
            while not self._pause_event.wait(timeout=0.1):
                if self._cancel_event.is_set():
                    break


class PipelineProvider(Protocol):
    """Provides access to TTS backends (Kokoro, SuperTonic, etc.).

    Implementations:
    - PyQt: wraps self.backend (single pipeline)
    - WebUI: wraps PipelinePool (multi-provider)
    """

    def get(self, provider: str, language: str, use_gpu: bool) -> Any:
        """Get a TTS backend instance."""
        ...

    def dispose_all(self) -> None:
        """Dispose all backend resources."""
        ...


@dataclass
class ResolvedVoice:
    """A resolved voice ready for TTS synthesis."""

    provider: str
    resolved_spec: str
    voice: Any  # loaded voice tensor or name
    speed: float
    supertonic_steps: int


class VoiceResolver(Protocol):
    """Resolves voice specs into loaded voice objects.

    Implementations:
    - PyQt: wraps load_voice_cached + VoiceCache
    - WebUI: wraps resolve_voice_choice + PipelinePool + VoiceCache
    """

    def resolve(self, voice_spec: str) -> ResolvedVoice:
        """Resolve a voice spec into a loaded voice."""
        ...


class SubtitleWriter(Protocol):
    """Writes subtitle entries to a file."""

    def open(self) -> None:
        """Open the subtitle file for writing."""
        ...

    def write_entry(self, start: float, end: float, text: str) -> None:
        """Write a single subtitle entry."""
        ...

    def close(self) -> None:
        """Close the subtitle file."""
        ...


class AudioSink(Protocol):
    """Writes audio data to a file."""

    def write(self, audio: Any) -> None:
        """Write audio samples to the sink."""
        ...

    def close(self) -> None:
        """Close the audio file."""
        ...
