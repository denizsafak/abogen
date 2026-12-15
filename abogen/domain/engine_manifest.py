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
from typing import Dict, Iterable, Optional, Tuple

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
    """Isolated Python runtime required by an engine.

    Attributes:
        python: Exact Python version requested from ``uv``. Empty keeps the
            interpreter that runs the runtime manager.
        packages: Pinned PyPI requirements installed into the isolated venv.
        torch: Exact torch/torchaudio version pair, or empty when the engine
            needs no PyTorch. Both packages always install together.
        git_url: Official repository cloned into the runtime when the engine
            ships inference code instead of a Python package.
        requirements_files: Requirement files inside the checkout.
        modules: Modules imported by the post-install self-test.
        platforms: Supported ``sys.platform`` values. Empty means any.
        requires_gpu: True when the engine cannot run on CPU.
        min_vram_gb: Recommended GPU memory.
        min_ram_gb: Recommended system memory.
        optional_packages: Optional accelerators. Failure never fails install.
        git_branch: Optional branch cloned before checking out ``git_revision``.
        git_revision: Exact commit pinned in the cloned checkout.
        tarball_url: Source archive used when git is unavailable.
        extra_sources: Support source archives, each a dict with ``path``,
            ``tarball_url``, ``revision`` and ``required_path``.
        pip_args: Extra installer flags such as ``--only-binary``.
        editable_install: Install the cloned checkout itself in editable mode.
        native_runtime: Native release runtime id (``audiocpp``) when the
            engine ships a prebuilt binary instead of a Python environment.
        notes: Plain-language compatibility note shown on the card.
    """

    python: str = "3.12"
    packages: Tuple[str, ...] = ()
    torch: str = ""
    git_url: str = ""
    requirements_files: Tuple[str, ...] = ()
    modules: Tuple[str, ...] = ()
    platforms: Tuple[str, ...] = ()
    requires_gpu: bool = False
    min_vram_gb: float = 0.0
    min_ram_gb: float = 0.0
    optional_packages: Tuple[str, ...] = ()
    notes: str = ""
    git_branch: str = ""
    git_revision: str = ""
    tarball_url: str = ""
    extra_sources: Tuple[Dict[str, str], ...] = ()
    pip_args: Tuple[str, ...] = ()
    editable_install: bool = False
    native_runtime: str = ""

    def to_dict(self) -> dict:
        return {
            "python": self.python,
            "packages": list(self.packages),
            "torch": self.torch,
            "git_url": self.git_url,
            "requirements_files": list(self.requirements_files),
            "modules": list(self.modules),
            "platforms": list(self.platforms),
            "requires_gpu": self.requires_gpu,
            "min_vram_gb": self.min_vram_gb,
            "min_ram_gb": self.min_ram_gb,
            "optional_packages": list(self.optional_packages),
            "notes": self.notes,
            "git_branch": self.git_branch,
            "git_revision": self.git_revision,
            "tarball_url": self.tarball_url,
            "extra_sources": [dict(item) for item in self.extra_sources],
            "pip_args": list(self.pip_args),
            "editable_install": self.editable_install,
            "native_runtime": self.native_runtime,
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
        presets: Ready-made prompts, each a dict with ``id``, ``label`` and
            ``prompt``.
    """

    mode: str = "free_text"
    attribute_groups: Dict[str, Dict[str, Tuple[str, ...]]] = field(default_factory=dict)
    group_labels: Dict[str, str] = field(default_factory=dict)
    separators: Dict[str, str] = field(
        default_factory=lambda: {"en": ", ", "zh": "\uff0c"}
    )
    mutually_exclusive_groups: bool = False
    presets: Tuple[Dict[str, str], ...] = ()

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
        source: ``huggingface``, ``local`` or ``supertonic``.
        quality_notes: Extra guidance shown on the card.
        storage: ``folder`` for a full snapshot, ``file`` for one file.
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
    source: str = "huggingface"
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

    def __post_init__(self) -> None:
        # Store capabilities in the one display order, so every consumer
        # (catalogue, selection, labels, plugins) reads the same sequence.
        object.__setattr__(self, "capabilities", order_capabilities(self.capabilities))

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
        }


@dataclass(frozen=True)
class EngineManifest:
    """A TTS engine family with its variants and isolated runtime.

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
            "design_spec": self.design_spec.to_dict() if self.design_spec else None,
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
            "id": "warm_narrator",
            "label": "Warm Audiobook Narrator",
            "prompt": "A warm, steady narrator with crisp diction and gentle pacing.",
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
    ),
)

#: Breeze-TTS-2 voice design is also free-form prose.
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
)

_QWEN_RUNTIME = RuntimeManifest(
    python="3.12",
    torch="2.9.1",
    packages=(
        "qwen-tts==0.1.1",
        "transformers==4.57.3",
        "accelerate==1.12.0",
        "soundfile>=0.13.1",
    ),
    modules=("qwen_tts", "torch", "transformers"),
    optional_packages=("flash-attn",),
    notes=(
        "Pinned to the versions published with qwen-tts 0.1.1. flash-attn is an "
        "optional speed-up; SoX is only used by the 25 Hz tokenizer and is not "
        "needed by the 12 Hz models."
    ),
)


ENGINE_MANIFESTS: Tuple[EngineManifest, ...] = (
    EngineManifest(
        id="kokoro",
        name="Kokoro 82M",
        version="1.0.0",
        description="Fast, natural 82M narration on CPU or GPU with 54 built-in voices.",
        author="hexgrad",
        model_card_url="https://huggingface.co/hexgrad/Kokoro-82M",
        source_url="https://github.com/hexgrad/kokoro",
        docs_url="https://github.com/hexgrad/kokoro#usage",
        license_name="Apache-2.0",
        license_url="https://huggingface.co/hexgrad/Kokoro-82M",
        languages=KOKORO_LANGUAGES,
        plugin_id="kokoro",
        voice_blend=True,
        help_text=(
            "Kokoro is the smallest and fastest engine. It has 54 preset voices, "
            "supports voice mixing, and runs well on a CPU. There is only one "
            "weight set, so nothing to choose."
        ),
        runtime=RuntimeManifest(
            python="3.12",
            torch="2.8.0",
            packages=(
                "kokoro==0.9.4",
                "misaki[zh]==0.9.4",
                "misaki[ja]==0.9.4",
                "transformers>=4.46,<5",
            ),
            modules=("kokoro", "misaki", "torch"),
            notes=(
                "Runs on CPU, NVIDIA CUDA, AMD ROCm, Intel XPU and Apple "
                "Silicon, and needs only about 1 GB of memory."
            ),
        ),
        variants=(
            VariantManifest(
                id="kokoro-82m",
                name="Kokoro 82M + voice pack",
                description="Preset voices and the voice mixer.",
                capabilities=(
                    CAPABILITY_PRESET_VOICES,
                    CAPABILITY_VOICE_BLEND,
                ),
                size_bytes=420_000_000,
                repo_id="hexgrad/Kokoro-82M",
                revision="f3ff3571791e39611d31c381e3a41a3af07b4987",
                license_name="Apache-2.0",
                license_url="https://huggingface.co/hexgrad/Kokoro-82M",
                license_commercial=True,
                languages=KOKORO_LANGUAGES,
                voice_ids=tuple(f"kokoro:{index}" for index in range(54)),
                min_ram_gb=1.0,
                is_default=True,
                quality_notes="Fast, clear narration. Best first engine on a laptop.",
            ),
        ),
    ),
    EngineManifest(
        id="supertonic",
        name="Supertonic 3",
        version="3.0.0",
        description="44.1 kHz multilingual ONNX engine; crisp and fast on CPU.",
        author="Supertone",
        model_card_url="https://huggingface.co/supertone-oss-archive/supertonic-3",
        source_url="https://github.com/supertone-oss-archive/supertonic",
        docs_url="https://github.com/supertone-oss-archive/supertonic#quick-start",
        license_name="BigScience OpenRAIL-M / MIT (SDK)",
        license_url="https://huggingface.co/supertone-oss-archive/supertonic-3/raw/main/LICENSE",
        languages=SUPERTONIC_LANGUAGES,
        plugin_id="supertonic",
        help_text=(
            "Supertonic is a compact ONNX engine with 31-language support and "
            "high output quality. It has one weight set."
        ),
        runtime=RuntimeManifest(
            python="3.12",
            packages=("supertonic==1.3.1",),
            modules=("supertonic", "onnxruntime"),
            notes="CPU ONNX Runtime by default; GPU providers are optional.",
        ),
        variants=(
            VariantManifest(
                id="supertonic-3",
                name="Supertonic 3 ONNX",
                description="Preset multilingual voices.",
                capabilities=(CAPABILITY_PRESET_VOICES,),
                size_bytes=410 * 1024 * 1024,
                repo_id="supertone-oss-archive/supertonic-3",
                revision="aafc6e32416a594460b32413efc49d7fe4ce6d46",
                license_name="BigScience OpenRAIL-M / MIT (SDK)",
                license_url="https://huggingface.co/supertone-oss-archive/supertonic-3/raw/main/LICENSE",
                license_commercial=True,
                requires_license_acceptance=True,
                acceptance_key="supertonic:openrail-m-2022-08-18",
                languages=SUPERTONIC_LANGUAGES,
                voice_ids=tuple(f"supertonic:{index}" for index in range(10)),
                min_ram_gb=1.0,
                is_default=True,
                source="supertonic",
                quality_notes="High-quality 44.1 kHz output. Check the OpenRAIL-M terms.",
            ),
        ),
    ),
    EngineManifest(
        id="pocket_tts",
        name="Pocket TTS",
        version="4.0.1",
        description="Kyutai 100M English engine with built-in voices and zero-shot cloning.",
        author="Kyutai",
        model_card_url="https://huggingface.co/kyutai/pocket-tts",
        source_url="https://github.com/kyutai-labs/pocket-tts",
        docs_url="https://kyutai-labs.github.io/pocket-tts/",
        license_name="MIT (code) / CC-BY-4.0 (weights) + AUP",
        license_url="https://huggingface.co/kyutai/pocket-tts",
        languages=("en",),
        plugin_id="pocket_tts",
        help_text=(
            "Pocket TTS is small and fast on CPU. It has built-in voices and can "
            "clone a reference voice. The cloning weights are gated on Hugging Face."
        ),
        runtime=RuntimeManifest(
            python="3.12",
            torch="2.8.0",
            packages=("pocket-tts==4.0.1",),
            modules=("pocket_tts", "torch"),
            notes="CPU-first; CUDA, ROCm, XPU and Metal are optional.",
        ),
        variants=(
            VariantManifest(
                id="pocket-tts-b6369a24",
                name="Pocket TTS 100M",
                description="Preset voices plus zero-shot cloning.",
                capabilities=(
                    CAPABILITY_PRESET_VOICES,
                    CAPABILITY_VOICE_CLONING,
                ),
                size_bytes=420 * 1024 * 1024,
                repo_id="kyutai/pocket-tts",
                revision="39592ff23c9ef80098bb74895d104c26275fe2c9",
                download_patterns=(
                    "languages/english/*",
                    "embeddings_v3/*",
                    "*.json",
                    "*.yaml",
                    "*.yml",
                    "tokenizer*",
                ),
                license_name="MIT (code) / CC-BY-4.0 (weights) + AUP",
                license_url="https://huggingface.co/kyutai/pocket-tts",
                license_commercial=True,
                requires_license_acceptance=True,
                acceptance_key="pocket_tts:cc-by-4.0-aup-2026",
                languages=("en",),
                voice_ids=(
                    "alba",
                    "marius",
                    "javert",
                    "jean",
                    "fantine",
                    "cosette",
                    "eponine",
                    "azelma",
                ),
                min_ram_gb=2.0,
                is_default=True,
                cpu_only=True,
                min_vram_gb=0.0,
                estimated_vram_bytes=0,
                estimated_ram_bytes=2_500_000_000,
                recommended_clone_seconds=(5.0, 15.0),
                quality_notes="6x+ real-time on CPU. Cloning weights may require a Hugging Face login.",
            ),
        ),
    ),
    EngineManifest(
        id="kitten_tts",
        name="KittenTTS",
        version="0.8.0",
        description="Ultra-compact CPU-first ONNX engine with eight built-in voices.",
        author="KittenML",
        model_card_url="https://huggingface.co/KittenML/kitten-tts-mini-0.8",
        source_url="https://github.com/KittenML/KittenTTS",
        docs_url="https://github.com/KittenML/KittenTTS#usage",
        license_name="Apache-2.0",
        license_url="https://github.com/KittenML/KittenTTS",
        languages=("en",),
        plugin_id="kitten_tts",
        help_text=(
            "KittenTTS is the smallest option. It has eight preset voices and no "
            "cloning or voice design. Pick Micro or Nano when memory is tight."
        ),
        runtime=RuntimeManifest(
            python="3.12",
            torch="2.8.0",
            packages=("kittenml==0.9.9",),
            modules=("kittenml", "onnxruntime"),
            notes=(
                "CPU ONNX models. The vendor package also carries the newer "
                "KittenTTS 2 backend and its PyTorch pair."
            ),
        ),
        variants=(
            VariantManifest(
                id="kitten-tts-mini-0.8",
                name="Mini 0.8",
                description="Eight preset voices, best quality in the family.",
                capabilities=(CAPABILITY_PRESET_VOICES,),
                size_bytes=85_000_000,
                repo_id="KittenML/kitten-tts-mini-0.8",
                revision="c02725660cea441db4c383af69f1f26f5cd00947",
                license_name="Apache-2.0",
                license_url="https://github.com/KittenML/KittenTTS",
                license_commercial=True,
                languages=("en",),
                voice_ids=("Bella", "Jasper", "Luna", "Bruno", "Rosie", "Hugo", "Kiki", "Leo"),
                min_ram_gb=1.0,
                is_default=True,
                quality_notes="Best quality in the KittenTTS family at about 85 MB.",
            ),
            VariantManifest(
                id="kitten-tts-micro-0.8",
                name="Micro 0.8 (40 MB)",
                description="Eight preset voices with lower CPU load.",
                capabilities=(CAPABILITY_PRESET_VOICES,),
                size_bytes=42_000_000,
                repo_id="KittenML/kitten-tts-micro-0.8",
                license_name="Apache-2.0",
                license_url="https://github.com/KittenML/KittenTTS",
                license_commercial=True,
                languages=("en",),
                voice_ids=("Bella", "Jasper", "Luna", "Bruno", "Rosie", "Hugo", "Kiki", "Leo"),
                min_ram_gb=0.5,
                quality_notes="Same eight voices with lower CPU load than Mini.",
            ),
            VariantManifest(
                id="kitten-tts-nano-0.8",
                name="Nano 0.8 (16 MB)",
                description="Smallest weights for very low memory devices.",
                capabilities=(CAPABILITY_PRESET_VOICES,),
                size_bytes=16_000_000,
                repo_id="KittenML/kitten-tts-nano-0.8",
                license_name="Apache-2.0",
                license_url="https://github.com/KittenML/KittenTTS",
                license_commercial=True,
                languages=("en",),
                voice_ids=("Bella", "Jasper", "Luna", "Bruno", "Rosie", "Hugo", "Kiki", "Leo"),
                min_ram_gb=0.3,
                quality_notes="Smallest weights for low-memory devices; the most limited quality.",
            ),
        ),
    ),
    EngineManifest(
        id="chatterbox",
        name="Chatterbox",
        version="0.1.7",
        description="Resemble AI narration with paralinguistic tags and zero-shot cloning.",
        author="Resemble AI",
        model_card_url="https://huggingface.co/ResembleAI/chatterbox",
        source_url="https://github.com/resemble-ai/chatterbox",
        docs_url="https://github.com/resemble-ai/chatterbox#usage",
        license_name="MIT (PerTh watermarked)",
        license_url="https://github.com/resemble-ai/chatterbox",
        languages=CHATTERBOX_MULTILINGUAL_LANGUAGES,
        plugin_id="chatterbox",
        help_text=(
            "Chatterbox adds expressive tags and cloning. The Turbo variant is the "
            "fast English choice; Multilingual covers 23 languages. Output is "
            "watermarked with PerTh."
        ),
        runtime=RuntimeManifest(
            python="3.12",
            torch="2.6.0",
            packages=(
                "chatterbox-tts==0.1.7",
                "librosa==0.11.0",
            ),
            modules=("chatterbox", "torch"),
            notes="Chatterbox pins torch 2.6.0 and transformers 5.2.0.",
        ),
        variants=(
            VariantManifest(
                id="chatterbox-turbo",
                name="Turbo 350M",
                description="Fast English narration with cloning and emotion tags.",
                capabilities=(
                    CAPABILITY_PRESET_VOICES,
                    CAPABILITY_VOICE_CLONING,
                ),
                size_bytes=4_100_000_000,
                repo_id="ResembleAI/chatterbox-turbo",
                license_name="MIT (PerTh watermarked)",
                license_url="https://github.com/resemble-ai/chatterbox",
                license_commercial=True,
                requires_license_acceptance=False,
                acceptance_key="",
                languages=("en",),
                voice_ids=("default",),
                min_vram_gb=4.0,
                min_ram_gb=6.0,
                is_default=True,
                supports_seed=True,
                recommended_clone_seconds=(5.0, 15.0),
                watermark_note="Embeds an inaudible PerTh neural watermark in generated audio.",
                quality_notes="Embeds the PerTh watermark in every output.",
            ),
            VariantManifest(
                id="chatterbox-multilingual",
                name="Multilingual (23 languages)",
                description="23-language narration with cloning.",
                capabilities=(
                    CAPABILITY_PRESET_VOICES,
                    CAPABILITY_VOICE_CLONING,
                ),
                size_bytes=5_500_000_000,
                repo_id="ResembleAI/chatterbox",
                download_patterns=(
                    "*mtl*",
                    "s3gen*",
                    "ve*",
                    "conds*",
                    "*.json",
                    "*.txt",
                    "grapheme_mtl_merged_expanded_v1.json",
                ),
                license_name="MIT (PerTh watermarked)",
                license_url="https://github.com/resemble-ai/chatterbox",
                license_commercial=True,
                requires_license_acceptance=False,
                acceptance_key="",
                languages=CHATTERBOX_MULTILINGUAL_LANGUAGES,
                voice_ids=("default",),
                min_vram_gb=6.0,
                min_ram_gb=8.0,
                supports_seed=True,
                recommended_clone_seconds=(5.0, 15.0),
                watermark_note="Embeds an inaudible PerTh neural watermark in generated audio.",
                quality_notes="Embeds the PerTh watermark in every output.",
            ),
            VariantManifest(
                id="chatterbox-original",
                name="Original 500M",
                description="Full English checkpoint with CFG and exaggeration controls.",
                capabilities=(
                    CAPABILITY_PRESET_VOICES,
                    CAPABILITY_VOICE_CLONING,
                ),
                size_bytes=4_200_000_000,
                repo_id="ResembleAI/chatterbox",
                download_patterns=(
                    "t3_cfg*",
                    "s3gen*",
                    "ve*",
                    "conds*",
                    "tokenizer.json",
                    "*.json",
                ),
                license_name="MIT (PerTh watermarked)",
                license_url="https://github.com/resemble-ai/chatterbox",
                license_commercial=True,
                requires_license_acceptance=False,
                acceptance_key="",
                languages=("en",),
                voice_ids=("default",),
                min_vram_gb=6.0,
                min_ram_gb=8.0,
                supports_seed=True,
                recommended_clone_seconds=(5.0, 15.0),
                watermark_note="Embeds an inaudible PerTh neural watermark in generated audio.",
                quality_notes="Embeds the PerTh watermark in every output.",
            ),
        ),
    ),
    EngineManifest(
        id="qwen3_tts",
        name="Qwen3-TTS",
        version="0.1.1",
        description="10-language expressive TTS with separate preset, design and cloning weights.",
        author="Qwen Team",
        model_card_url="https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice",
        source_url="https://github.com/QwenLM/Qwen3-TTS",
        docs_url="https://github.com/QwenLM/Qwen3-TTS#usage",
        license_name="Apache-2.0",
        license_url="https://github.com/QwenLM/Qwen3-TTS",
        languages=QWEN_LANGUAGES,
        plugin_id="qwen3_tts",
        help_text=(
            "Qwen3-TTS uses one model per job, and the three models are not "
            "interchangeable. Preset Voices handles ordinary narration with the nine "
            "built-in speakers and style instructions. Voice Cloning copies a voice "
            "from a reference clip and can lock a designed voice for long books. Voice "
            "Design creates a brand-new voice from a written description. The runtime "
            "installs once and is shared, so you only download the models you need. "
            "Abogen automatically picks the right installed model for preset "
            "narration, voice cloning or voice design."
        ),
        runtime=_QWEN_RUNTIME,
        design_spec=QWEN3_DESIGN_SPEC,
        variants=(
            VariantManifest(
                id="qwen3-tts-1.7b-customvoice",
                name="Preset Voices (1.7B)",
                description="9 built-in speakers with style instructions for standard narration.",
                capabilities=(CAPABILITY_PRESET_VOICES,),
                size_bytes=4_600_000_000,
                repo_id="Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice",
                license_name="Apache-2.0",
                license_url="https://github.com/QwenLM/Qwen3-TTS",
                license_commercial=True,
                languages=QWEN_LANGUAGES,
                voice_ids=QWEN_VOICES,
                min_vram_gb=6.0,
                min_ram_gb=12.0,
                is_default=True,
                estimated_vram_bytes=4_800_000_000,
                estimated_ram_bytes=8_000_000_000,
                supports_seed=True,
                quality_notes="Use for normal narration with a preset speaker. No cloning.",
            ),
            VariantManifest(
                id="qwen3-tts-1.7b-voicedesign",
                name="Voice Design (1.7B)",
                description="Create a brand-new voice from a written description.",
                capabilities=(CAPABILITY_VOICE_DESIGN,),
                size_bytes=4_600_000_000,
                repo_id="Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign",
                license_name="Apache-2.0",
                license_url="https://github.com/QwenLM/Qwen3-TTS",
                license_commercial=True,
                languages=QWEN_LANGUAGES,
                min_vram_gb=6.0,
                min_ram_gb=12.0,
                estimated_vram_bytes=4_800_000_000,
                estimated_ram_bytes=8_000_000_000,
                supports_seed=True,
                supports_reference_anchor=True,
                anchor_variant_id="qwen3-tts-1.7b-base",
                recommended_anchor_seconds=18.0,
                quality_notes="Used only by the Voice Designer. No preset speakers, no cloning.",
            ),
            VariantManifest(
                id="qwen3-tts-1.7b-base",
                name="Voice Cloning (1.7B)",
                description="Clone any voice from a reference clip and lock designed voices for long books.",
                capabilities=(CAPABILITY_VOICE_CLONING,),
                size_bytes=4_600_000_000,
                repo_id="Qwen/Qwen3-TTS-12Hz-1.7B-Base",
                license_name="Apache-2.0",
                license_url="https://github.com/QwenLM/Qwen3-TTS",
                license_commercial=True,
                languages=QWEN_LANGUAGES,
                min_vram_gb=6.0,
                min_ram_gb=12.0,
                estimated_vram_bytes=4_800_000_000,
                estimated_ram_bytes=8_000_000_000,
                supports_seed=True,
                recommended_clone_seconds=(5.0, 15.0),
                clone_requires_transcript=True,
                quality_notes="Used only by the Voice Cloner. Requires an exact transcript.",
            ),
        ),
    ),
    EngineManifest(
        id="voxcpm",
        name="VoxCPM 2",
        version="2.0.3",
        description="30-language 48 kHz cloning and voice design from a natural-language prompt.",
        author="OpenBMB",
        model_card_url="https://huggingface.co/openbmb/VoxCPM2",
        source_url="https://github.com/OpenBMB/VoxCPM",
        docs_url="https://voxcpm.readthedocs.io/en/latest/",
        license_name="Apache-2.0",
        license_url="https://github.com/OpenBMB/VoxCPM",
        languages=VOXCPM_LANGUAGES,
        plugin_id="voxcpm",
        design_spec=VOXCPM2_DESIGN_SPEC,
        help_text=(
            "VoxCPM 2 clones a reference voice or designs one from a written "
            "description in 30 languages, and outputs 48 kHz audio. It runs "
            "through the cross-platform audio.cpp native runtime (Vulkan, "
            "Metal or CPU), so no PyTorch install is needed."
        ),
        runtime=RuntimeManifest(
            native_runtime="audiocpp",
            requires_gpu=False,
            platforms=("linux", "windows", "darwin"),
            notes=(
                "Prebuilt cross-platform audio.cpp v0.9.7 native runtime "
                "(Vulkan/Metal/CPU). No PyTorch required."
            ),
        ),
        variants=(
            VariantManifest(
                id="voxcpm-2-q8",
                name="Q8_0 (Recommended)",
                description="Balanced 8-bit GGUF for 4-6 GB+ GPUs (Vulkan/Metal) or CPU. 48 kHz cloning and voice design.",
                capabilities=(
                    CAPABILITY_VOICE_CLONING,
                    CAPABILITY_VOICE_DESIGN,
                ),
                size_bytes=2_955_002_464,
                repo_id="NANI-Nithin/VoxCPM2-GGUF",
                revision="1f197fa3a609b133b214c58acc9b68bc3e01df08",
                download_patterns=("voxcpm2-Q8_0.gguf",),
                license_name="Apache-2.0",
                license_url="https://github.com/OpenBMB/VoxCPM",
                license_commercial=True,
                languages=VOXCPM_LANGUAGES,
                sample_rate=48000,
                min_vram_gb=4.0,
                min_ram_gb=6.0,
                is_default=True,
                estimated_vram_bytes=3_200_000_000,
                estimated_ram_bytes=4_200_000_000,
                supports_seed=True,
                supports_reference_anchor=True,
                anchor_variant_id="voxcpm-2-q8",
                recommended_anchor_seconds=15.0,
                recommended_clone_seconds=(5.0, 15.0),
                clone_requires_transcript=False,
                supports_clone_direction=True,
                quality_notes=(
                    "Balanced 8-bit GGUF (2.96 GB) with near-BF16 quality. "
                    "Basic cloning needs no transcript; adding a transcript "
                    "enables continuation cloning for higher fidelity."
                ),
            ),
            VariantManifest(
                id="voxcpm-2-q4",
                name="Q4_K (Compact)",
                description="Compact 4-bit GGUF for 4 GB GPUs, laptops and CPU synthesis. 48 kHz cloning and voice design.",
                capabilities=(
                    CAPABILITY_VOICE_CLONING,
                    CAPABILITY_VOICE_DESIGN,
                ),
                size_bytes=1_885_604_448,
                repo_id="NANI-Nithin/VoxCPM2-GGUF",
                revision="1f197fa3a609b133b214c58acc9b68bc3e01df08",
                download_patterns=("voxcpm2-Q4_K.gguf",),
                license_name="Apache-2.0",
                license_url="https://github.com/OpenBMB/VoxCPM",
                license_commercial=True,
                languages=VOXCPM_LANGUAGES,
                sample_rate=48000,
                min_vram_gb=3.0,
                min_ram_gb=4.0,
                is_default=False,
                estimated_vram_bytes=2_200_000_000,
                estimated_ram_bytes=3_200_000_000,
                supports_seed=True,
                supports_reference_anchor=True,
                anchor_variant_id="voxcpm-2-q4",
                recommended_anchor_seconds=15.0,
                recommended_clone_seconds=(5.0, 15.0),
                clone_requires_transcript=False,
                supports_clone_direction=True,
                quality_notes=(
                    "Smallest 4-bit GGUF (1.89 GB) for tighter GPUs and low-memory systems."
                ),
            ),
            VariantManifest(
                id="voxcpm-2-bf16",
                name="BF16 (Full precision)",
                description="Full-precision BF16 GGUF for 6-8 GB+ GPUs or Apple Silicon. Maximum 48 kHz fidelity.",
                capabilities=(
                    CAPABILITY_VOICE_CLONING,
                    CAPABILITY_VOICE_DESIGN,
                ),
                size_bytes=4_772_290_272,
                repo_id="NANI-Nithin/VoxCPM2-GGUF",
                revision="1f197fa3a609b133b214c58acc9b68bc3e01df08",
                download_patterns=("voxcpm2-BF16.gguf",),
                license_name="Apache-2.0",
                license_url="https://github.com/OpenBMB/VoxCPM",
                license_commercial=True,
                languages=VOXCPM_LANGUAGES,
                sample_rate=48000,
                min_vram_gb=6.0,
                min_ram_gb=8.0,
                is_default=False,
                estimated_vram_bytes=5_100_000_000,
                estimated_ram_bytes=6_500_000_000,
                supports_seed=True,
                supports_reference_anchor=True,
                anchor_variant_id="voxcpm-2-bf16",
                recommended_anchor_seconds=15.0,
                recommended_clone_seconds=(5.0, 15.0),
                clone_requires_transcript=False,
                supports_clone_direction=True,
                quality_notes=(
                    "Unquantized BF16 GGUF (4.77 GB) for maximum fidelity on 6-8 GB+ GPUs."
                ),
            ),
        ),
    ),
    EngineManifest(
        id="audio8_tts",
        name="Audio8 TTS",
        version="0.6.0",
        description="44.1 kHz multilingual cloning that needs an exact reference transcript.",
        author="Edge0",
        model_card_url="https://huggingface.co/Edge0/Audio8-TTS-Preview-0.6b",
        source_url="https://github.com/Edge0-AI/Audio8_TTS",
        docs_url="https://github.com/Edge0-AI/Audio8_TTS#usage",
        license_name="Apache-2.0",
        license_url="https://github.com/Edge0-AI/Audio8_TTS",
        languages=AUDIO8_LANGUAGES,
        plugin_id="audio8_tts",
        help_text=(
            "Audio8 uses the model repository's Transformers code. It clones a "
            "voice and requires the exact transcript of the reference audio."
        ),
        runtime=RuntimeManifest(
            python="3.12",
            torch="2.8.0",
            packages=("transformers>=4.57.0,<5", "safetensors>=0.4"),
            modules=("transformers", "torch"),
            notes="The weights use remote model code from the official repository.",
        ),
        variants=(
            VariantManifest(
                id="audio8-tts-0.6b",
                name="Audio8 TTS 0.6B",
                description="Zero-shot cloning with an exact reference transcript.",
                capabilities=(CAPABILITY_VOICE_CLONING,),
                size_bytes=2_600_000_000,
                repo_id="Edge0/Audio8-TTS-Preview-0.6b",
                license_name="Apache-2.0",
                license_url="https://github.com/Edge0-AI/Audio8_TTS",
                license_commercial=True,
                languages=AUDIO8_LANGUAGES,
                min_vram_gb=4.0,
                min_ram_gb=8.0,
                is_default=True,
                supports_seed=True,
                recommended_clone_seconds=(5.0, 15.0),
                clone_requires_transcript=True,
                quality_notes=(
                    "Needs the exact transcript of the reference audio. "
                    "Output is 44.1 kHz."
                ),
            ),
        ),
    ),
    EngineManifest(
        id="dots_tts",
        name="Dot.TTS",
        version="0.3.1",
        description="2B 48 kHz voice cloning engine.",
        author="Studio Dots",
        model_card_url="https://huggingface.co/dots-studio/dots.tts-soar",
        source_url="https://github.com/studio-dots-ai/dots.tts",
        docs_url="https://github.com/studio-dots-ai/dots.tts#usage",
        license_name="Apache-2.0",
        license_url="https://github.com/studio-dots-ai/dots.tts",
        languages=DOTS_LANGUAGES,
        plugin_id="dots_tts",
        help_text=(
            "Dot.TTS produces 48 kHz audio by cloning a reference voice. It needs "
            "a reference recording and substantial GPU memory."
        ),
        runtime=RuntimeManifest(
            python="3.12",
            torch="2.8.0",
            packages=("dots-tts==0.3.1",),
            modules=("dots_tts", "torch", "torchaudio"),
            platforms=("linux", "darwin"),
            notes=(
                "torch and torchaudio are installed as one matching pair. "
                "Windows is unsupported because the dependency stack needs "
                "pynini and OpenFst."
            ),
        ),
        variants=(
            VariantManifest(
                id="dots-tts-soar",
                name="Dot.TTS Soar",
                description="48 kHz cloning from a reference recording.",
                capabilities=(CAPABILITY_VOICE_CLONING,),
                size_bytes=5_200_000_000,
                repo_id="dots-studio/dots.tts-soar",
                license_name="Apache-2.0",
                license_url="https://github.com/studio-dots-ai/dots.tts",
                license_commercial=True,
                languages=DOTS_LANGUAGES,
                min_vram_gb=6.0,
                min_ram_gb=16.0,
                is_default=True,
                estimated_vram_bytes=6_500_000_000,
                estimated_ram_bytes=16_000_000_000,
                recommended_clone_seconds=(5.0, 15.0),
                quality_notes="Needs a strong GPU for 48 kHz output from a cloned voice.",
            ),
        ),
    ),
    EngineManifest(
        id="index_tts",
        name="IndexTTS",
        version="2.5.0",
        description="Multilingual zero-shot cloning with emotion guidance.",
        author="bilibili IndexTTS Team",
        model_card_url="https://huggingface.co/IndexTeam/IndexTTS-2.5",
        source_url="https://github.com/index-tts/index-tts",
        docs_url="https://index-tts.github.io/",
        license_name="Bilibili Model Use License Agreement",
        license_url="https://github.com/index-tts/index-tts/blob/main/LICENSE",
        languages=INDEX_TTS_LANGUAGES,
        plugin_id="index_tts",
        help_text=(
            "IndexTTS is a cloning engine with emotion control. It needs Python "
            "3.11, so Abogen installs a separate interpreter for it."
        ),
        runtime=RuntimeManifest(
            python="3.11",
            torch="2.8.0",
            packages=(),
            git_url="https://github.com/index-tts/index-tts.git",
            git_branch="indextts-2.5",
            git_revision="bf2e967fac7933197143b017a60820b1ad40c448",
            tarball_url=(
                "https://github.com/index-tts/index-tts/archive/"
                "bf2e967fac7933197143b017a60820b1ad40c448.tar.gz"
            ),
            requirements_files=(),
            modules=("indextts.infer_v2_5",),
            editable_install=True,
            notes=(
                "The official project requires Python 3.10 or 3.11. Abogen uses "
                "uv to provide Python 3.11 inside this runtime only."
            ),
        ),
        variants=(
            VariantManifest(
                id="indextts-2.5",
                name="IndexTTS 2.5",
                description="Clone a reference voice with emotion guidance.",
                capabilities=(CAPABILITY_VOICE_CLONING,),
                size_bytes=5_500_000_000,
                repo_id="IndexTeam/IndexTTS-2.5",
                revision="d0aa86e75bb6f3437f3831e95056fa72842d89ef",
                license_name="Bilibili Model Use License Agreement",
                license_url="https://github.com/index-tts/index-tts/blob/main/LICENSE",
                license_commercial=False,
                requires_license_acceptance=True,
                acceptance_key="index_tts:bilibili-model-use-license",
                languages=INDEX_TTS_LANGUAGES,
                sample_rate=24000,
                min_vram_gb=8.0,
                min_ram_gb=16.0,
                is_default=True,
                estimated_vram_bytes=9_000_000_000,
                estimated_ram_bytes=18_000_000_000,
                recommended_clone_seconds=(5.0, 15.0),
                supports_clone_direction=True,
                quality_notes=(
                    "Emotion guidance is optional. The Bilibili license restricts "
                    "commercial use."
                ),
            ),
        ),
    ),
    EngineManifest(
        id="breeze_tts_2",
        name="Breeze-TTS-2",
        version="2.0.0",
        description="Real-time English/Chinese cloning and voice design (non-commercial weights).",
        author="BreezeBlue",
        model_card_url="https://huggingface.co/BreezeBlue/breeze-tts-2",
        source_url="https://github.com/breezeblue-ai/breeze-tts",
        docs_url="https://breezeblue.ai",
        license_name="Research & Non-Commercial License v1.1",
        license_url="https://huggingface.co/BreezeBlue/breeze-tts-2",
        languages=BREEZE_LANGUAGES,
        plugin_id="breeze_tts_2",
        design_spec=BREEZE_DESIGN_SPEC,
        help_text=(
            "Breeze-TTS-2 provides cloning, voice design and voice direction. The "
            "open weights are for personal and research use only; commercial "
            "outputs require BreezeBlue's paid API. It runs through the "
            "cross-platform audio.cpp native runtime (Vulkan, Metal or CPU), so "
            "no PyTorch install is needed."
        ),
        runtime=RuntimeManifest(
            native_runtime="audiocpp",
            requires_gpu=False,
            platforms=("linux", "windows", "darwin"),
            notes=(
                "Prebuilt cross-platform audio.cpp v0.9.7 native runtime "
                "(Vulkan/Metal/CPU). No PyTorch required."
            ),
        ),
        variants=(
            VariantManifest(
                id="breeze-tts-2-q8",
                name="Q8_0 (Recommended)",
                description="Balanced 8-bit GGUF for 6 GB+ GPUs (Vulkan/Metal) or CPU.",
                capabilities=(
                    CAPABILITY_VOICE_CLONING,
                    CAPABILITY_VOICE_DESIGN,
                ),
                size_bytes=5_079_668_352,
                repo_id="audio-cpp/audio.cpp-gguf",
                revision="dc6fecccc2b0c6bdda0a8b2f38fa61394fee0b9c",
                download_patterns=(
                    "Breeze-TTS-2-GGUF/breeze-tts-2-q8_0.gguf",
                    "Breeze-TTS-2-GGUF/LICENSE",
                    "Breeze-TTS-2-GGUF/NOTICE",
                ),
                license_name="BreezeBlue Research & Non-Commercial License v1.1",
                license_url="https://huggingface.co/BreezeBlue/breeze-tts-2",
                license_commercial=False,
                requires_license_acceptance=True,
                acceptance_key="breeze_tts_2:non-commercial-v1.1",
                languages=BREEZE_LANGUAGES,
                sample_rate=24000,
                min_vram_gb=6.0,
                min_ram_gb=8.0,
                is_default=True,
                estimated_vram_bytes=5_100_000_000,
                estimated_ram_bytes=6_500_000_000,
                supports_seed=True,
                supports_reference_anchor=True,
                anchor_variant_id="breeze-tts-2-q8",
                recommended_anchor_seconds=15.0,
                recommended_clone_seconds=(5.0, 15.0),
                clone_requires_transcript=True,
                supports_clone_direction=True,
                quality_notes=(
                    "Balanced 8-bit GGUF for 6 GB+ GPUs (Vulkan/Metal) or CPU. "
                    "Non-commercial weights."
                ),
            ),
            VariantManifest(
                id="breeze-tts-2-q4",
                name="Q4_K (Compact)",
                description="Compact 4-bit GGUF for tighter 6 GB GPUs and lower memory.",
                capabilities=(
                    CAPABILITY_VOICE_CLONING,
                    CAPABILITY_VOICE_DESIGN,
                ),
                size_bytes=4_313_648_736,
                repo_id="Raxdiam/Breeze-TTS-2-GGUF",
                revision=None,
                download_patterns=("breeze-tts-2-q4_k.gguf",),
                license_name="BreezeBlue Research & Non-Commercial License v1.1",
                license_url="https://huggingface.co/BreezeBlue/breeze-tts-2",
                license_commercial=False,
                requires_license_acceptance=True,
                acceptance_key="breeze_tts_2:non-commercial-v1.1",
                languages=BREEZE_LANGUAGES,
                sample_rate=24000,
                min_vram_gb=4.5,
                min_ram_gb=6.0,
                estimated_vram_bytes=4_400_000_000,
                estimated_ram_bytes=5_500_000_000,
                supports_seed=True,
                supports_reference_anchor=True,
                anchor_variant_id="breeze-tts-2-q8",
                recommended_anchor_seconds=15.0,
                recommended_clone_seconds=(5.0, 15.0),
                clone_requires_transcript=True,
                supports_clone_direction=True,
                quality_notes=(
                    "Compact 4-bit GGUF for tighter 6 GB GPUs and lower memory. "
                    "Non-commercial weights."
                ),
            ),
            VariantManifest(
                id="breeze-tts-2-bf16",
                name="BF16 (Full precision)",
                description="Full-precision BF16 GGUF for 8 GB+ GPUs or Apple Silicon.",
                capabilities=(
                    CAPABILITY_VOICE_CLONING,
                    CAPABILITY_VOICE_DESIGN,
                ),
                size_bytes=7_342_916_800,
                repo_id="audio-cpp/audio.cpp-gguf",
                revision="dc6fecccc2b0c6bdda0a8b2f38fa61394fee0b9c",
                download_patterns=(
                    "Breeze-TTS-2-GGUF/breeze-tts-2-bf16.gguf",
                    "Breeze-TTS-2-GGUF/LICENSE",
                    "Breeze-TTS-2-GGUF/NOTICE",
                ),
                license_name="BreezeBlue Research & Non-Commercial License v1.1",
                license_url="https://huggingface.co/BreezeBlue/breeze-tts-2",
                license_commercial=False,
                requires_license_acceptance=True,
                acceptance_key="breeze_tts_2:non-commercial-v1.1",
                languages=BREEZE_LANGUAGES,
                sample_rate=24000,
                min_vram_gb=8.0,
                min_ram_gb=12.0,
                estimated_vram_bytes=7_600_000_000,
                estimated_ram_bytes=9_000_000_000,
                supports_seed=True,
                supports_reference_anchor=True,
                anchor_variant_id="breeze-tts-2-q8",
                recommended_anchor_seconds=15.0,
                recommended_clone_seconds=(5.0, 15.0),
                clone_requires_transcript=True,
                supports_clone_direction=True,
                quality_notes=(
                    "Full-precision BF16 GGUF for 8 GB+ GPUs or Apple Silicon. "
                    "Non-commercial weights."
                ),
            ),
        ),
    ),
    EngineManifest(
        id="omnivoice",
        name="OmniVoice",
        version="0.2.1",
        description="600+ language zero-shot cloning and attribute-based voice design.",
        author="k2-fsa / Next-gen Kaldi",
        model_card_url="https://huggingface.co/k2-fsa/OmniVoice",
        source_url="https://github.com/k2-fsa/OmniVoice",
        docs_url="https://github.com/k2-fsa/OmniVoice#usage",
        license_name="Apache-2.0 (code) / CC-BY-NC-4.0 (weights)",
        license_url="https://huggingface.co/k2-fsa/OmniVoice",
        languages=OMNIVOICE_LANGUAGES,
        plugin_id="omnivoice",
        design_spec=OMNIVOICE_DESIGN_SPEC,
        help_text=(
            "OmniVoice clones a voice from a sample or designs one from comma "
            "separated attributes such as gender, age, pitch, accent and whisper. "
            "The weights are non-commercial."
        ),
        runtime=RuntimeManifest(
            python="3.12",
            torch="2.8.0",
            packages=("omnivoice==0.2.1",),
            modules=("omnivoice", "torch"),
            notes=(
                "About 6 GB of GPU memory recommended on CUDA, ROCm or XPU; "
                "Apple Silicon runs it on Metal. Non-commercial weights."
            ),
        ),
        variants=(
            VariantManifest(
                id="omnivoice-0.6b",
                name="OmniVoice 0.6B",
                description="Clone a reference voice, design one from attributes, or use a built-in voice.",
                capabilities=(
                    CAPABILITY_VOICE_CLONING,
                    CAPABILITY_VOICE_DESIGN,
                    CAPABILITY_PRESET_VOICES,
                ),
                size_bytes=3_510_000_000,
                repo_id="k2-fsa/OmniVoice",
                revision="c5fdb5ccb189668d56333f77ba2629f4cd7535f4",
                license_name="Apache-2.0 (code) / CC-BY-NC-4.0 (weights)",
                license_url="https://huggingface.co/k2-fsa/OmniVoice",
                license_commercial=False,
                requires_license_acceptance=True,
                acceptance_key="omnivoice:cc-by-nc-4.0-2026",
                languages=OMNIVOICE_LANGUAGES,
                voice_ids=OMNIVOICE_VOICES,
                min_vram_gb=6.0,
                min_ram_gb=12.0,
                is_default=True,
                estimated_vram_bytes=3_200_000_000,
                estimated_ram_bytes=5_500_000_000,
                supports_seed=True,
                supports_reference_anchor=True,
                anchor_variant_id="omnivoice-0.6b",
                recommended_anchor_seconds=15.0,
                recommended_clone_seconds=(5.0, 15.0),
                clone_requires_transcript=False,
                quality_notes="Non-commercial weights. Design is most stable in English and Chinese.",
            ),
        ),
    ),
    EngineManifest(
        id="cosyvoice",
        name="CosyVoice 3",
        version="3.0.0",
        description="Multilingual preset voices and zero-shot cloning on a compact 0.5B model.",
        author="FunAudioLLM",
        model_card_url="https://huggingface.co/FunAudioLLM/Fun-CosyVoice3-0.5B-2512",
        source_url="https://github.com/FunAudioLLM/CosyVoice",
        docs_url="https://github.com/FunAudioLLM/CosyVoice#usage",
        license_name="Apache-2.0",
        license_url="https://github.com/FunAudioLLM/CosyVoice",
        languages=COSYVOICE_LANGUAGES,
        plugin_id="cosyvoice",
        help_text=(
            "CosyVoice 3 provides preset multilingual voices and short-sample "
            "voice cloning. The official project is cloned into an isolated "
            "Python 3.10 runtime."
        ),
        runtime=RuntimeManifest(
            python="3.10",
            torch="2.7.0",
            packages=(
                "conformer==0.3.2",
                "diffusers==0.29.0",
                "gdown==6.4.0",
                "hydra-core==1.3.2",
                "HyperPyYAML==1.2.3",
                "inflect==7.3.1",
                "librosa==0.10.2",
                "lightning==2.6.6",
                "matplotlib==3.7.5",
                "modelscope==1.20.0",
                "networkx==3.1",
                "numpy==1.26.4",
                "omegaconf==2.3.0",
                "onnxruntime==1.18.0",
                "openai-whisper==20250625",
                "protobuf==4.25",
                "pyarrow==18.1.0",
                "pyworld==0.3.4",
                "rich==13.7.1",
                "setuptools<81",
                "soundfile==0.12.1",
                "transformers==4.51.3",
                "wget==3.2",
                "x-transformers==2.11.24",
                "wetext==0.0.4",
            ),
            git_url="https://github.com/FunAudioLLM/CosyVoice.git",
            git_revision="074ca6dc9e80a2f424f1f74b48bdd7d3fea531cc",
            tarball_url=(
                "https://github.com/FunAudioLLM/CosyVoice/archive/"
                "074ca6dc9e80a2f424f1f74b48bdd7d3fea531cc.tar.gz"
            ),
            extra_sources=(
                {
                    "path": "third_party/Matcha-TTS",
                    "tarball_url": (
                        "https://github.com/shivammehta25/Matcha-TTS/archive/"
                        "dd9105b34bf2be2230f4aa1e4769fb586a3c824e.tar.gz"
                    ),
                    "revision": "dd9105b34bf2be2230f4aa1e4769fb586a3c824e",
                    "required_path": "matcha/__init__.py",
                },
                {
                    "path": "third_party/PyWorld",
                    "tarball_url": (
                        "https://github.com/JeremyCCHsu/"
                        "Python-Wrapper-for-World-Vocoder/archive/"
                        "f31ad88d543fdaebbda2d0c9a5e4d4f991ae0b6c.tar.gz"
                    ),
                    "revision": "f31ad88d543fdaebbda2d0c9a5e4d4f991ae0b6c",
                    "required_path": "pyworld/__init__.py",
                },
                {
                    "path": "third_party/PyWorld/lib/World",
                    "tarball_url": (
                        "https://github.com/mmorise/World/archive/"
                        "d625e7608ca23a870018f01e7c562ac683d9847f.tar.gz"
                    ),
                    "revision": "d625e7608ca23a870018f01e7c562ac683d9847f",
                    "required_path": "src",
                },
            ),
            modules=("cosyvoice.cli.cosyvoice",),
            notes=(
                "The requirements files inside the clone pin their own torch, so "
                "the runtime installs the compatibility packages directly. The "
                "cloned CosyVoice tree is added to PYTHONPATH."
            ),
        ),
        variants=(
            VariantManifest(
                id="cosyvoice3-0.5b",
                name="CosyVoice 3 0.5B",
                description="Preset multilingual voices plus short-sample cloning.",
                capabilities=(
                    CAPABILITY_PRESET_VOICES,
                    CAPABILITY_VOICE_CLONING,
                ),
                size_bytes=5_500_000_000,
                repo_id="FunAudioLLM/Fun-CosyVoice3-0.5B-2512",
                revision="29e01c4e8d000f4bcd70751be16fa94bf3d85a18",
                download_patterns=(
                    "cosyvoice3.yaml",
                    "config.json",
                    "configuration.json",
                    "campplus.onnx",
                    "speech_tokenizer_v3.onnx",
                    "llm.pt",
                    "flow.pt",
                    "hift.pt",
                    "CosyVoice-BlankEN/*",
                ),
                license_name="Apache-2.0",
                license_url="https://github.com/FunAudioLLM/CosyVoice",
                license_commercial=True,
                languages=COSYVOICE_LANGUAGES,
                sample_rate=24000,
                min_vram_gb=6.0,
                min_ram_gb=12.0,
                is_default=True,
                estimated_vram_bytes=6_500_000_000,
                estimated_ram_bytes=10_000_000_000,
                recommended_clone_seconds=(5.0, 25.0),
                clone_requires_transcript=False,
                supports_clone_direction=True,
                quality_notes="Preset voices and short-sample cloning in nine languages.",
            ),
        ),
    ),
    EngineManifest(
        id="moss_tts_nano",
        name="MOSS-TTS-Nano",
        version="1.0.0",
        description="Compact 100M multilingual speech model with preset voices and cloning.",
        author="OpenMOSS",
        model_card_url="https://huggingface.co/OpenMOSS-Team/MOSS-TTS-Nano-100M",
        source_url="https://github.com/OpenMOSS/MOSS-TTS-Nano",
        docs_url="https://github.com/OpenMOSS/MOSS-TTS-Nano#usage",
        license_name="Apache-2.0",
        license_url="https://github.com/OpenMOSS/MOSS-TTS-Nano",
        languages=MOSS_TTS_NANO_LANGUAGES,
        plugin_id="moss_tts_nano",
        help_text=(
            "MOSS-TTS-Nano is a small multilingual model with preset voices and "
            "zero-shot cloning. It runs in an isolated Python 3.11 runtime."
        ),
        runtime=RuntimeManifest(
            python="3.11",
            torch="2.7.0",
            packages=("soundfile",),
            git_url="https://github.com/OpenMOSS/MOSS-TTS-Nano.git",
            git_revision="8b7bcc9341b3b4ef3a3a58ba1338a7d85ff133eb",
            tarball_url=(
                "https://github.com/OpenMOSS/MOSS-TTS-Nano/archive/"
                "8b7bcc9341b3b4ef3a3a58ba1338a7d85ff133eb.tar.gz"
            ),
            modules=("moss_tts_nano_runtime",),
            editable_install=True,
            notes="Compact model; the cloned project is installed in editable mode.",
        ),
        variants=(
            VariantManifest(
                id="moss-tts-nano-100m",
                name="MOSS-TTS-Nano 100M",
                description="Preset multilingual voices plus zero-shot cloning.",
                capabilities=(
                    CAPABILITY_PRESET_VOICES,
                    CAPABILITY_VOICE_CLONING,
                ),
                size_bytes=420_000_000,
                repo_id="OpenMOSS-Team/MOSS-TTS-Nano-100M",
                revision="44502f80dbf9743528fa921cc544d662c685ebec",
                license_name="Apache-2.0",
                license_url="https://github.com/OpenMOSS/MOSS-TTS-Nano",
                license_commercial=True,
                languages=MOSS_TTS_NANO_LANGUAGES,
                sample_rate=48000,
                min_vram_gb=2.0,
                min_ram_gb=4.0,
                is_default=True,
                estimated_vram_bytes=1_000_000_000,
                estimated_ram_bytes=4_000_000_000,
                recommended_clone_seconds=(3.0, 15.0),
                clone_requires_transcript=False,
                quality_notes="Small multilingual model with preset voices and cloning.",
            ),
        ),
    ),
)

ENGINE_BY_ID = {engine.id: engine for engine in ENGINE_MANIFESTS}

#: Catalogue ids for engines that were previously shipped as core dependencies.
LEGACY_CORE_ENGINES = ("kokoro", "supertonic")


def get_engine(engine_id: str) -> Optional[EngineManifest]:
    """Return an engine manifest by id (case-insensitive)."""
    return ENGINE_BY_ID.get((engine_id or "").strip().lower())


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
    "LEGACY_CORE_ENGINES",
    "MOSS_TTS_NANO_LANGUAGES",
    "OMNIVOICE_DESIGN_SPEC",
    "OMNIVOICE_LANGUAGES",
    "QWEN3_DESIGN_SPEC",
    "QWEN_LANGUAGES",
    "SUPERTONIC_LANGUAGES",
    "VOXCPM2_DESIGN_SPEC",
    "VOXCPM_LANGUAGES",
    "BREEZE_DESIGN_SPEC",
    "RuntimeManifest",
    "VariantManifest",
    "VoiceDesignSpec",
    "default_variant",
    "get_engine",
    "get_variant",
    "iter_variants",
    "variant_supports",
    "variants_for_capability",
]
