# Engine, variant and runtime architecture

This document records the audited root causes behind the engine, model, voice
and activity bugs and the architecture that replaces them. It is the contract
for the code in `abogen/domain/engine_manifest.py`,
`abogen/application/engines/`, `abogen/application/activity.py` and the Models,
Voices and Activity pages.

## Audit: what the old system did and why it failed

### 1. One shared Python environment

`ModelManager._prepare_engine_install()` built a `pip install` command that
targeted `sys.executable`, the interpreter running Abogen. Every optional
engine therefore shared Abogen's packages.

Consequences:

- IndexTTS requires Python `>=3.10,<3.12`. Abogen runs on 3.12, so pip refused
  with `Package 'indextts' requires a different Python: 3.12.13 not in
  '<3.12,>=3.10'`.
- Dot.TTS installed `torch` and `torchaudio` as two independent requirements.
  pip picked the newest compatible release for each, producing the reported
  `torch (2.13.0) and torchaudio (2.11.1) minor versions do not match`. The
  clone preview then failed and the UI surfaced it as
  "Could not play voice sample".
- Qwen3-TTS installed whatever `qwen-tts` and `transformers` pip resolved at
  that moment. `qwen-tts` 0.1.1 pins `transformers==4.57.3`; an older or newer
  `transformers` gives the reported
  `check_model_inputs() missing 1 required positional argument: 'func'`.
- Every engine wanted different, mutually exclusive versions of `torch`,
  `transformers`, `numpy` and `protobuf`. The last install won, silently
  breaking the previous engine.

### 2. Install state and load state were the same thing

The catalogue marked a variant installed when its repository directory existed
in the Hugging Face cache. A file could be half downloaded, a snapshot could be
empty, and the UI still showed "Installed". The runtime dependency was checked
separately with `importlib.util.find_spec`, also in the shared environment.

There was no install record that said which files were verified, which
revision was installed, or where the loader should find them.

### 3. Loading downloaded weights again

`resolve_model_target()` returned the **Hugging Face repo id** for every
standard variant. `create_pipeline()` passed that id to
`from_pretrained()`. `transformers` and `qwen-tts` then resolved the id through
their own cache and downloaded missing files on demand.

The earlier installation wrote files into the HF cache. After a restart the
loader received the repo id again. If the revision, cache directory or
authentication differed, or a file was incomplete, `from_pretrained()` silently
downloaded `config.json` and `model.safetensors` again (3.83 GB for Qwen3).
The app could not tell "installed" from "downloadable".

The Hugging Face cache and the app models folder were both used, but never
through one install record, so a user could end up with two copies.

### 4. Capabilities belonged to the engine family

`PLUGIN_MANIFEST.capabilities` for Qwen3-TTS declared the legacy
`voice_clone` name and `voice_design`. The catalogue marked **every** Qwen3 variant
`supports_cloning=True`, including CustomVoice and VoiceDesign. The Voice
Cloner read the active engine variant from `engine_models`, which is whatever
the user last selected (VoiceDesign in the bug report), and loaded it for
cloning.

Qwen3's real split is:

| Variant | What it can do | What it cannot do |
|---|---|---|
| 1.7B / 0.6B CustomVoice | 9 preset speakers, style instructions | no reference-audio cloning, no voice design |
| 1.7B VoiceDesign | voice from a text description | no preset speakers, no reference-audio cloning |
| 1.7B / 0.6B Base | reference-audio cloning, transcript required | no preset speakers, no voice design |

The UI therefore offered "voice design" because the family could do it, while
the selected weights could not.

### 5. The meta tensor failure

Qwen3 was loaded with
`Qwen3TTSModel.from_pretrained(model_id, device_map=device)`. With
`accelerate`-dispatched `device_map`, `transformers` first creates parameters
on the `meta` device and materialises them while dispatching. A version mix
(including the unpinned `transformers`) or a low-memory path can leave real
parameters on `meta`. The next `.to(device)` inside the model then raises
`Cannot copy out of meta tensor; no data! Please use torch.nn.Module.to_empty()
instead of torch.nn.Module.to() when moving module from meta to a different
device.`

The old loader neither pinned the working set nor detected `meta` parameters.
The same pattern existed in every optional engine that passed `device_map` or
called `.to()` after a lazy load.

### 6. Breeze-TTS was installed as a Python package

The catalogue used `pip install git+https://github.com/breezeblue-ai/breeze-tts.git`.
The official repository is inference code plus a `requirements.txt`; it has no
`setup.py` or `pyproject.toml`. pip correctly failed with
`does not appear to be a Python project`. Breeze also requires Linux and a CUDA
GPU (about 12 GB for the eager path). It must be cloned and run from its
checkout, or marked unavailable on unsupported hosts.

### 7. Downloads, progress and activity were split

Kokoro, Supertonic and spaCy used bespoke download methods. Optional engines
used a shared `huggingface_hub` call. Progress was published as
`model.progress` events, but each page kept its own local "busy" flag. The
Activity drawer only knew about conversion jobs. Closing the drawer, switching
pages or reloading lost everything except jobs. Runtime installs, downloads,
repairs, previews and voice jobs were invisible.

### 8. LLM configuration was a single URL check

`llm_ready()` only checked `llm_base_url`. The settings UI accepted the "AI
LLM" apostrophe mode even when the model or key was missing. The failure was
then raised inside a conversion, aborting the whole job:

`LLM-based apostrophe normalization is selected, but the LLM configuration is incomplete.`

### 9. Scroll and settings navigation

The app shell owned the only scroll container. The browser kept one scroll
offset, so every page opened where the previous page ended. Settings was one
page with a `?section=` query parameter; there were no category routes, and
deep links, back/forward and lazy loading had no defined behaviour.

## Target architecture

### Concepts

An **engine** is a family (Qwen3-TTS, Kokoro, OmniVoice, IndexTTS,
Breeze-TTS, Dot.TTS, ...). Its manifest carries the id, name, version,
description, license, languages, runtime requirements and the ordered list of
variants. An engine by itself has no selectable weights and no feature.

A **variant** is an installable set of weights, for example
`Qwen3-TTS 1.7B Base`. It carries its own size, license, hardware needs,
files, download source and **capabilities**. Variants are installed and
removed independently; several can be installed at once.

A **capability** belongs to a variant:

- `preset_voices`: built-in speakers.
- `voice_cloning`: a reference sample can be cloned.
- `voice_design`: a voice can be generated from a description.
- `voice_blend`: the Kokoro voice mixer.

The UI shows a capability only when an installed variant provides it. If the
feature needs a missing variant, it offers to install that variant; it never
loads a variant that cannot perform the operation. Custom weights registered
from Models declare their own capabilities, so a community Qwen3 Base
checkpoint can serve cloning while a CustomVoice checkpoint stays preset-only.

The Models list stays minimal: one row per engine shows its name, status and
capability features (neutral labels with a colored glyph per capability).
Local engines, API providers and spaCy languages render through the same
`ListSection` / `ListSectionRow` primitives, so all three tabs share one list
surface, row padding and hairline dividers. Feature descriptions, license,
languages, model sizes and runtime state live in the engine dialog.

The setup stage is a guided flow, not a multi-select checklist. It presents one
recommended plan (engine, variant, runtime and weights) and a radio-card
choice when the engine offers more than one sensible variant. Selecting a card
updates that one plan; it never queues several variants at once. The plan then
shows an ordered step list (runtime, weights, verify) with the current step,
its progress and the exact log line when something fails. One primary action
starts the plan, repairs a broken step, or applies the one ready model, and it
also prepares the runtime, so there is no separate runtime install button.
`EngineService` runs one install per engine; a second request while an engine
is busy is reported as busy instead of silently queuing a second variant
behind the first.

The Activity page (`/activity`, left navigation) renders that registry with
running, needs-attention and history sections, kind filters, copy, details
with the log, cancel/pause/resume/retry/open/dismiss and "Clear".
A finish or failure toasts while the user is on another page.

Settings categories are lazy modules under `frontend/src/pages/settings/`
(`GeneralCategory`, `AudioCategory`, `FoldersCategory`,
`PronunciationsCategory`, `BackupCategory`, `SystemCategory`); the shared
registry field renderer stays common, and every category's own controls and
copy live in its module.

A **runtime** is the isolated Python environment for an engine. It is created
with `uv` (preferred) or `venv`, using the engine's required Python version.
`uv` downloads a matching Python when the system interpreter does not fit.
Each runtime has a pinned dependency set and an optional source checkout
(for engines such as IndexTTS and Breeze that ship inference code rather than
a Python package). All engines with heavy dependencies run in a worker process
behind the versioned JSON-lines protocol in `abogen/tts_plugin/worker.py`; the
main app never imports their packages.

An **install record** is written per variant under
`<models folder>/abogen/installs.json`. It records the engine, variant,
installed path, revision, file sizes/hashes, verification time and version.
Install state is derived from that record plus a filesystem check:

- `not_installed`: no record and no reusable legacy cache.
- `downloading` / `installing`: an activity is running.
- `installed`: every required file exists, sizes match, and hashes recorded at
  install time still match.
- `update_available`: the manifest revision or version differs from the record.
- `broken`: the record exists but a file is missing, truncated or its hash
  differs.

`installed` never depends on importability; `runtime_installed` is reported
separately.

### Loading rule

Loading only ever receives an absolute local path from the install record or a
detected legacy cache. Hugging Face loading is done with
`local_files_only=True`, `HF_HUB_OFFLINE=1` and `TRANSFORMERS_OFFLINE=1` in the
worker. A missing or broken install produces a structured
`ModelNotInstalledError` with the required variant id and an install action. It
never starts a download.

### Runtime rule

1. Detect hardware first (OS, architecture, Python, CPU, RAM, disk, CUDA
   driver, VRAM, Apple Silicon).
2. Check compatibility against the engine manifest and show the exact reason
   on the card. An install that is known to fail is not offered.
3. Build the runtime in `<settings>/runtimes/<engine>.tmp-<id>`, install the
   pinned torch/torchaudio pair for the detected accelerator, install the
   pinned engine packages, run an import/small-operation self-test, write the
   runtime marker, then rename atomically.
4. A failed or cancelled install removes the temporary runtime. Downloaded
   weights are never touched by runtime repair or removal.
5. `Repair` recreates the runtime only. `Remove` removes the runtime or a
   variant's weights, never both unless asked.

### Download rule

Downloads go through the shared `ModelStore` only. The store uses the
Hugging Face cache inside the configured models folder, with
`hf_transfer`-style parallel transfer when the backend is available and a
stdlib/httpx fallback otherwise. It checks disk space before starting, resumes
partial downloads, verifies file sizes and SHA-256 values, and writes the
install record only after verification. A `download` activity reports real
progress and supports cancel/resume; speed and remaining time appear when the
backend provides them.

Existing Hugging Face cache entries and legacy Supertonic/Kokoro directories
are detected as reusable. The store records their local snapshot path, so the
user is never asked to download the same weights twice. Loading uses the
recorded path.

### Activity rule

`ActivityRegistry` is the single backend registry for every long-running or
notable operation. It stores metadata only (kind, title, state, progress,
speed, ETA, timestamps, error text, actions, related route), capped at a
reasonable history. It persists across page reloads and app restarts. Jobs,
model downloads, runtime installs, repairs, voice cloning/design previews and
imports report into it. One frontend store renders it on the Activity page and
emits a shared toast when an item finishes or fails while another page is open.
Book text and audio are never stored in activity history.

### Capability selection

`select_variant(engine_id, capability, preferences)`:

1. use the user's capability preference when it is installed and supports the
   capability;
2. otherwise use the first installed variant that supports it, preferring the
   default variant;
3. otherwise raise `VariantNotInstalledError` naming the variant to install.

This check happens before any runtime or weights are loaded. Qwen3 cloning
therefore always selects **Base**; Voice Designer always selects
**VoiceDesign**; narration with a preset voice always selects **CustomVoice**.
A designed voice stores its engine and variant; a cloned voice stores its
engine and variant. Normal narration of a saved voice uses that variant.

### Model memory

Engines are loaded strictly on demand: starting Abogen, browsing Models,
expanding an engine in Voices or switching tabs never loads weights. The first
preview, design/clone run, narration job or reader session that actually needs
a voice asks the residency manager for a lease. The worker and its weights are
reclaimed when the lease ends, after the configured idle time or when another
model needs the device.

The memory budget follows llama.cpp's model-loading approach rather than a
static manifest guess:

- `abogen/application/engines/memory_budget.py` reads the installed weight
  files on disk (GGUF shards, safetensors, ONNX, PyTorch checkpoints) and adds
  a device-specific working-set overhead. Symlinks, hardlinks and generated
  `.audiocpp.gguf` aliases are counted once. A missing path falls back to the
  manifest estimate only as a last resort.
- Admission probes the memory that is actually free right now (`nvidia-smi`,
  `rocm-smi`, `xpu-smi`, torch when already loaded, psutil or `/proc/meminfo`),
  subtracts other loading reservations, and evicts idle models in
  least-recently-used order before refusing a load.
- After every successful load the residency manager records the worker's real
  VRAM/RSS measurement (or the live free-memory delta for native child
  servers) and uses that measurement for later admissions in the same session.
- Out-of-memory failures reclaim idle workers and the CUDA cache, then retry
  once with a real allocation instead of trusting an over-conservative guess.
- Isolated worker environments bound glibc allocator arenas and enable
  expandable CUDA segments where supported, so a disposed worker returns host
  and GPU memory promptly. Native GGUF runtimes keep their mmap-backed loading.
- Native `audio.cpp` server runtimes are closed whenever an engine is disposed
  (unload, eviction, cancelled design take, shutdown), terminating the
  supervised server process and its process group. Startup and server launch
  also clean up orphaned `audiocpp_server` processes left by a dead Abogen
  process. Unloading also clears every cached preview pipeline; owned pipelines
  dispose their engine, not only their session.
- The memory status payload exposes each loaded entry's `memory_bytes` and
  caps `gpu_used_by_abogen_bytes` at the live GPU usage delta, so the sidebar
  and Models popover can never display more memory used than the card holds.

Only the model needed by the current job stays warm by default: before loading
a different model, the residency manager unloads every idle model (on any
device) while leaving active leases untouched. `max_loaded_models` above one
opts back into keeping several warm variants. CPU and GPU arbitration stays
independent for waiting and busy errors, and a zero-memory CPU-only loader does
not disturb an idle GPU model. The Models page shows expected VRAM/RAM before
install and while a variant is loaded. The residency manager described below
owns that policy; it is the only component that loads, reuses or evicts a heavy
model.

## Runtime audit: variant resolution, residency and shutdown

The second audit pass covered the voice preview path, the warm worker cache
and process shutdown. Each finding below names the root cause and the fix that
now lives in the code.

### 1. Variant-per-voice resolution

Root cause: features asked for an engine, and the engine loaded whatever
`engine_models` said was active. A user who had selected the VoiceDesign
checkpoint for narration kept it active, so a preset speaker such as `Vivian`
was sent to weights that cannot speak preset voices, and a cloned or designed
voice could land on weights without cloning.

Fix: `resolve_variant_for_voice(engine_id, voice_spec, explicit_model, ...)` in
`abogen/application/engines/selection.py` is now the one entry point for
"which weights may speak this voice". It decides from the voice, not from a
global active model:

- a preset speaker always resolves to `preset_voices` weights;
- a `clone:` voice, or a preview with `clone_audio_path`, always resolves to
  `voice_cloning` weights;
- a `design:` voice with a locked anchor and an installed anchor variant
  resolves to that anchor's `voice_cloning` weights, so later narration uses
  the stored reference; otherwise it resolves to `voice_design` weights (the
  recorded variant when installed, else the engine default design variant).

An `explicit_model` (the stale `engine_models` value) is honoured only when
those exact weights support the required capability and are installed. The
resolver checks install state before any runtime or weights load, so a
VoiceDesign checkpoint saved for preset narration can never be loaded for
`Vivian`, and the failure is a typed `CapabilityUnavailableError`, not a
confusing engine crash.

### 2. OmniVoice offline kernel fix

Root cause: OmniVoice asked `transformers` for the kernels-community rotary
implementation. Offline (and on some GPU generations) that path tries to fetch
a compiled kernel from the Hub and fails during load, even though the standard
PyTorch rotary operation works.

Fix: `RuntimeManager.worker_environment()` sets `USE_HUB_KERNELS=OFF` for every
worker, so `transformers` keeps its standard PyTorch rotary path offline. The
same environment disables progress bars (`HF_HUB_DISABLE_PROGRESS_BARS=1`,
`TQDM_DISABLE=1`). Engines that still hit a kernel error raise
`KernelMissingError`, which the API maps to a structured 422 instead of a raw
500.

Root cause (support files): some engines split weights, tokenizer and codec
across several repositories. A single download left the extra repository to be
fetched lazily at load time, which fails offline.

Fix: `VariantManifest.extra_repos` declares the additional repositories.
`ModelStore` downloads them during the verified install, records each one with
its repository, snapshot path, revision and verified files inside the install
record, includes them in verification, and removes them only when no other
variant shares them. Loading stays local-only.

### 3. No silent GPU-to-CPU fallback

Root cause: a preview that failed on the GPU quietly retried on the CPU. The
user paid minutes of CPU synthesis with no warning, capability and input errors
were swallowed the same way, and unexpected failures surfaced as raw HTTP 500
responses.

Fix: the preview path classifies every failure and applies one setting,
`gpu_fallback_policy`:

| Policy | Behaviour |
|---|---|
| `ask` (default) | Return HTTP 409 `gpu_fallback_required` with `estimated_cpu_seconds` and a `retry_on_cpu` action. Retry succeeds only when the request sets `allow_cpu_fallback=true`. |
| `notify` | Fall back to the CPU, emit the `loading_weights` stage with "GPU unavailable; switching to CPU", and log the reason once. |
| `never` | Re-raise the GPU error. Nothing is retried on the CPU. |

Capability errors (`CapabilityUnavailableError`), missing models and invalid
input never fall back, whatever the policy. `map_tts_exception()` in
`abogen/adapters/http/errors.py` turns typed engine failures into stable
payloads with `code`, `message`, `engine_id`, `variant_ids`, `action` and
`estimated_cpu_seconds`, so expected failures are 422/409/503 responses with a
button the UI can offer instead of a 500.

### 4. Warm worker residency and ModelResidencyManager

Root cause: previews and warm-ups each created a pipeline, so a second preview
paid the full load cost again, several models could be loaded at once until
the GPU ran out of memory, and nothing unloaded an idle model.

Fix: `ModelResidencyManager` in `abogen/application/engines/residency.py` is
the single owner of loaded models, keyed by engine, variant and device:

- It probes memory through `nvidia-smi` for the GPU and psutil (or
  `/proc/meminfo`) for RAM, then keeps a short-lived snapshot so one admission
  does not shell out repeatedly.
- The pre-load budget comes from the actual installed weight files in
  `memory_budget.py`, not only from static manifest numbers. Measured VRAM
  and RSS are cached separately for dedicated GPUs, unified-memory MPS and
  CPU workers after each load.
- A warm entry is reused across requests. A second identical preview never
  reloads the weights.
- Admission measures free memory with a safety margin and the memory already
  reserved by loading entries. When memory is insufficient it evicts idle
  models in least-recently-used order.
- A model with an active lease is never evicted. Busy models are reported, not
  killed.
- Priority is `job` > `reader` > `preview` > `warmup`. A job may wait for lower
  priorities to release the GPU; a preview that cannot fit while a job holds it
  raises `GpuBusyError` instead of queueing behind a long conversion. Warm-up
  never waits and never raises: it simply skips when memory is tight.
- If a load raises an out-of-memory error, idle models are evicted, the CUDA
  cache is flushed and the load is retried exactly once. A second OOM raises
  `OutOfMemoryError` with the engine and variant. An OOM during synthesis is
  handled the same way by the lease, and the failed entry is disposed so a
  partially allocated native server cannot linger.
- `model_idle_unload_minutes` controls the idle reaper; expired idle entries are
  unloaded and their workers release CUDA memory.
- `status()` reports GPU/RAM totals, usage, usage by Abogen and every loaded
  entry with its leases and timestamps. It backs the memory telemetry API:
  `GET /api/models/memory` returns the snapshot, and `POST /api/models/unload`
  unloads matching idle models (or all) and returns the fresh status.

### 5. Worker parent-death watchdog

Root cause: an engine worker could outlive Abogen. A crash or a forced kill of
the main process left the worker holding VRAM for nobody, and a forward
control-C only stopped the main process.

Fix: `abogen/tts_plugin/worker.py` ties each worker's lifetime to its parent:

- It runs a lightweight watchdog thread that checks `ABOGEN_PARENT_PID`
  (passed by `worker_environment`) or the real parent pid every 0.5 seconds.
  Reparenting, a missing pid or a dead pid ends the worker, including
  `SIGKILL` of the parent.
- It deliberately does not use Linux `prctl(PR_SET_PDEATHSIG)`: the kernel
  ties that signal to the spawning thread, not the parent process, so a
  thread-pool server (FastAPI sync endpoints run on short-lived anyio worker
  threads) would kill its worker as soon as an idle request thread exits.
- `SIGTERM` and `SIGINT` unload the engine first (dispose, garbage collect,
  drop the CUDA cache) and then exit, so no VRAM is left allocated.
- Shutdown funnels through the single `_run_cleanups` path: application cleanup
  unloads residency models and removes tracked `abogen-worker-*` temp
  directories, then child processes are terminated (psutil when available,
  tracked pids and a `/proc` scan otherwise). `request_shutdown()` and
  `AppRuntime.close()` both leave zero worker processes and zero worker temp
  directories.

### 6. OmniVoice attributes-only design and legacy voice repair

Root cause: OmniVoice voice design is not free text. It accepts a fixed token
vocabulary (gender, age, pitch, accent or dialect, style), one token per
category, and one language at a time. The old designer accepted prose and
mixed or conflicting tokens, which then failed inside the engine. Stored
voices were also edited in place, so a later manifest change could silently
break a saved voice.

Fix: the vocabulary is defined once in `OMNIVOICE_DESIGN_SPEC` inside
`abogen/domain/engine_manifest.py` and every consumer derives from it. The
`VoiceDesignSpec` is attributes-only, declares mutually exclusive groups and
separators, and carries the Qwen3 and Breeze free-text specs through the same
structure.

- `validate_omnivoice_instruct()` rejects free text, mixed English and Chinese
  tokens, unsupported tokens and two tokens from one category, and returns the
  canonical joined prompt.
- `audit_designed_voice()` never modifies a record. It reports every issue and
  returns a suggested repair (`repaired_instruct`, `repaired_attributes`), so
  the UI can show what would change.
- `repair_designed_voice()` applies that suggestion to the stored record under
  the same voice id. Invalid tokens are dropped, the first valid token per
  category is kept, and the voice is never deleted. A repair that leaves no
  usable tokens says so and asks for a new prompt.
- New saves validate before writing, so the manifest and the stored prompt
  cannot drift apart.

### 7. Designed voice consistency per engine

A designed voice is reproducible in two ways. A seed pins the engine's random
stream; an anchor pins a real reference recording that the cloning weights
reuse on every later request. The manifest declares both per variant:

| Engine | `supports_seed` | `supports_reference_anchor` | How a locked voice stays consistent |
|---|---|---|---|
| Qwen3-TTS | True | True | 1.7B VoiceDesign generates an anchor clip from the prompt, then 1.7B Base cloning speaks from that anchor. If Base is not installed the voice locks to its seed and reports an anchor upgrade. |
| OmniVoice | True | True | 0.6B VoiceDesign generates an anchor, then the same 0.6B weights clone from it with `ref_audio` and a cached `voice_clone_prompt`. |
| Breeze-TTS-2 | True | True | The reference anchor plus the seed pin the same voice for later narration. |

Locking prefers the anchor when the anchor variant is installed: the studio
generates a reading passage, checks its quality (duration, level, clipping),
saves it with the designed voice and sets `consistency_method="anchor"`. The
same request later resolves to the anchor variant's cloning weights, as
described in section 1. When the anchor variant is missing, locking writes
`consistency_method="seed"` and returns `anchor_upgrade_available`; installing
the variant and calling the anchor upgrade endpoint moves the voice to anchor
consistency without changing its id, prompt or history. Audition takes stay
ephemeral: only a locked voice and its anchor are persisted.

Exact repeatability is not guaranteed in every case. The same seed gives
byte-identical output for a given engine build, GPU, driver and precision
mode, but a different GPU architecture, a different precision mode (float32,
bfloat16, autocast) or quantization path, or an upgraded engine library can
change the sampled trajectory and the audio. An anchor recording is therefore
the stronger guarantee: the engine conditions on the same real audio instead
of replaying a random stream. Seeds
remain the fallback, and a voice locked with a seed may sound slightly
different after a hardware or library change. This is expected and is why the
studio locks an anchor whenever the cloning variant is installed.

### Engine settings and info rows

Engines never define speed, language or hardware acceleration. Those are
global settings. Each engine's info view reads the same manifest fields:
engine id, version, voice count, and whether the engine consumes the global
Speech Speed, Language and Hardware Acceleration settings. Optional
accelerators such as `flash-attn` are labelled optional speed-ups; harmless
third-party notices (SoX, flash-attn) are filtered from worker output and never
shown as failures.

## Model storage audit and configurable folders

### Where the data actually lives

The audited Linux installation stored model data in several unrelated places,
and nothing told the user how much space each one used:

| Location | Measured size (Linux) | Written by |
|---|---|---|
| `<settings>/runtimes/` | about 37 GB | `RuntimeManager`: one isolated venv per engine, including torch and torchaudio |
| `<settings>/huggingface/hub/`, `supertonic/`, `xet/` | about 17 GB | Hugging Face snapshots, Supertonic weights and the xet chunk cache |
| `~/.cache/uv/`, `~/.cache/pip/` | about 15 GB | uv and pip wheel/built-package caches used to build runtimes |
| `~/.cache/huggingface/hub/`, `~/.cache/supertonic3/`, `~/.cache/abogen/` | varies | legacy PyQt and pre-refactor cache layouts, detected in place |

The total is dominated by runtimes (torch), not by the weights themselves.
That matters because runtimes, Hugging Face caches and installer caches are
all ordinary files: every consumer reaches them through a path resolver, and
every install record stores an absolute path. Moving a folder therefore does
not require changing engine code, only telling the resolvers where the folder
is. The one exception is a Python virtual environment, whose entry scripts
embed absolute interpreter paths; that is why existing runtimes are detected
in place and new or moved runtimes are rebuilt or copied as a tree, never
relinked from a foreign prefix.

### Feasibility

- Weights are loaded from an absolute path recorded in
  `installs.json`; loading never receives a repository id and never
  downloads.
- Hugging Face accepts an explicit cache directory and
  `HF_HUB_DISABLE_SYMLINKS=1`, so a folder on another drive can hold
  self-contained copies instead of symlinks into a `blobs` directory.
- uv and pip accept `UV_CACHE_DIR`, `PIP_CACHE_DIR` and `TMPDIR`, so their
  multi-gigabyte work can be pointed at the same drive.
- Runtimes are isolated trees under `runtimes/<engine_id>`; detection scans
  every known folder before declaring an engine missing.

### New per-folder layout

Each configured storage folder is self-contained:

```
<folder>/abogen/installs.json      verified install records for this folder
<folder>/weights/<engine>/<variant>/  symlink-free weights copied from a download
<folder>/huggingface/hub/          Hugging Face cache used during downloads
<folder>/runtimes/<engine_id>/     isolated Python runtime and install log
<folder>/tmp/                      staging for downloads and verified moves
```

Rules that make the layout safe:

- `model_folders` lists every folder the user registered; the active folder
  is where new installs go. Adding or removing a folder never deletes files.
- Install records are read from the primary (legacy) folder and from every
  configured folder. A verified install on another drive is reused, not
  downloaded again.
- A record whose folder or mount point is absent is reported as
  `unavailable` with "Storage folder is unavailable. Reconnect the drive to
  use this model." It is not rewritten as `broken` or `not_installed`, so
  reconnecting the drive restores it to `installed`.
- A move copies into `<folder>/tmp/.move-<id>`, verifies every recorded size
  and SHA-256, places the tree in `<folder>/weights`, writes the new record,
  and only then removes the old record and old app-owned copy. Cancel or
  failure removes the staging copy and leaves the original untouched.
- A download into a chosen folder stages under `tmp/` and is copied into
  `weights/` with symlinks dereferenced, so unplugging the drive never leaves
  dangling links.
- Runtimes are detected under every `<folder>/runtimes` and the legacy
  `<settings>/runtimes`; a new runtime writes its uv/pip caches and temporary
  files under `<folder>/tmp`.
- Remote web sessions keep the existing filesystem jail: `model_folders`,
  `active_model_folder`, and every storage endpoint path must resolve inside
  the configured roots.

## Migration

- Existing standard Hugging Face cache entries are discovered and recorded as
  installs without re-downloading. The old HF cache remains the storage used by
  legacy PyQt, so both apps see the same weights.
- Kokoro and Supertonic downloads continue to use their existing cache layouts
  and are wrapped in install records. No file is moved or deleted.
- Existing `engine_models` settings are read as the initial per-engine
  preference. Invalid or missing variants are ignored, not deleted.
- Existing cloned and designed voices get `engine_id`/`variant_id` defaults
  from their provider id; records without them still load through the old
  provider path until re-saved.
- Settings keys keep their names. The only new keys use a new prefix.

## Verification plan

- Unit tests for capability selection (Qwen3 cloning never selects VoiceDesign
  or CustomVoice), install verification, offline loading after a simulated
  restart, missing/corrupt file detection, runtime compatibility, activity
  persistence, LLM preflight and scroll/settings routes.
- `tests/test_voice_preview_reliability.py`: preset voices resolve to
  CustomVoice even with a stale VoiceDesign `engine_models` value, missing
  variants map to a 422 install action, the three GPU fallback policies, the
  in-memory preview cache, and the worker environment and log filters.
- `tests/test_model_residency.py`: warm reuse, LRU eviction, busy model
  protection, priority admission, OOM retry once, idle unload and the memory
  telemetry endpoints.
- `tests/test_shutdown_workers.py`: a real worker stops on request shutdown and
  on `AppRuntime.close()`, and a worker exits on its own after its parent is
  killed, with no orphan processes or temp directories.
- `tests/test_voice_consistency.py`: seed determinism, anchor locking and
  routing, the seed fallback and anchor upgrade, OmniVoice validation and
  non-destructive legacy repair, cloned voice analyze/process/replace, and an
  optional real-engine repeatability check.
- Fake downloader and fake runtime for tests; real engine runs only where the
  packages are installed. The final report states which engines were run for
  real and which were not.
