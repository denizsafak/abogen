import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import {
  foldSearchText,
  matchesLanguageQuery,
  nativeLanguageName,
} from "../lib/languageSystem.ts";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const readSrc = (rel: string) =>
  fs.readFileSync(path.join(__dirname, "..", rel), "utf8");

test("useScrollLock keeps underlying page scrollbar visible", () => {
  const hook = readSrc("hooks/useScrollLock.ts");
  assert.ok(
    !hook.includes('overflow = "hidden"'),
    "useScrollLock must never hide body/main scrollbars with overflow='hidden'",
  );
  assert.ok(
    !hook.includes("body.style.paddingRight"),
    "useScrollLock must not compensate body padding when scrollbar stays visible",
  );
  assert.ok(hook.includes('addEventListener("wheel"'), "wheel containment listener required");
  assert.ok(hook.includes("data-scroll-lock-allow"), "portalled overlay opt-in selector required");
});

test("Modal, Dropdown, and Popover opt into overscroll containment", () => {
  const modal = readSrc("components/ui/Modal.tsx");
  assert.ok(modal.includes("overscroll-contain"), "Modal must contain overscroll");
  const dropdown = readSrc("components/ui/Dropdown.tsx");
  assert.ok(dropdown.includes('data-scroll-lock-allow=""'), "Dropdown menus must allow scroll inside locks");
  const primitives = readSrc("components/ui/primitives.tsx");
  assert.ok(primitives.includes('data-scroll-lock-allow=""'), "Popover must allow scroll inside locks");
});

test("ModelsPage displays languages with flags and supports language filtering", () => {
  const modelsPage = readSrc("pages/ModelsPage.tsx");
  assert.ok(modelsPage.includes("<LanguageBadgeList"), "ModelsPage rows must render LanguageBadgeList");
  assert.ok(modelsPage.includes("languageFilter"), "ModelsPage must support language filtering");
  assert.ok(modelsPage.includes("resolveModelLanguages"), "ModelsPage must resolve full language names");

  const aboutModal = readSrc("components/models/EngineAboutModal.tsx");
  assert.ok(aboutModal.includes("<LanguageBadgeList"), "EngineAboutModal must render LanguageBadgeList");

  const engineDialog = readSrc("components/models/EngineDialog.tsx");
  assert.ok(engineDialog.includes("<LanguageBadgeList"), "EngineDialog must render LanguageBadgeList");
  assert.ok(!engineDialog.includes('languages.join(", ")'), "EngineDialog must not render raw comma-joined codes");
});

test("languageSystem maps aliases, multilingual descriptions, and dialects cleanly", () => {
  const langSys = readSrc("lib/languageSystem.ts");
  assert.ok(langSys.includes("export function resolveLanguageDisplay"));
  assert.ok(langSys.includes("export function resolveModelLanguages"));
  assert.ok(langSys.includes("LANGUAGE_DEFAULT_COUNTRY"));
  assert.ok(langSys.includes("MULTILINGUAL_COUNT_PATTERN"));

  const icons = readSrc("components/voices/VoiceIcons.tsx");
  for (const key of ["by", "ge", "mk", "np", "pk", "bd", "hk", "tw", "ae", "cz", "sk", "hr", "si", "th", "my", "id"]) {
    assert.ok(icons.includes(`case "${key}":`), `VoiceIcons must include dedicated SVG flag for ${key}`);
  }
});

test("Popover preserves nested portaled Dropdowns and Dropdown supports fast search for 646 languages", () => {
  const anchored = readSrc("components/ui/anchoredPanel.ts");
  assert.ok(anchored.includes("ignoreSelector?: string"), "useOutsideClick must support ignoreSelector");
  assert.ok(anchored.includes("target.closest(ignoreSelectorRef.current)"), "useOutsideClick must check ignoreSelector");

  const primitives = readSrc("components/ui/primitives.tsx");
  assert.ok(
    primitives.includes("\"[data-anchored-portal='menu']\""),
    "Popover must ignore clicks inside nested portaled dropdown menus",
  );

  const dropdown = readSrc("components/ui/Dropdown.tsx");
  assert.ok(dropdown.includes('data-anchored-portal="menu"'), "Dropdown portal must tag itself for Popover");
  assert.ok(dropdown.includes("z-[130]"), "Dropdown portal must layer above Popover z-[120]");
  assert.ok(dropdown.includes("searchable = false"), "Dropdown must support searchable mode");
  assert.ok(dropdown.includes("handleListScroll"), "Dropdown must progressively load more options on scroll");
  assert.ok(dropdown.includes("SCROLL_LOAD_STEP"), "Dropdown must increment visibleLimit on scroll");

  const langSelect = readSrc("components/voices/LanguageSelect.tsx");
  assert.ok(langSelect.includes("searchable={orderedOptions.length >= 25}"), "LanguageSelect must auto-enable search");
  assert.ok(langSelect.includes("languageSearchText"), "LanguageSelect must index native endonyms");

  const modelsPage = readSrc("pages/ModelsPage.tsx");
  assert.ok(modelsPage.includes("provider?.supported_languages"), "ModelsPage must pass full provider language lists");
  assert.ok(modelsPage.includes('searchPlaceholder="Search 646 languages..."'), "ModelsPage language filter must be searchable");

  assert.ok(
    dropdown.includes('searchable ? "flex flex-col overflow-hidden p-0" : "p-1.5"'),
    "Searchable Dropdown must isolate scrolling to inner options container with no top gap",
  );
  assert.ok(
    dropdown.includes("rounded-concentric border border-[var(--c-border)]"),
    "Dropdown search input must use the app's concentric border radius system",
  );
  const badgeList = readSrc("components/models/LanguageBadgeList.tsx");
  assert.ok(badgeList.includes("allLanguages"), "LanguageBadgeList must support full searchable language lists");
  assert.ok(badgeList.includes("handleScroll"), "LanguageBadgeList must load more languages on scroll");
  assert.ok(badgeList.includes("rounded-concentric"), "LanguageBadgeList popover search must use concentric border radius");

  const icons = readSrc("components/voices/VoiceIcons.tsx");
  assert.ok(icons.includes('case "za":'), "VoiceIcons must include South Africa flag for Afrikaans/Zulu");
  assert.ok(icons.includes("isoBadge"), "VoiceIcons must render monospace ISO code badges for regional ISO 639-3 languages");
});

test("Native endonym and diacritic-insensitive language search matches Türkçe, Deutsch, 日本語, Español, etc.", () => {
  assert.equal(foldSearchText("Türkçe"), "turkce");
  assert.equal(foldSearchText("TÜRKÇE"), "turkce");
  assert.equal(foldSearchText("Español"), "espanol");
  assert.equal(foldSearchText("Français"), "francais");

  assert.ok(nativeLanguageName("tr").includes("Türkçe"));
  assert.ok(matchesLanguageQuery("Türkçe", "tr", "Turkish"));
  assert.ok(matchesLanguageQuery("turkce", "tr", "Turkish"));
  assert.ok(matchesLanguageQuery("TÜRKÇE", "tr", "Turkish"));
  assert.ok(matchesLanguageQuery("Turkish", "tr", "Turkish"));
  assert.ok(matchesLanguageQuery("Deutsch", "de", "German"));
  assert.ok(matchesLanguageQuery("日本語", "ja", "Japanese"));
  assert.ok(matchesLanguageQuery("中文", "zh", "Chinese"));
  assert.ok(matchesLanguageQuery("العربية", "arb", "Standard Arabic"));
  assert.ok(matchesLanguageQuery("espanol", "es", "Spanish"));
  assert.ok(matchesLanguageQuery("Taqbaylit", "kab", "Kabyle", "Taqbaylit"));
  assert.ok(matchesLanguageQuery("Аԥсшәа", "ab", "Abkhazian", "Аԥсшәа"));
  assert.ok(matchesLanguageQuery("Адыгабзэ", "ady", "Adyghe", "Адыгабзэ"));
  assert.equal(matchesLanguageQuery("Türkçe", "fr", "French"), false);
});
