"""Queue items must keep their chapter splitting options.

Options picked in ChapterOptionsDialog are per-book structure settings and should
survive add_to_queue -> start_next_queued_item -> start_conversion.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtWidgets import QApplication, QDialog, QWidget  # noqa: E402

from abogen.domain.enums import Language  # noqa: E402
from abogen.domain.settings_core import all_settings_defaults  # noqa: E402
from abogen.pyqt.queued_item import QueuedItem  # noqa: E402
import abogen.pyqt.gui as gui_module  # noqa: E402
from abogen.pyqt.gui import abogen as MainWindow  # noqa: E402


class _DummySignal:
    def __init__(self):
        self.handlers = []

    def connect(self, handler):
        self.handlers.append(handler)


class _FakeWidget:
    def __init__(self, value=0, text=""):
        self._value = value
        self._text = text

    def value(self):
        return self._value

    def setValue(self, value):
        self._value = value

    def setFormat(self, fmt):
        pass

    def hide(self):
        pass

    def show(self):
        pass

    def setEnabled(self, enabled):
        pass

    def isChecked(self):
        return False

    def currentText(self):
        return self._text


class _FakeInputBox:
    """Mimics InputBox.clear_input(), which resets chapter flags on the window."""

    def __init__(self, window, text):
        self._window = window
        self._text = text

    def set_error(self, message):
        raise AssertionError(f"Unexpected input error: {message}")

    def clear_input(self):
        self._window.selected_file = None
        self._window.displayed_file_path = None
        self._window.save_chapters_separately = None
        self._window.merge_chapters_at_end = None

    def _human_readable_size(self, size):
        return f"{size} B"


class _FakeChapterDialog:
    def __init__(self, count, parent=None, options=None):
        self.count = count
        self._options = options or {
            "save_chapters_separately": True,
            "merge_chapters_at_end": False,
        }

    def setWindowModality(self, modality):
        pass

    def exec(self):
        return QDialog.DialogCode.Accepted

    def get_options(self):
        return self._options


@pytest.fixture
def window_factory(monkeypatch, tmp_path):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(gui_module, "save_config", lambda cfg: None)
    monkeypatch.setattr(gui_module, "prevent_sleep_start", lambda: None)
    monkeypatch.setattr(gui_module, "prevent_sleep_end", lambda: None)
    monkeypatch.setattr(gui_module, "get_gpu_acceleration", lambda enabled: ("no gpu", False))

    class _ImmediateLoadThread:
        def __init__(self, callback, lang_code=None, use_gpu=None):
            self.callback = callback

        def start(self):
            self.callback(object(), None)

    monkeypatch.setattr(gui_module, "LoadPipelineThread", _ImmediateLoadThread)

    windows = []

    def make_window(file_type="txt", save_chapters=None, merge_chapters=None):
        text = "\n".join(
            f"<<CHAPTER_MARKER:Part {i}>>\nChapter body {i}." for i in range(1, 4)
        )
        source = tmp_path / "book.txt"
        source.write_text(text, encoding="utf-8")
        out_dir = tmp_path / "out"
        out_dir.mkdir(exist_ok=True)

        class Window(QWidget):
            pass

        window = Window()
        window.selected_file = str(source)
        window.selected_file_type = file_type
        window.displayed_file_path = None
        window.save_chapters_separately = save_chapters
        window.merge_chapters_at_end = merge_chapters
        window.selected_chapters = {1, 2, 3}
        window.save_option = "Choose output folder"
        window.selected_output_folder = str(out_dir)
        window.selected_format = "wav"
        window.char_count = len(text)
        window.replace_single_newlines = True
        window.use_silent_gaps = False
        window.subtitle_speed_method = "tts"
        window.word_substitutions_enabled = False
        window.word_substitutions_list = ""
        window.case_sensitive_substitutions = False
        window.replace_all_caps = False
        window.replace_numerals = False
        window.fix_nonstandard_punctuation = False
        window.separate_chapters_format = "wav"
        window.read_title_intro = False
        window.read_closing_outro = True
        window.max_subtitle_words = 50
        window.silence_duration = 2.0
        window.use_spacy_segmentation = True
        window.queued_items = []
        window.current_queue_index = 0
        window.config = all_settings_defaults()
        window.config["queue_override_settings"] = False
        window.selected_lang = Language.EN_US

        window.speed_slider = _FakeWidget(value=100)
        window.save_combo = _FakeWidget(text="Save next to input file")
        window.progress_bar = _FakeWidget()
        window.etr_label = _FakeWidget()
        window.controls_widget = _FakeWidget()
        window.queue_row_widget = _FakeWidget()
        window.btn_cancel = _FakeWidget()
        window.finish_widget = _FakeWidget()
        window.gpu_checkbox = _FakeWidget()
        window.input_box = _FakeInputBox(window, text)

        window.get_actual_subtitle_mode = lambda: "Disabled"
        window.get_voice_formula = lambda: "af_heart"
        window.get_selected_lang = lambda voice: Language.EN_US
        window.enqueue = lambda item: window.queued_items.append(item)
        window.enable_disable_queue_buttons = lambda: None
        window.convert_input_box_to_log = lambda: None
        window.update_progress = lambda *args, **kwargs: None
        window.update_log = lambda *args, **kwargs: None
        window.on_conversion_finished = lambda *args, **kwargs: None
        window.cancel_conversion = lambda: setattr(window, "cancelled", True)
        window.show_chapter_options_dialog = (
            lambda count: MainWindow.show_chapter_options_dialog(window, count)
        )
        window.start_conversion = (
            lambda from_queue=False: MainWindow.start_conversion(
                window, from_queue=from_queue
            )
        )
        windows.append(window)
        return window

    yield make_window
    for window in windows:
        window.close()
    app.processEvents()


def _capture_conversion_threads(monkeypatch):
    created = []
    started = threading.Event()

    class FakeConversionThread:
        def __init__(self, *args, **kwargs):
            self.kwargs = kwargs
            self.save_base_path = kwargs.get("save_base_path")
            self.display_path = None
            self.started = False
            self.chapter_options = None
            for name in (
                "progress_updated",
                "log_updated",
                "conversion_finished",
                "chapters_detected",
            ):
                setattr(self, name, _DummySignal())
            created.append(self)

        def start(self):
            self.started = True
            started.set()

        def isRunning(self):
            return False

        def set_chapter_options(self, options):
            self.chapter_options = options

    monkeypatch.setattr(gui_module, "ConversionThread", FakeConversionThread)
    return created, started


def _make_queued_item(path, save_chapters=None, merge_chapters=None):
    path = Path(path)
    return QueuedItem(
        file_name=str(path),
        lang_code=Language.EN_US,
        speed=1.0,
        voice="af_heart",
        save_option="Choose output folder",
        output_folder=str(path.parent),
        subtitle_mode="Disabled",
        output_format="wav",
        total_char_count=120,
        save_base_path=str(path),
        save_chapters_separately=save_chapters,
        merge_chapters_at_end=merge_chapters,
    )


def test_dialog_choice_survives_add_to_queue_and_queue_run(
    window_factory, monkeypatch
):
    window = window_factory(file_type="txt")
    created, started = _capture_conversion_threads(monkeypatch)

    # Single-book run: user accepts "save chapters separately" in the dialog.
    single_run_thread = SimpleNamespace(
        isRunning=lambda: True,
        received=None,
        set_chapter_options=lambda opts: setattr(single_run_thread, "received", opts),
    )
    window.conversion_thread = single_run_thread
    monkeypatch.setattr(
        gui_module, "ChapterOptionsDialog", _FakeChapterDialog
    )

    MainWindow.show_chapter_options_dialog(window, 3)
    assert single_run_thread.received == {
        "save_chapters_separately": True,
        "merge_chapters_at_end": False,
    }
    assert window.save_chapters_separately is True

    # Add the book to the queue (clear_input() then resets the window flags).
    MainWindow.add_to_queue(window)
    assert len(window.queued_items) == 1
    assert window.queued_items[0].save_chapters_separately is True
    assert window.queued_items[0].merge_chapters_at_end is False

    # Run from the queue: thread must receive the saved options and not re-prompt.
    window.current_queue_index = 0
    MainWindow.start_next_queued_item(window)
    assert started.wait(timeout=5)
    assert len(created) == 1
    assert getattr(created[0], "save_chapters_separately", None) is True
    assert getattr(created[0], "merge_chapters_at_end", None) is False


def test_queued_txt_item_with_saved_options_does_not_lose_them(
    window_factory, monkeypatch
):
    window = window_factory(file_type="txt")
    created, started = _capture_conversion_threads(monkeypatch)
    item = _make_queued_item(
        window.selected_file, save_chapters=True, merge_chapters=False
    )
    window.queued_items = [item]
    window.current_queue_index = 0

    MainWindow.start_next_queued_item(window)
    assert started.wait(timeout=5)
    assert len(created) == 1
    assert getattr(created[0], "save_chapters_separately", None) is True
    assert getattr(created[0], "merge_chapters_at_end", None) is False


def test_unset_queue_options_are_not_passed_as_none(window_factory, monkeypatch):
    # Window still has selected_file_type="epub" from an earlier book, while the
    # queued item itself has no explicit chapter choice (None). Passing None onto
    # the thread makes hasattr() true and skips the dialog while merging.
    window = window_factory(
        file_type="epub", save_chapters=None, merge_chapters=None
    )
    created, started = _capture_conversion_threads(monkeypatch)
    window.queued_items = [
        _make_queued_item(
            window.selected_file, save_chapters=None, merge_chapters=None
        )
    ]
    window.current_queue_index = 0

    MainWindow.start_next_queued_item(window)
    assert started.wait(timeout=5)
    assert len(created) == 1
    assert not hasattr(created[0], "save_chapters_separately")
    assert not hasattr(created[0], "merge_chapters_at_end")


def test_non_queue_txt_still_prompts_for_options(window_factory, monkeypatch):
    # Non-queue single .txt conversions keep asking via ChapterOptionsDialog even
    # if a previous run left save_chapters_separately on the window.
    window = window_factory(
        file_type="txt", save_chapters=True, merge_chapters=False
    )
    created, started = _capture_conversion_threads(monkeypatch)

    MainWindow.start_conversion(window, from_queue=False)
    assert started.wait(timeout=5)
    assert len(created) == 1
    assert not hasattr(created[0], "save_chapters_separately")
