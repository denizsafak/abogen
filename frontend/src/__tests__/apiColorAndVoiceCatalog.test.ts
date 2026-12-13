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

  // The base token is blue, not emerald/green, in both themes.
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
      rgb!.b > rgb!.r && rgb!.b > rgb!.g,
      `${theme} --c-api is blue (blue channel dominates): ${value.trim()}`,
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
