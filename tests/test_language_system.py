"""Tests for the shared canonical language mapping and provider resolution."""

from __future__ import annotations

from abogen.adapters.http.routers.providers import (
    _api_supported_languages,
    _provider_supported_languages,
)
from abogen.domain.languages import (
    language_base_key,
    normalize_language_code,
    resolve_supported_language,
)


def test_language_codes_normalize_aliases_and_regions() -> None:
    assert normalize_language_code("pt_br") == "pt-BR"
    assert normalize_language_code("EN-gb") == "en-GB"
    assert normalize_language_code("iw") == "he"
    assert normalize_language_code("nb") == "no"
    assert normalize_language_code("600+ languages") == ""
    assert language_base_key("en-US") == "en"
    assert language_base_key("pt-BR") == "pt"
    assert language_base_key("yue") == "yue"


def test_resolve_supported_language_maps_equivalents_and_falls_back() -> None:
    qwen = ["en", "ja", "zh"]
    assert resolve_supported_language("en-US", qwen) == "en"
    assert resolve_supported_language("zh-CN", qwen) == "zh"
    assert resolve_supported_language("ja", qwen) == "ja"
    assert resolve_supported_language("fr", qwen) == "en"
    assert resolve_supported_language("tr", qwen) == "en"

    kokoro = ["en-US", "en-GB", "pt-BR"]
    assert resolve_supported_language("en", kokoro) == "en-US"
    assert resolve_supported_language("en-GB", kokoro) == "en-GB"
    assert resolve_supported_language("pt", kokoro) == "pt-BR"
    assert resolve_supported_language("tr", kokoro) == "en-US"

    assert resolve_supported_language("tr", ["ja", "de"]) == "ja"


def test_api_multilingual_voices_expose_concrete_supported_languages() -> None:
    languages = _api_supported_languages(
        [
            {
                "id": "nova",
                "language": "na",
                "language_label": "Multilingual",
                "languages": ["en", "tr", "es"],
            }
        ]
    )
    codes = [item["code"] for item in languages]
    assert codes == ["en", "tr", "es"]
    assert all(item["code"] != "na" for item in languages)


def test_model_language_lists_are_normalized_unique() -> None:
    languages = _provider_supported_languages("kokoro", [])
    codes = [item["code"] for item in languages]
    assert codes[0] == "en-US"
    assert len(codes) == len(set(codes))
    assert all(code.lower() == code or "-" in code for code in codes)
