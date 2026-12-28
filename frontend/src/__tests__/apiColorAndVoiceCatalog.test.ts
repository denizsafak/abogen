import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const readSrc = (path: string) => readFileSync(new URL(`../${path}`, import.meta.url), "utf8");

/**
 * Return the inside of the first CSS block whose selector matches the pattern.
 * Brace counting keeps nested blocks (for example `@supports`) from ending the
 * slice too early.
 */
function extractCssBlock(source: string, selector: RegExp): string | null {
  const match = selector.exec(source);
  if (!match) return null;
  const start = source.indexOf("{", match.index);
  if (start === -1) return null;
  let depth = 0;
  for (let index = start; index < source.length; index += 1) {
    const char = source[index];
    if (char === "{") depth += 1;
    else if (char === "}") {
      depth -= 1;
      if (depth === 0) return source.slice(start + 1, index);
    }
  }
  return null;
}

function parseHex(value: string): { r: number; g: number; b: number } | null {
  const match = /#([0-9a-f]{6})\b/i.exec(value.trim());
  if (!match) return null;
  const int = Number.parseInt(match[1], 16);
  return {
    r: (int >> 16) & 0xff,
    g: (int >> 8) & 0xff,
    b: int & 0xff,
  };
}

function relativeLuminance(value: string): number {
  const rgb = parseHex(value);
  assert.ok(rgb, `${value} is a hex colour`);
  const channel = (component: number) => {
    const scaled = component / 255;
    return scaled <= 0.04045
      ? scaled / 12.92
      : ((scaled + 0.055) / 1.055) ** 2.4;
  };
  return (
    0.2126 * channel(rgb!.r) +
    0.7152 * channel(rgb!.g) +
    0.0722 * channel(rgb!.b)
  );
}

function contrastRatio(first: string, second: string): number {
  const a = relativeLuminance(first);
  const b = relativeLuminance(second);
  const lighter = Math.max(a, b);
  const darker = Math.min(a, b);
  return (lighter + 0.05) / (darker + 0.05);
}

/** Slice one named export out of a TSX module by brace counting. */
function extractFunction(source: string, name: string): string {
  const start = source.indexOf(`export function ${name}`);
  assert.notEqual(start, -1, `${name} is exported`);
  const paren = source.indexOf("(", start);
  assert.notEqual(paren, -1, `${name} has a parameter list`);
  let parenDepth = 0;
  let paramsEnd = -1;
  for (let index = paren; index < source.length; index += 1) {
    const char = source[index];
    if (char === "(") parenDepth += 1;
    else if (char === ")") {
      parenDepth -= 1;
      if (parenDepth === 0) {
        paramsEnd = index;
        break;
      }
    }
  }
  assert.notEqual(paramsEnd, -1, `${name} has a closed parameter list`);
  const open = source.indexOf("{", paramsEnd);
  assert.notEqual(open, -1, `${name} has a body`);
  let depth = 0;
  for (let index = open; index < source.length; index += 1) {
    const char = source[index];
    if (char === "{") depth += 1;
    else if (char === "}") {
      depth -= 1;
      if (depth === 0) return source.slice(start, index + 1);
    }
  }
  assert.fail(`could not find the end of ${name}`);
}

test("globals.css defines the API blue tokens for both light and dark themes", () => {
  const css = readSrc("styles/globals.css");

  const light = extractCssBlock(css, /:root\s*\{/);
  const dark =
    extractCssBlock(css, /html\.dark\s*\{/) ??
    extractCssBlock(css, /\[data-theme=["']dark["']\]\s*\{/);

  assert.ok(light, "light `:root` block exists");
  assert.ok(dark, "a dark theme block (`html.dark` or `[data-theme=\"dark\"]`) exists");

  const tokens = ["--c-api", "--c-api-strong", "--c-api-soft"];
  for (const token of tokens) {
    const declaration = new RegExp(`${token.replace(/-/g, "\\-")}\\s*:`);
    assert.match(light!, declaration, `${token} is defined in the light theme`);
    assert.match(dark!, declaration, `${token} is defined in the dark theme`);
  }

  // The base token is neutral monochrome (no blue/green hue) in both themes.
  const lightApi = /--c-api\s*:\s*([^;]+);/.exec(light!);
  const darkApi = /--c-api\s*:\s*([^;]+);/.exec(dark!);
  assert.ok(lightApi && darkApi, "the base API token has a value in both themes");

  for (const [theme, value] of [
    ["light", lightApi![1]],
    ["dark", darkApi![1]],
  ] as const) {
    const rgb = parseHex(value);
    assert.ok(rgb, `${theme} --c-api is a hex colour`);
    assert.ok(
      rgb!.r === rgb!.g && rgb!.g === rgb!.b,
      `${theme} --c-api is neutral monochrome: ${value.trim()}`,
    );
  }
});

test("ApiVoiceBadge uses the blue API token and never an emerald or success green", () => {
  const icons = readSrc("components/voices/VoiceIcons.tsx");
  const badge = extractFunction(icons, "ApiVoiceBadge");

  assert.ok(
    badge.includes("text-[var(--c-api)]"),
    "the badge paints its label with the semantic --c-api token",
  );
  assert.ok(!/emerald/i.test(badge), "the badge never uses an emerald utility");
  assert.ok(!badge.includes("--c-success"), "the badge never uses the success token");
  assert.ok(!/text-green|bg-green/.test(badge), "the badge never uses a green utility");
});

test("API surfaces across the catalog, models and activity pages share the blue token", () => {
  const apiFiles: Array<[string, string]> = [
    ["components/voices/VoiceCatalog.tsx", "catalog provider Cloud icon"],
    ["components/models/ApiProviderModal.tsx", "provider Test & Fetch icon"],
    ["pages/ModelsPage.tsx", "configured cloud provider icon"],
    ["pages/ActivityPage.tsx", "cloud/API activity chip"],
  ];

  for (const [file, label] of apiFiles) {
    const source = readSrc(file);
    assert.ok(source.includes("--c-api"), `${label} uses the --c-api token in ${file}`);
    assert.ok(!/emerald/i.test(source), `${file} contains no emerald utilities`);
  }

  // Activity type chips keep cloud/API work blue rather than success green.
  const activity = readSrc("pages/ActivityPage.tsx");
  assert.ok(
    activity.includes('api: "bg-[var(--c-api-soft)] text-[var(--c-api)]"'),
    "the activity API chip is soft blue",
  );
  assert.ok(
    activity.includes('success: "bg-[var(--c-success-soft)] text-[var(--c-success)]"'),
    "genuine success chips keep their success tone",
  );

  const models = readSrc("pages/ModelsPage.tsx");
  assert.ok(
    models.includes('configured ? "text-[var(--c-api)]" : "text-[var(--c-ink-3)]"'),
    "configured API providers use the API blue",
  );
  assert.ok(
    models.includes("text-[var(--c-success)]"),
    "genuine installed/ready indicators keep the success tone",
  );

  // No API-tinted line may borrow a success or emerald colour.
  for (const [file] of apiFiles) {
    const source = readSrc(file);
    source.split("\n").forEach((line, index) => {
      if (!line.includes("--c-api")) return;
      assert.ok(
        !line.includes("--c-success") && !/emerald|text-green|bg-green/.test(line),
        `${file}:${index + 1} is an API line but uses a success/green colour`,
      );
    });
  }

  const providerModal = readSrc("components/models/ApiProviderModal.tsx");
  const successResultStart = providerModal.indexOf("testResult.ok");
  assert.notEqual(successResultStart, -1, "the provider test result block exists");
  assert.ok(
    providerModal.slice(successResultStart).includes("--c-success"),
    "the provider connectivity result keeps a success indicator",
  );

  const catalog = readSrc("components/voices/VoiceCatalog.tsx");
  assert.ok(catalog.includes("<ApiVoiceBadge />"), "the catalog header renders the shared badge");
});

test("VoiceCatalog no longer has Local voices and API voices section title rows", () => {
  const catalog = readSrc("components/voices/VoiceCatalog.tsx");

  assert.ok(
    !catalog.includes("Local voices"),
    "the old Local voices section title was removed",
  );
  assert.ok(
    !catalog.includes("API voices"),
    "the old API voices section title was removed",
  );
  assert.ok(
    catalog.includes("Collapsible Provider Sections on Unified Surface Card"),
    "provider groups still render on the single unified surface",
  );
});

test("globals.css defines the local green tokens for both light and dark themes", () => {
  const css = readSrc("styles/globals.css");

  const light = extractCssBlock(css, /:root\s*\{/);
  const dark =
    extractCssBlock(css, /html\.dark\s*\{/) ??
    extractCssBlock(css, /\[data-theme=["']dark["']\]\s*\{/);

  assert.ok(light, "light `:root` block exists");
  assert.ok(dark, "a dark theme block exists");

  for (const token of ["--c-local", "--c-local-soft"]) {
    const declaration = new RegExp(`${token.replace(/-/g, "\\-")}\\s*:`);
    assert.match(light!, declaration, `${token} is defined in the light theme`);
    assert.match(dark!, declaration, `${token} is defined in the dark theme`);
  }

  const lightLocal = /--c-local\s*:\s*([^;]+);/.exec(light!);
  const darkLocal = /--c-local\s*:\s*([^;]+);/.exec(dark!);
  assert.ok(lightLocal && darkLocal, "the base local token has a value in both themes");

  for (const [theme, value] of [
    ["light", lightLocal![1]],
    ["dark", darkLocal![1]],
  ] as const) {
    const rgb = parseHex(value);
    assert.ok(rgb, `${theme} --c-local is a hex colour`);
    assert.ok(
      rgb!.g > rgb!.r && rgb!.g > rgb!.b,
      `${theme} --c-local is green (green channel dominates): ${value.trim()}`,
    );
  }

  const lightSurface = /--c-surface\s*:\s*([^;]+);/.exec(light!);
  const darkSurface = /--c-surface\s*:\s*([^;]+);/.exec(dark!);
  assert.ok(lightSurface && darkSurface, "both themes define a surface colour");
  assert.ok(
    contrastRatio(lightLocal![1], lightSurface![1]) >= 3,
    "light --c-local keeps at least 3:1 contrast on its surface",
  );
  assert.ok(
    contrastRatio(darkLocal![1], darkSurface![1]) >= 3,
    "dark --c-local keeps at least 3:1 contrast on its surface",
  );

  // The local identity token is green, never the API blue or a status token.
  assert.ok(!lightLocal![1].includes("1d4ed8"), "light --c-local is not the API blue");
  assert.ok(!darkLocal![1].includes("60a5fa"), "dark --c-local is not the API blue");
});

test("local engine, model and voice icons use the local token while API icons stay blue", () => {
  const models = readSrc("pages/ModelsPage.tsx");
  const audioIcon = models.indexOf("<AudioLines");
  assert.notEqual(audioIcon, -1, "the Models page renders the local engine icon");
  // Installed engines keep the local token; engines with nothing installed use
  // the same neutral tone as unconfigured API providers.
  const audioIconBlock = models.slice(Math.max(0, audioIcon - 400), audioIcon);
  assert.ok(
    audioIconBlock.includes("engine.installed_count > 0 || engine.ready_count > 0"),
    "the local engine icon is toned by install state",
  );
  assert.ok(
    audioIconBlock.includes('"text-[var(--c-local)]"') &&
      audioIconBlock.includes('"text-[var(--c-ink-3)]"'),
    "installed engines use the local token while non-installed engines stay neutral",
  );
  assert.ok(
    models.includes("text-[var(--c-success)]"),
    "genuine ready and installed checks keep the success tone",
  );

  const catalog = readSrc("components/voices/VoiceCatalog.tsx");
  assert.ok(
    catalog.includes('<Cpu className="h-3.5 w-3.5 text-[var(--c-local)]" />'),
    "the local provider Cpu icon paints with the local token",
  );
  assert.ok(
    catalog.includes('<Cloud className="h-3.5 w-3.5 text-[var(--c-api)]" />'),
    "the API provider Cloud icon keeps the API token",
  );

  const activity = readSrc("pages/ActivityPage.tsx");
  assert.ok(
    activity.includes('local: "bg-[var(--c-local-soft)] text-[var(--c-local)]"'),
    "the activity chip tones include a local tone",
  );
  for (const kind of ["voice_preview", "voice_clone", "voice_design"]) {
    const start = activity.indexOf(`case "${kind}"`);
    assert.notEqual(start, -1, `${kind} has an activity visual mapping`);
    const nextCase = activity.indexOf("case ", start + 1);
    const block = activity.slice(start, nextCase === -1 ? undefined : nextCase);
    assert.ok(
      block.includes("CHIP_TONES.local"),
      `${kind} uses the local tone for its local engine/voice work`,
    );
  }
  const runtimeBlock = activity.slice(
    activity.indexOf('case "runtime_install"'),
    activity.indexOf('case "voice_clone"'),
  );
  assert.ok(
    runtimeBlock.includes('case "runtime_repair"') &&
      runtimeBlock.includes("CHIP_TONES.local"),
    "local runtime install and repair actions use the local tone",
  );
  assert.ok(
    activity.includes('success: "bg-[var(--c-success-soft)] text-[var(--c-success)]"'),
    "genuine success chips keep their success tone",
  );
  assert.ok(
    activity.includes('if (state === "completed") return "bg-[var(--c-success)]";'),
    "the completed status dot keeps the success token",
  );
});

test("pop-up footers render through the Modal footer prop with full-width dividers", () => {
  const provider = readSrc("components/models/DynamicModelConfigModal.tsx");
  assert.ok(provider.includes("footer={footer}"), "DynamicModelConfigModal passes its footer to Modal");
  assert.ok(
    !provider.includes('<div className="border-t border-[var(--c-border)] pt-3">'),
    "DynamicModelConfigModal no longer wraps the footer in a padded body divider",
  );
  assert.ok(
    provider.includes("groupModelOptions") && provider.includes("validateConfigValues"),
    "DynamicModelConfigModal renders grouped schema controls and validates values",
  );

  const license = readSrc("components/voices/EngineLicenseAcceptanceModal.tsx");
  const modalStart = license.indexOf("<Modal");
  const footerStart = license.indexOf("footer={", modalStart);
  const bodyStart = license.indexOf('<div className="space-y-4 text-sm', footerStart);
  assert.ok(modalStart !== -1 && footerStart > modalStart, "the license modal passes a footer prop");
  assert.ok(bodyStart > footerStart, "the license modal body follows the footer prop");

  const newPage = readSrc("pages/NewAudiobookPage.tsx");
  const speakersModal = readSrc("components/studio/BookSpeakersModal.tsx");
  assert.ok(newPage.includes("<BookSpeakersModal"), "NewAudiobookPage renders BookSpeakersModal");
  assert.ok(
    speakersModal.includes("footer={\n        <ModalFooter>"),
    "the Speakers and Pronunciations modal passes ModalFooter through the footer prop",
  );
});

test("SettingsField keeps the trailing separator on the last visible row", () => {
  const field = readSrc("components/settings/SettingsField.tsx");

  assert.ok(
    field.includes("export function SettingsGroup"),
    "the shared SettingsGroup container is exported for pop-up bodies",
  );
  assert.ok(
    field.includes('data-setting-visible={dependencyVisible ? "true" : "false"}'),
    "every field marks its resolved visibility for the trailing rule",
  );
  assert.ok(
    field.includes("[&:not(:has(~[data-setting-visible=true]))>div>div]:border-b-0"),
    "the last visible row drops its bottom border even when hidden children follow",
  );
});

test("DESIGN.md documents the local icon token next to the API tokens", () => {
  const design = readFileSync(new URL("../../../DESIGN.md", import.meta.url), "utf8");

  const row = /`--c-local`\s*\|\s*`#15803d`\s*\|\s*`#4ade80`\s*\|([^\n]+)/.exec(design);
  assert.ok(row, "DESIGN.md lists --c-local with its light and dark values");
  assert.match(
    row![1],
    /local engine, model and voice icons only/i,
    "the local token role is limited to local icons",
  );
  assert.match(row![1], /never text/i, "the local token is never used for text");
  assert.match(
    row![1],
    /distinct from `--c-success`/i,
    "the local token is explicitly distinct from success checkmarks",
  );
  assert.match(row![1], /3:1/i, "the local token records its minimum contrast");
});

