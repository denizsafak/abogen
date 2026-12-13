import { useEffect, useState, type ReactNode } from "react";
import type { EngineCatalogEntry, EngineVariantEntry } from "../../api/types";
import { Button, Modal, ModalFooter } from "../ui";
import { orderedCapabilityPairs } from "./CapabilityList";

/**
 * One shared About pop-up for an engine or one of its variants.
 *
 * It reads only the catalogue entry (and an optional variant) so the Models
 * page, the setup dialog and any future surface describe engines the same
 * way. The body stays short: one description, a handful of plain rows and
 * text links. Long help, quality, watermark and runtime notes live behind a
 * single "More details" toggle instead of crowding the pop-up.
 */
export interface EngineAboutModalProps {
  open: boolean;
  engine: EngineCatalogEntry | null;
  /** Show one variant's details instead of the whole engine. */
  variant?: EngineVariantEntry | null;
  onClose: () => void;
  /** Optional primary action that opens guided setup. */
  onSetup?: (engine: EngineCatalogEntry) => void;
}

function formatBytes(bytes?: number): string {
  if (!bytes || bytes <= 0) return "";
  if (bytes >= 1024 ** 3) {
    const value = bytes / 1024 ** 3;
    return `${value.toFixed(value >= 10 ? 0 : 1)} GB`;
  }
  return `${Math.max(1, Math.round(bytes / 1024 ** 2))} MB`;
}

function joined(values?: string[] | null): string {
  return (values ?? []).filter(Boolean).join(", ") || "Not specified";
}

function capabilityText(
  capabilities?: string[] | null,
  labels?: string[] | null,
): string {
  const pairs = orderedCapabilityPairs(capabilities, labels);
  if (pairs.length === 0) return "Not specified";
  return pairs
    .map(([capability, label]) => label || capability.replace(/_/g, " "))
    .join(", ");
}

function commercialLabel(engine: EngineCatalogEntry, variant?: EngineVariantEntry | null) {
  const flag = variant
    ? variant.license_commercial
    : engine.variants.length > 0
      ? engine.variants.every((item) => item.license_commercial)
        ? true
        : engine.variants.every((item) => item.license_commercial === false)
          ? false
          : undefined
      : undefined;
  if (flag === true) return "commercial use allowed";
  if (flag === false) return "non-commercial use only";
  return "check the terms for each model";
}

function hardwareText(engine: EngineCatalogEntry, variant?: EngineVariantEntry | null) {
  const items = variant ? [variant] : engine.variants;
  const ram = Math.max(0, ...items.map((item) => item.min_ram_gb ?? 0));
  const vram = Math.max(0, ...items.map((item) => item.min_vram_gb ?? 0));
  const gpuRequired =
    items.length > 0 && items.every((item) => item.requires_gpu === true);
  const parts: string[] = [];
  if (ram > 0) parts.push(`${ram} GB RAM`);
  if (vram > 0) parts.push(`${vram} GB VRAM`);
  parts.push(gpuRequired ? "GPU required" : "CPU or GPU");
  return parts.join(", ");
}

function AboutRow({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid grid-cols-[5.5rem_1fr] gap-3 py-2 text-[12px] leading-relaxed">
      <dt className="text-[var(--c-ink-3)]">{label}</dt>
      <dd className="m-0 min-w-0 text-[var(--c-ink-2)]">{children}</dd>
    </div>
  );
}

function TextLink({ href, children }: { href: string; children: ReactNode }) {
  return (
    <a
      href={href}
      target="_blank"
      rel="noreferrer"
      className="underline decoration-dotted underline-offset-2 transition-colors hover:text-[var(--c-ink)]"
    >
      {children}
    </a>
  );
}

export function EngineAboutModal({
  open,
  engine,
  variant = null,
  onClose,
  onSetup,
}: EngineAboutModalProps) {
  const [expanded, setExpanded] = useState(false);

  useEffect(() => {
    setExpanded(false);
  }, [open, engine?.id, variant?.id]);

  if (!engine) return null;

  const current = variant ?? null;
  const title = current ? current.name : engine.name;
  const description = current?.description || engine.description;
  const licenseName = current?.license_name || engine.license_name;
  const licenseUrl = current?.license_url || engine.license_url;
  const languages = current?.languages ?? engine.languages;
  const size =
    current?.size_label ||
    formatBytes(current?.size_bytes) ||
    engine.total_size_label ||
    formatBytes(engine.total_size_bytes);
  const capabilities = current
    ? capabilityText(current.capabilities, current.capability_labels)
    : capabilityText(engine.capabilities, engine.capability_labels);

  const fallbackRepo =
    current?.repo_id ||
    engine.variants.find((item) => item.is_default)?.repo_id ||
    engine.variants[0]?.repo_id ||
    "";
  const modelCardUrl =
    engine.model_card_url ||
    (/^[\w.-]+\/[\w.-]+$/.test(fallbackRepo)
      ? `https://huggingface.co/${fallbackRepo}`
      : "");

  const links = [
    { label: "Model card", href: modelCardUrl },
    { label: "Source code", href: engine.source_url ?? "" },
    { label: "License", href: licenseUrl },
    { label: "Documentation", href: engine.docs_url ?? "" },
  ].filter((link) => Boolean(link.href));

  const qualityNotes =
    current?.quality_notes ||
    engine.variants.find((item) => item.is_default)?.quality_notes ||
    "";
  const watermarkNotes = Array.from(
    new Set(
      (current ? [current] : engine.variants)
        .map((item) => item.watermark_note ?? "")
        .filter(Boolean),
    ),
  );
  const runtimeNotes = Array.from(
    new Set(
      [
        engine.unavailable_reason,
        engine.runtime.reason,
        ...engine.compatibility.reasons,
        ...engine.compatibility.warnings,
      ].filter(Boolean),
    ),
  );
  const hasDetails =
    Boolean(engine.help_text) ||
    Boolean(qualityNotes) ||
    watermarkNotes.length > 0 ||
    runtimeNotes.length > 0;

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={title}
      subtitle={current ? engine.name : engine.author ? `by ${engine.author}` : undefined}
      maxWidth="max-w-lg"
      footer={
        <ModalFooter>
          <Button variant="ghost" size="sm" onClick={onClose}>
            Close
          </Button>
          {onSetup && (
            <Button
              variant="primary"
              size="sm"
              onClick={() => onSetup(engine)}
            >
              {engine.ready_count > 0 ? "Manage models" : "Set up"}
            </Button>
          )}
        </ModalFooter>
      }
    >
      <div className="space-y-4">
        <p className="text-[12.5px] leading-relaxed text-[var(--c-ink-2)]">
          {description}
        </p>

        <dl className="divide-y divide-[var(--c-border)] border-y border-[var(--c-border)]">
          <AboutRow label="Version">{engine.version}</AboutRow>
          <AboutRow label="License">
            {licenseName} ({commercialLabel(engine, current)})
          </AboutRow>
          <AboutRow label="Languages">{joined(languages)}</AboutRow>
          <AboutRow label="Size">{size || "Not specified"}</AboutRow>
          <AboutRow label="Capabilities">{capabilities}</AboutRow>
          <AboutRow label="Hardware">{hardwareText(engine, current)}</AboutRow>
          {links.length > 0 && (
            <AboutRow label="Links">
              <span className="flex flex-wrap gap-x-4 gap-y-1">
                {links.map((link) => (
                  <TextLink key={link.label} href={link.href}>
                    {link.label}
                  </TextLink>
                ))}
              </span>
            </AboutRow>
          )}
        </dl>

        {hasDetails && (
          <div className="space-y-2">
            <button
              type="button"
              aria-expanded={expanded}
              onClick={() => setExpanded((value) => !value)}
              className="ds-focus cursor-pointer text-[11.5px] font-medium text-[var(--c-ink-3)] transition-colors hover:text-[var(--c-ink)]"
            >
              {expanded ? "Hide details" : "More details"}
            </button>
            {expanded && (
              <div className="space-y-2 rounded-lg bg-[var(--c-elevated)] p-3 text-[11.5px] leading-relaxed text-[var(--c-ink-2)]">
                {engine.help_text && <p>{engine.help_text}</p>}
                {qualityNotes && <p>{qualityNotes}</p>}
                {watermarkNotes.map((note) => (
                  <p key={note}>{note}</p>
                ))}
                {runtimeNotes.map((note) => (
                  <p key={note}>{note}</p>
                ))}
              </div>
            )}
          </div>
        )}
      </div>
    </Modal>
  );
}
