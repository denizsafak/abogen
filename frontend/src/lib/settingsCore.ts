import type { SettingSchemaItem, SettingsSectionDef } from "../api/types";

/**
 * Pure helpers for the shared settings system. No React, no DOM, no
 * network - everything here is unit-testable in plain Node.
 *
 * The definitions themselves live in ONE place on the backend
 * (`SETTINGS_REGISTRY` in `abogen/domain/settings_core.py`): key, type,
 * default, label, description, help text, allowed values, range and
 * widget. The frontend fetches them from `/api/settings/schema` and
 * renders every control from that schema, so adding a setting needs only
 * a new registry entry on the backend plus placing it on a page. This
 * module owns the client-side rules applied to those definitions:
 * validation, text parsing, equality, default comparison and display
 * formatting.
 */

/** Deep equality for setting values (primitives, arrays, plain objects). */
export function settingValuesEqual(a: unknown, b: unknown): boolean {
  if (Object.is(a, b)) return true;
  if (typeof a !== typeof b) return false;
  if (a === null || b === null || typeof a !== "object") return false;
  if (Array.isArray(a) || Array.isArray(b)) {
    if (!Array.isArray(a) || !Array.isArray(b) || a.length !== b.length) return false;
    return a.every((item, index) => settingValuesEqual(item, b[index]));
  }
  const aKeys = Object.keys(a as Record<string, unknown>);
  const bKeys = Object.keys(b as Record<string, unknown>);
  if (aKeys.length !== bKeys.length) return false;
  return aKeys.every((key) =>
    settingValuesEqual(
      (a as Record<string, unknown>)[key],
      (b as Record<string, unknown>)[key],
    ),
  );
}

/**
 * Evaluate a setting's shared ``visible_when`` dependency rule against
 * current values (the one parent/child mechanism for every page).
 * Settings without a rule are always visible. A hidden setting keeps
 * its saved value; it is simply not shown or used while its parent
 * rule is unmet.
 */
export function isSettingVisible(
  item: SettingSchemaItem,
  valuesByKey: Record<string, unknown>,
): boolean {
  const rule = item.visible_when;
  if (!rule) return true;
  const parentValue = valuesByKey[rule.key];
  if ("equals" in rule && rule.equals !== undefined) return parentValue === rule.equals;
  if ("not_equals" in rule && rule.not_equals !== undefined) {
    if (rule.not_equals === "") {
      return String(parentValue ?? "").trim().length > 0;
    }
    return parentValue !== rule.not_equals;
  }
  return true;
}

/**
 * Return non-hidden settings whose current value differs from the schema
 * default and that are currently visible given parent dependency rules.
 */
export function getModifiedSettings(
  items: SettingSchemaItem[],
  values: Record<string, unknown>,
): SettingSchemaItem[] {
  return items.filter(
    (item) =>
      !item.hidden_in_settings &&
      isSettingVisible(item, values) &&
      isModifiedFromDefault(item, values[item.key]),
  );
}

/**
 * Count modified, visible, non-hidden settings per Settings section id.
 */
export function countModifiedBySection(
  sections: SettingsSectionDef[],
  items: SettingSchemaItem[],
  values: Record<string, unknown>,
): Record<string, number> {
  const sectionByCategory = new Map<string, string>();
  for (const section of sections) {
    for (const category of section.categories) {
      sectionByCategory.set(category, section.id);
    }
  }
  const counts: Record<string, number> = {};
  for (const section of sections) {
    counts[section.id] = 0;
  }
  for (const item of getModifiedSettings(items, values)) {
    const sectionId = sectionByCategory.get(item.category);
    if (!sectionId) continue;
    counts[sectionId] = (counts[sectionId] ?? 0) + 1;
  }
  return counts;
}

/**
 * Build a settings patch that resets every modified, visible, non-hidden
 * setting in a section back to its schema default. When the narrator voice
 * is included and modified, resets provider and model alongside it so the
 * narrator selection stays consistent.
 */
export function buildSectionResetPatch(
  sectionItems: SettingSchemaItem[],
  values: Record<string, unknown>,
  allSchemaByKey?: Map<string, SettingSchemaItem>,
): Record<string, unknown> {
  const patch: Record<string, unknown> = {};
  for (const item of sectionItems) {
    if (item.hidden_in_settings) continue;
    if (!isSettingVisible(item, values)) continue;
    if (!isModifiedFromDefault(item, values[item.key])) continue;
    patch[item.key] = item.default;
    if (item.key === "voice" && allSchemaByKey) {
      for (const companionKey of ["tts_provider", "tts_model"] as const) {
        const companion = allSchemaByKey.get(companionKey);
        if (companion) patch[companionKey] = companion.default;
      }
    }
  }
  return patch;
}

/** True when `value` differs from the schema default for `item`. */
export function isModifiedFromDefault(item: SettingSchemaItem, value: unknown): boolean {
  const current = value === undefined ? item.default : value;
  return !settingValuesEqual(current, item.default);
}

function rangeError(item: SettingSchemaItem, numeric: number): string | null {
  if (item.min_value !== null && numeric < item.min_value) {
    return `${item.label || item.key} must be at least ${item.min_value}.`;
  }
  if (item.max_value !== null && numeric > item.max_value) {
    return `${item.label || item.key} must be at most ${item.max_value}.`;
  }
  return null;
}

/**
 * Validate `value` against the schema definition. Returns a clear,
 * user-facing error string, or null when the value is acceptable.
 * Mirrors the backend rules in `validate_setting`.
 */
export function validateSettingValue(
  item: SettingSchemaItem,
  value: unknown,
): string | null {
  const label = item.label || item.key;
  switch (item.type) {
    case "bool":
      return typeof value === "boolean" ? null : `${label} must be on or off.`;
    case "int": {
      const numeric = typeof value === "number" ? value : Number(value);
      if (!Number.isFinite(numeric) || !Number.isInteger(numeric)) {
        return `${label} must be a whole number.`;
      }
      return rangeError(item, numeric);
    }
    case "float": {
      const numeric = typeof value === "number" ? value : Number(value);
      if (!Number.isFinite(numeric)) return `${label} must be a number.`;
      return rangeError(item, numeric);
    }
    case "str": {
      if (typeof value !== "string") return `${label} must be text.`;
      if (item.valid_values && value !== "" && !item.valid_values.includes(value)) {
        const allowed = item.valid_values
          .map((option) => item.option_labels?.[option] ?? option)
          .join(", ");
        return `${label} must be one of: ${allowed}.`;
      }
      return null;
    }
    case "list":
      return Array.isArray(value) ? null : `${label} must be a list.`;
    case "dict":
      return typeof value === "object" && value !== null && !Array.isArray(value)
        ? null
        : `${label} must be an object.`;
    default:
      return null;
  }
}

export type ParsedSettingValue =
  | { ok: true; value: unknown }
  | { ok: false; error: string };

/**
 * Parse a deferred text input into a typed setting value, validating it
 * against the schema. Text inputs only persist through this path (on
 * explicit Save), never per key press.
 */
export function parseTextSettingValue(
  item: SettingSchemaItem,
  text: string,
): ParsedSettingValue {
  const label = item.label || item.key;
  if (item.type === "int") {
    const trimmed = text.trim();
    if (!/^-?\d+$/.test(trimmed)) {
      return { ok: false, error: `${label} must be a whole number.` };
    }
    const numeric = parseInt(trimmed, 10);
    const error = validateSettingValue(item, numeric);
    return error ? { ok: false, error } : { ok: true, value: numeric };
  }
  if (item.type === "float") {
    const trimmed = text.trim();
    const numeric = Number(trimmed);
    if (trimmed === "" || !Number.isFinite(numeric)) {
      return { ok: false, error: `${label} must be a number.` };
    }
    const error = validateSettingValue(item, numeric);
    return error ? { ok: false, error } : { ok: true, value: numeric };
  }
  const error = validateSettingValue(item, text);
  return error ? { ok: false, error } : { ok: true, value: text };
}

export interface SettingOption {
  value: string;
  label: string;
}

/**
 * The option list for a setting, derived only from its schema definition
 * (`valid_values`, falling back to the `option_labels` keys, with labels
 * from `option_labels` when present). Every page that renders the same
 * setting through this helper shows identical options - option lists are
 * never duplicated in page code.
 */
export function getSettingOptions(item: SettingSchemaItem): SettingOption[] {
  const values =
    item.valid_values ??
    (item.option_labels ? Object.keys(item.option_labels) : null);
  if (!values) return [];
  return values.map((value) => ({
    value,
    label: item.option_labels?.[value] ?? value,
  }));
}

/** Human-readable rendering of a setting value (for notifications). */
export function formatSettingValue(item: SettingSchemaItem, value: unknown): string {
  const current = value === undefined ? item.default : value;
  if (item.type === "bool") return current ? "On" : "Off";
  if (typeof current === "string" && item.option_labels?.[current]) {
    return item.option_labels[current];
  }
  if (Array.isArray(current)) {
    return current.length > 0 ? current.map(String).join(", ") : "None";
  }
  if (current === null || current === undefined || current === "") return "None";
  if (typeof current === "number") {
    return Number.isInteger(current) ? String(current) : String(current);
  }
  return String(current);
}
