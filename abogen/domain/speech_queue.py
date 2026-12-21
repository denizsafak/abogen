"""Read-ahead speech synthesis.

Callers produce speech piece by piece (a heading, a chunk, a sentence), but a
GPU is only used well when it sees many pieces at once. ``SpeechQueue`` takes
the upcoming pieces as a lazy iterable, lets the backend batch them, and hands
the audio back one piece at a time, in order.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import groupby
from typing import Any, Callable, Iterable, Iterator, Optional


@dataclass(frozen=True)
class SpeechJob:
    """One backend call. ``text`` is already normalized."""

    text: str
    backend: Any
    voice: Any
    speed: float
    split_pattern: str
    total_steps: Optional[int] = None
    align_words: bool = False

    def call_kwargs(self) -> dict[str, Any]:
        kwargs = dict(voice=self.voice, speed=self.speed, split_pattern=self.split_pattern)
        if self.total_steps is not None:
            kwargs["total_steps"] = self.total_steps
        if self.align_words:
            kwargs["align_words"] = True
        return kwargs


class SpeechQueue:
    """Synthesizes jobs ahead of their use.

    Call ``next_backend()`` once per job, in job order. The result stands in for
    the job's backend and replays its segments.
    """

    def __init__(self, jobs: Iterable[SpeechJob]) -> None:
        self._stream = _synthesize(jobs)
        self._head: Optional[tuple[int, Any]] = None
        self._taken = 0

    def next_backend(self) -> Callable[..., Iterator[Any]]:
        index = self._taken
        self._taken += 1
        return lambda text, **kwargs: self._segments(index)

    def _segments(self, index: int) -> Iterator[Any]:
        while True:
            if self._head is None:
                self._head = next(self._stream, None)
            if self._head is None or self._head[0] > index:
                return
            (job_index, segment), self._head = self._head, None
            if job_index == index:
                yield segment


def _synthesize(jobs: Iterable[SpeechJob]) -> Iterator[tuple[int, Any]]:
    """Yield (job index, segment), batching runs of jobs that share a backend."""
    for _, group in groupby(enumerate(jobs), key=lambda pair: id(pair[1].backend)):
        first_index, first = next(group)
        run = _chain_jobs(first, group)
        if hasattr(first.backend, "stream_batch"):
            calls = (dict(text=job.text, **job.call_kwargs()) for job in run)
            for offset, segment in first.backend.stream_batch(calls):
                yield first_index + offset, segment
        else:
            for offset, job in enumerate(run):
                for segment in job.backend(job.text, **job.call_kwargs()):
                    yield first_index + offset, segment


def _chain_jobs(
    first: SpeechJob, rest: Iterable[tuple[int, SpeechJob]]
) -> Iterator[SpeechJob]:
    yield first
    for _, job in rest:
        yield job
