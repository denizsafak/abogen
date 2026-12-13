import { useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CheckCircle2,
  CircleDashed,
  Cloud,
  Cpu,
  Download,
  Languages,
  PlugZap,
  Plus,
  RefreshCw,
  Settings as SettingsIcon,
  Square,
  Trash2,
} from "lucide-react";
import {
  api,
  type ApiProviderPreset,
  type ModelCatalogEntry,
  type ProviderDescriptor,
  type SpacyModelCatalogEntry,
} from "../api/client";
import type { ModelDownloadNotice } from "../api/sse";
import { ApiProviderModal } from "../components/models/ApiProviderModal";
import { CustomWeightsModal } from "../components/models/CustomWeightsModal";
import {
  Alert,
  Badge,
  Button,
  Card,
  Dropdown,
  PageHeader,
  ProgressBar,
  SearchInput,
  UnderlineTabs,
  cn,
  useDialog,
} from "../components/ui";
import { EngineLicenseAcceptanceModal } from "../components/voices/EngineLicenseAcceptanceModal";
import { ProviderSettingsModal } from "../components/voices/ProviderSettingsModal";
import { formatProviderName } from "../components/voices/voiceUtils";
import {
  acceptedLicenseKeys,
  licenseInfoForEngine,
  type EngineLicenseInfo,
} from "../lib/engineLicenses";
import { useSettings } from "../lib/settings";
import { useToast } from "../lib/toast";

type ModelsTab = "local" | "cloud" | "spacy";

/**
 * Unified top-level Models workspace (moved from Settings > Providers & Models).
 * One clean list per category with zero duplicate engine blocks:
 * - Local Models: single-click Install (runtime + weights + voices) + Settings + Delete
 * - Cloud APIs: external & self-hosted server connections
 * - Text Segmentation (spaCy): built-in spaCy runtime with manual per-language model management
 */
export function ModelsPage({
  modelNotice = null,
}: {
  modelNotice?: ModelDownloadNotice | null;
}) {
  const queryClient = useQueryClient();
  const { confirm } = useDialog();
  const { success, error: toastError } = useToast();
  const { values: settingValues, setValue: setSetting } = useSettings();

  const [tab, setTab] = useState<ModelsTab>("local");
  const [search, setSearch] = useState("");
  const [busyId, setBusyId] = useState<string | null>(null);
  const [providerBusy, setProviderBusy] = useState(false);

  // License gate modal before installing restricted models
  const [reviewLicense, setReviewLicense] = useState<EngineLicenseInfo | null>(null);
  const [pendingInstallModel, setPendingInstallModel] = useState<ModelCatalogEntry | null>(null);

  // Provider configuration modals
  const [settingsProvider, setSettingsProvider] = useState<ProviderDescriptor | null>(null);
  const [customModalOpen, setCustomModalOpen] = useState(false);
  const [customInitialEngine, setCustomInitialEngine] = useState<string | undefined>(undefined);
  const [selectedVariantByEngine, setSelectedVariantByEngine] = useState<Record<string, string>>({});
  const [apiModalOpen, setApiModalOpen] = useState(false);
  const [editingProvider, setEditingProvider] = useState<ProviderDescriptor | null>(null);
  const [configurePreset, setConfigurePreset] = useState<ApiProviderPreset | null>(null);
  const [testingId, setTestingId] = useState<string | null>(null);
  const [providerTestResults, setProviderTestResults] = useState<
    Record<string, { ok: boolean; message: string }>
  >({});

  const { data: providersData } = useQuery({
    queryKey: ["providers"],
    queryFn: api.getProviders,
  });

  const { data: catalogData } = useQuery({
    queryKey: ["models-catalog"],
    queryFn: api.getModelsCatalog,
  });

  const providers = providersData?.providers ?? [];
  const presets = providersData?.presets ?? [];
  const localProvidersById = useMemo(() => {
    const map = new Map<string, ProviderDescriptor>();
    for (const p of providers) {
      if (p.source !== "api" && p.kind !== "openai-compatible") {
        map.set(p.id, p);
      }
    }
    return map;
  }, [providers]);

  const apiProviders = providers.filter(
    (p) => p.source === "api" || p.kind === "openai-compatible",
  );

  // Combined list matching Settings' unified API provider pattern:
  // preset rows get Configure; configured providers get green status + Test/Edit/Remove.
  const providerListItems = useMemo(() => {
    const byPreset = new Map<string, ProviderDescriptor>();
    const customOnly: ProviderDescriptor[] = [];
    for (const prov of apiProviders) {
      const presetKey = prov.preset || "";
      if (presetKey && presets.some((pr) => pr.id === presetKey)) {
        byPreset.set(presetKey, prov);
      } else {
        customOnly.push(prov);
      }
    }
    const items: { preset?: ApiProviderPreset; configured?: ProviderDescriptor }[] = [];
    for (const pr of presets) {
      const cfg = byPreset.get(pr.id);
      items.push(cfg ? { preset: pr, configured: cfg } : { preset: pr });
    }
    for (const cfg of customOnly) {
      items.push({ configured: cfg });
    }
    return items;
  }, [apiProviders, presets]);

  const q = search.trim().toLowerCase();
  const filteredModels = useMemo(() => {
    const items = catalogData?.models ?? [];
    if (!q) return items;
    return items.filter(
      (m) =>
        m.name.toLowerCase().includes(q) ||
        m.engine_id.toLowerCase().includes(q) ||
        m.repo_id.toLowerCase().includes(q) ||
        m.quality_notes.toLowerCase().includes(q) ||
        m.languages.some((l) => l.toLowerCase().includes(q)) ||
        m.license_name.toLowerCase().includes(q),
    );
  }, [catalogData?.models, q]);

  const activeModels = catalogData?.active_models ?? {};

  const engineGroups = useMemo(() => {
    const order: string[] = [];
    const byEngine = new Map<string, ModelCatalogEntry[]>();
    for (const item of filteredModels) {
      if (!byEngine.has(item.engine_id)) {
        order.push(item.engine_id);
        byEngine.set(item.engine_id, []);
      }
      byEngine.get(item.engine_id)!.push(item);
    }
    return order.map((engineId) => {
      const variants = byEngine.get(engineId)!;
      const defaultEntry = variants.find((v) => v.is_default) ?? variants[0];
      const activeId = activeModels[engineId];
      const activeEntry =
        (activeId ? variants.find((v) => v.id === activeId) : undefined) ?? defaultEntry;
      const chosenId = selectedVariantByEngine[engineId];
      const selectedEntry =
        (chosenId ? variants.find((v) => v.id === chosenId) : undefined) ?? activeEntry;
      return {
        engineId,
        variants,
        defaultEntry,
        activeEntry,
        selectedEntry,
      };
    });
  }, [filteredModels, activeModels, selectedVariantByEngine]);

  const customEngineChoices = useMemo(() => {
    const seen = new Set<string>();
    const list: { id: string; label: string }[] = [];
    for (const m of catalogData?.models ?? []) {
      if (seen.has(m.engine_id)) continue;
      seen.add(m.engine_id);
      const prov = localProvidersById.get(m.engine_id);
      list.push({
        id: m.engine_id,
        label: prov ? formatProviderName(prov) : m.name,
      });
    }
    return list;
  }, [catalogData?.models, localProvidersById]);

  const filteredCloud = useMemo(() => {
    if (!q) return providerListItems;
    return providerListItems.filter((item) => {
      const name = (item.configured?.name || item.preset?.name || "").toLowerCase();
      const desc = (item.configured?.description || item.preset?.description || "").toLowerCase();
      return name.includes(q) || desc.includes(q);
    });
  }, [providerListItems, q]);

  const filteredSpacy = useMemo(() => {
    const items = catalogData?.spacy_models ?? [];
    if (!q) return items;
    return items.filter(
      (s) => s.id.toLowerCase().includes(q) || s.label.toLowerCase().includes(q),
    );
  }, [catalogData?.spacy_models, q]);

  const anyTaskRunning = Boolean(
    catalogData?.downloading || catalogData?.installing || busyId !== null,
  );
  const activeModelId = catalogData?.active_model_id || null;

  const executeUnifiedInstall = async (entry: ModelCatalogEntry) => {
    setBusyId(entry.id);
    try {
      const res = await api.installModelById(entry.id);
      success(res.message || `Installing ${entry.name}...`);
      await queryClient.invalidateQueries({ queryKey: ["models-catalog"] });
      await queryClient.invalidateQueries({ queryKey: ["models-status"] });
    } catch (err) {
      toastError(err instanceof Error ? err.message : `Failed to install ${entry.name}`);
    } finally {
      setBusyId(null);
    }
  };

  const handleRequestInstall = (entry: ModelCatalogEntry) => {
    const accepted = acceptedLicenseKeys(settingValues.accepted_engine_licenses);
    if (entry.requires_license_acceptance && !accepted.includes(entry.acceptance_key)) {
      const info: EngineLicenseInfo = licenseInfoForEngine(entry.engine_id) ?? {
        engineId: entry.engine_id,
        engineName: entry.name,
        licenseName: entry.license_name,
        licenseUrl: entry.license_url,
        requiresAcceptance: true,
        acceptanceKey: entry.acceptance_key,
        summary: entry.quality_notes,
        restrictions: [],
      };
      setPendingInstallModel(entry);
      setReviewLicense(info);
      return;
    }
    void executeUnifiedInstall(entry);
  };

  const handleDeleteModel = async (entry: ModelCatalogEntry) => {
    const isLocalCustom = entry.is_custom && entry.source === "local";
    const ok = await confirm({
      title: isLocalCustom ? `Unregister "${entry.name}"?` : `Remove "${entry.name}"?`,
      description: isLocalCustom
        ? "This removes the weight entry from Abogen's list. Your files on disk are never deleted."
        : `This removes the downloaded weights (${entry.size_label}) from ${catalogData?.models_dir || "your models folder"}. You can re-install anytime.`,
      confirmLabel: isLocalCustom ? "Unregister" : "Remove Model",
      destructive: true,
    });
    if (!ok) return;
    setBusyId(entry.id);
    try {
      await api.deleteModelById(entry.id);
      success(isLocalCustom ? `Unregistered ${entry.name}.` : `Removed ${entry.name}.`);
      setSelectedVariantByEngine((prev) => {
        const next = { ...prev };
        delete next[entry.engine_id];
        return next;
      });
      await queryClient.invalidateQueries({ queryKey: ["models-catalog"] });
      await queryClient.invalidateQueries({ queryKey: ["models-status"] });
      await queryClient.invalidateQueries({ queryKey: ["providers"] });
      await queryClient.invalidateQueries({ queryKey: ["settings"] });
    } catch (err) {
      toastError(err instanceof Error ? err.message : `Failed to remove ${entry.name}`);
    } finally {
      setBusyId(null);
    }
  };

  const handleSelectEngineVariant = async (engineId: string, modelId: string) => {
    setSelectedVariantByEngine((prev) => ({ ...prev, [engineId]: modelId }));
    const target = (catalogData?.models ?? []).find((m) => m.id === modelId);
    if (!target) return;
    if (target.installed) {
      try {
        await api.setActiveEngineModel(engineId, modelId);
        await queryClient.invalidateQueries({ queryKey: ["models-catalog"] });
        await queryClient.invalidateQueries({ queryKey: ["providers"] });
        await queryClient.invalidateQueries({ queryKey: ["settings"] });
        success(`Active weights switched to ${target.name}.`);
      } catch (err) {
        toastError(err instanceof Error ? err.message : "Failed to switch active weights");
      }
    }
  };

  const handleInstallSpacy = async (entry: SpacyModelCatalogEntry) => {
    setBusyId(`spacy:${entry.id}`);
    try {
      const res = await api.installSpacyModel(entry.id);
      success(res.message || `Downloading ${entry.id}...`);
      await queryClient.invalidateQueries({ queryKey: ["models-catalog"] });
    } catch (err) {
      toastError(err instanceof Error ? err.message : `Failed to download ${entry.id}`);
    } finally {
      setBusyId(null);
    }
  };

  const handleDeleteSpacy = async (entry: SpacyModelCatalogEntry) => {
    const ok = await confirm({
      title: `Remove "${entry.label}" (${entry.id})?`,
      description: "Sentence segmentation for this language will fall back to regex splitting until re-downloaded.",
      confirmLabel: "Remove",
      destructive: true,
    });
    if (!ok) return;
    setBusyId(`spacy:${entry.id}`);
    try {
      await api.deleteSpacyModel(entry.id);
      success(`Removed ${entry.id}.`);
      await queryClient.invalidateQueries({ queryKey: ["models-catalog"] });
      await queryClient.invalidateQueries({ queryKey: ["models-status"] });
    } catch (err) {
      toastError(err instanceof Error ? err.message : `Failed to remove ${entry.id}`);
    } finally {
      setBusyId(null);
    }
  };

  const totalEngineCount = useMemo(
    () => new Set((catalogData?.models ?? []).map((m) => m.engine_id)).size,
    [catalogData?.models],
  );
  const localInstalledCount = useMemo(() => {
    const readyEngines = new Set<string>();
    for (const m of catalogData?.models ?? []) {
      if (m.installed && m.dependency_installed) {
        readyEngines.add(m.engine_id);
      }
    }
    return readyEngines.size;
  }, [catalogData?.models]);
  const spacyInstalledCount = (catalogData?.spacy_models ?? []).filter((s) => s.installed).length;

  return (
    <div className="mx-auto max-w-4xl space-y-5 animate-fade-up">
      <PageHeader
        title="Models"
        subtitle="Install local neural voice engines, switch model variants or custom weights, connect cloud APIs, or manage spaCy languages."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {catalogData && (
              <div className="hidden sm:block text-right text-[11px] text-[var(--c-ink-3)] tabular-nums pr-2">
                <div className="font-mono truncate max-w-56" title={catalogData.models_dir}>
                  {catalogData.models_dir}
                </div>
                <div>{catalogData.disk_free_label} free</div>
              </div>
            )}
            <Button
              size="sm"
              variant="secondary"
              disabled={providerBusy}
              onClick={async () => {
                setProviderBusy(true);
                try {
                  await api.reloadProviders();
                  await queryClient.invalidateQueries({ queryKey: ["providers"] });
                  await queryClient.invalidateQueries({ queryKey: ["models-catalog"] });
                  success("Reloaded models and providers.");
                } finally {
                  setProviderBusy(false);
                }
              }}
            >
              <RefreshCw className={cn("h-3.5 w-3.5", providerBusy && "animate-spin")} />
              Refresh
            </Button>
            <Button
              size="sm"
              variant="secondary"
              onClick={() => {
                setCustomInitialEngine(undefined);
                setCustomModalOpen(true);
              }}
            >
              <Plus className="h-3.5 w-3.5" />
              Add Custom Weights
            </Button>
            <Button
              size="sm"
              variant="accent"
              onClick={() => {
                setEditingProvider(null);
                setConfigurePreset(null);
                setApiModalOpen(true);
              }}
            >
              <Plus className="h-3.5 w-3.5" />
              Add Voice Server
            </Button>
          </div>
        }
      />

      {modelNotice && (catalogData?.downloading || catalogData?.installing || modelNotice.status !== "installed") && (
        <div className="rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] px-4 py-3 space-y-2">
          <div className="flex items-center justify-between gap-2 text-xs">
            <span className="truncate font-medium text-[var(--c-ink)]">{modelNotice.message}</span>
            <div className="flex items-center gap-2 shrink-0">
              <Badge>{modelNotice.status}</Badge>
              {(catalogData?.downloading || catalogData?.installing) && (
                <Button
                  size="sm"
                  variant="danger"
                  onClick={() => void api.cancelModelDownload()}
                >
                  <Square className="h-3 w-3" />
                  Cancel
                </Button>
              )}
            </div>
          </div>
          {modelNotice.progress !== null && (
            <ProgressBar value={modelNotice.progress} accent />
          )}
        </div>
      )}

      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <UnderlineTabs
          ariaLabel="Models sections"
          value={tab}
          onChange={(v) => setTab(v as ModelsTab)}
          options={[
            {
              value: "local",
              label: `Local Voices (${localInstalledCount}/${totalEngineCount})`,
            },
            {
              value: "cloud",
              label: `API Providers (${apiProviders.length})`,
            },
            {
              value: "spacy",
              label: `spaCy Languages (${spacyInstalledCount}/${catalogData?.spacy_models?.length ?? 0})`,
            },
          ]}
        />
        <SearchInput
          value={search}
          onChange={setSearch}
          placeholder="Search models, languages, or licenses..."
          aria-label="Search models"
          className="sm:w-64"
        />
      </div>

      {/* Tab 1: Unified One-Click Local Voice Engines + Variant Selector */}
      {tab === "local" && (
        <Card className="p-0 overflow-hidden">
          <div className="border-b border-[var(--c-border)] px-4 py-3 sm:px-5 flex flex-wrap items-center justify-between gap-2">
            <div className="text-xs text-[var(--c-ink-2)]">
              No models are bundled by default. Pick a variant or add custom weights for any engine, then install in one step.
            </div>
          </div>

          <div className="divide-y divide-[var(--c-border)]">
            {engineGroups.map((group) => {
              const entry = group.selectedEntry;
              const provider = localProvidersById.get(group.engineId);
              const engineLabel = provider ? formatProviderName(provider) : group.defaultEntry.name;
              const isRowActive = group.variants.some(
                (v) =>
                  activeModelId === v.id ||
                  busyId === v.id ||
                  (Boolean(catalogData?.installing) && catalogData?.installing_engine_id === group.engineId),
              );
              const hasParameters =
                group.engineId !== "kokoro" &&
                provider !== undefined &&
                (group.engineId === "supertonic" ||
                  (provider.parameters ?? []).filter((p) => p.id !== "speed").length > 0);
              const readyToUse = entry.installed && entry.dependency_installed;
              const isActiveWeight = group.activeEntry.id === entry.id && entry.installed;

              return (
                <div
                  key={group.engineId}
                  className="px-4 py-3.5 sm:px-5 space-y-2.5"
                >
                  <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
                    <div className="min-w-0 space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <Cpu
                          className={cn(
                            "h-4 w-4 shrink-0",
                            readyToUse ? "text-[var(--c-success)]" : "text-[var(--c-ink-3)]",
                          )}
                        />
                        <span className="text-sm font-medium text-[var(--c-ink)]">{engineLabel}</span>
                        {entry.size_bytes > 0 && (
                          <Badge className="tabular-nums">{entry.size_label}</Badge>
                        )}
                        {entry.is_custom && <Badge tone="accent">Custom</Badge>}
                        {entry.supports_cloning && <Badge tone="accent">Voice cloning</Badge>}
                        {entry.requires_license_acceptance && (
                          <Badge tone="warning">Terms apply</Badge>
                        )}
                        {readyToUse ? (
                          <Badge tone="success">
                            <CheckCircle2 className="h-3 w-3" /> Installed
                          </Badge>
                        ) : entry.installed && !entry.dependency_installed ? (
                          <Badge tone="warning">Runtime needed</Badge>
                        ) : (
                          <Badge>
                            <CircleDashed className="h-3 w-3" /> Not installed
                          </Badge>
                        )}
                      </div>
                      <p className="text-xs text-[var(--c-ink-2)]">{entry.quality_notes}</p>
                      <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[11px] text-[var(--c-ink-3)]">
                        <span>License: {entry.license_name}</span>
                        <span>Languages: {entry.languages.join(", ")}</span>
                        {entry.repo_id && <span className="font-mono">{entry.repo_id}</span>}
                        {provider && provider.voices.length > 0 && (
                          <span className="tabular-nums">{provider.voices.length} voices</span>
                        )}
                      </div>
                    </div>

                    <div className="flex shrink-0 flex-wrap items-center gap-2">
                      {isRowActive ? (
                        <Button
                          size="sm"
                          variant="danger"
                          onClick={() => void api.cancelModelDownload()}
                        >
                          <Square className="h-3.5 w-3.5" />
                          Cancel
                        </Button>
                      ) : !readyToUse ? (
                        <Button
                          size="sm"
                          variant="secondary"
                          disabled={anyTaskRunning}
                          onClick={() => handleRequestInstall(entry)}
                        >
                          <Download className="h-3.5 w-3.5" />
                          {entry.installed && !entry.dependency_installed
                            ? "Install Runtime"
                            : entry.size_bytes > 0
                              ? `Install (${entry.size_label})`
                              : "Install"}
                        </Button>
                      ) : !isActiveWeight ? (
                        <Button
                          size="sm"
                          variant="secondary"
                          onClick={() => void handleSelectEngineVariant(group.engineId, entry.id)}
                        >
                          Set Active
                        </Button>
                      ) : null}

                      {hasParameters && provider && (
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={() => setSettingsProvider(provider)}
                          aria-label={`${engineLabel} settings`}
                        >
                          <SettingsIcon className="h-3.5 w-3.5" />
                          Settings
                        </Button>
                      )}

                      {(entry.installed || (entry.is_custom && !entry.is_manifest)) && !isRowActive && (
                        <Button
                          size="sm"
                          variant="ghost"
                          disabled={anyTaskRunning}
                          onClick={() => void handleDeleteModel(entry)}
                          aria-label={`Delete ${entry.name}`}
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                          {entry.is_custom && entry.source === "local" ? "Remove" : "Delete"}
                        </Button>
                      )}
                    </div>
                  </div>

                  {group.variants.length > 1 && (
                    <div className="flex flex-wrap items-center gap-2 pl-6 pt-0.5">
                      <span className="text-[11px] font-medium text-[var(--c-ink-3)]">
                        Weights:
                      </span>
                      <Dropdown
                        value={entry.id}
                        onValueChange={(nextId) => void handleSelectEngineVariant(group.engineId, nextId)}
                        ariaLabel={`${engineLabel} model weights`}
                        className="w-full sm:w-80"
                        triggerClassName="h-8 text-xs"
                        options={group.variants.map((v) => ({
                          value: v.id,
                          label: `${v.name}${v.installed ? " (Installed)" : v.size_bytes > 0 ? ` (${v.size_label})` : ""}`,
                        }))}
                      />
                    </div>
                  )}
                </div>
              );
            })}
            {engineGroups.length === 0 && (
              <div className="py-10 text-center text-xs text-[var(--c-ink-3)]">
                No local models match &quot;{search}&quot;.
              </div>
            )}
          </div>
        </Card>
      )}

      {/* Tab 2: Cloud & Self-Hosted API Providers */}
      {tab === "cloud" && (
        <Card className="p-0 overflow-hidden">
          <div className="border-b border-[var(--c-border)] px-4 py-3 sm:px-5 space-y-1.5">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
              API Providers ({apiProviders.length})
            </h3>
            <p className="text-[11px] leading-relaxed text-[var(--c-ink-3)]">
              Privacy notice: Cloud API providers receive your book&apos;s text (in
              chunks) and your API key every time you synthesize with them, and may
              log or retain that text under their own privacy policy. Local servers
              keep text inside your network.
            </p>
          </div>

          <div className="divide-y divide-[var(--c-border)]">
            {filteredCloud.map((item) => {
              const configured = item.configured;
              const preset = item.preset;
              const title = configured?.name || preset?.name || "API Provider";
              const description = configured?.description || preset?.description || "";
              const testResult = configured ? providerTestResults[configured.id] : undefined;
              return (
                <div
                  key={configured?.id || preset?.id || title}
                  className="flex items-start justify-between gap-4 px-4 py-3 sm:px-5"
                >
                  <div className="min-w-0 flex-1 space-y-0.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <Cloud
                        className={cn(
                          "h-4 w-4 shrink-0",
                          configured ? "text-emerald-500" : "text-[var(--c-accent)]",
                        )}
                      />
                      <span className="text-sm font-medium text-[var(--c-ink)]">{title}</span>
                      {configured && (
                        <span className="text-xs text-[var(--c-ink-3)] tabular-nums">
                          {configured.voices.length} voices
                        </span>
                      )}
                    </div>
                    {description && (
                      <p className="text-xs text-[var(--c-ink-2)]">{description}</p>
                    )}
                    {testResult && !testResult.ok && (
                      <p className="text-xs text-[var(--c-danger)]">{testResult.message}</p>
                    )}
                  </div>

                  <div className="flex shrink-0 flex-wrap items-center justify-end gap-1">
                    {!configured && preset && (
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => {
                          setEditingProvider(null);
                          setConfigurePreset(preset);
                          setApiModalOpen(true);
                        }}
                      >
                        <SettingsIcon className="h-3.5 w-3.5" />
                        Configure
                      </Button>
                    )}
                    {configured && (
                      <>
                        <Button
                          size="sm"
                          variant="ghost"
                          disabled={testingId === configured.id}
                          onClick={async () => {
                            setTestingId(configured.id);
                            try {
                              const res = await api.testApiProvider({
                                provider_id: configured.id,
                                base_url: configured.base_url || "",
                                adapter: configured.adapter,
                                preset: configured.preset,
                                use_saved_key: true,
                              });
                              setProviderTestResults((prev) => ({
                                ...prev,
                                [configured.id]: { ok: res.ok, message: res.message },
                              }));
                              if (res.ok) success(`${configured.name}: ${res.message}`);
                              else toastError(`${configured.name}: ${res.message}`);
                            } finally {
                              setTestingId(null);
                            }
                          }}
                        >
                          <PlugZap className="h-3.5 w-3.5" />
                          {testingId === configured.id ? "Testing..." : "Test"}
                        </Button>
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={() => {
                            setConfigurePreset(null);
                            setEditingProvider(configured);
                            setApiModalOpen(true);
                          }}
                        >
                          <SettingsIcon className="h-3.5 w-3.5" />
                          Edit
                        </Button>
                        <Button
                          size="sm"
                          variant="ghost"
                          aria-label={`Remove ${configured.name}`}
                          onClick={async () => {
                            await confirm({
                              title: `Remove "${configured.name}"?`,
                              description: "This API provider and its saved settings will be removed.",
                              confirmLabel: "Remove Provider",
                              destructive: true,
                              onConfirm: async () => {
                                await api.deleteApiProvider(configured.id);
                                await queryClient.invalidateQueries({ queryKey: ["providers"] });
                                success(`Removed ${configured.name}.`);
                              },
                            });
                          }}
                        >
                          <Trash2 className="h-3.5 w-3.5 text-[var(--c-danger)]" />
                        </Button>
                      </>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </Card>
      )}

      {/* Tab 3: spaCy Sentence Segmentation Engine + Manual Language Models */}
      {tab === "spacy" && (
        <div className="space-y-4">
          <Alert tone="info" title="spaCy Text Segmentation (Runtime Built-in)">
            The spaCy engine is included with Abogen to detect natural sentence boundaries
            for subtitles and non-English speech. Download only the language models you read.
          </Alert>

          <Card className="p-0 overflow-hidden">
            <div className="divide-y divide-[var(--c-border)]">
              {filteredSpacy.map((entry) => {
                const taskId = `spacy:${entry.id}`;
                const isRowActive = activeModelId === taskId || busyId === taskId;
                return (
                  <div
                    key={entry.id}
                    className="flex flex-col gap-2.5 px-4 py-3 sm:flex-row sm:items-center sm:justify-between sm:px-5"
                  >
                    <div className="min-w-0 space-y-0.5">
                      <div className="flex flex-wrap items-center gap-2">
                        <Languages className="h-4 w-4 shrink-0 text-[var(--c-ink-3)]" />
                        <span className="text-sm font-medium text-[var(--c-ink)]">
                          {entry.label}
                        </span>
                        <Badge className="font-mono">{entry.id}</Badge>
                        <Badge className="tabular-nums">{entry.size_label}</Badge>
                        {entry.installed ? (
                          <Badge tone="success">
                            <CheckCircle2 className="h-3 w-3" /> Installed
                          </Badge>
                        ) : (
                          <Badge>
                            <CircleDashed className="h-3 w-3" /> Not downloaded
                          </Badge>
                        )}
                      </div>
                      <p className="text-[11px] text-[var(--c-ink-3)]">
                        License: {entry.license_name}
                      </p>
                    </div>

                    <div className="flex shrink-0 items-center gap-2">
                      {isRowActive ? (
                        <Button
                          size="sm"
                          variant="danger"
                          onClick={() => void api.cancelModelDownload()}
                        >
                          <Square className="h-3.5 w-3.5" />
                          Cancel
                        </Button>
                      ) : entry.installed ? (
                        <Button
                          size="sm"
                          variant="ghost"
                          disabled={anyTaskRunning}
                          onClick={() => void handleDeleteSpacy(entry)}
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                          Delete
                        </Button>
                      ) : (
                        <Button
                          size="sm"
                          variant="secondary"
                          disabled={anyTaskRunning}
                          onClick={() => void handleInstallSpacy(entry)}
                        >
                          <Download className="h-3.5 w-3.5" />
                          Download ({entry.size_label})
                        </Button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          </Card>
        </div>
      )}

      <EngineLicenseAcceptanceModal
        info={reviewLicense}
        open={reviewLicense !== null}
        accepted={false}
        onClose={() => {
          setReviewLicense(null);
          setPendingInstallModel(null);
        }}
        onAccept={() => {
          if (!reviewLicense) return;
          const next = Array.from(
            new Set([
              ...acceptedLicenseKeys(settingValues.accepted_engine_licenses),
              reviewLicense.acceptanceKey,
            ]),
          );
          void setSetting("accepted_engine_licenses", next, { notify: false });
          const model = pendingInstallModel;
          setReviewLicense(null);
          setPendingInstallModel(null);
          if (model) {
            void executeUnifiedInstall(model);
          }
        }}
      />

      <ApiProviderModal
        open={apiModalOpen}
        onClose={() => setApiModalOpen(false)}
        presets={presets}
        editingProvider={editingProvider}
        configurePreset={configurePreset}
        onSaved={() => {
          success("API provider configuration saved.");
        }}
      />

      <ProviderSettingsModal
        open={settingsProvider !== null}
        provider={settingsProvider}
        onClose={() => setSettingsProvider(null)}
      />

      <CustomWeightsModal
        open={customModalOpen}
        onClose={() => setCustomModalOpen(false)}
        engines={customEngineChoices}
        initialEngineId={customInitialEngine}
        onAdded={({ modelId, engineId, installAfter }) => {
          setSelectedVariantByEngine((prev) => ({ ...prev, [engineId]: modelId }));
          if (installAfter) {
            void api.getModelsCatalog().then((fresh) => {
              const target = fresh.models.find((m) => m.id === modelId);
              if (target) {
                handleRequestInstall(target);
              }
            });
          }
        }}
      />
    </div>
  );
}
