"""Designed voice consistency, anchor locking and cloned voice editing.

Fake engines cover the deterministic contracts: seed reproducibility, anchor
locking and routing, the seed fallback and anchor upgrade, OmniVoice validation
and cloned voice analyze/process/replace.
One optional test speaks through a real installed engine twice and compares the
two recordings.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf
from fastapi import FastAPI
from fastapi.testclient import TestClient

from abogen.application import voice_design_service, voice_preview
from abogen.application.engines.model_store import ModelStore
from abogen.application.engines.selection import resolve_variant_for_voice
from abogen.application.voice_design_service import (
    lock_and_save_designed_voice,
    upgrade_designed_voice_anchor,
)
from abogen.domain.cloned_voices import (
    delete_cloned_voice,
    process_audio_bytes,
    save_cloned_voice,
)
from abogen.domain.designed_voices import (
    DesignedVoiceRecord,
    audit_designed_voice,
    delete_designed_voice,
    get_designed_voice,
    get_designed_voice_anchor_path,
    normalize_design_instruct,
    normalize_freeform_instruct,
    normalize_maya1_instruct,
    normalize_runtime_instruct,
    normalize_voxcpm2_instruct,
    resolve_designed_voices_path,
    save_designed_voice,
    validate_omnivoice_instruct,
)
from abogen.domain.engine_manifest import get_variant
from abogen.domain.enums import Language

REPO_ROOT = Path(__file__).resolve().parents[1]
_QWEN_DESIGN = "qwen3-tts-1.7b-voicedesign"
_QWEN_BASE = "qwen3-tts-1.7b-base"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _tone_wav(
    seconds: float = 5.0,
    *,
    sample_rate: int = 24000,
    leading: float = 0.0,
    trailing: float = 0.0,
    amplitude: float = 0.1,
) -> bytes:
    lead = np.zeros(int(leading * sample_rate), dtype=np.float32)
    body = (
        np.sin(2 * np.pi * 220 * np.arange(int(seconds * sample_rate)) / sample_rate)
        * amplitude
    ).astype(np.float32)
    tail = np.zeros(int(trailing * sample_rate), dtype=np.float32)
    buffer = io.BytesIO()
    sf.write(buffer, np.concatenate([lead, body, tail]), sample_rate, format="WAV")
    return buffer.getvalue()


_CACHE_ENV_VARS = (
    "ABOGEN_AUDIOCPP_MODELS_DIR",
    "ABOGEN_RUNTIMES_DIR",
)


def _isolate_model_caches(tmp_path: Path, monkeypatch) -> None:
    """Keep model discovery inside the test sandbox."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(tmp_path / "settings"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg_cache"))
    monkeypatch.setenv("ABOGEN_TEMP_DIR", str(tmp_path / "temp"))
    for name in _CACHE_ENV_VARS:
        monkeypatch.delenv(name, raising=False)

    from abogen.domain import model_paths

    root = str(tmp_path)
    for candidate in (model_paths.resolve_models_dir(), model_paths.resolve_runtimes_dir()):
        assert str(candidate).startswith(root), (
            f"model discovery escaped the test sandbox: {candidate}"
        )


@pytest.fixture
def model_store(tmp_path: Path, monkeypatch):
    import abogen.application.engines.model_store as store_module

    _isolate_model_caches(tmp_path, monkeypatch)
    store = ModelStore(models_dir=tmp_path / "models")
    assert store.list_records() == []
    monkeypatch.setattr(store_module, "_STORE", store)
    return store


def _install_variant(store: ModelStore, tmp_path: Path, variant_id: str) -> Path:
    from abogen.application.engines.model_store import InstallFile, InstallRecord, sha256_file

    pair = get_variant(variant_id)
    assert pair is not None
    engine, variant = pair
    from abogen.domain import gguf_registry

    spec = gguf_registry.get_model(variant_id)
    filename = Path(spec.filename).name if spec is not None else "model.gguf"
    path = tmp_path / "weights" / variant_id
    path.mkdir(parents=True, exist_ok=True)
    target = path / filename
    target.write_bytes(b"weights")
    record = InstallRecord(
        engine_id=engine.id,
        variant_id=variant.id,
        installed_path=str(path),
        installed_at=1.0,
        verified_at=1.0,
        size_on_disk=target.stat().st_size,
        files=[InstallFile(path=target.name, size=target.stat().st_size, sha256=sha256_file(target))],
        manifest_version=engine.version,
        folder_root=str(store.models_dir),
    )
    store._load_records()[variant.id] = record
    store._write_records()
    store.invalidate_variant(variant.id)
    return path


class _DeterministicPipeline:
    """Same seed, same PCM. A new instance simulates a fresh process."""

    def __init__(self) -> None:
        self.calls: list[dict] = []

    def __call__(self, text, voice=None, speed=1.0, split_pattern=None, **kwargs):
        self.calls.append({"text": text, "voice": voice, **kwargs})
        seed = int(kwargs.get("seed") or 0)
        rng = np.random.default_rng(seed)
        audio = ((rng.random(12000) - 0.5) * 0.4).astype(np.float32)
        return [SimpleNamespace(graphemes=text, sample_rate=24000, audio=audio)]

    def dispose(self) -> None:
        pass


def _preview_with_fake_pipeline(
    monkeypatch,
    model_store: ModelStore,
    tmp_path: Path,
    *,
    text: str,
    seed: int,
) -> tuple[bytes, _DeterministicPipeline]:
    _install_variant(model_store, tmp_path, "qwen3-tts-1.7b-customvoice")
    monkeypatch.setattr(voice_preview, "_runtime_installed", lambda provider: False)
    monkeypatch.setattr(voice_preview, "_select_device", lambda: "cpu")
    pipelines: list[_DeterministicPipeline] = []

    def _create(provider, **kwargs):
        pipeline = _DeterministicPipeline()
        pipelines.append(pipeline)
        return pipeline

    monkeypatch.setattr("abogen.tts_plugin.utils.create_pipeline", _create)
    wav = voice_preview.generate_preview_wav(
        text,
        "Vivian",
        Language.EN_US,
        use_gpu=False,
        tts_provider="qwen3_tts",
        seed=seed,
    )
    return wav, pipelines[-1]


# ---------------------------------------------------------------------------
# seed reproducibility
# ---------------------------------------------------------------------------


def test_same_seed_produces_identical_wav_bytes_across_restarts(
    model_store, tmp_path: Path, monkeypatch
) -> None:
    first, first_pipeline = _preview_with_fake_pipeline(
        monkeypatch, model_store, tmp_path, text="Repeatable line.", seed=4242
    )

    # Simulate a restart: both the pipeline cache and the WAV cache are gone.
    voice_preview.clear_preview_pipelines()
    voice_preview.clear_preview_cache()

    second, second_pipeline = _preview_with_fake_pipeline(
        monkeypatch, model_store, tmp_path, text="Repeatable line.", seed=4242
    )

    assert first_pipeline is not second_pipeline
    assert first == second
    assert first_pipeline.calls[0]["seed"] == 4242
    assert second_pipeline.calls[0]["seed"] == 4242


# ---------------------------------------------------------------------------
# anchor locking and routing
# ---------------------------------------------------------------------------


def test_locked_voice_generates_anchor_and_routes_to_cloning(
    model_store, tmp_path: Path, monkeypatch
) -> None:
    base_path = _install_variant(model_store, tmp_path, _QWEN_BASE)
    monkeypatch.setattr(
        voice_design_service,
        "resolve_variant_path",
        lambda engine_id, variant_id: base_path if variant_id == _QWEN_BASE else None,
    )

    generated: list[dict] = []
    wav = _tone_wav(6.0)

    def _fake_generate(**kwargs):
        generated.append(kwargs)
        return wav

    monkeypatch.setattr(
        "abogen.application.voice_preview.generate_preview_wav", _fake_generate
    )

    result = lock_and_save_designed_voice(
        engine_id="qwen3_tts",
        name="Anchored Studio Voice",
        instruct="Warm, steady narrator.",
        seed=1234,
        language_mode="en",
        variant_id=_QWEN_DESIGN,
        use_gpu=False,
    )
    voice = result["voice"]
    voice_id = voice["id"]
    try:
        assert result["anchor_upgrade_available"] is None
        assert voice["consistency_method"] == "anchor"
        assert voice["anchor_variant_id"] == _QWEN_BASE
        assert voice["has_anchor"] is True
        assert voice["anchor_audio_filename"]
        assert voice["anchor_transcript"]
        assert generated, "the anchor passage was synthesized"

        anchor_path = get_designed_voice_anchor_path(voice_id)
        assert anchor_path is not None and anchor_path.is_file()

        selection = resolve_variant_for_voice("qwen3_tts", f"design:{voice_id}")
        assert selection.capability == "voice_cloning"
        assert selection.variant.id == _QWEN_BASE
        assert selection.path == base_path.resolve()
    finally:
        delete_designed_voice(voice_id)


def test_missing_cloning_variant_falls_back_to_seed_then_upgrades(
    tmp_path: Path, monkeypatch
) -> None:
    installed: dict[str, str] = {}
    monkeypatch.setattr(
        voice_design_service,
        "resolve_variant_path",
        lambda engine_id, variant_id: installed.get(variant_id),
    )

    wav = _tone_wav(6.0)
    monkeypatch.setattr(
        "abogen.application.voice_preview.generate_preview_wav",
        lambda **kwargs: wav,
    )

    result = lock_and_save_designed_voice(
        engine_id="qwen3_tts",
        name="Seed Only Voice",
        instruct="Clear, measured documentary narrator.",
        seed=777,
        language_mode="en",
        variant_id=_QWEN_DESIGN,
        use_gpu=False,
    )
    voice = result["voice"]
    voice_id = voice["id"]
    try:
        assert voice["consistency_method"] == "seed"
        assert voice["has_anchor"] is False
        assert result["anchor_upgrade_available"]["variant_id"] == _QWEN_BASE

        # Install the cloning variant and upgrade the anchor in place.
        base_path = tmp_path / "weights" / _QWEN_BASE
        base_path.mkdir(parents=True, exist_ok=True)
        (base_path / "qwen3-tts-12hz-1.7b-base-q8_0_v2.gguf").write_bytes(b"weights")
        installed[_QWEN_BASE] = str(base_path)

        upgraded = upgrade_designed_voice_anchor(voice_id, use_gpu=False)
        upgraded_voice = upgraded["voice"]
        assert upgraded_voice["id"] == voice_id
        assert upgraded_voice["consistency_method"] == "anchor"
        assert upgraded_voice["has_anchor"] is True
        assert upgraded_voice["anchor_variant_id"] == _QWEN_BASE
    finally:
        delete_designed_voice(voice_id)


# ---------------------------------------------------------------------------
# OmniVoice validation and audit
# ---------------------------------------------------------------------------


def test_omnivoice_rejects_free_text_mixed_language_and_conflicts() -> None:
    with pytest.raises(ValueError):
        validate_omnivoice_instruct("a warm friendly narrator")
    with pytest.raises(ValueError):
        validate_omnivoice_instruct("female\uff0c\u7537")
    with pytest.raises(ValueError) as excinfo:
        validate_omnivoice_instruct("male, female")
    assert "gender" in str(excinfo.value).lower()

    assert validate_omnivoice_instruct("female, moderate pitch") == (
        "female, moderate pitch"
    )
    with pytest.raises(ValueError):
        save_designed_voice(
            provider_id="omnivoice",
            name="Invalid Legacy Prompt",
            instruct="male, female",
        )


def test_maya1_instruct_is_normalized_for_inline_description_tag(tmp_path: Path, monkeypatch) -> None:
    assert normalize_maya1_instruct("warm narrator") == "warm narrator."
    assert normalize_maya1_instruct('  <description="warm narrator">  ') == "warm narrator."
    assert normalize_maya1_instruct('A "deep"\nvoice,') == "A 'deep' voice."
    assert normalize_maya1_instruct("Calm voice.") == "Calm voice."
    assert normalize_design_instruct("maya1", "warm narrator") == "warm narrator."

    # VoxCPM2 wraps the style in parentheses at the start of the text; any
    # closing parenthesis inside the description would end that tag early.
    assert normalize_voxcpm2_instruct("(A warm (gentle)\nvoice)") == "A warm gentle voice"
    assert normalize_voxcpm2_instruct("warm) voice") == "warm voice"
    assert normalize_design_instruct("voxcpm2", "warm (steady) voice") == "warm steady voice"
    assert normalize_design_instruct("voxcpm", "(warm narrator)") == "warm narrator"

    # Other free-form design engines keep their wording but lose wrapper tags,
    # control markers and broken newlines.
    assert normalize_freeform_instruct('warm\n"steady" <|im_end|>') == 'warm "steady"'
    assert normalize_design_instruct("qwen3_tts", "warm\nnarrator") == "warm narrator"
    assert normalize_design_instruct("fireredtts3", "<description=\"warm voice\">") == "warm voice"
    # Runtime enum/style values must stay untouched.
    assert normalize_runtime_instruct("neutts", "happy") == "happy"
    assert normalize_runtime_instruct("qwen3_tts", "Very happy.\n") == "Very happy."

    monkeypatch.setenv("ABOGEN_DESIGNED_VOICES_PATH", str(tmp_path / "designed_voices.json"))
    record = save_designed_voice(
        provider_id="maya1",
        name="Warm Narrator",
        instruct="warm narrator",
    )
    assert record.instruct == "warm narrator."


def test_design_schema_carries_model_specific_examples_and_tag_hints() -> None:
    from abogen.domain import gguf_registry
    from abogen.domain.designed_voices import get_design_schema
    from abogen.domain.engine_manifest import get_engine, iter_variants

    schema = get_design_schema()
    engines = schema["engines"]
    for engine_id in (
        "qwen3_tts",
        "voxcpm",
        "breeze_tts_2",
        "omnivoice",
        "maya1",
        "firered_audio",
        "fireredtts3",
        "irodori_tts",
        "irodori_tts_v5",
        "ming3_tts",
        "moss_voicegen",
    ):
        entry = engines[engine_id]
        prompts = [preset["prompt"] for preset in entry["presets"]]
        assert len(prompts) >= 6, engine_id
        assert len(set(prompts)) == len(prompts), engine_id

    assert "female, young adult, moderate pitch, british accent" in {
        preset["prompt"] for preset in engines["omnivoice"]["presets"]
    }
    assert "Speak in a warm, intimate storytelling voice, unhurried." in {
        preset["prompt"] for preset in engines["ming3_tts"]["presets"]
    }
    for engine_id in ("maya1", "omnivoice", "breeze_tts_2", "irodori_tts", "irodori_tts_v5", "ming3_tts"):
        entry = engines[engine_id]
        assert entry["sample_presets"], f"{engine_id} has model-specific sample lines"
        assert entry["tag_hint"], f"{engine_id} names its inline tags"
    maya_prompts = [item["prompt"] for item in engines["maya1"]["presets"]]
    assert all("ai_machine_voice" not in prompt for prompt in maya_prompts)
    assert any(
        prompt.startswith("Creative AI machine voice character.")
        for prompt in maya_prompts
    )
    maya_lines = [item["text"] for item in engines["maya1"]["sample_presets"]]
    assert any("<laugh>" in text for text in maya_lines)
    assert any("[laughter]" in item["text"] for item in engines["omnivoice"]["sample_presets"])
    assert any("[Sigh]" in item["text"] for item in engines["ming3_tts"]["sample_presets"])

    # Capability metadata follows the weights: clone-only checkpoints are not
    # offered in the Voice Designer, while documented inline tag support shows.
    assert gguf_registry.get_model("moss_voicegen_bf16_codec_f16_decode").task == "design"
    for variant_id in (
        "fireredtts3_base_orig",
        "fireredtts3_base_q8_0",
        "irodori_tts_500m_v3_q8_0",
        "irodori_tts_500m_v3_f16",
        "irodori_tts_v5_small_mf_q8_0",
        "irodori_tts_v5_small_mf_f16",
        "voxcpm2_vocalrender_pro",
    ):
        assert "voice_design" not in gguf_registry.get_model(variant_id).capabilities
    for engine_id in ("maya1", "breeze_tts_2", "omnivoice", "irodori_tts", "irodori_tts_v5", "ming3_tts"):
        engine = get_engine(engine_id)
        assert any(variant.supports_emotion_tags for variant in engine.variants), engine_id
    # MOSS-VoiceGenerator is design-only and must load with the design task.
    assert any(
        variant.family == "moss_voicegen"
        and gguf_registry.get_model(variant.id).task == "design"
        for _, variant in iter_variants()
    )


def test_voice_audit_flags_invalid_omnivoice_records(tmp_path: Path) -> None:
    invalid = DesignedVoiceRecord(
        id="legacy_narrator",
        provider_id="omnivoice",
        name="Legacy Narrator",
        instruct="male, female",
        language_mode="en",
        attributes={"gender": "female"},
    )

    audit = audit_designed_voice(invalid)
    assert audit["valid"] is False
    assert audit["issues"]
    assert audit["repaired_instruct"] == "male"
    assert audit["repaired_attributes"] == {"gender": "male"}

    free_text = DesignedVoiceRecord(
        id="legacy_prose",
        provider_id="omnivoice",
        name="Legacy Prose",
        instruct="soft warm storyteller",
        language_mode="en",
    )
    prose_audit = audit_designed_voice(free_text)
    assert prose_audit["valid"] is False
    assert "unsupported" in " ".join(prose_audit["issues"]).lower()



# ---------------------------------------------------------------------------
# cloned voice analyze, process and replace
# ---------------------------------------------------------------------------


def test_cloned_voice_analyze_process_and_replace_endpoints() -> None:
    from abogen.adapters.http.routers import voices as voices_router

    original = _tone_wav(6.0, leading=0.8, trailing=0.8)
    record = save_cloned_voice(
        name="Editable Narrator",
        audio_bytes=original,
        filename="reference.wav",
        consent_confirmed=True,
    )
    app = FastAPI()
    app.include_router(voices_router.router)
    try:
        with TestClient(app) as client:
            analyzed = client.post(
                "/api/voices/clones/analyze",
                files={"file": ("reference.wav", original, "audio/wav")},
            )
            assert analyzed.status_code == 200
            analysis = analyzed.json()
            assert analysis["duration_seconds"] == pytest.approx(7.6, abs=0.2)
            assert analysis["silence_leading_sec"] >= 0.5

            processed = client.post(
                "/api/voices/clones/process",
                files={"file": ("reference.wav", original, "audio/wav")},
                data={
                    "trim_start": "0",
                    "trim_end": "0",
                    "trim_silence": "true",
                    "normalize": "true",
                },
            )
            assert processed.status_code == 200
            body = processed.json()
            assert body["media_type"] == "audio/wav"
            import base64

            processed_wav = base64.b64decode(body["audio_base64"])
            processed_analysis = body["analysis"]
            assert processed_analysis["duration_seconds"] < analysis["duration_seconds"] - 0.5
            assert -26.0 < processed_analysis["rms_db"] < -14.0

            replacement = _tone_wav(5.0)
            replaced = client.put(
                f"/api/voices/clones/{record.id}/audio",
                files={"file": ("new.wav", replacement, "audio/wav")},
                data={"trim_start": "0", "trim_end": "0"},
            )
            assert replaced.status_code == 200
            updated = replaced.json()["voice"]
            assert updated["id"] == record.id
            assert updated["duration_seconds"] == pytest.approx(5.0, abs=0.2)
    finally:
        delete_cloned_voice(record.id)


def test_process_audio_bytes_trims_and_normalizes() -> None:
    original = _tone_wav(6.0, leading=0.8, trailing=0.8, amplitude=0.02)
    processed, analysis = process_audio_bytes(
        original,
        filename="reference.wav",
        trim_silence=True,
        normalize=True,
    )
    assert processed
    assert 6.0 < analysis["duration_seconds"] < 6.6
    assert analysis["silence_leading_sec"] < 0.5
    assert -22.0 < analysis["rms_db"] < -18.0


# ---------------------------------------------------------------------------
# optional real engine repeatability
# ---------------------------------------------------------------------------


def _real_engine_available() -> bool:
    if os.environ.get("ABOGEN_REAL_ENGINE_TESTS", "").strip().lower() not in {
        "1",
        "true",
        "yes",
    }:
        return False
    try:
        from abogen.application.engines.selection import (
            resolve_variant_for_capability,
        )

        selection = resolve_variant_for_capability("qwen3_tts", "voice_design")
        return selection.path.exists()
    except Exception:
        return False


_REAL_SCRIPT = """
import sys

from abogen.application.voice_preview import generate_preview_wav
from abogen.domain.enums import Language

out, voice, text, seed = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
data = generate_preview_wav(
    text,
    voice,
    Language.EN_US,
    tts_provider="qwen3_tts",
    use_gpu=True,
    seed=seed,
)
with open(out, "wb") as handle:
    handle.write(data)
"""


def _mfcc_vector(path: Path, n_mfcc: int = 13, n_mels: int = 26) -> np.ndarray:
    samples, sample_rate = sf.read(str(path), dtype="float32", always_2d=False)
    samples = np.asarray(samples, dtype=np.float32).reshape(-1)
    frame = 1024
    hop = 256
    if samples.size < frame:
        samples = np.pad(samples, (0, frame - samples.size))
    frames = np.lib.stride_tricks.sliding_window_view(samples, frame)[::hop]
    window = np.hanning(frame).astype(np.float32)
    spectrum = np.abs(np.fft.rfft(frames * window, axis=1)) ** 2

    def _hz_to_mel(value: float) -> float:
        return 2595.0 * np.log10(1.0 + value / 700.0)

    def _mel_to_hz(value: np.ndarray) -> np.ndarray:
        return 700.0 * (10.0 ** (value / 2595.0) - 1.0)

    mel_points = np.linspace(
        _hz_to_mel(0.0), _hz_to_mel(sample_rate / 2.0), n_mels + 2
    )
    hz_points = _mel_to_hz(mel_points)
    bins = np.floor((frame + 1) * hz_points / sample_rate).astype(int)
    filters = np.zeros((n_mels, spectrum.shape[1]), dtype=np.float32)
    for index in range(n_mels):
        left, center, right = bins[index], bins[index + 1], bins[index + 2]
        for position in range(left, center):
            if 0 <= position < filters.shape[1]:
                filters[index, position] = (position - left) / max(1, center - left)
        for position in range(center, right):
            if 0 <= position < filters.shape[1]:
                filters[index, position] = (right - position) / max(1, right - center)
    log_mel = np.log(filters @ spectrum.T + 1e-9)
    dct = np.cos(
        np.pi
        / n_mels
        * (np.arange(n_mels)[:, None] + 0.5)
        * np.arange(n_mfcc)[None, :]
    )
    mfcc = dct.T @ log_mel
    return mfcc.mean(axis=1)


def _cosine_similarity(left: np.ndarray, right: np.ndarray) -> float:
    denominator = float(np.linalg.norm(left) * np.linalg.norm(right))
    if denominator <= 1e-9:
        return 0.0
    return float(np.dot(left, right) / denominator)


@pytest.mark.skipif(
    not _real_engine_available(),
    reason="no real Qwen3-TTS design weights installed; set ABOGEN_REAL_ENGINE_TESTS=1",
)
def test_real_engine_repeats_a_locked_voice_across_processes(tmp_path: Path) -> None:
    record = save_designed_voice(
        provider_id="qwen3_tts",
        name="Real Repeat Voice",
        instruct="Warm, steady audiobook narrator with clear diction.",
        variant_id=_QWEN_DESIGN,
        seed=20261213,
        locked=True,
        consistency_method="seed",
    )
    voice = f"design:{record.id}"
    text = "The quiet valley held the last light of the evening."
    first = tmp_path / "first.wav"
    second = tmp_path / "second.wav"
    env = dict(os.environ)
    try:
        for target in (first, second):
            subprocess.run(
                [
                    sys.executable,
                    "-c",
                    _REAL_SCRIPT,
                    str(target),
                    voice,
                    text,
                    "20261213",
                ],
                cwd=str(REPO_ROOT),
                env=env,
                check=True,
                timeout=1800,
            )

        first_info = sf.info(str(first))
        second_info = sf.info(str(second))
        first_seconds = first_info.frames / float(first_info.samplerate)
        second_seconds = second_info.frames / float(second_info.samplerate)
        ratio = min(first_seconds, second_seconds) / max(first_seconds, second_seconds)
        assert ratio > 0.92

        similarity = _cosine_similarity(
            _mfcc_vector(first), _mfcc_vector(second)
        )
        assert similarity > 0.9
    finally:
        delete_designed_voice(record.id)


# ---------------------------------------------------------------------------
# saved designed voice generation (seed + anchor) across preview/worker paths
# ---------------------------------------------------------------------------
