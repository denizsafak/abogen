import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { test } from "node:test";
import type {
  EngineVariantEntry,
  HardwareReport,
} from "../api/types.ts";
import {
  formatHardwareLabel,
  formatHardwareTitle,
} from "../components/models/hardwareLabel.ts";
import { visibleSetupVariants } from "../components/models/setupSteps.ts";

const readSrc = (path: string) => readFileSync(new URL(`../${path}`, import.meta.url), "utf8");

function sliceBetween(source: string, startMarker: string, endMarker: string): string {
  const start = source.indexOf(startMarker);
  assert.notEqual(start, -1, `found ${startMarker}`);
  const end = source.indexOf(endMarker, start + startMarker.length);
  assert.notEqual(end, -1, `found ${endMarker} after ${startMarker}`);
  return source.slice(start, end);
}

test("TagPromptInput supports choices-only mode, exclusive groups, an anchored picker, and Surprise me", () => {
  const source = readSrc("components/voices/TagPromptInput.tsx");

  assert.ok(
    source.includes('export type TagPromptMode = "free_text" | "choices_only";'),
    "both prompt modes are declared",
  );
  assert.ok(source.includes("mode = \"free_text\""), "free text stays the default mode");

  // choices_only renders no textarea: the Textarea lives only in the free_text branch.
  const freeTextBranch = sliceBetween(
    source,
    'mode === "free_text" ? (',
    ") : (",
  );
  assert.ok(freeTextBranch.includes("<Textarea"), "free text keeps the editable textarea");
  assert.equal(
    source.match(/<Textarea\b/g)?.length,
    1,
    "the only textarea is the free-text one",
  );

  // Choices-only shows every attribute group inline instead of hiding them
  // behind the Add attribute popover.
  assert.ok(source.includes("inlineAttributeGroups"), "choices-only renders groups inline");
  assert.ok(
    source.includes('{mode === "free_text" && ('),
    "the Add attribute popover stays for free text only",
  );
  const inlineGroups = sliceBetween(
    source,
    "const inlineAttributeGroups = (",
    "return (\n    <div ref={rootRef}",
  );
  assert.ok(inlineGroups.includes("Object.entries(groups)"), "every group is listed");
  assert.ok(inlineGroups.includes("groupLabels?.[group] || group"), "groups carry labels");
  assert.ok(inlineGroups.includes("aria-pressed={active}"), "chips expose their pressed state");
  assert.ok(inlineGroups.includes("addToken(token)"), "clicking a chip adds or toggles it");
  assert.ok(source.includes("attributeChipClass"), "active chips share one highlight style");
  assert.equal(
    source.includes("Pick attributes from Add attribute"),
    false,
    "choices-only no longer points at a hidden Add attribute button",
  );

  // Exclusive groups swap the previous pick inside the same category.
  assert.ok(source.includes("exclusiveGroups = false"), "exclusiveGroups defaults to off");
  assert.ok(source.includes("exclusiveGroups && group"), "exclusive mode inspects the token group");
  assert.ok(
    source.includes("tokens.filter((item) => knownTokens.get(item) !== group)"),
    "exclusive groups replace the previous token in the same category",
  );

  // The attribute picker is a top-right, inside-box anchored popover.
  assert.ok(
    source.includes('attributesLabel = "Add attribute"'),
    "the Add attribute label is the default",
  );
  assert.ok(
    source.includes('className="flex items-start justify-between gap-2"'),
    "the action row sits at the top right of the focal box",
  );
  assert.ok(
    source.includes('className="absolute right-0 top-full z-40 mt-1'),
    "the attribute list anchors below the top-right trigger",
  );
  assert.ok(source.includes('role="dialog"'), "the picker is an accessible dialog");
  const focalBox = source.indexOf(
    'className="rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] p-3',
  );
  const popover = source.indexOf("absolute right-0 top-full");
  const freeTextStart = source.indexOf('mode === "free_text" ? (');
  assert.ok(focalBox !== -1, "the focal box is defined");
  assert.ok(
    popover > focalBox && popover < freeTextStart,
    "the popover is nested inside the focal box above the text area",
  );

  // Surprise me fills the prompt from the curated attributes.
  assert.ok(source.includes('surpriseLabel = "Surprise me"'), "Surprise me label exists");
  assert.ok(source.includes("onSurpriseMe"), "the optional surprise callback is wired");
  assert.ok(source.includes("{surpriseLabel}"), "the button renders the surprise label");
});

test("ModelVoiceDesignerModal queues generations, saves the chosen preview, and cancels per item", () => {
  const source = readSrc("components/voices/ModelVoiceDesignerModal.tsx");

  assert.ok(source.includes("DesignQueueItem"), "generated previews live in a typed queue");
  assert.ok(source.includes("Play preview"), "a ready preview can be played");
  assert.ok(
    source.includes("take ? take.seed : item.requestedSeed"),
    "a ready preview shows its seed",
  );
  assert.ok(source.includes("handleSave"), "the voice is saved through one handler");
  assert.ok(source.includes("handleSave(true)"), "Save also selects and uses the saved voice");
  assert.equal(source.includes('"Save & use"'), false, "Save & use is removed in favor of Save");
  assert.ok(source.includes("duplicateDesignedVoice") === false, "duplication lives on the catalog rows");

  // Bigger, two-column studio: the queue shares the panel with setup.
  assert.ok(source.includes('maxWidth="max-w-5xl"'), "the studio is a wide modal");
  assert.ok(
    source.includes('height="h-[90dvh] md:h-[min(46rem,90dvh)]"'),
    "the studio is tall enough for the queue",
  );
  assert.ok(
    source.includes("md:grid-cols-2"),
    "setup and the queue sit in two columns",
  );
  assert.equal(source.includes("DESIGN_STEPS"), false, "the step wizard is removed");

  // Generate enqueues and stays Generate; every job cancels itself.
  assert.ok(source.includes("handleEnqueuePreview"), "Generate adds a job to the queue");
  assert.equal(source.includes("generating ? ("), false, "Generate never flips to Cancel");
  assert.ok(source.includes("cancelQueueItem"), "each queue item owns a cancel handler");
  assert.ok(source.includes("cancelAllQueueItems"), "closing cancels every queued job");

  // Cancel and closing abort the request and stop the backend worker.
  assert.ok(source.includes("abortControllerRef.current?.abort()"), "close aborts the request");
  assert.ok(source.includes("api.cancelDesignedTakes"), "the worker cancel endpoint is called");
  assert.ok(
    source.includes("controller.signal.aborted || isAbortError(err)"),
    "aborts do not surface a failure toast",
  );

  assert.ok(
    !/Kokoro/i.test(source),
    "the designer never reuses the Kokoro mixer shell",
  );
});

test("Installed engines show Manage instead of Finish setup", () => {
  const models = readSrc("pages/ModelsPage.tsx");

  assert.equal(models.includes("Finish setup"), false, "the Finish setup label is gone");
  assert.ok(models.includes('? "Manage"'), "engines with installed variants show Manage");
  assert.ok(models.includes(': "Set up"'), "engines with no installed variant still show Set up");
});

test("AppShell shows loaded models and GPU memory with a direct unload action", () => {
  const shell = readSrc("components/layout/AppShell.tsx");

  assert.ok(
    shell.includes('queryKey: ["models-memory"]'),
    "the sidebar shares the Models page memory query key",
  );
  assert.ok(shell.includes("staleTime: 5_000"), "memory reads stay fresh briefly");
  assert.ok(shell.includes("refetchInterval:"), "memory refreshes lazily via SSE and interval");
  assert.ok(shell.includes("loaded_models"), "loaded models come from memory status");
  assert.ok(shell.includes("GPU memory"), "the panel names GPU memory");
  assert.ok(shell.includes("handleSidebarUnload"), "the panel has a direct unload handler");
  assert.ok(shell.includes("force: true"), "sidebar unload forces the model off");
  assert.ok(
    shell.includes('api.unloadModel({'),
    "the sidebar calls the shared unload endpoint",
  );
  assert.ok(
    shell.includes("toastSuccess(\"Model unloaded.\")"),
    "a real unload toasts success",
  );
  assert.ok(
    shell.includes("loadedCount > 0"),
    "the panel only renders when something is loaded",
  );
});

test("ModelVoiceClonerModal keeps the audio guides and VoiceCatalog owns clone row actions", () => {
  const reference = readSrc("components/voices/ReferenceAudio.tsx");

  // Draggable waveform trim with pointer and keyboard handles.
  assert.ok(reference.includes('role="slider"'), "trim handles are sliders");
  assert.ok(reference.includes('aria-label="Trim start"'), "start handle is labelled");
  assert.ok(reference.includes('aria-label="Trim end"'), "end handle is labelled");
  assert.ok(reference.includes("onPointerDown"), "handles respond to pointer input");
  assert.ok(reference.includes("setPointerCapture"), "pointer capture keeps dragging smooth");
  assert.ok(reference.includes("onKeyDown"), "handles respond to the keyboard");
  assert.ok(reference.includes("ArrowLeft"), "arrow keys nudge the trim range");
  assert.ok(reference.includes("export function AudioWaveform"), "the waveform is shared");
  assert.ok(reference.includes("export function MicrophoneLevelMeter"), "the meter is shared");
  assert.ok(reference.includes('role="meter"'), "the microphone meter is accessible");
  assert.ok(reference.includes("export function clipLengthAdvice"), "length advice is shared");

  const cloner = readSrc("components/voices/ModelVoiceClonerModal.tsx");
  assert.ok(cloner.includes("AudioWaveform"), "the cloner renders the trim waveform");
  assert.ok(cloner.includes("MicrophoneLevelMeter"), "the cloner renders the input meter");
  assert.ok(cloner.includes("clipLengthAdvice"), "the cloner shows plain length advice");
  assert.ok(cloner.includes("<AudioWaveform"), "the waveform is mounted in the workspace");
  assert.ok(cloner.includes("<MicrophoneLevelMeter"), "the meter is mounted while recording");

  // Quality analysis and one-click fixes.
  assert.ok(cloner.includes("analysis.issues"), "quality issues come from the analysis");
  assert.ok(cloner.includes("noise_warning"), "noise advice is shown");
  assert.ok(cloner.includes('handleProcessAudio("trim")'), "one-click trim silence");
  assert.ok(cloner.includes('handleProcessAudio("normalize")'), "one-click normalize loudness");
  assert.ok(cloner.includes('trim_silence'), "the backend receives trim silence");
  assert.ok(cloner.includes('form.append("normalize"'), "the backend receives normalize");
  assert.ok(cloner.includes("Trim silence"), "the trim fix has a visible label");
  assert.ok(cloner.includes("Normalize volume"), "the normalize fix has a visible label");

  // Consent, watermark, and local storage notices.
  assert.ok(
    cloner.includes("I confirm I have permission to use this voice"),
    "the consent checkbox copy is present",
  );
  assert.ok(cloner.includes("consentConfirmed"), "consent is enforced before saving");
  assert.ok(cloner.includes("watermarkNote"), "engine watermark notes are shown");
  assert.ok(cloner.includes("Saved on this device"), "the local storage path notice is present");
  assert.ok(cloner.includes("storageDir"), "the notice names the storage folder");

  assert.ok(cloner.includes("supportsCloneDirection"), "direction support is derived");
  assert.ok(cloner.includes('id="cloner-instruct"'), "the optional Voice direction field exists");
  assert.ok(
    cloner.includes(
      "Optional delivery or emotion style, e.g. warm calm audiobook narrator, gentle pace",
    ),
    "the Voice direction placeholder explains the option",
  );
  assert.ok(cloner.includes("instruct: instruct.trim() || undefined"), "preview and save forward the direction");

  // Rename, replace sample, duplicate, export, and delete live on the
  // catalog's clone rows, where the voice is actually used.
  const catalog = readSrc("components/voices/VoiceCatalog.tsx");
  assert.ok(
    catalog.includes('v.id.startsWith("clone:") && v.instruct?.trim()'),
    "clone rows show a saved direction as a muted subtitle",
  );
  for (const label of ["Rename", "Replace sample", "Duplicate", "Export WAV", "Delete"]) {
    assert.ok(catalog.includes(`label: "${label}"`), `row action ${label} exists`);
  }
  for (const handler of [
    "handleRenameClone",
    "handleReplaceCloneSample",
    "handleDuplicateClone",
    "handleExportClone",
    "handleDeleteClone",
  ]) {
    assert.ok(catalog.includes(handler), `row action handler ${handler} exists`);
  }
});

test("ActivityPage renders notification cards, a top-right copy and dismiss, grouped lists, kind filters, and Clear", () => {
  const source = readSrc("pages/ActivityPage.tsx");

  assert.ok(source.includes("function ActivityCard("), "cards are a dedicated component");
  assert.ok(
    source.includes('className="absolute right-2 top-2 flex items-center gap-0.5"'),
    "copy and dismiss share the top-right cluster",
  );
  assert.ok(
    source.includes("h-7 w-7 min-h-11 min-w-11 text-[var(--c-ink-3)] sm:min-h-0 sm:min-w-0"),
    "the top-right icon buttons keep compact desktop sizing with 44px mobile targets",
  );
  assert.ok(source.includes('aria-label={`Dismiss ${item.title}`}'), "dismiss is labelled per card");
  assert.ok(source.includes("<X className=\"h-3.5 w-3.5\" />"), "dismiss uses an X icon");

  // Active cards confirm before cancelling and dismissing.
  assert.ok(source.includes("Cancel and dismiss task?"), "active dismiss asks first");
  assert.ok(
    source.includes("This task is still running. Cancelling it will stop the operation"),
    "the confirmation explains the cancellation",
  );
  assert.ok(source.includes("destructive: true"), "the confirmation is destructive");
  assert.ok(source.includes("api.cancelActivity(item.id)"), "confirming cancels the task");
  assert.ok(source.includes("if (!item.active) {"), "finished cards skip the confirmation");
  assert.ok(source.includes("dismissWithExit"), "cards animate out before removal");

  // Grouped sections: all finished states share the Earlier group.
  assert.ok(source.includes('title="Running"'), "Running group exists");
  assert.ok(!source.includes('title="Needs attention"'), "no Needs attention group");
  assert.ok(source.includes('title="Earlier"'), "Earlier group exists");
  assert.ok(source.includes("item.state === \"failed\""), "failed items join the Earlier group");
  assert.ok(source.includes("item.state === \"needs_attention\""), "needs-attention items join the Earlier group");
  assert.ok(source.includes("failureCause(item)"), "failure cause is rendered plainly");
  assert.ok(!source.includes("Could not finish"), "no colored failure banner remains");
  assert.ok(!source.includes("Needs your input"), "no attention banner remains");

  // Kind filters and bulk clear.
  assert.ok(source.includes('ariaLabel="Activity kinds"'), "kind filter tabs are labelled");
  for (const label of ["Books", "Models", "Voices", "System"]) {
    assert.ok(source.includes(`label: \`${label} (`), `${label} filter exists`);
  }
  assert.ok(source.includes("Cleared activity."), "Clear shows the activity toast");
  assert.ok(source.includes("api.clearActivity()"), "Clear clears the registry");

  // Loading, error, and retry states replace the empty state until data loads.
  assert.ok(source.includes("SkeletonRows"), "the activity list shows skeleton rows while loading");
  assert.ok(source.includes("activityLoading"), "the loading state uses the query flag");
  assert.ok(source.includes("activityError"), "the error state uses the query flag");
  assert.ok(source.includes("refetchActivity"), "activity errors offer a retry");
  assert.ok(source.includes("LoadingState"), "the log details show a shared loading state");
  assert.ok(source.includes("logError"), "the log details show an error alert");
  assert.ok(source.includes("refetchLog"), "log errors offer a retry");
  assert.ok(source.includes("invalidateActivity"), "activity refreshes share the query invalidation helper");
  assert.ok(source.includes("min-h-11 min-w-11"), "compact icon buttons have 44px mobile targets");
  assert.ok(source.includes("formatRelativeTime"), "timestamps use the shared formatter");
  assert.ok(source.includes("setInterval"), "relative timestamps tick periodically");
  assert.ok(source.includes("clearInterval"), "the timestamp interval is cleaned up");

  // Clear history is destructive and explains what is removed.
  assert.ok(source.includes("Clear history"), "the clear action names what it clears");
  assert.ok(source.includes("completed job records"), "the confirmation names completed job records");
});

test("ModelsPage keeps storage, GPU, and Hugging Face status in popovers with a calm two-row toolbar", () => {
  const source = readSrc("pages/ModelsPage.tsx");
  const popovers = readSrc("components/models/ModelsHeaderPopovers.tsx");

  assert.ok(
    source.includes("<ModelsHeaderPopovers"),
    "ModelsPage renders the extracted ModelsHeaderPopovers component",
  );
  assert.ok(
    popovers.includes('ariaLabel="Storage and GPU memory"'),
    "the storage popover is labelled for assistive tech",
  );
  assert.ok(popovers.includes("ModelFoldersControl"), "the storage popover renders the shared ModelFoldersControl");
  assert.ok(source.includes("storageUsedLabel"), "the storage popover shows total space used");
  assert.ok(source.includes("storageBreakdown"), "the storage popover shows the model/runtime/cache breakdown");
  assert.ok(source.includes("Models"), "the storage breakdown names Models");
  assert.ok(source.includes("Runtimes"), "the storage breakdown names Runtimes");
  assert.ok(source.includes("Caches and temp files"), "the storage breakdown names related caches");
  assert.ok(popovers.includes("GPU memory"), "GPU memory is reported");
  assert.ok(popovers.includes("gpu_used_by_abogen_bytes"), "used GPU memory is shown");
  assert.ok(popovers.includes("gpu_holders"), "active GPU holders are displayed");
  assert.ok(popovers.includes("loaded_models"), "loaded models can be unloaded from the popover");
  assert.ok(source.includes("force: true"), "unload forces the model out of memory");
  assert.ok(
    source.includes('queryClient.invalidateQueries({ queryKey: ["models-memory"] })'),
    "unloading invalidates the shared memory query immediately",
  );
  assert.ok(
    source.includes('"No loaded model was found to unload."'),
    "an empty unload does not claim success",
  );

  assert.ok(
    popovers.includes('ariaLabel="Hugging Face access"'),
    "the Hugging Face popover is labelled",
  );
  assert.ok(source.includes("hfStatusLabel"), "the status pill reflects the connection");
  assert.ok(
    source.includes('"Hugging Face: not connected"'),
    "the disconnected status is explicit",
  );

  // The Refresh control is icon-only.
  const refreshBlock = sliceBetween(source, 'title="Refresh"', "</IconButton>");
  assert.ok(refreshBlock.includes("<RefreshCw"), "the refresh icon is present");
  assert.ok(!/>\s*Refresh\s*</.test(refreshBlock), "no visible Refresh text label");

  // Two-row toolbar: Row 1 has wrapped full-label tabs and contextual Add provider;
  // Row 2 has Search plus a single Filters popover holding status and capability.
  assert.equal(
    source.match(/<UnderlineTabs\b/g)?.length,
    1,
    "the page has a single tab strip",
  );
  assert.ok(
    source.includes('className="flex-wrap"') && !source.includes("overflow-x-auto"),
    "tabs wrap cleanly with no horizontal scroll strip",
  );
  assert.ok(
    !source.includes("Add weights"),
    "global Add weights button is removed from the Models toolbar",
  );
  assert.ok(
    source.indexOf('{tab === "cloud" && (') < source.indexOf("Add provider"),
    "Add provider only appears on the API Providers tab",
  );
  assert.ok(
    !source.includes('role="group"'),
    "the inline install-state button group is gone from the toolbar",
  );
  const filtersPopover = sliceBetween(source, 'ariaLabel="Model filters"', "</Popover>");
  assert.ok(
    filtersPopover.includes('ariaLabel="Filter engines by install state"'),
    "the Filters popover holds the install-state dropdown",
  );
  assert.ok(
    filtersPopover.includes("options={INSTALL_FILTERS}") &&
      filtersPopover.includes("options={CAPABILITY_FILTERS}"),
    "the Filters popover holds both status and capability dropdowns",
  );
  assert.equal(
    source.match(/Filter engines by install state/g)?.length,
    1,
    "install-state filtering lives only inside the Filters popover",
  );
  assert.ok(
    source.includes("{apiProviders.length}/{totalApiProviderCount}"),
    "the API providers tab counts configured providers against every listed provider",
  );
  assert.ok(
    !source.includes("One row per engine."),
    "the local tab no longer carries a helper description row",
  );
  assert.ok(
    source.includes('ariaLabel="Model filters"'),
    "single Filters popover is present",
  );
  assert.ok(
    source.includes("EngineAboutModal"),
    "About icon opens the shared EngineAboutModal",
  );
  assert.ok(!source.includes("Add Voice Server"), "no permanent Add Voice Server button");
  assert.ok(
    !source.includes("STRINGS.providers.addApiProvider"),
    "the old global add-server label is not rendered",
  );
  assert.ok(
    !existsSync(new URL("../components/models/HfTokenModal.tsx", import.meta.url)),
    "the separate Hugging Face token modal no longer exists",
  );

  const engineDialog = readSrc("components/models/EngineDialog.tsx");
  assert.equal(
    engineDialog.includes("Add weights"),
    false,
    "custom weights are removed from EngineDialog",
  );
  assert.ok(
    engineDialog.includes("DeviceChip"),
    "EngineDialog names the hardware route with the shared chip",
  );
  const foldersCategory = readSrc("pages/settings/FoldersCategory.tsx");
  assert.ok(
    foldersCategory.includes("ModelFoldersControl"),
    "Settings > Library & Integrations shares ModelFoldersControl",
  );
});

test("Models capability filters derive labels and order from the shared capability metadata", () => {
  const source = readSrc("pages/ModelsPage.tsx");
  assert.ok(
    source.includes("CAPABILITY_ORDER.map"),
    "capability filters follow the shared canonical order",
  );
  assert.ok(
    source.includes("capabilityVisual(capability)"),
    "capability filter labels come from the shared metadata",
  );
  for (const duplicate of [
    'label: "Voice cloning"',
    'label: "Voice design"',
    'label: "Preset voices"',
    'label: "Voice mixing"',
  ]) {
    assert.equal(source.includes(duplicate), false, `ModelsPage does not duplicate ${duplicate}`);
  }
});

test("EngineDialog uses a simple variant list without radio wizard steps or checkbox multi-select", () => {
  const source = readSrc("components/models/EngineDialog.tsx");

  assert.ok(!source.includes("RadioCardGroup"), "old radio wizard group is removed");
  assert.ok(
    !source.includes('Section title="Setup steps"'),
    "old guided setup step checklist is removed",
  );
  assert.ok(!source.includes("SetupStepRow"), "old SetupStepRow is removed");
  assert.ok(!source.includes("Checkbox"), "no checkbox multi-select remains");
  assert.ok(
    source.includes("onLicenseRequired"),
    "license acceptance is delegated to a separate modal after Install",
  );
});

function hardware(overrides: Partial<HardwareReport> = {}): HardwareReport {
  return {
    system: "Linux",
    machine: "x86_64",
    cuda_available: false,
    cuda_device_name: "",
    cuda_vram_gb: 0,
    ram_gb: 32,
    disk_free_bytes: 500 * 1024 ** 3,
    ...overrides,
  };
}

test("ModelsPage hardware chip names every accelerator vendor and guards unknown RAM", () => {
  assert.equal(
    formatHardwareLabel(
      hardware({
        cuda_available: true,
        cuda_device_name: "NVIDIA RTX 4090",
        cuda_vram_gb: 24,
      }),
    ),
    "NVIDIA RTX 4090, 24 GB",
    "CUDA shows the GPU name and VRAM",
  );
  assert.equal(
    formatHardwareLabel(
      hardware({ cuda_available: true, cuda_device_name: "NVIDIA RTX 3050" }),
    ),
    "NVIDIA RTX 3050",
    "CUDA omits a zero VRAM figure",
  );
  assert.equal(
    formatHardwareLabel(
      hardware({ rocm_available: true, rocm_device_name: "AMD Radeon RX 7900 XTX" }),
    ),
    "AMD Radeon RX 7900 XTX",
    "ROCm uses the reported device name",
  );
  assert.equal(
    formatHardwareLabel(hardware({ rocm_available: true })),
    "AMD ROCm GPU",
    "ROCm falls back to a plain label",
  );
  assert.equal(
    formatHardwareLabel(
      hardware({ xpu_available: true, xpu_device_name: "Intel Arc A770" }),
    ),
    "Intel Arc A770",
    "XPU uses the reported device name",
  );
  assert.equal(
    formatHardwareLabel(hardware({ xpu_available: true })),
    "Intel Arc / XPU",
    "XPU falls back to a plain label",
  );
  assert.equal(
    formatHardwareLabel(hardware({ apple_silicon: true })),
    "Apple Silicon (Metal / MPS)",
    "Apple Silicon is named with its Metal / MPS backend",
  );
  assert.equal(
    formatHardwareLabel(hardware({ system: "Darwin", machine: "arm64" })),
    "Apple Silicon (Metal / MPS)",
    "Apple Silicon is still detected from platform fields",
  );
  assert.equal(
    formatHardwareLabel(hardware({ vulkan_available: true })),
    "Vulkan GPU",
    "Vulkan is named when no stronger accelerator exists",
  );
  assert.equal(
    formatHardwareLabel(hardware({ vulkan_available: true, xpu_available: true })),
    "Intel Arc / XPU",
    "a real compute backend outranks Vulkan",
  );
  assert.equal(formatHardwareLabel(hardware()), "CPU", "no accelerator means CPU");

  const unknownRam = formatHardwareTitle(hardware({ ram_gb: 0 }));
  assert.equal(unknownRam.includes("0 GB RAM"), false, "unknown RAM is never shown");
  const cudaTitle = formatHardwareTitle(
    hardware({
      cuda_available: true,
      cuda_compute_capability: "8.6",
      ram_gb: 32,
    }),
  );
  assert.ok(cudaTitle.includes("CUDA compute 8.6"), "the CUDA capability is available on hover");
  assert.ok(cudaTitle.includes("32 GB RAM"), "known RAM is shown");
});

function variant(overrides: Partial<EngineVariantEntry> = {}): EngineVariantEntry {
  return {
    id: "demo",
    engine_id: "demo",
    name: "Demo",
    repo_id: "demo/demo",
    size_bytes: 0,
    size_label: "",
    languages: ["en"],
    license_name: "Apache License 2.0",
    license_url: "https://example.test/license",
    requires_license_acceptance: false,
    acceptance_key: "demo:apache-2.0",
    quality_notes: "",
    supports_cloning: false,
    installed: false,
    capabilities: [],
    state: "not_installed",
    size_on_disk: 0,
    runtime_required: false,
    runtime_installed: false,
    runtime_state: "not_installed",
    compatible: true,
    ...overrides,
  };
}

test("EngineDialog hides incompatible platform variants only when a compatible one exists", () => {
  const macOnly = variant({
    id: "voxcpm-2-mlx-8bit",
    name: "VoxCPM 2 (MLX 8-bit, Apple Silicon)",
    compatible: false,
    incompatible_reason: "Requires Apple Silicon macOS",
    platforms: ["darwin"],
    architectures: ["arm64"],
  });
  const portable = variant({ id: "voxcpm-2", name: "VoxCPM 2" });

  const mixed = visibleSetupVariants({
    variants: [portable, macOnly],
    busy_variant: "",
  });
  assert.deepEqual(
    mixed.map((entry) => entry.id),
    ["voxcpm-2"],
    "an uninstalled platform-only variant is hidden on a machine that cannot run it",
  );

  const allBlocked = visibleSetupVariants({
    variants: [macOnly],
    busy_variant: "",
  });
  assert.deepEqual(
    allBlocked.map((entry) => entry.id),
    ["voxcpm-2-mlx-8bit"],
    "an all-incompatible engine still lists its variant so the pop-up is never empty",
  );

  const installedBlocked = visibleSetupVariants({
    variants: [portable, { ...macOnly, installed: true }],
    busy_variant: "",
  });
  assert.deepEqual(
    installedBlocked.map((entry) => entry.id),
    ["voxcpm-2", "voxcpm-2-mlx-8bit"],
    "an incompatible variant that is already installed stays manageable",
  );

  const source = readSrc("components/models/EngineDialog.tsx");
  assert.ok(
    source.includes("visibleSetupVariants(engine)"),
    "the dialog uses the shared visible-variant filter",
  );
  assert.ok(
    source.includes("variant.compatible === false"),
    "the dialog checks the platform compatibility flag",
  );
  assert.ok(
    source.includes("variant.incompatible_reason"),
    "the dialog shows the plain incompatible reason",
  );
  assert.ok(
    source.includes("disabled={!canInstallVariant}"),
    "Install and Repair are disabled for incompatible variants",
  );
  const reasonBlock = sliceBetween(
    source,
    "platformBlocked && variant.incompatible_reason && (",
    "</p>",
  );
  assert.ok(
    reasonBlock.includes("text-[var(--c-ink-3)]"),
    "the incompatible reason uses muted text",
  );
});

test("AppShell does not toast foreground voice activity twice", () => {
  const shell = readSrc("components/layout/AppShell.tsx");

  assert.ok(
    shell.includes('"voice_preview",\n  "voice_design",\n  "voice_clone",'),
    "the foreground voice kinds are listed together",
  );
  assert.ok(
    shell.includes("FOREGROUND_VOICE_KINDS.has(item.kind)"),
    "terminal voice activities are skipped by the toast watcher",
  );
  // The skip happens before the success/failure branches, so neither toast
  // fires for an open studio that already shows the outcome inline.
  const skipIndex = shell.indexOf("FOREGROUND_VOICE_KINDS.has(item.kind)");
  const toastIndex = shell.indexOf("toastSuccess(item.title");
  assert.ok(skipIndex > 0 && toastIndex > skipIndex, "the skip guards both toasts");
});

test("Voices and Models pages show loading skeletons instead of empty states", () => {
  const models = readSrc("pages/ModelsPage.tsx");
  assert.ok(
    models.includes("isLoading: catalogLoading"),
    "ModelsPage tracks the first catalog request",
  );
  assert.ok(models.includes("SkeletonRows"), "ModelsPage renders skeleton rows");
  assert.ok(
    models.includes("!catalogLoading && engineGroups.length === 0"),
    "the local empty state only renders after the catalog loaded",
  );
  assert.ok(
    models.includes("!providersLoading && filteredCloud.map"),
    "API providers wait for the first provider response",
  );

  const voices = readSrc("pages/VoicesPage.tsx");
  const hook = readSrc("components/voices/useVoiceCatalogData.ts");
  assert.ok(
    hook.includes("providersLoading = providersQuery.isLoading"),
    "the shared catalog hook tracks provider loading",
  );
  assert.ok(voices.includes("useVoiceCatalogData"), "VoicesPage uses the shared catalog hook");
  assert.ok(voices.includes("loading={providersLoading}"), "VoicesPage passes loading to the catalog");
  assert.ok(voices.includes("SkeletonRows"), "VoicesPage renders skeleton rows for secondary tabs");

  const catalog = readSrc("components/voices/VoiceCatalog.tsx");
  assert.ok(catalog.includes("loading?: boolean"), "the shared catalog accepts a loading state");
  assert.ok(
    catalog.includes("loading && providers.length === 0"),
    "the catalog shows a skeleton before the empty state",
  );
  assert.ok(catalog.includes("Loading voices..."), "the loading skeleton is labelled");
});

test("engines load on demand and are never warmed while browsing", () => {
  const catalog = readSrc("components/voices/VoiceCatalog.tsx");
  const client = readSrc("api/client.ts");
  assert.equal(catalog.includes("warmupVoiceEngine"), false, "browsing does not request a warmup");
  assert.equal(catalog.includes("/api/voices/warmup"), false, "expanding a group does not load weights");
  assert.equal(client.includes("warmupVoiceEngine"), false, "the unused warmup client call is gone");
  assert.ok(
    catalog.includes("Engines stay unloaded until a preview, design, clone or job"),
    "the lazy-loading contract is documented next to the catalog",
  );
});

test("dynamic model configuration is schema-driven and preset voices edit their own direction", () => {
  const providerModal = readSrc("components/models/DynamicModelConfigModal.tsx");
  assert.ok(
    !providerModal.includes("PER_VOICE_DIRECTION_PARAMS"),
    "legacy hardcoded direction parameter filtering is gone",
  );
  assert.ok(
    providerModal.includes("Model default") &&
      providerModal.includes("Applies on model reload"),
    "the popup shows model defaults and session reload indicators",
  );
  assert.ok(
    providerModal.includes("Reset All to Defaults") &&
      providerModal.includes("Reset"),
    "the popup offers per-field and popup-wide default resets",
  );

  const catalog = readSrc("components/voices/VoiceCatalog.tsx");
  assert.ok(catalog.includes("PresetVoiceDirectionModal"), "preset voices open the direction dialog");
  assert.ok(catalog.includes("providerSupportsVoiceDirection"), "the row action follows engine support");
  assert.ok(catalog.includes("savePresetDirection"), "per-preset directions persist to settings");
  assert.ok(catalog.includes("voice_directions"), "the shared setting stores per-voice directions");
  assert.ok(catalog.includes('label: v.instruct?.trim()'), "the row action label reflects a saved direction");

  const modal = readSrc("components/voices/PresetVoiceDirectionModal.tsx");
  assert.ok(modal.includes('id="preset-voice-direction"'), "the direction field is labelled");
  assert.ok(modal.includes("Save direction"), "the dialog can save a direction");
  assert.ok(modal.includes("Clear direction"), "the dialog can clear a direction");
});

test("sidebar memory panel groups usage and per-model actions cleanly", () => {
  const shell = readSrc("components/layout/AppShell.tsx");
  assert.ok(shell.includes("voice "), "the compact memory trigger names active voice models");
  assert.ok(shell.includes("aria-label={`Unload ${label}`}"), "each model gets an accessible unload label");
  assert.ok(shell.includes("rounded-md border border-[var(--c-border)] bg-[var(--c-surface)]"), "the compact trigger uses the shared flat surface");
});
