import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Loader2,
  Plus,
  ShieldCheck,
  Square,
  Trash2,
  Wrench,
} from "lucide-react";
import {
  api,
  type ActivityItem,
  type EngineCatalogEntry,
  type EngineVariantEntry,
} from "../../api/client";
import {
  Alert,
  Badge,
  Button,
  CopyButton,
  IconButton,
  Modal,
  ModalFooter,
  ProgressBar,
} from "../ui";
import { FileBrowserModal } from "../FileBrowserModal";
import { orderedCapabilityPairs } from "./CapabilityList";
import { EngineAboutModal } from "./EngineAboutModal";
import { useToast } from "../../lib/toast";
import { findEngineActivityProgress } from "./setupSteps";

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
  /** Switch between the About pop-up and setup. */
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
  /**
   * Open the separate license acceptance pop-up for a gated variant.
   * The caller records acceptance and starts the install; this dialog closes
   * immediately so the license pop-up is the only modal on screen.
   */
  onLicenseRequired?: (variant: EngineVariantEntry) => void;
  /** Install exactly one variant. */
  onInstallOne?: (variantId: string) => void;
  /**
   * Catalogue flag: false until the user chose a model storage folder.
   * The first download then asks where models should live.
   */
  modelStorageConfigured?: boolean;
}

function formatBytes(bytes: number): string {
  if (!bytes) return "0 MB";
  if (bytes >= 1024 ** 3) {
    const value = bytes / 1024 ** 3;
    return `${value.toFixed(value >= 10 ? 0 : 1)} GB`;
  }
  return `${Math.max(1, Math.round(bytes / 1024 ** 2))} MB`;
}

type VariantBadge = {
  label: string;
  tone: "neutral" | "accent" | "success" | "warning" | "danger";
};

function variantBadge(
  variant: EngineVariantEntry,
  busy: boolean,
): VariantBadge {
  if (busy) return { label: "Installing", tone: "accent" };
  if (variant.state === "unavailable") {
    return { label: "Drive unavailable", tone: "warning" };
  }
  if (variant.state === "broken") return { label: "Broken", tone: "danger" };
  if (variant.state === "update_available") {
    return { label: "Update available", tone: "warning" };
  }
  if (variant.ready) return { label: "Installed", tone: "success" };
  if (variant.installed) return { label: "Runtime needed", tone: "warning" };
  return { label: "Not installed", tone: "neutral" };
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
      <div className="flex min-w-0 flex-wrap items-center gap-2 text-[11.5px]">
        <Wrench className="h-3.5 w-3.5 text-[var(--c-ink-2)]" />
        <span className="font-medium text-[var(--c-ink-2)]">Runtime</span>
        <Badge tone={runtime.installed ? "success" : runtime.state === "broken" ? "danger" : "neutral"}>
          {runtime.installed
            ? runtime.python_version
              ? `Python ${runtime.python_version}`
              : "Ready"
            : runtime.state === "broken"
              ? runtime.reason || "Repair required"
              : "Installs with the first model"}
        </Badge>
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

/**
 * Simple engine setup and management pop-up.
 *
 * Every variant of the engine is one card with its own status and actions.
 * Clicking Install starts the work and closes this pop-up immediately; the
 * Models page then shows live progress and a Cancel button on the engine row.
 * A variant that needs license acceptance opens the separate license pop-up
 * before the install begins.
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
  onLicenseRequired,
  onInstallOne,
  modelStorageConfigured,
}: EngineDialogProps) {
  const queryClient = useQueryClient();
  const { success, error: toastError } = useToast();
  const [storageSaved, setStorageSaved] = useState(false);
  const [storageBusy, setStorageBusy] = useState(false);
  const [folderBrowserOpen, setFolderBrowserOpen] = useState(false);

  useEffect(() => {
    if (!open) {
      setStorageSaved(false);
      setStorageBusy(false);
      setFolderBrowserOpen(false);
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

  const recommendedPath =
    storageData?.folder?.path ||
    storageData?.active_model_folder ||
    storageData?.models_dir ||
    "";
  const recommendedFreeLabel = storageData?.folder?.free_label || "";
  const storageConfigured = Boolean(
    modelStorageConfigured || storageData?.model_storage_configured || storageSaved,
  );
  // One-time setup only: before the folder was configured and before any
  // model or runtime is installed. Once configured, never ask again.
  const needsStorageChoice = !storageConfigured && !storageData?.locked;
  const accepted = acceptedLicenses ?? [];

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

  const handleFolderPicked = (path: string) => {
    setFolderBrowserOpen(false);
    if (!path.trim()) return;
    void saveDefaultFolder(path);
  };

  const installVariant = (variant: EngineVariantEntry) => {
    if (needsStorageChoice) return;
    const needsLicense =
      variant.requires_license_acceptance &&
      !accepted.includes(variant.acceptance_key);
    if (needsLicense && onLicenseRequired) {
      onLicenseRequired(variant);
      onClose();
      return;
    }
    if (onInstallOne) onInstallOne(variant.id);
    else onInstall([variant.id]);
    onClose();
  };

  const allReady =
    engine.variants.length > 0 &&
    engine.ready_count === engine.variants.length;

  const setupVariants = engine.variants;
  const engineLive = findEngineActivityProgress({
    engine,
    activityItems,
    variantId: engine.busy_variant || undefined,
  });
  const anyVariantBusy = setupVariants.some((variant) =>
    Boolean(
      findEngineActivityProgress({
        engine,
        activityItems,
        variantId: variant.id,
      }) || (engine.busy && engine.busy_variant === variant.id),
    ),
  );

  const openAbout = onOpenAbout
    ? () => onOpenAbout(engine)
    : onModeChange
      ? () => onModeChange("info")
      : undefined;

  const title = allReady ? `Manage ${engine.name}` : `Set up ${engine.name}`;

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={title}
      subtitle={`Version ${engine.version}${engine.author ? ` by ${engine.author}` : ""}`}
      maxWidth="max-w-2xl"
      footer={
        <ModalFooter
          start={
            <span className="text-[11px] text-[var(--c-ink-3)]">
              {needsStorageChoice
                ? "Choose where to store models to continue."
                : "Installs run in the background; progress and Cancel stay on this page."}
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
        </ModalFooter>
      }
    >
      <div className="space-y-4">
        <p className="text-[12.5px] leading-relaxed text-[var(--c-ink-2)]">
          {engine.description}
        </p>

        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-y border-[var(--c-border)] py-2 text-[11px] text-[var(--c-ink-3)]">
          <span className="font-medium text-[var(--c-ink-2)]">
            {engine.variants.length}{" "}
            {engine.variants.length === 1 ? "model" : "models"}
          </span>
          <span>{engine.total_size_label} total download</span>
          {engine.installed_count > 0 && (
            <span>{engine.installed_size_label} on disk</span>
          )}
          <span>{engine.license_name}</span>
        </div>

        {engine.busy && !anyVariantBusy && (
          <div className="space-y-1 rounded-md border border-[var(--c-border)] p-2.5">
            <div className="flex items-center justify-between gap-2 text-[11px]">
              <span className="inline-flex items-center gap-1.5 text-[var(--c-ink-2)]">
                <Loader2 className="h-3.5 w-3.5 animate-spin text-[var(--c-accent)]" />
                {engineLive
                  ? `${engineLive.label} - ${engineLive.percent}%`
                  : "Setting up this engine..."}
              </span>
              <Button
                size="sm"
                variant="ghost"
                className="h-7"
                onClick={() => onCancel(engine)}
              >
                Cancel
              </Button>
            </div>
            <ProgressBar value={engineLive?.progress ?? 0} accent className="h-1" />
          </div>
        )}

        {needsStorageChoice && (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-[var(--c-border)] p-2.5">
            <div className="min-w-0 space-y-0.5">
              <div className="text-[11.5px] font-medium text-[var(--c-ink)]">
                Where should models be stored?
              </div>
              <div className="break-all font-mono text-[10.5px] leading-relaxed text-[var(--c-ink-3)]">
                {recommendedPath || "No folder suggested yet"}
              </div>
              {recommendedFreeLabel && (
                <div className="text-[10.5px] tabular-nums text-[var(--c-ink-3)]">
                  {recommendedFreeLabel} free
                </div>
              )}
              <div className="text-[10.5px] leading-relaxed text-[var(--c-ink-3)]">
                Chosen once. The folder is locked while models are installed.
              </div>
            </div>
            <div className="flex shrink-0 flex-wrap items-center gap-1.5">
              <Button
                size="sm"
                variant="ghost"
                className="h-7"
                disabled={storageBusy}
                onClick={() => setFolderBrowserOpen(true)}
              >
                Choose...
              </Button>
              <Button
                size="sm"
                variant="secondary"
                className="h-7"
                disabled={storageBusy || !recommendedPath}
                onClick={() => void saveDefaultFolder(recommendedPath)}
              >
                {storageBusy ? "Saving..." : "Use this folder"}
              </Button>
            </div>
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

        <section className="space-y-2">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-[10.5px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
              Models
            </h3>
            <Button
              size="sm"
              variant="ghost"
              className="h-7"
              onClick={() => onAddWeights(engine)}
            >
              <Plus className="h-3 w-3" aria-hidden="true" />
              Add weights
            </Button>
          </div>

          <div className="space-y-2">
            {setupVariants.map((variant) => {
              const live = findEngineActivityProgress({
                engine,
                activityItems,
                variantId: variant.id,
              });
              const variantBusy = Boolean(
                live || (engine.busy && engine.busy_variant === variant.id),
              );
              const badge = variantBadge(variant, variantBusy);
              const needsLicense =
                variant.requires_license_acceptance &&
                !accepted.includes(variant.acceptance_key);
              const features = orderedCapabilityPairs(
                variant.capabilities,
                variant.capability_labels,
              )
                .map(([, label]) => label)
                .filter(Boolean);
              const size = variant.size_label || (variant.size_bytes ? formatBytes(variant.size_bytes) : "");
              const removable = variant.installed && !variantBusy;
              return (
                <div
                  key={variant.id}
                  className="rounded-lg border border-[var(--c-border)] p-3"
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="text-[13px] font-medium text-[var(--c-ink)]">
                          {variant.name}
                        </span>
                        <Badge tone={badge.tone}>{badge.label}</Badge>
                        {variant.active && variant.ready && (
                          <Badge tone="accent">Active</Badge>
                        )}
                        {variant.is_default && !variant.installed && (
                          <Badge tone="accent">Recommended</Badge>
                        )}
                        {needsLicense && (
                          <Badge tone="warning">License required</Badge>
                        )}
                      </div>
                      <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[10.5px] text-[var(--c-ink-3)]">
                        {size && <span className="tabular-nums">{size}</span>}
                        {variant.languages.length > 0 && (
                          <span>{variant.languages.join(", ")}</span>
                        )}
                      </div>
                      <p className="text-[11px] leading-relaxed text-[var(--c-ink-2)]">
                        {variant.description || variant.quality_notes}
                      </p>
                      {features.length > 0 && (
                        <p className="text-[10.5px] leading-relaxed text-[var(--c-ink-3)]">
                          {features.join(", ")}
                        </p>
                      )}
                      {variant.broken_reason && (
                        <p className="text-[10.5px] text-[var(--c-warning)]">
                          {variant.broken_reason}
                        </p>
                      )}
                      {variantBusy && (
                        <div className="space-y-1 pt-0.5">
                          <div className="flex items-center gap-1.5 text-[10.5px] text-[var(--c-ink-2)]">
                            <Loader2 className="h-3 w-3 animate-spin text-[var(--c-accent)]" />
                            <span className="truncate">
                              {live
                                ? `${live.label} - ${live.percent}%`
                                : "Starting install..."}
                            </span>
                          </div>
                          <ProgressBar
                            value={live?.progress ?? 0}
                            accent
                            className="h-1"
                          />
                        </div>
                      )}
                    </div>

                    <div className="flex shrink-0 flex-wrap items-center justify-end gap-1">
                      {variantBusy ? (
                        <Button
                          size="sm"
                          variant="secondary"
                          className="h-7"
                          onClick={() => onCancel(engine)}
                        >
                          <Square className="h-3 w-3" />
                          Cancel
                        </Button>
                      ) : (
                        <>
                          {!variant.ready &&
                            (variant.installed ||
                              variant.state === "broken" ||
                              variant.state === "update_available") && (
                              <Button
                                size="sm"
                                variant="secondary"
                                className="h-7"
                                disabled={
                                  !engine.compatibility.compatible ||
                                  needsStorageChoice
                                }
                                onClick={() => installVariant(variant)}
                              >
                                <Wrench className="h-3 w-3" />
                                Repair
                              </Button>
                            )}
                          {!variant.ready &&
                            !variant.installed &&
                            variant.state !== "broken" &&
                            variant.state !== "update_available" && (
                              <Button
                                size="sm"
                                variant="secondary"
                                className="h-7"
                                disabled={
                                  !engine.compatibility.compatible ||
                                  needsStorageChoice
                                }
                                onClick={() => installVariant(variant)}
                              >
                                Install
                              </Button>
                            )}
                          {variant.ready &&
                            !variant.active &&
                            !engine.busy && (
                              <Button
                                size="sm"
                                variant="ghost"
                                className="h-7"
                                onClick={() => onUse(variant)}
                              >
                                Use
                              </Button>
                            )}
                          {removable && (
                            <IconButton
                              className="h-7 w-7 text-[var(--c-ink-3)] hover:text-[var(--c-danger)]"
                              title={`Remove ${variant.name}`}
                              aria-label={`Remove ${variant.name}`}
                              onClick={() => onRemove(variant)}
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </IconButton>
                          )}
                        </>
                      )}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        </section>

        <RuntimeRow
          engine={engine}
          runtimeBusy={runtimeBusy}
          onRuntimeAction={onRuntimeAction}
        />

        <p className="text-[10.5px] leading-relaxed text-[var(--c-ink-3)]">
          The isolated runtime is prepared once per engine, then the model
          files download and are checked before the model is marked ready.
        </p>

        <FileBrowserModal
          open={folderBrowserOpen}
          mode="folder"
          title="Choose a Model Storage Folder"
          onClose={() => setFolderBrowserOpen(false)}
          onSelect={handleFolderPicked}
        />
      </div>
    </Modal>
  );
}
