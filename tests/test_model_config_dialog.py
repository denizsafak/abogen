"""PyQt dynamic model configuration dialog tests (offscreen)."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from abogen.application.engines.model_schema_service import ModelSchemaService


_QT_APP = None


def _app():
    global _QT_APP
    pytest.importorskip("PyQt6")
    from PyQt6.QtWidgets import QApplication

    if QApplication.instance() is None:
        _QT_APP = QApplication([])
    return QApplication.instance()


def test_dynamic_dialog_builds_controls_resets_and_validates() -> None:
    _app()
    from abogen.pyqt.model_config_dialog import (
        DynamicModelConfigDialog,
        option_control_kind,
        option_tab,
    )

    assert option_tab({"key": "temperature", "category": "generation"}) == "generation"
    assert option_tab({"key": "weight_type", "scope": "session"}) == "session_advanced"
    assert option_tab({"key": "lora_id", "scope": "request"}) == "session_advanced"
    assert option_tab({"key": "instruct", "category": "voice_style"}) == "generation"
    assert option_control_kind({"type": "bool"}) == "checkbox"
    assert option_control_kind({"type": "enum"}) == "combo"
    assert option_control_kind({"type": "float", "min": 0, "max": 1}) == "slider_spin"
    assert option_control_kind({"type": "int"}) == "spin"
    assert option_control_kind({"key": "exec_plan", "type": "json"}) == "json"
    assert option_control_kind({"key": "lora", "type": "path"}) == "path"

    service = ModelSchemaService()
    raw_schema = service.schema_for("qwen3_tts", "qwen3-tts-1.7b-base")
    assert raw_schema is not None
    raw_request = {item["key"] for item in raw_schema["request_options"]}
    assert {"language", "voice_id", "seed", "instruct", "reference_text"} <= raw_request

    schema = service.config_schema_for("qwen3_tts", "qwen3-tts-1.7b-base")
    assert schema is not None
    options = {item["key"]: item for item in schema["request_options"]}
    assert {"temperature", "top_k", "max_tokens", "seed"} <= set(options)
    assert not {
        "language",
        "voice_id",
        "speed",
        "instruct",
        "reference_text",
    } & set(options)
    session = {item["key"]: item for item in schema["session_options"]}
    assert option_tab(session["weight_type"]) == "session_advanced"

    # The dialog filters even when a raw schema is passed directly.
    dialog = DynamicModelConfigDialog(
        raw_schema,
        request_options={"temperature": 0.7, "language": "ja", "seed": 9},
        session_options={"weight_type": "q8_0"},
    )
    assert dialog.request_options() == {
        "temperature": pytest.approx(0.7),
        "seed": 9,
    }
    assert dialog.session_options() == {"weight_type": "q8_0"}
    assert dialog.session_options_changed() is False

    dialog.set_option_value("request", "temperature", 0.5)
    dialog.set_option_value("session", "weight_type", "f16")
    assert dialog.request_options()["temperature"] == pytest.approx(0.5)
    assert dialog.session_options() == {"weight_type": "f16"}
    assert dialog.session_options_changed() is True
    ok, errors = dialog.validate()
    assert ok is True and errors == {}

    dialog.set_option_value("session", "exec_plan", "[not json")
    ok_bad, errors_bad = dialog.validate()
    assert ok_bad is False
    assert "session:exec_plan" in errors_bad

    dialog.reset_all()
    assert dialog.request_options() == {}
    assert dialog.session_options() == {}
