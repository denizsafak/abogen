"""Tests for local voice cloning storage, audio validation, and permissions (B4)."""

from __future__ import annotations

import io
import stat

import numpy as np
import pytest
import soundfile as sf

from abogen.domain import cloned_voices


def _make_wav(duration_s: float, *, sr: int = 16000, amplitude: float = 0.25, pauses: bool = False) -> bytes:
    t = np.arange(int(duration_s * sr), dtype=np.float32) / float(sr)
    pcm = (amplitude * np.sin(2.0 * np.pi * 190.0 * t)).astype(np.float32)
    if pauses:
        # Simulate speech bursts with quiet pauses between words so the noise floor is clean
        gate = ((t % 0.6) < 0.35).astype(np.float32)
        pcm = pcm * gate
    buf = io.BytesIO()
    sf.write(buf, pcm, sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def test_save_trim_list_and_delete_cloned_voice(tmp_path) -> None:
    raw = _make_wav(8.0, sr=16000, amplitude=0.25, pauses=True)
    record = cloned_voices.save_cloned_voice(
        name="Warm Studio Voice",
        audio_bytes=raw,
        filename="sample.wav",
        transcript="This is a clean studio test clip.",
        trim_start=1.0,
        trim_end=6.0,
        consent_confirmed=True,
        base_dir=tmp_path,
    )
    assert record.sample_rate == cloned_voices.CLONE_SAMPLE_RATE
    assert 4.8 <= record.duration_seconds <= 5.2
    assert record.consent_confirmed is True
    assert record.noise_warning == ""

    meta_path = tmp_path / record.id / "meta.json"
    wav_path = tmp_path / record.id / "reference.wav"
    assert meta_path.is_file()
    assert wav_path.is_file()
    # Strictly private user permissions (0o600)
    assert (stat.S_IMODE(meta_path.stat().st_mode) & 0o077) == 0
    assert (stat.S_IMODE(wav_path.stat().st_mode) & 0o077) == 0

    listed = cloned_voices.list_cloned_voices(base_dir=tmp_path)
    assert [v.id for v in listed] == [record.id]

    resolved = cloned_voices.get_cloned_voice(f"clone:{record.id}", base_dir=tmp_path)
    assert resolved is not None
    assert resolved[1] == wav_path.resolve()

    assert cloned_voices.delete_cloned_voice(record.id, base_dir=tmp_path) is True
    assert cloned_voices.list_cloned_voices(base_dir=tmp_path) == []
    assert cloned_voices.delete_cloned_voice(record.id, base_dir=tmp_path) is False


def test_cloned_voice_requires_consent_and_duration_bounds(tmp_path) -> None:
    raw_ok = _make_wav(5.0)
    with pytest.raises(ValueError, match="consent"):
        cloned_voices.save_cloned_voice(
            name="No Consent",
            audio_bytes=raw_ok,
            filename="ok.wav",
            consent_confirmed=False,
            base_dir=tmp_path,
        )

    raw_short = _make_wav(1.2)
    with pytest.raises(ValueError, match="at least"):
        cloned_voices.save_cloned_voice(
            name="Too Short",
            audio_bytes=raw_short,
            filename="short.wav",
            consent_confirmed=True,
            base_dir=tmp_path,
        )

    raw_quiet = _make_wav(4.0, amplitude=0.0005)
    quiet_record = cloned_voices.save_cloned_voice(
        name="Very Quiet",
        audio_bytes=raw_quiet,
        filename="quiet.wav",
        consent_confirmed=True,
        base_dir=tmp_path,
    )
    assert quiet_record.noise_warning != ""


def test_update_cloned_voice_metadata(tmp_path) -> None:
    raw = _make_wav(5.0, pauses=True)
    record = cloned_voices.save_cloned_voice(
        name="Original Name",
        audio_bytes=raw,
        filename="orig.wav",
        transcript="Original text.",
        consent_confirmed=True,
        base_dir=tmp_path,
    )
    updated = cloned_voices.update_cloned_voice(
        record.id,
        name="Renamed Studio",
        transcript="Updated reference transcript.",
        base_dir=tmp_path,
    )
    assert updated.id == record.id
    assert updated.name == "Renamed Studio"
    assert updated.transcript == "Updated reference transcript."
    with pytest.raises(ValueError, match="Voice name is required"):
        cloned_voices.update_cloned_voice(record.id, name="   ", base_dir=tmp_path)


def test_designed_voices_validation_and_crud(tmp_path) -> None:
    from abogen.domain import designed_voices

    assert (
        designed_voices.validate_omnivoice_instruct("Female, Warm Narrator" if False else "Female, British Accent, Moderate Pitch")
        == "female, british accent, moderate pitch"
    )
    assert designed_voices.validate_omnivoice_instruct("女，高音调") == "女，高音调"
    with pytest.raises(ValueError, match="Unsupported OmniVoice instruct"):
        designed_voices.validate_omnivoice_instruct("female, warm narrator")

    schema = designed_voices.get_design_schema()
    assert "en" in schema["omnivoice"] and "zh" in schema["omnivoice"]
    assert len(schema["presets"]) >= 3

    saved = designed_voices.save_designed_voice(
        provider_id="omnivoice",
        name="British Crisp",
        instruct="female, british accent, moderate pitch",
        language_mode="en",
        attributes={"gender": "female", "accent": "british accent"},
        base_dir=tmp_path,
    )
    assert saved.provider_id == "omnivoice"
    assert designed_voices.get_designed_voice(f"design:{saved.id}", base_dir=tmp_path) == saved
    assert [v.id for v in designed_voices.list_designed_voices("omnivoice", base_dir=tmp_path)] == [saved.id]

    assert designed_voices.delete_designed_voice(saved.id, base_dir=tmp_path) is True
    assert designed_voices.list_designed_voices("omnivoice", base_dir=tmp_path) == []
