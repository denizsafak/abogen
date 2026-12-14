# Licensing and Terms

This document records the licenses and usage terms for everything Abogen
uses or offers, what they require of us, and what we implemented in
response. It was audited on **2026-12-14** against official license texts
and model cards (not blog posts).

This is engineering documentation, not legal advice. Anything marked
"maintainer decision" needs a human/legal judgement before release.

## Mandatory procedure for agents and contributors

Before adding or changing any engine, model, API provider, voice, font,
dataset, or dependency:

1. Search the web for its **current official license and terms** (model
   card, LICENSE file, provider terms page). Do not rely on memory or
   third-party summaries.
2. Record the result in the table below: exact license name and version,
   official link, date checked, what it means for us (commercial use,
   redistribution, attribution, use-based restrictions, whether weights
   or code are covered, limits on generated audio).
3. Implement the required measures in the same change: acceptance dialog
   for first use when the terms require notice or acceptance, attribution
   in Settings > System & Performance > Licenses, restriction notices,
   or dependency license inclusion.
4. If the terms do not allow our use, **refuse to add it** and report why.
   Do not silently ship it.
5. Licenses change. Re-check every row at least when a component changes
   and periodically thereafter; keep the "date checked" column honest.

## Engines and models

| Component | License | Official source | Checked | Obligations for Abogen | Implemented measure |
|---|---|---|---|---|---|
| Kokoro-82M weights and voices (hexgrad/Kokoro-82M) | Apache-2.0 | https://huggingface.co/hexgrad/Kokoro-82M | 2026-12-11 | Commercial use, modification and redistribution allowed. Keep license/attribution notices if redistributing weights; weights are downloaded by the user at runtime, not bundled. Training data included CC BY audio (Koniwa tnc CC BY 3.0, SIWIS CC BY 4.0) per the model card. | Attribution listed in Settings > System & Performance > Licenses; README license note. No acceptance dialog (Apache-2.0 needs none). |
| Kokoro Python package and misaki G2P (pip `kokoro`, `misaki`) | Apache-2.0 | Package LICENSE (site-packages METADATA: Apache License) | 2026-12-11 | Standard Apache-2.0 notice retention on redistribution. | Listed in dependency groups below. |
| Supertonic 3 model weights (supertone-oss-archive/supertonic-3, revision pinned in code) | BigScience OpenRAIL-M (2022-08-18) for the model | https://huggingface.co/supertone-oss-archive/supertonic-3/raw/main/LICENSE | 2026-12-11 | Commercial use allowed royalty-free, including in end-use applications. Use-based restrictions (Attachment A): no unlawful use, no harm to minors, no verifiably false information to harm others, no defamation/harassment, no impersonation without consent, no undisclaimed machine-generated content in public contexts, no fully automated legal-effect decisions, no discrimination, no medical advice, no justice/law-enforcement profiling. On distribution: pass the license and restrictions to recipients and retain attribution. The licensor claims no rights in generated output; Abogen does not redistribute the weights (downloaded at runtime from Hugging Face). | **First-use acceptance dialog** before a Supertonic voice can be selected (shared dialog system, link to the official license text, stored once in the `accepted_engine_licenses` setting; re-reviewable in Settings > System & Performance > Licenses). The acceptance key is versioned (`supertonic:openrail-m-2022-08-18`) so changed terms prompt again. |
| Supertonic sample code / Python SDK (`supertonic` pip package) | MIT | Model card license section; package metadata `License-Expression: MIT` | 2026-12-11 | Include copyright/license notice on redistribution. | Noted here and in the acceptance dialog summary. |
| spaCy library | MIT | https://github.com/explosion/spaCy (package metadata: MIT) | 2026-12-11 | Notice retention on redistribution. | Dependency groups below. |
| spaCy model packages (en_core_web_sm etc., downloaded on demand) | MIT | Package metadata of installed models (`License: MIT` in dist-info) | 2026-12-11 | Notice retention; models are downloaded by the user, not bundled. | Listed here; downloads respect Strict Offline Mode. |
| KittenTTS (weights `KittenML/kitten-tts-mini-0.8`; pip `kittenml==0.9.9`, optional `abogen[kitten]`) | Apache-2.0 | https://github.com/KittenML/KittenTTS | 2026-12-13 | Commercial use, modification, and redistribution allowed with notice retention. Weights are downloaded on demand by the user. | Optional plugin (`plugins/kitten_tts/`) uses the vendor package, which loads local model directories directly; attribution listed in Licenses. |
| Pocket TTS (`kyutai/pocket-tts`, optional `abogen[pocket]`) | MIT (code) / CC-BY-4.0 (weights) + Kyutai Acceptable Use Policy (gated HF access for voice cloning) | https://huggingface.co/kyutai/pocket-tts | 2026-12-13 | Commercial use allowed with CC-BY-4.0 attribution; AUP prohibits non-consensual voice cloning/impersonation, deception/disinformation, and unlawful/harmful use. | **First-use acceptance dialog** (`pocket_tts:cc-by-4.0-aup-2026`) + consent checkbox in voice cloning UI + attribution in Licenses. |
| Chatterbox (`ResembleAI/chatterbox`, `-turbo`, `-nano`, multilingual, optional `abogen[chatterbox]`) | MIT (code and weights) | https://github.com/resemble-ai/chatterbox | 2026-12-13 | Permissive MIT license; no acceptance or use-based restrictions. Generated audio embeds Resemble AI's PerTh perceptual neural watermark by default. | Attribution and PerTh watermark note in Settings > System & Performance > Licenses. No acceptance dialog (MIT needs none); voice-cloning consent is handled separately in the cloning UI. |
| Qwen3-TTS (`Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice`, `-Base`, `-VoiceDesign`, optional `abogen[qwen3]`) | Apache-2.0 | https://github.com/QwenLM/Qwen3-TTS | 2026-12-13 | Commercial use allowed with Apache-2.0 notice retention; models downloaded on demand. | Optional plugin (`plugins/qwen3_tts/`) + consent gate on voice cloning + attribution in Licenses. |
| VoxCPM 2 (`openbmb/VoxCPM2`, optional `abogen[voxcpm]`) | Apache-2.0 | https://huggingface.co/openbmb/VoxCPM2 | 2026-12-14 | Commercial use allowed with Apache-2.0 notice retention; 30-language 48 kHz weights are downloaded on demand. | Optional plugin (`plugins/voxcpm/`) + consent gate on voice cloning + attribution in Licenses. |
| VoxCPM 2 MLX 8-bit (`mlx-community/VoxCPM2-8bit`, Apple Silicon variant of the same engine) | Apache-2.0 | https://huggingface.co/mlx-community/VoxCPM2-8bit | 2026-12-14 | Commercial use allowed with Apache-2.0 notice retention. Conversion of the Apache-2.0 VoxCPM 2 weights to 8-bit MLX; weights are downloaded on demand, never bundled. | Catalogue variant `voxcpm-2-mlx-8bit` (macOS arm64 only) + attribution in Licenses; same cloning consent gate as the base engine. |
| mlx-audio (`Blaizzy/mlx-audio`, pip `mlx-audio>=0.6.10`) | MIT | https://github.com/Blaizzy/mlx-audio | 2026-12-14 | MIT notice retention on redistribution. Installs only on Apple Silicon macOS through a PEP 508 marker in the VoxCPM runtime. | Listed in the dependency notes here and in the Licenses panel; runs the MLX variant locally with no network use. |
| Audio8 TTS (`Edge0/Audio8-TTS-Preview-0.6b` / `Realistic`, optional `abogen[audio8]`) | Apache-2.0 | https://github.com/Edge0-AI/Audio8_TTS | 2026-12-13 | Commercial use allowed with Apache-2.0 notice retention. Note: older 0.1b preview used a custom community license and is not used. | Optional plugin (`plugins/audio8_tts/`) pinned to 0.6B Apache-2.0 release + attribution in Licenses. |
| Dot.TTS (`studio-dots-ai/dots.tts`, optional `abogen[dots]`) | Apache-2.0 | https://github.com/studio-dots-ai/dots.tts | 2026-12-13 | Commercial use allowed with Apache-2.0 notice retention. | Optional plugin (`plugins/dots_tts/`) + consent gate on voice cloning + attribution in Licenses. |
| IndexTTS 2.5 (`IndexTeam/IndexTTS-2.5`, optional `abogen[indextts]`) | Bilibili Model Use License Agreement | https://github.com/index-tts/index-tts/blob/main/LICENSE | 2026-12-14 | Use, commercial activity and redistribution follow the current Bilibili Model Use License Agreement. Abogen never redistributes weights; users download them from the official repository. | **Mandatory first-use acceptance dialog** (`index_tts:bilibili-model-use-license`) before voice selection and before download (`accepted_engine_licenses`), linking to the official agreement + attribution in Licenses. |
| CosyVoice 3 (`FunAudioLLM/Fun-CosyVoice3-0.5B-2512`, optional `abogen[cosyvoice]`) | Apache-2.0 | https://github.com/FunAudioLLM/CosyVoice | 2026-12-14 | Commercial use, modification and redistribution allowed with Apache-2.0 notice retention. Weights are downloaded on demand, not bundled. | Optional plugin (`plugins/cosyvoice/`) + consent gate on voice cloning + attribution in Licenses. No acceptance dialog (Apache-2.0 needs none). |
| MOSS-TTS-Nano (`OpenMOSS-Team/MOSS-TTS-Nano-100M`, optional `abogen[moss_tts_nano]`) | Apache-2.0 | https://github.com/OpenMOSS/MOSS-TTS-Nano | 2026-12-14 | Commercial use, modification and redistribution allowed with Apache-2.0 notice retention. Weights are downloaded on demand, not bundled. | Optional plugin (`plugins/moss_tts_nano/`) + consent gate on voice cloning + attribution in Licenses. No acceptance dialog (Apache-2.0 needs none). |
| Breeze-TTS-2 GGUF (`audio-cpp/audio.cpp-gguf`, `Raxdiam/Breeze-TTS-2-GGUF`) | BreezeBlue Research and Non-Commercial License v1.1 (weights & self-hosted audio outputs) | https://huggingface.co/BreezeBlue/breeze-tts-2 | 2026-12-14 | Research, educational, and personal non-commercial use allowed. No commercial rights on local GGUF weights or self-hosted audio; commercial use requires a separate commercial license or paid BreezeBlue API subscription. Abogen never redistributes weights. | **Mandatory first-use non-commercial acceptance dialog** (`breeze_tts_2:non-commercial-v1.1`) before voice selection and before download (`accepted_engine_licenses`), directing commercial users to BreezeBlue API + attribution in Licenses. |
| audio.cpp native runtime (`0xShug0/audio.cpp`, release v0.9.7) | Apache-2.0 | https://github.com/0xShug0/audio.cpp | 2026-12-14 | Commercial use, modification and redistribution allowed with Apache-2.0 notice retention. The prebuilt server is downloaded by the user at runtime, not bundled or redistributed by Abogen. | Attribution listed in Settings > System & Performance > Licenses; the archive's exact SHA-256 and byte size are verified before extraction. No acceptance dialog (Apache-2.0 needs none). |
| OmniVoice Local (`k2-fsa/OmniVoice`, pip `omnivoice==0.2.1`, optional `abogen[omnivoice]`) | Apache-2.0 (code) / CC-BY-NC-4.0 (weights) | https://huggingface.co/k2-fsa/OmniVoice | 2026-12-14 | Personal, research, and non-commercial use allowed with attribution; `NC` clause prohibits commercial use of the pre-trained weights. Abogen never redistributes weights. | **Mandatory first-use non-commercial acceptance dialog** (`omnivoice:cc-by-nc-4.0-2026`) before voice selection and before download (`accepted_engine_licenses`), directing commercial users to permissive engines (Kokoro, Pocket TTS, Qwen3-TTS, Chatterbox) + attribution in Licenses. |
| faster-whisper (`SYSTRAN/faster-whisper`, pip `faster-whisper>=1.1.0`) | MIT | https://github.com/SYSTRAN/faster-whisper | 2026-12-14 | Standard MIT notice retention on redistribution. Used only for optional local speech detection of reference voice clips; no audio leaves the machine. | Mandatory dependency listed here and in the Licenses panel; failures fall back to the manual transcript field. |
| Whisper base model weights (`Systran/faster-whisper-base`) | MIT | https://huggingface.co/Systran/faster-whisper-base | 2026-12-14 | MIT allows commercial use, modification and redistribution with notice retention. Weights are downloaded by the user into `<models>/whisper`, never bundled or redistributed by Abogen. | Downloaded on demand from Hugging Face into the configured models folder; listed in Licenses; not required for engines that do not need a transcript. |

### Refused or Excluded Engines (Not Bundled or Registered as Built-in Plugins)

| Candidate | License / Terms | Official source | Checked | Reason refused |
|---|---|---|---|---|
| Microsoft Edge TTS (`rany2/edge-tts`) | LGPL-3.0 client over unofficial Microsoft Edge Read Aloud endpoint | https://github.com/rany2/edge-tts | 2026-12-13 | Relies on an undocumented consumer browser endpoint governed by the Microsoft Services Agreement without automated/commercial grant or SLA. Refused; users should use the official Microsoft Azure Speech API provider instead. |
| VoxCPM 2 GGUF (`DennisHuang648/VoxCPM2-GGUF`, built on `tc-mb/llama.cpp-omni`) | Upstream repository terms (no portable headless binary) | https://huggingface.co/DennisHuang648/VoxCPM2-GGUF | 2026-12-14 | Deferred, not shipped. The upstream GitHub Releases publish only desktop GUI installers (`.dmg`/`.exe`), with no portable headless CLI or server binary, and a working setup needs a manual CMake/C++ build from source. Abogen cannot install or verify that reliably, so shipping it would mean offering a variant that does not run. Apple Silicon is covered by `voxcpm-2-mlx-8bit` instead. |

Findings that need a maintainer decision:

- Supertonic's OpenRAIL-M differs between model (OpenRAIL-M) and code
  (MIT). Our acceptance dialog presents the terms without us deciding
  their legal effect. Whether Abogen's hosted/server mode counts as
  "Distribution" under OpenRAIL-M section 4 when users connect remotely
  should be reviewed by the maintainer: weights are never redistributed
  by Abogen, but a lawyer should confirm the remote-use reading.
- PyQt6 (optional `abogen[pyqt]` extra) is dual-licensed GPL/commercial.
  Shipping the desktop GUI in a combined work needs the GPL obligations
  or a commercial license; this is a packaging decision (see below).

## API providers (user brings their own key)

Abogen never redistributes these services; the user contracts directly
with the provider. The obligation is to surface the official terms in
app (Settings > System & Performance > Licenses) and to warn that book
text is sent to the endpoint (existing privacy notice in Providers &
Models). Checked 2026-12-11.

| Provider | Terms | Official link |
|---|---|---|
| OpenAI-compatible endpoints | The endpoint operator's terms (OpenAI's own endpoints: OpenAI Terms of Use) | https://openai.com/policies/terms-of-use |
| ElevenLabs | ElevenLabs Terms of Service (+ Prohibited Use Policy; free tier non-commercial, paid tier commercial) | https://elevenlabs.io/terms-of-use |
| Microsoft Azure Speech | Microsoft Services Agreement / Azure terms | https://www.microsoft.com/en-us/servicesagreement |
| Google Cloud Text-to-Speech | Google Cloud Terms of Service | https://cloud.google.com/terms |
| Google AI Studio / Gemini TTS | Gemini API Additional Terms of Service + Google APIs Terms (unpaid services may use submitted content to improve products; paid services do not) | https://ai.google.dev/gemini-api/terms |
| Cartesia | Cartesia Terms of Service | https://www.cartesia.ai/legal/terms |
| Deepgram Aura | Deepgram Terms of Service | https://deepgram.com/terms |
| LocalAI (self-hosted TTS) | MIT (LocalAI server); loaded model weights carry their own licenses | https://github.com/mudler/LocalAI |
| Replicate (Kokoro / Chatterbox) | Replicate Terms of Service & Acceptable Use Policy + underlying model license | https://replicate.com/terms |
| BreezeBlue API | BreezeBlue Terms of Service (commercial output requires an active paid subscription at generation time) | https://breezeblue.ai |

LLM cleanup integrations follow the same rule: they call a
user-configured OpenAI-compatible endpoint under that operator's terms,
and the existing privacy notice applies.

## Fonts and frontend dependencies

| Component | License | Source | Checked | Notes |
|---|---|---|---|---|
| Inter (bundled via @fontsource/inter) | SIL Open Font License 1.1 | Bundled LICENSE in node_modules | 2026-12-11 | OFL allows embedding/bundling; keep the copyright notice with the font files (already the case). |
| JetBrains Mono (bundled via @fontsource/jetbrains-mono) | SIL Open Font License 1.1 | Bundled LICENSE in node_modules | 2026-12-11 | Same as above. |
| epubjs | BSD-2-Clause | package.json license field | 2026-12-11 | Permissive; notice retention. |
| jszip | (MIT OR GPL-3.0-or-later) | package.json license field | 2026-12-11 | We rely on the MIT option; include the MIT license text in distribution notices. |

## Python dependencies (groups)

Most direct dependencies are MIT/BSD/Apache-2.0 (FastAPI, uvicorn,
httpx, numpy, soundfile, ebooklib, beautifulsoup4, PyMuPDF, mutagen,
spacy, kokoro, misaki, supertonic SDK, static-ffmpeg package itself).
Rows that matter for distribution:

| Dependency | License | Checked | Notes |
|---|---|---|---|
| PyQt6 + pygame (optional `abogen[pyqt]` extra) | GPL v3 or commercial (PyQt6); pygame LGPL | 2026-12-11 (package metadata) | The legacy desktop GUI is an optional extra, not bundled in the default install. Distributing a combined PyQt6 build triggers GPL source obligations or requires a commercial license: **maintainer/packaging decision**, already the status quo upstream. |
| static-ffmpeg (downloads static FFmpeg builds at runtime) | The wrapper package is MIT; the downloaded FFmpeg binaries are separate works (FFmpeg is LGPL/GPL depending on build) | 2026-12-11 | Binaries are downloaded by the user at runtime into the local cache, not redistributed by Abogen. Keep the runtime-download behaviour. |
| torch (optional CUDA/ROCm extras) | BSD-3-Clause | 2026-12-11 | Optional extra; follows PyTorch terms. |

Policy for the rest: permissive licenses dominate; keep third-party
license texts that ship inside packages untouched, and re-run this audit
when adding any dependency with a copyleft or use-restricted license.

## What we intentionally do not do

- We do not bundle model weights in the repository or wheel; engines
  download theirs from the official repositories above at first use,
  respecting Strict Offline Mode.
- We do not accept terms on the user's behalf anywhere except the first-use
  acceptance dialogs, which record the user's own acceptance.
- PyQt GUI note: the legacy PyQt app shares the settings store (including
  `accepted_engine_licenses`) but does not present the acceptance dialog
  itself; the web UI gate is the enforced first-use point. Maintainer
  decision if parity is required there.
