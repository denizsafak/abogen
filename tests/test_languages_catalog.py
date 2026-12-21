"""Verify every language across all local engines resolves to a full name and flag key."""

from __future__ import annotations

import re

from abogen.domain.engine_manifest import ENGINE_MANIFESTS
from abogen.domain.languages import (
    describe_language,
    describe_languages,
    normalize_language_code,
)

_RAW_CODE_RE = re.compile(r"^[a-z]{2,3}$")


def test_every_engine_language_resolves_to_full_name_and_country() -> None:
    assert len(ENGINE_MANIFESTS) >= 60
    for engine in ENGINE_MANIFESTS:
        items = describe_languages(engine.languages)
        assert items, f"Engine {engine.id} has no described languages"
        for item in items:
            label = str(item.get("label") or "").strip()
            country = str(item.get("country") or "").strip()
            assert label, f"Empty label for {engine.id}: {item}"
            assert not _RAW_CODE_RE.match(label), (
                f"Engine {engine.id} exposed raw language code as label: {label!r}"
            )
            assert country, f"Missing country key for {engine.id}: {item}"


def test_english_name_aliases_and_descriptive_multilingual_strings() -> None:
    assert normalize_language_code("Chinese") == "zh"
    assert normalize_language_code("Japanese") == "ja"
    assert normalize_language_code("Cantonese") == "yue"
    assert normalize_language_code("Turkish") == "tr"
    assert normalize_language_code("600+ languages") == ""
    assert normalize_language_code("80+ languages") == ""

    multi = describe_language("600+ languages")
    assert multi is not None
    assert multi["multilingual"] is True
    assert multi["label"] == "646 languages"
    assert multi["country"] == "na"

    collapsed = describe_languages(["Chinese", "English", "ZH_Anhui", "ZH_Sichuan"])
    assert len(collapsed) == 2
    zh = next(item for item in collapsed if item["code"] == "zh")
    assert zh["label"] == "Chinese"
    assert zh["dialects_count"] == 2
    assert zh["country"] == "cn"


def test_omnivoice_646_language_catalog_and_resolution() -> None:
    from abogen.adapters.http.routers.providers import _provider_supported_languages
    from abogen.domain.languages import (
        load_omnivoice_languages,
        native_name_for_code,
        omnivoice_label_for_code,
        resolve_omnivoice_language,
        resolve_supported_language,
    )
    from abogen.tts_plugin.audiocpp_engine import audiocpp_language_for

    catalog = load_omnivoice_languages()
    assert len(catalog) == 646
    codes = {item["code"] for item in catalog}
    assert {"en", "zh", "arb", "fil", "kab", "arz", "yue", "tr", "ja", "ko"}.issubset(codes)
    assert all(item["code"] and item["label"] and item["native_name"] for item in catalog)

    assert native_name_for_code("tr") == "Türkçe"
    assert native_name_for_code("ab") == "Аԥсшәа"
    assert native_name_for_code("ady") == "Адыгабзэ"
    assert native_name_for_code("kab") == "Taqbaylit"

    provider_langs = _provider_supported_languages("omnivoice", [])
    assert len(provider_langs) == 646
    assert any(
        item["code"] == "kab"
        and item["label"] == "Kabyle"
        and item.get("native_name") == "Taqbaylit"
        for item in provider_langs
    )
    assert any(
        item["code"] == "tr"
        and item["label"] == "Turkish"
        and item.get("native_name") == "Türkçe"
        for item in provider_langs
    )

    # Full-name lookup works for ISO 639-3 codes too
    assert omnivoice_label_for_code("kab") == "Kabyle"
    assert omnivoice_label_for_code("arz") == "Egyptian Arabic"
    assert describe_language("kab")["label"] == "Kabyle"

    # Cross-code synthesis mapping for OmniVoice
    assert resolve_omnivoice_language("ar") == "arb"
    assert resolve_omnivoice_language("tl") == "fil"
    assert resolve_omnivoice_language("en-US") == "en"
    assert resolve_omnivoice_language("kab") == "kab"
    assert resolve_omnivoice_language("Kabyle") == "kab"
    assert audiocpp_language_for("omnivoice", "ar") == "arb"
    assert audiocpp_language_for("omnivoice", "tl") == "fil"
    assert audiocpp_language_for("omnivoice", "en-US") == "en"
    assert audiocpp_language_for("omnivoice", "kab") == "kab"

    # Provider switching preserves equivalent ar <-> arb and tl <-> fil
    assert resolve_supported_language("ar", ["en", "arb", "tr"]) == "arb"
    assert resolve_supported_language("arb", ["en", "ar", "tr"]) == "ar"
    assert resolve_supported_language("tl", ["en", "fil"]) == "fil"
    assert resolve_supported_language("fil", ["en", "tl"]) == "tl"


def test_auto_and_multilingual_engines_expose_primary_languages() -> None:
    from abogen.adapters.http.routers.providers import _provider_supported_languages
    from abogen.domain.languages import describe_engine_languages, engine_language_count

    fish_items = describe_engine_languages("fish_audio", ["80+ languages"])
    fish_codes = [item["code"] for item in fish_items]
    assert "en" in fish_codes and "zh" in fish_codes and "ja" in fish_codes
    assert all(not item["multilingual"] for item in fish_items)
    assert engine_language_count("fish_audio", ["80+ languages"]) == 80

    higgs_items = describe_engine_languages("higgs_audio_tts", ["100+ languages"])
    assert all(not item["multilingual"] for item in higgs_items)
    assert engine_language_count("higgs_audio_tts", ["100+ languages"]) == 100

    omni_items = describe_engine_languages("omnivoice", ["600+ languages"])
    assert all(not item["multilingual"] for item in omni_items)
    assert engine_language_count("omnivoice", ["600+ languages"]) == 646

    drama_items = describe_engine_languages("fish_drama3", ["auto"])
    assert any(item["code"] == "en" for item in drama_items)
    assert engine_language_count("fish_drama3", ["auto"]) == 30

    # Voices/Settings language picker gets full concrete lists (80 / 100 / 30), not en-US
    fish_supported = _provider_supported_languages("fish_audio", [])
    assert len(fish_supported) == 80
    assert any(item["code"] == "ja" for item in fish_supported)
    assert len(_provider_supported_languages("higgs_audio_tts", [])) == 100
    assert len(_provider_supported_languages("fish_drama3", [])) == 30
