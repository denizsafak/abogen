"""Dynamic audio.cpp engine registry and model-spec provider contracts."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from abogen.application.engines.audiocpp_registry import AudioCppEngineRegistry
from abogen.application.engines.audiocpp_specs import (
    AudioCppSpecProvider,
    bundled_specs_dir,
)
from abogen.domain.audiocpp_specs import parse_model_spec
from abogen.domain.engine_manifest import ENGINE_MANIFESTS
from abogen.tts_plugin.manifest import PluginManifest


def test_bundled_audio_cpp_model_specs_cover_every_local_engine_family() -> None:
    provider = AudioCppSpecProvider()
    specs = provider.all_specs()
    assert bundled_specs_dir().is_dir()
    assert len(specs) >= 15
    for engine in ENGINE_MANIFESTS:
        families = {variant.family for variant in engine.variants if variant.family}
        assert families
        assert any(family in specs for family in families), (engine.id, families)


def test_every_audio_cpp_tts_family_is_registered() -> None:
    provider = AudioCppSpecProvider()
    specs = provider.all_specs()
    expected_families = {
        family
        for family, spec in specs.items()
        if (
            spec.supports_task("tts")
            or (
                spec.supports_task("design")
                and not spec.supports_task("s2s")
                and any(
                    str(pkg.get("format") or "") == "gguf"
                    for pkg in spec.packages
                )
            )
        )
        and any(str(pkg.get("format") or "") == "gguf" for pkg in spec.packages)
    }
    covered_families = {
        variant.family
        for engine in ENGINE_MANIFESTS
        for variant in engine.variants
        if variant.family
    }
    assert expected_families
    assert expected_families <= covered_families, sorted(expected_families - covered_families)
    assert len(expected_families) == 69
    assert len(ENGINE_MANIFESTS) == 68


def test_registry_projects_audio_cpp_voices_and_parameters() -> None:
    registry = AudioCppEngineRegistry(spec_provider=AudioCppSpecProvider())
    manifests = registry.manifests()
    assert len(manifests) == len(ENGINE_MANIFESTS)
    assert all(isinstance(item, PluginManifest) for item in manifests)

    by_id = {item.id: item for item in manifests}
    assert [voice.id for voice in (by_id["kitten_tts"].voices or ())] == [
        "Bella",
        "Jasper",
        "Luna",
        "Bruno",
        "Rosie",
        "Hugo",
        "Kiki",
        "Leo",
    ]
    assert len(by_id["kokoro"].voices or ()) == 54
    assert by_id["kokoro"].engine.parameters == ()
    assert len(by_id["supertonic"].voices or ()) == 10
    assert [voice.id for voice in (by_id["qwen3_tts"].voices or ())] == [
        "Vivian",
        "Serena",
        "Uncle_Fu",
        "Dylan",
        "Eric",
        "Ryan",
        "Aiden",
        "Ono_Anna",
        "Sohee",
    ]

    index_params = {param.id: param for param in by_id["index_tts"].engine.parameters}
    assert index_params["emo_text"].type == "string"
    assert index_params["emo_text"].default == ""
    vox_params = {param.id: param for param in by_id["voxcpm"].engine.parameters}
    assert vox_params["instruct"].type == "string"
    assert vox_params["instruct"].default == ""

    assert len(by_id["piper_tts"].voices or ()) == 1
    assert by_id["f5_tts"].capabilities == ("voice_cloning",)
    assert "voice_design" in by_id["maya1"].capabilities
    assert len(by_id["lfm3_audio"].voices or ()) == 38
    assert len(by_id["kitten_tts2"].voices or ()) == 47
    assert "voice_blend" not in by_id["sanotts"].capabilities
    assert by_id["sanotts"].name == "sanoTTS Nano"
    assert by_id["moss_voicegen"].capabilities == ("voice_design",)


def test_registry_reads_overridden_audio_cpp_spec_dynamically(tmp_path: Path) -> None:
    spec = json.loads(
        (bundled_specs_dir() / "kokoro_tts.json").read_text(encoding="utf-8")
    )
    spec["display_name"] = "Kokoro Dynamic"
    spec["description"] = "Spec supplied description"
    spec["ui"]["builtin_voices"] = ["af_heart", "dynamic_voice"]
    spec["options"]["request"].append(
        {
            "name": "custom_knob",
            "type": "float",
            "description": "Dynamic custom option",
            "default": 0.25,
            "min": 0.0,
            "max": 1.0,
        }
    )
    (tmp_path / "kokoro_tts.json").write_text(json.dumps(spec), encoding="utf-8")

    provider = AudioCppSpecProvider(spec_dirs=[tmp_path])
    registry = AudioCppEngineRegistry(spec_provider=provider)
    manifest = registry.manifest("kokoro")
    assert manifest is not None
    assert manifest.name == "Kokoro Dynamic"
    assert manifest.description == "Spec supplied description"
    voice_ids = [voice.id for voice in (manifest.voices or ())]
    assert "dynamic_voice" in voice_ids
    params = {param.id: param for param in manifest.engine.parameters}
    assert params["custom_knob"].type == "float"
    assert params["custom_knob"].default == 0.25
    assert params["custom_knob"].min == 0.0
    assert params["custom_knob"].max == 1.0


def test_registry_merges_resolved_specs_from_runtime_server(tmp_path: Path) -> None:
    spec = json.loads(
        (bundled_specs_dir() / "kitten_tts.json").read_text(encoding="utf-8")
    )
    spec["display_name"] = "Kitten From Server"
    spec["ui"]["builtin_voices"] = ["Bella", "ServerVoice"]

    class _FakeClient:
        calls: list[dict] = []

        def list_models(self, **kwargs):
            self.__class__.calls.append(dict(kwargs))
            return {"object": "list", "data": [{"id": "kitten", "spec": spec}]}

    provider = AudioCppSpecProvider(spec_dirs=[tmp_path])
    registry = AudioCppEngineRegistry(spec_provider=provider)
    client = _FakeClient()
    assert registry.refresh_from_server(client) == 1
    assert _FakeClient.calls[0]["include_spec"] is True
    assert _FakeClient.calls[0]["include_params"] is True
    manifest = registry.manifest("kitten_tts")
    assert manifest is not None
    assert manifest.name == "Kitten From Server"
    assert "ServerVoice" in [voice.id for voice in (manifest.voices or ())]


def test_parse_model_spec_ignores_payload_without_family() -> None:
    assert parse_model_spec({"display_name": "No family"}) is None
    parsed = parse_model_spec(
        {
            "family": "demo_tts",
            "display_name": "Demo",
            "tasks": ["tts"],
            "options": {
                "request": [
                    {
                        "name": "temperature",
                        "type": "float",
                        "default": 0.7,
                    }
                ]
            },
        }
    )
    assert parsed is not None
    assert parsed.family == "demo_tts"
    assert parsed.request_option("temperature")["default"] == 0.7
    assert parsed.supports_task("tts") is True
    assert parsed.supports_task("clone") is False


def test_catalog_metadata_covers_licenses_and_special_packages() -> None:
    from abogen.domain import gguf_registry

    f5 = gguf_registry.get_model("habibi_unified")
    assert f5 is not None
    assert f5.load_directory is True
    assert "habibi-unified/vocab.txt" in f5.all_download_patterns
    assert f5.requires_license_acceptance is True
    assert f5.acceptance_key

    auk = gguf_registry.get_model("auk_base_f32")
    assert auk is not None
    assert auk.load_directory is True
    assert any(name.endswith("qwen2.5-omni-3b-bf16.gguf") for name in auk.all_download_patterns)

    piper = gguf_registry.get_model("piper_lessac_medium_orig")
    assert piper is not None
    assert piper.sample_rate == 22050
    assert piper.requires_espeak is True
    assert piper.requires_license_acceptance is False

    gradium_31 = gguf_registry.get_model("gradium_phonon_31m_en_q8_0")
    gradium_40 = gguf_registry.get_model("gradium_phonon_40m_fr_q8_0")
    assert gradium_31 is not None and gradium_40 is not None
    assert gradium_31.license_commercial is True
    assert gradium_31.requires_license_acceptance is False
    assert gradium_40.license_commercial is False
    assert gradium_40.requires_license_acceptance is True
    assert gradium_40.acceptance_key


def test_manager_resolves_package_directories_for_directory_entry_specs(tmp_path: Path) -> None:
    from abogen.application.engines.audiocpp_manager import AudioCppEngineManager
    from abogen.domain import gguf_registry

    manager = AudioCppEngineManager(models_dir=tmp_path)
    for variant_id, expected_subdir in (
        ("lfm2_audio_1_5b_q8_0", ""),
        ("habibi_unified", "habibi-unified"),
        ("auk_base_f32", ""),
    ):
        spec = gguf_registry.get_model(variant_id)
        assert spec is not None and spec.load_directory is True
        root = tmp_path / spec.engine_id / spec.id
        primary = root / spec.filename
        primary.parent.mkdir(parents=True, exist_ok=True)
        primary.write_bytes(b"gguf")
        expected = root / expected_subdir if expected_subdir else root
        assert manager.resolve_model_path(spec) == expected


def test_engine_service_catalog_exposes_dynamic_license_metadata() -> None:
    from abogen.application.engines.service import EngineService

    catalog = EngineService().catalog(refresh=True)
    engines = {engine["id"]: engine for engine in catalog["engines"]}
    assert len(engines) == 68
    piper = engines["piper_tts"]["license_info"]
    assert piper["requires_acceptance"] is False
    assert piper["acceptance_key"] == ""
    sanotts = engines["sanotts"]["license_info"]
    assert sanotts["requires_acceptance"] is False
    assert sanotts["acceptance_key"] == ""
    gradium = engines["gradium_phonon"]
    assert gradium["license_info"]["requires_acceptance"] is False
    nc_variant = next(
        item for item in gradium["variants"]
        if item["id"] == "gradium_phonon_40m_fr_q8_0"
    )
    assert nc_variant["requires_license_acceptance"] is True
    assert nc_variant["acceptance_key"]


def test_engine_catalog_marks_family_unsupported_by_installed_runtime(
    monkeypatch,
) -> None:
    from abogen.application.engines.audiocpp_manager import AudioCppEngineManager
    from abogen.application.engines.service import EngineService

    monkeypatch.setattr(
        AudioCppEngineManager,
        "supported_families",
        lambda self, refresh=False: {"kokoro_tts"},
    )
    service = EngineService()
    catalog = service.catalog(refresh=True)
    engines = {engine["id"]: engine for engine in catalog["engines"]}
    qwen = engines["qwen3_tts"]
    assert qwen["compatibility"]["compatible"] is False
    assert "model family" in " ".join(qwen["compatibility"]["reasons"])
    variant = next(
        item
        for item in qwen["variants"]
        if item["id"] == "qwen3_tts_0_6b_customvoice_q8_0"
    )
    assert variant["compatible"] is False
    assert variant["ready"] is False
    assert variant["runtime_family_blocked"] is True
    assert "runtime" in variant["incompatible_reason"].lower()


def test_registry_hides_engines_unsupported_by_installed_runtime(
    monkeypatch,
) -> None:
    from abogen.application.engines.audiocpp_manager import AudioCppEngineManager

    monkeypatch.setattr(
        AudioCppEngineManager,
        "supported_families",
        lambda self, refresh=False: {"kokoro_tts"},
    )
    registry = AudioCppEngineRegistry(spec_provider=AudioCppSpecProvider())
    manifest_ids = {manifest.id for manifest in registry.manifests()}
    assert "kokoro" in manifest_ids
    assert "qwen3_tts" not in manifest_ids
    assert registry.manifest("qwen3_tts") is None


def test_bundled_specs_are_limited_to_tts_design_and_aligner() -> None:
    provider = AudioCppSpecProvider()
    specs = provider.all_specs()
    assert len(specs) == 70
    for removed in (
        "voice_isolator.json",
        "vibevoice_asr.json",
        "qwen3_asr.json",
        "ace_step.json",
        "htdemucs.json",
        "miocodec.json",
    ):
        assert not (bundled_specs_dir() / removed).exists()
    for family, spec in specs.items():
        if family == "qwen3_forced_aligner":
            assert spec.supports_task("align")
            continue
        assert (
            spec.supports_task("tts")
            or (spec.supports_task("design") and not spec.supports_task("s2s"))
        ), family
        assert any(
            str(package.get("format") or "") == "gguf"
            for package in spec.packages
        ), family


def test_every_published_audio_cpp_tts_package_is_registered() -> None:
    from pathlib import Path as _Path

    from abogen.domain import gguf_registry
    from abogen.domain.audiocpp_catalog import catalog_families

    families = catalog_families()
    provider = AudioCppSpecProvider()
    spec_by_family = provider.all_specs()
    excluded = {
        package_id
        for family in families.values()
        for package_id in family.excluded_packages
    }
    excluded.update({"auk_qwen_bf16", "auk_qwen_q8_0", "auk_vae_f32", "vocos_mel_24khz"})
    registered_ids = {spec.id for spec in gguf_registry.TTS_MODELS}
    registered_files = {
        _Path(spec.filename).name.lower()
        for spec in gguf_registry.TTS_MODELS
        if spec.filename
    }
    checked = 0
    for family_id, family in families.items():
        spec = spec_by_family[family_id]
        for package in spec.packages:
            if str(package.get("format") or "") != "gguf":
                continue
            package_id = str(package.get("id") or "")
            if package_id in excluded:
                assert gguf_registry.get_model(package_id) is None
                continue
            primary = next(
                (
                    _Path(str(item)).name.lower()
                    for item in package.get("files") or ()
                    if str(item).lower().endswith(".gguf")
                ),
                "",
            )
            assert (
                package_id in registered_ids
                or (primary and primary in registered_files)
            ), (family_id, package_id)
            checked += 1
    assert checked == 240
    assert gguf_registry.get_model("auk_qwen_q8_0") is None
    assert gguf_registry.get_model("vocos_mel_24khz") is None


def test_kokoro_multilingual_variant_registers_japanese_resources() -> None:
    from abogen.domain import gguf_registry
    from abogen.domain.audiocpp_catalog import catalog_families
    from abogen.domain.engine_manifest import get_engine, get_variant

    variant_id = "kokoro-82m-multilingual-q8_0"
    spec = gguf_registry.get_model(variant_id)
    assert spec is not None
    assert spec.family == "kokoro_tts"
    assert spec.repo_id == "audio-cpp/audio.cpp-gguf"
    assert (
        spec.filename
        == "Kokoro-82M-GGUF/kokoro-82m-multilingual-q8_0.gguf"
    )
    assert spec.size_bytes == 932_617_696
    assert "ja" in spec.languages

    compact = gguf_registry.get_model("kokoro-82m")
    assert compact is not None
    assert "ja" not in compact.languages

    engine = get_engine("kokoro")
    assert engine is not None
    variant = engine.variant(variant_id)
    assert variant is not None
    assert variant.filename == spec.filename
    assert variant.all_download_patterns == (spec.filename,)
    assert get_variant(variant_id) == (engine, variant)

    family = catalog_families()["kokoro_tts"]
    entry = next(item for item in family.variants if item["id"] == variant_id)
    assert entry["size_bytes"] == 932_617_696
    assert entry["filename"] == spec.filename
    assert "ja" in entry["languages"]
    assert next(
        item for item in family.variants if item["id"] == "kokoro-82m"
    )["languages"].count("ja") == 0


def test_missing_audio_cpp_models_are_discovered_from_specs() -> None:
    from abogen.domain import gguf_registry
    from abogen.domain.engine_manifest import get_engine

    for engine_id, variant_id, family in (
        (
            "longcat_audiodit2",
            "longcat_audiodit2_nar_3_5b_dmdr_f16",
            "longcat_audiodit2",
        ),
        ("qwen3_tts", "qwen3_tts_0_6b_customvoice_q8_0", "qwen3_tts"),
        ("pocket_tts", "pocket_tts_french_q8_0", "pocket_tts"),
        ("gradium_phonon", "gradium_phonon_40m_ar_q8_0", "gradium_phonon"),
    ):
        engine = get_engine(engine_id)
        assert engine is not None
        assert engine.variant(variant_id) is not None
        spec = gguf_registry.get_model(variant_id)
        assert spec is not None and spec.family == family
        assert spec.size_bytes > 0

    chotu_engine = get_engine("chotu_tts")
    assert chotu_engine is not None
    chotu = gguf_registry.get_model("chotu_tts_v0_3_f32")
    assert chotu is not None
    assert chotu.cpu_only is True
    assert chotu.requires_espeak is True
    assert chotu.supports_seed is False
    assert chotu.size_bytes == 3_691_648

    irodori_v5_engine = get_engine("irodori_tts_v5")
    assert irodori_v5_engine is not None
    assert len(irodori_v5_engine.variants) == 4
    irodori_v5_rf_q8 = gguf_registry.get_model("irodori_tts_v5_small_q8_0")
    assert irodori_v5_rf_q8 is not None
    assert irodori_v5_rf_q8.size_bytes == 1_917_885_920
    assert irodori_v5_rf_q8.sample_rate == 48000
    assert "voice_design" in irodori_v5_rf_q8.capabilities
    assert "voice_cloning" in irodori_v5_rf_q8.capabilities
    irodori_v5_rf_f16 = gguf_registry.get_model("irodori_tts_v5_small_f16")
    assert irodori_v5_rf_f16 is not None
    assert irodori_v5_rf_f16.size_bytes == 2_595_707_104
    assert "voice_design" in irodori_v5_rf_f16.capabilities
    irodori_v5_mf_q8 = gguf_registry.get_model("irodori_tts_v5_small_mf_q8_0")
    assert irodori_v5_mf_q8 is not None
    assert irodori_v5_mf_q8.size_bytes == 1_925_535_552
    assert "voice_design" not in irodori_v5_mf_q8.capabilities
    assert "voice_cloning" in irodori_v5_mf_q8.capabilities
    irodori_v5_mf_f16 = gguf_registry.get_model("irodori_tts_v5_small_mf_f16")
    assert irodori_v5_mf_f16 is not None
    assert irodori_v5_mf_f16.size_bytes == 2_610_115_136
    assert "voice_design" not in irodori_v5_mf_f16.capabilities
    assert "voice_cloning" in irodori_v5_mf_f16.capabilities
    longcat = gguf_registry.get_model("longcat_audiodit2_nar_3_5b_dmdr_f16")
    assert longcat is not None
    assert longcat.requires_ref_transcript is True
    assert longcat.requires_license_acceptance is False
    qwen_cv = gguf_registry.get_model("qwen3_tts_0_6b_customvoice_q8_0")
    assert qwen_cv is not None
    assert qwen_cv.capabilities == ("preset_voices",)
    assert qwen_cv.license_name == "Apache-2.0"
    pocket_fr = gguf_registry.get_model("pocket_tts_french_q8_0")
    assert pocket_fr is not None and pocket_fr.languages == ("fr",)
    gradium_ar = gguf_registry.get_model("gradium_phonon_40m_ar_q8_0")
    assert gradium_ar is not None
    assert gradium_ar.requires_license_acceptance is True
    assert gradium_ar.license_commercial is False


def test_catalog_discovers_packages_for_new_spec_families_without_overrides() -> None:
    from abogen.domain.audiocpp_catalog import _build_family, _fallback_family_metadata

    spec = parse_model_spec(
        {
            "family": "demo_spec_tts",
            "display_name": "Demo Spec TTS",
            "description": "Newly published test family.",
            "tasks": ["tts"],
            "languages": ["en"],
            "package_defaults": {
                "download": {
                    "kind": "huggingface_snapshot",
                    "repo": "demo/spec-gguf",
                    "revision": "main",
                }
            },
            "packages": [
                {
                    "id": "demo_spec_q8_0",
                    "display_name": "Demo Spec Q8_0",
                    "default": True,
                    "format": "gguf",
                    "precision": "q8_0",
                    "files": ["Demo-GGUF/demo-spec-q8_0.gguf"],
                }
            ],
        }
    )
    assert spec is not None
    meta = _fallback_family_metadata("demo_spec_tts", spec)
    built = _build_family("demo_spec_tts", spec, meta, {"demo_spec_q8_0": 1234})
    assert len(built.variants) == 1
    variant = built.variants[0]
    assert variant["id"] == "demo_spec_q8_0"
    assert variant["repo_id"] == "demo/spec-gguf"
    assert variant["size_bytes"] == 1234
    assert variant["requires_license_acceptance"] is True
    assert built.engine_id == "demo_spec_tts"
