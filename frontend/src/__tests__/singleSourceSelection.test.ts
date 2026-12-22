import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import {
  adoptStoredOrder,
  moveBlockToIndex,
  moveSelectionInOrder,
  rangeBetween,
  selectionOnClick,
  stepInList,
  toggleInSelection,
} from "../lib/listSelection.ts";

function readSrc(rel: string): string {
  return readFileSync(new URL(rel, import.meta.url), "utf8");
}

test("shared list selection: plain, shift-range and toggle clicks", () => {
  const ids = ["a", "b", "c", "d", "e"];
  assert.deepEqual(selectionOnClick(ids, [], null, "c", {}), {
    selected: ["c"],
    anchor: "c",
  });
  // Shift extends from the anchor, anchor unchanged.
  assert.deepEqual(selectionOnClick(ids, ["c"], "c", "e", { shiftKey: true }), {
    selected: ["c", "d", "e"],
    anchor: "c",
  });
  // Shift backwards works too.
  assert.deepEqual(selectionOnClick(ids, ["c"], "c", "a", { shiftKey: true }).selected, [
    "a",
    "b",
    "c",
  ]);
  // Ctrl/Cmd toggles one item and moves the anchor.
  assert.deepEqual(selectionOnClick(ids, ["c"], "c", "a", { ctrlKey: true }), {
    selected: ["a", "c"],
    anchor: "a",
  });
  assert.deepEqual(selectionOnClick(ids, ["a", "c"], "a", "c", { metaKey: true }).selected, [
    "a",
  ]);
  assert.deepEqual(toggleInSelection(ids, ["b"], "d"), ["b", "d"]);
  assert.deepEqual(rangeBetween(ids, "d", "b"), ["b", "c", "d"]);
  assert.equal(stepInList(ids, "e", 1), "e");
  assert.equal(stepInList(ids, "a", -1), "a");
  assert.equal(stepInList(ids, "b", 1), "c");
});

test("adoptStoredOrder: untouched session order follows the stored order", () => {
  const prev = ["a", "b", "c"];
  assert.deepEqual(adoptStoredOrder(prev, prev, ["c", "a", "b"]), ["c", "a", "b"]);
  // Session-only items keep their slots.
  assert.deepEqual(adoptStoredOrder(["a", "x-new", "b"], ["a", "b"], ["b", "a"]), [
    "b",
    "x-new",
    "a",
  ]);
  // A user-reordered session order wins over the stored one.
  assert.deepEqual(adoptStoredOrder(["b", "a", "c"], prev, ["c", "a", "b"]), [
    "b",
    "a",
    "c",
  ]);
});

test("shared list selection: moving a selected block", () => {
  const ids = ["a", "b", "c", "d", "e"];
  assert.deepEqual(moveSelectionInOrder(ids, ["c"], -1), ["a", "c", "b", "d", "e"]);
  assert.deepEqual(moveSelectionInOrder(ids, ["c"], 1), ["a", "b", "d", "c", "e"]);
  assert.deepEqual(moveSelectionInOrder(ids, ["b", "c"], 1), ["a", "d", "b", "c", "e"]);
  assert.deepEqual(moveSelectionInOrder(ids, ["b", "c"], -1), ["b", "c", "a", "d", "e"]);
  // Edges are no-ops.
  assert.deepEqual(moveSelectionInOrder(ids, ["a"], -1), ids);
  assert.deepEqual(moveSelectionInOrder(ids, ["e"], 1), ids);
  assert.deepEqual(moveSelectionInOrder(ids, [], 1), ids);
});

test("shared list selection: moving a block to an insertion index (drag)", () => {
  const ids = ["a", "b", "c", "d", "e"];
  assert.deepEqual(moveBlockToIndex(ids, ["b"], 4), ["a", "c", "d", "b", "e"]);
  assert.deepEqual(moveBlockToIndex(ids, ["b", "c"], 0), ["b", "c", "a", "d", "e"]);
  assert.deepEqual(moveBlockToIndex(ids, ["d", "e"], 1), ["a", "d", "e", "b", "c"]);
  assert.deepEqual(moveBlockToIndex(ids, ["a"], 5), ["b", "c", "d", "e", "a"]);
  // Dropping a block where it already sits is a no-op.
  assert.deepEqual(moveBlockToIndex(ids, ["b", "c"], 1), ids);
  assert.deepEqual(moveBlockToIndex(ids, ["b", "c"], 3), ids);
});

test("one shared SelectionPill powers chapters and the voice mixer", () => {
  const pill = readSrc("../components/ui/SelectionPill.tsx");
  assert.ok(pill.includes("export function SelectionPill"), "pill defined once");
  assert.ok(pill.includes("Drag to move selection pill"), "pill grip moves the pill itself");
  assert.ok(pill.includes("customPos"), "pill remembers its dragged position");
  assert.ok(pill.includes("z-[90]"), "drag count pill renders above the modal backdrop");
  assert.ok(pill.includes("GripVertical"), "pill drag handle uses the shared grip icon");
  assert.ok(pill.includes("createPortal"), "drag count pill renders in a body portal");
  assert.ok(pill.includes("export function DragCountPill"), "drag count pill defined once, shared");
  assert.ok(pill.includes("data-selection-anchor"), "pill anchors to a row");
  assert.ok(pill.includes("Escape"), "pill closes on Escape");
  assert.ok(!pill.includes("shadow-"), "flat design: no shadow class on the pill");

  const chapters = readSrc("../components/studio/ChapterEditorModal.tsx");
  assert.ok(chapters.includes("<SelectionPill"), "chapters use the shared pill");
  assert.ok(chapters.includes("data-selection-anchor"), "chapter rows are pill anchors");
  assert.ok(!chapters.includes("{selectedCount} selected"), "old bulk bar text is gone");
  assert.ok(chapters.includes("selectionOnClick"), "chapters use shared selection logic");

  const mixer = readSrc("../components/voices/KokoroVoiceMixerModal.tsx");
  // The pill belongs to the Saved Mixes list (bulk move/export/delete),
  // NOT the voices list: exactly one pill, anchored on mix rows.
  assert.equal(mixer.split("<SelectionPill").length - 1, 1, "mixer has exactly one selection pill");
  assert.ok(mixer.includes("data-selection-anchor={name}"), "mix rows are pill anchors");
  assert.ok(mixer.includes("selectionOnClick"), "mixer uses shared selection logic");
  assert.ok(mixer.includes("handleMixPressStart"), "mixes support long-press selection");
  assert.ok(mixer.includes("suppressNextMixClickRef"), "long-press does not collapse on click");
  assert.ok(mixer.includes("handleMixGripPointerDown"), "mixes reorder by grip drag");
  assert.ok(mixer.includes("mixDragCount"), "drag shows a count pill above the cursor");
  assert.ok(mixer.includes("<DragCountPill"), "mixer uses the shared drag count pill");
  assert.ok(mixer.includes('singular="mix"'), "mixer count pill labels mixes");
  const providerModal = readSrc("../components/models/DynamicModelConfigModal.tsx");
  assert.ok(
    providerModal.includes("getModelConfigSchema") && providerModal.includes("saveModelConfig"),
    "the dynamic model popup loads and saves schema-driven configs",
  );
  assert.ok(
    providerModal.includes("groupModelOptions") &&
      providerModal.includes("hasSessionOptionChanges"),
    "the popup groups schema options and detects session reload changes",
  );
  const catalog = readSrc("../components/voices/VoiceCatalog.tsx");
  assert.equal(
    catalog.includes('group.provider.id !== "kokoro"'),
    false,
    "kokoro now shows its Settings button in the catalog",
  );
  const modelsPage = readSrc("../pages/ModelsPage.tsx");
  assert.ok(
    modelsPage.includes("const hasParameters = provider !== undefined;"),
    "every local engine exposes its Settings button in Models, including Kokoro",
  );
  assert.ok(!mixer.includes("Move selected mixes up"), "no move arrows in the mixes pill (drag instead)");
  assert.ok(!mixer.includes("handleMixPillGripPointerDown"), "pill grip is internal to the shared pill");
  assert.ok(mixer.includes("persistMixOrder"), "mix order persists to the profiles file");
  assert.ok(mixer.includes("reorderVoiceProfiles"), "mix order writes via the reorder endpoint");
  assert.ok(mixer.includes("Export selected mixes"), "mixer pill can export selected mixes");
  assert.ok(mixer.includes("Delete selected mixes"), "mixer pill can delete selected mixes");
  assert.ok(!mixer.includes("selectedVoiceIds"), "voices list has no bulk selection");
  assert.ok(!mixer.includes("handleVoiceRowClick"), "voice rows keep plain checkbox/slider behaviour");
});

test("every voice surface writes the one global narrator selection", () => {
  const trio = ["tts_provider", "tts_model", "voice"];
  for (const rel of [
    "../pages/NewAudiobookPage.tsx",
    "../pages/VoicesPage.tsx",
    "../pages/ReaderPage.tsx",
    "../components/settings/SettingsField.tsx",
  ]) {
    const src = readSrc(rel);
    for (const key of trio) {
      assert.ok(src.includes(key), `${rel} must write/read the global setting ${key}`);
    }
    assert.ok(src.includes("useSettings"), `${rel} uses the shared settings store`);
  }
  // The Reader listen-only switch and the New-page picker write the trio
  // through the store (one setValues patch), not a session-local copy only.
  const reader = readSrc("../pages/ReaderPage.tsx");
  assert.ok(reader.includes("setSettingValues"), "Reader writes the global selection");
  const voices = readSrc("../pages/VoicesPage.tsx");
  assert.ok(
    voices.includes("resolveProviderLanguage"),
    "Voices resolves and writes language alongside the global narrator selection",
  );
  const player = readSrc("../lib/bookPlayer.tsx");
  assert.ok(
    player.includes('detail.reason === "settings_updated"'),
    "BookPlayer updates active Listen-Only sessions when global narrator settings change",
  );
  const settingsField = readSrc("../components/settings/SettingsField.tsx");
  assert.ok(settingsField.includes("setValues"), "shared voice field writes via the store");
});

test("no component redefines a setting, label or option list", () => {
  const files = [
    "../components/settings/SettingsField.tsx",
    "../pages/SettingsPage.tsx",
    "../pages/NewAudiobookPage.tsx",
    "../pages/VoicesPage.tsx",
    "../components/studio/BookSettingsPanel.tsx",
    "../components/models/DynamicModelConfigModal.tsx",
    "../components/voices/VoicePickerModal.tsx",
  ];
  const retiredKeys = [
    "default_tts_provider",
    "default_tts_model",
    "default_voice",
    "default_language",
    "default_output_folder",
    "default_speaker",
    "supertonic_speed",
  ];
  for (const rel of files) {
    const src = readSrc(rel);
    for (const key of retiredKeys) {
      assert.ok(!src.includes(key), `${rel} must not reference retired key ${key}`);
    }
    assert.ok(!src.includes("Audio & Defaults"), `${rel} uses the registry section label`);
  }

  const field = readSrc("../components/settings/SettingsField.tsx");
  assert.ok(!field.includes("NUMERIC_SLIDERS"), "slider specs come from the schema item");
  assert.ok(!field.includes("DEFAULT_LANGUAGE_OPTIONS"), "language options come from the registry");
  assert.ok(field.includes("item.step"), "slider step comes from the registry definition");

  const settingsPage = readSrc("../pages/SettingsPage.tsx");
  assert.ok(!settingsPage.includes("const SETTINGS_SECTIONS"), "sections come from the registry");
  assert.ok(!settingsPage.includes("CATEGORY_LABELS"), "category titles come from the registry");
  assert.ok(!settingsPage.includes("Open in {"), "search results are inline, never links away");
  assert.ok(settingsPage.includes("fetchLlmModels"), "LLM fetch is the guarded shared handler");
  assert.ok(
    settingsPage.includes("Enter a base URL first"),
    "missing LLM base URL is explained instead of requested",
  );
});
