import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  CheckCircle2,
  Code2,
  KeyRound,
  Loader2,
  PlugZap,
  Plus,
  Sparkles,
  Trash2,
  XCircle,
} from "lucide-react";
import { api, type ApiProviderPreset, type ProviderDescriptor } from "../../api/client";
import { Badge, Button, Input, Modal, Switch, Textarea, cn } from "../ui";

interface ApiProviderModalProps {
  open: boolean;
  onClose: () => void;
  presets: ApiProviderPreset[];
  editingProvider?: ProviderDescriptor | null;
  initialTab?: "visual" | "json";
  onSaved?: (providerId: string, modelId?: string) => void;
}

export function ApiProviderModal({
  open,
  onClose,
  presets,
  editingProvider,
  initialTab = "visual",
  onSaved,
}: ApiProviderModalProps) {
  const queryClient = useQueryClient();
  const [tab, setTab] = useState<"visual" | "json">(initialTab);

  const [id, setId] = useState("");
  const [name, setName] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [description, setDescription] = useState("");
  const [defaultModel, setDefaultModel] = useState("");
  const [defaultVoice, setDefaultVoice] = useState("alloy");
  const [modelsText, setModelsText] = useState("");
  const [voicesText, setVoicesText] = useState("alloy");
  const [timeoutSec, setTimeoutSec] = useState("60");
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [enabled, setEnabled] = useState(true);
  const [presetKey, setPresetKey] = useState("");

  const [testResult, setTestResult] = useState<{
    ok: boolean;
    message: string;
  } | null>(null);
  const [testing, setTesting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [jsonText, setJsonText] = useState("");
  const [jsonReplace, setJsonReplace] = useState(false);

  useEffect(() => {
    if (!open) return;
    setTab(initialTab);
    setError(null);
    setTestResult(null);

    if (editingProvider) {
      setId(editingProvider.id);
      setName(editingProvider.name);
      setBaseUrl(editingProvider.base_url || "");
      setApiKey("");
      setDescription(editingProvider.description || "");
      setDefaultModel(editingProvider.default_model || "");
      setDefaultVoice(editingProvider.default_voice || "alloy");
      setModelsText((editingProvider.models ?? []).map((m) => m.id).join(", "));
      setVoicesText((editingProvider.voices ?? []).map((v) => v.id).join(", "));
      setTimeoutSec(String(editingProvider.timeout ?? 60));
      setEnabled(editingProvider.enabled !== false);
      setPresetKey(editingProvider.preset || "");
    } else {
      const openai = presets[0];
      if (openai) {
        applyPreset(openai);
      } else {
        setId("custom_api");
        setName("Custom API");
        setBaseUrl("");
        setApiKey("");
        setDescription("");
        setDefaultModel("");
        setDefaultVoice("alloy");
        setModelsText("");
        setVoicesText("alloy");
        setTimeoutSec("60");
        setEnabled(true);
        setPresetKey("custom");
      }
    }

    if (initialTab === "json") {
      void api
        .exportApiProvidersConfig()
        .then((res) => setJsonText(JSON.stringify(res.config, null, 2)))
        .catch(() =>
          setJsonText(JSON.stringify({ version: 1, providers: {} }, null, 2))
        );
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, editingProvider, initialTab]);

  useEffect(() => {
    if (open && tab === "json" && !jsonText.trim()) {
      void api
        .exportApiProvidersConfig()
        .then((res) => setJsonText(JSON.stringify(res.config, null, 2)))
        .catch(() => {});
    }
  }, [open, tab, jsonText]);

  const applyPreset = (preset: ApiProviderPreset) => {
    setId(preset.id);
    setName(preset.name);
    setBaseUrl(preset.base_url);
    setApiKey(preset.env_hint ? `{env:${preset.env_hint}}` : "");
    setDescription(preset.description);
    setDefaultModel(preset.default_model);
    setDefaultVoice(preset.default_voice || preset.voices[0] || "alloy");
    setModelsText(preset.models.map((m) => m.id).join(", "));
    setVoicesText(preset.voices.join(", "));
    setTimeoutSec("60");
    setEnabled(true);
    setPresetKey(preset.id);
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
      });
      setTestResult({ ok: res.ok, message: res.message });
      if (res.ok && res.models.length > 0) {
        const merged = Array.from(
          new Set([
            ...modelsText
              .split(",")
              .map((s) => s.trim())
              .filter(Boolean),
            ...res.models.map((m) => m.id),
          ])
        );
        setModelsText(merged.join(", "));
        if (!defaultModel.trim()) setDefaultModel(res.models[0].id);
      }
      if (res.ok && res.voices.length > 0) {
        setVoicesText(res.voices.join(", "));
        if (!defaultVoice.trim()) setDefaultVoice(res.voices[0]);
      }
    } catch (err) {
      setTestResult({
        ok: false,
        message: err instanceof Error ? err.message : "Test failed",
      });
    } finally {
      setTesting(false);
    }
  };

  const handleSaveVisual = async () => {
    setError(null);
    setSaving(true);
    try {
      const modelsList = modelsText
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean)
        .map((mid) => ({ id: mid, name: mid }));
      const voicesList = voicesText
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);

      const resolvedModel = defaultModel.trim() || modelsList[0]?.id || "tts-1";
      const resolvedVoice = defaultVoice.trim() || voicesList[0] || "alloy";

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
      });

      await queryClient.invalidateQueries({ queryKey: ["providers"] });
      onSaved?.(id.trim(), resolvedModel);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save provider");
    } finally {
      setSaving(false);
    }
  };

  const handleImportJson = async () => {
    setError(null);
    setSaving(true);
    try {
      const parsed = JSON.parse(jsonText) as Record<string, unknown>;
      await api.importApiProvidersConfig(parsed, jsonReplace);
      await queryClient.invalidateQueries({ queryKey: ["providers"] });
      onSaved?.("");
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Invalid JSON provider config");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={editingProvider ? `Edit Provider · ${editingProvider.name}` : "Add API Provider"}
      subtitle="Connect any OpenAI-compatible TTS endpoint (OpenAI, Kokoro-FastAPI, Speaches, Groq, or custom)."
      maxWidth="max-w-2xl"
    >
      <div className="space-y-4">
        {/* Mode Tabs */}
        <div className="flex items-center justify-between gap-2 border-b border-[var(--c-border)] pb-3">
          <div className="inline-flex rounded-xl border border-[var(--c-border)] bg-[var(--c-elevated)]/60 p-0.5">
            <button
              type="button"
              onClick={() => setTab("visual")}
              className={cn(
                "inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer",
                tab === "visual"
                  ? "bg-[var(--c-surface)] text-[var(--c-ink)] shadow-sm"
                  : "text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
              )}
            >
              <Sparkles className="h-3.5 w-3.5" />
              Visual Setup
            </button>
            <button
              type="button"
              onClick={() => setTab("json")}
              className={cn(
                "inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer",
                tab === "json"
                  ? "bg-[var(--c-surface)] text-[var(--c-ink)] shadow-sm"
                  : "text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
              )}
            >
              <Code2 className="h-3.5 w-3.5" />
              JSON Config
            </button>
          </div>

          {editingProvider && (
            <Button
              size="sm"
              variant="ghost"
              className="text-red-500 hover:bg-red-500/10 hover:text-red-500"
              onClick={async () => {
                await api.deleteApiProvider(editingProvider.id);
                await queryClient.invalidateQueries({ queryKey: ["providers"] });
                onClose();
              }}
            >
              <Trash2 className="h-3.5 w-3.5" />
              Remove
            </Button>
          )}
        </div>

        {error && (
          <div className="rounded-xl border border-red-500/30 bg-red-500/10 px-3.5 py-2.5 text-xs text-red-500">
            {error}
          </div>
        )}

        {tab === "visual" ? (
          <div className="space-y-4">
            {/* Quick Presets */}
            {!editingProvider && presets.length > 0 && (
              <div className="space-y-1.5">
                <span className="text-[11px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
                  Quick Templates
                </span>
                <div className="flex flex-wrap gap-1.5">
                  {presets.map((p) => (
                    <button
                      key={p.id}
                      type="button"
                      onClick={() => applyPreset(p)}
                      className={cn(
                        "rounded-full border px-3 py-1 text-xs font-medium transition-colors cursor-pointer",
                        presetKey === p.id
                          ? "border-[var(--c-accent)] bg-[var(--c-accent-soft)] text-[var(--c-accent)]"
                          : "border-[var(--c-border-strong)] bg-[var(--c-elevated)]/50 text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
                      )}
                    >
                      {p.name}
                    </button>
                  ))}
                </div>
              </div>
            )}

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <label className="space-y-1">
                <span className="text-xs font-medium text-[var(--c-ink-2)]">Provider ID</span>
                <Input
                  value={id}
                  disabled={Boolean(editingProvider)}
                  onChange={(e) => setId(e.target.value)}
                  placeholder="e.g. openai, kokoro_local"
                  className="font-mono text-xs"
                />
              </label>

              <label className="space-y-1">
                <span className="text-xs font-medium text-[var(--c-ink-2)]">Display Name</span>
                <Input
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="e.g. OpenAI"
                />
              </label>

              <label className="space-y-1 sm:col-span-2">
                <span className="text-xs font-medium text-[var(--c-ink-2)]">
                  API Base URL (OpenAI-compatible)
                </span>
                <div className="flex gap-2">
                  <Input
                    value={baseUrl}
                    onChange={(e) => {
                      setBaseUrl(e.target.value);
                      setTestResult(null);
                    }}
                    placeholder="https://api.openai.com/v1 or http://localhost:8880/v1"
                    className="font-mono text-xs"
                  />
                  <Button
                    type="button"
                    variant="secondary"
                    disabled={testing || !baseUrl.trim()}
                    onClick={() => void handleTest()}
                  >
                    {testing ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <PlugZap className="h-3.5 w-3.5" />
                    )}
                    Test &amp; Fetch
                  </Button>
                </div>
              </label>

              <label className="space-y-1 sm:col-span-2">
                <div className="flex items-center justify-between">
                  <span className="flex items-center gap-1 text-xs font-medium text-[var(--c-ink-2)]">
                    <KeyRound className="h-3 w-3" />
                    API Key or Env Reference
                  </span>
                  {editingProvider?.has_api_key && (
                    <Badge>Saved: {editingProvider.api_key_masked}</Badge>
                  )}
                </div>
                <Input
                  value={apiKey}
                  onChange={(e) => setApiKey(e.target.value)}
                  placeholder={
                    editingProvider?.has_api_key
                      ? "Leave blank to keep saved key, or enter new / {env:OPENAI_API_KEY}"
                      : "sk-... or {env:OPENAI_API_KEY}"
                  }
                  className="font-mono text-xs"
                />
                <span className="block text-[11px] text-[var(--c-ink-3)]">
                  Supports environment variable references like{" "}
                  <code className="font-mono">{"{env:OPENAI_API_KEY}"}</code> or{" "}
                  <code className="font-mono">$OPENAI_API_KEY</code>. Leave blank for local servers.
                </span>
              </label>
            </div>

            {testResult && (
              <div
                className={cn(
                  "flex items-start gap-2 rounded-xl border p-3 text-xs",
                  testResult.ok
                    ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-600 dark:text-emerald-400"
                    : "border-red-500/30 bg-red-500/10 text-red-500"
                )}
              >
                {testResult.ok ? (
                  <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
                ) : (
                  <XCircle className="mt-0.5 h-4 w-4 shrink-0" />
                )}
                <span>{testResult.message}</span>
              </div>
            )}

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <label className="space-y-1">
                <span className="text-xs font-medium text-[var(--c-ink-2)]">Default Model ID</span>
                <Input
                  value={defaultModel}
                  onChange={(e) => setDefaultModel(e.target.value)}
                  placeholder="gpt-4o-mini-tts"
                  className="font-mono text-xs"
                />
              </label>

              <label className="space-y-1">
                <span className="text-xs font-medium text-[var(--c-ink-2)]">Default Voice</span>
                <Input
                  value={defaultVoice}
                  onChange={(e) => setDefaultVoice(e.target.value)}
                  placeholder="nova"
                  className="font-mono text-xs"
                />
              </label>

              <label className="space-y-1 sm:col-span-2">
                <span className="text-xs font-medium text-[var(--c-ink-2)]">
                  Available Models (comma-separated)
                </span>
                <Input
                  value={modelsText}
                  onChange={(e) => setModelsText(e.target.value)}
                  placeholder="gpt-4o-mini-tts, tts-1, tts-1-hd"
                  className="font-mono text-xs"
                />
              </label>

              <label className="space-y-1 sm:col-span-2">
                <span className="text-xs font-medium text-[var(--c-ink-2)]">
                  Available Voices (comma-separated)
                </span>
                <Input
                  value={voicesText}
                  onChange={(e) => setVoicesText(e.target.value)}
                  placeholder="alloy, nova, onyx, shimmer"
                  className="font-mono text-xs"
                />
              </label>
            </div>

            <div className="flex items-center justify-between rounded-xl border border-[var(--c-border)] px-3.5 py-2.5">
              <div>
                <div className="text-xs font-medium text-[var(--c-ink)]">Enable Provider</div>
                <div className="text-[11px] text-[var(--c-ink-3)]">
                  Show this provider and its voices in the Voice Picker.
                </div>
              </div>
              <Switch checked={enabled} onChange={setEnabled} />
            </div>

            <div className="border-t border-[var(--c-border)] pt-3">
              <button
                type="button"
                onClick={() => setShowAdvanced((v) => !v)}
                className="text-xs font-medium text-[var(--c-ink-2)] hover:text-[var(--c-ink)] cursor-pointer"
              >
                {showAdvanced ? "Hide Advanced Options" : "Show Advanced Options (Description & Timeout)"}
              </button>
              {showAdvanced && (
                <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <label className="space-y-1 sm:col-span-2">
                    <span className="text-xs font-medium text-[var(--c-ink-2)]">
                      Description (optional)
                    </span>
                    <Input
                      value={description}
                      onChange={(e) => setDescription(e.target.value)}
                      placeholder="Short note shown in provider details"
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
                      className="font-mono text-xs"
                    />
                  </label>
                </div>
              )}
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <Button variant="ghost" onClick={onClose}>
                Cancel
              </Button>
              <Button
                variant="primary"
                disabled={saving || !id.trim() || !baseUrl.trim()}
                onClick={() => void handleSaveVisual()}
              >
                <Plus className="h-3.5 w-3.5" />
                {saving ? "Saving..." : editingProvider ? "Save Changes" : "Add Provider"}
              </Button>
            </div>
          </div>
        ) : (
          <div className="space-y-3">
            <p className="text-xs text-[var(--c-ink-2)]">
              Paste or edit your <code className="font-mono">api_providers.json</code> configuration
              below. Supports{" "}
              <code className="font-mono">{"{env:VAR}"}</code> secrets.
            </p>
            <Textarea
              rows={13}
              value={jsonText}
              onChange={(e) => setJsonText(e.target.value)}
              spellCheck={false}
              className="font-mono text-xs leading-relaxed"
            />
            <div className="flex items-center justify-between gap-3">
              <label className="flex items-center gap-2 text-xs text-[var(--c-ink-2)]">
                <input
                  type="checkbox"
                  checked={jsonReplace}
                  onChange={(e) => setJsonReplace(e.target.checked)}
                />
                Replace all existing API providers
              </label>
              <div className="flex gap-2">
                <Button variant="ghost" onClick={onClose}>
                  Cancel
                </Button>
                <Button
                  variant="primary"
                  disabled={saving || !jsonText.trim()}
                  onClick={() => void handleImportJson()}
                >
                  {saving ? "Applying..." : "Apply JSON Config"}
                </Button>
              </div>
            </div>
          </div>
        )}
      </div>
    </Modal>
  );
}
