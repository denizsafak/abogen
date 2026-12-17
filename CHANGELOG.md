# Unreleased
- Removed the Settings > System & Performance > Licenses list. License terms stay available from each model in Models > About, and models that require acceptance still show the first-use acceptance dialog before installation and before voice selection.
- Redesigned Settings appearance and backup sections and unified the theme background tokens: the category rail now holds the surface container while setting sections render flat on the canvas, the Appearance Theme chooser is a compact inline icon control next to its title labeled System/Light/Dark, child settings render like every normal row without left indentation, and Backup & Import is a single-column flat list. Reader settings now scroll again.
- The "Choose a Voice" pop-up expands the selected voice's model and scrolls to it on open, and the Voices page does the same on its first visit while remembering the user's expanded/collapsed models and scroll position across tab and page switches.
- The Models Filters popover now sizes to its full content height, removing the clipped scrollbar on the status and capabilities fields.
- Voice preview buttons and the reader/player play controls now stay on the monochrome black/white primary theme while idle and switch to the app's accent orange theme only while playing or loading (loading is dimmed while a preview or audio chunk is prepared). The selected voice's preview button uses an orange background with a white checkmark while idle; on hover it returns to the default primary theme and the checkmark rotates, scales and fades into the Play icon with token-based smooth transitions for its background, icons and loading state. Selected list rows now keep their active background with a slight border so the current choice is clearer.
- Removed the duplicate Voice Model selector from the New page (the selected model is configured on the Models page), and made Global narrator settings, Settings, and the New page share one provider-scoped language list.
- The "Choose a Voice" pop-up and the Voices page now share one catalog data hook and provider-visibility rule, so both show the same models and voices.
- Fixed saved designed voices changing voice on playback: the saved seed and locked anchor reference clip now apply consistently to previews, conversions, and worker-isolated engines.
- Unified neutral backgrounds behind one surface token: inputs, dropdowns, selected options, alerts, badges, pills and containers now share the same background color in light and dark themes, with one hover tint and no near-duplicate gray tokens; text inputs and textareas also use the same hairline resting border as containers.
- Input and textarea hover/focus outlines now use one subdued shared `--c-field-border-active` color in light and dark themes instead of bright opaque ink and focus borders.
- Models lists now render alphabetically by visible name: local engines, spaCy languages, API providers, API model options, loaded-model rows, and the model/provider groups in the shared Voices catalog and picker. Inside each model, voices keep their existing language-category order, split categories by language variant and gender (American English female/male, British English female/male, and so on), and sort alphabetically within each category; custom mixes, cast presets, and cloned voices keep their previous ordering.
- Unified language handling through one shared language system: model language options are scoped to supported languages, equivalent codes map across providers (en-US/en, en-GB, pt-BR/pt and regional aliases), unsupported selections fall back to a supported language, and switching the narrator model or voice updates the stored and Listen Only session language instead of leaving a stale unsupported option.
- Removed the legacy `ABOGEN_OUTPUT_ROOT` alias; `ABOGEN_OUTPUT_DIR` is the single environment variable for the rendered audio/subtitle output root across the runtime, settings, Docker, and docs.
- Reorganized the backend and test layout: moved root domain helpers (`chunking`, `text_extractor`, `subtitle_utils`, `speaker_analysis`, `speaker_configs`, `entity_analysis`, `voice_formulas`, `voice_profiles`, `voice_cache`) and normalization modules (`kokoro_text_normalization`, `normalization_settings`, `spacy_utils`, `spacy_contraction_resolver`, `word_substitution`) into `abogen/domain/` (with `domain/normalization/` preserving the existing `abogen.domain.normalization` public API); moved `llm_client.py` to `integrations/llm.py`, `hf_tracker.py` to `infrastructure/huggingface.py`, `pronunciation_store.py` to `infrastructure/pronunciation_store.py`, and `book_parser.py` to `pyqt/book_parser.py`; removed dead root and package modules/shims (`gui.py`, `main.py`, `queue_manager_gui.py`, `voice_formula_gui.py`, `queued_item.py`, `heteronym_overrides.py`, `voice_metadata.py`, `debug_tts_samples.py`, `domain/speaker_metadata.py`, `application/chapter_selection.py`, `pyqt/conversion_adapter.py`); moved loader fixture plugins to `tests/fixtures/plugins/` so shipped plugin auto-discovery tests scan only `plugins/`; refreshed `docs/project-structure.md`, `docs/architecture-single-core.md`, `docs/getting-started.md`, `docs/testing.md`, `docs/contributing.md`, and `docs/licensing-and-terms.md` (CosyVoice 3 and MOSS-TTS-Nano are isolated runtimes without pip extras).
- Hardened credentials and outbound requests: provider, LLM, and integration secrets are bound to their configured origin and cleared when the base URL origin changes; API writes and backup imports reject environment-variable references while local config files still resolve full-value uppercase `{env:VAR}`/`$VAR` references; provider clients no longer follow redirects and Replicate poll URLs must stay on the configured origin and pass SSRF checks; saved-secret test requests require a matching configured origin.
- Hardened local runtime privacy and filesystem boundaries: auto-discovered CWD `.env` files ignore sensitive `ABOGEN_*` and loader/system keys while explicit `ABOGEN_ENV_FILE` loads normally; blank bind hosts normalize to loopback; log directories/files and voice, clone, design, sidecar, activity, and upload files use owner-only permissions with token and book-snippet scrubbing; Listen-Only sessions are RAM-only with idle/count/text caps and authenticated keepalive cleanup on pagehide/unmount; ephemeral activity and preview/take caches have TTLs and are never persisted; sensitive responses use `no-store`; clear-cache only removes app-owned ephemeral caches; remote responses redact host paths and use root aliases; uploads stream with limits, failed/cancelled conversions clean partial artifacts, and model/provider path injection is blocked.
- Improved backend performance: revisioned caches for model store, selection, hardware probing, runtime catalog, settings/model paths, library scans/progress lookups, job metadata, reader manifests, and provider voices; throttled compact activity persistence and slim job list payloads; skipped unchanged sidecar writes; streamed EPUB3 export and combined M4B finalization; batched tempo conversion; single-file worker PCM transfer and variant caching; Listen-Only/preview pipeline reuse; subtitle growth/log throttling; streamed draft uploads and draft chapter reuse.
- Improved frontend performance and UI/UX: separated player core state from the external playback clock, stopped stable pages from subscribing to high-frequency progress, coalesced SSE invalidations, removed duplicate reader manifest polling, fixed reader search/typography, restored scroll positions per route/tab via `sessionStorage`, unified API (blue) and local (green) tokens, opened voice setup notices in place, and added shared folder management, restore actions, pop-up footers, and accessible primitives.
- Consolidated duplicated helpers into shared frontend/backend modules for errors, formatting, overlay Escape handling, preview error payloads, query invalidation, settings integration defaults, voice preview failure presentation, scroll memory, settings/env-reference parsing, and model selection, and removed the stale `docker-compose.webui.yml` duplicate (use `docker-compose.yaml`).
- Updated CI and build infrastructure: `.github/workflows/test_pip.yml` now runs frontend tests, typecheck, and build alongside the backend matrix and watches frontend/docs/tests changes; `Dockerfile` copies `abogen/` (including `VERSION` and built static assets) and `plugins/` before package install; frontend tests use `node --test "src/__tests__/*.test.ts"` instead of a hardcoded list; removed the unused generated `frontend/src/api/schema.d.ts` and `openapi-typescript` dev dependency; rewrote `docs/testing.md` and updated `docs/security-and-privacy.md` to match current tests and hardening.
- Fixed the GPU/memory panel showing impossible values and 0 MB rows: installed weight scanning now dedupes symlinks/hardlinks and native `.audiocpp.gguf` aliases, loaded entries report `memory_bytes`, and used-by-Abogen is capped to live GPU usage with clamped progress bars. The engine setup summary is now a minimal inline header, and the Voice Designer modal fills its body without dead bottom space and with a properly spaced center divider.
- Fixed leaked VoxCPM/audio.cpp server processes that kept 2-3 GB of VRAM mapped after unloading and caused Vulkan OOM errors in later voice designs. Native engines now dispose their server process and process group on unload/eviction/cancel/shutdown, unloading clears cached preview pipelines, owned pipelines dispose their engines, orphaned servers from a dead Abogen process are cleaned up, OOM errors from native runtimes are recognized and cleaned up, and requested variants are resolved correctly for native engines.
- Fixed the Voices and Models pages flashing their empty state while the first request was still loading; both now render skeleton rows until real data arrives.
- Engines now load only on demand: browsing Voices or expanding a model group no longer preloads weights, and startup leaves the loaded-model list empty.
- Removed the model-wide Voice Direction setting from engine settings popups for engines that already store direction per voice. Preset voices on those engines can now set their own individual direction from the voice row menu, stored in the shared `voice_directions` setting.
- Redesigned the sidebar GPU memory and loaded models panel, the engine Manage popups and the Set up popups with clearer hierarchy, model cards, status grouping and consistent actions.
- Replaced static memory guesses when loading models with real installed weight file sizes plus working-set headroom, live free-memory probes, per-device measured VRAM/RSS reuse, and llama.cpp-style reclaim-and-retry on out-of-memory. Worker allocator arenas are bounded so disposed workers return RAM promptly.
- Fixed GPU precision selection for every optional engine: AMD ROCm RDNA2 cards (`gfx1030`) now load float16 instead of crashing or stalling in rocBLAS, RDNA3+ and CDNA2+ keep native bfloat16, Intel Arc XPU gets bfloat16, Apple Silicon MPS gets float16, and multi-GPU systems pass the selected device index. Deterministic seeds now cover Metal and XPU as well as CUDA.
- Added the `voxcpm-2-mlx-8bit` Apple Silicon variant (Apache-2.0, 8-bit MLX, about 3.2 GB): 35% smaller and up to 2x faster than the base VoxCPM 2 weights on M-series Macs, running locally through `mlx-audio`. It is offered only on macOS arm64.
- Made the remaining hardware paths vendor-neutral: Kokoro batching no longer crashes when the driver cannot report VRAM, Supertonic picks the best available ONNX provider (CUDA, ROCm, DirectML, Core ML or OpenVINO), the Breeze-TTS-2 native server starts without a console window on Windows, and the preview fallback only treats real accelerator errors as GPU failures.
- Simplified Qwen3-TTS to three clearly named variants: Preset Voices (1.7B), Voice Cloning (1.7B) and Voice Design (1.7B), and removed the `qwen3-tts-0.6b-customvoice` variant. Each variant now shows a plain-language description in the engine dialog.
- Removed the "Add weights" custom weights feature entirely: the custom model store, `POST/DELETE /api/models/custom`, its request schema, the custom variant projection in the engine catalogue, capability routing through user records, and the `custom_models.json` file are gone. Models now come only from the curated catalogue.
- Fixed installing CosyVoice 3 source archives that contain links: symlinks and hardlinks in an upstream tarball are now skipped safely instead of failing the install, while `..` traversal, absolute paths and device entries are still refused. A failed runtime install also always removes its temporary folder and downloaded `source-part-*.tar.gz` archives, keeping only `logs/install.log` for diagnostics.
- Upgraded VoxCPM to VoxCPM 2 (Apache-2.0): 30-language 48 kHz voice cloning and voice design, pinned to `voxcpm==2.0.3` with a wheel-only `kaldifst` install. The old `voxcpm-1.5` catalogue entry is gone, so existing selections move to `voxcpm-2`.
- Added CosyVoice 3 (Apache-2.0) and MOSS-TTS-Nano (Apache-2.0), each with its own isolated runtime and pinned weights.
- Added the cross-platform audio.cpp v0.9.7 native runtime for Breeze-TTS-2 (Apache-2.0): Linux x64, Windows x64, macOS Apple Silicon and macOS Intel, using Vulkan, Metal or the CPU. The runtime is a single verified download (exact SHA-256 and byte size checked before extraction), about 42-88 MB, with no PyTorch or CUDA Toolkit install. Device discovery parses `--list-devices` so the best GPU is selected automatically.
- Replaced the single Breeze-TTS-2 full-precision entry with three GGUF variants on the native runtime: Q8_0 (recommended, 6 GB+ GPUs or CPU), Q4_K (compact for tighter 6 GB GPUs) and BF16 (full precision for 8 GB+ GPUs or Apple Silicon). All three keep the non-commercial acceptance gate and the reference transcript requirement for cloning.
- Corrected the IndexTTS 2.5 catalogue to the Bilibili Model Use License Agreement with a first-use acceptance dialog, matching the engine manifest.
- Fixed multi-engine runtime, GPU residency and API provider metadata so the catalogue, model manager, runtime manager and frontend license list agree on engine ids, sizes, revisions and license gates.
- Corrected engine sizes and download filters: Pocket TTS now downloads about 420 MB instead of the full repository, Supertonic 3 is about 410 MB, and Chatterbox variants only fetch their own checkpoints.
- Renamed the standalone server command `abogen-web` to `abogen-server` and removed the duplicate `abogen-cli web`/`serve` subcommands. Use `abogen-server` (for example with `--host 0.0.0.0` for LAN/Docker) for the standalone server; the local app remains `abogen`.
- The local launcher (`abogen`) no longer invents a sign-in token on startup: `abogen` runs without the token system unless you configure one (`--auth-token`, `ABOGEN_AUTH_TOKEN`/`ABOGEN_AUTH_TOKEN_FILE`, or `--random-auth-token`). Previously it generated and persisted a token (printed as a `?t=...` Launch URL) even when none was requested.
- When the backend cannot be reached (or this browser is not signed in), the studio now shows a proper landing / connection-lost / sign-in screen with automatic reconnect instead of a bare data-less UI. This fixes opening Abogen in a fresh browser such as Firefox, where the shell loaded but every backend call failed silently.
- Notifications were redesigned to a minimal style: quiet neutral cards with no colored outlines, a small soft status glyph, and hover-to-pause auto-dismiss.
- Settings now apply instantly (no Save button) through one shared store: every page shows the same live values, changes notify once per setting, text fields save explicitly with Save/Cancel, and any value that differs from its default gets an icon-only restore button next to its title.
- Confirmations and alerts now use a shared in-app dialog (with destructive styling, focus trap and Escape) instead of operating-system dialogs, and every pop-up shares one footer layout with actions on the right.
- Pop-up, dialog, drawer, dropdown and toast animations now share one set of duration/easing tokens and play reliably on first open and quick reopen, respecting reduced-motion preferences.
- Fixed cancelling in the local server: the remaining chapters were still processed in the background, and the next queued item could start.
- Conversions with Kokoro on NVIDIA GPUs are now several times faster. Segments are synthesized in large batches instead of one at a time, and audio is encoded in the background instead of pausing synthesis.
- Fixed the local server crashing with a stack overflow when many progress updates arrived at once.
- Fixed the local server hanging at "Embedding metadata into M4B output" when started without a console.
- No more `.ffmpeg.log` files next to the output. If encoding fails, ffmpeg's messages are shown in the error.
- M4B encoding is about 3x faster (uses ffmpeg's `fast` AAC coder).
- Fixed repeat conversions overwriting the previous audiobook and its subtitles. The merged output now gets a `_2`, `_3`, ... suffix when a file with the same name already exists, issue mentioned in [#203](https://github.com/denizsafak/abogen/issues/203).
- When no original filename is set, the merged output is now named after the source file (e.g. `my_novel.wav`) instead of `output.wav`.

# 1.3.0
- Special thanks to [@jeremiahsb](https://github.com/jeremiahsb) for his [massive contribution](https://github.com/denizsafak/abogen/pull/120) (>55k lines!) that brought the Web UI, EPUB 3 pipeline, and core architectural improvements to life.
- Added an EPUB 3 packaging pipeline that builds media-overlay EPUBs from generated audio and chunk metadata.
- Persisted chunk timing metadata in job artifacts and exercised the exporter with automated tests.
- Added Flask-based Web UI (`abogen-web`) for Docker and headless server deployments.
- Reorganized codebase to support both PyQt6 desktop GUI and Web UI from a shared core.
- Added Supertonic TTS engine support with GPU acceleration.
- Added entity analysis and pronunciation override system for proper nouns.
- Added speaker/role assignment for multi-voice "theatrical" audiobooks.
- Added Calibre OPDS and Audiobookshelf integration.

# 1.2.5
- Added new option: `Override item settings with current selection` in the queue manager. When enabled, all items in the queue will be processed using the current global settings selected in the main GUI, overriding their individual settings. When disabled, each item will retain its own specific settings.
- Fixed `Error "Could not load the Qt platform plugin "xcb"` error that occurred in some Linux distributions due to missing `libxcb-cursor0` library by conditionally loading the bundled library when the system version is unavailable, issue mentioned by @bmcgonag in #101.
- Fixed the `No module named pip` error that occurred for users who installed Abogen via the [**uv**](https://github.com/astral-sh/uv) installer.
- Fixed defaults for `replace_single_newlines` not being applied correctly in some cases.
- Fixed `Save chapters separately for queued epubs is ignored`, issue mentioned by @dymas-cz in #109.
- Fixed incorrect sentence segmentation when using spaCy, where text would erroneously split after opening parentheses.
- Improvements in code and documentation.

# 1.2.4
- **Subtitle generation is now available for all languages!** Abogen now supports subtitle generation for non-English languages using audio duration-based timing. Available modes include `Line`, `Sentence`, and `Sentence + Comma`. (Note: Word-level subtitle modes remain English-only due to Kokoro's timestamp token limitations.)
- New option: **"Use spaCy for sentence segmentation"** You can now use [spaCy](https://spacy.io/) to automatically detect sentence boundaries and produce cleaner, more readable subtitles. Quick summary:
    - **What it does:** Splits text into natural sentences so subtitle entries read better and align more naturally with speech.
    - **Why this helps:** The previous punctuation-based splitting could break sentences incorrectly at common abbreviations (e.g. "Mr.", "Dr.", "Prof.") or initials, producing wrong subtitle breaks. spaCy avoids those false splits by using linguistic rules to detect real sentence boundaries.
    - **For Non-English:** spaCy runs **before** audio generation to create better sentence chunks for TTS.
    - **For English:** spaCy runs **during** subtitle generation to find accurate sentence breaks after TTS.
    - **Note:** spaCy segmentation is only applied when subtitle mode is `Sentence` or `Sentence + Comma`. When turned off, it falls back to simple punctuation-based splitting.
- New option: **Pre-download models and voices for offline use** You can now pre-download all required Kokoro models, voices, and spaCy language models using this option in the settings menu. Allowing you to use Abogen completely offline without any internet connection.
- Added support for `.` separator in timestamps (e.g. `HH:MM:SS.ms`) for timestamp-based text files.
- Optimized regex compilation and eliminated busy-wait loops.
- Possibly fixed `Silent truncation of long paragraphs` issue mentioned in [#91](https://github.com/denizsafak/abogen/issues/91) by [@xklzlxr](https://github.com/xklzlxr)
- Fixed unused regex patterns and variable naming conventions.
- Improvements in code and documentation.

# 1.2.3
- Same as 1.2.2, re-released to fix an issue with subtitle timing when using timestamp-based text files.

# 1.2.2
- **You can now voice your subtitle files!** Simply add `.srt`, `.ass` or `.vtt` files to generate timed audio. Alternatively, add a text file with timestamps in `HH:MM:SS` or `HH:MM:SS,ms` format to generate audio that matches the timestamps. See [here](https://github.com/denizsafak/abogen?tab=readme-ov-file#about-timestamp-based-text-files) for detailed instructions.
    - New option: **"Use silent gaps between subtitles"**: Prevents unnecessary audio speed-up by letting speech continue into the silent gaps between subtitles.
    - New option: **"Subtitle speed adjustment method"**: Choose how to speed up audio when needed:
        - **TTS Regeneration (better quality):** Re-generates the audio at a faster speed for more natural sound.
        - **FFmpeg Time-stretch (better speed):** Quickly speeds up the generated audio.
- Added support for embedding cover images in M4B files. Abogen now automatically extracts cover images from EPUB and PDF files. You can also manually specify a cover image using the `<<METADATA_COVER_PATH:path>>` tag in your text file. (To prevent MPV from showing the cover image, you can add `audio-display=no` to your MPV config file.)
- Fixed `[WinError 1114] A dynamic link library (DLL) initialization routine failed` error on Windows, pre-loading PyTorch DLLs before initializing PyQt6 to avoid DLL initialization errors, mentioned in #98 by @ephr0n.
- Potential fix for `CUDA GPU is not available` issue, by ensuring PyTorch is installed correctly with CUDA support on Windows using the installer script.
- Improvements in code and documentation.

# 1.2.1
- Upgraded Abogen's interface from PyQt5 to PyQt6 for better compatibility and long-term support.
- Added tooltip indicators in queue manager to display book handler options (`Save chapters separately` and `Merge chapters at the end`) for queued items.
- Added `Open processed file` and `Open input file` options for items in the queue manager, instead of just `Open file` option.
- Added loading gif animation to book handler window.
- Fixed light theme slider colors in voice mixer for better visibility (for non-Windows users).
- Fixed subtitle word-count splitting logic for more accurate segmentation.
- Improvements in code and documentation.

# 1.2.0
- Added `Line` option to subtitle generation modes, allowing subtitles to be generated based on line breaks in the text, by @mleg in #94.
- Added a loading indicator to the book handler window for better user experience during book preprocessing.
- Fixed `cannot access local variable 'is_narrow'` error when subtitle format `SRT` was selected, mentioned by @Kinasa0096 in #88.
- Fixed folder and filename sanitization to properly handle OS-specific illegal characters (Windows, Linux, macOS), ensuring compatibility across all platforms when creating chapter folders and files.
- Fixed `/` and `\` path display by normalizing paths.
- Fixed book reprocessing issue where books were being processed every time the chapters window was opened, improving performance when reopening the same book.
- Fixed taskbar icon not appearing correctly in Windows.
- Fixed "Go to folder" button not opening the chapter output directory when only separate chapters were generated.
- Improvements in code and documentation.

# 1.1.9
- Fixed the issue where spaces were deleted before punctuation marks while generating subtitles.
- Fixed markdown TOC generation breaks when "Replace single newlines" is enabled.
- Improvements in code and documentation.

# 1.1.8
- Added `.md` (Markdown) file extension support by @brianxiadong in PR #75
- Added new option `Configure silence between chapters` that lets you configure the silence between chapters, mentioned by @lfperez1982 in #79
- Better indicators and options while displaying and managing the input and processing files.
- Improved the markdown logic to better handle various markdown structures and cases.
- Fixed subtitle splitting before commas by combining punctuation with preceding words.
- Fixed save options not working correctly in queue mode, mentioned by @jborza in #78
- Fixed `No Qt platform plugin could be initialized` error, mentioned by @sunrainxyz in #59
- Fixed ordered list numbers not being included in EPUB content conversion. The numbers are now properly included in the converted content, mentioned by @jefro108 in #47
- Potentially fixed subtitle generation stucks at 9:59:59, mentioned by @bolaykim in #73
- Improvements in code and documentation.

# 1.1.7
- Added MPS GPU acceleration support for Silicon Mac, mentioned in https://github.com/denizsafak/abogen/issues/32#issuecomment-3155902040 by @jefro108. **Please read the [Mac](https://github.com/denizsafak/abogen?tab=readme-ov-file#mac) section in the documentation again, as it requires additional configuration.**
- Added word-by-word karaoke highlighting feature by @robmckinnon in PR #65
- Fixed sleep inhibition error occurring on some Linux systems that do not use systemd, mentioned in #67 by @hendrack
- Improvements in code and documentation.

# 1.1.6
- Improved EPUB chapter detection: Now reliably detects chapters from NAV HTML (TOC) files, even in non-standard EPUBs, fixes the issue mentioned by @jefro108 in #33
- Fixed SRT subtitle numbering issue, mentioned by @page-muncher in #41
- Fixed missing chapter contents issue in some EPUB files.
- Windows installer script now prompts the user to install the CUDA version of PyTorch even if no NVIDIA GPU is detected.
- Abogen now includes Mandarin Chinese (misaki[zh]) by default; manual installation is no longer required.

# 1.1.5
- Changed the temporary directory path to user's cache directory, which is more appropriate for storing cache files and avoids issues with unintended cleanup.
- Fixed the isssue where extra metadata information was not being saved to M4B files when they have no chapters, ensuring that all metadata is correctly written to the output file.
- Fixed sleep prevention process not ending if program exited using Ctrl+C or kill.
- Improved automatic filename suffixing to better prevent overwriting files with the same name, even if they have different extensions.
- Improvements in code and documentation.

# 1.1.4
- Fixed extra metadata information not being saved to M4B files, ensuring that all metadata is correctly written to the output file.
- Reformatted the code using Black for better readability and consistency.

# 1.1.3
- `M4B (with chapters)` generation is faster now, as it directly generates `m4b` files instead of converting from `wav`, which significantly reduces processing time, fixes the issue mentioned by @Milor123 in #39 
- Better sleep state handling for Linux.
- The app window now tries to fit the screen if its height would exceed the available display area.
- Fixed issue where the app would not restart properly on Windows.
- Fixed last sentence/subtitle entry timing in generated subtitles, the end time of the final subtitle entry now correctly matches the end of the audio chunk, preventing zero or invalid timings at the end.

# v1.1.2
- Now you can play the audio files while they are processing.
- Audio and subtitle files are now written directly to disk during generation, which significantly reduces memory usage.
- Added a better logic for detecting chapters from the epub, mentioned by @jefro108 in #33
- Added a new option: `Reset to default settings`, allowing users to reset all settings to their default values.
- Added a new option: `Disable Kokoro's internet access`. This lets you prevent Kokoro from downloading models or voices from HuggingFace Hub, which can help avoid long waiting times if your computer is offline.
- HuggingFace Hub telemetry is now disabled by default for improved privacy. (HuggingFace Hub is used by Kokoro to download its models)
- cPotential fix for #37 and #38, where the program was becoming slow while processing large files.
- Fixed `Open folder` and `Open file` buttons in the queue manager GUI.
- Improvements in code structure.

# v1.1.1
- Fixed adding wrong file in queue for EPUB and PDF files, ensuring the correct file is added to the queue.
- Reformatted the code using Black.

# v1.1.0
- Added queue system for processing multiple items, allowing users to add multiple files and process them in a queue, mentioned by @jborza in #30 (Special thanks to @jborza for implementing this feature in PR #35)
- Added a feature that allows selecting multiple items in book handler (in right click menu) by @jborza in #31, that fixes #28
- Added dark theme support, allowing users to switch between light and dark themes in the settings.
- Added auto-accept system to the chapter options dialog in conversion process, allowing the dialog to auto-accept after a certain time if no action is taken.
- Added new option: `Configure max lines in log window` that allows configuring the maximum number of lines to display in the log window.
- Improvements in documentation and code.

# v1.0.9
- Added chunking/segmenting system that fixes memory outage issues when processing large audio files.
- Added new option: `Subtitle format`, allowing users to choose between `srt` , `ass (wide)`, `ass (narrow)`, and `ass (centered wide)` and `ass (centered narrow)`
- Improved chapter filename generation with smart word-boundary truncation at 80 characters, preventing mid-word cuts in filenames.
- `Composer` and `Genre` metadata fields for M4B files are now editable from the text editor.
- Improvements in documentation and code.

# v1.0.8
- Added support for AMD GPUs in Linux (Special thanks to @hg000125 for his contribution in #23)
- Added voice preview caching system that stores generated previews in the cache folder, mentioned by @jborza in #22
- Added extra metadata support for chaptered M4B files, ensuring better compatibility with audiobook players.
- Added new option: `Separate chapters audio format`, allowing to choose between `wav`, `mp4`, `flac` and `opus` formats for chaptered audio files.
- Added a download tracker that displays informative messages while downloading Kokoro models or voices from HuggingFace.
- Skipping PyTorch CUDA installation if GPU is not NVIDIA in WINDOWS_INSTALL.bat script, preventing unnecessary installation of PyTorch.
- Removed `abogen_` prefix that was adding to converted books in temp directory.
- Fixed voice preview player keeps playing silently at the background after preview ends.
- Fixed not writing separate chapters audio when output is OPUS.
- Improved input box background color handling, fixed display issues in Linux.
- Updated profile and voice mixer icons, better visibility and aesthetics in voice mixer.
- Better sleep state handling for Linux.
- Improvements in documentation and code.

# v1.0.7
- Improve chaptered audio generation by outputting directly as `m4b` instead of converting from `wav`.
- Ignore chapter markers and single newlines when calculating text length, improving the accuracy of the text length calculation.
- Prevent cancellation if process is at 99%, ensuring the process is not interrupted at the last moment.
- Improved process handling for subpprocess calls, ensuring better management of subprocesses.
- Improved PDF handling, ignoring empty pages/chapters and better chapter handling.
- Added `Save in a project folder with metadata` option in the book handler, allowing users to save the converted items in a project folder with available metadata files. Useful if you want to work with the converted files in the future, issue mentioned by @Darthagnon in #15
- Added `Go to folder` button in input box, allowing users to open the folder containing the converted file.
- Added `.opus` as output format for generated audio files, which is a more efficient format for audio files.
- Added `Create desktop shortcut and install` option to Linux version, allowing users to create a shortcut and install 
- Added "Playing..." indicator for "Preview" button in the voice mixer.

# v1.0.6
- Added `Insert chapter marker` button in text editor to insert chapter markers at the current cursor position.
- Added `Preview` button in voice mixer to preview the voice mix with the selected settings.
- Fixed `f-string: unmatched '['` error in Voice preview, mentioned in #14
- Fixed the issue with the content before first chapter not being included in the output.
- Fixed m4b chapter generation opens CMD window in Windows.

# v1.0.5
- Added new output format: `m4b`, enabling chapter metadata in audiobooks. Special thanks to @jborza for implementing this feature in PR #10.
- Better approach for determining the correct configuration folder for Linux and MacOS, using platformdirs. (Fixes Docker issue #12)
- Improvements in documentation and code.

# v1.0.4
- Merge pull request [#7](https://github.com/denizsafak/abogen/pull/7) by @jborza that improves voice preview and documentation.
- Fixed the issue when a voice is selected, the voice mixer tries to pre-select that voice and ignores existing profiles.
- Fixed the error while renaming the default "New profile" in the voice mixer.
- Fixed subtitle_combo enabling/disabling when a voice in the voice mixer is selected.
- Prevented using special characters in the profile name to avoid conflicts.
- Improved invalid profile handling in the voice mixer.

# v1.0.3
- Added voice mixing, allowing multiple voices to be combined into a single "Mixed Voice", a feature mentioned by @PulsarFTW in #1. Special thanks to @jborza for making this possible through his contributions in #5.
- Added profile system to voice mixer, allowing users to create and manage multiple voice profiles.
- Improvements in the voice mixer, mostly for organizing controls and enhancing user experience.
- Added icons for flags and genders in the GUI, making it easier to identify different options.
- Improved the content and chapter extraction process for EPUB files, ensuring better handling of various structures.
- Switched to platformdirs for determining the correct desktop path, instead of using old methods.
- Fixed preview voices was not using GPU acceleration, which was causing performance issues.
- Improvements in code and documentation.

# v1.0.2
- Enhanced EPUB handling by treating all items in chapter list (including anchors) as chapters, improving navigation and organization for poorly structured books, mentioned by @Darthagnon in #4
- Fixed the issue with some chapters in EPUB files had missing content.
- Fixed the issue with some EPUB files only having one chapter caused the program to ignore the entire book.
- Fixed "utf-8' codec can't decode byte" error, mentioned by @nigelp in #3
- Added "Replace single newlines with spaces" option in the menu. This can be useful for texts that have imaginary line breaks.
- Improvements in code and documentation.

# v1.0.1
- Added abogen-cli command for better troubleshooting and error handling.
- Switched from setuptools to hatchling for packaging.
- Added classifiers to the package metadata.
- Fixed "No module named 'docopt'" and "setuptools.build_meta" import errors while using .bat installer in Windows, mentioned by @nigelp in #2
- Improvements in code and documentation.
