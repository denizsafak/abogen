"""Shared settings core.

Defines the SETTINGS_REGISTRY - the single source of truth for all settings.
Every setting has a key, type, default, validation rules, and UI scope.
Both Web UI and Desktop GUI must reference this registry.
"""

from __future__ import annotations

import copy
import hashlib
import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Dict, Mapping, Optional, Tuple

from abogen.constants import (
    LANGUAGE_LABELS,
    KOKORO_CODE_LABELS,
    SUBTITLE_FORMATS,
    SUPPORTED_SOUND_FORMATS,
)
from abogen.tts_plugin.utils import get_default_voice
from abogen.domain.normalization.normalization_settings import (
    DEFAULT_LLM_PROMPT,
    environment_llm_defaults,
)


if TYPE_CHECKING:
    from abogen.integrations.audiobookshelf import AudiobookshelfConfig


# ── Schema ───────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Setting:
    """Contract for a single setting.

    Attributes:
        key: Config dict key (e.g. "output_format").
        type_: Python type (bool, int, float, str, list).
        default: Default value or callable returning one.
        min_value: Minimum for numeric types.
        max_value: Maximum for numeric types.
        valid_values: Allowed values for str types (None = any).
        gui_only: True if only used by PyQt Desktop GUI.
        web_only: True if only used by Web UI.
        scope: Unified target scope ("all", "desktop", "server").
        category: Logical settings section for UI grouping.
        ui_widget: Optional UI widget hint ("toggle", "select", "slider",
            "number", "text", "secret", "textarea", "list").
        normalizer: Optional callable(value, default) -> normalized_value.
        description: Human-readable explanation.
        label: Short plain-English UI title.
        help_text: Beginner-friendly guidance shown under the setting.
        option_labels: Optional mapping of option value -> human-readable label.
        keywords: Extra search keywords for instant settings search.
        advanced: True if hidden under an "Advanced" disclosure by default.
        step: Slider/stepper increment for numeric widgets.
        unit: Display suffix for numeric values (for example ``"x"``).
        presets: Quick-pick values shown beside a numeric slider.
        hidden_in_settings: True when the setting is edited somewhere
            other than a generic Settings row (engine pop-up, voice
            picker, internal list). It still lives in the registry.
        visible_when: Optional dependency rule of the form
            ``{"key": <parent key>, "equals": <value>}`` or
            ``{"key": <parent key>, "not_equals": <value>}``. The setting
            is shown only while the parent setting satisfies the rule;
            its saved value is kept (but unused) while hidden. This is
            the one shared parent/child mechanism for every page.
    """
    key: str
    type_: type
    default: Any
    min_value: float | None = None
    max_value: float | None = None
    valid_values: tuple[Any, ...] | None = None
    gui_only: bool = False
    web_only: bool = False
    scope: str = "all"
    category: str = "general"
    ui_widget: str = ""
    normalizer: Callable | None = None
    description: str = ""
    label: str = ""
    help_text: str = ""
    option_labels: dict[str, str] | None = None
    keywords: tuple[str, ...] = ()
    advanced: bool = False
    visible_when: dict[str, Any] | None = None
    step: float | None = None
    unit: str = ""
    presets: tuple[Any, ...] | None = None
    hidden_in_settings: bool = False

    def resolved_widget(self) -> str:
        """Return explicit ui_widget or infer a default widget from schema."""
        if self.ui_widget:
            return self.ui_widget
        if self.type_ is bool:
            return "toggle"
        if self.type_ is str:
            return "select" if self.valid_values else "text"
        if self.type_ in (int, float):
            return "number"
        if self.type_ is list:
            return "list"
        return "text"

    def coerce(self, value: Any, fallback: Any | None = None) -> Any:
        """Coerce value to the declared type, returning fallback on failure."""
        fb = fallback if fallback is not None else self.default
        if self.type_ is bool:
            if isinstance(value, bool):
                return value
            if isinstance(value, str):
                return value.lower() in {"true", "1", "yes", "on"}
            if value is None:
                return fb
            return bool(value)
        if self.type_ is int:
            try:
                v = int(value)
            except (TypeError, ValueError):
                return fb
            if self.min_value is not None:
                v = max(int(self.min_value), v)
            if self.max_value is not None:
                v = min(int(self.max_value), v)
            return v
        if self.type_ is float:
            try:
                v = float(value)
            except (TypeError, ValueError):
                return fb
            if self.min_value is not None:
                v = max(self.min_value, v)
            if self.max_value is not None:
                v = min(self.max_value, v)
            return v
        if self.type_ is str:
            if isinstance(value, str):
                v = value.strip()
                if self.valid_values and v not in self.valid_values:
                    return fb
                return v
            return fb
        if self.type_ is list:
            if isinstance(value, (list, tuple, set)):
                return list(value)
            return list(fb() if callable(fb) else (fb or []))
        if self.type_ is dict:
            if isinstance(value, Mapping):
                return dict(value)
            default_obj = fb() if callable(fb) else fb
            return dict(default_obj) if isinstance(default_obj, Mapping) else {}
        return value


# ── Normalizers (used by Setting.normalizer) ─────────────────────────

def _norm_save_mode(value: Any, default: str) -> str:
    if isinstance(value, str):
        if value in SAVE_MODE_LABELS:
            return value
        if value in SAVE_MODE_LABEL_TO_KEY:
            return SAVE_MODE_LABEL_TO_KEY[value]
    return default


def _norm_voice_spec(value: Any, default: str) -> str:
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return default
        spec, profile_name = split_profile_spec(text)
        if profile_name:
            return f"speaker:{profile_name}"
        return spec
    return default


def _norm_speaker_spec(value: Any, default: str) -> str:
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return ""
        spec, profile_name = split_profile_spec(text)
        if profile_name:
            return f"speaker:{profile_name}"
        return spec
    return ""


def _norm_language_list(value: Any, default: list) -> list:
    if isinstance(value, (list, tuple, set)):
        return [code for code in value if isinstance(code, str) and code in KOKORO_CODE_LABELS]
    if isinstance(value, str):
        parts = [item.strip().lower() for item in value.split(",") if item.strip()]
        return [code for code in parts if code in KOKORO_CODE_LABELS]
    return default


def _norm_subtitle_format(value: Any, default: str) -> str:
    raw = str(value or "").strip().lower()
    if raw in {"srt", "vtt", "ass_wide", "ass_narrow", "ass_centered_wide", "ass_centered_narrow"}:
        return raw
    return default


def _norm_stripped_str(value: Any, default: str) -> str:
    return str(value or "").strip()


def _norm_prompt(value: Any, default: str) -> str:
    candidate = str(value or "").strip()
    return candidate if candidate else default


_SUBTITLE_MODE_VALUES = (
    "Disabled", "Line", "Sentence", "Sentence + Comma",
    "Sentence + Highlighting", "1 word", "2 words", "3 words",
    "4 words", "5 words", "6 words", "7 words", "8 words",
    "9 words", "10 words",
)


def _norm_subtitle_mode(value: Any, default: str) -> str:
    raw = str(value or "").strip()
    return raw if raw in _SUBTITLE_MODE_VALUES else default


# ── Registry ─────────────────────────────────────────────────────────

def _default_output_format() -> str:
    return "m4b"


def _default_save_mode() -> str:
    return "default_output" if has_output_override() else "save_next_to_input"


def _default_llm(key: str) -> str:
    return environment_llm_defaults().get(key, "")


SAVE_MODE_LABELS = {
    "save_next_to_input": "Save next to input file",
    "save_to_desktop": "Save to Desktop",
    "choose_output_folder": "Choose output folder",
    "default_output": "Use configured save location",
}

SAVE_MODE_LABEL_TO_KEY = {label: key for key, label in SAVE_MODE_LABELS.items()}


SETTINGS_REGISTRY: list[Setting] = [
    # ── Core output ──────────────────────────────────────────────
    Setting("output_format", str, "m4b",
            valid_values=tuple(SUPPORTED_SOUND_FORMATS),
            category="output",
            label="Output voice format",
            description="Audio output format",
            help_text="m4b (with chapters) is recommended for audiobooks because it embeds chapters and cover art. opus offers the best compression.",
            option_labels={
                "m4b": "m4b (with chapters)",
                "mp3": "mp3",
                "wav": "wav",
                "flac": "flac",
                "opus": "opus (best compression)",
            },
            keywords=("format", "m4b", "mp3", "wav", "flac", "opus", "audio", "file type")),
    Setting("subtitle_format", str, "ass_centered_narrow",
            valid_values=("srt", "vtt", "ass_wide", "ass_narrow", "ass_centered_wide", "ass_centered_narrow"),
            normalizer=_norm_subtitle_format,
            category="subtitles",
            label="Subtitle file format",
            description="File format for generated subtitles",
            help_text="SRT works in almost every player. VTT is great for browsers. ASS adds rich styling and word-by-word highlighting.",
            option_labels={
                "srt": "SRT (SubRip, universal)",
                "vtt": "VTT (WebVTT)",
                "ass_wide": "ASS (Styled, wide)",
                "ass_narrow": "ASS (Styled, narrow)",
                "ass_centered_wide": "ASS (Centered, wide)",
                "ass_centered_narrow": "ASS (Centered, narrow)",
            },
            keywords=("subtitle", "captions", "srt", "vtt", "ass", "karaoke"),
            visible_when={"key": "subtitle_mode", "not_equals": "Disabled"}),
    Setting("save_mode", str, _default_save_mode,
            normalizer=_norm_save_mode,
            category="output",
            ui_widget="select",
            label="Save location",
            description="Where to save output files",
            help_text="Choose where finished audiobooks and subtitles are written when you start a conversion.",
            option_labels=SAVE_MODE_LABELS,
            keywords=("folder", "directory", "save", "path", "desktop", "output")),
    Setting("output_folder", str, "",
            normalizer=_norm_stripped_str,
            category="output",
            ui_widget="folder",
            label="Output Folder",
            description="Custom folder used when saving to a chosen output folder",
            help_text="Pick a folder where finished audiobooks are saved when 'Choose output folder' is selected.",
            keywords=("folder", "output", "path", "save", "directory"),
            visible_when={"key": "save_mode", "equals": "choose_output_folder"}),
    Setting("book_folders", list, [],
            category="output",
            hidden_in_settings=True,
            label="Main Book Folders",
            description="Folders scanned for books and audiobooks in Library",
            help_text="Folders monitored by your Library so you can browse source books and play local audiobooks.",
            keywords=("folder", "library", "books", "directory")),
    Setting("separate_chapters_format", str, "wav",
            valid_values=("wav", "flac", "mp3", "opus"),
            category="output",
            label="Individual Chapter Format",
            description="Format for separately saved chapters",
            help_text="Audio format used when 'Save each chapter separately' is turned on.",
            option_labels={
                "wav": "WAV (Lossless)",
                "flac": "FLAC (Lossless)",
                "mp3": "MP3 (Compressed)",
                "opus": "Opus (Compact)",
            },
            keywords=("chapters", "split", "format"),
            advanced=True,
            visible_when={"key": "save_chapters_separately", "equals": True}),
    Setting("chunk_level", str, "paragraph",
            valid_values=("paragraph", "sentence"),
            category="text",
            label="Text Grouping",
            description="How chapters are split for character voices",
            help_text="Paragraphs works best for most books. Switch to Sentences if characters trade fast dialogue line by line.",
            option_labels={
                "paragraph": "Paragraphs (Recommended for books)",
                "sentence": "Sentences (Fine-grained dialogue)",
            },
            keywords=("chunk", "paragraph", "sentence", "studio", "dialogue")),

    # ── Voice ────────────────────────────────────────────────────
    Setting("tts_provider", str, "kokoro",
            category="voice",
            ui_widget="voice",
            hidden_in_settings=True,
            label="Voice Engine",
            description="Voice engine of the selected narrator voice",
            help_text="Set together with the narrator voice: the engine always comes from the voice you pick.",
            keywords=("provider", "engine", "kokoro", "supertonic", "openai", "api")),
    Setting("tts_model", str, "",
            normalizer=_norm_stripped_str,
            category="voice",
            ui_widget="voice",
            hidden_in_settings=True,
            label="Voice Model",
            description="Model variant of the selected narrator voice",
            help_text="Set together with the narrator voice when its engine offers more than one model.",
            keywords=("model", "tts", "openai", "kokoro", "supertonic")),
    Setting("speaker_preset", str, "",
            normalizer=_norm_speaker_spec,
            category="voice",
            label="Speaker Preset",
            description="Saved speaker cast or profile",
            help_text="Optional saved speaker cast or profile applied to conversions.",
            keywords=("speaker", "cast", "narrator"),
            advanced=True),
    Setting("voice", str, lambda: get_default_voice("kokoro"),
            normalizer=_norm_voice_spec,
            category="voice",
            ui_widget="voice",
            label="Narrator Voice",
            description="Narrator voice used for audiobooks and previews",
            help_text="Choose the voice that reads your books. The voice engine and model come from the voice you pick.",
            keywords=("voice", "narrator", "speaker", "provider", "engine", "model", "kokoro", "supertonic", "openai", "api")),
    Setting("language", str, "en-US",
            normalizer=_norm_stripped_str,
            category="voice",
            ui_widget="language",
            label="Language",
            description="Spoken language for audiobooks",
            help_text="Sets pronunciation and sentence rules for audiobooks. Change this when your books are in another language.",
            option_labels=dict(LANGUAGE_LABELS),
            keywords=("language", "locale", "english", "spanish", "french")),
    Setting("favorite_voices", list, [],
            category="voice",
            hidden_in_settings=True,
            label="Favorite Voices",
            description="Starred voice identifiers",
            help_text="Voices marked as favorites across providers for quick access.",
            keywords=("voice", "favorite", "star")),
    Setting("disabled_voices", list, [],
            category="voice",
            hidden_in_settings=True,
            label="Hidden Voices",
            description="Voices hidden from quick pickers",
            help_text="Voices disabled from appearing in quick voice selection menus.",
            keywords=("voice", "hidden", "disabled")),
    Setting("speed", float, 1.0, min_value=0.5, max_value=3.0,
            category="voice",
            ui_widget="slider",
            step=0.05, unit="x", presets=(0.85, 1.0, 1.15, 1.25),
            label="Speech Speed",
            description="Speaking speed for every voice engine",
            help_text="1.0x is normal speed. This one setting applies to every local engine and API provider; each engine clamps it to the range it supports.",
            keywords=("speed", "pace", "rate", "fast", "slow")),
    Setting("accepted_engine_licenses", list, [],
            category="voice",
            hidden_in_settings=True,
            label="Accepted Engine Licenses",
            description="Engine license terms accepted on first use",
            help_text="Recorded when you accept an engine's license terms (for example Supertonic's OpenRAIL-M terms) before installing or using its models and voices.",
            keywords=("license", "terms", "acceptance", "openrail", "supertonic")),
    Setting("model_configs", dict, dict,
            category="voice",
            hidden_in_settings=True,
            label="Model Configuration Overrides",
            description="Explicit per-model request and session option overrides",
            help_text="Stores only option values the user explicitly saved for each audio.cpp model, split into request_options and session_options so untouched defaults come from the model JSON.",
            keywords=("model", "engine", "options", "request", "session", "override", "schema")),
    Setting("voice_directions", dict, dict,
            category="voice",
            hidden_in_settings=True,
            label="Preset Voice Directions",
            description="Per-voice delivery directions for built-in preset speakers",
            help_text="Maps each local engine and preset voice id to its optional delivery or emotion direction. Cloned and designed voices store their own direction with the voice.",
            keywords=("voice", "direction", "instruct", "style", "emotion", "preset")),
    Setting("engine_models", dict, dict,
            category="voice",
            hidden_in_settings=True,
            label="Active Engine Weights",
            description="Selected model variant per local TTS engine",
            help_text="Maps each engine ID to the chosen curated variant ID.",
            keywords=("model", "weights", "variant", "quantization", "huggingface")),
    Setting("engine_variant_preferences", dict, dict,
            category="voice",
            hidden_in_settings=True,
            label="Feature Weights Per Engine",
            description="Installed variant chosen for cloning, design and preset features",
            help_text="Maps an engine and capability to the installed weights used for it. Capabilities belong to variants, so a cloning request never loads preset-only weights.",
            keywords=("engine", "model", "variant", "cloning", "design")),
    Setting("llm_test", dict, dict,
            category="llm",
            hidden_in_settings=True,
            label="AI Cleanup Connection Check",
            description="Last result of testing the AI cleanup endpoint",
            help_text="Stores when the endpoint was last tested and whether it answered. The API key is never stored here.",
            keywords=("llm", "test", "connection", "status")),


    # ── Chapter handling ─────────────────────────────────────────
    Setting("silence_between_chapters", float, 2.0, min_value=0.0, max_value=10.0,
            category="chapters",
            ui_widget="slider",
            step=0.25, unit="s", presets=(0.5, 1.5, 2.0, 3.0),
            label="Silence between chapters",
            description="Silence gap between chapters (seconds)",
            help_text="Adds a natural breathing pause (in seconds) between consecutive chapters.",
            keywords=("silence", "pause", "gap", "chapters")),
    Setting("chapter_intro_delay", float, 0.5, min_value=0.0, max_value=4.0,
            category="chapters",
            ui_widget="slider",
            step=0.25, unit="s", presets=(0.0, 0.5, 1.0, 1.5),
            label="Pause After Chapter Title",
            description="Delay after chapter heading (seconds)",
            help_text="Brief pause inserted right after a chapter heading before the body text begins.",
            keywords=("delay", "heading", "intro", "chapters")),
    Setting("read_title_intro", bool, False,
            category="chapters",
            label="Read Book Title & Author First",
            description="Read chapter title as intro",
            help_text="Speaks the book title and author metadata at the very beginning of the audiobook.",
            keywords=("intro", "title", "author", "opening")),
    Setting("read_closing_outro", bool, True,
            category="chapters",
            label="Read Closing Outro",
            description="Read closing/outro text",
            help_text="Speaks a brief closing message when the audiobook finishes.",
            keywords=("outro", "ending", "closing")),
    Setting("normalize_chapter_opening_caps", bool, True,
            category="chapters",
            label="Fix All-Caps Chapter Openings",
            description="Normalize chapter opening caps",
            help_text="Converts stylized ALL-CAPS opening words (like 'THE BEGINNING') into normal casing so voices don't spell them out.",
            keywords=("caps", "uppercase", "chapters", "normalization")),
    Setting("auto_prefix_chapter_titles", bool, True,
            category="chapters",
            label="Auto-Number Chapter Headings",
            description="Auto-prefix chapter titles",
            help_text="Automatically prefixes bare chapter titles with 'Chapter 1:', 'Chapter 2:', etc. when spoken.",
            keywords=("chapter", "prefix", "numbering")),
    Setting("save_chapters_separately", bool, False,
            category="output",
            label="Save each chapter separately",
            description="Save each chapter as separate file",
            help_text="Exports one audio file per chapter inside a chapters folder.",
            keywords=("chapters", "split", "files", "export")),
    Setting("merge_chapters_at_end", bool, True,
            category="output",
            label="Create a merged version at the end",
            description="Merge chapters into single file",
            help_text="Creates one complete audiobook file combining all selected chapters.",
            keywords=("merge", "combine", "single file", "audiobook"),
            visible_when={"key": "save_chapters_separately", "equals": True}),
    Setting("save_as_project", bool, False,
            category="output",
            label="Save in a project folder with metadata",
            description="Save as editable project",
            help_text="Keeps intermediate chapter metadata and project files next to your output.",
            keywords=("project", "folder", "metadata"),
            advanced=True),
    Setting("generate_epub3", bool, False,
            category="output",
            label="Export Synchronized EPUB 3",
            description="Generate EPUB3 output",
            help_text="Packages an EPUB 3 file with Media Overlays so compatible readers highlight sentences in sync with audio.",
            keywords=("epub", "epub3", "reader", "sync")),

    # ── GPU / performance ────────────────────────────────────────
    Setting("use_gpu", bool, True,
            category="performance",
            label="Use GPU Acceleration",
            description="Use your graphics card for faster speech generation",
            help_text="Uses the best available accelerator to turn books into audio much faster: NVIDIA CUDA, AMD ROCm, Intel XPU, Vulkan, or Apple Silicon Metal (MPS). Turn off if you run out of graphics memory. When no compatible GPU is found, engines fall back to the CPU automatically. Engines that cannot use a GPU ignore this setting.",
            keywords=("gpu", "cuda", "rocm", "xpu", "vulkan", "mps", "metal", "hardware", "speed", "performance")),
    Setting("gpu_fallback_policy", str, "ask",
            category="performance",
            valid_values=("ask", "notify", "never"),
            option_labels={
                "ask": "Ask before switching to CPU",
                "notify": "Switch to CPU and notify",
                "never": "Never fall back to CPU",
            },
            visible_when={"key": "use_gpu", "equals": True},
            label="When GPU loading fails",
            description="Choose what happens if a voice engine cannot load on your GPU",
            help_text="Ask lets you confirm before waiting on a slower CPU load. Notify switches automatically and warns you.",
            keywords=("gpu", "cpu", "fallback", "cuda", "oom")),
    Setting("model_idle_unload_minutes", int, 10,
            category="performance",
            min_value=0, max_value=120,
            ui_widget="slider",
            step=5, unit=" min", presets=(0, 5, 10, 30),
            label="Unload idle models after",
            description="Free GPU and system memory when an engine is idle",
            help_text="Unloads cached models after inactivity. Set to 0 to keep models loaded until another model needs space or Abogen closes.",
            keywords=("vram", "memory", "unload", "idle", "timeout")),
    Setting("audiocpp_backend", str, "auto",
            category="performance",
            valid_values=("auto", "cuda", "vulkan", "rocm", "metal", "cpu"),
            option_labels={
                "auto": "Auto (detect the best backend)",
                "cuda": "NVIDIA CUDA",
                "vulkan": "Vulkan",
                "rocm": "AMD ROCm",
                "metal": "Apple Metal",
                "cpu": "CPU only",
            },
            label="audio.cpp Backend",
            description="Graphics backend for the shared audio.cpp runner",
            help_text="Auto picks Metal, CUDA, ROCm, Vulkan or CPU in that order. CUDA prebuilt packages require an RTX 20-series or newer GPU (compute capability 7.5+); older NVIDIA cards safely fall back to Vulkan or CPU.",
            keywords=("audiocpp", "backend", "cuda", "vulkan", "rocm", "metal", "cpu", "gpu")),
    Setting("audiocpp_binary_path", str, "",
            normalizer=_norm_stripped_str,
            category="performance",
            label="Custom audio.cpp Server Binary",
            description="Optional path to an existing audiocpp_server executable",
            help_text="Use this to point Abogen at a system, AUR or locally built audiocpp_server (v0.9.9 or newer) instead of downloading the managed release archive. Leave blank to use the managed binary.",
            keywords=("audiocpp", "audio.cpp", "binary", "server", "path", "custom", "aur")),
    Setting("audiocpp_models_dir", str, "",
            normalizer=_norm_stripped_str,
            category="performance",
            ui_widget="folder",
            label="GGUF Models Folder",
            description="One folder that stores downloaded GGUF model files",
            help_text="All audio.cpp GGUF models are downloaded directly from Hugging Face into this folder. Leave blank to use the active model storage folder.",
            keywords=("audiocpp", "gguf", "models", "folder", "huggingface", "storage")),
    Setting("espeak_data_path", str, "",
            normalizer=_norm_stripped_str,
            category="performance",
            label="eSpeak NG Data Path Override",
            description="Optional espeak-ng-data folder or espeak-ng-data.bin file",
            help_text="Abogen provisions eSpeak NG automatically from a static audio.cpp build, a system install, or the bundled espeakng-loader package. Set this only to force a custom data folder or package.",
            keywords=("espeak", "espeak-ng", "kokoro", "kitten", "piper", "sanotts", "phonemizer", "data", "path")),
    Setting("espeak_library_path", str, "",
            normalizer=_norm_stripped_str,
            category="performance",
            label="eSpeak NG Library Path Override",
            description="Optional path to libespeak-ng shared library",
            help_text="Optional manual override for custom eSpeak NG installs where the shared library is not on the system loader path.",
            keywords=("espeak", "library", "shared", "kokoro", "kitten")),
    Setting("mecab_library_path", str, "",
            normalizer=_norm_stripped_str,
            category="performance",
            label="MeCab Library Path Override",
            description="Optional path to a standalone libmecab shared library",
            help_text="Abogen finds system MeCab or a validated library in the fugashi wheel automatically and falls back to client-side Japanese phonemes when no dynamic library is loadable. Set this only to force a specific libmecab.",
            keywords=("mecab", "libmecab", "japanese", "kokoro", "phonemizer", "library")),
    Setting("unidic_data_path", str, "",
            normalizer=_norm_stripped_str,
            category="performance",
            label="UniDic Dictionary Path Override",
            description="Optional UniDic dictionary folder for client-side Japanese G2P",
            help_text="Abogen uses unidic-lite automatically for the Japanese supplied-phoneme fallback. Set this only to point at another UniDic dictionary folder.",
            keywords=("unidic", "unidic-lite", "japanese", "kokoro", "dictionary", "mecab")),
    Setting("audiocpp_sequential_alignment", bool, True,
            category="performance",
            hidden_in_settings=True,
            label="Sequential Alignment on Low VRAM",
            description="Unload the TTS model before loading the forced aligner",
            help_text="Synthesizes with the TTS model, unloads it, then loads Qwen3 Forced Aligner so both never occupy VRAM at once on 8 GB or smaller GPUs.",
            keywords=("vram", "alignment", "aligner", "low", "memory", "sequential")),
    Setting("model_folders", list, [],
            category="performance",
            hidden_in_settings=True,
            label="Model Storage Folders",
            description="Folders that hold model weights and engine runtimes",
            help_text="Every folder Abogen may use for downloaded weights and isolated runtimes. Managed from Models > Storage; nothing is deleted when a folder is removed.",
            keywords=("models", "storage", "folder", "drive", "weights", "runtimes", "disk")),
    Setting("active_model_folder", str, "",
            normalizer=_norm_stripped_str,
            category="performance",
            hidden_in_settings=True,
            label="Active Model Storage Folder",
            description="Folder new model and runtime installs go to",
            help_text="Picked from Models > Storage. Existing installs stay where they are until you move them.",
            keywords=("models", "storage", "folder", "active", "drive", "destination")),
    Setting("model_storage_configured", bool, False,
            category="performance",
            hidden_in_settings=True,
            label="Model Storage Configured",
            description="Whether a custom model storage folder was chosen",
            help_text="Records that the storage location was chosen explicitly, so setup does not ask again.",
            keywords=("models", "storage", "configured", "setup")),

    # ── Text processing ──────────────────────────────────────────
    Setting("replace_single_newlines", bool, True,
            category="text",
            label="Replace single newlines",
            description="Replace single newlines with spaces",
            help_text="Helpful for PDFs or plain-text books that wrap lines at 80 columns so sentences flow naturally without mid-sentence pauses.",
            keywords=("newlines", "pdf", "line breaks", "wrap")),
    Setting("max_subtitle_words", int, 50, min_value=1, max_value=500,
            category="subtitles",
            ui_widget="slider",
            step=5, unit=" words", presets=(15, 30, 50, 80),
            label="Max Words per Subtitle Cue",
            description="Max words per subtitle",
            help_text="Limits how many words appear in a single subtitle block or reader sentence card.",
            keywords=("words", "subtitle", "length", "max")),
    Setting("enable_entity_recognition", bool, True,
            category="text",
            label="Detect Character Names",
            description="Find character names for custom voices and pronunciation",
            help_text="Scans your book for character names and proper nouns so you can assign different voices or pronunciations before converting.",
            keywords=("ner", "entities", "names", "characters", "spacy")),

    # ── Speaker analysis ─────────────────────────────────────────
    Setting("speaker_analysis_threshold", int, 3, min_value=1, max_value=25,
            category="speakers",
            ui_widget="slider",
            step=1, unit=" lines", presets=(2, 3, 5, 10),
            label="Minimum Lines to Detect Speaker",
            description="Speaker analysis threshold",
            help_text="A character must have at least this many spoken dialogue lines to appear as a separate cast member.",
            keywords=("speaker", "dialogue", "threshold", "cast")),
    Setting("speaker_pronunciation_sentence", str, "This is {{name}} speaking.",
            category="speakers",
            label="Speaker Preview Sentence",
            description="Template for pronunciation samples",
            help_text="Sample sentence used when testing a character voice. Use {{name}} as a placeholder for the speaker's name.",
            keywords=("preview", "template", "speaker"),
            advanced=True),
    Setting("speaker_random_languages", list, [],
            normalizer=_norm_language_list,
            category="speakers",
            label="Random Cast Languages",
            description="Languages for random speaker assignment",
            help_text="Comma-separated language codes (e.g. a, b) allowed when auto-assigning random voices to detected characters.",
            option_labels=dict(KOKORO_CODE_LABELS),
            keywords=("random", "languages", "cast", "speakers"),
            advanced=True),

    # ── LLM ──────────────────────────────────────────────────────
    Setting("llm_base_url", str, lambda: _default_llm("llm_base_url"),
            normalizer=_norm_stripped_str,
            category="llm",
            label="AI Cleanup Server URL",
            description="Address of an optional AI service for reading edge-case text",
            help_text="Optional web address for an OpenAI-compatible or local Ollama server when you want AI help reading tricky contractions or abbreviations. Privacy: when AI cleanup is used during conversion, sentences containing apostrophes are sent to this server; a remote endpoint may log or retain them.",
            keywords=("llm", "openai", "ollama", "openrouter", "url", "ai")),
    Setting("llm_api_key", str, lambda: _default_llm("llm_api_key"),
            normalizer=_norm_stripped_str,
            category="llm",
            ui_widget="secret",
            label="AI Cleanup API Key",
            description="Password token for your AI text cleanup service",
            help_text="Secret key for a hosted AI cleanup server. Leave empty if you run a local server on this computer.",
            keywords=("llm", "api key", "token", "secret")),
    Setting("llm_model", str, lambda: _default_llm("llm_model"),
            normalizer=_norm_stripped_str,
            category="llm",
            label="AI Cleanup Model",
            description="Which model to use for AI text cleanup",
            help_text="Chooses which AI model helps decide ambiguous words or abbreviations when AI cleanup is enabled.",
            keywords=("llm", "model", "ai")),
    Setting("llm_timeout", float, lambda: _default_llm("llm_timeout") or 30.0,
            min_value=1.0, max_value=120.0,
            category="llm",
            ui_widget="slider",
            step=5, unit="s", presets=(15, 30, 60),
            label="LLM Request Timeout (s)",
            description="LLM request timeout",
            help_text="Maximum seconds to wait for an AI text-cleanup response before falling back to local rules.",
            keywords=("llm", "timeout", "seconds"),
            advanced=True),
    Setting("llm_prompt", str, lambda: _default_llm("llm_prompt") or DEFAULT_LLM_PROMPT,
            normalizer=_norm_prompt,
            category="llm",
            ui_widget="textarea",
            label="AI Cleanup Instructions",
            description="Instructions given to the AI cleanup model",
            help_text="Guides how the AI rewrites ambiguous contractions or abbreviations into spoken words.",
            keywords=("llm", "prompt", "instructions"),
            advanced=True),
    Setting("llm_context_mode", str, lambda: _default_llm("llm_context_mode") or "sentence",
            valid_values=("sentence",),
            category="llm",
            label="LLM Context Scope",
            description="LLM context mode",
            help_text="Amount of surrounding text sent to the LLM for disambiguation. If your prompt uses the paragraph placeholder, the whole line is transmitted to the configured endpoint together with the sentence.",
            option_labels={"sentence": "Sentence Context"},
            keywords=("llm", "context"),
            advanced=True),

    # ── Normalization (booleans) ─────────────────────────────────
    Setting("normalization_numbers", bool, True,
            category="normalization",
            label="Speak Numbers as Words",
            description="Convert grouped numbers to words",
            help_text="Turns numbers like 1,250 or 1998 into natural spoken words.",
            keywords=("numbers", "digits", "normalization")),
    Setting("normalization_currency", bool, True,
            category="normalization",
            label="Expand Currency Symbols",
            description="Convert currency symbols",
            help_text="Reads $240 as 'two hundred forty dollars' and €50 as 'fifty euros'.",
            keywords=("currency", "money", "dollar", "euro")),
    Setting("normalization_footnotes", bool, True,
            category="normalization",
            label="Clean Footnote Markers",
            description="Remove footnote indicators",
            help_text="Strips stray reference markers like [1] or [23] so they aren't spoken aloud mid-sentence.",
            keywords=("footnotes", "citations", "brackets")),
    Setting("normalization_titles", bool, True,
            category="normalization",
            label="Expand Titles & Honorifics",
            description="Expand titles and suffixes",
            help_text="Expands abbreviations like Dr., Mr., Mrs., and St. into full spoken words.",
            keywords=("titles", "doctor", "abbreviations")),
    Setting("normalization_terminal", bool, True,
            category="normalization",
            label="Ensure Sentence-End Punctuation",
            description="Ensure terminal punctuation",
            help_text="Adds clean end-of-line punctuation where missing so TTS voices pause naturally.",
            keywords=("punctuation", "period", "pause")),
    Setting("normalization_phoneme_hints", bool, True,
            category="normalization",
            label="Possessive Pronunciation Hints",
            description="Add phoneme hints for possessives",
            help_text="Improves how Kokoro pronounces tricky possessive names like James's or Charles'.",
            keywords=("phoneme", "possessive", "kokoro"),
            advanced=True),
    Setting("normalization_caps_quotes", bool, True,
            category="normalization",
            label="Soften ALL-CAPS in Dialogue",
            description="Convert ALL CAPS in quotes",
            help_text="Prevents voices from spelling out shouted words inside quotation marks letter by letter.",
            keywords=("caps", "quotes", "dialogue", "shouting")),
    Setting("normalization_internet_slang", bool, False,
            category="normalization",
            label="Expand Internet Slang",
            description="Expand internet slang",
            help_text="Expands common abbreviations like 'lol', 'brb', or 'imo' into full words.",
            keywords=("slang", "internet", "abbreviations")),
    Setting("normalization_apostrophes_contractions", bool, True,
            category="normalization",
            label="Expand Contractions",
            description="Expand contractions",
            help_text="Expands ambiguous contractions like I'd or he's into natural full phrases.",
            keywords=("apostrophe", "contractions")),
    Setting("normalization_apostrophes_plural_possessives", bool, True,
            category="normalization",
            label="Normalize Plural Possessives",
            description="Collapse plural possessives",
            help_text="Ensures plural possessives (e.g. dogs') are pronounced smoothly.",
            keywords=("apostrophe", "possessive"),
            advanced=True),
    Setting("normalization_apostrophes_sibilant_possessives", bool, False,
            category="normalization",
            label="Sibilant Possessives",
            description="Mark sibilant possessives",
            help_text="Adds extra phonetic clarity to names ending in s/z/x.",
            keywords=("apostrophe", "sibilant"),
            advanced=True),
    Setting("normalization_apostrophes_decades", bool, True,
            category="normalization",
            label="Speak Decades Naturally",
            description="Expand decades",
            help_text="Reads '1980s' or '90s as 'nineteen eighties' or 'nineties'.",
            keywords=("decades", "years", "1980s"),
            advanced=True),
    Setting("normalization_apostrophes_leading_elisions", bool, True,
            category="normalization",
            label="Expand Leading Elisions",
            description="Expand leading elisions",
            help_text="Normalizes shortened words like 'til or 'cause.",
            keywords=("elisions", "apostrophe"),
            advanced=True),
    Setting("normalization_contraction_aux_be", bool, True,
            category="normalization",
            label="Expand Auxiliary 'be' ('s/'re)",
            description="Expand auxiliary 'be'",
            keywords=("contraction", "auxiliary"),
            advanced=True),
    Setting("normalization_contraction_aux_have", bool, True,
            category="normalization",
            label="Expand Auxiliary 'have' ('ve/'d)",
            description="Expand auxiliary 'have'",
            keywords=("contraction", "auxiliary"),
            advanced=True),
    Setting("normalization_contraction_modal_will", bool, True,
            category="normalization",
            label="Expand Modal 'will' ('ll)",
            description="Expand modal 'will'",
            keywords=("contraction", "will"),
            advanced=True),
    Setting("normalization_contraction_modal_would", bool, True,
            category="normalization",
            label="Expand Modal 'would' ('d)",
            description="Expand modal 'would'",
            keywords=("contraction", "would"),
            advanced=True),
    Setting("normalization_contraction_negation_not", bool, True,
            category="normalization",
            label="Expand Negations (n't)",
            description="Expand negation 'not'",
            keywords=("contraction", "negation"),
            advanced=True),
    Setting("normalization_contraction_let_us", bool, True,
            category="normalization",
            label="Expand 'let's'",
            description="Expand 'let's'",
            keywords=("contraction", "let's"),
            advanced=True),

    # ── Normalization (strings) ──────────────────────────────────
    Setting("normalization_apostrophe_mode", str, "spacy",
            valid_values=("off", "spacy", "llm"),
            category="normalization",
            label="Contraction & Apostrophe Engine",
            description="Apostrophe handling mode",
            help_text="Chooses whether spaCy NLP, your configured LLM, or nothing resolves ambiguous apostrophes (like he's = he is vs he has).",
            option_labels={
                "off": "Off (Leave text unchanged)",
                "spacy": "Local NLP (spaCy - fast & offline)",
                "llm": "AI LLM (Uses configured LLM endpoint)",
            },
            keywords=("apostrophe", "spacy", "llm", "contractions")),
    Setting("normalization_numbers_year_style", str, "american",
            valid_values=("american", "off"),
            category="normalization",
            label="Year Pronunciation Style",
            description="Year style for number normalization",
            help_text="Reads 1998 as 'nineteen ninety-eight' instead of 'one thousand nine hundred ninety-eight'.",
            option_labels={
                "american": "Spoken Years (e.g. nineteen ninety-eight)",
                "off": "Literal Cardinal Numbers",
            },
            keywords=("year", "numbers", "1998")),

    # ── Legacy gui_only / Unified UI & System ────────────────────
    Setting("theme", str, "system",
            gui_only=True,
            valid_values=("system", "light", "dark"),
            category="ui",
            label="Appearance Theme",
            description="App color theme",
            help_text="Choose Light, Dark, or follow your system setting.",
            option_labels={
                "system": "System",
                "light": "Light",
                "dark": "Dark",
            },
            keywords=("theme", "dark", "light", "appearance", "color")),
    Setting("check_updates", bool, False,
            gui_only=True,
            scope="desktop",
            category="system",
            label="Check for Updates on Startup",
            description="Check for updates on startup",
            help_text="Periodically checks GitHub releases for newer versions of Abogen. Off by default: the check contacts GitHub at startup.",
            keywords=("updates", "version", "startup")),
    Setting("subtitle_mode", str, "Sentence + Comma",
            gui_only=True,
            valid_values=_SUBTITLE_MODE_VALUES,
            normalizer=_norm_subtitle_mode,
            category="subtitles",
            ui_widget="select",
            label="Generate subtitles",
            description="Subtitle display mode",
            help_text="Controls how captions and live reader sentences are split and timed.",
            option_labels={
                "Disabled": "Disabled",
                "Line": "Line",
                "Sentence": "Sentence",
                "Sentence + Comma": "Sentence + Comma",
                "Sentence + Highlighting": "Sentence + Highlighting",
                "1 word": "1 word",
                "2 words": "2 words",
                "3 words": "3 words",
                "4 words": "4 words",
                "5 words": "5 words",
                "6 words": "6 words",
                "7 words": "7 words",
                "8 words": "8 words",
                "9 words": "9 words",
                "10 words": "10 words",
            },
            keywords=("subtitles", "reader", "sentence", "highlighting")),
    Setting("selected_format", str, "wav",
            hidden_in_settings=True,
gui_only=True,
            category="ui",
            label="Last Selected Format",
            description="Last selected audio format",
            advanced=True),
    Setting("selected_voice", str, "af_heart",
            hidden_in_settings=True,
gui_only=True,
            category="ui",
            label="Last Selected Voice",
            description="Last selected voice",
            advanced=True),
    Setting("selected_profile_name", str, None,
            hidden_in_settings=True,
gui_only=True,
            category="ui",
            label="Last Selected Profile",
            description="Last selected profile name",
            advanced=True),
    Setting("log_window_max_lines", int, 2000, min_value=100, max_value=10000,
            gui_only=True,
            scope="pyqt",
            category="ui",
            ui_widget="slider",
            step=200, unit=" lines", presets=(500, 2000, 5000),
            label="Max Activity Log Lines",
            description="Maximum lines kept in the desktop log window",
            help_text="Limits how many log lines stay in memory in the desktop window.",
            keywords=("logs", "history", "limit"),
            advanced=True),
    Setting("use_silent_gaps", bool, True,
            gui_only=True,
            category="subtitles",
            label="Preserve Silent Gaps in Subtitle Input",
            description="Use silent gaps between chunks",
            help_text="When converting an SRT/VTT file, inserts silent pauses matching the gaps between subtitle timestamps.",
            keywords=("subtitles", "gaps", "silence", "timing")),
    Setting("subtitle_speed_method", str, "tts",
            gui_only=True,
            valid_values=("tts", "ffmpeg"),
            category="subtitles",
            label="Subtitle Timing Method",
            description="How audio is fitted to timed subtitle files",
            help_text="Built-in voice speed keeps pitch natural; Audio Time-Stretch makes duration match subtitle timings exactly.",
            option_labels={
                "tts": "Natural Voice Speed",
                "ffmpeg": "Exact Timing Match",
            },
            keywords=("subtitles", "speed", "ffmpeg", "tts")),
    Setting("use_spacy_segmentation", bool, True,
            gui_only=True,
            category="text",
            label="Smart Sentence Detection (spaCy)",
            description="Use spaCy language rules to split sentences accurately",
            help_text="Uses spaCy natural language sentence boundaries for smoother pauses and more accurate subtitles. Disable only if you want faster raw splitting without language models.",
            keywords=("spacy", "sentences", "segmentation", "nlp", "smart")),
    Setting("word_substitutions_enabled", bool, False,
            gui_only=True,
            category="substitutions",
            label="Word Substitutions",
            description="Enable word substitutions",
            help_text="Applies your custom find-and-replace pronunciation rules before synthesis.",
            keywords=("substitutions", "replace", "pronunciation")),
    Setting("word_substitutions_list", str, "",
            gui_only=True,
            category="substitutions",
            ui_widget="textarea",
            label="Word Substitution Rules",
            description="Word substitutions list",
            help_text="One rule per line in 'Original|Replacement' format (e.g. Dr.|Doctor).",
            keywords=("substitutions", "rules", "replace"),
            visible_when={"key": "word_substitutions_enabled", "equals": True}),
    Setting("case_sensitive_substitutions", bool, False,
            gui_only=True,
            category="substitutions",
            label="Case-Sensitive Word Substitutions",
            description="Case-sensitive substitutions",
            keywords=("case", "substitutions"),
            advanced=True,
            visible_when={"key": "word_substitutions_enabled", "equals": True}),
    Setting("replace_all_caps", bool, False,
            gui_only=True,
            category="substitutions",
            label="Normalize ALL-CAPS Words",
            description="Replace ALL CAPS text",
            help_text="Converts standalone ALL-CAPS words to title/lower case so voices pronounce them as words instead of spelling letters.",
            keywords=("caps", "uppercase", "substitutions"),
            visible_when={"key": "word_substitutions_enabled", "equals": True}),
    Setting("replace_numerals", bool, False,
            gui_only=True,
            category="substitutions",
            label="Replace Roman & Inline Numerals",
            description="Replace numerals with words",
            keywords=("numerals", "roman", "substitutions"),
            advanced=True,
            visible_when={"key": "word_substitutions_enabled", "equals": True}),
    Setting("fix_nonstandard_punctuation", bool, False,
            gui_only=True,
            category="substitutions",
            label="Fix Nonstandard Punctuation",
            description="Fix nonstandard punctuation",
            help_text="Replaces curly quotes, em-dashes, and unusual symbols with clean ASCII punctuation.",
            keywords=("punctuation", "quotes", "dashes"),
            visible_when={"key": "word_substitutions_enabled", "equals": True}),
    Setting("queue_override_settings", bool, False,
            hidden_in_settings=True,
gui_only=True,
            category="ui",
            label="Override Per-Item Queue Settings",
            description="Override settings per queue item",
            advanced=True),
    Setting("disable_kokoro_internet", bool, False,
            category="system",
            label="Strict Offline Mode",
            description="Block all model and binary downloads",
            help_text="Prevents Hugging Face, spaCy, Supertonic, and FFmpeg downloads during conversions. Cached models are still used. Restart Abogen after changing this setting.",
            keywords=("offline", "air-gapped", "internet", "huggingface", "spacy", "ffmpeg", "downloads")),
    Setting("web_port", int, 8808, min_value=1024, max_value=65535,
            category="system",
            label="Web Interface Port",
            description="Fixed local port for Abogen",
            help_text="Abogen uses this port on your computer so bookmarks and saved tabs keep working. Restart Abogen after changing it.",
            keywords=("port", "server", "network", "url", "webui")),

    # ── Reader preferences (persisted across sessions) ───────────
    Setting("reader_theme", str, "app",
            valid_values=("app", "paper", "sepia", "night", "contrast", "amoled"),
            category="reader",
            label="Reader Theme",
            description="Color theme inside the Reader",
            help_text="Choose Paper or Sepia for warm daylight reading, Night or True Black for dark rooms, or App to match the rest of Abogen.",
            option_labels={
                "app": "Match App",
                "paper": "Paper",
                "sepia": "Sepia",
                "night": "Night",
                "contrast": "High Contrast",
                "amoled": "True Black",
            },
            keywords=("reader", "theme", "paper", "sepia", "dark")),
    Setting("reader_font_family", str, "serif",
            valid_values=("serif", "sans", "mono"),
            category="reader",
            label="Reader Font",
            description="Reading typeface",
            help_text="Serif gives a classic book feel. Sans is crisp and modern. Mono works well for scripts or technical text.",
            option_labels={
                "serif": "Book Serif",
                "sans": "Clean Sans",
                "mono": "Monospace",
            },
            keywords=("reader", "font", "serif", "sans", "typography")),
    Setting("reader_font_size", int, 19, min_value=14, max_value=30,
            category="reader",
            label="Reader Font Size",
            description="Text size in pixels",
            help_text="Adjusts reading comfort in the synchronized Reader.",
            keywords=("reader", "font", "size", "zoom")),
    Setting("reader_line_spacing", float, 1.85, min_value=1.4, max_value=2.3,
            category="reader",
            ui_widget="slider",
            step=0.05,
            label="Reader Line Spacing",
            description="Space between lines of text",
            help_text="Wider spacing makes long reading sessions easier on the eyes.",
            keywords=("reader", "spacing", "line height")),
    Setting("reader_width", str, "comfortable",
            valid_values=("compact", "comfortable", "wide"),
            category="reader",
            label="Reader Page Width",
            description="Maximum column width while reading",
            help_text="Narrower lines are faster to scan; wide lines fit more text on large screens.",
            option_labels={
                "compact": "Narrow",
                "comfortable": "Comfortable",
                "wide": "Wide",
            },
            keywords=("reader", "width", "margins", "layout")),
    Setting("reader_text_align", str, "left",
            valid_values=("left", "justify"),
            category="reader",
            label="Text Alignment",
            description="Align text to the left edge or justify both edges",
            help_text="Left alignment keeps spacing even and easy to scan; justified text fills the full column width like a printed book.",
            option_labels={
                "left": "Left-aligned",
                "justify": "Justified",
            },
            keywords=("reader", "align", "justify", "left")),
    Setting("reader_highlight_style", str, "fill",
            valid_values=("fill", "underline", "pill", "focus"),
            category="reader",
            label="Highlight Style",
            description="How the active spoken sentence and word stand out",
            help_text="Soft Fill highlights the sentence gently; Underline keeps the page ultra-clean; Focus dims surrounding sentences.",
            option_labels={
                "fill": "Soft Fill",
                "underline": "Underline",
                "pill": "Accent Pill",
                "focus": "Focus Mode",
            },
            keywords=("reader", "highlight", "karaoke", "focus")),
    Setting("reader_word_highlight", bool, True,
            category="reader",
            label="Word-by-Word Highlight",
            description="Highlight individual words as they are spoken",
            help_text="Tracks the current word inside the active sentence using word timings or smooth pacing.",
            keywords=("reader", "word", "highlight", "karaoke")),
    Setting("reader_auto_scroll", bool, True,
            category="reader",
            label="Auto-Scroll While Playing",
            description="Keep the active sentence centered as audio plays",
            help_text="Pauses automatically when you scroll manually and resumes when you jump back.",
            keywords=("reader", "scroll", "follow")),
]


# ── Sections and categories (the one place their titles live) ────────

#: Settings categories with their group-heading titles. Pages and search
#: results group settings by these keys and show these titles.
SETTINGS_CATEGORIES: dict[str, str] = {
    "ui": "Appearance",
    "output": "Output Files",
    "chapters": "Chapters & Pauses",
    "voice": "Voice",
    "subtitles": "Subtitles",
    "text": "Text Processing",
    "speakers": "Speakers",
    "normalization": "Text Normalization",
    "llm": "AI Cleanup",
    "substitutions": "Pronunciations & Substitutions",
    "integrations": "Integrations",
    "reader": "Reader",
    "performance": "Performance",
    "system": "System",
}

#: Settings tabs. ``categories`` lists the registry categories each tab
#: shows, in order. Tab titles, descriptions and membership live here only.
SETTINGS_SECTIONS: list[dict[str, Any]] = [
    {"id": "general", "label": "General & Output",
     "description": "App appearance, output folders, file formats, and chapter pacing.",
     "categories": ["ui", "output", "chapters"]},
    {"id": "audio", "label": "Audio",
     "description": "Narrator voice, language, speed, subtitles, text normalization, and optional AI cleanup.",
     "categories": ["voice", "subtitles", "text", "speakers", "normalization", "llm"]},
    {"id": "pronunciations", "label": "Pronunciations",
     "description": "Teach Abogen how to speak tricky names, acronyms, and word substitutions.",
     "categories": ["substitutions"]},
    {"id": "folders", "label": "Library & Integrations",
     "description": "Link Main Book Folders for your Library and connect Audiobookshelf or Calibre.",
     "categories": ["integrations"]},
    {"id": "reader", "label": "Reader",
     "description": "Reader typography, page width, theme, highlighting, and auto-scroll.",
     "categories": ["reader"]},
    {"id": "backup", "label": "Backup & Import",
     "description": "Export your preferences, voice mixes, cast presets, and pronunciations or restore from a file.",
     "categories": []},
    {"id": "system", "label": "System & Performance",
     "description": "Hardware acceleration, web port, custom plugins, licenses, and maintenance tools.",
     "categories": ["performance", "system"]},
]


# ── Registry helpers ─────────────────────────────────────────────────

_REGISTRY_BY_KEY: dict[str, Setting] = {s.key: s for s in SETTINGS_REGISTRY}

SETTING_KEYS: frozenset[str] = frozenset(_REGISTRY_BY_KEY.keys())
GUI_ONLY_KEYS: frozenset[str] = frozenset(s.key for s in SETTINGS_REGISTRY if s.gui_only)
WEB_ONLY_KEYS: frozenset[str] = frozenset(s.key for s in SETTINGS_REGISTRY if s.web_only)
SHARED_KEYS: frozenset[str] = SETTING_KEYS - GUI_ONLY_KEYS - WEB_ONLY_KEYS

BOOLEAN_SETTINGS: frozenset[str] = frozenset(s.key for s in SETTINGS_REGISTRY if s.type_ is bool)
FLOAT_SETTINGS: frozenset[str] = frozenset(s.key for s in SETTINGS_REGISTRY if s.type_ is float)
INT_SETTINGS: frozenset[str] = frozenset(s.key for s in SETTINGS_REGISTRY if s.type_ is int)

# Registry key subsets
_NORMALIZATION_BOOLEAN_KEYS: frozenset[str] = frozenset(
    s.key for s in SETTINGS_REGISTRY
    if s.type_ is bool and s.key.startswith("normalization_")
)
_NORMALIZATION_STRING_KEYS: frozenset[str] = frozenset(
    s.key for s in SETTINGS_REGISTRY
    if s.type_ is str and s.key.startswith("normalization_")
)


def get_setting(key: str) -> Setting | None:
    """Look up a setting by key."""
    return _REGISTRY_BY_KEY.get(key)


def is_setting_visible(key: str, values_by_key: Mapping[str, Any]) -> bool:
    """Evaluate a setting's ``visible_when`` dependency rule against current values.

    Settings without a rule are always visible. A hidden setting keeps
    its saved value; consumers must ignore it while the rule is unmet
    (for example the executor ignores ``merge_chapters_at_end`` while
    ``save_chapters_separately`` is off).
    """
    setting = _REGISTRY_BY_KEY.get(key)
    if setting is None or not setting.visible_when:
        return True
    rule = setting.visible_when
    parent_value = values_by_key.get(str(rule.get("key") or ""))
    if "equals" in rule:
        return parent_value == rule["equals"]
    if "not_equals" in rule:
        return parent_value != rule["not_equals"]
    return True


def has_output_override() -> bool:
    return bool(os.environ.get("ABOGEN_OUTPUT_DIR"))


# ── Defaults ─────────────────────────────────────────────────────────

def settings_defaults() -> Dict[str, Any]:
    """Default values for all shared settings (excludes gui_only)."""
    result: Dict[str, Any] = {}
    for s in SETTINGS_REGISTRY:
        if s.gui_only:
            continue
        result[s.key] = s.default() if callable(s.default) else s.default
    return result


def all_settings_defaults() -> Dict[str, Any]:
    """Default values for ALL settings (including gui_only)."""
    result: Dict[str, Any] = {}
    for s in SETTINGS_REGISTRY:
        result[s.key] = s.default() if callable(s.default) else s.default
    return result


def settings_schema(*, scope: Optional[str] = None) -> list[Dict[str, Any]]:
    """Return JSON-serializable schema metadata for settings matching ``scope``."""
    entries: list[Dict[str, Any]] = []
    for s in SETTINGS_REGISTRY:
        if scope is not None and s.scope != "all" and s.scope != scope:
            continue
        default_val = s.default() if callable(s.default) else s.default
        entries.append(
            {
                "key": s.key,
                "type": s.type_.__name__,
                "default": default_val,
                "min_value": s.min_value,
                "max_value": s.max_value,
                "valid_values": list(s.valid_values) if s.valid_values is not None else None,
                "scope": s.scope,
                "category": s.category,
                "widget": s.resolved_widget(),
                "description": s.description,
                "label": s.label or s.description or s.key,
                "help_text": s.help_text,
                "option_labels": dict(s.option_labels) if s.option_labels else None,
                "keywords": list(s.keywords),
                "advanced": s.advanced,
                "visible_when": dict(s.visible_when) if s.visible_when else None,
                "step": s.step,
                "unit": s.unit,
                "presets": list(s.presets) if s.presets else None,
                "hidden_in_settings": s.hidden_in_settings,
            }
        )
    return entries


_SETTINGS_CACHE_LOCK = threading.RLock()
_SETTINGS_CACHE: Optional[Tuple[Tuple[Any, ...], Dict[str, Any]]] = None


def clear_settings_cache() -> None:
    """Drop the normalized settings cache (after a config save or test reset)."""
    global _SETTINGS_CACHE
    with _SETTINGS_CACHE_LOCK:
        _SETTINGS_CACHE = None


def _settings_cache_key() -> Tuple[Any, ...]:
    from abogen.utils import get_user_config_path

    path = get_user_config_path()
    try:
        info = os.stat(path)
        file_key: Tuple[Any, ...] = (
            path,
            info.st_mtime_ns,
            info.st_ctime_ns,
            info.st_size,
            info.st_ino,
        )
    except OSError:
        file_key = (path, None)
    env_key = tuple(
        sorted(
            (
                key,
                os.environ.get(key, ""),
            )
            for key in (
                "ABOGEN_OUTPUT_DIR",
                "ABOGEN_LLM_BASE_URL",
                "ABOGEN_LLM_API_KEY",
                "ABOGEN_LLM_MODEL",
                "ABOGEN_LLM_TIMEOUT",
                "ABOGEN_LLM_PROMPT",
                "ABOGEN_LLM_CONTEXT_MODE",
            )
        )
    )
    return (file_key, env_key)


def load_settings() -> Dict[str, Any]:
    """Load and normalize settings from config file.

    The normalized result is cached by config file revision and relevant
    environment overrides, so hot paths such as per-sentence variant selection
    do not re-read and re-normalize every setting each time.
    """
    global _SETTINGS_CACHE
    key = _settings_cache_key()
    with _SETTINGS_CACHE_LOCK:
        cached = _SETTINGS_CACHE
        if cached is not None and cached[0] == key:
            return copy.deepcopy(cached[1])
    from abogen.utils import load_config

    defaults = settings_defaults()
    cfg = load_config() or {}
    settings: Dict[str, Any] = {}
    for key_name, default in defaults.items():
        raw_value = cfg.get(key_name, default)
        settings[key_name] = normalize_setting_value(key_name, raw_value, defaults)
    with _SETTINGS_CACHE_LOCK:
        _SETTINGS_CACHE = (key, copy.deepcopy(settings))
    return settings


# ── Normalization (delegates to Setting.coerce) ──────────────────────

def normalize_setting_value(key: str, value: Any, defaults: Dict[str, Any]) -> Any:
    """Normalize a single setting value using the registry schema."""
    setting = _REGISTRY_BY_KEY.get(key)
    if setting is None:
        return value if value is not None else defaults.get(key)

    fallback = defaults.get(key, setting.default() if callable(setting.default) else setting.default)

    if setting.normalizer is not None:
        return setting.normalizer(value, fallback)

    return setting.coerce(value, fallback)


def validate_setting(key: str, value: Any) -> tuple[bool, str]:
    """Validate a setting value against its schema. Returns (ok, error_message).

    Mirrors the frontend rules in `validateSettingValue`: the server is
    the authority and rejects unknown keys, wrong types, and out-of-range
    or not-allowed values (the client is never trusted alone).
    """
    setting = _REGISTRY_BY_KEY.get(key)
    if setting is None:
        return False, f"Unknown setting: {key}"
    if setting.type_ is bool:
        if not isinstance(value, bool):
            return False, f"{key} must be on or off"
        return True, ""
    if setting.type_ is list:
        if not isinstance(value, (list, tuple)):
            return False, f"{key} must be a list"
        return True, ""
    if setting.type_ is dict:
        if not isinstance(value, Mapping):
            return False, f"{key} must be an object"
        return True, ""
    if setting.type_ is str:
        if value is not None and not isinstance(value, str):
            return False, f"{key} must be text"
        if setting.valid_values is not None:
            v = str(value or "").strip()
            if v and v not in setting.valid_values:
                return False, f"Invalid value '{v}' for {key}. Allowed: {setting.valid_values}"
        return True, ""
    if setting.type_ is int:
        if isinstance(value, bool):
            return False, f"Invalid integer value for {key}: {value!r}"
        try:
            iv = int(value)
        except (TypeError, ValueError):
            return False, f"Invalid integer value for {key}: {value!r}"
        # Reject non-integral numbers (e.g. 12.5) instead of truncating.
        if isinstance(value, float) and not float(value).is_integer():
            return False, f"Invalid integer value for {key}: {value!r}"
        if setting.min_value is not None and iv < setting.min_value:
            return False, f"{key} must be >= {setting.min_value}, got {iv}"
        if setting.max_value is not None and iv > setting.max_value:
            return False, f"{key} must be <= {setting.max_value}, got {iv}"
    if setting.type_ is float:
        if isinstance(value, bool):
            return False, f"Invalid float value for {key}: {value!r}"
        try:
            fv = float(value)
        except (TypeError, ValueError):
            return False, f"Invalid float value for {key}: {value!r}"
        if setting.min_value is not None and fv < setting.min_value:
            return False, f"{key} must be >= {setting.min_value}, got {fv}"
        if setting.max_value is not None and fv > setting.max_value:
            return False, f"{key} must be <= {setting.max_value}, got {fv}"
    return True, ""


# ── Constants ────────────────────────────────────────────────────────

CHUNK_LEVEL_OPTIONS = [
    {"value": "paragraph", "label": "Paragraphs"},
    {"value": "sentence", "label": "Sentences"},
]

CHUNK_LEVEL_VALUES = frozenset(option["value"] for option in CHUNK_LEVEL_OPTIONS)

DEFAULT_ANALYSIS_THRESHOLD = 3


# ── Coercion helpers (delegate to Setting.coerce) ───────────────────

def coerce_bool(value: Any, default: bool) -> bool:
    return Setting("_", bool, default).coerce(value, default)


def coerce_float(value: Any, default: float) -> float:
    return Setting("_", float, default).coerce(value, default)


def coerce_int(value: Any, default: int, *, minimum: int = 1, maximum: int = 200) -> int:
    return Setting("_", int, default, min_value=minimum, max_value=maximum).coerce(value, default)


def split_profile_spec(value: Any) -> tuple[str, str | None]:
    """Split 'speaker:Name' or 'profile:Name' into (raw, name)."""
    text = str(value or "").strip()
    if not text:
        return "", None
    lowered = text.lower()
    if lowered.startswith("profile:") or lowered.startswith("speaker:"):
        _, _, remainder = text.partition(":")
        name = remainder.strip()
        return "", name or None
    return text, None


def normalize_save_mode(value: Any, default: str) -> str:
    return _norm_save_mode(value, default)


# ── LLM helpers ──────────────────────────────────────────────────────

_PROMPT_TOKEN_RE = re.compile(r"{{\s*([a-zA-Z0-9_]+)\s*}}")


def llm_ready(settings: Mapping[str, Any]) -> bool:
    base_url = str(settings.get("llm_base_url") or "").strip()
    return bool(base_url)


LLM_STATE_NOT_CONFIGURED = "not_configured"
LLM_STATE_INCOMPLETE = "incomplete"
LLM_STATE_UNTESTED = "configured_untested"
LLM_STATE_WORKING = "working"
LLM_STATE_FAILING = "failing"


class LLMNotConfiguredError(RuntimeError):
    """Raised before a job when AI cleanup is enabled but cannot work."""

    def __init__(self, state: Mapping[str, Any]) -> None:
        self.state = dict(state)
        super().__init__(str(state.get("message") or "AI cleanup is not configured."))


def llm_fingerprint(settings: Mapping[str, Any]) -> str:
    """Fingerprint the endpoint, model and secret without storing the secret."""
    raw = "\x00".join(
        (
            str(settings.get("llm_base_url") or "").strip(),
            str(settings.get("llm_model") or "").strip(),
            str(settings.get("llm_api_key") or "").strip(),
        )
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def llm_state(settings: Mapping[str, Any]) -> Dict[str, Any]:
    """Return a single, honest AI cleanup state for UI and job preflight."""
    base_url = str(settings.get("llm_base_url") or "").strip()
    model = str(settings.get("llm_model") or "").strip()
    enabled = str(settings.get("normalization_apostrophe_mode") or "off") == "llm"
    result: Dict[str, Any] = {
        "state": LLM_STATE_NOT_CONFIGURED,
        "label": "Not configured",
        "message": "Add the address of an AI cleanup server to use AI cleanup.",
        "base_url": base_url,
        "model": model,
        "enabled": enabled,
        "tested_at": 0.0,
        "can_test": False,
    }
    if not base_url:
        return result
    result["can_test"] = True
    if not model:
        result.update(
            {
                "state": LLM_STATE_INCOMPLETE,
                "label": "Incomplete",
                "message": "Choose or enter a model name for this AI cleanup server.",
            }
        )
        return result
    saved = settings.get("llm_test")
    if isinstance(saved, Mapping) and saved.get("fingerprint") == llm_fingerprint(settings):
        status = str(saved.get("status") or "")
        tested_at = float(saved.get("tested_at") or 0.0)
        message = str(saved.get("message") or "")
        result["tested_at"] = tested_at
        if status == "ok":
            result.update(
                {
                    "state": LLM_STATE_WORKING,
                    "label": "Working",
                    "message": message or f"{model} answered the last check.",
                }
            )
            return result
        if status:
            result.update(
                {
                    "state": LLM_STATE_FAILING,
                    "label": "Not answering",
                    "message": message or "The last connection check failed.",
                }
            )
            return result
    result.update(
        {
            "state": LLM_STATE_UNTESTED,
            "label": "Configured, not tested",
            "message": "Run Test to confirm the server and model answer before converting.",
        }
    )
    return result


def record_llm_test(
    settings: Mapping[str, Any],
    *,
    ok: bool,
    message: str,
) -> Dict[str, Any]:
    """Build the settings patch that records a connection check result."""
    import time

    return {
        "llm_test": {
            "fingerprint": llm_fingerprint(settings),
            "status": "ok" if ok else "error",
            "message": str(message or "")[:500],
            "tested_at": time.time(),
        }
    }


def llm_preflight(settings: Mapping[str, Any]) -> None:
    """Reject AI cleanup modes that cannot work before a job starts."""
    state = llm_state(settings)
    if not state["enabled"]:
        return
    if state["state"] in {
        LLM_STATE_NOT_CONFIGURED,
        LLM_STATE_INCOMPLETE,
        LLM_STATE_UNTESTED,
        LLM_STATE_FAILING,
    }:
        raise LLMNotConfiguredError(state)


def render_prompt_template(template: str, context: Mapping[str, str]) -> str:
    if not template:
        return ""

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1)
        return context.get(key, "")

    return _PROMPT_TOKEN_RE.sub(_replace, template)


# ── Integration defaults ─────────────────────────────────────────────

def integration_defaults() -> Dict[str, Dict[str, Any]]:
    """Default values for integration settings."""
    return {
        "calibre_opds": {
            "enabled": False,
            "base_url": "",
            "username": "",
            "password": "",
            "verify_ssl": True,
        },
        "audiobookshelf": {
            "enabled": False,
            "base_url": "",
            "api_token": "",
            "library_id": "",
            "collection_id": "",
            "folder_id": "",
            "verify_ssl": True,
            "send_cover": True,
            "send_chapters": True,
            "send_subtitles": False,
            "auto_send": False,
            "timeout": 30.0,
        },
    }


def stored_integration_config(name: str) -> Dict[str, Any]:
    """Read raw integration config from config.json.

    Reads ``config["integrations"][name]``.
    """
    from abogen.utils import load_config

    cfg = load_config() or {}
    integrations = cfg.get("integrations")
    if isinstance(integrations, Mapping):
        entry = integrations.get(name)
        if isinstance(entry, Mapping):
            return dict(entry)
    return {}


def load_audiobookshelf_config() -> Optional["AudiobookshelfConfig"]:
    """Read Audiobookshelf settings from config.json and build typed config.

    Returns ``None`` when the integration is not configured or required
    fields are missing.
    """
    raw = stored_integration_config("audiobookshelf")
    if not raw:
        return None
    return build_audiobookshelf_config(raw)


def build_audiobookshelf_config(
    settings: Mapping[str, Any],
) -> Optional["AudiobookshelfConfig"]:
    """Build :class:`AudiobookshelfConfig` from a settings dict.

    Returns ``None`` when required fields (base_url, api_token, library_id)
    are missing.
    """
    from abogen.integrations.audiobookshelf import AudiobookshelfConfig

    base_url = str(settings.get("base_url") or "").strip()
    api_token = str(settings.get("api_token") or "").strip()
    library_id = str(settings.get("library_id") or "").strip()
    if not (base_url and api_token and library_id):
        return None
    try:
        timeout = float(settings.get("timeout", 3600.0))
    except (TypeError, ValueError):
        timeout = 3600.0
    return AudiobookshelfConfig(
        base_url=base_url,
        api_token=api_token,
        library_id=library_id,
        collection_id=(str(settings.get("collection_id") or "").strip() or None),
        folder_id=(str(settings.get("folder_id") or "").strip() or None),
        verify_ssl=coerce_bool(settings.get("verify_ssl"), True),
        send_cover=coerce_bool(settings.get("send_cover"), True),
        send_chapters=coerce_bool(settings.get("send_chapters"), True),
        send_subtitles=coerce_bool(settings.get("send_subtitles"), False),
        timeout=timeout,
    )
