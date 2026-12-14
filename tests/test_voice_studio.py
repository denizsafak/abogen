"""Contracts for saved voice studios: duplicate actions and prompt validation."""

from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import soundfile as sf

from abogen.domain.cloned_voices import (
    ClonedVoiceRecord,
    duplicate_cloned_voice,
    get_cloned_voice,
    list_cloned_voices,
    save_cloned_voice,
    update_cloned_voice,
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
    assert breeze["anchor_variant_id"] == "breeze-tts-2-q8"


def test_voice_design_generate_wav_routes_to_voice_design_not_preset(monkeypatch) -> None:
    """Draft voice design takes must route to voice_design weights, never preset_voices."""
    from abogen.application import voice_design_service, voice_preview

    captured: dict = {}

    def fake_preview(**kwargs):
        captured.update(kwargs)
        return b"RIFFfakewav"

    monkeypatch.setattr(voice_preview, "generate_preview_wav", fake_preview)

    out = voice_design_service._generate_wav(
        engine_id="qwen3_tts",
        instruct="Warm low-pitched British narrator",
        text="Hello world.",
        language="en-US",
        speed=1.0,
        use_gpu=False,
        seed=42,
        variant_id="qwen3-tts-1.7b-voicedesign",
    )
    assert out == b"RIFFfakewav"
    assert captured["voice_spec"] == "design:__draft__"
    assert captured["tts_model"] == "qwen3-tts-1.7b-voicedesign"
    assert captured["provider_params"]["instruct"] == "Warm low-pitched British narrator"
    assert captured["provider_params"]["design"] == "Warm low-pitched British narrator"


def test_qwen_draft_design_voice_calls_generate_voice_design() -> None:
    """OptionalLocalSession accepts design:__draft__ without looking up a saved record."""
    import numpy as np

    from abogen.tts_plugin.types import AudioFormat, ParameterValues, SynthesisRequest, VoiceSelection
    from plugins.qwen3_tts.engine import Qwen3TTSEngine

    calls: list[tuple[str, dict]] = []

    class FakeDesignRuntime:
        def generate_voice_design(self, **kwargs):
            calls.append(("design", kwargs))
            return [np.zeros(2400, dtype=np.float32)], 24000

        def generate_custom_voice(self, **kwargs):
            calls.append(("custom", kwargs))
            return [np.zeros(2400, dtype=np.float32)], 24000

    engine = Qwen3TTSEngine(device="cpu", runtime_factory=FakeDesignRuntime)
    session = engine.createSession()
    result = session.synthesize(
        SynthesisRequest(
            text="Testing voice design.",
            voice=VoiceSelection(source="design", key="design:__draft__"),
            format=AudioFormat(mime="audio/wav", extension="wav"),
            parameters=ParameterValues(
                values={
                    "instruct": "Warm calm narrator",
                    "design": "Warm calm narrator",
                    "language": "en-US",
                }
            ),
        )
    )
    assert result.data
    assert len(calls) == 1
    assert calls[0][0] == "design"
    assert calls[0][1]["instruct"] == "Warm calm narrator"



def test_qwen_generation_passes_a_max_new_tokens_cap() -> None:
    """A short sample sentence can never generate for minutes unbounded."""
    from abogen.tts_plugin.types import (
        AudioFormat,
        ParameterValues,
        SynthesisRequest,
        VoiceSelection,
    )
    from plugins.qwen3_tts.engine import Qwen3TTSEngine

    seen: list[dict] = []

    class FakeCapableRuntime:
        def generate_custom_voice(self, **kwargs):
            seen.append(kwargs)
            return [np.zeros(2400, dtype=np.float32)], 24000

    engine = Qwen3TTSEngine(device="cpu", runtime_factory=FakeCapableRuntime)
    session = engine.createSession()
    text = "A short demo line."
    session.synthesize(
        SynthesisRequest(
            text=text,
            voice=VoiceSelection(source="preset", key="Vivian"),
            format=AudioFormat(mime="audio/wav", extension="wav"),
            parameters=ParameterValues(values={"language": "en-US"}),
        )
    )

    assert len(seen) == 1
    assert seen[0]["max_new_tokens"] == min(2048, max(256, len(text) * 18))


def test_qwen_generation_keeps_an_explicit_max_new_tokens() -> None:
    from abogen.tts_plugin.types import (
        AudioFormat,
        ParameterValues,
        SynthesisRequest,
        VoiceSelection,
    )
    from plugins.qwen3_tts.engine import Qwen3TTSEngine

    seen: list[dict] = []

    class FakeCapableRuntime:
        def generate_custom_voice(self, **kwargs):
            seen.append(kwargs)
            return [np.zeros(2400, dtype=np.float32)], 24000

    engine = Qwen3TTSEngine(device="cpu", runtime_factory=FakeCapableRuntime)
    session = engine.createSession()
    session.synthesize(
        SynthesisRequest(
            text="Hello there.",
            voice=VoiceSelection(source="preset", key="Vivian"),
            format=AudioFormat(mime="audio/wav", extension="wav"),
            parameters=ParameterValues(
                values={"language": "en-US", "max_new_tokens": 777}
            ),
        )
    )

    assert seen[0]["max_new_tokens"] == 777


def test_qwen_generation_skips_the_cap_when_unsupported() -> None:
    """Runtimes whose method has no such keyword must not receive it."""
    from abogen.tts_plugin.types import (
        AudioFormat,
        ParameterValues,
        SynthesisRequest,
        VoiceSelection,
    )
    from plugins.qwen3_tts.engine import Qwen3TTSEngine

    seen: list[dict] = []

    class FakePlainRuntime:
        def generate_custom_voice(self, *, text, language, speaker, instruct):
            seen.append(
                {
                    "text": text,
                    "language": language,
                    "speaker": speaker,
                    "instruct": instruct,
                }
            )
            return [np.zeros(2400, dtype=np.float32)], 24000

    engine = Qwen3TTSEngine(device="cpu", runtime_factory=FakePlainRuntime)
    session = engine.createSession()
    session.synthesize(
        SynthesisRequest(
            text="Hello there.",
            voice=VoiceSelection(source="preset", key="Vivian"),
            format=AudioFormat(mime="audio/wav", extension="wav"),
            parameters=ParameterValues(values={"language": "en-US"}),
        )
    )

    assert len(seen) == 1
    assert "max_new_tokens" not in seen[0]


def test_generate_takes_stops_after_cancellation(monkeypatch) -> None:
    """Closing the studio cancels the batch instead of generating every take."""
    import threading

    from abogen.application import voice_design_service as service
    from abogen.application.engines import residency as residency_module

    unloads: list[tuple[str, bool]] = []

    class _Manager:
        def unload(self, engine_id=None, variant_id=None, *, force: bool = False):
            unloads.append((engine_id or "", force))
            return 1

    monkeypatch.setattr(
        residency_module, "get_residency_manager", lambda: _Manager()
    )
    service.clear_take_cache()
    generated: list[int] = []

    def _fake_generate(**kwargs):
        generated.append(kwargs["seed"])
        assert isinstance(kwargs["cancel_event"], threading.Event)
        # Simulate the user closing the modal while the first take runs.
        assert service.cancel_designed_takes("qwen3_tts") is True
        return _wav_bytes(seconds=1.0)

    monkeypatch.setattr(service, "_generate_wav", _fake_generate)

    takes = service.generate_takes(
        "qwen3_tts",
        "Warm calm narrator",
        "Hello there.",
        count=3,
        use_gpu=False,
    )

    assert takes == []
    assert generated == generated[:1]
    assert unloads == [("qwen3_tts", True)]
    # The finished batch must not stay registered as active.
    assert service._active_takes == {}


def test_generate_takes_registers_and_releases_the_cancel_flag(monkeypatch) -> None:
    import threading

    from abogen.application import voice_design_service as service

    seen: list[threading.Event] = []

    def _fake_generate(**kwargs):
        seen.append(kwargs["cancel_event"])
        return _wav_bytes(seconds=1.0)

    monkeypatch.setattr(service, "_generate_wav", _fake_generate)

    takes = service.generate_takes(
        "qwen3_tts",
        "Warm calm narrator",
        "Hello there.",
        count=2,
        seeds=[1, 2],
        use_gpu=False,
    )

    assert len(takes) == 2
    assert len(seen) == 2
    assert all(not event.is_set() for event in seen)
    assert service._active_takes == {}


def test_cloned_voice_instruct_round_trips_and_is_capped(tmp_path: Path) -> None:
    """A clone keeps its voice direction across read, update and duplicate."""
    record = save_cloned_voice(
        name="Directed Narrator",
        audio_bytes=_wav_bytes(),
        filename="reference.wav",
        consent_confirmed=True,
        base_dir=tmp_path,
        instruct="  Warm, close microphone.  ",
    )
    assert record.instruct == "Warm, close microphone."

    resolved = get_cloned_voice(record.id, base_dir=tmp_path)
    assert resolved is not None
    stored, _wav_path = resolved
    assert stored.instruct == "Warm, close microphone."
    assert list_cloned_voices(base_dir=tmp_path)[0].instruct == "Warm, close microphone."

    # Omitting instruct on update keeps the stored direction.
    renamed = update_cloned_voice(record.id, name="Same Voice", base_dir=tmp_path)
    assert renamed is not None
    assert renamed.instruct == "Warm, close microphone."

    capped = update_cloned_voice(record.id, instruct="x" * 900, base_dir=tmp_path)
    assert capped is not None
    assert len(capped.instruct) == 500

    cleared = update_cloned_voice(record.id, instruct="", base_dir=tmp_path)
    assert cleared is not None
    assert cleared.instruct == ""

    update_cloned_voice(record.id, instruct="Read it slowly.", base_dir=tmp_path)
    duplicate = duplicate_cloned_voice(record.id, name="Directed Copy", base_dir=tmp_path)
    assert duplicate is not None
    assert duplicate.instruct == "Read it slowly."


def test_legacy_clone_metadata_defaults_instruct_to_empty() -> None:
    record = ClonedVoiceRecord.from_dict(
        {
            "id": "legacy",
            "name": "Legacy",
            "duration_seconds": 5.0,
            "sample_rate": 24000,
            "consent_confirmed": True,
        }
    )
    assert record.instruct == ""

