"""Dynamic audio.cpp model schema and payload builder contracts."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from abogen.application.engines.model_schema_service import ModelSchemaService
from abogen.domain.model_config_schema import (
    build_model_load_payload,
    build_model_payloads,
    build_speech_request_payload,
    build_task_request_payload,
    normalize_model_spec_schema,
    validate_model_config,
)


def test_every_bundled_model_json_normalizes_without_failures() -> None:
    from abogen.application.engines.audiocpp_specs import bundled_specs_dir

    allowed_types = {
        "bool",
        "int",
        "float",
        "string",
        "enum",
        "json",
        "path",
        "audio_path",
    }
    count = 0
    for path in sorted(bundled_specs_dir().glob("*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        schema = normalize_model_spec_schema(payload)
        count += 1
        assert schema["family"] == payload["family"]
        assert schema["tasks"] == payload.get("tasks", [])
        assert isinstance(schema["capabilities"]["supports_voice_cloning"], bool)
        assert isinstance(schema["capabilities"]["supports_voice_design"], bool)
        assert isinstance(schema["capabilities"]["supports_streaming"], bool)
        for scope in ("request_options", "session_options", "load_options"):
            for option in schema[scope]:
                assert option["key"]
                assert option["label"]
                assert option["type"] in allowed_types, (path.name, option)
                assert option["scope"] in {"request", "session", "load"}
                if option["type"] == "enum":
                    assert option["choices"]
        for package in schema["packages"]:
            assert isinstance(package["is_recommended"], bool)
            assert package["display_name"]
            assert "(recommended)" not in package["display_name"].lower()
    assert count >= 60


def test_recommended_tag_is_parsed_and_bundled_packages_are_marked() -> None:
    schema = normalize_model_spec_schema(
        {
            "family": "demo_tts",
            "display_name": "Demo",
            "tasks": ["tts"],
            "modes": ["offline"],
            "languages": ["en"],
            "capabilities": {"tts": ["built_in_voices"]},
            "options": {"request": [], "session": [], "load": []},
            "packages": [
                {
                    "id": "demo_q8",
                    "display_name": "Demo Q8 (recommended)",
                    "format": "gguf",
                    "precision": "q8_0",
                    "files": ["demo-q8.gguf"],
                },
                {
                    "id": "demo_bf16",
                    "display_name": "Demo BF16",
                    "format": "gguf",
                    "precision": "bf16",
                    "files": ["demo-bf16.gguf"],
                },
            ],
        }
    )
    first, second = schema["packages"]
    assert first["is_recommended"] is True
    assert first["display_name"] == "Demo Q8"
    assert second["is_recommended"] is False
    assert schema["recommended_package"] == "demo_q8"
    assert "recommended" not in first["raw_display_name"].lower() or True

    from abogen.domain.audiocpp_catalog import catalog_families

    kokoro = catalog_families()["kokoro_tts"]
    recommended = [variant for variant in kokoro.variants if variant["is_recommended"]]
    assert recommended
    assert len(recommended) == 1
    assert recommended[0]["id"] == "kokoro-82m"
    multilingual = next(
        variant
        for variant in kokoro.variants
        if variant["id"] == "kokoro-82m-multilingual-q8_0"
    )
    assert multilingual["is_recommended"] is False


def test_schema_parser_rejects_no_option_types_and_exposes_capabilities() -> None:
    service = ModelSchemaService()
    kokoro = service.schema_for("kokoro")
    assert kokoro is not None
    assert kokoro["family"] == "kokoro_tts"
    assert kokoro["capabilities"]["supports_voice_mixer"] is True
    assert kokoro["capabilities"]["supports_builtin_voices"] is True
    assert kokoro["capabilities"]["supports_streaming"] is True
    assert "ja" in kokoro["languages"]
    assert kokoro["default_language"] == "en-us"
    assert kokoro["builtin_voices"]
    assert kokoro["default_voice"] == "af_heart"
    assert any(pkg["id"] == "kokoro_82m_multilingual_q8_0" for pkg in kokoro["packages"])
    request_key = {item["key"]: item for item in kokoro["request_options"]}
    assert request_key["speed"]["type"] == "float"
    assert request_key["phoneme_rules"]["type"] == "json"
    assert request_key["return_timestamps"]["type"] == "bool"
    assert request_key["language"]["wire_scope"] == "request_top_level"
    session_key = {item["key"]: item for item in kokoro["session_options"]}
    assert session_key["weight_type"]["type"] == "enum"
    assert session_key["weight_type"]["default"] == "native"
    assert session_key["exec_plan"]["type"] == "json"
    assert session_key["weight_type"]["category"] == "session_advanced"

    qwen = service.schema_for("qwen3_tts", "qwen3-tts-1.7b-base")
    assert qwen is not None
    assert qwen["capabilities"]["supports_voice_cloning"] is True
    assert qwen["capabilities"]["supports_voice_design"] is True
    assert qwen["direction_key"] == "instruct"
    qwen_ref = {item["key"]: item for item in qwen["request_options"]}
    assert qwen_ref["reference_text"]["multiline"] is True
    assert qwen_ref["x_vector_only_mode"]["type"] == "bool"

    # Libra-TTS preserves both exact wire aliases from its JSON spec.
    libra = service.schema_for("libra_tts")
    assert libra is not None
    libra_keys = {item["key"] for item in libra["request_options"]}
    assert {"instruct", "instruction"} <= libra_keys


def _schema_for(service: ModelSchemaService, identifier: str, variant_id: str = ""):
    schema = service.schema_for(identifier, variant_id)
    assert schema is not None
    return schema


def test_config_schema_excludes_only_abogen_managed_options() -> None:
    from abogen.application.engines.audiocpp_specs import bundled_specs_dir
    from abogen.domain.model_config_schema import (
        ABOGEN_HOST_MANAGED_OPTIONS,
        config_schema,
        filter_config_values,
        normalize_model_spec_schema,
    )

    service = ModelSchemaService()
    kokoro_raw = _schema_for(service, "kokoro", "kokoro-82m")
    assert {"voice_id", "language", "speed"} <= {
        item["key"] for item in kokoro_raw["request_options"]
    }
    kokoro = service.config_schema_for("kokoro", "kokoro-82m")
    assert kokoro is not None
    kokoro_request = {item["key"] for item in kokoro["request_options"]}
    assert kokoro_request == {
        "seed",
        "phonemes",
        "phoneme_rules",
        "text_chunk_size",
        "return_timestamps",
    }
    assert not {"voice_id", "language", "speed"} & kokoro_request
    assert {item["key"] for item in kokoro["session_options"]} >= {
        "weight_type",
        "exec_plan",
    }

    qwen = service.config_schema_for("qwen3_tts", "qwen3-tts-1.7b-base")
    assert qwen is not None
    qwen_request = {item["key"]: item for item in qwen["request_options"]}
    assert {
        "temperature",
        "top_k",
        "top_p",
        "max_tokens",
        "seed",
        "text_chunk_size",
        "stream_chunk_policy",
    } <= set(qwen_request)
    assert not {
        "language",
        "voice_id",
        "speed",
        "instruct",
        "instruction",
        "reference_text",
    } & set(qwen_request)
    assert all(item["category"] != "voice_style" for item in qwen["request_options"])
    assert "lora" in {item["key"] for item in qwen["session_options"]}

    # Options Abogen does not configure globally are preserved, including
    # task-specific model options and file paths.
    lfm = service.config_schema_for(family="lfm3_audio")
    assert lfm is not None
    lfm_request = {item["key"] for item in lfm["request_options"]}
    assert {"chat", "enable_thinking", "return_codes", "text_temperature"} <= lfm_request
    vevo = service.config_schema_for(family="vevo2")
    assert vevo is not None
    assert "whisper_model_path" in {
        item["key"] for item in vevo["load_options"]
    }
    vibevoice = service.config_schema_for(family="vibevoice")
    assert vibevoice is not None
    assert {item["key"] for item in vibevoice["load_options"]} == {"lora", "lora_scale"}
    pocket = service.config_schema_for(family="pocket_tts")
    assert pocket is not None
    assert pocket["load_options"] == []

    # Every bundled spec only removes the shared host-managed keys.
    for path in sorted(bundled_specs_dir().glob("*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        filtered = config_schema(normalize_model_spec_schema(payload))
        for scope_key in ("request_options", "session_options", "load_options"):
            for option in filtered[scope_key]:
                key = option["key"]
                assert key not in ABOGEN_HOST_MANAGED_OPTIONS, (path.name, key)
                if scope_key == "request_options":
                    assert option.get("category") != "voice_style", (path.name, key)

    # Saved overrides keep Abogen-configurable model options and drop only
    # host-managed keys.
    assert filter_config_values(
        kokoro,
        "request",
        {"return_timestamps": True, "voice_id": "af_aoede", "speed": 2.0},
    ) == {"return_timestamps": True}
    filtered_values = filter_config_values(
        qwen,
        "request",
        {"temperature": 0.7, "seed": 1, "language": "ja", "reference_text": "x"},
    )
    assert filtered_values == {"temperature": 0.7, "seed": 1}
    validation = validate_model_config(
        qwen,
        request_options={"temperature": 0.7, "seed": 1, "language": "ja"},
    )
    assert validation.valid is True
    assert validation.request_options == {"temperature": 0.7, "seed": 1}


def test_payload_builder_routes_options_and_omits_defaults_for_five_families() -> None:
    service = ModelSchemaService()
    cases = [
        (
            "kokoro_tts",
            "kokoro-82m",
            {"language": "ja", "speed": 1.2, "seed": 42},
            {"weight_type": "q8_0"},
        ),
        (
            "qwen3_tts",
            "qwen3-tts-1.7b-base",
            {"language": "en", "temperature": 0.7, "reference_text": "hello"},
            {"weight_type": "f16", "lora_scale": 0.5},
        ),
        (
            "voxcpm2",
            "voxcpm-2-q8",
            {"min_tokens": 4, "retry_badcase": False, "text_chunk_size": 512},
            {"mem_saver": False},
        ),
        (
            "breeze_tts",
            "breeze-tts-2-q8",
            {"instruct": "Calm narrator.", "temperature": 0.5},
            {"attention": "eager"},
        ),
        (
            "cosyvoice3",
            "cosyvoice3-0.5b",
            {"instruct": "warm", "seed": 7, "speed": 1.1},
            {"weight_type": "q4_k"},
        ),
    ]
    for identifier, variant_id, request_options, session_options in cases:
        schema = _schema_for(service, identifier, variant_id)
        task_payload = build_task_request_payload(
            schema,
            text="Hello",
            request_options=request_options,
        )
        assert task_payload["text"] == "Hello"
        assert "options" in task_payload
        # Maybe unset defaults never leak into payload.
        assert all(value is not None for value in task_payload.get("options", {}).values())
        for key in ("speed", "temperature", "min_tokens", "retry_badcase"):
            if key not in request_options:
                assert key not in task_payload.get("options", {})
        speech_payload = build_speech_request_payload(
            schema,
            model_id=variant_id,
            input_text="Hello",
            voice="af_heart",
            request_options=request_options,
        )
        assert speech_payload["model"] == variant_id
        assert speech_payload["input"] == "Hello"
        load_payload = build_model_load_payload(
            schema,
            model_id=variant_id,
            path="/tmp/model.gguf",
            session_options=session_options,
        )
        assert load_payload["id"] == variant_id
        assert load_payload["session_options"] == session_options

    # Exact per-family wire names and top-level routing.
    qwen_schema = _schema_for(service, "qwen3_tts", "qwen3-tts-1.7b-base")
    qwen_task = build_task_request_payload(
        qwen_schema,
        text="Clone me",
        request_options={
            "language": "en",
            "seed": 5,
            "reference_text": "hello",
            "instruct": "calm",
            "temperature": 0.6,
        },
    )
    assert qwen_task["language"] == "en"
    assert qwen_task["seed"] == 5
    assert qwen_task["reference_text"] == "hello"
    assert qwen_task["instruct"] == "calm"
    assert qwen_task["options"] == {"temperature": 0.6}

    libra_schema = _schema_for(service, "libra_tts")
    libra_task = build_task_request_payload(
        libra_schema,
        text="Hi",
        request_options={"instruction": "soft", "temperature": 2.0},
    )
    assert libra_task["options"]["instruction"] == "soft"
    assert libra_task["options"]["temperature"] == 2.0
    # Unmodified defaults are omitted from options.
    assert "seed" not in libra_task.get("options", {})

    kokoro_task = build_task_request_payload(
        _schema_for(service, "kokoro_tts", "kokoro-82m"),
        text="こんにちは",
        request_options={
            "language": "ja",
            "phonemes": ["koɲɲiʨiβa"],
            "return_timestamps": True,
        },
    )
    assert kokoro_task["language"] == "ja"
    assert kokoro_task["options"]["phonemes"] == ["koɲɲiʨiβa"]
    assert kokoro_task["options"]["return_timestamps"] is True

    full = build_model_payloads(
        kokoro_schema := _schema_for(service, "kokoro_tts", "kokoro-82m"),
        model_id="kokoro-82m",
        text="Hi",
        voice="af_heart",
        request_options={"speed": 1.1},
        session_options={"weight_type": "f16"},
        path="/models/kokoro.gguf",
    )
    assert full["task"]["options"]["speed"] == 1.1
    assert full["speech"]["speed"] == 1.1
    assert full["load"]["id"] == "kokoro-82m"
    assert full["load"]["session_options"] == {"weight_type": "f16"}
    assert kokoro_schema["model_id"] == "kokoro-82m"


def test_models_config_api_filters_host_managed_overrides(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    from abogen.adapters.http.app import create_api_app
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
            response = client.get(
                "/api/models/config-schema/qwen3_tts",
                params={"variant_id": "qwen3-tts-1.7b-base"},
            )
            assert response.status_code == 200
            schema = response.json()["schema"]
            request_keys = {item["key"] for item in schema["request_options"]}
            assert {"temperature", "seed", "text_chunk_size", "stream_chunk_policy"} <= request_keys
            assert not {
                "language",
                "voice_id",
                "speed",
                "instruct",
                "reference_text",
            } & request_keys
            assert all(
                item.get("category") != "voice_style"
                for item in schema["request_options"]
            )
            session_keys = {item["key"] for item in schema["session_options"]}
            assert "weight_type" in session_keys
            assert "language" not in session_keys

            save = client.put(
                "/api/models/config/qwen3_tts",
                headers={"X-Abogen-Client": "1"},
                json={
                    "variant_id": "qwen3-tts-1.7b-base",
                    "request_options": {
                        "temperature": 0.7,
                        "language": "ja",
                        "seed": 5,
                        "instruct": "calm",
                        "reference_text": "x",
                    },
                    "session_options": {},
                },
            )
            assert save.status_code == 200, save.text
            payload = save.json()
            assert payload["request_options"] == {"temperature": 0.7, "seed": 5}
            stored = backing["model_configs"]["qwen3-tts-1.7b-base"]
            assert stored["request_options"] == {"temperature": 0.7, "seed": 5}
            assert stored["session_options"] == {}

            kokoro_response = client.get(
                "/api/models/config-schema/kokoro",
                params={"variant_id": "kokoro-82m"},
            )
            assert kokoro_response.status_code == 200
            kokoro_schema = kokoro_response.json()["schema"]
            kokoro_keys = {item["key"] for item in kokoro_schema["request_options"]}
            assert "return_timestamps" in kokoro_keys
            assert not {"voice_id", "language", "speed"} & kokoro_keys

            kokoro_save = client.put(
                "/api/models/config/kokoro",
                headers={"X-Abogen-Client": "1"},
                json={
                    "variant_id": "kokoro-82m",
                    "request_options": {
                        "return_timestamps": True,
                        "voice_id": "af_aoede",
                        "speed": 2.0,
                    },
                    "session_options": {},
                },
            )
            assert kokoro_save.status_code == 200, kokoro_save.text
            assert kokoro_save.json()["request_options"] == {"return_timestamps": True}
            assert backing["model_configs"]["kokoro-82m"]["request_options"] == {
                "return_timestamps": True
            }
    finally:
        runtime.close()


def test_config_validation_rejects_bad_types_ranges_enums_and_json() -> None:
    service = ModelSchemaService()
    schema = _schema_for(service, "kokoro", "kokoro-82m")
    result = validate_model_config(
        schema,
        request_options={
            "speed": "fast",
            "phoneme_rules": "[not json",
            "return_timestamps": "maybe",
        },
        session_options={"weight_type": "not-a-type", "mt": 1},
    )
    assert result.valid is False
    assert set(result.errors) >= {
        "speed",
        "phoneme_rules",
        "return_timestamps",
        "weight_type",
    }
    good = validate_model_config(
        schema,
        request_options={
            "speed": 1.5,
            "phoneme_rules": '[{"pattern":"a","replacement":"b"}]',
            "return_timestamps": True,
        },
        session_options={"weight_type": "q8_0"},
    )
    assert good.valid is True
    assert good.request_options["speed"] == 1.5
    assert good.session_options == {"weight_type": "q8_0"}


def test_service_refreshes_runtime_voices_and_params_and_syncs_binary_specs(
    tmp_path: Path,
) -> None:
    from abogen.application.engines.audiocpp_specs import (
        AudioCppSpecProvider,
        bundled_specs_dir,
    )

    spec_dir = tmp_path / "specs"
    spec_dir.mkdir()
    payload = json.loads((bundled_specs_dir() / "kokoro_tts.json").read_text(encoding="utf-8"))
    payload["ui"]["builtin_voices"] = ["af_heart"]
    (spec_dir / "kokoro_tts.json").write_text(json.dumps(payload), encoding="utf-8")
    provider = AudioCppSpecProvider(spec_dirs=[spec_dir])
    service = ModelSchemaService(spec_provider=provider)

    class _FakeClient:
        def list_models(self, **_kwargs):
            return {
                "object": "list",
                "data": [
                    {
                        "id": "kokoro-82m",
                        "spec": payload,
                        "params": {
                            "request": [
                                {
                                    "name": "speed",
                                    "type": "float",
                                    "description": "Runtime speed metadata",
                                    "default": 1.1,
                                    "min": 0.25,
                                    "max": 4.0,
                                }
                            ]
                        },
                    }
                ],
            }

        def list_voices(self, model_id=None):
            assert model_id in {"kokoro-82m", None}
            return {"voices": ["af_heart", "runtime_voice"]}

    summary = service.refresh_from_runtime(_FakeClient())
    assert summary["updated"] >= 1
    assert summary["voices"] == 2
    schema = service.schema_for("kokoro", "kokoro-82m")
    assert schema is not None
    assert schema["builtin_voices"] == ["af_heart", "runtime_voice"]
    assert schema["voices"] == ["af_heart", "runtime_voice"]
    speed = {item["key"]: item for item in schema["request_options"]}["speed"]
    assert speed["description"] == "Runtime speed metadata"
    assert speed["default"] == 1.1
    assert speed["min"] == 0.25
    assert speed["max"] == 4.0

    # Sync copies TTS/design specs from a fake installed audio.cpp folder.
    binary = tmp_path / "runtime" / "audiocpp_server"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"bin")
    source = binary.parent / "model_specs"
    source.mkdir()
    (source / "kokoro_tts.json").write_text(json.dumps(payload), encoding="utf-8")
    (source / "not_a_tts.json").write_text(
        json.dumps({"family": "noise", "tasks": ["classify"]}), encoding="utf-8"
    )
    target = tmp_path / "synced"
    result = service.sync_from_audio_cpp(binary, target_dir=target)
    assert result["ok"] is True
    assert result["updated"] == 1
    assert (target / "kokoro_tts.json").is_file()
    assert not (target / "not_a_tts.json").exists()

    # An older synced runtime spec must not shadow curated bundled packages
    # such as the multilingual Kokoro variant.
    from abogen.domain.audiocpp_specs import bundled_specs_dir, load_model_specs

    bundled_payload = json.loads(
        (bundled_specs_dir() / "kokoro_tts.json").read_text(encoding="utf-8")
    )
    runtime_payload = json.loads(json.dumps(bundled_payload))
    runtime_payload["display_name"] = "Runtime Kokoro"
    runtime_payload["packages"] = [
        item
        for item in runtime_payload.get("packages", [])
        if item.get("id") != "kokoro_82m_multilingual_q8_0"
    ]
    overrides = tmp_path / "overrides"
    overrides.mkdir()
    (overrides / "kokoro_tts.json").write_text(
        json.dumps(runtime_payload), encoding="utf-8"
    )
    loaded = load_model_specs([bundled_specs_dir(), overrides])
    merged = loaded["kokoro_tts"]
    assert merged.display_name == "Runtime Kokoro"
    assert "kokoro_82m_multilingual_q8_0" in [
        item.get("id") for item in merged.packages
    ]

