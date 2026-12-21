"""Cloned voice draft preview endpoint."""

from __future__ import annotations

import io

import numpy as np
import soundfile as sf


def _make_wav(duration_s: float, *, sr: int = 16000, amplitude: float = 0.25) -> bytes:
    t = np.arange(int(duration_s * sr), dtype=np.float32) / float(sr)
    pcm = (amplitude * np.sin(2.0 * np.pi * 190.0 * t)).astype(np.float32)
    buffer = io.BytesIO()
    sf.write(buffer, pcm, sr, format="WAV", subtype="PCM_16")
    return buffer.getvalue()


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
