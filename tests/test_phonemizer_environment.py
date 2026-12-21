"""Automatic eSpeak NG / Japanese MeCab + UniDic provisioning contracts."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from abogen.application.engines import phonemizer_environment as pe
from abogen.application.engines.audiocpp_manager import AudioCppEngineManager
from abogen.application.engines.audiocpp_server import AudioCppServerClient


def _touch(path: Path, data: bytes = b"stub") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_espeak_resolution_priority_override_static_system_loader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pe, "_espeak_system_library_candidates", lambda *a, **k: [])
    monkeypatch.setattr(pe, "_espeak_system_data_candidates", lambda *a, **k: [])
    manual_lib = _touch(tmp_path / "manual" / "libespeak-ng.so.1")
    manual_data = tmp_path / "manual" / "espeak-ng-data"
    (manual_data / "phontab").parent.mkdir(parents=True, exist_ok=True)
    (manual_data / "phontab").write_text("stub", encoding="utf-8")
    binary = _touch(tmp_path / "bin" / "audiocpp_server")
    _touch(binary.parent / "espeak-ng-data.bin")
    loader_lib = _touch(tmp_path / "loader" / "libespeak-ng.so")
    loader_data = tmp_path / "loader" / "espeak-ng-data"
    loader_data.mkdir(parents=True)

    manual = pe.resolve_espeak(
        binary_path=binary,
        override_library=str(manual_lib),
        override_data=str(manual_data),
        loader_lookup=lambda: (str(loader_lib), str(loader_data)),
    )
    assert manual.available and manual.source == "manual"
    assert manual.library_path == str(manual_lib.resolve())
    assert manual.data_path == str(manual_data.resolve())

    static = pe.resolve_espeak(
        binary_path=binary,
        loader_lookup=lambda: (str(loader_lib), str(loader_data)),
    )
    assert static.available and static.source == "static"
    assert static.data_path.endswith("espeak-ng-data.bin")

    system_lib = _touch(tmp_path / "system" / "libespeak-ng.so.1")
    system_data = tmp_path / "system" / "espeak-ng-data"
    system_data.mkdir(parents=True)
    monkeypatch.setattr(
        pe, "_espeak_system_library_candidates", lambda *a, **k: [str(system_lib)]
    )
    monkeypatch.setattr(
        pe, "_espeak_system_data_candidates", lambda *a, **k: [str(system_data)]
    )
    no_static_binary = _touch(tmp_path / "clean" / "audiocpp_server")
    system = pe.resolve_espeak(
        binary_path=no_static_binary,
        loader_lookup=lambda: (str(loader_lib), str(loader_data)),
    )
    assert system.available and system.source == "system"
    assert system.library_path == str(system_lib.resolve())

    monkeypatch.setattr(pe, "_espeak_system_library_candidates", lambda *a, **k: [])
    monkeypatch.setattr(pe, "_espeak_system_data_candidates", lambda *a, **k: [])
    loader = pe.resolve_espeak(
        binary_path=no_static_binary,
        loader_lookup=lambda: (str(loader_lib), str(loader_data)),
    )
    assert loader.available and loader.source == "espeakng-loader"
    assert loader.library_path == str(loader_lib.resolve())
    assert loader.data_path == str(loader_data.resolve())


def test_espeak_invalid_manual_override_reports_reason(tmp_path: Path) -> None:
    result = pe.resolve_espeak(
        override_library=str(tmp_path / "missing.so"),
        loader_lookup=lambda: ("", ""),
    )
    assert result.available is False
    assert result.source == "manual"
    assert "does not exist" in result.reason


def test_mecab_library_symbol_validation_accepts_only_real_abi(
    tmp_path: Path,
) -> None:
    library_path = _touch(tmp_path / "libmecab.so.2")

    class _GoodLibrary:
        mecab_new2 = object()

    ok, reason = pe.validate_mecab_library(
        library_path, loader=lambda _path: _GoodLibrary()
    )
    assert ok is True and reason == ""

    class _OldOnlyLibrary:
        mecab_new = object()

    ok_old, _ = pe.validate_mecab_library(
        library_path, loader=lambda _path: _OldOnlyLibrary()
    )
    assert ok_old is True

    class _WrongLibrary:
        pass

    ok_bad, reason_bad = pe.validate_mecab_library(
        library_path, loader=lambda _path: _WrongLibrary()
    )
    assert ok_bad is False
    assert "mecab_new2" in reason_bad

    def _raise(_path: str):
        raise OSError("not a shared library")

    ok_raise, reason_raise = pe.validate_mecab_library(
        library_path, loader=_raise
    )
    assert ok_raise is False
    assert "could not be loaded" in reason_raise


def test_japanese_backend_selects_native_or_client_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    resolver = pe.PhonemizerEnvironmentResolver(settings_provider=lambda: {})
    embedded = _touch(
        tmp_path / "kokoro-82m-multilingual-q8_0.gguf",
        b"GGUF metadata unidic/dicrc",
    )
    compact = _touch(
        tmp_path / "kokoro-82m-q8_0.gguf",
        b"GGUF metadata g2p/ja.json",
    )
    good_mecab = pe.MecabResolution(True, "wheel", "/tmp/libmecab.so.2")
    missing_mecab = pe.MecabResolution(False, "missing", reason="missing")

    monkeypatch.setattr(resolver, "resolve_mecab", lambda **_k: good_mecab)
    native = resolver.resolve_japanese(model_path=embedded)
    assert native.backend == "native-libmecab+embedded-unidic"
    assert native.available is True

    monkeypatch.setattr(resolver, "resolve_mecab", lambda **_k: missing_mecab)
    monkeypatch.setattr(pe, "client_japanese_g2p_available", lambda: True)
    fallback = resolver.resolve_japanese(model_path=embedded)
    assert fallback.backend == "client-phonemes-fallback"
    assert fallback.available is True

    mixed = resolver.resolve_japanese(model_path=compact)
    assert mixed.backend == "client-phonemes-fallback"
    assert mixed.model_embedded_unidic is False

    monkeypatch.setattr(pe, "client_japanese_g2p_available", lambda: False)
    unavailable = resolver.resolve_japanese(model_path=compact)
    assert unavailable.backend == "unavailable"
    assert unavailable.available is False


def test_manager_environment_is_injected_into_server_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = AudioCppEngineManager(
        runtimes_dir=tmp_path / "runtimes",
        models_dir=tmp_path / "models",
        settings_provider=lambda: {},
    )
    binary = _touch(tmp_path / "runtimes" / "audio-cpp" / "0.9.8" / "audiocpp_server")
    monkeypatch.setattr(
        manager,
        "_phonemizer_resolver",
        lambda: SimpleNamespace(
            environment=lambda: {
                pe.ESPEAK_ENV_LIBRARY: "/opt/lib/libespeak-ng.so",
                pe.ESPEAK_ENV_DATA: "/opt/share/espeak-ng-data",
                pe.MECAB_ENV_LIBRARY: "/opt/lib/libmecab.so.2",
            }
        ),
    )
    monkeypatch.setattr(manager, "binary_path", lambda: binary)
    captured: dict = {}

    def _factory(**kwargs):
        captured.update(kwargs)
        return AudioCppServerClient(**kwargs)

    manager._server_factory = _factory
    client = manager._make_server_client()
    assert captured["env"][pe.ESPEAK_ENV_LIBRARY] == "/opt/lib/libespeak-ng.so"
    assert captured["env"][pe.ESPEAK_ENV_DATA] == "/opt/share/espeak-ng-data"
    assert captured["env"][pe.MECAB_ENV_LIBRARY] == "/opt/lib/libmecab.so.2"
    assert client.env[pe.ESPEAK_ENV_DATA] == "/opt/share/espeak-ng-data"


def test_japanese_g2p_produces_kokoro_phonemes_and_chunks() -> None:
    from abogen.domain.japanese_g2p import (
        japanese_text_to_kokoro_phonemes,
        normalize_japanese_numbers,
        split_kokoro_phoneme_chunks,
        tokenize_japanese,
    )

    assert normalize_japanese_numbers("2026") == "二千二十六"
    assert tokenize_japanese("こんにちは、世界。")
    phonemes = japanese_text_to_kokoro_phonemes("こんにちは、世界。")
    assert "ko" in phonemes
    assert "," in phonemes
    assert "." in phonemes
    chunks = split_kokoro_phoneme_chunks("a" * 1200, max_symbols=510)
    assert len(chunks) == 3
    assert all(0 < len(chunk) <= 510 for chunk in chunks)


def test_local_ipa_hints_normalize_espeak_and_japanese_g2p() -> None:
    from abogen.application.engines.forced_alignment import (
        local_ipa_hints,
        normalize_ipa,
    )

    assert normalize_ipa("t͡ʃɜːɹ") == normalize_ipa("tʃəɹ")
    assert normalize_ipa("ᵻlˈɛktɹɑːn") == "ilektran"

    english = local_ipa_hints(["Dr.", "$12.50", "2026"], "en-US")
    assert len(english) == 3
    assert all(english)
    assert "d" in normalize_ipa(english[0])
    assert "t" in normalize_ipa(english[2])

    japanese = local_ipa_hints(["こんにちは", "世界"], "ja")
    assert len(japanese) == 2
    assert "ko" in normalize_ipa(japanese[0])
    assert "sekai" in normalize_ipa(japanese[1])
    assert local_ipa_hints([], "en-US") == []


def test_engine_kokoro_japanese_uses_supplied_phonemes_and_timestamps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io
    import wave
    from pathlib import Path

    from abogen.application.engines.audiocpp_server import AudioCppTaskResult
    from abogen.domain import gguf_registry
    from abogen.tts_plugin.audiocpp_engine import AudioCppEngine
    from abogen.tts_plugin.types import (
        AudioFormat,
        ParameterValues,
        SynthesisRequest,
        VoiceSelection,
    )

    def _wav() -> bytes:
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(24000)
            handle.writeframes(b"\x00\x00" * 2400)
        return buffer.getvalue()

    class _Client:
        active_model_id = "kokoro-82m"
        is_running = True

        def __init__(self) -> None:
            self.calls: list[dict] = []

        def run_task(self, model_id, request, *, cancel_event=None):
            self.calls.append(dict(request))
            return AudioCppTaskResult(
                audio=_wav(),
                sample_rate=24000,
                text=str(request.get("text") or ""),
            )

    class _Manager:
        def __init__(self) -> None:
            self.client = _Client()
            self._active_variant_id = "kokoro-82m"

        def prepare_model(self, **kwargs):
            variant_id = kwargs.get("variant_id") or "kokoro-82m"
            return (
                self.client,
                "kokoro-82m",
                Path("/tmp/fake.gguf"),
                gguf_registry.get_model(variant_id),
            )

        def japanese_status(self, **_kwargs):
            return {"backend": "client-phonemes-fallback", "available": True}

        def unload_active_model(self):
            return {"unloaded": []}

    monkeypatch.setattr(
        "abogen.utils.load_config",
        lambda: {
            "model_configs": {
                "kokoro-82m": {
                    "request_options": {
                        "language": "en-us",
                        "speed": 2.0,
                        "voice_id": "af_heart",
                    }
                }
            }
        },
    )
    manager = _Manager()
    engine = AudioCppEngine(
        "kokoro", variant_id="kokoro-82m", manager=manager, language="ja"
    )
    session = engine.createSession()
    result = session.synthesize(
        SynthesisRequest(
            text="こんにちは、世界。",
            voice=VoiceSelection(source="builtin", key="jf_alpha"),
            parameters=ParameterValues(
                values={"language": "ja", "return_timestamps": True}
            ),
            format=AudioFormat(mime="audio/wav", extension="wav"),
        )
    )
    assert result.segments
    payload = manager.client.calls[-1]
    assert payload["language"] == "ja"
    assert isinstance(payload["options"]["phonemes"], list)
    assert payload["options"]["phonemes"]
    assert payload["options"]["return_timestamps"] is True
    assert "speed" not in payload["options"]
    assert payload["language"] == "ja"
    assert payload["voice_id"] == "jf_alpha"
    session.dispose()
    engine.dispose()
