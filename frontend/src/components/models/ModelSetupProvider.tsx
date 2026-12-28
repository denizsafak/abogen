import {
  createContext,
  lazy,
  Suspense,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  api,
  type EngineCatalogEntry,
  type EngineVariantEntry,
} from "../../api/client";
import {
  acceptedLicenseKeys,
  licenseFallbackForVariant,
  licenseInfoForEngine,
  type EngineLicenseInfo,
} from "../../lib/engineLicenses";
import { useSettings } from "../../lib/settings";
import { useToast } from "../../lib/toast";
import { Alert, LoadingState, Modal, useDialog } from "../ui";
import { capabilityVisual } from "./CapabilityList";

const LazyEngineDialog = lazy(() =>
  import("./EngineDialog").then((m) => ({ default: m.EngineDialog })),
);
const LazyEngineAboutModal = lazy(() =>
  import("./EngineAboutModal").then((m) => ({ default: m.EngineAboutModal })),
);
const LazyEngineLicenseAcceptanceModal = lazy(() =>
  import("../voices/EngineLicenseAcceptanceModal").then((m) => ({
    default: m.EngineLicenseAcceptanceModal,
  })),
);

export interface OpenEngineSetupOptions {
  /** Variant to highlight when the pop-up opens (for example a missing preset). */
  variantId?: string;
}

interface ModelSetupContextValue {
  openEngineSetup: (engineId: string, options?: OpenEngineSetupOptions) => void;
}

const ModelSetupContext = createContext<ModelSetupContextValue>({
  openEngineSetup: () => undefined,
});

/** Open the shared model setup pop-up from anywhere in the app. */
export function useModelSetup(): ModelSetupContextValue {
  return useContext(ModelSetupContext);
}

interface SetupTarget {
  engineId: string;
  variantId?: string;
}

/**
 * Global host for the Models setup pop-up.
 *
 * The Voices catalog, Voice Designer and preview error actions open this
 * dialog in place instead of navigating away to the Models page. It shares
 * the exact query keys, license gate and install actions with ModelsPage, so
 * installs started here update every surface behind the pop-up.
 */
export function ModelSetupProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const { confirm } = useDialog();
  const { success, error: toastError } = useToast();
  const { values: settingValues, setValue: setSetting } = useSettings();
  const [target, setTarget] = useState<SetupTarget | null>(null);
  const [lastEngine, setLastEngine] = useState<EngineCatalogEntry | null>(null);
  const [aboutEngine, setAboutEngine] = useState<EngineCatalogEntry | null>(null);
  const [runtimeBusy, setRuntimeBusy] = useState<string | null>(null);
  const [verifyingVariantId, setVerifyingVariantId] = useState<string | null>(null);
  const [reviewLicense, setReviewLicense] = useState<EngineLicenseInfo | null>(null);
  const [pendingInstallBatch, setPendingInstallBatch] = useState<{
    ids: string[];
  } | null>(null);

  const open = target !== null;
  const { data: catalogData, isLoading: catalogLoading } = useQuery({
    queryKey: ["models-catalog"],
    queryFn: api.getModelsCatalog,
    enabled: open,
  });

  const { data: activityData } = useQuery({
    queryKey: ["activity", "models"],
    queryFn: () => api.getActivity({ limit: 60 }),
    staleTime: 2_000,
    enabled: open,
    refetchInterval: open ? 2_000 : false,
  });

  const activityItems = activityData?.items ?? [];
  const dialogEngine = useMemo(
    () =>
      target
        ? (catalogData?.engines ?? []).find((engine) => engine.id === target.engineId) ?? null
        : null,
    [catalogData?.engines, target],
  );
  // Keep the last resolved engine mounted with open=false while closing so
  // Modal's presence exit animation can play; reopening swaps in the new one.
  const resolvedEngine = dialogEngine ?? lastEngine;

  useEffect(() => {
    if (dialogEngine) setLastEngine(dialogEngine);
  }, [dialogEngine]);

  const openEngineSetup = useCallback(
    (engineId: string, options?: OpenEngineSetupOptions) => {
      const clean = (engineId || "").trim();
      if (!clean) return;
      setAboutEngine(null);
      setTarget({ engineId: clean, variantId: options?.variantId });
    },
    [],
  );

  const closeSetup = useCallback(() => setTarget(null), []);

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
      toastError(
        err instanceof Error ? err.message : "Could not start the install.",
      );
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
    try {
      const res = await api.removeVariant(entry.id);
      if (res?.removed === false) {
        toastError(`Could not remove ${entry.name}.`);
        return;
      }
      success(`Removed ${entry.name}.`);
      await refreshModels();
      await queryClient.invalidateQueries({ queryKey: ["settings"] });
    } catch (err) {
      toastError(
        err instanceof Error ? err.message : `Failed to remove ${entry.name}`,
      );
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
      success(`${variant.name} now handles ${capabilityVisual(capability).label}.`);
    } catch (err) {
      toastError(
        err instanceof Error
          ? err.message
          : `Could not assign ${variant.name} to that role.`,
      );
    }
  };

  const handleRuntimeAction = async (
    engine: EngineCatalogEntry,
    action: "update" | "repair" | "probe" | "remove",
  ) => {
    setRuntimeBusy(engine.id);
    try {
      if (action === "update") {
        const res = await api.updateAudioCppRuntime();
        if (res.started || res.already_running) {
          success(res.message || "Updating audio.cpp runtime.");
        } else {
          toastError(res.message || "Could not start the audio.cpp update.");
        }
      } else if (action === "repair") {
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
        err instanceof Error
          ? err.message
          : `The ${engine.name} runtime action failed.`,
      );
    } finally {
      setRuntimeBusy(null);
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

  const contextValue = useMemo(
    () => ({ openEngineSetup }),
    [openEngineSetup],
  );

  return (
    <ModelSetupContext.Provider value={contextValue}>
      {children}

      {open && catalogLoading && !dialogEngine ? (
        <Modal
          open
          onClose={closeSetup}
          title="Loading model..."
          maxWidth="max-w-2xl"
        >
          <LoadingState label="Loading model details..." />
        </Modal>
      ) : null}

      {open && !catalogLoading && !dialogEngine ? (
        <Modal
          open
          onClose={closeSetup}
          title="Model details unavailable"
          maxWidth="max-w-2xl"
        >
          <Alert tone="warning" title="This model could not be found">
            Reload the app or open the Models page to refresh the model
            catalogue.
          </Alert>
        </Modal>
      ) : null}

      {resolvedEngine ? (
        <Suspense fallback={null}>
          <LazyEngineDialog
            open={open && dialogEngine !== null}
            engine={resolvedEngine}
            mode="setup"
            runtimeBusy={runtimeBusy === resolvedEngine.id}
            acceptedLicenses={acceptedLicenseKeys(
              settingValues.accepted_engine_licenses,
            )}
            activityItems={activityItems}
            modelStorageConfigured={catalogData?.model_storage_configured}
            onClose={closeSetup}
            onOpenAbout={(engine) => {
              setTarget(null);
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
            onRuntimeAction={(engine, action) =>
              void handleRuntimeAction(engine, action)
            }
            onSetCapabilityPreference={(engine, capability, variant) => {
              void handleSetCapabilityPreference(engine, capability, variant);
            }}
            onVerifyVariant={handleVerifyVariant}
            verifyingVariantId={verifyingVariantId}
          />
        </Suspense>
      ) : null}

      {aboutEngine !== null && (
        <Suspense fallback={null}>
          <LazyEngineAboutModal
            open
            engine={aboutEngine}
            onClose={() => setAboutEngine(null)}
            onSetup={(engine) => {
              setAboutEngine(null);
              openEngineSetup(engine.id);
            }}
          />
        </Suspense>
      )}

      {reviewLicense !== null && (
        <Suspense fallback={null}>
          <LazyEngineLicenseAcceptanceModal
            info={reviewLicense}
            open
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
        </Suspense>
      )}
    </ModelSetupContext.Provider>
  );
}
