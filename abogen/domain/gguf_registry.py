"""Declarative registry of GGUF models runnable by ``0xShug0/audio.cpp``.

Every local speech engine in Abogen now resolves through this single table.
It records the audio.cpp family, Hugging Face repository and verified GGUF
file(s), capabilities, quantization hints, licensing metadata and VRAM
estimates. Both frontends and the HTTP API read the same definitions; nothing
here imports PyTorch, a TTS package or a UI framework.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Shared constants (re-exported by engine_manifest for existing callers)
# ---------------------------------------------------------------------------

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
    "ja",
    "ko",
    "de",
    "es",
    "fr",
    "it",
    "ru",
    "yue",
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

#: Kokoro 82M packaged voice ids (all 54 upstream voice packs).
KOKORO_VOICES: Tuple[str, ...] = (
    "af_alloy",
    "af_aoede",
    "af_bella",
    "af_heart",
    "af_jessica",
    "af_kore",
    "af_nicole",
    "af_nova",
    "af_river",
    "af_sarah",
    "af_sky",
    "am_adam",
    "am_echo",
    "am_eric",
    "am_fenrir",
    "am_liam",
    "am_michael",
    "am_onyx",
    "am_puck",
    "am_santa",
    "bf_alice",
    "bf_emma",
    "bf_isabella",
    "bf_lily",
    "bm_daniel",
    "bm_fable",
    "bm_george",
    "bm_lewis",
    "ef_dora",
    "em_alex",
    "em_santa",
    "ff_siwis",
    "hf_alpha",
    "hf_beta",
    "hm_omega",
    "hm_psi",
    "if_sara",
    "im_nicola",
    "jf_alpha",
    "jf_gongitsune",
    "jf_nezumi",
    "jf_tebukuro",
    "jm_kumo",
    "pf_dora",
    "pm_alex",
    "pm_santa",
    "zf_xiaobei",
    "zf_xiaoni",
    "zf_xiaoxiao",
    "zf_xiaoyi",
    "zm_yunjian",
    "zm_yunxi",
    "zm_yunxia",
    "zm_yunyang",
)

SUPERTONIC_VOICES: Tuple[str, ...] = (
    "M1", "M2", "M3", "M4", "M5", "F1", "F2", "F3", "F4", "F5"
)

POCKET_VOICES: Tuple[str, ...] = (
    "alba",
    "marius",
    "javert",
    "jean",
    "fantine",
    "cosette",
    "eponine",
    "azelma",
)

KITTEN_VOICES: Tuple[str, ...] = (
    "Bella",
    "Jasper",
    "Luna",
    "Bruno",
    "Rosie",
    "Hugo",
    "Kiki",
    "Leo",
)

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

CHATTERBOX_TURBO_VOICES: Tuple[str, ...] = ("default",)

_QWEN_GGUF_REPO = "audio-cpp/audio.cpp-gguf"
_VOXCPM_GGUF_REPO = "NANI-Nithin/VoxCPM2-GGUF"
_AUDIO8_GGUF_REPO = "js-byte/Audio8-TTS-Preview-0.6b-GGUF"
_BREEZE_GGUF_REPO = "audio-cpp/audio.cpp-gguf"
_BREEZE_Q4_REPO = "Raxdiam/Breeze-TTS-2-GGUF"


@dataclass(frozen=True)
class GgufQuant:
    """One selectable quantization of a model group."""

    id: str
    label: str
    filename: str
    size_bytes: int = 0
    is_default: bool = False
    notes: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "filename": self.filename,
            "size_bytes": int(self.size_bytes),
            "is_default": bool(self.is_default),
            "notes": self.notes,
        }


@dataclass(frozen=True)
class GgufModelSpec:
    """One installable GGUF variant runnable by audio.cpp."""

    id: str
    engine_id: str
    name: str
    family: str
    description: str
    repo_id: str
    filename: str
    size_bytes: int
    capabilities: Tuple[str, ...] = ()
    task: str = "tts"
    model_group: str = ""
    quant: str = "Q8_0"
    quant_label: str = "Q8_0"
    download_patterns: Tuple[str, ...] = ()
    support_files: Tuple[str, ...] = ()
    revision: Optional[str] = None
    license_name: str = ""
    license_url: str = ""
    license_type: str = "apache-2.0"
    license_commercial: bool = True
    requires_license_acceptance: bool = False
    acceptance_key: str = ""
    languages: Tuple[str, ...] = ()
    sample_rate: int = 24000
    voice_ids: Tuple[str, ...] = ()
    min_vram_gb: float = 0.0
    min_ram_gb: float = 0.0
    vram_gb_estimate: float = 0.0
    estimated_vram_bytes: int = 0
    estimated_ram_bytes: int = 0
    requires_gpu: bool = False
    cpu_only: bool = False
    is_default: bool = False
    is_recommended: bool = False
    supports_voice_mixer: bool = False
    supports_cloning: bool = False
    requires_ref_transcript: bool = False
    supports_voice_design: bool = False
    supports_emotion_tags: bool = False
    supports_streaming: bool = False
    requires_espeak: bool = False
    supports_seed: bool = False
    supports_reference_anchor: bool = False
    anchor_variant_id: str = ""
    recommended_anchor_seconds: float = 15.0
    recommended_clone_seconds: Tuple[float, float] = (6.0, 15.0)
    supports_clone_direction: bool = False
    watermark_note: str = ""
    platforms: Tuple[str, ...] = ("linux", "windows", "darwin")
    architectures: Tuple[str, ...] = ()
    quality_notes: str = ""
    load_options: Tuple[Tuple[str, Any], ...] = ()
    session_options: Tuple[Tuple[str, Any], ...] = ()
    default_request_options: Tuple[Tuple[str, Any], ...] = ()
    extra_quants: Tuple[GgufQuant, ...] = ()
    community_model: bool = False
    is_aligner: bool = False
    source: str = "gguf"
    storage: str = "folder"
    #: Pass the package entry directory (parent of the primary GGUF) to the
    #: audio.cpp server instead of the GGUF file itself. Used by packages that
    #: resolve multiple component GGUFs relative to their package directory.
    load_directory: bool = False

    @property
    def all_download_patterns(self) -> Tuple[str, ...]:
        patterns = list(self.download_patterns)
        if self.filename and self.filename not in patterns:
            patterns.insert(0, self.filename)
        for item in self.support_files:
            if item and item not in patterns:
                patterns.append(item)
        return tuple(dict.fromkeys(patterns))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "engine_id": self.engine_id,
            "name": self.name,
            "family": self.family,
            "description": self.description,
            "repo_id": self.repo_id,
            "filename": self.filename,
            "download_patterns": list(self.all_download_patterns),
            "support_files": list(self.support_files),
            "size_bytes": int(self.size_bytes),
            "task": self.task,
            "model_group": self.model_group or self.id,
            "quant": self.quant,
            "quant_label": self.quant_label,
            "capabilities": list(self.capabilities),
            "license_name": self.license_name,
            "license_url": self.license_url,
            "license_type": self.license_type,
            "license_commercial": self.license_commercial,
            "requires_license_acceptance": self.requires_license_acceptance,
            "acceptance_key": self.acceptance_key,
            "languages": list(self.languages),
            "sample_rate": int(self.sample_rate),
            "voice_ids": list(self.voice_ids),
            "min_vram_gb": self.min_vram_gb,
            "min_ram_gb": self.min_ram_gb,
            "vram_gb_estimate": self.vram_gb_estimate,
            "estimated_vram_bytes": int(self.estimated_vram_bytes),
            "estimated_ram_bytes": int(self.estimated_ram_bytes),
            "requires_gpu": self.requires_gpu,
            "cpu_only": self.cpu_only,
            "is_default": self.is_default,
            "is_recommended": bool(self.is_recommended or self.is_default),
            "supports_voice_mixer": self.supports_voice_mixer,
            "supports_cloning": self.supports_cloning,
            "requires_ref_transcript": self.requires_ref_transcript,
            "supports_voice_design": self.supports_voice_design,
            "supports_emotion_tags": self.supports_emotion_tags,
            "supports_streaming": self.supports_streaming,
            "requires_espeak": self.requires_espeak,
            "supports_seed": self.supports_seed,
            "supports_reference_anchor": self.supports_reference_anchor,
            "anchor_variant_id": self.anchor_variant_id,
            "recommended_anchor_seconds": self.recommended_anchor_seconds,
            "recommended_clone_seconds": list(self.recommended_clone_seconds),
            "supports_clone_direction": self.supports_clone_direction,
            "watermark_note": self.watermark_note,
            "platforms": list(self.platforms),
            "architectures": list(self.architectures),
            "quality_notes": self.quality_notes,
            "load_options": dict(self.load_options),
            "session_options": dict(self.session_options),
            "default_request_options": dict(self.default_request_options),
            "extra_quants": [quant.to_dict() for quant in self.extra_quants],
            "community_model": self.community_model,
            "is_aligner": self.is_aligner,
            "source": self.source,
            "storage": self.storage,
            "load_directory": self.load_directory,
        }


def _capabilities(
    *,
    preset: bool = False,
    cloning: bool = False,
    design: bool = False,
    blend: bool = False,
) -> Tuple[str, ...]:
    values: List[str] = []
    if cloning:
        values.append("voice_cloning")
    if design:
        values.append("voice_design")
    if preset:
        values.append("preset_voices")
    if blend:
        values.append("voice_blend")
    return tuple(values)


_CLONE_DIRECTION_ENGINES = frozenset(
    {
        "breeze_tts_2",
        "cosyvoice",
        "index_tts",
        "voxcpm",
        "omnivoice",
        "irodori_tts",
        "irodori_tts_v5",
        "m5_tts",
        "ming3_tts",
        "moss_tts_v15",
        "moss_ttsd",
    }
)


_EMOTION_TAG_ENGINES = frozenset(
    {
        "chatterbox",
        "ming3_tts",
        "neutts",
        "breeze_tts_2",
        "omnivoice",
        "irodori_tts_v5",
    }
)


def _spec(**kwargs: Any) -> GgufModelSpec:
    """Build one spec, filling booleans from capabilities when omitted."""
    if kwargs.get("supports_clone_direction") and str(kwargs.get("engine_id") or "") not in _CLONE_DIRECTION_ENGINES:
        kwargs["supports_clone_direction"] = False
    if str(kwargs.get("engine_id") or "") in _EMOTION_TAG_ENGINES:
        kwargs.setdefault("supports_emotion_tags", True)
    caps = tuple(kwargs.get("capabilities") or ())
    kwargs.setdefault("supports_cloning", "voice_cloning" in caps)
    kwargs.setdefault("supports_voice_design", "voice_design" in caps)
    kwargs.setdefault("supports_voice_mixer", "voice_blend" in caps)
    kwargs.setdefault("requires_ref_transcript", bool(kwargs.get("clone_requires_transcript", False)))
    model_group = kwargs.get("model_group") or kwargs.get("id", "")
    kwargs["model_group"] = model_group
    kwargs.setdefault("anchor_variant_id", kwargs.get("id", "") if kwargs.get("supports_reference_anchor") else "")
    if kwargs.get("cpu_only"):
        # CPU-only families never reserve or advertise GPU memory.
        kwargs["min_vram_gb"] = 0.0
        kwargs["vram_gb_estimate"] = 0.0
        kwargs["requires_gpu"] = False
        kwargs["estimated_vram_bytes"] = 0
    kwargs.setdefault("estimated_vram_bytes", int(float(kwargs.get("vram_gb_estimate") or kwargs.get("min_vram_gb") or 0) * (1024**3)))
    kwargs.setdefault("estimated_ram_bytes", int(float(kwargs.get("min_ram_gb") or 0) * (1024**3)))
    kwargs.setdefault("is_recommended", bool(kwargs.get("is_default", False)))
    return GgufModelSpec(**kwargs)


# ---------------------------------------------------------------------------
# Variant table
# ---------------------------------------------------------------------------

_MODELS: List[GgufModelSpec] = []


def _register(spec: GgufModelSpec) -> GgufModelSpec:
    _MODELS.append(spec)
    return spec


# -- Kokoro -----------------------------------------------------------------

#: The compact Kokoro GGUF packages omit UniDic, so Japanese voices need the
#: multilingual package that embeds the G2P tables, UniDic and eSpeak data.
_KOKORO_STANDARD_LANGUAGES = tuple(
    code for code in KOKORO_LANGUAGES if code != "ja"
)
_KOKORO_EXTRA = (
    GgufQuant("BF16", "BF16 (full precision)", "Kokoro-82M-GGUF/kokoro-82m-bf16.gguf", 211_956_384),
)
_register(
    _spec(
        id="kokoro-82m",
        engine_id="kokoro",
        name="Kokoro 82M (Q8_0, 54 voices)",
        family="kokoro_tts",
        description="Kokoro 82M with all 54 packaged voices, voice mixing and native KK speed control.",
        repo_id=_QWEN_GGUF_REPO,
        filename="Kokoro-82M-GGUF/kokoro-82m-q8_0.gguf",
        size_bytes=189_550_976,
        capabilities=_capabilities(preset=True, blend=True),
        languages=_KOKORO_STANDARD_LANGUAGES,
        sample_rate=24000,
        voice_ids=KOKORO_VOICES,
        license_name="Apache-2.0",
        license_url="https://huggingface.co/hexgrad/Kokoro-82M",
        license_type="apache-2.0",
        min_ram_gb=1.0,
        vram_gb_estimate=0.5,
        is_default=True,
        supports_streaming=True,
        requires_espeak=True,
        supports_seed=True,
        supports_voice_mixer=True,
        quality_notes="Requires espeak-ng for English and most non-Chinese languages. Japanese voices need the multilingual package. Native mix expression: af_heart(1)+af_bella(0.5).",
        extra_quants=_KOKORO_EXTRA,
    )
)
_register(
    _spec(
        id="kokoro-82m-bf16",
        engine_id="kokoro",
        name="Kokoro 82M (BF16)",
        family="kokoro_tts",
        description="Kokoro 82M at BF16 precision with all 54 packaged voices.",
        repo_id=_QWEN_GGUF_REPO,
        filename="Kokoro-82M-GGUF/kokoro-82m-bf16.gguf",
        size_bytes=211_956_384,
        capabilities=_capabilities(preset=True, blend=True),
        model_group="kokoro-82m",
        quant="BF16",
        quant_label="BF16",
        languages=_KOKORO_STANDARD_LANGUAGES,
        sample_rate=24000,
        voice_ids=KOKORO_VOICES,
        license_name="Apache-2.0",
        license_url="https://huggingface.co/hexgrad/Kokoro-82M",
        license_type="apache-2.0",
        min_ram_gb=1.0,
        vram_gb_estimate=0.6,
        supports_streaming=True,
        requires_espeak=True,
        supports_seed=True,
        supports_voice_mixer=True,
        quality_notes="Requires espeak-ng for English and most non-Chinese languages. Japanese voices need the multilingual package.",
        extra_quants=_KOKORO_EXTRA,
    )
)
_register(
    _spec(
        id="kokoro-82m-multilingual-q8_0",
        engine_id="kokoro",
        name="Kokoro 82M Multilingual (Q8_0, includes Japanese UniDic)",
        family="kokoro_tts",
        description="Kokoro 82M with all 54 voices plus bundled multilingual G2P, UniDic and eSpeak data for Japanese and the other Kokoro languages.",
        repo_id=_QWEN_GGUF_REPO,
        filename="Kokoro-82M-GGUF/kokoro-82m-multilingual-q8_0.gguf",
        size_bytes=932_617_696,
        capabilities=_capabilities(preset=True, blend=True),
        languages=KOKORO_LANGUAGES,
        sample_rate=24000,
        voice_ids=KOKORO_VOICES,
        license_name="Apache-2.0",
        license_url="https://huggingface.co/hexgrad/Kokoro-82M",
        license_type="apache-2.0",
        min_ram_gb=2.0,
        vram_gb_estimate=1.5,
        supports_streaming=True,
        requires_espeak=True,
        supports_seed=True,
        supports_voice_mixer=True,
        quality_notes="Required for Japanese voices. Bundles UniDic and eSpeak data, and also needs the MeCab shared library (libmecab on Linux/macOS, libmecab.dll next to the audio.cpp runtime on Windows, or AUDIOCPP_MECAB_LIBRARY). Native mix expression: af_heart(1)+af_bella(0.5).",
    )
)

# -- Supertonic -------------------------------------------------------------

_register(
    _spec(
        id="supertonic-3",
        engine_id="supertonic",
        name="Supertonic 3 (Q8_0)",
        family="supertonic",
        description="Fast multilingual Supertonic 3 with 10 preset voices on CPU or GPU.",
        repo_id=_QWEN_GGUF_REPO,
        filename="Supertonic-3-GGUF/supertonic-3-q8_0.gguf",
        size_bytes=454_076_228,
        capabilities=_capabilities(preset=True),
        languages=SUPERTONIC_LANGUAGES,
        sample_rate=44100,
        voice_ids=SUPERTONIC_VOICES,
        license_name="BigScience OpenRAIL-M / MIT (SDK)",
        license_url="https://huggingface.co/supertone-oss-archive/supertonic-3/raw/main/LICENSE",
        license_type="openrail-m",
        license_commercial=False,
        requires_license_acceptance=True,
        acceptance_key="supertonic:openrail-m-2022-08-18",
        min_ram_gb=1.0,
        vram_gb_estimate=0.5,
        is_default=True,
        supports_streaming=True,
        supports_seed=True,
        quality_notes="44.1 kHz multilingual output; crisp on CPU and GPU.",
    )
)
_register(
    _spec(
        id="supertonic-3-f16",
        engine_id="supertonic",
        name="Supertonic 3 (F16)",
        family="supertonic",
        description="Supertonic 3 at F16 precision for compatible GPUs.",
        repo_id=_QWEN_GGUF_REPO,
        filename="Supertonic-3-GGUF/supertonic-3-f16.gguf",
        size_bytes=312_785_732,
        capabilities=_capabilities(preset=True),
        model_group="supertonic-3",
        quant="F16",
        quant_label="F16",
        languages=SUPERTONIC_LANGUAGES,
        sample_rate=44100,
        voice_ids=SUPERTONIC_VOICES,
        license_name="BigScience OpenRAIL-M / MIT (SDK)",
        license_url="https://huggingface.co/supertone-oss-archive/supertonic-3/raw/main/LICENSE",
        license_type="openrail-m",
        license_commercial=False,
        requires_license_acceptance=True,
        acceptance_key="supertonic:openrail-m-2022-08-18",
        min_ram_gb=1.0,
        vram_gb_estimate=0.4,
        supports_streaming=True,
        supports_seed=True,
    )
)

# -- Pocket TTS -------------------------------------------------------------

_register(
    _spec(
        id="pocket-tts-b6369a24",
        engine_id="pocket_tts",
        name="Pocket TTS 100M (English Q8_0)",
        family="pocket_tts",
        description="Compact CPU-first Pocket TTS with built-in and cloned English voices.",
        repo_id=_QWEN_GGUF_REPO,
        filename="PocketTTS-GGUF/english/pocket-tts-english-q8_0.gguf",
        download_patterns=(
            "PocketTTS-GGUF/english/pocket-tts-english-q8_0.gguf",
            "PocketTTS-GGUF/english/embeddings/*.safetensors",
        ),
        size_bytes=127_867_968,
        capabilities=_capabilities(preset=True, cloning=True),
        languages=("en",),
        sample_rate=24000,
        voice_ids=POCKET_VOICES,
        license_name="MIT (code) / CC-BY-4.0 (weights) + AUP",
        license_url="https://huggingface.co/kyutai/pocket-tts",
        license_type="cc-by-4.0",
        license_commercial=False,
        requires_license_acceptance=True,
        acceptance_key="pocket_tts:cc-by-4.0-aup-2026",
        min_ram_gb=2.0,
        estimated_ram_bytes=2_500_000_000,
        vram_gb_estimate=0.5,
        cpu_only=True,
        is_default=True,
        supports_streaming=True,
        supports_seed=True,
        supports_cloning=True,
        recommended_clone_seconds=(3.0, 20.0),
        quality_notes="Keep the embeddings directory beside the GGUF. 6x+ real-time on CPU.",
    )
)
_register(
    _spec(
        id="pocket-tts-b6369a24-bf16",
        engine_id="pocket_tts",
        name="Pocket TTS 100M (English BF16)",
        family="pocket_tts",
        description="Pocket TTS English at BF16 precision.",
        repo_id=_QWEN_GGUF_REPO,
        filename="PocketTTS-GGUF/english/pocket-tts-english-bf16.gguf",
        download_patterns=(
            "PocketTTS-GGUF/english/pocket-tts-english-bf16.gguf",
            "PocketTTS-GGUF/english/embeddings/*.safetensors",
        ),
        size_bytes=219_107_328,
        capabilities=_capabilities(preset=True, cloning=True),
        model_group="pocket-tts-b6369a24",
        quant="BF16",
        quant_label="BF16",
        languages=("en",),
        sample_rate=24000,
        voice_ids=POCKET_VOICES,
        license_name="MIT (code) / CC-BY-4.0 (weights) + AUP",
        license_url="https://huggingface.co/kyutai/pocket-tts",
        license_type="cc-by-4.0",
        license_commercial=False,
        requires_license_acceptance=True,
        acceptance_key="pocket_tts:cc-by-4.0-aup-2026",
        min_ram_gb=2.0,
        estimated_ram_bytes=2_500_000_000,
        vram_gb_estimate=0.7,
        cpu_only=True,
        supports_streaming=True,
        supports_seed=True,
        supports_cloning=True,
        recommended_clone_seconds=(3.0, 20.0),
    )
)

# -- KittenTTS --------------------------------------------------------------

_register(
    _spec(
        id="kitten-tts-mini-0.8",
        engine_id="kitten_tts",
        name="KittenTTS Mini 0.8",
        family="kitten_tts",
        description="Compact 8-voice English KittenTTS Mini 0.8 through audio.cpp.",
        repo_id=_QWEN_GGUF_REPO,
        filename="KittenTTS-GGUF/kitten-tts-mini-0.8-orig.gguf",
        support_files=("KittenTTS-GGUF/LICENSE",),
        size_bytes=302_167_648,
        capabilities=_capabilities(preset=True),
        languages=("en",),
        sample_rate=24000,
        voice_ids=KITTEN_VOICES,
        license_name="Apache-2.0",
        license_url="https://github.com/KittenML/KittenTTS",
        license_type="apache-2.0",
        min_ram_gb=1.0,
        vram_gb_estimate=0.4,
        is_default=True,
        supports_streaming=False,
        requires_espeak=True,
        supports_seed=True,
        quality_notes="Requires espeak-ng. Compact multilingual model with eight preset voices.",
    )
)
_register(
    _spec(
        id="kitten-tts-2-mini",
        engine_id="kitten_tts",
        name="KittenTTS 2 Mini",
        family="kitten_tts",
        description="16-language KittenTTS 2 Mini with language-qualified packaged voices.",
        repo_id=_QWEN_GGUF_REPO,
        filename="KittenTTS-GGUF/kitten-tts-2-mini-f32.gguf",
        support_files=("KittenTTS-GGUF/LICENSE",),
        size_bytes=388_796_544,
        capabilities=_capabilities(preset=True),
        model_group="kitten-tts-2-mini",
        quant="F32",
        quant_label="F32",
        languages=(
            "en", "ar", "zh", "fr", "de", "hi", "it", "pt",
            "ru", "es", "nl", "id", "ja", "ko", "pl", "tr",
        ),
        sample_rate=24000,
        voice_ids=("Eleanor", *KITTEN_VOICES),
        license_name="Apache-2.0",
        license_url="https://github.com/KittenML/KittenTTS",
        license_type="apache-2.0",
        min_ram_gb=1.5,
        vram_gb_estimate=0.8,
        supports_streaming=False,
        requires_espeak=True,
        supports_seed=True,
        quality_notes="Requires espeak-ng. Japanese requires caller-supplied phonemes; use Mini 0.8 for simple English presets.",
    )
)

# -- Chatterbox -------------------------------------------------------------

_register(
    _spec(
        id="chatterbox-turbo",
        engine_id="chatterbox",
        name="Chatterbox Turbo 350M",
        family="chatterbox_turbo",
        description="Fast English Chatterbox Turbo with one built-in voice and 19 emotion/style tags.",
        repo_id=_QWEN_GGUF_REPO,
        filename="Chatterbox-Turbo-GGUF/chatterbox-turbo-q8_0.gguf",
        size_bytes=699_102_368,
        capabilities=_capabilities(preset=True),
        languages=("en",),
        sample_rate=24000,
        voice_ids=CHATTERBOX_TURBO_VOICES,
        license_name="MIT (PerTh watermarked)",
        license_url="https://github.com/resemble-ai/chatterbox",
        license_type="mit",
        min_vram_gb=2.0,
        min_ram_gb=4.0,
        vram_gb_estimate=2.0,
        is_default=True,
        supports_cloning=False,
        requires_ref_transcript=False,
        supports_emotion_tags=True,
        supports_streaming=False,
        supports_seed=True,
        watermark_note="Embeds the PerTh neural watermark.",
        community_model=True,
        quality_notes="Community model with a built-in voice only. Custom voice cloning is not supported; use Chatterbox Multilingual for cloning. Put emotion tags such as [laugh] or [sigh] in the text.",
    )
)
_register(
    _spec(
        id="chatterbox-original",
        engine_id="chatterbox",
        name="Chatterbox Original 500M (Q8_0)",
        family="chatterbox",
        description="Original English Chatterbox 500M for zero-shot voice cloning.",
        repo_id=_QWEN_GGUF_REPO,
        filename="Chatterbox-GGUF/chatterbox-q8_0.gguf",
        size_bytes=2_088_399_204,
        capabilities=_capabilities(cloning=True),
        languages=("en",),
        sample_rate=24000,
        license_name="MIT (PerTh watermarked)",
        license_url="https://github.com/resemble-ai/chatterbox",
        license_type="mit",
        min_vram_gb=4.0,
        min_ram_gb=6.0,
        vram_gb_estimate=4.0,
        supports_cloning=True,
        requires_ref_transcript=False,
        supports_clone_direction=True,
        supports_emotion_tags=True,
        supports_streaming=False,
        supports_seed=True,
        watermark_note="Embeds the PerTh neural watermark.",
        extra_quants=(
            GgufQuant("F16", "F16 (full precision)", "Chatterbox-GGUF/chatterbox-f16.gguf", 3_744_365_922),
        ),
    )
)
_register(
    _spec(
        id="chatterbox-multilingual",
        engine_id="chatterbox",
        name="Chatterbox Multilingual (23 languages, Q8_0)",
        family="chatterbox",
        description="23-language Chatterbox with zero-shot voice cloning and emotion tags.",
        repo_id=_QWEN_GGUF_REPO,
        filename="Chatterbox-GGUF/chatterbox-q8_0.gguf",
        size_bytes=2_088_399_204,
        capabilities=_capabilities(cloning=True),
        model_group="chatterbox-multilingual",
        quant="Q8_0",
        languages=CHATTERBOX_MULTILINGUAL_LANGUAGES,
        sample_rate=24000,
        license_name="MIT (PerTh watermarked)",
        license_url="https://github.com/resemble-ai/chatterbox",
        license_type="mit",
        min_vram_gb=4.0,
        min_ram_gb=6.0,
        vram_gb_estimate=4.0,
        supports_cloning=True,
        requires_ref_transcript=False,
        supports_clone_direction=True,
        supports_emotion_tags=True,
        supports_streaming=False,
        supports_seed=True,
        watermark_note="Embeds the PerTh neural watermark.",
        quality_notes="Use this variant for multilingual narration and custom voice cloning; Turbo does not clone voices.",
        extra_quants=(
            GgufQuant("F16", "F16 (full precision)", "Chatterbox-GGUF/chatterbox-f16.gguf", 3_744_365_922),
        ),
    )
)

# -- Qwen3-TTS --------------------------------------------------------------

_register(
    _spec(
        id="qwen3-tts-1.7b-customvoice",
        engine_id="qwen3_tts",
        name="Qwen3-TTS CustomVoice 1.7B (Q8_0)",
        family="qwen3_tts",
        description="Nine preset speakers with style instructions for standard narration.",
        repo_id=_QWEN_GGUF_REPO,
        filename="Qwen3-TTS-12Hz-1.7B-CustomVoice-GGUF/qwen3-tts-12hz-1.7b-customvoice-q8_0.gguf",
        size_bytes=2_817_055_200,
        capabilities=_capabilities(preset=True),
        languages=QWEN_LANGUAGES,
        sample_rate=24000,
        voice_ids=QWEN_VOICES,
        license_name="Apache-2.0",
        license_url="https://github.com/QwenLM/Qwen3-TTS",
        license_type="apache-2.0",
        min_vram_gb=4.5,
        min_ram_gb=8.0,
        vram_gb_estimate=4.5,
        is_default=True,
        supports_streaming=True,
        supports_seed=True,
        supports_cloning=False,
        quality_notes="Preset speakers only. Use Base for cloning or VoiceDesign for described voices.",
        extra_quants=(
            GgufQuant("BF16", "BF16 (full precision)", "Qwen3-TTS-12Hz-1.7B-CustomVoice-GGUF/qwen3-tts-12hz-1.7b-customvoice-bf16.gguf", 4_179_155_488),
        ),
    )
)
_register(
    _spec(
        id="qwen3-tts-1.7b-voicedesign",
        engine_id="qwen3_tts",
        name="Qwen3-TTS VoiceDesign 1.7B (Q8_0)",
        family="qwen3_tts",
        description="Create a brand-new voice from a written description.",
        repo_id=_QWEN_GGUF_REPO,
        filename="Qwen3-TTS-12Hz-1.7B-VoiceDesign-GGUF/qwen3-tts-12hz-1.7b-voicedesign-q8_0.gguf",
        size_bytes=2_817_000_064,
        capabilities=_capabilities(design=True),
        languages=QWEN_LANGUAGES,
        sample_rate=24000,
        license_name="Apache-2.0",
        license_url="https://github.com/QwenLM/Qwen3-TTS",
        license_type="apache-2.0",
        min_vram_gb=4.5,
        min_ram_gb=8.0,
        vram_gb_estimate=4.5,
        supports_streaming=True,
        supports_seed=True,
        supports_reference_anchor=True,
        anchor_variant_id="qwen3-tts-1.7b-base",
        recommended_anchor_seconds=18.0,
        quality_notes="Used by the Voice Designer. No preset speakers and no direct reference-audio cloning.",
        extra_quants=(
            GgufQuant("BF16", "BF16 (full precision)", "Qwen3-TTS-12Hz-1.7B-VoiceDesign-GGUF/qwen3-tts-12hz-1.7b-voicedesign-bf16.gguf", 4_179_100_352),
        ),
    )
)
_register(
    _spec(
        id="qwen3-tts-1.7b-base",
        engine_id="qwen3_tts",
        name="Qwen3-TTS Base 1.7B (Q8_0)",
        family="qwen3_tts",
        description="Clone any voice from a reference clip and lock designed voices for long books.",
        repo_id=_QWEN_GGUF_REPO,
        filename="Qwen3-TTS-12Hz-1.7B-Base-GGUF/qwen3-tts-12hz-1.7b-base-q8_0_v2.gguf",
        size_bytes=2_695_186_240,
        capabilities=_capabilities(cloning=True),
        languages=QWEN_LANGUAGES,
        sample_rate=24000,
        license_name="Apache-2.0",
        license_url="https://github.com/QwenLM/Qwen3-TTS",
        license_type="apache-2.0",
        min_vram_gb=4.5,
        min_ram_gb=8.0,
        vram_gb_estimate=4.5,
        supports_streaming=True,
        supports_seed=True,
        supports_cloning=True,
        requires_ref_transcript=True,
        supports_reference_anchor=True,
        anchor_variant_id="qwen3-tts-1.7b-base",
        quality_notes="Requires reference audio and its transcript. Also anchors locked VoiceDesign voices.",
        extra_quants=(
            GgufQuant("BF16", "BF16 (full precision)", "Qwen3-TTS-12Hz-1.7B-Base-GGUF/qwen3-tts-12hz-1.7b-base-bf16.gguf", 4_203_169_600),
        ),
    )
)

# -- VoxCPM 2 ---------------------------------------------------------------

_VOXCPM_EXTRA = (
    GgufQuant("Q4_K", "Q4_K (compact)", "voxcpm2-Q4_K.gguf", 1_885_604_448),
    GgufQuant("Q6_K", "Q6_K (balanced compact)", "voxcpm2-Q6_K.gguf", 2_437_107_840),
    GgufQuant("BF16", "BF16 (full precision)", "voxcpm2-BF16.gguf", 4_772_290_272),
)
_VOXCPM_REVISION = "1f197fa3a609b133b214c58acc9b68bc3e01df08"
_register(
    _spec(
        id="voxcpm-2-q8",
        engine_id="voxcpm",
        name="VoxCPM 2 Q8_0 (Recommended)",
        family="voxcpm2",
        description="Balanced 8-bit GGUF for 4-6 GB+ GPUs (Vulkan/Metal) or CPU. 48 kHz cloning and voice design.",
        repo_id=_VOXCPM_GGUF_REPO,
        revision=_VOXCPM_REVISION,
        filename="voxcpm2-Q8_0.gguf",
        size_bytes=2_955_002_464,
        capabilities=_capabilities(cloning=True, design=True),
        languages=VOXCPM_LANGUAGES,
        sample_rate=48000,
        license_name="Apache-2.0",
        license_url="https://github.com/OpenBMB/VoxCPM",
        license_type="apache-2.0",
        min_vram_gb=4.0,
        min_ram_gb=6.0,
        vram_gb_estimate=4.0,
        is_default=True,
        supports_cloning=True,
        supports_voice_design=True,
        requires_ref_transcript=False,
        supports_clone_direction=True,
        supports_streaming=True,
        supports_seed=True,
        supports_reference_anchor=True,
        anchor_variant_id="voxcpm-2-q8",
        quality_notes="Reference audio transcript is used for ultimate-clone prompts when supplied.",
        extra_quants=_VOXCPM_EXTRA,
    )
)
_register(
    _spec(
        id="voxcpm-2-q4",
        engine_id="voxcpm",
        name="VoxCPM 2 Q4_K (Compact)",
        family="voxcpm2",
        description="Compact 4-bit GGUF for 4 GB GPUs, laptops and CPU synthesis. 48 kHz cloning and voice design.",
        repo_id=_VOXCPM_GGUF_REPO,
        revision=_VOXCPM_REVISION,
        filename="voxcpm2-Q4_K.gguf",
        size_bytes=1_885_604_448,
        capabilities=_capabilities(cloning=True, design=True),
        model_group="voxcpm-2-q8",
        quant="Q4_K",
        quant_label="Q4_K",
        languages=VOXCPM_LANGUAGES,
        sample_rate=48000,
        license_name="Apache-2.0",
        license_url="https://github.com/OpenBMB/VoxCPM",
        license_type="apache-2.0",
        min_vram_gb=3.0,
        min_ram_gb=4.0,
        vram_gb_estimate=3.0,
        supports_cloning=True,
        supports_voice_design=True,
        requires_ref_transcript=False,
        supports_clone_direction=True,
        supports_streaming=True,
        supports_seed=True,
        supports_reference_anchor=True,
        anchor_variant_id="voxcpm-2-q4",
        extra_quants=_VOXCPM_EXTRA,
    )
)
_register(
    _spec(
        id="voxcpm-2-q6",
        engine_id="voxcpm",
        name="VoxCPM 2 Q6_K",
        family="voxcpm2",
        description="Balanced 6-bit GGUF between Q4_K and Q8_0. 48 kHz cloning and voice design.",
        repo_id=_VOXCPM_GGUF_REPO,
        revision=_VOXCPM_REVISION,
        filename="voxcpm2-Q6_K.gguf",
        size_bytes=2_437_107_840,
        capabilities=_capabilities(cloning=True, design=True),
        model_group="voxcpm-2-q8",
        quant="Q6_K",
        quant_label="Q6_K",
        languages=VOXCPM_LANGUAGES,
        sample_rate=48000,
        license_name="Apache-2.0",
        license_url="https://github.com/OpenBMB/VoxCPM",
        license_type="apache-2.0",
        min_vram_gb=3.5,
        min_ram_gb=5.0,
        vram_gb_estimate=3.5,
        supports_cloning=True,
        supports_voice_design=True,
        requires_ref_transcript=False,
        supports_clone_direction=True,
        supports_streaming=True,
        supports_seed=True,
        supports_reference_anchor=True,
        anchor_variant_id="voxcpm-2-q6",
        extra_quants=_VOXCPM_EXTRA,
    )
)
_register(
    _spec(
        id="voxcpm-2-bf16",
        engine_id="voxcpm",
        name="VoxCPM 2 BF16 (Full precision)",
        family="voxcpm2",
        description="Full-precision BF16 GGUF for 6-8 GB+ GPUs or Apple Silicon. 48 kHz cloning and voice design.",
        repo_id=_VOXCPM_GGUF_REPO,
        revision=_VOXCPM_REVISION,
        filename="voxcpm2-BF16.gguf",
        size_bytes=4_772_290_272,
        capabilities=_capabilities(cloning=True, design=True),
        model_group="voxcpm-2-q8",
        quant="BF16",
        quant_label="BF16",
        languages=VOXCPM_LANGUAGES,
        sample_rate=48000,
        license_name="Apache-2.0",
        license_url="https://github.com/OpenBMB/VoxCPM",
        license_type="apache-2.0",
        min_vram_gb=6.0,
        min_ram_gb=8.0,
        vram_gb_estimate=6.0,
        supports_cloning=True,
        supports_voice_design=True,
        requires_ref_transcript=False,
        supports_clone_direction=True,
        supports_streaming=True,
        supports_seed=True,
        supports_reference_anchor=True,
        anchor_variant_id="voxcpm-2-bf16",
        extra_quants=_VOXCPM_EXTRA,
    )
)

# -- Audio8 TTS -------------------------------------------------------------

_register(
    _spec(
        id="audio8-tts-0.6b",
        engine_id="audio8_tts",
        name="Audio8 TTS Preview 0.6B (Q8_0)",
        family="audio8_tts",
        description="44.1 kHz multilingual zero-shot cloning with an exact reference transcript.",
        repo_id=_AUDIO8_GGUF_REPO,
        filename="audio8-tts-preview-0.6b-q8_0.gguf",
        size_bytes=1_429_545_312,
        capabilities=_capabilities(cloning=True),
        languages=AUDIO8_LANGUAGES,
        sample_rate=44100,
        license_name="Apache-2.0",
        license_url="https://github.com/Edge0-AI/Audio8_TTS",
        license_type="apache-2.0",
        min_vram_gb=4.0,
        min_ram_gb=6.0,
        vram_gb_estimate=4.0,
        is_default=True,
        supports_cloning=True,
        requires_ref_transcript=True,
        supports_streaming=True,
        supports_seed=True,
        supports_clone_direction=True,
        community_model=True,
        quality_notes="44.1 kHz cloning model. Verify the installed audio.cpp build includes the audio8_tts family.",
    )
)

# -- Dot.TTS ----------------------------------------------------------------

_register(
    _spec(
        id="dots-tts-soar",
        engine_id="dots_tts",
        name="Dot.TTS Soar 48 kHz (Q8_0)",
        family="dots_tts",
        description="48 kHz multilingual TTS and zero-shot cloning with control templates.",
        repo_id=_QWEN_GGUF_REPO,
        filename="DotTTS-SOAR-GGUF/dots-tts-soar-q8_0.gguf",
        size_bytes=2_962_751_232,
        capabilities=_capabilities(cloning=True),
        languages=DOTS_LANGUAGES,
        sample_rate=48000,
        license_name="Apache-2.0",
        license_url="https://github.com/studio-dots-ai/dots.tts",
        license_type="apache-2.0",
        min_vram_gb=6.0,
        min_ram_gb=10.0,
        vram_gb_estimate=6.0,
        is_default=True,
        supports_cloning=True,
        requires_ref_transcript=False,
        supports_clone_direction=True,
        supports_streaming=True,
        supports_seed=True,
        quality_notes="Reference WAV and its exact transcript are required. 48 kHz output.",
        extra_quants=(
            GgufQuant("BF16", "BF16 (full precision)", "DotTTS-SOAR-GGUF/dots-tts-soar-bf16.gguf", 4_788_732_064),
        ),
    )
)

# -- IndexTTS ---------------------------------------------------------------

_register(
    _spec(
        id="indextts-2.5",
        engine_id="index_tts",
        name="IndexTTS 2.5 (Q8_0)",
        family="index_tts2",
        description="Multilingual zero-shot cloning with text emotion guidance.",
        repo_id=_QWEN_GGUF_REPO,
        filename="IndexTTS2.5-GGUF/index-tts2_5-q8_0.gguf",
        size_bytes=3_502_960_096,
        capabilities=_capabilities(cloning=True),
        languages=INDEX_TTS_LANGUAGES,
        sample_rate=24000,
        license_name="Bilibili Model Use License Agreement",
        license_url="https://github.com/index-tts/index-tts/blob/main/LICENSE",
        license_type="bilibili-model-use-license",
        license_commercial=False,
        requires_license_acceptance=True,
        acceptance_key="index_tts:bilibili-model-use-license",
        min_vram_gb=6.0,
        min_ram_gb=10.0,
        vram_gb_estimate=6.0,
        is_default=True,
        supports_cloning=True,
        requires_ref_transcript=False,
        supports_clone_direction=True,
        supports_emotion_tags=False,
        supports_streaming=True,
        supports_seed=True,
        quality_notes="Uses about 6 GB VRAM. Text emotion control is passed through the emotion/instruct field.",
        extra_quants=(
            GgufQuant("F16", "F16 (full precision)", "IndexTTS2.5-GGUF/index-tts2_5-f16.gguf", 4_547_359_840),
        ),
    )
)

# -- Breeze-TTS-2 -----------------------------------------------------------

_BREEZE_EXTRA = (
    GgufQuant("Q4_0", "Q4_0 (smallest)", "Breeze-TTS-2-GGUF/breeze-tts-2-q4_0.gguf", 3_794_800_192),
    GgufQuant("Q4_K", "Q4_K (compact)", "Breeze-TTS-2-GGUF/breeze-tts-2-q4_k.gguf", 4_313_648_736),
    GgufQuant("Q6_K", "Q6_K", "Breeze-TTS-2-GGUF/breeze-tts-2-q6_k.gguf", 4_856_941_728),
    GgufQuant("Q8_0", "Q8_0 (balanced)", "Breeze-TTS-2-GGUF/breeze-tts-2-q8_0.gguf", 5_079_670_336),
    GgufQuant("BF16", "BF16 (full precision)", "Breeze-TTS-2-GGUF/breeze-tts-2-bf16.gguf", 7_342_918_784),
)
_register(
    _spec(
        id="breeze-tts-2-q8",
        engine_id="breeze_tts_2",
        name="Breeze-TTS-2 Q8_0 (Recommended on 8 GB+)",
        family="breeze_tts",
        description="Balanced 8-bit GGUF for 6 GB+ GPUs (Vulkan/Metal) or CPU. Cloning, voice design and direction.",
        repo_id=_BREEZE_GGUF_REPO,
        filename="Breeze-TTS-2-GGUF/breeze-tts-2-q8_0.gguf",
        support_files=("Breeze-TTS-2-GGUF/LICENSE", "Breeze-TTS-2-GGUF/NOTICE"),
        size_bytes=5_079_670_336,
        capabilities=_capabilities(cloning=True, design=True),
        languages=BREEZE_LANGUAGES,
        sample_rate=24000,
        license_name="BreezeBlue Research & Non-Commercial License v1.1",
        license_url="https://huggingface.co/BreezeBlue/breeze-tts-2",
        license_type="non-commercial",
        license_commercial=False,
        requires_license_acceptance=True,
        acceptance_key="breeze_tts_2:non-commercial-v1.1",
        min_vram_gb=6.0,
        min_ram_gb=8.0,
        vram_gb_estimate=6.0,
        is_default=True,
        supports_cloning=True,
        supports_voice_design=True,
        requires_ref_transcript=True,
        supports_clone_direction=True,
        supports_streaming=True,
        supports_seed=True,
        supports_reference_anchor=True,
        anchor_variant_id="breeze-tts-2-q8",
        quality_notes="Non-commercial weights. On 6 GB VRAM or less prefer Q4_K or Q4_0.",
        extra_quants=_BREEZE_EXTRA,
    )
)
_register(
    _spec(
        id="breeze-tts-2-q4",
        engine_id="breeze_tts_2",
        name="Breeze-TTS-2 Q4_K (Compact)",
        family="breeze_tts",
        description="Compact 4-bit GGUF for 6 GB VRAM GPUs and lower-memory systems. Cloning, design and direction.",
        repo_id=_BREEZE_Q4_REPO,
        filename="breeze-tts-2-q4_k.gguf",
        size_bytes=4_313_648_736,
        capabilities=_capabilities(cloning=True, design=True),
        model_group="breeze-tts-2-q8",
        quant="Q4_K",
        quant_label="Q4_K",
        languages=BREEZE_LANGUAGES,
        sample_rate=24000,
        license_name="BreezeBlue Research & Non-Commercial License v1.1",
        license_url="https://huggingface.co/BreezeBlue/breeze-tts-2",
        license_type="non-commercial",
        license_commercial=False,
        requires_license_acceptance=True,
        acceptance_key="breeze_tts_2:non-commercial-v1.1",
        min_vram_gb=4.5,
        min_ram_gb=6.0,
        vram_gb_estimate=4.5,
        supports_cloning=True,
        supports_voice_design=True,
        requires_ref_transcript=True,
        supports_clone_direction=True,
        supports_streaming=True,
        supports_seed=True,
        supports_reference_anchor=True,
        anchor_variant_id="breeze-tts-2-q4",
        quality_notes="Recommended on GPUs with 6 GB VRAM or less. Non-commercial weights.",
        extra_quants=_BREEZE_EXTRA,
    )
)
_register(
    _spec(
        id="breeze-tts-2-q4-0",
        engine_id="breeze_tts_2",
        name="Breeze-TTS-2 Q4_0 (Smallest)",
        family="breeze_tts",
        description="Smallest 4-bit GGUF for 4-6 GB GPUs and CPU.",
        repo_id=_BREEZE_GGUF_REPO,
        filename="Breeze-TTS-2-GGUF/breeze-tts-2-q4_0.gguf",
        support_files=("Breeze-TTS-2-GGUF/LICENSE", "Breeze-TTS-2-GGUF/NOTICE"),
        size_bytes=3_794_800_192,
        capabilities=_capabilities(cloning=True, design=True),
        model_group="breeze-tts-2-q8",
        quant="Q4_0",
        quant_label="Q4_0",
        languages=BREEZE_LANGUAGES,
        sample_rate=24000,
        license_name="BreezeBlue Research & Non-Commercial License v1.1",
        license_url="https://huggingface.co/BreezeBlue/breeze-tts-2",
        license_type="non-commercial",
        license_commercial=False,
        requires_license_acceptance=True,
        acceptance_key="breeze_tts_2:non-commercial-v1.1",
        min_vram_gb=4.0,
        min_ram_gb=6.0,
        vram_gb_estimate=4.0,
        supports_cloning=True,
        supports_voice_design=True,
        requires_ref_transcript=True,
        supports_clone_direction=True,
        supports_streaming=True,
        supports_seed=True,
        supports_reference_anchor=True,
        anchor_variant_id="breeze-tts-2-q4-0",
        extra_quants=_BREEZE_EXTRA,
    )
)
_register(
    _spec(
        id="breeze-tts-2-q6",
        engine_id="breeze_tts_2",
        name="Breeze-TTS-2 Q6_K",
        family="breeze_tts",
        description="6-bit GGUF between Q4_K and Q8_0.",
        repo_id=_BREEZE_Q4_REPO,
        filename="breeze-tts-2-q6_k.gguf",
        size_bytes=4_856_941_728,
        capabilities=_capabilities(cloning=True, design=True),
        model_group="breeze-tts-2-q8",
        quant="Q6_K",
        quant_label="Q6_K",
        languages=BREEZE_LANGUAGES,
        sample_rate=24000,
        license_name="BreezeBlue Research & Non-Commercial License v1.1",
        license_url="https://huggingface.co/BreezeBlue/breeze-tts-2",
        license_type="non-commercial",
        license_commercial=False,
        requires_license_acceptance=True,
        acceptance_key="breeze_tts_2:non-commercial-v1.1",
        min_vram_gb=5.0,
        min_ram_gb=7.0,
        vram_gb_estimate=5.0,
        supports_cloning=True,
        supports_voice_design=True,
        requires_ref_transcript=True,
        supports_clone_direction=True,
        supports_streaming=True,
        supports_seed=True,
        supports_reference_anchor=True,
        anchor_variant_id="breeze-tts-2-q6",
        extra_quants=_BREEZE_EXTRA,
    )
)
_register(
    _spec(
        id="breeze-tts-2-bf16",
        engine_id="breeze_tts_2",
        name="Breeze-TTS-2 BF16 (Full precision)",
        family="breeze_tts",
        description="Full-precision BF16 GGUF for 8 GB+ GPUs or Apple Silicon.",
        repo_id=_BREEZE_GGUF_REPO,
        filename="Breeze-TTS-2-GGUF/breeze-tts-2-bf16.gguf",
        support_files=("Breeze-TTS-2-GGUF/LICENSE", "Breeze-TTS-2-GGUF/NOTICE"),
        size_bytes=7_342_918_784,
        capabilities=_capabilities(cloning=True, design=True),
        model_group="breeze-tts-2-q8",
        quant="BF16",
        quant_label="BF16",
        languages=BREEZE_LANGUAGES,
        sample_rate=24000,
        license_name="BreezeBlue Research & Non-Commercial License v1.1",
        license_url="https://huggingface.co/BreezeBlue/breeze-tts-2",
        license_type="non-commercial",
        license_commercial=False,
        requires_license_acceptance=True,
        acceptance_key="breeze_tts_2:non-commercial-v1.1",
        min_vram_gb=8.0,
        min_ram_gb=12.0,
        vram_gb_estimate=8.0,
        supports_cloning=True,
        supports_voice_design=True,
        requires_ref_transcript=True,
        supports_clone_direction=True,
        supports_streaming=True,
        supports_seed=True,
        supports_reference_anchor=True,
        anchor_variant_id="breeze-tts-2-bf16",
        extra_quants=_BREEZE_EXTRA,
    )
)

# -- OmniVoice --------------------------------------------------------------

_OMNIVOICE_EXTRA = (
    GgufQuant("F16", "F16 (full precision)", "OmniVoice-GGUF/omnivoice-f16.gguf", 1_639_556_448),
    GgufQuant("BF16", "BF16", "OmniVoice-GGUF/omnivoice-bf16.gguf", 1_639_556_288),
)
_register(
    _spec(
        id="omnivoice-0.6b",
        engine_id="omnivoice",
        name="OmniVoice 0.6B (Q8_0)",
        family="omnivoice",
        description="600+ language zero-shot cloning and attribute-based voice design.",
        repo_id=_QWEN_GGUF_REPO,
        filename="OmniVoice-GGUF/omnivoice-q8_0.gguf",
        size_bytes=1_350_296_096,
        capabilities=_capabilities(preset=True, cloning=True, design=True),
        languages=OMNIVOICE_LANGUAGES,
        sample_rate=24000,
        voice_ids=OMNIVOICE_VOICES,
        license_name="Apache-2.0 (code) / CC-BY-NC-4.0 (weights)",
        license_url="https://huggingface.co/k2-fsa/OmniVoice",
        license_type="cc-by-nc-4.0",
        license_commercial=False,
        requires_license_acceptance=True,
        acceptance_key="omnivoice:cc-by-nc-4.0-2026",
        min_vram_gb=2.0,
        min_ram_gb=4.0,
        vram_gb_estimate=2.0,
        is_default=True,
        supports_cloning=True,
        supports_voice_design=True,
        requires_ref_transcript=False,
        supports_clone_direction=True,
        supports_streaming=True,
        supports_seed=True,
        supports_reference_anchor=True,
        anchor_variant_id="omnivoice-0.6b",
        quality_notes="Personal/non-commercial weights. Voice design accepts fixed attribute tokens validated by the manifest.",
        extra_quants=_OMNIVOICE_EXTRA,
    )
)

# -- CosyVoice 3 ------------------------------------------------------------

_register(
    _spec(
        id="cosyvoice3-0.5b",
        engine_id="cosyvoice",
        name="CosyVoice 3 0.5B (Q8_0)",
        family="cosyvoice3",
        description="Cloning, cross-lingual, instruct and long-form narration in 10 languages.",
        repo_id=_QWEN_GGUF_REPO,
        filename="CosyVoice3-GGUF/cosyvoice3-q8_0.gguf",
        size_bytes=2_257_658_336,
        capabilities=_capabilities(preset=True, cloning=True),
        languages=COSYVOICE_LANGUAGES,
        sample_rate=24000,
        voice_ids=("default",),
        license_name="Apache-2.0",
        license_url="https://github.com/FunAudioLLM/CosyVoice",
        license_type="apache-2.0",
        min_vram_gb=4.0,
        min_ram_gb=8.0,
        vram_gb_estimate=4.0,
        is_default=True,
        supports_cloning=True,
        requires_ref_transcript=False,
        supports_clone_direction=True,
        supports_streaming=False,
        supports_seed=True,
        quality_notes="Reference audio and transcript power zero-shot cloning; instruct text selects the instruct template.",
        extra_quants=(
            GgufQuant("F32", "F32 (full precision)", "CosyVoice3-GGUF/cosyvoice3-f32.gguf", 6_995_036_864),
        ),
    )
)

# -- MOSS-TTS-Nano ----------------------------------------------------------

_register(
    _spec(
        id="moss-tts-nano-100m",
        engine_id="moss_tts_nano",
        name="MOSS-TTS-Nano 100M (Q8_0)",
        family="moss_tts_nano",
        description="Lightweight streaming and cloning model that is friendly to CPUs.",
        repo_id=_QWEN_GGUF_REPO,
        filename="MOSS-TTS-Nano-100M-GGUF/moss-tts-nano-100m-q8_0.gguf",
        size_bytes=193_343_328,
        capabilities=_capabilities(preset=True, cloning=True),
        languages=MOSS_TTS_NANO_LANGUAGES,
        sample_rate=48000,
        voice_ids=("default",),
        license_name="Apache-2.0",
        license_url="https://github.com/OpenMOSS/MOSS-TTS-Nano",
        license_type="apache-2.0",
        min_vram_gb=1.0,
        min_ram_gb=2.0,
        vram_gb_estimate=1.0,
        is_default=True,
        supports_cloning=True,
        requires_ref_transcript=False,
        supports_streaming=True,
        supports_seed=True,
        quality_notes="Runs well on CPU. The audio tokenizer is embedded in the standalone GGUF.",
        extra_quants=(
            GgufQuant("BF16", "BF16", "MOSS-TTS-Nano-100M-GGUF/moss-tts-nano-100m-bf16.gguf", 332_428_384),
        ),
    )
)

# ---------------------------------------------------------------------------
# Shared forced aligner
# ---------------------------------------------------------------------------

ALIGNER_VARIANT_ID = "qwen3-forced-aligner-0.6b"
_register(
    _spec(
        id=ALIGNER_VARIANT_ID,
        engine_id="qwen3_forced_aligner",
        name="Qwen3 Forced Aligner 0.6B (Q8_0)",
        family="qwen3_forced_aligner",
        description="Exact word-level timestamp alignment across all Abogen TTS engines.",
        repo_id=_QWEN_GGUF_REPO,
        filename="Qwen3-ForcedAligner-0.6B-GGUF/qwen3-forced-aligner-0.6b-q8_0.gguf",
        size_bytes=1_142_622_368,
        capabilities=("alignment",),
        task="align",
        languages=("zh", "en", "yue", "fr", "de", "it", "ja", "ko", "pt", "ru", "es"),
        sample_rate=16000,
        license_name="Apache-2.0",
        license_url="https://huggingface.co/audio-cpp/audio.cpp-gguf",
        license_type="apache-2.0",
        min_vram_gb=1.5,
        min_ram_gb=3.0,
        vram_gb_estimate=1.5,
        is_default=True,
        supports_seed=False,
        supports_streaming=False,
        is_aligner=True,
        quality_notes="Aligns the exact transcript to generated speech. Used per TTS chunk; timestamps are accumulated with sample-accurate offsets.",
        extra_quants=(
            GgufQuant("F16", "F16 (full precision)", "Qwen3-ForcedAligner-0.6B-GGUF/qwen3-forced-aligner-0.6b-f16.gguf", 1_852_753_568),
        ),
    )
)

# Materialize every extra quantization declared on a model group as a real
# installable variant so the UI quant selector, downloader and manager all use
# one registry without special cases.
def _materialize_extra_quants() -> None:
    existing: Dict[str, set[str]] = {}
    existing_ids: set[str] = set()
    for item in _MODELS:
        existing.setdefault(item.model_group, set()).add(item.quant.lower().replace("_", ""))
        existing_ids.add(item.id)
    groups_seen: set[str] = set()
    additions: List[GgufModelSpec] = []
    for item in list(_MODELS):
        if item.model_group in groups_seen or not item.extra_quants:
            continue
        groups_seen.add(item.model_group)
        base = item
        for extra in item.extra_quants:
            quant_key = extra.id.lower().replace("_", "")
            if quant_key in existing.get(item.model_group, set()):
                continue
            variant_id = f"{base.model_group}-{extra.id.lower().replace('_', '')}"
            if variant_id in existing_ids or any(add.id == variant_id for add in additions):
                continue
            additions.append(
                replace(
                    base,
                    id=variant_id,
                    name=f"{base.name.split(' (')[0]} ({extra.label})",
                    filename=extra.filename,
                    quant=extra.id,
                    quant_label=extra.label,
                    size_bytes=int(extra.size_bytes or base.size_bytes),
                    is_default=False,
                    quality_notes=extra.notes or base.quality_notes,
                )
            )
            existing.setdefault(item.model_group, set()).add(quant_key)
            existing_ids.add(variant_id)
    _MODELS.extend(additions)


_materialize_extra_quants()


# ---------------------------------------------------------------------------
# Registry views
# ---------------------------------------------------------------------------

def _load_catalog_models() -> None:
    """Register every audio.cpp TTS package discovered from model specs.

    The catalog metadata supplies curated labels, licenses and sizes, while
    package discovery runs over the bundled/overridden audio.cpp model specs.
    Curated entries already present in ``_MODELS`` win when a spec package has
    the same model file, so existing installations and tuned metadata stay
    intact; every previously missing package is appended automatically.
    """
    try:
        from abogen.domain.audiocpp_catalog import catalog_families
    except Exception:
        return
    try:
        families = catalog_families()
    except Exception:
        return
    existing_ids = {spec.id for spec in _MODELS}
    existing_filenames = {
        Path(spec.filename).name.lower()
        for spec in _MODELS
        if spec.filename
    }
    for base in list(_MODELS):
        for quant in base.extra_quants:
            if quant.filename:
                existing_filenames.add(Path(quant.filename).name.lower())
    field_names = {field.name for field in GgufModelSpec.__dataclass_fields__.values()}
    list_fields = {
        "capabilities",
        "download_patterns",
        "support_files",
        "languages",
        "voice_ids",
        "platforms",
        "architectures",
    }
    tuple_pair_fields = {"load_options", "session_options", "default_request_options"}
    for family_id, family in families.items():
        engine_id = str(family.engine_id or family_id).strip() or family_id
        for entry in family.variants:
            if not isinstance(entry, dict):
                continue
            variant_id = str(entry.get("id") or "").strip()
            if not variant_id or variant_id in existing_ids:
                continue
            filename = str(entry.get("filename") or "").strip()
            if filename and Path(filename).name.lower() in existing_filenames:
                continue
            kwargs: Dict[str, Any] = {}
            for key, value in entry.items():
                if key not in field_names:
                    continue
                if key in list_fields:
                    kwargs[key] = tuple(value or ())
                elif key in tuple_pair_fields:
                    kwargs[key] = tuple(
                        (str(k), v) for k, v in dict(value or {}).items()
                    )
                elif key == "recommended_clone_seconds":
                    kwargs[key] = tuple(value or (6.0, 15.0))
                elif key == "extra_quants":
                    quants: List[GgufQuant] = []
                    for item in value or ():
                        if isinstance(item, dict):
                            quants.append(
                                GgufQuant(
                                    id=str(item.get("id") or ""),
                                    label=str(item.get("label") or item.get("id") or ""),
                                    filename=str(item.get("filename") or ""),
                                    size_bytes=int(item.get("size_bytes") or 0),
                                    is_default=bool(item.get("is_default")),
                                    notes=str(item.get("notes") or ""),
                                )
                            )
                        elif isinstance(item, GgufQuant):
                            quants.append(item)
                    kwargs[key] = tuple(quants)
                else:
                    kwargs[key] = value
            kwargs.setdefault("engine_id", engine_id)
            kwargs.setdefault("family", family_id)
            kwargs.setdefault("task", "tts")
            kwargs.setdefault("source", "gguf")
            kwargs.setdefault("storage", "folder")
            try:
                spec = GgufModelSpec(**kwargs)
            except Exception as exc:
                import logging

                logging.getLogger("abogen.gguf_registry").warning(
                    "Skipping invalid catalog spec for %s: %s", engine_id, exc
                )
                continue
            if not spec.estimated_vram_bytes:
                vram_gb = float(spec.vram_gb_estimate or spec.min_vram_gb or 0.0)
                spec = replace(
                    spec,
                    estimated_vram_bytes=int(vram_gb * (1024**3)),
                    estimated_ram_bytes=int(float(spec.min_ram_gb or 0.0) * (1024**3)),
                )
            _MODELS.append(spec)
            existing_ids.add(spec.id)
            if spec.filename:
                existing_filenames.add(Path(spec.filename).name.lower())


_BASE_MODELS: Tuple[GgufModelSpec, ...] = tuple(_MODELS)


def _rebuild_registry_views() -> None:
    global GGUF_MODELS, GGUF_REGISTRY, TTS_MODELS, ALIGNER_MODELS, ENGINE_IDS, MODEL_GROUPS
    GGUF_MODELS = tuple(_MODELS)
    GGUF_REGISTRY = {spec.id: spec for spec in GGUF_MODELS}
    TTS_MODELS = tuple(spec for spec in GGUF_MODELS if not spec.is_aligner)
    ALIGNER_MODELS = tuple(spec for spec in GGUF_MODELS if spec.is_aligner)
    ENGINE_IDS = tuple(dict.fromkeys(spec.engine_id for spec in TTS_MODELS))
    groups: Dict[str, List[GgufModelSpec]] = {}
    for item in GGUF_MODELS:
        groups.setdefault(item.model_group, []).append(item)
    MODEL_GROUPS = {key: tuple(items) for key, items in groups.items()}


def reload_catalog() -> None:
    """Rebuild dynamic catalog models from current audio.cpp specs."""
    _MODELS[:] = list(_BASE_MODELS)
    _load_catalog_models()
    _rebuild_registry_views()


_load_catalog_models()

GGUF_MODELS: Tuple[GgufModelSpec, ...] = ()
GGUF_REGISTRY: Dict[str, GgufModelSpec] = {}
TTS_MODELS: Tuple[GgufModelSpec, ...] = ()
ALIGNER_MODELS: Tuple[GgufModelSpec, ...] = ()
ENGINE_IDS: Tuple[str, ...] = ()
MODEL_GROUPS: Dict[str, Tuple[GgufModelSpec, ...]] = {}
_rebuild_registry_views()

def get_model(model_id: str) -> Optional[GgufModelSpec]:
    """Return a registry entry by variant id."""
    key = str(model_id or "").strip()
    if not key:
        return None
    return GGUF_REGISTRY.get(key)


def get_model_by_engine(engine_id: str) -> Tuple[GgufModelSpec, ...]:
    """Return all registry specs belonging to one engine id (incl. aligner)."""
    target = str(engine_id or "").strip().lower()
    return tuple(spec for spec in GGUF_MODELS if spec.engine_id == target)


def default_model_for_engine(engine_id: str) -> Optional[GgufModelSpec]:
    specs = get_model_by_engine(engine_id)
    for spec in specs:
        if spec.is_default:
            return spec
    return specs[0] if specs else None


def aligner_model(quant: str = "") -> GgufModelSpec:
    target = str(quant or "").strip().lower()
    for spec in ALIGNER_MODELS:
        if not target:
            if spec.is_default:
                return spec
        elif target in {spec.quant.lower(), spec.id.lower()}:
            return spec
    return ALIGNER_MODELS[0]


def list_models(
    *,
    engine_id: str = "",
    include_aligner: bool = True,
) -> List[GgufModelSpec]:
    target = str(engine_id or "").strip().lower()
    result: List[GgufModelSpec] = []
    for spec in GGUF_MODELS:
        if not include_aligner and spec.is_aligner:
            continue
        if target and spec.engine_id != target:
            continue
        result.append(spec)
    return result


def model_group(id_or_group: str) -> Tuple[GgufModelSpec, ...]:
    spec = get_model(id_or_group)
    group = spec.model_group if spec is not None else str(id_or_group or "")
    return tuple(MODEL_GROUPS.get(group, ()))


def available_quants(id_or_group: str) -> List[GgufQuant]:
    """Return selectable quantizations for a model group."""
    specs = model_group(id_or_group)
    quants: List[GgufQuant] = []
    seen: set[str] = set()
    for spec in specs:
        quant = GgufQuant(
            id=spec.quant,
            label=spec.quant_label or spec.quant,
            filename=spec.filename,
            size_bytes=spec.size_bytes,
            is_default=spec.is_default,
            notes=spec.quality_notes,
        )
        if quant.id in seen:
            continue
        seen.add(quant.id)
        quants.append(quant)
    if specs:
        for extra in specs[0].extra_quants:
            if extra.id not in seen:
                seen.add(extra.id)
                quants.append(extra)
    return quants


def resolve_quant_variant(id_or_group: str, quant: str) -> Optional[GgufModelSpec]:
    """Return the spec for ``quant`` within the model group, if one exists."""
    target = str(quant or "").strip().lower()
    if not target:
        spec = get_model(id_or_group)
        return spec
    for spec in model_group(id_or_group):
        if target in {
            spec.quant.lower(),
            spec.quant.lower().replace("_", ""),
            spec.quant_label.lower(),
            spec.id.lower(),
        }:
            return spec
    # Dynamic-quant fallback: reuse the base spec with the requested filename
    # only when the model group declares such an extra quant.
    base = get_model(id_or_group) or (model_group(id_or_group)[0] if model_group(id_or_group) else None)
    if base is None:
        return None
    for extra in base.extra_quants:
        if target in {extra.id.lower(), extra.id.lower().replace("_", "")}:
            return replace(
                base,
                id=f"{base.model_group}-{extra.id.lower().replace('_', '')}",
                name=f"{base.name.split(' (')[0]} ({extra.label})",
                filename=extra.filename,
                quant=extra.id,
                quant_label=extra.label,
                size_bytes=extra.size_bytes or base.size_bytes,
                is_default=False,
            )
    return None


def recommend_quant_variant(id_or_group: str, vram_gb: float) -> Optional[GgufModelSpec]:
    """Recommend a smaller quant when available VRAM is limited."""
    specs = model_group(id_or_group)
    if not specs:
        return None
    if not vram_gb or vram_gb <= 0:
        return get_model(id_or_group) or specs[0]
    affordable = [spec for spec in specs if (spec.min_vram_gb or 0) <= vram_gb + 0.25]
    if not affordable:
        return min(specs, key=lambda spec: spec.size_bytes)
    # Prefer the highest-quality affordable quantization for the group.
    ranking = ("bf16", "f16", "f32", "q8_0", "q6_k", "q4_k", "q4_0")
    def _score(spec: GgufModelSpec) -> Tuple[int, int]:
        quant = spec.quant.lower()
        try:
            quality = ranking.index(quant)
        except ValueError:
            quality = len(ranking)
        return (quality, -int(spec.size_bytes))
    return sorted(affordable, key=_score)[0]


_QUANT_RE = re.compile(
    r"(?i)(bf16|f16|f32|fp16|fp32|orig|native|q[0-9]_[0-9k]|q[0-9]k|q[0-9]_0|tq[0-9]_[0-9])"
)


def parse_quant_from_filename(filename: str) -> str:
    stem = Path(str(filename or "")).stem
    match = _QUANT_RE.search(stem)
    if match is None:
        return ""
    token = match.group(1)
    upper = token.upper()
    if upper in {"ORIG", "NATIVE"}:
        return "ORIG"
    if upper in {"FP16"}:
        return "F16"
    if upper in {"FP32"}:
        return "F32"
    return upper


def sample_rate_for_engine(engine_id: str, variant_id: str = "") -> int:
    """Return the native sample rate declared for an engine or variant."""
    target = str(engine_id or "").strip().lower()
    if variant_id:
        spec = get_model(variant_id)
        if spec is not None and spec.sample_rate:
            return int(spec.sample_rate)
    if target == "qwen3_forced_aligner":
        return int(aligner_model().sample_rate or 16000)
    spec = default_model_for_engine(target)
    if spec is not None and spec.sample_rate:
        return int(spec.sample_rate)
    return 24000


def spec_for_path(path: Any, engine_id: str = "") -> Optional[GgufModelSpec]:
    """Match a local GGUF path or directory to a registry variant."""
    raw = str(path or "").strip()
    if not raw:
        return None
    text = raw.replace("\\", "/").lower()
    target_engine = str(engine_id or "").strip().lower()
    candidates = list(GGUF_MODELS)
    if target_engine:
        narrowed = [spec for spec in candidates if spec.engine_id == target_engine]
        if narrowed:
            candidates = narrowed
    for spec in candidates:
        filename = Path(spec.filename).name.lower()
        if filename and (text.endswith(filename) or filename in text):
            return spec
    # Match a variant id directory component.
    for spec in candidates:
        if f"/{spec.id.lower()}/" in text or text.endswith(f"/{spec.id.lower()}"):
            return spec
    return None


def qwen3_specs() -> Tuple[GgufModelSpec, ...]:
    return get_model_by_engine("qwen3_tts")


def specs_by_repo() -> Dict[str, Tuple[GgufModelSpec, ...]]:
    result: Dict[str, List[GgufModelSpec]] = {}
    for spec in GGUF_MODELS:
        result.setdefault(spec.repo_id, []).append(spec)
    return {repo: tuple(items) for repo, items in result.items()}


__all__ = [
    "ALIGNER_MODELS",
    "ALIGNER_VARIANT_ID",
    "AUDIO8_LANGUAGES",
    "BREEZE_LANGUAGES",
    "CHATTERBOX_MULTILINGUAL_LANGUAGES",
    "COSYVOICE_LANGUAGES",
    "DOTS_LANGUAGES",
    "ENGINE_IDS",
    "GGUF_MODELS",
    "GGUF_REGISTRY",
    "INDEX_TTS_LANGUAGES",
    "KOKORO_LANGUAGES",
    "KOKORO_VOICES",
    "MODEL_GROUPS",
    "MOSS_TTS_NANO_LANGUAGES",
    "OMNIVOICE_LANGUAGES",
    "QWEN_LANGUAGES",
    "QWEN_VOICES",
    "SUPERTONIC_LANGUAGES",
    "SUPERTONIC_VOICES",
    "TTS_MODELS",
    "VOXCPM_LANGUAGES",
    "GgufModelSpec",
    "GgufQuant",
    "aligner_model",
    "available_quants",
    "default_model_for_engine",
    "get_model",
    "get_model_by_engine",
    "list_models",
    "model_group",
    "parse_quant_from_filename",
    "qwen3_specs",
    "recommend_quant_variant",
    "reload_catalog",
    "resolve_quant_variant",
    "sample_rate_for_engine",
    "spec_for_path",
    "specs_by_repo",
]
