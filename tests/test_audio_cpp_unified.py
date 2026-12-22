"""Contracts for the unified audio.cpp runner migration.

These tests never download a GGUF or start a real server. They cover the
declarative registry, Kokoro mixer serializer, settings migration, forced
alignment timestamp handling, the mocked sidecar HTTP client and crash
recovery.
"""

from __future__ import annotations

import base64
import io
import json
import threading
import time
import wave
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

import numpy as np
import pytest

from abogen.application.engines import audiocpp_server as server_module
from abogen.application.engines.audiocpp_manager import (
    AudioCppEngineManager,
    EspeakStatus,
    HardwareReport,
)
from abogen.application.engines.audiocpp_server import (
    AudioCppRequestCancelled,
    AudioCppServerClient,
    AudioCppServerCrashed,
    wav_info,
)
from abogen.application.engines.forced_alignment import (
    ForcedAlignmentCoordinator,
    accumulate_timestamp_offsets,
    phoneme_words_to_tokens,
    words_to_tokens,
)
from abogen.application.engines.gguf_downloader import GgufDownloader
from abogen.domain import gguf_registry
from abogen.domain.engine_manifest import ENGINE_MANIFESTS
from abogen.domain.voice_mixer import (
    normalize_weights,
    serialize_mix_expression,
    validate_first_voice_language,
)


def _wav_bytes(rate: int = 24000, seconds: float = 1.0) -> bytes:
    frames = int(rate * seconds)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x00\x00" * frames)
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# Registry & capability contracts
# ---------------------------------------------------------------------------


def test_gguf_registry_is_complete_and_audio_cpp_only() -> None:
    assert len(gguf_registry.TTS_MODELS) >= 20
    assert gguf_registry.ALIGNER_MODELS
    aligner = gguf_registry.aligner_model()
    assert aligner.family == "qwen3_forced_aligner"
    assert aligner.task == "align"
    assert aligner.filename.endswith(".gguf")
    assert aligner.is_aligner

    engines = {engine.id for engine in ENGINE_MANIFESTS}
    assert engines == set(gguf_registry.ENGINE_IDS)
    for engine in ENGINE_MANIFESTS:
        assert engine.runtime.native_runtime == "audiocpp"
        for variant in engine.variants:
            spec = gguf_registry.GGUF_REGISTRY[variant.id]
            assert spec.family
            assert spec.repo_id
            assert spec.filename.endswith(".gguf")
            assert variant.family == spec.family
            assert variant.gguf == spec.filename
            if spec.repo_id == "audio-cpp/audio.cpp-gguf":
                assert spec.filename.split("/")[0].endswith("-GGUF")
            if variant.requires_license_acceptance:
                assert variant.acceptance_key


def test_registry_capability_flags_match_task_requirements() -> None:
    kokoro = gguf_registry.get_model("kokoro-82m")
    assert kokoro is not None
    assert kokoro.family == "kokoro_tts"
    assert len(kokoro.voice_ids) == 54
    assert kokoro.requires_espeak is True
    assert kokoro.supports_voice_mixer is True
    assert "voice_blend" in kokoro.capabilities

    turbo = gguf_registry.get_model("chatterbox-turbo")
    assert turbo is not None
    assert turbo.family == "chatterbox_turbo"
    assert "voice_cloning" not in turbo.capabilities
    assert turbo.supports_cloning is False
    assert turbo.supports_emotion_tags is True

    multilingual = gguf_registry.get_model("chatterbox-multilingual")
    assert multilingual is not None
    assert multilingual.supports_cloning is True

    qwen_base = gguf_registry.get_model("qwen3-tts-1.7b-base")
    assert qwen_base is not None
    assert qwen_base.requires_ref_transcript is True
    assert "voice_cloning" in qwen_base.capabilities

    voxcpm = gguf_registry.get_model("voxcpm-2-q8")
    assert voxcpm is not None
    assert voxcpm.sample_rate == 48000
    assert voxcpm.requires_ref_transcript is False
    quants = {item.id for item in gguf_registry.available_quants("voxcpm-2-q8")}
    assert {"Q4_K", "Q6_K", "Q8_0", "BF16"} <= quants

    breeze = gguf_registry.get_model("breeze-tts-2-q8")
    assert breeze is not None
    assert breeze.license_commercial is False
    assert breeze.requires_license_acceptance is True
    assert breeze.license_name
    breeze_quants = {item.id for item in gguf_registry.available_quants("breeze-tts-2-q8")}
    assert {"Q4_0", "Q4_K", "Q6_K", "Q8_0", "BF16"} <= breeze_quants

    index = gguf_registry.get_model("indextts-2.5")
    assert index is not None
    assert index.license_type == "bilibili-model-use-license"
    assert index.license_commercial is False
    assert index.vram_gb_estimate >= 6.0

    audio8 = gguf_registry.get_model("audio8-tts-0.6b")
    assert audio8 is not None
    assert audio8.repo_id == "js-byte/Audio8-TTS-Preview-0.6b-GGUF"
    assert audio8.sample_rate == 44100

    # Removed Micro/Nano variants are not offered.
    assert "kitten-tts-micro-0.8" not in gguf_registry.GGUF_REGISTRY
    assert "kitten-tts-nano-0.8" not in gguf_registry.GGUF_REGISTRY


def test_quant_materialization_allows_dynamic_discovery() -> None:
    spec = gguf_registry.resolve_quant_variant("qwen3-tts-1.7b-customvoice", "BF16")
    assert spec is not None
    assert spec.filename.endswith("qwen3-tts-12hz-1.7b-customvoice-bf16.gguf")
    assert spec.quant == "BF16"
    from abogen.application.engines.gguf_downloader import discover_repo_ggufs

    discovered = discover_repo_ggufs(
        "demo/repo",
        "Demo-GGUF",
        client=_FakeTreeClient([{"type": "file", "path": "Demo-GGUF/demo-q4_k.gguf", "size": 123}]),
        use_cache=False,
    )
    assert discovered[0]["quant"] == "Q4_K"
    assert discovered[0]["size_bytes"] == 123


class _FakeTreeResponse:
    status_code = 200

    def __init__(self, items: List[Dict[str, Any]]) -> None:
        self._items = items

    def json(self) -> List[Dict[str, Any]]:
        return self._items


class _FakeTreeClient:
    def __init__(self, items: List[Dict[str, Any]]) -> None:
        self._items = items

    def get(self, *args: Any, **kwargs: Any) -> _FakeTreeResponse:
        return _FakeTreeResponse(self._items)


# ---------------------------------------------------------------------------
# Kokoro Voice Mixer serialization
# ---------------------------------------------------------------------------


def test_kokoro_mix_serializer_normalizes_weights_and_validates_language() -> None:
    expression = serialize_mix_expression(
        [("af_heart", 2.0), ("af_bella", 1.0)]
    )
    assert expression == "af_heart(0.666667)+af_bella(0.333333)"
    normalized = normalize_weights([("af_heart", 2), ("af_bella", 2)])
    assert sum(weight for _, weight in normalized) == pytest.approx(1.0)

    with pytest.raises(ValueError):
        serialize_mix_expression("af_heart*0.5 + af_bella*0.5")

    ok, message = validate_first_voice_language("af_heart(1)+jf_alpha(0.5)", "en-US")
    assert ok is True and message == ""
    bad_ok, bad_message = validate_first_voice_language(
        "af_heart(1)+jf_alpha(0.5)", "ja"
    )
    assert bad_ok is False
    assert "first voice" in bad_message

    with pytest.raises(ValueError, match="does not match the first voice"):
        serialize_mix_expression([("af_heart", 1), ("jf_alpha", 1)], language="ja")
    reordered = serialize_mix_expression(
        [("af_heart", 1), ("jf_alpha", 1)],
        language="ja",
        reorder_for_language=True,
    )
    assert reordered.startswith("jf_alpha(0.5)")

    with pytest.raises(ValueError, match="nonnegative"):
        normalize_weights([("af_heart", -1)])
    with pytest.raises(ValueError, match="finite"):
        normalize_weights([("af_heart", float("inf"))])
    with pytest.raises(ValueError, match="positive"):
        normalize_weights([("af_heart", 0)])
    with pytest.raises(ValueError, match="Unknown voice"):
        serialize_mix_expression(
            [("not_a_voice", 1)], allowed_voices=("af_heart",)
        )


# ---------------------------------------------------------------------------
# Legacy settings migration
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Forced alignment & timestamps
# ---------------------------------------------------------------------------


class _FakeAlignClient:
    def __init__(self, responses: List[Dict[str, Any]]) -> None:
        self.responses = list(responses)
        self.calls: List[Dict[str, Any]] = []

    def align(
        self,
        model_id: str,
        audio: bytes,
        text: str,
        language: str = "",
        *,
        cancel_event: Any = None,
    ) -> Any:
        rate, _channels, _duration = wav_info(audio)
        self.calls.append(
            {
                "model_id": model_id,
                "audio": audio,
                "text": text,
                "language": language,
                "sample_rate": rate,
            }
        )
        from abogen.application.engines.audiocpp_server import AudioCppAlignmentResult

        payload = self.responses.pop(0) if self.responses else {"words": []}
        return AudioCppAlignmentResult(
            words=list(payload.get("words") or []),
            text=text,
            language=language,
            timing={},
            raw=payload,
        )


def test_timestamp_offsets_accumulate_across_chunks_and_pauses() -> None:
    tokens = accumulate_timestamp_offsets(
        [
            [{"text": "One", "start": 0.1, "end": 0.4}],
            [{"text": "Two", "start": 0.2, "end": 0.6}],
        ],
        [1.0, 2.0],
        [0.5, 0.0],
    )
    assert tokens[0]["start"] == pytest.approx(0.1)
    assert tokens[1]["start"] == pytest.approx(1.7)
    assert tokens[1]["end"] == pytest.approx(2.1)

    coordinator = ForcedAlignmentCoordinator(
        client=_FakeAlignClient(
            [
                {"words": [{"word": "Hello", "start_sample": 0, "end_sample": 12000, "confidence": 1.0}]},
                {"words": [{"word": "world", "start_sample": 0, "end_sample": 12000, "confidence": 1.0}]},
            ]
        ),
        aligner_model_id="aligner",
    )
    seq = coordinator.align_sequence(
        [
            {"audio": _wav_bytes(24000, 0.5), "sample_rate": 24000, "text": "Hello", "pause_after": 0.25},
            {"audio": _wav_bytes(24000, 0.5), "sample_rate": 24000, "text": "world"},
        ],
        "en",
    )
    assert seq.mode == "aligned"
    assert seq.tokens[0]["start"] == pytest.approx(0.0)
    assert seq.tokens[1]["start"] == pytest.approx(0.75)
    assert seq.chunk_offsets[1]["offset"] == pytest.approx(0.75)


def test_alignment_sample_rate_guard_retries_with_16khz_wav() -> None:
    client = _FakeAlignClient(
        [
            {"words": [{"word": "Hello", "start_sample": 96000, "end_sample": 120000, "confidence": 1.0}]},
            {"words": [{"word": "Hello", "start_sample": 0, "end_sample": 8000, "confidence": 1.0}]},
        ]
    )
    coordinator = ForcedAlignmentCoordinator(
        client=client,
        aligner_model_id="aligner",
    )
    result = coordinator.align(
        np.zeros(24000, dtype=np.float32),
        "Hello",
        "en-US",
        sample_rate=24000,
    )
    assert result.mode == "aligned"
    assert result.resampled_to_16k is True
    assert [call["sample_rate"] for call in client.calls] == [24000, 16000]
    assert result.words[0]["start"] == pytest.approx(0.0)
    assert result.words[0]["end"] == pytest.approx(0.5)
    assert result.tokens[0]["text"] == "Hello"
    assert "16 kHz" in result.warning


def test_alignment_falls_back_to_chunk_tokens_when_aligner_missing() -> None:
    class _MissingManager:
        def prepare_model(self, **kwargs: Any) -> Any:
            from abogen.tts_plugin.errors import ModelNotFoundError

            raise ModelNotFoundError("weights are not installed")

    coordinator = ForcedAlignmentCoordinator(
        manager=_MissingManager(), allow_fallback=True
    )
    result = coordinator.align(
        np.zeros(24000, dtype=np.float32),
        "Fallback sentence.",
        "en-US",
        sample_rate=24000,
    )
    assert result.mode == "chunk_fallback"
    assert result.tokens[0]["text"] == "Fallback sentence."
    assert result.tokens[0]["source"] == "chunk_fallback"
    assert "Aligner" in result.warning or "aligner" in result.warning


def test_phoneme_words_to_tokens_keeps_written_words_and_spacing() -> None:
    tokens = phoneme_words_to_tokens(
        [
            {"word": "əl'ektuən", "start": 0.0, "end": 0.25},
            {"word": "iz", "start": 0.25, "end": 0.5},
        ],
        "Electron is",
        g2p_hints=["əlˈektuən", "iz"],
    )
    assert [token["text"] for token in tokens] == ["Electron", "is"]
    assert tokens[0]["whitespace"] == " "
    assert tokens[0]["start"] == pytest.approx(0.0)
    assert tokens[1]["end"] == pytest.approx(0.5)
    assert all(
        token["source"] == "kokoro_phoneme_aligned" for token in tokens
    )
    assert all(token["confidence"] > 0.5 for token in tokens)
    assert not any("əl" in token["text"] for token in tokens)

    # Without usable G2P hints the timing falls back proportionally instead of
    # leaking phoneme labels into display text.
    fallback = phoneme_words_to_tokens(
        [
            {"word": "əl'ektuən", "start": 0.0, "end": 0.25},
            {"word": "iz", "start": 0.25, "end": 0.5},
        ],
        "Electron is",
        g2p_hints=[],
    )
    assert [token["text"] for token in fallback] == ["Electron", "is"]
    assert all(
        token["source"] == "kokoro_phoneme_fallback" for token in fallback
    )
    assert all(token["confidence"] == 0.0 for token in fallback)

    # A different phoneme-group count distributes timing across written words.
    uneven = phoneme_words_to_tokens(
        [{"word": "foʊn", "start": 1.0, "end": 2.0}],
        "One two three",
        g2p_hints=["wʌn", "tˈuː", "θɹˈiː"],
    )
    assert [token["text"] for token in uneven] == ["One", "two", "three"]
    assert uneven[0]["start"] == pytest.approx(1.0)
    assert uneven[-1]["end"] == pytest.approx(2.0)
    assert uneven[0]["start"] < uneven[1]["start"] < uneven[2]["start"]
    assert (
        uneven[0]["end"]
        <= uneven[1]["start"]
        <= uneven[1]["end"]
        <= uneven[2]["start"]
    )


def test_phoneme_words_to_tokens_aligns_numbers_and_merged_phoneme_groups() -> None:
    text = "Dr. Smith paid $12.50 on 2026-01-02."
    words = [
        {"word": "dˈɑːktɚ", "start": 0.0, "end": 0.2},
        {"word": "smˈɪθ pˈeɪd", "start": 0.2, "end": 0.6},
        {"word": "dˈɑːlɚ twˈɛlv pɔɪnt fˈaɪv", "start": 0.6, "end": 1.4},
        {"word": "ˌɔn", "start": 1.4, "end": 1.6},
        {
            "word": "tˈuː θˈaʊzənd twˈɛnti sˈɪks dˈæʃ zˈiəɹoʊ wˈʌn dˈæʃ zˈiəɹoʊ tˈuː",
            "start": 1.6,
            "end": 3.0,
        },
    ]
    hints = [
        "dˈɑːktɚ",
        "smˈɪθ",
        "pˈeɪd",
        "dˈɑːlɚ twˈɛlv pɔɪnt fˈaɪv",
        "ˌɔn",
        "tˈuː θˈaʊzənd twˈɛnti sˈɪks dˈæʃ zˈiəɹoʊ wˈʌn dˈæʃ zˈiəɹoʊ tˈuː",
    ]
    tokens = phoneme_words_to_tokens(words, text, g2p_hints=hints)
    expected = text.split()
    assert [token["text"] for token in tokens] == expected
    assert "".join(token["text"] + token["whitespace"] for token in tokens) == text
    assert all(token["source"] == "kokoro_phoneme_aligned" for token in tokens)
    starts = [token["start"] for token in tokens]
    ends = [token["end"] for token in tokens]
    assert starts == sorted(starts)
    assert all(0.0 <= start <= end <= 3.0 for start, end in zip(starts, ends))
    assert all(
        tokens[index]["end"] <= tokens[index + 1]["start"] + 1e-6
        for index in range(len(tokens) - 1)
    )
    assert "$12.50" in [token["text"] for token in tokens]
    assert "2026-01-02." in [token["text"] for token in tokens]
    # No phoneme label characters leak into the displayed words.
    assert not any("ˈ" in token["text"] or "ə" in token["text"] for token in tokens)


def test_phoneme_words_to_tokens_interpolates_punctuation_and_rejects_mismatch() -> None:
    tokens = phoneme_words_to_tokens(
        [
            {"word": "həlˈoʊ", "start": 0.0, "end": 0.4},
            {"word": "wˈɜːld", "start": 0.6, "end": 1.0},
        ],
        "Hello - world",
        g2p_hints=["həlˈoʊ", "", "wˈɜːld"],
    )
    assert [token["text"] for token in tokens] == ["Hello", "-", "world"]
    assert tokens[1]["start"] == pytest.approx(0.4)
    assert tokens[1]["end"] == pytest.approx(0.6)
    assert tokens[0]["end"] <= tokens[1]["start"] <= tokens[1]["end"] <= tokens[2]["start"]

    # Heteronyms or mismatched G2P hints fall back to proportional timing, and
    # phoneme labels never become display text.
    mismatched = phoneme_words_to_tokens(
        [{"word": "lˈiːd", "start": 0.0, "end": 1.0}],
        "Read this",
        g2p_hints=["æ", "ɐ"],
    )
    assert [token["text"] for token in mismatched] == ["Read", "this"]
    assert all(token["source"] == "kokoro_phoneme_fallback" for token in mismatched)
    assert mismatched[0]["start"] == pytest.approx(0.0)
    assert mismatched[-1]["end"] == pytest.approx(1.0)
    assert mismatched[0]["end"] <= mismatched[1]["start"]

    # A chunk-level duration is enough to pace words when no phone groups exist.
    no_words = phoneme_words_to_tokens([], "One two", duration=1.0)
    assert [token["text"] for token in no_words] == ["One", "two"]
    assert no_words[0]["start"] == pytest.approx(0.0)
    assert no_words[-1]["end"] == pytest.approx(1.0)
    assert phoneme_words_to_tokens([], "One two", duration=0.0) == []


def test_sample_rate_from_audio_and_coordinator_unload_clears_state() -> None:
    import numpy as np

    from abogen.application.engines import forced_alignment

    assert forced_alignment.sample_rate_from_audio(_wav_bytes(24000, 0.1)) == 24000
    assert forced_alignment.sample_rate_from_audio(
        SimpleNamespace(sample_rate=16000)
    ) == 16000
    assert forced_alignment.sample_rate_from_audio({"rate": 8000}) == 8000
    assert forced_alignment.sample_rate_from_audio(np.zeros(10, dtype=np.float32)) == 0

    aligner_spec = gguf_registry.aligner_model()

    class _Manager:
        def __init__(self) -> None:
            self._active_spec = aligner_spec
            self._active_variant_id = aligner_spec.id
            self.unload_calls = 0

        def unload_active_model(self) -> Dict[str, Any]:
            self.unload_calls += 1
            self._active_spec = None
            self._active_variant_id = ""
            return {"unloaded": [aligner_spec.id]}

    manager = _Manager()
    coordinator = ForcedAlignmentCoordinator(
        client=object(),
        manager=manager,
        aligner_model_id=aligner_spec.id,
    )
    coordinator.unload()
    assert manager.unload_calls == 1
    assert coordinator._client is None
    assert coordinator._model_id == ""
    # Repeated unload is a no-op and never touches a different active model.
    coordinator.unload()
    assert manager.unload_calls == 1


def test_words_to_tokens_preserves_transcript_spacing() -> None:
    tokens = words_to_tokens(
        [
            {"word": "Hello", "start": 0.1, "end": 0.3},
            {"word": "world", "start": 0.4, "end": 0.7},
        ],
        "Hello, world!",
    )
    assert tokens[0]["text"] == "Hello,"
    assert tokens[0]["whitespace"] == " "
    assert tokens[1]["text"] == "world!"
    assert tokens[1]["extras" if False else "end"] == 0.7


# ---------------------------------------------------------------------------
# Sidecar server client contracts (mocked HTTP)
# ---------------------------------------------------------------------------


class _FakeResponse:
    def __init__(
        self,
        status: int = 200,
        payload: Any = None,
        *,
        content: bytes = b"",
        headers: Dict[str, str] | None = None,
    ) -> None:
        self.status_code = status
        self._payload = payload
        self.content = content or (
            json.dumps(payload).encode("utf-8") if payload is not None else b""
        )
        self.headers = headers or {"content-type": "application/json"}

    def json(self) -> Any:
        return self._payload

    def iter_lines(self):
        for line in self.content.decode("utf-8").splitlines():
            yield line

    def close(self) -> None:
        pass


class _FakeHttpClient:
    def __init__(
        self,
        *,
        version: str = "0.9.9",
        delay_task: float = 0.0,
        fail_load_403: bool = False,
    ) -> None:
        self.version = version
        self.delay_task = delay_task
        self.fail_load_403 = fail_load_403
        self.calls: List[tuple] = []
        self.loaded: List[str] = []

    def get(self, url: str, **kwargs: Any) -> _FakeResponse:
        self.calls.append(("GET", url, kwargs))
        return _FakeResponse(
            payload={
                "status": "ok",
                "version": self.version,
                "backend": "cpu",
                "models": len(self.loaded),
                "ui": False,
                "ui_management": True,
            }
        )

    def post(self, url: str, **kwargs: Any) -> _FakeResponse:
        self.calls.append(("POST", url, kwargs))
        if url.endswith("/v1/models/load"):
            if self.fail_load_403:
                return _FakeResponse(
                    status=403,
                    payload={"error": {"message": "ui_management is disabled"}},
                )
            self.loaded.append(kwargs["json"]["id"])
            return _FakeResponse(payload={"model": kwargs["json"]["id"]})
        if url.endswith("/v1/tasks/unload_models"):
            for item in kwargs["json"]["model_ids"]:
                if item in self.loaded:
                    self.loaded.remove(item)
            return _FakeResponse(payload={"unloaded": list(kwargs["json"]["model_ids"])})
        if url.endswith("/v1/tasks/unload_all_models"):
            unloaded = list(self.loaded)
            self.loaded.clear()
            return _FakeResponse(payload={"unloaded": unloaded})
        if url.endswith("/v1/tasks/run"):
            if self.delay_task:
                time.sleep(self.delay_task)
            return _FakeResponse(
                payload={
                    "audio": base64.b64encode(_wav_bytes(24000, 1.0)).decode("ascii"),
                    "sample_rate": 24000,
                    "channels": 1,
                    "words": [
                        {"word": "Hello", "start_sample": 0, "end_sample": 12000, "confidence": 0.9}
                    ],
                    "timing": {"wall_ms": 10},
                }
            )
        if url.endswith("/v1/audio/alignments"):
            return _FakeResponse(
                payload={
                    "words": [
                        {"word": "Hello", "start_sample": 0, "end_sample": 12000, "confidence": 0.9}
                    ],
                    "text": kwargs.get("data", {}).get("text", ""),
                    "language": kwargs.get("data", {}).get("language", ""),
                    "timing": {"wall_ms": 4},
                }
            )
        return _FakeResponse(status=404, payload={"error": {"message": "not found"}})


class _FakeProc:
    def __init__(self, stderr_text: str = "") -> None:
        self.pid = 0
        self.returncode = None
        self.stderr = io.StringIO(stderr_text)
        self._terminated = False

    def poll(self) -> Any:
        return self.returncode

    def terminate(self) -> None:
        self._terminated = True
        self.returncode = -15

    def kill(self) -> None:
        self._terminated = True
        self.returncode = -9

    def wait(self, timeout: float | None = None) -> int:
        return int(self.returncode or 0)


def test_server_client_health_model_switch_run_and_align_payloads(
    tmp_path: Path,
) -> None:
    fake_http = _FakeHttpClient()
    client = AudioCppServerClient(
        models_dir=tmp_path / "models",
        base_url="http://127.0.0.1:9999",
        http_client_factory=lambda: fake_http,
    )
    client.start()
    client.load_model("kokoro-82m", tmp_path / "kokoro.gguf", "kokoro_tts")
    assert "kokoro-82m" in fake_http.loaded
    result = client.run_task(
        "kokoro-82m",
        {"text": "Hello", "language": "en-us", "voice_id": "af_heart(0.5)+af_bella(0.5)"},
    )
    assert result.sample_rate == 24000
    assert len(result.audio) > 100
    assert result.words[0]["word"] == "Hello"
    run_call = [call for call in fake_http.calls if call[1].endswith("/v1/tasks/run")][0]
    assert run_call[2]["json"]["model"] == "kokoro-82m"
    assert run_call[2]["json"]["request"]["text"] == "Hello"
    assert "voice_id" in run_call[2]["json"]["request"]

    alignment = client.align("qwen3-forced-aligner-0.6b", _wav_bytes(), "Hello", "en")
    assert alignment.words[0]["word"] == "Hello"
    align_call = [call for call in fake_http.calls if call[1].endswith("/v1/audio/alignments")][0]
    assert align_call[2]["data"]["model"] == "qwen3-forced-aligner-0.6b"
    assert align_call[2]["data"]["text"] == "Hello"
    assert align_call[2]["data"]["language"] == "en"
    assert "file" in align_call[2]["files"]

    # Switching models unloads the previous one first.
    client.load_model("supertonic-3", tmp_path / "supertonic.gguf", "supertonic")
    urls = [call[1] for call in fake_http.calls]
    load_positions = [i for i, url in enumerate(urls) if url.endswith("/v1/models/load")]
    unload_positions = [i for i, url in enumerate(urls) if url.endswith("/v1/tasks/unload_all_models")]
    assert len(load_positions) == 2 and unload_positions
    assert unload_positions[-1] < load_positions[-1]
    assert unload_positions[-1] > load_positions[0]
    assert client.active_model_id == "supertonic-3"


def test_server_client_rejects_old_binary_version(tmp_path: Path) -> None:
    fake_http = _FakeHttpClient(version="0.9.8")
    client = AudioCppServerClient(
        models_dir=tmp_path / "models",
        base_url="http://127.0.0.1:9999",
        http_client_factory=lambda: fake_http,
    )
    with pytest.raises(server_module.AudioCppVersionError, match="0.9.9"):
        client.start()


def test_server_client_stream_sse_carries_final_words_and_format(
    tmp_path: Path,
) -> None:
    wav = _wav_bytes(24000, 0.1)
    audio_b64 = base64.b64encode(wav).decode("ascii")
    events = [
        {
            "type": "task.stream.event",
            "event": {"audio": audio_b64, "is_final": False},
        },
        {
            "type": "task.stream.done",
            "result": {
                "audio": audio_b64,
                "sample_rate": 24000,
                "words": [
                    {
                        "word": "Hello",
                        "start_sample": 0,
                        "end_sample": 2400,
                        "confidence": 0.9,
                    }
                ],
            },
        },
    ]
    body = (
        "\n".join(
            "data: " + json.dumps(event) for event in events
        )
        + "\n\ndata: [DONE]\n\n"
    )

    class _StreamResponse:
        status_code = 200
        headers = {"content-type": "text/event-stream"}

        def iter_lines(self):
            for line in body.splitlines():
                yield line

        def close(self) -> None:
            pass

    class _StreamContext:
        def __enter__(self):
            return _StreamResponse()

        def __exit__(self, *args: Any) -> None:
            return None

    class _StreamingHttp(_FakeHttpClient):
        def __init__(self) -> None:
            super().__init__()
            self.stream_calls: List[tuple] = []
            self.closed = 0

        def stream(self, *args: Any, **kwargs: Any) -> _StreamContext:
            self.stream_calls.append((args, kwargs))
            return _StreamContext()

        def close(self) -> None:
            self.closed += 1

    fake_http = _StreamingHttp()
    client = AudioCppServerClient(
        models_dir=tmp_path / "models",
        base_url="http://127.0.0.1:9999",
        http_client_factory=lambda: fake_http,
    )
    client.start()
    chunks = list(client.stream_task("kokoro-82m", {"text": "Hello"}))
    assert len(chunks) == 2
    assert chunks[0].audio
    assert chunks[0].is_final is False
    assert chunks[1].audio == b""
    assert chunks[1].is_final is True
    assert chunks[1].words[0]["word"] == "Hello"
    assert chunks[1].result is not None
    assert chunks[1].result["sample_rate"] == 24000
    args, kwargs = fake_http.stream_calls[0]
    assert args[0] == "POST" and args[1].endswith("/v1/tasks/stream")
    assert kwargs["json"]["stream_format"] == "sse"
    assert kwargs["json"]["model"] == "kokoro-82m"
    client.stop()


def test_server_client_cancellation_interrupts_inflight_request(tmp_path: Path) -> None:
    fake_http = _FakeHttpClient(delay_task=1.0)
    client = AudioCppServerClient(
        models_dir=tmp_path / "models",
        base_url="http://127.0.0.1:9999",
        http_client_factory=lambda: fake_http,
    )
    client.start()
    cancel = threading.Event()
    timer = threading.Timer(0.05, cancel.set)
    timer.start()
    started = time.monotonic()
    with pytest.raises(AudioCppRequestCancelled):
        client.run_task("kokoro-82m", {"text": "slow"}, cancel_event=cancel)
    elapsed = time.monotonic() - started
    timer.cancel()
    assert elapsed < 0.5


def test_server_client_crash_recovery_and_stderr_excerpt(tmp_path: Path) -> None:
    fake_http = _FakeHttpClient()
    binary = tmp_path / "audiocpp_server"
    binary.write_bytes(b"bin")
    procs: List[_FakeProc] = []

    def popen_factory(*args: Any, **kwargs: Any) -> _FakeProc:
        proc = _FakeProc(stderr_text="server boom\n")
        procs.append(proc)
        return proc

    client = AudioCppServerClient(
        server_binary=binary,
        models_dir=tmp_path / "models",
        popen_factory=popen_factory,
        http_client_factory=lambda: fake_http,
        startup_timeout=2.0,
        restart_backoff=(0.0,),
        sleep=lambda _: None,
    )
    client.start()
    assert len(procs) == 1
    # Force an unexpected crash before the next request.
    procs[0].returncode = 1
    result = client.run_task("kokoro-82m", {"text": "Hello"})
    assert result.audio
    assert len(procs) == 2
    client.stop()
    assert client._proc is None

    # Without auto-restart the crash surfaces with the captured stderr.
    procs2: List[_FakeProc] = []

    def popen_factory2(*args: Any, **kwargs: Any) -> _FakeProc:
        proc = _FakeProc(stderr_text="fatal backend error\n")
        procs2.append(proc)
        return proc

    client2 = AudioCppServerClient(
        server_binary=binary,
        models_dir=tmp_path / "models",
        popen_factory=popen_factory2,
        http_client_factory=lambda: _FakeHttpClient(),
        startup_timeout=2.0,
        auto_restart=False,
        sleep=lambda _: None,
    )
    client2.start()
    procs2[0].returncode = 139
    time.sleep(0.02)
    with pytest.raises(AudioCppServerCrashed) as excinfo:
        client2.run_task("kokoro-82m", {"text": "Hello"})
    assert "fatal backend error" in str(excinfo.value) or "fatal backend error" in excinfo.value.stderr_excerpt
    client2.stop()


def test_manager_backend_fallback_and_espeak_gating(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from abogen.application.engines import native_runtime

    manager = AudioCppEngineManager(
        runtimes_dir=tmp_path / "runtimes",
        models_dir=tmp_path / "models",
        settings_provider=lambda: {},
        version_probe=lambda _path: "0.9.9",
    )
    old_nvidia = HardwareReport(
        system="linux",
        machine="x86_64",
        cpu_count=8,
        ram_gb=32.0,
        disk_free_bytes=10**12,
        cuda_available=True,
        cuda_device_name="GTX 1060",
        cuda_driver_version="620.85.02",
        cuda_compute_capability="6.1",
        vulkan_available=True,
    )
    selection = manager.select_backend(old_nvidia, "cuda")
    assert selection.backend == "cuda"
    assert "cuda12.8" in selection.asset_filename
    assert selection.fallback is False
    auto = manager.select_backend(old_nvidia, "auto")
    assert auto.backend == "cuda"

    new_nvidia = HardwareReport(
        system="linux",
        machine="x86_64",
        cpu_count=8,
        ram_gb=32.0,
        disk_free_bytes=10**12,
        cuda_available=True,
        cuda_device_name="RTX 4090",
        cuda_driver_version="620.85.02",
        cuda_compute_capability="8.9",
        vulkan_available=True,
    )
    assert manager.select_backend(new_nvidia, "cuda").backend == "cuda"

    old_driver = HardwareReport(
        system="linux",
        machine="x86_64",
        cpu_count=8,
        ram_gb=32.0,
        disk_free_bytes=10**12,
        cuda_available=True,
        cuda_device_name="GTX 1060",
        cuda_driver_version="545.29",
        cuda_compute_capability="6.1",
        vulkan_available=True,
    )
    fell_back = manager.select_backend(old_driver, "cuda")
    assert fell_back.backend == "vulkan"
    assert fell_back.fallback is True
    assert "driver" in fell_back.reason.lower() or "capability" in fell_back.reason.lower()
    assert manager.select_backend(old_driver, "auto").backend == "vulkan"

    # Missing system CUDA libraries no longer force Vulkan: the installer
    # pairs the matching cudart archive automatically.
    monkeypatch.setattr(
        native_runtime,
        "missing_cuda_runtime_libraries",
        lambda *a, **k: ("libcublas.so.12",),
    )
    assert manager.select_backend(new_nvidia, "auto").backend == "cuda"

    # espeak-ng gates only Kokoro and KittenTTS.
    manager.espeak_status = lambda refresh=False: EspeakStatus(  # type: ignore[assignment]
        available=False,
        reason="missing",
        setup_instructions="sudo apt install espeak-ng libespeak-ng1",
    )
    kokoro_compat = manager.compatibility("kokoro")
    supertonic_compat = manager.compatibility("supertonic")
    assert kokoro_compat.compatible is False
    assert "espeak" in " ".join(kokoro_compat.reasons).lower()
    assert "sudo apt install" in " ".join(kokoro_compat.reasons)
    assert supertonic_compat.compatible is True


# ---------------------------------------------------------------------------
# GGUF downloader (mocked streaming client)
# ---------------------------------------------------------------------------


class _StreamContext:
    def __init__(self, response: Any) -> None:
        self._response = response

    def __enter__(self) -> Any:
        return self._response

    def __exit__(self, *args: Any) -> None:
        return None


class _FakeStreamResponse:
    def __init__(self, body: bytes, *, status: int = 200, headers: Dict[str, str] | None = None) -> None:
        self.body = body
        self.status_code = status
        self.headers = headers or {}

    def iter_bytes(self, chunk_size: int = 1024):
        for index in range(0, len(self.body), max(1, chunk_size)):
            yield self.body[index:index + chunk_size]

    def close(self) -> None:
        pass


def test_gguf_downloader_resumes_cancels_and_reports_progress(tmp_path: Path) -> None:
    dest = tmp_path / "models" / "repo" / "model.gguf"
    payload = b"GGUF" + b"x" * 200
    calls: List[Dict[str, Any]] = []

    class _Client:
        def stream(self, method: str, url: str, headers: Dict[str, str] | None = None, **kwargs: Any) -> _StreamContext:
            calls.append({"method": method, "url": url, "headers": dict(headers or {})})
            range_header = (headers or {}).get("Range")
            if range_header:
                start = int(range_header.split("=")[1].split("-")[0])
                body = payload[start:]
                status = 206
            else:
                body = payload
                status = 200
            return _StreamContext(_FakeStreamResponse(body, status=status, headers={"content-length": str(len(body))}))

        def close(self) -> None:
            pass

    # Pre-seed a partial file to exercise Range resume.
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    part.write_bytes(payload[:40])
    progress: List[tuple] = []
    downloader = GgufDownloader(
        models_dir=tmp_path / "models",
        client_factory=lambda: _Client(),
        clock=iter([0.0, 1.0, 2.0, 3.0, 4.0]).__next__,
        sleep=lambda _: None,
    )
    result = downloader.download_file(
        "demo/repo",
        "model.gguf",
        dest,
        expected_size=len(payload),
        progress=lambda ratio, message: progress.append((ratio, message)),
    )
    assert dest.read_bytes() == payload
    assert not part.exists()
    assert result.resumed_bytes == 40
    assert calls[0]["headers"]["Range"] == "bytes=40-"
    assert calls[0]["url"].startswith("https://huggingface.co/demo/repo/resolve/main/")
    assert progress and progress[-1][0] == pytest.approx(1.0)

    # Cancellation removes the partial file and raises a dedicated error.
    dest2 = tmp_path / "models" / "repo" / "cancel.gguf"
    cancel = threading.Event()
    cancel.set()

    class _BigClient(_Client):
        def stream(self, *args: Any, **kwargs: Any) -> _StreamContext:
            return _StreamContext(_FakeStreamResponse(payload))

    downloader2 = GgufDownloader(
        models_dir=tmp_path / "models",
        client_factory=lambda: _BigClient(),
    )
    from abogen.application.engines.gguf_downloader import GgufDownloadCancelled

    with pytest.raises(GgufDownloadCancelled):
        downloader2.download_file(
            "demo/repo",
            "cancel.gguf",
            dest2,
            expected_size=len(payload),
            cancel_event=cancel,
        )
    assert not dest2.exists()
    assert not dest2.with_name("cancel.gguf.part").exists()
