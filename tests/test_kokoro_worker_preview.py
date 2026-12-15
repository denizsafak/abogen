"""Kokoro worker voice resolution contracts.

Voice formulas (``af_heart*0.6+af_bella*0.4``) must be resolved inside the
process that owns the Kokoro pipeline. The main process used to reach into
``engine._pipeline`` and raise ``AttributeError('load_single_voice not
available on WorkerEngine')``, and the worker handed raw ``*`` strings to
``KPipeline``. These tests pin the replacement protocol.
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from abogen.domain.voice_loader import load_voice_cached, resolve_voice
from abogen.tts_plugin import worker
from abogen.tts_plugin.types import (
    AudioFormat,
    ParameterValues,
    SynthesisRequest,
    VoiceSelection,
)
from abogen.tts_plugin.utils import Pipeline
from abogen.tts_plugin.worker_client import WorkerEngine
from plugins.kokoro.engine import KokoroEngine

_FORMULA = "af_heart*0.6+af_bella*0.4"


class _VoiceTensor:
    """Minimal tensor double for the formula math in ``get_new_voice``."""

    def __init__(self, weights: dict[str, float]) -> None:
        self.weights = {str(name): float(value) for name, value in weights.items()}
        self.device = "cpu"

    def __mul__(self, weight: float) -> "_VoiceTensor":
        return _VoiceTensor(
            {name: value * float(weight) for name, value in self.weights.items()}
        )

    __rmul__ = __mul__

    def __add__(self, other: "_VoiceTensor") -> "_VoiceTensor":
        merged = dict(self.weights)
        for name, value in other.weights.items():
            merged[name] = merged.get(name, 0.0) + value
        return _VoiceTensor(merged)

    def to(self, device: str) -> "_VoiceTensor":
        self.device = device
        return self


class _FakeKokoroPipeline:
    """Kokoro pipeline double that records voices and emits tiny audio."""

    def __init__(self) -> None:
        self.model = None
        self.loaded: list[str] = []
        self.calls: list[dict] = []

    def load_single_voice(self, voice: str) -> _VoiceTensor:
        self.loaded.append(str(voice))
        return _VoiceTensor({str(voice): 1.0})

    def __call__(self, text, voice=None, speed=1.0, split_pattern=None, **kwargs):
        self.calls.append(
            {
                "text": text,
                "voice": voice,
                "speed": speed,
                "split_pattern": split_pattern,
            }
        )
        yield SimpleNamespace(
            graphemes=text,
            audio=np.zeros(240, dtype=np.float32),
            tokens=[],
        )


@pytest.fixture(autouse=True)
def _known_voices(monkeypatch):
    """Keep formula parsing independent from the installed voice catalog."""
    import abogen.domain.voice_formulas as formulas

    monkeypatch.setattr(
        formulas, "get_voices", lambda plugin_id: ("af_heart", "af_bella")
    )
    monkeypatch.delenv(worker.WORKER_DEVICE_ENV, raising=False)
    yield


def _request(text: str, voice: str) -> SynthesisRequest:
    return SynthesisRequest(
        text=text,
        voice=VoiceSelection(source="builtin", key=voice),
        parameters=ParameterValues(values={"speed": 1.0}),
        format=AudioFormat(mime="audio/wav", extension="wav"),
    )


# ---------------------------------------------------------------------------
# engine level resolution
# ---------------------------------------------------------------------------


def test_engine_resolves_and_caches_formula() -> None:
    pipeline = _FakeKokoroPipeline()
    engine = KokoroEngine(pipeline)

    tensor = engine.resolve_voice(_FORMULA)

    assert isinstance(tensor, _VoiceTensor)
    assert tensor.weights["af_heart"] == pytest.approx(0.6)
    assert tensor.weights["af_bella"] == pytest.approx(0.4)
    assert pipeline.loaded == ["af_heart", "af_bella"]

    again = engine.resolve_voice(_FORMULA)

    assert again is tensor
    assert pipeline.loaded == ["af_heart", "af_bella"]


def test_session_resolves_formula_before_calling_pipeline() -> None:
    pipeline = _FakeKokoroPipeline()
    engine = KokoroEngine(pipeline)
    session = engine.createSession()

    session.synthesize(_request("Hello formula", _FORMULA))

    voice = pipeline.calls[-1]["voice"]
    assert isinstance(voice, _VoiceTensor)
    assert voice.weights["af_heart"] == pytest.approx(0.6)
    # The same tensor is reused by a second request.
    session.synthesize(_request("Hello again", _FORMULA))
    assert pipeline.calls[-1]["voice"] is voice
    assert pipeline.loaded == ["af_heart", "af_bella"]


def test_session_keeps_plain_voice_name() -> None:
    pipeline = _FakeKokoroPipeline()
    session = KokoroEngine(pipeline).createSession()

    session.synthesize(_request("Hello", "af_heart"))

    assert pipeline.calls[-1]["voice"] == "af_heart"


def test_invalid_formula_raises_engine_error() -> None:
    from abogen.tts_plugin.errors import EngineError

    pipeline = _FakeKokoroPipeline()
    session = KokoroEngine(pipeline).createSession()

    with pytest.raises(EngineError):
        session.synthesize(_request("Hello", "af_heart*not-a-weight"))


# ---------------------------------------------------------------------------
# worker protocol
# ---------------------------------------------------------------------------


def _load_request(tmp_path: Path, language: str = "en-US") -> dict:
    return {
        "id": "load",
        "op": "load",
        "engine": "kokoro",
        "model_path": str(tmp_path / "weights"),
        "variant_id": "kokoro-82m",
        "capability": "preset_voices",
        "device": "cpu",
        "language": language,
    }


def _run_worker_protocol(monkeypatch, engine, requests: list[dict]) -> dict:
    """Drive the real ``worker.main()`` loop over the JSON-lines protocol.

    ``engine`` may be a single instance or a factory; a reload disposes the
    previous engine and asks the plugin for a fresh one.
    """
    import threading

    def _create(context, path, config):
        return engine() if callable(engine) else engine

    module = SimpleNamespace(create_engine=_create)
    output = io.StringIO()
    monkeypatch.setattr(worker, "_protocol_stream", lambda: output)
    monkeypatch.setattr(
        worker, "_install_parent_guard", lambda state: threading.Event()
    )
    monkeypatch.setattr(
        worker, "importlib", SimpleNamespace(import_module=lambda name: module)
    )
    monkeypatch.setattr(
        sys, "stdin", io.StringIO("".join(json.dumps(item) + "\n" for item in requests))
    )
    assert worker.main([]) == 0
    responses = [
        json.loads(line) for line in output.getvalue().splitlines() if line.strip()
    ]
    return {str(item.get("id")): item for item in responses if item.get("id")}


def test_worker_protocol_resolves_formulas_and_synthesizes(
    tmp_path: Path, monkeypatch
) -> None:
    (tmp_path / "weights").mkdir()
    pipeline = _FakeKokoroPipeline()
    engine = KokoroEngine(pipeline)
    normal_out = tmp_path / "normal.wav"
    formula_out = tmp_path / "formula.wav"

    responses = _run_worker_protocol(
        monkeypatch,
        engine,
        [
            _load_request(tmp_path),
            {
                "id": "resolve-normal",
                "op": "resolve_voice",
                "voice": "af_heart",
                "language": "en-US",
            },
            {
                "id": "resolve-formula",
                "op": "resolve_voice",
                "voice": _FORMULA,
                "language": "en-US",
            },
            {
                "id": "resolve-invalid",
                "op": "resolve_voice",
                "voice": "af_heart*nope",
                "language": "en-US",
            },
            {
                "id": "say-normal",
                "op": "synthesize",
                "text": "Hello normal",
                "voice": "af_heart",
                "out_path": str(normal_out),
                "language": "en-US",
            },
            {
                "id": "say-formula",
                "op": "synthesize",
                "text": "Hello formula",
                "voice": _FORMULA,
                "out_path": str(formula_out),
                "language": "en-US",
            },
            {
                "id": "say-invalid",
                "op": "synthesize",
                "text": "Hello invalid",
                "voice": "af_heart*nope",
                "out_path": str(tmp_path / "invalid.wav"),
                "language": "en-US",
            },
            {"id": "bye", "op": "shutdown"},
        ],
    )

    assert responses["load"]["ok"] is True

    # resolve_voice validates and warms the worker-side tensor cache.
    normal = responses["resolve-normal"]
    assert normal["ok"] is True
    assert normal["resolved"] is True
    assert normal["voice"] == "af_heart"
    formula = responses["resolve-formula"]
    assert formula["ok"] is True
    assert formula["resolved"] is True
    assert formula["voice"] == _FORMULA
    assert isinstance(engine._voice_formula_cache[_FORMULA], _VoiceTensor)

    invalid = responses["resolve-invalid"]
    assert invalid["ok"] is False
    assert invalid["error"]["type"] == "ValueError"

    # Normal voices stay strings; formulas arrive as a resolved tensor.
    assert responses["say-normal"]["ok"] is True
    assert normal_out.is_file() and normal_out.stat().st_size > 0
    assert responses["say-normal"]["segments"]
    assert responses["say-formula"]["ok"] is True
    assert formula_out.is_file() and formula_out.stat().st_size > 0

    assert [call["voice"] for call in pipeline.calls][0] == "af_heart"
    assert isinstance([call["voice"] for call in pipeline.calls][1], _VoiceTensor)

    bad = responses["say-invalid"]
    assert bad["ok"] is False
    assert bad["error"]["type"] == "EngineError"


def test_worker_load_reloads_when_language_or_device_changes(
    tmp_path: Path, monkeypatch
) -> None:
    (tmp_path / "weights").mkdir()

    responses = _run_worker_protocol(
        monkeypatch,
        lambda: KokoroEngine(_FakeKokoroPipeline()),
        [
            _load_request(tmp_path, "en-US"),
            dict(_load_request(tmp_path, "fr"), id="load-fr"),
            dict(_load_request(tmp_path, "fr"), id="load-fr-again"),
            dict(_load_request(tmp_path, "ja"), id="load-ja"),
            {"id": "bye", "op": "shutdown"},
        ],
    )

    assert responses["load"]["ok"] is True
    assert responses["load-fr"]["ok"] is True
    # Same language hits the already-loaded fast path.
    assert responses["load-fr-again"]["ok"] is True
    assert responses["load-fr-again"]["loaded"] is True
    assert responses["load-ja"]["ok"] is True


# ---------------------------------------------------------------------------
# Pipeline + WorkerEngine (no engine packages in the main process)
# ---------------------------------------------------------------------------


class _FakeWorkerProcess:
    """WorkerProcess double that records the JSON protocol payloads."""

    def __init__(self, engine_id: str) -> None:
        self.engine_id = engine_id
        self.requests: list[dict] = []
        self.alive = True
        self.started_with = None
        self._memory = {"vram_bytes": 0, "rss_bytes": 0}

    @property
    def pid(self) -> int:
        return 4321

    @property
    def last_memory_stats(self) -> dict:
        return dict(self._memory)

    def start(self, device: str = "") -> None:
        self.started_with = device

    def request(self, payload, timeout=120.0, on_progress=None):
        self.requests.append(dict(payload))
        return {"ok": True}

    def unload(self) -> bool:
        return True

    def flush_cuda(self) -> bool:
        return True

    def cancel_active(self) -> bool:
        return False

    def stop(self) -> None:
        self.alive = False


@pytest.fixture
def worker_engine(monkeypatch) -> tuple[WorkerEngine, _FakeWorkerProcess]:
    from abogen.tts_plugin import worker_client

    fake = _FakeWorkerProcess("kokoro")
    monkeypatch.setattr(worker_client, "WorkerProcess", lambda engine_id: fake)
    engine = WorkerEngine("kokoro", device="cpu", default_language="en-US")
    return engine, fake


def test_pipeline_resolves_plain_voice_without_worker_request(
    worker_engine,
) -> None:
    engine, fake = worker_engine
    pipeline = Pipeline(engine)

    assert pipeline.resolve_voice("af_heart") == "af_heart"
    assert not [item for item in fake.requests if item.get("op") == "resolve_voice"]


def test_pipeline_resolves_formula_through_worker(worker_engine) -> None:
    engine, fake = worker_engine
    pipeline = Pipeline(engine)

    assert pipeline.resolve_voice(_FORMULA, use_gpu=False) == _FORMULA

    request = fake.requests[-1]
    assert request["op"] == "resolve_voice"
    assert request["voice"] == _FORMULA
    assert request["language"] == "en-US"
    # The client keeps the spec string; the worker owns the tensor.
    assert isinstance(pipeline.resolve_voice(_FORMULA), str)


def test_saved_profile_formula_no_longer_raises_load_single_voice(
    worker_engine,
) -> None:
    engine, fake = worker_engine
    pipeline = Pipeline(engine)

    # A saved profile becomes a formula string before it reaches the pipeline;
    # this is the exact path that used to raise AttributeError.
    resolved = resolve_voice(_FORMULA, pipeline, use_gpu=False)
    assert resolved == _FORMULA
    cached = load_voice_cached(_FORMULA, pipeline, use_gpu=False)
    assert cached == _FORMULA
    assert fake.requests[-1]["op"] == "resolve_voice"


def test_worker_engine_reloads_when_language_changes(worker_engine, tmp_path: Path) -> None:
    engine, fake = worker_engine
    weights = tmp_path / "weights"
    weights.mkdir()

    engine.ensure_loaded("kokoro-82m", weights, "preset_voices", "en-US")
    first_loads = [item for item in fake.requests if item.get("op") == "load"]
    assert len(first_loads) == 1
    assert fake.started_with == "cpu"

    engine.ensure_loaded("kokoro-82m", weights, "preset_voices", "en-US")
    assert len([item for item in fake.requests if item.get("op") == "load"]) == 1

    engine.ensure_loaded("kokoro-82m", weights, "preset_voices", "ja")
    loads = [item for item in fake.requests if item.get("op") == "load"]
    assert len(loads) == 2
    assert loads[-1]["language"] == "ja"


def test_worker_engine_resolve_voice_uses_default_language(worker_engine) -> None:
    engine, fake = worker_engine

    assert engine.resolve_voice(_FORMULA) == _FORMULA

    request = fake.requests[-1]
    assert request["op"] == "resolve_voice"
    assert request["language"] == "en-US"


def test_runtime_manager_exports_host_spacy_models_and_kokoro_fallback(
    tmp_path: Path, monkeypatch
) -> None:
    import spacy
    import spacy.util as spacy_util

    import plugins.kokoro as kokoro_plugin
    from abogen.application.engines import runtime_manager

    model_dir = tmp_path / "en_core_web_sm-3.8.0"
    model_dir.mkdir()
    (model_dir / "config.cfg").write_text("[nlp]\nlang = 'en'\n", encoding="utf-8")

    monkeypatch.setattr(
        runtime_manager,
        "_discover_host_spacy_models",
        lambda: {"en_core_web_sm": str(model_dir)},
    )
    mgr = runtime_manager.RuntimeManager()
    env = mgr.worker_environment("kokoro")
    assert json.loads(env["ABOGEN_HOST_SPACY_MODELS"]) == {
        "en_core_web_sm": str(model_dir)
    }

    calls: list[Any] = []
    monkeypatch.setenv("ABOGEN_HOST_SPACY_MODELS", env["ABOGEN_HOST_SPACY_MODELS"])
    monkeypatch.setattr(spacy_util, "is_package", lambda name, *a, **kw: False)

    def _fake_load(name, *args, **kwargs):
        calls.append(name)
        return {"loaded": name}

    monkeypatch.setattr(spacy, "load", _fake_load)
    kokoro_plugin._apply_host_spacy_fallback()

    assert spacy_util.is_package("en_core_web_sm") is True
    assert spacy_util.is_package("fr_core_news_sm") is False
    assert spacy.load("en_core_web_sm", enable=["tok2vec"]) == {
        "loaded": str(model_dir)
    }
    assert calls == [str(model_dir)]


def test_encode_wav_and_segment_falls_back_to_stdlib_wave_without_soundfile(
    monkeypatch,
) -> None:
    import builtins
    import io
    import wave

    import numpy as np

    from abogen.tts_plugin import optional_engine

    real_import = builtins.__import__

    def _block_soundfile(name, *args, **kwargs):
        if name == "soundfile":
            raise ImportError("No module named 'soundfile'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _block_soundfile)
    samples = np.array([0.0, 0.25, -0.25, 0.5, -0.5], dtype=np.float32)
    wav_bytes, segment, duration = optional_engine.encode_wav_and_segment(
        samples, 24000, "Hello"
    )
    assert wav_bytes[:4] == b"RIFF"
    assert segment.graphemes == "Hello"
    assert duration == pytest.approx(len(samples) / 24000.0)
    with wave.open(io.BytesIO(wav_bytes), "rb") as reader:
        assert reader.getnchannels() == 1
        assert reader.getsampwidth() == 2
        assert reader.getframerate() == 24000
        assert reader.getnframes() == len(samples)
