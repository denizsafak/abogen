"""Bursts of progress updates must not overflow the GUI thread's stack.

Batched synthesis finishes many segments at once. If the progress handler runs
the event loop, every queued update is handled inside the previous one.
"""

from __future__ import annotations

import os
import threading

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtCore import QObject, pyqtSignal  # noqa: E402
from PyQt6.QtWidgets import QApplication, QLabel, QProgressBar, QPushButton, QWidget  # noqa: E402


class Emitter(QObject):
    progress = pyqtSignal(int, str)


def test_progress_updates_do_not_nest():
    from abogen.pyqt.gui import abogen as MainWindow

    app = QApplication.instance() or QApplication([])

    class Window(QWidget):
        def __init__(self):
            super().__init__()
            self.progress_bar = QProgressBar(self)
            self.etr_label = QLabel(self)
            self.btn_cancel = QPushButton(self)
            self.depth = self.max_depth = self.updates = 0

        def update_progress(self, value, etr):
            self.updates += 1
            self.depth += 1
            self.max_depth = max(self.max_depth, self.depth)
            MainWindow.update_progress(self, value, etr)
            self.depth -= 1

    window = Window()
    window.show()
    emitter = Emitter()
    emitter.progress.connect(window.update_progress)
    burst = threading.Thread(
        target=lambda: [emitter.progress.emit(i % 100, "00:00:01") for i in range(50)]
    )
    burst.start()
    burst.join()
    app.processEvents()

    assert window.updates == 50
    assert window.max_depth == 1
