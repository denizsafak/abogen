import { AlertTriangle, Cpu, Zap } from "lucide-react";
import type { EngineRoutingInfo } from "../../api/types";
import { cn } from "../ui";

/**
 * Plain inline hardware-routing label matching CapabilityList's visual
 * language: neutral text plus a single MIT-licensed Lucide icon, with no box,
 * border, background fill, or trademarked vendor logo.
 */
export function formatComputeRuntime(routing: EngineRoutingInfo): string {
  const status = (routing.status || "").toLowerCase();
  if (status === "cpu_fallback" || status === "unavailable") {
    return routing.label || (status === "unavailable" ? "Unavailable" : "CPU fallback");
  }
  const combined = `${routing.label || ""} ${routing.effective_device || ""}`.toLowerCase();
  if (/\bvulkan\b/.test(combined)) return "Vulkan";
  if (/\bmetal\b/.test(combined)) return "Apple Metal";
  if (/\brocm\b|\bhip\b|\bamd\b/.test(combined)) return "AMD ROCm";
  if (/\bcuda\b|\bnvidia\b/.test(combined)) return "CUDA";
  if (/\bmps\b|apple/.test(combined)) return "Apple MPS";
  if (/\bxpu\b|intel|oneapi|openvino/.test(combined)) return "Intel XPU";
  if (/\bcpu\b/.test(combined)) return "CPU";
  return routing.label || routing.effective_device || "CPU";
}

export function DeviceChip({
  routing,
  className,
}: {
  routing?: EngineRoutingInfo | null;
  className?: string;
}) {
  if (!routing) return null;
  const status = (routing.status || "").toLowerCase();
  const label = formatComputeRuntime(routing);

  const Icon =
    status === "unavailable"
      ? AlertTriangle
      : status === "accelerated"
        ? Zap
        : Cpu;

  const iconColor =
    status === "unavailable"
      ? "text-[var(--c-danger)]"
      : status === "cpu_fallback"
        ? "text-[var(--c-warning)]"
        : status === "accelerated"
          ? "text-[var(--c-local)]"
          : "text-[var(--c-ink-3)]";

  return (
    <span
      data-compute-device
      title={routing.reason || label}
      className={cn(
        "inline-flex shrink-0 items-center gap-1 text-[11px] text-[var(--c-ink-3)] whitespace-nowrap",
        className,
      )}
    >
      <Icon className={cn("h-3 w-3 shrink-0", iconColor)} aria-hidden="true" />
      <span>{label}</span>
    </span>
  );
}
