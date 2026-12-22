import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  Download,
  ExternalLink,
  FolderOpen,
  KeyRound,
  Loader2,
  RotateCcw,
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
  IconButton,
  Modal,
  ModalFooter,
  ProgressBar,
  cn,
} from "../ui";
import { FileBrowserModal } from "../FileBrowserModal";
import { capabilityVisual, orderedCapabilityPairs } from "./CapabilityList";
import { DeviceChip } from "./DeviceChip";
import { LanguageBadgeList } from "./LanguageBadgeList";
import { formatBytes } from "../../lib/format";
import { invalidateModels } from "../../lib/queryInvalidation";
import { useToast } from "../../lib/toast";
import {
  cleanVariantDisplayName,
  extractInstallFailure,
  findEngineActivityProgress,
  pickDefaultSetupVariant,
  visibleSetupVariants,
} from "./setupSteps";

export type EngineDialogMode = "setup";

export interface EngineDialogProps {
  open: boolean;
  engine: EngineCatalogEntry | null;
  allLanguages?: { code: string; label: string }[] | null;
  /** Callers may pass the explicit setup layout name. */
  mode?: EngineDialogMode;
  runtimeBusy?: boolean;
  /** Acceptance keys the user already agreed to (shared settings value). */
  acceptedLicenses?: string[];
  /** Live activity items, used to show progress and failure reasons. */
  activityItems?: ActivityItem[];
  onClose: () => void;
  /** Optional direct hook that opens the shared About pop-up. */
  onOpenAbout?: (engine: EngineCatalogEntry) => void;
  onInstall: (variantIds: string[]) => void;
  onRemove: (variant: EngineVariantEntry) => void;
  onCancel: (engine: EngineCatalogEntry) => void;
  onRuntimeAction: (
    engine: EngineCatalogEntry,
    action: "update" | "repair" | "probe" | "remove",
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
  /** Assign a capability role to one ready variant. */
  onSetCapabilityPreference?: (
    engine: EngineCatalogEntry,
    capability: string,
    variant: EngineVariantEntry,
  ) => void;
  /** Jump to the Hugging Face token control after a gated-model failure. */
  onOpenHfToken?: () => void;
  /** Re-check that an installed variant still loads. */
  onVerifyVariant?: (variant: EngineVariantEntry) => Promise<void> | void;
  verifyingVariantId?: string | null;
}

type BadgeTone = "neutral" | "accent" | "success" | "warning" | "danger";

const kickerClass =
  "text-[10.5px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]";

type VariantBadge = {
  label: string;
  tone: BadgeTone;
};

/**
 * Exactly one status badge per row. The more urgent state wins, so a broken
 * install never also shows Installed, and a gated install shows License
 * instead of a wall of pills.
 */
function variantBadge(
  variant: EngineVariantEntry,
  busy: boolean,
  needsLicense: boolean,
): VariantBadge | null {
  if (busy) return { label: "Installing", tone: "accent" };
  if (variant.state === "broken") return { label: "Broken", tone: "danger" };
  if (variant.ready) return { label: "Installed", tone: "success" };
  if (needsLicense) return { label: "License required", tone: "warning" };
  if (variant.state === "update_available") {
    return { label: "Update available", tone: "warning" };
  }
  if (variant.state === "unavailable") {
    return { label: "Drive unavailable", tone: "warning" };
  }
  if (variant.installed) return { label: "Runtime needed", tone: "warning" };
  return null;
}

/**
 * Simple engine setup and management pop-up.
 *
 * The body reads top to bottom: a one-line summary, the one-time folder
 * choice (when needed), a single alert for a blocker or a failed install,
 * one live progress strip, then a plain list of variants with one main
 * action each. Runtime housekeeping sits in the quiet utility row at the
 * bottom. Clicking Install starts the work and closes this pop-up
 * immediately; the Models page then shows live progress and a Cancel button
 * on the engine row. A variant that needs license acceptance opens the
 * separate license pop-up before the install begins.
 */
export function EngineDialog({
  open,
  engine: engineProp,
  allLanguages,
  runtimeBusy,
  acceptedLicenses,
  activityItems,
  onClose,
  onOpenAbout,
  onInstall,
  onRemove,
  onCancel,
  onRuntimeAction,
  onLicenseRequired,
  onInstallOne,
  modelStorageConfigured,
  onSetCapabilityPreference,
  onOpenHfToken,
  onVerifyVariant,
  verifyingVariantId,
}: EngineDialogProps) {
  const queryClient = useQueryClient();
  const { success, error: toastError } = useToast();
  const [storageSaved, setStorageSaved] = useState(false);
  const [storageBusy, setStorageBusy] = useState(false);
  const [folderBrowserOpen, setFolderBrowserOpen] = useState(false);
  const [removingId, setRemovingId] = useState<string | null>(null);
  const engineRef = useRef<EngineCatalogEntry | null>(engineProp);
  if (engineProp) engineRef.current = engineProp;
  const engine = engineProp ?? engineRef.current;

  useEffect(() => {
    if (!open) {
      setStorageSaved(false);
      setStorageBusy(false);
      setFolderBrowserOpen(false);
      setRemovingId(null);
    }
  }, [open]);

  const {
    data: storageData,
    isLoading: storageLoading,
    isError: storageError,
    refetch: refetchStorage,
  } = useQuery({
    queryKey: ["model-storage"],
    queryFn: api.getModelStorage,
    enabled: open && Boolean(engineProp),
    staleTime: 10_000,
  });

  if (!engine) return null;

  const recommendedPath =
    storageData?.folder?.path ||
    storageData?.active_model_folder ||
    storageData?.models_dir ||
    "";
  const recommendedFreeLabel = storageData?.folder?.free_label || "";
  const storagePending = storageLoading && !storageData;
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
        invalidateModels(queryClient),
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
    if (needsLicense) {
      onLicenseRequired?.(variant);
      return;
    }
    if (onInstallOne) onInstallOne(variant.id);
    else onInstall([variant.id]);
  };

  const handleRemoveVariant = async (variant: EngineVariantEntry) => {
    if (removingId) return;
    setRemovingId(variant.id);
    try {
      await onRemove(variant);
    } catch (err) {
      toastError(
        err instanceof Error ? err.message : `Could not remove ${variant.name}.`,
      );
    } finally {
      setRemovingId(null);
    }
  };

  const setupVariants = visibleSetupVariants(engine);
  const allReady =
    setupVariants.length > 0 &&
    setupVariants.every((variant) => variant.ready);
  const engineLive = findEngineActivityProgress({
    engine,
    activityItems,
    variantId: engine.busy_variant || undefined,
  });
  const anyVariantBusy = setupVariants.some(
    (variant) =>
      Boolean(
        findEngineActivityProgress({
          engine,
          activityItems,
          variantId: variant.id,
        }),
      ) || (engine.busy && engine.busy_variant === variant.id),
  );

  const scopedVariantId = engine.busy_variant || undefined;
  const installFailure = extractInstallFailure({
    engine,
    activityItems,
    variantId: scopedVariantId,
  });

  const engineCapabilities = Array.from(
    new Set(setupVariants.flatMap((variant) => variant.capabilities ?? [])),
  );
  const readyVariants = setupVariants.filter((variant) => variant.ready);
  const readyVariantCount = readyVariants.length;
  // Capability preferences only matter when more than one ready variant can
  // serve the same capability. When variants implement different features
  // (presets, cloning, design), installing them unlocks every feature without
  // any active-model switch.
  const sharedCapabilities = new Set(
    engineCapabilities.filter(
      (capability) =>
        readyVariants.filter((variant) =>
          (variant.capabilities ?? []).includes(capability),
        ).length > 1,
    ),
  );
  const showRoleSelector =
    sharedCapabilities.size > 0 && Boolean(onSetCapabilityPreference);

  const failureVariant =
    (installFailure?.variantId
      ? setupVariants.find((variant) => variant.id === installFailure.variantId)
      : undefined) ??
    setupVariants.find((variant) => variant.id === scopedVariantId) ??
    pickDefaultSetupVariant(engine);

  const failureAction = (() => {
    if (!installFailure) return null;
    if (installFailure.actionHint === "hf_token" && onOpenHfToken) {
      return (
        <Button
          size="sm"
          variant="secondary"
          className="min-h-[44px] sm:min-h-0"
          onClick={onOpenHfToken}
        >
          <KeyRound className="h-3 w-3" aria-hidden="true" />
          Set Hugging Face token
        </Button>
      );
    }
    if (installFailure.actionHint === "repair" && engine.runtime_required) {
      return (
        <Button
          size="sm"
          variant="secondary"
          className="min-h-[44px] sm:min-h-0"
          disabled={runtimeBusy}
          onClick={() => onRuntimeAction(engine, "repair")}
        >
          <Wrench className="h-3 w-3" aria-hidden="true" />
          Repair runtime
        </Button>
      );
    }
    if (installFailure.actionHint === "retry" && failureVariant) {
      return (
        <Button
          size="sm"
          variant="secondary"
          className="min-h-[44px] sm:min-h-0"
          disabled={!engine.compatibility.compatible || needsStorageChoice}
          onClick={() => installVariant(failureVariant)}
        >
          <RotateCcw className="h-3 w-3" aria-hidden="true" />
          Retry
        </Button>
      );
    }
    return null;
  })();

  const openAbout = onOpenAbout ? () => onOpenAbout(engine) : undefined;

  const runtime = engine.runtime;
  const runtimeStatus = runtime.installed
    ? `audio.cpp runtime: ${
        runtime.version ? `v${String(runtime.version).replace(/^v/, "")}` : "ready"
      }${runtime.backend ? ` (${String(runtime.backend).toUpperCase()})` : ""}`
    : runtime.state === "update_required"
      ? `audio.cpp runtime: update to ${runtime.release_tag || "the pinned release"} required${
          runtime.version ? ` (installed: v${String(runtime.version).replace(/^v/, "")})` : ""
        }`
      : `audio.cpp runtime: ${runtime.reason || "install required"}`;
  const espeakBlocked = Boolean(
    engine.espeak_required && engine.espeak && !engine.espeak.available,
  );

  const title = allReady ? `Manage ${engine.name}` : `Set up ${engine.name}`;
  const compatibilityWarnings = engine.compatibility.compatible
    ? engine.compatibility.warnings
    : [];
  const summarySize =
    setupVariants.length > 0 && setupVariants.length !== engine.variants.length
      ? formatBytes(
          setupVariants.reduce((sum, item) => sum + (item.size_bytes || 0), 0),
        )
      : engine.total_size_label;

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
            <span className="text-[11px] tabular-nums text-[var(--c-ink-3)]">
              {allReady
                ? `${readyVariantCount} of ${setupVariants.length} models ready`
                : "Install a model to start using this engine"}
            </span>
          }
        >
          {openAbout && (
            <Button variant="ghost" size="sm" onClick={openAbout}>
              Details
            </Button>
          )}
          <Button variant="secondary" size="sm" onClick={onClose}>
            Close
          </Button>
        </ModalFooter>
      }
    >
      <div className="space-y-4">
        <div className="space-y-2.5">
          <p className="text-[13px] leading-relaxed text-[var(--c-ink-2)]">
            {engine.description}
          </p>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-[var(--c-ink-3)]">
            {summarySize && (
              <span
                className="inline-flex items-center gap-1 tabular-nums"
                title="Total download size"
              >
                <Download className="h-3 w-3 shrink-0" aria-hidden="true" />
                {summarySize}
              </span>
            )}
            <span>{engine.license_name}</span>
            {engine.routing && <DeviceChip routing={engine.routing} />}
          </div>
          {compatibilityWarnings.length > 0 && (
            <p className="flex items-start gap-1.5 text-[11px] leading-relaxed text-[var(--c-ink-3)]">
              <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" aria-hidden="true" />
              <span>{compatibilityWarnings.join(" ")}</span>
            </p>
          )}
          {espeakBlocked && engine.espeak && (
            <Alert tone="warning" title="eSpeak NG is required for this engine">
              <p>{engine.espeak.reason}</p>
              <p className="mt-1">{engine.espeak.setup_instructions}</p>
              <p className="mt-1 text-[11px]">
                This engine needs eSpeak NG; engines that do not use eSpeak NG
                and the forced aligner run without it.
              </p>
            </Alert>
          )}
          {espeakBlocked && engine.compatibility.compatible === false && (
            <p className="text-[11px] leading-relaxed text-[var(--c-warning)]">
              Install eSpeak NG, or set espeak_data_path in System &amp; Performance
              settings, then retry. Other engines are unaffected.
            </p>
          )}
        </div>

        {needsStorageChoice && (
          <div className="flex flex-wrap items-start justify-between gap-3 rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] p-3.5">
            <div className="flex min-w-0 flex-1 items-start gap-3">
              <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] text-[var(--c-ink-2)]">
                <FolderOpen className="h-3.5 w-3.5" aria-hidden="true" />
              </span>
              <div className="min-w-0 space-y-0.5">
                <div className="text-[12px] font-medium text-[var(--c-ink)]">
                  Model storage folder
                </div>
                {storagePending ? (
                  <div
                    role="status"
                    aria-live="polite"
                    className="inline-flex items-center gap-1.5 font-mono text-[11px] text-[var(--c-ink-3)]"
                  >
                    <Loader2
                      className="h-3 w-3 animate-spin motion-reduce:animate-none"
                      aria-hidden="true"
                    />
                    Loading suggested folder...
                  </div>
                ) : (
                  <div className="break-all font-mono text-[11px] text-[var(--c-ink-2)]">
                    {recommendedPath ||
                      (storageError
                        ? "Could not load the suggested folder."
                        : "No folder suggested yet")}
                  </div>
                )}
                <div className="text-[10.5px] tabular-nums leading-relaxed text-[var(--c-ink-3)]">
                  {recommendedFreeLabel ? `${recommendedFreeLabel} free · ` : ""}
                  Chosen once, then locked while models are installed.
                </div>
              </div>
            </div>
            <div className="flex shrink-0 flex-wrap items-center gap-1.5">
              {storageError && (
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={storageBusy}
                  onClick={() => void refetchStorage()}
                >
                  Retry
                </Button>
              )}
              <Button
                size="sm"
                variant="secondary"
                disabled={storageBusy}
                onClick={() => setFolderBrowserOpen(true)}
              >
                Choose...
              </Button>
              <Button
                size="sm"
                variant="primary"
                disabled={storageBusy || storagePending || !recommendedPath}
                onClick={() => void saveDefaultFolder(recommendedPath)}
              >
                {storageBusy ? "Saving..." : "Use this folder"}
              </Button>
            </div>
          </div>
        )}

        {installFailure ? (
          <Alert
            tone="warning"
            title="Setup could not finish"
            action={failureAction}
          >
            <div className="space-y-0.5">
              <div className="text-[11.5px] text-[var(--c-ink-2)]">
                {installFailure.error}
              </div>
              <div className="text-[11px] text-[var(--c-ink-3)]">
                {installFailure.remediation}
              </div>
            </div>
          </Alert>
        ) : !engine.compatibility.compatible ? (
          <Alert tone="warning" title="This computer cannot run this engine">
            {engine.compatibility.reasons.join(" ")}
          </Alert>
        ) : null}

        <div className="space-y-2">
          <div className="flex items-center justify-between gap-2">
            <span className={kickerClass}>
              {allReady ? "Installed models" : "Available models"}
            </span>
            <span className="text-[10.5px] text-[var(--c-ink-3)]">
              {allReady
                ? "Installed models unlock their features automatically"
                : readyVariantCount > 0
                  ? "Install more models to unlock their features"
                  : "Pick one model to install"}
            </span>
          </div>
          <div className="w-full">
          {engine.busy && !anyVariantBusy && (
            <div className="space-y-2 py-3">
              <div className="flex items-center justify-between gap-2 text-[11px]">
                <span className="inline-flex min-w-0 items-center gap-2 text-[var(--c-ink-2)]">
                  <Loader2
                    className="h-3.5 w-3.5 shrink-0 animate-spin text-[var(--c-accent)] motion-reduce:animate-none"
                    aria-hidden="true"
                  />
                  <span className="truncate font-medium text-[var(--c-ink)]">
                    {engineLive ? engineLive.label : "Setting up this engine..."}
                  </span>
                </span>
                <div className="flex shrink-0 items-center gap-1.5">
                  {engineLive && (
                    <span className="rounded-full bg-[var(--c-surface)] px-2 py-0.5 tabular-nums text-[var(--c-ink-3)]">
                      {engineLive.percent}%
                    </span>
                  )}
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => onCancel(engine)}
                  >
                    Cancel
                  </Button>
                </div>
              </div>
              <ProgressBar
                value={engineLive?.progress ?? 0}
                accent
                label={`${engine.name} install progress`}
                className="h-1"
              />
            </div>
          )}
          {setupVariants.map((variant) => {
            const live = findEngineActivityProgress({
              engine,
              activityItems,
              variantId: variant.id,
            });
            const variantBusy = Boolean(
              live || (engine.busy && engine.busy_variant === variant.id),
            );
            const needsLicense =
              variant.requires_license_acceptance &&
              !accepted.includes(variant.acceptance_key);
            const badge = variantBadge(variant, variantBusy, needsLicense);
            const capabilityPairs = orderedCapabilityPairs(
              variant.capabilities,
              variant.capability_labels,
            );
            const size =
              variant.size_label ||
              (variant.size_bytes ? formatBytes(variant.size_bytes) : "");
            const languages = variant.languages ?? [];
            const repoUrl = variant.repo_id
              ? `https://huggingface.co/${variant.repo_id}`
              : "";
            const repairable =
              variant.installed ||
              variant.state === "broken" ||
              variant.state === "update_available";
            const canInstall =
              engine.compatibility.compatible && !needsStorageChoice;
            const platformBlocked = variant.compatible === false;
            const canInstallVariant = canInstall && !platformBlocked;
            const removing = removingId === variant.id;
            const removable = variant.installed && !variantBusy && !removing;

            const rolePairs = capabilityPairs.filter(([capability]) =>
              sharedCapabilities.has(capability),
            );

            return (
              <div
                key={variant.id}
                className="flex w-full flex-wrap items-start justify-between gap-3 py-3.5 transition-colors"
              >
                <div className="flex min-w-0 flex-1 items-start gap-3">
                  <span
                    className={cn(
                      "mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-[var(--c-border)] bg-[var(--c-surface)]",
                      variant.ready
                        ? "text-[var(--c-local)]"
                        : variant.state === "broken"
                          ? "text-[var(--c-warning)]"
                          : "text-[var(--c-ink-3)]",
                    )}
                  >
                    {variant.ready ? (
                      <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
                    ) : variant.state === "broken" ? (
                      <AlertTriangle className="h-4 w-4" aria-hidden="true" />
                    ) : (
                      <Download className="h-4 w-4" aria-hidden="true" />
                    )}
                  </span>
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="text-[13px] font-medium text-[var(--c-ink)]">
                        {cleanVariantDisplayName(variant.name)}
                      </span>
                      {variant.is_recommended && (
                        <Badge tone="accent">Recommended</Badge>
                      )}
                      {(variant.quant_label || variant.quant) && (
                        <span title="Quantization">
                          <Badge tone="neutral">
                            {variant.quant_label || variant.quant}
                          </Badge>
                        </span>
                      )}
                      {variant.license_name && (
                        <span title="License">
                          <Badge tone="neutral">{variant.license_name}</Badge>
                        </span>
                      )}
                      {badge && <Badge tone={badge.tone}>{badge.label}</Badge>}
                    </div>
                    {variant.description && (
                      <p className="text-[11.5px] leading-relaxed text-[var(--c-ink-2)]">
                        {variant.description}
                      </p>
                    )}
                    {(size || capabilityPairs.length > 0 || languages.length > 0) && (
                      <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[11px] text-[var(--c-ink-3)]">
                        {size && (
                          <span className="tabular-nums">{size}</span>
                        )}
                        {capabilityPairs.map(([capability, label]) => (
                          <span key={capability} className="inline-flex items-center gap-1">
                            <span aria-hidden="true">·</span>
                            {label}
                          </span>
                        ))}
                      </div>
                    )}
                    {languages.length > 0 && (
                      <div className="pt-0.5">
                        <LanguageBadgeList
                          languages={languages}
                          languageItems={variant.language_items}
                          allLanguages={allLanguages}
                          totalCount={engine.language_count}
                          mode="compact"
                          maxVisible={5}
                        />
                      </div>
                    )}
                    {repoUrl && (
                      <a
                        href={repoUrl}
                        target="_blank"
                        rel="noreferrer"
                        className="ds-focus inline-flex max-w-full items-center gap-1 rounded-xs text-[11px] text-[var(--c-ink-3)] underline decoration-dotted underline-offset-2 transition-colors hover:text-[var(--c-ink)] motion-reduce:transition-none"
                        title={`Open ${variant.repo_id} on Hugging Face`}
                      >
                        <ExternalLink className="h-3 w-3 shrink-0" aria-hidden="true" />
                        <span className="break-all">huggingface.co/{variant.repo_id}</span>
                      </a>
                    )}
                    {variantBusy && (
                      <div className="max-w-md space-y-1 pt-1">
                        <div className="flex items-center justify-between gap-2 text-[11px]">
                          <span className="min-w-0 truncate text-[var(--c-ink-2)]">
                            {live
                              ? `${live.label} - ${live.percent}%`
                              : "Starting install..."}
                          </span>
                        </div>
                        <ProgressBar
                          value={live?.progress ?? 0}
                          accent
                          label={`${variant.name} install progress`}
                          className="h-1"
                        />
                      </div>
                    )}
                    {variant.broken_reason && (
                      <p className="text-[10.5px] leading-relaxed text-[var(--c-warning)]">
                        {variant.broken_reason}
                      </p>
                    )}
                    {platformBlocked && variant.incompatible_reason && (
                      <p className="text-[10.5px] leading-relaxed text-[var(--c-ink-3)]">
                        {variant.incompatible_reason}
                      </p>
                    )}
                    {showRoleSelector && variant.ready && rolePairs.length > 0 && (
                      <div className="flex flex-wrap items-center gap-1 pt-1 text-[11px] text-[var(--c-ink-3)]">
                        <span>Use for:</span>
                        {rolePairs.map(([capability, label]) => {
                          const visual = capabilityVisual(capability, label);
                          const assigned =
                            engine.capability_preferences?.[capability] ===
                            variant.id;
                          return (
                            <button
                              key={capability}
                              type="button"
                              aria-pressed={assigned}
                              title={
                                assigned
                                  ? `${variant.name} handles ${visual.label}.`
                                  : `Assign ${variant.name} to ${visual.label}.`
                              }
                              onClick={() => {
                                if (assigned) return;
                                onSetCapabilityPreference?.(
                                  engine,
                                  capability,
                                  variant,
                                );
                              }}
                              className={cn(
                                "ds-focus inline-flex min-h-[44px] cursor-pointer items-center gap-1 rounded-full border border-transparent px-1.5 py-0.5 text-[10.5px] font-medium transition-colors motion-reduce:transition-none sm:min-h-0",
                                assigned
                                  ? "bg-[var(--c-hover)] text-[var(--c-ink)]"
                                  : "text-[var(--c-ink-3)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)]",
                              )}
                            >
                              {assigned && (
                                <Check className="h-2.5 w-2.5" aria-hidden="true" />
                              )}
                              {visual.label}
                            </button>
                          );
                        })}
                      </div>
                    )}
                  </div>
                </div>

                <div className="flex shrink-0 flex-wrap items-center justify-end gap-1.5">
                  {variantBusy ? (
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => onCancel(engine)}
                    >
                      <Square className="h-3 w-3" />
                      Cancel
                    </Button>
                  ) : (
                    <>
                      {!variant.ready && repairable && (
                        <Button
                          size="sm"
                          variant="secondary"
                          disabled={!canInstallVariant}
                          onClick={() => installVariant(variant)}
                        >
                          <Wrench className="h-3 w-3" />
                          Repair
                        </Button>
                      )}
                      {!variant.ready && !repairable && (
                        <Button
                          size="sm"
                          variant="accent"
                          disabled={!canInstallVariant}
                          onClick={() => installVariant(variant)}
                        >
                          <Download className="h-3 w-3" />
                          Install
                        </Button>
                      )}
                      {variant.installed && !variantBusy && onVerifyVariant && (
                        <IconButton
                          className="min-h-[44px] min-w-[44px] text-[var(--c-ink-3)] sm:min-h-0 sm:min-w-0"
                          title={`Verify ${variant.name}`}
                          aria-label={`Verify ${variant.name}`}
                          disabled={verifyingVariantId === variant.id}
                          onClick={() => void onVerifyVariant(variant)}
                        >
                          {verifyingVariantId === variant.id ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" aria-hidden="true" />
                          ) : (
                            <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
                          )}
                        </IconButton>
                      )}
                      {removable && (
                        <IconButton
                          className="min-h-[44px] min-w-[44px] text-[var(--c-ink-3)] hover:text-[var(--c-danger)] sm:min-h-0 sm:min-w-0"
                          title={`Remove ${variant.name}`}
                          aria-label={`Remove ${variant.name}`}
                          onClick={() => void handleRemoveVariant(variant)}
                        >
                          <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                        </IconButton>
                      )}
                      {variant.installed && removing && (
                        <IconButton
                          className="min-h-[44px] min-w-[44px] text-[var(--c-ink-3)] sm:min-h-0 sm:min-w-0"
                          title={`Removing ${variant.name}`}
                          aria-label={`Removing ${variant.name}`}
                          disabled
                        >
                          <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" aria-hidden="true" />
                        </IconButton>
                      )}
                    </>
                  )}
                </div>
              </div>
            );
          })}
          </div>
        </div>

        {engine.runtime_required &&
          (runtime.installed ||
            runtime.state === "broken" ||
            runtime.state === "update_required" ||
            runtime.state === "installing") && (
          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--c-border)] pt-2.5">
            <span className="inline-flex min-w-0 items-center gap-2 text-[11px] text-[var(--c-ink-3)]">
              <Wrench className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span className="truncate" title={runtimeStatus}>
                {runtimeStatus}
              </span>
            </span>
            <div className="flex flex-wrap items-center justify-end gap-1">
              {runtime.state === "update_required" && runtime.managed !== false && (
                <Button
                  size="sm"
                  variant="secondary"
                  className="min-h-[44px] sm:min-h-0"
                  disabled={runtimeBusy}
                  onClick={() => onRuntimeAction(engine, "update")}
                >
                  <Download className="h-3 w-3" aria-hidden="true" />
                  Update runtime
                </Button>
              )}
              {runtime.state === "broken" && runtime.managed !== false && (
                <Button
                  size="sm"
                  variant="secondary"
                  className="min-h-[44px] sm:min-h-0"
                  disabled={runtimeBusy}
                  onClick={() => onRuntimeAction(engine, "repair")}
                >
                  <Wrench className="h-3 w-3" aria-hidden="true" />
                  Repair
                </Button>
              )}
              {runtime.installed && (
                <>
                  <Button
                    size="sm"
                    variant="ghost"
                    className="min-h-[44px] sm:min-h-0"
                    disabled={runtimeBusy}
                    onClick={() => onRuntimeAction(engine, "probe")}
                  >
                    Test
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    className="min-h-[44px] sm:min-h-0"
                    disabled={runtimeBusy}
                    onClick={() => onRuntimeAction(engine, "repair")}
                  >
                    Repair
                  </Button>
                  <IconButton
                    className="min-h-[44px] min-w-[44px] text-[var(--c-ink-3)] hover:text-[var(--c-danger)] sm:min-h-0 sm:min-w-0"
                    title="Remove runtime"
                    aria-label="Remove runtime"
                    disabled={runtimeBusy}
                    onClick={() => onRuntimeAction(engine, "remove")}
                  >
                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                  </IconButton>
                </>
              )}
            </div>
          </div>
        )}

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
