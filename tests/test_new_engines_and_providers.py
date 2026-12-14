"""Tests for Phase B1/B2 optional local TTS plugins and API provider presets."""

from __future__ import annotations

import base64
import io
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from abogen.domain import cloned_voices
from abogen.tts_plugin.api_providers import (
    API_PROVIDER_PRESETS,
    ApiProviderConfig,
    BreezeApiAdapter,
    ReplicateAdapter,
    get_adapter,
)
from abogen.tts_plugin.errors import ModelNotFoundError
from abogen.tts_plugin.plugin_manager import PluginManager
from abogen.tts_plugin.types import (
    AudioFormat,
    ParameterValues,
    SynthesisRequest,
    VoiceSelection,
)
from plugins.audio8_tts.engine import Audio8TTSEngine
from plugins.breeze_tts_2.engine import BreezeTTS2Engine
from plugins.chatterbox.engine import ChatterboxEngine
from plugins.dots_tts.engine import DotsTTSEngine
from plugins.index_tts.engine import IndexTTSEngine
from plugins.kitten_tts.engine import KittenTTSEngine
from plugins.omnivoice.engine import OmniVoiceEngine
from plugins.pocket_tts.engine import PocketTTSEngine
from plugins.qwen3_tts.engine import Qwen3TTSEngine
from plugins.voxcpm.engine import VoxCPMEngine


def _wav_bytes(duration_s: float = 4.0, sr: int = 24000) -> bytes:
    samples = 0.2 * np.sin(2.0 * np.pi * 220.0 * np.arange(int(duration_s * sr)) / sr).astype(np.float32)
    buf = io.BytesIO()
    sf.write(buf, samples, sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def _make_request(voice_key: str, *, speed: float = 1.0, language: str = "en-US", params: dict | None = None) -> SynthesisRequest:
    values = {"speed": speed, "language": language}
    if params:
        values.update(params)
    return SynthesisRequest(
        text="Chapters begin quietly at dawn.",
        voice=VoiceSelection(source="builtin", key=voice_key),
        parameters=ParameterValues(values=values),
        format=AudioFormat(mime="audio/wav", extension="wav"),
    )


def _indextts_infer(
    *,
    spk_audio_prompt: str,
    text: str,
    output_path: str,
    lang: str,
    verbose: bool = False,
    **kwargs,
) -> str:
    """Test double matching the real IndexTTS 2.5 infer() file contract."""
    del spk_audio_prompt, text, verbose, kwargs
    sf.write(
        output_path,
        np.ones(2400, dtype=np.float32),
        24000,
        format="WAV",
        subtype="PCM_16",
    )
    return output_path


def test_builtin_discovery_includes_all_optional_plugins() -> None:
    mgr = PluginManager()
    ids = {m.id for m in mgr.list_plugins()}
    expected = {
        "kokoro",
        "supertonic",
        "kitten_tts",
        "pocket_tts",
        "chatterbox",
        "qwen3_tts",
        "voxcpm",
        "audio8_tts",
        "dots_tts",
        "index_tts",
        "breeze_tts_2",
        "omnivoice",
    }
    assert expected.issubset(ids)


@pytest.mark.parametrize(
    "engine_factory,voice_key",
    [
        (lambda: KittenTTSEngine(runtime_factory=lambda: SimpleNamespace(generate=lambda text, voice: np.ones(4800, dtype=np.float32))), "Jasper"),
        (
            lambda: PocketTTSEngine(
                runtime_factory=lambda: SimpleNamespace(
                    sample_rate=24000,
                    get_state_for_audio_prompt=lambda prompt: {"prompt": prompt},
                    generate_audio=lambda state, text: np.ones(4800, dtype=np.float32),
                )
            ),
            "alba",
        ),
        (
            lambda: ChatterboxEngine(
                variant="chatterbox-multilingual",
                runtime_factory=lambda: SimpleNamespace(
                    sr=24000,
                    generate=lambda text, **kw: np.ones(4800, dtype=np.float32),
                ),
            ),
            "default",
        ),
        (
            lambda: Qwen3TTSEngine(
                runtime_factory=lambda: SimpleNamespace(
                    generate_custom_voice=lambda **kw: ([np.ones(4800, dtype=np.float32)], 24000),
                    generate_voice_clone=lambda **kw: ([np.ones(4800, dtype=np.float32)], 24000),
                )
            ),
            "Vivian",
        ),
        (
            lambda: BreezeTTS2Engine(
                runtime_factory=lambda: SimpleNamespace(
                    sample_rate=24000,
                    generate=lambda **kw: np.ones(4800, dtype=np.float32),
                )
            ),
            "default",
        ),
        (
            lambda: OmniVoiceEngine(
                runtime_factory=lambda: SimpleNamespace(
                    sample_rate=24000,
                    generate=lambda **kw: np.ones(4800, dtype=np.float32),
                )
            ),
            "female_warm",
        ),
    ],
)
def test_optional_engines_synthesize_with_mocked_runtime(engine_factory, voice_key: str) -> None:
    engine = engine_factory()
    session = engine.createSession()
    result = session.synthesize(_make_request(voice_key, speed=1.0, language="fr-FR"))
    assert result.data.startswith(b"RIFF")
    assert result.duration.seconds > 0.1
    assert len(result.segments) == 1
    assert result.segments[0].graphemes == "Chapters begin quietly at dawn."
    session.dispose()
    engine.dispose()


def test_cloning_capable_engines_resolve_local_cloned_voice(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("ABOGEN_CLONED_VOICES_DIR", str(tmp_path))
    record = cloned_voices.save_cloned_voice(
        name="Studio Narrator",
        audio_bytes=_wav_bytes(duration_s=5.0),
        filename="narrator.wav",
        transcript="Chapters begin quietly at dawn.",
        consent_confirmed=True,
        base_dir=tmp_path,
    )
    clone_key = f"clone:{record.id}"

    pocket = PocketTTSEngine(
        runtime_factory=lambda: SimpleNamespace(
            sample_rate=24000,
            get_state_for_audio_prompt=lambda prompt: {"prompt": prompt},
            generate_audio=lambda state, text: np.ones(4800, dtype=np.float32),
        )
    )
    qwen = Qwen3TTSEngine(
        runtime_factory=lambda: SimpleNamespace(
            generate_voice_clone=lambda **kw: ([np.ones(4800, dtype=np.float32)], 24000),
        )
    )
    vox = VoxCPMEngine(
        runtime_factory=lambda: SimpleNamespace(
            tts_model=SimpleNamespace(sample_rate=24000),
            generate=lambda **kw: np.ones(4800, dtype=np.float32),
        )
    )
    audio8 = Audio8TTSEngine(
        runtime_factory=lambda: SimpleNamespace(
            generate=lambda **kw: np.ones(4800, dtype=np.float32),
        )
    )
    dots = DotsTTSEngine(
        runtime_factory=lambda: SimpleNamespace(
            generate=lambda **kw: np.ones(4800, dtype=np.float32),
        )
    )
    indextts = IndexTTSEngine(
        runtime_factory=lambda: SimpleNamespace(infer=_indextts_infer)
    )
    breeze = BreezeTTS2Engine(
        runtime_factory=lambda: SimpleNamespace(
            sample_rate=24000,
            generate=lambda **kw: np.ones(4800, dtype=np.float32),
        )
    )
    omni = OmniVoiceEngine(
        runtime_factory=lambda: SimpleNamespace(
            sample_rate=24000,
            generate=lambda **kw: np.ones(4800, dtype=np.float32),
        )
    )

    for eng in (qwen, vox, audio8, dots, indextts, breeze, omni):
        sess = eng.createSession()
        out = sess.synthesize(_make_request(clone_key))
        assert out.data.startswith(b"RIFF")
        sess.dispose()
        eng.dispose()

    # Unknown clone raises ModelNotFoundError cleanly before dispose
    sess = pocket.createSession()
    out = sess.synthesize(_make_request(clone_key))
    assert out.data.startswith(b"RIFF")
    with pytest.raises(ModelNotFoundError):
        sess.synthesize(_make_request("clone:missing_voice"))
    sess.dispose()
    pocket.dispose()


def test_new_api_presets_and_adapters(monkeypatch) -> None:
    for preset_id in ("localai", "replicate_kokoro", "replicate_chatterbox", "breeze_api"):
        assert preset_id in API_PROVIDER_PRESETS

    rep_cfg = ApiProviderConfig(
        id="rep1",
        name="Replicate Kokoro",
        base_url="https://api.replicate.com",
        api_key="r8_test_secret",
        preset="replicate_kokoro",
        adapter="replicate",
        default_model="jaaari/kokoro-82m:testver",
        default_voice="af_bella",
    )
    assert isinstance(get_adapter(rep_cfg), ReplicateAdapter)

    audio_payload = _wav_bytes(duration_s=1.0)

    class _FakeClient:
        def post(self, url, headers=None, json=None, timeout=None):
            if "predictions" in url:
                return SimpleNamespace(
                    status_code=200,
                    text="",
                    json=lambda: {
                        "status": "succeeded",
                        "output": ["https://cdn.example.com/audio.wav"],
                    },
                )
            return SimpleNamespace(status_code=200, text="", content=audio_payload, json=lambda: {})

        def get(self, url, headers=None, params=None, timeout=None):
            if url.endswith("/v1/account"):
                return SimpleNamespace(status_code=200, text="", json=lambda: {"username": "tester"})
            if url.endswith("/v1/models"):
                return SimpleNamespace(
                    status_code=200,
                    text="",
                    json=lambda: {"models": [{"model_id": "breeze-tts-2", "name": "Breeze TTS 2"}]},
                )
            if url.endswith("/v1/voices"):
                return SimpleNamespace(
                    status_code=200,
                    text="",
                    json=lambda: {"voices": [{"voice_id": "warm_narrator"}]},
                )
            return SimpleNamespace(status_code=200, text="", content=audio_payload)

    fake_client = _FakeClient()
    monkeypatch.setattr("abogen.tts_plugin.api_providers.validate_base_url", lambda url: url)

    rep_adapter = ReplicateAdapter()
    models, voices = rep_adapter.discover(fake_client, rep_cfg, timeout=5.0)
    assert models and voices
    wav = rep_adapter.synthesize_chunk(
        fake_client,
        rep_cfg,
        model_id="jaaari/kokoro-82m:testver",
        voice_id="af_bella",
        text="Hello world",
        speed=1.1,
    )
    assert wav == audio_payload

    breeze_cfg = ApiProviderConfig(
        id="breeze1",
        name="BreezeBlue API",
        base_url="https://api.breezeblue.ai",
        api_key="bb_test_secret",
        preset="breeze_api",
        adapter="breeze-api",
        default_model="breeze-tts-2",
        default_voice="default",
    )
    assert isinstance(get_adapter(breeze_cfg), BreezeApiAdapter)
    breeze_adapter = BreezeApiAdapter()
    b_models, b_voices = breeze_adapter.discover(fake_client, breeze_cfg, timeout=5.0)
    assert json.loads(json.dumps(b_models))[0]["id"] == "breeze-tts-2"
    assert b_voices == ["warm_narrator"]
    b_wav = breeze_adapter.synthesize_chunk(
        fake_client,
        breeze_cfg,
        model_id="breeze-tts-2",
        voice_id="warm_narrator",
        text="Testing BreezeBlue",
        speed=1.0,
    )
    assert b_wav == audio_payload


def test_omnivoice_presets_valid_device_map_and_preview_lru(tmp_path, monkeypatch) -> None:
    from abogen.domain import designed_voices
    from plugins.omnivoice.engine import _PRESET_INSTRUCTS, _resolve_device_map
    from abogen.application import voice_preview
    from abogen.constants import Language

    # Every built-in OmniVoice preset instruct passes official token validation
    for voice_id, instruct in _PRESET_INSTRUCTS.items():
        if instruct:
            assert designed_voices.validate_omnivoice_instruct(instruct) == instruct, voice_id

    # Explicit device_map avoids "auto" accelerate traps
    assert _resolve_device_map("auto") == "cpu"
    assert _resolve_device_map("cuda") == "cuda:0"
    assert _resolve_device_map("cuda:1") == "cuda:1"
    assert _resolve_device_map("mps") == "mps"

    # Non-Kokoro preview LRU cache keeps at most 2 instances and disposes evicted ones
    voice_preview.clear_preview_pipelines()
    disposed: list[str] = []

    class _DummyPipeline:
        def __init__(self, tag: str) -> None:
            self.tag = tag

        def dispose(self) -> None:
            disposed.append(self.tag)

    monkeypatch.setattr(
        "abogen.tts_plugin.utils.create_pipeline",
        lambda provider, language=None, device="cpu", model=None: _DummyPipeline(f"{provider}:{device}"),
    )
    p1 = voice_preview._get_or_create_other_pipeline("omnivoice", language=Language.EN_US, device="cpu", tts_model="")
    p2 = voice_preview._get_or_create_other_pipeline("chatterbox", language=Language.EN_US, device="cpu", tts_model="")
    assert voice_preview._get_or_create_other_pipeline("omnivoice", language=Language.EN_US, device="cpu", tts_model="") is p1
    p3 = voice_preview._get_or_create_other_pipeline("voxcpm", language=Language.EN_US, device="cpu", tts_model="")
    assert p3 is not None and p2 is not None
    # chatterbox was least recently used after p1 touch, so chatterbox was evicted
    assert disposed == ["chatterbox:cpu"]
    voice_preview.clear_preview_pipelines()


def test_omnivoice_clone_prompt_never_asks_for_online_asr(tmp_path) -> None:
    """No transcript must clone from audio, never download Whisper offline."""
    from plugins.omnivoice.engine import OmniVoiceEngine

    calls: list[tuple[str, str]] = []

    def _create_prompt(*, ref_audio: str, ref_text: str) -> str:
        calls.append((ref_audio, ref_text))
        return "prompt"

    runtime = SimpleNamespace(create_voice_clone_prompt=_create_prompt)
    engine = OmniVoiceEngine(runtime_factory=lambda: runtime)
    sample = tmp_path / "sample.wav"
    sample.write_bytes(b"RIFF")

    assert engine._voice_clone_prompt(runtime, sample, "") == "prompt"
    # Empty string (not None) skips OmniVoice's online ASR download.
    assert calls == [(str(sample), "")]

    assert (
        engine._voice_clone_prompt(runtime, sample, "  Chapters begin.  ")
        == "prompt"
    )
    assert calls[-1] == (str(sample), "Chapters begin.")
    engine.dispose()


def test_omnivoice_generate_fallback_keeps_cloning_offline(tmp_path) -> None:
    """The generate() fallback must also pass "" instead of None."""
    from plugins.omnivoice.engine import OmniVoiceEngine

    captured: list[dict] = []

    def _generate(**kwargs):
        captured.append(dict(kwargs))
        return np.ones(480, dtype=np.float32)

    runtime = SimpleNamespace(sample_rate=24000, generate=_generate)
    engine = OmniVoiceEngine(runtime_factory=lambda: runtime)
    sample = tmp_path / "sample.wav"
    sample.write_bytes(b"RIFF")

    for transcript, expected in (("", ""), ("  Hello there.  ", "Hello there.")):
        engine.synthesize_with_runtime(
            runtime,
            text="Hello.",
            voice_key="default",
            language="en-US",
            speed=1.0,
            clone_wav=sample,
            clone_transcript=transcript,
            parameters={"speed": 1.0},
        )
        assert captured[-1]["ref_text"] == expected
        assert captured[-1]["ref_text"] is not None
    engine.dispose()


def test_dots_tts_selects_native_cuda_precision(monkeypatch) -> None:
    """Turing (no native bf16) gets float16; Ampere and newer keep bfloat16."""
    from plugins.dots_tts import engine as dots_engine

    torch = pytest.importorskip("torch")

    # Turing reports bf16 through emulation in PyTorch 2.5+, but sm_75 has no
    # native bf16 tensor cores, so the emulated path must not be selected.
    monkeypatch.setattr(torch.cuda, "get_device_capability", lambda *a, **k: (7, 5))
    monkeypatch.setattr(torch.cuda, "is_bf16_supported", lambda *a, **k: True)
    assert dots_engine._select_cuda_precision() == "float16"

    monkeypatch.setattr(torch.cuda, "get_device_capability", lambda *a, **k: (8, 6))
    assert dots_engine._select_cuda_precision() == "bfloat16"

    def _unsupported_probe(**kwargs):
        raise RuntimeError("CUDA probe failed")

    monkeypatch.setattr(torch.cuda, "is_bf16_supported", _unsupported_probe)
    assert dots_engine._select_cuda_precision() == "bfloat16"


def test_dots_tts_default_factory_uses_native_cuda_precision(monkeypatch) -> None:
    from plugins.dots_tts import engine as dots_engine

    torch = pytest.importorskip("torch")
    import sys
    import types

    calls: list[dict] = []

    class _FakeRuntime:
        @staticmethod
        def from_pretrained(target, **kwargs):
            calls.append(dict(kwargs))
            return SimpleNamespace(device="cuda", model=None)

    runtime_module = types.ModuleType("dots_tts.runtime")
    runtime_module.DotsTtsRuntime = _FakeRuntime
    package = types.ModuleType("dots_tts")
    package.__path__ = []  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "dots_tts", package)
    monkeypatch.setitem(sys.modules, "dots_tts.runtime", runtime_module)
    monkeypatch.setattr(dots_engine, "is_available", lambda: True)
    monkeypatch.setattr(dots_engine, "is_offline_mode", lambda: False)

    monkeypatch.setattr(torch.cuda, "get_device_capability", lambda *a, **k: (7, 5))
    monkeypatch.setattr(torch.cuda, "is_bf16_supported", lambda *a, **k: False)
    dots_engine._default_runtime_factory("rednote-hilab/dots.tts-soar", "cuda")
    assert calls[-1]["precision"] == "float16"

    monkeypatch.setattr(torch.cuda, "get_device_capability", lambda *a, **k: (8, 6))
    monkeypatch.setattr(torch.cuda, "is_bf16_supported", lambda *a, **k: True)
    dots_engine._default_runtime_factory("rednote-hilab/dots.tts-soar", "cuda")
    assert calls[-1]["precision"] == "bfloat16"

    dots_engine._default_runtime_factory("rednote-hilab/dots.tts-soar", "cpu")
    assert calls[-1]["precision"] == "float32"


def _install_fake_qwen3_tts(monkeypatch, calls: list[dict]) -> None:
    """Install a stand-in ``qwen_tts`` module recording loader kwargs."""
    import sys
    import types

    class _FakeQwen3TTSModel:
        @staticmethod
        def from_pretrained(model_path, **kwargs):
            calls.append(dict(kwargs))
            return SimpleNamespace(model=None, device="cpu")

    module = types.ModuleType("qwen_tts")
    module.Qwen3TTSModel = _FakeQwen3TTSModel  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "qwen_tts", module)


def test_qwen3_tts_turing_uses_float16_not_emulated_bfloat16(monkeypatch) -> None:
    """An RTX 2060 (sm_75) must load float16 even when the bf16 probe says yes."""
    from plugins.qwen3_tts import engine as qwen_engine

    torch = pytest.importorskip("torch")
    monkeypatch.setattr(torch.cuda, "get_device_capability", lambda *a, **k: (7, 5))
    # PyTorch 2.5+ counts software emulation, so the bare probe returns True.
    monkeypatch.setattr(torch.cuda, "is_bf16_supported", lambda *a, **k: True)

    assert qwen_engine._cuda_supports_native_bf16(torch) is False
    assert qwen_engine._cuda_dtype() is torch.float16
    assert qwen_engine._select_dtype("cuda") is torch.float16

    calls: list[dict] = []
    _install_fake_qwen3_tts(monkeypatch, calls)
    monkeypatch.setattr(qwen_engine, "is_available", lambda: True)
    qwen_engine.load_qwen_runtime("org/qwen3-tts", "cuda")
    assert calls[-1]["dtype"] is torch.float16


def test_qwen3_tts_ampere_uses_native_bfloat16(monkeypatch) -> None:
    """An RTX 30xx (sm_86) keeps bfloat16, probed with emulation excluded."""
    from plugins.qwen3_tts import engine as qwen_engine

    torch = pytest.importorskip("torch")
    seen: list[bool] = []

    def _probe(including_emulation: bool = True) -> bool:
        seen.append(including_emulation)
        return not including_emulation

    monkeypatch.setattr(torch.cuda, "get_device_capability", lambda *a, **k: (8, 6))
    monkeypatch.setattr(torch.cuda, "is_bf16_supported", _probe)

    assert qwen_engine._cuda_supports_native_bf16(torch) is True
    assert qwen_engine._cuda_dtype() is torch.bfloat16
    assert qwen_engine._select_dtype("cuda") is torch.bfloat16
    assert seen and seen[-1] is False

    calls: list[dict] = []
    _install_fake_qwen3_tts(monkeypatch, calls)
    monkeypatch.setattr(qwen_engine, "is_available", lambda: True)
    qwen_engine.load_qwen_runtime("org/qwen3-tts", "cuda")
    assert calls[-1]["dtype"] is torch.bfloat16


def test_qwen3_tts_old_torch_without_emulation_kwarg_uses_capability(monkeypatch) -> None:
    """Older PyTorch without ``including_emulation`` still gets native bf16."""
    from plugins.qwen3_tts import engine as qwen_engine

    torch = pytest.importorskip("torch")

    def _probe() -> bool:
        return True

    monkeypatch.setattr(torch.cuda, "get_device_capability", lambda *a, **k: (8, 0))
    monkeypatch.setattr(torch.cuda, "is_bf16_supported", _probe)
    assert qwen_engine._cuda_supports_native_bf16(torch) is True

    monkeypatch.setattr(torch.cuda, "get_device_capability", lambda *a, **k: (7, 0))
    assert qwen_engine._cuda_supports_native_bf16(torch) is False


def test_qwen3_tts_cpu_uses_float32(monkeypatch) -> None:
    """CPU loads stay float32: no tensor cores, and bf16 there is slower."""
    from plugins.qwen3_tts import engine as qwen_engine

    torch = pytest.importorskip("torch")
    assert qwen_engine._select_dtype("cpu") is torch.float32

    calls: list[dict] = []
    _install_fake_qwen3_tts(monkeypatch, calls)
    monkeypatch.setattr(qwen_engine, "is_available", lambda: True)
    qwen_engine.load_qwen_runtime("org/qwen3-tts", "cpu")
    assert calls[-1]["dtype"] is torch.float32


def test_qwen3_tts_requests_sdpa_when_flash_attention_missing(monkeypatch) -> None:
    """Without flash-attention, the loader is asked for torch SDPA attention."""
    import importlib.util

    from plugins.qwen3_tts import engine as qwen_engine

    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)

    def _loader(model_path, attn_implementation=None):
        return None

    assert qwen_engine._attn_implementation(_loader) == "sdpa"

    def _forwarding_loader(model_path, **kwargs):
        return None

    # Qwen3TTSModel.from_pretrained forwards **kwargs to AutoModel.from_pretrained.
    assert qwen_engine._attn_implementation(_forwarding_loader) == "sdpa"

    def _no_attn_loader(model_path, device_map=None):
        return None

    assert qwen_engine._attn_implementation(_no_attn_loader) == ""


def test_qwen3_tts_generation_runs_without_autograd() -> None:
    """Generation happens inside torch.inference_mode()."""
    from plugins.qwen3_tts.engine import Qwen3TTSEngine

    torch = pytest.importorskip("torch")
    seen: dict[str, bool] = {}

    def _generate(text, language, speaker, instruct, **kwargs):
        seen["inference"] = torch.is_inference_mode_enabled()
        return [np.zeros(240, dtype=np.float32)], 24000

    runtime = SimpleNamespace(generate_custom_voice=_generate)
    engine = Qwen3TTSEngine(runtime_factory=lambda: runtime)
    audio, sr = engine.synthesize_with_runtime(
        runtime,
        text="Hi.",
        voice_key="Vivian",
        language="en-US",
        speed=1.0,
        clone_wav=None,
        clone_transcript="",
        parameters={"speed": 1.0},
    )
    engine.dispose()
    assert seen["inference"] is True
    assert sr == 24000
    assert audio.dtype == np.float32


def test_optional_engines_use_universal_precision_for_mps_and_xpu(monkeypatch) -> None:
    """MPS gets float16, XPU gets bfloat16, and CPU stays float32."""
    from plugins.dots_tts import engine as dots_engine
    from plugins.omnivoice import engine as omni_engine
    from plugins.qwen3_tts import engine as qwen_engine

    torch = pytest.importorskip("torch")

    assert qwen_engine._select_dtype("mps") is torch.float16
    assert qwen_engine._select_dtype("xpu") is torch.bfloat16
    assert qwen_engine._select_dtype("cpu") is torch.float32

    assert dots_engine._select_precision("mps") == "float16"
    assert dots_engine._select_precision("xpu") == "bfloat16"
    assert dots_engine._select_precision("cpu") == "float32"

    assert omni_engine._resolve_device_map("xpu") == "xpu:0"
    assert omni_engine._resolve_device_map("xpu:2") == "xpu:2"
    assert omni_engine._resolve_device_map("mps") == "mps"
    assert omni_engine._resolve_device_map("cpu") == "cpu"


def test_index_tts_disables_bf16_on_turing(monkeypatch) -> None:
    """IndexTTS must not request emulated bf16 on an sm_75 card."""
    from plugins.index_tts import engine as index_engine

    torch = pytest.importorskip("torch")
    monkeypatch.setattr(torch.cuda, "get_device_capability", lambda *a, **k: (7, 5))
    monkeypatch.setattr(torch.cuda, "is_bf16_supported", lambda *a, **k: True)
    assert index_engine._use_bf16("cuda") is False
    assert index_engine._use_bf16("cpu") is False

    monkeypatch.setattr(torch.cuda, "get_device_capability", lambda *a, **k: (8, 6))
    assert index_engine._use_bf16("cuda") is True


def test_audio8_tts_loads_native_cuda_dtype(monkeypatch) -> None:
    """Audio8 gets float16 on Turing and bfloat16 on Ampere or newer."""
    import sys
    import types

    from plugins.audio8_tts import engine as audio8_engine

    torch = pytest.importorskip("torch")
    calls: list[dict] = []

    class _FakeModel:
        @classmethod
        def from_pretrained(cls, target, **kwargs):
            calls.append(dict(kwargs))
            return cls()

        def eval(self):
            return self

        def to(self, device):
            return self

    class _FakeProcessor:
        @classmethod
        def from_pretrained(cls, target, **kwargs):
            return cls()

    transformers = types.ModuleType("transformers")
    transformers.AutoModel = _FakeModel  # type: ignore[attr-defined]
    transformers.AutoProcessor = _FakeProcessor  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "transformers", transformers)
    monkeypatch.setattr(audio8_engine, "is_available", lambda: True)
    monkeypatch.setattr(audio8_engine, "is_offline_mode", lambda: False)

    monkeypatch.setattr(torch.cuda, "get_device_capability", lambda *a, **k: (7, 5))
    monkeypatch.setattr(torch.cuda, "is_bf16_supported", lambda *a, **k: True)
    audio8_engine._default_runtime_factory("Edge0/Audio8-TTS-Preview-0.6b", "cuda")
    assert calls[-1]["dtype"] is torch.float16

    monkeypatch.setattr(torch.cuda, "get_device_capability", lambda *a, **k: (8, 6))
    audio8_engine._default_runtime_factory("Edge0/Audio8-TTS-Preview-0.6b", "cuda")
    assert calls[-1]["dtype"] is torch.bfloat16

    audio8_engine._default_runtime_factory("Edge0/Audio8-TTS-Preview-0.6b", "cpu")
    assert calls[-1]["dtype"] is torch.float32


def test_http_designed_voices_clone_update_provider_params_and_preview_instruct(tmp_path, monkeypatch) -> None:
    from fastapi.testclient import TestClient
    from abogen.adapters.http.app import create_api_app
    from abogen.adapters.http.runtime import create_default_runtime
    from abogen.application.settings_service import SettingsService

    monkeypatch.setenv("ABOGEN_CLONED_VOICES_DIR", str(tmp_path / "clones"))
    monkeypatch.setenv("ABOGEN_DESIGNED_VOICES_PATH", str(tmp_path / "designed_voices.json"))
    uploads = tmp_path / "uploads"
    outputs = tmp_path / "outputs"
    uploads.mkdir()
    outputs.mkdir()
    backing: dict = {}
    runtime = create_default_runtime(
        db_path=tmp_path / "abogen.db",
        uploads_dir=uploads,
        outputs_dir=outputs,
        fs_roots=[uploads, outputs],
        local_machine=True,
        host_mode="desktop",
        auto_start_worker=False,
        register_shutdown=False,
    )
    runtime.settings_service = SettingsService(
        load_fn=lambda: dict(backing),
        save_fn=lambda cfg: backing.clear() or backing.update(cfg),
    )
    app = create_api_app(runtime, static_dir=tmp_path / "no_static")
    try:
        with TestClient(app) as client:
            headers = {"X-Abogen-Client": "1"}

            # Settings registry persists provider_params cleanly
            patched = client.patch(
                "/api/settings",
                headers=headers,
                json={"values": {"provider_params": {"omnivoice": {"num_step": 16, "guidance_scale": 2.5}}}},
            )
            assert patched.status_code == 200
            assert patched.json()["settings"]["provider_params"]["omnivoice"]["num_step"] == 16

            # Design schema & CRUD
            schema = client.get("/api/voices/designed/schema")
            assert schema.status_code == 200
            assert "en" in schema.json()["omnivoice"]

            bad = client.post(
                "/api/voices/designed",
                headers=headers,
                json={"provider_id": "omnivoice", "name": "Bad", "instruct": "female, warm narrator"},
            )
            assert bad.status_code == 400

            good = client.post(
                "/api/voices/designed",
                headers=headers,
                json={
                    "provider_id": "omnivoice",
                    "name": "Deep British",
                    "instruct": "male, british accent, low pitch",
                    "language_mode": "en",
                    "attributes": {"gender": "male", "accent": "british accent", "pitch": "low pitch"},
                },
            )
            assert good.status_code == 201
            vid = good.json()["voice"]["id"]

            # Clone update endpoint
            created = client.post(
                "/api/voices/clones",
                headers=headers,
                data={"name": "Before", "transcript": "hi", "consent_confirmed": "true"},
                files={"file": ("ref.wav", _wav_bytes(4.0), "audio/wav")},
            )
            assert created.status_code == 201
            cid = created.json()["voice"]["id"]
            upd = client.put(
                f"/api/voices/clones/{cid}",
                headers=headers,
                json={"name": "After", "transcript": "updated words"},
            )
            assert upd.status_code == 200
            assert upd.json()["voice"]["name"] == "After"
            assert upd.json()["voice"]["transcript"] == "updated words"

            # Preview forwards saved provider_params + request instruct override
            captured: dict = {}

            def _fake_preview(**kwargs):
                captured.update(kwargs)
                return _wav_bytes(1.0)

            monkeypatch.setattr("abogen.adapters.http.routers.voices.generate_preview_wav", _fake_preview)
            prev = client.post(
                "/api/voices/preview",
                headers=headers,
                json={
                    "text": "Preview sentence.",
                    "voice": "default",
                    "tts_provider": "omnivoice",
                    "instruct": "female, whisper",
                },
            )
            assert prev.status_code == 200
            assert captured["provider_params"]["num_step"] == 16
            assert captured["provider_params"]["instruct"] == "female, whisper"

            # Delete designed voice & clone
            assert client.delete(f"/api/voices/designed/{vid}", headers=headers).json()["deleted"] is True
            assert client.delete(f"/api/voices/clones/{cid}", headers=headers).json()["deleted"] is True
    finally:
        runtime.close()


def test_breeze_tts_2_provider_exposes_only_clone_and_design_voices(tmp_path, monkeypatch) -> None:
    """Breeze-TTS-2 ships no preset speakers: only saved clones and designs."""
    from fastapi.testclient import TestClient

    from abogen.adapters.http.app import create_api_app
    from abogen.adapters.http.runtime import create_default_runtime
    from abogen.application.settings_service import SettingsService
    from abogen.domain import designed_voices

    clone_dir = tmp_path / "clones"
    designed_path = tmp_path / "designed_voices.json"
    monkeypatch.setenv("ABOGEN_CLONED_VOICES_DIR", str(clone_dir))
    monkeypatch.setenv("ABOGEN_DESIGNED_VOICES_PATH", str(designed_path))

    cloned_voices.save_cloned_voice(
        name="Reference narrator",
        audio_bytes=_wav_bytes(4.0),
        filename="reference.wav",
        transcript="Chapters begin quietly at dawn.",
        consent_confirmed=True,
        base_dir=clone_dir,
        engine_id="breeze_tts_2",
    )
    designed_voices.save_designed_voice(
        provider_id="breeze_tts_2",
        name="Warm studio",
        instruct="warm, close microphone, slow pace",
        base_dir=designed_path,
    )

    uploads = tmp_path / "uploads"
    outputs = tmp_path / "outputs"
    uploads.mkdir()
    outputs.mkdir()
    backing: dict = {}
    runtime = create_default_runtime(
        db_path=tmp_path / "abogen.db",
        uploads_dir=uploads,
        outputs_dir=outputs,
        fs_roots=[uploads, outputs],
        local_machine=True,
        host_mode="desktop",
        auto_start_worker=False,
        register_shutdown=False,
    )
    runtime.settings_service = SettingsService(
        load_fn=lambda: dict(backing),
        save_fn=lambda cfg: backing.clear() or backing.update(cfg),
    )
    app = create_api_app(runtime, static_dir=tmp_path / "no_static")
    try:
        with TestClient(app) as client:
            response = client.get("/api/providers")
            assert response.status_code == 200
            providers = response.json()["providers"]
            breeze = next(p for p in providers if p["id"] == "breeze_tts_2")

            voice_ids = [voice["id"] for voice in breeze["voices"]]
            assert voice_ids, "saved clone and designed voices must stay listed"
            assert all(
                voice_id.startswith(("clone:", "design:")) for voice_id in voice_ids
            ), voice_ids
            assert "default" not in voice_ids
            assert "narrator_warm" not in voice_ids
            assert "narrator_clear" not in voice_ids
            assert breeze["default_voice"] in voice_ids
    finally:
        runtime.close()

    # The plugin manifest must not advertise built-in preset voices either.
    manifest = PluginManager().get_plugin("breeze_tts_2")["manifest"]
    assert tuple(manifest.voices) == ()
    assert "voice_list" not in manifest.capabilities


def test_designed_takes_request_defaults_to_a_single_take() -> None:
    """The voice designer asks for one preview take unless told otherwise."""
    from abogen.adapters.http.routers.voices import DesignedTakesRequest

    request = DesignedTakesRequest(text="Preview sentence.")
    assert request.count == 1
    # The range still allows explicit multi-take requests.
    assert DesignedTakesRequest(text="Preview sentence.", count=2).count == 2


def test_indextts_infer_writes_output_wav_and_normalizes_language(tmp_path) -> None:
    """IndexTTS 2.5 infer() saves to output_path; audio is read back from it."""
    from plugins.index_tts.engine import IndexTTSEngine, _language_code

    calls: list[dict] = []
    outputs: list[str] = []

    def _infer(**kwargs):
        calls.append(dict(kwargs))
        outputs.append(kwargs["output_path"])
        return _indextts_infer(**kwargs)

    runtime = SimpleNamespace(infer=_infer)
    engine = IndexTTSEngine(runtime_factory=lambda: runtime)
    sample = tmp_path / "reference.wav"
    sample.write_bytes(b"RIFF")

    audio, sample_rate = engine.synthesize_with_runtime(
        runtime,
        text="Hello there.",
        voice_key="default",
        language="ja-JP",
        speed=1.0,
        clone_wav=sample,
        clone_transcript="",
        parameters={"emotion_strength": 0.7},
    )

    assert sample_rate == 24000
    assert audio.shape == (2400,)
    assert calls[-1]["lang"] == "ja"
    assert calls[-1]["output_path"] == outputs[-1]
    assert calls[-1]["emo_alpha"] == pytest.approx(0.7)
    assert calls[-1]["verbose"] is False
    # The temporary output file is never left behind.
    assert not Path(outputs[-1]).exists()

    assert _language_code("en-US") == "en"
    assert _language_code("es-ES") == "es"
    assert _language_code("ar") == "ar"
    assert _language_code("fr-FR") == "en"


def test_breeze_forwards_generation_kwargs_without_voice(tmp_path) -> None:
    """A runtime without ``voice`` must not receive one."""
    from plugins.breeze_tts_2.engine import BreezeTTS2Engine

    received: list[dict] = []

    def _generate(
        *,
        text: str,
        ref_audio=None,
        ref_text="",
        instruct="",
        guidance_scale=None,
        seed=None,
        temperature=None,
        top_k=None,
        top_p=None,
    ):
        received.append(
            {
                "text": text,
                "ref_audio": ref_audio,
                "ref_text": ref_text,
                "instruct": instruct,
                "guidance_scale": guidance_scale,
                "seed": seed,
                "temperature": temperature,
                "top_k": top_k,
                "top_p": top_p,
            }
        )
        return np.ones(480, dtype=np.float32)

    runtime = SimpleNamespace(sample_rate=24000, generate=_generate)
    engine = BreezeTTS2Engine(runtime_factory=lambda: runtime)
    sample = tmp_path / "reference.wav"
    sample.write_bytes(b"RIFF")

    audio, sample_rate = engine.synthesize_with_runtime(
        runtime,
        text="Welcome aboard.",
        voice_key="default",
        language="en-US",
        speed=1.0,
        clone_wav=sample,
        clone_transcript="Reference words.",
        parameters={
            "instruct": "Speak slowly.",
            "cfg_scale": 4,
            "seed": 42,
            "temperature": 0.8,
            "top_k": 40,
            "top_p": 0.95,
        },
    )

    assert sample_rate == 24000
    assert audio.shape == (480,)
    assert received == [
        {
            "text": "Welcome aboard.",
            "ref_audio": str(sample),
            "ref_text": "Reference words.",
            "instruct": "Speak slowly.",
            "guidance_scale": 4.0,
            "seed": 42,
            "temperature": 0.8,
            "top_k": 40,
            "top_p": 0.95,
        }
    ]
    engine.dispose()


def test_breeze_engine_dispose_closes_supervised_server() -> None:
    """Disposing the engine must shut the audio.cpp server down."""
    from plugins.breeze_tts_2.engine import BreezeTTS2Engine

    closed: list[bool] = []

    class _Runtime:
        sample_rate = 24000

        def generate(self, **kwargs):
            del kwargs
            return np.ones(480, dtype=np.float32)

        def close(self) -> None:
            closed.append(True)

    runtime = _Runtime()
    engine = BreezeTTS2Engine(runtime_factory=lambda: runtime)
    assert engine.ensure_runtime() is runtime
    engine.dispose()
    assert closed == [True]
    assert engine._runtime is None


class _FakeHttpResponse:
    """Minimal urllib response double for the audio.cpp HTTP tests."""

    def __init__(self, body: bytes, status: int = 200) -> None:
        self._body = body
        self.status = status

    def read(self) -> bytes:
        return self._body

    def getcode(self) -> int:
        return self.status

    def __enter__(self) -> "_FakeHttpResponse":
        return self

    def __exit__(self, *exc_info) -> bool:
        return False


class _RecordingOpener:
    """Capture every request and answer with one canned response body."""

    def __init__(self, body: bytes) -> None:
        self.requests: list = []
        self.body = body

    def open(self, request, timeout=None):
        del timeout
        self.requests.append(request)
        return _FakeHttpResponse(self.body)

    def last_json(self) -> dict:
        return json.loads(self.requests[-1].data.decode("utf-8"))


def _base64_wav_json(sample_rate: int = 24000, seconds: float = 0.1) -> bytes:
    """Build the ``{"audio": "<base64 WAV>"}`` body the server returns."""
    samples = np.full(int(sample_rate * seconds), 0.25, dtype=np.float32)
    buf = io.BytesIO()
    sf.write(buf, samples, sample_rate, format="WAV", subtype="PCM_16")
    encoded = base64.b64encode(buf.getvalue()).decode("ascii")
    return json.dumps({"audio": encoded}).encode("utf-8")


def _audiocpp_runtime(tmp_path):
    from plugins.breeze_tts_2.engine import AudioCppServerRuntime

    return AudioCppServerRuntime(tmp_path / "weights", autostart=False)


def test_breeze_audiocpp_voice_design_payload(tmp_path) -> None:
    """Voice design sends instructions, no reference, default guidance 1.0."""
    runtime = _audiocpp_runtime(tmp_path)
    opener = _RecordingOpener(_base64_wav_json())
    runtime._opener = opener

    audio, sample_rate = runtime.generate(
        text="Read this warmly.", instruct="Warm narrator"
    )

    request = opener.requests[-1]
    assert request.full_url.endswith("/v1/audio/speech")
    assert request.method == "POST"
    assert opener.last_json() == {
        "model": runtime.model_id,
        "input": "Read this warmly.",
        "response_format": "json",
        "instructions": "Warm narrator",
        "guidance_scale": 1.0,
    }
    assert sample_rate == 24000
    assert audio.dtype == np.float32
    assert audio.ndim == 1
    assert audio.size == 2400
    runtime.close()


def test_breeze_audiocpp_voice_cloning_payload(tmp_path) -> None:
    """Voice cloning sends a resolved reference path plus its transcript."""
    sample = tmp_path / "reference.wav"
    sample.write_bytes(_wav_bytes(duration_s=0.2))
    runtime = _audiocpp_runtime(tmp_path)
    opener = _RecordingOpener(_base64_wav_json())
    runtime._opener = opener

    runtime.generate(
        text="Welcome aboard.",
        ref_audio=sample,
        ref_text="Reference words.",
        guidance_scale=1.5,
        seed=42,
        temperature=0.7,
        top_k=50,
        top_p=0.95,
    )

    payload = opener.last_json()
    assert payload["voice_ref"] == {"type": "path", "path": str(sample.resolve())}
    assert payload["reference_text"] == "Reference words."
    assert "instructions" not in payload
    assert payload["guidance_scale"] == 1.5
    assert payload["seed"] == 42
    assert payload["temperature"] == 0.7
    assert payload["top_k"] == 50
    assert payload["top_p"] == 0.95
    runtime.close()


def test_breeze_audiocpp_voice_direction_payload(tmp_path) -> None:
    """Voice direction combines a reference clip with delivery instructions."""
    sample = tmp_path / "reference.wav"
    sample.write_bytes(_wav_bytes(duration_s=0.2))
    runtime = _audiocpp_runtime(tmp_path)
    opener = _RecordingOpener(_base64_wav_json())
    runtime._opener = opener

    runtime.generate(
        text="Back in ten minutes.",
        ref_audio=sample,
        ref_text="Reference words.",
        instruct="Calm delivery, slightly faster.",
    )

    payload = opener.last_json()
    assert payload["instructions"] == "Calm delivery, slightly faster."
    assert payload["voice_ref"] == {"type": "path", "path": str(sample.resolve())}
    assert payload["reference_text"] == "Reference words."
    assert payload["guidance_scale"] == 1.0
    runtime.close()


def test_breeze_audiocpp_reference_text_requires_reference_audio(tmp_path) -> None:
    """A transcript alone must not be sent, and design defaults to 1.0."""
    runtime = _audiocpp_runtime(tmp_path)
    opener = _RecordingOpener(_base64_wav_json())
    runtime._opener = opener

    runtime.generate(text="Plain narration.", ref_text="Unused transcript.")

    payload = opener.last_json()
    assert "voice_ref" not in payload
    assert "reference_text" not in payload
    assert payload["guidance_scale"] == 1.0
    runtime.close()


def test_breeze_audiocpp_decodes_base64_wav_json(tmp_path) -> None:
    """The JSON WAV response becomes mono float32 audio at its real rate."""
    runtime = _audiocpp_runtime(tmp_path)
    runtime._opener = _RecordingOpener(_base64_wav_json(sample_rate=16000, seconds=0.05))

    audio, sample_rate = runtime.generate(text="Hello there.")

    assert sample_rate == 16000
    assert audio.shape == (800,)
    assert audio.dtype == np.float32
    assert float(np.max(np.abs(audio))) <= 1.0
    runtime.close()


def test_breeze_audiocpp_close_unloads_and_terminates(tmp_path) -> None:
    """Close unloads models, terminates the server and removes its config."""
    runtime = _audiocpp_runtime(tmp_path)
    runtime.port = 12345

    class _FakeProcess:
        pid = 4242
        stdout = None

        def __init__(self) -> None:
            self.alive = True
            self.terminated = 0
            self.killed = 0

        def poll(self):
            return None if self.alive else 0

        def terminate(self) -> None:
            self.terminated += 1
            self.alive = False

        def kill(self) -> None:
            self.killed += 1
            self.alive = False

        def wait(self, timeout=None):
            del timeout
            return 0

    process = _FakeProcess()
    runtime._write_config()
    temp_dir = Path(runtime._temp_dir)
    runtime._proc = process
    posted: list[tuple[str, dict]] = []
    runtime._post_json = lambda path, payload, timeout=None: (
        posted.append((path, payload)) or b"{}"
    )

    runtime.close()

    assert posted == [("/v1/tasks/unload_all_models", {})]
    assert process.terminated == 1
    assert process.killed == 0
    assert not temp_dir.exists()
    runtime.close()  # idempotent


def test_breeze_materialize_gguf_path_aliases_hf_blob_symlink(tmp_path) -> None:
    """An extensionless HF blob symlink gets a .audiocpp.gguf hardlink alias."""
    from plugins.breeze_tts_2.engine import _materialize_gguf_path

    blob = tmp_path / "blobs" / "9f86d081884c7d65"
    blob.parent.mkdir(parents=True)
    blob.write_bytes(b"GGUF" + b"\0" * 64)
    snapshot = tmp_path / "snapshots" / "main"
    snapshot.mkdir(parents=True)
    link = snapshot / "breeze-tts-2-q8_0.gguf"
    link.symlink_to(blob)

    materialized = _materialize_gguf_path(snapshot)

    assert materialized.parent == snapshot
    assert materialized.name == ".breeze-tts-2-q8_0.audiocpp.gguf"
    assert materialized.suffix == ".gguf"
    assert not materialized.is_symlink()
    assert materialized.read_bytes() == blob.read_bytes()
    # A hardlink shares the blob inode, so no bytes are duplicated.
    assert materialized.stat().st_ino == blob.stat().st_ino

    # Real .gguf files are used directly.
    plain = tmp_path / "plain"
    plain.mkdir()
    real = plain / "breeze-tts-2-bf16.gguf"
    real.write_bytes(b"GGUF")
    assert _materialize_gguf_path(plain) == real

    # The q8_0 file wins when a folder holds several variants.
    mixed = tmp_path / "mixed"
    mixed.mkdir()
    (mixed / "breeze-tts-2-bf16.gguf").write_bytes(b"bf16")
    q8 = mixed / "breeze-tts-2-q8_0.gguf"
    q8.write_bytes(b"q8")
    assert _materialize_gguf_path(mixed) == q8



def test_voxcpm2_generate_kwargs_for_design_and_cloning(tmp_path) -> None:
    from plugins.voxcpm.engine import VoxCPMEngine

    calls: list[dict] = []
    runtime = SimpleNamespace(
        tts_model=SimpleNamespace(sample_rate=48000),
        generate=lambda **kwargs: (calls.append(dict(kwargs)) or np.ones(480, dtype=np.float32)),
    )
    engine = VoxCPMEngine(runtime_factory=lambda: runtime)
    sample = tmp_path / "reference.wav"
    sample.write_bytes(b"RIFF")

    def _run(clone_wav, clone_transcript, parameters):
        return engine.synthesize_with_runtime(
            runtime,
            text="Hello.",
            voice_key="default",
            language="en-US",
            speed=1.0,
            clone_wav=clone_wav,
            clone_transcript=clone_transcript,
            parameters=parameters,
        )

    _, sample_rate = _run(None, "", {"instruct": "Warm narrator"})
    assert sample_rate == 48000
    design = calls[-1]
    assert design["text"] == "(Warm narrator)Hello."
    assert design["reference_wav_path"] is None
    assert design["prompt_wav_path"] is None
    assert design["prompt_text"] is None
    assert design["cfg_value"] == 2.0
    assert design["inference_timesteps"] == 10
    assert design["max_len"] == 4096
    assert design["retry_badcase"] is False
    assert "denoise" not in design

    _run(sample, "", {"instruct": "Speak softly"})
    controllable = calls[-1]
    assert controllable["text"] == "(Speak softly)Hello."
    assert controllable["reference_wav_path"] == str(sample)
    assert controllable["prompt_wav_path"] is None
    assert controllable["prompt_text"] is None

    _run(sample, "Reference words.", {})
    continuation = calls[-1]
    assert continuation["text"] == "Hello."
    assert continuation["reference_wav_path"] == str(sample)
    assert continuation["prompt_wav_path"] == str(sample)
    assert continuation["prompt_text"] == "Reference words."

    _run(sample, "", {})
    reference_only = calls[-1]
    assert reference_only["reference_wav_path"] == str(sample)
    assert reference_only["prompt_wav_path"] is None
    assert reference_only["prompt_text"] is None
    engine.dispose()


def test_chatterbox_caches_prepared_conditionals(tmp_path) -> None:
    """Encoding a reference clip once is reused for every later line."""
    from plugins.chatterbox.engine import ChatterboxEngine

    prepared: list[tuple[str, float]] = []
    generated: list[dict] = []

    class _Runtime:
        sr = 24000

        def __init__(self) -> None:
            self.conds = None

        def prepare_conditionals(self, path, exaggeration=0.5):
            prepared.append((path, exaggeration))
            self.conds = {"emotion": exaggeration}

        def generate(self, *, text, **kwargs):
            assert self.conds is not None, "generate needs prepared conditionals"
            generated.append(dict(kwargs))
            return np.ones(480, dtype=np.float32)

    runtime = _Runtime()
    engine = ChatterboxEngine(runtime_factory=lambda: runtime)
    sample = tmp_path / "reference.wav"
    sample.write_bytes(b"RIFF")

    for line in ("First line.", "Second line."):
        engine.synthesize_with_runtime(
            runtime,
            text=line,
            voice_key="default",
            language="en-US",
            speed=1.0,
            clone_wav=sample,
            clone_transcript="Reference.",
            parameters={"exaggeration": 0.6},
        )

    assert prepared == [(str(sample), 0.6)]
    assert len(generated) == 2
    assert all("audio_prompt_path" not in kwargs for kwargs in generated)

    # Editing the reference invalidates the cached conditionals.
    sample.write_bytes(b"RIFF-changed")
    engine.synthesize_with_runtime(
        runtime,
        text="Third line.",
        voice_key="default",
        language="en-US",
        speed=1.0,
        clone_wav=sample,
        clone_transcript="Reference.",
        parameters={"exaggeration": 0.6},
    )
    assert len(prepared) == 2
    engine.dispose()


def test_chatterbox_falls_back_to_audio_prompt_for_plain_doubles(tmp_path) -> None:
    from plugins.chatterbox.engine import ChatterboxEngine

    received: list[dict] = []
    runtime = SimpleNamespace(
        sr=24000,
        generate=lambda text, **kwargs: (
            received.append({"text": text, **kwargs}) or np.ones(480, dtype=np.float32)
        ),
    )
    engine = ChatterboxEngine(runtime_factory=lambda: runtime)
    sample = tmp_path / "reference.wav"
    sample.write_bytes(b"RIFF")

    engine.synthesize_with_runtime(
        runtime,
        text="Hello.",
        voice_key="default",
        language="en-US",
        speed=1.0,
        clone_wav=sample,
        clone_transcript="",
        parameters={"exaggeration": 0.5},
    )
    assert received[-1]["audio_prompt_path"] == str(sample)
    engine.dispose()


def test_omnivoice_reads_sampling_rate_and_caps_prompt_cache() -> None:
    from plugins.omnivoice.engine import OmniVoiceEngine

    runtime = SimpleNamespace(
        sampling_rate=48000,
        generate=lambda **kwargs: np.ones(480, dtype=np.float32),
    )
    engine = OmniVoiceEngine(runtime_factory=lambda: runtime)

    _, sample_rate = engine.synthesize_with_runtime(
        runtime,
        text="Hello.",
        voice_key="default",
        language="en-US",
        speed=1.0,
        clone_wav=None,
        clone_transcript="",
        parameters={},
    )
    assert sample_rate == 48000

    create_runtime = SimpleNamespace(
        create_voice_clone_prompt=lambda **kwargs: "prompt"
    )
    for index in range(20):
        assert (
            engine._voice_clone_prompt(
                create_runtime, Path(f"sample-{index}.wav"), ""
            )
            == "prompt"
        )
    assert len(engine._clone_prompt_cache) == 16
    engine.dispose()


def test_kokoro_local_dir_moves_pretrained_model_to_device(tmp_path, monkeypatch) -> None:
    """KModel loads on the CPU; create_engine must move it before batching."""
    import logging
    import sys
    import types

    from abogen.tts_plugin.host_context import HostContext
    from abogen.tts_plugin.types import EngineConfig
    import plugins.kokoro as kokoro_plugin

    captured: dict = {}

    class _FakeKModel:
        def __init__(self, config=None, model=None) -> None:
            self.config = config
            self.model = model
            self.moved: list[str] = []
            self.eval_called = False

        def to(self, device):
            self.moved.append(str(device))
            return self

        def eval(self):
            self.eval_called = True
            return self

    class _FakeKPipeline:
        model = None

        def __init__(self, **kwargs) -> None:
            captured["kwargs"] = kwargs

        def load_single_voice(self, voice):
            return voice

    fake_kokoro = types.ModuleType("kokoro")
    fake_kokoro.KModel = _FakeKModel
    fake_kokoro.KPipeline = _FakeKPipeline
    monkeypatch.setitem(sys.modules, "kokoro", fake_kokoro)
    monkeypatch.setattr(kokoro_plugin, "_load_kpipeline", lambda: _FakeKPipeline)

    local_dir = tmp_path / "kokoro"
    local_dir.mkdir()
    (local_dir / "config.json").write_text("{}", encoding="utf-8")
    (local_dir / "kokoro-v1_0.pth").write_bytes(b"weights")

    context = HostContext(
        config_dir=tmp_path,
        logger=logging.getLogger("test"),
        http_client=None,  # type: ignore[arg-type]
    )
    engine = kokoro_plugin.create_engine(
        context, local_dir, EngineConfig(device="cuda:0")
    )

    model = captured["kwargs"]["model"]
    assert isinstance(model, _FakeKModel)
    assert model.moved == ["cuda:0"]
    assert model.eval_called is True
    assert captured["kwargs"]["device"] == "cuda:0"
    engine.dispose()


CLONE_DIRECTION_ENGINES = frozenset(
    {"breeze_tts_2", "cosyvoice", "index_tts", "voxcpm"}
)


def test_clone_direction_is_declared_per_variant() -> None:
    """Only engines that can combine cloning with a direction advertise it."""
    from abogen.domain.engine_manifest import CAPABILITY_VOICE_CLONING, iter_variants

    for engine, variant in iter_variants():
        expected = engine.id in CLONE_DIRECTION_ENGINES
        assert variant.supports_clone_direction is expected, variant.id
        assert variant.to_dict()["supports_clone_direction"] is expected
        if expected:
            assert CAPABILITY_VOICE_CLONING in variant.capabilities, variant.id

    # Engines that clone without a direction must stay False.
    from abogen.domain.engine_manifest import get_engine

    for engine_id in ("kokoro", "qwen3_tts", "pocket_tts", "supertonic"):
        manifest = get_engine(engine_id)
        assert manifest is not None
        assert all(
            variant.supports_clone_direction is False
            for variant in manifest.variants
        ), engine_id


def test_index_and_voxcpm_declare_clone_direction_parameters() -> None:
    manager = PluginManager()
    index_engine = manager.get_plugin("index_tts")["manifest"].engine
    index_params = {param.id: param for param in index_engine.parameters}
    assert "emo_text" in index_params
    assert index_params["emo_text"].type == "string"
    assert index_params["emo_text"].default == ""

    vox_engine = manager.get_plugin("voxcpm")["manifest"].engine
    vox_params = {param.id: param for param in vox_engine.parameters}
    assert "instruct" in vox_params
    assert vox_params["instruct"].type == "string"
    assert vox_params["instruct"].default == ""


def test_index_tts_clone_instruct_reaches_emo_text(monkeypatch, tmp_path) -> None:
    """A saved clone direction is forwarded as emo_text unless overridden."""
    monkeypatch.setenv("ABOGEN_CLONED_VOICES_DIR", str(tmp_path))
    record = cloned_voices.save_cloned_voice(
        name="Index Narrator",
        audio_bytes=_wav_bytes(duration_s=5.0),
        filename="narrator.wav",
        transcript="Chapters begin quietly at dawn.",
        consent_confirmed=True,
        base_dir=tmp_path,
        instruct="Speak with quiet awe.",
    )
    assert record.instruct == "Speak with quiet awe."

    calls: list[dict] = []

    def _infer(**kwargs):
        calls.append(dict(kwargs))
        return _indextts_infer(**kwargs)

    engine = IndexTTSEngine(runtime_factory=lambda: SimpleNamespace(infer=_infer))
    session = engine.createSession()

    out = session.synthesize(_make_request(f"clone:{record.id}"))
    assert out.data.startswith(b"RIFF")
    assert calls[-1]["emo_text"] == "Speak with quiet awe."
    assert calls[-1]["use_emo_text"] is True

    # An explicit request direction wins over the stored clone direction.
    session.synthesize(
        _make_request(f"clone:{record.id}", params={"instruct": "Shout it."})
    )
    assert calls[-1]["emo_text"] == "Shout it."

    session.dispose()
    engine.dispose()


def test_http_cloned_voice_instruct_persists_lists_and_previews(
    tmp_path, monkeypatch
) -> None:
    """Voice direction survives create, update, /api/providers and draft preview."""
    from fastapi.testclient import TestClient

    from abogen.adapters.http.app import create_api_app
    from abogen.adapters.http.runtime import create_default_runtime
    from abogen.application.settings_service import SettingsService

    monkeypatch.setenv("ABOGEN_CLONED_VOICES_DIR", str(tmp_path / "clones"))
    uploads = tmp_path / "uploads"
    outputs = tmp_path / "outputs"
    uploads.mkdir()
    outputs.mkdir()
    backing: dict = {}
    runtime = create_default_runtime(
        db_path=tmp_path / "abogen.db",
        uploads_dir=uploads,
        outputs_dir=outputs,
        fs_roots=[uploads, outputs],
        local_machine=True,
        host_mode="desktop",
        auto_start_worker=False,
        register_shutdown=False,
    )
    runtime.settings_service = SettingsService(
        load_fn=lambda: dict(backing),
        save_fn=lambda cfg: backing.clear() or backing.update(cfg),
    )
    app = create_api_app(runtime, static_dir=tmp_path / "no_static")
    try:
        with TestClient(app) as client:
            headers = {"X-Abogen-Client": "1"}
            created = client.post(
                "/api/voices/clones",
                headers=headers,
                data={
                    "name": "Instructed Clone",
                    "transcript": "Chapters begin quietly at dawn.",
                    "consent_confirmed": "true",
                    "engine_id": "index_tts",
                    "instruct": "  Warm, close microphone.  ",
                },
                files={"file": ("ref.wav", _wav_bytes(4.0), "audio/wav")},
            )
            assert created.status_code == 201
            voice = created.json()["voice"]
            cid = voice["id"]
            assert voice["instruct"] == "Warm, close microphone."

            updated = client.put(
                f"/api/voices/clones/{cid}",
                headers=headers,
                json={"instruct": "Measured and grave."},
            )
            assert updated.status_code == 200
            assert updated.json()["voice"]["instruct"] == "Measured and grave."

            providers = client.get("/api/providers").json()["providers"]
            index = next(p for p in providers if p["id"] == "index_tts")
            entry = next(
                v for v in index["voices"] if v["id"] == f"clone:{cid}"
            )
            assert entry["instruct"] == "Measured and grave."

            captured: dict = {}

            def _fake_preview(**kwargs):
                captured.update(kwargs)
                return _wav_bytes(1.0)

            monkeypatch.setattr(
                "abogen.adapters.http.routers.voices.generate_preview_wav",
                _fake_preview,
            )
            preview = client.post(
                "/api/voices/clones/preview",
                headers=headers,
                data={
                    "text": "Preview sentence.",
                    "tts_provider": "index_tts",
                    "instruct": "Whisper it.",
                },
                files={"file": ("ref.wav", _wav_bytes(4.0), "audio/wav")},
            )
            assert preview.status_code == 200
            assert captured["instruct"] == "Whisper it."
    finally:
        runtime.close()

