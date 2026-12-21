"""Dynamic JSON-schema-driven model configuration dialog for PyQt.

Replaces legacy hardcoded per-engine settings pop-ups. Controls are generated
from the same Abogen-compatible audio.cpp model schema used by the WebUI and
HTTP API. Options Abogen already manages (language, voice, speed, text,
chunking, reference inputs, streaming and phonemizer provisioning) are
filtered out. Only explicitly overridden values are returned and saved.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from abogen.domain.model_config_schema import (
    config_schema,
    filter_config_values,
    model_config_for,
    validate_model_config,
    validate_option_value,
)

try:  # pragma: no cover - optional dependency
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import (
        QCheckBox,
        QComboBox,
        QDialog,
        QDialogButtonBox,
        QDoubleSpinBox,
        QFileDialog,
        QFormLayout,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QMessageBox,
        QPlainTextEdit,
        QPushButton,
        QScrollArea,
        QSlider,
        QSpinBox,
        QTabWidget,
        QVBoxLayout,
        QWidget,
    )
except Exception:  # pragma: no cover - tests may import pure helpers
    Qt = None  # type: ignore[assignment]
    QDialog = object  # type: ignore[misc,assignment]

try:  # pragma: no cover - optional multimedia preview
    from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
    from PyQt6.QtCore import QUrl
except Exception:  # pragma: no cover
    QAudioOutput = None  # type: ignore[assignment]
    QMediaPlayer = None  # type: ignore[assignment]
    QUrl = None  # type: ignore[assignment]


TAB_DEFINITIONS = (
    ("generation", "Generation & Quality"),
    ("session_advanced", "Session & Advanced"),
)

_ADVANCED_REQUEST_KEYS = frozenset(
    {
        "phoneme_rules",
        "pronunciations",
        "exec_plan",
        "lora",
        "lora_scale",
        "lora_id",
        "lora_max_rank",
        "lora_root",
    }
)


def option_tab(option: Mapping[str, Any]) -> str:
    category = str(option.get("category") or "")
    if category == "session_advanced":
        return "session_advanced"
    if category == "generation":
        return "generation"
    scope = str(option.get("scope") or "request")
    if scope in {"session", "load"}:
        return "session_advanced"
    key = str(option.get("key") or "")
    if key in _ADVANCED_REQUEST_KEYS:
        return "session_advanced"
    return "generation"


def option_control_kind(option: Mapping[str, Any]) -> str:
    option_type = str(option.get("type") or "string").lower()
    if option_type in {"bool", "boolean"}:
        return "checkbox"
    if option_type == "enum":
        return "combo"
    if option_type in {"int", "float"}:
        if option.get("min") is not None and option.get("max") is not None:
            return "slider_spin"
        return "spin"
    if option_type == "json" or option.get("json") or str(
        option.get("raw_type") or ""
    ).endswith("_list"):
        return "json"
    if option_type == "audio_path":
        return "audio_path"
    if option_type == "path":
        return "path"
    if option.get("multiline") or option.get("key") in {
        "instruct",
        "instruction",
        "reference_text",
        "prompt_text",
        "emotion_text",
        "system_prompt",
        "negative_prompt",
    }:
        return "textarea"
    return "text"


def _human_default(option: Mapping[str, Any]) -> str:
    if option.get("allow_model_default", True) or not option.get("has_default", False):
        return "Model default"
    value = option.get("default")
    if isinstance(value, bool):
        return "On" if value else "Off"
    if value in (None, ""):
        return "Model default"
    return str(value)


def _group_schema(schema: Mapping[str, Any]) -> Dict[str, List[Mapping[str, Any]]]:
    grouped: Dict[str, List[Mapping[str, Any]]] = {
        key: [] for key, _label in TAB_DEFINITIONS
    }
    for scope_key in ("request_options", "session_options", "load_options"):
        for option in schema.get(scope_key) or ():
            if isinstance(option, Mapping) and option.get("key"):
                grouped[option_tab(option)].append(option)
    return grouped


class DynamicModelConfigDialog(QDialog):  # type: ignore[misc]
    """Schema-driven model configuration popup shared by all audio.cpp models."""

    def __init__(
        self,
        schema: Mapping[str, Any],
        *,
        request_options: Optional[Mapping[str, Any]] = None,
        session_options: Optional[Mapping[str, Any]] = None,
        load_options: Optional[Mapping[str, Any]] = None,
        parent: Any = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(
            f"{schema.get('display_name') or schema.get('model_id') or 'Model'} Configuration"
        )
        self.resize(720, 680)
        self.schema = config_schema(schema)
        self._editors: Dict[Tuple[str, str], Dict[str, Any]] = {}
        self._touched: set[Tuple[str, str]] = set()
        self._resetting = False
        self._initial_session = dict(session_options or {})
        self._initial_request = dict(request_options or {})
        self._initial_load = dict(load_options or {})
        self._build_ui(
            request_options=request_options or {},
            session_options=session_options or {},
            load_options=load_options or {},
        )

    def _build_ui(
        self,
        *,
        request_options: Mapping[str, Any],
        session_options: Mapping[str, Any],
        load_options: Mapping[str, Any],
    ) -> None:
        layout = QVBoxLayout(self)
        description = str(self.schema.get("description") or "").strip()
        if description:
            subtitle = QLabel(description)
            subtitle.setWordWrap(True)
            layout.addWidget(subtitle)
        grouped = _group_schema(self.schema)
        saved_by_scope = {
            "request": request_options,
            "session": session_options,
            "load": load_options,
        }
        has_any_tab = any(grouped.get(tab_id) for tab_id, _label in TAB_DEFINITIONS)
        if has_any_tab:
            tabs = QTabWidget(self)
            for tab_id, label in TAB_DEFINITIONS:
                options = grouped.get(tab_id) or []
                if not options:
                    continue
                scroll = QScrollArea(self)
                scroll.setWidgetResizable(True)
                container = QWidget(scroll)
                form = QFormLayout(container)
                for option in options:
                    self._add_option_row(
                        form,
                        option,
                        saved_by_scope.get(str(option.get("scope") or "request"), {}),
                    )
                scroll.setWidget(container)
                tabs.addTab(scroll, label)
            layout.addWidget(tabs, 1)
        else:
            empty = QLabel("This model has no Abogen-configurable options.")
            empty.setWordWrap(True)
            layout.addWidget(empty, 1)
        button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        reset_all = QPushButton("Reset All to Defaults", self)
        reset_all.clicked.connect(self.reset_all)
        button_box.addButton(reset_all, QDialogButtonBox.ButtonRole.ResetRole)
        button_box.accepted.connect(self._on_accept)
        button_box.rejected.connect(self.reject)
        layout.addWidget(button_box)

    def _option_tooltip(self, option: Mapping[str, Any]) -> str:
        parts = []
        if option.get("description"):
            parts.append(str(option["description"]))
        parts.append(f"Default: {_human_default(option)}")
        minimum, maximum = option.get("min"), option.get("max")
        if minimum is not None and maximum is not None:
            parts.append(f"Range: {minimum} to {maximum}")
        elif minimum is not None:
            parts.append(f"Minimum: {minimum}")
        elif maximum is not None:
            parts.append(f"Maximum: {maximum}")
        return "\n".join(parts)

    def _add_option_row(
        self,
        form: QFormLayout,
        option: Mapping[str, Any],
        saved: Mapping[str, Any],
    ) -> None:
        scope = str(option.get("scope") or "request")
        key = str(option.get("key") or "").strip()
        if not key:
            return
        if scope not in {"request", "session", "load"}:
            scope = "request"
        label = str(option.get("label") or key)
        is_session = scope in {"session", "load"}
        if is_session:
            label = f"{label} (applies on model reload)"
        if option.get("required"):
            label = f"{label} *"
        kind = option_control_kind(option)
        row = QWidget()
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        error_label: Optional[QLabel] = None
        session_note: Optional[QLabel] = None

        def mark_touched(_value: Any = None) -> None:
            if self._resetting:
                return
            self._touched.add((scope, key))

        def show_error(message: str) -> None:
            nonlocal error_label
            if message:
                if error_label is None:
                    error_label = QLabel("")
                    error_label.setStyleSheet("color: #b42318;")
                    error_label.setWordWrap(True)
                    form.addRow("", error_label)
                error_label.setText(message)
                error_label.setVisible(True)
            elif error_label is not None:
                error_label.setText("")
                error_label.setVisible(False)
        has_saved = key in saved
        if has_saved:
            self._touched.add((scope, key))
        widget_kind = kind
        value_getter: Callable[[], Any]
        reset_widget: Callable[[], None]
        cast_widget: Any

        if widget_kind == "checkbox":
            widget = QCheckBox("Enabled", row)
            saved_val = saved.get(key) if has_saved else bool(option.get("default") or False)
            widget.setChecked(bool(saved_val))
            widget.toggled.connect(mark_touched)
            row_layout.addWidget(widget)
            value_getter = lambda: bool(widget.isChecked())
            reset_widget = lambda: widget.setChecked(bool(option.get("default") or False))
            cast_widget = widget
        elif widget_kind == "combo":
            widget = QComboBox(row)
            choices = [str(item) for item in option.get("choices") or option.get("enum_values") or ()]
            if option.get("allow_model_default", True):
                widget.addItem(f"Model default ({_human_default(option)})", None)
            for choice in choices:
                suffix = " (default)" if option.get("has_default") and str(option.get("default")) == choice else ""
                widget.addItem(f"{choice}{suffix}", choice)
            saved_val = saved.get(key) if has_saved else None
            if saved_val is not None:
                index = widget.findData(str(saved_val))
                if index >= 0:
                    widget.setCurrentIndex(index)
            widget.currentIndexChanged.connect(mark_touched)
            row_layout.addWidget(widget, 1)
            value_getter = lambda: widget.currentData()
            reset_widget = lambda: widget.setCurrentIndex(0)
            cast_widget = widget
        elif widget_kind in {"spin", "slider_spin"}:
            is_int = str(option.get("type")) == "int"
            if is_int:
                spin: Any = QSpinBox(row)
                int_min = (
                    max(-2_147_483_648, min(2_147_483_647, int(option["min"])))
                    if option.get("min") is not None
                    else -2_147_483_648
                )
                int_max = (
                    max(-2_147_483_648, min(2_147_483_647, int(option["max"])))
                    if option.get("max") is not None
                    else 2_147_483_647
                )
                if int_min > int_max:
                    int_min, int_max = int_max, int_min
                spin.setRange(int_min, int_max)
                spin.setSingleStep(max(1, int(option.get("step") or 1)))
            else:
                spin = QDoubleSpinBox(row)
                spin.setDecimals(4)
                spin.setRange(
                    float(option["min"]) if option.get("min") is not None else -1e12,
                    float(option["max"]) if option.get("max") is not None else 1e12,
                )
                spin.setSingleStep(float(option.get("step") or 0.01))
            default_val = option.get("default")
            if default_val is None:
                default_val = option.get("min") if option.get("min") is not None else 0
            raw_initial = saved.get(key, default_val) if has_saved else default_val
            if is_int:
                initial = max(
                    int(spin.minimum()),
                    min(int(spin.maximum()), int(raw_initial)),
                )
                spin.setValue(initial)
            else:
                spin.setValue(float(raw_initial))
            spin.valueChanged.connect(mark_touched)
            slider: Optional[QSlider] = None
            if widget_kind == "slider_spin" and option.get("min") is not None and option.get("max") is not None:
                slider = QSlider(Qt.Orientation.Horizontal, row)
                if is_int:
                    low, high = float(spin.minimum()), float(spin.maximum())
                else:
                    low, high = float(option["min"]), float(option["max"])
                scale = 1000 if not is_int else 1
                slider.setRange(
                    max(-2_147_483_648, min(2_147_483_647, int(round(low * scale)))),
                    max(-2_147_483_648, min(2_147_483_647, int(round(high * scale)))),
                )
                slider.setValue(int(round(float(spin.value()) * scale)))
                if not is_int:
                    slider.valueChanged.connect(
                        lambda value: spin.setValue(float(value) / scale)
                    )
                    spin.valueChanged.connect(
                        lambda value: (
                            slider.blockSignals(True),
                            slider.setValue(int(round(float(value) * scale))),
                            slider.blockSignals(False),
                        )
                    )
                else:
                    slider.valueChanged.connect(spin.setValue)
                    spin.valueChanged.connect(slider.setValue)
                row_layout.addWidget(slider, 1)
            row_layout.addWidget(spin)
            value_getter = (
                (lambda: int(spin.value()))
                if is_int
                else (lambda: float(spin.value()))
            )

            def _reset_numeric() -> None:
                default = option.get("default")
                if default is None:
                    default = option.get("min") if option.get("min") is not None else 0
                if is_int:
                    spin.setValue(
                        max(int(spin.minimum()), min(int(spin.maximum()), int(default)))
                    )
                else:
                    spin.setValue(float(default))

            reset_widget = _reset_numeric
            cast_widget = spin
        elif widget_kind == "json":
            widget = QPlainTextEdit(row)
            widget.setPlaceholderText(_human_default(option))
            if has_saved:
                saved_val = saved.get(key)
                widget.setPlainText(
                    saved_val if isinstance(saved_val, str) else json.dumps(saved_val, ensure_ascii=False, indent=2)
                )
            widget.textChanged.connect(mark_touched)
            row_layout.addWidget(widget, 1)
            value_getter = lambda: widget.toPlainText()
            reset_widget = lambda: widget.setPlainText("")
            cast_widget = widget
        elif widget_kind in {"textarea", "path", "audio_path"}:
            if widget_kind == "textarea":
                widget = QPlainTextEdit(row)
                widget.setPlaceholderText(_human_default(option))
                if has_saved:
                    widget.setPlainText(str(saved.get(key) or ""))
                widget.textChanged.connect(mark_touched)
                row_layout.addWidget(widget, 1)
                value_getter = lambda: widget.toPlainText()
                reset_widget = lambda: widget.setPlainText("")
                cast_widget = widget
            else:
                line = QLineEdit(row)
                line.setPlaceholderText(_human_default(option))
                if has_saved:
                    line.setText(str(saved.get(key) or ""))
                line.textChanged.connect(mark_touched)
                row_layout.addWidget(line, 1)
                browse = QPushButton("Browse...", row)
                browse.clicked.connect(
                    lambda _checked=False, target=line, opt=option: self._browse_path(target, opt)
                )
                row_layout.addWidget(browse)
                if widget_kind == "audio_path":
                    play = QPushButton("Play", row)
                    play.clicked.connect(lambda _checked=False, target=line: self._play_audio(target))
                    row_layout.addWidget(play)
                value_getter = lambda: line.text()
                reset_widget = lambda: line.setText("")
                widget = line
                cast_widget = line
        else:
            widget = QLineEdit(row)
            widget.setPlaceholderText(_human_default(option))
            if has_saved:
                widget.setText(str(saved.get(key) or ""))
            widget.textChanged.connect(mark_touched)
            row_layout.addWidget(widget, 1)
            value_getter = lambda: widget.text()
            reset_widget = lambda: widget.setText("")
            cast_widget = widget

        reset_button = QPushButton("Reset", row)
        reset_button.setToolTip(f"Reset {label} to the model default")

        def reset_field() -> None:
            self._touched.discard((scope, key))
            self._resetting = True
            try:
                reset_widget()
            finally:
                self._resetting = False
            show_error("")

        reset_button.clicked.connect(reset_field)
        row_layout.addWidget(reset_button)
        row.setToolTip(self._option_tooltip(option))
        if is_session:
            session_note = QLabel("Applies on model reload")
            session_note.setToolTip("Changing this option reloads the active model session when saved.")
        label_widget = QLabel(label)
        label_widget.setToolTip(self._option_tooltip(option))
        form.addRow(label_widget, row)
        if session_note is not None:
            form.addRow("", session_note)
        self._editors[(scope, key)] = {
            "option": option,
            "scope": scope,
            "key": key,
            "get": value_getter,
            "widget": cast_widget,
            "reset": reset_field,
            "error": show_error,
            "label": label_widget,
        }

    def _browse_path(self, line: QLineEdit, option: Mapping[str, Any]) -> None:
        filters = "Audio files (*.wav *.mp3 *.flac *.ogg *.m4a);;All files (*)" if option.get("type") == "audio_path" else "All files (*)"
        path, _selected = QFileDialog.getOpenFileName(
            self, f"Choose {option.get('label') or option.get('key')}", line.text(), filters
        )
        if path:
            line.setText(path)
            self._touched.add((str(option.get("scope") or "request"), str(option.get("key"))))

    def _play_audio(self, line: QLineEdit) -> None:
        path = line.text().strip()
        if not path:
            return
        if QMediaPlayer is None or QAudioOutput is None or QUrl is None:
            QMessageBox.information(self, "Audio preview", "Qt multimedia is not available in this installation.")
            return
        try:
            if not hasattr(self, "_player") or self._player is None:
                self._player = QMediaPlayer(self)
                self._audio_output = QAudioOutput(self)
                self._player.setAudioOutput(self._audio_output)
            self._player.setSource(QUrl.fromLocalFile(path))
            self._player.play()
        except Exception as exc:
            QMessageBox.warning(self, "Audio preview", f"Could not play audio: {exc}")

    def reset_all(self) -> None:
        self._touched.clear()
        self._resetting = True
        try:
            for editor in self._editors.values():
                editor["reset"]()
        finally:
            self._resetting = False
        self._touched.clear()

    def set_option_value(self, scope: str, key: str, value: Any) -> None:
        """Programmatic editor update used by tests and presets."""
        editor = self._editors.get((scope, key))
        if editor is None:
            return
        widget = editor["widget"]
        option = editor["option"]
        if option_control_kind(option) == "checkbox":
            widget.setChecked(bool(value))
        elif option_control_kind(option) == "combo":
            index = widget.findData(value)
            if index >= 0:
                widget.setCurrentIndex(index)
        elif hasattr(widget, "setValue"):
            widget.setValue(int(value) if str(option.get("type")) == "int" else float(value))
        elif hasattr(widget, "setPlainText"):
            widget.setPlainText(str(value))
        else:
            widget.setText(str(value))
        self._touched.add((scope, key))

    def _collect_scope(self, scope: str) -> Dict[str, Any]:
        result: Dict[str, Any] = {}
        for (editor_scope, key), editor in self._editors.items():
            if editor_scope != scope or (editor_scope, key) not in self._touched:
                continue
            value = editor["get"]()
            if value is None and not editor["option"].get("required"):
                continue
            result[key] = value
        return result

    def request_options(self) -> Dict[str, Any]:
        return self._collect_scope("request")

    def session_options(self) -> Dict[str, Any]:
        return self._collect_scope("session")

    def load_options(self) -> Dict[str, Any]:
        return self._collect_scope("load")

    def validate(self) -> Tuple[bool, Dict[str, str]]:
        all_errors: Dict[str, str] = {}
        for scope, values in (
            ("request", self.request_options()),
            ("session", self.session_options()),
            ("load", self.load_options()),
        ):
            descriptors = {
                str(item.get("key")): item
                for item in self.schema.get(
                    {"request": "request_options", "session": "session_options", "load": "load_options"}[scope]
                )
                or ()
                if isinstance(item, Mapping)
            }
            for key, value in values.items():
                option = descriptors.get(key)
                if option is None:
                    continue
                ok, message, _coerced = validate_option_value(option, value)
                if ok and option_control_kind(option) == "json":
                    try:
                        if option.get("raw_type", "").endswith("_list"):
                            if not isinstance(value, list):
                                json.loads(value)
                        else:
                            json.loads(value)
                    except Exception:
                        ok, message = False, f"{option.get('label') or key} must be valid JSON"
                if not ok:
                    all_errors[f"{scope}:{key}"] = message
                    editor = self._editors.get((scope, key))
                    if editor is not None:
                        editor["error"](message)
        return not all_errors, all_errors

    def session_options_changed(self) -> bool:
        return (
            self.session_options() != self._initial_session
            or self.load_options() != self._initial_load
        )

    def _on_accept(self) -> None:
        ok, errors = self.validate()
        if not ok:
            QMessageBox.warning(
                self,
                "Invalid configuration",
                "\n".join(errors.values()) or "Check the highlighted fields.",
            )
            return
        self.accept()

    def apply_to_settings(self, *, model_id: str = "", settings_service: Any = None) -> Dict[str, Any]:
        """Persist overrides and reload the active session if session options changed."""
        from abogen.application.settings_service import SettingsService

        service = settings_service or SettingsService()
        all_settings = service.get_all()
        configs = dict(all_settings.get("model_configs") or {})
        variant_id = str(
            self.schema.get("variant_id")
            or self.schema.get("model_id")
            or model_id
        )
        entry: Dict[str, Any] = {
            "request_options": self.request_options(),
            "session_options": self.session_options(),
        }
        if self.load_options():
            entry["load_options"] = self.load_options()
        if entry["request_options"] or entry["session_options"] or entry.get("load_options"):
            configs[variant_id] = entry
        else:
            configs.pop(variant_id, None)
        service.update({"model_configs": configs})
        reload_result: Dict[str, Any] = {"reloaded": False}
        if self.session_options_changed():
            try:
                from abogen.application.engines.audiocpp_manager import get_audiocpp_manager

                manager = get_audiocpp_manager()
                if manager.active_variant_id() == variant_id:
                    reload_result = manager.reload_active_model(variant_id)
            except Exception as exc:
                reload_result = {"reloaded": False, "reason": str(exc)}
        return {
            "saved": True,
            "variant_id": variant_id,
            "config": entry,
            "session_reload_required": self.session_options_changed(),
            "reload": reload_result,
        }


def load_model_config_dialog(
    engine_id: str,
    *,
    variant_id: str = "",
    parent: Any = None,
    service: Any = None,
) -> Optional[DynamicModelConfigDialog]:
    """Open helper that resolves schema and saved overrides from settings."""
    from abogen.application.engines.model_schema_service import (
        get_model_schema_service,
    )
    from abogen.application.settings_service import SettingsService

    schema_service = service or get_model_schema_service()
    schema = schema_service.config_schema_for(engine_id, variant_id)
    if schema is None:
        return None
    settings = SettingsService().get_all()
    saved = model_config_for(
        settings.get("model_configs"),
        variant_id=str(schema.get("variant_id") or schema.get("model_id") or variant_id),
        engine_id=engine_id,
        family=str(schema.get("family") or ""),
    )
    return DynamicModelConfigDialog(
        schema,
        request_options=filter_config_values(
            schema, "request", saved.get("request_options") or {}
        ),
        session_options=filter_config_values(
            schema, "session", saved.get("session_options") or {}
        ),
        load_options=filter_config_values(
            schema, "load", saved.get("load_options") or {}
        ),
        parent=parent,
    )


__all__ = [
    "DynamicModelConfigDialog",
    "TAB_DEFINITIONS",
    "load_model_config_dialog",
    "option_control_kind",
    "option_tab",
]
