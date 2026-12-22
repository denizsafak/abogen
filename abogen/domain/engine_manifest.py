"""Engine, variant, capability and runtime manifests.

This module is the single source of truth for what a TTS engine is, which
weights (variants) exist, what each variant can do, and which isolated runtime
it needs. It is pure data with no imports of engine packages, so the main app
can describe every engine without installing or importing anything.

``capability`` values are deliberately plain strings so the API and the
frontend share exactly one vocabulary:

- ``preset_voices``: built-in speakers.
- ``voice_cloning``: clone from a reference sample.
- ``voice_design``: create a voice from a text description.
- ``voice_blend``: mix multiple Kokoro voices.

A capability belongs to a variant. The UI must not infer a capability from the
engine family; see :func:`variant_supports`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, Optional, Tuple

CAPABILITY_PRESET_VOICES = "preset_voices"
CAPABILITY_VOICE_CLONING = "voice_cloning"
CAPABILITY_VOICE_DESIGN = "voice_design"
CAPABILITY_VOICE_BLEND = "voice_blend"

#: One canonical capability order for every label list in the app, so the
#: same features always read Voice cloning, Voice design, Preset voices (and
#: voice mixing last). UI and catalogue code must not reorder these.
CAPABILITY_ORDER: Tuple[str, ...] = (
    CAPABILITY_VOICE_CLONING,
    CAPABILITY_VOICE_DESIGN,
    CAPABILITY_PRESET_VOICES,
    CAPABILITY_VOICE_BLEND,
)

CAPABILITIES: Tuple[str, ...] = CAPABILITY_ORDER

CAPABILITY_LABELS = {
    CAPABILITY_VOICE_CLONING: "Voice cloning",
    CAPABILITY_VOICE_DESIGN: "Voice design",
    CAPABILITY_PRESET_VOICES: "Preset voices",
    CAPABILITY_VOICE_BLEND: "Voice mixing",
}

CAPABILITY_DESCRIPTIONS = {
    CAPABILITY_VOICE_CLONING: "Clone a voice from a short reference recording.",
    CAPABILITY_VOICE_DESIGN: "Create a voice from a written description.",
    CAPABILITY_PRESET_VOICES: "Use the speakers that ship with these weights.",
    CAPABILITY_VOICE_BLEND: "Mix the built-in voices into a custom voice.",
}


def order_capabilities(capabilities: Iterable[str]) -> Tuple[str, ...]:
    """Return capabilities de-duplicated in the one canonical display order."""
    unique = list(dict.fromkeys(str(item) for item in capabilities if item))
    ranked = {capability: index for index, capability in enumerate(CAPABILITY_ORDER)}
    unique.sort(key=lambda item: (ranked.get(item, len(ranked)), item))
    return tuple(unique)


@dataclass(frozen=True)
class RuntimeManifest:
    """Shared native runner description for an engine.

    Attributes:
        platforms: Supported ``sys.platform`` values. Empty means any.
        requires_gpu: True when the engine cannot run on CPU.
        min_vram_gb: Recommended GPU memory.
        min_ram_gb: Recommended system memory.
        native_runtime: Native release runtime id (``audiocpp``).
        notes: Plain-language note shown on the engine card.
    """

    platforms: Tuple[str, ...] = ()
    requires_gpu: bool = False
    min_vram_gb: float = 0.0
    min_ram_gb: float = 0.0
    native_runtime: str = ""
    notes: str = ""

    def to_dict(self) -> dict:
        return {
            "platforms": list(self.platforms),
            "requires_gpu": self.requires_gpu,
            "min_vram_gb": self.min_vram_gb,
            "min_ram_gb": self.min_ram_gb,
            "native_runtime": self.native_runtime,
            "notes": self.notes,
        }


@dataclass(frozen=True)
class VoiceDesignSpec:
    """How an engine turns a written voice description into weights input.

    Engines differ in what the user may write. OmniVoice accepts a fixed set
    of attribute tokens in a fixed order, while Qwen3-TTS and Breeze-TTS take
    free-form prose. The UI renders the same designer for every engine and
    reads this spec to decide between token pickers and a free-text prompt.

    Attributes:
        mode: ``attributes_only`` for token lists, ``free_text`` for prose.
        attribute_groups: Language code -> group name -> allowed tokens.
        group_labels: Group name -> human-readable label.
        separators: Language code -> token separator used when joining.
        mutually_exclusive_groups: True when at most one token per group may
            be selected (OmniVoice attribute prompting).
        presets: Ready-made voice-description prompts, each a dict with
            ``id``, ``label`` and ``prompt``.
        sample_presets: Model-specific preview lines, each a dict with
            ``id``, ``label`` and ``text``. Empty falls back to the shared
            preview sentence presets in the UI.
        tag_hint: Short model-specific hint naming supported inline
            emotion/style tags, shown under the sample line.
    """

    mode: str = "free_text"
    attribute_groups: Dict[str, Dict[str, Tuple[str, ...]]] = field(default_factory=dict)
    group_labels: Dict[str, str] = field(default_factory=dict)
    separators: Dict[str, str] = field(
        default_factory=lambda: {"en": ", ", "zh": "\uff0c"}
    )
    mutually_exclusive_groups: bool = False
    presets: Tuple[Dict[str, str], ...] = ()
    sample_presets: Tuple[Dict[str, str], ...] = ()
    tag_hint: str = ""

    def to_dict(self) -> dict:
        return {
            "mode": self.mode,
            "attribute_groups": {
                language: {
                    group: list(tokens) for group, tokens in groups.items()
                }
                for language, groups in self.attribute_groups.items()
            },
            "group_labels": dict(self.group_labels),
            "separators": dict(self.separators),
            "mutually_exclusive_groups": self.mutually_exclusive_groups,
            "presets": [dict(preset) for preset in self.presets],
            "sample_presets": [dict(preset) for preset in self.sample_presets],
            "tag_hint": self.tag_hint,
        }


@dataclass(frozen=True)
class VariantManifest:
    """One installable set of weights.

    Attributes:
        id: Stable variant id (catalogue id).
        name: Plain-language name shown in the variant list.
        description: What the weights are for, in plain words.
        capabilities: Capabilities these specific weights provide.
        size_bytes: Approximate download size.
        repo_id: Hugging Face repository, when hosted there.
        revision: Optional pinned revision.
        download_patterns: Optional allow-list of repository paths.
        license_name: Human-readable license name.
        license_url: Where the license can be read.
        license_commercial: Whether these weights allow commercial output.
        requires_license_acceptance: Must the user accept terms before install.
        acceptance_key: Settings key recording acceptance.
        languages: Supported language labels.
        sample_rate: Native output sample rate in Hz, or 0 when varied.
        voice_ids: Built-in speaker ids for preset-voice variants.
        min_vram_gb: Recommended GPU memory for these weights.
        min_ram_gb: Recommended system memory.
        requires_gpu: Whether these weights require a GPU.
        cpu_only: Whether the loader always runs on the CPU, so a GPU lease
            never reserves VRAM for it.
        is_default: Preferred variant for the engine.
        source: Weight source kind (``gguf``).
        quality_notes: Extra guidance shown on the card.
        storage: Storage layout kind (``folder`` or ``file``).
        estimated_vram_bytes: Measured or estimated GPU memory at runtime.
        estimated_ram_bytes: Measured or estimated system memory at runtime.
        extra_repos: Additional Hugging Face repositories these weights need.
        supports_seed: Whether generation accepts a reproducible seed.
        supports_reference_anchor: Whether a reference sample is used to anchor
            the voice.
        anchor_variant_id: Variant that provides the anchor reference sample.
        recommended_anchor_seconds: Preferred anchor sample length.
        recommended_clone_seconds: Minimum and maximum clone sample length.
        clone_requires_transcript: Whether cloning needs the reference text.
        supports_clone_direction: Whether a cloned voice can also take a text
            delivery or emotion direction in the same synthesis call.
        watermark_note: Plain note when output carries a neural watermark.
        platforms: ``sys.platform`` values these weights run on. Empty means
            any platform.
        architectures: ``platform.machine()`` values these weights run on.
            Empty means any architecture.
    """

    id: str
    name: str
    description: str
    capabilities: Tuple[str, ...]
    size_bytes: int
    repo_id: str = ""
    revision: Optional[str] = None
    download_patterns: Tuple[str, ...] = ()
    license_name: str = ""
    license_url: str = ""
    license_commercial: bool = False
    requires_license_acceptance: bool = False
    acceptance_key: str = ""
    languages: Tuple[str, ...] = ()
    sample_rate: int = 0
    voice_ids: Tuple[str, ...] = ()
    min_vram_gb: float = 0.0
    min_ram_gb: float = 0.0
    requires_gpu: bool = False
    cpu_only: bool = False
    is_default: bool = False
    is_recommended: bool = False
    source: str = "gguf"
    quality_notes: str = ""
    storage: str = "folder"
    estimated_vram_bytes: int = 0
    estimated_ram_bytes: int = 0
    extra_repos: Tuple[str, ...] = ()
    supports_seed: bool = False
    supports_reference_anchor: bool = False
    anchor_variant_id: str = ""
    recommended_anchor_seconds: float = 15.0
    recommended_clone_seconds: Tuple[float, float] = (6.0, 15.0)
    clone_requires_transcript: bool = False
    supports_clone_direction: bool = False
    watermark_note: str = ""
    platforms: Tuple[str, ...] = ()
    architectures: Tuple[str, ...] = ()
    # Declarative audio.cpp GGUF registry metadata. These fields are the
    # contract the PyQt UI, WebUI and API use to render capability-driven
    # controls without knowing engine-specific code.
    family: str = ""
    gguf: str = ""
    quant: str = ""
    quant_label: str = ""
    model_group: str = ""
    supports_voice_mixer: bool = False
    supports_cloning: bool = False
    requires_ref_transcript: bool = False
    supports_voice_design: bool = False
    supports_emotion_tags: bool = False
    supports_streaming: bool = False
    requires_espeak: bool = False
    license_type: str = ""
    vram_gb_estimate: float = 0.0
    extra_quants: Tuple[Dict[str, Any], ...] = ()
    community_model: bool = False

    def __post_init__(self) -> None:
        # Store capabilities in the one display order, so every consumer
        # (catalogue, selection, labels, plugins) reads the same sequence.
        object.__setattr__(self, "capabilities", order_capabilities(self.capabilities))

    @property
    def filename(self) -> str:
        """Repository-relative primary weights path (alias of ``gguf``)."""
        return self.gguf

    @property
    def all_download_patterns(self) -> Tuple[str, ...]:
        """Every repository path to download for this variant, de-duplicated."""
        patterns = [
            str(item).strip()
            for item in (self.download_patterns or ())
            if str(item).strip()
        ]
        if self.gguf and self.gguf not in patterns:
            patterns.insert(0, self.gguf)
        return tuple(dict.fromkeys(patterns))

    def required_memory_bytes(self, device: str = "cpu") -> int:
        """Return the expected memory for these weights on ``device``.

        Explicit measured estimates win. Otherwise the manifest memory hint
        is used, with a size-based estimate as the last resort.
        """
        target = (device or "cpu").strip().lower()
        gpu = target.startswith(("cuda", "gpu", "mps", "xpu"))
        if gpu:
            if self.cpu_only:
                # The loader stays on the CPU, so it must never reserve GPU
                # memory even when the caller asked for an accelerated device.
                return 0
            if self.estimated_vram_bytes > 0:
                return int(self.estimated_vram_bytes)
            if self.min_vram_gb > 0:
                return int(self.min_vram_gb * (1024**3))
            return int(self.size_bytes * 1.4)
        if self.estimated_ram_bytes > 0:
            return int(self.estimated_ram_bytes)
        if self.min_ram_gb > 0:
            return int(self.min_ram_gb * (1024**3))
        return int(self.size_bytes * 1.6)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "capabilities": list(self.capabilities),
            "size_bytes": self.size_bytes,
            "license_name": self.license_name,
            "license_url": self.license_url,
            "license_commercial": self.license_commercial,
            "requires_license_acceptance": self.requires_license_acceptance,
            "acceptance_key": self.acceptance_key,
            "languages": list(self.languages),
            "sample_rate": self.sample_rate,
            "voice_ids": list(self.voice_ids),
            "voice_count": len(self.voice_ids),
            "min_vram_gb": self.min_vram_gb,
            "min_ram_gb": self.min_ram_gb,
            "requires_gpu": self.requires_gpu,
            "cpu_only": self.cpu_only,
            "is_default": self.is_default,
            "is_recommended": bool(self.is_recommended or self.is_default),
            "source": self.source,
            "quality_notes": self.quality_notes,
            "repo_id": self.repo_id,
            "storage": self.storage,
            "estimated_vram_bytes": self.estimated_vram_bytes,
            "estimated_ram_bytes": self.estimated_ram_bytes,
            "extra_repos": list(self.extra_repos),
            "supports_seed": self.supports_seed,
            "supports_reference_anchor": self.supports_reference_anchor,
            "anchor_variant_id": self.anchor_variant_id,
            "recommended_anchor_seconds": self.recommended_anchor_seconds,
            "recommended_clone_seconds": list(self.recommended_clone_seconds),
            "clone_requires_transcript": self.clone_requires_transcript,
            "supports_clone_direction": self.supports_clone_direction,
            "watermark_note": self.watermark_note,
            "platforms": list(self.platforms),
            "architectures": list(self.architectures),
            "family": self.family,
            "gguf": self.gguf,
            "quant": self.quant,
            "quant_label": self.quant_label,
            "model_group": self.model_group,
            "supports_voice_mixer": self.supports_voice_mixer,
            "supports_cloning": self.supports_cloning,
            "requires_ref_transcript": self.requires_ref_transcript,
            "supports_voice_design": self.supports_voice_design,
            "supports_emotion_tags": self.supports_emotion_tags,
            "supports_streaming": self.supports_streaming,
            "requires_espeak": self.requires_espeak,
            "license_type": self.license_type,
            "vram_gb_estimate": self.vram_gb_estimate,
            "extra_quants": [dict(item) for item in self.extra_quants],
            "community_model": self.community_model,
        }


@dataclass(frozen=True)
class EngineManifest:
    """A TTS engine family with its variants and shared runtime.

    The optional URL fields point at the official model card, source
    repository and documentation used by the About pop-up.
    """

    id: str
    name: str
    version: str
    description: str
    license_name: str
    license_url: str
    languages: Tuple[str, ...]
    runtime: RuntimeManifest
    variants: Tuple[VariantManifest, ...]
    help_text: str = ""
    author: str = ""
    model_card_url: str = ""
    source_url: str = ""
    docs_url: str = ""
    uses_global_speed: bool = True
    uses_global_language: bool = True
    uses_global_gpu: bool = True
    plugin_id: str = ""
    voice_blend: bool = False
    enabled: bool = True
    unavailable_reason: str = ""
    design_spec: Optional[VoiceDesignSpec] = None
    family: str = ""
    license_summary: str = ""
    license_restrictions: Tuple[str, ...] = ()
    community_model: bool = False

    def __post_init__(self) -> None:
        if not self.family and self.variants:
            object.__setattr__(self, "family", self.variants[0].family)

    def variant(self, variant_id: str) -> Optional[VariantManifest]:
        for item in self.variants:
            if item.id == variant_id:
                return item
        return None

    @property
    def capabilities(self) -> Tuple[str, ...]:
        found: list[str] = []
        for variant in self.variants:
            found.extend(variant.capabilities)
        return order_capabilities(found)

    @property
    def voice_count(self) -> int:
        seen: set[str] = set()
        for variant in self.variants:
            seen.update(variant.voice_ids)
        return len(seen)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "plugin_id": self.plugin_id or self.id,
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "author": self.author,
            "license_name": self.license_name,
            "license_url": self.license_url,
            "model_card_url": self.model_card_url,
            "source_url": self.source_url,
            "docs_url": self.docs_url,
            "languages": list(self.languages),
            "runtime": self.runtime.to_dict(),
            "variants": [variant.to_dict() for variant in self.variants],
            "capabilities": list(self.capabilities),
            "help_text": self.help_text,
            "voice_count": self.voice_count,
            "uses_global_speed": self.uses_global_speed,
            "uses_global_language": self.uses_global_language,
            "uses_global_gpu": self.uses_global_gpu,
            "voice_blend": self.voice_blend,
            "enabled": self.enabled,
            "unavailable_reason": self.unavailable_reason,
            "family": self.family,
            "design_spec": self.design_spec.to_dict() if self.design_spec else None,
            "license_summary": self.license_summary,
            "license_restrictions": list(self.license_restrictions),
            "community_model": self.community_model,
        }


QWEN_VOICES: Tuple[str, ...] = (
    "Vivian",
    "Serena",
    "Uncle_Fu",
    "Dylan",
    "Eric",
    "Ryan",
    "Aiden",
    "Ono_Anna",
    "Sohee",
)

OMNIVOICE_VOICES: Tuple[str, ...] = (
    "default",
    "female_young",
    "male_calm",
    "female_british",
    "male_british",
    "female_whisper",
)

KOKORO_LANGUAGES: Tuple[str, ...] = (
    "en-US",
    "en-GB",
    "es",
    "fr",
    "hi",
    "it",
    "ja",
    "pt-BR",
    "zh",
)

SUPERTONIC_LANGUAGES: Tuple[str, ...] = (
    "en",
    "ko",
    "ja",
    "ar",
    "bg",
    "cs",
    "da",
    "de",
    "el",
    "es",
    "et",
    "fi",
    "fr",
    "hi",
    "hr",
    "hu",
    "id",
    "it",
    "lt",
    "lv",
    "nl",
    "pl",
    "pt",
    "ro",
    "ru",
    "sk",
    "sl",
    "sv",
    "tr",
    "uk",
    "vi",
)

CHATTERBOX_MULTILINGUAL_LANGUAGES: Tuple[str, ...] = (
    "ar",
    "da",
    "de",
    "el",
    "en",
    "es",
    "fi",
    "fr",
    "he",
    "hi",
    "it",
    "ja",
    "ko",
    "ms",
    "nl",
    "no",
    "pl",
    "pt",
    "ru",
    "sv",
    "sw",
    "tr",
    "zh",
)

QWEN_LANGUAGES: Tuple[str, ...] = (
    "zh",
    "en",
    "ja",
    "ko",
    "de",
    "fr",
    "ru",
    "pt",
    "es",
    "it",
)

VOXCPM_LANGUAGES: Tuple[str, ...] = (
    "ar",
    "my",
    "zh",
    "da",
    "nl",
    "en",
    "fi",
    "fr",
    "de",
    "el",
    "he",
    "hi",
    "id",
    "it",
    "ja",
    "km",
    "ko",
    "lo",
    "ms",
    "no",
    "pl",
    "pt",
    "ru",
    "es",
    "sw",
    "sv",
    "tl",
    "th",
    "tr",
    "vi",
)

AUDIO8_LANGUAGES: Tuple[str, ...] = (
    "yue",
    "zh",
    "nl",
    "en",
    "fr",
    "de",
    "it",
    "ja",
    "ko",
    "pl",
    "es",
)

DOTS_LANGUAGES: Tuple[str, ...] = (
    "ar",
    "yue",
    "zh",
    "cs",
    "nl",
    "en",
    "fi",
    "fr",
    "de",
    "el",
    "hi",
    "id",
    "it",
    "ja",
    "ko",
    "pl",
    "pt",
    "ro",
    "ru",
    "es",
    "th",
    "tr",
    "uk",
    "vi",
)

INDEX_TTS_LANGUAGES: Tuple[str, ...] = ("en", "zh", "ja", "es", "ar")

BREEZE_LANGUAGES: Tuple[str, ...] = ("en", "zh")

COSYVOICE_LANGUAGES: Tuple[str, ...] = (
    "zh",
    "en",
    "fr",
    "es",
    "ja",
    "ko",
    "it",
    "ru",
    "de",
)

MOSS_TTS_NANO_LANGUAGES: Tuple[str, ...] = (
    "zh",
    "en",
    "de",
    "es",
    "fr",
    "ja",
    "it",
    "he",
    "ko",
    "ru",
    "fa",
    "ar",
    "pl",
    "pt",
    "cs",
    "da",
    "sv",
    "hu",
    "el",
    "tr",
)

OMNIVOICE_LANGUAGES: Tuple[str, ...] = ("600+ languages",)

#: OmniVoice voice design accepts only its published attribute tokens, and at
#: most one token per group. The token lists mirror
#: ``omnivoice.utils.voice_design`` so the UI never offers an invalid value.
OMNIVOICE_DESIGN_SPEC = VoiceDesignSpec(
    mode="attributes_only",
    attribute_groups={
        "en": {
            "gender": ("female", "male"),
            "age": ("child", "teenager", "young adult", "middle-aged", "elderly"),
            "pitch": (
                "very low pitch",
                "low pitch",
                "moderate pitch",
                "high pitch",
                "very high pitch",
            ),
            "accent": (
                "american accent",
                "australian accent",
                "british accent",
                "canadian accent",
                "chinese accent",
                "indian accent",
                "japanese accent",
                "korean accent",
                "portuguese accent",
                "russian accent",
            ),
            "style": ("whisper",),
        },
        "zh": {
            "gender": ("女", "男"),
            "age": ("儿童", "少年", "青年", "中年", "老年"),
            "pitch": ("极低音调", "低音调", "中音调", "高音调", "极高音调"),
            "dialect": (
                "东北话",
                "云南话",
                "四川话",
                "宁夏话",
                "桂林话",
                "河南话",
                "济南话",
                "甘肃话",
                "石家庄话",
                "贵州话",
                "陕西话",
                "青岛话",
            ),
            "style": ("耳语",),
        },
    },
    group_labels={
        "gender": "Gender",
        "age": "Age",
        "pitch": "Pitch",
        "accent": "Accent",
        "dialect": "Dialect",
        "style": "Delivery style",
    },
    separators={"en": ", ", "zh": "\uff0c"},
    mutually_exclusive_groups=True,
    presets=(
        {
            "id": "british_narrator",
            "label": "British Narrator",
            "prompt": "female, young adult, moderate pitch, british accent",
        },
        {
            "id": "deep_documentary",
            "label": "Deep Documentary",
            "prompt": "male, middle-aged, low pitch, american accent",
        },
        {
            "id": "whispered_story",
            "label": "Whispered Story",
            "prompt": "female, young adult, low pitch, whisper",
        },
        {
            "id": "young_host",
            "label": "Young Host",
            "prompt": "male, young adult, high pitch, australian accent",
        },
        {
            "id": "elderly_storyteller",
            "label": "Elderly Storyteller",
            "prompt": "female, elderly, moderate pitch, british accent",
        },
        {
            "id": "child_character",
            "label": "Child Character",
            "prompt": "child, high pitch, american accent",
        },
        {
            "id": "indian_narrator",
            "label": "Indian Narrator",
            "prompt": "male, young adult, moderate pitch, indian accent",
        },
        {
            "id": "calm_american",
            "label": "Calm American Voice",
            "prompt": "female, middle-aged, low pitch, american accent",
        },
    ),
    sample_presets=(
        {
            "id": "laugh_story",
            "label": "Laugh line",
            "text": (
                "That was a great story! [laughter] I did not see the ending "
                "coming."
            ),
        },
        {
            "id": "sigh_line",
            "label": "Sigh line",
            "text": (
                "[sigh] It has been a long day, but the harbor is quiet now."
            ),
        },
        {
            "id": "curious_question",
            "label": "Curious question",
            "text": (
                "[question-en] Did you hear that sound from the hallway?"
            ),
        },
        {
            "id": "surprise_line",
            "label": "Surprise",
            "text": "[surprise-ah] I cannot believe we finally made it!",
        },
    ),
    tag_hint=(
        "Non-verbal tags: [laughter], [sigh], [confirmation-en], "
        "[question-en], [question-ah], [question-oh], [question-ei], "
        "[question-yi], [surprise-ah], [surprise-oh], [surprise-wa], "
        "[surprise-yo], [dissatisfaction-hnn]"
    ),
)

#: Qwen3-TTS VoiceDesign takes free-form prose. The groups are suggestion
#: vocabularies for the prompt builder, not a closed token list.
QWEN3_DESIGN_SPEC = VoiceDesignSpec(
    mode="free_text",
    attribute_groups={
        "en": {
            "timbre": ("warm", "crisp", "raspy", "velvety", "bright", "deep"),
            "pacing": (
                "measured pace",
                "steady narration",
                "gentle cadence",
                "lively pacing",
            ),
            "tone": ("calm", "authoritative", "intimate", "expressive", "soothing"),
        },
    },
    group_labels={
        "timbre": "Timbre",
        "pacing": "Pacing",
        "tone": "Tone",
    },
    separators={"en": ", ", "zh": "\uff0c"},
    mutually_exclusive_groups=False,
    presets=(
        {
            "id": "warm_narrator",
            "label": "Warm Audiobook Narrator",
            "prompt": (
                "Warm, steady, intimate studio storytelling voice with crisp "
                "diction and gentle pacing."
            ),
        },
        {
            "id": "documentary_clear",
            "label": "Documentary & Non-Fiction",
            "prompt": (
                "Clear, authoritative, measured documentary narrator with calm "
                "academic resonance."
            ),
        },
        {
            "id": "dramatic_fiction",
            "label": "Dramatic Fiction",
            "prompt": (
                "Expressive theatrical storyteller with dynamic cadence and rich "
                "emotional depth."
            ),
        },
        {
            "id": "bedtime_calm",
            "label": "Calm Evening Read",
            "prompt": (
                "Soft, soothing, relaxed late-night voice with gentle pauses and "
                "low vocal tension."
            ),
        },
        {
            "id": "podcast_host",
            "label": "Podcast Host",
            "prompt": (
                "Friendly, conversational podcast host with a bright mid-range "
                "voice, natural pacing and easy warmth."
            ),
        },
        {
            "id": "news_anchor",
            "label": "News Anchor",
            "prompt": (
                "Polished news anchor with a clear, confident voice, precise "
                "articulation and measured delivery."
            ),
        },
        {
            "id": "excited_announcer",
            "label": "Excited Announcer",
            "prompt": (
                "Energetic young announcer with a bright, lively voice and "
                "upbeat, fast-paced delivery."
            ),
        },
        {
            "id": "gentle_whisper",
            "label": "Gentle Whisper",
            "prompt": (
                "Quiet, breathy whisper close to the microphone, slow and "
                "intimate, calm and reassuring."
            ),
        },
        {
            "id": "angry_delivery",
            "label": "Angry Delivery",
            "prompt": (
                "Sharp, angry voice with clipped words and tense, forceful delivery."
            ),
        },
    ),
)

#: VoxCPM 2 voice design takes free-form prose. VoxCPM renders the
#: description inside parentheses at the start of the text.
VOXCPM2_DESIGN_SPEC = VoiceDesignSpec(
    mode="free_text",
    attribute_groups={
        "en": {
            "timbre": ("warm", "crisp", "bright", "deep", "breathy"),
            "age": ("young adult", "middle-aged", "elderly"),
            "pacing": ("measured pace", "steady narration", "lively pacing"),
            "tone": ("calm", "cheerful", "authoritative", "intimate", "expressive"),
        },
    },
    group_labels={
        "timbre": "Timbre",
        "age": "Age",
        "pacing": "Pacing",
        "tone": "Tone",
    },
    separators={"en": ", ", "zh": "\uff0c"},
    mutually_exclusive_groups=False,
    presets=(
        {
            "id": "gentle_young_woman",
            "label": "Gentle Young Woman",
            "prompt": "A young woman, gentle and sweet voice.",
        },
        {
            "id": "warm_narrator",
            "label": "Warm Audiobook Narrator",
            "prompt": "A warm, steady narrator with crisp diction and gentle pacing.",
        },
        {
            "id": "cheerful_fast",
            "label": "Cheerful and Lively",
            "prompt": "Slightly faster, cheerful tone.",
        },
        {
            "id": "documentary_clear",
            "label": "Documentary & Non-Fiction",
            "prompt": "A clear, authoritative documentary voice with calm pacing.",
        },
        {
            "id": "dramatic_fiction",
            "label": "Dramatic Fiction",
            "prompt": "An expressive storyteller with dynamic cadence and rich emotion.",
        },
        {
            "id": "calm_evening",
            "label": "Calm Evening Read",
            "prompt": "A soft, calm late-night voice with slow pacing and gentle warmth.",
        },
        {
            "id": "energetic_host",
            "label": "Energetic Host",
            "prompt": (
                "An energetic young host with a bright voice, lively pacing and "
                "a confident smile."
            ),
        },
        {
            "id": "deep_villain",
            "label": "Deep Villain",
            "prompt": (
                "A deep, gravelly middle-aged villain voice with slow, menacing "
                "delivery."
            ),
        },
    ),
)

#: Breeze-TTS-2 voice design is also free-form prose. Examples follow the
#: bundled Breeze docs and the upstream BreezeTTS 2 model card.
BREEZE_DESIGN_SPEC = VoiceDesignSpec(
    mode="free_text",
    attribute_groups={
        "en": {
            "timbre": ("warm", "crisp", "bright", "deep"),
            "pacing": ("measured pace", "steady narration", "lively pacing"),
            "tone": ("calm", "authoritative", "intimate", "expressive"),
        },
    },
    group_labels={
        "timbre": "Timbre",
        "pacing": "Pacing",
        "tone": "Tone",
    },
    separators={"en": ", ", "zh": "\uff0c"},
    mutually_exclusive_groups=False,
    presets=(
        {
            "id": "studio_narrator",
            "label": "Studio Narrator",
            "prompt": (
                "A warm female narrator with calm pacing and studio clarity."
            ),
        },
        {
            "id": "product_demo",
            "label": "Product Demo",
            "prompt": (
                "A confident product demo narrator with steady pacing."
            ),
        },
        {
            "id": "clear_default",
            "label": "Clear and Natural",
            "prompt": "Speak clearly and naturally.",
        },
        {
            "id": "reflective_woman",
            "label": "Reflective Young Woman",
            "prompt": (
                "A warm, thoughtful young woman with a clear voice and a calm, "
                "reflective delivery."
            ),
        },
        {
            "id": "gentle_confident_zh",
            "label": "Gentle Confident Woman",
            "prompt": (
                "\u4e00\u4f4d\u6e29\u67d4\u81ea\u4fe1\u7684\u5e74\u8f7b"
                "\u5973\u6027\uff0c\u58f0\u97f3\u6e05\u6670\uff0c\u8bed"
                "\u6c14\u4eb2\u5207\uff0c\u8868\u8fbe\u8f7b\u5feb\u800c"
                "\u5bcc\u6709\u611f\u67d3\u529b\u3002"
            ),
        },
        {
            "id": "serious_direction",
            "label": "Serious Direction",
            "prompt": "Speak slowly with a restrained, serious tone.",
        },
        {
            "id": "deep_documentary",
            "label": "Deep Documentary",
            "prompt": (
                "A deep, measured documentary narrator with clear articulation "
                "and unhurried pacing."
            ),
        },
        {
            "id": "playful_storyteller",
            "label": "Playful Storyteller",
            "prompt": (
                "A playful storyteller with a bright voice, lively pacing and "
                "lively emotional shifts."
            ),
        },
    ),
    sample_presets=(
        {
            "id": "sigh_greeting",
            "label": "Sigh greeting",
            "text": (
                "(sigh) It is good to hear your voice again after all this time."
            ),
        },
        {
            "id": "laugh_story_zh",
            "label": "Laugh story",
            "text": (
                "[\u7b11] \u6b22\u8fce\u6765\u5230\u4eca\u665a\u7684\u6545"
                "\u4e8b\u65f6\u95f4\uff0c\u8ba9\u6211\u4eec\u4e00\u8d77"
                "\u5f00\u59cb\u5427\u3002"
            ),
        },
        {
            "id": "sigh_line_zh",
            "label": "Sigh line",
            "text": (
                "[\u53f9\u6c14] \u6ca1\u60f3\u5230\u8fc7\u4e86\u8fd9"
                "\u4e48\u4e45\uff0c\u4f60\u8fd8\u8bb0\u5f97\u6211\u7684"
                "\u58f0\u97f3\u3002"
            ),
        },
        {
            "id": "clears_throat",
            "label": "Clears throat",
            "text": (
                "(clears throat) We need to discuss what happened last night."
            ),
        },
    ),
    tag_hint=(
        "Inline tags from the Breeze examples: (sigh), (clears throat), "
        "[\u53f9\u6c14], [\u7b11]"
    ),
)

#: Maya1 voice design examples follow the upstream model card and its
#: voice-description prompt guide.
MAYA1_DESIGN_SPEC = VoiceDesignSpec(
    mode="free_text",
    presets=(
        {
            "id": "event_host",
            "label": "Energetic Event Host",
            "prompt": (
                "Female, in her 30s with an American accent and is an event "
                "host, energetic, clear diction"
            ),
        },
        {
            "id": "calm_narrator",
            "label": "Calm Male Narrator",
            "prompt": "Male, late 20s, neutral American, warm baritone, calm pacing",
        },
        {
            "id": "dark_villain",
            "label": "Dark Villain",
            "prompt": (
                "Dark villain character, Male voice in their 40s with a British "
                "accent. low pitch, gravelly timbre, slow pacing, angry tone at "
                "high intensity."
            ),
        },
        {
            "id": "demon",
            "label": "Demon Character",
            "prompt": (
                "Demon character, Male voice in their 30s with a Middle Eastern "
                "accent. screaming tone at high intensity."
            ),
        },
        {
            "id": "goddess",
            "label": "Mythical Goddess",
            "prompt": (
                "Mythical godlike magical character, Female voice in their 30s "
                "slow pacing, curious tone at medium intensity."
            ),
        },
        {
            "id": "podcast_host",
            "label": "Podcast Host",
            "prompt": (
                "Realistic male voice in the 30s age with a american accent. "
                "Normal pitch, warm timbre, conversational pacing, neutral tone "
                "delivery at med intensity, podcast Domain, podcast_host role, "
                "neutral delivery"
            ),
        },
        {
            "id": "warm_narrator",
            "label": "Warm Narrator",
            "prompt": "A warm narrator with clear diction.",
        },
        {
            "id": "ai_machine",
            "label": "AI Machine Voice",
            "prompt": (
                "Creative AI machine voice character. Male voice in their 20s "
                "with an American accent. Normal pitch, robotic timbre, "
                "conversational pacing, neutral tone at medium intensity."
            ),
        },
    ),
    sample_presets=(
        {
            "id": "podcast_laugh",
            "label": "Podcast laugh",
            "text": (
                "Welcome back to another episode of our podcast! "
                "<laugh_harder> Today we are diving into an absolutely "
                "fascinating topic."
            ),
        },
        {
            "id": "welcome_laugh",
            "label": "Welcome laugh",
            "text": "Welcome back. <laugh> Today is going to be interesting.",
        },
        {
            "id": "quiet_sigh",
            "label": "Quiet sigh",
            "text": (
                "The experiment worked. <sigh> We can finally take a breath."
            ),
        },
        {
            "id": "dramatic_snort",
            "label": "Dramatic snort",
            "text": (
                "You dare challenge me, mortal <snort> how amusing."
            ),
        },
        {
            "id": "whisper_line",
            "label": "Whispered line",
            "text": (
                "She spoke softly, <whisper> as if the room might be listening."
            ),
        },
    ),
    tag_hint=(
        "Emotion tags: <angry>, <appalled>, <chuckle>, <cry>, <curious>, "
        "<disappointed>, <excited>, <exhale>, <gasp>, <giggle>, <gulp>, "
        "<laugh>, <laugh_harder>, <mischievous>, <sarcastic>, <scream>, "
        "<sigh>, <sing>, <snort>, <whisper>"
    ),
)

#: FireRedAudio voice design examples follow its model card and the
#: structured timbre/pace/emotion descriptions used in its demos.
FIRERED_AUDIO_DESIGN_SPEC = VoiceDesignSpec(
    mode="free_text",
    presets=(
        {
            "id": "bright_young_female",
            "label": "Bright Young Female",
            "prompt": (
                "\u4ee5\u5973\u6027\u9ad8\u97f3\u533a\u7684\u6e05\u4eae"
                "\u97f3\u8272,\u8868\u73b0\u51fa\u9752\u5e74\u9636\u6bb5"
                "\u7684\u7279\u8d28,\u97f3\u91cf\u7565\u5f3a,\u8bed\u901f"
                "\u9002\u4e2d\u7a0d\u5feb,\u8bed\u8c03\u5e26\u6709\u89e3"
                "\u91ca\u610f\u5473\u548c\u6025\u5207\u7684\u60c5\u611f"
                "\u6d41\u9732,\u786e\u4fdd\u8bed\u97f3\u6d41\u7545\u81ea"
                "\u7136\u3002"
            ),
        },
        {
            "id": "calm_male_zh",
            "label": "Calm Male Narrator",
            "prompt": (
                "\u4ee5\u7537\u6027\u4e2d\u4f4e\u97f3\u533a\u7684\u6c89"
                "\u7a33\u97f3\u8272\uff0c\u8868\u73b0\u51fa\u4e2d\u5e74"
                "\u9636\u6bb5\u7684\u7279\u8d28\uff0c\u97f3\u91cf\u9002"
                "\u4e2d\uff0c\u8bed\u901f\u8212\u7f13\uff0c\u8bed\u8c03"
                "\u5e73\u548c\u800c\u5bcc\u6709\u8010\u5fc3\uff0c\u786e"
                "\u4fdd\u8bed\u97f3\u81ea\u7136\u6d41\u7545\u3002"
            ),
        },
        {
            "id": "warm_storyteller",
            "label": "Warm Storyteller",
            "prompt": (
                "A warm adult female narrator with clear articulation, gentle "
                "pacing and a calm, inviting tone."
            ),
        },
        {
            "id": "documentary",
            "label": "Documentary Voice",
            "prompt": (
                "A measured male documentary narrator with a deep, resonant "
                "voice and unhurried pacing."
            ),
        },
        {
            "id": "lively_host",
            "label": "Lively Host",
            "prompt": (
                "A bright, energetic young female host with a lively pace and "
                "cheerful delivery."
            ),
        },
        {
            "id": "gentle_elder",
            "label": "Gentle Elder",
            "prompt": (
                "An elderly male voice with a soft, warm timbre, slow pacing and "
                "thoughtful delivery."
            ),
        },
        {
            "id": "anxious_character",
            "label": "Anxious Character",
            "prompt": (
                "A nervous young male voice speaking quickly with hesitation and "
                "urgency."
            ),
        },
    ),
    sample_presets=(
        {
            "id": "doc_line_zh",
            "label": "Documentary line",
            "text": (
                "\u662f\u6211\u8bf7\u4ed6\u6765\u7684\uff0c\u53ef\u4ed6"
                "\u4ec0\u4e48\u4e5f\u4e0d\u77e5\u9053\uff0c\u4ed6\u6765"
                "\u53ea\u662f\u60f3\u6253\u542c\u4e00\u4e0b\uff0c\u4f60"
                "\u4eec\u5382\u662f\u4e0d\u662f\u6709\u65e7\u9505\u7089"
                "\uff1f"
            ),
        },
        {
            "id": "chinese_greeting",
            "label": "Chinese greeting",
            "text": (
                "\u4eca\u5929\u5929\u6c14\u5f88\u597d\uff0c\u6211\u4eec"
                "\u4e00\u8d77\u53bb\u516c\u56ed\u6563\u6b65\u5427\u3002"
            ),
        },
        {
            "id": "harbor_line",
            "label": "Harbor line",
            "text": "Chapter one: a cold wind crossed the harbor before dawn.",
        },
    ),
)

#: FireRedTTS3-Instruct voice design examples follow its model card.
FIREREDTTS3_DESIGN_SPEC = VoiceDesignSpec(
    mode="free_text",
    presets=(
        {
            "id": "gentle_young_woman",
            "label": "Gentle Young Woman",
            "prompt": (
                "\u4e00\u4e2a\u5e74\u8f7b\u5973\u6027\u7684\u6e29\u67d4"
                "\u55d3\u97f3\uff0c\u8bed\u901f\u7a0d\u6162\uff0c\u5e26"
                "\u4e00\u70b9\u4fcf\u76ae\u3002"
            ),
        },
        {
            "id": "calm_male_zh",
            "label": "Calm Male Narrator",
            "prompt": (
                "\u4e00\u4e2a\u4e2d\u5e74\u7537\u6027\u7684\u6c89\u7a33"
                "\u55d3\u97f3\uff0c\u8bed\u901f\u9002\u4e2d\uff0c\u5410"
                "\u5b57\u6e05\u6670\uff0c\u5e26\u4e00\u70b9\u6e29\u548c"
                "\u7684\u7b11\u610f\u3002"
            ),
        },
        {
            "id": "playful_child_zh",
            "label": "Playful Child",
            "prompt": (
                "\u4e00\u4e2a\u6d3b\u6cfc\u7684\u513f\u7ae5\u55d3\u97f3"
                "\uff0c\u97f3\u8c03\u6e05\u4eae\uff0c\u8bed\u901f\u8f7b"
                "\u5feb\uff0c\u5e26\u7740\u597d\u5947\u548c\u559c\u60a6"
                "\u3002"
            ),
        },
        {
            "id": "storyteller",
            "label": "Expressive Storyteller",
            "prompt": (
                "An expressive young female storyteller with a bright voice, "
                "lively pacing and rich emotional range."
            ),
        },
        {
            "id": "documentary",
            "label": "Calm Documentary",
            "prompt": (
                "A calm, authoritative male documentary narrator with a deep "
                "voice and measured pacing."
            ),
        },
        {
            "id": "soft_whisper",
            "label": "Soft Whisper",
            "prompt": "A soft, breathy young woman's whisper, slow and intimate.",
        },
        {
            "id": "elder_storyteller",
            "label": "Elder Storyteller",
            "prompt": (
                "A warm elderly male voice with a gentle, unhurried storytelling "
                "cadence."
            ),
        },
        {
            "id": "news_anchor",
            "label": "News Anchor",
            "prompt": (
                "A polished female news anchor with clear articulation, "
                "confident tone and measured pacing."
            ),
        },
    ),
    sample_presets=(
        {
            "id": "chinese_greeting",
            "label": "Chinese greeting",
            "text": (
                "\u4eca\u5929\u5929\u6c14\u5f88\u597d\uff0c\u6211\u4eec"
                "\u4e00\u8d77\u53bb\u516c\u56ed\u6563\u6b65\u5427\u3002"
            ),
        },
        {
            "id": "chinese_story",
            "label": "Chinese story",
            "text": (
                "\u508d\u665a\u7684\u5217\u8f66\u7f13\u7f13\u7a7f\u8fc7"
                "\u5c71\u8c37\uff0c\u6700\u540e\u4e00\u7f15\u5149\u843d"
                "\u5728\u5b89\u9759\u7684\u7530\u91ce\u4e0a\u3002"
            ),
        },
        {
            "id": "harbor_line",
            "label": "Harbor line",
            "text": "Good evening. The harbor is quiet tonight.",
        },
    ),
)

#: Irodori-TTS is Japanese-only. Captions follow the v4 model card's voice
#: design and style-control examples, and sample lines show emoji annotations.
IRODORI_DESIGN_SPEC = VoiceDesignSpec(
    mode="free_text",
    presets=(
        {
            "id": "formal_man",
            "label": "Formal Male",
            "prompt": (
                "\u843d\u3061\u7740\u3044\u305f\u5927\u4eba\u306e\u7537"
                "\u6027\u3002\u30d5\u30a9\u30fc\u30de\u30eb\u306a\u5834"
                "\u3067\u3001\u6df1\u304f\u97ff\u304f\u58f0\u3067\u4e01"
                "\u5be7\u304b\u3064\u6b53\u8fce\u306e\u610f\u3092\u8fbc"
                "\u3081\u3066\u8a71\u3057\u3066\u3044\u308b\u3002"
            ),
        },
        {
            "id": "bright_woman",
            "label": "Bright Female Clerk",
            "prompt": (
                "\u82e5\u304f\u5143\u6c17\u306a\u5973\u6027\u306e\u58f0"
                "\u3002\u30ab\u30d5\u30a7\u306e\u5e97\u54e1\u306e\u3088"
                "\u3046\u306b\u3001\u660e\u308b\u304f\u30cf\u30ad\u30cf"
                "\u30ad\u3068\u3057\u305f\u5c11\u3057\u9ad8\u3081\u306e"
                "\u30c8\u30fc\u30f3\u3067\u8a71\u3057\u3066\u3044\u308b"
                "\u3002"
            ),
        },
        {
            "id": "polite_man",
            "label": "Polite Male",
            "prompt": (
                "\u4f4e\u3081\u306e\u58f0\u306e\u7537\u6027\u304c\u3001"
                "\u4e01\u5be7\u306b\u9053\u3092\u5c0b\u306d\u3066\u3044"
                "\u308b\u3002\u7a4f\u3084\u304b\u3067\u793c\u5100\u6b63"
                "\u3057\u304f\u3001\u4f59\u88d5\u306e\u3042\u308b\u53e3"
                "\u8abf\u3002"
            ),
        },
        {
            "id": "anxious_woman",
            "label": "Anxious Young Woman",
            "prompt": (
                "\u82e5\u3044\u5973\u6027\u304c\u3001\u614c\u3066\u305f"
                "\u69d8\u5b50\u3067\u65e9\u53e3\u306b\u8a71\u3057\u3066"
                "\u3044\u308b\u3002\u7126\u308a\u3068\u4e0d\u5b89\u304c"
                "\u58f0\u306b\u306b\u3058\u3093\u3067\u3044\u308b\u3002"
            ),
        },
        {
            "id": "hurt_crying",
            "label": "Hurt and Crying",
            "prompt": (
                "\u6df1\u304f\u50b7\u3064\u304d\u3001\u4eca\u306b\u3082"
                "\u6ce3\u304d\u51fa\u3057\u305d\u3046\u306a\u69d8\u5b50"
                "\u3002\u58f0\u304c\u9707\u3048\u3066\u304a\u308a\u3001"
                "\u60b2\u75db\u306a\u30c8\u30fc\u30f3\u3067\u5f31\u3005"
                "\u3057\u304f\u8a71\u3059\u3002"
            ),
        },
        {
            "id": "angry_woman",
            "label": "Angry Woman",
            "prompt": (
                "\u6fc0\u3057\u3044\u6012\u308a\u3092\u611f\u3058\u3066"
                "\u304a\u308a\u3001\u58f0\u3092\u8352\u3089\u3052\u3066"
                "\u3044\u308b\u3002\u76f8\u624b\u3092\u8cac\u3081\u7acb"
                "\u3066\u308b\u3088\u3046\u306a\u5f37\u3044\u53e3\u8abf"
                "\u3067\u3001\u611f\u60c5\u7684\u306a\u30c8\u30fc\u30f3"
                "\u3002"
            ),
        },
        {
            "id": "calm_narrator",
            "label": "Calm Narrator",
            "prompt": (
                "\u7a4f\u3084\u304b\u306a\u8a9e\u308a\u624b\u304c\u3001"
                "\u805e\u304d\u53d6\u308a\u3084\u3059\u3044\u58f0\u3067"
                "\u3086\u3063\u304f\u308a\u3068\u7269\u8a9e\u3092\u8aad"
                "\u307f\u805e\u304b\u305b\u3066\u3044\u308b\u3002"
            ),
        },
        {
            "id": "cheerful_elder",
            "label": "Cheerful Elder",
            "prompt": (
                "\u660e\u308b\u304f\u5143\u6c17\u306a\u9ad8\u9f62\u306e"
                "\u7537\u6027\u3002\u89aa\u3057\u307f\u3084\u3059\u304f"
                "\u3001\u6e29\u304b\u307f\u306e\u3042\u308b\u53e3\u8abf"
                "\u3067\u697d\u3057\u305d\u3046\u306b\u8a71\u3057\u3066"
                "\u3044\u308b\u3002"
            ),
        },
    ),
    sample_presets=(
        {
            "id": "thanks_smile",
            "label": "Smiling thanks",
            "text": (
                "\u672c\u65e5\u306f\u304a\u8d8a\u3057\u3044\u305f\u3060"
                "\u304d\u3001\u8aa0\u306b\u3042\u308a\u304c\u3068\u3046"
                "\u3054\u3056\u3044\u307e\u3059\u3002\U0001f60a"
            ),
        },
        {
            "id": "tired_sigh",
            "label": "Tired sigh",
            "text": (
                "\u3042\u3041\u3001\u75b2\u308c\u305f\u2026\U0001f62e"
                "\u200d\U0001f4a8 \u5c11\u3057\u4f11\u307e\u305b\u3066"
                "\u304f\u3060\u3055\u3044\u3002"
            ),
        },
        {
            "id": "whisper",
            "label": "Whisper",
            "text": "\U0001f442 \u305d\u3063\u3068\u3001\u79d8\u5bc6\u306e\u8a71\u3092\u3059\u308b\u306d\u3002",
        },
        {
            "id": "cough",
            "label": "Cough",
            "text": (
                "\U0001f927 \u3054\u3081\u3093\u3001\u5c11\u3057\u98a8"
                "\u90aa\u6c17\u5473\u307f\u305f\u3044\u3002"
            ),
        },
        {
            "id": "story_narration",
            "label": "Storytelling",
            "text": (
                "\U0001f4d6 \u3080\u304b\u3057\u3080\u304b\u3057\u3001"
                "\u3042\u308b\u9759\u304b\u306a\u6e2f\u753a\u306b\u304a"
                "\u3058\u3044\u3055\u3093\u304c\u4f4f\u3093\u3067\u3044"
                "\u307e\u3057\u305f\u3002"
            ),
        },
    ),
    tag_hint=(
        "Emoji tags include: \U0001f442 whisper, \U0001f62e\u200d\U0001f4a8 sigh, "
        "\U0001f92d chuckle, \U0001f62d crying, \U0001f631 scream, \U0001f927 cough, "
        "\U0001f60a cheerful, \U0001f620 angry, \U0001f632 surprised, "
        "\U0001f4d6 narration, \u23e9 fast, \U0001f422 slow, \u23f8\ufe0f pause"
    ),
)

#: Irodori-TTS v5 uses Voice: <caption> for design (RF checkpoints) and
#: native bracket/scope annotation tags ([笑い], [ため息], <whisper>, <slow>).
IRODORI_V5_DESIGN_SPEC = VoiceDesignSpec(
    mode="free_text",
    presets=(
        {
            "id": "formal_man",
            "label": "Formal Male",
            "prompt": (
                "\u843d\u3061\u7740\u3044\u305f\u5927\u4eba\u306e\u7537\u6027\u3002"
                "\u6df1\u304f\u97ff\u304f\u58f0\u3067\u4e01\u5be7\u306b\u8a71\u3059\u3002"
            ),
        },
        {
            "id": "bright_woman",
            "label": "Bright Female Clerk",
            "prompt": (
                "\u82e5\u304f\u5143\u6c17\u306a\u5973\u6027\u306e\u58f0\u3002"
                "\u660e\u308b\u304f\u30cf\u30ad\u30cf\u30ad\u3068\u3057\u305f\u5c11\u3057\u9ad8\u3081\u306e\u30c8\u30fc\u30f3\u3002"
            ),
        },
        {
            "id": "calm_narrator",
            "label": "Calm Narrator",
            "prompt": (
                "\u7a4f\u3084\u304b\u306a\u8a9e\u308a\u624b\u3002"
                "\u805e\u304d\u53d6\u308a\u3084\u3059\u3044\u58f0\u3067\u3086\u3063\u304f\u308a\u3068\u7269\u8a9e\u3092\u8aad\u307f\u805e\u304b\u305b\u308b\u3002"
            ),
        },
        {
            "id": "gentle_young_woman",
            "label": "Gentle Young Woman",
            "prompt": (
                "\u3084\u3055\u3057\u304f\u89aa\u3057\u307f\u3084\u3059\u3044\u82e5\u3044\u5973\u6027\u306e\u58f0\u3002"
                "\u67d4\u3089\u304b\u3044\u606f\u9063\u3044\u3067\u7a4f\u3084\u304b\u306b\u8a71\u3059\u3002"
            ),
        },
        {
            "id": "deep_dramatic_male",
            "label": "Deep Dramatic Male",
            "prompt": (
                "\u4f4e\u304f\u91cd\u539a\u306a\u7537\u6027\u306e\u58f0\u3002"
                "\u9759\u304b\u306a\u7dca\u5f35\u611f\u3092\u542b\u3093\u3060\u91cd\u307f\u306e\u3042\u308b\u8a9e\u308a\u53e3\u3002"
            ),
        },
        {
            "id": "cheerful_elder",
            "label": "Cheerful Elder",
            "prompt": (
                "\u660e\u308b\u304f\u5143\u6c17\u306a\u9ad8\u9f62\u306e\u7537\u6027\u3002"
                "\u6e29\u304b\u307f\u306e\u3042\u308b\u53e3\u8abf\u3067\u697d\u3057\u305d\u3046\u306b\u8a71\u3059\u3002"
            ),
        },
    ),
    sample_presets=(
        {
            "id": "thanks_polite",
            "label": "Polite greeting",
            "text": (
                "\u672c\u65e5\u306f\u304a\u8d8a\u3057\u3044\u305f\u3060\u304d\u3001"
                "\u8aa0\u306b\u3042\u308a\u304c\u3068\u3046\u3054\u3056\u3044\u307e\u3059\u3002"
            ),
        },
        {
            "id": "waiting_sigh",
            "label": "Sigh",
            "text": (
                "\u3069\u3046\u3057\u3066\u3082\u3063\u3068\u65e9\u304f\u6559\u3048\u3066\u304f\u308c\u306a\u304b\u3063\u305f\u306e\uff1f"
                "[\u305f\u3081\u606f]\u79c1\u3001\u305a\u3063\u3068\u5f85\u3063\u3066\u305f\u306e\u306b\u3002"
            ),
        },
        {
            "id": "chuckle",
            "label": "Laughter",
            "text": (
                "[\u7b11\u3044]\u305d\u308c\u306f\u307b\u3093\u3068\u3046\u306b\u610f\u5916\u3060\u3063\u305f\u306d\u3002"
            ),
        },
        {
            "id": "whisper_scope",
            "label": "Whisper",
            "text": (
                "<whisper>\u3053\u306e\u8a71\u306f\u3001\u307b\u304b\u306e\u4eba\u306b\u306f\u79d8\u5bc6\u3060\u3088\u3002</whisper>"
            ),
        },
        {
            "id": "slow_scope",
            "label": "Slow narration",
            "text": (
                "<slow>\u9759\u304b\u306a\u6e2f\u753a\u306b\u3001\u3084\u304c\u3066\u591c\u304c\u8a2a\u308c\u307e\u3057\u305f\u3002</slow>"
            ),
        },
    ),
    tag_hint="Annotation tags include: [\u7b11\u3044], [\u305f\u3081\u606f], [\u54b3], [\u6ce3\u304d], <whisper>, <slow>",
)

#: Ming 3.0 TTS examples follow the upstream cookbook's free-form and
#: voice-design examples, plus its inline paralinguistic tags.
MING3_DESIGN_SPEC = VoiceDesignSpec(
    mode="free_text",
    presets=(
        {
            "id": "warm_storytelling",
            "label": "Warm Storytelling",
            "prompt": "Speak in a warm, intimate storytelling voice, unhurried.",
        },
        {
            "id": "encouraging_coach",
            "label": "Encouraging Coach",
            "prompt": (
                "Sound like an encouraging sports coach, energetic and firm "
                "without shouting."
            ),
        },
        {
            "id": "calm_adult_man",
            "label": "Calm Adult Man",
            "prompt": "A calm adult man with a clear, warm voice.",
        },
        {
            "id": "bedtime_zh",
            "label": "Gentle Bedtime Story",
            "prompt": (
                "\u7528\u6e29\u67d4\u3001\u8212\u7f13\u7684\u58f0\u97f3"
                "\u8bb2\u8ff0\u7761\u524d\u6545\u4e8b\uff0c\u50cf\u5728"
                "\u8f7b\u58f0\u5b89\u6170\u5b69\u5b50\u3002"
            ),
        },
        {
            "id": "asmr_whisper",
            "label": "ASMR Whisper",
            "prompt": (
                "\u8fd9\u662f\u4e00\u79cdASMR\u8033\u8bed\uff0c\u8f7b"
                "\u67d4\u7684\u666e\u901a\u8bdd\u5973\u58f0\uff0c\u6c14"
                "\u97f3\u6210\u5206\u91cd\uff0c\u97f3\u91cf\u6781\u4f4e"
                "\uff0c\u7d27\u8d34\u9ea6\u514b\u98ce\uff0c\u8bed\u901f"
                "\u6781\u6162\u3002"
            ),
        },
        {
            "id": "empress_roleplay",
            "label": "Dignified Empress",
            "prompt": (
                "\u8fd9\u662f\u4e00\u4e2a\u5bab\u6597\u5267\u4e2d\u7684"
                "\u5a01\u4e25\u7687\u540e\u7684\u58f0\u97f3\uff0c\u4e2d"
                "\u5e74\u5973\u6027\u58f0\u97f3\u6c89\u7a33\uff0c\u8bed"
                "\u901f\u96cd\u5bb9\u548c\u7f13\uff0c\u8bed\u6c14\u8868"
                "\u9762\u6ce2\u6f9c\u4e0d\u60ca\uff0c\u5b9e\u5219\u6697"
                "\u85cf\u950b\u8292\u548c\u4e45\u5c45\u4e0a\u4f4d\u7684"
                "\u5a01\u538b\u3002"
            ),
        },
        {
            "id": "clear_child",
            "label": "Clear Child Voice",
            "prompt": (
                "A clear, sweet child voice with brisk pacing, precise "
                "articulation and cheerful, expressive delivery."
            ),
        },
        {
            "id": "night_radio",
            "label": "Night Radio Host",
            "prompt": (
                "A warm, thoughtful radio host with a calm, unhurried voice and "
                "a gentle smile."
            ),
        },
    ),
    sample_presets=(
        {
            "id": "warm_greeting",
            "label": "Warm greeting",
            "text": "Good evening. [Breathing] The harbor is quiet tonight.",
        },
        {
            "id": "sigh_line",
            "label": "Sigh line",
            "text": "[Sigh] I have been waiting all afternoon for your answer.",
        },
        {
            "id": "surprise_line",
            "label": "Surprised reaction",
            "text": (
                "You did not tell me? [Surprise-ah] I thought we agreed on the plan!"
            ),
        },
        {
            "id": "laugh_line",
            "label": "Laugh line",
            "text": (
                "[Laughter] That is the funniest thing I have heard all week."
            ),
        },
        {
            "id": "question_line",
            "label": "Curious question",
            "text": "[Question-en] Did you leave the window open in the study?",
        },
    ),
    tag_hint=(
        "Paralinguistic tags: [Breathing], [Cough], [Sigh], [Laughter], [Uhm], "
        "[Surprise-ah], [Surprise-oh], [Dissatisfaction-hnn], [Confirmation-en], "
        "[Question-ei], [Question-ah], [Question-en], [Question-oh], "
        "[Question-huh]"
    ),
)

#: MOSS-VoiceGenerator examples follow its model card and bundled docs.
MOSS_VOICEGEN_DESIGN_SPEC = VoiceDesignSpec(
    mode="free_text",
    presets=(
        {
            "id": "warm_radio",
            "label": "Warm Radio Host",
            "prompt": "A warm male radio voice in his fifties, calm, never shrill.",
        },
        {
            "id": "warm_female_narrator",
            "label": "Warm Female Narrator",
            "prompt": (
                "A warm female narrator in her thirties with a clear, gentle "
                "voice and measured pacing."
            ),
        },
        {
            "id": "soft_late_night",
            "label": "Soft Late Night",
            "prompt": (
                "A soft, breathy female voice close to the microphone, slow, "
                "relaxed and intimate."
            ),
        },
        {
            "id": "bright_young_woman",
            "label": "Bright Young Woman",
            "prompt": (
                "A bright, energetic young woman with clear diction and lively "
                "pacing."
            ),
        },
        {
            "id": "deep_documentary",
            "label": "Deep Documentary",
            "prompt": (
                "A deep, resonant middle-aged male voice with calm, authoritative "
                "delivery."
            ),
        },
        {
            "id": "playful_character",
            "label": "Playful Character",
            "prompt": (
                "A playful, mischievous young voice with a light, teasing tone "
                "and quick pacing."
            ),
        },
        {
            "id": "elder_storyteller",
            "label": "Elder Storyteller",
            "prompt": (
                "A gentle elderly voice with a warm, weathered timbre and slow "
                "storytelling pace."
            ),
        },
        {
            "id": "cheerful_child",
            "label": "Cheerful Child",
            "prompt": (
                "A cheerful child voice, bright and expressive, with quick, "
                "excited delivery."
            ),
        },
        {
            "id": "gentle_chinese",
            "label": "Gentle Chinese Voice",
            "prompt": (
                "\u4e00\u4e2a\u6e29\u67d4\u7684\u5e74\u8f7b\u5973\u58f0"
                "\uff0c\u8bed\u901f\u9002\u4e2d\uff0c\u58f0\u97f3\u6e05"
                "\u6670\u800c\u6709\u611f\u67d3\u529b\u3002"
            ),
        },
    ),
    sample_presets=(
        {
            "id": "late_show",
            "label": "Late show",
            "text": "Good evening, and welcome back to the late show.",
        },
        {
            "id": "harbor_line",
            "label": "Harbor line",
            "text": "Chapter one: a cold wind crossed the harbor before dawn.",
        },
        {
            "id": "chinese_greeting",
            "label": "Chinese greeting",
            "text": (
                "\u4eca\u5929\u5929\u6c14\u5f88\u597d\uff0c\u6211\u4eec"
                "\u4e00\u8d77\u53bb\u516c\u56ed\u6563\u6b65\u5427\u3002"
            ),
        },
    ),
)

# -- Unified audio.cpp GGUF manifests ------------------------------------
#
# Every local TTS model now runs through the single audio.cpp native runner.
# Variant definitions are projected directly from the declarative GGUF
# registry so the PyQt UI, WebUI, API and installer share one source of truth.

from abogen.domain import gguf_registry as _gguf_registry  # noqa: E402

KOKORO_LANGUAGES = _gguf_registry.KOKORO_LANGUAGES
SUPERTONIC_LANGUAGES = _gguf_registry.SUPERTONIC_LANGUAGES
CHATTERBOX_MULTILINGUAL_LANGUAGES = _gguf_registry.CHATTERBOX_MULTILINGUAL_LANGUAGES
QWEN_LANGUAGES = _gguf_registry.QWEN_LANGUAGES
VOXCPM_LANGUAGES = _gguf_registry.VOXCPM_LANGUAGES
AUDIO8_LANGUAGES = _gguf_registry.AUDIO8_LANGUAGES
DOTS_LANGUAGES = _gguf_registry.DOTS_LANGUAGES
INDEX_TTS_LANGUAGES = _gguf_registry.INDEX_TTS_LANGUAGES
BREEZE_LANGUAGES = _gguf_registry.BREEZE_LANGUAGES
COSYVOICE_LANGUAGES = _gguf_registry.COSYVOICE_LANGUAGES
MOSS_TTS_NANO_LANGUAGES = _gguf_registry.MOSS_TTS_NANO_LANGUAGES
OMNIVOICE_LANGUAGES = _gguf_registry.OMNIVOICE_LANGUAGES
QWEN_VOICES = _gguf_registry.QWEN_VOICES
OMNIVOICE_VOICES = _gguf_registry.OMNIVOICE_VOICES


def _native_runtime_manifest(engine_id: str, variants: Tuple["VariantManifest", ...]) -> RuntimeManifest:
    """Return the one shared audio.cpp runtime description for an engine."""
    min_vram = min((v.min_vram_gb for v in variants if v.min_vram_gb), default=0.0)
    min_ram = min((v.min_ram_gb for v in variants if v.min_ram_gb), default=0.0)
    return RuntimeManifest(
        platforms=("linux", "windows", "darwin"),
        requires_gpu=False,
        min_vram_gb=min_vram,
        min_ram_gb=min_ram,
        native_runtime="audiocpp",
        notes=(
            f"{engine_id} runs through the shared 0xShug0/audio.cpp native "
            "runner (CPU, CUDA, Vulkan, ROCm or Metal)."
        ),
    )


def _variant_from_gguf(spec: "_gguf_registry.GgufModelSpec") -> VariantManifest:
    """Project one declarative GGUF registry entry to a manifest variant."""
    extra_quants = tuple(
        {
            "id": quant.id,
            "label": quant.label,
            "filename": quant.filename,
            "size_bytes": int(quant.size_bytes),
            "notes": quant.notes,
        }
        for quant in spec.extra_quants
    )
    return VariantManifest(
        id=spec.id,
        name=spec.name,
        description=spec.description,
        capabilities=spec.capabilities,
        size_bytes=spec.size_bytes,
        repo_id=spec.repo_id,
        revision=spec.revision,
        download_patterns=spec.all_download_patterns,
        license_name=spec.license_name,
        license_url=spec.license_url,
        license_commercial=spec.license_commercial,
        requires_license_acceptance=spec.requires_license_acceptance,
        acceptance_key=spec.acceptance_key,
        languages=spec.languages,
        sample_rate=spec.sample_rate,
        voice_ids=spec.voice_ids,
        min_vram_gb=spec.min_vram_gb,
        min_ram_gb=spec.min_ram_gb,
        requires_gpu=spec.requires_gpu,
        cpu_only=spec.cpu_only,
        is_default=spec.is_default,
        is_recommended=bool(getattr(spec, "is_recommended", False) or spec.is_default),
        source=spec.source,
        quality_notes=spec.quality_notes,
        storage=spec.storage,
        estimated_vram_bytes=spec.estimated_vram_bytes,
        estimated_ram_bytes=spec.estimated_ram_bytes,
        extra_repos=(),
        supports_seed=spec.supports_seed,
        supports_reference_anchor=spec.supports_reference_anchor,
        anchor_variant_id=spec.anchor_variant_id,
        recommended_anchor_seconds=spec.recommended_anchor_seconds,
        recommended_clone_seconds=spec.recommended_clone_seconds,
        clone_requires_transcript=spec.requires_ref_transcript,
        supports_clone_direction=spec.supports_clone_direction,
        watermark_note=spec.watermark_note,
        platforms=spec.platforms,
        architectures=spec.architectures,
        family=spec.family,
        gguf=spec.filename,
        quant=spec.quant,
        quant_label=spec.quant_label,
        model_group=spec.model_group,
        supports_voice_mixer=spec.supports_voice_mixer,
        supports_cloning=spec.supports_cloning,
        requires_ref_transcript=spec.requires_ref_transcript,
        supports_voice_design=spec.supports_voice_design,
        supports_emotion_tags=spec.supports_emotion_tags,
        supports_streaming=spec.supports_streaming,
        requires_espeak=spec.requires_espeak,
        license_type=spec.license_type,
        vram_gb_estimate=spec.vram_gb_estimate,
        extra_quants=extra_quants,
        community_model=spec.community_model,
    )


def _engine_from_registry(
    *,
    engine_id: str,
    name: str,
    version: str,
    description: str,
    author: str,
    license_name: str,
    license_url: str,
    model_card_url: str,
    source_url: str,
    docs_url: str,
    languages: Tuple[str, ...],
    help_text: str,
    plugin_id: str = "",
    voice_blend: bool = False,
    design_spec: Optional[VoiceDesignSpec] = None,
) -> EngineManifest:
    specs = _gguf_registry.get_model_by_engine(engine_id)
    if not specs:
        raise RuntimeError(f"No GGUF registry entries exist for engine {engine_id}")
    variants = tuple(_variant_from_gguf(spec) for spec in specs)
    return EngineManifest(
        id=engine_id,
        name=name,
        version=version,
        description=description,
        author=author,
        model_card_url=model_card_url,
        source_url=source_url,
        docs_url=docs_url,
        license_name=license_name,
        license_url=license_url,
        languages=languages,
        plugin_id=plugin_id or engine_id,
        voice_blend=voice_blend,
        help_text=help_text,
        design_spec=design_spec,
        runtime=_native_runtime_manifest(engine_id, variants),
        variants=variants,
        family=specs[0].family,
    )


ENGINE_MANIFESTS: Tuple[EngineManifest, ...] = (
    _engine_from_registry(
        engine_id="kokoro",
        name="Kokoro 82M",
        version="1.0.0",
        description="Fast, natural 82M narration on CPU or GPU with 54 built-in voices.",
        author="hexgrad",
        model_card_url="https://huggingface.co/audio-cpp/audio.cpp-gguf",
        source_url="https://github.com/0xShug0/audio.cpp",
        docs_url="https://github.com/0xShug0/audio.cpp/blob/main/docs/models/kokoro_tts.md",
        license_name="Apache-2.0",
        license_url="https://huggingface.co/hexgrad/Kokoro-82M",
        languages=KOKORO_LANGUAGES,
        voice_blend=True,
        help_text=(
            "Kokoro is the smallest and fastest engine. It has 54 preset voices, "
            "supports native audio.cpp voice mixing (voiceA(1)+voiceB(0.5)), and "
            "runs well on a CPU. Requires espeak-ng; runs through the shared "
            "audio.cpp runner."
        ),
    ),
    _engine_from_registry(
        engine_id="supertonic",
        name="Supertonic 3",
        version="3.0.0",
        description="44.1 kHz multilingual engine; crisp and fast on CPU.",
        author="Supertone",
        model_card_url="https://huggingface.co/audio-cpp/audio.cpp-gguf",
        source_url="https://github.com/0xShug0/audio.cpp",
        docs_url="https://github.com/0xShug0/audio.cpp/blob/main/docs/tts.md",
        license_name="BigScience OpenRAIL-M / MIT (SDK)",
        license_url="https://huggingface.co/supertone-oss-archive/supertonic-3/raw/main/LICENSE",
        languages=SUPERTONIC_LANGUAGES,
        help_text=(
            "Supertonic is a compact engine with 31-language support and high "
            "output quality. It runs through the shared audio.cpp runner."
        ),
    ),
    _engine_from_registry(
        engine_id="pocket_tts",
        name="Pocket TTS",
        version="4.0.1",
        description="Kyutai 100M English engine with built-in voices and zero-shot cloning.",
        author="Kyutai",
        model_card_url="https://huggingface.co/audio-cpp/audio.cpp-gguf",
        source_url="https://github.com/0xShug0/audio.cpp",
        docs_url="https://github.com/0xShug0/audio.cpp/blob/main/docs/tts.md",
        license_name="MIT (code) / CC-BY-4.0 (weights) + AUP",
        license_url="https://huggingface.co/kyutai/pocket-tts",
        languages=("en",),
        help_text=(
            "Pocket TTS is small and fast on CPU. It has built-in voices and can "
            "clone a reference voice from its GGUF package."
        ),
    ),
    _engine_from_registry(
        engine_id="kitten_tts",
        name="KittenTTS",
        version="0.8.0",
        description="Ultra-compact CPU-first engine with preset voices.",
        author="KittenML",
        model_card_url="https://huggingface.co/audio-cpp/audio.cpp-gguf",
        source_url="https://github.com/0xShug0/audio.cpp",
        docs_url="https://github.com/0xShug0/audio.cpp/blob/main/docs/models/kitten_tts.md",
        license_name="Apache-2.0",
        license_url="https://github.com/KittenML/KittenTTS",
        languages=("en",),
        help_text=(
            "KittenTTS Mini 0.8 and KittenTTS 2 Mini are preset-voice models "
            "that require espeak-ng. Micro 0.8 and Nano 0.8 are not offered."
        ),
    ),
    _engine_from_registry(
        engine_id="chatterbox",
        name="Chatterbox",
        version="0.1.7",
        description="Resemble AI narration with paralinguistic tags and zero-shot cloning.",
        author="Resemble AI",
        model_card_url="https://huggingface.co/audio-cpp/audio.cpp-gguf",
        source_url="https://github.com/0xShug0/audio.cpp",
        docs_url="https://github.com/0xShug0/audio.cpp/blob/main/docs/tts.md#chatterbox",
        license_name="MIT (PerTh watermarked)",
        license_url="https://github.com/resemble-ai/chatterbox",
        languages=CHATTERBOX_MULTILINGUAL_LANGUAGES,
        help_text=(
            "Chatterbox adds expressive tags and cloning. The Turbo variant has "
            "a built-in voice and emotion tags but does not clone custom voices; "
            "use Chatterbox Multilingual for cloning across 23 languages. Output "
            "is watermarked with PerTh."
        ),
    ),
    _engine_from_registry(
        engine_id="qwen3_tts",
        name="Qwen3-TTS",
        version="0.1.1",
        description="10-language expressive TTS with separate preset, design and cloning weights.",
        author="Qwen Team",
        model_card_url="https://huggingface.co/audio-cpp/audio.cpp-gguf",
        source_url="https://github.com/0xShug0/audio.cpp",
        docs_url="https://github.com/0xShug0/audio.cpp/blob/main/docs/models/qwen3_tts.md",
        license_name="Apache-2.0",
        license_url="https://github.com/QwenLM/Qwen3-TTS",
        languages=QWEN_LANGUAGES,
        design_spec=QWEN3_DESIGN_SPEC,
        help_text=(
            "Qwen3-TTS uses one model per job, and the three models are not "
            "interchangeable. CustomVoice handles preset narration with nine "
            "built-in speakers and style instructions. Base clones a voice from "
            "reference audio and its transcript. VoiceDesign creates a new voice "
            "from a written description. Abogen automatically picks the right "
            "installed GGUF for each feature."
        ),
    ),
    _engine_from_registry(
        engine_id="voxcpm",
        name="VoxCPM 2",
        version="2.0.3",
        description="30-language 48 kHz cloning and voice design from a natural-language prompt.",
        author="OpenBMB",
        model_card_url="https://huggingface.co/audio-cpp/audio.cpp-gguf",
        source_url="https://github.com/0xShug0/audio.cpp",
        docs_url="https://github.com/0xShug0/audio.cpp/blob/main/docs/tts.md#voxcpm2",
        license_name="Apache-2.0",
        license_url="https://github.com/OpenBMB/VoxCPM",
        languages=VOXCPM_LANGUAGES,
        design_spec=VOXCPM2_DESIGN_SPEC,
        help_text=(
            "VoxCPM 2 clones a reference voice or designs one from a written "
            "description in 30 languages, and outputs 48 kHz audio. Pick Q4_K, "
            "Q6_K, Q8_0 or BF16 to fit your VRAM. Runs through the shared "
            "audio.cpp runner."
        ),
    ),
    _engine_from_registry(
        engine_id="audio8_tts",
        name="Audio8 TTS",
        version="0.6.0",
        description="44.1 kHz multilingual cloning that needs an exact reference transcript.",
        author="Edge0",
        model_card_url="https://huggingface.co/js-byte/Audio8-TTS-Preview-0.6b-GGUF",
        source_url="https://github.com/Edge0-AI/Audio8_TTS",
        docs_url="https://github.com/0xShug0/audio.cpp/blob/main/docs/models/audio8_tts.md",
        license_name="Apache-2.0",
        license_url="https://github.com/Edge0-AI/Audio8_TTS",
        languages=AUDIO8_LANGUAGES,
        help_text=(
            "Audio8 is a community GGUF model using the audio8_tts family. It "
            "clones a voice at 44.1 kHz, supports streaming, and requires the "
            "exact transcript of the reference audio."
        ),
    ),
    _engine_from_registry(
        engine_id="dots_tts",
        name="Dot.TTS",
        version="0.3.1",
        description="2B 48 kHz multilingual voice cloning engine.",
        author="Studio Dots",
        model_card_url="https://huggingface.co/audio-cpp/audio.cpp-gguf",
        source_url="https://github.com/studio-dots-ai/dots.tts",
        docs_url="https://github.com/0xShug0/audio.cpp/blob/main/docs/models/dots_tts.md",
        license_name="Apache-2.0",
        license_url="https://github.com/studio-dots-ai/dots.tts",
        languages=DOTS_LANGUAGES,
        help_text=(
            "Dot.TTS produces 48 kHz audio by cloning a reference voice. It needs "
            "a reference recording, its transcript, and substantial GPU memory."
        ),
    ),
    _engine_from_registry(
        engine_id="index_tts",
        name="IndexTTS",
        version="2.5.0",
        description="Multilingual zero-shot cloning with text emotion guidance.",
        author="bilibili IndexTTS Team",
        model_card_url="https://huggingface.co/audio-cpp/audio.cpp-gguf",
        source_url="https://github.com/index-tts/index-tts",
        docs_url="https://github.com/0xShug0/audio.cpp/blob/main/docs/models/index_tts2.md",
        license_name="Bilibili Model Use License Agreement",
        license_url="https://github.com/index-tts/index-tts/blob/main/LICENSE",
        languages=INDEX_TTS_LANGUAGES,
        help_text=(
            "IndexTTS 2.5 is a cloning engine with text emotion control. It runs "
            "through the shared audio.cpp runner and uses about 6 GB VRAM. The "
            "weights use the Bilibili Model Use License."
        ),
    ),
    _engine_from_registry(
        engine_id="breeze_tts_2",
        name="Breeze-TTS-2",
        version="2.0.0",
        description="Real-time English/Chinese cloning and voice design (non-commercial weights).",
        author="BreezeBlue",
        model_card_url="https://huggingface.co/audio-cpp/audio.cpp-gguf",
        source_url="https://github.com/0xShug0/audio.cpp",
        docs_url="https://github.com/0xShug0/audio.cpp/blob/main/docs/models/breeze_tts.md",
        license_name="Research & Non-Commercial License v1.1",
        license_url="https://huggingface.co/BreezeBlue/breeze-tts-2",
        languages=BREEZE_LANGUAGES,
        design_spec=BREEZE_DESIGN_SPEC,
        help_text=(
            "Breeze-TTS-2 provides cloning, voice design and voice direction. The "
            "open weights are for personal and research use only; commercial "
            "outputs require BreezeBlue's paid API. On 6 GB VRAM or less choose "
            "Q4_K or Q4_0."
        ),
    ),
    _engine_from_registry(
        engine_id="omnivoice",
        name="OmniVoice",
        version="0.2.1",
        description="600+ language zero-shot cloning and attribute-based voice design.",
        author="k2-fsa / Next-gen Kaldi",
        model_card_url="https://huggingface.co/audio-cpp/audio.cpp-gguf",
        source_url="https://github.com/0xShug0/audio.cpp",
        docs_url="https://github.com/0xShug0/audio.cpp/blob/main/docs/models/omnivoice.md",
        license_name="Apache-2.0 (code) / CC-BY-NC-4.0 (weights)",
        license_url="https://huggingface.co/k2-fsa/OmniVoice",
        languages=OMNIVOICE_LANGUAGES,
        design_spec=OMNIVOICE_DESIGN_SPEC,
        help_text=(
            "OmniVoice clones a voice from a sample or designs one from comma "
            "separated attributes such as gender, age, pitch, accent and whisper. "
            "The weights are non-commercial."
        ),
    ),
    _engine_from_registry(
        engine_id="cosyvoice",
        name="CosyVoice 3",
        version="3.0.0",
        description="Multilingual cloning and instruct narration on a compact 0.5B model.",
        author="FunAudioLLM",
        model_card_url="https://huggingface.co/audio-cpp/audio.cpp-gguf",
        source_url="https://github.com/0xShug0/audio.cpp",
        docs_url="https://github.com/0xShug0/audio.cpp/blob/main/docs/models/cosyvoice3.md",
        license_name="Apache-2.0",
        license_url="https://github.com/FunAudioLLM/CosyVoice",
        languages=COSYVOICE_LANGUAGES,
        help_text=(
            "CosyVoice 3 provides cross-lingual cloning, instruct narration and "
            "long-form generation through the shared audio.cpp runner. Reference "
            "audio and its transcript power cloning."
        ),
    ),
    _engine_from_registry(
        engine_id="moss_tts_nano",
        name="MOSS-TTS-Nano",
        version="1.0.0",
        description="Compact 100M multilingual speech model with streaming and cloning.",
        author="OpenMOSS",
        model_card_url="https://huggingface.co/audio-cpp/audio.cpp-gguf",
        source_url="https://github.com/0xShug0/audio.cpp",
        docs_url="https://github.com/0xShug0/audio.cpp/blob/main/docs/models/moss_tts_nano.md",
        license_name="Apache-2.0",
        license_url="https://github.com/OpenMOSS/MOSS-TTS-Nano",
        languages=MOSS_TTS_NANO_LANGUAGES,
        help_text=(
            "MOSS-TTS-Nano is a small multilingual model with lightweight "
            "streaming and zero-shot cloning. It is friendly to CPUs and runs "
            "through the shared audio.cpp runner."
        ),
    ),
)


# Shared forced aligner manifest: not listed as a TTS engine in the Models
# engine grid, but registered for one-click installs and model resolution.
ALIGNER_ENGINE = _engine_from_registry(
    engine_id="qwen3_forced_aligner",
    name="Qwen3 Forced Aligner 0.6B",
    version="0.9.9",
    description="Exact word-level timestamp alignment shared by every TTS engine.",
    author="audio.cpp",
    model_card_url="https://huggingface.co/audio-cpp/audio.cpp-gguf",
    source_url="https://github.com/0xShug0/audio.cpp",
    docs_url="https://github.com/0xShug0/audio.cpp/blob/main/docs/models/qwen3_forced_aligner.md",
    license_name="Apache-2.0",
    license_url="https://huggingface.co/audio-cpp/audio.cpp-gguf",
    languages=("zh", "en", "yue", "fr", "de", "it", "ja", "ko", "pt", "ru", "es"),
    help_text=(
        "Maps an exact transcript onto generated speech to produce word-level "
        "timestamps for subtitles and Reader highlighting across all engines."
    ),
)

_CATALOG_DESIGN_SPECS: Dict[str, VoiceDesignSpec] = {
    "firered_audio": FIRERED_AUDIO_DESIGN_SPEC,
    "fireredtts3": FIREREDTTS3_DESIGN_SPEC,
    "irodori_tts": IRODORI_DESIGN_SPEC,
    "irodori_tts_v5": IRODORI_V5_DESIGN_SPEC,
    "maya1": MAYA1_DESIGN_SPEC,
    "ming3_tts": MING3_DESIGN_SPEC,
    "moss_voicegen": MOSS_VOICEGEN_DESIGN_SPEC,
}


def _catalog_design_spec(engine_id: str = "") -> VoiceDesignSpec:
    """Model-specific designer metadata, with a free-text generic fallback."""
    key = str(engine_id or "").strip().lower()
    spec = _CATALOG_DESIGN_SPECS.get(key)
    if spec is not None:
        return spec
    return VoiceDesignSpec(
        mode="free_text",
        attribute_groups=QWEN3_DESIGN_SPEC.attribute_groups,
        group_labels=QWEN3_DESIGN_SPEC.group_labels,
        separators=QWEN3_DESIGN_SPEC.separators,
        presets=QWEN3_DESIGN_SPEC.presets,
    )


def _catalog_engine_manifests(
    existing: Tuple[EngineManifest, ...],
) -> Tuple[EngineManifest, ...]:
    """Project the curated catalog families into EngineManifest entries."""
    try:
        from abogen.domain.audiocpp_catalog import catalog_families
    except Exception:
        return existing
    try:
        families = catalog_families()
    except Exception:
        return existing
    existing_ids = {engine.id for engine in existing}
    extra: list[EngineManifest] = []
    seen_extra_ids: set[str] = set()
    for meta in families.values():
        engine_id = str(meta.engine_id or meta.family).strip()
        if not engine_id or engine_id in existing_ids or engine_id in seen_extra_ids:
            continue
        specs = _gguf_registry.get_model_by_engine(engine_id)
        if not specs:
            continue
        variants = tuple(_variant_from_gguf(spec) for spec in specs)
        if not variants:
            continue
        has_design = any(
            CAPABILITY_VOICE_DESIGN in (variant.capabilities or ())
            for variant in variants
        )
        extra.append(
            EngineManifest(
                id=engine_id,
                name=meta.name,
                version=meta.version,
                description=meta.description,
                author=meta.author,
                model_card_url=meta.model_card_url,
                source_url=meta.source_url,
                docs_url=meta.docs_url,
                license_name=meta.license_name,
                license_url=meta.license_url,
                languages=meta.languages,
                plugin_id=engine_id,
                help_text=meta.help_text or meta.description,
                design_spec=_catalog_design_spec(engine_id) if has_design else None,
                runtime=_native_runtime_manifest(engine_id, variants),
                variants=variants,
                family=specs[0].family,
                community_model=meta.community_model,
                license_summary=meta.license_summary,
                license_restrictions=meta.license_restrictions,
            )
        )
        seen_extra_ids.add(engine_id)
    return existing + tuple(extra)


_BASE_ENGINE_MANIFESTS: Tuple[EngineManifest, ...] = ENGINE_MANIFESTS

ENGINE_MANIFESTS = _catalog_engine_manifests(_BASE_ENGINE_MANIFESTS)

ENGINE_BY_ID = {engine.id: engine for engine in ENGINE_MANIFESTS}


def reload_catalog() -> None:
    """Rebuild dynamic engine manifests from the refreshed GGUF registry."""
    global ENGINE_MANIFESTS, ENGINE_BY_ID
    ENGINE_MANIFESTS = _catalog_engine_manifests(_BASE_ENGINE_MANIFESTS)
    ENGINE_BY_ID = {engine.id: engine for engine in ENGINE_MANIFESTS}

def get_engine(engine_id: str) -> Optional[EngineManifest]:
    """Return an engine manifest by id (case-insensitive)."""
    key = (engine_id or "").strip().lower()
    if key in {"qwen3_forced_aligner", "qwen3-forced-aligner", "qwen3-forced-aligner-0.6b"}:
        return ALIGNER_ENGINE
    return ENGINE_BY_ID.get(key)


def iter_variants() -> Iterable[Tuple[EngineManifest, VariantManifest]]:
    """Yield every ``(engine, variant)`` pair in manifest order."""
    for engine in ENGINE_MANIFESTS:
        for variant in engine.variants:
            yield engine, variant


def get_variant(variant_id: str) -> Optional[Tuple[EngineManifest, VariantManifest]]:
    """Return ``(engine, variant)`` for a catalogue id."""
    target = (variant_id or "").strip()
    for engine, variant in iter_variants():
        if variant.id == target:
            return engine, variant
    for variant in ALIGNER_ENGINE.variants:
        if variant.id == target:
            return ALIGNER_ENGINE, variant
    return None


def variant_supports(variant: VariantManifest, capability: str) -> bool:
    """Return True only when these exact weights provide ``capability``."""
    return (capability or "").strip() in variant.capabilities


def variants_for_capability(
    engine_id: str,
    capability: str,
) -> Tuple[VariantManifest, ...]:
    """Return every variant of ``engine_id`` that provides ``capability``."""
    engine = get_engine(engine_id)
    if engine is None:
        return ()
    return tuple(
        variant
        for variant in engine.variants
        if variant_supports(variant, capability)
    )


def default_variant(engine_id: str) -> Optional[VariantManifest]:
    """Return the default variant of an engine, or its first variant."""
    engine = get_engine(engine_id)
    if engine is None or not engine.variants:
        return None
    for variant in engine.variants:
        if variant.is_default:
            return variant
    return engine.variants[0]


__all__ = [
    "CAPABILITIES",
    "CAPABILITY_DESCRIPTIONS",
    "CAPABILITY_LABELS",
    "CAPABILITY_PRESET_VOICES",
    "CAPABILITY_VOICE_BLEND",
    "CAPABILITY_VOICE_CLONING",
    "CAPABILITY_VOICE_DESIGN",
    "ALIGNER_ENGINE",
    "AUDIO8_LANGUAGES",
    "BREEZE_LANGUAGES",
    "CHATTERBOX_MULTILINGUAL_LANGUAGES",
    "COSYVOICE_LANGUAGES",
    "DOTS_LANGUAGES",
    "ENGINE_BY_ID",
    "ENGINE_MANIFESTS",
    "EngineManifest",
    "INDEX_TTS_LANGUAGES",
    "KOKORO_LANGUAGES",
    "MOSS_TTS_NANO_LANGUAGES",
    "OMNIVOICE_DESIGN_SPEC",
    "OMNIVOICE_LANGUAGES",
    "QWEN3_DESIGN_SPEC",
    "QWEN_LANGUAGES",
    "SUPERTONIC_LANGUAGES",
    "VOXCPM2_DESIGN_SPEC",
    "VOXCPM_LANGUAGES",
    "BREEZE_DESIGN_SPEC",
    "FIRERED_AUDIO_DESIGN_SPEC",
    "FIREREDTTS3_DESIGN_SPEC",
    "IRODORI_DESIGN_SPEC",
    "IRODORI_V5_DESIGN_SPEC",
    "MAYA1_DESIGN_SPEC",
    "MING3_DESIGN_SPEC",
    "MOSS_VOICEGEN_DESIGN_SPEC",
    "RuntimeManifest",
    "VariantManifest",
    "VoiceDesignSpec",
    "default_variant",
    "get_engine",
    "get_variant",
    "iter_variants",
    "reload_catalog",
    "variant_supports",
    "variants_for_capability",
]
