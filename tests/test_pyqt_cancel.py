"""Cancelling a desktop conversion must stop it and report it exactly once.

A cancelled conversion that also reports success makes the GUI start the next
item in the queue.
"""

from __future__ import annotations

import os
import time
from types import SimpleNamespace

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from abogen.domain.enums import Language  # noqa: E402

CHAPTERS = 4


class FakeBackend:
    def __init__(self):
        self.calls = 0
        self.on_call = lambda number: None

    def __call__(self, text, **kwargs):
        self.calls += 1
        self.on_call(self.calls)
        yield SimpleNamespace(graphemes=text, audio=np.zeros(2400, dtype="float32"), tokens=[])


def run_conversion(tmp_path, cancel_on_call, subtitle_mode="Disabled"):
    from abogen.pyqt.conversion import ConversionThread

    app = QApplication.instance() or QApplication([])
    source = tmp_path / "book.txt"
    text = "\n".join(f"<<CHAPTER_MARKER:Part {i}>>\nSome text {i}." for i in range(CHAPTERS))
    source.write_text(text, encoding="utf-8")

    backend = FakeBackend()
    thread = ConversionThread(
        str(source), Language.EN_US, 1.0, "af_heart", "Save next to input file", str(tmp_path),
        subtitle_mode, "wav", backend, time.time(), len(text), use_gpu=False,
    )
    thread.load_voice_cached = lambda name, tts: name
    thread.replace_single_newlines = False
    thread.save_chapters_separately = False
    thread.merge_chapters_at_end = True
    thread.chapter_options_set = True
    thread.read_closing_outro = False

    finished = []
    thread.conversion_finished.connect(
        lambda message, path: finished.append((message, path)), Qt.ConnectionType.DirectConnection
    )
    backend.on_call = lambda number: thread.cancel() if number == cancel_on_call else None
    thread.run()
    del app
    return backend, finished


@pytest.mark.parametrize("subtitle_mode", ["Disabled", "Line"])
@pytest.mark.parametrize("cancel_on_call", [1, 2, CHAPTERS])
def test_cancel_stops_and_reports_once(tmp_path, cancel_on_call, subtitle_mode):
    backend, finished = run_conversion(tmp_path, cancel_on_call, subtitle_mode)
    assert backend.calls == cancel_on_call
    assert finished == [("Cancelled", None)]
    # Fails on Windows if a file was left open
    for path in tmp_path.iterdir():
        path.unlink()


def test_without_cancel_all_chapters_are_converted(tmp_path):
    backend, finished = run_conversion(tmp_path, cancel_on_call=None)
    assert backend.calls == CHAPTERS
    assert len(finished) == 1
    assert finished[0][1] is not None
