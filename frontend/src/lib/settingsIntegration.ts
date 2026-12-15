import { settingValuesEqual } from "./settingsCore.ts";

/**
 * Shared helpers for the nested Audiobookshelf and Calibre OPDS integration
 * settings. Defaults come from the settings schema (`integration_defaults`),
 * never from page-local copies.
 */
export type IntegrationName = "audiobookshelf" | "calibre_opds";

export type IntegrationDefaults = Record<string, Record<string, unknown>>;

export type SetIntegrationValue = (
  integration: string,
  field: string,
  value: unknown,
  options?: {
    notify?: boolean;
    notifyTitle?: string;
    notifyDescription?: string;
    entryExtra?: Record<string, unknown>;
  },
) => Promise<boolean>;

export function integrationDefault(
  defaults: IntegrationDefaults | undefined,
  name: IntegrationName,
  field: string,
): unknown {
  return defaults?.[name]?.[field];
}

export function integrationDefaultText(
  defaults: IntegrationDefaults | undefined,
  name: IntegrationName,
  field: string,
  fallback = "",
): string {
  const value = integrationDefault(defaults, name, field);
  return String(value ?? fallback);
}

export function isIntegrationFieldModified(
  current: unknown,
  defaultValue: unknown,
): boolean {
  return !settingValuesEqual(current ?? defaultValue, defaultValue);
}

/**
 * Restore one nested integration field to its schema default through the
 * shared settings store. Secret fields are cleared explicitly so restoring
 * actually removes the saved credential instead of writing an empty string
 * over a still-populated secret.
 */
export function restoreIntegrationField({
  setIntegrationValue,
  defaults,
  name,
  field,
  label,
}: {
  setIntegrationValue: SetIntegrationValue;
  defaults: IntegrationDefaults | undefined;
  name: IntegrationName;
  field: string;
  label: string;
}): Promise<boolean> {
  const secretField = field === "api_token" || field === "password";
  const restoredValue = integrationDefault(defaults, name, field) ?? "";
  return setIntegrationValue(name, field, restoredValue, {
    notifyTitle: `${label} restored to default`,
    ...(secretField ? { entryExtra: { [`clear_${field}`]: true } } : {}),
  });
}
