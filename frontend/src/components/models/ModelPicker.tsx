import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  Check,
  ChevronDown,
  Cpu,
  Globe,
  Loader2,
  Pin,
  Plus,
  RefreshCw,
  Search,
  Sparkles,
  X,
} from "lucide-react";
import type { ProviderDescriptor } from "../../api/types";
import { usePinnedModels } from "../../hooks/usePinnedModels";
import { usePresence } from "../../hooks/usePresence";
import { cn } from "../ui";

export interface ModelPickerProps {
  providers: ProviderDescriptor[];
  providerId: string;
  modelId?: string;
  onChange: (providerId: string, modelId: string) => void;
  onManageModels?: () => void;
  onAddProvider?: () => void;
  onReloadProviders?: () => Promise<void> | void;
  compact?: boolean;
  placement?: "up" | "down" | "auto";
  align?: "left" | "right";
  fullWidth?: boolean;
  className?: string;
}

interface FlattenedModel {
  key: string;
  providerId: string;
  providerName: string;
  modelId: string;
  modelName: string;
  description: string;
  kind: "local" | "openai-compatible";
  source: string;
  voiceCount: number;
  baseUrl?: string;
  free?: boolean;
}

/**
 * Unified single-popup model selector across all local engines and OpenAI-compatible
 * API providers. Features search, pinning, provider grouping, and quick provider management.
 */
export function ModelPicker({
  providers,
  providerId,
  modelId,
  onChange,
  onManageModels,
  onAddProvider,
  onReloadProviders,
  compact = false,
  placement = "auto",
  align = "left",
  fullWidth = false,
  className = "",
}: ModelPickerProps) {
  const { pinned, togglePin } = usePinnedModels();
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");
  const [reloading, setReloading] = useState(false);

  const containerRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  const [menuStyle, setMenuStyle] = useState<{
    left: number;
    width: number;
    top?: number;
    bottom?: number;
    maxHeight: number;
  } | null>(null);
  const { mounted, visible } = usePresence(open, 150);

  const allModels = useMemo<FlattenedModel[]>(() => {
    const out: FlattenedModel[] = [];
    for (const p of providers) {
      if (p.enabled === false) continue;
      const isApi = p.source === "api" || p.kind === "openai-compatible";
      const models =
        p.models && p.models.length > 0
          ? p.models
          : [{ id: p.default_model || p.id, name: p.name, description: p.description, free: !isApi }];

      for (const m of models) {
        out.push({
          key: `${p.id}::${m.id}`,
          providerId: p.id,
          providerName: p.name,
          modelId: m.id,
          modelName: m.name || m.id,
          description: m.description || p.description || "",
          kind: isApi ? "openai-compatible" : "local",
          source: p.source,
          voiceCount: p.voices?.length ?? 0,
          baseUrl: p.base_url,
          free: m.free ?? !isApi,
        });
      }
    }
    return out;
  }, [providers]);

  const activeItem = useMemo(() => {
    const exact = allModels.find(
      (m) => m.providerId === providerId && (!modelId || m.modelId === modelId)
    );
    return exact ?? allModels.find((m) => m.providerId === providerId) ?? allModels[0];
  }, [allModels, modelId, providerId]);

  useEffect(() => {
    if (!open) return;
    setSearch("");
    const timer = window.setTimeout(() => inputRef.current?.focus(), 30);
    const onDown = (event: MouseEvent) => {
      const target = event.target as Node;
      if (!containerRef.current?.contains(target) && !menuRef.current?.contains(target)) {
        setOpen(false);
      }
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        setOpen(false);
      }
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const positionMenu = () => {
    const rect = buttonRef.current?.getBoundingClientRect();
    if (!rect) return;
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const width = fullWidth ? Math.max(rect.width, 320) : Math.min(368, vw - 24);
    const spaceBelow = vh - rect.bottom - 12;
    const spaceAbove = rect.top - 12;
    const flipDownFromUp = placement === "up" && spaceAbove < 280 && spaceBelow > spaceAbove;
    const openUp =
      placement === "down"
        ? false
        : placement === "up"
          ? !flipDownFromUp
          : spaceBelow < 380 && spaceAbove > spaceBelow;
    const left = Math.max(
      12,
      Math.min(
        compact && !fullWidth && align === "right" ? rect.right - width : rect.left,
        vw - width - 12
      )
    );
    if (openUp) {
      const bottom = Math.max(8, Math.min(vh - 8, vh - (rect.top - 8)));
      const maxHeight = Math.max(180, Math.min(460, vh - bottom - 8));
      setMenuStyle({ left, width, maxHeight, bottom });
    } else {
      const top = Math.max(8, Math.min(vh - 8, rect.bottom + 8));
      const maxHeight = Math.max(180, Math.min(460, vh - top - 8));
      setMenuStyle({ left, width, maxHeight, top });
    }
  };

  useLayoutEffect(() => {
    if (!open) return;
    positionMenu();
    const onResize = () => positionMenu();
    const onScroll = (event: Event) => {
      if (menuRef.current?.contains(event.target as Node)) return;
      positionMenu();
    };
    window.addEventListener("resize", onResize);
    window.addEventListener("scroll", onScroll, true);
    return () => {
      window.removeEventListener("resize", onResize);
      window.removeEventListener("scroll", onScroll, true);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, fullWidth, compact, align, placement]);

  const pinnedSet = useMemo(() => new Set(pinned), [pinned]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return allModels;
    return allModels.filter(
      (m) =>
        m.modelName.toLowerCase().includes(q) ||
        m.modelId.toLowerCase().includes(q) ||
        m.providerName.toLowerCase().includes(q) ||
        m.providerId.toLowerCase().includes(q) ||
        m.description.toLowerCase().includes(q)
    );
  }, [allModels, search]);

  const pinnedItems = useMemo(
    () => filtered.filter((m) => pinnedSet.has(m.key)),
    [filtered, pinnedSet]
  );

  const groupedByProvider = useMemo(() => {
    const groups: {
      providerId: string;
      providerName: string;
      kind: "local" | "openai-compatible";
      items: FlattenedModel[];
    }[] = [];
    const map = new Map<string, (typeof groups)[number]>();
    for (const item of filtered) {
      let grp = map.get(item.providerId);
      if (!grp) {
        grp = {
          providerId: item.providerId,
          providerName: item.providerName,
          kind: item.kind,
          items: [],
        };
        map.set(item.providerId, grp);
        groups.push(grp);
      }
      grp.items.push(item);
    }
    return groups;
  }, [filtered]);

  const handleReload = async () => {
    if (!onReloadProviders) return;
    setReloading(true);
    try {
      await onReloadProviders();
    } finally {
      setReloading(false);
    }
  };

  const renderRow = (item: FlattenedModel, prefix: string) => {
    const selected =
      activeItem?.providerId === item.providerId && activeItem?.modelId === item.modelId;
    const isPinned = pinnedSet.has(item.key);
    const isApi = item.kind === "openai-compatible";

    return (
      <div
        key={`${prefix}-${item.key}`}
        className={cn(
          "group flex w-full items-center gap-1 rounded-xl pr-1 transition-colors",
          selected ? "bg-[var(--c-active)] text-[var(--c-ink)]" : "text-[var(--c-ink)] hover:bg-[var(--c-hover)]"
        )}
      >
        <button
          type="button"
          role="option"
          aria-selected={selected}
          onClick={() => {
            onChange(item.providerId, item.modelId);
            setOpen(false);
          }}
          className="flex min-w-0 flex-1 items-center justify-between gap-2 px-2.5 py-2 text-left cursor-pointer"
        >
          <span className="min-w-0 flex-1">
            <span className="flex items-center gap-1.5 text-[13px] font-medium">
              {isApi ? (
                <Globe size={12} className="shrink-0 text-[var(--c-accent)]" />
              ) : (
                <Cpu size={12} className="shrink-0 text-emerald-500" />
              )}
              <span className="truncate">{item.modelName}</span>
              <span className="shrink-0 rounded-md bg-[var(--c-elevated)] px-1.5 py-0.2 text-[10px] font-medium text-[var(--c-ink-3)]">
                {isApi ? "API" : "Local"}
              </span>
            </span>
            <span className="mt-0.5 block truncate text-[11px] text-[var(--c-ink-3)]">
              {item.providerName} · {item.modelId}
              {item.voiceCount > 0 ? ` · ${item.voiceCount} voices` : ""}
            </span>
          </span>
          {selected && <Check size={14} className="shrink-0 text-[var(--c-accent)]" />}
        </button>

        <button
          type="button"
          onClick={(event) => {
            event.stopPropagation();
            togglePin(item.key);
          }}
          aria-label={isPinned ? "Unpin model" : "Pin model"}
          title={isPinned ? "Unpin model" : "Pin model"}
          aria-pressed={isPinned}
          className={cn(
            "flex h-7 w-7 shrink-0 items-center justify-center rounded-lg transition-all cursor-pointer",
            isPinned
              ? "text-[var(--c-accent)] hover:bg-[var(--c-canvas)]/70"
              : "text-[var(--c-ink-3)] opacity-0 hover:bg-[var(--c-canvas)]/70 hover:text-[var(--c-ink)] group-hover:opacity-100 focus:opacity-100"
          )}
        >
          <Pin size={12} className={isPinned ? "fill-current" : ""} />
        </button>
      </div>
    );
  };

  return (
    <div
      ref={containerRef}
      className={cn("relative min-w-0", fullWidth ? "w-full" : "inline-block", className)}
    >
      <button
        ref={buttonRef}
        type="button"
        aria-haspopup="listbox"
        aria-expanded={open}
        onClick={() => setOpen((current) => !current)}
        title={`Voice Model: ${activeItem ? `${activeItem.providerName} - ${activeItem.modelName}` : providerId}`}
        className={
          compact
            ? cn(
                "flex min-w-0 items-center gap-1.5 rounded-full border border-[var(--c-border-strong)] bg-[var(--c-elevated)]/80 px-3 h-8 text-xs font-medium text-[var(--c-ink)] transition-colors hover:bg-[var(--c-active)] cursor-pointer",
                open && "bg-[var(--c-active)] border-[var(--c-accent)]/60"
              )
            : "flex w-full items-center justify-between gap-2 rounded-xl border border-[var(--c-border-strong)] bg-[var(--c-elevated)]/60 px-3 py-2 text-left text-[13.5px] text-[var(--c-ink)] transition-colors hover:border-[var(--c-accent)]/60 cursor-pointer"
        }
      >
        <span className="flex min-w-0 items-center gap-1.5">
          {activeItem?.kind === "openai-compatible" ? (
            <Globe size={13} className="shrink-0 text-[var(--c-accent)]" />
          ) : (
            <Sparkles size={13} className="shrink-0 text-[var(--c-ink-2)]" />
          )}
          <span className="truncate">
            {activeItem
              ? activeItem.providerName === activeItem.modelName
                ? activeItem.modelName
                : `${activeItem.providerName} · ${activeItem.modelName}`
              : providerId}
          </span>
        </span>
        <ChevronDown
          size={compact ? 13 : 15}
          className={cn("shrink-0 text-[var(--c-ink-3)] transition-transform", open && "rotate-180")}
        />
      </button>

      {mounted &&
        menuStyle &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            ref={menuRef}
            aria-label="Select AI Voice Model"
            style={{
              ...menuStyle,
              opacity: visible ? 1 : 0,
              transform: visible
                ? "scale(1) translateY(0)"
                : `scale(0.97) translateY(${placement === "up" ? "4px" : "-4px"})`,
              transition:
                "opacity 150ms cubic-bezier(0.22, 1, 0.36, 1), transform 150ms cubic-bezier(0.22, 1, 0.36, 1)",
              pointerEvents: visible ? "auto" : "none",
            }}
            className="fixed z-[90] flex flex-col overflow-hidden rounded-2xl border border-[var(--c-border-strong)] bg-[var(--c-surface)] shadow-2xl"
          >
            {/* Search & Reload Header */}
            <div className="shrink-0 border-b border-[var(--c-border)] p-2">
              <div className="relative">
                <Search
                  size={13}
                  className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--c-ink-3)]"
                />
                <input
                  ref={inputRef}
                  value={search}
                  onChange={(event) => setSearch(event.target.value)}
                  placeholder="Search models or providers..."
                  aria-label="Search models or providers"
                  className="w-full rounded-xl border border-[var(--c-border)] bg-[var(--c-canvas)] py-1.5 pl-8 pr-14 text-[12.5px] text-[var(--c-ink)] placeholder:text-[var(--c-ink-3)] focus:border-[var(--c-accent)] focus:outline-none"
                />
                {search && (
                  <button
                    type="button"
                    onClick={() => {
                      setSearch("");
                      inputRef.current?.focus();
                    }}
                    title="Clear search"
                    className="absolute right-8 top-1/2 flex h-6 w-6 -translate-y-1/2 items-center justify-center rounded-md text-[var(--c-ink-3)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] cursor-pointer"
                  >
                    <X size={13} />
                  </button>
                )}
                {onReloadProviders && (
                  <button
                    type="button"
                    onClick={() => void handleReload()}
                    disabled={reloading}
                    title="Refresh providers & models"
                    className="absolute right-1.5 top-1/2 flex h-6 w-6 -translate-y-1/2 items-center justify-center rounded-md text-[var(--c-ink-3)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] disabled:opacity-40 cursor-pointer"
                  >
                    {reloading ? (
                      <Loader2 size={13} className="animate-spin" />
                    ) : (
                      <RefreshCw size={13} />
                    )}
                  </button>
                )}
              </div>
            </div>

            {/* Model Groups */}
            <div
              role="listbox"
              aria-label="Available models"
              className="min-h-0 flex-1 overflow-y-auto p-1.5 space-y-2"
            >
              {pinnedItems.length > 0 && (
                <div>
                  <div className="px-2.5 py-1 text-[10.5px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
                    Pinned
                  </div>
                  <div className="space-y-0.5">
                    {pinnedItems.map((item) => renderRow(item, "pin"))}
                  </div>
                </div>
              )}

              {groupedByProvider.map((group) => (
                <div key={group.providerId}>
                  <div className="flex items-center justify-between px-2.5 py-1 text-[10.5px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
                    <span>{group.providerName}</span>
                    <span>{group.kind === "openai-compatible" ? "OpenAI API" : "Built-in"}</span>
                  </div>
                  <div className="space-y-0.5">
                    {group.items.map((item) => renderRow(item, group.providerId))}
                  </div>
                </div>
              ))}

              {filtered.length === 0 && (
                <p className="px-3 py-6 text-center text-xs text-[var(--c-ink-3)]">
                  No matching models found.
                </p>
              )}
            </div>

            {/* Footer Actions */}
            <div className="flex shrink-0 items-center justify-between gap-2 border-t border-[var(--c-border)] bg-[var(--c-elevated)]/40 px-3 py-2">
              <span className="text-[11px] text-[var(--c-ink-3)]">
                {allModels.length} {allModels.length === 1 ? "model" : "models"}
              </span>
              <div className="flex items-center gap-2.5">
                {onAddProvider && (
                  <button
                    type="button"
                    onClick={() => {
                      setOpen(false);
                      onAddProvider();
                    }}
                    className="inline-flex items-center gap-1 text-[11.5px] font-medium text-[var(--c-accent)] hover:underline cursor-pointer"
                  >
                    <Plus size={12} />
                    Add API Provider
                  </button>
                )}
                {onManageModels && (
                  <button
                    type="button"
                    onClick={() => {
                      setOpen(false);
                      onManageModels();
                    }}
                    className="text-[11.5px] font-medium text-[var(--c-ink-2)] hover:text-[var(--c-ink)] cursor-pointer"
                  >
                    Manage all
                  </button>
                )}
              </div>
            </div>
          </div>,
          document.body
        )}
    </div>
  );
}
