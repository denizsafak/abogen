import { useState, type ReactNode } from "react";
import { Monitor, Moon, Sun } from "lucide-react";
import type { SettingSchemaItem } from "../../api/types";
import { isModifiedFromDefault, useSettings } from "../../lib/settings";
import {
  getSettingOptions,
  isSettingVisible,
  parseTextSettingValue,
  settingValuesEqual,
} from "../../lib/settingsCore";
import { FolderPicker } from "../FolderPicker";
import {
  Badge,
  RestoreDefaultButton,
  SegmentedControl,
  Select,
  Switch,
  ToggleChip,
  cn,
} from "../ui";
import { LanguageSelect } from "../voices/LanguageSelect";
import { LanguageFlagIcon } from "../voices/VoiceIcons";
import { CommitSlider } from "./CommitSlider";
import { DeferredValueInput } from "./DeferredValueInput";

const SEGMENTED_KEYS = new Set([
  "theme",
  "chunk_level",
  "subtitle_speed_method",
  "normalization_apostrophe_mode",
  "normalization_numbers_year_style",
]);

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

/** Presentation specs for slider-backed numeric settings (the persisted
 *  range itself comes from the schema; these add units and presets). */
const NUMERIC_SLIDERS: Record<string, NumericSliderSpec> = {
  speed: { min: 0.5, max: 3.0, step: 0.05, unit: "x", presets: [0.85, 1.0, 1.15, 1.25] },
  supertonic_speed: { min: 0.7, max: 2.0, step: 0.05, unit: "x", presets: [0.9, 1.0, 1.15] },
  supertonic_total_steps: { min: 2, max: 15, step: 1, unit: " steps", presets: [4, 5, 8, 12] },
  silence_between_chapters: { min: 0.0, max: 10.0, step: 0.25, unit: "s", presets: [0.5, 1.5, 2.0, 3.0] },
  chapter_intro_delay: { min: 0.0, max: 4.0, step: 0.25, unit: "s", presets: [0.0, 0.5, 1.0, 1.5] },
  max_subtitle_words: { min: 1, max: 500, step: 5, unit: " words", presets: [15, 30, 50, 80] },
  speaker_analysis_threshold: { min: 1, max: 25, step: 1, unit: " lines", presets: [2, 3, 5, 10] },
  llm_timeout: { min: 1, max: 120, step: 5, unit: "s", presets: [15, 30, 60] },
  log_window_max_lines: { min: 100, max: 10000, step: 200, unit: " lines", presets: [500, 2000, 5000] },
};

/**
 * The one settings group title: a semibold heading at setting-title
 * weight with a hairline rule filling the rest of the row, so groups
 * read as clear sections that separate cleanly from the fields under
 * them. Used by the Settings page category groups and the New page
 * book-settings groups alike - never hand-roll group titles per page.
 */
export function SettingsGroupHeading({ children }: { children: ReactNode }) {
  return (
    <div className="flex items-center gap-3 pb-4">
      <h3 className="text-xs font-semibold tracking-tight text-[var(--c-ink-3)]">
        {children}
      </h3>
      <span className="h-px flex-1 bg-[var(--c-border)]" aria-hidden="true" />
    </div>
  );
}

export interface SettingsFieldProps {
  item: SettingSchemaItem;
  categoryLabel?: string;
  speakerPresetNames?: string[];
  llmModelChoices?: { id: string; label?: string }[];
  /**
   * Controlled per-book override mode. When `value` + `onValueChange` are
   * given, the field reads/writes the caller's local override instead of
   * the global store - but it still renders the exact same control from
   * the same schema definition (title, help, options, range). The
   * override stays separate from the global value; the restore button
   * returns it to `restoreValue` (the current global value), not to the
   * schema default. Omit both to bind the field to the shared store.
   */
  value?: unknown;
  onValueChange?: (next: unknown) => void;
  /** Global value this override restores to (defaults to the schema default). */
  restoreValue?: unknown;
  /**
   * Parent values used to evaluate this setting's shared `visible_when`
   * rule in controlled (per-book override) mode, keyed by registry key.
   * In store mode the live global values are used instead.
   */
  valuesByKey?: Record<string, unknown>;
  /**
   * Always show this field, ignoring its `visible_when` rule. Used by
   * Settings search results so a matching child setting stays reachable
   * even while its parent is currently off.
   */
  forceVisible?: boolean;
}

/**
 * The one shared setting control. It renders a schema definition from
 * the settings registry (title, description, widget, allowed values)
 * and reads/writes the shared settings store, so placing it anywhere in
 * the app shows and edits the same live value with instant persistence
 * and notifications - no page-local drafts, no Save button.
 *
 * Behaviour by widget: switches, segmented controls, selects, chips,
 * folder/language pickers and slider presets commit immediately;
 * sliders preview locally and commit once when adjustment ends; text
 * inputs are deferred behind explicit Save/Cancel (see
 * `DeferredValueInput`). While the value differs from its default, an
 * icon-only restore-to-default button sits next to the title.
 */
export function SettingsField({
  item,
  categoryLabel,
  speakerPresetNames = [],
  llmModelChoices = [],
  value: controlledValue,
  onValueChange,
  restoreValue,
  valuesByKey,
  forceVisible = false,
}: SettingsFieldProps) {
  const { values, setValue } = useSettings();
  const [sliderPreview, setSliderPreview] = useState<number | null>(null);
  const controlled = onValueChange !== undefined;
  const value = controlled ? controlledValue : values[item.key];
  const title = item.label || item.description || item.key;
  const help =
    item.help_text ||
    (item.label && item.description !== item.label ? item.description : "");

  const commit = (next: unknown) => {
    if (controlled) onValueChange(next);
    else void setValue(item.key, next);
  };

  const renderControl = () => {
    // 1. Boolean -> Switch (commits immediately)
    if (item.widget === "toggle" || item.type === "bool") {
      return (
        <div className="flex justify-end">
          <Switch checked={Boolean(value)} onChange={commit} label={title} />
        </div>
      );
    }

    // 2. Folder picker (picking commits immediately)
    if (item.widget === "folder" || item.key === "default_output_folder") {
      return (
        <FolderPicker
          value={String(value ?? "")}
          onChange={(p) => commit(p)}
          placeholder="No custom folder selected"
          allowClear
        />
      );
    }

    // 3. Default speaker preset selector
    if (item.key === "default_speaker") {
      const current = String(value ?? "");
      return (
        <Select
          value={current}
          onChange={(e) => commit(e.target.value)}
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
          onChange={(val) => commit(val)}
          options={DEFAULT_LANGUAGE_OPTIONS}
          ariaLabel={title}
        />
      );
    }

    // 4. Random cast languages -> multi-select chips (commit immediately)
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
              <ToggleChip
                key={lang.code}
                active={active}
                icon={<LanguageFlagIcon code={lang.code} label={lang.label} />}
                onClick={() => {
                  const next = new Set(selected);
                  if (active) next.delete(lang.code);
                  else next.add(lang.code);
                  commit(Array.from(next));
                }}
              >
                {lang.label}
              </ToggleChip>
            );
          })}
        </div>
      );
    }

    // 4.5. Icon segmented control for Appearance / Theme. Writes through
    // the shared store like any other setting; the theme provider reacts
    // to the same cache entry.
    if (item.key === "theme") {
      return (
        <SegmentedControl
          ariaLabel="Appearance theme"
          value={String(value ?? item.default ?? "system")}
          onChange={commit}
          options={[
            { value: "system", label: "System", icon: <Monitor className="h-3.5 w-3.5" /> },
            { value: "dark", label: "Dark", icon: <Moon className="h-3.5 w-3.5" /> },
            { value: "light", label: "Light", icon: <Sun className="h-3.5 w-3.5" /> },
          ]}
        />
      );
    }

    // 5. Segmented control for compact 2-3 choice enums. Options come
    // only from the schema definition (shared `getSettingOptions`), so
    // every page showing this setting lists identical choices.
    const settingOptions = getSettingOptions(item);
    if (SEGMENTED_KEYS.has(item.key) && settingOptions.length > 0 && settingOptions.length <= 3) {
      const current = String(value ?? item.default ?? settingOptions[0].value);
      return (
        <SegmentedControl
          ariaLabel={title}
          value={current}
          onChange={commit}
          options={settingOptions.map((opt) => ({
            value: opt.value,
            label: opt.label.split("(")[0]?.trim() ?? opt.value,
          }))}
        />
      );
    }

    // 6. Select dropdown
    if ((item.widget === "select" || item.valid_values) && settingOptions.length > 0) {
      return (
        <Select
          value={String(value ?? item.default ?? "")}
          onChange={(e) => commit(e.target.value)}
          aria-label={title}
        >
          {settingOptions.map((opt) => (
            <option key={opt.value} value={opt.value}>
              {opt.label}
            </option>
          ))}
        </Select>
      );
    }

    // 7. Sliders + presets for numeric fields: preview while adjusting,
    // commit once when the adjustment ends; presets commit immediately.
    const sliderSpec = NUMERIC_SLIDERS[item.key];
    if (item.widget === "slider" || sliderSpec) {
      // Range comes from the schema definition (one source of truth);
      // the local spec only adds the unit label, step and presets.
      const spec: NumericSliderSpec = {
        min: item.min_value ?? sliderSpec?.min ?? 0,
        max: item.max_value ?? sliderSpec?.max ?? 100,
        step: sliderSpec?.step ?? (item.type === "int" ? 1 : 0.1),
        unit: sliderSpec?.unit ?? "",
        presets: sliderSpec?.presets,
      };
      const numVal = Number(value ?? item.default ?? spec.min);
      const displayVal = sliderPreview ?? numVal;
      const formatted = item.type === "int" ? String(Math.round(displayVal)) : displayVal.toFixed(2).replace(/\.00$/, ".0");
      const toTyped = (n: number) => (item.type === "int" ? Math.round(n) : n);

      return (
        <div className="space-y-1.5">
          <div className="flex items-center gap-2.5">
            <CommitSlider
              min={spec.min}
              max={spec.max}
              step={spec.step}
              value={numVal}
              onCommit={(n) => commit(toTyped(n))}
              onPreview={setSliderPreview}
              ariaLabel={title}
              className="flex-1"
            />
            <span className="min-w-16 text-right font-mono text-xs text-[var(--c-ink)]">
              {formatted}
              {spec.unit}
            </span>
          </div>
          {spec.presets && (
            <SegmentedControl
              ariaLabel={`${title} presets`}
              size="sm"
              value={String(spec.presets.find((p) => Math.abs(displayVal - p) < 0.01) ?? "")}
              onChange={(v) => commit(toTyped(Number(v)))}
              options={spec.presets.map((p) => ({
                value: String(p),
                label: (
                  <span className="font-mono">
                    {p}
                    {spec.unit === "x" || spec.unit === "s" ? spec.unit : ""}
                  </span>
                ),
              }))}
            />
          )}
        </div>
      );
    }

    // 8. LLM model helper dropdown if fetched models exist
    if (item.key === "llm_model" && llmModelChoices.length > 0) {
      return (
        <Select
          value={String(value ?? "")}
          onChange={(e) => commit(e.target.value)}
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

    // 9. Textarea (deferred: Save/Cancel, never per key press)
    if (item.widget === "textarea") {
      return (
        <DeferredValueInput
          savedValue={String(value ?? "")}
          ariaLabel={title}
          multiline
          rows={3}
          className="text-xs"
          validate={(text) => {
            const parsed = parseTextSettingValue(item, text);
            return parsed.ok ? null : parsed.error;
          }}
          onSave={async (text) => {
            const parsed = parseTextSettingValue(item, text);
            if (!parsed.ok) return parsed.error;
            if (controlled) {
              onValueChange(parsed.value);
              return true;
            }
            return setValue(item.key, parsed.value);
          }}
        />
      );
    }

    // 10. Freeform text / secret / number-as-text (deferred likewise).
    // Numeric inputs validate against the schema range before saving.
    const isNumber = item.type === "int" || item.type === "float";
    return (
      <DeferredValueInput
        savedValue={String(value ?? "")}
        ariaLabel={title}
        secret={item.widget === "secret"}
        inputType={isNumber ? "number" : undefined}
        className={isNumber ? "font-mono text-xs" : undefined}
        validate={(text) => {
          const parsed = parseTextSettingValue(item, text);
          return parsed.ok ? null : parsed.error;
        }}
        onSave={async (text) => {
          const parsed = parseTextSettingValue(item, text);
          if (!parsed.ok) return parsed.error;
          if (controlled) {
            onValueChange(parsed.value);
            return true;
          }
          return setValue(item.key, parsed.value);
        }}
      />
    );
  };

  const isToggle = item.widget === "toggle" || item.type === "bool";
  // Store mode compares against the schema default; override mode
  // compares against the current global value it can restore to.
  const modified = controlled
    ? !settingValuesEqual(value ?? restoreValue, restoreValue ?? item.default)
    : isModifiedFromDefault(item, value);

  // Shared parent/child visibility: a child setting (one with a
  // `visible_when` rule in the registry) animates open/closed with its
  // parent and sits indented under it. The field stays mounted either
  // way so its saved value is never lost; while collapsed it is inert
  // and hidden from assistive tech.
  const dependencyValues = controlled ? (valuesByKey ?? {}) : values;
  const dependencyVisible = forceVisible || isSettingVisible(item, dependencyValues);
  const isChildSetting = Boolean(item.visible_when);

  return (
    <div
      className={cn(
        "grid transition-[grid-template-rows,opacity] duration-[var(--duration-normal)] ease-[var(--ease-out)] motion-reduce:transition-none",
        dependencyVisible ? "grid-rows-[1fr] opacity-100" : "grid-rows-[0fr] opacity-0",
        // First/last rows drop their outer padding so the surrounding
        // container's own padding is the only inset on every edge.
        "first:[&>div>div]:pt-0 last:[&>div>div]:border-b-0 last:[&>div>div]:pb-0",
      )}
      aria-hidden={!dependencyVisible || undefined}
      inert={!dependencyVisible}
    >
      <div className="min-h-0 overflow-hidden">
    <div
      className={cn(
        "flex gap-3 border-b border-[var(--c-border)] py-4",
        // Toggles stay on the title row at every width (switch right-aligned);
        // other controls stack below the label on mobile for full width.
        isToggle
          ? "flex-row items-center justify-between"
          : "flex-col sm:flex-row sm:items-start sm:justify-between",
        // Child settings indent under their parent with a hairline rail.
        isChildSetting && "ml-4 border-l border-[var(--c-border-strong)] pl-4 sm:ml-6 sm:pl-5",
      )}
    >
      <div className="min-w-0 flex-1 sm:pr-6">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="text-[13.5px] font-medium text-[var(--c-ink)]">{title}</span>
          {/* Always rendered (spacer when at default) so the row height
              never jumps as the value becomes customised. */}
          <RestoreDefaultButton
            title={title}
            visible={modified}
            onRestore={() => commit(controlled ? (restoreValue ?? item.default) : item.default)}
          />
          {categoryLabel && <Badge>{categoryLabel}</Badge>}
        </div>
        {help && (
          <p className="mt-1 max-w-xl text-xs leading-relaxed text-[var(--c-ink-2)]">{help}</p>
        )}
      </div>

      <div className={isToggle ? "shrink-0" : "w-full shrink-0 sm:w-72 sm:pt-0.5"}>
        {renderControl()}
      </div>
    </div>
      </div>
    </div>
  );
}

// Re-exported so callers that only need the slider wrapper (for example
// the provider settings popup) share the exact same commit behaviour.
export { CommitSlider };
