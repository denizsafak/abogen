import assert from "node:assert/strict";
import fs from "node:fs";
import { register } from "node:module";
import path from "node:path";
import test from "node:test";

// The shared fallback helper imports local modules without extensions; the
// tests run without a bundler, so map them to their .ts files the same way the
// other behavioural suites do.
register(
  "data:text/javascript," +
    encodeURIComponent(`
export async function resolve(specifier, context, next) {
  if (specifier.startsWith(".") && !/\\.[a-z0-9]+$/i.test(specifier)) {
    try {
      return await next(specifier + ".ts", context);
    } catch {
      // Fall through to the default resolution.
    }
  }
  return next(specifier, context);
}
`),
);

const { extractGpuFallback, confirmCpuFallback } = await import(
  "../components/voices/gpuFallback.ts"
);
const { apiFetch, ApiError } = await import("../api/http.ts");

const FRONTEND_ROOT = path.join(import.meta.dirname, "..");
const readSrc = (relative: string): string =>
  fs.readFileSync(path.join(FRONTEND_ROOT, relative), "utf8");

const STRUCTURED = {
  code: "gpu_fallback_required",
  message: "The GPU could not run this preview.",
  gpu_error: "CUDA error: initialization failed",
  estimated_cpu_seconds: 42,
};

test("apiFetch keeps a structured error payload as ApiError.detail", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async () =>
    new Response(JSON.stringify({ detail: "GPU fallback required", error: STRUCTURED }), {
      status: 409,
      headers: { "Content-Type": "application/json" },
    });
  try {
    await assert.rejects(
      () => apiFetch("/api/voices/designed/takes", { method: "POST" }),
      (err: unknown) => {
        assert.ok(err instanceof ApiError, "the failure is an ApiError");
        assert.equal(err.status, 409);
        assert.equal(
          err.message,
          "The GPU could not run this preview.",
          "the structured message wins over the generic detail",
        );
        const detail = err.detail as Record<string, unknown>;
        assert.equal(detail.code, "gpu_fallback_required", "the code survives");
        assert.equal(detail.gpu_error, STRUCTURED.gpu_error, "the engine text survives");
        return true;
      },
    );
  } finally {
    globalThis.fetch = original;
  }
});

test("extractGpuFallback reads the API error contract", () => {
  const info = extractGpuFallback(
    new ApiError(409, "GPU fallback required", STRUCTURED),
  );
  assert.ok(info, "a structured API failure is recognized");
  assert.equal(info.message, STRUCTURED.message);
  assert.equal(info.gpuError, STRUCTURED.gpu_error);
  assert.equal(info.estimatedCpuSeconds, 42);

  const fromAction = extractGpuFallback(
    new ApiError(409, "Fallback", {
      code: "gpu_fallback_required",
      message: "Try the CPU",
      action: { estimated_cpu_seconds: 7 },
    }),
  );
  assert.equal(fromAction?.estimatedCpuSeconds, 7, "the action estimate is read too");
  assert.equal(fromAction?.gpuError, null, "no gpu_error means no engine text");
});

test("extractGpuFallback reads the preview player structured error", () => {
  const info = extractGpuFallback({
    status: 409,
    code: "gpu_fallback_required",
    message: "Preview needs the CPU",
    action: null,
    estimatedCpuSeconds: 12,
    variantIds: [],
    engineId: "voxcpm",
    gpuError: "CUDA out of memory",
    key: "voxcpm:af_heart",
    params: { text: "Hi", voice: "af_heart" },
  });
  assert.ok(info, "the inline player failure is recognized");
  assert.equal(info.message, "Preview needs the CPU");
  assert.equal(info.gpuError, "CUDA out of memory");
  assert.equal(info.estimatedCpuSeconds, 12);
});

test("extractGpuFallback ignores anything else", () => {
  assert.equal(extractGpuFallback(new Error("boom")), null, "plain errors are ignored");
  assert.equal(extractGpuFallback(null), null, "null is ignored");
  assert.equal(
    extractGpuFallback(new ApiError(500, "boom", { code: "out_of_memory" })),
    null,
    "other API codes are ignored",
  );
  assert.equal(
    extractGpuFallback(new ApiError(409, "boom", "not an object")),
    null,
    "a string detail is ignored",
  );
});

test("confirmCpuFallback asks the one shared question", async () => {
  const calls: Array<Record<string, unknown>> = [];
  const confirm = async (options: Record<string, unknown>) => {
    calls.push(options);
    return true;
  };

  const ok = await confirmCpuFallback(confirm as never, {
    message: "Preview needs the CPU",
    gpuError: "CUDA out of memory",
    estimatedCpuSeconds: 12.4,
  });
  assert.equal(ok, true, "the confirmation result is passed through");
  assert.equal(calls.length, 1, "exactly one dialog opens");
  assert.equal(calls[0].title, "Run this preview on the CPU?");
  assert.equal(calls[0].confirmLabel, "Run on CPU");
  assert.equal(calls[0].cancelLabel, "Not now");
  const description = String(calls[0].description);
  assert.ok(description.includes("CUDA out of memory"), "the engine text is the reason");
  assert.ok(
    description.includes("Switching to CPU will take about 12s."),
    "the estimate is rounded into the copy",
  );
  assert.ok(description.endsWith("Run on CPU?"), "the question closes the description");

  await confirmCpuFallback(confirm as never, {
    message: "Preview needs the CPU",
    gpuError: null,
    estimatedCpuSeconds: null,
  });
  const fallbackDescription = String(calls[1].description);
  assert.ok(
    fallbackDescription.includes("Switching to CPU may be slower."),
    "no estimate falls back to the calm copy",
  );
  assert.ok(
    fallbackDescription.includes("Preview needs the CPU"),
    "the message is the reason when no engine text exists",
  );
});

test("every preview surface shares the one CPU fallback dialog", () => {
  for (const file of [
    "components/voices/VoiceCatalog.tsx",
    "components/voices/ModelVoiceClonerModal.tsx",
    "components/voices/ModelVoiceDesignerModal.tsx",
    "components/studio/BookSettingsPanel.tsx",
  ]) {
    const source = readSrc(file);
    assert.ok(
      source.includes("confirmCpuFallback"),
      `${file} confirms the CPU retry through the shared helper`,
    );
    assert.ok(
      source.includes("extractGpuFallback"),
      `${file} recognizes the failure through the shared helper`,
    );
    assert.equal(
      source.includes('title: "Run this preview on the CPU?"'),
      false,
      `${file} does not re-implement the dialog copy`,
    );
  }
});
