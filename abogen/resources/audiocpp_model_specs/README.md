# Bundled audio.cpp model specs

This directory contains the audio.cpp model-spec files Abogen actually uses:
one JSON spec for every installable text-to-speech or voice-design family
(67 families across 66 engines, including MOSS-VoiceGenerator) and the shared
`qwen3_forced_aligner` aligner. The snapshot follows the audio.cpp v0.9.8-mr3
runtime release and is Apache-2.0 licensed. Chotu-TTS is omitted because the
published v0.9.8-mr3 runtime does not compile its model family.

ASR, music generation, audio separation, speech-to-speech and audio-tool
specs are intentionally not included because Abogen does not expose those
model types. The full upstream tree is available at
https://github.com/0xShug0/audio.cpp/tree/main/model_specs.

The Kokoro spec also lists the published `kokoro_82m_multilingual_q8_0`
package backed by `Kokoro-82M-GGUF/kokoro-82m-multilingual-q8_0.gguf`; it
embeds the multilingual G2P tables, UniDic dictionary and eSpeak data needed
for Japanese voices while the compact Q8_0/BF16 packages omit UniDic.

The catalog loader reads every TTS/voice-design package with a GGUF file from
these specs and registers it automatically; curated metadata overrides and
precomputed download sizes live in `../audiocpp_tts_catalog.json`. An operator
can replace the snapshot at runtime with `ABOGEN_AUDIOCPP_SPECS_DIR`, and a
running `audiocpp_server` can merge resolved specs through
`GET /v1/models?include_spec=true`.
