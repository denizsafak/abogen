"""Tests for read-ahead synthesis and the background audio writer."""

from __future__ import annotations

import threading
import time

import pytest

from abogen.domain.audio_sink import _BackgroundWriter
from abogen.domain.speech_queue import SpeechJob, SpeechQueue


class PlainBackend:
    def __init__(self):
        self.calls = []

    def __call__(self, text, **kwargs):
        self.calls.append((text, kwargs))
        return [f"{text}:{i}" for i in range(len(text))]


class BatchBackend(PlainBackend):
    def __init__(self):
        super().__init__()
        self.batches = []

    def stream_batch(self, calls):
        calls = list(calls)
        self.batches.append([c["text"] for c in calls])
        for index, call in enumerate(calls):
            for i in range(len(call["text"])):
                yield index, f"{call['text']}:{i}"


def job(text, backend, steps=None):
    return SpeechJob(text, backend, "voice", 1.0, "\n", steps)


def drain(queue, count):
    return [list(queue.next_backend()("ignored")) for _ in range(count)]


@pytest.mark.parametrize("backend_type", [PlainBackend, BatchBackend])
def test_segments_are_returned_per_job(backend_type):
    backend = backend_type()
    # "" yields no segments and must not shift its neighbours
    queue = SpeechQueue(job(t, backend) for t in ["ab", "", "c", ""])
    assert drain(queue, 4) == [["ab:0", "ab:1"], [], ["c:0"], []]


def test_consecutive_jobs_are_batched_per_backend():
    a, b, plain = BatchBackend(), BatchBackend(), PlainBackend()
    jobs = [job("1", a), job("2", a), job("3", b), job("4", plain, steps=7), job("5", a)]
    assert drain(SpeechQueue(jobs), 5) == [["1:0"], ["2:0"], ["3:0"], ["4:0"], ["5:0"]]
    assert a.batches == [["1", "2"], ["5"]]
    assert b.batches == [["3"]]
    assert plain.calls == [("4", dict(voice="voice", speed=1.0, split_pattern="\n", total_steps=7))]


def test_plain_backend_does_not_read_ahead():
    backend = PlainBackend()
    queue = SpeechQueue(job(t, backend) for t in "abc")
    next(queue.next_backend()(""))
    assert [text for text, _ in backend.calls] == ["a"]


def test_partly_read_job_does_not_leak_into_the_next():
    queue = SpeechQueue([job("abc", BatchBackend()), job("d", BatchBackend())])
    assert next(queue.next_backend()("")) == "abc:0"
    assert list(queue.next_backend()("")) == ["d:0"]


class SlowPipe:
    def __init__(self):
        self.release = threading.Event()
        self.data = b""
        self.closed = False

    def write(self, data):
        self.release.wait(10)
        self.data += data

    def close(self):
        self.closed = True


def test_background_writer_does_not_wait_for_the_encoder():
    pipe = SlowPipe()
    writer = _BackgroundWriter(pipe)
    chunks = [bytes([i]) * (700_000 * (i + 1)) for i in range(4)]
    for chunk in chunks:
        writer.write(chunk)  # would block if written synchronously
    assert pipe.data == b""
    pipe.release.set()
    assert writer.close() is None
    assert pipe.data == b"".join(chunks)
    assert pipe.closed


def test_background_writer_reports_a_dead_encoder():
    class BrokenPipe(SlowPipe):
        def write(self, data):
            raise BrokenPipeError("encoder died")

    writer = _BackgroundWriter(BrokenPipe())
    writer.write(b"x")
    with pytest.raises(BrokenPipeError):
        for _ in range(500):
            writer.write(b"x")
            time.sleep(0.01)
    assert isinstance(writer.close(), BrokenPipeError)


def test_background_writer_can_discard_pending_audio():
    pipe = SlowPipe()
    writer = _BackgroundWriter(pipe)
    for _ in range(5):
        writer.write(b"x")
    threading.Timer(0.2, pipe.release.set).start()
    writer.close(discard=True)
    assert len(pipe.data) <= 1  # at most the write already in progress
    assert pipe.closed
