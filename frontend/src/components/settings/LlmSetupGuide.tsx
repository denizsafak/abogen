import { Loader2, Sparkles } from "lucide-react";
import { Button, CopyButton, Textarea, ToggleChip } from "../ui";
import { useSettings } from "../../lib/settings";
import { useToast } from "../../lib/toast";

/**
 * Guided setup for the optional LLM cleanup feature.
 *
 * One place explains what the feature does, that the book text leaves the
 * machine when a hosted server is used, and what it costs, then offers the
 * common OpenAI-compatible endpoints (local ones first) and fetches the model
 * list only when the user asks. The model, key and prompt stay regular
 * settings fields above; this panel only fills the endpoint and tests it.
 */
export interface LlmSetupGuideProps {
  baseUrl: string;
  status?: { state: string; label: string; message: string } | null;
  fetching: boolean;
  testing: boolean;
  onFetch: () => void;
  sample: string;
  onSampleChange: (value: string) => void;
  onTest: () => void;
  testDisabled: boolean;
  output: string | null;
}

const LLM_PRESETS: { label: string; url: string; local: boolean; note: string }[] = [
  {
    label: "Ollama",
    url: "http://localhost:11434/v1",
    local: true,
    note: "Runs on this computer; text never leaves your network.",
  },
  {
    label: "LM Studio",
    url: "http://localhost:1234/v1",
    local: true,
    note: "Runs on this computer; text never leaves your network.",
  },
  {
    label: "OpenAI",
    url: "https://api.openai.com/v1",
    local: false,
    note: "Hosted: book text is sent to OpenAI and billed per token.",
  },
  {
    label: "OpenRouter",
    url: "https://openrouter.ai/api/v1",
    local: false,
    note: "Hosted: book text is sent to the chosen model provider.",
  },
  {
    label: "Groq",
    url: "https://api.groq.com/openai/v1",
    local: false,
    note: "Hosted: book text is sent to Groq and billed per token.",
  },
];

const GENERIC_PRESET_NOTE =
  "Local presets keep book text on this computer. Hosted presets send book text to the provider and may charge per token.";

export function LlmSetupGuide({
  baseUrl,
  status,
  fetching,
  testing,
  onFetch,
  sample,
  onSampleChange,
  onTest,
  testDisabled,
  output,
}: LlmSetupGuideProps) {
  const { setValue } = useSettings();
  const { success } = useToast();

  const choosePreset = async (label: string, url: string) => {
    await setValue("llm_base_url", url, { notify: false });
    success(`${label} endpoint filled in. Add a model, then fetch the model list.`);
  };

  const activePreset = LLM_PRESETS.find((preset) => preset.url === baseUrl);

  return (
    <div className="space-y-3 border-t border-[var(--c-border)] pt-4">
      <div>
        <h3 className="text-xs font-semibold text-[var(--c-ink)]">AI Cleanup setup</h3>
        <p className="mt-1 text-[11px] leading-relaxed text-[var(--c-ink-2)]">
          Optional: the LLM fixes punctuation and spacing before speech. Local
          servers keep the text on this computer. Hosted servers receive the
          book text you convert, so treat them like any external service; usage
          is billed by that provider.
        </p>
      </div>

      <div className="space-y-1.5">
        <div className="flex flex-wrap gap-1.5">
          {LLM_PRESETS.map((preset) => (
            <ToggleChip
              key={preset.label}
              active={baseUrl === preset.url}
              title={preset.note}
              ariaLabel={`${preset.label}${preset.local ? " local" : " hosted"} endpoint`}
              className="min-h-11 sm:min-h-0"
              onClick={() => void choosePreset(preset.label, preset.url)}
            >
              {preset.label}
              {preset.local ? " (local)" : ""}
            </ToggleChip>
          ))}
        </div>
        <p
          className="text-[11px] leading-relaxed text-[var(--c-ink-2)]"
          aria-live="polite"
        >
          {activePreset ? activePreset.note : GENERIC_PRESET_NOTE}
        </p>
      </div>

      <div className="rounded-md border border-[var(--c-border)] bg-[var(--c-elevated)]/60 px-3.5 py-2.5 text-xs" role="status">
        <span className="font-medium text-[var(--c-ink)]">
          {status?.label ?? "Checking..."}
        </span>
        {status?.message ? ` - ${status.message}` : ""}
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <Button
          size="sm"
          variant="secondary"
          disabled={!baseUrl || fetching}
          onClick={onFetch}
        >
          {fetching ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" />
          ) : (
            <Sparkles className="h-3.5 w-3.5" />
          )}
          {fetching ? "Fetching..." : "Fetch available models"}
        </Button>
        {!baseUrl && (
          <span className="text-[11px] text-[var(--c-ink-3)]">
            Set the base URL above first.
          </span>
        )}
      </div>

      <div className="space-y-1.5">
        <label
          htmlFor="llm-test-sample"
          className="block text-[11px] font-medium text-[var(--c-ink-2)]"
        >
          Test text
        </label>
        <Textarea
          id="llm-test-sample"
          rows={2}
          value={sample}
          onChange={(event) => onSampleChange(event.target.value)}
        />
      </div>

      <Button
        size="sm"
        disabled={testDisabled || testing}
        aria-busy={testing || undefined}
        onClick={onTest}
      >
        {testing ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" />
        ) : null}
        {testing ? "Testing..." : "Test AI cleanup"}
      </Button>

      {output !== null && (
        <div className="space-y-1.5">
          <div className="flex items-center justify-between gap-2">
            <span className="text-[11px] font-semibold text-[var(--c-ink)]">
              Cleaned output
            </span>
            <CopyButton
              text={output}
              label="Copy cleaned AI output"
              title="Copy cleaned output"
            />
          </div>
          <div
            role="status"
            aria-label="Cleaned AI output"
            className="whitespace-pre-wrap rounded-md border border-[var(--c-border)] bg-[var(--c-elevated)]/60 p-3 font-mono text-xs text-[var(--c-ink)]"
          >
            {output}
          </div>
        </div>
      )}
    </div>
  );
}
