import type { HardwareReport } from "../../api/types";

/**
 * One plain label for the accelerator the backend detected, in the same
 * precedence order the routing uses: CUDA, AMD ROCm, Intel XPU, Apple
 * Silicon, Vulkan, then the CPU.
 */
export function formatHardwareLabel(hardware: HardwareReport): string {
  if (hardware.cuda_available) {
    const name = hardware.cuda_device_name || "NVIDIA CUDA GPU";
    return hardware.cuda_vram_gb > 0
      ? `${name}, ${hardware.cuda_vram_gb} GB`
      : name;
  }
  if (hardware.rocm_available) {
    return hardware.rocm_device_name || "AMD ROCm GPU";
  }
  if (hardware.xpu_available) {
    return hardware.xpu_device_name || "Intel Arc / XPU";
  }
  if (
    hardware.apple_silicon ||
    (/darwin/i.test(hardware.system) && !/x86_64/i.test(hardware.machine))
  ) {
    return "Apple Silicon (Metal / MPS)";
  }
  if (hardware.vulkan_available) {
    return "Vulkan GPU";
  }
  return "CPU";
}

/** Hover text for the hardware chip; RAM is omitted when it is unknown. */
export function formatHardwareTitle(hardware: HardwareReport): string {
  return [
    hardware.system,
    hardware.machine,
    hardware.cuda_available && hardware.cuda_compute_capability
      ? `CUDA compute ${hardware.cuda_compute_capability}`
      : "",
    hardware.ram_gb > 0 ? `${hardware.ram_gb} GB RAM` : "",
  ]
    .filter(Boolean)
    .join(" ");
}
