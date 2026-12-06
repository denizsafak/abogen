"""JSON-configured API TTS provider registry and OpenAI-compatible engine.

Allows users to add, configure, test, and export/import remote or local
OpenAI-compatible speech APIs (OpenAI, Kokoro-FastAPI, Speaches, Groq, or any
custom ``/v1/audio/speech`` endpoint) without writing Python plugin code.
"""

from __future__ import annotations

import io
import json
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional
from urllib import parse

import httpx
import numpy as np
import soundfile as sf

from abogen.domain.audio_buffer import SAMPLE_RATE
from abogen.tts_plugin.engine import Engine, EngineSession
from abogen.tts_plugin.errors import EngineError
from abogen.tts_plugin.host_context import HostContext
from abogen.tts_plugin.manifest import (
    AudioFormatManifest,
    EngineManifest,
    ParameterManifest,
    PluginManifest,
    RequirementManifest,
    VoiceManifest,
    VoiceSourceManifest,
)
from abogen.tts_plugin.types import (
    AudioFormat,
    AudioSegment,
    Duration,
    EngineConfig,
    SynthesisRequest,
    SynthesizedAudio,
)

_VALID_SLUG_RE = re.compile(r"^[a-z][a-z0-9_-]{1,47}$")
_ENV_BRACE_RE = re.compile(r"^\{env:([A-Za-z_][A-Za-z0-9_]*)\}$")
_ENV_DOLLAR_RE = re.compile(r"^\$([A-Za-z_][A-Za-z0-9_]*)$")
_SENTENCE_BREAK_RE = re.compile(r"(?<=[.!?。！？])\s+")


API_PROVIDER_PRESETS: Dict[str, Dict[str, Any]] = {
    "openai": {
        "id": "openai",
        "name": "OpenAI",
        "description": "Official OpenAI Text-to-Speech API (gpt-4o-mini-tts, tts-1, tts-1-hd)",
        "base_url": "https://api.openai.com/v1",
        "env_hint": "OPENAI_API_KEY",
        "default_model": "gpt-4o-mini-tts",
        "default_voice": "nova",
        "models": [
            {
                "id": "gpt-4o-mini-tts",
                "name": "GPT-4o Mini TTS",
                "description": "Expressive, natural steerable speech",
            },
            {
                "id": "tts-1",
                "name": "TTS-1",
                "description": "Fast, low-latency standard speech",
            },
            {
                "id": "tts-1-hd",
                "name": "TTS-1 HD",
                "description": "High-definition audio quality",
            },
        ],
        "voices": [
            "alloy",
            "ash",
            "ballad",
            "coral",
            "echo",
            "fable",
            "onyx",
            "nova",
            "sage",
            "shimmer",
            "verse",
        ],
    },
    "kokoro_fastapi": {
        "id": "kokoro_fastapi",
        "name": "Kokoro-FastAPI (Local)",
        "description": "Self-hosted OpenAI-compatible Kokoro FastAPI server",
        "base_url": "http://localhost:8880/v1",
        "env_hint": "",
        "default_model": "kokoro",
        "default_voice": "af_heart",
        "models": [
            {
                "id": "kokoro",
                "name": "Kokoro FastAPI",
                "description": "Self-hosted OpenAI-compatible Kokoro server",
            },
        ],
        "voices": [
            "af_heart",
            "af_bella",
            "af_nova",
            "af_sky",
            "am_adam",
            "am_michael",
            "bf_emma",
            "bm_george",
        ],
    },
    "speaches": {
        "id": "speaches",
        "name": "Speaches (Local)",
        "description": "Local OpenAI-compatible Speaches ONNX audio server",
        "base_url": "http://localhost:8000/v1",
        "env_hint": "",
        "default_model": "speaches-ai/Kokoro-82M-v1.0-ONNX",
        "default_voice": "af_heart",
        "models": [
            {
                "id": "speaches-ai/Kokoro-82M-v1.0-ONNX",
                "name": "Kokoro 82M ONNX",
                "description": "Local Speaches ONNX server",
            },
        ],
        "voices": ["af_heart", "af_bella", "am_adam"],
    },
    "groq": {
        "id": "groq",
        "name": "Groq",
        "description": "Ultra-fast PlayAI speech synthesis on Groq",
        "base_url": "https://api.groq.com/openai/v1",
        "env_hint": "GROQ_API_KEY",
        "default_model": "playai-tts",
        "default_voice": "Fritz-PlayAI",
        "models": [
            {
                "id": "playai-tts",
                "name": "PlayAI TTS",
                "description": "Ultra-fast cloud speech via Groq",
            },
        ],
        "voices": [
            "Arista-PlayAI",
            "Atlas-PlayAI",
            "Basil-PlayAI",
            "Celeste-PlayAI",
            "Fritz-PlayAI",
            "Mason-PlayAI",
            "Quinn-PlayAI",
        ],
    },
    "custom": {
        "id": "custom_api",
        "name": "Custom OpenAI-Compatible",
        "description": "Any OpenAI-compatible /v1/audio/speech endpoint",
        "base_url": "",
        "env_hint": "",
        "default_model": "",
        "default_voice": "alloy",
        "models": [],
        "voices": ["alloy"],
    },
}


def resolve_secret_value(raw: str) -> str:
    """Resolve environment variable ``{env:VAR}`` or ``$VAR`` secret references."""
    trimmed = (raw or "").strip()
    if not trimmed:
        return ""
    m = _ENV_BRACE_RE.match(trimmed)
    if m:
        return os.environ.get(m.group(1), "").strip()
    m = _ENV_DOLLAR_RE.match(trimmed)
    if m:
        return os.environ.get(m.group(1), "").strip()
    return trimmed


def mask_secret(raw: str) -> str:
    """Mask literal API keys while preserving ``{env:VAR}`` and ``$VAR`` references."""
    trimmed = (raw or "").strip()
    if not trimmed:
        return ""
    if _ENV_BRACE_RE.match(trimmed) or _ENV_DOLLAR_RE.match(trimmed):
        return trimmed
    if len(trimmed) <= 8:
        return "••••"
    return f"{trimmed[:3]}•••{trimmed[-4:]}"


def _normalize_slug(raw_id: str) -> str:
    slug = re.sub(r"[^a-z0-9_-]+", "_", (raw_id or "").strip().lower()).strip("_-")
    if not slug or not _VALID_SLUG_RE.match(slug):
        raise ValueError(
            "Provider ID must start with a letter and use 2-48 lowercase letters, digits, hyphens, or underscores."
        )
    return slug


def _build_url(base_url: str, path: str) -> str:
    trimmed = (base_url or "").strip()
    if not trimmed:
        raise ValueError("Base URL is required")
    if not trimmed.endswith("/"):
        trimmed += "/"
    trimmed_path = path.lstrip("/")
    parsed = parse.urlparse(trimmed)
    if parsed.path.rstrip("/").lower().endswith("/v1") and trimmed_path.startswith("v1/"):
        trimmed_path = trimmed_path[len("v1/") :]
    return parse.urljoin(trimmed, trimmed_path)


def _build_headers(api_key: str, extra_headers: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    headers: Dict[str, str] = {
        "Content-Type": "application/json",
        "Accept": "application/json, audio/wav, audio/mpeg, application/octet-stream",
    }
    if extra_headers:
        for k, v in extra_headers.items():
            if str(k).strip():
                headers[str(k).strip()] = resolve_secret_value(str(v))
    token = resolve_secret_value(api_key)
    if token and "authorization" not in {k.lower() for k in headers}:
        headers["Authorization"] = f"Bearer {token}"
    return headers


@dataclass
class ApiModelEntry:
    """Single TTS model offered by an API provider."""

    id: str
    name: str = ""
    description: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name or self.id,
            "description": self.description,
        }

    @classmethod
    def from_any(cls, raw: Any) -> Optional["ApiModelEntry"]:
        if isinstance(raw, str):
            mid = raw.strip()
            return cls(id=mid, name=mid) if mid else None
        if isinstance(raw, Mapping):
            mid = str(raw.get("id") or "").strip()
            if not mid:
                return None
            return cls(
                id=mid,
                name=str(raw.get("name") or mid).strip(),
                description=str(raw.get("description") or "").strip(),
            )
        return None


@dataclass
class ApiProviderConfig:
    """Configuration for a user-configured OpenAI-compatible TTS API provider."""

    id: str
    name: str
    base_url: str
    api_key: str = ""
    kind: str = "openai-compatible"
    description: str = ""
    default_model: str = ""
    default_voice: str = "alloy"
    models: List[ApiModelEntry] = field(default_factory=list)
    voices: List[str] = field(default_factory=list)
    headers: Dict[str, str] = field(default_factory=dict)
    timeout: float = 60.0
    enabled: bool = True
    preset: str = ""

    def resolved_models(self) -> List[ApiModelEntry]:
        items = list(self.models)
        if not items and self.default_model:
            items.append(ApiModelEntry(id=self.default_model, name=self.default_model))
        if not items:
            items.append(ApiModelEntry(id="tts-1", name="tts-1"))
        return items

    def resolved_voices(self) -> List[str]:
        seen: set[str] = set()
        out: List[str] = []
        for raw in [*self.voices, self.default_voice]:
            v = str(raw or "").strip()
            if v and v not in seen:
                seen.add(v)
                out.append(v)
        return out or ["alloy"]

    def to_storage_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "description": self.description,
            "base_url": self.base_url,
            "api_key": self.api_key,
            "default_model": self.default_model,
            "default_voice": self.default_voice,
            "models": [m.to_dict() for m in self.models],
            "voices": list(self.voices),
            "headers": dict(self.headers),
            "timeout": self.timeout,
            "enabled": self.enabled,
            "preset": self.preset,
        }

    def to_public_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "kind": self.kind,
            "description": self.description,
            "base_url": self.base_url,
            "has_api_key": bool(self.api_key.strip()),
            "api_key_masked": mask_secret(self.api_key),
            "default_model": self.default_model or (self.resolved_models()[0].id),
            "default_voice": self.default_voice or (self.resolved_voices()[0]),
            "models": [m.to_dict() for m in self.resolved_models()],
            "voices": self.resolved_voices(),
            "headers": dict(self.headers),
            "timeout": self.timeout,
            "enabled": self.enabled,
            "preset": self.preset,
        }

    @classmethod
    def from_dict(cls, provider_id: str, data: Mapping[str, Any]) -> "ApiProviderConfig":
        pid = _normalize_slug(provider_id)
        models: List[ApiModelEntry] = []
        raw_models = data.get("models")
        if isinstance(raw_models, list):
            for entry in raw_models:
                parsed = ApiModelEntry.from_any(entry)
                if parsed is not None:
                    models.append(parsed)
        elif isinstance(raw_models, Mapping):
            for mid, meta in raw_models.items():
                if isinstance(meta, Mapping):
                    parsed = ApiModelEntry.from_any({"id": mid, **meta})
                else:
                    parsed = ApiModelEntry.from_any(mid)
                if parsed is not None:
                    models.append(parsed)

        raw_voices = data.get("voices")
        voices: List[str] = []
        if isinstance(raw_voices, list):
            voices = [str(v).strip() for v in raw_voices if str(v).strip()]
        elif isinstance(raw_voices, str):
            voices = [v.strip() for v in raw_voices.split(",") if v.strip()]

        default_model = str(data.get("default_model") or (models[0].id if models else "")).strip()
        default_voice = str(data.get("default_voice") or (voices[0] if voices else "alloy")).strip()

        raw_headers = data.get("headers")
        headers: Dict[str, str] = {}
        if isinstance(raw_headers, Mapping):
            for k, v in raw_headers.items():
                if str(k).strip():
                    headers[str(k).strip()] = str(v)

        try:
            timeout = float(data.get("timeout", 60.0))
        except (TypeError, ValueError):
            timeout = 60.0
        timeout = max(2.0, min(600.0, timeout))

        return cls(
            id=pid,
            name=str(data.get("name") or pid).strip(),
            kind=str(data.get("kind") or "openai-compatible").strip(),
            description=str(data.get("description") or "").strip(),
            base_url=str(data.get("base_url") or "").strip(),
            api_key=str(data.get("api_key") or "").strip(),
            default_model=default_model,
            default_voice=default_voice,
            models=models,
            voices=voices,
            headers=headers,
            timeout=timeout,
            enabled=bool(data.get("enabled", True)),
            preset=str(data.get("preset") or "").strip(),
        )


def get_api_providers_path() -> Path:
    """Return path to ``api_providers.json`` inside Abogen's settings directory."""
    env_dir = os.environ.get("ABOGEN_SETTINGS_DIR")
    if env_dir:
        return (Path(env_dir).expanduser() / "api_providers.json").resolve()
    try:
        from abogen.utils import get_user_settings_dir

        return (Path(get_user_settings_dir()) / "api_providers.json").resolve()
    except Exception:
        return (Path.home() / ".abogen" / "api_providers.json").resolve()


class ApiProviderStore:
    """JSON-backed persistence for OpenAI-compatible API TTS providers."""

    def __init__(self, path: Optional[Path] = None) -> None:
        self._path = Path(path) if path is not None else get_api_providers_path()

    @property
    def path(self) -> Path:
        return self._path

    def _read_raw(self) -> Dict[str, Any]:
        if not self._path.exists():
            return {"version": 1, "providers": {}}
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            if isinstance(data, Mapping):
                providers = data.get("providers")
                if isinstance(providers, Mapping):
                    return {"version": int(data.get("version", 1)), "providers": dict(providers)}
        except Exception:
            pass
        return {"version": 1, "providers": {}}

    def _write_raw(self, payload: Mapping[str, Any]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self._path)

    def list_providers(self, *, enabled_only: bool = False) -> List[ApiProviderConfig]:
        raw = self._read_raw()
        out: List[ApiProviderConfig] = []
        for pid, entry in raw.get("providers", {}).items():
            if not isinstance(entry, Mapping):
                continue
            try:
                cfg = ApiProviderConfig.from_dict(str(pid), entry)
            except ValueError:
                continue
            if enabled_only and not cfg.enabled:
                continue
            out.append(cfg)
        return out

    def get_provider(self, provider_id: str) -> Optional[ApiProviderConfig]:
        raw = self._read_raw()
        entry = raw.get("providers", {}).get(provider_id)
        if not isinstance(entry, Mapping):
            return None
        try:
            return ApiProviderConfig.from_dict(provider_id, entry)
        except ValueError:
            return None

    def upsert_provider(
        self,
        config: ApiProviderConfig,
        *,
        preserve_existing_key: bool = True,
    ) -> ApiProviderConfig:
        raw = self._read_raw()
        providers = dict(raw.get("providers") or {})
        if preserve_existing_key and not config.api_key.strip():
            prev = providers.get(config.id)
            if isinstance(prev, Mapping) and str(prev.get("api_key") or "").strip():
                config.api_key = str(prev["api_key"]).strip()
        providers[config.id] = config.to_storage_dict()
        self._write_raw({"version": 1, "providers": providers})
        return config

    def delete_provider(self, provider_id: str) -> bool:
        raw = self._read_raw()
        providers = dict(raw.get("providers") or {})
        if provider_id not in providers:
            return False
        del providers[provider_id]
        self._write_raw({"version": 1, "providers": providers})
        return True

    def export_providers_json(self, *, include_masked_only: bool = True) -> Dict[str, Any]:
        providers_map: Dict[str, Any] = {}
        for cfg in self.list_providers():
            entry = cfg.to_storage_dict()
            if include_masked_only:
                entry["api_key"] = mask_secret(cfg.api_key)
            providers_map[cfg.id] = entry
        return {"version": 1, "providers": providers_map}

    def import_providers_json(
        self,
        data: Mapping[str, Any],
        *,
        replace: bool = False,
    ) -> List[ApiProviderConfig]:
        raw_providers = data.get("providers") if isinstance(data, Mapping) else None
        if not isinstance(raw_providers, Mapping):
            raise ValueError("JSON must contain a top-level 'providers' object.")

        existing_on_disk = dict(self._read_raw().get("providers") or {})
        current = {} if replace else dict(existing_on_disk)
        imported: List[ApiProviderConfig] = []
        for pid, entry in raw_providers.items():
            if not isinstance(entry, Mapping):
                continue
            cfg = ApiProviderConfig.from_dict(str(pid), entry)
            if not cfg.base_url:
                raise ValueError(f"Provider '{cfg.id}' is missing 'base_url'.")
            prev = existing_on_disk.get(cfg.id)
            if (not cfg.api_key or "•" in cfg.api_key) and isinstance(prev, Mapping):
                prev_key = str(prev.get("api_key") or "").strip()
                if prev_key:
                    cfg.api_key = prev_key
            current[cfg.id] = cfg.to_storage_dict()
            imported.append(cfg)

        self._write_raw({"version": 1, "providers": current})
        return imported


def test_api_provider(
    base_url: str,
    api_key: str = "",
    *,
    headers: Optional[Mapping[str, str]] = None,
    timeout: float = 15.0,
) -> Dict[str, Any]:
    """Test an OpenAI-compatible speech endpoint and discover models/voices."""
    if not (base_url or "").strip():
        return {"ok": False, "message": "Base URL is required.", "models": [], "voices": []}

    req_headers = _build_headers(api_key, headers)
    discovered_models: List[Dict[str, str]] = []
    discovered_voices: List[str] = []

    try:
        models_url = _build_url(base_url, "v1/models")
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            resp = client.get(models_url, headers=req_headers)
            if resp.status_code >= 400:
                detail = resp.text.strip()[:240]
                return {
                    "ok": False,
                    "message": f"HTTP {resp.status_code} from {models_url}: {detail or resp.reason_phrase}",
                    "models": [],
                    "voices": [],
                }
            payload = resp.json()
            data = payload.get("data") if isinstance(payload, Mapping) else None
            if isinstance(data, list):
                for entry in data:
                    if not isinstance(entry, Mapping):
                        continue
                    mid = str(entry.get("id") or "").strip()
                    if mid:
                        discovered_models.append(
                            {
                                "id": mid,
                                "name": str(entry.get("name") or mid).strip(),
                                "description": str(entry.get("description") or "").strip(),
                            }
                        )

            # Optional Kokoro-FastAPI / Speaches voice discovery endpoint
            try:
                voices_url = _build_url(base_url, "v1/audio/voices")
                v_resp = client.get(voices_url, headers=req_headers, timeout=min(5.0, timeout))
                if v_resp.status_code == 200:
                    v_data = v_resp.json()
                    raw_v = v_data.get("voices") if isinstance(v_data, Mapping) else v_data
                    if isinstance(raw_v, list):
                        for item in raw_v:
                            if isinstance(item, str) and item.strip():
                                discovered_voices.append(item.strip())
                            elif isinstance(item, Mapping) and item.get("id"):
                                discovered_voices.append(str(item["id"]).strip())
            except Exception:
                pass
    except Exception as exc:
        return {
            "ok": False,
            "message": f"Connection failed: {exc}",
            "models": [],
            "voices": [],
        }

    msg = f"Connected successfully ({len(discovered_models)} models discovered"
    if discovered_voices:
        msg += f", {len(discovered_voices)} voices discovered"
    msg += ")."
    return {
        "ok": True,
        "message": msg,
        "models": discovered_models,
        "voices": discovered_voices,
    }


def _split_api_text(text: str, split_pattern: Optional[str], max_chars: int = 3800) -> List[str]:
    cleaned = (text or "").strip()
    if not cleaned:
        return []
    if split_pattern:
        try:
            raw_parts = [p.strip() for p in re.split(split_pattern, cleaned) if p and p.strip()]
        except re.error:
            raw_parts = [p.strip() for p in cleaned.splitlines() if p.strip()]
    else:
        raw_parts = [p.strip() for p in cleaned.splitlines() if p.strip()]
    if not raw_parts:
        raw_parts = [cleaned]

    chunks: List[str] = []
    for part in raw_parts:
        if len(part) <= max_chars:
            chunks.append(part)
            continue
        sentences = _SENTENCE_BREAK_RE.split(part)
        buf = ""
        for sent in sentences:
            if not sent:
                continue
            if len(sent) > max_chars:
                if buf:
                    chunks.append(buf)
                    buf = ""
                for i in range(0, len(sent), max_chars):
                    chunks.append(sent[i : i + max_chars])
                continue
            candidate = f"{buf} {sent}".strip() if buf else sent
            if len(candidate) <= max_chars:
                buf = candidate
            else:
                if buf:
                    chunks.append(buf)
                buf = sent
        if buf:
            chunks.append(buf)
    return chunks


def _decode_audio_to_24k_mono(raw_bytes: bytes) -> np.ndarray:
    """Decode WAV/FLAC/MP3/OGG bytes into mono float32 samples at 24000 Hz."""
    audio: Optional[np.ndarray] = None
    sr = SAMPLE_RATE
    try:
        data, read_sr = sf.read(io.BytesIO(raw_bytes), dtype="float32", always_2d=False)
        audio = np.asarray(data, dtype=np.float32)
        sr = int(read_sr)
    except Exception:
        try:
            from abogen.domain.audio_sink import _ensure_ffmpeg

            _ensure_ffmpeg()
        except Exception:
            pass
        proc = subprocess.Popen(
            [
                "ffmpeg",
                "-y",
                "-i",
                "pipe:0",
                "-f",
                "f32le",
                "-ar",
                str(SAMPLE_RATE),
                "-ac",
                "1",
                "pipe:1",
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        out, err = proc.communicate(input=raw_bytes)
        if proc.returncode != 0 or not out:
            raise EngineError(
                f"Failed to decode API audio response: {err.decode('utf-8', 'ignore')[:200]}"
            )
        return np.frombuffer(out, dtype=np.float32)

    if audio.ndim > 1:
        audio = audio.mean(axis=1).astype(np.float32)
    else:
        audio = audio.astype(np.float32)

    if sr != SAMPLE_RATE and audio.size > 0:
        target_len = max(1, int(round(audio.shape[0] * (SAMPLE_RATE / float(sr)))))
        old_idx = np.linspace(0.0, 1.0, num=audio.shape[0], endpoint=False)
        new_idx = np.linspace(0.0, 1.0, num=target_len, endpoint=False)
        audio = np.interp(new_idx, old_idx, audio).astype(np.float32)

    return np.ascontiguousarray(audio, dtype=np.float32)


class OpenAICompatibleSession(EngineSession):
    """Stateful synthesis session calling an OpenAI-compatible ``/audio/speech`` endpoint."""

    def __init__(self, config: ApiProviderConfig, *, default_model: Optional[str] = None) -> None:
        self._config = config
        self._default_model = (default_model or config.default_model or config.resolved_models()[0].id).strip()
        self._client = httpx.Client(timeout=config.timeout, follow_redirects=True)

    def synthesize(self, request: SynthesisRequest) -> SynthesizedAudio:
        params = request.parameters.values
        speed = float(params.get("speed", 1.0) or 1.0)
        speed = max(0.25, min(4.0, speed))
        split_pattern = params.get("split_pattern")
        model_id = str(params.get("model") or self._default_model or "tts-1").strip()
        voice_id = str(request.voice.key or self._config.default_voice or "alloy").strip()

        chunks = _split_api_text(request.text, split_pattern)
        if not chunks:
            return SynthesizedAudio(
                data=b"",
                format=AudioFormat(mime="audio/pcm", extension="pcm"),
                duration=Duration(seconds=0.0),
                segments=(),
            )

        url = _build_url(self._config.base_url, "v1/audio/speech")
        headers = _build_headers(self._config.api_key, self._config.headers)

        segments: List[AudioSegment] = []
        audio_parts: List[np.ndarray] = []
        total_seconds = 0.0

        for chunk_text in chunks:
            payload = {
                "model": model_id,
                "input": chunk_text,
                "voice": voice_id,
                "speed": speed,
                "response_format": "wav",
            }
            try:
                resp = self._client.post(url, headers=headers, json=payload)
            except Exception as exc:
                raise EngineError(f"{self._config.name} API request failed: {exc}") from exc

            if resp.status_code >= 400:
                detail = resp.text.strip()[:300]
                raise EngineError(
                    f"{self._config.name} returned HTTP {resp.status_code}: {detail or resp.reason_phrase}"
                )

            samples = _decode_audio_to_24k_mono(resp.content)
            pcm = samples.tobytes()
            total_seconds += samples.shape[0] / float(SAMPLE_RATE)
            audio_parts.append(samples)
            segments.append(
                AudioSegment(
                    graphemes=chunk_text,
                    audio=pcm,
                    sample_rate=SAMPLE_RATE,
                    tokens=(),
                )
            )

        merged_pcm = np.concatenate(audio_parts).tobytes() if audio_parts else b""
        return SynthesizedAudio(
            data=merged_pcm,
            format=AudioFormat(mime="audio/pcm", extension="pcm"),
            duration=Duration(seconds=total_seconds),
            segments=tuple(segments),
        )

    def dispose(self) -> None:
        try:
            self._client.close()
        except Exception:
            pass


class OpenAICompatibleTTSEngine(Engine):
    """TTS Engine backed by an OpenAI-compatible HTTP speech endpoint."""

    def __init__(self, config: ApiProviderConfig, *, default_model: Optional[str] = None) -> None:
        self._config = config
        self._default_model = default_model

    def listVoices(self, source_id: str) -> List[VoiceManifest]:
        del source_id
        return [VoiceManifest(id=v, name=v, tags=("api",)) for v in self._config.resolved_voices()]

    def supportedFormats(self) -> List[AudioFormat]:
        return [AudioFormat(mime="audio/pcm", extension="pcm")]

    def createSession(self) -> EngineSession:
        return OpenAICompatibleSession(self._config, default_model=self._default_model)

    def dispose(self) -> None:
        return None


def build_api_provider_manifest(cfg: ApiProviderConfig) -> PluginManifest:
    """Build a :class:`PluginManifest` representing a configured API provider."""
    voices = tuple(
        VoiceManifest(id=v, name=v, tags=("api", cfg.id))
        for v in cfg.resolved_voices()
    )
    return PluginManifest(
        id=cfg.id,
        name=cfg.name,
        version="1.0.0",
        api_version="1.0",
        description=cfg.description or f"OpenAI-compatible API ({cfg.base_url})",
        author="API Provider",
        capabilities=("voice_list",),
        requires=RequirementManifest(internet=True),
        engine=EngineManifest(
            voiceSources=(
                VoiceSourceManifest(
                    id="builtin",
                    name="API Voices",
                    type="list",
                    config={"base_url": cfg.base_url},
                ),
            ),
            parameters=(
                ParameterManifest(
                    id="speed",
                    name="Speed",
                    description="Speech speed multiplier",
                    type="float",
                    default=1.0,
                    min=0.25,
                    max=4.0,
                    step=0.05,
                ),
            ),
            audioFormats=(AudioFormatManifest(mime="audio/wav", extension="wav"),),
        ),
        voices=voices,
    )


def build_api_provider_factory(
    cfg: ApiProviderConfig,
) -> Callable[[HostContext, Path | None, EngineConfig], Engine]:
    """Return a ``create_engine`` factory bound to ``cfg``."""

    def _create_engine(
        context: HostContext,
        model_path: Path | None,
        config: EngineConfig,
    ) -> Engine:
        del context, model_path
        return OpenAICompatibleTTSEngine(cfg, default_model=config.model)

    return _create_engine


__all__ = [
    "API_PROVIDER_PRESETS",
    "ApiModelEntry",
    "ApiProviderConfig",
    "ApiProviderStore",
    "OpenAICompatibleSession",
    "OpenAICompatibleTTSEngine",
    "build_api_provider_factory",
    "build_api_provider_manifest",
    "get_api_providers_path",
    "mask_secret",
    "resolve_secret_value",
    "test_api_provider",
]
