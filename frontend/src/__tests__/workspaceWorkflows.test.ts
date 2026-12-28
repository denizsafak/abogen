import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import test from "node:test";
import {
  isBookInsideFolders,
  normalizeTimestampSeconds,
  pickLatestProgress,
  readerRouteForActiveBook,
  resolveCommitOverrides,
  resolveProgressRatio,
  sortLibraryBooks,
} from "../lib/workflowUtils.ts";
import type { StudioOptionsState } from "../components/studio/BookSettingsPanel.tsx";

const readSrc = (rel: string) =>
  readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");

const srcExists = (rel: string) =>
  existsSync(new URL(`../${rel}`, import.meta.url));

const BASE_OPTIONS: StudioOptionsState = {
  tts_provider: "kokoro",
  tts_model: "kokoro-82m",
  voice: "af_heart",
  language: "en-US",
  speed: 1.0,
  output_format: "m4b",
  silence_between_chapters: 2.0,
  generate_epub3: false,
  save_chapters_separately: false,
  merge_chapters_at_end: true,
  separate_chapters_format: "wav",
  subtitle_mode: "Sentence + Comma",
  subtitle_format: "ass_centered_narrow",
  replace_single_newlines: true,
  use_spacy_segmentation: true,
  word_substitutions_enabled: false,
  save_mode: "save_next_to_input",
  output_folder: "",
};

test("workflowUtils resolves commit overrides, folder membership, routes, and sorting", () => {
  const libOverrides = resolveCommitOverrides(BASE_OPTIONS, "library", "/books/Library");
  assert.equal(libOverrides.save_mode, "choose_output_folder");
  assert.equal(libOverrides.output_folder, "/books/Library");

  const customOverrides = resolveCommitOverrides(
    { ...BASE_OPTIONS, save_mode: "choose_output_folder", output_folder: "/custom/out" },
    "custom",
    "/books/Library",
  );
  assert.equal(customOverrides.output_folder, "/custom/out");

  assert.equal(
    isBookInsideFolders("/books/Library/novel.epub", [{ path: "/books/Library" }]),
    true,
  );
  assert.equal(
    isBookInsideFolders("/books/LibraryOther/novel.epub", [{ path: "/books/Library" }]),
    false,
  );
  assert.equal(isBookInsideFolders(null, [{ path: "/books/Library" }]), false);

  assert.equal(
    readerRouteForActiveBook({ listenSessionId: "s-1" }),
    "/listen/s-1",
  );
  // Progress normalization and freshness comparison work for both audiobooks and source books.
  assert.equal(normalizeTimestampSeconds("2026-01-01T00:00:00Z"), 1767225600);
  assert.equal(normalizeTimestampSeconds(1234), 1234);
  assert.equal(normalizeTimestampSeconds(null), 0);
  const picked = pickLatestProgress(
    { position_seconds: 10, duration_seconds: 100, percent: 10, last_played_at: 100 },
    { position_seconds: 25, duration_seconds: 100, percent: 25, last_played_at: 200 },
  );
  assert.equal(picked?.position_seconds, 25);
  assert.equal(resolveProgressRatio(picked), 0.25);
  assert.equal(resolveProgressRatio({ position_seconds: 0, duration_seconds: 100, percent: 0, completed: false }), undefined);
  assert.equal(resolveProgressRatio({ position_seconds: 99, duration_seconds: 100, percent: 99, completed: true }), undefined);
  assert.equal(resolveProgressRatio({ position_seconds: 1, duration_seconds: 200, percent: 0.5, completed: false }), 0.01);
  assert.equal(
    readerRouteForActiveBook({ jobId: "j-1" }),
    "/books/j-1/reader",
  );
  assert.equal(
    readerRouteForActiveBook({ audioPath: "/a/b.m4b", readable: true }),
    "/library/reader?path=%2Fa%2Fb.m4b",
  );
  assert.equal(readerRouteForActiveBook({ audioPath: "/a/b.m4b", readable: false }), null);

  const books = [
    { title: "Zebra", author: "Adams", createdAt: 10 },
    { title: "Alpha", author: "Zane", createdAt: 30 },
    { title: "Middle", author: "Baker", createdAt: 20 },
  ];
  assert.deepEqual(
    sortLibraryBooks(books, "recent").map((b) => b.title),
    ["Alpha", "Middle", "Zebra"],
  );
  assert.deepEqual(
    sortLibraryBooks(books, "title").map((b) => b.title),
    ["Alpha", "Middle", "Zebra"],
  );
  assert.deepEqual(
    sortLibraryBooks(books, "author").map((b) => b.author),
    ["Adams", "Baker", "Zane"],
  );
});

test("single-purpose pages, shared components, reader visuals, and flat design rules hold", () => {
  const shell = readSrc("components/layout/AppShell.tsx");
  assert.ok(shell.includes("STRINGS.nav.home"), "AppShell includes Home");
  assert.ok(shell.includes("STRINGS.nav.reader"), "AppShell includes Reader");
  assert.ok(shell.includes("STRINGS.nav.newAudiobook"), "AppShell includes Create");
  assert.ok(shell.includes("STRINGS.nav.library"), "AppShell includes Library");

  const app = readSrc("App.tsx");
  assert.ok(app.includes('<Route path="/" element={<HomePage />} />'));
  assert.ok(app.includes('<Route path="/reader" element={<ReaderPage />} />'));
  assert.ok(app.includes('<Route path="/new" element={<NewAudiobookPage />} />'));
  assert.ok(app.includes('<Route path="/studio/:draftId" element={<NewAudiobookPage />} />'));

  // Shared BookDropzone is reused everywhere files are added; duplicate BookActionModal is gone.
  assert.equal(srcExists("components/books/BookActionModal.tsx"), false, "BookActionModal must be removed");
  for (const rel of [
    "pages/NewAudiobookPage.tsx",
    "components/reader/ReaderLaunchpad.tsx",
    "components/books/AddToLibraryModal.tsx",
  ]) {
    assert.ok(readSrc(rel).includes("<BookDropzone"), `${rel} must use shared BookDropzone`);
  }

  // Home stays free of dropzones and picker/action modals while surfacing recent books and narrator info.
  const home = readSrc("pages/HomePage.tsx");
  assert.ok(!home.includes("<BookDropzone"), "HomePage must not include a dropzone");
  assert.ok(!home.includes("VoicePickerModal"), "HomePage must not include VoicePickerModal");
  assert.ok(!home.includes("BookActionModal"), "HomePage must not include BookActionModal");
  assert.ok(home.includes("Recent in Library"), "HomePage surfaces recent library books");
  assert.ok(home.includes("Current Narrator"), "HomePage summarizes current narrator");
  assert.ok(home.includes("Library & Queue"), "HomePage summarizes library and queue stats");

  // BookPlayer prefetches upcoming Live Read Blob URLs and revokes them cleanly.
  const player = readSrc("lib/bookPlayer.tsx");
  assert.ok(player.includes("listenBlobCacheRef"), "bookPlayer caches prefetched Live Read Blob URLs");
  assert.ok(player.includes("clearListenBlobCache"), "bookPlayer revokes cached Blob URLs");

  // Reader launchpad is pure reading with no conversion toggle.
  const launchpad = readSrc("components/reader/ReaderLaunchpad.tsx");
  assert.ok(!launchpad.includes("Convert & Read Live"), "ReaderLaunchpad must not include conversion toggle");
  assert.ok(launchpad.includes("useLiveReaderLauncher"), "ReaderLaunchpad uses shared launcher");

  // Library delegates reading and converting cleanly without BookActionModal.
  const library = readSrc("pages/LibraryPage.tsx");
  assert.ok(library.includes("AddToLibraryModal"), "Library exposes Add Books modal");
  assert.ok(!library.includes("BookActionModal"), "Library must not use BookActionModal");
  assert.ok(library.includes("useLiveReaderLauncher"), "Library uses shared live reader launcher");
  assert.ok(library.includes("deleteLibraryBook"), "Library supports removing books");

  // ReaderView renders crisp highlights and clear cancelled/failed terminal states.
  const readerView = readSrc("components/reader/ReaderView.tsx");
  assert.ok(readerView.includes("reader-cue-active"), "ReaderView uses reader-cue-active highlight class");
  assert.ok(readerView.includes("reader-word-active"), "ReaderView uses reader-word-active highlight class");
  assert.ok(readerView.includes('manifest.status === "cancelled"'), "ReaderView handles cancelled manifests");
  assert.ok(readerView.includes('manifest.status === "failed"'), "ReaderView handles failed manifests");
  assert.ok(readerView.includes("onCancelLiveJob"), "ReaderView exposes live cancel action");
  const splitIdx = readerView.indexOf('className="relative flex min-h-0 flex-1 overflow-hidden"');
  assert.ok(splitIdx > -1, "ReaderView renders horizontal split container");
  assert.ok(
    readerView.indexOf("Generating audio:") < splitIdx,
    "live-generation banner must sit above the horizontal split container",
  );
  assert.ok(
    readerView.indexOf('manifest.status === "cancelled" || manifest.status === "failed"') < splitIdx,
    "terminal status banner must sit above the horizontal split container",
  );
  assert.ok(
    !readerView.includes("h-0.5 w-full shrink-0 bg-[var(--c-border)]"),
    "no duplicate w-full progress bar inside ReaderView flex row",
  );
  assert.ok(
    readerView.includes("sanitizeReaderText"),
    "ReaderView sanitizes PUA/bullet display artifacts from existing subtitles",
  );
  assert.ok(
    !readerView.includes("reader-word-active rounded-2xs transition-colors"),
    "individual word spans must not animate background colors (causes ghosting)",
  );

  const globalsCss = readSrc("styles/globals.css");
  assert.ok(globalsCss.includes(".reader-cue-active"), "globals.css styles .reader-cue-active");
  assert.ok(globalsCss.includes(".reader-word-active"), "globals.css styles .reader-word-active");
  assert.ok(globalsCss.includes("box-decoration-break: clone"), "globals.css uses box-decoration-break: clone");

  const files = [
    "pages/HomePage.tsx",
    "pages/LibraryPage.tsx",
    "pages/ReaderPage.tsx",
    "components/ui/BookDropzone.tsx",
    "components/voices/NarratorChip.tsx",
    "hooks/useLiveReaderLauncher.ts",
    "components/reader/ReaderLaunchpad.tsx",
    "components/reader/ReaderView.tsx",
    "components/books/AddToLibraryModal.tsx",
    "components/studio/StagedBookCard.tsx",
    "lib/workflowUtils.ts",
  ];
  for (const file of files) {
    const src = readSrc(file);
    assert.ok(!src.includes("\u2014"), `${file} must not contain em dashes`);
    assert.ok(!/\bshadow-(?:sm|md|lg|xl|2xl)\b/.test(src), `${file} must stay flat (no shadows)`);
    for (const forbidden of ["opencode", "chatgpt", "gemini"]) {
      assert.ok(
        !src.toLowerCase().includes(forbidden),
        `${file} must not mention ${forbidden}`,
      );
    }
  }
});
