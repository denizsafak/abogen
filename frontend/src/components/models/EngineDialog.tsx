import { useEffect, useState, type ReactNode } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  CircleDashed,
  Download,
  HardDrive,
  Languages,
  Loader2,
  ShieldCheck,
  Trash2,
  Wrench,
  XCircle,
} from "lucide-react";
import type {
  ActivityItem,
  EngineCatalogEntry,
  EngineVariantEntry,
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
  RadioCardGroup,
  cn,
} from "../ui";
import {
  CapabilityList,
  capabilityVisual,
  orderedCapabilityPairs,
} from "./CapabilityList";
import {
  computeSetupPlan,
  pickDefaultSetupVariant,
  type SetupStep,
} from "./setupSteps";

export type EngineDialogMode = "info" | "setup";

export interface EngineDialogProps {
  open: boolean;
  engine: EngineCatalogEntry | null;
  mode: EngineDialogMode;
  runtimeBusy?: boolean;
  /** Acceptance keys the user already agreed to (shared settings value). */
  acceptedLicenses?: string[];
  /** Live activity items, used to show progress and failure reasons. */
  activityItems?: ActivityItem[];
  onClose: () => void;
  onModeChange: (mode: EngineDialogMode) => void;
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
  onInstallOne?: (variantId: string) => void;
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

function DetailRow({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex gap-3 py-1.5 text-[11.5px] leading-relaxed">
      <span className="w-20 shrink-0 text-[var(--c-ink-3)]">{label}</span>
      <span className="min-w-0 flex-1 text-[var(--c-ink-2)]">{children}</span>
    </div>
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
 * One engine dialog with two stages:
 * - ``info`` explains the engine and manages its models: switch the active
 *   variant, remove installed weights, install optional extras, add custom
 *   weights and test/repair/remove the runtime.
 * - ``setup`` is a guided flow for one model: pick a variant (single choice,
 *   never checkboxes), accept its license when required, then follow the
 *   runtime, weights and ready-check steps to one primary action.
 */
export function EngineDialog({
  open,
  engine,
  mode,
  runtimeBusy,
  acceptedLicenses,
  activityItems,
  onClose,
  onModeChange,
  onInstall,
  onUse,
  onRemove,
  onCancel,
  onAddWeights,
  onRuntimeAction,
  onAcceptLicense,
  onInstallOne,
}: EngineDialogProps) {
  const [selectedVariantId, setSelectedVariantId] = useState<string | null>(
    null,
  );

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

  if (!engine) return null;

  const installVariant = (variant: EngineVariantEntry) => {
    if (onInstallOne) onInstallOne(variant.id);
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

  const licenseStep = plan.steps.find((step) => step.id === "license");
  const licensePending = Boolean(licenseStep && licenseStep.status !== "done");
  const inlineLicense =
    licensePending && Boolean(onAcceptLicense) && Boolean(selectedVariant);

  const primaryLabel =
    inlineLicense && plan.primaryAction !== "running"
      ? "Accept license terms"
      : plan.primaryLabel;

  const handlePrimary = () => {
    if (plan.primaryDisabled) return;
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

  const title = (() => {
    if (mode === "info") return `About ${engine.name}`;
    if (allReady) return `Manage ${engine.name}`;
    if (plan.isResume) return `Finish setup for ${engine.name}`;
    return `Set up ${engine.name}`;
  })();

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={title}
      subtitle={`Version ${engine.version}${engine.author ? ` by ${engine.author}` : ""}`}
      maxWidth="max-w-xl"
      footer={
        mode === "info" ? (
          <ModalFooter>
            <Button variant="ghost" size="sm" onClick={onClose}>
              Close
            </Button>
            <Button
              variant="primary"
              size="sm"
              onClick={() => onModeChange("setup")}
            >
              {allReady ? "Manage models" : "Set up"}
            </Button>
          </ModalFooter>
        ) : (
          <ModalFooter
            start={
              <span className="text-[11px] text-[var(--c-ink-3)]">
                {engine.busy
                  ? "Setup continues in Activity if you close this."
                  : plan.downloadBytes > 0
                    ? `${formatBytes(plan.downloadBytes)} to download`
                    : "Everything needed is installed"}
              </span>
            }
          >
            <Button
              variant="ghost"
              size="sm"
              onClick={() => onModeChange("info")}
            >
              Details
            </Button>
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
              disabled={plan.primaryDisabled}
              onClick={handlePrimary}
            >
              {primaryLabel}
            </Button>
          </ModalFooter>
        )
      }
    >
      <div className="space-y-4">
        <p className="text-[12.5px] leading-relaxed text-[var(--c-ink-2)]">
          {mode === "info"
            ? engine.help_text || engine.description
            : engine.description}
        </p>

        {mode === "info" ? (
          <>
            <div className="space-y-2.5">
              {orderedCapabilityPairs(
                engine.capabilities,
                engine.capability_labels,
              ).map(([capability, label]) => {
                const visual = capabilityVisual(capability, label);
                const Icon = visual.icon;
                return (
                  <div key={capability} className="flex items-start gap-2.5">
                    <Icon
                      className="mt-0.5 h-4 w-4 shrink-0"
                      style={{ color: `var(${visual.color})` }}
                    />
                    <div className="min-w-0">
                      <div className="text-[12px] font-medium text-[var(--c-ink)]">
                        {visual.label}
                      </div>
                      {visual.description && (
                        <div className="text-[11px] leading-relaxed text-[var(--c-ink-3)]">
                          {visual.description}
                        </div>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>

            <div className="divide-y divide-[var(--c-border)]">
              <DetailRow label="License">
                {engine.license_url ? (
                  <a
                    href={engine.license_url}
                    target="_blank"
                    rel="noreferrer"
                    className="underline decoration-dotted underline-offset-2 hover:text-[var(--c-ink)]"
                  >
                    {engine.license_name}
                  </a>
                ) : (
                  engine.license_name
                )}
              </DetailRow>
              <DetailRow label="Languages">
                <span className="inline-flex items-start gap-1">
                  <Languages className="mt-0.5 h-3 w-3 shrink-0" />
                  {engine.languages.join(", ") || "Not specified"}
                </span>
              </DetailRow>
              <DetailRow label="Disk">
                <span className="inline-flex items-center gap-1 tabular-nums">
                  <HardDrive className="h-3 w-3 shrink-0" />
                  {engine.installed_size_label} installed of {engine.total_size_label}
                </span>
              </DetailRow>
            </div>

            <Section
              title="Models"
              action={
                <div className="flex items-center gap-3">
                  <button
                    type="button"
                    onClick={() => onAddWeights(engine)}
                    className="cursor-pointer text-[11px] font-medium text-[var(--c-ink-3)] transition-colors hover:text-[var(--c-ink)] ds-focus"
                  >
                    Add weights
                  </button>
                  <span className="text-[10.5px] tabular-nums text-[var(--c-ink-3)]">
                    {engine.ready_count} of {engine.variants.length} ready
                  </span>
                </div>
              }
            >
              <div className="divide-y divide-[var(--c-border)]">
                {engine.variants.map((variant) => {
                  const status = variantStatus(variant);
                  const busy =
                    engine.busy && engine.busy_variant === variant.id;
                  return (
                    <div
                      key={variant.id}
                      className="flex items-start gap-3 py-3"
                    >
                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
                          <div className="flex min-w-0 flex-wrap items-baseline gap-x-2">
                            <span className="text-[12.5px] font-medium text-[var(--c-ink)]">
                              {variant.name}
                            </span>
                            {variant.is_default && (
                              <span className="text-[10px] font-medium uppercase tracking-wide text-[var(--c-ink-3)]">
                                Recommended
                              </span>
                            )}
                            {variant.active && (
                              <span className="text-[10.5px] font-medium text-[var(--c-accent)]">
                                Active
                              </span>
                            )}
                          </div>
                          <div className="flex items-center gap-3 text-[10.5px] tabular-nums text-[var(--c-ink-3)]">
                            {variant.size_label && <span>{variant.size_label}</span>}
                            <span
                              className={cn(
                                "inline-flex items-center gap-1",
                                busy
                                  ? "text-[var(--c-accent)]"
                                  : status.className,
                              )}
                            >
                              {busy ? (
                                <Loader2 className="h-3 w-3 animate-spin" />
                              ) : variant.ready ? (
                                <CheckCircle2 className="h-3 w-3" />
                              ) : (
                                <CircleDashed className="h-3 w-3" />
                              )}
                              {busy ? "Installing" : status.label}
                            </span>
                          </div>
                        </div>
                        <p className="text-[11.5px] leading-relaxed text-[var(--c-ink-2)]">
                          {variant.description || variant.quality_notes}
                        </p>
                        <CapabilityList
                          capabilities={variant.capabilities}
                          labels={variant.capability_labels}
                        />
                        {variant.broken_reason && (
                          <p className="text-[10.5px] text-[var(--c-warning)]">
                            {variant.broken_reason}
                          </p>
                        )}
                      </div>
                      <div className="flex shrink-0 items-center gap-1">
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
                        {!variant.ready && !busy && (
                          <Button
                            size="sm"
                            variant="secondary"
                            className="h-7"
                            disabled={!engine.compatibility.compatible}
                            onClick={() => installVariant(variant)}
                          >
                            <Download className="h-3 w-3" />
                            {variant.state === "broken" ||
                            variant.state === "update_available"
                              ? "Repair"
                              : variant.installed
                                ? "Finish"
                                : "Install"}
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
              Extra model variants are optional and install one at a time.
              Downloaded weights are kept when you switch models.
            </p>
          </>
        ) : (
          <>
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
                  One model is set up at a time. You can add more variants
                  later from Details.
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

            <p className="text-[10.5px] leading-relaxed text-[var(--c-ink-3)]">
              The isolated runtime is prepared once per engine, then the model
              files download and are checked before the model is marked ready.
            </p>
          </>
        )}
      </div>
    </Modal>
  );
}
