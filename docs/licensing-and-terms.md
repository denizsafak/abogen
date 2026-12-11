# Licensing and Terms

This document records the licenses and usage terms for everything Abogen
uses or offers, what they require of us, and what we implemented in
response. It was audited on **2026-12-11** against official license texts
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
- We do not accept terms on the user's behalf anywhere except the
  Supertonic first-use dialog, which records the user's own acceptance.
- PyQt GUI note: the legacy PyQt app shares the settings store (including
  `accepted_engine_licenses`) but does not present the acceptance dialog
  itself; the web UI gate is the enforced first-use point. Maintainer
  decision if parity is required there.
