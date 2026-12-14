"""Tests for the CosyVoice and MOSS-TTS-Nano optional engine plugins."""

from __future__ import annotations

import sys
import types
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from abogen.tts_plugin.engine import Engine
from abogen.tts_plugin.host_context import HostContext
from abogen.tts_plugin.loader import load_plugin_from_dir
from abogen.tts_plugin.manifest import ModelManifest
from abogen.tts_plugin.plugin_manager import PluginManager
from abogen.tts_plugin.types import (
    AudioFormat,
    EngineConfig,
    ParameterValues,
    SynthesisRequest,
    VoiceSelection,
)
from plugins.cosyvoice import engine as cosyvoice_engine
from plugins.cosyvoice.engine import COSYVOICE_SAMPLE_RATE, CosyVoiceEngine
from plugins.moss_tts_nano import engine as moss_engine
from plugins.moss_tts_nano.engine import MOSS_NANO_SAMPLE_RATE, MossTTSNanoEngine

PLUGINS_DIR = Path(__file__).resolve().parent.parent / "plugins"

KNOWN_CAPABILITIES = frozenset(
    {
        "voice_list",
        "preview",
        "voice_cloning",
        "voice_design",
        "voice_blend",
        "streaming",
        "cancel",
    }
)


def _make_request(
    text: str = "Chapters begin quietly at dawn.",
    voice_key: str = "default",
    params: dict | None = None,
) -> SynthesisRequest:
    values = {"speed": 1.0, "language": "en-US"}
    values.update(params or {})
    return SynthesisRequest(
        text=text,
        voice=VoiceSelection(source="builtin", key=voice_key),
        parameters=ParameterValues(values=values),
        format=AudioFormat(mime="audio/wav", extension="wav"),
    )


def _host_context(tmp_path: Path) -> HostContext:
    class _FakeHttp:
        def get(self, url: str, **kwargs: object) -> object:
            return None

        def post(self, url: str, **kwargs: object) -> object:
            return None

    import logging

    return HostContext(
        config_dir=tmp_path,
        logger=logging.getLogger("test"),
        http_client=_FakeHttp(),
    )


def _call(runtime: object, name: str):
    for call in runtime.calls:  # type: ignore[attr-defined]
        if call[0] == name:
            return call
    raise AssertionError(f"{name} was not called: {runtime.calls!r}")


class _FakeTensor:
    """Small stand-in for a torch tensor with the usual conversion chain."""

    def __init__(self, array: np.ndarray) -> None:
        self.array = np.asarray(array, dtype=np.float32)

    def detach(self) -> "_FakeTensor":
        return self

    def cpu(self) -> "_FakeTensor":
        return self

    def numpy(self) -> np.ndarray:
        return self.array


class CosyVoice3:
    """Minimal CosyVoice 3 runtime double."""

    sample_rate = COSYVOICE_SAMPLE_RATE

    def __init__(self, chunks=None) -> None:
        self.calls: list[tuple] = []
        self.chunks = (
            list(chunks)
            if chunks is not None
            else [{"tts_speech": np.full(240, 0.1, dtype=np.float32)}]
        )

    def _result(self):
        for chunk in self.chunks:
            yield chunk

    def inference_instruct2(self, text, instruct, prompt_audio, stream=False):
        self.calls.append(("inference_instruct2", (text, instruct, prompt_audio), {"stream": stream}))
        return self._result()

    def inference_zero_shot(self, text, prompt_text, prompt_audio, stream=False):
        self.calls.append(("inference_zero_shot", (text, prompt_text, prompt_audio), {"stream": stream}))
        return self._result()

    def inference_cross_lingual(self, text, prompt_audio, stream=False):
        self.calls.append(("inference_cross_lingual", (text, prompt_audio), {"stream": stream}))
        return self._result()

    def inference_sft(self, text, speaker, stream=False):
        self.calls.append(("inference_sft", (text, speaker), {"stream": stream}))
        return self._result()


class CosyVoice2(CosyVoice3):
    """Minimal non-v3 runtime double with a built-in speaker list."""

    sample_rate = 22050

    def __init__(self, chunks=None, speakers=None) -> None:
        super().__init__(chunks=chunks)
        self.speakers = list(speakers or [])

    def list_available_spks(self):
        return list(self.speakers)


class _PlainRuntime:
    """Runtime double without speakers, instructions or assets."""

    sample_rate = 24000

    def __init__(self, chunks=None) -> None:
        self.calls: list[tuple] = []
        self.chunks = list(chunks) if chunks is not None else [
            {"tts_speech": np.full(120, 0.05, dtype=np.float32)}
        ]

    def _result(self):
        for chunk in self.chunks:
            yield chunk

    def inference_cross_lingual(self, text, prompt_audio, stream=False):
        self.calls.append(("inference_cross_lingual", (text, prompt_audio), {"stream": stream}))
        return self._result()


def _cosyvoice(engine: CosyVoiceEngine, runtime, **overrides):
    kwargs = {
        "text": "Bonjour le monde.",
        "voice_key": "default",
        "language": "en-US",
        "speed": 1.0,
        "clone_wav": None,
        "clone_transcript": "",
        "parameters": {},
    }
    kwargs.update(overrides)
    return engine.synthesize_with_runtime(runtime, **kwargs)


# ---------------------------------------------------------------------------
# CosyVoice
# ---------------------------------------------------------------------------


def test_cosyvoice_v3_instruct2_formats_delivery_instruction(tmp_path: Path) -> None:
    runtime = CosyVoice3()
    clone = tmp_path / "reference.wav"
    clone.write_bytes(b"RIFF")

    audio, sample_rate = _cosyvoice(
        CosyVoiceEngine(),
        runtime,
        text="Hello there.",
        clone_wav=clone,
        parameters={"instruct": "Speak warmly."},
    )

    assert sample_rate == COSYVOICE_SAMPLE_RATE
    assert audio.dtype == np.float32 and audio.ndim == 1
    name, args, kwargs = _call(runtime, "inference_instruct2")
    assert name == "inference_instruct2"
    assert args[0] == "Hello there."
    assert args[1] == "You are a helpful assistant. Speak warmly.<|endofprompt|>"
    assert args[2] == str(clone)
    assert kwargs == {"stream": False}


def test_cosyvoice_v3_zero_shot_formats_prompt_transcript(tmp_path: Path) -> None:
    runtime = CosyVoice3()
    clone = tmp_path / "reference.wav"
    clone.write_bytes(b"RIFF")

    _cosyvoice(
        CosyVoiceEngine(),
        runtime,
        clone_wav=clone,
        clone_transcript="A calm narrator.",
    )

    _, args, _ = _call(runtime, "inference_zero_shot")
    assert args[1] == (
        "You are a helpful assistant.<|endofprompt|>A calm narrator."
    )


def test_cosyvoice_v3_cross_lingual_prefixes_system_prompt(tmp_path: Path) -> None:
    runtime = CosyVoice3()
    clone = tmp_path / "reference.wav"
    clone.write_bytes(b"RIFF")

    _cosyvoice(CosyVoiceEngine(), runtime, clone_wav=clone)

    _, args, _ = _call(runtime, "inference_cross_lingual")
    assert args[0] == (
        "You are a helpful assistant.<|endofprompt|>Bonjour le monde."
    )
    assert args[1] == str(clone)


def test_cosyvoice_non_v3_cross_lingual_uses_language_tag(tmp_path: Path) -> None:
    runtime = CosyVoice2()
    clone = tmp_path / "reference.wav"
    clone.write_bytes(b"RIFF")

    audio, sample_rate = _cosyvoice(
        CosyVoiceEngine(),
        runtime,
        clone_wav=clone,
        language="fr-FR",
    )

    name, args, _ = _call(runtime, "inference_cross_lingual")
    assert name == "inference_cross_lingual"
    assert args[0] == "<|fr|>Bonjour le monde."
    assert sample_rate == 22050
    assert audio.size == 240


def test_cosyvoice_preset_uses_available_speaker(tmp_path: Path) -> None:
    runtime = CosyVoice2(speakers=["Chinese Female", "English Female"])

    _cosyvoice(
        CosyVoiceEngine(),
        runtime,
        voice_key="English Female",
        language="en-GB",
    )

    name, args, _ = _call(runtime, "inference_sft")
    assert name == "inference_sft"
    assert args == ("Bonjour le monde.", "English Female")


def test_cosyvoice_preset_falls_back_to_bundled_asset(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = tmp_path / "CosyVoice"
    asset = source / "asset"
    asset.mkdir(parents=True)
    prompt = asset / "zero_shot_prompt.wav"
    prompt.write_bytes(b"RIFF")
    monkeypatch.setenv("ABOGEN_RUNTIME_SOURCE", str(source))
    runtime = _PlainRuntime()

    _cosyvoice(CosyVoiceEngine(), runtime)

    _, args, _ = _call(runtime, "inference_cross_lingual")
    assert args[1] == str(prompt)
    assert args[0] == "<|en|>Bonjour le monde."


def test_cosyvoice_without_reference_audio_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ABOGEN_RUNTIME_SOURCE", raising=False)

    with pytest.raises(ValueError, match="CosyVoice requires a reference audio clip"):
        _cosyvoice(CosyVoiceEngine(), _PlainRuntime())


def test_cosyvoice_concatenates_chunks_and_unwraps_tensors(tmp_path: Path) -> None:
    clone = tmp_path / "reference.wav"
    clone.write_bytes(b"RIFF")
    runtime = _PlainRuntime(
        chunks=[
            {"tts_speech": _FakeTensor(np.full(100, 0.25, dtype=np.float32))},
            {"tts_speech": np.full(50, 0.5, dtype=np.float32)},
        ]
    )

    audio, sample_rate = _cosyvoice(CosyVoiceEngine(), runtime, clone_wav=clone)

    assert audio.shape == (150,)
    assert sample_rate == COSYVOICE_SAMPLE_RATE
    assert np.allclose(audio[:100], 0.25)
    assert np.allclose(audio[100:], 0.5)


def test_cosyvoice_session_synthesizes_wav(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ABOGEN_RUNTIME_SOURCE", raising=False)
    runtime = CosyVoice2(speakers=["default"])
    engine = CosyVoiceEngine(runtime_factory=lambda: runtime)
    session = engine.createSession()

    result = session.synthesize(_make_request())

    assert result.data.startswith(b"RIFF")
    assert result.duration.seconds > 0
    assert result.segments[0].graphemes == "Chapters begin quietly at dawn."
    assert result.segments[0].sample_rate == 22050
    session.dispose()
    engine.dispose()


def test_cosyvoice_is_available_accepts_runtime_source(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(cosyvoice_engine, "is_package_installed", lambda name: False)
    monkeypatch.delenv("ABOGEN_RUNTIME_SOURCE", raising=False)
    assert cosyvoice_engine.is_available() is False

    source = tmp_path / "CosyVoice"
    cli = source / "cosyvoice" / "cli"
    cli.mkdir(parents=True)
    (cli / "cosyvoice.py").write_text("")
    monkeypatch.setenv("ABOGEN_RUNTIME_SOURCE", str(source))
    assert cosyvoice_engine.is_available() is True


def test_cosyvoice_factory_adds_runtime_source_to_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = tmp_path / "CosyVoice"
    cli = source / "cosyvoice" / "cli"
    cli.mkdir(parents=True)
    (cli / "cosyvoice.py").write_text("")
    (source / "third_party" / "Matcha-TTS").mkdir(parents=True)
    monkeypatch.setenv("ABOGEN_RUNTIME_SOURCE", str(source))
    monkeypatch.setattr(cosyvoice_engine, "is_package_installed", lambda name: False)
    monkeypatch.setattr(sys, "path", list(sys.path))

    package = types.ModuleType("cosyvoice")
    package.__path__ = [str(source / "cosyvoice")]
    cli_package = types.ModuleType("cosyvoice.cli")
    cli_package.__path__ = [str(cli)]
    module = types.ModuleType("cosyvoice.cli.cosyvoice")

    class AutoModel:
        def __init__(self, model_dir: str) -> None:
            self.model_dir = model_dir

    module.AutoModel = AutoModel
    monkeypatch.setitem(sys.modules, "cosyvoice", package)
    monkeypatch.setitem(sys.modules, "cosyvoice.cli", cli_package)
    monkeypatch.setitem(sys.modules, "cosyvoice.cli.cosyvoice", module)

    weights = tmp_path / "weights"
    runtime = cosyvoice_engine._default_runtime_factory(weights, None)

    assert runtime.model_dir == str(weights)
    assert str(source) in sys.path
    assert str(source / "third_party" / "Matcha-TTS") in sys.path


def test_cosyvoice_plugin_loads_and_creates_engine(tmp_path: Path) -> None:
    result = load_plugin_from_dir(PLUGINS_DIR / "cosyvoice")
    assert result.success, result.error

    manifest = result.manifest
    assert manifest is not None
    assert manifest.id == "cosyvoice"
    assert manifest.api_version == "1.0"
    assert manifest.capabilities == ("voice_list", "voice_cloning")
    assert set(manifest.capabilities) <= KNOWN_CAPABILITIES
    assert isinstance(result.model_requirements, tuple)
    assert result.model_requirements
    assert all(isinstance(item, ModelManifest) for item in result.model_requirements)

    assert result.create_engine is not None
    engine = result.create_engine(_host_context(tmp_path), None, EngineConfig(device="cpu"))
    assert isinstance(engine, Engine)
    assert engine.plugin_id == "cosyvoice"
    assert [voice.id for voice in engine.listVoices("builtin")] == ["default"]
    engine.dispose()


# ---------------------------------------------------------------------------
# MOSS-TTS-Nano
# ---------------------------------------------------------------------------


class _FakeMossService:
    """Minimal NanoTTSService double."""

    def __init__(
        self,
        waveform: object = None,
        sample_rate: int | None = None,
        write_wav: bool = False,
    ) -> None:
        self.calls: list[dict] = []
        self.waveform = waveform
        self.sample_rate = sample_rate
        self.write_wav = write_wav
        self.closed = False

    def synthesize(self, **kwargs):
        self.calls.append(kwargs)
        if self.write_wav:
            samples = self.waveform if self.waveform is not None else np.zeros(32, dtype=np.float32)
            sf.write(
                kwargs["output_audio_path"],
                np.asarray(samples, dtype=np.float32),
                self.sample_rate or MOSS_NANO_SAMPLE_RATE,
            )
            if self.sample_rate is None:
                return {}
            return {"sample_rate": self.sample_rate}
        result: dict = {}
        if self.waveform is not None:
            result["waveform_numpy"] = self.waveform
        if self.sample_rate is not None:
            result["sample_rate"] = self.sample_rate
        return result

    def close(self) -> None:
        self.closed = True


def _moss(engine: MossTTSNanoEngine, service, **overrides):
    kwargs = {
        "text": "Chapters begin quietly at dawn.",
        "voice_key": "default",
        "language": "en-US",
        "speed": 1.0,
        "clone_wav": None,
        "clone_transcript": "",
        "parameters": {},
    }
    kwargs.update(overrides)
    return engine.synthesize_with_runtime(service, **kwargs)


def test_moss_voice_clone_uses_prompt_audio_and_cleans_temp_wav(tmp_path: Path) -> None:
    service = _FakeMossService(
        waveform=np.full(96, 0.2, dtype=np.float32),
        sample_rate=MOSS_NANO_SAMPLE_RATE,
    )
    clone = tmp_path / "reference.wav"
    clone.write_bytes(b"RIFF")
    engine = MossTTSNanoEngine(runtime_factory=lambda: service)

    audio, sample_rate = _moss(engine, service, clone_wav=clone)

    call = service.calls[0]
    assert call["text"] == "Chapters begin quietly at dawn."
    assert call["mode"] == "voice_clone"
    assert call["prompt_audio_path"] == str(clone)
    assert call["output_audio_path"].endswith(".wav")
    assert not Path(call["output_audio_path"]).exists()
    assert sample_rate == MOSS_NANO_SAMPLE_RATE
    assert audio.shape == (96,)
    assert audio.dtype == np.float32


def test_moss_preset_mode_sends_no_prompt_audio() -> None:
    service = _FakeMossService(waveform=np.full(48, 0.1, dtype=np.float32))
    engine = MossTTSNanoEngine(runtime_factory=lambda: service)

    audio, sample_rate = _moss(engine, service)

    call = service.calls[0]
    assert call["mode"] == "voice_clone"
    assert call["prompt_audio_path"] is None
    assert sample_rate == MOSS_NANO_SAMPLE_RATE
    assert audio.size == 48


def test_moss_downmix_channels_first() -> None:
    stereo = np.stack(
        [
            np.full(64, 0.2, dtype=np.float32),
            np.full(64, 0.4, dtype=np.float32),
        ]
    )
    service = _FakeMossService(waveform=stereo)
    engine = MossTTSNanoEngine(runtime_factory=lambda: service)

    audio, _ = _moss(engine, service)

    assert audio.shape == (64,)
    assert np.allclose(audio, 0.3)


def test_moss_downmix_channels_last() -> None:
    stereo = np.stack(
        [
            np.full(64, 0.2, dtype=np.float32),
            np.full(64, 0.4, dtype=np.float32),
        ],
        axis=1,
    )
    service = _FakeMossService(waveform=stereo)
    engine = MossTTSNanoEngine(runtime_factory=lambda: service)

    audio, _ = _moss(engine, service)

    assert audio.shape == (64,)
    assert np.allclose(audio, 0.3)


def test_moss_reads_written_wav_when_no_waveform(tmp_path: Path) -> None:
    service = _FakeMossService(write_wav=True, sample_rate=MOSS_NANO_SAMPLE_RATE)
    engine = MossTTSNanoEngine(runtime_factory=lambda: service)

    audio, sample_rate = _moss(engine, service)

    assert sample_rate == MOSS_NANO_SAMPLE_RATE
    assert audio.size == 32
    assert not Path(service.calls[0]["output_audio_path"]).exists()


def test_moss_uses_result_sample_rate_when_present() -> None:
    service = _FakeMossService(
        waveform=np.ones(24, dtype=np.float32), sample_rate=24000
    )
    engine = MossTTSNanoEngine(runtime_factory=lambda: service)

    _, sample_rate = _moss(engine, service)

    assert sample_rate == 24000


def test_moss_temp_output_dir_removed_on_dispose(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    output_dir = tmp_path / "service-output"

    def fake_mkdtemp(prefix: str = "", dir: str | None = None) -> str:
        output_dir.mkdir(parents=True, exist_ok=True)
        return str(output_dir)

    monkeypatch.setattr(moss_engine.tempfile, "mkdtemp", fake_mkdtemp)

    module = types.ModuleType("moss_tts_nano_runtime")

    class NanoTTSService:
        instances: list["NanoTTSService"] = []

        def __init__(self, checkpoint_path, output_dir, audio_tokenizer_path=None):
            self.checkpoint_path = checkpoint_path
            self.output_dir = output_dir
            self.audio_tokenizer_path = audio_tokenizer_path
            self.preloaded = False
            self.closed = False
            self.__class__.instances.append(self)

        def preload(self, load_model: bool = False) -> None:
            self.preloaded = bool(load_model)

        def close(self) -> None:
            self.closed = True

    module.NanoTTSService = NanoTTSService
    monkeypatch.setitem(sys.modules, "moss_tts_nano_runtime", module)

    engine = MossTTSNanoEngine(model_path=tmp_path)
    runtime = engine.ensure_runtime()

    assert runtime.output_dir == str(output_dir)
    assert runtime.preloaded is True
    assert output_dir.is_dir()

    engine.dispose()

    assert runtime.closed is True
    assert not output_dir.exists()


def test_moss_session_synthesizes_48khz_mono_wav(tmp_path: Path) -> None:
    service = _FakeMossService(waveform=np.ones((2, 480), dtype=np.float32) * 0.25)
    clone = tmp_path / "reference.wav"
    clone.write_bytes(b"RIFF")
    engine = MossTTSNanoEngine(runtime_factory=lambda: service)
    session = engine.createSession()

    result = session.synthesize(
        _make_request(params={"clone_audio_path": str(clone)})
    )

    assert result.data.startswith(b"RIFF")
    assert result.duration.seconds > 0
    assert result.segments[0].sample_rate == MOSS_NANO_SAMPLE_RATE
    assert result.segments[0].graphemes == "Chapters begin quietly at dawn."
    session.dispose()
    engine.dispose()


def test_moss_is_available_accepts_either_package(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        moss_engine,
        "is_package_installed",
        lambda name: name == "moss_tts_nano",
    )
    assert moss_engine.is_available() is True
    monkeypatch.setattr(moss_engine, "is_package_installed", lambda name: False)
    assert moss_engine.is_available() is False


def test_moss_plugin_loads_and_creates_engine(tmp_path: Path) -> None:
    result = load_plugin_from_dir(PLUGINS_DIR / "moss_tts_nano")
    assert result.success, result.error

    manifest = result.manifest
    assert manifest is not None
    assert manifest.id == "moss_tts_nano"
    assert manifest.api_version == "1.0"
    assert manifest.capabilities == ("voice_list", "voice_cloning")
    assert set(manifest.capabilities) <= KNOWN_CAPABILITIES
    assert isinstance(result.model_requirements, tuple)
    assert result.model_requirements
    assert all(isinstance(item, ModelManifest) for item in result.model_requirements)

    assert result.create_engine is not None
    engine = result.create_engine(_host_context(tmp_path), None, EngineConfig(device="cpu"))
    assert isinstance(engine, Engine)
    assert engine.plugin_id == "moss_tts_nano"
    assert [voice.id for voice in engine.listVoices("builtin")] == ["default"]
    engine.dispose()


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------


def test_plugin_manager_discovers_both_new_engines() -> None:
    manager = PluginManager()
    manager.discover(str(PLUGINS_DIR))
    manifests = {manifest.id: manifest for manifest in manager.list_plugins()}

    for expected in ("cosyvoice", "moss_tts_nano"):
        assert expected in manifests
        manifest = manifests[expected]
        assert manifest.api_version == "1.0"
        assert "voice_list" in manifest.capabilities
        assert set(manifest.capabilities) <= KNOWN_CAPABILITIES
        assert manager.get_plugin(expected) is not None
        assert manager.get_plugin_path(expected) is not None
