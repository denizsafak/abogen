"""Regression tests for the audio.cpp runtime refactor."""

from __future__ import annotations

import io
import subprocess
import threading
import wave
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Mapping, Optional, Tuple
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from abogen.application import ephemeral_reader
from abogen.application.engines import audiocpp_manager as manager_mod
from abogen.application.engines import audiocpp_server as server_mod
from abogen.application.engines.audiocpp_server import (
    AudioCppAlignmentResult,
    AudioCppOutOfMemoryError,
    AudioCppServerClient,
    AudioCppServerCrashed,
    AudioCppServerError,
    AudioCppTaskResult,
    _is_oom_text,
)
from abogen.application.engines.forced_alignment import project_tokens_to_display_text
from abogen.domain import gguf_registry
from abogen.domain.audio_helpers import build_ffmpeg_command
from abogen.domain.audio_sink import open_audio_sink
from abogen.domain.enums import Language
from abogen.domain.japanese_g2p import japanese_text_to_kokoro_phonemes
from abogen.domain.voice_mixer import coerce_legacy_mix_expression, serialize_mix_expression
from abogen.domain.voice_utils import formula_from_kokoro_entry
from abogen.domain.word_timestamps import attach_words_to_cues
from abogen.tts_plugin.audiocpp_engine import (
    AudioCppEngine,
    audiocpp_language_for,
    create_engine_from_config,
)
from abogen.tts_plugin.types import (
    AudioFormat,
    ParameterValues,
    SynthesisRequest,
    VoiceSelection,
)


def _wav_bytes(rate: int = 24000, seconds: float = 0.6) -> bytes:
    frames = max(1, int(rate * seconds))
    pcm = (np.sin(np.linspace(0, 80, frames)) * 6000).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(pcm.tobytes())
    return buf.getvalue()


class _FakeClient:
    def __init__(self, *, rate: int = 24000, seconds: float = 0.6) -> None:
        self.rate = rate
        self.seconds = seconds
        self.run_calls: List[Tuple[str, Dict[str, Any]]] = []
        self.align_calls: List[Tuple[str, Dict[str, Any]]] = []
        self.fail_fn: Optional[Any] = None

    def run_task(
        self, model_id: str, request: Dict[str, Any], *, cancel_event: Any = None
    ) -> AudioCppTaskResult:
        del cancel_event
        self.run_calls.append((model_id, dict(request)))
        if self.fail_fn is not None:
            self.fail_fn(model_id, request, len(self.run_calls))
        return AudioCppTaskResult(
            audio=_wav_bytes(self.rate, self.seconds),
            sample_rate=self.rate,
            text=str(request.get("text") or ""),
            words=[],
            raw={"ok": True},
        )

    def align(
        self,
        model_id: str,
        audio_bytes: bytes,
        text: str,
        language: str = "en",
        *,
        cancel_event: Any = None,
    ) -> Dict[str, Any]:
        del audio_bytes, language, cancel_event
        self.align_calls.append((model_id, {"text": text}))
        tokens = text.split()
        step = self.seconds / max(1, len(tokens))
        return AudioCppAlignmentResult(
            words=[
                {"text": word, "start": i * step, "end": (i + 1) * step}
                for i, word in enumerate(tokens)
            ]
        )


class _FakeManager:
    def __init__(self, client: _FakeClient) -> None:
        self.client = client
        self.prepare_calls: List[Dict[str, Any]] = []

    def prepare_model(
        self,
        engine_id: str,
        variant_id: str = "",
        *,
        mode: str = "offline",
        path: Any = None,
        device: str = "",
        low_memory: bool = False,
        load_options: Optional[Mapping[str, Any]] = None,
        session_options: Optional[Mapping[str, Any]] = None,
        cancel_event: Any = None,
        **_extra: Any,
    ) -> Tuple[_FakeClient, str, Path, gguf_registry.GgufModelSpec]:
        del cancel_event, _extra
        self.prepare_calls.append(
            {
                "engine_id": engine_id,
                "variant_id": variant_id,
                "mode": mode,
                "path": path,
                "device": device,
                "low_memory": low_memory,
                "load_options": dict(load_options or {}),
                "session_options": dict(session_options or {}),
            }
        )
        spec = gguf_registry.get_model(variant_id) or gguf_registry.default_model_for_engine(
            engine_id
        )
        assert spec is not None
        return self.client, f"{engine_id}:{spec.id}", Path("/tmp/fake.gguf"), spec

    def japanese_status(self, **kwargs: Any) -> Dict[str, Any]:
        del kwargs
        return {"backend": "native-mecab"}


def _request(text: str, *, voice: str = "default", params: Optional[Dict[str, Any]] = None) -> SynthesisRequest:
    values: Dict[str, Any] = {"speed": 1.0, "language": "en-US"}
    values.update(params or {})
    return SynthesisRequest(
        text=text,
        voice=VoiceSelection(source="builtin", key=voice),
        parameters=ParameterValues(values=values),
        format=AudioFormat(mime="audio/wav", extension="wav"),
    )


# ---------------------------------------------------------------------------
# 1. FFmpeg muxer flags & sink error reporting
# ---------------------------------------------------------------------------


def test_build_ffmpeg_command_uses_explicit_muxers_for_part_paths(tmp_path: Path) -> None:
    def _output_muxer(cmd: List[str]) -> str:
        c_idx = cmd.index("-c:a")
        after = cmd[c_idx:]
        return after[after.index("-f") + 1]

    part = tmp_path / "book.m4b.part"
    m4b_cmd = build_ffmpeg_command(part, "m4b", sample_rate=24000)
    assert _output_muxer(m4b_cmd) == "ipod"

    mp3_cmd = build_ffmpeg_command(tmp_path / "book.mp3.part", "mp3", sample_rate=24000)
    assert _output_muxer(mp3_cmd) == "mp3"

    opus_24 = build_ffmpeg_command(tmp_path / "book.opus.part", "opus", sample_rate=24000)
    assert _output_muxer(opus_24) == "opus"
    assert "-ar" not in opus_24[opus_24.index("-c:a") :]

    opus_44 = build_ffmpeg_command(tmp_path / "book.opus.part", "opus", sample_rate=44100)
    assert _output_muxer(opus_44) == "opus"
    after_codec = opus_44[opus_44.index("-c:a") :]
    assert after_codec[after_codec.index("-ar") + 1] == "48000"


def test_open_audio_sink_reports_ffmpeg_stderr_on_broken_pipe(tmp_path: Path) -> None:
    out = tmp_path / "broken.mp3"
    sink = open_audio_sink(
        out,
        "mp3",
        ffmpeg_cmd=["ffmpeg", "-y", "-f", "s16le", "-invalid_flag_for_test", "1", str(out)],
        sample_rate=24000,
    )
    with pytest.raises(RuntimeError, match="FFmpeg"):
        for _ in range(10):
            sink.write(np.zeros(48000, dtype=np.float32))
        sink.close()
    sink.abort()


# ---------------------------------------------------------------------------
# 2. Voice formula serialization & legacy coercion
# ---------------------------------------------------------------------------


def test_formula_from_kokoro_entry_and_legacy_mix_coercion() -> None:
    formula = formula_from_kokoro_entry({"voices": [("af_heart", 3), ("af_bella", 1)]})
    assert formula == "af_heart(0.750000)+af_bella(0.250000)"
    assert serialize_mix_expression(formula) == "af_heart(0.75)+af_bella(0.25)"

    assert coerce_legacy_mix_expression("af_heart*0.5 + af_bella*0.5") == "af_heart(0.5)+af_bella(0.5)"
    assert coerce_legacy_mix_expression("af_heart(0.5)+af_bella(0.5)") == "af_heart(0.5)+af_bella(0.5)"
    assert coerce_legacy_mix_expression("bad * * expr") == "bad * * expr"

    with pytest.raises(ValueError):
        serialize_mix_expression("af_heart*0.5+af_bella*0.5")


# ---------------------------------------------------------------------------
# 3. AudioCppEngine family rules, recovery & phased alignment
# ---------------------------------------------------------------------------


def test_engine_options_override_spec_defaults() -> None:
    client = _FakeClient()
    manager = _FakeManager(client)
    spec = gguf_registry.get_model("kokoro-82m")
    assert spec is not None
    engine = AudioCppEngine("kokoro", variant_id="kokoro-82m", manager=manager)
    session = engine.createSession()
    try:
        patched_spec = spec.__class__(
            **{**spec.__dict__, "default_request_options": {"speed": 0.75}}
        )
        merged_opts = session._options_payload(
            patched_spec,
            {"speed": 1.25},
            native_speed=1.25,
            include_speed=True,
        )
        assert merged_opts["speed"] == pytest.approx(1.25)
    finally:
        session.dispose()
        engine.dispose()


def test_engine_cosyvoice3_and_voxcpm2_and_vibevoice_payloads(tmp_path: Path) -> None:
    client = _FakeClient()
    manager = _FakeManager(client)
    wav = tmp_path / "ref.wav"
    wav.write_bytes(_wav_bytes(24000, 1.0))

    # CosyVoice 3: audio-only clone -> cross_lingual; with instruct -> instruct
    cosy = AudioCppEngine("cosyvoice", variant_id="cosyvoice3-0.5b", manager=manager)
    cosy_session = cosy.createSession()
    cosy_session.synthesize(
        _request("Hello.", params={"clone_audio_path": str(wav), "clone_transcript": "", "language": "en-US"})
    )
    assert client.run_calls[-1][1]["options"]["template_name"] == "cross_lingual"

    cosy_session.synthesize(
        _request(
            "Hello.",
            params={
                "clone_audio_path": str(wav),
                "clone_transcript": "",
                "instruct": "Speak warmly",
                "language": "en-US",
            },
        )
    )
    assert client.run_calls[-1][1]["options"]["template_name"] == "instruct"
    cosy_session.dispose()
    cosy.dispose()

    # VoxCPM 2: transcript clone -> ultimate_clone + prompt_text; instruct -> wire-only prefix
    vox = AudioCppEngine("voxcpm", variant_id="voxcpm-2-q8", manager=manager)
    vox_session = vox.createSession()
    vox_session.synthesize(
        _request(
            "Plain text.",
            params={"clone_audio_path": str(wav), "clone_transcript": "Ref words.", "language": "en-US"},
        )
    )
    vox_opts = client.run_calls[-1][1]["options"]
    assert vox_opts["ultimate_clone"] is True
    assert vox_opts["prompt_text"] == "Ref words."

    vox_res = vox_session.synthesize(
        _request("Clean display.", voice="design:__draft__", params={"instruct": "deep voice", "language": "en-US"})
    )
    assert client.run_calls[-1][1]["text"] == "(deep voice)Clean display."
    assert vox_res.segments[0].graphemes == "Clean display."
    vox_session.dispose()
    vox.dispose()

    # VibeVoice: wire prefix without mutating graphemes
    vibe_spec = gguf_registry.default_model_for_engine("vibevoice")
    if vibe_spec is not None:
        vibe = AudioCppEngine("vibevoice", variant_id=vibe_spec.id, manager=manager)
        vibe_session = vibe.createSession()
        vibe_res = vibe_session.synthesize(_request("Hello listener.", params={"language": "en-US"}))
        assert client.run_calls[-1][1]["text"].startswith("Speaker 1: ")
        assert vibe_res.segments[0].graphemes == "Hello listener."
        vibe_session.dispose()
        vibe.dispose()


def test_fireredtts3_language_mapping() -> None:
    assert audiocpp_language_for("fireredtts3", Language.EN_US) == "English"
    assert audiocpp_language_for("fireredtts3", "zh") == "Chinese"


def test_phased_alignment_loads_tts_and_aligner_once_for_multiple_chunks() -> None:
    client = _FakeClient()
    manager = _FakeManager(client)
    engine = AudioCppEngine("qwen3_tts", variant_id="qwen3-tts-1.7b-base", manager=manager)
    session = engine.createSession()
    try:
        res = session.synthesize(
            _request(
                "One two.\nThree four.\nFive six.",
                voice="default",
                params={"align_words": True, "split_pattern": "\n", "language": "en-US"},
            )
        )
        assert len(res.segments) == 3
        tts_prepares = [c for c in manager.prepare_calls if c["engine_id"] == "qwen3_tts"]
        align_prepares = [c for c in manager.prepare_calls if c["engine_id"] == "qwen3_forced_aligner"]
        assert len(tts_prepares) == 1
        assert len(align_prepares) == 1
        assert len(client.align_calls) == 3
    finally:
        session.dispose()
        engine.dispose()


def test_runaway_ar_retries_with_seed_then_splits_sentence() -> None:
    client = _FakeClient()
    manager = _FakeManager(client)
    seen_texts: List[str] = []

    def _fail_long(model_id: str, request: Dict[str, Any], count: int) -> None:
        del model_id, count
        text = str(request.get("text") or "")
        seen_texts.append(text)
        if len(text.split()) >= 6:
            raise AudioCppServerError("reached max_tokens limit during decode")

    client.fail_fn = _fail_long
    engine = AudioCppEngine("qwen3_tts", variant_id="qwen3-tts-1.7b-base", manager=manager)
    session = engine.createSession()
    try:
        res = session.synthesize(
            _request(
                "This sentence is long enough to split cleanly.",
                voice="default",
                params={"split_pattern": None, "language": "en-US"},
            )
        )
        assert len(res.data) > 0
        # 3 sampled attempts on the original text, then split halves.
        assert sum(1 for t in seen_texts if t == "This sentence is long enough to split cleanly.") == 3
        assert len(seen_texts) > 3
    finally:
        session.dispose()
        engine.dispose()


def test_oom_retries_with_mem_saver_session_option() -> None:
    client = _FakeClient()
    manager = _FakeManager(client)
    attempts = {"n": 0}

    def _fail_once(model_id: str, request: Dict[str, Any], count: int) -> None:
        del model_id, request, count
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise AudioCppOutOfMemoryError("CUDA out of memory")

    client.fail_fn = _fail_once
    engine = AudioCppEngine("qwen3_tts", variant_id="qwen3-tts-1.7b-base", manager=manager)
    session = engine.createSession()
    try:
        res = session.synthesize(_request("Retry with low mem.", voice="default", params={"language": "en-US"}))
        assert len(res.data) > 0
        assert attempts["n"] == 2
        assert len(manager.prepare_calls) == 2
        assert manager.prepare_calls[1]["low_memory"] is True
    finally:
        session.dispose()
        engine.dispose()


def test_create_engine_from_config_forwards_model_id() -> None:
    cfg = SimpleNamespace(model="kokoro-82m-multilingual-q8_0", variant_id="", device="cpu", language="en-US")
    engine = create_engine_from_config("kokoro", config=cfg)
    try:
        assert engine.variant_id == "kokoro-82m-multilingual-q8_0"
    finally:
        engine.dispose()


def test_engine_ensure_loaded_accepts_residency_positional_signature() -> None:
    client = _FakeClient()
    manager = _FakeManager(client)
    engine = AudioCppEngine("kokoro", variant_id="kokoro-82m", manager=manager)
    try:
        engine.ensure_loaded("kokoro-82m", Path(""), "tts")
        assert len(manager.prepare_calls) == 1
        assert manager.prepare_calls[0]["variant_id"] == "kokoro-82m"
        assert manager.prepare_calls[0]["path"] == engine.model_path
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# 4. AudioCppServerClient crash cap, reload & stderr/OOM helpers
# ---------------------------------------------------------------------------


def test_server_is_oom_and_backtrace_filter(tmp_path: Path) -> None:
    assert _is_oom_text("ggml_cuda_op: CUDA out of memory")
    assert _is_oom_text("failed to allocate buffer")
    assert not _is_oom_text("server ready")

    client = AudioCppServerClient(
        server_binary=tmp_path / "audiocpp_server",
        auto_restart=False,
        max_restarts=2,
    )
    client._record_stderr("error: real failure")
    client._record_stderr("    #0 0x7f1234 in ggml_foo ()")
    client._record_stderr("    #1 0x7f5678 in main ()")
    client._record_stderr("warning: final line")
    excerpt = client.stderr_excerpt()
    assert "error: real failure" in excerpt
    assert "warning: final line" in excerpt
    assert "#0 0x7f1234" not in excerpt


def test_server_max_restarts_enforced_and_reloads_active_model(tmp_path: Path) -> None:
    binary = tmp_path / "audiocpp_server"
    binary.write_bytes(b"")
    reloaded: List[str] = []
    client = AudioCppServerClient(
        server_binary=binary,
        auto_restart=True,
        max_restarts=2,
        restart_backoff=(0.0,),
    )
    client._sleep = lambda _s: None
    client._started = True
    client._active_model = "kokoro:kokoro-82m"
    client._registered_models["kokoro:kokoro-82m"] = {
        "id": "kokoro:kokoro-82m",
        "path": str(tmp_path / "kokoro.gguf"),
        "family": "kokoro_tts",
        "task": "tts",
        "mode": "offline",
    }

    def _fake_start(*, _reset_restarts: bool = True) -> AudioCppServerClient:
        if _reset_restarts:
            client._restart_attempts = 0
        client._started = True
        return client

    client.start = _fake_start  # type: ignore[method-assign]
    client.load_model = lambda model_id, *a, **kw: reloaded.append(model_id) or {"model": model_id}  # type: ignore[method-assign]

    # Crash #1: restarts and reloads previously active model.
    client._crashed = True
    client._recover_after_crash()
    assert client._restart_attempts == 1
    assert reloaded == ["kokoro:kokoro-82m"]

    # Crash #2: reaches max_restarts (2).
    client._crashed = True
    client._recover_after_crash()
    assert client._restart_attempts == 2

    # Crash #3: cap must halt further restarts.
    client._crashed = True
    with pytest.raises(AudioCppServerCrashed, match="crashed 3 times"):
        client._recover_after_crash()


def test_server_load_model_unloads_previous_before_fast_path(tmp_path: Path) -> None:
    client = AudioCppServerClient(server_binary=tmp_path / "audiocpp_server", auto_restart=False)
    client._ensure_ready = lambda: None  # type: ignore[method-assign]
    client._proc = SimpleNamespace(poll=lambda: None)  # type: ignore[assignment]
    entry = {
        "id": "m1",
        "path": str(tmp_path / "m1.gguf"),
        "family": "kokoro_tts",
        "task": "tts",
        "mode": "offline",
    }
    client._registered_models["m1"] = entry
    client._active_model = "m2"
    unloaded = {"called": 0}
    client.unload_all_models = lambda: unloaded.__setitem__("called", unloaded["called"] + 1)  # type: ignore[method-assign]

    result = client.load_model("m1", tmp_path / "m1.gguf", "kokoro_tts")
    assert unloaded["called"] == 1
    assert result["already_registered"] is True


def test_server_spawn_does_not_bind_pdeathsig_to_worker_thread(tmp_path: Path) -> None:
    captured_kwargs: Dict[str, Any] = {}

    def _fake_popen(cmd: List[str], **kwargs: Any) -> Any:
        del cmd
        captured_kwargs.update(kwargs)
        return SimpleNamespace(pid=12345, poll=lambda: None, stderr=None)

    binary = tmp_path / "audiocpp_server"
    binary.write_bytes(b"")
    client = AudioCppServerClient(
        server_binary=binary,
        auto_restart=False,
        popen_factory=_fake_popen,
    )
    client._spawn(tmp_path / "server.json", 18080)
    assert "preexec_fn" not in captured_kwargs


# ---------------------------------------------------------------------------
# 5. Manager backend override
# ---------------------------------------------------------------------------


def test_manager_explicit_cpu_overrides_installed_backend() -> None:
    mgr = manager_mod.AudioCppEngineManager()
    with (
        patch.object(mgr, "installed_backend", return_value="cuda"),
        patch.object(mgr, "requested_backend", return_value="auto"),
    ):
        assert mgr._effective_backend() == "cuda"
        assert mgr._effective_backend("cpu") == "cpu"
    with (
        patch.object(mgr, "installed_backend", return_value="cuda"),
        patch.object(mgr, "requested_backend", return_value="cpu"),
    ):
        assert mgr._effective_backend() == "cpu"


# ---------------------------------------------------------------------------
# 6. Forced alignment projection & ephemeral reader
# ---------------------------------------------------------------------------


def test_project_tokens_to_display_text_preserves_abbreviations_and_currency() -> None:
    timed = [
        {"text": "Doctor", "start": 0.0, "end": 0.4},
        {"text": "Smith", "start": 0.4, "end": 0.8},
        {"text": "said", "start": 0.8, "end": 1.1},
        {"text": "twelve", "start": 1.1, "end": 1.5},
        {"text": "dollars", "start": 1.5, "end": 2.0},
    ]
    projected = project_tokens_to_display_text(
        timed,
        "Dr. Smith said $12.50",
        total_duration=2.0,
    )
    assert [w["text"] for w in projected] == ["Dr.", "Smith", "said", "$12.50"]
    assert projected[0]["start"] == pytest.approx(0.0)
    assert projected[-1]["end"] == pytest.approx(2.0)
    for prev, cur in zip(projected, projected[1:]):
        assert cur["start"] >= prev["start"]
        assert cur["end"] >= cur["start"]


def test_ephemeral_reader_non_kokoro_skips_align_words_and_eviction_emits_pending() -> None:
    non_kokoro = SimpleNamespace(provider="qwen3_tts", voice_choice="default", lang_value="en-US", speed=1.0, steps=8, split_pattern=None)
    kokoro = SimpleNamespace(provider="kokoro", voice_choice="af_heart", lang_value="en-US", speed=1.0, steps=8, split_pattern=None)
    assert "align_words" not in ephemeral_reader._call_payload(non_kokoro, "Hello")
    assert ephemeral_reader._call_payload(kokoro, "Hello")["align_words"] is True

    events: List[Any] = []
    mgr = ephemeral_reader.EphemeralReaderManager(SimpleNamespace(publish=events.append))  # type: ignore[arg-type]
    sent0 = ephemeral_reader.EphemeralSentence(
        id=0, chapter_index=0, text="Old.", status="ready", audio_bytes=b"abc", duration=1.2, words=[{"text": "Old.", "start": 0.0, "end": 1.2}]
    )
    sent5 = ephemeral_reader.EphemeralSentence(
        id=5, chapter_index=0, text="Current.", status="ready", audio_bytes=b"xyz", duration=1.0, words=[{"text": "Current.", "start": 0.0, "end": 1.0}]
    )
    session = SimpleNamespace(
        session_id="s1",
        cursor_index=5,
        sentences=[sent0, sent5],
    )
    mgr._evict_outside_window_locked(session)  # type: ignore[arg-type]
    assert sent0.status == "pending"
    assert sent0.audio_bytes is None
    assert sent0.duration is None
    assert sent0.words is None
    assert any(ev.sentence_id == 0 and ev.status == "pending" for ev in events)


# ---------------------------------------------------------------------------
# 7. Japanese G2P preserves unknown tokens
# ---------------------------------------------------------------------------


def test_japanese_g2p_preserves_unknown_tokens() -> None:
    class _Node:
        def __init__(self, surface: str, is_unk: bool) -> None:
            self.surface = surface
            self.is_unk = is_unk
            self.pos = "名詞"
            self.pos1 = "名詞"
            self.feature = SimpleNamespace(pron=None, kana=None, pos1="名詞")

    class _Tagger:
        def __call__(self, _text: str) -> List[_Node]:
            return [_Node("カ", True), _Node("ABC", True)]

    out = japanese_text_to_kokoro_phonemes("カABC", tagger=_Tagger())
    assert out.strip() != ""
    assert "ABC" in out or "a" in out.lower()


# ---------------------------------------------------------------------------
# 8. Word timestamps never duplicate boundary words across adjacent cues
# ---------------------------------------------------------------------------


def test_attach_words_to_cues_assigns_boundary_word_once() -> None:
    cues = [
        {"start": 0.0, "end": 1.0, "text": "Hello"},
        {"start": 1.0, "end": 2.0, "text": "world"},
    ]
    words = [
        {"text": "Hello", "start": 0.0, "end": 0.8},
        {"text": "mid", "start": 0.9, "end": 1.1},
        {"text": "world", "start": 1.2, "end": 2.0},
    ]
    attached = attach_words_to_cues(cues, words)
    all_texts = [w["text"] for cue in attached for w in cue.get("words") or []]
    assert all_texts.count("mid") == 1
