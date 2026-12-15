import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  ExternalLink,
  Eye,
  EyeOff,
  KeyRound,
  Loader2,
  PlugZap,
  Plus,
  Trash2,
} from "lucide-react";
import { api, type ApiProviderPreset, type ProviderDescriptor } from "../../api/client";
import { invalidateProviders } from "../../lib/queryInvalidation";
import { useToast } from "../../lib/toast";
import {
  Alert,
  Button,
  Dropdown,
  Input,
  Modal,
  ModalFooter,
  Switch,
  useDialog,
} from "../ui";

interface ApiProviderModalProps {
  open: boolean;
  onClose: () => void;
  presets: ApiProviderPreset[];
  editingProvider?: ProviderDescriptor | null;
  /**
   * Preset to prefill when configuring a new provider from its Models
   * card. The modal itself never lists presets - cards live in Models >
   * API providers; this pop-up only configures one provider (a preset, an
   * edit, or a custom OpenAI-compatible endpoint).
   */
  configurePreset?: ApiProviderPreset | null;
  onSaved?: (providerId: string, modelId?: string) => void;
}

export function ApiProviderModal({
  open,
  onClose,
  presets,
  editingProvider,
  configurePreset = null,
  onSaved,
}: ApiProviderModalProps) {
  const queryClient = useQueryClient();
  const { confirm } = useDialog();
  const { success, error: toastError } = useToast();

  const [id, setId] = useState("");
  const [name, setName] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [description, setDescription] = useState("");
  const [defaultModel, setDefaultModel] = useState("");
  const [defaultVoice, setDefaultVoice] = useState("alloy");
  // Known catalogue (preset lists, then API-fetched lists after Test &
  // Fetch). The default model is picked from a dropdown built on this
  // list. There is deliberately no Default Voice field: voices are
  // chosen in the Voices tab; the saved config's default voice is simply
  // the first known/fetched voice. Comma-separated fields survive only
  // as an advanced fallback for providers that cannot list theirs.
  const [knownModels, setKnownModels] = useState<
    { id: string; name?: string; description?: string }[]
  >([]);
  const [knownVoices, setKnownVoices] = useState<string[]>([]);
  const [manualModelsText, setManualModelsText] = useState("");
  const [manualVoicesText, setManualVoicesText] = useState("");
  const [fetchedCatalogue, setFetchedCatalogue] = useState(false);
  const [timeoutSec, setTimeoutSec] = useState("60");
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [enabled, setEnabled] = useState(true);
  const [presetKey, setPresetKey] = useState("");
  const [adapterId, setAdapterId] = useState("openai-compatible");
  const [maxChars, setMaxChars] = useState(0);
  const [showApiKey, setShowApiKey] = useState(false);

  const [testResult, setTestResult] = useState<{
    ok: boolean;
    message: string;
  } | null>(null);
  const [testing, setTesting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [removing, setRemoving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setError(null);
    setTestResult(null);

    setShowApiKey(false);
    if (editingProvider) {
      setId(editingProvider.id);
      setName(editingProvider.name);
      setBaseUrl(editingProvider.base_url || "");
      setApiKey("");
      setDescription(editingProvider.description || "");
      setDefaultModel(editingProvider.default_model || "");
      setDefaultVoice(editingProvider.default_voice || "alloy");
      setKnownModels(editingProvider.models ?? []);
      setKnownVoices((editingProvider.voices ?? []).map((v) => v.id));
      setManualModelsText("");
      setManualVoicesText("");
      setFetchedCatalogue(false);
      setTimeoutSec(String(editingProvider.timeout ?? 60));
      setEnabled(editingProvider.enabled !== false);
      setPresetKey(editingProvider.preset || "");
      setAdapterId(editingProvider.adapter || "openai-compatible");
      setMaxChars(editingProvider.max_chars ?? 0);
    } else if (configurePreset) {
      applyPreset(configurePreset);
    } else {
      // No preset chosen: a custom OpenAI-compatible endpoint.
      setId("custom_api");
      setName("Custom API");
      setBaseUrl("");
      setApiKey("");
      setDescription("");
      setDefaultModel("");
      setDefaultVoice("alloy");
      setKnownModels([]);
      setKnownVoices([]);
      setManualModelsText("");
      setManualVoicesText("");
      setFetchedCatalogue(false);
      setTimeoutSec("60");
      setEnabled(true);
      setPresetKey("custom");
      setAdapterId("openai-compatible");
      setMaxChars(0);
    }

    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, editingProvider]);

  const applyPreset = (preset: ApiProviderPreset) => {
    setId(preset.id);
    setName(preset.name);
    setBaseUrl(preset.base_url);
    // The key field always starts empty: paste a plain key, or leave it
    // blank and reference the preset's environment variable instead
    // (see .env.example). Stored env references keep working unchanged.
    setApiKey("");
    setDescription(preset.description);
    setDefaultModel(preset.default_model);
    setDefaultVoice(preset.default_voice || preset.voices[0] || "alloy");
    setKnownModels(preset.models);
    setKnownVoices(preset.voices);
    setManualModelsText("");
    setManualVoicesText("");
    setFetchedCatalogue(false);
    setTimeoutSec("60");
    setEnabled(true);
    setPresetKey(preset.id);
    setAdapterId(preset.adapter || "openai-compatible");
    setMaxChars(preset.max_chars ?? 0);
    setTestResult(null);
    setError(null);
  };

  const handleTest = async () => {
    setTesting(true);
    setError(null);
    setTestResult(null);
    try {
      const res = await api.testApiProvider({
        provider_id: editingProvider?.id,
        base_url: baseUrl.trim(),
        api_key: apiKey.trim(),
        use_saved_key: Boolean(editingProvider),
        adapter: adapterId,
        preset: presetKey,
      });
      setTestResult({ ok: res.ok, message: res.message });
      if (res.ok) {
        setFetchedCatalogue(true);
        if (res.models.length > 0) {
          // The fetched catalogue is authoritative: replace (not merge)
          // so stale non-TTS entries from earlier saves disappear.
          setKnownModels(res.models);
          if (!res.models.some((m) => m.id === defaultModel.trim())) {
            setDefaultModel(res.models[0].id);
          }
        }
        if (res.voices.length > 0) {
          setKnownVoices(res.voices);
          if (!res.voices.includes(defaultVoice.trim())) {
            setDefaultVoice(res.voices[0]);
          }
        }
      }
    } catch (err) {
      const message = err instanceof Error ? err.message : "Test failed";
      setTestResult({ ok: false, message });
      toastError(message);
    } finally {
      setTesting(false);
    }
  };

  const handleRemove = async () => {
    if (!editingProvider) return;
    const ok = await confirm({
      title: `Remove "${editingProvider.name}"?`,
      description: "This API provider and its saved settings will be removed.",
      confirmLabel: "Remove Provider",
      destructive: true,
    });
    if (!ok) return;
    setRemoving(true);
    setError(null);
    try {
      await api.deleteApiProvider(editingProvider.id);
      await invalidateProviders(queryClient);
      success(`Removed ${editingProvider.name}.`);
      onClose();
    } catch (err) {
      const message =
        err instanceof Error ? err.message : `Could not remove ${editingProvider.name}.`;
      setError(message);
      toastError(message);
    } finally {
      setRemoving(false);
    }
  };

  const handleSaveVisual = async () => {
    setError(null);
    setSaving(true);
    try {
      const parseManualList = (text: string) =>
        text
          .split(",")
          .map((s) => s.trim())
          .filter(Boolean);
      const modelsList: { id: string; name: string; description?: string }[] = (
        knownModels.length > 0
          ? knownModels.map((m) => ({ id: m.id, name: m.name || m.id, description: m.description || "" }))
          : parseManualList(manualModelsText).map((mid) => ({ id: mid, name: mid }))
      );
      const voicesList =
        knownVoices.length > 0 ? [...knownVoices] : parseManualList(manualVoicesText);

      const resolvedModel = defaultModel.trim() || modelsList[0]?.id || "tts-1";
      const resolvedVoice =
        defaultVoice.trim() ||
        voicesList[0] ||
        (adapterId === "openai-compatible" ? "alloy" : "");
      if (resolvedModel && !modelsList.some((m) => m.id === resolvedModel)) {
        modelsList.unshift({ id: resolvedModel, name: resolvedModel, description: "" });
      }
      if (resolvedVoice && !voicesList.includes(resolvedVoice)) {
        voicesList.unshift(resolvedVoice);
      }

      await api.saveApiProvider({
        id: id.trim(),
        name: name.trim() || id.trim(),
        base_url: baseUrl.trim(),
        api_key: apiKey.trim(),
        description: description.trim(),
        default_model: resolvedModel,
        default_voice: resolvedVoice,
        models: modelsList.length > 0 ? modelsList : [{ id: resolvedModel, name: resolvedModel }],
        voices: voicesList.length > 0 ? voicesList : [resolvedVoice],
        timeout: Number(timeoutSec) || 60,
        enabled,
        preset: presetKey,
        adapter: adapterId,
        max_chars: maxChars,
      });

      await invalidateProviders(queryClient);
      onSaved?.(id.trim(), resolvedModel);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save provider");
    } finally {
      setSaving(false);
    }
  };

  const presetEnvHint = presets.find((p) => p.id === presetKey)?.env_hint || "";

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={
        editingProvider
          ? `Edit Provider · ${editingProvider.name}`
          : configurePreset
            ? `Configure ${configurePreset.name}`
            : "Add Custom API Provider"
      }
      subtitle="Configure one speech provider. Presets live as cards in Models > API providers; this pop-up is for a custom OpenAI-compatible endpoint unless a preset was chosen there."
      maxWidth="max-w-2xl"
      footer={
        <ModalFooter
          start={
            editingProvider ? (
              <Button
                size="sm"
                variant="ghost"
                className="text-[var(--c-danger)] hover:text-[var(--c-danger)]"
                disabled={saving || removing}
                onClick={() => void handleRemove()}
              >
                <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                {removing ? "Removing..." : "Remove"}
              </Button>
            ) : undefined
          }
        >
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button
            variant="primary"
            disabled={saving || removing || !id.trim() || !baseUrl.trim()}
            onClick={() => void handleSaveVisual()}
          >
            <Plus className="h-3.5 w-3.5" aria-hidden="true" />
            {saving ? "Saving..." : editingProvider ? "Save Changes" : "Add Provider"}
          </Button>
        </ModalFooter>
      }
    >
      <div className="space-y-4">

        {error && <Alert tone="danger">{error}</Alert>}

        <div className="space-y-4">
          {(() => {
            const activePreset = presets.find((p) => p.id === presetKey);
            if (!activePreset) return null;
            return (
              <div className="space-y-2 rounded-md border border-[var(--c-border)] bg-[var(--c-elevated)]/45 px-3.5 py-3 text-xs leading-relaxed text-[var(--c-ink-2)]">
                {activePreset.key_help && (
                  <p>
                    {activePreset.key_help}{" "}
                    {activePreset.key_url && (
                      <a
                        href={activePreset.key_url}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 font-medium text-[var(--c-accent)] hover:underline"
                      >
                        Get an API key
                        <ExternalLink className="h-3 w-3" aria-hidden="true" />
                      </a>
                    )}
                  </p>
                )}
                {activePreset.local_note && <p>{activePreset.local_note}</p>}
                {!!activePreset.max_chars && activePreset.max_chars < 3800 && (
                  <p>
                    Long text is sent in chunks of at most {activePreset.max_chars}{" "}
                    {activePreset.id === "google_cloud" ? "bytes" : "characters"} per request,
                    automatically.
                  </p>
                )}
                {activePreset.common_errors && activePreset.common_errors.length > 0 && (
                  <ul className="list-disc space-y-0.5 pl-4">
                    {activePreset.common_errors.map((err) => (
                      <li key={`${err.status}-${err.fix}`}>
                        <span className="font-medium text-[var(--c-ink)]">{err.status}:</span>{" "}
                        {err.fix}
                      </li>
                    ))}
                  </ul>
                )}
                {activePreset.docs_url && (
                  <p>
                    <a
                      href={activePreset.docs_url}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex items-center gap-1 font-medium text-[var(--c-accent)] hover:underline"
                    >
                      Official documentation
                      <ExternalLink className="h-3 w-3" aria-hidden="true" />
                    </a>
                  </p>
                )}
              </div>
            );
          })()}

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <label className="space-y-1">
                <span className="text-xs font-medium text-[var(--c-ink-2)]">Provider ID</span>
                <Input
                  value={id}
                  disabled={Boolean(editingProvider)}
                  onChange={(e) => setId(e.target.value)}
                  placeholder="e.g. openai, kokoro_local"
                  aria-label="Provider ID"
                  className="font-mono text-xs"
                />
              </label>

              <label className="space-y-1">
                <span className="text-xs font-medium text-[var(--c-ink-2)]">Display Name</span>
                <Input
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="e.g. OpenAI"
                  aria-label="Display Name"
                />
              </label>

              <label className="space-y-1 sm:col-span-2">
                <span className="text-xs font-medium text-[var(--c-ink-2)]">
                  API Base URL
                </span>
                <Input
                  value={baseUrl}
                  onChange={(e) => {
                    setBaseUrl(e.target.value);
                    setTestResult(null);
                  }}
                  placeholder="https://api.openai.com/v1 or http://localhost:8880/v1"
                  aria-label="API Base URL"
                  className="font-mono text-xs"
                />
              </label>

              <label className="space-y-1 sm:col-span-2">
                <div className="flex items-center justify-between">
                  <span className="flex items-center gap-1 text-xs font-medium text-[var(--c-ink-2)]">
                    <KeyRound className="h-3 w-3" />
                    API Key or Env Reference
                  </span>
                </div>
                <div className="relative">
                  <Input
                    type={showApiKey ? "text" : "password"}
                    value={apiKey}
                    onChange={(e) => setApiKey(e.target.value)}
                    placeholder={
                      editingProvider?.has_api_key
                        ? `Saved: ${editingProvider.api_key_masked}`
                        : presetEnvHint
                          ? `Paste API key, or set ${presetEnvHint} in .env`
                          : "Paste API key (leave empty if no key is needed)"
                    }
                    aria-label="API Key or Env Reference"
                    className="pr-10 font-mono text-xs"
                    autoComplete="off"
                  />
                  <button
                    type="button"
                    onClick={() => setShowApiKey((v) => !v)}
                    aria-label={showApiKey ? "Hide API key" : "Show API key"}
                    title={showApiKey ? "Hide API key" : "Show API key"}
                    className="absolute right-1.5 top-1/2 flex h-7 min-h-[44px] w-7 min-w-[44px] -translate-y-1/2 cursor-pointer items-center justify-center rounded-sm text-[var(--c-ink-3)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] ds-focus sm:min-h-0 sm:min-w-0"
                  >
                    {showApiKey ? (
                      <EyeOff className="h-4 w-4" aria-hidden="true" />
                    ) : (
                      <Eye className="h-4 w-4" aria-hidden="true" />
                    )}
                  </button>
                </div>
                <span className="block text-[11px] text-[var(--c-ink-3)]">
                  Paste a plain API key, or keep it out of the UI by setting the matching
                  variable in your .env file (see .env.example) and referencing that variable
                  here instead. Leave blank for local servers that need no key.
                </span>
              </label>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <label className="space-y-1 sm:col-span-2">
                <span className="text-xs font-medium text-[var(--c-ink-2)]">Default Model</span>
                <div className="flex gap-2">
                  <div className="min-w-0 flex-1">
                    {knownModels.length > 0 ? (
                      <Dropdown
                        value={defaultModel}
                        onValueChange={setDefaultModel}
                        ariaLabel="Default Model"
                        options={[
                          ...(defaultModel.trim() && !knownModels.some((m) => m.id === defaultModel)
                            ? [{ value: defaultModel, label: defaultModel }]
                            : []),
                          ...knownModels.map((m) => ({
                            value: m.id,
                            label: m.name || m.id,
                          })),
                        ]}
                      />
                    ) : (
                      <Input
                        value={defaultModel}
                        onChange={(e) => setDefaultModel(e.target.value)}
                        placeholder="gpt-4o-mini-tts"
                        aria-label="Default Model"
                        className="font-mono text-xs"
                      />
                    )}
                  </div>
                  <Button
                    type="button"
                    variant="secondary"
                    className="shrink-0"
                    disabled={testing || !baseUrl.trim()}
                    onClick={() => void handleTest()}
                  >
                    {testing ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" aria-hidden="true" />
                    ) : (
                      <PlugZap className="h-3.5 w-3.5 text-[var(--c-api)]" aria-hidden="true" />
                    )}
                    Test &amp; Fetch
                  </Button>
                </div>
              </label>

            </div>
            <p className="text-[11px] text-[var(--c-ink-3)]">
              {fetchedCatalogue
                ? `Fetched from the provider: ${knownModels.length} models, ${knownVoices.length} voices.`
                : "Use Test & Fetch to load this provider's models and voices automatically."}
            </p>

            {testResult && (
              <Alert
                tone={testResult.ok ? "success" : "danger"}
                className={testResult.ok ? "text-[var(--c-success)]" : undefined}
              >
                {testResult.message}
              </Alert>
            )}

            <div className="flex items-center justify-between gap-3 rounded-md border border-[var(--c-border)] px-3.5 py-2.5">
              <div>
                <div className="text-xs font-medium text-[var(--c-ink)]">Enable Provider</div>
                <div className="text-[11px] text-[var(--c-ink-3)]">
                  Show this provider and its voices in the Voice Picker.
                </div>
              </div>
              <Switch
                checked={enabled}
                onChange={setEnabled}
                label="Enable Provider"
              />
            </div>

            <div className="border-t border-[var(--c-border)] pt-3">
              <button
                type="button"
                onClick={() => setShowAdvanced((v) => !v)}
                aria-expanded={showAdvanced}
                aria-controls="api-provider-advanced-options"
                className="inline-flex min-h-[44px] cursor-pointer items-center rounded-xs text-xs font-medium text-[var(--c-ink-2)] hover:text-[var(--c-ink)] ds-focus sm:min-h-0"
              >
                {showAdvanced ? "Hide Advanced Options" : "Show Advanced Options (Description & Timeout)"}
              </button>
              {showAdvanced && (
                <div id="api-provider-advanced-options" className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <label className="space-y-1 sm:col-span-2">
                    <span className="text-xs font-medium text-[var(--c-ink-2)]">
                      Description (optional)
                    </span>
                    <Input
                      value={description}
                      onChange={(e) => setDescription(e.target.value)}
                      placeholder="Short note shown in provider details"
                      aria-label="Description (optional)"
                    />
                  </label>
                  <label className="space-y-1">
                    <span className="text-xs font-medium text-[var(--c-ink-2)]">
                      Request Timeout (seconds)
                    </span>
                    <Input
                      type="number"
                      min={5}
                      max={300}
                      value={timeoutSec}
                      onChange={(e) => setTimeoutSec(e.target.value)}
                      aria-label="Request Timeout (seconds)"
                      className="font-mono text-xs"
                    />
                  </label>
                  {knownModels.length === 0 && (
                    <label className="space-y-1 sm:col-span-2">
                      <span className="text-xs font-medium text-[var(--c-ink-2)]">
                        Models (comma-separated)
                      </span>
                      <Input
                        value={manualModelsText}
                        onChange={(e) => setManualModelsText(e.target.value)}
                        placeholder="gpt-4o-mini-tts, tts-1, tts-1-hd"
                        aria-label="Models (comma-separated)"
                        className="font-mono text-xs"
                      />
                      <span className="block text-[11px] text-[var(--c-ink-3)]">
                        Only needed when this provider cannot list its models. Test &amp; Fetch
                        fills the dropdowns automatically when it can.
                      </span>
                    </label>
                  )}
                  {knownVoices.length === 0 && (
                    <label className="space-y-1 sm:col-span-2">
                      <span className="text-xs font-medium text-[var(--c-ink-2)]">
                        Voices (comma-separated)
                      </span>
                      <Input
                        value={manualVoicesText}
                        onChange={(e) => setManualVoicesText(e.target.value)}
                        placeholder="alloy, nova, onyx, shimmer"
                        aria-label="Voices (comma-separated)"
                        className="font-mono text-xs"
                      />
                      <span className="block text-[11px] text-[var(--c-ink-3)]">
                        Only needed when this provider cannot list its voices.
                      </span>
                    </label>
                  )}
                </div>
              )}
            </div>

        </div>
      </div>
    </Modal>
  );
}
