# AGENTS.md - Segmentation & Subtitle System Contract

## Git & Commit Policy

- **Never commit automatically.** Always ask the user for explicit confirmation before running `git commit`.
- **Always inspect the full `git diff` and `git status` before writing a commit message.** When the user instructs you to commit, determine the commit message from the actual repository diff being committed (staged and unstaged changes), never solely from the latest task or conversation turn.

## Code & Writing Style Policy

- **Never use em dashes (U+2014) in user-facing text, UI copy, documentation, comments, or commit messages.** Use ASCII hyphens (`-`), colons (`:`), or commas instead. Book-parsing, text-extraction, and TTS text-normalization logic that processes punctuation inside user books is exempt.
- **Never mention third-party AI chat/CLI product names** (`opencode`, `chatgpt`, `gemini`) anywhere in code, UI copy, comments, documentation, or commit messages.

## Agent Server Policy (testing/live verification)

- **Never leave an Abogen server running in the background when you finish.** Any server started for testing or verification must be stopped before the task ends, and the final report must not claim success while a test server is still listening.
- **Only use ports that are not already in use for your own testing.** Before starting a test server, check the port is free (for example `ss -ltnp | grep <port>` or a bind check) and pick an unused port instead of the default 8808. Never start a test instance on 8808 when something already listens there.
- **Never kill a server you did not start during the task without checking.** If an Abogen instance is already running when you start (for example the user's own launch), leave it alone, work around it on a free port, and mention it. Only stop servers you started yourself, plus any leftover instance that blocks the user's own launch and that the user explicitly asks you to stop.
- **Clean up every time**: stop test servers when verification is done (SIGTERM first, confirm the port is free with `ss -ltn`), delete temporary drafts/files you created through the API, and restore any settings values you changed while testing.

## Frontend Build Policy

- **After editing any file under `frontend/`, ALWAYS run `npm run build` in `frontend/` before finishing the task.** The Python server serves the built assets from `abogen/adapters/http/static/`, so unbuilt frontend changes are invisible when testing in the browser. Fix any build failure before reporting the work as done, and do not leave stale built assets behind.

## Structural Changes & Compatibility Policy (single-core branch)

- **No legacy shims for pre-refactor releases.** While work happens on the
  `single-core` branch, the app has been completely refactored since the previous
  releases, so do not add legacy aliases, deprecated entry points, compatibility
  functions, or deprecation periods to keep old command names, flags, modules,
  APIs, config files, settings keys, or environment variables working for users
  of previous versions.
- **Rename or remove outright, then update every caller.** When a structural
  change renames or removes something (a command, subcommand, flag, module,
  function, config file, settings key, or environment variable), delete the old
  form in the same change and update all in-repo callers, documentation,
  Docker/config files, frontend text, and tests to the new form. Record the
  breaking rename or removal in the Unreleased section of `CHANGELOG.md`.
- **Config files and their variables follow the same rule.** Renaming a config
  file, a settings key, or an environment variable (for example an `ABOGEN_...`
  variable) means renaming it everywhere it is defined, read, or documented in
  the same change and deleting the old name. Do not keep fallback code that
  reads both the old and new names for pre-refactor releases.
- This policy covers the code surface and configuration (commands, flags,
  modules, functions, config files, settings keys, and environment variables).
  It does not remove deliberate data or settings migrations that already exist,
  and it should be reassessed once `single-core` has been released.

This document is the source of truth for how text is split for **voice
processing** (TTS engine segmentation) and **subtitle processing**, across
languages, TTS engines, and subtitle modes. It was written after a bug where
sentence modes "processed all text as a whole" (one merged engine segment →
one giant subtitle). **Do not change this behavior without updating this
table.**

## Voice processing - split pattern passed to the TTS engine

`get_split_pattern(language, mode)` in `abogen/domain/split_pattern.py` is the
default; the spaCy pre-TTS path overrides it. The unified core pipeline uses
`spacy_pre_tts_segmentation` (`abogen/domain/conversion_pipeline.py` via
`abogen/application/conversion_executor.py`), and legacy `abogen-gui`
(`abogen/pyqt/conversion.py`, ~line 860) must stay in sync.

| Subtitle mode | English (en-US/en-GB) | Non-English, spaCy ON | Non-English, spaCy OFF | CJK (ja/zh) |
|---|---|---|---|---|
| Disabled | `\n` | spaCy pre-split, engine `\n` | `\n+` | `(?<=[.!?؟。！？।])\s*\|\n+` |
| Line | `\n` | spaCy pre-split, engine `\n` | `\n` | `(?<=[.!?؟。！？।])\s*\|\n+` |
| Sentence | `\n` | spaCy pre-split, engine `\n` | `(?<=[.!?؟。！？।])\s+\|\n+` | `(?<=[.!?؟。！？।])\s*\|\n+` |
| Sentence + Comma | `\n` | spaCy pre-split, engine `\n` | `(?<=[.!?,؟。！？،،、।])\s+\|\n+` (commas kept) | `(?<=[.!?,؟。！？،،、।])\s*\|\n+` |
| Sentence + Highlighting | `\n+` | `\n+` | `\n+` | `\n+` |
| N words ("5 words") | `\n` (→ Disabled) | `\n+` | `\n+` | Disabled CJK pattern |

Rules baked into this table:

- **English voice splitting is ALWAYS newline-only** for Disabled, Line,
  Sentence, and Sentence + Comma. English sentence/comma boundaries are
  produced ONLY at subtitle time (spaCy post-TTS / regex fallback). Never add
  punctuation to the English engine pattern.
- **Non-English + spaCy ON**: spaCy pre-segments the text (pre-TTS); the
  engine pattern is `\n` for Sentence AND Sentence + Comma - **never commas**.
  spaCy is skipped when the toggle is off, mode is Disabled/Line, or input is
  a subtitle file.
- **Non-English + spaCy OFF** (toggle off, spaCy failure, subtitle input): the
  default pattern is used - Sentence + Comma KEEPS its commas here. This is
  the intentional fallback, not a bug.
- CJK: punctuation-based patterns for Disabled/Line (historical); spacing is
  `\s*` (no spaces needed between CJK chars).
- Engine-level extra chunking (applies after the pattern): kokoro English
  re-chunks at ~510 phonemes; kokoro non-English at ~400 chars; supertonic
  caps each part at 300 chars.

## Subtitle processing - post-TTS, from tokens

| Mode | Behavior |
|---|---|
| Disabled | no subtitles |
| Line | one entry per TTS segment (line) |
| Sentence | sentence boundaries: English → spaCy; others → regex on `[.!?…]` |
| Sentence + Comma | sentence + comma boundaries at subtitle time (both languages) - commas never affect voice |
| Sentence + Highlighting | karaoke `{\kf…}` per word, grouped by sentence |
| N words | groups of N words by whitespace counting |

Token granularity (timing quality): kokoro English emits **per-word tokens**
with timestamps; kokoro non-English and supertonic emit **no tokens** → each
engine segment becomes one FakeToken, split by regex with proportional timing
when it contains multiple sentences.

## Hard invariants (breaking these reintroduces the original bug)

1. `Pipeline.__call__` (`abogen/tts_plugin/utils.py`) must yield ONE `Segment`
   per engine segment (with tokens) - never merge segments back into the
   whole text. `SynthesizedAudio.segments` carries the per-segment data;
   engines expose it in `plugins/kokoro/engine.py` and
   `plugins/supertonic/engine.py`.
2. `tts_segments` (`abogen/domain/conversion_pipeline.py`) restores trailing
   whitespace on segment-boundary tokens ONLY for real per-word tokens, never
   for FakeToken fallbacks.
3. `_to_language_enum` must return `lang_code` as-is when it is already a
   `Language` enum (`str(Language.ES)` is `"Language.ES"`, which silently
   resolved to EN_US and disabled spaCy pre-TTS for every language in WebUI).
4. English must never use spaCy for PRE-TTS segmentation - only for subtitles.

## GPU batching

Segmentation decides *what* a segment is; batching only decides which segments
share a GPU pass. It must never change segment boundaries, order or tokens.

- `plugins/kokoro/batching.py` runs many segments per forward pass on CUDA.
  Segments still come from the stock `KPipeline`. CPU/MPS use the stock model.
- Padding must not affect shorter items. Any layer with a bias (or a kernel
  wider than 1) makes padding non-zero, so clear it again before the next
  convolution. Check changes in float64: float32 phase drift hides such leaks.
- VRAM is capped on purpose. Windows pages VRAM to system RAM instead of
  failing, which is far slower than using smaller batches.
- Callers with many small texts (chunks, spaCy sentences) must go through
  `SpeechQueue` (`abogen/domain/speech_queue.py`), not call the backend in a
  loop. Both UIs do this; keep them in sync.
- Don't check for cancellation in a job generator: it runs inside the engine.
- Batches finish many segments at once, so GUI progress/log handlers get bursts.
  They must not call `processEvents()`: it nests the handlers until the stack overflows.

## Guarded by tests

- `tests/test_split_pattern.py` - English newline-only; non-English sentence
  patterns; CJK behavior.
- `tests/test_domain_conversion_pipeline.py` - `tts_segments` / spaCy
  segmentation helpers.
- `tests/test_kokoro_batching.py` - batched output equals the stock model;
  order, batch budget and out-of-memory handling.
- `tests/test_speech_queue.py` - read-ahead order, background audio writer.
- `tests/test_pyqt_progress.py` - bursts of progress updates don't nest.
- `tests/test_architecture_layers.py` - single-core domain/application/infrastructure boundary checks.
- `tests/test_http_api_contract.py` - FastAPI HTTP/SSE endpoints, security middleware, and SPA serving.
- `tests/test_desktop_and_cli.py` - local server launcher, CLI subcommands, and PyPI packaging guards.
- `tests/test_api_providers.py` - API provider store, synthesis engine, and HTTP endpoints.
- `tests/test_live_reader.py` - Subtitle parser, live WAV chunk streaming, and reader manifest endpoints.
- `tests/test_single_source_settings.py` - one-source settings contract: registry uniqueness, no "Default ..." keys/labels, legacy key migration (see `docs/settings-single-source.md`).
- `tests/test_security_hardening.py` - Scaffold injection, derived session cookie, security headers, FS-jail bypasses, OPDS origin lock, secret masking/permissions, parser caps (see `docs/security-and-privacy.md`).
- Full suite: `.venv/bin/pytest tests/ -q` (expect 1900+ passing).

## Project Architecture Map

See [docs/project-structure.md](docs/project-structure.md) for the full layout of the single-core Python backend (`domain/`, `application/`, `infrastructure/`, `tts_plugin/`, `adapters/`) and the modular React frontend (`api/`, `hooks/`, `components/{ui,layout,models,reader,settings}/`, `pages/`).

See [DESIGN.md](DESIGN.md) for Abogen's visual design system (color roles, typography scale, component styles, flat depth rules, and responsive principles) and [docs/design-system.md](docs/design-system.md) for frontend implementation wiring.


## Settings and Licensing Docs

- Settings are defined once in `SETTINGS_REGISTRY` and rendered everywhere through the shared store/field. Read [docs/settings-single-source.md](docs/settings-single-source.md) before adding or renaming any setting or label. Never define a setting, label or option list twice.
- Before adding or changing any engine, model, API provider, voice, font, dataset or dependency, follow the mandatory procedure in [docs/licensing-and-terms.md](docs/licensing-and-terms.md): check the current official license/terms, record them in its table, implement the required measures, and refuse the addition if the terms do not allow our use.
