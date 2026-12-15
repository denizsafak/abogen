"""UI-agnostic offline model, optional runtime, and voice pre-download manager.

Replaces the PyQt ``PreDownloadWorker`` logic in ``abogen/pyqt/predownload_gui.py``
with a unified background service that checks local model caches (shared with
legacy PyQt), enforces disk-space and SHA-256 integrity checks, supports
resumable downloads with pause/cancel, installs optional engine runtimes on
explicit user request, and streams ``ModelDownloadEvent`` updates over :class:`EventBus`.
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import logging
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional

import httpx

from abogen.application.events import EventBus, ModelDownloadEvent
from abogen.domain.engine_manifest import (
    AUDIO8_LANGUAGES,
    BREEZE_LANGUAGES,
    CHATTERBOX_MULTILINGUAL_LANGUAGES,
    COSYVOICE_LANGUAGES,
    DOTS_LANGUAGES,
    INDEX_TTS_LANGUAGES,
    KOKORO_LANGUAGES,
    MOSS_TTS_NANO_LANGUAGES,
    OMNIVOICE_LANGUAGES,
    QWEN_LANGUAGES,
    SUPERTONIC_LANGUAGES,
    VOXCPM_LANGUAGES,
)
from abogen.domain.path_utils import is_path_within
from abogen.domain.model_paths import (
    KOKORO_REPO_ID,
    KOKORO_REPO_REVISION,
    find_cached_hf_file,
    find_cached_supertonic_dir,
    format_size_bytes,
    iter_hf_hub_cache_dirs,
    resolve_active_model_folder,
    resolve_hf_hub_cache,
    resolve_supertonic_cache_dir,
)
from abogen.domain.normalization.spacy_utils import SPACY_MODELS
from abogen.tts_plugin.utils import get_voices

_log = logging.getLogger("abogen.runtime")

KOKORO_MODEL_FILES = ("kokoro-v1_0.pth", "config.json")


def kokoro_voice_filename(voice: str) -> str:
    """Return the Hugging Face cache filename for one Kokoro voice."""
    return f"voices/{voice}.pt"


def kokoro_file_category(filename: str) -> str:
    """Return the progress category for one Kokoro model file."""
    return "config" if filename == "config.json" else "model"


@dataclass(frozen=True)
class DownloadItem:
    """One item in a resumable per-file download batch."""

    category: str
    label: str
    identifier: str
    index: int
    total: int

    @property
    def completed_progress(self) -> float:
        return self.index / self.total if self.total > 0 else 1.0

    @property
    def starting_progress(self) -> float:
        if self.total <= 0:
            return 0.0
        return (self.index - 1) / self.total


def kokoro_voice_download_items(voices: Iterable[str]) -> List[DownloadItem]:
    """Build the download list for a set of Kokoro voice ids."""
    values = list(voices)
    total = max(1, len(values))
    return [
        DownloadItem(
            category="voice",
            label=voice,
            identifier=kokoro_voice_filename(voice),
            index=idx,
            total=total,
        )
        for idx, voice in enumerate(values, start=1)
    ]


def kokoro_model_download_items(
    files: Iterable[str] = KOKORO_MODEL_FILES,
) -> List[DownloadItem]:
    """Build the download list for the Kokoro model files."""
    values = list(files)
    total = max(1, len(values))
    return [
        DownloadItem(
            category=kokoro_file_category(filename),
            label=filename,
            identifier=filename,
            index=idx,
            total=total,
        )
        for idx, filename in enumerate(values, start=1)
    ]


def spacy_model_download_items(models: Iterable[str]) -> List[DownloadItem]:
    """Build the download list for spaCy language model packages."""
    values = list(models)
    total = max(1, len(values))
    return [
        DownloadItem(
            category="spacy",
            label=name,
            identifier=name,
            index=idx,
            total=total,
        )
        for idx, name in enumerate(values, start=1)
    ]


def format_download_message(
    item: DownloadItem,
    status: str,
    detail: str = "",
) -> str:
    """Return the default progress message for one download item."""
    if status == "installed":
        if item.category == "voice":
            return f"{item.index}/{item.total}: {item.label} already present"
        if item.category == "spacy":
            return f"{item.index}/{item.total}: {item.label} already installed"
        return f"{item.label} already present"
    if status == "downloading":
        if item.category in {"voice", "spacy"}:
            return f"{item.index}/{item.total}: downloading {item.label}..."
        return f"Downloading {item.label}..."
    if status == "downloaded":
        return f"{item.label} downloaded"
    if status == "warning":
        return f"Could not download {item.label}: {detail}"
    return item.label


def run_download_items(
    items: Iterable[DownloadItem],
    *,
    is_cached: Callable[[DownloadItem], bool],
    download: Callable[[DownloadItem], None],
    report: Callable[[str, str, str, Optional[float]], None],
    is_cancelled: Callable[[], bool],
    format_message: Callable[[DownloadItem, str, str], str] = format_download_message,
    precheck: Optional[Callable[[DownloadItem], Optional[str]]] = None,
) -> bool:
    """Run one cached-download loop and report progress for every item.

    Returns True when every item was already cached or downloaded, False when
    cancelled or when any item failed. Cancellation is checked before each
    item so a pending download never starts after the flag is set.
    """
    ok = True
    for item in items:
        if is_cancelled():
            return False
        if is_cached(item):
            report(
                item.category,
                "installed",
                format_message(item, "installed", ""),
                item.completed_progress,
            )
            continue
        if precheck is not None:
            problem = precheck(item)
            if problem:
                report(
                    item.category,
                    "warning",
                    problem,
                    item.completed_progress,
                )
                ok = False
                continue
        report(
            item.category,
            "downloading",
            format_message(item, "downloading", ""),
            item.starting_progress,
        )
        try:
            download(item)
        except Exception as exc:
            report(
                item.category,
                "warning",
                format_message(item, "warning", str(exc)),
                item.completed_progress,
            )
            ok = False
            continue
        report(
            item.category,
            "downloaded",
            format_message(item, "downloaded", ""),
            item.completed_progress,
        )
    return ok


@dataclass(frozen=True)
class ModelItemStatus:
    id: str
    category: str
    label: str
    installed: bool


@dataclass(frozen=True)
class ModelsStatusSummary:
    kokoro_model: List[ModelItemStatus]
    kokoro_voices: List[ModelItemStatus]
    spacy_models: List[ModelItemStatus]

    @property
    def all_installed(self) -> bool:
        return all(
            item.installed
            for item in (*self.kokoro_model, *self.kokoro_voices, *self.spacy_models)
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "all_installed": self.all_installed,
            "kokoro_model": [asdict(item) for item in self.kokoro_model],
            "kokoro_voices": [asdict(item) for item in self.kokoro_voices],
            "spacy_models": [asdict(item) for item in self.spacy_models],
        }


@dataclass(frozen=True)
class ModelCatalogSpec:
    """Static definition for a downloadable engine model in the shared catalog."""

    id: str
    engine_id: str
    name: str
    repo_id: str
    size_bytes: int
    languages: tuple[str, ...]
    license_name: str
    license_url: str
    requires_license_acceptance: bool
    acceptance_key: str
    quality_notes: str
    supports_cloning: bool = False
    install_extra: str = ""
    pip_packages: tuple[str, ...] = ()
    check_module: str = ""
    files: tuple[str, ...] = ()
    revision: Optional[str] = None
    is_core: bool = False
    is_default: bool = True


MODEL_CATALOG_SPECS: tuple[ModelCatalogSpec, ...] = (
    ModelCatalogSpec(
        id="kokoro-82m",
        engine_id="kokoro",
        name="Kokoro 82M + Voice Pack",
        repo_id=KOKORO_REPO_ID,
        revision=KOKORO_REPO_REVISION,
        size_bytes=420_000_000,
        languages=KOKORO_LANGUAGES,
        license_name="Apache-2.0",
        license_url="https://huggingface.co/hexgrad/Kokoro-82M",
        requires_license_acceptance=False,
        acceptance_key="kokoro:apache-2.0",
        quality_notes="Fast, natural 82M narration on CPU or GPU with voice mixing and 54 voices.",
        files=("kokoro-v1_0.pth", "config.json"),
        is_core=False,
    ),
    ModelCatalogSpec(
        id="supertonic-3",
        engine_id="supertonic",
        name="Supertonic 3 ONNX",
        repo_id="supertone-oss-archive/supertonic-3",
        size_bytes=410 * 1024 * 1024,
        languages=SUPERTONIC_LANGUAGES,
        license_name="BigScience OpenRAIL-M / MIT (SDK)",
        license_url="https://huggingface.co/supertone-oss-archive/supertonic-3/raw/main/LICENSE",
        requires_license_acceptance=True,
        acceptance_key="supertonic:openrail-m-2022-08-18",
        quality_notes="44.1 kHz multilingual ONNX engine; crisp on CPU and GPU.",
        is_core=False,
    ),
    ModelCatalogSpec(
        id="pocket-tts-b6369a24",
        engine_id="pocket_tts",
        name="Pocket TTS 100M (Kyutai)",
        repo_id="kyutai/pocket-tts",
        revision="39592ff23c9ef80098bb74895d104c26275fe2c9",
        size_bytes=420 * 1024 * 1024,
        languages=("en",),
        license_name="MIT (code) / CC-BY-4.0 (weights) + AUP",
        license_url="https://huggingface.co/kyutai/pocket-tts",
        requires_license_acceptance=True,
        acceptance_key="pocket_tts:cc-by-4.0-aup-2026",
        quality_notes="6x+ real-time on CPU with zero-shot cloning (requires HF login for gated cloning weights).",
        supports_cloning=True,
        install_extra="pocket",
        pip_packages=("pocket-tts>=1.0.3", "torch>=2.5.0"),
        check_module="pocket_tts",
        files=("tts_b6369a24.safetensors",),
    ),
    ModelCatalogSpec(
        id="kitten-tts-mini-0.8",
        engine_id="kitten_tts",
        name="KittenTTS Mini 0.8",
        repo_id="KittenML/kitten-tts-mini-0.8",
        size_bytes=85_000_000,
        languages=("en",),
        license_name="Apache-2.0",
        license_url="https://github.com/KittenML/KittenTTS",
        requires_license_acceptance=False,
        acceptance_key="kitten_tts:apache-2.0",
        quality_notes="Ultra-compact ~80 MB CPU-first ONNX model with 8 built-in voices.",
        install_extra="kitten",
        pip_packages=("kittenml==0.9.9",),
        check_module="kittenml",
    ),
    ModelCatalogSpec(
        id="kitten-tts-micro-0.8",
        engine_id="kitten_tts",
        name="KittenTTS Micro 0.8 (40 MB)",
        repo_id="KittenML/kitten-tts-micro-0.8",
        size_bytes=42_000_000,
        languages=("en",),
        license_name="Apache-2.0",
        license_url="https://github.com/KittenML/KittenTTS",
        requires_license_acceptance=False,
        acceptance_key="kitten_tts:apache-2.0",
        quality_notes="Lightweight ~40 MB ONNX variant with lower CPU load.",
        install_extra="kitten",
        pip_packages=("kittenml==0.9.9",),
        check_module="kittenml",
        is_default=False,
    ),
    ModelCatalogSpec(
        id="kitten-tts-nano-0.8",
        engine_id="kitten_tts",
        name="KittenTTS Nano 0.8 (16 MB)",
        repo_id="KittenML/kitten-tts-nano-0.8",
        size_bytes=16_000_000,
        languages=("en",),
        license_name="Apache-2.0",
        license_url="https://github.com/KittenML/KittenTTS",
        requires_license_acceptance=False,
        acceptance_key="kitten_tts:apache-2.0",
        quality_notes="Smallest ~16 MB ONNX variant for ultra-low memory devices.",
        install_extra="kitten",
        pip_packages=("kittenml==0.9.9",),
        check_module="kittenml",
        is_default=False,
    ),
    ModelCatalogSpec(
        id="chatterbox-turbo",
        engine_id="chatterbox",
        name="Chatterbox Turbo 350M",
        repo_id="ResembleAI/chatterbox-turbo",
        size_bytes=4_100_000_000,
        languages=("en",),
        license_name="MIT (PerTh watermarked)",
        license_url="https://github.com/resemble-ai/chatterbox",
        requires_license_acceptance=False,
        acceptance_key="",
        quality_notes="Fast GPU narration with paralinguistic tags and voice cloning. Embeds PerTh watermark.",
        supports_cloning=True,
        install_extra="chatterbox",
        pip_packages=("chatterbox-tts>=0.1.6", "torch>=2.5.0", "librosa>=0.11.0"),
        check_module="chatterbox",
    ),
    ModelCatalogSpec(
        id="chatterbox-multilingual",
        engine_id="chatterbox",
        name="Chatterbox Multilingual (23 Languages)",
        repo_id="ResembleAI/chatterbox",
        size_bytes=5_500_000_000,
        languages=CHATTERBOX_MULTILINGUAL_LANGUAGES,
        license_name="MIT (PerTh watermarked)",
        license_url="https://github.com/resemble-ai/chatterbox",
        requires_license_acceptance=False,
        acceptance_key="",
        quality_notes="23-language Chatterbox checkpoint with zero-shot voice cloning. Embeds PerTh watermark.",
        supports_cloning=True,
        install_extra="chatterbox",
        pip_packages=("chatterbox-tts>=0.1.6", "torch>=2.5.0", "librosa>=0.11.0"),
        check_module="chatterbox",
        is_default=False,
    ),
    ModelCatalogSpec(
        id="chatterbox-original",
        engine_id="chatterbox",
        name="Chatterbox Original 500M",
        repo_id="ResembleAI/chatterbox",
        size_bytes=4_200_000_000,
        languages=("en",),
        license_name="MIT (PerTh watermarked)",
        license_url="https://github.com/resemble-ai/chatterbox",
        requires_license_acceptance=False,
        acceptance_key="",
        quality_notes="Full 500M English Chatterbox checkpoint with CFG & exaggeration controls.",
        supports_cloning=True,
        install_extra="chatterbox",
        pip_packages=("chatterbox-tts>=0.1.6", "torch>=2.5.0", "librosa>=0.11.0"),
        check_module="chatterbox",
        is_default=False,
    ),
    ModelCatalogSpec(
        id="qwen3-tts-1.7b-customvoice",
        engine_id="qwen3_tts",
        name="Qwen3-TTS Preset Voices (1.7B)",
        repo_id="Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice",
        size_bytes=4_600_000_000,
        languages=QWEN_LANGUAGES,
        license_name="Apache-2.0",
        license_url="https://github.com/QwenLM/Qwen3-TTS",
        requires_license_acceptance=False,
        acceptance_key="qwen3_tts:apache-2.0",
        quality_notes="10-language expressive 1.7B model with style instructions; 8 GB+ GPU VRAM recommended.",
        supports_cloning=True,
        install_extra="qwen3",
        pip_packages=("qwen-tts>=0.1.1", "torch>=2.5.0", "transformers>=4.51.0"),
        check_module="qwen_tts",
    ),
    ModelCatalogSpec(
        id="qwen3-tts-1.7b-voicedesign",
        engine_id="qwen3_tts",
        name="Qwen3-TTS Voice Design (1.7B)",
        repo_id="Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign",
        size_bytes=4_600_000_000,
        languages=QWEN_LANGUAGES,
        license_name="Apache-2.0",
        license_url="https://github.com/QwenLM/Qwen3-TTS",
        requires_license_acceptance=False,
        acceptance_key="qwen3_tts:apache-2.0",
        quality_notes="Dedicated 1.7B checkpoint specialized for free-text Voice Design prompts.",
        supports_cloning=True,
        install_extra="qwen3",
        pip_packages=("qwen-tts>=0.1.1", "torch>=2.5.0", "transformers>=4.51.0"),
        check_module="qwen_tts",
        is_default=False,
    ),
    ModelCatalogSpec(
        id="qwen3-tts-1.7b-base",
        engine_id="qwen3_tts",
        name="Qwen3-TTS Voice Cloning (1.7B)",
        repo_id="Qwen/Qwen3-TTS-12Hz-1.7B-Base",
        size_bytes=4_600_000_000,
        languages=QWEN_LANGUAGES,
        license_name="Apache-2.0",
        license_url="https://github.com/QwenLM/Qwen3-TTS",
        requires_license_acceptance=False,
        acceptance_key="qwen3_tts:apache-2.0",
        quality_notes="Base 1.7B checkpoint focused on reference audio cloning without fixed speakers.",
        supports_cloning=True,
        install_extra="qwen3",
        pip_packages=("qwen-tts>=0.1.1", "torch>=2.5.0", "transformers>=4.51.0"),
        check_module="qwen_tts",
        is_default=False,
    ),
    ModelCatalogSpec(
        id="voxcpm-2-q8",
        engine_id="voxcpm",
        name="VoxCPM 2 Q8_0 (Recommended)",
        repo_id="NANI-Nithin/VoxCPM2-GGUF",
        revision="1f197fa3a609b133b214c58acc9b68bc3e01df08",
        size_bytes=2_955_002_464,
        languages=VOXCPM_LANGUAGES,
        license_name="Apache-2.0",
        license_url="https://github.com/OpenBMB/VoxCPM",
        requires_license_acceptance=False,
        acceptance_key="voxcpm:apache-2.0",
        quality_notes="Balanced 8-bit GGUF for 4-6 GB+ GPUs (Vulkan/Metal) or CPU; 30-language 48 kHz cloning and voice design.",
        supports_cloning=True,
        files=("voxcpm2-Q8_0.gguf",),
    ),
    ModelCatalogSpec(
        id="voxcpm-2-q4",
        engine_id="voxcpm",
        name="VoxCPM 2 Q4_K (Compact)",
        repo_id="NANI-Nithin/VoxCPM2-GGUF",
        revision="1f197fa3a609b133b214c58acc9b68bc3e01df08",
        size_bytes=1_885_604_448,
        languages=VOXCPM_LANGUAGES,
        license_name="Apache-2.0",
        license_url="https://github.com/OpenBMB/VoxCPM",
        requires_license_acceptance=False,
        acceptance_key="voxcpm:apache-2.0",
        quality_notes="Compact 4-bit GGUF for 4 GB GPUs and lower-memory systems.",
        supports_cloning=True,
        files=("voxcpm2-Q4_K.gguf",),
        is_default=False,
    ),
    ModelCatalogSpec(
        id="voxcpm-2-bf16",
        engine_id="voxcpm",
        name="VoxCPM 2 BF16 (Full precision)",
        repo_id="NANI-Nithin/VoxCPM2-GGUF",
        revision="1f197fa3a609b133b214c58acc9b68bc3e01df08",
        size_bytes=4_772_290_272,
        languages=VOXCPM_LANGUAGES,
        license_name="Apache-2.0",
        license_url="https://github.com/OpenBMB/VoxCPM",
        requires_license_acceptance=False,
        acceptance_key="voxcpm:apache-2.0",
        quality_notes="Full-precision BF16 GGUF for 6-8 GB+ GPUs or Apple Silicon.",
        supports_cloning=True,
        files=("voxcpm2-BF16.gguf",),
        is_default=False,
    ),
    ModelCatalogSpec(
        id="audio8-tts-0.6b",
        engine_id="audio8_tts",
        name="Audio8 TTS 0.6B",
        repo_id="Edge0/Audio8-TTS-Preview-0.6b",
        size_bytes=2_600_000_000,
        languages=AUDIO8_LANGUAGES,
        license_name="Apache-2.0",
        license_url="https://github.com/Edge0-AI/Audio8_TTS",
        requires_license_acceptance=False,
        acceptance_key="audio8_tts:apache-2.0",
        quality_notes="44.1 kHz multilingual cloning; requires an exact reference transcript.",
        supports_cloning=True,
        install_extra="audio8",
        pip_packages=(
            "git+https://github.com/Edge0-AI/Audio8_TTS.git",
            "torch>=2.5.0",
            "transformers>=4.57.0",
        ),
        check_module="audio8_tts",
    ),
    ModelCatalogSpec(
        id="dots-tts-soar",
        engine_id="dots_tts",
        name="Dot.TTS Soar (48 kHz)",
        repo_id="dots-studio/dots.tts-soar",
        size_bytes=5_200_000_000,
        languages=DOTS_LANGUAGES,
        license_name="Apache-2.0",
        license_url="https://github.com/studio-dots-ai/dots.tts",
        requires_license_acceptance=False,
        acceptance_key="dots_tts:apache-2.0",
        quality_notes="2B 48 kHz voice-cloning engine; 10-12 GB CUDA VRAM recommended.",
        supports_cloning=True,
        install_extra="dots",
        pip_packages=("git+https://github.com/studio-dots-ai/dots.tts.git", "torch>=2.5.0"),
        check_module="dots_tts",
    ),
    ModelCatalogSpec(
        id="indextts-2.5",
        engine_id="index_tts",
        name="IndexTTS 2.5",
        repo_id="IndexTeam/IndexTTS-2.5",
        size_bytes=5_500_000_000,
        languages=INDEX_TTS_LANGUAGES,
        license_name="Bilibili Model Use License Agreement",
        license_url="https://github.com/index-tts/index-tts/blob/main/LICENSE",
        requires_license_acceptance=True,
        acceptance_key="index_tts:bilibili-model-use-license",
        quality_notes="Multilingual zero-shot cloning with emotion guidance; 8-12 GB CUDA VRAM recommended.",
        supports_cloning=True,
        install_extra="indextts",
        pip_packages=(
            "git+https://github.com/index-tts/index-tts.git@indextts-2.5",
            "torch>=2.5.0",
        ),
        check_module="indextts",
    ),
    ModelCatalogSpec(
        id="breeze-tts-2-q8",
        engine_id="breeze_tts_2",
        name="Breeze-TTS-2 Q8_0 (Recommended)",
        repo_id="audio-cpp/audio.cpp-gguf",
        revision="dc6fecccc2b0c6bdda0a8b2f38fa61394fee0b9c",
        size_bytes=5_079_668_352,
        languages=BREEZE_LANGUAGES,
        license_name="BreezeBlue Research & Non-Commercial License v1.1",
        license_url="https://huggingface.co/BreezeBlue/breeze-tts-2",
        requires_license_acceptance=True,
        acceptance_key="breeze_tts_2:non-commercial-v1.1",
        quality_notes="Balanced 8-bit GGUF for 6 GB+ GPUs (Vulkan/Metal) or CPU; non-commercial weights.",
        supports_cloning=True,
        files=("Breeze-TTS-2-GGUF/breeze-tts-2-q8_0.gguf",),
    ),
    ModelCatalogSpec(
        id="breeze-tts-2-q4",
        engine_id="breeze_tts_2",
        name="Breeze-TTS-2 Q4_K (Compact)",
        repo_id="Raxdiam/Breeze-TTS-2-GGUF",
        revision=None,
        size_bytes=4_313_648_736,
        languages=BREEZE_LANGUAGES,
        license_name="BreezeBlue Research & Non-Commercial License v1.1",
        license_url="https://huggingface.co/BreezeBlue/breeze-tts-2",
        requires_license_acceptance=True,
        acceptance_key="breeze_tts_2:non-commercial-v1.1",
        quality_notes="Compact 4-bit GGUF for tighter 6 GB GPUs and lower memory; non-commercial weights.",
        supports_cloning=True,
        files=("breeze-tts-2-q4_k.gguf",),
        is_default=False,
    ),
    ModelCatalogSpec(
        id="breeze-tts-2-bf16",
        engine_id="breeze_tts_2",
        name="Breeze-TTS-2 BF16 (Full precision)",
        repo_id="audio-cpp/audio.cpp-gguf",
        revision="dc6fecccc2b0c6bdda0a8b2f38fa61394fee0b9c",
        size_bytes=7_342_916_800,
        languages=BREEZE_LANGUAGES,
        license_name="BreezeBlue Research & Non-Commercial License v1.1",
        license_url="https://huggingface.co/BreezeBlue/breeze-tts-2",
        requires_license_acceptance=True,
        acceptance_key="breeze_tts_2:non-commercial-v1.1",
        quality_notes="Full-precision BF16 GGUF for 8 GB+ GPUs or Apple Silicon; non-commercial weights.",
        supports_cloning=True,
        files=("Breeze-TTS-2-GGUF/breeze-tts-2-bf16.gguf",),
        is_default=False,
    ),
    ModelCatalogSpec(
        id="omnivoice-0.6b",
        engine_id="omnivoice",
        name="OmniVoice 0.6B (CC-BY-NC)",
        repo_id="k2-fsa/OmniVoice",
        size_bytes=3_510_000_000,
        languages=OMNIVOICE_LANGUAGES,
        license_name="Apache-2.0 (code) / CC-BY-NC-4.0 (weights)",
        license_url="https://huggingface.co/k2-fsa/OmniVoice",
        requires_license_acceptance=True,
        acceptance_key="omnivoice:cc-by-nc-4.0-2026",
        quality_notes="Personal/non-commercial 600+ language zero-shot cloning & voice design (CC-BY-NC weights).",
        supports_cloning=True,
        install_extra="omnivoice",
        pip_packages=("omnivoice==0.2.1", "torch>=2.5.0"),
        check_module="omnivoice",
    ),
    ModelCatalogSpec(
        id="cosyvoice3-0.5b",
        engine_id="cosyvoice",
        name="CosyVoice 3 0.5B",
        repo_id="FunAudioLLM/Fun-CosyVoice3-0.5B-2512",
        size_bytes=5_500_000_000,
        languages=COSYVOICE_LANGUAGES,
        license_name="Apache-2.0",
        license_url="https://github.com/FunAudioLLM/CosyVoice",
        requires_license_acceptance=False,
        acceptance_key="cosyvoice:apache-2.0",
        quality_notes="Preset multilingual voices and short-sample cloning; ~6 GB CUDA VRAM recommended.",
        supports_cloning=True,
        install_extra="cosyvoice",
        check_module="cosyvoice.cli.cosyvoice",
    ),
    ModelCatalogSpec(
        id="moss-tts-nano-100m",
        engine_id="moss_tts_nano",
        name="MOSS-TTS-Nano 100M",
        repo_id="OpenMOSS-Team/MOSS-TTS-Nano-100M",
        size_bytes=420_000_000,
        languages=MOSS_TTS_NANO_LANGUAGES,
        license_name="Apache-2.0",
        license_url="https://github.com/OpenMOSS/MOSS-TTS-Nano",
        requires_license_acceptance=False,
        acceptance_key="moss_tts_nano:apache-2.0",
        quality_notes="Compact multilingual model with preset voices and zero-shot cloning.",
        supports_cloning=True,
        install_extra="moss_tts_nano",
        check_module="moss_tts_nano_runtime",
    ),
)

#: Strictly allowlisted optional engine IDs -> pip packages for user-triggered installs.
ENGINE_INSTALL_PACKAGES: Dict[str, tuple[str, ...]] = {
    spec.engine_id: spec.pip_packages
    for spec in MODEL_CATALOG_SPECS
    if not spec.is_core and spec.pip_packages
}


def get_engine_base_spec(engine_id: str) -> Optional[ModelCatalogSpec]:
    """Return the primary/default :class:`ModelCatalogSpec` for ``engine_id``."""
    target = (engine_id or "").strip().lower()
    fallback: Optional[ModelCatalogSpec] = None
    for spec in MODEL_CATALOG_SPECS:
        if spec.engine_id == target:
            if spec.is_default:
                return spec
            if fallback is None:
                fallback = spec
    return fallback


def all_catalog_specs() -> List[ModelCatalogSpec]:
    """Return the built-in catalogue variants."""
    return list(MODEL_CATALOG_SPECS)


def resolve_model_target(
    engine_id: str,
    model_id: Optional[str],
) -> tuple[Optional[str], Optional[Path]]:
    """Resolve an active catalog ID / repo ID / local path into ``(model_arg, model_path)``."""
    raw = (model_id or "").strip()
    if not raw:
        return None, None
    eid = (engine_id or "").strip().lower()
    spec: Optional[ModelCatalogSpec] = None
    for candidate in all_catalog_specs():
        if candidate.id == raw:
            spec = candidate
            break
    if spec is None:
        p = Path(raw).expanduser()
        if p.exists():
            resolved = p.resolve()
            return str(resolved), resolved
        return raw, None
    if eid == "chatterbox" and spec.id in {
        "chatterbox-turbo",
        "chatterbox-multilingual",
        "chatterbox-original",
    }:
        return spec.id, None
    if eid in {"breeze_tts_2", "voxcpm"} and spec.files:
        return f"{spec.repo_id}::{spec.files[0]}", None
    return spec.repo_id or raw, None


def filter_install_packages(
    packages: Iterable[str],
    *,
    torch_installed: Optional[bool] = None,
) -> tuple[str, ...]:
    """Skip redundant ``torch`` specifiers when PyTorch is already installed.

    Preserves the user's existing CUDA/ROCm/MPS/CPU PyTorch wheel and avoids
    re-downloading multi-gigabyte torch packages per optional engine.
    """
    pkg_tuple = tuple(str(p).strip() for p in packages if str(p).strip())
    has_torch = is_package_installed("torch") if torch_installed is None else bool(torch_installed)
    if not has_torch:
        return pkg_tuple
    filtered = tuple(
        pkg
        for pkg in pkg_tuple
        if not (pkg == "torch" or pkg.startswith(("torch>", "torch<", "torch=", "torch!", "torch~")))
    )
    return filtered or pkg_tuple


def resolve_installer_command(packages: Iterable[str]) -> List[str]:
    """Return a non-interactive package installer command targeting ``sys.executable``."""
    pkg_list = list(packages)
    if is_package_installed("pip"):
        return [sys.executable, "-m", "pip", "install", "--progress-bar", "off", *pkg_list]
    uv_bin = shutil.which("uv")
    if uv_bin:
        return [uv_bin, "pip", "install", "--python", sys.executable, *pkg_list]
    raise RuntimeError(
        "Neither pip nor uv is available in this Python environment to install optional packages."
    )


def check_disk_space(target_dir: Path, required_bytes: int, margin: float = 1.2) -> int:
    """Verify sufficient free disk space before downloading; returns free bytes."""
    probe = Path(target_dir).expanduser()
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    usage = shutil.disk_usage(probe)
    needed = int(max(0, required_bytes) * margin)
    if needed > 0 and usage.free < needed:
        raise OSError(
            f"Not enough disk space in {probe}: need ~{format_size_bytes(needed)}, "
            f"only {format_size_bytes(usage.free)} free."
        )
    return int(usage.free)


def verify_file_sha256(file_path: Path, expected_sha256: str) -> bool:
    """Verify a file's SHA-256 hex digest in streaming chunks."""
    digest = hashlib.sha256()
    with open(file_path, "rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest().lower() == expected_sha256.strip().lower()


def resumable_download_file(
    url: str,
    dest_path: Path,
    *,
    expected_sha256: Optional[str] = None,
    cancel_event: Optional[threading.Event] = None,
    progress_cb: Optional[Callable[[int, int], None]] = None,
    timeout: float = 60.0,
) -> bool:
    """Download ``url`` to ``dest_path`` with HTTP Range resume and SHA-256 verification.

    Returns True when completed, False when cancelled via ``cancel_event``.
    """
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    part_path = dest_path.with_suffix(dest_path.suffix + ".part")
    existing_bytes = part_path.stat().st_size if part_path.is_file() else 0
    headers: Dict[str, str] = {}
    if existing_bytes > 0:
        headers["Range"] = f"bytes={existing_bytes}-"

    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        with client.stream("GET", url, headers=headers) as resp:
            if resp.status_code == 416 and existing_bytes > 0:
                # Server says existing partial file is at or past end; restart cleanly.
                part_path.unlink(missing_ok=True)
                existing_bytes = 0
                resp.close()
                return resumable_download_file(
                    url,
                    dest_path,
                    expected_sha256=expected_sha256,
                    cancel_event=cancel_event,
                    progress_cb=progress_cb,
                    timeout=timeout,
                )
            resp.raise_for_status()
            resuming = resp.status_code == 206 and existing_bytes > 0
            mode = "ab" if resuming else "wb"
            written = existing_bytes if resuming else 0
            content_len = int(resp.headers.get("Content-Length") or 0)
            total_bytes = written + content_len if content_len > 0 else 0

            with open(part_path, mode) as out:
                for chunk in resp.iter_bytes(chunk_size=131_072):
                    if cancel_event is not None and cancel_event.is_set():
                        return False
                    out.write(chunk)
                    written += len(chunk)
                    if progress_cb is not None and total_bytes > 0:
                        progress_cb(written, total_bytes)

    if expected_sha256:
        if not verify_file_sha256(part_path, expected_sha256):
            part_path.unlink(missing_ok=True)
            raise ValueError(
                f"Integrity check failed for {dest_path.name}: SHA-256 mismatch."
            )

    part_path.replace(dest_path)
    return True


def is_package_installed(pkg_name: str) -> bool:
    try:
        return importlib.util.find_spec(pkg_name) is not None
    except Exception:
        return False


def unique_spacy_models() -> List[str]:
    return sorted(set(SPACY_MODELS.values()))


SPACY_MODEL_META: Dict[str, Dict[str, Any]] = {
    "en_core_web_sm": {"label": "English (en-US, en-GB)", "size_bytes": 12_800_000},
    "es_core_news_sm": {"label": "Spanish (es)", "size_bytes": 12_900_000},
    "fr_core_news_sm": {"label": "French (fr)", "size_bytes": 16_300_000},
    "it_core_news_sm": {"label": "Italian (it)", "size_bytes": 13_000_000},
    "pt_core_news_sm": {"label": "Portuguese (pt-BR)", "size_bytes": 13_500_000},
    "zh_core_web_sm": {"label": "Chinese (zh)", "size_bytes": 46_000_000},
    "ja_core_news_sm": {"label": "Japanese (ja)", "size_bytes": 13_000_000},
    "xx_sent_ud_sm": {"label": "Multilingual / Hindi (hi)", "size_bytes": 4_500_000},
}


class ModelManager:
    """Checks and downloads Kokoro, Supertonic, spaCy, and optional engine models."""

    def __init__(
        self,
        event_bus: EventBus,
        *,
        hf_cache_check: Optional[Callable[[str, str], Any]] = None,
        hf_download: Optional[Callable[[str, str], Any]] = None,
        spacy_installed_check: Optional[Callable[[str], bool]] = None,
        spacy_download: Optional[Callable[[str], Any]] = None,
        voices_provider: Optional[Callable[[], List[str]]] = None,
        package_installed_check: Optional[Callable[[str], bool]] = None,
        activity: Any = None,
        cache_ttl: float = 5.0,
    ) -> None:
        self._bus = event_bus
        self._hf_cache_check = hf_cache_check
        self._hf_download = hf_download
        self._spacy_installed_check = spacy_installed_check or is_package_installed
        self._spacy_download = spacy_download
        self._voices_provider = voices_provider or (lambda: list(get_voices("kokoro")))
        self._package_installed_check = package_installed_check or is_package_installed
        self._activity = activity
        self._lock = threading.RLock()
        self._downloading = False
        self._installing = False
        self._active_model_id: Optional[str] = None
        self._installing_engine_id: Optional[str] = None
        self._install_proc: Optional[subprocess.Popen[str]] = None
        self._cancel_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._install_thread: Optional[threading.Thread] = None
        self._cache_ttl = max(0.0, float(cache_ttl))
        self._cache_lock = threading.RLock()
        self._status_cache: Optional[tuple] = None
        self._catalog_cache: Optional[tuple] = None

    def set_activity(self, activity: Any) -> None:
        """Attach the shared activity registry used by model operations."""
        self._activity = activity

    def _invalidate_model_cache(self) -> None:
        with self._cache_lock:
            self._status_cache = None
            self._catalog_cache = None

    @property
    def is_downloading(self) -> bool:
        with self._lock:
            return self._downloading

    @property
    def is_installing(self) -> bool:
        with self._lock:
            return self._installing

    @property
    def active_model_id(self) -> Optional[str]:
        with self._lock:
            return self._active_model_id if (self._downloading or self._installing) else None

    @property
    def installing_engine_id(self) -> Optional[str]:
        with self._lock:
            return self._installing_engine_id if self._installing else None

    def _resolve_hf_helpers(self):
        if self._hf_cache_check is not None and self._hf_download is not None:
            return self._hf_cache_check, self._hf_download
        try:
            from huggingface_hub import hf_hub_download

            cache_fn = self._hf_cache_check or (
                lambda repo_id, filename: find_cached_hf_file(repo_id, filename) is not None
            )
            dl_fn = self._hf_download or (
                lambda repo_id, filename: hf_hub_download(
                    repo_id=repo_id,
                    filename=filename,
                    revision=KOKORO_REPO_REVISION if repo_id == KOKORO_REPO_ID else None,
                    cache_dir=str(resolve_hf_hub_cache()),
                )
            )
            return cache_fn, dl_fn
        except Exception:
            if self._hf_cache_check is not None:
                return self._hf_cache_check, self._hf_download
            return (lambda repo_id, filename: find_cached_hf_file(repo_id, filename) is not None), None

    def get_status(self, *, refresh: bool = False) -> ModelsStatusSummary:
        now = time.monotonic()
        if not refresh:
            with self._cache_lock:
                cached = self._status_cache
                if (
                    cached is not None
                    and now - cached[0] < self._cache_ttl
                ):
                    summary = cached[1]
                    return ModelsStatusSummary(
                        kokoro_model=list(summary.kokoro_model),
                        kokoro_voices=list(summary.kokoro_voices),
                        spacy_models=list(summary.spacy_models),
                    )
        cache_fn, _ = self._resolve_hf_helpers()

        def _hf_installed(filename: str) -> bool:
            if cache_fn is None:
                return False
            try:
                res = cache_fn(KOKORO_REPO_ID, filename)
                if isinstance(res, bool):
                    return res
                return isinstance(res, str) and bool(res)
            except Exception:
                return False

        kokoro_model = [
            ModelItemStatus(
                id=fname,
                category=kokoro_file_category(fname),
                label=fname,
                installed=_hf_installed(fname),
            )
            for fname in KOKORO_MODEL_FILES
        ]

        kokoro_voices = [
            ModelItemStatus(
                id=voice,
                category="voice",
                label=voice,
                installed=_hf_installed(kokoro_voice_filename(voice)),
            )
            for voice in self._voices_provider()
        ]

        spacy_models = [
            ModelItemStatus(
                id=model_name,
                category="spacy",
                label=model_name,
                installed=bool(self._spacy_installed_check(model_name)),
            )
            for model_name in unique_spacy_models()
        ]

        summary = ModelsStatusSummary(
            kokoro_model=kokoro_model,
            kokoro_voices=kokoro_voices,
            spacy_models=spacy_models,
        )
        with self._cache_lock:
            self._status_cache = (
                time.monotonic(),
                ModelsStatusSummary(
                    kokoro_model=list(summary.kokoro_model),
                    kokoro_voices=list(summary.kokoro_voices),
                    spacy_models=list(summary.spacy_models),
                ),
            )
        return summary

    def _is_repo_cached(self, spec: ModelCatalogSpec) -> bool:
        if spec.id == "kokoro-82m":
            status = self.get_status()
            return all(item.installed for item in status.kokoro_model) and (
                not status.kokoro_voices or all(item.installed for item in status.kokoro_voices)
            )
        if spec.id == "supertonic-3":
            return find_cached_supertonic_dir() is not None
        if spec.files:
            return all(
                find_cached_hf_file(spec.repo_id, fname, revision=spec.revision) is not None
                for fname in spec.files
            )
        repo_name = f"models--{spec.repo_id.replace('/', '--')}"
        for cache_dir in iter_hf_hub_cache_dirs():
            snapshots = cache_dir / repo_name / "snapshots"
            if snapshots.is_dir() and any(snapshots.iterdir()):
                return True
        return False

    def get_catalog_entry(self, model_id: str) -> Optional[ModelCatalogSpec]:
        for spec in all_catalog_specs():
            if spec.id == model_id:
                return spec
        return None

    def list_catalog(
        self,
        *,
        active_models: Optional[Mapping[str, str]] = None,
        refresh: bool = False,
    ) -> Dict[str, Any]:
        """Return the unified model catalog with sizes, licenses, variants, and install state."""
        models_dir = resolve_active_model_folder()
        models_dir_str = str(models_dir)
        now = time.monotonic()
        cached_payload = None
        if not refresh:
            with self._cache_lock:
                cached = self._catalog_cache
                if (
                    cached is not None
                    and cached[0] == models_dir_str
                    and now - cached[1] < self._cache_ttl
                ):
                    cached_payload = cached[2]
        if cached_payload is not None:
            entries = copy.deepcopy(cached_payload["models"])
            spacy_entries = copy.deepcopy(cached_payload["spacy_models"])
            disk_free = int(cached_payload["disk_free_bytes"])
        else:
            try:
                probe = models_dir if models_dir.exists() else models_dir.parent
                while not probe.exists() and probe.parent != probe:
                    probe = probe.parent
                disk_free = int(shutil.disk_usage(probe).free)
            except Exception:
                disk_free = 0

            entries = []
            for spec in all_catalog_specs():
                dep_ok = (
                    True
                    if not spec.check_module
                    else bool(self._package_installed_check(spec.check_module))
                )
                entries.append(
                    {
                        "id": spec.id,
                        "engine_id": spec.engine_id,
                        "name": spec.name,
                        "repo_id": spec.repo_id,
                        "size_bytes": spec.size_bytes,
                        "size_label": format_size_bytes(spec.size_bytes),
                        "languages": list(spec.languages),
                        "license_name": spec.license_name,
                        "license_url": spec.license_url,
                        "requires_license_acceptance": spec.requires_license_acceptance,
                        "acceptance_key": spec.acceptance_key,
                        "quality_notes": spec.quality_notes,
                        "supports_cloning": spec.supports_cloning,
                        "installed": self._is_repo_cached(spec),
                        "dependency_installed": dep_ok,
                        "install_extra": spec.install_extra,
                        "pip_packages": list(spec.pip_packages),
                        "is_core": spec.is_core,
                        "is_default": spec.is_default,
                        "files": list(spec.files),
                    }
                )
            spacy_entries = []
            for model_name in unique_spacy_models():
                meta = SPACY_MODEL_META.get(model_name, {})
                size_b = int(meta.get("size_bytes") or 15_000_000)
                spacy_entries.append(
                    {
                        "id": model_name,
                        "label": str(meta.get("label") or model_name),
                        "size_bytes": size_b,
                        "size_label": format_size_bytes(size_b),
                        "installed": bool(self._spacy_installed_check(model_name)),
                        "license_name": "MIT",
                    }
                )
            with self._cache_lock:
                self._catalog_cache = (
                    models_dir_str,
                    time.monotonic(),
                    {
                        "models": copy.deepcopy(entries),
                        "spacy_models": copy.deepcopy(spacy_entries),
                        "disk_free_bytes": disk_free,
                    },
                )
        return {
            "models_dir": models_dir_str,
            "disk_free_bytes": disk_free,
            "disk_free_label": format_size_bytes(disk_free),
            "downloading": self.is_downloading,
            "installing": self.is_installing,
            "active_model_id": self.active_model_id,
            "installing_engine_id": self.installing_engine_id,
            "active_models": dict(active_models or {}),
            "models": entries,
            "spacy_models": spacy_entries,
        }

    def start_download(self, *, categories: Optional[Iterable[str]] = None) -> bool:
        selected = set(categories or ("model", "voices", "spacy"))
        with self._lock:
            if self._downloading:
                return False
            self._invalidate_model_cache()
            self._downloading = True
            self._cancel_event.clear()
            self._thread = threading.Thread(
                target=self._run_download,
                args=(selected,),
                name="abogen-model-download",
                daemon=True,
            )
            self._thread.start()
            return True

    def start_model_install(self, model_id: str) -> Dict[str, Any]:
        """One-click install: install optional runtime (if needed) + download weights."""
        spec = self.get_catalog_entry(model_id)
        if spec is None:
            raise KeyError(f"Unknown model id: {model_id}")

        from abogen.offline_mode import is_offline_mode

        if is_offline_mode():
            raise RuntimeError("Strict Offline Mode is enabled; installations are blocked.")

        with self._lock:
            if self._downloading or self._installing:
                raise RuntimeError(
                    f"Another model task is already running ({self._active_model_id or self._installing_engine_id})."
                )
            dep_ok = (
                True
                if not spec.check_module
                else bool(self._package_installed_check(spec.check_module))
            )
            install_cmd: Optional[List[str]] = None
            runtime_extra_bytes = 0
            if not dep_ok and spec.pip_packages:
                _, install_cmd = self._prepare_engine_install(spec.engine_id)
                runtime_extra_bytes = 500_000_000

            models_dir = resolve_active_model_folder()
            check_disk_space(models_dir, spec.size_bytes + runtime_extra_bytes)

            self._cancel_event.clear()
            self._invalidate_model_cache()
            self._downloading = True
            self._active_model_id = spec.id
            if install_cmd is not None:
                self._installing = True
                self._installing_engine_id = spec.engine_id

            self._thread = threading.Thread(
                target=self._run_unified_model_install,
                args=(spec, install_cmd),
                name=f"abogen-install-{spec.id}",
                daemon=True,
            )
            self._thread.start()
            return {
                "ok": True,
                "started": True,
                "model_id": spec.id,
                "engine_id": spec.engine_id,
                "downloading": True,
                "installing": self._installing,
                "active_model_id": spec.id,
                "message": f"Installing {spec.name} ({format_size_bytes(spec.size_bytes)})...",
            }

    def start_spacy_model_install(self, model_name: str) -> Dict[str, Any]:
        """Download an allowlisted spaCy segmentation model asynchronously."""
        valid = set(unique_spacy_models())
        if model_name not in valid:
            raise ValueError(f"Unknown or non-allowlisted spaCy model: {model_name}")

        from abogen.offline_mode import is_offline_mode

        if is_offline_mode():
            raise RuntimeError("Strict Offline Mode is enabled; downloads are blocked.")

        with self._lock:
            if self._downloading or self._installing:
                raise RuntimeError(
                    f"Another model task is already running ({self._active_model_id})."
                )
            cmd = [sys.executable, "-m", "spacy", "download", model_name]
            category = f"spacy:{model_name}"
            log_path = self._spacy_log_path(model_name)
            self._cancel_event.clear()
            self._invalidate_model_cache()
            self._installing = True
            self._active_model_id = category
            self._installing_engine_id = category
            if self._activity is not None:
                label = str(
                    SPACY_MODEL_META.get(model_name, {}).get("label") or model_name
                )
                size_bytes = int(
                    SPACY_MODEL_META.get(model_name, {}).get("size_bytes") or 0
                )
                try:
                    self._activity.start(
                        kind="model_download",
                        title=f"Installing spaCy language model {label}",
                        subtitle=f"Downloading {model_name}",
                        route="/models",
                        actions=["cancel", "open", "details"],
                        metadata={
                            "engine_id": "spacy",
                            "model_id": model_name,
                            "variant_id": category,
                            "size_bytes": size_bytes,
                        },
                        activity_id=category,
                        log_path=str(log_path) if log_path is not None else "",
                    )
                    self._activity.register_cancel(
                        category, lambda: self._cancel_spacy_install()
                    )
                except Exception:
                    pass
            _log.info("spaCy [%s] starting download", model_name)
            self._install_thread = threading.Thread(
                target=self._run_spacy_download_proc,
                args=(model_name, category, cmd, log_path),
                name=f"abogen-spacy-{model_name}",
                daemon=True,
            )
            self._install_thread.start()
            return {
                "ok": True,
                "started": True,
                "model_id": model_name,
                "active_model_id": category,
                "activity_id": category,
                "message": f"Downloading spaCy language model {model_name}...",
            }

    @staticmethod
    def _spacy_log_path(model_name: str) -> Optional[Path]:
        try:
            log_dir = Path(resolve_active_model_folder()).expanduser() / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            return log_dir / f"spacy-{model_name}.log"
        except Exception:
            return None

    def _cancel_spacy_install(self) -> bool:
        return self.cancel()

    @staticmethod
    def _stop_process(proc: Any, *, timeout: float = 5.0) -> int:
        """Wait for a cancelled/killed installer, escalating to kill if needed."""
        try:
            result = proc.wait(timeout=timeout)
            return -1 if result is None else int(result)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
            except Exception:
                pass
            try:
                result = proc.wait(timeout=timeout)
                return -9 if result is None else int(result)
            except Exception:
                return -9
        except Exception:
            return -1

    def delete_spacy_model(self, model_name: str) -> bool:
        """Uninstall an allowlisted spaCy language model package."""
        valid = set(unique_spacy_models())
        if model_name not in valid:
            raise ValueError(f"Unknown or non-allowlisted spaCy model: {model_name}")
        if not self._spacy_installed_check(model_name):
            return False
        pkg_name = model_name.replace("_", "-")
        if is_package_installed("pip"):
            cmd = [sys.executable, "-m", "pip", "uninstall", "-y", pkg_name]
        else:
            uv_bin = shutil.which("uv")
            if not uv_bin:
                raise RuntimeError("Neither pip nor uv is available to uninstall spaCy model.")
            cmd = [uv_bin, "pip", "uninstall", "--python", sys.executable, pkg_name]
        _log.info("spaCy [%s] removing package %s", model_name, pkg_name)
        try:
            proc = subprocess.run(
                cmd, capture_output=True, text=True, timeout=120, check=False
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                f"Timed out removing spaCy model {model_name}."
            ) from exc
        output = ((proc.stdout or "") + (proc.stderr or "")).strip()
        if output:
            for line in output.splitlines():
                if line.strip():
                    _log.info("spaCy [%s] %s", model_name, line.strip())
        if proc.returncode == 0:
            self._invalidate_model_cache()
            _log.info("spaCy [%s] removed", model_name)
        else:
            _log.warning(
                "spaCy [%s] removal failed with exit code %s", model_name, proc.returncode
            )
        return proc.returncode == 0

    def start_model_download(self, model_id: str) -> bool:
        """Download a specific model from the catalog after verifying disk space and offline mode."""
        spec = self.get_catalog_entry(model_id)
        if spec is None:
            raise KeyError(f"Unknown model id: {model_id}")

        from abogen.offline_mode import is_offline_mode

        if is_offline_mode():
            raise RuntimeError("Strict Offline Mode is enabled; downloads are blocked.")

        models_dir = resolve_active_model_folder()
        check_disk_space(models_dir, spec.size_bytes)

        if spec.id == "kokoro-82m":
            return self.start_download(categories=("model", "voices"))

        with self._lock:
            if self._downloading:
                return False
            self._invalidate_model_cache()
            self._downloading = True
            self._active_model_id = spec.id
            self._cancel_event.clear()
            self._thread = threading.Thread(
                target=self._run_catalog_model_download,
                args=(spec,),
                name=f"abogen-dl-{spec.id}",
                daemon=True,
            )
            self._thread.start()
            return True

    def delete_model(self, model_id: str) -> bool:
        """Delete a cached model safely inside Abogen's managed cache."""
        spec = self.get_catalog_entry(model_id)
        if spec is None:
            raise KeyError(f"Unknown model id: {model_id}")

        if spec.id == "supertonic-3":
            target = resolve_supertonic_cache_dir()
            models_root = resolve_active_model_folder().resolve()
            resolved = target.resolve()
            if resolved.exists() and is_path_within(resolved, models_root):
                shutil.rmtree(resolved)
                self._invalidate_model_cache()
                return True
            return False

        all_specs = all_catalog_specs()
        shared_repo = any(s.id != spec.id and s.repo_id == spec.repo_id for s in all_specs)
        deleted_any = False

        hub_cache = resolve_hf_hub_cache().resolve()
        repo_dir = (hub_cache / f"models--{spec.repo_id.replace('/', '--')}").resolve()

        if spec.files and shared_repo:
            for fname in spec.files:
                cached = find_cached_hf_file(spec.repo_id, fname, revision=spec.revision)
                if cached is None:
                    continue
                try:
                    resolved_target = cached.resolve()
                    if cached.is_symlink() and resolved_target.exists() and repo_dir in resolved_target.parents:
                        resolved_target.unlink(missing_ok=True)
                    if repo_dir in cached.parents:
                        cached.unlink(missing_ok=True)
                        deleted_any = True
                except OSError:
                    pass
        elif not shared_repo and repo_dir.parent == hub_cache and repo_dir.exists():
            shutil.rmtree(repo_dir)
            deleted_any = True

        if deleted_any:
            self._invalidate_model_cache()
        return deleted_any

    def _prepare_engine_install(self, engine_id: str) -> tuple[tuple[str, ...], List[str]]:
        if engine_id not in ENGINE_INSTALL_PACKAGES:
            raise ValueError(f"Unknown or non-installable engine: {engine_id}")

        from abogen.offline_mode import is_offline_mode

        if is_offline_mode():
            raise RuntimeError("Strict Offline Mode is enabled; runtime installation is blocked.")

        raw_packages = ENGINE_INSTALL_PACKAGES[engine_id]
        packages = filter_install_packages(raw_packages)
        if any(pkg.startswith("git+") for pkg in packages) and shutil.which("git") is None:
            raise ValueError(
                f"Git is required to install {engine_id} from its official repository, "
                "but 'git' was not found on PATH."
            )

        check_disk_space(resolve_active_model_folder(), 500_000_000)
        cmd = resolve_installer_command(packages)
        return packages, cmd

    def _run_engine_install(self, engine_id: str, cmd: List[str]) -> Dict[str, Any]:
        last_line = ""
        try:
            self._emit(engine_id, "downloading", f"Installing runtime for {engine_id}...", 0.08)
            _log.info("Models [%s] installing runtime...", engine_id)
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )
            with self._lock:
                self._install_proc = proc

            step = 0
            if proc.stdout is not None:
                for raw_line in proc.stdout:
                    line = raw_line.strip()
                    if line:
                        last_line = line
                        step += 1
                        progress = min(0.92, 0.1 + step * 0.04)
                        _log.info("Models [%s] %s", engine_id, line)
                        self._emit(engine_id, "downloading", line[:180], progress)
                    if self._cancel_event.is_set():
                        try:
                            proc.terminate()
                        except Exception:
                            pass
                        break

            rc = self._stop_process(
                proc,
                timeout=5.0 if self._cancel_event.is_set() else 30.0,
            )
            if self._cancel_event.is_set():
                msg = f"Cancelled runtime installation for {engine_id}."
                _log.warning("Models [%s] %s", engine_id, msg)
                self._emit(engine_id, "cancelled", msg)
                return {"ok": False, "cancelled": True, "engine_id": engine_id, "message": msg}
            if rc != 0:
                tail = last_line or f"Installer exited with status {rc}"
                msg = f"Runtime install failed for {engine_id}: {tail}"
                _log.error("Models [%s] %s", engine_id, msg)
                self._emit(engine_id, "warning", msg)
                return {"ok": False, "engine_id": engine_id, "message": msg}

            msg = f"Installed {engine_id} runtime."
            _log.info("Models [%s] %s", engine_id, msg)
            self._emit(engine_id, "completed", msg, 1.0)
            return {"ok": True, "engine_id": engine_id, "message": msg}
        except Exception as exc:
            msg = f"Could not run package installer for {engine_id}: {exc}"
            _log.error("Models [%s] %s", engine_id, msg)
            self._emit(engine_id, "warning", msg)
            return {"ok": False, "engine_id": engine_id, "message": msg}
        finally:
            with self._lock:
                self._install_proc = None
                self._installing = False
                self._installing_engine_id = None
                if not self._downloading:
                    self._active_model_id = None
            self._invalidate_model_cache()

    def start_engine_install(self, engine_id: str) -> Dict[str, Any]:
        """Validate prerequisites and start optional runtime installation asynchronously."""
        with self._lock:
            if self._installing:
                raise RuntimeError(
                    f"Already installing runtime for {self._installing_engine_id or 'another engine'}."
                )
            _, cmd = self._prepare_engine_install(engine_id)
            self._cancel_event.clear()
            self._invalidate_model_cache()
            self._installing = True
            self._installing_engine_id = engine_id
            for spec in MODEL_CATALOG_SPECS:
                if spec.engine_id == engine_id:
                    self._active_model_id = spec.id
                    break
            self._install_thread = threading.Thread(
                target=self._run_engine_install,
                args=(engine_id, cmd),
                name=f"abogen-install-{engine_id}",
                daemon=True,
            )
            self._install_thread.start()
            return {
                "ok": True,
                "started": True,
                "installing": True,
                "engine_id": engine_id,
                "message": f"Started runtime installation for {engine_id}.",
            }

    def install_engine_dependency(self, engine_id: str) -> Dict[str, Any]:
        """Synchronous helper running allowlisted runtime install and returning final outcome."""
        with self._lock:
            if self._installing:
                raise RuntimeError(
                    f"Already installing runtime for {self._installing_engine_id or 'another engine'}."
                )
            _, cmd = self._prepare_engine_install(engine_id)
            self._cancel_event.clear()
            self._invalidate_model_cache()
            self._installing = True
            self._installing_engine_id = engine_id
        return self._run_engine_install(engine_id, cmd)

    def cancel(self) -> bool:
        with self._lock:
            if not self._downloading and not self._installing:
                return False
            self._cancel_event.set()
            proc = self._install_proc
        if proc is not None:
            try:
                proc.terminate()
            except Exception:
                pass
        return True

    def wait(self, timeout: Optional[float] = None) -> None:
        for thread in (self._thread, self._install_thread):
            if thread is not None and thread.is_alive():
                thread.join(timeout=timeout)

    def _emit(
        self,
        category: str,
        status: str,
        message: str,
        progress: Optional[float] = None,
    ) -> None:
        self._bus.publish(
            ModelDownloadEvent(
                category=category,
                status=status,
                message=message,
                progress=progress,
            )
        )

    def _activity_update(self, activity_id: str, **patch: Any) -> None:
        if self._activity is None:
            return
        try:
            self._activity.update(activity_id, **patch)
        except Exception:
            pass

    def _activity_finish(self, activity_id: str, **patch: Any) -> None:
        if self._activity is None:
            return
        try:
            self._activity.complete(activity_id, **patch)
        except Exception:
            pass

    def _activity_fail(
        self,
        activity_id: str,
        *,
        message: str,
        error: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        if self._activity is None:
            return
        payload = dict(metadata or {})
        try:
            from abogen.application.engines.service import classify_install_error

            classification = classify_install_error(error)
            payload.update(classification)
        except Exception:
            pass
        try:
            self._activity.fail(
                activity_id,
                message=message,
                error=error,
                actions=["retry", "details", "dismiss"],
                metadata=payload or None,
            )
        except Exception:
            pass

    def _activity_cancel(self, activity_id: str, message: str = "Cancelled") -> None:
        if self._activity is None:
            return
        try:
            self._activity.update(
                activity_id,
                state="cancelled",
                message=message,
                error="",
                actions=["dismiss", "open"],
            )
        except Exception:
            pass

    def _run_spacy_download_proc(
        self,
        model_name: str,
        category: str,
        cmd: List[str],
        log_path: Optional[Path] = None,
    ) -> None:
        last_line = ""
        log_handle: Any = None
        try:
            if log_path is not None:
                try:
                    log_path.parent.mkdir(parents=True, exist_ok=True)
                    log_handle = open(log_path, "a", encoding="utf-8")
                    log_handle.write(
                        f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} installing "
                        f"spaCy language model {model_name} ===\n"
                    )
                    log_handle.flush()
                except OSError:
                    log_handle = None

            def _log_line(text: str) -> None:
                if not text:
                    return
                _log.info("spaCy [%s] %s", model_name, text)
                if log_handle is not None:
                    try:
                        log_handle.write(text + "\n")
                        log_handle.flush()
                    except OSError:
                        pass

            def _report(status: str, message: str, progress: Optional[float] = None) -> None:
                self._emit(category, status, message, progress)
                if status == "installed":
                    status = "completed"
                if status == "warning":
                    status = "failed"
                if status not in {"downloading", "completed", "failed", "cancelled"}:
                    return
                if status in {"completed", "failed", "cancelled"}:
                    if status == "completed":
                        self._activity_finish(
                            category,
                            message=message,
                            result_summary="spaCy language model installed.",
                            actions=["open", "dismiss"],
                        )
                    elif status == "cancelled":
                        self._activity_cancel(category, message)
                    else:
                        self._activity_fail(
                            category,
                            message=f"Could not install {model_name}",
                            error=message,
                        )
                    return
                patch: Dict[str, Any] = {"message": message, "progress": progress}
                self._activity_update(category, **patch)

            if self._cancel_event.is_set():
                _report("cancelled", f"Cancelled {model_name} download.")
                return
            _report("downloading", f"Downloading spaCy model {model_name}...", 0.1)
            _log_line(f"Downloading spaCy model {model_name}...")
            proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
            )
            with self._lock:
                self._install_proc = proc
                cancelled_early = self._cancel_event.is_set()
            if cancelled_early:
                try:
                    proc.terminate()
                except Exception:
                    pass
            step = 0
            if proc.stdout is not None:
                for raw_line in proc.stdout:
                    line = raw_line.strip()
                    if line:
                        last_line = line
                        step += 1
                        _log_line(line)
                        _report(
                            "downloading",
                            line[:180],
                            min(0.92, 0.15 + step * 0.06),
                        )
                    if self._cancel_event.is_set():
                        try:
                            proc.terminate()
                        except Exception:
                            pass
                        break
            rc = self._stop_process(
                proc,
                timeout=5.0 if self._cancel_event.is_set() else 30.0,
            )
            if self._cancel_event.is_set():
                _log_line(f"Cancelled {model_name} download.")
                _report("cancelled", f"Cancelled {model_name} download.")
                return
            if rc != 0:
                error = (
                    f"Failed to download {model_name}: {last_line or f'exit code {rc}'}"
                )
                _log_line(error)
                _report("warning", error)
                return
            message = f"Installed spaCy model {model_name}."
            _log_line(message)
            _report("completed", message, 1.0)
        except Exception as exc:
            error = f"Could not download {model_name}: {exc}"
            _report("warning", error)
            try:
                _log_line(error)
            except Exception:
                _log.warning("spaCy [%s] %s", model_name, error)
        finally:
            if log_handle is not None:
                try:
                    log_handle.close()
                except Exception:
                    pass
            if self._activity is not None:
                try:
                    self._activity.unregister_cancel(category)
                except Exception:
                    pass
            with self._lock:
                self._install_proc = None
                self._installing = False
                self._installing_engine_id = None
                self._active_model_id = None
            self._invalidate_model_cache()

    def _run_unified_model_install(self, spec: ModelCatalogSpec, install_cmd: Optional[List[str]]) -> None:
        try:
            if install_cmd is not None:
                self._emit(spec.id, "downloading", f"Installing runtime for {spec.name}...", 0.05)
                _log.info("Models [%s] installing runtime...", spec.id)
                proc = subprocess.Popen(
                    install_cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                )
                with self._lock:
                    self._install_proc = proc
                last_line = ""
                step = 0
                if proc.stdout is not None:
                    for raw_line in proc.stdout:
                        line = raw_line.strip()
                        if line:
                            last_line = line
                            step += 1
                            _log.info("Models [%s] %s", spec.id, line)
                            self._emit(spec.id, "downloading", line[:180], min(0.38, 0.06 + step * 0.015))
                        if self._cancel_event.is_set():
                            try:
                                proc.terminate()
                            except Exception:
                                pass
                            break
                rc = self._stop_process(
                    proc,
                    timeout=5.0 if self._cancel_event.is_set() else 30.0,
                )
                with self._lock:
                    self._install_proc = None
                    self._installing = False
                    self._installing_engine_id = None
                if self._cancel_event.is_set():
                    _log.warning("Models [%s] cancelled installation", spec.id)
                    self._emit(spec.id, "cancelled", f"Cancelled {spec.name} installation.")
                    return
                if rc != 0:
                    msg = f"Runtime install failed for {spec.name}: {last_line or f'exit {rc}'}"
                    _log.error("Models [%s] %s", spec.id, msg)
                    self._emit(spec.id, "warning", msg)
                    return

            self._emit(
                spec.id,
                "downloading",
                f"Downloading {spec.name} weights ({format_size_bytes(spec.size_bytes)})...",
                0.42 if install_cmd is not None else 0.05,
            )
            if spec.id == "kokoro-82m":
                cache_fn, dl_fn = self._resolve_hf_helpers()
                self._download_voices(cache_fn, dl_fn)
                if not self._cancel_event.is_set():
                    self._download_kokoro_model(cache_fn, dl_fn)
                if self._cancel_event.is_set():
                    self._emit(spec.id, "cancelled", f"{spec.name} installation cancelled.")
                    return
            elif spec.id == "supertonic-3":
                from supertonic import TTS as SupertonicTTS  # type: ignore[import-not-found]

                cache_dir = resolve_supertonic_cache_dir()
                cache_dir.mkdir(parents=True, exist_ok=True)
                SupertonicTTS(cache_dir=str(cache_dir), auto_download=True)
            else:
                from huggingface_hub import hf_hub_download, snapshot_download

                hub_cache = str(resolve_hf_hub_cache())
                if spec.files:
                    total = len(spec.files)
                    for idx, fname in enumerate(spec.files, start=1):
                        if self._cancel_event.is_set():
                            self._emit(spec.id, "cancelled", f"{spec.name} download cancelled.")
                            return
                        hf_hub_download(
                            repo_id=spec.repo_id,
                            filename=fname,
                            revision=spec.revision,
                            cache_dir=hub_cache,
                        )
                        self._emit(spec.id, "downloading", f"Downloaded {fname}", 0.45 + 0.50 * (idx / total))
                else:
                    snapshot_download(
                        repo_id=spec.repo_id,
                        revision=spec.revision,
                        cache_dir=hub_cache,
                    )

            _log.info("Models [%s] %s is installed and ready.", spec.id, spec.name)
            self._emit(spec.id, "completed", f"{spec.name} is installed and ready.", 1.0)
        except Exception as exc:
            _log.error("Models [%s] Could not install %s: %s", spec.id, spec.name, exc)
            self._emit(spec.id, "warning", f"Could not install {spec.name}: {exc}")
        finally:
            with self._lock:
                self._install_proc = None
                self._installing = False
                self._installing_engine_id = None
                self._downloading = False
                self._active_model_id = None
            self._invalidate_model_cache()

    def _run_catalog_model_download(self, spec: ModelCatalogSpec) -> None:
        try:
            self._emit(spec.id, "downloading", f"Downloading {spec.name} ({format_size_bytes(spec.size_bytes)})...", 0.05)
            if spec.id == "supertonic-3":
                from supertonic import TTS as SupertonicTTS  # type: ignore[import-not-found]

                cache_dir = resolve_supertonic_cache_dir()
                cache_dir.mkdir(parents=True, exist_ok=True)
                SupertonicTTS(cache_dir=str(cache_dir), auto_download=True)
            else:
                from huggingface_hub import hf_hub_download, snapshot_download

                hub_cache = str(resolve_hf_hub_cache())
                if spec.files:
                    total = len(spec.files)
                    for idx, fname in enumerate(spec.files, start=1):
                        if self._cancel_event.is_set():
                            self._emit(spec.id, "cancelled", f"{spec.name} download cancelled")
                            return
                        hf_hub_download(
                            repo_id=spec.repo_id,
                            filename=fname,
                            revision=spec.revision,
                            cache_dir=hub_cache,
                        )
                        self._emit(spec.id, "downloading", f"Downloaded {fname}", idx / total)
                else:
                    snapshot_download(
                        repo_id=spec.repo_id,
                        revision=spec.revision,
                        cache_dir=hub_cache,
                    )
            _log.info("Models [%s] %s downloaded.", spec.id, spec.name)
            self._emit(spec.id, "completed", f"{spec.name} downloaded", 1.0)
        except Exception as exc:
            _log.error("Models [%s] Could not download %s: %s", spec.id, spec.name, exc)
            self._emit(spec.id, "warning", f"Could not download {spec.name}: {exc}")
        finally:
            with self._lock:
                self._downloading = False
                self._active_model_id = None
            self._invalidate_model_cache()

    def _run_download(self, selected: set[str]) -> None:
        try:
            cache_fn, dl_fn = self._resolve_hf_helpers()

            if "voices" in selected:
                self._download_voices(cache_fn, dl_fn)
            if self._cancel_event.is_set():
                self._emit("all", "cancelled", "Model download cancelled")
                return

            if "model" in selected:
                self._download_kokoro_model(cache_fn, dl_fn)
            if self._cancel_event.is_set():
                self._emit("all", "cancelled", "Model download cancelled")
                return

            if "spacy" in selected:
                self._download_spacy_models()
            if self._cancel_event.is_set():
                self._emit("all", "cancelled", "Model download cancelled")
                return

            self._emit("all", "completed", "All requested models processed", progress=1.0)
        except Exception as exc:
            self._emit("all", "warning", f"Model download error: {exc}")
        finally:
            with self._lock:
                self._downloading = False
                self._active_model_id = None
            self._invalidate_model_cache()

    def _download_voices(self, cache_fn, dl_fn) -> None:
        if cache_fn is None or dl_fn is None:
            self._emit("voice", "warning", "huggingface_hub not installed; skipping voices")
            return
        run_download_items(
            kokoro_voice_download_items(self._voices_provider()),
            is_cached=lambda item: cache_fn(KOKORO_REPO_ID, item.identifier),
            download=lambda item: dl_fn(KOKORO_REPO_ID, item.identifier),
            report=self._emit,
            is_cancelled=self._cancel_event.is_set,
        )

    def _download_kokoro_model(self, cache_fn, dl_fn) -> None:
        if cache_fn is None or dl_fn is None:
            self._emit("model", "warning", "huggingface_hub not installed; skipping Kokoro model")
            return
        run_download_items(
            kokoro_model_download_items(),
            is_cached=lambda item: cache_fn(KOKORO_REPO_ID, item.identifier),
            download=lambda item: dl_fn(KOKORO_REPO_ID, item.identifier),
            report=self._emit,
            is_cancelled=self._cancel_event.is_set,
        )

    def _download_spacy_models(self) -> None:
        dl_fn = self._spacy_download
        if dl_fn is None:
            try:
                import spacy.cli as spacy_cli

                dl_fn = spacy_cli.download
            except Exception:
                self._emit("spacy", "warning", "spaCy not installed; skipping spaCy models")
                return

        def _offline_problem(item: DownloadItem) -> Optional[str]:
            from abogen.offline_mode import is_offline_mode

            if is_offline_mode():
                return (
                    f"{item.index}/{item.total}: {item.label} is not installed "
                    "and Strict Offline Mode is enabled"
                )
            return None

        run_download_items(
            spacy_model_download_items(unique_spacy_models()),
            is_cached=lambda item: bool(
                self._spacy_installed_check(item.identifier)
            ),
            download=lambda item: dl_fn(item.identifier),
            report=self._emit,
            is_cancelled=self._cancel_event.is_set,
            precheck=_offline_problem,
        )


__all__ = [
    "ENGINE_INSTALL_PACKAGES",
    "KOKORO_MODEL_FILES",
    "KOKORO_REPO_ID",
    "MODEL_CATALOG_SPECS",
    "DownloadItem",
    "ModelCatalogSpec",
    "ModelItemStatus",
    "ModelManager",
    "ModelsStatusSummary",
    "all_catalog_specs",
    "check_disk_space",
    "filter_install_packages",
    "format_download_message",
    "get_engine_base_spec",
    "is_package_installed",
    "kokoro_file_category",
    "kokoro_model_download_items",
    "kokoro_voice_download_items",
    "kokoro_voice_filename",
    "resumable_download_file",
    "resolve_installer_command",
    "resolve_model_target",
    "run_download_items",
    "spacy_model_download_items",
    "unique_spacy_models",
    "verify_file_sha256",
]
