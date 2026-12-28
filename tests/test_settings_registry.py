"""Tests for domain/settings_core.py - SETTINGS_REGISTRY contract."""

from abogen.domain.settings_core import (
    SETTINGS_REGISTRY,
    SETTING_KEYS,
    GUI_ONLY_KEYS,
    SHARED_KEYS,
    BOOLEAN_SETTINGS,
    FLOAT_SETTINGS,
    INT_SETTINGS,
    get_setting,
    is_setting_visible,
    validate_setting,
    settings_defaults,
    settings_schema,
    all_settings_defaults,
    coerce_bool,
    coerce_int,
    coerce_float,
    Setting,
)


class TestSettingSchema:
    def test_coerce_bool_from_str(self):
        s = Setting("x", bool, False)
        assert s.coerce("true") is True
        assert s.coerce("false") is False
        assert s.coerce("1") is True
        assert s.coerce("on") is True
        assert s.coerce(None) is False

    def test_coerce_int_with_bounds(self):
        s = Setting("x", int, 5, min_value=2, max_value=10)
        assert s.coerce(7) == 7
        assert s.coerce(1) == 2  # clamped to min
        assert s.coerce(20) == 10  # clamped to max
        assert s.coerce("abc") == 5  # fallback to default

    def test_coerce_float_with_bounds(self):
        s = Setting("x", float, 1.0, min_value=0.5, max_value=3.0)
        assert s.coerce(2.5) == 2.5
        assert s.coerce(0.1) == 0.5
        assert s.coerce(5.0) == 3.0

    def test_coerce_str_valid_values(self):
        s = Setting("x", str, "a", valid_values=("a", "b", "c"))
        assert s.coerce("a") == "a"
        assert s.coerce("b") == "b"
        assert s.coerce("x") == "a"  # invalid, fallback
        assert s.coerce("") == "a"  # empty, fallback

    def test_coerce_list(self):
        s = Setting("x", list, [])
        assert s.coerce([1, 2]) == [1, 2]
        assert s.coerce((1, 2)) == [1, 2]
        assert s.coerce(None) == []


class TestRegistry:
    def test_no_duplicate_keys(self):
        keys = [s.key for s in SETTINGS_REGISTRY]
        assert len(keys) == len(set(keys))

    def test_all_settings_have_valid_type(self):
        valid_types = {bool, int, float, str, list, dict}
        for s in SETTINGS_REGISTRY:
            assert s.type_ in valid_types, f"{s.key} has invalid type {s.type_}"

    def test_min_less_than_max(self):
        for s in SETTINGS_REGISTRY:
            if s.min_value is not None and s.max_value is not None:
                assert s.min_value <= s.max_value, f"{s.key}: min > max"

    def test_default_matches_type(self):
        for s in SETTINGS_REGISTRY:
            default = s.default() if callable(s.default) else s.default
            if default is not None:
                assert isinstance(default, s.type_), (
                    f"{s.key}: default {default!r} is not {s.type_.__name__}"
                )

    def test_settings_excludes_gui_only(self):
        d = settings_defaults()
        for key in GUI_ONLY_KEYS:
            assert key not in d, f"gui_only key '{key}' should not be in settings_defaults()"

    def test_all_settings_includes_gui_only(self):
        d = all_settings_defaults()
        for s in SETTINGS_REGISTRY:
            assert s.key in d, f"missing key '{s.key}' in all_settings_defaults()"

    def test_coercion_consistency(self):
        """Every boolean setting should coerce 'true' to True."""
        for s in SETTINGS_REGISTRY:
            if s.type_ is bool:
                assert s.coerce("true") is True, f"{s.key} should coerce 'true' to True"


class TestValidation:
    def test_valid_output_format(self):
        ok, msg = validate_setting("output_format", "wav")
        assert ok

    def test_invalid_output_format(self):
        ok, msg = validate_setting("output_format", "xxx")
        assert not ok
        assert "xxx" in msg

    def test_valid_int_range(self):
        ok, _ = validate_setting("silence_between_chapters", 2.0)
        assert ok

    def test_invalid_int_below_min(self):
        ok, msg = validate_setting("silence_between_chapters", -1)
        assert not ok

    def test_unknown_setting(self):
        ok, msg = validate_setting("nonexistent_key", "value")
        assert not ok
        assert "Unknown" in msg


class TestEnrichedSchema:
    def test_tts_model_registered(self):
        s = get_setting("tts_model")
        assert s is not None
        assert s.type_ is str
        assert s.category == "voice"

    def test_schema_exposes_beginner_metadata(self):
        schema = settings_schema()
        by_key = {entry["key"]: entry for entry in schema}
        for key in ("tts_provider", "tts_model", "save_mode", "max_subtitle_words"):
            assert key in by_key
            entry = by_key[key]
            assert entry["label"]
            assert entry["help_text"]
            assert isinstance(entry["keywords"], list)
            assert isinstance(entry["advanced"], bool)
            assert entry["option_labels"] is None or isinstance(entry["option_labels"], dict)

        assert isinstance(by_key["save_mode"]["option_labels"], dict)
        assert isinstance(by_key["output_format"]["option_labels"], dict)

        for entry in schema:
            assert entry["label"], f"{entry['key']} missing label"
            if entry["key"] in SHARED_KEYS and not entry["advanced"]:
                assert entry["help_text"], f"{entry['key']} missing help_text"


class TestSettingVisibility:
    def test_llm_children_hidden_when_base_url_empty_or_whitespace(self):
        for key in ("llm_api_key", "llm_model", "llm_timeout", "llm_prompt"):
            assert is_setting_visible(key, {"llm_base_url": ""}) is False
            assert is_setting_visible(key, {"llm_base_url": None}) is False
            assert is_setting_visible(key, {"llm_base_url": "   "}) is False
            assert is_setting_visible(key, {}) is False
            assert is_setting_visible(key, {"llm_base_url": "http://localhost:11434/v1"}) is True

    def test_subtitle_and_apostrophe_children_follow_parent(self):
        assert is_setting_visible("max_subtitle_words", {"subtitle_mode": "Disabled"}) is False
        assert is_setting_visible("max_subtitle_words", {"subtitle_mode": "Sentence"}) is True
        for key in (
            "normalization_apostrophes_contractions",
            "normalization_apostrophes_plural_possessives",
            "normalization_apostrophes_sibilant_possessives",
            "normalization_apostrophes_decades",
            "normalization_apostrophes_leading_elisions",
        ):
            assert is_setting_visible(key, {"normalization_apostrophe_mode": "off"}) is False
            assert is_setting_visible(key, {"normalization_apostrophe_mode": "spacy"}) is True

    def test_contraction_sub_toggles_follow_parent(self):
        for key in (
            "normalization_contraction_aux_be",
            "normalization_contraction_aux_have",
            "normalization_contraction_modal_will",
            "normalization_contraction_modal_would",
            "normalization_contraction_negation_not",
            "normalization_contraction_let_us",
        ):
            assert is_setting_visible(key, {"normalization_apostrophes_contractions": False}) is False
            assert is_setting_visible(key, {"normalization_apostrophes_contractions": True}) is True

    def test_year_style_follows_normalization_numbers(self):
        assert is_setting_visible("normalization_numbers_year_style", {"normalization_numbers": False}) is False
        assert is_setting_visible("normalization_numbers_year_style", {"normalization_numbers": True}) is True
