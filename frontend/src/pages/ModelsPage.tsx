import { useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AudioLines,
  CheckCircle2,
  CircleDashed,
  Cloud,
  Cpu,
  Download,
  Folder,
  Info,
  Languages,
  Loader2,
  MemoryStick,
  PlugZap,
  Plus,
  RefreshCw,
  Settings as SettingsIcon,
  SlidersHorizontal,
  Square,
  Trash2,
} from "lucide-react";
import {
  api,
  type ApiProviderPreset,
  type EngineCatalogEntry,
  type EngineVariantEntry,
  type ModelCatalogEntry,
  type ProviderDescriptor,
  type SpacyModelCatalogEntry,
} from "../api/client";
import type { ModelDownloadNotice } from "../api/sse";
import { ApiProviderModal } from "../components/models/ApiProviderModal";
import { CapabilityList, capabilityVisual } from "../components/models/CapabilityList";
import { CustomWeightsModal } from "../components/models/CustomWeightsModal";
import { EngineAboutModal } from "../components/models/EngineAboutModal";
import { EngineDialog } from "../components/models/EngineDialog";
import { ModelFoldersControl } from "../components/models/ModelFoldersControl";
import { findEngineActivityProgress } from "../components/models/setupSteps";
import {
  Alert,
  Badge,
  Button,
  Dropdown,
  IconButton,
  Input,
  ListSection,
  ListSectionRow,
  PageHeader,
  Popover,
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
type InstallFilter = "all" | "installed" | "available";

const INSTALL_FILTERS: { value: InstallFilter; label: string }[] = [
  { value: "all", label: "All" },
  { value: "installed", label: "Installed" },
  { value: "available", label: "Available" },
];

const CAPABILITY_FILTERS = [
  { value: "all", label: "All capabilities" },
  { value: "preset_voices", label: "Preset voices" },
  { value: "voice_cloning", label: "Voice cloning" },
  { value: "voice_design", label: "Voice design" },
  { value: "voice_blend", label: "Voice mixing" },
];

/** Shared human size label for storage and GPU readouts. */
function formatBytes(bytes: number): string {
  if (!bytes) return "0 MB";
  if (bytes >= 1024 ** 3) {
    const value = bytes / 1024 ** 3;
    return `${value.toFixed(value >= 10 ? 0 : 1)} GB`;
  }
  return `${Math.max(1, Math.round(bytes / 1024 ** 2))} MB`;
}

function routingTone(
  status: string,
): "neutral" | "accent" | "success" | "warning" | "danger" {
  if (status === "accelerated") return "success";
  if (status === "cpu_fallback") return "warning";
  if (status === "unavailable") return "danger";
  return "neutral";
}

/** Quiet pill used for the header's storage and Hugging Face controls. */
const chipTriggerClass =
  "ds-focus inline-flex h-[var(--control-height-icon)] shrink-0 cursor-pointer items-center gap-1.5 whitespace-nowrap rounded-full border border-[var(--c-border)] px-2.5 text-xs font-medium text-[var(--c-ink-2)] transition-colors hover:border-[var(--c-border-strong)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)]";

/** Small uppercase section label shared by the popover sections. */
const kickerClass =
  "text-[10.5px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]";

/** Low-key inline text action (Unload, and similar row actions). */
const inlineActionClass =
  "cursor-pointer rounded-xs px-1 text-[10.5px] font-medium text-[var(--c-ink-3)] transition-colors hover:text-[var(--c-ink)] ds-focus disabled:cursor-not-allowed disabled:opacity-45";

/**
 * Unified top-level Models workspace (moved from Settings > Providers & Models).
 * One clean list per category with zero duplicate engine blocks:
 * - Local Models: one minimal row per engine (capability chips, Info, Set up),
 *   with model choice, details and the unified install action in the dialog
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
  const [installFilter, setInstallFilter] = useState<InstallFilter>("all");
  const [capabilityFilter, setCapabilityFilter] = useState("all");
  const [busyId, setBusyId] = useState<string | null>(null);
  const [providerBusy, setProviderBusy] = useState(false);

  // License gate modal before installing restricted models
  const [reviewLicense, setReviewLicense] = useState<EngineLicenseInfo | null>(null);
  const [pendingInstallModel, setPendingInstallModel] = useState<ModelCatalogEntry | null>(null);
  const [pendingInstallBatch, setPendingInstallBatch] = useState<{
    ids: string[];
  } | null>(null);

  // Provider configuration modals
  const [settingsProvider, setSettingsProvider] = useState<ProviderDescriptor | null>(null);
  const [customModalOpen, setCustomModalOpen] = useState(false);
  const [customInitialEngine, setCustomInitialEngine] = useState<string | undefined>(undefined);
  const [runtimeBusy, setRuntimeBusy] = useState<string | null>(null);
  const [engineDialogId, setEngineDialogId] = useState<string | null>(null);
  const [aboutEngine, setAboutEngine] = useState<EngineCatalogEntry | null>(null);
  const [apiModalOpen, setApiModalOpen] = useState(false);
  const [editingProvider, setEditingProvider] = useState<ProviderDescriptor | null>(null);
  const [configurePreset, setConfigurePreset] = useState<ApiProviderPreset | null>(null);
  const [testingId, setTestingId] = useState<string | null>(null);
  const [providerTestResults, setProviderTestResults] = useState<
    Record<string, { ok: boolean; message: string }>
  >({});

  // Header popovers (storage + Hugging Face token)
  const [hfOpen, setHfOpen] = useState(false);
  const [hfTokenDraft, setHfTokenDraft] = useState("");
  const [hfBusy, setHfBusy] = useState(false);
  const [unloading, setUnloading] = useState<string | null>(null);
  const [verifyingVariantId, setVerifyingVariantId] = useState<string | null>(
    null,
  );

  const { data: providersData } = useQuery({
    queryKey: ["providers"],
    queryFn: api.getProviders,
  });

  const { data: catalogData } = useQuery({
    queryKey: ["models-catalog"],
    queryFn: api.getModelsCatalog,
  });

  // Shared with ModelFoldersControl; carries the active folder's real free space.
  const { data: storageData } = useQuery({
    queryKey: ["model-storage"],
    queryFn: api.getModelStorage,
    staleTime: 10_000,
  });

  const { data: memoryData } = useQuery({
    queryKey: ["models-memory"],
    queryFn: api.getMemoryStatus,
    staleTime: 5_000,
    refetchInterval: 15_000,
  });

  const { data: activityData } = useQuery({
    queryKey: ["activity", "models"],
    queryFn: () => api.getActivity({ limit: 60 }),
    staleTime: 2_000,
    // SSE invalidation already refreshes this, and a short poll keeps the
    // inline progress smooth while an install is running.
    refetchInterval:
      catalogData?.downloading || catalogData?.installing ? 2_000 : false,
  });
  const activityItems = activityData?.items ?? [];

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
  // preset rows get Configure; configured providers get the API blue
  // status plus Test/Edit/Remove.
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
  // The API providers tab lists configured providers plus unconfigured presets.
  const totalApiProviderCount = providerListItems.length;

  const q = search.trim().toLowerCase();
  const engineGroups = useMemo<EngineCatalogEntry[]>(() => {
    let engines = catalogData?.engines ?? [];
    if (installFilter === "installed") {
      engines = engines.filter((engine) => engine.installed_count > 0);
    } else if (installFilter === "available") {
      engines = engines.filter((engine) => engine.ready_count === 0);
    }
    if (capabilityFilter !== "all") {
      engines = engines.filter((engine) =>
        engine.capabilities.includes(capabilityFilter),
      );
    }
    if (!q) return engines;
    const variantMatches = (variant: EngineVariantEntry) =>
      variant.name.toLowerCase().includes(q) ||
      (variant.description ?? "").toLowerCase().includes(q) ||
      (variant.quality_notes ?? "").toLowerCase().includes(q) ||
      variant.languages.some((language) => language.toLowerCase().includes(q)) ||
      (variant.capability_labels ?? []).some((label) =>
        label.toLowerCase().includes(q),
      ) ||
      variant.license_name.toLowerCase().includes(q);
    return engines
      .map((engine) => {
        if (
          engine.name.toLowerCase().includes(q) ||
          engine.description.toLowerCase().includes(q) ||
          engine.id.toLowerCase().includes(q)
        ) {
          return engine;
        }
        const variants = engine.variants.filter(variantMatches);
        return variants.length > 0 ? { ...engine, variants } : null;
      })
      .filter((engine): engine is EngineCatalogEntry => engine !== null);
  }, [catalogData?.engines, q, installFilter, capabilityFilter]);

  const dialogEngine = useMemo(
    () =>
      engineDialogId
        ? (catalogData?.engines ?? []).find(
            (engine) => engine.id === engineDialogId,
          ) ?? null
        : null,
    [catalogData?.engines, engineDialogId],
  );

  const openEngineDialog = (engine: EngineCatalogEntry) => {
    setAboutEngine(null);
    setEngineDialogId(engine.id);
  };

  const refreshModels = async () => {
    await queryClient.invalidateQueries({ queryKey: ["models-catalog"] });
    await queryClient.invalidateQueries({ queryKey: ["models-status"] });
    await queryClient.invalidateQueries({ queryKey: ["models-memory"] });
    await queryClient.invalidateQueries({ queryKey: ["providers"] });
    await queryClient.invalidateQueries({ queryKey: ["activity"] });
    await queryClient.invalidateQueries({ queryKey: ["model-storage"] });
  };

  const runInstallBatch = async (variantIds: string[]) => {
    if (variantIds.length === 0) return;
    try {
      for (const variantId of variantIds) {
        const res = await api.installVariant(variantId);
        if (!res.started && !res.already_installed) {
          toastError(res.message || `Could not install ${variantId}.`);
        }
      }
      success(
        variantIds.length === 1
          ? "Install started."
          : `${variantIds.length} installs started.`,
      );
      await refreshModels();
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Could not start the install.");
    }
  };

  const handleInstallMany = (variantIds: string[]) => {
    if (variantIds.length === 0) return;
    const accepted = acceptedLicenseKeys(settingValues.accepted_engine_licenses);
    const models = catalogData?.models ?? [];
    const blocked = variantIds
      .map((variantId) => models.find((model) => model.id === variantId))
      .find(
        (model) =>
          model &&
          model.requires_license_acceptance &&
          !accepted.includes(model.acceptance_key),
      );
    if (blocked) {
      const info: EngineLicenseInfo = licenseInfoForEngine(blocked.engine_id) ?? {
        engineId: blocked.engine_id,
        engineName: blocked.name,
        licenseName: blocked.license_name,
        licenseUrl: blocked.license_url,
        requiresAcceptance: true,
        acceptanceKey: blocked.acceptance_key,
        summary: blocked.quality_notes,
        restrictions: [],
      };
      setPendingInstallBatch({ ids: variantIds });
      setReviewLicense(info);
      return;
    }
    void runInstallBatch(variantIds);
  };

  const customEngineChoices = useMemo(() => {
    const seen = new Set<string>();
    const enginesById = new Map(
      (catalogData?.engines ?? []).map((engine) => [engine.id, engine]),
    );
    const defaultCapabilities = new Map<string, string[]>();
    for (const model of catalogData?.models ?? []) {
      if (model.is_default && model.capabilities?.length) {
        defaultCapabilities.set(model.engine_id, model.capabilities);
      }
    }
    const list: {
      id: string;
      label: string;
      capabilities: string[];
      defaultCapabilities: string[];
    }[] = [];
    for (const m of catalogData?.models ?? []) {
      if (seen.has(m.engine_id)) continue;
      seen.add(m.engine_id);
      const prov = localProvidersById.get(m.engine_id);
      const engine = enginesById.get(m.engine_id);
      list.push({
        id: m.engine_id,
        label: prov ? formatProviderName(prov) : engine?.name ?? m.name,
        capabilities: engine?.capabilities ?? m.capabilities ?? [],
        defaultCapabilities:
          defaultCapabilities.get(m.engine_id) ?? m.capabilities ?? [],
      });
    }
    return list;
  }, [catalogData?.engines, catalogData?.models, localProvidersById]);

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
    setEngineDialogId(null);
    setBusyId(entry.id);
    try {
      const res = await api.installVariant(entry.id);
      success(res.message || `Installing ${entry.name}...`);
      await refreshModels();
    } catch (err) {
      toastError(err instanceof Error ? err.message : `Failed to install ${entry.name}`);
    } finally {
      setBusyId(null);
    }
  };

  const handleRuntimeAction = async (
    engine: EngineCatalogEntry,
    action: "repair" | "probe" | "remove",
  ) => {
    setRuntimeBusy(engine.id);
    try {
      if (action === "repair") {
        const res = await api.repairRuntime(engine.id);
        success(res.message || `Repairing the ${engine.name} runtime.`);
      } else if (action === "probe") {
        const res = await api.probeRuntime(engine.id);
        if (res.ok) success(res.message);
        else toastError(res.message);
      } else {
        const ok = await confirm({
          title: `Remove the ${engine.name} runtime?`,
          description:
            "This deletes only the isolated Python environment. Installed weights and saved voices stay untouched.",
          confirmLabel: "Remove Runtime",
          destructive: true,
        });
        if (!ok) return;
        await api.removeRuntime(engine.id);
        success(`Removed the ${engine.name} runtime.`);
      }
      await refreshModels();
    } catch (err) {
      toastError(
        err instanceof Error ? err.message : `The ${engine.name} runtime action failed.`,
      );
    } finally {
      setRuntimeBusy(null);
    }
  };

  const handleCancelEngine = async (engine: EngineCatalogEntry) => {
    try {
      await api.cancelEngineOperation(engine.id);
      await refreshModels();
      success(`Cancelled the ${engine.name} install.`);
    } catch (err) {
      toastError(
        err instanceof Error ? err.message : `Could not cancel ${engine.name}.`,
      );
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

  const handleRemoveVariant = async (entry: EngineVariantEntry) => {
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
      if (entry.is_custom) {
        await api.deleteCustomModel(entry.id);
      } else {
        const res = await api.removeVariant(entry.id);
        if (res?.removed === false) {
          toastError(`Could not remove ${entry.name}.`);
          return;
        }
      }
      success(isLocalCustom ? `Unregistered ${entry.name}.` : `Removed ${entry.name}.`);
      // Refresh the dialog and the Models page together: the catalog, the
      // provider list, the folder's free space and the loaded model memory
      // all change when weights disappear.
      await refreshModels();
      await queryClient.invalidateQueries({ queryKey: ["settings"] });
    } catch (err) {
      toastError(err instanceof Error ? err.message : `Failed to remove ${entry.name}`);
    } finally {
      setBusyId(null);
    }
  };

  const handleSelectEngineVariant = async (engineId: string, modelId: string) => {
    try {
      await api.setActiveEngineModel(engineId, modelId);
      await refreshModels();
      await queryClient.invalidateQueries({ queryKey: ["settings"] });
      success("Active weights updated.");
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to switch active weights");
    }
  };

  const handleSetCapabilityPreference = async (
    engine: EngineCatalogEntry,
    capability: string,
    variant: EngineVariantEntry,
  ) => {
    try {
      await api.setCapabilityPreference(engine.id, capability, variant.id);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["models-catalog"] }),
        queryClient.invalidateQueries({ queryKey: ["providers"] }),
      ]);
      success(
        `${variant.name} now handles ${capabilityVisual(capability).label}.`,
      );
    } catch (err) {
      toastError(
        err instanceof Error
          ? err.message
          : `Could not assign ${variant.name} to that role.`,
      );
    }
  };

  const handleVerifyVariant = async (variant: EngineVariantEntry) => {
    setVerifyingVariantId(variant.id);
    try {
      const res = await api.verifyVariant(variant.id);
      await queryClient.invalidateQueries({ queryKey: ["models-catalog"] });
      if (res.ok) {
        success(res.message || `${variant.name} verified.`);
      } else {
        toastError(res.message || `${variant.name} failed verification.`);
      }
    } catch (err) {
      toastError(
        err instanceof Error ? err.message : `Could not verify ${variant.name}.`,
      );
    } finally {
      setVerifyingVariantId(null);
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

  const refreshAll = async () => {
    setProviderBusy(true);
    try {
      await api.reloadProviders();
      await queryClient.invalidateQueries({ queryKey: ["providers"] });
      await queryClient.invalidateQueries({ queryKey: ["models-catalog"] });
      await queryClient.invalidateQueries({ queryKey: ["models-memory"] });
      success("Reloaded models and providers.");
    } catch (err) {
      toastError(
        err instanceof Error ? err.message : "Could not reload models and providers.",
      );
    } finally {
      setProviderBusy(false);
    }
  };

  const handleHfTest = async () => {
    setHfBusy(true);
    try {
      const res = await api.testHfToken(hfTokenDraft.trim() || undefined);
      if (res.ok) success(res.message);
      else toastError(res.message);
      await refreshModels();
    } catch (err) {
      toastError(err instanceof Error ? err.message : "The token test failed.");
    } finally {
      setHfBusy(false);
    }
  };

  const handleHfSave = async () => {
    setHfBusy(true);
    try {
      await api.saveHfToken(hfTokenDraft.trim());
      setHfTokenDraft("");
      await refreshModels();
      setHfOpen(false);
      success("Hugging Face token saved.");
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Could not save the token.");
    } finally {
      setHfBusy(false);
    }
  };

  const handleHfRemove = async () => {
    setHfBusy(true);
    try {
      await api.clearHfToken();
      setHfTokenDraft("");
      await refreshModels();
      success("Removed the Hugging Face token.");
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Could not remove the token.");
    } finally {
      setHfBusy(false);
    }
  };

  const handleUnload = async (payload?: {
    engine_id?: string;
    variant_id?: string;
  }) => {
    const key = payload?.engine_id
      ? `${payload.engine_id}:${payload.variant_id ?? ""}`
      : "all";
    setUnloading(key);
    try {
      const next = await api.unloadModel(payload);
      queryClient.setQueryData(["models-memory"], next);
      await queryClient.invalidateQueries({ queryKey: ["models-catalog"] });
      success(payload?.engine_id ? "Model unloaded." : "All loaded models unloaded.");
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Could not unload the model.");
    } finally {
      setUnloading(null);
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

  const memory = memoryData ?? catalogData?.memory ?? null;
  const loadedModels = memory?.loaded_models ?? [];
  const gpuHolders = memory?.gpu_holders ?? [];

  const installedEngines = useMemo(
    () =>
      (catalogData?.engines ?? [])
        .filter((engine) => engine.installed_size_bytes > 0)
        .sort((a, b) => b.installed_size_bytes - a.installed_size_bytes),
    [catalogData?.engines],
  );

  const hfConfigured = Boolean(catalogData?.hf_token?.configured);
  const hfStatusLabel = hfConfigured
    ? `Hugging Face: ${catalogData?.hf_token?.username || "connected"}`
    : "Hugging Face: not connected";

  // The active model folder's real free space wins over the catalog fallback.
  const diskFreeLabel =
    storageData?.folder?.free_label ||
    storageData?.disk_free_label ||
    catalogData?.disk_free_label ||
    "";

  const hardware = catalogData?.hardware;
  const hardwareLabel = useMemo(() => {
    if (!hardware) return "";
    if (hardware.cuda_available) {
      const name = hardware.cuda_device_name || "CUDA";
      return hardware.cuda_vram_gb > 0
        ? `${name}, ${hardware.cuda_vram_gb} GB`
        : name;
    }
    if (
      /darwin/i.test(hardware.system) &&
      !/x86_64/i.test(hardware.machine)
    ) {
      return "Apple Silicon";
    }
    return "CPU";
  }, [hardware]);
  const hardwareTitle = hardware
    ? [
        hardware.system,
        hardware.machine,
        hardware.ram_gb > 0 ? `${hardware.ram_gb} GB RAM` : "",
      ]
        .filter(Boolean)
        .join(" ")
    : "";

  const activeFilterCount =
    (installFilter === "all" ? 0 : 1) + (capabilityFilter === "all" ? 0 : 1);
  const installFilterLabel =
    INSTALL_FILTERS.find((option) => option.value === installFilter)?.label ??
    "Filtered";
  const capabilityFilterLabel =
    CAPABILITY_FILTERS.find((option) => option.value === capabilityFilter)?.label ??
    "Filtered";

  return (
    <div className="mx-auto max-w-4xl space-y-5 animate-fade-up">
      <PageHeader
        title="Models"
        subtitle="Install voice engines, connect cloud APIs, and manage spaCy languages."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {hardwareLabel && (
              <span
                className="inline-flex h-[var(--control-height-icon)] shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full border border-[var(--c-border)] px-2.5 text-xs font-medium text-[var(--c-ink-2)]"
                title={hardwareTitle}
              >
                <Cpu className="h-3.5 w-3.5" aria-hidden="true" />
                {hardwareLabel}
              </span>
            )}
            <Popover
              ariaLabel="Storage and GPU memory"
              panelClassName="w-[21rem] max-w-[calc(100vw-2rem)] space-y-3"
              trigger={(triggerProps) => (
                <button {...triggerProps} type="button" className={chipTriggerClass}>
                  <Folder className="h-3.5 w-3.5" aria-hidden="true" />
                  {diskFreeLabel ? `${diskFreeLabel} free` : "Storage"}
                </button>
              )}
            >
              {catalogData ? (
                <>
                  <div className="space-y-1.5">
                    <div className={kickerClass}>Model storage</div>
                    <ModelFoldersControl mode="compact" />
                  </div>

                  {installedEngines.length > 0 && (
                    <div className="space-y-1 border-t border-[var(--c-border)] pt-2.5">
                      <div className={kickerClass}>Used by engine</div>
                      {installedEngines.map((engine) => (
                        <div
                          key={engine.id}
                          className="flex items-center justify-between gap-3 text-[11.5px]"
                        >
                          <span className="min-w-0 truncate text-[var(--c-ink-2)]">
                            {engine.name}
                          </span>
                          <span className="shrink-0 tabular-nums text-[var(--c-ink-3)]">
                            {formatBytes(engine.installed_size_bytes)}
                          </span>
                        </div>
                      ))}
                    </div>
                  )}

                  <div className="flex items-center justify-between gap-2 border-t border-[var(--c-border)] pt-2.5 text-[11.5px]">
                    <span className="text-[var(--c-ink-2)]">Models disk</span>
                    <span className="shrink-0 tabular-nums text-[var(--c-ink-3)]">
                      {diskFreeLabel} free
                    </span>
                  </div>

                  <div className="space-y-2 border-t border-[var(--c-border)] pt-2.5">
                    <div className={kickerClass}>GPU memory</div>
                    {!memory ? (
                      <p className="text-[11px] text-[var(--c-ink-3)]">
                        Memory status is unavailable right now.
                      </p>
                    ) : !memory.gpu_available ? (
                      <p className="text-[11px] text-[var(--c-ink-3)]">
                        No GPU detected. Engines run on the CPU.
                      </p>
                    ) : (
                      <>
                        <div className="flex items-baseline justify-between gap-2">
                          <span className="min-w-0 truncate text-[11.5px] font-medium text-[var(--c-ink)]">
                            {memory.gpu_name || "GPU"}
                          </span>
                          <span className="shrink-0 text-[10.5px] tabular-nums text-[var(--c-ink-3)]">
                            {formatBytes(memory.gpu_total_bytes)} total
                          </span>
                        </div>
                        <ProgressBar
                          className="h-1"
                          value={
                            memory.gpu_total_bytes > 0
                              ? memory.gpu_used_by_abogen_bytes /
                                memory.gpu_total_bytes
                              : 0
                          }
                        />
                        <div className="flex flex-wrap gap-x-3 gap-y-0.5 text-[10.5px] tabular-nums text-[var(--c-ink-3)]">
                          <span>
                            {formatBytes(memory.gpu_used_by_abogen_bytes)} used by Abogen
                          </span>
                          <span>{formatBytes(memory.gpu_free_bytes)} free</span>
                        </div>
                      </>
                    )}

                    {loadedModels.length > 0 && (
                      <div className="space-y-1">
                        {loadedModels.length > 1 && (
                          <div className="flex justify-end">
                            <button
                              type="button"
                              className={inlineActionClass}
                              disabled={unloading === "all"}
                              onClick={() => void handleUnload()}
                            >
                              Unload all
                            </button>
                          </div>
                        )}
                        {loadedModels.map((model) => {
                          const key = `${model.engine_id}:${model.variant_id}`;
                          return (
                            <div
                              key={key}
                              className="flex items-center justify-between gap-2 text-[11.5px]"
                            >
                              <span className="min-w-0 truncate text-[var(--c-ink-2)]">
                                {model.variant_name}
                                <span className="ml-1 text-[10.5px] tabular-nums text-[var(--c-ink-3)]">
                                  {formatBytes(model.memory_bytes || model.measured_bytes)}
                                </span>
                              </span>
                              <button
                                type="button"
                                className={inlineActionClass}
                                disabled={unloading === key}
                                onClick={() =>
                                  void handleUnload({
                                    engine_id: model.engine_id,
                                    variant_id: model.variant_id,
                                  })
                                }
                              >
                                Unload
                              </button>
                            </div>
                          );
                        })}
                      </div>
                    )}

                    {gpuHolders.length > 0 && (
                      <div className="space-y-1 border-t border-[var(--c-border)] pt-2">
                        <div className={kickerClass}>Holding the GPU</div>
                        {gpuHolders.map((holder) => (
                          <div
                            key={`${holder.engine_id}:${holder.variant_id}`}
                            className="flex items-center justify-between gap-2 text-[11.5px]"
                          >
                            <span className="min-w-0 truncate text-[var(--c-ink-2)]">
                              {holder.variant_name}
                              <span className="ml-1 text-[10.5px] tabular-nums text-[var(--c-ink-3)]">
                                {formatBytes(holder.memory_bytes || holder.measured_bytes)}
                              </span>
                            </span>
                            <span className="shrink-0 text-[10.5px] text-[var(--c-ink-3)]">
                              {holder.state === "loading" ? "Loading" : "In use"}
                            </span>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                </>
              ) : (
                <p className="text-[11px] text-[var(--c-ink-3)]">
                  Storage information is loading.
                </p>
              )}
            </Popover>

            <Popover
              ariaLabel="Hugging Face access"
              open={hfOpen}
              onOpenChange={(open) => {
                setHfOpen(open);
                if (!open) setHfTokenDraft("");
              }}
              panelClassName="w-72 space-y-2.5"
              trigger={(triggerProps) => (
                <button {...triggerProps} type="button" className={chipTriggerClass}>
                  <span className="max-w-[85vw] truncate sm:max-w-none">
                    {hfStatusLabel}
                  </span>
                </button>
              )}
            >
              <div className="space-y-1">
                <div className={kickerClass}>Hugging Face</div>
                <p className="text-[11px] leading-relaxed text-[var(--c-ink-3)]">
                  Optional. Needed for gated models and higher download limits.
                </p>
              </div>
              <Input
                type="password"
                autoComplete="off"
                spellCheck={false}
                value={hfTokenDraft}
                onChange={(event) => setHfTokenDraft(event.target.value)}
                placeholder={
                  hfConfigured
                    ? catalogData?.hf_token?.masked || "hf_..."
                    : "hf_..."
                }
                aria-label="Hugging Face read token"
                className="font-mono text-xs"
              />
              {hfConfigured && (
                <p className="text-[10.5px] text-[var(--c-ink-3)]">
                  {catalogData?.hf_token?.source === "environment"
                    ? "Using the HF_TOKEN environment variable."
                    : "Saved on this computer."}
                </p>
              )}
              <div className="flex flex-wrap items-center gap-1.5">
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={hfBusy}
                  onClick={() => void handleHfTest()}
                >
                  Test
                </Button>
                <Button
                  size="sm"
                  variant="primary"
                  disabled={hfBusy || !hfTokenDraft.trim()}
                  onClick={() => void handleHfSave()}
                >
                  Save
                </Button>
                {hfConfigured && (
                  <Button
                    size="sm"
                    variant="ghost"
                    className="hover:text-[var(--c-danger)]"
                    disabled={hfBusy}
                    onClick={() => void handleHfRemove()}
                  >
                    Remove
                  </Button>
                )}
              </div>
            </Popover>

            <IconButton
              title="Refresh"
              aria-label="Refresh models and providers"
              disabled={providerBusy}
              onClick={() => void refreshAll()}
            >
              <RefreshCw className={cn("h-4 w-4", providerBusy && "animate-spin")} />
            </IconButton>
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

      <div className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2 border-b border-[var(--c-border)]">
          <UnderlineTabs
            ariaLabel="Models sections"
            bordered={false}
            className="flex-wrap"
            value={tab}
            onChange={(v) => setTab(v as ModelsTab)}
            options={[
              {
                value: "local",
                label: (
                  <>
                    Local
                    <span className="font-normal tabular-nums text-[var(--c-ink-3)]">
                      {localInstalledCount}/{totalEngineCount}
                    </span>
                  </>
                ),
              },
              {
                value: "cloud",
                label: (
                  <>
                    API providers
                    <span className="font-normal tabular-nums text-[var(--c-ink-3)]">
                      {apiProviders.length}/{totalApiProviderCount}
                    </span>
                  </>
                ),
              },
              {
                value: "spacy",
                label: (
                  <>
                    spaCy languages
                    <span className="font-normal tabular-nums text-[var(--c-ink-3)]">
                      {spacyInstalledCount}/{catalogData?.spacy_models?.length ?? 0}
                    </span>
                  </>
                ),
              },
            ]}
          />

          {tab === "cloud" && (
            <Button
              size="sm"
              variant="secondary"
              className="mb-2"
              onClick={() => {
                setEditingProvider(null);
                setConfigurePreset(null);
                setApiModalOpen(true);
              }}
            >
              <Plus className="h-3.5 w-3.5" />
              Add provider
            </Button>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2 md:ml-auto">
          <SearchInput
            value={search}
            onChange={setSearch}
            placeholder="Search models, languages, or licenses..."
            aria-label="Search models"
            className="w-full sm:w-60"
          />

          {tab === "local" && (
            <>
              <Popover
                ariaLabel="Model filters"
                panelClassName="w-64 space-y-2"
                trigger={(triggerProps) => (
                  <Button
                    {...triggerProps}
                    size="sm"
                    variant="secondary"
                    className="h-11 shrink-0"
                  >
                    <SlidersHorizontal
                      className="h-3.5 w-3.5"
                      aria-hidden="true"
                    />
                    {activeFilterCount > 0
                      ? `Filters (${activeFilterCount})`
                      : "Filters"}
                  </Button>
                )}
              >
                <div className="space-y-1">
                  <div className={kickerClass}>Status</div>
                  <Dropdown
                    ariaLabel="Filter engines by install state"
                    value={installFilter}
                    onValueChange={(v) => setInstallFilter(v as InstallFilter)}
                    options={INSTALL_FILTERS}
                  />
                </div>
                <div className="space-y-1">
                  <div className={kickerClass}>Capabilities</div>
                  <Dropdown
                    ariaLabel="Filter engines by capability"
                    value={capabilityFilter}
                    onValueChange={setCapabilityFilter}
                    options={CAPABILITY_FILTERS}
                  />
                </div>
                {activeFilterCount > 0 && (
                  <Button
                    size="sm"
                    variant="ghost"
                    className="h-7 w-full justify-start"
                    onClick={() => {
                      setInstallFilter("all");
                      setCapabilityFilter("all");
                    }}
                  >
                    Clear filters
                  </Button>
                )}
              </Popover>

              {installFilter !== "all" && (
                <span className="inline-flex items-center gap-1 text-[11px] text-[var(--c-ink-3)]">
                  {installFilterLabel}
                  <button
                    type="button"
                    className={inlineActionClass}
                    onClick={() => setInstallFilter("all")}
                  >
                    Clear
                  </button>
                </span>
              )}

              {capabilityFilter !== "all" && (
                <span className="inline-flex items-center gap-1 text-[11px] text-[var(--c-ink-3)]">
                  {capabilityFilterLabel}
                  <button
                    type="button"
                    className={inlineActionClass}
                    onClick={() => setCapabilityFilter("all")}
                  >
                    Clear
                  </button>
                </span>
              )}
            </>
          )}
        </div>
      </div>

      {loadedModels.length > 0 && (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] px-3 py-2 text-[11px]">
          <span className="inline-flex shrink-0 items-center gap-1.5 font-medium text-[var(--c-ink-2)]">
            <MemoryStick className="h-3.5 w-3.5 text-[var(--c-ink-3)]" aria-hidden="true" />
            GPU memory
          </span>
          <span className="tabular-nums text-[var(--c-ink-3)]">
            {formatBytes(memory?.gpu_used_by_abogen_bytes ?? 0)} used by Abogen
            {memory?.gpu_available
              ? ` of ${formatBytes(memory.gpu_total_bytes)}, ${formatBytes(memory.gpu_free_bytes)} free`
              : ""}
          </span>
          <div className="flex min-w-0 flex-wrap items-center gap-1">
            {loadedModels.map((model) => {
              const key = `${model.engine_id}:${model.variant_id}`;
              return (
                <span
                  key={key}
                  className="inline-flex items-center gap-1 rounded-full border border-[var(--c-border)] py-0.5 pl-2 pr-1 text-[10.5px] text-[var(--c-ink-2)]"
                >
                  <span className="max-w-40 truncate">{model.variant_name}</span>
                  <button
                    type="button"
                    className={inlineActionClass}
                    disabled={unloading === key}
                    onClick={() =>
                      void handleUnload({
                        engine_id: model.engine_id,
                        variant_id: model.variant_id,
                      })
                    }
                  >
                    Unload
                  </button>
                </span>
              );
            })}
          </div>
        </div>
      )}

      {/* Tab 1: Local engines. One flat list row per engine; details and model
          choice live in the engine dialog. */}
      {tab === "local" && (
        <div className="space-y-4">
          {localInstalledCount === 0 && (catalogData?.engines?.length ?? 0) > 0 && (
            <div className="space-y-1.5 rounded-lg border border-[var(--c-border)] px-4 py-3">
              <div className="text-[12.5px] font-medium text-[var(--c-ink)]">
                Start with Kokoro 82M
              </div>
              <p className="text-[11.5px] leading-relaxed text-[var(--c-ink-2)]">
                About 420 MB, 54 preset voices, fast on a CPU. It is the smallest
                engine and a good first install; you can add others later.
              </p>
              <Button
                size="sm"
                variant="secondary"
                onClick={() => {
                  const kokoro = (catalogData?.engines ?? []).find(
                    (engine) => engine.id === "kokoro",
                  );
                  if (kokoro) openEngineDialog(kokoro);
                }}
              >
                Set up Kokoro
              </Button>
            </div>
          )}

          <ListSection>
            {engineGroups.map((engine) => {
            const provider = localProvidersById.get(engine.id);
            const engineLabel = provider ? formatProviderName(provider) : engine.name;
            const allReady =
              engine.variants.length > 0 &&
              engine.ready_count === engine.variants.length;
            const live = findEngineActivityProgress({
              engine,
              activityItems,
              variantId: engine.busy_variant || undefined,
            });
            const rowBusy = Boolean(engine.busy || live);
            const setupLabel = rowBusy
              ? "Manage"
              : allReady
                ? "Manage"
                : engine.ready_count > 0 || engine.installed_count > 0
                  ? "Finish setup"
                  : "Set up";
            const hasParameters =
              engine.id !== "kokoro" &&
              provider !== undefined &&
              (engine.id === "supertonic" ||
                (provider.parameters ?? []).filter((p) => p.id !== "speed").length >
                  0);

            return (
              <ListSectionRow key={engine.id}>
                <span
                  className={cn(
                    "mt-0.5 shrink-0",
                    engine.installed_count > 0 || engine.ready_count > 0
                      ? "text-[var(--c-local)]"
                      : "text-[var(--c-ink-3)]",
                  )}
                >
                  <AudioLines className="h-4 w-4" />
                </span>

                <div className="min-w-0 flex-1 space-y-1">
                  <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                    <span className="text-sm font-medium text-[var(--c-ink)]">
                      {engineLabel}
                    </span>
                    {rowBusy ? (
                      <span className="inline-flex items-center gap-1 text-[11px] text-[var(--c-accent)]">
                        <Loader2 className="h-3 w-3 animate-spin" />
                        Installing
                      </span>
                    ) : engine.ready_count > 0 ? (
                      <span className="text-[11px] tabular-nums text-[var(--c-ink-3)]">
                        {engine.ready_count}/{engine.variants.length} ready
                      </span>
                    ) : (
                      <span className="text-[11px] text-[var(--c-ink-3)]">
                        Not installed
                      </span>
                    )}
                    {engine.routing && (
                      <span
                        className="inline-flex"
                        title={engine.routing.reason}
                      >
                        <Badge tone={routingTone(engine.routing.status)}>
                          {engine.routing.label}
                        </Badge>
                      </span>
                    )}
                  </div>
                  <p className="text-xs text-[var(--c-ink-2)]">{engine.description}</p>
                  <CapabilityList
                    capabilities={engine.capabilities}
                    labels={engine.capability_labels}
                  />
                  {rowBusy && (
                    <div className="max-w-md space-y-1 pt-0.5">
                      <div className="flex items-center justify-between gap-2 text-[11px]">
                        <span className="min-w-0 truncate text-[var(--c-ink-2)]">
                          {live
                            ? `${live.label} - ${live.percent}%`
                            : "Starting install..."}
                        </span>
                        <button
                          type="button"
                          className={inlineActionClass}
                          onClick={() => void handleCancelEngine(engine)}
                        >
                          Cancel
                        </button>
                      </div>
                      <ProgressBar
                        value={live?.progress ?? 0}
                        accent
                        className="h-1"
                      />
                    </div>
                  )}
                  {!engine.compatibility.compatible && (
                    <p className="text-[11px] text-[var(--c-warning)]">
                      {engine.compatibility.reasons.join(" ")}
                    </p>
                  )}
                </div>

                <div className="flex shrink-0 items-center gap-1">
                  {hasParameters && provider && engine.ready_count > 0 && (
                    <IconButton
                      title={`${engineLabel} settings`}
                      aria-label={`${engineLabel} settings`}
                      onClick={() => setSettingsProvider(provider)}
                    >
                      <SettingsIcon className="h-4 w-4" />
                    </IconButton>
                  )}
                  <IconButton
                    title={`About ${engineLabel}`}
                    aria-label={`About ${engineLabel}`}
                    onClick={() => setAboutEngine(engine)}
                  >
                    <Info className="h-4 w-4" />
                  </IconButton>
                  <Button
                    size="sm"
                    variant={allReady ? "ghost" : "secondary"}
                    onClick={() => openEngineDialog(engine)}
                  >
                    {setupLabel}
                  </Button>
                </div>
              </ListSectionRow>
            );
          })}
            {engineGroups.length === 0 && (
              <div className="py-10 text-center text-xs text-[var(--c-ink-3)]">
                No local engines match the current search or filters.
              </div>
            )}
          </ListSection>
        </div>
      )}

      {/* Tab 2: Cloud & Self-Hosted API Providers */}
      {tab === "cloud" && (
        <ListSection
          title={`API Providers (${apiProviders.length})`}
          description={
            <>
              Privacy notice: Cloud API providers receive your book&apos;s text (in
              chunks) and your API key every time you synthesize with them, and may
              log or retain that text under their own privacy policy. Local servers
              keep text inside your network.
            </>
          }
        >
          {filteredCloud.map((item) => {
            const configured = item.configured;
            const preset = item.preset;
            const title = configured?.name || preset?.name || "API Provider";
            const description = configured?.description || preset?.description || "";
            const testResult = configured
              ? providerTestResults[configured.id]
              : undefined;
            return (
              <ListSectionRow key={configured?.id || preset?.id || title}>
                <Cloud
                  className={cn(
                    "mt-0.5 h-4 w-4 shrink-0",
                    configured ? "text-[var(--c-api)]" : "text-[var(--c-ink-3)]",
                  )}
                />
                <div className="min-w-0 flex-1 space-y-0.5">
                  <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                    <span className="text-sm font-medium text-[var(--c-ink)]">
                      {title}
                    </span>
                    {configured && (
                      <span className="text-[11px] tabular-nums text-[var(--c-ink-3)]">
                        {configured.voices.length} voices
                      </span>
                    )}
                  </div>
                  {description && (
                    <p className="text-xs text-[var(--c-ink-2)]">{description}</p>
                  )}
                  {testResult && !testResult.ok && (
                    <p className="text-[11px] text-[var(--c-danger)]">
                      {testResult.message}
                    </p>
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
                        <PlugZap className="h-3.5 w-3.5 text-[var(--c-api)]" />
                        {testingId === configured.id ? "Testing..." : "Test"}
                      </Button>
                      <IconButton
                        title={`Edit ${configured.name}`}
                        aria-label={`Edit ${configured.name}`}
                        onClick={() => {
                          setConfigurePreset(null);
                          setEditingProvider(configured);
                          setApiModalOpen(true);
                        }}
                      >
                        <SettingsIcon className="h-4 w-4" />
                      </IconButton>
                      <IconButton
                        title={`Remove ${configured.name}`}
                        aria-label={`Remove ${configured.name}`}
                        className="hover:text-[var(--c-danger)]"
                        onClick={async () => {
                          await confirm({
                            title: `Remove "${configured.name}"?`,
                            description:
                              "This API provider and its saved settings will be removed.",
                            confirmLabel: "Remove Provider",
                            destructive: true,
                            onConfirm: async () => {
                              await api.deleteApiProvider(configured.id);
                              await queryClient.invalidateQueries({
                                queryKey: ["providers"],
                              });
                              success(`Removed ${configured.name}.`);
                            },
                          });
                        }}
                      >
                        <Trash2 className="h-4 w-4" />
                      </IconButton>
                    </>
                  )}
                </div>
              </ListSectionRow>
            );
          })}
        </ListSection>
      )}

      {/* Tab 3: spaCy Sentence Segmentation Engine + Manual Language Models */}
      {tab === "spacy" && (
        <div className="space-y-4">
          <Alert tone="info" title="spaCy Text Segmentation (Runtime Built-in)">
            The spaCy engine is included with Abogen to detect natural sentence
            boundaries for subtitles and non-English speech. Download only the
            language models you read.
          </Alert>

          <ListSection>
            {filteredSpacy.map((entry) => {
              const taskId = `spacy:${entry.id}`;
              const isRowActive = activeModelId === taskId || busyId === taskId;
              return (
                <ListSectionRow key={entry.id}>
                  <Languages className="mt-0.5 h-4 w-4 shrink-0 text-[var(--c-ink-3)]" />
                  <div className="min-w-0 flex-1 space-y-0.5">
                    <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                      <span className="text-sm font-medium text-[var(--c-ink)]">
                        {entry.label}
                      </span>
                      <span className="font-mono text-[10.5px] text-[var(--c-ink-3)]">
                        {entry.id}
                      </span>
                    </div>
                    <div className="flex flex-wrap items-center gap-x-3 text-[11px] text-[var(--c-ink-3)]">
                      <span className="tabular-nums">{entry.size_label}</span>
                      <span>{entry.license_name}</span>
                      <span className="inline-flex items-center gap-1">
                        {entry.installed ? (
                          <>
                            <CheckCircle2 className="h-3 w-3 text-[var(--c-success)]" />
                            Installed
                          </>
                        ) : (
                          <>
                            <CircleDashed className="h-3 w-3" />
                            Not downloaded
                          </>
                        )}
                      </span>
                    </div>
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
                      <IconButton
                        title={`Remove ${entry.label}`}
                        aria-label={`Remove ${entry.label}`}
                        className="hover:text-[var(--c-danger)]"
                        disabled={anyTaskRunning}
                        onClick={() => void handleDeleteSpacy(entry)}
                      >
                        <Trash2 className="h-4 w-4" />
                      </IconButton>
                    ) : (
                      <Button
                        size="sm"
                        variant="secondary"
                        disabled={anyTaskRunning}
                        onClick={() => void handleInstallSpacy(entry)}
                      >
                        <Download className="h-3.5 w-3.5" />
                        Download
                      </Button>
                    )}
                  </div>
                </ListSectionRow>
              );
            })}
          </ListSection>
        </div>
      )}

      <EngineDialog
        open={engineDialogId !== null}
        engine={dialogEngine}
        mode="setup"
        runtimeBusy={runtimeBusy === dialogEngine?.id}
        acceptedLicenses={acceptedLicenseKeys(settingValues.accepted_engine_licenses)}
        activityItems={activityItems}
        modelStorageConfigured={catalogData?.model_storage_configured}
        onClose={() => setEngineDialogId(null)}
        onOpenAbout={(engine) => {
          setEngineDialogId(null);
          setAboutEngine(engine);
        }}
        onInstall={(variantIds) => void handleInstallMany(variantIds)}
        onInstallOne={(variantId) => void handleInstallMany([variantId])}
        onLicenseRequired={(variant) => {
          const info: EngineLicenseInfo =
            licenseInfoForEngine(variant.engine_id) ?? {
              engineId: variant.engine_id,
              engineName: variant.name,
              licenseName: variant.license_name,
              licenseUrl: variant.license_url,
              requiresAcceptance: true,
              acceptanceKey: variant.acceptance_key,
              summary: variant.quality_notes,
              restrictions: [],
            };
          setPendingInstallBatch({ ids: [variant.id] });
          setReviewLicense(info);
        }}
        onUse={(variant) => {
          setEngineDialogId(null);
          if (dialogEngine) {
            void handleSelectEngineVariant(dialogEngine.id, variant.id);
          }
        }}
        onRemove={handleRemoveVariant}
        onCancel={(engine) => void handleCancelEngine(engine)}
        onAddWeights={(engine) => {
          setEngineDialogId(null);
          setCustomInitialEngine(engine.id);
          setCustomModalOpen(true);
        }}
        onRuntimeAction={handleRuntimeAction}
        onSetCapabilityPreference={(engine, capability, variant) => {
          void handleSetCapabilityPreference(engine, capability, variant);
        }}
        onOpenHfToken={() => {
          setEngineDialogId(null);
          setHfOpen(true);
        }}
        onVerifyVariant={handleVerifyVariant}
        verifyingVariantId={verifyingVariantId}
      />

      <EngineAboutModal
        open={aboutEngine !== null}
        engine={aboutEngine}
        onClose={() => setAboutEngine(null)}
        onSetup={(engine) => openEngineDialog(engine)}
      />

      <EngineLicenseAcceptanceModal
        info={reviewLicense}
        open={reviewLicense !== null}
        accepted={false}
        onClose={() => {
          setReviewLicense(null);
          setPendingInstallModel(null);
          setPendingInstallBatch(null);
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
          const batch = pendingInstallBatch;
          setReviewLicense(null);
          setPendingInstallModel(null);
          setPendingInstallBatch(null);
          setEngineDialogId(null);
          if (batch) {
            void runInstallBatch(batch.ids);
          } else if (model) {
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
        onAdded={({ modelId, installAfter }) => {
          void refreshModels();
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
