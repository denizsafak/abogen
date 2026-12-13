"""Contracts for saved voice studios: duplicate actions and prompt validation."""

from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import soundfile as sf

from abogen.domain.cloned_voices import (
    duplicate_cloned_voice,
    list_cloned_voices,
    save_cloned_voice,
)
from abogen.domain.designed_voices import (
    duplicate_designed_voice,
    list_designed_voices,
    save_designed_voice,
)


def _wav_bytes(seconds: float = 5.0, sample_rate: int = 24000) -> bytes:
    samples = np.zeros(int(seconds * sample_rate), dtype=np.float32)
    tone = np.sin(2 * np.pi * 220 * np.arange(samples.size) / sample_rate) * 0.1
    buffer = io.BytesIO()
    sf.write(buffer, samples + tone, sample_rate, format="WAV")
    return buffer.getvalue()


def test_duplicate_cloned_voice_copies_audio_and_name(tmp_path: Path) -> None:
    record = save_cloned_voice(
        name="Narrator One",
        audio_bytes=_wav_bytes(),
        filename="reference.wav",
        consent_confirmed=True,
        base_dir=tmp_path,
    )

    duplicate = duplicate_cloned_voice(record.id, name="Narrator Two", base_dir=tmp_path)

    assert duplicate is not None
    assert duplicate.id != record.id
    assert duplicate.name == "Narrator Two"
    assert duplicate.audio_filename
    assert (tmp_path / duplicate.id / duplicate.audio_filename).is_file()
    assert len(list_cloned_voices(base_dir=tmp_path)) == 2


def test_duplicate_designed_voice_copies_prompt(tmp_path: Path) -> None:
    record = save_designed_voice(
        provider_id="omnivoice",
        name="Calm Narrator",
        instruct="female, moderate pitch",
        attributes={"gender": "female", "pitch": "moderate pitch"},
        base_dir=tmp_path,
    )

    duplicate = duplicate_designed_voice(record.id, base_dir=tmp_path)

    assert duplicate is not None
    assert duplicate.id != record.id
    assert duplicate.instruct == record.instruct
    assert duplicate.attributes == record.attributes
    assert len(list_designed_voices(provider_id="omnivoice", base_dir=tmp_path)) == 2


def test_voice_storage_uses_the_shared_settings_directory(tmp_path: Path, monkeypatch) -> None:
    """Workers resolve voices from the same folder the UI writes.

    Engine workers do not install the app's dependencies, so this must not
    depend on importing ``abogen.utils`` (which imports python-dotenv).
    """
    from abogen.domain.cloned_voices import resolve_cloned_voices_dir
    from abogen.domain.designed_voices import (
        get_designed_voice,
        resolve_designed_voices_path,
        save_designed_voice,
    )
    from abogen.domain.model_paths import resolve_settings_dir

    monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))

    assert resolve_settings_dir() == tmp_path.resolve()
    assert resolve_designed_voices_path() == (tmp_path / "designed_voices.json").resolve()
    assert resolve_cloned_voices_dir() == (tmp_path / "cloned_voices").resolve()

    record = save_designed_voice(
        provider_id="omnivoice",
        name="Worker Visible",
        instruct="female, moderate pitch",
    )
    assert get_designed_voice(f"design:{record.id}") is not None


def test_worker_environment_pins_the_settings_directory(tmp_path: Path, monkeypatch) -> None:
    from abogen.application.engines.runtime_manager import HardwareReport, RuntimeManager

    monkeypatch.delenv("ABOGEN_SETTINGS_DIR", raising=False)
    manager = RuntimeManager(
        runtimes_dir=tmp_path / "runtimes",
        models_dir=tmp_path / "models",
        hardware=HardwareReport(
            system="linux",
            machine="x86_64",
            python_version="3.12.8",
            cpu_count=4,
            ram_gb=16.0,
            disk_free_bytes=10**12,
        ),
    )
    env = manager.worker_environment("omnivoice")
    assert env["ABOGEN_SETTINGS_DIR"], "workers always receive an explicit settings dir"


def test_omnivoice_builtin_voices_are_a_real_capability() -> None:
    from abogen.domain.engine_manifest import get_engine

    omnivoice = get_engine("omnivoice")
    assert omnivoice is not None
    variant = omnivoice.variant("omnivoice-0.6b")
    assert variant is not None
    assert "preset_voices" in variant.capabilities
    assert "voice_cloning" in variant.capabilities
    assert "voice_design" in variant.capabilities


def test_design_schema_reports_seed_and_anchor_support_per_engine() -> None:
    """The studio reads seed/anchor support from the manifest, not from prose."""
    from abogen.domain.designed_voices import get_design_schema

    schema = get_design_schema()
    engines = schema["engines"]

    qwen = engines["qwen3_tts"]
    assert qwen["supports_seed"] is True
    assert qwen["supports_reference_anchor"] is True
    assert qwen["anchor_variant_id"] == "qwen3-tts-1.7b-base"
    design_variant = qwen["variants"][0]
    assert design_variant["supports_reference_anchor"] is True
    assert design_variant["anchor_variant_name"]

    omnivoice = engines["omnivoice"]
    assert omnivoice["mode"] == "attributes_only"
    assert omnivoice["mutually_exclusive_groups"] is True
    assert omnivoice["supports_seed"] is True
    assert omnivoice["supports_reference_anchor"] is True
    assert omnivoice["anchor_variant_id"] == "omnivoice-0.6b"

    breeze = engines["breeze_tts_2"]
    assert breeze["supports_seed"] is True
    assert breeze["supports_reference_anchor"] is True
    assert breeze["anchor_variant_id"] == "breeze-tts-2"
