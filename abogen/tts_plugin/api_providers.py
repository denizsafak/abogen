"""JSON-configured API TTS provider registry and synthesizer adapters.

Allows users to add, configure, test, and export/import remote or local
speech APIs (OpenAI, Kokoro-FastAPI, Speaches, Groq, ElevenLabs, Azure
Speech, Google Cloud, Cartesia, Deepgram, or any custom
``/v1/audio/speech`` endpoint) without writing Python plugin code.

Each provider style lives behind one adapter (:class:`ApiAdapter`):
the preset only chooses the adapter plus its catalogue data (models,
voices, guidance). Adapters own chunking to the provider's per-request
limit, retries with backoff, voice discovery, and request/response
shapes, so no provider-specific code leaks into shared paths.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Iterator, List, Mapping, Optional, Tuple
from urllib import parse
from xml.sax.saxutils import escape as _xml_escape

import httpx
import numpy as np
import soundfile as sf

from abogen.application.settings_service import (
    env_reference_name as _env_reference_name,
    is_env_reference as _shared_is_env_reference,
)
from abogen.domain.audio_buffer import SAMPLE_RATE, resample_audio_array
from abogen.domain.audio_decode import AudioDecodeError, decode_audio_to_mono
from abogen.domain.url_guard import (
    assert_fetch_url,
    join_api_url,
    origin_changed,
    strip_userinfo,
    validate_base_url,
    with_bearer_auth,
)
from abogen.tts_plugin.engine import Engine, EngineSession
from abogen.tts_plugin.errors import EngineError
from abogen.tts_plugin.host_context import HostContext
from abogen.tts_plugin.speed import apply_tempo, apply_tempo_many, split_speed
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
            "marin",
            "cedar",
        ],
        "adapter": "openai-compatible",
        "max_chars": 3800,
        "docs_url": "https://platform.openai.com/docs/guides/text-to-speech",
        "key_url": "https://platform.openai.com/api-keys",
        "key_help": "Paste your OpenAI API key (starts with sk-). Marin and cedar are the highest-quality voices and only work with gpt-4o-mini-tts; tts-1 and tts-1-hd use the smaller voice set.",
        "common_errors": [
            {"status": "401", "fix": "Wrong or revoked API key. Create a new key in the OpenAI dashboard settings."},
            {"status": "404", "fix": "Model or voice not found for this model: marin/cedar need gpt-4o-mini-tts."},
            {"status": "429", "fix": "Rate limit or insufficient quota. Wait, or add billing/raise limits in the dashboard."},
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
        "adapter": "openai-compatible",
        "max_chars": 3800,
        "docs_url": "https://github.com/remsky/Kokoro-FastAPI",
        "key_help": "No key needed for a default local server. If the server was started with API_KEYS set, paste one of those keys here.",
        "local_note": "Start it with Docker: docker run -p 8880:8880 ghcr.io/remsky/kokoro-fastapi-cpu:latest (or the -gpu image). From inside another Docker container, localhost points at that container, not your host - use host.docker.internal:8880 or the service name instead. Test & Fetch loads the full voice list from /v1/audio/voices.",
        "common_errors": [
            {"status": "connection", "fix": "Server unreachable: is Kokoro-FastAPI running on port 8880? Check the Docker container is up."},
            {"status": "401", "fix": "The server requires an API key (API_KEYS env var). Paste one of its keys into the API key field."},
            {"status": "404 /v1/audio/voices", "fix": "Older server version without the voices endpoint. The preset voices still work for synthesis."},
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
        "adapter": "openai-compatible",
        "max_chars": 3800,
        "docs_url": "https://speaches.ai/usage/text-to-speech/",
        "key_help": "No key needed: Speaches does not require authentication by default.",
        "local_note": "Start it with Docker: docker run --rm -p 8000:8000 ghcr.io/speaches-ai/speaches:latest-cpu, then download a TTS model with: uvx speaches-cli model download speaches-ai/Kokoro-82M-v1.0-ONNX. From inside another Docker container, use host.docker.internal:8000 or the service name instead of localhost. OpenAI SDKs need a non-empty API key value, but this app sends none.",
        "common_errors": [
            {"status": "connection", "fix": "Server unreachable: is Speaches running on port 8000?"},
            {"status": "404 model", "fix": "Model not downloaded yet. Run the speaches-cli model download command from the local note, then test again."},
        ],
    },
    "groq": {
        "id": "groq",
        "name": "Groq",
        "description": "Canopy Labs Orpheus speech synthesis on Groq (English and Saudi Arabic)",
        "base_url": "https://api.groq.com/openai/v1",
        "env_hint": "GROQ_API_KEY",
        "default_model": "canopylabs/orpheus-v1-english",
        "default_voice": "troy",
        "models": [
            {
                "id": "canopylabs/orpheus-v1-english",
                "name": "Orpheus v1 English",
                "description": "Expressive English TTS with vocal direction support",
            },
            {
                "id": "canopylabs/orpheus-arabic-saudi",
                "name": "Orpheus Arabic (Saudi)",
                "description": "Authentic Saudi dialect synthesis",
            },
        ],
        "voices": [
            "austin",
            "autumn",
            "daniel",
            "diana",
            "hannah",
            "troy",
            "abdullah",
            "aisha",
            "fahad",
            "lulwa",
            "noura",
            "sultan",
        ],
        "adapter": "openai-compatible",
        "max_chars": 180,
        "docs_url": "https://console.groq.com/docs/text-to-speech/orpheus",
        "key_url": "https://console.groq.com/keys",
        "key_help": "Paste your Groq API key. Note: Groq accepts at most 200 characters per request, so long chapters are sent as many small requests automatically.",
        "common_errors": [
            {"status": "401", "fix": "Wrong API key. Create one at console.groq.com/keys."},
            {"status": "404 model", "fix": "The old playai-tts model was retired. Switch the model to canopylabs/orpheus-v1-english (and the voice to one of the Orpheus voices)."},
            {"status": "429", "fix": "Rate limit reached. Orpheus allows few requests per minute on the free tier, so long books take a while; retries happen automatically."},
        ],
    },
    "elevenlabs": {
        "id": "elevenlabs",
        "name": "ElevenLabs",
        "description": "ElevenLabs cloud voices (Multilingual v2 is the long-form narration favourite)",
        "base_url": "https://api.elevenlabs.io",
        "env_hint": "ELEVENLABS_API_KEY",
        "default_model": "eleven_multilingual_v2",
        "default_voice": "21m00Tcm4TlvDq8ikWAM",
        "models": [
            {
                "id": "eleven_multilingual_v2",
                "name": "Eleven Multilingual v2",
                "description": "Most stable on long-form generations (10,000 chars per request)",
            },
            {
                "id": "eleven_v4",
                "name": "Eleven v4",
                "description": "Most emotive model (100,000 chars per request)",
            },
            {
                "id": "eleven_flash_v2_5",
                "name": "Eleven Flash v2.5",
                "description": "Fast and cheap (40,000 chars per request)",
            },
            {
                "id": "eleven_v3",
                "name": "Eleven v3",
                "description": "Expressive dialogue model (5,000 chars per request)",
            },
        ],
        "voices": ["21m00Tcm4TlvDq8ikWAM"],
        "adapter": "elevenlabs",
        "max_chars": 4500,
        "docs_url": "https://elevenlabs.io/docs/api-reference/text-to-speech/convert",
        "key_url": "https://elevenlabs.io/app/settings/api-keys",
        "key_help": "Paste your ElevenLabs API key (sent in the xi-api-key header). Test & Fetch replaces the starter voice with the voices on your account, including any clones.",
        "common_errors": [
            {"status": "401", "fix": "Wrong API key, or the key lacks text-to-speech permission. Copy a fresh key from the ElevenLabs API keys page."},
            {"status": "429", "fix": "Character quota or concurrency limit reached for your plan tier. Wait for the reset or upgrade the plan."},
            {"status": "404 voice", "fix": "Voice ID not on your account. Run Test & Fetch to load your account's voice IDs."},
        ],
    },
    "azure_speech": {
        "id": "azure_speech",
        "name": "Azure Speech",
        "description": "Microsoft Azure neural voices - the same catalogue Edge Read Aloud uses, via the official API (100+ languages, per-character billing)",
        "base_url": "https://eastus.tts.speech.microsoft.com",
        "env_hint": "AZURE_SPEECH_KEY",
        "default_model": "azure-speech",
        "default_voice": "en-US-JennyNeural",
        "models": [
            {
                "id": "azure-speech",
                "name": "Azure Speech standard voices",
                "description": "The voice itself carries the model; pick voices after Test & Fetch",
            },
        ],
        "voices": ["en-US-JennyNeural", "en-US-GuyNeural", "en-GB-SoniaNeural"],
        "adapter": "azure-speech",
        "max_chars": 1500,
        "docs_url": "https://learn.microsoft.com/en-us/azure/ai-services/speech-service/rest-text-to-speech",
        "key_url": "https://portal.azure.com/#create/Microsoft.CognitiveServicesSpeechServices",
        "key_help": "Paste your Speech resource key (sent in the Ocp-Apim-Subscription-Key header). The region in the base URL host must match the resource region - your portal Keys and Endpoint page shows both.",
        "common_errors": [
            {"status": "401", "fix": "Key does not match this region/endpoint. Copy the key and endpoint from the same Speech resource."},
            {"status": "400 SSML", "fix": "Voice name or language mismatch. Run Test & Fetch and pick a voice from the fetched list."},
            {"status": "429", "fix": "Quota exceeded for the resource tier. Check usage in the Azure portal."},
        ],
    },
    "google_ai_studio": {
        "id": "google_ai_studio",
        "name": "Google AI Studio (Gemini TTS)",
        "description": "Gemini text-to-speech from Google AI Studio (expressive, 130+ languages, studio voices)",
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "env_hint": "GEMINI_API_KEY",
        "default_model": "gemini-3.8-flash-tts",
        "default_voice": "Kore",
        "models": [
            {
                "id": "gemini-3.8-flash-tts",
                "name": "Gemini 3.8 Flash TTS",
                "description": "Maximum fidelity and expressive control; built for long-form narration",
            },
            {
                "id": "gemini-3.8-flash-lite-tts",
                "name": "Gemini 3.8 Flash-Lite TTS",
                "description": "Fast, cost-efficient workhorse for bulk production",
            },
            {
                "id": "gemini-3.1-flash-tts-preview",
                "name": "Gemini 3.1 Flash TTS Preview",
                "description": "Previous flash preview model",
            },
            {
                "id": "gemini-2.5-pro-preview-tts",
                "name": "Gemini 2.5 Pro Preview TTS",
                "description": "Previous pro preview model",
            },
        ],
        "voices": [
            "Zephyr",
            "Puck",
            "Charon",
            "Kore",
            "Fenrir",
            "Leda",
            "Orus",
            "Aoede",
            "Callirrhoe",
            "Autonoe",
            "Enceladus",
            "Iapetus",
            "Umbriel",
            "Algieba",
            "Despina",
            "Erinome",
            "Algenib",
            "Rasalgethi",
            "Laomedeia",
            "Achernar",
            "Alnilam",
            "Schedar",
            "Gacrux",
            "Pulcherrima",
            "Achird",
            "Zubenelgenubi",
            "Vindemiatrix",
            "Sadachbia",
            "Sadaltager",
            "Sulafat",
        ],
        "adapter": "google-ai-studio",
        "max_chars": 4000,
        "docs_url": "https://ai.google.dev/gemini-api/docs/speech-generation",
        "key_url": "https://aistudio.google.com/apikey",
        "key_help": "Paste a Gemini API key from Google AI Studio (or set GEMINI_API_KEY in .env). Voices are language-agnostic - the model detects the input language. There is no speed setting; pacing is part of the voice's delivery.",
        "common_errors": [
            {"status": "400 API key", "fix": "Key invalid or Gemini API not enabled for the project. Create a fresh key in AI Studio."},
            {"status": "404 model", "fix": "Model name not available to this key/region. Use gemini-3.8-flash-tts or run Test & Fetch to list your models."},
            {"status": "429", "fix": "Per-minute quota reached for the model (free tier is small). The app retries automatically; paid tiers raise the limit."},
        ],
    },
    "google_cloud": {
        "id": "google_cloud",
        "name": "Google Cloud Text-to-Speech",
        "description": "Google Cloud neural and Studio voices (API key auth, 5,000 bytes per request)",
        "base_url": "https://texttospeech.googleapis.com",
        "env_hint": "GOOGLE_API_KEY",
        "default_model": "google-cloud-tts",
        "default_voice": "en-US-Neural2-C",
        "models": [
            {
                "id": "google-cloud-tts",
                "name": "Cloud Text-to-Speech",
                "description": "Voice names (for example en-US-Neural2-C) select the actual voice",
            },
        ],
        "voices": ["en-US-Neural2-C", "en-GB-Neural2-A", "en-US-Wavenet-D"],
        "adapter": "google-cloud",
        "max_chars": 4500,
        "docs_url": "https://cloud.google.com/text-to-speech/docs",
        "key_url": "https://console.cloud.google.com/apis/credentials",
        "key_help": "Paste a Google Cloud API key with the Cloud Text-to-Speech API enabled (sent in the x-goog-api-key header). Billing must be enabled on the project. Long text is chunked to Google's 5,000-byte request limit automatically.",
        "common_errors": [
            {"status": "401/403", "fix": "API key invalid, Text-to-Speech API not enabled, or billing disabled on the project."},
            {"status": "400 voice", "fix": "Voice name not available for its language code. Run Test & Fetch and choose from the fetched voices."},
            {"status": "429", "fix": "Per-minute request quota for the voice family reached (see quotas in the Cloud console)."},
        ],
    },
    "cartesia": {
        "id": "cartesia",
        "name": "Cartesia",
        "description": "Cartesia Sonic voices (fast, expressive, 44 languages on Sonic 3.6)",
        "base_url": "https://api.cartesia.ai",
        "env_hint": "CARTESIA_API_KEY",
        "default_model": "sonic-3.6",
        "default_voice": "db6b0ed5-d5d3-463d-ae85-518a07d3c2b4",
        "models": [
            {
                "id": "sonic-3.6",
                "name": "Sonic 3.6",
                "description": "Most natural Cartesia model (44 languages)",
            },
            {
                "id": "sonic-3.5",
                "name": "Sonic 3.5",
                "description": "Previous Sonic generation",
            },
            {
                "id": "sonic-3",
                "name": "Sonic 3",
                "description": "Sonic 3 with generation controls",
            },
            {
                "id": "sonic-latest",
                "name": "Sonic latest",
                "description": "Always the newest stable Sonic snapshot",
            },
        ],
        "voices": [
            "db6b0ed5-d5d3-463d-ae85-518a07d3c2b4",
            "47c38ca4-5f35-497b-b1a3-415245fb35e1",
            "9626c31c-bec5-4cca-baa8-f8ba9e84c8bc",
        ],
        "adapter": "cartesia",
        "max_chars": 4000,
        "docs_url": "https://docs.cartesia.ai/api-reference/tts/bytes",
        "key_url": "https://play.cartesia.ai/keys",
        "key_help": "Paste your Cartesia API key (starts with sk_car_). Test & Fetch loads the voices available to your account from the Voice Library.",
        "common_errors": [
            {"status": "401", "fix": "Wrong API key. Create one at play.cartesia.ai/keys."},
            {"status": "404 voice", "fix": "Voice ID not accessible to this account. Run Test & Fetch to load your voices."},
            {"status": "400 version", "fix": "Cartesia-Version header rejected. This app sends the current documented version (2026-08-14)."},
        ],
    },
    "deepgram": {
        "id": "deepgram",
        "name": "Deepgram Aura",
        "description": "Deepgram Aura-2 voices (voice is the model name, 2,000 chars per request)",
        "base_url": "https://api.deepgram.com",
        "env_hint": "DEEPGRAM_API_KEY",
        "default_model": "aura-2",
        "default_voice": "aura-2-thalia-en",
        "models": [
            {
                "id": "aura-2",
                "name": "Aura-2",
                "description": "The selected voice name (for example aura-2-thalia-en) is the model sent to Deepgram",
            },
        ],
        "voices": [
            "aura-2-thalia-en",
            "aura-2-andromeda-en",
            "aura-2-helena-en",
            "aura-2-apollo-en",
            "aura-2-arcas-en",
            "aura-2-aries-en",
            "aura-2-asteria-en",
            "aura-2-athena-en",
            "aura-2-cordelia-en",
            "aura-2-draco-en",
        ],
        "adapter": "deepgram",
        "max_chars": 1800,
        "docs_url": "https://developers.deepgram.com/docs/text-to-speech",
        "key_url": "https://console.deepgram.com/",
        "key_help": "Paste your Deepgram API key (sent as Authorization: Token). Deepgram has no voices endpoint, so Test & Fetch runs one tiny paid request (the word Hello) to verify the key, and the preset voice list is used.",
        "common_errors": [
            {"status": "401", "fix": "Wrong API key. Create one in the Deepgram console under API Keys."},
            {"status": "413", "fix": "Text over the 2,000-character Aura limit. This app chunks to 1,800 characters, so this should not happen unless the limit was lowered."},
            {"status": "404 model", "fix": "Unknown Aura voice name. Use a full model-style name such as aura-2-thalia-en."},
        ],
    },
    "localai": {
        "id": "localai",
        "name": "LocalAI (Local)",
        "description": "Self-hosted OpenAI-compatible LocalAI TTS server (Piper, Bark, Coqui, Kokoro backends)",
        "base_url": "http://localhost:8080/v1",
        "env_hint": "",
        "default_model": "tts-1",
        "default_voice": "alloy",
        "models": [
            {
                "id": "tts-1",
                "name": "LocalAI Default TTS",
                "description": "Run Test & Fetch to load models installed on your LocalAI server",
            },
        ],
        "voices": ["alloy", "echo", "nova"],
        "adapter": "openai-compatible",
        "max_chars": 3800,
        "docs_url": "https://localai.io/features/text-to-audio/",
        "key_help": "Leave blank unless your LocalAI instance has API_KEY authentication enabled.",
        "local_note": "Start LocalAI on port 8080 and install a TTS model. If Abogen runs in Docker, use host.docker.internal:8080 or the container service name.",
        "common_errors": [
            {"status": "connection", "fix": "Server unreachable: confirm LocalAI is listening on port 8080."},
            {"status": "404 model", "fix": "Model not installed in LocalAI. Run Test & Fetch to discover loaded models."},
        ],
    },
    "replicate_kokoro": {
        "id": "replicate_kokoro",
        "name": "Replicate (Kokoro-82M)",
        "description": "Cloud Kokoro-82M hosted on Replicate (pay-per-prediction, zero local GPU)",
        "base_url": "https://api.replicate.com/v1",
        "env_hint": "REPLICATE_API_TOKEN",
        "default_model": "jaaari/kokoro-82m:f559560eb822dc509045f3921a1921234918b91739db4bf3daab2169b71c7a13",
        "default_voice": "af_bella",
        "models": [
            {
                "id": "jaaari/kokoro-82m:f559560eb822dc509045f3921a1921234918b91739db4bf3daab2169b71c7a13",
                "name": "Kokoro 82M (Replicate)",
                "description": "Hosted Kokoro-82M prediction model",
            },
        ],
        "voices": [
            "af_alloy", "af_aoede", "af_bella", "af_jessica", "af_kore", "af_nicole",
            "af_nova", "af_river", "af_sarah", "af_sky", "am_adam", "am_echo",
            "am_eric", "am_fenrir", "am_liam", "am_michael", "am_onyx", "am_puck",
            "bf_alice", "bf_emma", "bf_isabella", "bf_lily", "bm_daniel", "bm_fable",
            "bm_george", "bm_lewis", "ff_siwis", "hf_alpha", "hf_beta", "hm_omega",
            "hm_psi", "if_sara", "im_nicola", "jf_alpha", "jf_gongitsune", "jf_nezumi",
            "jf_tebukuro", "jm_kumo", "zf_xiaobei", "zf_xiaoni", "zf_xiaoxiao",
            "zf_xiaoyi", "zm_yunjian", "zm_yunxi", "zm_yunxia", "zm_yunyang",
        ],
        "adapter": "replicate",
        "max_chars": 2500,
        "docs_url": "https://replicate.com/docs/reference/http",
        "key_url": "https://replicate.com/account/api-tokens",
        "key_help": "Paste your Replicate API token (starts with r8_). Predictions are billed per run on Replicate.",
        "common_errors": [
            {"status": "401", "fix": "Invalid Replicate API token. Generate one at replicate.com/account/api-tokens."},
            {"status": "402", "fix": "Replicate billing or credits required for predictions."},
            {"status": "429", "fix": "Replicate rate limit hit; retries run automatically."},
        ],
    },
    "replicate_chatterbox": {
        "id": "replicate_chatterbox",
        "name": "Replicate (Chatterbox Turbo)",
        "description": "Hosted Resemble AI Chatterbox Turbo on Replicate (pay-per-prediction, zero local VRAM)",
        "base_url": "https://api.replicate.com/v1",
        "env_hint": "REPLICATE_API_TOKEN",
        "default_model": "resemble-ai/chatterbox-turbo",
        "default_voice": "default",
        "models": [
            {
                "id": "resemble-ai/chatterbox-turbo",
                "name": "Chatterbox Turbo (Replicate)",
                "description": "Low-latency hosted Chatterbox Turbo model",
            },
        ],
        "voices": ["default"],
        "adapter": "replicate",
        "max_chars": 1200,
        "docs_url": "https://replicate.com/resemble-ai/chatterbox-turbo",
        "key_url": "https://replicate.com/account/api-tokens",
        "key_help": "Paste your Replicate API token (starts with r8_). Text is sent to Replicate for synthesis.",
        "common_errors": [
            {"status": "401", "fix": "Invalid Replicate API token."},
            {"status": "402", "fix": "Replicate billing or credits required."},
        ],
    },
    "breeze_api": {
        "id": "breeze_api",
        "name": "BreezeBlue API",
        "description": "Hosted BreezeBlue TTS-2 API (English/Chinese; commercial outputs require active paid plan)",
        "base_url": "https://api.breeze.blue/v1",
        "env_hint": "BREEZE_API_KEY",
        "default_model": "breeze-tts-2",
        "default_voice": "default",
        "models": [
            {
                "id": "breeze-tts-2",
                "name": "Breeze TTS 2",
                "description": "BreezeBlue hosted speech model",
            },
        ],
        "voices": ["default"],
        "adapter": "breeze-api",
        "max_chars": 2000,
        "docs_url": "https://breezeblue.ai",
        "key_url": "https://breezeblue.ai",
        "key_help": "Paste your BreezeBlue API key (sent in the xi-api-key header). Note: commercial outputs require an active paid BreezeBlue subscription at generation time.",
        "common_errors": [
            {"status": "401", "fix": "Invalid BreezeBlue API key."},
            {"status": "402", "fix": "Insufficient BreezeBlue credits or inactive subscription."},
        ],
    },
    "custom": {
        "id": "custom",
        "name": "Custom OpenAI-Compatible",
        "description": "Any OpenAI-compatible /v1/audio/speech endpoint",
        "base_url": "",
        "env_hint": "",
        "default_model": "",
        "default_voice": "alloy",
        "models": [],
        "voices": ["alloy"],
        "adapter": "openai-compatible",
        "max_chars": 3800,
        "docs_url": "",
        "key_help": "Paste the endpoint API key, or an environment reference such as {env:MY_API_KEY}. Leave blank for local servers that need no key.",
        "common_errors": [],
    },
}


#: Adapter ids understood by :func:`get_adapter`.
ADAPTER_IDS = (
    "openai-compatible",
    "elevenlabs",
    "azure-speech",
    "google-cloud",
    "google-ai-studio",
    "cartesia",
    "deepgram",
    "replicate",
    "breeze-api",
)

#: Legacy preset ids that resolve to a current preset key.
_PRESET_ALIASES = {"custom_api": "custom"}


def resolve_preset_id(preset: str) -> str:
    """Normalize a preset id to its dictionary key (legacy ids included)."""
    key = (preset or "").strip().lower()
    return _PRESET_ALIASES.get(key, key)


def get_api_provider_preset(preset: str) -> Optional[Dict[str, Any]]:
    """Return the preset entry for ``preset``, resolving legacy ids.

    Presets are keyed by their own id. Older saved providers used
    ``custom_api`` for the entry keyed ``custom``; that lookup still
    resolves so the metadata is never lost.
    """
    entry = API_PROVIDER_PRESETS.get(resolve_preset_id(preset))
    return entry if isinstance(entry, dict) else None


_log = logging.getLogger("abogen.tts_plugin.api_providers")
_warned_blocked_env: set = set()


def is_env_reference(raw: str) -> bool:
    """True when ``raw`` is exactly a ``{env:VAR}`` or ``$VAR`` reference."""
    return _shared_is_env_reference(raw)


def _resolve_env_name(name: str) -> str:
    # ``ABOGEN_*`` variables hold this server's own secrets (above all
    # the sign-in token): a provider config referencing them and
    # pointing at an attacker server would exfiltrate the process
    # environment to that server, so they never resolve.
    if name.upper().startswith("ABOGEN_"):
        if name not in _warned_blocked_env:
            _warned_blocked_env.add(name)
            _log.warning(
                "Refusing to resolve environment reference %s for a provider "
                "secret (ABOGEN_* variables are never exposed to providers)",
                name,
            )
        return ""
    return os.environ.get(name, "").strip()


def resolve_secret_value(raw: str) -> str:
    """Resolve environment variable ``{env:VAR}`` or ``$VAR`` secret references."""
    trimmed = (raw or "").strip()
    if not trimmed:
        return ""
    name = _env_reference_name(trimmed)
    if name:
        return _resolve_env_name(name)
    return trimmed


def provider_secret_env_references(
    api_key: Any = "",
    headers: Optional[Mapping[str, Any]] = None,
) -> List[str]:
    """Return any secret fields that are environment variable references.

    Provider API writes and imported backups reject these so untrusted
    input cannot point a provider at arbitrary host environment variables.
    The resolver remains available for operator-owned local config files.
    """
    fields: List[str] = []
    if is_env_reference(str(api_key or "")):
        fields.append("api_key")
    if isinstance(headers, Mapping):
        for name, value in headers.items():
            if is_env_reference(str(value or "")):
                fields.append(f"headers.{name}")
    return fields


_SENSITIVE_HEADER_TOKENS = frozenset({
    "authorization",
    "auth",
    "token",
    "secret",
    "password",
    "passwd",
    "credential",
    "credentials",
    "cookie",
    "key",
    "apikey",
})


def is_sensitive_header_name(name: str) -> bool:
    """True when a custom header name looks like it carries a secret.

    Matches whole ``-``/``_`` separated tokens (``x-goog-api-key``,
    ``Ocp-Apim-Subscription-Key``, ``X-Custom-Auth``) rather than a
    fixed denylist, so provider-specific key headers are covered.
    """
    tokens = {t for t in re.split(r"[^a-z0-9]+", (name or "").strip().lower()) if t}
    return bool(tokens & _SENSITIVE_HEADER_TOKENS)


def mask_headers(headers: Mapping[str, str]) -> Dict[str, str]:
    """Mask values of secret-looking headers; env references stay readable."""
    return {
        str(k): (mask_secret(str(v)) if is_sensitive_header_name(str(k)) else str(v))
        for k, v in (headers or {}).items()
    }


def mask_secret(raw: str) -> str:
    """Mask literal API keys while preserving ``{env:VAR}`` and ``$VAR`` references."""
    trimmed = (raw or "").strip()
    if not trimmed:
        return ""
    if is_env_reference(trimmed):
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
    return join_api_url(base_url, path)


def _build_headers(api_key: str, extra_headers: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    headers: Dict[str, str] = {
        "Content-Type": "application/json",
        "Accept": "application/json, audio/wav, audio/mpeg, application/octet-stream",
    }
    if extra_headers:
        for k, v in extra_headers.items():
            if str(k).strip():
                headers[str(k).strip()] = resolve_secret_value(str(v))
    return with_bearer_auth(headers, resolve_secret_value(api_key))


def _coerce_max_chars(raw: Any) -> int:
    """Per-request character/byte chunk limit from config (0 = adapter default)."""
    try:
        value = int(raw or 0)
    except (TypeError, ValueError):
        return 0
    return value if 0 < value <= 100_000 else 0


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


def _fallback_models_for_config(cfg: "ApiProviderConfig") -> List[Dict[str, str]]:
    """Configured models, else the preset catalogue, as discovery fallback.

    Used when a server has no ``/v1/models`` endpoint. The preset list is
    preferred for known presets because it carries friendly names; a
    custom provider falls back to its own configured model.
    """
    preset = get_api_provider_preset(cfg.preset)
    if cfg.models:
        return [entry.to_dict() for entry in cfg.models]
    preset_models = preset.get("models") if preset else None
    if isinstance(preset_models, list) and preset_models:
        out: List[Dict[str, str]] = []
        for raw in preset_models:
            entry = ApiModelEntry.from_any(raw)
            if entry is not None:
                out.append(entry.to_dict())
        if out:
            return out
    return [entry.to_dict() for entry in cfg.resolved_models()]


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
    adapter: str = ""
    max_chars: int = 0
    provider_params: Dict[str, Any] = field(default_factory=dict)

    def adapter_id(self) -> str:
        """Resolve the adapter id: explicit adapter, preset default, kind, else OpenAI-compatible."""
        if self.adapter.strip():
            return self.adapter.strip().lower()
        preset = get_api_provider_preset(self.preset)
        if preset and preset.get("adapter"):
            return str(preset["adapter"]).lower()
        kind = (self.kind or "").strip().lower()
        if kind in ADAPTER_IDS:
            return kind
        return "openai-compatible"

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
            "adapter": self.adapter_id(),
            "max_chars": self.max_chars,
            "provider_params": dict(self.provider_params),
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
            "headers": mask_headers(self.headers),
            "timeout": self.timeout,
            "enabled": self.enabled,
            "preset": self.preset,
            "adapter": self.adapter_id(),
            "max_chars": self.max_chars,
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

        raw_preset = str(data.get("preset") or "").strip()
        preset_id = resolve_preset_id(raw_preset)
        preset_entry = API_PROVIDER_PRESETS.get(preset_id) or {}
        # Presets own the safe per-request limit (for example Groq
        # Orpheus allows 200 characters). Configurations that omit it
        # must inherit it instead of the adapter's 3800-char default.
        max_chars = _coerce_max_chars(data.get("max_chars"))
        if max_chars <= 0:
            max_chars = _coerce_max_chars(preset_entry.get("max_chars"))

        raw_provider_params = data.get("provider_params")
        provider_params: Dict[str, Any] = {}
        if isinstance(raw_provider_params, Mapping):
            provider_params = {
                str(k): v for k, v in raw_provider_params.items() if str(k).strip()
            }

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
            preset=preset_id,
            adapter=str(data.get("adapter") or "").strip().lower(),
            max_chars=max_chars,
            provider_params=provider_params,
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
        # The file holds literal API keys: create the temp file 0600 so
        # secrets are never world-readable, even briefly, then replace.
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(payload, indent=2, ensure_ascii=False))
        os.replace(tmp, self._path)
        try:
            os.chmod(self._path, 0o600)
        except OSError:
            pass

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
        prev = providers.get(config.id)
        prev_map = prev if isinstance(prev, Mapping) else {}
        has_prev = bool(prev_map)
        changed_origin = (not has_prev) or origin_changed(
            str(prev_map.get("base_url") or ""),
            config.base_url,
        )
        incoming_key = str(config.api_key or "").strip()
        prev_key = str(prev_map.get("api_key") or "").strip()
        prev_headers_raw = prev_map.get("headers") if has_prev else None
        prev_headers = (
            {str(k): str(v or "") for k, v in prev_headers_raw.items()}
            if isinstance(prev_headers_raw, Mapping)
            else {}
        )
        prev_headers_ci = {k.lower(): v for k, v in prev_headers.items()}
        if is_env_reference(incoming_key) and (
            changed_origin or prev_key != incoming_key
        ):
            raise ValueError(
                "Environment variable references are not allowed for provider "
                "secrets submitted through the API."
            )
        for h_name, h_value in (config.headers or {}).items():
            incoming_header = str(h_value or "").strip()
            if not is_env_reference(incoming_header):
                continue
            stored_header = prev_headers_ci.get(str(h_name).lower())
            if changed_origin or stored_header != incoming_header:
                raise ValueError(
                    "Environment variable references are not allowed for provider "
                    "secrets submitted through the API."
                )
        if preserve_existing_key and has_prev:
            if not changed_origin:
                # Same-origin updates keep the stored secret on empty or
                # masked round-trips; only an explicitly entered new key
                # replaces it.
                if prev_key and (
                    not incoming_key
                    or "•" in incoming_key
                    or incoming_key == mask_secret(prev_key)
                ):
                    config.api_key = prev_key
                # Secret-looking headers round-trip through masked public
                # payloads: an empty, masked, or omitted value means "keep
                # the stored secret", never "store the mask".
                if isinstance(prev_headers_raw, Mapping):
                    merged_headers = dict(config.headers)
                    for h_name, h_value in prev_headers_raw.items():
                        if not is_sensitive_header_name(str(h_name)):
                            continue
                        stored = str(h_value or "")
                        incoming = str(merged_headers.get(h_name) or "")
                        if stored and (
                            not incoming.strip()
                            or "•" in incoming
                            or incoming == mask_secret(stored)
                        ):
                            merged_headers[str(h_name)] = stored
                        elif "•" in incoming:
                            merged_headers[str(h_name)] = ""
                    config.headers = merged_headers
            else:
                # A new origin never inherits credentials bound to the old
                # one. Masked placeholders from the old public view are not
                # secrets and must be cleared instead of stored literally.
                if "•" in incoming_key:
                    config.api_key = ""
                if isinstance(prev_headers_raw, Mapping):
                    cleaned_headers = dict(config.headers)
                    for h_name, h_value in list(cleaned_headers.items()):
                        if is_sensitive_header_name(str(h_name)) and "•" in str(h_value):
                            cleaned_headers[h_name] = ""
                    config.headers = cleaned_headers
            # Public payloads do not expose provider parameters, so an
            # update that omits them must keep the stored values.
            if not config.provider_params:
                prev_params = prev_map.get("provider_params")
                if isinstance(prev_params, Mapping):
                    config.provider_params = dict(prev_params)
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
                entry["headers"] = mask_headers(cfg.headers)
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
            prev_map = prev if isinstance(prev, Mapping) else {}
            has_prev = bool(prev_map)
            changed_origin = (not has_prev) or origin_changed(
                str(prev_map.get("base_url") or ""),
                cfg.base_url,
            )
            incoming_key = str(cfg.api_key or "").strip()
            prev_key = str(prev_map.get("api_key") or "").strip()
            prev_headers_raw = prev_map.get("headers") if has_prev else None
            prev_headers = (
                {str(k): str(v or "") for k, v in prev_headers_raw.items()}
                if isinstance(prev_headers_raw, Mapping)
                else {}
            )
            prev_headers_ci = {k.lower(): v for k, v in prev_headers.items()}
            if is_env_reference(incoming_key) and (
                changed_origin or prev_key != incoming_key
            ):
                raise ValueError(
                    "Environment variable references are not allowed for provider "
                    "secrets submitted through the API."
                )
            for h_name, h_value in (cfg.headers or {}).items():
                incoming_header = str(h_value or "").strip()
                if not is_env_reference(incoming_header):
                    continue
                stored_header = prev_headers_ci.get(str(h_name).lower())
                if changed_origin or stored_header != incoming_header:
                    raise ValueError(
                        "Environment variable references are not allowed for provider "
                        "secrets submitted through the API."
                    )
            if has_prev:
                if not changed_origin:
                    if (not incoming_key or "•" in incoming_key) and prev_key:
                        cfg.api_key = prev_key
                    if isinstance(prev_headers_raw, Mapping):
                        for h_name, h_value in prev_headers_raw.items():
                            if not is_sensitive_header_name(str(h_name)):
                                continue
                            stored = str(h_value or "")
                            incoming = str((cfg.headers or {}).get(h_name) or "")
                            if stored and (not incoming.strip() or "•" in incoming):
                                cfg.headers[str(h_name)] = stored
                            elif "•" in incoming:
                                cfg.headers[str(h_name)] = ""
                else:
                    if "•" in incoming_key:
                        cfg.api_key = ""
                    cleaned_headers = dict(cfg.headers)
                    for h_name, h_value in list(cleaned_headers.items()):
                        if is_sensitive_header_name(str(h_name)) and "•" in str(h_value):
                            cleaned_headers[h_name] = ""
                    cfg.headers = cleaned_headers
            current[cfg.id] = cfg.to_storage_dict()
            imported.append(cfg)

        self._write_raw({"version": 1, "providers": current})
        return imported


def _error_detail(body_text: str) -> str:
    """Best-effort human detail from a provider error body (JSON message or raw text)."""
    text = (body_text or "").strip()
    if not text:
        return ""
    try:
        payload = json.loads(text)
    except Exception:
        return text[:240]
    if isinstance(payload, Mapping):
        error = payload.get("error")
        if isinstance(error, Mapping):
            msg = str(error.get("message") or error.get("detail") or "").strip()
            if msg:
                return msg[:240]
        elif isinstance(error, str) and error.strip():
            return error.strip()[:240]
        for key in ("detail", "message"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()[:240]
    return text[:240]


def _scrub_secret(text: str, secret: str = "") -> str:
    """Remove any occurrence of the resolved API key from a message."""
    token = (secret or "").strip()
    if token and len(token) >= 6:
        return text.replace(token, "***")
    return text


def _scrub_secrets(text: str, secrets: Any) -> str:
    """Scrub every configured secret value (API key + resolved headers)."""
    cleaned = text
    for secret in secrets or ():
        cleaned = _scrub_secret(cleaned, str(secret or ""))
    return cleaned


def _resolved_secret_values(cfg: ApiProviderConfig) -> List[str]:
    values = [resolve_secret_value(cfg.api_key)]
    values.extend(
        resolve_secret_value(str(v)) for v in (cfg.headers or {}).values()
    )
    return [v for v in values if v]


def _friendly_http_error(
    provider_name: str, status_code: int, body_text: str, *, secret: str = ""
) -> str:
    """Specific failure message per HTTP status (never includes secrets)."""
    detail = _scrub_secret(_error_detail(body_text), secret)
    suffix = f": {detail}" if detail else ""
    if status_code in (401, 403) or "api key" in detail.lower():
        hint = "authentication failed - check the API key (wrong, expired, or missing a required permission)"
    elif status_code == 404:
        hint = "endpoint, model, or voice not found - check the base URL, model ID, and voice ID"
    elif status_code == 400:
        hint = "bad request - the provider rejected the request shape or a field value"
    elif status_code == 413:
        hint = "input too large for one request"
    elif status_code == 429:
        hint = "rate limited or out of quota - wait and retry (this app retries automatically)"
    elif status_code >= 500:
        hint = "provider server error"
    else:
        hint = "request failed"
    return f"{provider_name}: {hint} (HTTP {status_code}){suffix}"


class ApiDiscoveryError(Exception):
    """Connection-test failure with an HTTP status (0 for network errors)."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


_RETRYABLE_STATUSES = frozenset({429, 500, 502, 503, 504})


def _check_not_cancelled(is_cancelled: Optional[Callable[[], bool]]) -> None:
    if is_cancelled is not None and is_cancelled():
        raise EngineError("API synthesis cancelled")


def _request_with_retries(
    call: Callable[[], Any],
    *,
    is_cancelled: Optional[Callable[[], bool]] = None,
    sleep: Callable[[float], None] = time.sleep,
    max_retries: int = 3,
) -> Any:
    """Run one HTTP call with backoff on 429/5xx and transient network errors.

    Honors a ``Retry-After`` header (seconds, capped) when present and
    checks cancellation before every attempt.
    """
    attempt = 0
    while True:
        _check_not_cancelled(is_cancelled)
        try:
            response = call()
        except (httpx.TimeoutException, httpx.ConnectError, httpx.NetworkError):
            if attempt >= max_retries:
                raise
            sleep(min(30.0, float(2**attempt)))
            attempt += 1
            continue
        status = int(getattr(response, "status_code", 0) or 0)
        if status in _RETRYABLE_STATUSES and attempt < max_retries:
            headers = getattr(response, "headers", None) or {}
            retry_after = headers.get("Retry-After") or headers.get("retry-after")
            try:
                wait = float(retry_after) if retry_after else float(2**attempt)
            except (TypeError, ValueError):
                wait = float(2**attempt)
            sleep(min(30.0, max(0.5, wait)))
            attempt += 1
            continue
        return response


def _hard_split_by_bytes(text: str, max_bytes: int) -> List[str]:
    """Split text into pieces of at most ``max_bytes`` UTF-8 bytes (never mid-character)."""
    if len(text.encode("utf-8")) <= max_bytes:
        return [text] if text else []
    parts: List[str] = []
    current = ""
    current_bytes = 0
    for char in text:
        char_bytes = len(char.encode("utf-8"))
        if current and current_bytes + char_bytes > max_bytes:
            parts.append(current)
            current = char
            current_bytes = char_bytes
        else:
            current += char
            current_bytes += char_bytes
    if current:
        parts.append(current)
    return parts


def _split_api_text_bytes(text: str, split_pattern: Optional[str], max_bytes: int) -> List[str]:
    """Sentence-aware chunking measured in UTF-8 bytes (Google's 5,000-byte limit)."""
    parts = _split_api_text(text, split_pattern, max_chars=max_bytes)
    # _split_api_text measures characters; re-pack by bytes for safety.
    chunks: List[str] = []
    buf = ""
    for part in parts:
        for piece in _hard_split_by_bytes(part, max_bytes):
            candidate = f"{buf} {piece}".strip() if buf else piece
            if len(candidate.encode("utf-8")) <= max_bytes:
                buf = candidate
            else:
                if buf:
                    chunks.append(buf)
                buf = piece
    if buf:
        chunks.append(buf)
    return chunks


def _strip_path_suffix(base_url: str, suffixes: Tuple[str, ...]) -> str:
    """Strip trailing path pieces (for example a user-pasted ``/v1``) from a base URL."""
    root = (base_url or "").strip().rstrip("/")
    lowered = root.lower()
    for suffix in suffixes:
        if lowered.endswith(suffix):
            root = root[: -len(suffix)].rstrip("/")
            lowered = root.lower()
    return root


def _language_from_voice(voice_id: str) -> str:
    """Infer a BCP-47 language tag from a voice name such as ``en-US-JennyNeural``."""
    match = re.match(r"^([a-z]{2}-[A-Z]{2})(?:-|$)", voice_id or "")
    return match.group(1) if match else "en-US"


class ApiAdapter:
    #: Native speed range of the provider API, or ``None`` when it has no
    #: speed control. Set per adapter; the global ``speed`` setting is mapped
    #: onto it by :mod:`abogen.tts_plugin.speed` (the remainder is applied as
    #: a tempo change after synthesis).
    speed_range: Optional[Tuple[float, float]] = (0.25, 4.0)

    """One adapter per API style. Presets choose the adapter; nothing else changes."""

    id = "openai-compatible"
    default_max_chars = 3800
    uses_byte_limit = False
    #: True when the request supports a style/instructions prompt.
    supports_instructions = False
    #: True when adjacent chunks can be announced (previous_text/next_text).
    supports_continuity = False
    #: True when the adapter accepts per-request voice_settings extras.
    supports_voice_settings = False
    #: Human note from the last discover() call (for supported-fallback cases).
    last_discovery_note = ""

    def chunk_limit(self, cfg: "ApiProviderConfig", model_id: str = "") -> int:
        del model_id
        return cfg.max_chars or self.default_max_chars

    def chunk_text(
        self,
        cfg: "ApiProviderConfig",
        text: str,
        split_pattern: Optional[str],
        model_id: str = "",
    ) -> List[str]:
        limit = self.chunk_limit(cfg, model_id)
        if self.uses_byte_limit:
            return _split_api_text_bytes(text, split_pattern, limit)
        return _split_api_text(text, split_pattern, max_chars=limit)

    def synthesize_chunk(
        self,
        client: httpx.Client,
        cfg: "ApiProviderConfig",
        *,
        model_id: str,
        voice_id: str,
        text: str,
        speed: float,
        is_cancelled: Optional[Callable[[], bool]] = None,
    ) -> bytes:
        raise NotImplementedError

    def discover(
        self,
        client: httpx.Client,
        cfg: "ApiProviderConfig",
        *,
        timeout: float,
    ) -> Tuple[List[Dict[str, str]], List[str]]:
        """Discover (models, voices) for the connection test. Raises ApiDiscoveryError."""
        raise NotImplementedError

    # -- shared HTTP helpers ------------------------------------------------
    def _http_error(
        self,
        cfg: "ApiProviderConfig",
        response: Any,
        *,
        provider_name: Optional[str] = None,
    ) -> str:
        return _friendly_http_error(
            provider_name or cfg.name,
            int(getattr(response, "status_code", 0) or 0),
            getattr(response, "text", "") or "",
            secret=resolve_secret_value(cfg.api_key),
        )

    def _raise_for_status(
        self,
        cfg: "ApiProviderConfig",
        response: Any,
        *,
        provider_name: Optional[str] = None,
    ) -> None:
        if int(getattr(response, "status_code", 0) or 0) >= 400:
            raise EngineError(
                self._http_error(cfg, response, provider_name=provider_name)
            )

    def _request_checked(
        self,
        cfg: "ApiProviderConfig",
        call: Callable[[], Any],
        *,
        is_cancelled: Optional[Callable[[], bool]] = None,
    ) -> Any:
        response = _request_with_retries(call, is_cancelled=is_cancelled)
        self._raise_for_status(cfg, response)
        return response

    def _post_checked(
        self,
        client: httpx.Client,
        cfg: "ApiProviderConfig",
        url: str,
        *,
        is_cancelled: Optional[Callable[[], bool]] = None,
        **request_kwargs: Any,
    ) -> Any:
        return self._request_checked(
            cfg,
            lambda: client.post(url, **request_kwargs),
            is_cancelled=is_cancelled,
        )

    def _discovery_error(
        self,
        cfg: "ApiProviderConfig",
        response: Any,
        *,
        default_name: str = "Provider",
    ) -> ApiDiscoveryError:
        return ApiDiscoveryError(
            int(getattr(response, "status_code", 0) or 0),
            self._http_error(
                cfg, response, provider_name=cfg.name or default_name
            ),
        )

    def _discovery_get(
        self,
        client: httpx.Client,
        cfg: "ApiProviderConfig",
        url: str,
        *,
        headers: Mapping[str, str],
        timeout: float,
        default_name: str = "Provider",
    ) -> Any:
        response = client.get(url, headers=headers, timeout=timeout)
        if int(getattr(response, "status_code", 0) or 0) >= 400:
            raise self._discovery_error(
                cfg, response, default_name=default_name
            )
        return response

    def _discovery_json(self, response: Any, *, error_message: str) -> Any:
        try:
            return response.json()
        except Exception as exc:
            raise ApiDiscoveryError(
                int(getattr(response, "status_code", 0) or 0),
                error_message,
            ) from exc

    def _discovery_get_json(
        self,
        client: httpx.Client,
        cfg: "ApiProviderConfig",
        url: str,
        *,
        headers: Mapping[str, str],
        timeout: float,
        default_name: str = "Provider",
        json_error_message: str,
    ) -> Any:
        response = self._discovery_get(
            client,
            cfg,
            url,
            headers=headers,
            timeout=timeout,
            default_name=default_name,
        )
        return self._discovery_json(response, error_message=json_error_message)


class OpenAICompatibleAdapter(ApiAdapter):
    """Any ``/v1/audio/speech`` endpoint (OpenAI, Kokoro-FastAPI, Speaches, Groq, custom)."""

    id = "openai-compatible"
    supports_instructions = True

    def synthesize_chunk(
        self,
        client,
        cfg,
        *,
        model_id,
        voice_id,
        text,
        speed,
        is_cancelled=None,
        instructions: str = "",
    ):
        url = _build_url(cfg.base_url, "v1/audio/speech")
        headers = _build_headers(cfg.api_key, cfg.headers)
        payload = {
            "model": model_id,
            "input": text,
            "voice": voice_id,
            "speed": speed,
            "response_format": "wav",
        }
        prompt = (instructions or "").strip()
        if prompt:
            # gpt-4o-mini-tts steers delivery through this field; servers
            # that do not understand it simply ignore the extra key.
            payload["instructions"] = prompt
        resp = self._post_checked(
            client,
            cfg,
            url,
            headers=headers,
            json=payload,
            is_cancelled=is_cancelled,
        )
        return resp.content

    def discover(self, client, cfg, *, timeout):
        url = _build_url(cfg.base_url, "v1/models")
        headers = _build_headers(cfg.api_key, cfg.headers)
        resp = client.get(url, headers=headers, timeout=timeout)
        models: List[Dict[str, str]] = []
        if resp.status_code in (404, 405):
            # Many self-hosted OpenAI-compatible speech servers expose
            # /v1/audio/speech only. A missing model list is not an auth
            # failure: fall back to the configured/preset catalogue and
            # let the connection test pass with an explanatory note.
            models = _fallback_models_for_config(cfg)
            self.last_discovery_note = (
                f"{cfg.name or 'Provider'}: model discovery is unsupported by this server "
                "(no /v1/models endpoint); using the configured model list."
            )
        elif resp.status_code >= 400:
            raise self._discovery_error(cfg, resp)
        else:
            payload = self._discovery_json(
                resp,
                error_message=(
                    f"{cfg.name or 'Provider'}: unexpected response format from "
                    f"{url} (expected JSON model list)"
                ),
            )
            data = payload.get("data") if isinstance(payload, Mapping) else None
            if isinstance(data, list):
                for entry in data:
                    if isinstance(entry, Mapping):
                        mid = str(entry.get("id") or "").strip()
                        if mid:
                            models.append(
                                {
                                    "id": mid,
                                    "name": str(entry.get("name") or mid).strip(),
                                    "description": str(entry.get("description") or "").strip(),
                                }
                            )
        voices: List[str] = []
        try:
            voices_url = _build_url(cfg.base_url, "v1/audio/voices")
            v_resp = client.get(voices_url, headers=headers, timeout=min(5.0, timeout))
            if v_resp.status_code == 200:
                v_data = v_resp.json()
                raw_v = v_data.get("voices") if isinstance(v_data, Mapping) else v_data
                if isinstance(raw_v, list):
                    for item in raw_v:
                        if isinstance(item, str) and item.strip():
                            voices.append(item.strip())
                        elif isinstance(item, Mapping) and item.get("id"):
                            voices.append(str(item["id"]).strip())
        except Exception:
            pass
        return models, voices


class ElevenLabsAdapter(ApiAdapter):
    """ElevenLabs REST: ``xi-api-key`` header, voice in the path, WAV output format."""

    speed_range = (0.7, 1.2)
    id = "elevenlabs"
    default_max_chars = 4500
    supports_continuity = True
    supports_voice_settings = True

    # Documented per-model request limits (elevenlabs.io/docs/overview/models).
    _MODEL_LIMITS = {
        "eleven_v4": 100_000,
        "eleven_flash_v2_5": 40_000,
        "eleven_flash_v2": 30_000,
        "eleven_multilingual_v2": 10_000,
        "eleven_v3": 5_000,
    }

    def chunk_limit(self, cfg, model_id=""):
        configured = cfg.max_chars or self.default_max_chars
        model_cap = self._MODEL_LIMITS.get(model_id.strip(), 0)
        if model_cap:
            # Stay comfortably under the hard cap so a chunk can never
            # straddle the limit after sentence packing.
            return min(configured, max(500, model_cap - 500))
        return configured

    def _headers(self, cfg) -> Dict[str, str]:
        headers: Dict[str, str] = {"Content-Type": "application/json", "Accept": "audio/*"}
        for key, value in (cfg.headers or {}).items():
            if str(key).strip():
                headers[str(key).strip()] = resolve_secret_value(str(value))
        token = resolve_secret_value(cfg.api_key)
        if token and not any(k.lower() == "xi-api-key" for k in headers):
            headers["xi-api-key"] = token
        return headers

    def _root(self, cfg) -> str:
        return _strip_path_suffix(cfg.base_url, ("/v1",))

    def synthesize_chunk(
        self,
        client,
        cfg,
        *,
        model_id,
        voice_id,
        text,
        speed,
        is_cancelled=None,
        previous_text: str = "",
        next_text: str = "",
        voice_settings: Optional[Mapping[str, Any]] = None,
        language_code: str = "",
    ):
        url = (
            f"{self._root(cfg)}/v1/text-to-speech/{parse.quote(voice_id, safe='')}"
            "?output_format=wav_24000"
        )
        settings: Dict[str, Any] = {"speed": max(0.7, min(1.2, speed))}
        for key in ("stability", "similarity_boost", "style", "use_speaker_boost"):
            if isinstance(voice_settings, Mapping) and voice_settings.get(key) is not None:
                settings[key] = voice_settings[key]
        payload: Dict[str, Any] = {
            "text": text,
            "model_id": model_id,
            "voice_settings": settings,
        }
        # Continuity hints keep prosody and voice identity stable across
        # the chunked long-form requests this adapter makes.
        prev = (previous_text or "").strip()
        if prev:
            payload["previous_text"] = prev[-500:]
        nxt = (next_text or "").strip()
        if nxt:
            payload["next_text"] = nxt[:500]
        lang = (language_code or "").strip()
        if lang:
            payload["language_code"] = lang
        resp = self._post_checked(
            client,
            cfg,
            url,
            headers=self._headers(cfg),
            json=payload,
            is_cancelled=is_cancelled,
        )
        return resp.content

    def discover(self, client, cfg, *, timeout):
        headers = self._headers(cfg)
        voices: List[str] = []
        # Paginate the account voice list (100 per page, up to 5 pages)
        # via next_page_token so large accounts are fully discovered.
        next_page_token: Optional[str] = None
        for _page in range(5):
            url = f"{self._root(cfg)}/v2/voices?page_size=100"
            if next_page_token:
                url += f"&next_page_token={parse.quote(next_page_token)}"
            resp = client.get(url, headers=headers, timeout=timeout)
            if resp.status_code >= 400:
                if not voices:
                    raise self._discovery_error(
                        cfg, resp, default_name="ElevenLabs"
                    )
                break
            if voices:
                try:
                    payload = resp.json()
                except Exception:
                    break
            else:
                payload = self._discovery_json(
                    resp,
                    error_message=(
                        "ElevenLabs: unexpected response format "
                        "(expected a JSON voice list)"
                    ),
                )
            raw = payload.get("voices") if isinstance(payload, Mapping) else None
            if isinstance(raw, list):
                for entry in raw:
                    if isinstance(entry, Mapping) and entry.get("voice_id"):
                        voices.append(str(entry["voice_id"]).strip())
            if not (isinstance(payload, Mapping) and payload.get("has_more")):
                break
            next_page_token = payload.get("next_page_token")
            if not next_page_token:
                break
        models: List[Dict[str, str]] = []
        try:
            m_resp = client.get(
                f"{self._root(cfg)}/v1/models", headers=headers, timeout=min(5.0, timeout)
            )
            if m_resp.status_code == 200:
                m_payload = m_resp.json()
                raw_models = m_payload.get("models") if isinstance(m_payload, Mapping) else None
                if isinstance(raw_models, list):
                    for entry in raw_models:
                        if not isinstance(entry, Mapping):
                            continue
                        if entry.get("can_do_text_to_speech") is False:
                            continue
                        mid = str(entry.get("model_id") or entry.get("id") or "").strip()
                        if mid:
                            models.append(
                                {
                                    "id": mid,
                                    "name": str(entry.get("name") or mid).strip(),
                                    "description": "",
                                }
                            )
        except Exception:
            pass
        return models, voices


class AzureSpeechAdapter(ApiAdapter):
    """Azure Speech REST: subscription-key header, SSML body, WAV (riff) output."""

    speed_range = (0.5, 2.0)
    id = "azure-speech"
    default_max_chars = 1500

    def _root(self, cfg) -> str:
        return _strip_path_suffix(cfg.base_url, ("/cognitiveservices/v1",))

    def _headers(self, cfg) -> Dict[str, str]:
        headers: Dict[str, str] = {
            "Content-Type": "application/ssml+xml",
            "Accept": "audio/wav",
            "X-Microsoft-OutputFormat": "riff-24khz-16bit-mono-pcm",
            "User-Agent": "Abogen TTS API provider",
        }
        token = resolve_secret_value(cfg.api_key)
        if token:
            headers["Ocp-Apim-Subscription-Key"] = token
        return headers

    def synthesize_chunk(self, client, cfg, *, model_id, voice_id, text, speed, is_cancelled=None):
        del model_id
        lang = _language_from_voice(voice_id)
        escaped = _xml_escape(text)
        if abs(speed - 1.0) > 0.001:
            escaped = f'<prosody rate="{speed:.2f}">{escaped}</prosody>'
        ssml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            f'<speak version="1.0" xml:lang="{lang}" xmlns="http://www.w3.org/2001/10/synthesis">'
            f'<voice name="{_xml_escape(voice_id, {chr(34): "&quot;"})}">{escaped}</voice></speak>'
        )
        url = f"{self._root(cfg)}/cognitiveservices/v1"
        resp = self._post_checked(
            client,
            cfg,
            url,
            headers=self._headers(cfg),
            content=ssml.encode("utf-8"),
            is_cancelled=is_cancelled,
        )
        return resp.content

    def discover(self, client, cfg, *, timeout):
        url = f"{self._root(cfg)}/tts/cognitiveservices/voices/list"
        headers = {"Accept": "application/json"}
        token = resolve_secret_value(cfg.api_key)
        if token:
            headers["Ocp-Apim-Subscription-Key"] = token
        resp, payload = self._discovery_get_json(
            client,
            cfg,
            url,
            headers=headers,
            timeout=timeout,
            default_name="Azure Speech",
            json_error_message=(
                "Azure Speech: unexpected response format (expected a JSON voice list)"
            ),
        )
        voices: List[str] = []
        if isinstance(payload, list):
            for entry in payload:
                if isinstance(entry, Mapping) and entry.get("ShortName"):
                    voices.append(str(entry["ShortName"]).strip())
        models = [{"id": "azure-speech", "name": "Azure Speech standard voices", "description": ""}]
        return models, voices


class GoogleCloudAdapter(ApiAdapter):
    """Google Cloud TTS: ``x-goog-api-key`` header, base64 LINEAR_16 audio in JSON."""

    id = "google-cloud"
    default_max_chars = 4500
    uses_byte_limit = True

    def _root(self, cfg) -> str:
        return _strip_path_suffix(cfg.base_url, ("/v1",))

    def _headers(self, cfg) -> Dict[str, str]:
        headers: Dict[str, str] = {"Content-Type": "application/json"}
        token = resolve_secret_value(cfg.api_key)
        if token:
            headers["x-goog-api-key"] = token
        return headers

    def synthesize_chunk(self, client, cfg, *, model_id, voice_id, text, speed, is_cancelled=None):
        del model_id
        payload = {
            "input": {"text": text},
            "voice": {
                "languageCode": _language_from_voice(voice_id),
                "name": voice_id,
            },
            "audioConfig": {
                "audioEncoding": "LINEAR_16",
                "sampleRateHertz": SAMPLE_RATE,
                "speakingRate": max(0.25, min(4.0, speed)),
            },
        }
        url = f"{self._root(cfg)}/v1/text:synthesize"
        resp = self._post_checked(
            client,
            cfg,
            url,
            headers=self._headers(cfg),
            json=payload,
            is_cancelled=is_cancelled,
        )
        try:
            payload_json = resp.json()
            audio_content = payload_json.get("audioContent") if isinstance(payload_json, Mapping) else None
            if not audio_content:
                raise ValueError("missing audioContent")
            return base64.b64decode(audio_content)
        except Exception as exc:
            raise EngineError(
                f"{cfg.name}: malformed response (expected JSON with base64 audioContent)"
            ) from exc

    def discover(self, client, cfg, *, timeout):
        url = f"{self._root(cfg)}/v1/voices"
        headers = self._headers(cfg)
        resp, payload = self._discovery_get_json(
            client,
            cfg,
            url,
            headers=headers,
            timeout=timeout,
            default_name="Google Cloud",
            json_error_message=(
                "Google Cloud: unexpected response format (expected a JSON voice list)"
            ),
        )
        voices: List[str] = []
        raw = payload.get("voices") if isinstance(payload, Mapping) else None
        if isinstance(raw, list):
            for entry in raw:
                if isinstance(entry, Mapping) and entry.get("name"):
                    voices.append(str(entry["name"]).strip())
        models = [{"id": "google-cloud-tts", "name": "Cloud Text-to-Speech", "description": ""}]
        return models, voices


class GoogleAiStudioAdapter(ApiAdapter):
    """Gemini TTS via the Interactions API (Google AI Studio keys).

    Unary requests return a complete WAV (24 kHz, mono, 16-bit PCM)
    base64-encoded in the last audio step of the response. Voices are
    language-agnostic (auto-detected), so there is no language/speed
    parameter to send.
    """

    speed_range = None
    id = "google-ai-studio"
    default_max_chars = 4000

    # Documented prebuilt studio voices (ai.google.dev speech-generation).
    PREBUILT_VOICES = (
        "Zephyr", "Puck", "Charon", "Kore", "Fenrir", "Leda", "Orus", "Aoede",
        "Callirrhoe", "Autonoe", "Enceladus", "Iapetus", "Umbriel", "Algieba",
        "Despina", "Erinome", "Algenib", "Rasalgethi", "Laomedeia", "Achernar",
        "Alnilam", "Schedar", "Gacrux", "Pulcherrima", "Achird",
        "Zubenelgenubi", "Vindemiatrix", "Sadachbia", "Sadaltager", "Sulafat",
    )

    def _root(self, cfg) -> str:
        return _strip_path_suffix(cfg.base_url, ("/v1beta/interactions", "/interactions", "/v1beta"))

    def _headers(self, cfg) -> Dict[str, str]:
        headers: Dict[str, str] = {"Content-Type": "application/json", "Accept": "application/json"}
        token = resolve_secret_value(cfg.api_key)
        if token:
            headers["x-goog-api-key"] = token
        return headers

    def synthesize_chunk(self, client, cfg, *, model_id, voice_id, text, speed, is_cancelled=None):
        del speed  # Gemini TTS has no speaking-rate parameter.
        payload = {
            "model": model_id,
            "input": [
                {
                    "type": "user_input",
                    "content": [{"type": "text", "text": text}],
                }
            ],
            # No forced mime_type: gemini-3.8 returns WAV by default on
            # unary requests, but older preview models (3.1/2.5) reject
            # audio/wav and return raw PCM instead. _wrap_pcm16_wav
            # normalizes either shape before decoding.
            "response_format": {"type": "audio"},
            "generation_config": {
                "speech_config": [{"voice": voice_id}],
            },
        }
        url = f"{self._root(cfg)}/v1beta/interactions"
        resp = self._post_checked(
            client,
            cfg,
            url,
            headers=self._headers(cfg),
            json=payload,
            is_cancelled=is_cancelled,
        )
        try:
            payload_json = resp.json()
        except Exception as exc:
            raise EngineError(
                f"{cfg.name}: malformed response (expected JSON with base64 WAV audio)"
            ) from exc
        audio_data: Optional[str] = None
        steps = payload_json.get("steps") if isinstance(payload_json, Mapping) else None
        if isinstance(steps, list):
            for step in steps:
                if not isinstance(step, Mapping):
                    continue
                content = step.get("content")
                if not isinstance(content, list):
                    continue
                for item in content:
                    if isinstance(item, Mapping) and item.get("type") == "audio" and item.get("data"):
                        audio_data = str(item["data"])
        if not audio_data:
            raise EngineError(
                f"{cfg.name}: malformed response (no audio step in the response)"
            )
        try:
            decoded = base64.b64decode(audio_data)
        except Exception as exc:
            raise EngineError(
                f"{cfg.name}: malformed response (audio step is not valid base64)"
            ) from exc
        # Unary Gemini responses are WAV, but tolerate raw PCM audio/l16
        # payloads by wrapping them before the shared decoder sees them.
        return _wrap_pcm16_wav(decoded)

    def discover(self, client, cfg, *, timeout):
        headers = self._headers(cfg)
        root = self._root(cfg)
        # Voices: Extended Voice Library (custom voices first, then the
        # prebuilt catalogue). Fall back to the documented prebuilt list
        # when the library endpoint is unavailable for this key.
        voices: List[str] = []
        voices_url = f"{root}/v1beta/voices?page_size=100"
        page_token: Optional[str] = None
        voices_status = 0
        last_voices_response: Any = None
        for _page in range(3):
            url = voices_url + (f"&page_token={parse.quote(page_token)}" if page_token else "")
            resp = client.get(url, headers=headers, timeout=timeout)
            last_voices_response = resp
            voices_status = resp.status_code
            if resp.status_code >= 400:
                break
            try:
                payload = resp.json()
            except Exception:
                break
            raw = payload.get("voices") if isinstance(payload, Mapping) else None
            if isinstance(raw, list):
                for entry in raw:
                    if not isinstance(entry, Mapping):
                        continue
                    vid = str(entry.get("id") or entry.get("name") or "").strip()
                    if vid.startswith("voices/"):
                        vid = vid[len("voices/"):]
                    if vid and vid not in voices:
                        voices.append(vid)
            page_token = payload.get("nextPageToken") if isinstance(payload, Mapping) else None
            if not page_token:
                break
        if not voices:
            if voices_status >= 400 and voices_status != 404:
                raise self._discovery_error(
                    cfg,
                    last_voices_response,
                    default_name="Google AI Studio",
                )
            voices = list(self.PREBUILT_VOICES)
        # Models: list endpoint, filtered to TTS models. Empty on any
        # failure so the preset model list survives in the UI.
        models: List[Dict[str, str]] = []
        try:
            m_resp = client.get(
                f"{root}/v1beta/models?pageSize=100", headers=headers, timeout=min(5.0, timeout)
            )
            if m_resp.status_code == 200:
                m_payload = m_resp.json()
                raw_models = m_payload.get("models") if isinstance(m_payload, Mapping) else None
                if isinstance(raw_models, list):
                    for entry in raw_models:
                        if not isinstance(entry, Mapping):
                            continue
                        mid = str(entry.get("name") or "").strip()
                        if mid.startswith("models/"):
                            mid = mid[len("models/"):]
                        if mid and "tts" in mid.lower():
                            models.append({"id": mid, "name": mid, "description": ""})
        except Exception:
            pass
        return models, voices


class CartesiaAdapter(ApiAdapter):
    """Cartesia Sonic: Bearer key + Cartesia-Version header, ``/tts/bytes`` WAV."""

    speed_range = (0.6, 1.5)
    id = "cartesia"
    default_max_chars = 4000

    # Current documented API version header value (docs.cartesia.ai: the
    # enum contains exactly one date). Older 2024-06-10 servers accept
    # the same header name with their pinned version; the bearer key is
    # what actually authenticates.
    API_VERSION = "2026-08-14"

    def _root(self, cfg) -> str:
        return _strip_path_suffix(cfg.base_url, ("/v1", "/tts/bytes"))

    def _headers(self, cfg) -> Dict[str, str]:
        headers: Dict[str, str] = {
            "Content-Type": "application/json",
            "Accept": "audio/*",
            "Cartesia-Version": self.API_VERSION,
        }
        token = resolve_secret_value(cfg.api_key)
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    def synthesize_chunk(self, client, cfg, *, model_id, voice_id, text, speed, is_cancelled=None):
        payload = {
            "model_id": model_id,
            "transcript": text,
            "voice": {"id": voice_id},
            "output_format": {
                "container": "wav",
                "encoding": "pcm_s16le",
                "sample_rate": SAMPLE_RATE,
            },
            "generation_config": {"speed": max(0.6, min(1.5, speed))},
        }
        url = f"{self._root(cfg)}/tts/bytes"
        resp = self._post_checked(
            client,
            cfg,
            url,
            headers=self._headers(cfg),
            json=payload,
            is_cancelled=is_cancelled,
        )
        return resp.content

    def discover(self, client, cfg, *, timeout):
        headers = self._headers(cfg)
        voices: List[str] = []
        starting_after: Optional[str] = None
        url_base = f"{self._root(cfg)}/voices?limit=100"
        for _ in range(3):
            url = url_base + (f"&starting_after={parse.quote(starting_after)}" if starting_after else "")
            resp = client.get(url, headers=headers, timeout=timeout)
            if resp.status_code >= 400:
                if not voices:
                    raise self._discovery_error(cfg, resp, default_name="Cartesia")
                break
            payload = self._discovery_json(
                resp,
                error_message=(
                    "Cartesia: unexpected response format (expected a JSON voice list)"
                ),
            )
            raw = payload.get("data") if isinstance(payload, Mapping) else None
            if isinstance(raw, list):
                for entry in raw:
                    if isinstance(entry, Mapping) and entry.get("id"):
                        voices.append(str(entry["id"]).strip())
            if not (isinstance(payload, Mapping) and payload.get("has_more")):
                break
            starting_after = payload.get("next_page")
            if not starting_after:
                break
        return [], voices


class DeepgramAdapter(ApiAdapter):
    """Deepgram Aura speak REST: ``Authorization: Token``, voice name is the model."""

    speed_range = None
    id = "deepgram"
    default_max_chars = 1800

    def _root(self, cfg) -> str:
        return _strip_path_suffix(cfg.base_url, ("/v1/speak", "/v1"))

    def _headers(self, cfg) -> Dict[str, str]:
        headers: Dict[str, str] = {"Content-Type": "application/json"}
        token = resolve_secret_value(cfg.api_key)
        if token:
            headers["Authorization"] = f"Token {token}"
        return headers

    def _speak_url(self, cfg, voice_id: str) -> str:
        model = parse.quote(voice_id, safe="")
        return f"{self._root(cfg)}/v1/speak?model={model}&encoding=linear16&container=wav"

    def synthesize_chunk(self, client, cfg, *, model_id, voice_id, text, speed, is_cancelled=None):
        del model_id, speed  # Aura carries no speed control; voice name is the model.
        url = self._speak_url(cfg, voice_id)
        resp = self._post_checked(
            client,
            cfg,
            url,
            headers=self._headers(cfg),
            json={"text": text},
            is_cancelled=is_cancelled,
        )
        return resp.content

    def discover(self, client, cfg, *, timeout):
        # Deepgram has no voices endpoint: verify the key with one tiny
        # paid request (the word "Hello") and report the preset voices.
        # The dataclass default "alloy" is not an Aura model name, so
        # fall back to the preset starter voice when it shows up here.
        voice = cfg.default_voice.strip()
        if not voice or voice == "alloy":
            voice = "aura-2-thalia-en"
        url = self._speak_url(cfg, voice)
        resp = client.post(
            url,
            headers=self._headers(cfg),
            json={"text": "Hello"},
            timeout=timeout,
        )
        if resp.status_code >= 400:
            raise self._discovery_error(cfg, resp, default_name="Deepgram")
        preset = API_PROVIDER_PRESETS.get("deepgram", {})
        voices = [str(v) for v in preset.get("voices", []) if v]
        models = [
            {"id": str(m.get("id")), "name": str(m.get("name") or m.get("id")), "description": ""}
            for m in preset.get("models", [])
            if isinstance(m, Mapping) and m.get("id")
        ]
        return models, voices


class ReplicateAdapter(ApiAdapter):
    """Replicate HTTP predictions API (``Authorization: Bearer``, wait/poll + audio URL)."""

    speed_range = (0.5, 2.0)
    id = "replicate"
    default_max_chars = 2500

    def _root(self, cfg) -> str:
        return _strip_path_suffix(cfg.base_url, ("/v1",))

    def _headers(self, cfg, *, wait: bool = False) -> Dict[str, str]:
        headers: Dict[str, str] = {"Content-Type": "application/json", "Accept": "application/json"}
        token = resolve_secret_value(cfg.api_key)
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if wait:
            headers["Prefer"] = "wait=60"
        return headers

    def _create_prediction(self, client, cfg, *, model_id: str, input_payload: Dict[str, Any], is_cancelled=None) -> Dict[str, Any]:
        root = self._root(cfg)
        if ":" in model_id:
            _, version = model_id.split(":", 1)
            url = f"{root}/v1/predictions"
            body = {"version": version.strip(), "input": input_payload}
        else:
            owner_name = model_id.strip().strip("/")
            url = f"{root}/v1/models/{owner_name}/predictions"
            body = {"input": input_payload}

        resp = self._post_checked(
            client,
            cfg,
            url,
            headers=self._headers(cfg, wait=True),
            json=body,
            is_cancelled=is_cancelled,
        )
        data = resp.json()
        poll_url = str((data.get("urls") or {}).get("get") or "").strip()
        deadline = time.monotonic() + max(30.0, float(cfg.timeout or 60.0))
        while data.get("status") in {"starting", "processing"} and poll_url:
            if is_cancelled and is_cancelled():
                raise EngineError("Cancelled")
            if time.monotonic() > deadline:
                raise EngineError(f"{cfg.name}: Replicate prediction timed out.")
            # The poll URL comes from the remote response. Never attach the
            # provider Authorization header to a different origin or a
            # blocked metadata/link-local target.
            try:
                poll_target = assert_fetch_url(poll_url, cfg.base_url)
            except ValueError as exc:
                raise EngineError(
                    f"{cfg.name}: Replicate prediction returned an unsafe poll URL."
                ) from exc
            time.sleep(0.8)
            poll_resp = client.get(poll_target, headers=self._headers(cfg), timeout=min(30.0, float(cfg.timeout or 60.0)))
            self._raise_for_status(cfg, poll_resp)
            data = poll_resp.json()
        if data.get("status") in {"failed", "canceled"}:
            raise EngineError(f"{cfg.name}: prediction {data.get('status')}: {data.get('error') or 'unknown error'}")
        return data

    def synthesize_chunk(self, client, cfg, *, model_id, voice_id, text, speed, is_cancelled=None):
        is_kokoro = "kokoro" in (model_id or "").lower() or cfg.preset == "replicate_kokoro"
        input_payload: Dict[str, Any] = {"text": text}
        if is_kokoro:
            input_payload["voice"] = voice_id or "af_bella"
            input_payload["speed"] = max(0.5, min(2.0, float(speed)))
        elif voice_id and voice_id != "default":
            input_payload["voice"] = voice_id

        pred = self._create_prediction(client, cfg, model_id=model_id, input_payload=input_payload, is_cancelled=is_cancelled)
        output = pred.get("output")
        if isinstance(output, list) and output:
            output = output[0]
        audio_url = str(output or "").strip()
        if not audio_url.startswith("http"):
            raise EngineError(f"{cfg.name}: Replicate prediction returned no downloadable audio URL.")
        validate_base_url(audio_url)
        dl_resp = _request_with_retries(
            lambda: client.get(audio_url, timeout=float(cfg.timeout or 60.0)),
            is_cancelled=is_cancelled,
        )
        if dl_resp.status_code >= 400:
            raise EngineError(f"{cfg.name}: failed to download Replicate audio (HTTP {dl_resp.status_code}).")
        return dl_resp.content

    def discover(self, client, cfg, *, timeout):
        url = f"{self._root(cfg)}/v1/account"
        self._discovery_get(
            client,
            cfg,
            url,
            headers=self._headers(cfg),
            timeout=timeout,
            default_name="Replicate",
        )
        preset = get_api_provider_preset(cfg.preset or "replicate_kokoro") or API_PROVIDER_PRESETS["replicate_kokoro"]
        voices = [str(v) for v in preset.get("voices", []) if v]
        models = [
            {
                "id": str(m.get("id")),
                "name": str(m.get("name") or m.get("id")),
                "description": str(m.get("description") or ""),
            }
            for m in preset.get("models", [])
            if isinstance(m, Mapping) and m.get("id")
        ]
        return models, voices


class BreezeApiAdapter(ApiAdapter):
    """BreezeBlue hosted speech API (``xi-api-key`` auth, ``/v1/text-to-speech/{voice}``)."""

    speed_range = None
    id = "breeze-api"
    default_max_chars = 2000

    def _root(self, cfg) -> str:
        return _strip_path_suffix(cfg.base_url, ("/v1",))

    def _headers(self, cfg) -> Dict[str, str]:
        headers: Dict[str, str] = {"Content-Type": "application/json", "Accept": "audio/*, application/json"}
        token = resolve_secret_value(cfg.api_key)
        if token:
            headers["xi-api-key"] = token
        return headers

    def synthesize_chunk(self, client, cfg, *, model_id, voice_id, text, speed, is_cancelled=None):
        del speed
        voice_seg = parse.quote(voice_id or "default", safe="")
        url = f"{self._root(cfg)}/v1/text-to-speech/{voice_seg}"
        payload = {"text": text, "model_id": model_id or "breeze-tts-2"}
        resp = self._post_checked(
            client,
            cfg,
            url,
            headers=self._headers(cfg),
            json=payload,
            is_cancelled=is_cancelled,
        )
        return resp.content

    def discover(self, client, cfg, *, timeout):
        root = self._root(cfg)
        headers = {**self._headers(cfg), "Accept": "application/json"}
        resp = self._discovery_get(
            client,
            cfg,
            f"{root}/v1/models",
            headers=headers,
            timeout=timeout,
            default_name="BreezeBlue",
        )
        models: List[Dict[str, str]] = []
        try:
            m_data = resp.json()
            raw_m = m_data if isinstance(m_data, list) else m_data.get("models", [])
            for m in raw_m or []:
                if isinstance(m, Mapping) and m.get("model_id"):
                    models.append({
                        "id": str(m["model_id"]),
                        "name": str(m.get("name") or m["model_id"]),
                        "description": str(m.get("description") or ""),
                    })
        except Exception:
            pass
        voices: List[str] = []
        try:
            v_resp = client.get(f"{root}/v1/voices", headers=headers, params={"page": 1, "page_size": 100}, timeout=timeout)
            if v_resp.status_code == 200:
                v_data = v_resp.json()
                for item in (v_data.get("voices") or []):
                    if isinstance(item, Mapping) and item.get("voice_id"):
                        voices.append(str(item["voice_id"]))
        except Exception:
            pass
        return models, voices or ["default"]


_ADAPTERS: Dict[str, ApiAdapter] = {
    "openai-compatible": OpenAICompatibleAdapter(),
    "elevenlabs": ElevenLabsAdapter(),
    "azure-speech": AzureSpeechAdapter(),
    "google-cloud": GoogleCloudAdapter(),
    "google-ai-studio": GoogleAiStudioAdapter(),
    "cartesia": CartesiaAdapter(),
    "deepgram": DeepgramAdapter(),
    "replicate": ReplicateAdapter(),
    "breeze-api": BreezeApiAdapter(),
}


def get_adapter(cfg_or_id: Any) -> ApiAdapter:
    """Resolve an adapter from a config, an adapter id, or a preset id."""
    adapter_id = ""
    if isinstance(cfg_or_id, ApiProviderConfig):
        adapter_id = cfg_or_id.adapter_id()
    elif isinstance(cfg_or_id, str):
        raw = cfg_or_id.strip().lower()
        if raw in _ADAPTERS:
            adapter_id = raw
        else:
            preset = get_api_provider_preset(raw)
            if preset:
                adapter_id = str(preset.get("adapter") or "openai-compatible")
    return _ADAPTERS.get(adapter_id, _ADAPTERS["openai-compatible"])


def _infer_adapter_id(base_url: str, preset: str = "") -> str:
    """Infer the adapter for a connection test from preset or base-URL host."""
    preset_entry = get_api_provider_preset(preset)
    if preset_entry:
        return str(preset_entry.get("adapter") or "openai-compatible")
    host = parse.urlparse(base_url or "").netloc.lower()
    if "elevenlabs.io" in host:
        return "elevenlabs"
    if "speech.microsoft.com" in host or "cognitiveservices.azure.com" in host:
        return "azure-speech"
    if "generativelanguage.googleapis.com" in host:
        return "google-ai-studio"
    if "googleapis.com" in host:
        return "google-cloud"
    if "cartesia.ai" in host:
        return "cartesia"
    if "deepgram.com" in host:
        return "deepgram"
    if "replicate.com" in host:
        return "replicate"
    if "breeze.blue" in host:
        return "breeze-api"
    return "openai-compatible"


_TTS_MODEL_HINTS = (
    "tts",
    "orpheus",
    "kokoro",
    "speech",
    "aura-",
    "playai",
    "sonic",
    "eleven",
    "cosyvoice",
    "chattts",
    "f5-tts",
    "parler",
    "fish-speech",
    "minimax",
)
_NON_TTS_MODEL_HINTS = ("whisper", "guard", "embed", "moderation", "safety", "transcri")


def _filter_speech_models(
    models: List[Dict[str, str]],
    preset_entry: Any,
    adapter_id: str,
) -> List[Dict[str, str]]:
    """Keep only speech-capable models from a discovered catalogue.

    Preset intersection wins when the preset has a curated TTS list.
    Otherwise (custom OpenAI-compatible gateways that return every model
    the account can see), a conservative id heuristic drops chat /
    whisper / guard / embedding models. Falls back to the full list when
    nothing matches, so exotic local servers are never emptied.
    """
    if not models:
        return models
    preset_models = preset_entry.get("models") if isinstance(preset_entry, Mapping) else None
    if isinstance(preset_models, list) and preset_models:
        preset_model_ids = {
            str(m.get("id") or "").strip()
            for m in preset_models
            if isinstance(m, Mapping) and str(m.get("id") or "").strip()
        }
        filtered = [m for m in models if m.get("id") in preset_model_ids]
        if filtered:
            return filtered
    if adapter_id == "openai-compatible":
        def _looks_like_speech(model_id: str) -> bool:
            lowered = model_id.lower()
            if any(hint in lowered for hint in _NON_TTS_MODEL_HINTS):
                return False
            return any(hint in lowered for hint in _TTS_MODEL_HINTS)

        filtered = [m for m in models if _looks_like_speech(str(m.get("id") or ""))]
        if filtered:
            return filtered
    return models


def test_api_provider(
    base_url: str,
    api_key: str = "",
    *,
    headers: Optional[Mapping[str, str]] = None,
    timeout: float = 15.0,
    adapter_id: str = "",
    preset: str = "",
    provider_name: str = "",
    default_voice: str = "",
    allow_env_references: bool = False,
) -> Dict[str, Any]:
    """Test a speech endpoint via its adapter and discover models/voices.

    Failures are specific: authentication, wrong URL/model, rate limit,
    unreachable server, timeout, and malformed responses each get their
    own message (and never echo the API key).
    """
    if not (base_url or "").strip():
        return {"ok": False, "message": "Base URL is required.", "models": [], "voices": []}
    if not allow_env_references and provider_secret_env_references(api_key, headers):
        return {
            "ok": False,
            "message": (
                "Environment variable references are not allowed for provider "
                "secrets submitted through the API."
            ),
            "models": [],
            "voices": [],
        }
    try:
        base_url = validate_base_url(base_url)
    except ValueError as exc:
        return {"ok": False, "message": str(exc), "models": [], "voices": []}
    # Clamp caller-supplied timeouts so a test call cannot pin a worker
    # thread (or hang a paid probe) indefinitely.
    try:
        timeout = max(1.0, min(float(timeout or 15.0), 120.0))
    except (TypeError, ValueError):
        timeout = 15.0

    resolved_adapter_id = (adapter_id or "").strip().lower()
    if resolved_adapter_id not in _ADAPTERS:
        resolved_adapter_id = _infer_adapter_id(base_url, preset)
    adapter = _ADAPTERS[resolved_adapter_id]
    name = provider_name.strip() or "Provider"
    preset_entry = get_api_provider_preset(preset) or {}
    probe_cfg = ApiProviderConfig(
        id="connection_test",
        name=name,
        base_url=base_url.strip(),
        api_key=api_key or "",
        kind=resolved_adapter_id,
        headers=dict(headers or {}),
        timeout=timeout,
        preset=resolve_preset_id(preset),
        adapter=resolved_adapter_id,
        default_voice=default_voice.strip()
        or str(preset_entry.get("default_voice") or "").strip(),
    )

    adapter.last_discovery_note = ""
    try:
        # Do not follow redirects with provider secrets attached. httpx
        # strips Authorization cross-origin but custom secret headers are
        # not removed per hop, and redirects could also target metadata.
        with httpx.Client(timeout=timeout, follow_redirects=False) as client:
            discovered_models, discovered_voices = adapter.discover(
                client, probe_cfg, timeout=timeout
            )
    except ApiDiscoveryError as exc:
        return {
            "ok": False,
            "message": _scrub_secrets(exc.message, _resolved_secret_values(probe_cfg)),
            "models": [],
            "voices": [],
        }
    except httpx.TimeoutException:
        return {
            "ok": False,
            "message": f"{name}: connection timed out - the server did not answer within {timeout:g}s. Check the base URL and that the server is running.",
            "models": [],
            "voices": [],
        }
    except (httpx.ConnectError, httpx.NetworkError):
        return {
            "ok": False,
            "message": f"{name}: server unreachable - could not connect to {strip_userinfo(base_url.strip())}. Check the URL, port, and that the server is running.",
            "models": [],
            "voices": [],
        }
    except Exception as exc:
        return {
            "ok": False,
            "message": _scrub_secrets(
                f"{name}: connection failed: {strip_userinfo(str(exc))}",
                _resolved_secret_values(probe_cfg),
            ),
            "models": [],
            "voices": [],
        }

    # Curated presets (OpenAI, Groq) list only their TTS models, while
    # their /v1/models endpoints return every model the account can see
    # (chat, whisper, guard models included). Keep only speech models so
    # model pickers never offer non-TTS models: preset intersection when
    # the preset is known, otherwise a conservative TTS-id heuristic.
    discovered_models = _filter_speech_models(discovered_models, preset_entry, resolved_adapter_id)

    msg = f"Connected successfully ({len(discovered_models)} models discovered"
    if discovered_voices:
        msg += f", {len(discovered_voices)} voices discovered"
    msg += ")."
    note = str(getattr(adapter, "last_discovery_note", "") or "").strip()
    if note:
        msg += f" {note}"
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


def _resample_audio(audio: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    """Delegate to the single shared anti-aliased resampler."""
    return np.ascontiguousarray(
        resample_audio_array(audio, src_rate, dst_rate), dtype=np.float32
    )


def _decode_audio_to_24k_mono(raw_bytes: bytes) -> np.ndarray:
    """Decode WAV/FLAC/MP3/OGG bytes into mono float32 samples at 24000 Hz."""
    try:
        return decode_audio_to_mono(
            raw_bytes,
            SAMPLE_RATE,
            ffmpeg_timeout=600.0,
            error_prefix="Failed to decode API audio response",
        )
    except AudioDecodeError as exc:
        raise EngineError(str(exc)) from exc


def _extract_voice_settings(extra: Mapping[str, Any]) -> Dict[str, Any]:
    """Optional ElevenLabs voice settings from provider/extra parameters.

    Only documented keys are forwarded, values are clamped to their
    documented 0..1 range, and malformed values are ignored rather than
    failing the whole synthesis request.
    """
    settings: Dict[str, Any] = {}
    for key in ("stability", "similarity_boost", "style"):
        raw = extra.get(key)
        if raw is None or not str(raw).strip():
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        settings[key] = max(0.0, min(1.0, value))
    raw_boost = extra.get("use_speaker_boost")
    if raw_boost is not None:
        if isinstance(raw_boost, str):
            settings["use_speaker_boost"] = raw_boost.strip().lower() in {
                "1",
                "true",
                "yes",
                "on",
            }
        else:
            settings["use_speaker_boost"] = bool(raw_boost)
    return settings


class ApiProviderSession(EngineSession):
    """Stateful synthesis session driven by the provider's adapter.

    The adapter owns chunking (to the provider's per-request limit),
    request shape, retries with backoff, and cancellation between
    chunks (via an ``is_cancelled`` callable in the request parameters
    when the host provides one). One ``AudioSegment`` is yielded per
    chunk, exactly like the local engines.
    """

    def __init__(
        self,
        config: ApiProviderConfig,
        *,
        default_model: Optional[str] = None,
        adapter: Optional[ApiAdapter] = None,
    ) -> None:
        self._config = config
        # Fail fast on scheme-less or metadata/link-local base URLs
        # instead of fetching them per chunk.
        self._config.base_url = validate_base_url(config.base_url)
        # Privacy notice in every log surface (web job log, CLI, PyQt):
        # synthesis sends book text to this endpoint.
        _log.info(
            "API provider %s: book text will be sent to %s",
            self._config.name,
            strip_userinfo(self._config.base_url),
        )
        self._adapter = adapter or get_adapter(config)
        self._default_model = (default_model or config.default_model or config.resolved_models()[0].id).strip()
        self._provider_params = self._load_provider_params(config)
        # Never auto-follow redirects with provider secrets attached;
        # custom auth headers would otherwise be forwarded cross-origin.
        self._client = httpx.Client(timeout=config.timeout, follow_redirects=False)

    @staticmethod
    def _load_provider_params(config: ApiProviderConfig) -> Dict[str, Any]:
        """Merge saved provider parameters with those stored on the config.

        ``provider_params`` is the shared per-provider settings map
        (``provider_params[provider_id]`` in config.json). Request
        parameters are layered on top in :meth:`synthesize`.
        """
        merged: Dict[str, Any] = {}
        try:
            from abogen.utils import load_config

            saved_all = (load_config() or {}).get("provider_params")
            if isinstance(saved_all, Mapping):
                saved_engine = saved_all.get(config.id)
                if isinstance(saved_engine, Mapping):
                    merged.update(saved_engine)
        except Exception:
            pass
        merged.update(dict(config.provider_params or {}))
        return merged

    def _synthesize_segments(
        self, request: SynthesisRequest
    ) -> Tuple[List[AudioSegment], float]:
        params = request.parameters.values
        # One global speed: the adapter's native range gets what it can
        # take, the rest is applied as a tempo change after synthesis.
        speed, residual_tempo = split_speed(
            float(params.get("speed", 1.0) or 1.0), self._adapter.speed_range
        )
        split_pattern = params.get("split_pattern")
        model_id = str(params.get("model") or self._default_model or "tts-1").strip()
        voice_id = str(request.voice.key or self._config.default_voice or "alloy").strip()
        is_cancelled = params.get("is_cancelled")
        if not callable(is_cancelled):
            is_cancelled = None

        # Provider settings and request parameters share one namespace;
        # request values win. This feeds the OpenAI instructions prompt
        # and the ElevenLabs voice settings without adapter-specific
        # plumbing in the engine layer.
        extra_params: Dict[str, Any] = dict(self._provider_params)
        if isinstance(params, Mapping):
            extra_params.update(params)
        instructions = str(
            extra_params.get("instruct") or extra_params.get("instructions") or ""
        ).strip()
        voice_settings = _extract_voice_settings(extra_params)
        language_code = str(extra_params.get("language_code") or "").strip()

        chunks = self._adapter.chunk_text(
            self._config, request.text, split_pattern, model_id=model_id
        )
        if not chunks:
            return [], 0.0

        raw_parts: List[np.ndarray] = []
        chunk_texts: List[str] = []
        for index, chunk_text in enumerate(chunks):
            _check_not_cancelled(is_cancelled)
            chunk_kwargs: Dict[str, Any] = {}
            if self._adapter.supports_instructions:
                chunk_kwargs["instructions"] = instructions
            if self._adapter.supports_continuity:
                chunk_kwargs["previous_text"] = (
                    chunks[index - 1][-500:] if index > 0 else ""
                )
                chunk_kwargs["next_text"] = (
                    chunks[index + 1][:500] if index + 1 < len(chunks) else ""
                )
            if self._adapter.supports_voice_settings:
                chunk_kwargs["voice_settings"] = voice_settings
                chunk_kwargs["language_code"] = language_code
            try:
                raw_audio = self._adapter.synthesize_chunk(
                    self._client,
                    self._config,
                    model_id=model_id,
                    voice_id=voice_id,
                    text=chunk_text,
                    speed=speed,
                    is_cancelled=is_cancelled,
                    **chunk_kwargs,
                )
            except EngineError:
                raise
            except Exception as exc:
                raise EngineError(
                    f"{self._config.name} API request failed: "
                    + _scrub_secrets(
                        strip_userinfo(str(exc)),
                        _resolved_secret_values(self._config),
                    )
                ) from exc

            raw_parts.append(_decode_audio_to_24k_mono(raw_audio))
            chunk_texts.append(chunk_text)

        if len(raw_parts) == 1:
            tempoed = [apply_tempo(raw_parts[0], residual_tempo, SAMPLE_RATE)]
        elif abs(residual_tempo - 1.0) >= 0.01:
            tempoed = apply_tempo_many(raw_parts, residual_tempo, SAMPLE_RATE)
        else:
            tempoed = raw_parts

        segments: List[AudioSegment] = []
        total_seconds = 0.0
        for chunk_text, samples in zip(chunk_texts, tempoed):
            pcm = samples.tobytes()
            total_seconds += samples.shape[0] / float(SAMPLE_RATE)
            segments.append(
                AudioSegment(
                    graphemes=chunk_text,
                    audio=pcm,
                    sample_rate=SAMPLE_RATE,
                    tokens=(),
                )
            )
        return segments, total_seconds

    def synthesize(self, request: SynthesisRequest) -> SynthesizedAudio:
        segments, total_seconds = self._synthesize_segments(request)
        if not segments:
            return SynthesizedAudio(
                data=b"",
                format=AudioFormat(mime="audio/pcm", extension="pcm"),
                duration=Duration(seconds=0.0),
                segments=(),
            )
        if len(segments) == 1:
            merged_pcm = segments[0].audio
        else:
            merged_pcm = b"".join(segment.audio for segment in segments)
        return SynthesizedAudio(
            data=merged_pcm,
            format=AudioFormat(mime="audio/pcm", extension="pcm"),
            duration=Duration(seconds=total_seconds),
            segments=tuple(segments),
        )

    def synthesizeBatch(
        self, requests: Iterable[SynthesisRequest]
    ) -> Iterator[tuple[int, AudioSegment]]:
        for index, request in enumerate(requests):
            segments, _total_seconds = self._synthesize_segments(request)
            for segment in segments:
                yield index, segment

    def dispose(self) -> None:
        try:
            self._client.close()
        except Exception:
            pass


class OpenAICompatibleSession(ApiProviderSession):
    """Backwards-compatible name for the OpenAI-compatible adapter session."""

    def __init__(self, config: ApiProviderConfig, *, default_model: Optional[str] = None) -> None:
        super().__init__(
            config,
            default_model=default_model,
            adapter=OpenAICompatibleAdapter(),
        )


class ApiProviderEngine(Engine):
    """TTS Engine backed by a configured API provider (adapter chosen by config)."""

    def __init__(self, config: ApiProviderConfig, *, default_model: Optional[str] = None) -> None:
        self._config = config
        self._default_model = default_model

    def listVoices(self, source_id: str) -> List[VoiceManifest]:
        del source_id
        return [VoiceManifest(id=v, name=v, tags=("api",)) for v in self._config.resolved_voices()]

    def supportedFormats(self) -> List[AudioFormat]:
        return [AudioFormat(mime="audio/pcm", extension="pcm")]

    def createSession(self) -> EngineSession:
        return ApiProviderSession(self._config, default_model=self._default_model)

    def dispose(self) -> None:
        return None


class OpenAICompatibleTTSEngine(ApiProviderEngine):
    """Backwards-compatible name for the OpenAI-compatible API engine."""

    def createSession(self) -> EngineSession:
        return OpenAICompatibleSession(self._config, default_model=self._default_model)


_GROQ_ENGLISH_VOICES = frozenset({"austin", "autumn", "daniel", "diana", "hannah", "troy"})
_GROQ_ARABIC_VOICES = frozenset({"abdullah", "aisha", "fahad", "lulwa", "noura", "sultan"})
# Documented Groq Orpheus voice genders (console.groq.com/docs/text-to-speech/orpheus).
_GROQ_FEMALE_VOICES = frozenset({"autumn", "diana", "hannah", "aisha", "lulwa", "noura"})
_GROQ_MALE_VOICES = frozenset({"austin", "daniel", "troy", "abdullah", "fahad", "sultan"})


def voice_gender_tag(cfg: ApiProviderConfig, voice_id: str) -> str:
    """Documented gender for a voice, or "" when the provider does not publish one.

    Only catalogues with official gender data are mapped (Groq Orpheus
    sets). Everything else returns "" so the UI hides the gender slot
    instead of showing a placeholder "Neutral" that was never real.
    """
    voice = (voice_id or "").strip().lower()
    if cfg.preset.strip().lower() == "groq" or cfg.id == "groq":
        if voice in _GROQ_FEMALE_VOICES:
            return "female"
        if voice in _GROQ_MALE_VOICES:
            return "male"
    return ""


# Kokoro-family voice names encode language in the first letter
# (af_heart = American English female, ef_dora = Spanish female, ...).
_KOKORO_VOICE_LANGUAGES = {
    "a": "en-US",
    "b": "en-GB",
    "e": "es",
    "f": "fr",
    "h": "hi",
    "i": "it",
    "j": "ja",
    "p": "pt-BR",
    "z": "zh",
}


def voice_language_tag(cfg: ApiProviderConfig, voice_id: str) -> str:
    """Best language tag for a provider voice, from its name/adapter conventions.

    Azure and Google voice names start with their locale (``en-US-...``),
    Deepgram Aura names end with the language code (``aura-2-draco-en``),
    Groq Orpheus voices belong to one of the two documented sets, and
    Kokoro-family names encode the language in the first letter
    (``ef_dora``). Providers whose voices speak many languages by design
    (ElevenLabs, Cartesia, Gemini TTS, OpenAI) are tagged ``na``
    (language-agnostic), which the UI renders as "Multilingual" with a
    globe icon - labelling them "English" would be wrong. Everything
    else defaults to English, which is also what the voice picker showed
    before this tag existed - except it previously labelled every API
    voice "Built-in" instead of its language.
    """
    voice = (voice_id or "").strip()
    adapter = cfg.adapter_id()
    if adapter in ("elevenlabs", "cartesia", "google-ai-studio"):
        return "na"
    if cfg.preset.strip().lower() == "openai":
        return "na"
    if adapter in ("azure-speech", "google-cloud"):
        match = re.match(r"^([a-z]{2}-[A-Z]{2})", voice)
        return match.group(1) if match else "en-US"
    if adapter == "deepgram":
        match = re.search(r"-([a-z]{2})$", voice)
        return match.group(1) if match else "en"
    if cfg.preset.strip().lower() == "groq" or cfg.id == "groq":
        return "ar" if voice.lower() in _GROQ_ARABIC_VOICES else "en"
    if adapter == "openai-compatible":
        match = re.match(r"^([abefhijkpz])[fm]_", voice)
        if match:
            return _KOKORO_VOICE_LANGUAGES.get(match.group(1), "en")
    return "en"


def voice_models_for(cfg: ApiProviderConfig, voice_id: str) -> List[str]:
    """Model IDs a voice can be spoken by, from the provider's catalogue rules.

    Most providers share one voice list across models. The exceptions are
    documented catalogues: Groq Orpheus splits voices by model language,
    and OpenAI's ``marin``/``cedar`` voices only work with gpt-4o-mini-tts
    (tts-1/tts-1-hd support the smaller voice set).
    """
    models = [m.id for m in cfg.resolved_models() if m.id]
    if not models:
        return []
    voice = (voice_id or "").strip()
    if cfg.preset.strip().lower() == "groq" or cfg.id == "groq":
        arabic = [m for m in models if "arabic" in m.lower()]
        english = [m for m in models if "arabic" not in m.lower()]
        if voice_language_tag(cfg, voice) == "ar" and arabic:
            return arabic
        return english or models
    if cfg.preset.strip().lower() == "openai" or (
        cfg.adapter_id() == "openai-compatible"
        and "gpt-4o-mini-tts" in models
    ):
        if voice in ("marin", "cedar"):
            mini = [m for m in models if m == "gpt-4o-mini-tts"]
            if mini:
                return mini
    return models


def _wrap_pcm16_wav(raw: bytes, sample_rate: int = SAMPLE_RATE) -> bytes:
    """Wrap headerless 16-bit little-endian mono PCM in a WAV container.

    Some Gemini responses arrive as raw ``audio/l16`` PCM despite a WAV
    request; the shared decoder needs a container, so normalize here at
    the adapter boundary instead of failing in the generic decoder.
    """
    if raw.startswith(b"RIFF"):
        return raw
    pcm = np.frombuffer(raw[: len(raw) - (len(raw) % 2)], dtype="<i2")
    buf = io.BytesIO()
    sf.write(buf, pcm, sample_rate, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def build_api_provider_manifest(cfg: ApiProviderConfig) -> PluginManifest:
    """Build a :class:`PluginManifest` representing a configured API provider."""
    voices = tuple(
        VoiceManifest(
            id=v,
            name=v,
            tags=tuple(
                tag
                for tag in ("api", cfg.id, voice_language_tag(cfg, v), voice_gender_tag(cfg, v))
                if tag
            ),
        )
        for v in cfg.resolved_voices()
    )
    return PluginManifest(
        id=cfg.id,
        name=cfg.name,
        version="1.0.0",
        api_version="1.0",
        description=cfg.description or f"{cfg.adapter_id()} API ({cfg.base_url})",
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
            # Speed is the one global setting; engines declare no speed parameter.
            parameters=(),
            # Sessions always return 24 kHz mono float32 PCM, so the
            # manifest advertises the same format supportedFormats() does.
            audioFormats=(AudioFormatManifest(mime="audio/pcm", extension="pcm"),),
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
        return ApiProviderEngine(cfg, default_model=config.model)

    return _create_engine


__all__ = [
    "ADAPTER_IDS",
    "API_PROVIDER_PRESETS",
    "ApiAdapter",
    "ApiModelEntry",
    "ApiProviderConfig",
    "ApiProviderEngine",
    "ApiProviderSession",
    "ApiProviderStore",
    "AzureSpeechAdapter",
    "CartesiaAdapter",
    "DeepgramAdapter",
    "ElevenLabsAdapter",
    "GoogleAiStudioAdapter",
    "GoogleCloudAdapter",
    "OpenAICompatibleAdapter",
    "OpenAICompatibleSession",
    "OpenAICompatibleTTSEngine",
    "build_api_provider_factory",
    "build_api_provider_manifest",
    "get_adapter",
    "get_api_provider_preset",
    "get_api_providers_path",
    "resolve_preset_id",
    "voice_gender_tag",
    "voice_language_tag",
    "voice_models_for",
    "mask_secret",
    "provider_secret_env_references",
    "resolve_secret_value",
    "test_api_provider",
]
