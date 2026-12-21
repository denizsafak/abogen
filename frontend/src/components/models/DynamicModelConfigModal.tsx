import { useEffect, useMemo, useRef, useState } from "react";
import type {
  ModelConfigSchema,
  ModelConfigSchemaResponse,
  ModelOptionDescriptor,
  ProviderDescriptor,
} from "../../api/types";
import { api } from "../../api/client";
import { useToast } from "../../lib/toast";
import {
  type ConfigTabId,
  controlKindForOption,
  defaultValueForOption,
  filterModelConfigSchema,
  formatOptionDefault,
  groupModelOptions,
  hasExplicitDefault,
  hasSessionOptionChanges,
  optionChoices,
  optionRangeLabel,
  optionStep,
  validateConfigValues,
} from "../../lib/modelConfigSchema";
import { FileBrowserModal } from "../FileBrowserModal";
import {
  Alert,
  Badge,
  Button,
  Dropdown,
  Input,
  Modal,
  ModalFooter,
  RestoreDefaultButton,
  Slider,
  Switch,
  Textarea,
  UnderlineTabs,
  cn,
} from "../ui";

export interface DynamicModelConfigModalProps {
  provider: ProviderDescriptor | null;
  open: boolean;
  onClose: () => void;
}

const TAB_LABELS: Record<ConfigTabId, string> = {
  generation: "Generation & Quality",
  session_advanced: "Session & Advanced",
};

type ScopeName = "request" | "session" | "load";

function overrideKey(scope: ScopeName, key: string): string {
  return `${scope}:${key}`;
}

function scopeForOption(option: ModelOptionDescriptor): ScopeName {
  if (option.scope === "session") return "session";
  if (option.scope === "load") return "load";
  return "request";
}

function initialOverrides(
  schema: ModelConfigSchema,
  saved: ModelConfigSchemaResponse["config"],
): {
  overrides: Record<string, unknown>;
  request: Record<string, unknown>;
  session: Record<string, unknown>;
  load: Record<string, unknown>;
} {
  const overrides: Record<string, unknown> = {};
  const request: Record<string, unknown> = {};
  const session: Record<string, unknown> = {};
  const load: Record<string, unknown> = {};
  const validKeys = new Set<string>();
  for (const option of schema.request_options ?? []) validKeys.add(`request:${option.key}`);
  for (const option of schema.session_options ?? []) validKeys.add(`session:${option.key}`);
  for (const option of schema.load_options ?? []) validKeys.add(`load:${option.key}`);
  for (const [key, value] of Object.entries(saved.request_options ?? {})) {
    if (validKeys.has(`request:${key}`)) {
      overrides[`request:${key}`] = value;
      request[key] = value;
    }
  }
  for (const [key, value] of Object.entries(saved.session_options ?? {})) {
    if (validKeys.has(`session:${key}`)) {
      overrides[`session:${key}`] = value;
      session[key] = value;
    }
  }
  for (const [key, value] of Object.entries(saved.load_options ?? {})) {
    if (validKeys.has(`load:${key}`)) {
      overrides[`load:${key}`] = value;
      load[key] = value;
    }
  }
  return { overrides, request, session, load };
}

function configFromOverrides(
  options: ModelOptionDescriptor[],
  overrides: Record<string, unknown>,
) {
  const requestValues: Record<string, unknown> = {};
  const sessionValues: Record<string, unknown> = {};
  const loadValues: Record<string, unknown> = {};
  for (const option of options) {
    const scope = scopeForOption(option);
    const key = overrideKey(scope, option.key);
    if (!(key in overrides)) continue;
    const value = overrides[key];
    if (value === undefined) continue;
    if (scope === "request") requestValues[option.key] = value;
    else if (scope === "session") sessionValues[option.key] = value;
    else loadValues[option.key] = value;
  }
  return {
    request_options: requestValues,
    session_options: sessionValues,
    load_options: loadValues,
  };
}

/**
 * One schema-driven configuration popup for every audio.cpp model family.
 *
 * Controls are generated from the Abogen-compatible model JSON descriptors,
 * values are stored only when explicitly overridden, and fields are grouped
 * into Generation & Quality and Session & Advanced sections. Options Abogen
 * already manages (language, voice, speed, text, chunking, reference inputs,
 * streaming and phonemizer provisioning) are filtered by the backend schema.
 */
export function DynamicModelConfigModal({
  provider: providerProp,
  open,
  onClose,
}: DynamicModelConfigModalProps) {
  const { success, error: toastError } = useToast();
  const [schemaResponse, setSchemaResponse] =
    useState<ModelConfigSchemaResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [activeTab, setActiveTab] = useState<ConfigTabId>("generation");
  const [overrides, setOverrides] = useState<Record<string, unknown>>({});
  const [baselineRequest, setBaselineRequest] = useState<Record<string, unknown>>({});
  const [initialSession, setInitialSession] = useState<Record<string, unknown>>({});
  const [initialLoad, setInitialLoad] = useState<Record<string, unknown>>({});
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [filePicker, setFilePicker] = useState<{
    option: ModelOptionDescriptor;
    scope: ScopeName;
  } | null>(null);
  const providerRef = useRef<ProviderDescriptor | null>(providerProp);
  if (providerProp) providerRef.current = providerProp;
  const provider = providerProp ?? providerRef.current;

  useEffect(() => {
    if (!open || !provider) return;
    let cancelled = false;
    setLoading(true);
    setLoadError(null);
    setSchemaResponse(null);
    setFieldErrors({});
    setActiveTab("generation");
    api
      .getModelConfigSchema(provider.id, provider.default_model || "", false)
      .then((response) => {
        if (cancelled) return;
        const schema = filterModelConfigSchema(response.schema);
        const seeded = initialOverrides(schema, response.config);
        const schemaTabs = groupModelOptions(schema);
        setSchemaResponse(response);
        setOverrides(seeded.overrides);
        setBaselineRequest(seeded.request);
        setInitialSession(seeded.session);
        setInitialLoad(seeded.load);
        if (schemaTabs[0]) setActiveTab(schemaTabs[0].id);
        setLoading(false);
      })
      .catch((err) => {
        if (cancelled) return;
        setLoadError(
          err instanceof Error ? err.message : "Could not load the model schema.",
        );
        setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, provider?.id, provider?.default_model]);

  const schema = useMemo(
    () =>
      schemaResponse?.schema
        ? filterModelConfigSchema(schemaResponse.schema)
        : null,
    [schemaResponse],
  );
  const tabs = useMemo(
    () => (schema ? groupModelOptions(schema) : []),
    [schema],
  );
  const activeTabMeta = tabs.find((tab) => tab.id === activeTab) ?? tabs[0];
  const allOptions = useMemo(
    () => (schema ? [...schema.request_options, ...schema.session_options, ...schema.load_options] : []),
    [schema],
  );

  if (!provider) return null;

  const setOptionValue = (option: ModelOptionDescriptor, value: unknown) => {
    const scope = scopeForOption(option);
    const key = overrideKey(scope, option.key);
    setOverrides((prev) => ({ ...prev, [key]: value }));
    const liveError =
      controlKindForOption(option) === "json"
        ? validateConfigValues([option], { [option.key]: value })[option.key] ?? ""
        : "";
    setFieldErrors((prev) => {
      if (!liveError && !(key in prev)) return prev;
      const next = { ...prev };
      if (liveError) next[key] = liveError;
      else delete next[key];
      return next;
    });
  };

  const resetOption = (option: ModelOptionDescriptor) => {
    const scope = scopeForOption(option);
    const key = overrideKey(scope, option.key);
    setOverrides((prev) => {
      if (!(key in prev)) return prev;
      const next = { ...prev };
      delete next[key];
      return next;
    });
    setFieldErrors((prev) => {
      if (!(key in prev)) return prev;
      const next = { ...prev };
      delete next[key];
      return next;
    });
  };

  const resetAll = () => {
    setOverrides({});
    setFieldErrors({});
  };

  const save = async () => {
    if (!schema) return;
    const errors: Record<string, string> = {};
    for (const option of allOptions) {
      const scope = scopeForOption(option);
      const key = overrideKey(scope, option.key);
      if (!(key in overrides)) continue;
      const value = overrides[key];
      const result = validateConfigValues([option], { [option.key]: value });
      if (result[option.key]) errors[key] = result[option.key];
    }
    if (Object.keys(errors).length > 0) {
      setFieldErrors(errors);
      return;
    }
    const built = configFromOverrides(allOptions, overrides);
    setSaving(true);
    try {
      const response = await api.saveModelConfig(provider.id, {
        variant_id: schema.variant_id || schema.model_id || provider.default_model || "",
        request_options: built.request_options,
        session_options: built.session_options,
        load_options: built.load_options,
      });
      if (response.reloaded) {
        success(`${schema.display_name || provider.name} configuration saved and the active model reloaded.`);
      } else if (response.session_reload_required) {
        success(`${schema.display_name || provider.name} configuration saved. Session options apply the next time the model loads.`);
      } else {
        success(`${schema.display_name || provider.name} configuration saved.`);
      }
      onClose();
    } catch (err) {
      const detail = (err as { detail?: unknown })?.detail;
      const message =
        typeof detail === "object" && detail && "errors" in detail
          ? Object.values((detail as { errors: Record<string, string> }).errors).join(" ")
          : err instanceof Error
            ? err.message
            : "Failed to save model configuration.";
      toastError(message);
    } finally {
      setSaving(false);
    }
  };

  const buildOverrides: Record<string, unknown> = overrides;
  const builtPreview = schema
    ? configFromOverrides(allOptions, buildOverrides)
    : { request_options: {}, session_options: {}, load_options: {} };
  const sessionChanged = schema
    ? hasSessionOptionChanges(initialSession, builtPreview.session_options) ||
      hasSessionOptionChanges(initialLoad, builtPreview.load_options)
    : false;
  const requestChanged = schema
    ? JSON.stringify(baselineRequest) !== JSON.stringify(builtPreview.request_options)
    : false;
  const hasChanges = sessionChanged || requestChanged;
  const hasAnyOverrides = Object.keys(overrides).length > 0;

  const applyParsedField = (
    option: ModelOptionDescriptor,
    _scope: ScopeName,
    raw: string,
  ) => {
    const kind = controlKindForOption(option);
    if (kind === "number" || kind === "slider") {
      const numeric = option.type === "int" ? parseInt(raw, 10) : Number(raw);
      setOptionValue(option, Number.isFinite(numeric) ? numeric : raw);
    } else if (kind === "json") {
      setOptionValue(option, raw);
    } else {
      setOptionValue(option, raw);
    }
  };

  const renderField = (option: ModelOptionDescriptor) => {
    const scope = scopeForOption(option);
    const key = overrideKey(scope, option.key);
    const isOverridden = key in overrides;
    const value = overrides[key];
    const kind = controlKindForOption(option);
    const fallbackDefault = defaultValueForOption(option);
    const error = fieldErrors[key] ?? "";
    const choices = optionChoices(option);
    const isSessionScoped = scope !== "request";
    const helper = [
      option.description,
      `Default: ${formatOptionDefault(option)}`,
      optionRangeLabel(option) ? `Range: ${optionRangeLabel(option)}` : "",
    ]
      .filter(Boolean)
      .join(" | ");

    const labelRow = (
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-center gap-1.5">
          <span className="text-[13px] font-medium text-[var(--c-ink)]">
            {option.label || option.key}
          </span>
          {isSessionScoped && (
            <Badge tone="neutral" className="text-[10px]">
              Applies on model reload
            </Badge>
          )}
          {option.required && (
            <Badge tone="warning" className="text-[10px]">
              Required
            </Badge>
          )}
          {!hasExplicitDefault(option) && (
            <Badge tone="neutral" className="text-[10px]">
              Model default
            </Badge>
          )}
        </div>
        <div className="flex items-center gap-1.5">
          {isOverridden && (
            <span className="text-[10.5px] font-medium text-[var(--c-accent)]">
              Overridden
            </span>
          )}
          <RestoreDefaultButton
            title={option.label || option.key}
            visible={isOverridden}
            onRestore={() => resetOption(option)}
          />
        </div>
      </div>
    );

    let control: React.ReactNode = null;
    if (kind === "toggle") {
      const checked = isOverridden ? Boolean(value) : Boolean(defaultValueForOption(option));
      control = (
        <div className="flex items-center justify-end gap-3">
          <span className="text-[11px] text-[var(--c-ink-3)]">
            {isOverridden ? "" : `Default: ${formatOptionDefault(option)}`}
          </span>
          <Switch
            checked={checked}
            onChange={(next) => setOptionValue(option, next)}
            label={option.label || option.key}
          />
        </div>
      );
    } else if (kind === "dropdown") {
      const current = isOverridden ? String(value ?? "") : "";
      control = (
        <Dropdown
          value={current}
          onValueChange={(next) => {
            if (next === "") resetOption(option);
            else setOptionValue(option, next);
          }}
          ariaLabel={option.label || option.key}
          options={[
            ...(option.allow_model_default !== false
              ? [
                  {
                    value: "",
                    label: `Model default (${formatOptionDefault(option)})`,
                  },
                ]
              : []),
            ...choices.map((choice) => ({
              value: choice,
              label:
                hasExplicitDefault(option) && String(option.default) === choice ? (
                  <span className="inline-flex items-center gap-1.5">
                    {choice}
                    <Badge tone="neutral" className="text-[10px]">
                      Default
                    </Badge>
                  </span>
                ) : (
                  choice
                ),
            })),
          ]}
        />
      );
    } else if (kind === "slider") {
      const min = Number(option.min ?? 0);
      const max = Number(option.max ?? 100);
      const numericValue = Number(
        isOverridden
          ? value
          : typeof fallbackDefault === "number"
            ? fallbackDefault
            : min,
      );
      const safeValue = Number.isFinite(numericValue)
        ? Math.min(max, Math.max(min, numericValue))
        : min;
      const step = optionStep(option);
      control = (
        <div className="space-y-1.5">
          <div className="flex items-center gap-2.5">
            <Slider
              min={min}
              max={max}
              step={step}
              value={safeValue}
              label={option.label || option.key}
              aria-label={option.label || option.key}
              onChange={(event) => {
                const num = Number(event.target.value);
                setOptionValue(
                  option,
                  option.type === "int" ? Math.round(num) : num,
                );
              }}
              className="flex-1"
            />
            <Input
              type="number"
              min={min}
              max={max}
              step={step}
              value={String(
                option.type === "int"
                  ? Math.round(safeValue)
                  : Number(safeValue.toFixed(4)),
              )}
              aria-label={`${option.label || option.key} value`}
              className="w-20 font-mono text-xs tabular-nums"
              onChange={(event) => {
                const num = Number(event.target.value);
                if (!Number.isFinite(num)) return;
                setOptionValue(
                  option,
                  option.type === "int" ? Math.round(num) : num,
                );
              }}
            />
          </div>
        </div>
      );
    } else if (kind === "number") {
      control = (
        <Input
          type="number"
          min={option.min ?? undefined}
          max={option.max ?? undefined}
          step={optionStep(option)}
          value={
            isOverridden && value !== undefined && value !== null
              ? String(value)
              : ""
          }
          placeholder={formatOptionDefault(option)}
          aria-label={option.label || option.key}
          onChange={(event) => applyParsedField(option, scope, event.target.value)}
        />
      );
    } else if (kind === "json") {
      const jsonText =
        isOverridden && value !== undefined
          ? typeof value === "string"
            ? value
            : JSON.stringify(value, null, 2)
          : "";
      control = (
        <Textarea
          rows={4}
          value={jsonText}
          placeholder={formatOptionDefault(option)}
          aria-label={option.label || option.key}
          className={cn("font-mono text-xs", error && "border-[var(--c-danger)]")}
          onChange={(event) => applyParsedField(option, scope, event.target.value)}
        />
      );
    } else if (kind === "textarea") {
      control = (
        <Textarea
          rows={3}
          value={isOverridden && value !== undefined && value !== null ? String(value) : ""}
          placeholder={formatOptionDefault(option)}
          aria-label={option.label || option.key}
          onChange={(event) => setOptionValue(option, event.target.value)}
        />
      );
    } else if (kind === "path" || kind === "audio_path") {
      control = (
        <div className="flex flex-wrap items-center gap-2">
          <Input
            value={isOverridden && value !== undefined && value !== null ? String(value) : ""}
            placeholder={formatOptionDefault(option)}
            aria-label={option.label || option.key}
            className="min-w-0 flex-1 font-mono text-xs"
            onChange={(event) => setOptionValue(option, event.target.value)}
          />
          <Button
            size="sm"
            variant="secondary"
            onClick={() => setFilePicker({ option, scope })}
          >
            Browse...
          </Button>
        </div>
      );
    } else {
      control = (
        <Input
          value={isOverridden && value !== undefined && value !== null ? String(value) : ""}
          placeholder={formatOptionDefault(option)}
          aria-label={option.label || option.key}
          onChange={(event) => setOptionValue(option, event.target.value)}
        />
      );
    }

    return (
      <div
        key={key}
        className="space-y-1.5 border-b border-[var(--c-border)] pb-4 last:border-b-0 last:pb-0"
      >
        {labelRow}
        <p className="text-[11px] leading-relaxed text-[var(--c-ink-3)]" title={helper}>
          {helper}
        </p>
        {control}
        {error && (
          <p className="text-xs text-[var(--c-danger)]" role="alert">
            {error}
          </p>
        )}
      </div>
    );
  };

  const footer = (
    <ModalFooter
      start={
        <span className="text-[11px] text-[var(--c-ink-3)]">
          {sessionChanged
            ? "Session options changed: saving reloads the active model session."
            : hasChanges
              ? "Request options apply immediately without a reload."
              : "Only explicitly overridden values are stored."}
        </span>
      }
    >
      <Button
        variant="ghost"
        size="sm"
        disabled={!hasAnyOverrides || saving}
        onClick={resetAll}
      >
        Reset All to Defaults
      </Button>
      <Button variant="ghost" onClick={onClose} disabled={saving}>
        Cancel
      </Button>
      <Button
        variant="primary"
        disabled={saving || loading || !schema || !hasChanges}
        onClick={() => void save()}
      >
        {saving ? "Saving..." : sessionChanged ? "Save & Reload" : "Save Changes"}
      </Button>
    </ModalFooter>
  );

  return (
    <>
      <Modal
        open={open}
        onClose={onClose}
        title={`${schema?.display_name || provider.name} configuration`}
        subtitle={
          schema
            ? `${schema.family}${schema.variant_id ? ` - ${schema.variant_id}` : ""} - Abogen-compatible options from the audio.cpp model JSON schema`
            : provider.description
        }
        maxWidth="max-w-2xl"
        footer={footer}
      >
        <div className="space-y-4">
          {loading && (
            <p className="text-xs text-[var(--c-ink-3)]" role="status" aria-live="polite">
              Loading model schema...
            </p>
          )}
          {loadError && (
            <Alert tone="danger" title="Could not load model configuration">
              {loadError}
            </Alert>
          )}
          {!loading && !loadError && schema && tabs.length === 0 && (
            <p className="text-xs leading-relaxed text-[var(--c-ink-3)]">
              This model has no Abogen-configurable options. Language, voice,
              speed, text and reference inputs are controlled by Abogen.
            </p>
          )}
          {!loading && !loadError && schema && tabs.length > 0 && activeTabMeta && (
            <>
              <p className="text-[11px] leading-relaxed text-[var(--c-ink-3)]">
                Language, voice selection, per-voice directions, speed,
                reference transcripts and phonemizer paths are configured by
                Abogen and are not repeated here.
              </p>
              <UnderlineTabs
                ariaLabel="Model configuration sections"
                value={activeTabMeta.id}
                onChange={(value) => setActiveTab(value as ConfigTabId)}
                options={tabs.map((tab) => ({
                  value: tab.id,
                  label: (
                    <>
                      {tab.label || TAB_LABELS[tab.id]}
                      <span className="ml-1 font-mono text-[10px] text-[var(--c-ink-3)]">
                        {tab.options.length}
                      </span>
                    </>
                  ),
                }))}
              />
              <p className="text-[11.5px] leading-relaxed text-[var(--c-ink-2)]">
                {activeTabMeta.description}
              </p>
              <div className="space-y-4">
                {activeTabMeta.options.map(renderField)}
              </div>
            </>
          )}
        </div>
      </Modal>
      <FileBrowserModal
        open={filePicker !== null}
        mode="file"
        acceptExtensions={
          filePicker?.option.type === "audio_path"
            ? [".wav", ".mp3", ".flac", ".ogg", ".m4a"]
            : undefined
        }
        title={
          filePicker
            ? `Choose ${filePicker.option.label || filePicker.option.key}`
            : "Choose file"
        }
        onSelect={(path) => {
          if (filePicker) {
            setOptionValue(filePicker.option, path);
          }
          setFilePicker(null);
        }}
        onClose={() => setFilePicker(null)}
      />
    </>
  );
}
