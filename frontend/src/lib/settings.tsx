import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef } from "react";
import { useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import type { ProviderDescriptor, SettingSchemaItem, SettingsSectionDef } from "../api/types";
import { resolveProviderLanguage } from "./languageSystem";
import { useToast } from "./toast";
import {
  formatSettingValue,
  isModifiedFromDefault,
  settingValuesEqual,
  validateSettingValue,
  type ParsedSettingValue,
} from "./settingsCore";

export { isModifiedFromDefault, settingValuesEqual } from "./settingsCore";
export type { ParsedSettingValue };

export interface SetSettingOptions {
  /**
   * Show the success notification (default true). Internal writes that
   * already have direct visual feedback - favorite-voice stars, the
   * sidebar theme toggle - pass false.
   */
  notify?: boolean;
  /** Notification title override (defaults to "<Setting> updated"). */
  notifyTitle?: string;
  /** Notification body override (defaults to the formatted new value). */
  notifyDescription?: string;
}

interface SettingsContextValue {
  /** All current setting values (the shared store). */
  values: Record<string, unknown>;
  /** Schema definitions keyed by setting key, from the one registry. */
  schemaByKey: Map<string, SettingSchemaItem>;
  schema: SettingSchemaItem[];
  /** Settings tabs and category titles, defined once by the backend registry. */
  sections: SettingsSectionDef[];
  categories: Record<string, string>;
  isLoading: boolean;
  getValue: (key: string) => unknown;
  /** True when the value differs from its schema default. */
  isModified: (item: SettingSchemaItem, value?: unknown) => boolean;
  /**
   * Validate, persist and broadcast one setting change. Returns true on
   * success. On validation or server failure the optimistic update is
   * rolled back and a clear error notification is shown.
   */
  setValue: (
    key: string,
    value: unknown,
    options?: SetSettingOptions,
  ) => Promise<boolean>;
  /** Like `setValue` but for several keys in one patch + one notification. */
  setValues: (
    patch: Record<string, unknown>,
    options?: SetSettingOptions,
  ) => Promise<boolean>;
  /**
   * Persist one field of a nested integration object (Audiobookshelf,
   * Calibre OPDS) through the same store, with the same notifications.
   */
  setIntegrationValue: (
    integration: string,
    field: string,
    value: unknown,
    options?: SetSettingOptions & { entryExtra?: Record<string, unknown> },
  ) => Promise<boolean>;
  /** Reset every setting to its default (server-side) and refresh. */
  resetAll: () => Promise<boolean>;
}

const SettingsContext = createContext<SettingsContextValue | null>(null);

type SettingsResponse = { settings: Record<string, unknown> };

/** Resolve the just-saved value for a synthetic notify key. */
function valueForNotifyKey(key: string, patch: Record<string, unknown>): unknown {
  if (key in patch) return patch[key];
  const match = /^integrations\.([^.]+)\.(.+)$/.exec(key);
  if (match) {
    const integrations = patch.integrations as
      | Record<string, Record<string, unknown>>
      | undefined;
    return integrations?.[match[1]]?.[match[2]];
  }
  return undefined;
}

function readSettings(queryClient: QueryClient): Record<string, unknown> {
  return queryClient.getQueryData<SettingsResponse>(["settings"])?.settings ?? {};
}

interface ProvidersResponseCache {
  providers?: ProviderDescriptor[];
}

function readProviders(queryClient: QueryClient): ProviderDescriptor[] {
  return queryClient.getQueryData<ProvidersResponseCache>(["providers"])?.providers ?? [];
}

/**
 * Keep the stored language compatible with the active narrator provider in
 * the same settings write. The one shared language system maps equivalent
 * codes (en-US <-> en, pt-BR <-> pt) and falls back to a supported language
 * instead of leaving an unsupported value selected.
 */
function withResolvedProviderLanguage(
  patch: Record<string, unknown>,
  current: Record<string, unknown>,
  providers: ProviderDescriptor[],
  schemaByKey: Map<string, SettingSchemaItem>,
): Record<string, unknown> {
  const touchesProvider = Object.prototype.hasOwnProperty.call(patch, "tts_provider");
  const touchesLanguage = Object.prototype.hasOwnProperty.call(patch, "language");
  if (!touchesProvider && !touchesLanguage) return patch;
  const providerId = String(
    (touchesProvider ? patch.tts_provider : current.tts_provider) ?? "",
  ).trim();
  if (!providerId) return patch;
  const provider = providers.find((item) => item.id === providerId);
  if (!provider) return patch;
  const requestedLanguage = touchesLanguage ? patch.language : current.language;
  const labels = schemaByKey.get("language")?.option_labels ?? {};
  const resolved = resolveProviderLanguage(
    provider,
    String(requestedLanguage ?? "en-US"),
    labels,
  );
  if (!resolved) return patch;
  return { ...patch, language: resolved };
}

/**
 * The one shared settings store: every page reads from and writes to the
 * same React Query cache entry, so a change on any page updates every
 * other place showing that setting immediately - no reload, no page-local
 * draft copies to conflict.
 *
 * Definitions come from the backend registry via `/api/settings/schema`
 * (key, type, default, title, description, allowed values, range, widget).
 * Writes are validated client-side against that schema before persisting,
 * applied optimistically, serialized through one queue (rapid toggles
 * cannot race each other), and rolled back with an error notification if
 * the server rejects or cannot be reached.
 *
 * Mount inside `ToastProvider` (notifications) and `QueryClientProvider`.
 */
export function SettingsProvider({ children }: { children: React.ReactNode }) {
  const queryClient = useQueryClient();
  const { success, error: toastError, toast } = useToast();
  const writeChainRef = useRef<Promise<unknown>>(Promise.resolve());

  const { data: settingsData, isLoading } = useQuery({
    queryKey: ["settings"],
    queryFn: api.getSettings,
    staleTime: 30_000,
  });

  const { data: schemaData } = useQuery({
    queryKey: ["settings-schema"],
    queryFn: api.getSettingsSchema,
    staleTime: 300_000,
  });

  const { data: providersQueryData } = useQuery({
    queryKey: ["providers"],
    queryFn: api.getProviders,
    staleTime: 60_000,
  });

  const values = useMemo<Record<string, unknown>>(
    () => settingsData?.settings ?? {},
    [settingsData],
  );
  const schema = useMemo(() => schemaData?.schema ?? [], [schemaData]);
  const sections = useMemo(() => schemaData?.sections ?? [], [schemaData]);
  const categories = useMemo(() => schemaData?.categories ?? {}, [schemaData]);
  const schemaByKey = useMemo(() => {
    const map = new Map<string, SettingSchemaItem>();
    for (const item of schema) map.set(item.key, item);
    return map;
  }, [schema]);
  const providers = useMemo(
    () => providersQueryData?.providers ?? [],
    [providersQueryData],
  );
  const languageLabels = useMemo(
    () => schemaByKey.get("language")?.option_labels ?? {},
    [schemaByKey],
  );
  const activeLanguageProvider = useMemo(() => {
    const providerId = String(values.tts_provider || "kokoro");
    return providers.find((item) => item.id === providerId) ?? null;
  }, [providers, values.tts_provider]);
  const resolvedProviderLanguage = useMemo(() => {
    if (!activeLanguageProvider) return "";
    return resolveProviderLanguage(
      activeLanguageProvider,
      String(values.language ?? "en-US"),
      languageLabels,
    );
  }, [activeLanguageProvider, values.language, languageLabels]);
  const lastLanguageSyncRef = useRef("");

  const notifyUpdated = useCallback(
    (key: string, value: unknown, options?: SetSettingOptions) => {
      if (options?.notify === false) return;
      const item = schemaByKey.get(key);
      const title =
        options?.notifyTitle ?? (item ? `${item.label || item.key} updated` : "Setting updated");
      const description =
        options?.notifyDescription ??
        (item ? formatSettingValue(item, value) : undefined);
      // One notification per setting, updated in place on repeat changes
      // (for example each step of a slider) instead of stacking.
      toast({ title, description, tone: "success", dedupeKey: `setting:${key}` });
    },
    [schemaByKey, toast],
  );

  const applyPatch = useCallback(
    async (
      patch: Record<string, unknown>,
      options?: SetSettingOptions,
      notifyKeys?: string[],
    ): Promise<boolean> => {
      const current = readSettings(queryClient);
      const nextPatch = withResolvedProviderLanguage(
        patch,
        current,
        readProviders(queryClient),
        schemaByKey,
      );
      // Validate everything up front; an invalid value never persists.
      for (const [key, value] of Object.entries(nextPatch)) {
        const item = schemaByKey.get(key);
        if (!item) continue; // Unknown here: the server stays the authority.
        const problem = validateSettingValue(item, value);
        if (problem) {
          if (options?.notify !== false) {
            toastError("Invalid setting value", { description: problem });
          }
          return false;
        }
      }

      const effectivePatch: Record<string, unknown> = {};
      for (const [key, value] of Object.entries(nextPatch)) {
        if (!settingValuesEqual(current[key], value)) effectivePatch[key] = value;
      }
      if (Object.keys(effectivePatch).length === 0) return true;

      const previous = queryClient.getQueryData<SettingsResponse>(["settings"]);
      queryClient.setQueryData<SettingsResponse>(["settings"], (prev) =>
        prev
          ? { settings: { ...prev.settings, ...effectivePatch } }
          : { settings: { ...current, ...effectivePatch } },
      );
      try {
        const res = await api.patchSettings(effectivePatch);
        queryClient.setQueryData<SettingsResponse>(["settings"], res);
        const keys = notifyKeys ?? Object.keys(effectivePatch);
        if (options?.notify !== false && keys.length > 1 && options?.notifyTitle) {
          // One grouped change (for example provider + model + voice):
          // a single notification, updated in place on repeats.
          toast({
            title: options.notifyTitle,
            description: options.notifyDescription,
            tone: "success",
            dedupeKey: `setting:${[...keys].sort().join("+")}`,
          });
        } else {
          for (const key of keys) {
            notifyUpdated(
              key,
              key in effectivePatch ? effectivePatch[key] : valueForNotifyKey(key, nextPatch),
              options,
            );
          }
        }
        return true;
      } catch (err) {
        queryClient.setQueryData<SettingsResponse>(["settings"], previous);
        if (options?.notify !== false) {
          toastError("Could not save setting", {
            description: err instanceof Error ? err.message : "The change was not saved.",
          });
        }
        return false;
      }
    },
    [queryClient, schemaByKey, notifyUpdated, toastError],
  );

  /**
   * Serialize writes so rapid successive changes (slider steps, quick
   * toggles) reach the server in order and optimistic updates cannot
   * overwrite each other out of order.
   */
  const enqueueWrite = useCallback(
    (run: () => Promise<boolean>): Promise<boolean> => {
      const result = writeChainRef.current.then(run, run);
      writeChainRef.current = result.catch(() => undefined);
      return result;
    },
    [],
  );

  // If settings were loaded with a stale language for the active provider
  // (an older release or a provider change outside this tab), normalize it
  // once through the shared language resolver.
  useEffect(() => {
    if (!settingsData || !providersQueryData) return;
    if (!activeLanguageProvider || !resolvedProviderLanguage) return;
    const currentLanguage = String(values.language ?? "");
    if (currentLanguage === resolvedProviderLanguage) {
      lastLanguageSyncRef.current = "";
      return;
    }
    const syncKey = `${activeLanguageProvider.id}:${currentLanguage}:${resolvedProviderLanguage}`;
    if (lastLanguageSyncRef.current === syncKey) return;
    lastLanguageSyncRef.current = syncKey;
    void enqueueWrite(() =>
      applyPatch({ language: resolvedProviderLanguage }, { notify: false }),
    );
  }, [
    settingsData,
    providersQueryData,
    activeLanguageProvider,
    resolvedProviderLanguage,
    values.language,
    applyPatch,
    enqueueWrite,
  ]);

  const setValue = useCallback(
    (key: string, value: unknown, options?: SetSettingOptions) =>
      enqueueWrite(() => applyPatch({ [key]: value }, options)),
    [applyPatch, enqueueWrite],
  );

  const setValues = useCallback(
    (patch: Record<string, unknown>, options?: SetSettingOptions) =>
      enqueueWrite(() => applyPatch(patch, options)),
    [applyPatch, enqueueWrite],
  );

  const setIntegrationValue = useCallback(
    (
      integration: string,
      field: string,
      value: unknown,
      options?: SetSettingOptions & { entryExtra?: Record<string, unknown> },
    ) =>
      enqueueWrite(async () => {
        const current = readSettings(queryClient);
        const integrations = (current.integrations ?? {}) as Record<
          string,
          Record<string, unknown>
        >;
        const entry = integrations[integration] ?? {};
        if (settingValuesEqual(entry[field], value) && !options?.entryExtra) return true;
        const next = {
          ...integrations,
          [integration]: { ...entry, [field]: value, ...(options?.entryExtra ?? {}) },
        };
        // Integrations are one nested object; persist it whole through the
        // same pipeline, notifying once per field.
        return applyPatch({ integrations: next }, options, [
          `integrations.${integration}.${field}`,
        ]);
      }),
    [queryClient, applyPatch, enqueueWrite],
  );

  const resetAll = useCallback(async () => {
    try {
      const res = await api.resetSettings();
      queryClient.setQueryData<SettingsResponse>(["settings"], res);
      await queryClient.invalidateQueries({ queryKey: ["providers"] });
      success("All settings reset to defaults.");
      return true;
    } catch (err) {
      toastError(
        "Could not reset settings",
        { description: err instanceof Error ? err.message : undefined },
      );
      return false;
    }
  }, [queryClient, success, toastError]);

  const getValue = useCallback(
    (key: string) => values[key] ?? schemaByKey.get(key)?.default,
    [values, schemaByKey],
  );

  const isModified = useCallback(
    (item: SettingSchemaItem, value?: unknown) =>
      isModifiedFromDefault(item, value === undefined ? values[item.key] : value),
    [values],
  );

  const contextValue = useMemo<SettingsContextValue>(
    () => ({
      values,
      schemaByKey,
      schema,
      sections,
      categories,
      isLoading,
      getValue,
      isModified,
      setValue,
      setValues,
      setIntegrationValue,
      resetAll,
    }),
    [
      values,
      schemaByKey,
      schema,
      sections,
      categories,
      isLoading,
      getValue,
      isModified,
      setValue,
      setValues,
      setIntegrationValue,
      resetAll,
    ],
  );

  return <SettingsContext.Provider value={contextValue}>{children}</SettingsContext.Provider>;
}

/**
 * Access the shared settings store. Must be used inside `SettingsProvider`.
 */
export function useSettings(): SettingsContextValue {
  const ctx = useContext(SettingsContext);
  if (!ctx) throw new Error("useSettings must be used inside SettingsProvider");
  return ctx;
}
