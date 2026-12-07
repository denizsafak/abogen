import { Monitor, Moon, RotateCcw, Sun } from "lucide-react";
import type { SettingSchemaItem } from "../../api/types";
import { useTheme, type ThemeMode } from "../../lib/theme";
import { FolderPicker } from "../FolderPicker";
import { Badge, Button, Input, Select, Switch, Textarea, cn } from "../ui";
import { LanguageSelect } from "../voices/LanguageSelect";
import { LanguageFlagIcon } from "../voices/VoiceIcons";

const SEGMENTED_KEYS = new Set([
  "theme",
  "chunk_level",
  "subtitle_speed_method",
  "normalization_apostrophe_mode",
  "normalization_numbers_year_style",
]);

function ThemeSegmentedControl({
  value,
  onChange,
}: {
  value: string;
  onChange: (next: string) => void;
}) {
  const { setTheme } = useTheme();
  const choices: { id: ThemeMode; label: string; Icon: typeof Monitor }[] = [
    { id: "system", label: "System", Icon: Monitor },
    { id: "dark", label: "Dark", Icon: Moon },
    { id: "light", label: "Light", Icon: Sun },
  ];

  return (
    <div
      role="radiogroup"
      aria-label="Appearance theme"
      className="inline-flex w-full rounded-xl border border-[var(--c-border)] bg-[var(--c-canvas)] p-1 gap-1"
    >
      {choices.map(({ id, label, Icon }) => {
        const active = value === id;
        return (
          <button
            key={id}
            type="button"
            role="radio"
            aria-checked={active}
            onClick={() => {
              onChange(id);
              setTheme(id);
            }}
            className={cn(
              "flex flex-1 items-center justify-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition cursor-pointer",
              active
                ? "bg-[var(--c-elevated)] text-[var(--c-ink)] ring-1 ring-[var(--c-border-strong)]"
                : "text-[var(--c-ink-3)] hover:text-[var(--c-ink)]",
            )}
          >
            <Icon className="h-3.5 w-3.5" />
            <span>{label}</span>
          </button>
        );
      })}
    </div>
  );
}

const DEFAULT_LANGUAGE_OPTIONS = [
  { code: "en-US", label: "English (US)" },
  { code: "en-GB", label: "English (UK)" },
  { code: "es", label: "Spanish" },
  { code: "fr", label: "French" },
  { code: "de", label: "German" },
  { code: "hi", label: "Hindi" },
  { code: "it", label: "Italian" },
  { code: "ja", label: "Japanese" },
  { code: "pt-BR", label: "Portuguese (BR)" },
  { code: "zh", label: "Chinese" },
];

interface NumericSliderSpec {
  min: number;
  max: number;
  step: number;
  unit: string;
  presets?: number[];
}

const NUMERIC_SLIDERS: Record<string, NumericSliderSpec> = {
  speed: { min: 0.5, max: 3.0, step: 0.05, unit: "x", presets: [0.85, 1.0, 1.15, 1.25] },
  supertonic_speed: { min: 0.7, max: 2.0, step: 0.05, unit: "x", presets: [0.9, 1.0, 1.15] },
  supertonic_total_steps: { min: 2, max: 15, step: 1, unit: " steps", presets: [4, 5, 8, 12] },
  silence_between_chapters: { min: 0.0, max: 6.0, step: 0.25, unit: "s", presets: [0.5, 1.5, 2.0, 3.0] },
  chapter_intro_delay: { min: 0.0, max: 4.0, step: 0.25, unit: "s", presets: [0.0, 0.5, 1.0, 1.5] },
  max_subtitle_words: { min: 5, max: 150, step: 5, unit: " words", presets: [15, 30, 50, 80] },
  speaker_analysis_threshold: { min: 1, max: 20, step: 1, unit: " lines", presets: [2, 3, 5, 10] },
  llm_timeout: { min: 5, max: 120, step: 5, unit: "s", presets: [15, 30, 60] },
  log_window_max_lines: { min: 200, max: 10000, step: 200, unit: " lines", presets: [500, 2000, 5000] },
};

export interface SettingsFieldProps {
  item: SettingSchemaItem;
  value: unknown;
  onChange: (value: unknown) => void;
  categoryLabel?: string;
  speakerPresetNames?: string[];
  llmModelChoices?: { id: string; label?: string }[];
}

/**
 * Modern visual setting field renderer. Replaces raw text and number boxes
 * with switches, segmented controls, labeled dropdowns, sliders with presets,
 * language chips, and folder pickers.
 */
export function SettingsField({
  item,
  value,
  onChange,
  categoryLabel,
  speakerPresetNames = [],
  llmModelChoices = [],
}: SettingsFieldProps) {
  const title = item.label || item.description || item.key;
  const help =
    item.help_text ||
    (item.label && item.description !== item.label ? item.description : "");

  const renderControl = () => {
    // 1. Boolean -> Switch
    if (item.widget === "toggle" || item.type === "bool") {
      return (
        <div className="flex justify-start sm:justify-end">
          <Switch checked={Boolean(value)} onChange={(v) => onChange(v)} label={title} />
        </div>
      );
    }

    // 2. Folder picker
    if (item.widget === "folder" || item.key === "default_output_folder") {
      return (
        <FolderPicker
          value={String(value ?? "")}
          onChange={(p) => onChange(p)}
          placeholder="No custom folder selected"
          allowClear
        />
      );
    }

    // 3. Default speaker preset selector (dropdown instead of raw text)
    if (item.key === "default_speaker") {
      const current = String(value ?? "");
      return (
        <Select
          value={current}
          onChange={(e) => onChange(e.target.value)}
          aria-label={title}
        >
          <option value="">None (Use default narrator)</option>
          {speakerPresetNames.map((name) => (
            <option key={name} value={`speaker:${name}`}>
              {name}
            </option>
          ))}
          {current && !speakerPresetNames.some((n) => `speaker:${n}` === current) && (
            <option value={current}>{current}</option>
          )}
        </Select>
      );
    }

    // 3b. Default language dropdown with flag icons
    if (item.key === "default_language") {
      return (
        <LanguageSelect
          value={String(value ?? item.default ?? "en-US")}
          onChange={(val) => onChange(val)}
          options={DEFAULT_LANGUAGE_OPTIONS}
          ariaLabel={title}
        />
      );
    }

    // 4. Random cast languages -> Multi-select chips
    if (item.key === "speaker_random_languages") {
      const selected = new Set(Array.isArray(value) ? value.map(String) : []);
      return (
        <div className="flex flex-wrap gap-1.5">
          {[
            { code: "a", label: "English (US)" },
            { code: "b", label: "English (UK)" },
            { code: "e", label: "Spanish" },
            { code: "f", label: "French" },
            { code: "h", label: "Hindi" },
            { code: "i", label: "Italian" },
            { code: "j", label: "Japanese" },
            { code: "p", label: "Portuguese" },
            { code: "z", label: "Chinese" },
          ].map((lang) => {
            const active = selected.has(lang.code);
            return (
              <button
                key={lang.code}
                type="button"
                onClick={() => {
                  const next = new Set(selected);
                  if (active) next.delete(lang.code);
                  else next.add(lang.code);
                  onChange(Array.from(next));
                }}
                className={cn(
                  "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-medium transition-colors cursor-pointer",
                  active
                    ? "border-[var(--c-accent)] bg-[var(--c-accent-soft)] text-[var(--c-accent)]"
                    : "border-[var(--c-border)] text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
                )}
              >
                <LanguageFlagIcon code={lang.code} label={lang.label} />
                {lang.label}
              </button>
            );
          })}
        </div>
      );
    }

    // 4.5. Icon segmented control for Appearance / Theme
    if (item.key === "theme") {
      return <ThemeSegmentedControl value={String(value ?? item.default ?? "system")} onChange={(v) => onChange(v)} />;
    }

    // 5. Segmented control for compact 2-3 choice enums
    const optionKeys = item.valid_values ?? (item.option_labels ? Object.keys(item.option_labels) : null);
    if (SEGMENTED_KEYS.has(item.key) && optionKeys && optionKeys.length <= 3) {
      const current = String(value ?? item.default ?? optionKeys[0]);
      return (
        <div className="inline-flex w-full rounded-xl border border-[var(--c-border)] bg-[var(--c-elevated)]/65 p-0.5">
          {optionKeys.map((opt) => (
            <button
              key={opt}
              type="button"
              onClick={() => onChange(opt)}
              className={cn(
                "flex-1 rounded-lg px-2.5 py-1.5 text-[11.5px] font-medium transition-colors cursor-pointer",
                current === opt
                  ? "bg-[var(--c-surface)] text-[var(--c-ink)] shadow-xs"
                  : "text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
              )}
            >
              {item.option_labels?.[opt]?.split("(")[0]?.trim() ?? opt}
            </button>
          ))}
        </div>
      );
    }

    // 6. Select dropdown
    if ((item.widget === "select" || item.valid_values) && optionKeys) {
      return (
        <Select
          value={String(value ?? item.default ?? "")}
          onChange={(e) => onChange(e.target.value)}
          aria-label={title}
        >
          {optionKeys.map((v) => (
            <option key={v} value={v}>
              {item.option_labels?.[v] ?? v}
            </option>
          ))}
        </Select>
      );
    }

    // 7. Fixed WebUI port control with reset-to-8808
    if (item.key === "web_port") {
      const numVal = Number(value ?? item.default ?? 8808);
      return (
        <div className="flex items-center gap-2">
          <Input
            type="number"
            min={1024}
            max={65535}
            step={1}
            value={String(numVal)}
            onChange={(e) => onChange(parseInt(e.target.value || "8808", 10))}
            aria-label={title}
            className="font-mono text-xs"
          />
          {numVal !== 8808 && (
            <Button
              size="sm"
              variant="ghost"
              onClick={() => onChange(8808)}
              title="Reset port to 8808"
            >
              <RotateCcw className="h-3.5 w-3.5" />
            </Button>
          )}
        </div>
      );
    }

    // 8. Sliders + presets for numeric fields
    const sliderSpec = NUMERIC_SLIDERS[item.key];
    if (item.widget === "slider" || sliderSpec) {
      const spec: NumericSliderSpec = sliderSpec ?? {
        min: item.min_value ?? 0,
        max: item.max_value ?? 100,
        step: item.type === "int" ? 1 : 0.1,
        unit: "",
      };
      const numVal = Number(value ?? item.default ?? spec.min);
      const formatted = item.type === "int" ? String(Math.round(numVal)) : numVal.toFixed(2).replace(/\.00$/, ".0");

      return (
        <div className="space-y-1.5">
          <div className="flex items-center gap-2.5">
            <input
              type="range"
              min={spec.min}
              max={spec.max}
              step={spec.step}
              value={numVal}
              onChange={(e) =>
                onChange(item.type === "int" ? parseInt(e.target.value, 10) : Number(e.target.value))
              }
              aria-label={title}
              className="flex-1 accent-[var(--c-accent)]"
            />
            <span className="min-w-16 text-right font-mono text-xs text-[var(--c-ink)]">
              {formatted}
              {spec.unit}
            </span>
          </div>
          {spec.presets && (
            <div className="flex gap-1">
              {spec.presets.map((p) => (
                <button
                  key={p}
                  type="button"
                  onClick={() => onChange(p)}
                  className={cn(
                    "flex-1 rounded-lg py-0.5 font-mono text-[10.5px] transition-colors cursor-pointer",
                    Math.abs(numVal - p) < 0.01
                      ? "bg-[var(--c-accent)] text-white"
                      : "bg-[var(--c-elevated)] text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
                  )}
                >
                  {p}
                  {spec.unit === "x" || spec.unit === "s" ? spec.unit : ""}
                </button>
              ))}
            </div>
          )}
        </div>
      );
    }

    // 9. LLM model helper dropdown if fetched models exist
    if (item.key === "llm_model" && llmModelChoices.length > 0) {
      return (
        <Select
          value={String(value ?? "")}
          onChange={(e) => onChange(e.target.value)}
          aria-label={title}
        >
          <option value="">Select fetched model...</option>
          {llmModelChoices.map((m) => (
            <option key={m.id} value={m.id}>
              {m.label || m.id}
            </option>
          ))}
        </Select>
      );
    }

    // 10. Textarea
    if (item.widget === "textarea") {
      return (
        <Textarea
          rows={3}
          value={String(value ?? "")}
          onChange={(e) => onChange(e.target.value)}
          aria-label={title}
          className="text-xs"
        />
      );
    }

    // 11. Freeform text / secret
    return (
      <Input
        type={item.widget === "secret" ? "password" : "text"}
        value={String(value ?? "")}
        aria-label={title}
        onChange={(e) => onChange(e.target.value)}
      />
    );
  };

  return (
    <div className="flex flex-col gap-3 border-b border-[var(--c-border)] py-4 last:border-b-0 sm:flex-row sm:items-start sm:justify-between">
      <div className="min-w-0 flex-1 sm:pr-6">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-[13.5px] font-medium text-[var(--c-ink)]">{title}</span>
          {categoryLabel && <Badge>{categoryLabel}</Badge>}
        </div>
        {help && (
          <p className="mt-1 max-w-xl text-xs leading-relaxed text-[var(--c-ink-2)]">{help}</p>
        )}
      </div>

      <div className="shrink-0 sm:w-72 sm:pt-0.5">{renderControl()}</div>
    </div>
  );
}
