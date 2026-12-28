import { Folder } from "lucide-react";
import type {
  MemoryStatusResponse,
  ModelStorageResponse,
  ModelsCatalogResponse,
} from "../../api/types";
import { formatBytes, modelMemoryBytes, usageRatio } from "../../lib/format";
import { Button, Input, Popover, ProgressBar } from "../ui";
import { ModelFoldersControl } from "./ModelFoldersControl";

const chipTriggerClass =
  "ds-focus inline-flex h-[var(--control-height-icon)] shrink-0 cursor-pointer items-center gap-1.5 whitespace-nowrap rounded-full border border-[var(--c-border)] bg-[var(--c-surface)] px-2.5 text-xs font-medium text-[var(--c-ink-2)] transition-colors hover:border-[var(--c-border-strong)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] motion-reduce:transition-none";

const kickerClass =
  "text-[10.5px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]";

const inlineActionClass =
  "inline-flex min-h-[44px] cursor-pointer items-center justify-center rounded-xs px-1 text-[10.5px] font-medium text-[var(--c-ink-3)] transition-colors hover:text-[var(--c-ink)] ds-focus disabled:cursor-not-allowed disabled:opacity-45 motion-reduce:transition-none sm:min-h-0";

export interface StorageBreakdownItem {
  key: string;
  label: string;
  bytes: number;
  size_label?: string;
}

export interface ModelsHeaderPopoversProps {
  catalogData: ModelsCatalogResponse | undefined;
  storageData: ModelStorageResponse | undefined;
  memory: MemoryStatusResponse | null;
  loadedModels: MemoryStatusResponse["loaded_models"];
  gpuHolders: NonNullable<MemoryStatusResponse["gpu_holders"]>;
  storageUsedLabel: string;
  diskFreeLabel: string;
  storageBreakdown: StorageBreakdownItem[];
  unloading: string | null;
  onUnload: (payload?: { engine_id?: string; variant_id?: string }) => void;
  hfOpen: boolean;
  onHfOpenChange: (open: boolean) => void;
  hfConfigured: boolean;
  hfStatusLabel: string;
  hfTokenDraft: string;
  onHfTokenDraftChange: (value: string) => void;
  hfBusy: boolean;
  onHfTest: () => void;
  onHfSave: () => void;
  onHfRemove: () => void;
}

/**
 * Storage/GPU memory and Hugging Face token popovers extracted from the
 * ModelsPage header so ModelsPage stays focused on catalog orchestration.
 */
export function ModelsHeaderPopovers({
  catalogData,
  storageData,
  memory,
  loadedModels,
  gpuHolders,
  storageUsedLabel,
  diskFreeLabel,
  storageBreakdown,
  unloading,
  onUnload,
  hfOpen,
  onHfOpenChange,
  hfConfigured,
  hfStatusLabel,
  hfTokenDraft,
  onHfTokenDraftChange,
  hfBusy,
  onHfTest,
  onHfSave,
  onHfRemove,
}: ModelsHeaderPopoversProps) {
  return (
    <>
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
                    <span className="text-[11px] text-[var(--c-ink-3)]">used</span>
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
                      <span className="text-[var(--c-ink-2)]">{item.label}</span>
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
                        onClick={() => onUnload()}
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
                            onUnload({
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
          onHfOpenChange(open);
          if (!open) onHfTokenDraftChange("");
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
          onChange={(event) => onHfTokenDraftChange(event.target.value)}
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
            onClick={onHfTest}
          >
            Test
          </Button>
          <Button
            size="sm"
            variant="primary"
            disabled={hfBusy || !hfTokenDraft.trim()}
            onClick={onHfSave}
          >
            Save
          </Button>
          {hfConfigured && (
            <Button
              size="sm"
              variant="ghost"
              className="hover:text-[var(--c-danger)]"
              disabled={hfBusy}
              onClick={onHfRemove}
            >
              Remove
            </Button>
          )}
        </div>
      </Popover>
    </>
  );
}
