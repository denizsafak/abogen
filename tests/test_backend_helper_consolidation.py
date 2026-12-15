"""Regression tests for shared backend helpers consolidated across modules."""

from __future__ import annotations

import sys
import threading
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

from abogen.application import model_manager, voice_design_service
from abogen.application.events import EventBus
from abogen.domain import url_guard
from abogen.integrations.llm import LLMClientError, _build_headers, _build_url
from abogen.tts_plugin import offload, precision, seeding, utils as plugin_utils
from abogen.tts_plugin.errors import ModelLoadError, ModelNotFoundError


# ---------------------------------------------------------------------------
# Plugin boilerplate helpers
# ---------------------------------------------------------------------------


def test_keyword_introspection_handles_explicit_and_var_keyword() -> None:
    def explicit(first, second=2):
        return first, second

    def forwarding(**kwargs):
        return kwargs

    assert plugin_utils.accepts_keyword(explicit, "first") is True
    assert plugin_utils.accepts_keyword(explicit, "missing") is False
    assert plugin_utils.accepts_keyword(forwarding, "missing") is True
    assert plugin_utils.declares_keyword(explicit, "first") is True
    assert plugin_utils.declares_keyword(forwarding, "missing") is False
    assert plugin_utils.supported_kwargs(
        explicit, {"first": 1, "second": 2, "extra": 3}
    ) == {"first": 1, "second": 2}
    assert plugin_utils.supported_kwargs(forwarding, {"anything": 1}) == {
        "anything": 1
    }


def test_keyword_introspection_error_defaults_preserve_callers(monkeypatch) -> None:
    def target(first):
        return first

    def broken_signature(func):
        raise TypeError("builtin signature unavailable")

    monkeypatch.setattr(plugin_utils.inspect, "signature", broken_signature)

    assert plugin_utils.accepts_keyword(target, "first", on_error=True) is True
    assert plugin_utils.accepts_keyword(target, "first", on_error=False) is False
    assert plugin_utils.declares_keyword(target, "first") is False
    assert plugin_utils.supported_kwargs(target, {"first": 1, "other": 2}) == {
        "first": 1,
        "other": 2,
    }


def test_owned_plugins_use_shared_signature_helpers() -> None:
    from plugins.breeze_tts_2 import engine as breeze
    from plugins.dots_tts import engine as dots
    from plugins.index_tts import engine as index
    from plugins.qwen3_tts import engine as qwen

    assert breeze.supported_kwargs is plugin_utils.supported_kwargs
    assert index.supported_kwargs is plugin_utils.supported_kwargs
    assert qwen.accepts_keyword is plugin_utils.accepts_keyword
    assert dots.accepts_keyword is plugin_utils.accepts_keyword
    assert voice_design_service.accepts_keyword is plugin_utils.accepts_keyword


def test_packages_installed_and_runtime_helpers(monkeypatch) -> None:
    seen: list[str] = []

    def check(name: str) -> bool:
        seen.append(name)
        return name != "torch"

    assert plugin_utils.packages_installed(check, "numpy") is True
    assert plugin_utils.packages_installed(check, "numpy", "torch") is False
    assert seen == ["numpy", "numpy", "torch"]

    plugin_utils.require_runtime_available(True, "never raised")
    with pytest.raises(ModelNotFoundError) as excinfo:
        plugin_utils.require_runtime_available(False, "runtime missing")
    assert str(excinfo.value) == "runtime missing"

    offline_calls = 0

    def is_offline() -> bool:
        nonlocal offline_calls
        offline_calls += 1
        return True

    plugin_utils.require_weights_or_offline(
        Path("local-weights"), "weights missing", is_offline=is_offline
    )
    assert offline_calls == 0

    plugin_utils.require_weights_or_offline(
        None, "weights missing", is_offline=lambda: False
    )
    with pytest.raises(ModelNotFoundError) as excinfo:
        plugin_utils.require_weights_or_offline(
            None, "weights missing", is_offline=is_offline
        )
    assert str(excinfo.value) == "weights missing"
    assert offline_calls == 1


def test_existing_local_path_and_configured_model_resolution(tmp_path: Path) -> None:
    existing = tmp_path / "weights"
    existing.mkdir()
    missing = tmp_path / "missing"

    assert plugin_utils.existing_local_path(existing) is True
    assert plugin_utils.existing_local_path(str(existing)) is True
    assert plugin_utils.existing_local_path(missing) is False
    assert plugin_utils.existing_local_path(None) is False

    assert plugin_utils.resolve_configured_model(
        existing, SimpleNamespace(model="ignored"), "default-model"
    ) == str(existing)
    assert plugin_utils.resolve_configured_model(
        None, SimpleNamespace(model=" configured "), "default-model"
    ) == "configured"
    assert plugin_utils.resolve_configured_model(
        None, SimpleNamespace(model_id="id-model"), "default-model"
    ) == "id-model"
    assert plugin_utils.resolve_configured_model(
        None, "raw-config", "default-model"
    ) == "raw-config"
    assert plugin_utils.resolve_configured_model(
        None, None, "default-model"
    ) == "default-model"


def test_find_gguf_weight_and_resolve_model_path_errors(tmp_path: Path) -> None:
    (tmp_path / "voxcpm2-BF16.gguf").write_bytes(b"GGUF")
    (tmp_path / "voxcpm2-Q8_0.gguf").write_bytes(b"GGUF")
    found = plugin_utils.find_gguf_weight(
        tmp_path,
        ("voxcpm2-q8_0.gguf", "voxcpm2-bf16.gguf"),
        label="VoxCPM 2",
    )
    assert found.name == "voxcpm2-Q8_0.gguf"

    wrong_suffix = tmp_path / "weights.bin"
    wrong_suffix.write_bytes(b"data")
    with pytest.raises(ModelNotFoundError) as excinfo:
        plugin_utils.find_gguf_weight(
            wrong_suffix, ("x.gguf",), label="VoxCPM 2"
        )
    assert str(excinfo.value) == "VoxCPM 2 expects a .gguf weight file, got: weights.bin"

    missing = tmp_path / "absent"
    with pytest.raises(ModelNotFoundError) as excinfo:
        plugin_utils.find_gguf_weight(missing, ("x.gguf",), label="Breeze-TTS-2")
    assert str(excinfo.value) == (
        f"Breeze-TTS-2 weights were not found: {missing}. Install the model from Models."
    )

    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(ModelNotFoundError) as excinfo:
        plugin_utils.find_gguf_weight(empty, ("x.gguf",), label="Breeze-TTS-2")
    assert str(excinfo.value) == (
        f"No .gguf weights were found in {empty}. Install the model from Models."
    )

    with pytest.raises(ModelNotFoundError) as excinfo:
        plugin_utils.resolve_gguf_model_path(
            "repo/model",
            missing,
            default_model="repo/model",
            label="VoxCPM 2",
        )
    assert str(excinfo.value) == (
        f"VoxCPM 2 weights were not found: {missing}. Install the model from Models."
    )

    with pytest.raises(ModelNotFoundError) as excinfo:
        plugin_utils.resolve_gguf_model_path(
            "repo/model",
            None,
            default_model="repo/model",
            label="VoxCPM 2",
        )
    assert str(excinfo.value) == (
        "VoxCPM 2 weights are not installed. Install a GGUF variant from "
        "Models before selecting this engine."
    )


def test_raise_model_load_error_preserves_message_and_cause() -> None:
    cause = RuntimeError("bad weights")
    with pytest.raises(ModelLoadError) as excinfo:
        plugin_utils.raise_model_load_error("Demo Engine", cause, target="path/x")
    assert str(excinfo.value) == "Failed to load Demo Engine 'path/x': bad weights"
    assert excinfo.value.__cause__ is cause

    with pytest.raises(ModelLoadError) as excinfo:
        plugin_utils.raise_model_load_error("Demo Engine", cause)
    assert str(excinfo.value) == "Failed to load Demo Engine: bad weights"


def test_plugin_factories_preserve_runtime_and_offline_messages(monkeypatch) -> None:
    from plugins.audio8_tts import engine as audio8
    from plugins.dots_tts import engine as dots

    monkeypatch.setattr(dots, "is_available", lambda: False)
    monkeypatch.setattr(dots, "is_offline_mode", lambda: False)
    with pytest.raises(ModelNotFoundError) as excinfo:
        dots._default_runtime_factory("rednote-hilab/dots.tts-soar", "cpu")
    assert str(excinfo.value) == (
        "Dot.TTS runtime is not installed. Install it from Settings > Providers & Models."
    )

    monkeypatch.setattr(dots, "is_available", lambda: True)
    monkeypatch.setattr(dots, "is_offline_mode", lambda: True)
    with pytest.raises(ModelNotFoundError) as excinfo:
        dots._default_runtime_factory("rednote-hilab/dots.tts-soar", "cpu")
    assert str(excinfo.value) == (
        "Dot.TTS weights are not installed. Install them from Models; "
        "Strict Offline Mode stops model downloads."
    )

    monkeypatch.setattr(audio8, "is_available", lambda: False)
    monkeypatch.setattr(audio8, "is_offline_mode", lambda: False)
    with pytest.raises(ModelNotFoundError) as excinfo:
        audio8._default_runtime_factory("Edge0/Audio8-TTS-Preview-0.6b", "cpu")
    assert str(excinfo.value) == (
        "Audio8 TTS runtime is not installed. Install it from Settings > Providers & Models."
    )


# ---------------------------------------------------------------------------
# Seeding helpers
# ---------------------------------------------------------------------------


def test_normalize_seed_is_shared_between_seeding_and_voice_design() -> None:
    assert seeding.SEED_MASK == 0xFFFFFFFF
    assert seeding.normalize_seed(None) is None
    assert seeding.normalize_seed("not-a-number") is None
    assert seeding.normalize_seed(7) == 7
    assert seeding.normalize_seed(2**32 + 9) == 9
    assert seeding.normalize_seed(-1) == seeding.SEED_MASK
    assert voice_design_service.normalize_seed is seeding.normalize_seed
    assert voice_design_service.SEED_MASK is seeding.SEED_MASK


def test_voice_design_generate_wav_forwards_cancel_event(monkeypatch) -> None:
    from abogen.application import voice_preview

    captured: dict = {}

    def fake_preview(**kwargs):
        captured.update(kwargs)
        return b"RIFFfake"

    monkeypatch.setattr(voice_preview, "generate_preview_wav", fake_preview)
    cancel_event = threading.Event()
    output = voice_design_service._generate_wav(
        engine_id="qwen3_tts",
        instruct="Warm narrator",
        text="Hello.",
        language="en-US",
        speed=1.0,
        use_gpu=False,
        seed=11,
        variant_id="qwen3-tts-1.7b-voicedesign",
        cancel_event=cancel_event,
    )
    assert output == b"RIFFfake"
    assert captured["cancel_event"] is cancel_event


# ---------------------------------------------------------------------------
# Device parsing and CUDA cache helpers
# ---------------------------------------------------------------------------


def test_device_index_parsing_is_shared() -> None:
    assert precision.device_index("cuda:1") == 1
    assert precision.device_index("cuda:1,0") == 1
    assert precision.device_index("cuda: 2") == 2
    assert precision.device_index("cuda") == 0
    assert precision.device_index("mps") == 0
    assert precision.device_index(3) == 3
    assert precision.device_index(-2) == 0
    assert precision.device_index(True) == 0
    assert precision.device_index(None) == 0
    assert precision.device_index("cuda:not-a-number") == 0


def test_offload_build_uses_shared_device_index(monkeypatch) -> None:
    monkeypatch.setattr(offload, "_cuda_free_mib", lambda: 4096)
    monkeypatch.setattr(offload, "_available_ram_mib", lambda: 8192)
    kwargs, folder = offload.build_accelerate_offload_kwargs(
        "cuda:1", engine_id="demo"
    )
    try:
        assert kwargs["max_memory"][1] == "3328MiB"
        assert kwargs["max_memory"]["cpu"] == "6144MiB"
    finally:
        offload.cleanup_offload_dir(folder)


def test_empty_torch_cuda_cache_uses_loaded_torch_without_import(monkeypatch) -> None:
    calls: list[str] = []
    fake_torch = SimpleNamespace(
        cuda=SimpleNamespace(
            is_available=lambda: True,
            empty_cache=lambda: calls.append("empty"),
        )
    )
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    offload.empty_torch_cuda_cache()
    assert calls == ["empty"]

    monkeypatch.setitem(sys.modules, "torch", None)
    offload.empty_torch_cuda_cache()
    assert calls == ["empty"]


def test_qwen_dispose_uses_shared_cuda_cache_helper(monkeypatch) -> None:
    from plugins.qwen3_tts import engine as qwen

    calls: list[bool] = []
    monkeypatch.setattr(qwen, "clear_cuda_cache", lambda: calls.append(True))
    qwen._dispose_qwen_runtime(SimpleNamespace())
    assert calls == [True]


# ---------------------------------------------------------------------------
# URL join and bearer header helpers
# ---------------------------------------------------------------------------


def test_join_api_url_and_bearer_headers() -> None:
    assert (
        url_guard.join_api_url("https://api.example.com", "v1/models")
        == "https://api.example.com/v1/models"
    )
    assert (
        url_guard.join_api_url(
            "https://api.example.com/v1", "/v1/chat/completions"
        )
        == "https://api.example.com/v1/chat/completions"
    )
    assert (
        url_guard.join_api_url("https://api.example.com/v1/", "models")
        == "https://api.example.com/v1/models"
    )
    with pytest.raises(ValueError, match="Base URL is required"):
        url_guard.join_api_url("   ", "v1/models")

    base = {"Content-Type": "application/json"}
    authorized = url_guard.with_bearer_auth(base, "  secret-key  ")
    assert authorized == {
        "Content-Type": "application/json",
        "Authorization": "Bearer secret-key",
    }
    assert base == {"Content-Type": "application/json"}
    assert url_guard.with_bearer_auth(base, "") == base
    assert "Authorization" not in url_guard.with_bearer_auth(
        base, "OLLAMA", skip_tokens=("ollama",)
    )
    existing = {"authorization": "Basic abc"}
    assert url_guard.with_bearer_auth(existing, "secret-key") == existing


def test_llm_client_uses_shared_url_and_header_helpers() -> None:
    assert (
        _build_url("https://api.example.com/v1", "v1/models")
        == "https://api.example.com/v1/models"
    )
    assert (
        _build_url("https://api.example.com", "/v1/chat/completions")
        == "https://api.example.com/v1/chat/completions"
    )
    with pytest.raises(LLMClientError, match="LLM base URL is required"):
        _build_url("   ", "v1/models")

    headers = _build_headers("  sk-test  ")
    assert headers["Authorization"] == "Bearer sk-test"
    assert headers["Content-Type"] == "application/json"
    assert "Authorization" not in _build_headers("ollama")
    assert "Authorization" not in _build_headers("  ")


# ---------------------------------------------------------------------------
# Shared model download helpers and PyQt worker
# ---------------------------------------------------------------------------


def test_download_item_builders_and_runner_events() -> None:
    voices = model_manager.kokoro_voice_download_items(["af_heart", "am_adam"])
    assert [
        (item.category, item.label, item.identifier, item.index, item.total)
        for item in voices
    ] == [
        ("voice", "af_heart", "voices/af_heart.pt", 1, 2),
        ("voice", "am_adam", "voices/am_adam.pt", 2, 2),
    ]
    models = model_manager.kokoro_model_download_items()
    assert [item.category for item in models] == ["model", "config"]
    assert [item.identifier for item in models] == list(
        model_manager.KOKORO_MODEL_FILES
    )
    spacy = model_manager.spacy_model_download_items(["zh_core_web_sm"])
    assert (spacy[0].category, spacy[0].label, spacy[0].identifier) == (
        "spacy",
        "zh_core_web_sm",
        "zh_core_web_sm",
    )

    events: list[tuple] = []
    downloaded: list[str] = []

    def report(category, status, message, progress):
        events.append((category, status, message, progress))

    ok = model_manager.run_download_items(
        voices,
        is_cached=lambda item: item.label == "af_heart",
        download=lambda item: downloaded.append(item.identifier),
        report=report,
        is_cancelled=lambda: False,
    )
    assert ok is True
    assert downloaded == ["voices/am_adam.pt"]
    assert events == [
        ("voice", "installed", "1/2: af_heart already present", 0.5),
        ("voice", "downloading", "2/2: downloading am_adam...", 0.5),
        ("voice", "downloaded", "am_adam downloaded", 1.0),
    ]


def test_download_runner_handles_warnings_cancel_and_precheck() -> None:
    item = model_manager.DownloadItem("spacy", "model_a", "model_a", 1, 2)
    events: list[tuple] = []

    def report(category, status, message, progress):
        events.append((category, status, message, progress))

    def failing_download(current):
        raise RuntimeError("boom")

    ok = model_manager.run_download_items(
        [item],
        is_cached=lambda current: False,
        download=failing_download,
        report=report,
        is_cancelled=lambda: False,
    )
    assert ok is False
    assert events == [
        ("spacy", "downloading", "1/2: downloading model_a...", 0.0),
        ("spacy", "warning", "Could not download model_a: boom", 0.5),
    ]

    events.clear()
    ok = model_manager.run_download_items(
        [item],
        is_cached=lambda current: False,
        download=lambda current: None,
        report=report,
        is_cancelled=lambda: False,
        precheck=lambda current: "offline blocked",
    )
    assert ok is False
    assert events == [("spacy", "warning", "offline blocked", 0.5)]

    events.clear()
    ok = model_manager.run_download_items(
        [item],
        is_cached=lambda current: True,
        download=lambda current: None,
        report=report,
        is_cancelled=lambda: False,
        precheck=lambda current: "offline blocked",
    )
    assert ok is True
    assert events == [
        ("spacy", "installed", "1/2: model_a already installed", 0.5)
    ]

    events.clear()
    downloaded: list[model_manager.DownloadItem] = []
    ok = model_manager.run_download_items(
        [item],
        is_cached=lambda current: False,
        download=downloaded.append,
        report=report,
        is_cancelled=lambda: True,
    )
    assert ok is False
    assert downloaded == []
    assert events == []


def test_model_manager_spacy_download_respects_offline_precheck(monkeypatch) -> None:
    monkeypatch.setattr("abogen.offline_mode.is_offline_mode", lambda: True)
    bus = EventBus(max_progress_hz=0)
    events: list = []
    bus.subscribe(lambda env: events.append(env))
    downloaded: list[str] = []
    manager = model_manager.ModelManager(
        bus,
        spacy_installed_check=lambda name: False,
        spacy_download=lambda name: downloaded.append(name),
    )

    manager._download_spacy_models()

    assert downloaded == []
    warnings = [env for env in events if env.data["status"] == "warning"]
    assert warnings
    assert "Strict Offline Mode is enabled" in warnings[0].data["message"]


def test_pyqt_predownload_worker_uses_shared_constants_and_runner() -> None:
    pytest.importorskip("PyQt6")
    from abogen.pyqt import predownload_gui

    assert predownload_gui.KOKORO_REPO_ID == model_manager.KOKORO_REPO_ID
    model_item = model_manager.DownloadItem("model", "config.json", "config.json", 2, 2)
    assert (
        predownload_gui._worker_message(model_item, "downloading")
        == "file config.json..."
    )
    assert (
        predownload_gui._worker_message(model_item, "installed")
        == "file config.json already present"
    )
    assert (
        predownload_gui._worker_message(model_item, "downloaded")
        == "file config.json downloaded"
    )
    assert (
        predownload_gui._worker_message(model_item, "warning", "boom")
        == "could not download file config.json: boom"
    )
    voice_item = model_manager.DownloadItem("voice", "af_heart", "voices/af_heart.pt", 1, 2)
    assert (
        predownload_gui._worker_message(voice_item, "downloading")
        == "1/2: af_heart..."
    )
    assert (
        predownload_gui._worker_message(voice_item, "warning", "boom")
        == "could not download af_heart: boom"
    )
    spacy_item = model_manager.DownloadItem("spacy", "en_core_web_sm", "en_core_web_sm", 1, 1)
    assert (
        predownload_gui._worker_message(spacy_item, "installed")
        == "1/1: en_core_web_sm already installed"
    )


def test_pyqt_predownload_worker_keeps_signals_and_cancellation(monkeypatch) -> None:
    pytest.importorskip("PyQt6")
    from abogen.pyqt import predownload_gui

    cancelled_worker = predownload_gui.PreDownloadWorker()
    cancelled_events: list[tuple[str, str, str]] = []
    cancelled_worker.progress.connect(
        lambda category, status, message: cancelled_events.append(
            (category, status, message)
        )
    )
    monkeypatch.setattr(predownload_gui, "get_voices", lambda plugin_id: ["af_heart"])
    monkeypatch.setattr(
        predownload_gui, "find_cached_hf_file", lambda repo_id, filename: None
    )
    cancelled_worker._cancelled = True
    cancelled_worker._download_kokoro_voices()
    assert cancelled_worker._voices_success is False
    assert cancelled_events == []

    downloaded: list[dict] = []
    fake_hub = types.ModuleType("huggingface_hub")
    fake_hub.hf_hub_download = lambda **kwargs: downloaded.append(kwargs)
    monkeypatch.setitem(sys.modules, "huggingface_hub", fake_hub)
    worker = predownload_gui.PreDownloadWorker()
    events: list[tuple[str, str, str]] = []
    worker.progress.connect(
        lambda category, status, message: events.append(
            (category, status, message)
        )
    )
    worker._download_kokoro_voices()
    assert worker._voices_success is True
    from abogen.domain.model_paths import KOKORO_REPO_REVISION

    assert downloaded == [
        {
            "repo_id": model_manager.KOKORO_REPO_ID,
            "filename": "voices/af_heart.pt",
            "revision": KOKORO_REPO_REVISION,
        }
    ]
    assert events == [
        ("voice", "downloading", "1/1: af_heart..."),
        ("voice", "downloaded", "af_heart downloaded"),
    ]
