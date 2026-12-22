import { useEffect, useMemo, useRef, useState, type ReactElement } from "react";
import { useNavigate } from "react-router-dom";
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
  Trash2,
} from "lucide-react";
import {
  api,
  type ApiProviderPreset,
  type EngineCatalogEntry,
  type EngineVariantEntry,
  type ModelsCatalogResponse,
  type ProviderDescriptor,
  type SpacyModelCatalogEntry,
} from "../api/client";
import { ApiProviderModal } from "../components/models/ApiProviderModal";
import {
  CAPABILITY_ORDER,
  CapabilityList,
  capabilityVisual,
} from "../components/models/CapabilityList";
import { DeviceChip } from "../components/models/DeviceChip";
import { formatHardwareLabel, formatHardwareTitle } from "../components/models/hardwareLabel";
import { EngineAboutModal } from "../components/models/EngineAboutModal";
import { EngineDialog } from "../components/models/EngineDialog";
import { LanguageBadgeList } from "../components/models/LanguageBadgeList";
import { ModelFoldersControl } from "../components/models/ModelFoldersControl";
import { LanguageFlagIcon } from "../components/voices/VoiceIcons";
import {
  compareLanguagesByPopularity,
  languageBaseKey,
  languageEquivalenceKey,
  languageSearchText,
  matchesLanguageQuery,
  resolveModelLanguages,
} from "../lib/languageSystem";
import {
  findAudioCppRuntimeActivityProgress,
  findEngineActivityProgress,
  findSpacyActivityProgress,
  findVariantActivityProgress,
} from "../components/models/setupSteps";
import {
  Alert,
  Button,
  Dropdown,
  EmptyState,
  IconButton,
  Input,
  ListSection,
  ListSectionRow,
  PageHeader,
  Popover,
  ProgressBar,
  SearchInput,
  SkeletonRows,
  UnderlineTabs,
  cn,
  useDialog,
} from "../components/ui";
import { EngineLicenseAcceptanceModal } from "../components/voices/EngineLicenseAcceptanceModal";
import { DynamicModelConfigModal } from "../components/models/DynamicModelConfigModal";
import { formatProviderName } from "../components/voices/voiceUtils";
import { compareAlphabetical } from "../lib/alphabetic";
import {
  acceptedLicenseKeys,
  licenseFallbackForVariant,
  licenseInfoForEngine,
  type EngineLicenseInfo,
} from "../lib/engineLicenses";
import { errorMessage } from "../lib/errors";
import { formatBytes, modelMemoryBytes, usageRatio } from "../lib/format";
import {
  invalidateActivity,
  invalidateModels,
  invalidateProviders,
} from "../lib/queryInvalidation";
import { useScrollMemoryKey } from "../lib/scrollMemory";
import { useSettings } from "../lib/settings";
import { useToast } from "../lib/toast";

type ModelsTab = "local" | "cloud";
type InstallFilter = "all" | "installed" | "available";

const INSTALL_FILTERS: { value: InstallFilter; label: string }[] = [
  { value: "all", label: "All" },
  { value: "installed", label: "Installed" },
  { value: "available", label: "Available" },
];

const CAPABILITY_FILTERS = [
  { value: "all", label: "All capabilities" },
  ...CAPABILITY_ORDER.map((capability) => {
    const visual = capabilityVisual(capability);
    return { value: visual.key, label: visual.label };
  }),
];

/** Quiet pill used for the header's storage and Hugging Face controls. */
const chipTriggerClass =
  "ds-focus inline-flex h-[var(--control-height-icon)] shrink-0 cursor-pointer items-center gap-1.5 whitespace-nowrap rounded-full border border-[var(--c-border)] bg-[var(--c-surface)] px-2.5 text-xs font-medium text-[var(--c-ink-2)] transition-colors hover:border-[var(--c-border-strong)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] motion-reduce:transition-none";

/** Small uppercase section label shared by the popover sections. */
const kickerClass =
  "text-[10.5px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]";

/** Low-key inline text action (Unload, and similar row actions). */
const inlineActionClass =
  "inline-flex min-h-[44px] cursor-pointer items-center justify-center rounded-xs px-1 text-[10.5px] font-medium text-[var(--c-ink-3)] transition-colors hover:text-[var(--c-ink)] ds-focus disabled:cursor-not-allowed disabled:opacity-45 motion-reduce:transition-none sm:min-h-0";

/** Optimistically flip one spaCy model's installed state in the catalog cache. */
function patchSpacyInstalled(
  queryClient: ReturnType<typeof useQueryClient>,
  modelId: string,
  installed: boolean,
): void {
  queryClient.setQueryData<ModelsCatalogResponse>(["models-catalog"], (previous) => {
    if (!previous?.spacy_models) return previous;
    return {
      ...previous,
      spacy_models: previous.spacy_models.map((entry) =>
        entry.id === modelId ? { ...entry, installed } : entry,
      ),
    };
  });
}

/**
 * Unified top-level Models workspace (moved from Settings > Providers & Models).
 * One clean list per category with zero duplicate engine blocks:
 * - Local Models: one minimal row per engine (capability chips, Info, Set up),
 *   with model choice, details and the unified install action in the dialog
 * - Cloud APIs: external & self-hosted server connections
 * - Text Segmentation (spaCy): built-in spaCy runtime with manual per-language model management
 */
export function ModelsPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { confirm } = useDialog();
  const { success, error: toastError } = useToast();
  const { values: settingValues, setValue: setSetting } = useSettings();

  const [tab, setTab] = useState<ModelsTab>("local");
  useScrollMemoryKey(`models:${tab}`);
  const [search, setSearch] = useState("");
  const [installFilter, setInstallFilter] = useState<InstallFilter>("all");
  const [capabilityFilter, setCapabilityFilter] = useState("all");
  const [languageFilter, setLanguageFilter] = useState("all");
  const [busyId, setBusyId] = useState<string | null>(null);
  const [providerBusy, setProviderBusy] = useState(false);
  const [alignerStarting, setAlignerStarting] = useState(false);
  const [runtimeUpdateStarting, setRuntimeUpdateStarting] = useState(false);
  const [switchingToManaged, setSwitchingToManaged] = useState(false);

  // License gate modal before installing restricted models
  const [reviewLicense, setReviewLicense] = useState<EngineLicenseInfo | null>(null);
  const [pendingInstallBatch, setPendingInstallBatch] = useState<{
    ids: string[];
  } | null>(null);

  // Provider configuration modals
  const [settingsProvider, setSettingsProvider] = useState<ProviderDescriptor | null>(null);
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

  const {
    data: providersData,
    isLoading: providersLoading,
    isError: providersError,
    error: providersErrorDetail,
    refetch: refetchProviders,
  } = useQuery({
    queryKey: ["providers"],
    queryFn: api.getProviders,
    staleTime: 60_000,
  });

  const {
    data: catalogData,
    isLoading: catalogLoading,
    isError: catalogError,
    error: catalogErrorDetail,
    refetch: refetchCatalog,
  } = useQuery({
    queryKey: ["models-catalog"],
    queryFn: api.getModelsCatalog,
    staleTime: 30_000,
  });

  // Shared with ModelFoldersControl; carries the active folder's real free space.
  const { data: storageData } = useQuery({
    queryKey: ["model-storage"],
    queryFn: api.getModelStorage,
    staleTime: 15_000,
  });

  // Shared query key with AppShell, which already polls every 10s.
  const { data: memoryData } = useQuery({
    queryKey: ["models-memory"],
    queryFn: api.getMemoryStatus,
    staleTime: 5_000,
  });

  const { data: activityData } = useQuery({
    queryKey: ["activity", "models"],
    queryFn: () => api.getActivity({ limit: 60 }),
    staleTime: 2_000,
    // SSE invalidation already refreshes this, and a short poll keeps the
    // inline progress smooth while an engine or shared model install runs.
    refetchInterval: (query) => {
      if (
        catalogData?.audiocpp?.updating ||
        (catalogData?.engines ?? []).some((engine) => engine.busy)
      ) {
        return 2_000;
      }
      const items = query.state.data?.items ?? [];
      return items.some((item) => item.active) ? 2_000 : false;
    },
  });
  const activityItems = activityData?.items ?? [];
  const runtimeUpdateLive = useMemo(
    () => findAudioCppRuntimeActivityProgress(activityItems),
    [activityItems],
  );
  const audiocppUpdating = Boolean(
    runtimeUpdateLive || catalogData?.audiocpp?.updating || runtimeUpdateStarting,
  );
  const prevRuntimeActiveRef = useRef(false);
  useEffect(() => {
    const isActive = Boolean(runtimeUpdateLive);
    if (isActive || catalogData?.audiocpp?.installed) {
      setRuntimeUpdateStarting(false);
    }
    if (prevRuntimeActiveRef.current && !isActive) {
      void invalidateModels(queryClient);
      void invalidateProviders(queryClient);
    }
    prevRuntimeActiveRef.current = isActive;
  }, [runtimeUpdateLive, catalogData?.audiocpp?.installed, queryClient]);
  const alignerVariantId = catalogData?.aligner?.variant_id ?? "";
  const alignerLive = useMemo(
    () =>
      findVariantActivityProgress({
        variantId: alignerVariantId,
        engineId: catalogData?.aligner?.engine_id,
        activityItems,
      }),
    [alignerVariantId, catalogData?.aligner?.engine_id, activityItems],
  );
  const alignerBusy = Boolean(alignerLive || alignerStarting);
  useEffect(() => {
    if (alignerLive || catalogData?.aligner?.installed) {
      setAlignerStarting(false);
    }
  }, [alignerLive, catalogData?.aligner?.installed]);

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

  // Unified API provider list: preset rows get Configure; configured
  // providers get the API blue status plus Test/Edit/Remove.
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
    const titleOf = (item: {
      preset?: ApiProviderPreset;
      configured?: ProviderDescriptor;
    }) => item.configured?.name || item.preset?.name || "";
    return items.sort(
      (a, b) =>
        compareAlphabetical(titleOf(a), titleOf(b)) ||
        compareAlphabetical(
          a.configured?.id || a.preset?.id || "",
          b.configured?.id || b.preset?.id || "",
        ),
    );
  }, [apiProviders, presets]);
  // The API providers tab lists configured providers plus unconfigured presets.
  const totalApiProviderCount = providerListItems.length;

  const resolvedLanguagesByEngine = useMemo(() => {
    const map = new Map<string, ReturnType<typeof resolveModelLanguages>>();
    for (const engine of catalogData?.engines ?? []) {
      map.set(engine.id, resolveModelLanguages(engine.languages, engine.language_items));
    }
    return map;
  }, [catalogData?.engines]);

  const languageFilterOptions = useMemo(() => {
    const byKey = new Map<
      string,
      { value: string; label: string; searchText: string; icon: ReactElement }
    >();
    for (const items of resolvedLanguagesByEngine.values()) {
      for (const item of items) {
        if (item.multilingual) {
          if (!byKey.has("na")) {
            byKey.set("na", {
              value: "na",
              label: "Multilingual",
              searchText: "Multilingual na auto 646 languages",
              icon: <LanguageFlagIcon code="na" label="Multilingual" decorative />,
            });
          }
          continue;
        }
        const key = languageBaseKey(item.code) || item.code.toLowerCase();
        if (!key || byKey.has(key)) continue;
        const cleanLabel = item.label.replace(/^American |^British |^Brazilian |^Mandarin /, "");
        byKey.set(key, {
          value: key,
          label: cleanLabel,
          searchText: languageSearchText(item.code, `${cleanLabel} ${item.label}`, item.nativeName),
          icon: <LanguageFlagIcon code={item.country || item.code} label={item.label} decorative />,
        });
      }
    }
    // Include OmniVoice's full 646-language catalog so users can filter Models
    // by any language OmniVoice speaks (e.g. Kabyle, Yoruba, Asturian, etc.).
    for (const lang of localProvidersById.get("omnivoice")?.supported_languages ?? []) {
      const rawCode = String(lang.code ?? "").trim().toLowerCase();
      const label = String(lang.label ?? "").trim();
      if (!rawCode || !label) continue;
      const equivKey = languageEquivalenceKey(rawCode);
      if (byKey.has(equivKey)) continue;
      byKey.set(rawCode, {
        value: rawCode,
        label,
        searchText: languageSearchText(rawCode, label, lang.native_name),
        icon: <LanguageFlagIcon code={rawCode} label={label} decorative />,
      });
    }
    const sorted = Array.from(byKey.values()).sort((a, b) =>
      compareLanguagesByPopularity(
        { code: a.value, label: a.label },
        { code: b.value, label: b.label },
      ),
    );
    return [
      { value: "all", label: "All languages", searchText: "All languages" },
      ...sorted,
    ];
  }, [resolvedLanguagesByEngine, localProvidersById]);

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
    if (languageFilter !== "all") {
      const filterEquiv = languageEquivalenceKey(languageFilter);
      engines = engines.filter((engine) => {
        const items = resolvedLanguagesByEngine.get(engine.id) ?? [];
        const providerLangs = localProvidersById.get(engine.id)?.supported_languages ?? [];
        if (languageFilter === "na") {
          return (
            items.some((item) => item.multilingual) ||
            (engine.language_count ?? Math.max(items.length, providerLangs.length)) >= 20
          );
        }
        if (
          providerLangs.some((lang) => {
            const c = String(lang.code ?? "").trim().toLowerCase();
            if (!c) return false;
            return (
              c === languageFilter ||
              languageBaseKey(c) === languageFilter ||
              languageEquivalenceKey(c) === filterEquiv
            );
          })
        ) {
          return true;
        }
        return items.some((item) => {
          if (item.multilingual) return true;
          const base = languageBaseKey(item.code) || item.code.toLowerCase();
          return base === languageFilter || languageEquivalenceKey(item.code) === filterEquiv;
        });
      });
    }
    if (q) {
      const langMatches = (raw: string[], items?: EngineCatalogEntry["language_items"]) =>
        raw.some((code) => code.toLowerCase().includes(q)) ||
        resolveModelLanguages(raw, items).some((item) =>
          matchesLanguageQuery(q, item.code, item.label, item.nativeName),
        );
      const variantMatches = (variant: EngineVariantEntry) =>
        variant.name.toLowerCase().includes(q) ||
        (variant.description ?? "").toLowerCase().includes(q) ||
        (variant.quality_notes ?? "").toLowerCase().includes(q) ||
        langMatches(variant.languages, variant.language_items) ||
        (variant.capability_labels ?? []).some((label) =>
          label.toLowerCase().includes(q),
        ) ||
        variant.license_name.toLowerCase().includes(q);
      engines = engines
        .map((engine) => {
          if (
            engine.name.toLowerCase().includes(q) ||
            engine.description.toLowerCase().includes(q) ||
            engine.id.toLowerCase().includes(q) ||
            langMatches(engine.languages, engine.language_items) ||
            (localProvidersById.get(engine.id)?.supported_languages ?? []).some(
              (lang) => matchesLanguageQuery(q, lang.code, lang.label, lang.native_name),
            )
          ) {
            return engine;
          }
          const variants = engine.variants.filter(variantMatches);
          return variants.length > 0 ? { ...engine, variants } : null;
        })
        .filter((engine): engine is EngineCatalogEntry => engine !== null);
    }
    const engineLabel = (engine: EngineCatalogEntry) => {
      const provider = localProvidersById.get(engine.id);
      return provider ? formatProviderName(provider) : engine.name;
    };
    return [...engines].sort(
      (a, b) =>
        compareAlphabetical(engineLabel(a), engineLabel(b)) ||
        compareAlphabetical(a.id, b.id),
    );
  }, [
    catalogData?.engines,
    q,
    installFilter,
    capabilityFilter,
    languageFilter,
    resolvedLanguagesByEngine,
    localProvidersById,
  ]);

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
    await Promise.all([
      invalidateModels(queryClient),
      invalidateProviders(queryClient),
      invalidateActivity(queryClient),
    ]);
  };

  const runInstallBatch = async (variantIds: string[]) => {
    if (variantIds.length === 0) return;
    try {
      let startedCount = 0;
      let alreadyInstalledCount = 0;
      let alreadyMessage = "";
      for (const variantId of variantIds) {
        const res = await api.installVariant(variantId);
        if (res.already_installed) {
          alreadyInstalledCount += 1;
          alreadyMessage = res.message || alreadyMessage;
          continue;
        }
        if (!res.started) {
          toastError(res.message || `Could not install ${variantId}.`);
          continue;
        }
        startedCount += 1;
      }
      if (startedCount > 0) {
        success(
          startedCount === 1
            ? "Install started."
            : `${startedCount} installs started.`,
        );
      } else if (alreadyInstalledCount > 0) {
        success(alreadyMessage || "Model is already installed.");
      }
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
      const catalogEngine = (catalogData?.engines ?? []).find(
        (item) => item.id === blocked.engine_id,
      );
      const info: EngineLicenseInfo =
        licenseInfoForEngine(
          blocked.engine_id,
          licenseFallbackForVariant(
            catalogEngine?.license_info,
            blocked,
            catalogEngine?.name,
          ),
        ) ?? {
          engineId: blocked.engine_id,
          engineName: catalogEngine?.name || blocked.name,
          licenseName: blocked.license_name,
          licenseUrl: blocked.license_url,
          requiresAcceptance: true,
          acceptanceKey: blocked.acceptance_key,
          summary: catalogEngine?.license_info?.summary || blocked.quality_notes,
          restrictions: catalogEngine?.license_info?.restrictions ?? [],
        };
      setPendingInstallBatch({ ids: variantIds });
      setReviewLicense(info);
      return;
    }
    void runInstallBatch(variantIds);
  };

  const filteredCloud = useMemo(() => {
    if (!q) return providerListItems;
    return providerListItems.filter((item) => {
      const name = (item.configured?.name || item.preset?.name || "").toLowerCase();
      const desc = (item.configured?.description || item.preset?.description || "").toLowerCase();
      return name.includes(q) || desc.includes(q);
    });
  }, [providerListItems, q]);

  const filteredSpacy = useMemo(() => {
    const items = [...(catalogData?.spacy_models ?? [])].sort(
      (a, b) =>
        compareAlphabetical(a.label || a.id, b.label || b.id) ||
        compareAlphabetical(a.id, b.id),
    );
    if (!q) return items;
    return items.filter(
      (s) => s.id.toLowerCase().includes(q) || s.label.toLowerCase().includes(q),
    );
  }, [catalogData?.spacy_models, q]);

  const anyTaskRunning = Boolean(
    (catalogData?.engines ?? []).some((engine) => engine.busy) || busyId !== null,
  );

  const handleUpdateAudioCpp = async () => {
    setRuntimeUpdateStarting(true);
    try {
      const res = await api.updateAudioCppRuntime();
      if (res.started || res.already_running) {
        success(res.message || "Updating audio.cpp runtime.");
      } else {
        setRuntimeUpdateStarting(false);
        toastError(res.message || "Could not start the audio.cpp update.");
      }
      await refreshModels();
    } catch (err) {
      setRuntimeUpdateStarting(false);
      toastError(
        err instanceof Error
          ? err.message
          : "Could not start the audio.cpp update.",
      );
    }
  };

  const handleCancelAudioCppUpdate = async () => {
    try {
      await api.cancelAudioCppUpdate();
      setRuntimeUpdateStarting(false);
      await refreshModels();
      success("Cancelled the audio.cpp runtime update.");
    } catch (err) {
      toastError(
        err instanceof Error
          ? err.message
          : "Could not cancel the audio.cpp runtime update.",
      );
    }
  };

  const handleUseManagedAudioCpp = async () => {
    setSwitchingToManaged(true);
    try {
      const res = await api.useManagedAudioCppRuntime();
      success(res.message || "Switched to the managed audio.cpp runtime.");
      await refreshModels();
      await queryClient.invalidateQueries({ queryKey: ["settings"] });
    } catch (err) {
      toastError(
        err instanceof Error
          ? err.message
          : "Could not switch to the managed audio.cpp runtime.",
      );
    } finally {
      setSwitchingToManaged(false);
    }
  };

  const handleRuntimeAction = async (
    engine: EngineCatalogEntry,
    action: "update" | "repair" | "probe" | "remove",
  ) => {
    if (action === "update") {
      await handleUpdateAudioCpp();
      return;
    }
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
            "This removes only the shared audio.cpp runtime binary. Downloaded GGUF models and saved voices stay untouched.",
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

  const handleDownloadAligner = async () => {
    const variantId = catalogData?.aligner?.variant_id;
    if (!variantId) return;
    setAlignerStarting(true);
    try {
      await runInstallBatch([variantId]);
    } finally {
      setAlignerStarting(false);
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

  const handleRemoveVariant = async (entry: EngineVariantEntry) => {
    const ok = await confirm({
      title: `Remove "${entry.name}"?`,
      description: `This removes the downloaded weights (${entry.size_label}) from ${catalogData?.models_dir || "your models folder"}. You can re-install anytime.`,
      confirmLabel: "Remove Model",
      destructive: true,
    });
    if (!ok) return;
    setBusyId(entry.id);
    try {
      const res = await api.removeVariant(entry.id);
      if (res?.removed === false) {
        toastError(`Could not remove ${entry.name}.`);
        return;
      }
      success(`Removed ${entry.name}.`);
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

  const handleSetCapabilityPreference = async (
    engine: EngineCatalogEntry,
    capability: string,
    variant: EngineVariantEntry,
  ) => {
    try {
      await api.setCapabilityPreference(engine.id, capability, variant.id);
      await Promise.all([
        invalidateModels(queryClient),
        invalidateProviders(queryClient),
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
      await invalidateModels(queryClient);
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
    try {
      const res = await api.installSpacyModel(entry.id);
      if (!res.started) {
        toastError(res.message || `Could not install ${entry.id}.`);
        return;
      }
      patchSpacyInstalled(queryClient, entry.id, false);
      success(res.message || `Installing ${entry.id}...`);
      void Promise.allSettled([
        invalidateModels(queryClient),
        invalidateActivity(queryClient),
      ]);
    } catch (err) {
      toastError(err instanceof Error ? err.message : `Failed to install ${entry.id}`);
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
    const taskId = `spacy:${entry.id}`;
    setBusyId(taskId);
    try {
      const res = await api.deleteSpacyModel(entry.id);
      if (res?.deleted === false) {
        toastError(`Could not remove ${entry.id}.`);
        void Promise.allSettled([
          invalidateModels(queryClient),
          invalidateActivity(queryClient),
        ]);
        return;
      }
      // Update the row immediately so the loading indicator is replaced by
      // Install and the notification appears without waiting for background
      // catalog/storage refreshes.
      patchSpacyInstalled(queryClient, entry.id, false);
      success(`Removed ${entry.id}.`);
      void Promise.allSettled([
        invalidateModels(queryClient),
        invalidateActivity(queryClient),
      ]);
    } catch (err) {
      toastError(err instanceof Error ? err.message : `Failed to remove ${entry.id}`);
    } finally {
      setBusyId((current) => (current === taskId ? null : current));
    }
  };

  const refreshAll = async () => {
    setProviderBusy(true);
    try {
      await api.reloadProviders();
      await Promise.all([
        invalidateProviders(queryClient),
        invalidateModels(queryClient),
      ]);
      success("Reloaded models and providers.");
    } catch (err) {
      toastError(
        err instanceof Error ? err.message : "Could not reload models and providers.",
      );
    } finally {
      setProviderBusy(false);
    }
  };

  const handleTestApiProvider = async (provider: ProviderDescriptor) => {
    setTestingId(provider.id);
    try {
      const res = await api.testApiProvider({
        provider_id: provider.id,
        base_url: provider.base_url || "",
        adapter: provider.adapter,
        preset: provider.preset,
        use_saved_key: true,
      });
      setProviderTestResults((prev) => ({
        ...prev,
        [provider.id]: { ok: res.ok, message: res.message },
      }));
      if (res.ok) success(`${provider.name}: ${res.message}`);
      else toastError(`${provider.name}: ${res.message}`);
    } catch (err) {
      const message =
        err instanceof Error ? err.message : "The provider test failed.";
      setProviderTestResults((prev) => ({
        ...prev,
        [provider.id]: { ok: false, message },
      }));
      toastError(`${provider.name}: ${message}`);
    } finally {
      setTestingId(null);
    }
  };

  const handleRemoveApiProvider = async (provider: ProviderDescriptor) => {
    const ok = await confirm({
      title: `Remove "${provider.name}"?`,
      description: "This API provider and its saved settings will be removed.",
      confirmLabel: "Remove Provider",
      destructive: true,
    });
    if (!ok) return;
    try {
      await api.deleteApiProvider(provider.id);
      await invalidateProviders(queryClient);
      setProviderTestResults((prev) => {
        const next = { ...prev };
        delete next[provider.id];
        return next;
      });
      success(`Removed ${provider.name}.`);
    } catch (err) {
      toastError(
        err instanceof Error ? err.message : `Could not remove ${provider.name}.`,
      );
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
      const next = await api.unloadModel({
        engine_id: payload?.engine_id,
        variant_id: payload?.variant_id,
        force: true,
      });
      queryClient.setQueryData(["models-memory"], next);
      await queryClient.invalidateQueries({ queryKey: ["models-memory"] });
      await queryClient.refetchQueries({ queryKey: ["models-memory"] });
      await invalidateModels(queryClient);
      if ((next.unloaded ?? 0) > 0) {
        success(payload?.engine_id ? "Model unloaded." : "All loaded models unloaded.");
      } else {
        success("No loaded model was found to unload.");
      }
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
      if (m.installed) {
        readyEngines.add(m.engine_id);
      }
    }
    return readyEngines.size;
  }, [catalogData?.models]);
  const spacyModels = catalogData?.spacy_models ?? [];
  const spacyInstalledCount = spacyModels.filter((s) => s.installed).length;
  const spacyTotalCount = spacyModels.length;

  const memory = memoryData ?? catalogData?.memory ?? null;
  const loadedModels = useMemo(
    () =>
      [...(memory?.loaded_models ?? [])].sort(
        (a, b) =>
          compareAlphabetical(a.variant_name || "", b.variant_name || "") ||
          compareAlphabetical(
            `${a.engine_id}:${a.variant_id}`,
            `${b.engine_id}:${b.variant_id}`,
          ),
      ),
    [memory?.loaded_models],
  );
  const gpuHolders = useMemo(
    () =>
      [...(memory?.gpu_holders ?? [])].sort(
        (a, b) =>
          compareAlphabetical(a.variant_name || "", b.variant_name || "") ||
          compareAlphabetical(
            `${a.engine_id}:${a.variant_id}`,
            `${b.engine_id}:${b.variant_id}`,
          ),
      ),
    [memory?.gpu_holders],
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

  // Total disk used by models, runtimes and related caches. The backend
  // de-duplicates overlapping cache paths and symlinked snapshots.
  const storageUsedBytes =
    storageData?.total_used_bytes ??
    storageData?.used_bytes ??
    storageData?.folder?.total_used_bytes ??
    storageData?.folder?.used_bytes ??
    0;
  const storageUsedLabel =
    storageData?.total_used_label ||
    storageData?.used_label ||
    storageData?.folder?.total_used_label ||
    storageData?.folder?.used_label ||
    formatBytes(storageUsedBytes);
  const storageBreakdown = storageData?.breakdown ??
    storageData?.folder?.breakdown ?? [
      {
        key: "models",
        label: "Models",
        bytes: storageData?.models_bytes ?? storageData?.folder?.models_bytes ?? 0,
        size_label:
          storageData?.models_label ||
          storageData?.folder?.models_label ||
          formatBytes(storageData?.models_bytes ?? storageData?.folder?.models_bytes ?? 0),
      },
      {
        key: "runtimes",
        label: "Runtimes",
        bytes:
          storageData?.runtimes_bytes ??
          storageData?.folder?.runtimes_bytes ??
          0,
        size_label:
          storageData?.runtimes_label ||
          storageData?.folder?.runtimes_label ||
          formatBytes(
            storageData?.runtimes_bytes ??
              storageData?.folder?.runtimes_bytes ??
              0,
          ),
      },
      {
        key: "related",
        label: "Caches and temp files",
        bytes:
          storageData?.related_bytes ?? storageData?.folder?.related_bytes ?? 0,
        size_label:
          storageData?.related_label ||
          storageData?.folder?.related_label ||
          formatBytes(
            storageData?.related_bytes ??
              storageData?.folder?.related_bytes ??
              0,
          ),
      },
    ];

  const hardware = catalogData?.hardware;
  const hardwareLabel = useMemo(
    () => (hardware ? formatHardwareLabel(hardware) : ""),
    [hardware],
  );
  const hardwareTitle = hardware ? formatHardwareTitle(hardware) : "";

  const activeFilterCount =
    (installFilter === "all" ? 0 : 1) +
    (capabilityFilter === "all" ? 0 : 1) +
    (languageFilter === "all" ? 0 : 1);
  const installFilterLabel =
    INSTALL_FILTERS.find((option) => option.value === installFilter)?.label ??
    "Filtered";
  const capabilityFilterLabel =
    CAPABILITY_FILTERS.find((option) => option.value === capabilityFilter)?.label ??
    "Filtered";
  const languageFilterLabel =
    languageFilterOptions.find((option) => option.value === languageFilter)?.label ??
    languageFilter;

  return (
    <div className="mx-auto max-w-4xl space-y-5 animate-fade-up">
      <PageHeader
        title="Models"
        subtitle="Install voice engines, connect cloud APIs, and manage spaCy languages."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {hardwareLabel && (
              <span
                className="inline-flex h-[var(--control-height-icon)] shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full border border-[var(--c-border)] bg-[var(--c-surface)] px-2.5 text-xs font-medium text-[var(--c-ink-2)]"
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
              {catalogData || storageData ? (
                <>
                  <div className="space-y-2">
                    <div className="flex items-start justify-between gap-3">
                      <div className="space-y-0.5">
                        <div className={kickerClass}>Storage</div>
                        <div className="flex items-baseline gap-1.5">
                          <span className="text-lg font-semibold tabular-nums text-[var(--c-ink)]">
                            {storageUsedLabel}
                          </span>
                          <span className="text-[11px] text-[var(--c-ink-3)]">
                            used
                          </span>
                        </div>
                      </div>
                      {diskFreeLabel && (
                        <span className="shrink-0 whitespace-nowrap pt-4 text-[11px] tabular-nums text-[var(--c-ink-3)]">
                          {diskFreeLabel} free
                        </span>
                      )}
                    </div>
                    {storageBreakdown.some((item) => item.bytes > 0) && (
                      <div className="space-y-1">
                        {storageBreakdown.map((item) => (
                          <div
                            key={item.key}
                            className="flex items-center justify-between gap-3 text-[11px]"
                          >
                            <span className="text-[var(--c-ink-2)]">
                              {item.label}
                            </span>
                            <span className="shrink-0 tabular-nums text-[var(--c-ink-3)]">
                              {item.size_label || formatBytes(item.bytes)}
                            </span>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>

                  <div className="space-y-1.5 border-t border-[var(--c-border)] pt-2.5">
                    <div className={kickerClass}>Model folder</div>
                    <ModelFoldersControl mode="compact" />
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
                          value={usageRatio(
                            memory.gpu_used_by_abogen_bytes,
                            memory.gpu_total_bytes,
                          )}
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
                                  {formatBytes(modelMemoryBytes(model))}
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
                                {formatBytes(modelMemoryBytes(holder))}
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
              <RefreshCw
                className={cn(
                  "h-4 w-4",
                  providerBusy && "animate-spin motion-reduce:animate-none",
                )}
                aria-hidden="true"
              />
            </IconButton>
          </div>
        }
      />

      {(catalogError || providersError) && (
        <div className="space-y-2">
          {catalogError && (
            <Alert
              tone="danger"
              title="Could not load the model catalog"
              action={
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => void refetchCatalog()}
                >
                  Retry
                </Button>
              }
            >
              {errorMessage(
                catalogErrorDetail,
                "The model catalog could not be loaded.",
              ).trim()}
            </Alert>
          )}
          {providersError && (
            <Alert
              tone="danger"
              title="Could not load providers"
              action={
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => void refetchProviders()}
                >
                  Retry
                </Button>
              }
            >
              {errorMessage(
                providersErrorDetail,
                "Provider settings could not be loaded.",
              ).trim()}
            </Alert>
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
            ]}
          />

          {tab === "cloud" && (
            <Button
              size="sm"
              variant="accent"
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
                <div className="space-y-1">
                  <div className={kickerClass}>Language</div>
                  <Dropdown
                    ariaLabel="Filter engines by language"
                    searchable
                    searchPlaceholder="Search 646 languages..."
                    value={languageFilter}
                    onValueChange={setLanguageFilter}
                    options={languageFilterOptions}
                  />
                </div>
                {activeFilterCount > 0 && (
                  <Button
                    size="sm"
                    variant="ghost"
                    className="w-full justify-start min-h-[44px] sm:min-h-0"
                    onClick={() => {
                      setInstallFilter("all");
                      setCapabilityFilter("all");
                      setLanguageFilter("all");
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

              {languageFilter !== "all" && (
                <span className="inline-flex items-center gap-1 text-[11px] text-[var(--c-ink-3)]">
                  {languageFilterLabel}
                  <button
                    type="button"
                    className={inlineActionClass}
                    onClick={() => setLanguageFilter("all")}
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

      {(() => {
        const audiocpp = catalogData?.audiocpp;
        const releaseTag = audiocpp?.release_tag || (audiocpp?.pinned_version ? `v${audiocpp.pinned_version}` : "");
        const installedVersion = audiocpp?.version
          ? `v${String(audiocpp.version).replace(/^v/, "")}`
          : "";
        if (audiocppUpdating) {
          return (
            <Alert
              tone="info"
              title={`Updating audio.cpp runtime${releaseTag ? ` to ${releaseTag}` : ""}`}
            >
              <div className="space-y-1.5" role="status" aria-live="polite">
                <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
                  <span className="inline-flex min-w-0 items-center gap-1.5 text-[var(--c-ink-2)]">
                    <Loader2
                      className="h-3.5 w-3.5 shrink-0 animate-spin text-[var(--c-accent)] motion-reduce:animate-none"
                      aria-hidden="true"
                    />
                    <span className="truncate font-medium text-[var(--c-ink)]">
                      {runtimeUpdateLive
                        ? runtimeUpdateLive.label
                        : `Downloading pinned audio.cpp${releaseTag ? ` ${releaseTag}` : ""}...`}
                    </span>
                  </span>
                  <div className="flex items-center gap-2">
                    {runtimeUpdateLive && (
                      <span className="shrink-0 rounded-full bg-[var(--c-surface)] px-2 py-0.5 tabular-nums text-[var(--c-ink-3)]">
                        {runtimeUpdateLive.percent}%
                      </span>
                    )}
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => void handleCancelAudioCppUpdate()}
                    >
                      Cancel
                    </Button>
                  </div>
                </div>
                <ProgressBar
                  value={runtimeUpdateLive?.progress ?? 0}
                  accent
                  label="audio.cpp runtime update progress"
                  className="h-1"
                />
              </div>
            </Alert>
          );
        }
        if (audiocpp?.state === "update_required") {
          if (audiocpp.custom_binary_path) {
            return (
              <Alert
                tone="warning"
                title={`Custom audio.cpp binary does not match ${releaseTag || "pinned release"}`}
              >
                <p>{audiocpp.reason}</p>
                {audiocpp.custom_binary_from_env && (
                  <p className="mt-1 text-[11px]">
                    <code>ABOGEN_AUDIOCPP_BINARY</code> is set in the environment. Unset it and
                    restart Abogen to switch to the managed runtime.
                  </p>
                )}
                <div className="mt-2 flex flex-wrap items-center gap-2">
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={switchingToManaged || Boolean(audiocpp.custom_binary_from_env)}
                    onClick={() => void handleUseManagedAudioCpp()}
                  >
                    <Download className="h-3.5 w-3.5" aria-hidden="true" />
                    {switchingToManaged
                      ? "Switching..."
                      : `Switch to managed audio.cpp${releaseTag ? ` (${releaseTag})` : ""}`}
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => navigate("/settings")}
                  >
                    <SettingsIcon className="h-3.5 w-3.5" aria-hidden="true" />
                    Settings
                  </Button>
                </div>
              </Alert>
            );
          }
          return (
            <Alert
              tone="warning"
              title={`audio.cpp ${releaseTag || "runtime"} update required`}
            >
              <p>
                {installedVersion
                  ? `Installed: ${installedVersion}. Required for this version of Abogen: ${releaseTag}. `
                  : `This version of Abogen requires audio.cpp ${releaseTag}. `}
                Downloaded models and saved voices stay untouched.
              </p>
              {audiocpp.offline_mode && (
                <p className="mt-1 text-[11px]">
                  Strict Offline Mode paused automatic updates. Disable it once in Settings to
                  update audio.cpp.
                </p>
              )}
              <div className="mt-2">
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => void handleUpdateAudioCpp()}
                >
                  <Download className="h-3.5 w-3.5" aria-hidden="true" />
                  {`Update audio.cpp${releaseTag ? ` to ${releaseTag}` : ""}`}
                </Button>
              </div>
            </Alert>
          );
        }
        return null;
      })()}

      {catalogData?.audiocpp?.espeak?.available && (
        <div className="flex flex-wrap items-center gap-2 text-[11px] text-[var(--c-ink-3)]">
          <span>
            Phonemizers: eSpeak NG ({catalogData.audiocpp.espeak.source || catalogData.audiocpp.espeak.mode})
          </span>
          {catalogData.audiocpp.japanese?.backend && (
            <span>
              - Japanese Kokoro ({catalogData.audiocpp.japanese.backend})
            </span>
          )}
        </div>
      )}
      {catalogData?.audiocpp?.espeak && !catalogData.audiocpp.espeak.available && (
        <Alert tone="warning" title="eSpeak NG is needed for some local engines">
          <p>{catalogData.audiocpp.espeak.reason}</p>
          <p className="mt-1">{catalogData.audiocpp.espeak.setup_instructions}</p>
          <p className="mt-1 text-[11px]">
            Engines that do not use eSpeak NG and the shared forced aligner work without it.
          </p>
        </Alert>
      )}

      {catalogData?.aligner && !catalogData.aligner.installed && (
        <Alert tone="warning" title="Shared word-level aligner not downloaded yet">
          <p>
            Download {catalogData.aligner.name} ({catalogData.aligner.size_label}) to get
            exact word-level subtitles and Reader highlighting across every TTS
            engine. Without it, subtitles fall back to sentence or chunk timing.
          </p>
          {alignerBusy ? (
            <div className="mt-2 space-y-1.5" role="status" aria-live="polite">
              <div className="flex items-center justify-between gap-2 text-[11px]">
                <span className="inline-flex min-w-0 items-center gap-1.5 text-[var(--c-ink-2)]">
                  <Loader2
                    className="h-3.5 w-3.5 shrink-0 animate-spin text-[var(--c-accent)] motion-reduce:animate-none"
                    aria-hidden="true"
                  />
                  <span className="truncate font-medium text-[var(--c-ink)]">
                    {alignerLive
                      ? alignerLive.label
                      : "Starting the aligner download..."}
                  </span>
                </span>
                {alignerLive && (
                  <span className="shrink-0 rounded-full bg-[var(--c-surface)] px-2 py-0.5 tabular-nums text-[var(--c-ink-3)]">
                    {alignerLive.percent}%
                  </span>
                )}
              </div>
              <ProgressBar
                value={alignerLive?.progress ?? 0}
                accent
                label={`${catalogData.aligner.name} download progress`}
                className="h-1"
              />
            </div>
          ) : (
            <div className="mt-2">
              <Button
                size="sm"
                variant="secondary"
                onClick={() => void handleDownloadAligner()}
              >
                <Download className="h-3.5 w-3.5" aria-hidden="true" />
                Download Qwen3 Forced Aligner 0.6B
              </Button>
            </div>
          )}
        </Alert>
      )}

      {/* Tab 1: Local engines. One flat list row per engine; details and model
          choice live in the engine dialog. */}
      {tab === "local" && (
        <div className="space-y-4">
          {!catalogLoading && localInstalledCount === 0 && (catalogData?.engines?.length ?? 0) > 0 && (
            <div className="space-y-1.5 rounded-lg border border-[var(--c-border)] px-4 py-3">
              <div className="text-[12.5px] font-medium text-[var(--c-ink)]">
                Start with Kokoro 82M
              </div>
              <p className="text-[11.5px] leading-relaxed text-[var(--c-ink-2)]">
                About 180 MB for the Q8_0 model, 54 preset voices, fast on a CPU.
                It is the smallest engine and a good first install; add the
                larger multilingual model for Japanese or other engines later.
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

          <ListSection
            title={`Local models (${localInstalledCount}/${totalEngineCount})`}
            description="Privacy notice: Local models run on this computer and never send your book's text to a cloud service. Weights download once from their official repositories and stay on this device."
          >
            {catalogLoading && (
              <SkeletonRows
                rows={5}
                label="Loading local models..."
                className="px-4 py-2 sm:px-5"
              />
            )}
            {!catalogLoading && engineGroups.map((engine) => {
            const provider = localProvidersById.get(engine.id);
            const engineLabel = provider ? formatProviderName(provider) : engine.name;
            const live = findEngineActivityProgress({
              engine,
              activityItems,
              variantId: engine.busy_variant || undefined,
            });
            const rowBusy = Boolean(engine.busy || live);
            // Installed variants make the engine usable in the app; the other
            // optional variants stay behind the same Manage dialog.
            const isManaged =
              rowBusy || engine.ready_count > 0 || engine.installed_count > 0;
            const setupLabel = isManaged ? "Manage" : "Set up";
            // Every local engine has a Settings entry point. Engines without
            // engine-specific parameters explain the shared global settings
            // instead of hiding the button.
            const hasParameters = provider !== undefined;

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
                        <Loader2 className="h-3 w-3 animate-spin motion-reduce:animate-none" aria-hidden="true" />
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
                  </div>
                  <p className="text-xs text-[var(--c-ink-2)]">{engine.description}</p>
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                    <CapabilityList
                      capabilities={engine.capabilities}
                      labels={engine.capability_labels}
                    />
                    {engine.routing && <DeviceChip routing={engine.routing} />}
                  </div>
                  <LanguageBadgeList
                    languages={engine.languages}
                    languageItems={engine.language_items}
                    allLanguages={provider?.supported_languages}
                    totalCount={engine.language_count}
                    mode="compact"
                    maxVisible={4}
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
                        label={`${engineLabel} install progress`}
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
                    variant={isManaged ? "ghost" : "secondary"}
                    onClick={() => openEngineDialog(engine)}
                  >
                    {setupLabel}
                  </Button>
                </div>
              </ListSectionRow>
            );
          })}
            {!catalogLoading && engineGroups.length === 0 && !catalogError && (
              <EmptyState
                icon={<AudioLines className="h-5 w-5" aria-hidden="true" />}
                title={
                  q
                    ? "No local models match your search"
                    : activeFilterCount > 0
                      ? "No local models match these filters"
                      : "No local engines available"
                }
                description={
                  q || activeFilterCount > 0
                    ? "Try a different search or clear the active filters to see every local engine."
                    : "No local engines are reported by the catalog yet."
                }
                action={
                  q || activeFilterCount > 0 ? (
                    <div className="flex flex-wrap items-center justify-center gap-2">
                      {q && (
                        <Button
                          size="sm"
                          variant="secondary"
                          onClick={() => setSearch("")}
                        >
                          Clear search
                        </Button>
                      )}
                      {activeFilterCount > 0 && (
                        <Button
                          size="sm"
                          variant="secondary"
                          onClick={() => {
                            setInstallFilter("all");
                            setCapabilityFilter("all");
                            setLanguageFilter("all");
                          }}
                        >
                          Clear filters
                        </Button>
                      )}
                    </div>
                  ) : undefined
                }
              />
            )}
          </ListSection>

          <ListSection
            title={`spaCy languages (${spacyInstalledCount}/${spacyTotalCount})`}
            description="Built into Abogen to find natural sentence boundaries for subtitles and non-English speech. Language models run locally on this device; download only the languages you read."
          >
            {catalogLoading && (
              <SkeletonRows
                rows={4}
                label="Loading spaCy languages..."
                className="px-4 py-2 sm:px-5"
              />
            )}
            {!catalogLoading && !catalogError && filteredSpacy.map((entry) => {
              const taskId = `spacy:${entry.id}`;
              const live = findSpacyActivityProgress({
                modelId: entry.id,
                activityItems,
              });
              const isRowActive = Boolean(live);
              const isRemoving = busyId === taskId;
              return (
                <ListSectionRow key={entry.id}>
                  <Languages className="mt-0.5 h-4 w-4 shrink-0 text-[var(--c-ink-3)]" />
                  <div className="min-w-0 flex-1 space-y-1">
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
                    {isRowActive && (
                      <div className="max-w-md space-y-1 pt-0.5">
                        <div className="flex items-center justify-between gap-2 text-[11px]">
                          <span className="min-w-0 truncate text-[var(--c-ink-2)]">
                            {live
                              ? `${live.label} - ${live.percent}%`
                              : "Installing spaCy language model..."}
                          </span>
                        </div>
                        <ProgressBar
                          value={live?.progress ?? 0}
                          accent
                          label={`${entry.id} install progress`}
                          className="h-1"
                        />
                      </div>
                    )}
                  </div>

                  <div className="flex shrink-0 items-center gap-2">
                    {isRemoving ? (
                      <span
                        role="status"
                        aria-label={`Removing ${entry.label}`}
                        className="inline-flex h-8 w-8 items-center justify-center text-[var(--c-ink-3)]"
                      >
                        <Loader2
                          className="h-4 w-4 animate-spin motion-reduce:animate-none"
                          aria-hidden="true"
                        />
                      </span>
                    ) : isRowActive ? (
                      <span
                        role="status"
                        aria-label={`Installing ${entry.label}`}
                        className="inline-flex items-center gap-1.5 text-[11px] text-[var(--c-accent)]"
                      >
                        <Loader2
                          className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none"
                          aria-hidden="true"
                        />
                        Installing
                      </span>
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
                        Install
                      </Button>
                    )}
                  </div>
                </ListSectionRow>
              );
            })}
            {!catalogLoading && filteredSpacy.length === 0 && !catalogError && (
              <EmptyState
                icon={<Languages className="h-5 w-5" aria-hidden="true" />}
                title={
                  q
                    ? "No spaCy languages match your search"
                    : "No spaCy languages available"
                }
                description={
                  q
                    ? "Try a different search or clear it to see every spaCy language."
                    : "No spaCy language models are listed in the catalog yet."
                }
                action={
                  q ? (
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => setSearch("")}
                    >
                      Clear search
                    </Button>
                  ) : undefined
                }
              />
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
          {providersLoading && (
            <SkeletonRows
              rows={4}
              label="Loading API providers..."
              className="px-4 py-2 sm:px-5"
            />
          )}
          {!providersError && (
            <>
              {!providersLoading && filteredCloud.map((item) => {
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
                    <p role="alert" className="text-[11px] text-[var(--c-danger)]">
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
                        onClick={() => void handleTestApiProvider(configured)}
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
                        onClick={() => void handleRemoveApiProvider(configured)}
                      >
                        <Trash2 className="h-4 w-4" />
                      </IconButton>
                    </>
                  )}
                </div>
              </ListSectionRow>
            );
              })}
              {!providersLoading && filteredCloud.length === 0 && (
                <EmptyState
                  icon={<Cloud className="h-5 w-5" aria-hidden="true" />}
                  title={
                    q
                      ? "No API providers match your search"
                      : "No API providers available"
                  }
                  description={
                    q
                      ? "Try a different search or clear it to see every API provider."
                      : "Add an API provider to connect a cloud or self-hosted speech service."
                  }
                  action={
                    q ? (
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => setSearch("")}
                      >
                        Clear search
                      </Button>
                    ) : undefined
                  }
                />
              )}
            </>
          )}
        </ListSection>
      )}

      <EngineDialog
        open={engineDialogId !== null}
        engine={dialogEngine}
        allLanguages={
          dialogEngine ? localProvidersById.get(dialogEngine.id)?.supported_languages : undefined
        }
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
          const catalogEngine = (catalogData?.engines ?? []).find(
            (item) => item.id === variant.engine_id,
          );
          const info: EngineLicenseInfo =
            licenseInfoForEngine(
              variant.engine_id,
              licenseFallbackForVariant(
                catalogEngine?.license_info,
                variant,
                catalogEngine?.name,
              ),
            ) ?? {
              engineId: variant.engine_id,
              engineName: catalogEngine?.name || variant.name,
              licenseName: variant.license_name,
              licenseUrl: variant.license_url,
              requiresAcceptance: true,
              acceptanceKey: variant.acceptance_key,
              summary: catalogEngine?.license_info?.summary || variant.quality_notes,
              restrictions: catalogEngine?.license_info?.restrictions ?? [],
            };
          setPendingInstallBatch({ ids: [variant.id] });
          setReviewLicense(info);
        }}
        onRemove={handleRemoveVariant}
        onCancel={(engine) => void handleCancelEngine(engine)}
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
        allLanguages={
          aboutEngine ? localProvidersById.get(aboutEngine.id)?.supported_languages : undefined
        }
        onClose={() => setAboutEngine(null)}
        onSetup={(engine) => openEngineDialog(engine)}
      />

      <EngineLicenseAcceptanceModal
        info={reviewLicense}
        open={reviewLicense !== null}
        accepted={false}
        onClose={() => {
          setReviewLicense(null);
          setPendingInstallBatch(null);
        }}
        onAccept={async () => {
          if (!reviewLicense) return;
          const next = Array.from(
            new Set([
              ...acceptedLicenseKeys(settingValues.accepted_engine_licenses),
              reviewLicense.acceptanceKey,
            ]),
          );
          const batch = pendingInstallBatch;
          setReviewLicense(null);
          setPendingInstallBatch(null);
          await setSetting("accepted_engine_licenses", next, { notify: false });
          if (batch) {
            void runInstallBatch(batch.ids);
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

      <DynamicModelConfigModal
        open={settingsProvider !== null}
        provider={settingsProvider}
        onClose={() => setSettingsProvider(null)}
      />
    </div>
  );
}
