import { Suspense, lazy, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Monitor, Moon, Sun } from "lucide-react";
import { api } from "../../api/client";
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
  Button,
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

interface NumericSliderSpec {
  min: number;
  max: number;
  step: number;
  presets?: number[];
}

const SEGMENTED_KEYS = new Set([
  "theme",
  "chunk_level",
  "subtitle_speed_method",
  "normalization_apostrophe_mode",
  "normalization_numbers_year_style",
]);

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

/**
 * A dedicated container for one run of `SettingsField` rows, for example
 * the settings section of a pop-up body. Keeping the fields in their own
 * group (instead of mixing them with footer or informational blocks) lets
 * the first/last row styling belong to the field list itself, so a single
 * visible setting never leaves a doubled or dangling separator.
 */
export function SettingsGroup({
  children,
  className,
}: {
  children: ReactNode;
  className?: string;
}) {
  return <div className={cn("min-w-0", className)}>{children}</div>;
}

const VoicePickerModal = lazy(async () => {
  const mod = await import("../voices/VoicePickerModal");
  return { default: mod.VoicePickerModal };
});

/** Decimal places needed to render a slider step without rounding drift. */
function stepDecimals(step: number): number {
  if (!Number.isFinite(step) || step <= 0) return 0;
  const text = String(step);
  const dot = text.indexOf(".");
  return dot >= 0 ? Math.min(4, text.length - dot - 1) : 0;
}

/**
 * Format a numeric registry value with the step's precision and the
 * registry unit, so sliders and their preset labels always read alike.
 */
function formatNumericValue(item: SettingSchemaItem, value: number): string {
  const decimals = item.type === "int" ? 0 : stepDecimals(item.step ?? 0.1);
  const numeric = Number.isFinite(value) ? value : 0;
  return `${numeric.toFixed(decimals)}${item.unit ?? ""}`;
}

/** Wrap case-insensitive matches of any search term in <mark>. */
function highlightMatches(text: string, query?: string): ReactNode {
  const terms = (query ?? "").trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (terms.length === 0) return text;
  const parts: ReactNode[] = [];
  let rest = text;
  let key = 0;
  for (;;) {
    const lower = rest.toLowerCase();
    let bestIdx = -1;
    let bestTerm = "";
    for (const term of terms) {
      const idx = lower.indexOf(term);
      if (idx >= 0 && (bestIdx < 0 || idx < bestIdx)) {
        bestIdx = idx;
        bestTerm = term;
      }
    }
    if (bestIdx < 0) {
      parts.push(rest);
      break;
    }
    if (bestIdx > 0) parts.push(rest.slice(0, bestIdx));
    parts.push(
      <mark
        key={key++}
        className="rounded-xs bg-[var(--c-accent-soft)] px-px text-[var(--c-ink)]"
      >
        {rest.slice(bestIdx, bestIdx + bestTerm.length)}
      </mark>,
    );
    rest = rest.slice(bestIdx + bestTerm.length);
    if (!rest) break;
  }
  return parts;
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
  /** Search query to highlight inside the title and help text. */
  highlight?: string;
  /** Optional provider-filtered language options when rendering a language field. */
  languageOptions?: { code: string; label: string }[];
  /** Optional per-option disabling/hint for dependent choices. */
  optionDisabled?: (value: string) => boolean;
  optionTitle?: (value: string) => string | undefined;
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
  highlight,
  languageOptions,
  optionDisabled,
  optionTitle,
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
    if (item.widget === "folder") {
      return (
        <FolderPicker
          value={String(value ?? "")}
          onChange={(p) => commit(p)}
          placeholder="No custom folder selected"
          allowClear
        />
      );
    }

    // 3. Speaker preset selector
    if (item.key === "speaker_preset") {
      const current = String(value ?? "");
      return (
        <Select
          value={current}
          onChange={(e) => commit(e.target.value)}
          aria-label={title}
        >
          <option value="">None (Use narrator voice)</option>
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

    // 3b. Language dropdown with flag icons. The option list comes from
    // the registry definition (`option_labels`), or a provider-filtered subset
    // when supplied by a caller.
    if (item.widget === "language") {
      const options =
        languageOptions && languageOptions.length > 0
          ? languageOptions
          : Object.entries(item.option_labels ?? {}).map(([code, label]) => ({
              code,
              label,
            }));
      return (
        <LanguageSelect
          value={String(value ?? item.default ?? "")}
          onChange={(val) => commit(val)}
          options={options}
          ariaLabel={title}
        />
      );
    }

    // 4. Random cast languages -> multi-select chips (commit immediately).
    // Codes and labels come from the registry `option_labels`.
    if (item.key === "speaker_random_languages") {
      const selected = new Set(Array.isArray(value) ? value.map(String) : []);
      const langOptions = Object.entries(item.option_labels ?? {}).map(([code, label]) => ({
        code,
        label,
      }));
      return (
        <div className="flex flex-wrap gap-1.5">
          {langOptions.map((lang) => {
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
          options={getSettingOptions(item).map((opt) => ({
            value: opt.value,
            label: opt.label,
            icon:
              opt.value === "system" ? (
                <Monitor className="h-3.5 w-3.5" />
              ) : opt.value === "dark" ? (
                <Moon className="h-3.5 w-3.5" />
              ) : (
                <Sun className="h-3.5 w-3.5" />
              ),
          }))}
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
            disabled: optionDisabled?.(opt.value) ?? false,
            title: optionTitle?.(opt.value),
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
            <option
              key={opt.value}
              value={opt.value}
              disabled={optionDisabled?.(opt.value) ?? false}
              title={optionTitle?.(opt.value)}
            >
              {opt.label}
            </option>
          ))}
        </Select>
      );
    }

    // 6b. Narrator voice: the one voice picker, writing the one shared
    // selection (engine + model + voice) to the store. The engine and
    // model settings themselves are never edited on their own.
    if (item.widget === "voice") {
      if (item.key !== "voice") {
        return (
          <p className="text-xs text-[var(--c-ink-3)]">
            Set together with the Narrator Voice.
          </p>
        );
      }
      return (
        <VoiceSettingControl
          title={title}
          controlled={controlled}
          onValueChange={onValueChange}
        />
      );
    }

    // 7. Sliders + presets for numeric fields: preview while adjusting,
    // commit once when the adjustment ends; presets commit immediately.
    // Range, step, unit and presets all come from the registry schema
    // item - this component holds no numeric spec of its own.
    if (item.widget === "slider") {
      const spec: NumericSliderSpec = {
        min: item.min_value ?? 0,
        max: item.max_value ?? 100,
        step: item.step ?? (item.type === "int" ? 1 : 0.1),
        presets: item.presets ?? undefined,
      };
      const numVal = Number(value ?? item.default ?? spec.min);
      const displayVal = sliderPreview ?? numVal;
      const formatted = formatNumericValue(item, displayVal);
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
            <span className="min-w-16 text-right font-mono text-xs tabular-nums text-[var(--c-ink)]">
              {formatted}
            </span>
          </div>
          {spec.presets && (
            <SegmentedControl
              ariaLabel={`${title} presets`}
              size="sm"
              value={String(spec.presets.find((pr) => Math.abs(displayVal - pr) < 0.01) ?? "")}
              onChange={(v) => commit(toTyped(Number(v)))}
              options={spec.presets.map((pr) => ({
                value: String(pr),
                label: (
                  <span className="font-mono tabular-nums">
                    {formatNumericValue(item, pr)}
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
        className={isNumber ? "font-mono text-xs tabular-nums" : undefined}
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
        // container's own padding is the only inset on every edge. The
        // trailing separator follows the last *visible* row, not merely
        // the last DOM child, so a collapsed conditional child (or a
        // group with one visible setting) never leaves a dangling rule.
        "first:[&>div>div]:pt-0 last:[&>div>div]:border-b-0 last:[&>div>div]:pb-0",
        "[&:not(:has(~[data-setting-visible=true]))>div>div]:border-b-0",
        "[&:not(:has(~[data-setting-visible=true]))>div>div]:pb-0",
      )}
      data-setting-visible={dependencyVisible ? "true" : "false"}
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
          <span className="text-[13.5px] font-medium text-[var(--c-ink)]">
            {highlightMatches(title, highlight)}
          </span>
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
          <p className="mt-1 max-w-xl text-xs leading-relaxed text-[var(--c-ink-2)]">
            {highlightMatches(help, highlight)}
          </p>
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

/**
 * The inline narrator-voice control: shows the one selected voice and
 * opens the shared voice picker. Selecting writes engine, model and
 * voice together through the shared store (one `setValues` patch), so
 * the New page, Voices page, Reader and backend always agree.
 * In controlled (per-book override) mode only the voice id is reported;
 * the voice is a global selection, so callers should prefer store mode.
 */
function VoiceSettingControl({
  title,
  controlled,
  onValueChange,
}: {
  title: string;
  controlled: boolean;
  onValueChange?: (next: unknown) => void;
}) {
  const { values, setValues, setValue } = useSettings();
  const [pickerOpen, setPickerOpen] = useState(false);
  const { data: providersData } = useQuery({
    queryKey: ["providers"],
    queryFn: api.getProviders,
    staleTime: 60_000,
  });
  const providers = providersData?.providers ?? [];
  const providerId = String(values.tts_provider || "kokoro");
  const voiceId = String(values.voice || "");
  const favoriteVoices = (providersData?.favorite_voices ?? []) as string[];
  const provider = providers.find((pr) => pr.id === providerId);
  const voice = provider?.voices.find((v) => v.id === voiceId);
  const label = voice
    ? `${provider?.name ?? providerId} - ${voice.display_name || voice.id}`
    : voiceId || "Choose a voice";

  const handleSelect = async (selection: {
    providerId: string;
    modelId: string;
    voiceId: string;
  }) => {
    setPickerOpen(false);
    if (controlled && onValueChange) {
      onValueChange(selection.voiceId);
      return;
    }
    await setValues(
      {
        tts_provider: selection.providerId,
        tts_model: selection.modelId,
        voice: selection.voiceId,
      },
      { notifyTitle: "Narrator Voice updated" },
    );
  };

  return (
    <>
      <Button
        variant="secondary"
        className="w-full justify-between"
        onClick={() => setPickerOpen(true)}
        aria-label={`${title}: ${label}. Change voice`}
        title="Change narrator voice"
      >
        <span className="min-w-0 truncate">{label}</span>
        <span className="shrink-0 text-xs text-[var(--c-ink-3)]">Change</span>
      </Button>
      {pickerOpen && (
        <Suspense fallback={null}>
          <VoicePickerModal
            open={pickerOpen}
            onClose={() => setPickerOpen(false)}
            providers={providers}
            selectedProviderId={providerId}
            selectedVoiceId={voiceId}
            favoriteVoices={favoriteVoices}
            onSelect={(sel) => void handleSelect(sel)}
            onToggleFavorite={(key) => {
              const next = favoriteVoices.includes(key)
                ? favoriteVoices.filter((k) => k !== key)
                : [...favoriteVoices, key];
              void setValue("favorite_voices", next, { notify: false });
            }}
          />
        </Suspense>
      )}
    </>
  );
}


// Re-exported so callers that only need the slider wrapper (for example
// the provider settings popup) share the exact same commit behaviour.
export { CommitSlider };
