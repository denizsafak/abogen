"""Legacy cloned voice migration tests (B2).

Clones saved before model-specific cloning existed have no ``engine_id`` or
``variant_id`` on disk. They must keep loading intact, keep their audio and
metadata, and be assignable to a model without any data loss.
"""

from __future__ import annotations

import io
import json

import numpy as np
import soundfile as sf

from abogen.domain import cloned_voices


def _make_wav(duration_s: float, *, sr: int = 16000, amplitude: float = 0.25) -> bytes:
    t = np.arange(int(duration_s * sr), dtype=np.float32) / float(sr)
    pcm = (amplitude * np.sin(2.0 * np.pi * 190.0 * t)).astype(np.float32)
    buffer = io.BytesIO()
    sf.write(buffer, pcm, sr, format="WAV", subtype="PCM_16")
    return buffer.getvalue()


def _write_legacy_clone(base_dir, name: str = "Warm Legacy Voice") -> tuple[str, bytes]:
    """Create a clone on disk in the pre-model-binding metadata format."""
    record = cloned_voices.save_cloned_voice(
        name=name,
        audio_bytes=_make_wav(6.0),
        filename="legacy.wav",
        transcript="A legacy reference transcript.",
        consent_confirmed=True,
        base_dir=base_dir,
    )
    voice_dir = base_dir / record.id
    wav_bytes = (voice_dir / "reference.wav").read_bytes()
    legacy_meta = {
        "id": record.id,
        "name": record.name,
        "transcript": record.transcript,
        "duration_seconds": record.duration_seconds,
        "sample_rate": record.sample_rate,
        "consent_confirmed": record.consent_confirmed,
        "created_at": record.created_at,
        "audio_filename": record.audio_filename,
    }
    (voice_dir / "meta.json").write_text(json.dumps(legacy_meta, indent=2), encoding="utf-8")
    return record.id, wav_bytes


def test_legacy_clone_loads_intact_without_engine_fields(tmp_path) -> None:
    voice_id, wav_bytes = _write_legacy_clone(tmp_path)

    listed = cloned_voices.list_cloned_voices(base_dir=tmp_path)
    assert len(listed) == 1
    loaded = listed[0]
    assert loaded.id == voice_id
    assert loaded.name == "Warm Legacy Voice"
    assert loaded.transcript == "A legacy reference transcript."
    assert loaded.consent_confirmed is True
    assert loaded.engine_id == ""
    assert loaded.variant_id == ""
    assert loaded.is_legacy_unassigned is True
    # Missing newer metadata falls back to safe defaults instead of failing.
    assert loaded.noise_warning == ""
    assert loaded.audio_filename == "reference.wav"

    resolved = cloned_voices.get_cloned_voice(voice_id, base_dir=tmp_path)
    assert resolved is not None
    assert resolved[1].read_bytes() == wav_bytes


def test_migrate_cloned_voices_adds_binding_fields_and_preserves_data(tmp_path) -> None:
    voice_id, wav_bytes = _write_legacy_clone(tmp_path)
    meta_path = tmp_path / voice_id / "meta.json"

    result = cloned_voices.migrate_cloned_voices(base_dir=tmp_path)
    assert result["total"] == 1
    assert result["migrated"] == [voice_id]
    assert result["legacy_unassigned"] == [voice_id]

    migrated_meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert migrated_meta["engine_id"] == ""
    assert migrated_meta["variant_id"] == ""
    # Everything else is byte-for-byte the same metadata and audio.
    assert migrated_meta["name"] == "Warm Legacy Voice"
    assert migrated_meta["transcript"] == "A legacy reference transcript."
    assert (tmp_path / voice_id / "reference.wav").read_bytes() == wav_bytes

    # Running it again is a no-op, and the clone is still readable and valid.
    again = cloned_voices.migrate_cloned_voices(base_dir=tmp_path)
    assert again["migrated"] == []
    assert again["legacy_unassigned"] == [voice_id]
    still_there = cloned_voices.get_cloned_voice(voice_id, base_dir=tmp_path)
    assert still_there is not None
    assert still_there[0].is_legacy_unassigned is True


def test_legacy_clone_can_be_assigned_to_a_model_without_data_loss(tmp_path) -> None:
    voice_id, wav_bytes = _write_legacy_clone(tmp_path)
    before = cloned_voices.get_cloned_voice(voice_id, base_dir=tmp_path)
    assert before is not None
    original = before[0]

    migrated = cloned_voices.migrate_legacy_cloned_voice(
        voice_id,
        "chatterbox",
        "chatterbox-multilingual",
        base_dir=tmp_path,
    )
    assert migrated is not None
    assert migrated.engine_id == "chatterbox"
    assert migrated.variant_id == "chatterbox-multilingual"
    assert migrated.is_legacy_unassigned is False
    # Identity, transcript, consent, timing and metrics are untouched.
    assert migrated.id == original.id
    assert migrated.name == original.name
    assert migrated.transcript == original.transcript
    assert migrated.consent_confirmed is True
    assert migrated.duration_seconds == original.duration_seconds
    assert migrated.created_at == original.created_at
    assert migrated.rms_db == original.rms_db
    assert migrated.peak_db == original.peak_db
    assert (tmp_path / voice_id / "reference.wav").read_bytes() == wav_bytes

    reloaded = cloned_voices.list_cloned_voices(base_dir=tmp_path)
    assert len(reloaded) == 1
    assert reloaded[0].engine_id == "chatterbox"
    assert reloaded[0].variant_id == "chatterbox-multilingual"

    # The binding is explicit on disk for the next read.
    meta = json.loads((tmp_path / voice_id / "meta.json").read_text(encoding="utf-8"))
    assert meta["engine_id"] == "chatterbox"
    assert meta["variant_id"] == "chatterbox-multilingual"


def test_migrate_legacy_cloned_voice_validates_engine_and_missing_id(tmp_path) -> None:
    voice_id, _ = _write_legacy_clone(tmp_path)

    assert cloned_voices.migrate_legacy_cloned_voice("missing", "chatterbox") is None
    try:
        cloned_voices.migrate_legacy_cloned_voice(voice_id, "   ", base_dir=tmp_path)
    except ValueError as exc:
        assert "engine" in str(exc).lower()
    else:  # pragma: no cover - the helper must reject an empty engine
        raise AssertionError("an empty engine id must be rejected")


def test_migrate_cloned_voices_leaves_bound_records_untouched(tmp_path) -> None:
    record = cloned_voices.save_cloned_voice(
        name="Bound Voice",
        audio_bytes=_make_wav(6.0),
        filename="bound.wav",
        consent_confirmed=True,
        base_dir=tmp_path,
        engine_id="chatterbox",
        variant_id="chatterbox-multilingual",
    )
    meta_path = tmp_path / record.id / "meta.json"
    before = meta_path.read_text(encoding="utf-8")

    result = cloned_voices.migrate_cloned_voices(base_dir=tmp_path)
    assert result["migrated"] == []
    assert result["legacy_unassigned"] == []
    assert result["total"] == 1
    assert meta_path.read_text(encoding="utf-8") == before


def test_http_draft_cloned_voice_preview_uses_temp_wav_and_cleans_up(
    tmp_path, monkeypatch
) -> None:
    from pathlib import Path

    from fastapi.testclient import TestClient

    from abogen.adapters.http.app import create_api_app
    from abogen.adapters.http.routers import voices as voices_router
    from abogen.adapters.http.runtime import create_default_runtime
    from abogen.application.settings_service import SettingsService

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

    seen: dict = {}
    sample_wav = _make_wav(5.0)

    def _fake_generate_preview_wav(**kwargs):
        seen.update(kwargs)
        tmp_file = Path(kwargs["provider_params"]["clone_audio_path"])
        seen["exists_during_synth"] = tmp_file.is_file()
        return sample_wav

    monkeypatch.setattr(voices_router, "generate_preview_wav", _fake_generate_preview_wav)

    app = create_api_app(runtime, static_dir=tmp_path / "no_static")
    try:
        with TestClient(app) as client:
            resp = client.post(
                "/api/voices/clones/preview",
                headers={"X-Abogen-Client": "1"},
                files={"file": ("sample.wav", sample_wav, "audio/wav")},
                data={
                    "text": "Previewing an unsaved clone.",
                    "tts_provider": "omnivoice",
                    "variant_id": "omnivoice-0.6b",
                    "trim_start": "0.5",
                    "trim_end": "4.5",
                },
            )
            assert resp.status_code == 200
            assert resp.headers["content-type"].startswith("audio/wav")
            assert resp.content == sample_wav
            assert seen["voice_spec"] == "clone:__draft__"
            assert seen["tts_provider"] == "omnivoice"
            assert seen["exists_during_synth"] is True
            assert not Path(seen["provider_params"]["clone_audio_path"]).exists()
    finally:
        runtime.close()
