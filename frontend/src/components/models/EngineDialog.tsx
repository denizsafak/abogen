import { useEffect, useState, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  CheckCircle2,
  CircleDashed,
  Loader2,
  Plus,
  ShieldCheck,
  Trash2,
  Wrench,
  XCircle,
} from "lucide-react";
import {
  api,
  type ActivityItem,
  type EngineCatalogEntry,
  type EngineVariantEntry,
  type ModelStorageFolder,
} from "../../api/client";
import {
  Alert,
  Badge,
  Button,
  CopyButton,
  IconButton,
  Modal,
  ModalFooter,
  Popover,
  ProgressBar,
  RadioCardGroup,
  cn,
} from "../ui";
import { FileBrowserModal } from "../FileBrowserModal";
import { CapabilityList, orderedCapabilityPairs } from "./CapabilityList";
import { EngineAboutModal } from "./EngineAboutModal";
import { useToast } from "../../lib/toast";
import {
  computeSetupPlan,
  pickDefaultSetupVariant,
  type SetupStep,
} from "./setupSteps";

export type EngineDialogMode = "info" | "setup";

export interface EngineDialogProps {
  open: boolean;
  engine: EngineCatalogEntry | null;
  /**
   * Optional for backwards compatibility with the Models page, which still
   * opens this dialog with ``"info"`` from its About icon. That mode is a
   * thin delegate to the shared about pop-up; the setup view below is this
   * dialog's only layout.
   */
  mode?: EngineDialogMode;
  runtimeBusy?: boolean;
  /** Acceptance keys the user already agreed to (shared settings value). */
  acceptedLicenses?: string[];
  /** Live activity items, used to show progress and failure reasons. */
  activityItems?: ActivityItem[];
  onClose: () => void;
  /** Switch between the About pop-up and guided setup. */
  onModeChange?: (mode: EngineDialogMode) => void;
  /** Optional direct hook that opens the shared About pop-up. */
  onOpenAbout?: (engine: EngineCatalogEntry) => void;
  onInstall: (variantIds: string[]) => void;
  onUse: (variant: EngineVariantEntry) => void;
  onRemove: (variant: EngineVariantEntry) => void;
  onCancel: (engine: EngineCatalogEntry) => void;
  onAddWeights: (engine: EngineCatalogEntry) => void;
  onRuntimeAction: (
    engine: EngineCatalogEntry,
    action: "repair" | "probe" | "remove",
  ) => void;
  /** Accept one model license without leaving the guided setup. */
  onAcceptLicense?: (acceptanceKey: string) => void;
  /** Install exactly one variant (guided setup installs one model). */
  onInstallOne?: (variantId: string, targetFolder?: string) => void;
  /**
   * Catalogue flag: false until the user chose a model storage folder.
   * The first download then asks where models should live.
   */
  modelStorageConfigured?: boolean;
  /** Models downloaded across every engine (first-run detection). */
  installedCount?: number;
  /** Suggested first-run folder when no folder is configured yet. */
  defaultModelFolder?: string;
  /** Free space label for the suggested first-run folder. */
  defaultModelFreeLabel?: string;
  /** Move one installed variant into another configured folder. */
  onMoveVariant?: (variant: EngineVariantEntry, targetFolder: string) => void;
}

function formatBytes(bytes: number): string {
  if (!bytes) return "0 MB";
  if (bytes >= 1024 ** 3) {
    const value = bytes / 1024 ** 3;
    return `${value.toFixed(value >= 10 ? 0 : 1)} GB`;
  }
  return `${Math.max(1, Math.round(bytes / 1024 ** 2))} MB`;
}

function variantStatus(variant: EngineVariantEntry) {
  if (variant.state === "unavailable") {
    return { label: "Drive unavailable", className: "text-[var(--c-warning)]" };
  }
  if (variant.state === "broken") {
    return { label: "Needs repair", className: "text-[var(--c-warning)]" };
  }
  if (variant.state === "update_available") {
    return { label: "Update available", className: "text-[var(--c-warning)]" };
  }
  if (variant.ready) {
    return { label: "Installed", className: "text-[var(--c-success)]" };
  }
  if (variant.installed) {
    return { label: "Runtime needed", className: "text-[var(--c-warning)]" };
  }
  return { label: "Not installed", className: "text-[var(--c-ink-3)]" };
}

function Section({
  title,
  children,
  action,
}: {
  title: string;
  children: ReactNode;
  action?: ReactNode;
}) {
  return (
    <section className="space-y-2">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-[10.5px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
          {title}
        </h3>
        {action}
      </div>
      {children}
    </section>
  );
}

function RuntimeRow({
  engine,
  runtimeBusy,
  onRuntimeAction,
}: {
  engine: EngineCatalogEntry;
  runtimeBusy?: boolean;
  onRuntimeAction: EngineDialogProps["onRuntimeAction"];
}) {
  const runtime = engine.runtime;
  if (!engine.runtime_required) {
    return (
      <p className="flex items-center gap-1.5 text-[11px] text-[var(--c-ink-3)]">
        <ShieldCheck className="h-3.5 w-3.5" />
        This engine runs without a separate runtime.
      </p>
    );
  }

  return (
    <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--c-border)] pt-3">
      <div className="min-w-0 space-y-0.5">
        <div className="flex items-center gap-1.5 text-[11.5px] font-medium text-[var(--c-ink-2)]">
          <Wrench className="h-3.5 w-3.5" />
          Runtime
          <span className="font-normal text-[var(--c-ink-3)]">
            {runtime.installed
              ? runtime.python_version
                ? `Python ${runtime.python_version}`
                : "Ready"
              : runtime.state === "broken"
                ? runtime.reason || "Broken, repair required"
                : "Installed automatically with the first model"}
          </span>
        </div>
      </div>
      <div className="flex shrink-0 items-center gap-1">
        {runtime.log_path && (
          <span className="inline-flex items-center gap-0.5 text-[10.5px] text-[var(--c-ink-3)]">
            Log
            <CopyButton
              text={runtime.log_path}
              label="Copy runtime log path"
              title="Copy log path"
            />
          </span>
        )}
        {runtime.installed && (
          <>
            <Button
              size="sm"
              variant="ghost"
              disabled={runtimeBusy}
              onClick={() => onRuntimeAction(engine, "probe")}
            >
              <ShieldCheck className="h-3 w-3" />
              Test
            </Button>
            <Button
              size="sm"
              variant="ghost"
              disabled={runtimeBusy}
              onClick={() => onRuntimeAction(engine, "repair")}
            >
              <Wrench className="h-3 w-3" />
              Repair
            </Button>
            <IconButton
              className="h-7 w-7 text-[var(--c-ink-3)] hover:text-[var(--c-danger)]"
              title="Remove runtime"
              aria-label="Remove runtime"
              disabled={runtimeBusy}
              onClick={() => onRuntimeAction(engine, "remove")}
            >
              <Trash2 className="h-3.5 w-3.5" />
            </IconButton>
          </>
        )}
      </div>
    </div>
  );
}

function PlanStat({ label, value }: { label: string; value: string }) {
  return (
    <div className="space-y-0.5">
      <div className="text-[10px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
        {label}
      </div>
      <div className="text-[12px] font-medium tabular-nums text-[var(--c-ink)]">
        {value}
      </div>
    </div>
  );
}

function stepStatusLabel(status: SetupStep["status"]): string {
  switch (status) {
    case "done":
      return "Done";
    case "running":
      return "In progress";
    case "failed":
      return "Needs attention";
    default:
      return "Waiting";
  }
}

function StepStatusIcon({ status }: { status: SetupStep["status"] }) {
  if (status === "done") {
    return <CheckCircle2 className="h-4 w-4 text-[var(--c-success)]" />;
  }
  if (status === "running") {
    return <Loader2 className="h-4 w-4 animate-spin text-[var(--c-accent)]" />;
  }
  if (status === "failed") {
    return <XCircle className="h-4 w-4 text-[var(--c-danger)]" />;
  }
  return <CircleDashed className="h-4 w-4 text-[var(--c-ink-3)]" />;
}

function SetupStepRow({
  step,
  onRetry,
  retryDisabled,
}: {
  step: SetupStep;
  onRetry: () => void;
  retryDisabled: boolean;
}) {
  return (
    <div className="flex items-start gap-2.5 py-2.5">
      <span className="mt-0.5 shrink-0">
        <StepStatusIcon status={step.status} />
      </span>
      <div className="min-w-0 flex-1 space-y-1">
        <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
          <span className="text-[12px] font-medium text-[var(--c-ink)]">
            {step.label}
          </span>
          <span className="text-[10px] uppercase tracking-wide text-[var(--c-ink-3)]">
            {stepStatusLabel(step.status)}
          </span>
        </div>
        <p
          className={cn(
            "text-[11px] leading-relaxed",
            step.status === "failed"
              ? "text-[var(--c-danger)]"
              : "text-[var(--c-ink-2)]",
          )}
        >
          {step.detail}
        </p>
        {step.status === "running" && step.progress !== undefined && (
          <ProgressBar value={step.progress} accent className="h-1" />
        )}
      </div>
      {step.status === "failed" && (
        <Button
          size="sm"
          variant="secondary"
          className="h-7"
          disabled={retryDisabled}
          onClick={onRetry}
        >
          Retry
        </Button>
      )}
    </div>
  );
}

/**
 * Guided setup and management pop-up for one engine.
 *
 * The flow is one model at a time: pick a variant (single choice, never
 * checkboxes), accept its license when required, then follow the runtime,
 * weights and ready-check steps to one primary action.
 *
 * The About view lives in the shared ``EngineAboutModal``. Callers that still
 * pass ``mode="info"`` (the Models page About icon) get that pop-up through
 * this component, while new callers can render the About modal directly and
 * use ``onOpenAbout`` for the Details action here.
 */
export function EngineDialog({
  open,
  engine,
  mode = "setup",
  runtimeBusy,
  acceptedLicenses,
  activityItems,
  onClose,
  onModeChange,
  onOpenAbout,
  onInstall,
  onUse,
  onRemove,
  onCancel,
  onAddWeights,
  onRuntimeAction,
  onAcceptLicense,
  onInstallOne,
  modelStorageConfigured,
  installedCount = 0,
  defaultModelFolder,
  defaultModelFreeLabel,
  onMoveVariant,
}: EngineDialogProps) {
  const queryClient = useQueryClient();
  const { success, error: toastError } = useToast();
  const [selectedVariantId, setSelectedVariantId] = useState<string | null>(
    null,
  );
  const [storageSaved, setStorageSaved] = useState(false);
  const [storageBusy, setStorageBusy] = useState(false);
  const [targetFolder, setTargetFolder] = useState("");
  const [folderBrowser, setFolderBrowser] = useState<
    "default" | "install" | null
  >(null);

  useEffect(() => {
    if (!open || !engine) {
      setSelectedVariantId(null);
      return;
    }
    setSelectedVariantId(pickDefaultSetupVariant(engine)?.id ?? null);
    // Only reset when the dialog opens for an engine. Catalogue refreshes
    // must keep the variant the user picked in the setup flow.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, engine?.id]);

  useEffect(() => {
    if (!open) {
      setStorageSaved(false);
      setStorageBusy(false);
      setTargetFolder("");
      setFolderBrowser(null);
    }
  }, [open]);

  const { data: storageData } = useQuery({
    queryKey: ["model-storage"],
    queryFn: api.getModelStorage,
    enabled: open && Boolean(engine),
    staleTime: 10_000,
  });

  if (!engine) return null;

  if (mode === "info") {
    return (
      <EngineAboutModal
        open={open}
        engine={engine}
        onClose={onClose}
        onSetup={onModeChange ? () => onModeChange("setup") : undefined}
      />
    );
  }

  const storageFolders: ModelStorageFolder[] = storageData?.folders ?? [];
  const usableFolders = storageFolders.filter(
    (folder) => folder.available && folder.writable,
  );
  const activeFolder =
    storageFolders.find((folder) => folder.is_active) ?? storageFolders[0];
  const activeFolderPath = storageData?.active_folder || activeFolder?.path || "";
  const recommendedPath =
    activeFolder?.path ||
    activeFolderPath ||
    storageFolders[0]?.path ||
    defaultModelFolder ||
    "";
  const recommendedFolder =
    storageFolders.find((folder) => folder.path === recommendedPath) ??
    activeFolder;
  const recommendedFreeLabel =
    recommendedFolder?.free_label || defaultModelFreeLabel || "";
  const storageConfigured = Boolean(
    modelStorageConfigured || storageData?.configured || storageSaved,
  );
  const firstRunStorage = !storageConfigured && installedCount === 0;

  const saveDefaultFolder = async (path: string) => {
    if (!path.trim()) return;
    setStorageBusy(true);
    try {
      await api.setActiveModelStorageFolder(path);
      setStorageSaved(true);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["model-storage"] }),
        queryClient.invalidateQueries({ queryKey: ["models-catalog"] }),
        queryClient.invalidateQueries({ queryKey: ["settings"] }),
      ]);
      success("Models will be stored in this folder.");
    } catch (err) {
      toastError(
        err instanceof Error
          ? err.message
          : "Could not use that folder for models.",
      );
    } finally {
      setStorageBusy(false);
    }
  };

  const addInstallFolder = async (path: string) => {
    if (!path.trim()) return;
    setStorageBusy(true);
    try {
      await api.addModelStorageFolder(path);
      setTargetFolder(path);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["model-storage"] }),
        queryClient.invalidateQueries({ queryKey: ["models-catalog"] }),
      ]);
      success("Install folder selected.");
    } catch (err) {
      toastError(
        err instanceof Error ? err.message : "Could not add that folder.",
      );
    } finally {
      setStorageBusy(false);
    }
  };

  const handleFolderPicked = (path: string) => {
    const purpose = folderBrowser;
    setFolderBrowser(null);
    if (!path.trim()) return;
    if (purpose === "install") void addInstallFolder(path);
    else void saveDefaultFolder(path);
  };

  const installVariant = (variant: EngineVariantEntry) => {
    const override =
      targetFolder && targetFolder !== activeFolderPath ? targetFolder : undefined;
    if (onInstallOne) onInstallOne(variant.id, override);
    else onInstall([variant.id]);
  };

  const allReady =
    engine.variants.length > 0 &&
    engine.ready_count === engine.variants.length;

  const plan = computeSetupPlan({
    engine,
    variantId: selectedVariantId ?? undefined,
    acceptedLicenses,
    activityItems,
  });
  const selectedVariant = plan.selectedVariant;

  const needsFolderChoice =
    firstRunStorage &&
    Boolean(selectedVariant) &&
    !selectedVariant?.ready &&
    !selectedVariant?.installed;

  const licenseStep = plan.steps.find((step) => step.id === "license");
  const licensePending = Boolean(licenseStep && licenseStep.status !== "done");
  const inlineLicense =
    licensePending && Boolean(onAcceptLicense) && Boolean(selectedVariant);

  const primaryLabel =
    inlineLicense && plan.primaryAction !== "running"
      ? "Accept license terms"
      : plan.primaryLabel;

  const handlePrimary = () => {
    if (plan.primaryDisabled || needsFolderChoice) return;
    if (!selectedVariant) return;
    if (inlineLicense) {
      onAcceptLicense?.(selectedVariant.acceptance_key);
      return;
    }
    if (plan.primaryAction === "use") {
      onUse(selectedVariant);
      return;
    }
    if (plan.primaryAction === "none" || plan.primaryAction === "running") return;
    installVariant(selectedVariant);
  };

  const setupVariants = engine.variants.filter((variant) => !variant.is_custom);
  const choiceVariants = setupVariants.length > 0 ? setupVariants : engine.variants;
  const managedVariants = engine.variants.filter(
    (variant) =>
      variant.installed ||
      variant.state === "broken" ||
      variant.state === "update_available" ||
      variant.state === "unavailable" ||
      (engine.busy && engine.busy_variant === variant.id),
  );

  const openAbout = onOpenAbout
    ? () => onOpenAbout(engine)
    : onModeChange
      ? () => onModeChange("info")
      : undefined;

  const title = allReady
    ? `Manage ${engine.name}`
    : plan.isResume
      ? `Finish setup for ${engine.name}`
      : `Set up ${engine.name}`;

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={title}
      subtitle={`Version ${engine.version}${engine.author ? ` by ${engine.author}` : ""}`}
      maxWidth="max-w-xl"
      footer={
        <ModalFooter
          start={
            <span className="text-[11px] text-[var(--c-ink-3)]">
              {needsFolderChoice
                ? "Choose where to store models to continue."
                : engine.busy
                  ? "Setup continues in Activity if you close this."
                  : plan.downloadBytes > 0
                    ? `${formatBytes(plan.downloadBytes)} to download`
                    : "Everything needed is installed"}
            </span>
          }
        >
          {openAbout && (
            <Button variant="ghost" size="sm" onClick={openAbout}>
              Details
            </Button>
          )}
          <Button variant="ghost" size="sm" onClick={onClose}>
            Close
          </Button>
          {engine.busy && (
            <Button
              variant="secondary"
              size="sm"
              onClick={() => onCancel(engine)}
            >
              Cancel
            </Button>
          )}
          <Button
            variant="primary"
            size="sm"
            disabled={plan.primaryDisabled || needsFolderChoice}
            onClick={handlePrimary}
          >
            {primaryLabel}
          </Button>
        </ModalFooter>
      }
    >
      <div className="space-y-4">
        <p className="text-[12.5px] leading-relaxed text-[var(--c-ink-2)]">
          {engine.description}
        </p>

        <div className="grid grid-cols-1 gap-3 border-y border-[var(--c-border)] py-3 sm:grid-cols-3">
          <PlanStat
            label="Download size"
            value={
              plan.downloadBytes > 0
                ? formatBytes(plan.downloadBytes)
                : "Nothing to download"
            }
          />
          <PlanStat
            label="Disk space needed"
            value={
              plan.diskNeededBytes > 0
                ? formatBytes(plan.diskNeededBytes)
                : "No extra space"
            }
          />
          <PlanStat label="Estimated time" value={plan.estimatedTimeLabel} />
        </div>

        {firstRunStorage && (
          <Section title="Where should models be stored?">
            <div className="space-y-2 rounded-md border border-[var(--c-border)] p-3">
              <p className="text-[11.5px] leading-relaxed text-[var(--c-ink-2)]">
                Model weights and the isolated runtime can take many gigabytes.
                Pick a folder on a drive with room to spare before the first
                download. You can add more folders later from the Models
                page or in Settings.
              </p>
              <div className="flex flex-col gap-2 sm:flex-row sm:items-end sm:justify-between">
                <div className="min-w-0 space-y-0.5">
                  <div className="text-[10px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
                    Recommended folder
                  </div>
                  <div className="break-all font-mono text-[11px] leading-relaxed text-[var(--c-ink-2)]">
                    {recommendedPath || "No folder suggested yet"}
                  </div>
                  {recommendedFreeLabel && (
                    <div className="text-[10.5px] tabular-nums text-[var(--c-ink-3)]">
                      {recommendedFreeLabel} free
                    </div>
                  )}
                </div>
                <div className="flex shrink-0 flex-wrap items-center gap-1.5">
                  <Button
                    size="sm"
                    variant="ghost"
                    className="h-8"
                    disabled={storageBusy}
                    onClick={() => setFolderBrowser("default")}
                  >
                    Choose another folder
                  </Button>
                  <Button
                    size="sm"
                    variant="secondary"
                    className="h-8"
                    disabled={storageBusy || !recommendedPath}
                    onClick={() => void saveDefaultFolder(recommendedPath)}
                  >
                    {storageBusy ? "Saving..." : "Use this folder"}
                  </Button>
                </div>
              </div>
            </div>
          </Section>
        )}

        {!firstRunStorage &&
          selectedVariant &&
          !selectedVariant.ready && (
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1 border-t border-[var(--c-border)] pt-3 text-[11px]">
              <span className="font-medium text-[var(--c-ink-2)]">Install to:</span>
              <span
                className="min-w-0 break-all font-mono text-[10.5px] text-[var(--c-ink-3)]"
                title={targetFolder || activeFolderPath}
              >
                {targetFolder || activeFolderPath || "Default models folder"}
              </span>
              <Popover
                ariaLabel="Choose the folder for this install"
                panelClassName="w-72 space-y-1"
                trigger={(triggerProps) => (
                  <button
                    {...triggerProps}
                    type="button"
                    className="ds-focus cursor-pointer rounded-xs px-1 font-medium text-[var(--c-ink-3)] underline decoration-dotted underline-offset-2 transition-colors hover:text-[var(--c-ink)]"
                  >
                    Change
                  </button>
                )}
              >
                <div className="px-1 pb-1 text-[10px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
                  Install this model in
                </div>
                {usableFolders.length === 0 && (
                  <p className="px-1 pb-1 text-[10.5px] leading-relaxed text-[var(--c-ink-3)]">
                    No storage folder is available right now. Add one below.
                  </p>
                )}
                {usableFolders.map((folder) => {
                  const selectedFolder =
                    (targetFolder || activeFolderPath) === folder.path;
                  return (
                    <button
                      key={folder.path}
                      type="button"
                      onClick={() => setTargetFolder(folder.path)}
                      className={cn(
                        "ds-focus block w-full cursor-pointer rounded-xs px-1.5 py-1 text-left transition-colors hover:bg-[var(--c-hover)]",
                        selectedFolder && "bg-[var(--c-hover)]",
                      )}
                    >
                      <span className="block break-all font-mono text-[10.5px] text-[var(--c-ink-2)]">
                        {folder.path}
                      </span>
                      <span className="block text-[10px] tabular-nums text-[var(--c-ink-3)]">
                        {[folder.free_label ? `${folder.free_label} free` : "", selectedFolder ? "Selected" : ""]
                          .filter(Boolean)
                          .join(" - ")}
                      </span>
                    </button>
                  );
                })}
                <Button
                  size="sm"
                  variant="ghost"
                  className="mt-1 h-7 w-full justify-start px-1.5"
                  disabled={storageBusy}
                  onClick={() => setFolderBrowser("install")}
                >
                  <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                  Choose another folder...
                </Button>
              </Popover>
            </div>
          )}

        {!engine.compatibility.compatible && (
          <Alert tone="warning" title="This computer cannot run this engine">
            {engine.compatibility.reasons.join(" ")}
          </Alert>
        )}
        {engine.compatibility.compatible &&
          engine.compatibility.warnings.length > 0 && (
            <p className="flex items-start gap-1.5 text-[11px] text-[var(--c-ink-3)]">
              <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" />
              <span>{engine.compatibility.warnings.join(" ")}</span>
            </p>
          )}

        {plan.hasChoice && selectedVariant && (
          <Section title="Model">
            <RadioCardGroup
              ariaLabel="Choose a model to set up"
              value={selectedVariant.id}
              onChange={(next) => setSelectedVariantId(next)}
              columns={1}
              size="sm"
              options={choiceVariants.map((variant) => ({
                value: variant.id,
                title: (
                  <span className="inline-flex flex-wrap items-center gap-2">
                    {variant.name}
                    {variant.is_default && !variant.ready && (
                      <Badge tone="accent">Recommended</Badge>
                    )}
                    {variant.active && <Badge tone="success">In use</Badge>}
                    {variant.state === "broken" && (
                      <Badge tone="warning">Needs repair</Badge>
                    )}
                  </span>
                ),
                description: (
                  <span className="block space-y-1">
                    <span className="block">
                      {[
                        variant.size_label,
                        variant.description || variant.quality_notes,
                      ]
                        .filter(Boolean)
                        .join(" ")}
                    </span>
                    <CapabilityList
                      capabilities={variant.capabilities}
                      labels={variant.capability_labels}
                    />
                  </span>
                ),
              }))}
            />
            <p className="text-[10.5px] leading-relaxed text-[var(--c-ink-3)]">
              One model is set up at a time. Other installed variants can be
              switched or removed below.
            </p>
          </Section>
        )}

        {selectedVariant && licenseStep && (
          <div className="space-y-2 border-t border-[var(--c-border)] pt-3">
            <div className="flex items-center gap-1.5 text-[11.5px] font-medium text-[var(--c-ink)]">
              <ShieldCheck className="h-3.5 w-3.5 text-[var(--c-ink-2)]" />
              License
              {licenseStep.status === "done" && (
                <CheckCircle2 className="h-3.5 w-3.5 text-[var(--c-success)]" />
              )}
            </div>
            <p className="text-[11.5px] leading-relaxed text-[var(--c-ink-2)]">
              {selectedVariant.license_name} applies to{" "}
              {selectedVariant.name}.{" "}
              <a
                href={selectedVariant.license_url}
                target="_blank"
                rel="noreferrer"
                className="underline decoration-dotted underline-offset-2 hover:text-[var(--c-ink)]"
              >
                Read the license terms
              </a>
              .
            </p>
            {licenseStep.status !== "done" && (
              <>
                {onAcceptLicense ? (
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() =>
                      onAcceptLicense(selectedVariant.acceptance_key)
                    }
                  >
                    I agree to these license terms
                  </Button>
                ) : (
                  <p className="text-[10.5px] leading-relaxed text-[var(--c-ink-3)]">
                    You will be asked to accept these terms before the
                    download starts.
                  </p>
                )}
              </>
            )}
          </div>
        )}

        <Section title="Setup steps">
          <div className="divide-y divide-[var(--c-border)]">
            {plan.steps.filter((step) => step.id !== "license").map((step) => (
              <SetupStepRow
                key={step.id}
                step={step}
                onRetry={handlePrimary}
                retryDisabled={plan.primaryAction !== "retry"}
              />
            ))}
          </div>
        </Section>

        <Section
          title="Installed models"
          action={
            <Button
              size="sm"
              variant="ghost"
              className="h-7"
              onClick={() => onAddWeights(engine)}
            >
              <Plus className="h-3 w-3" aria-hidden="true" />
              Add weights
            </Button>
          }
        >
          <div className="divide-y divide-[var(--c-border)]">
            {managedVariants.length === 0 && (
              <p className="py-2.5 text-[11px] text-[var(--c-ink-3)]">
                No models installed for this engine yet.
              </p>
            )}
            {managedVariants.map((variant) => {
              const status = variantStatus(variant);
              const busy = engine.busy && engine.busy_variant === variant.id;
              const moveTargets = usableFolders.filter(
                (folder) => folder.path !== variant.storage_folder,
              );
              const canMove =
                variant.installed &&
                usableFolders.length >= 2 &&
                moveTargets.length > 0 &&
                Boolean(onMoveVariant);
              return (
                <div key={variant.id} className="flex items-start gap-3 py-2.5">
                  <div className="min-w-0 flex-1 space-y-0.5">
                    <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
                      <div className="flex min-w-0 flex-wrap items-baseline gap-x-2">
                        <span className="text-[12px] font-medium text-[var(--c-ink)]">
                          {variant.name}
                        </span>
                        {variant.active && (
                          <span className="text-[10.5px] font-medium text-[var(--c-accent)]">
                            Active
                          </span>
                        )}
                        {variant.state === "unavailable" && (
                          <Badge tone="warning">Drive unavailable</Badge>
                        )}
                      </div>
                      <div className="flex items-center gap-3 text-[10.5px] tabular-nums text-[var(--c-ink-3)]">
                        {variant.size_label && <span>{variant.size_label}</span>}
                        <span
                          className={cn(
                            "inline-flex items-center gap-1",
                            busy ? "text-[var(--c-accent)]" : status.className,
                          )}
                        >
                          {busy ? (
                            <Loader2 className="h-3 w-3 animate-spin" />
                          ) : variant.state === "unavailable" ? (
                            <AlertTriangle className="h-3 w-3" />
                          ) : variant.ready ? (
                            <CheckCircle2 className="h-3 w-3" />
                          ) : (
                            <CircleDashed className="h-3 w-3" />
                          )}
                          {busy ? "Installing" : status.label}
                        </span>
                      </div>
                    </div>
                    {variant.broken_reason && (
                      <p className="text-[10.5px] text-[var(--c-warning)]">
                        {variant.broken_reason}
                      </p>
                    )}
                    <p className="text-[10.5px] leading-relaxed text-[var(--c-ink-3)]">
                      {orderedCapabilityPairs(
                        variant.capabilities,
                        variant.capability_labels,
                      )
                        .map(([, label]) => label)
                        .filter(Boolean)
                        .join(", ") || "No features listed"}
                    </p>
                  </div>
                  <div className="flex shrink-0 items-center gap-1">
                    {!variant.ready &&
                      !busy &&
                      (variant.state === "broken" ||
                        variant.state === "update_available") && (
                        <Button
                          size="sm"
                          variant="secondary"
                          className="h-7"
                          disabled={!engine.compatibility.compatible}
                          onClick={() => installVariant(variant)}
                        >
                          Repair
                        </Button>
                      )}
                    {canMove && (
                      <Popover
                        ariaLabel={`Move ${variant.name} to another folder`}
                        panelClassName="w-64 space-y-1"
                        trigger={(triggerProps) => (
                          <Button
                            {...triggerProps}
                            size="sm"
                            variant="ghost"
                            className="h-7"
                          >
                            Move...
                          </Button>
                        )}
                      >
                        <div className="px-1 pb-1 text-[10px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
                          Move {variant.name} to
                        </div>
                        {moveTargets.map((folder) => (
                          <button
                            key={folder.path}
                            type="button"
                            onClick={() =>
                              onMoveVariant?.(variant, folder.path)
                            }
                            className="ds-focus block w-full cursor-pointer rounded-xs px-1.5 py-1 text-left transition-colors hover:bg-[var(--c-hover)]"
                          >
                            <span className="block break-all font-mono text-[10.5px] text-[var(--c-ink-2)]">
                              {folder.path}
                            </span>
                            <span className="block text-[10px] tabular-nums text-[var(--c-ink-3)]">
                              {folder.free_label ? `${folder.free_label} free` : ""}
                            </span>
                          </button>
                        ))}
                      </Popover>
                    )}
                    {variant.ready && !variant.active && !engine.busy && (
                      <Button
                        size="sm"
                        variant="ghost"
                        className="h-7"
                        onClick={() => onUse(variant)}
                      >
                        Use
                      </Button>
                    )}
                    {variant.installed && !busy && (
                      <IconButton
                        className="h-7 w-7 text-[var(--c-ink-3)] hover:text-[var(--c-danger)]"
                        title={`Remove ${variant.name}`}
                        aria-label={`Remove ${variant.name}`}
                        onClick={() => onRemove(variant)}
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </IconButton>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </Section>

        <RuntimeRow
          engine={engine}
          runtimeBusy={runtimeBusy}
          onRuntimeAction={onRuntimeAction}
        />

        <p className="text-[10.5px] leading-relaxed text-[var(--c-ink-3)]">
          The isolated runtime is prepared once per engine, then the model
          files download and are checked before the model is marked ready.
          Extra model variants install one at a time, and each one can live in
          a different storage folder.
        </p>

        <FileBrowserModal
          open={folderBrowser !== null}
          mode="folder"
          title={
            folderBrowser === "install"
              ? "Choose a Folder for This Install"
              : "Choose a Model Storage Folder"
          }
          onClose={() => setFolderBrowser(null)}
          onSelect={handleFolderPicked}
        />
      </div>
    </Modal>
  );
}
