import React, { useCallback, useEffect, useId, useRef, useState } from "react";
import { Link, NavLink, useLocation, useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  BookOpen,
  Command,
  Cpu,
  Home,
  Library,
  MemoryStick,
  Menu,
  Mic2,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  PlusCircle,
  Settings,
  Sun,
  X,
} from "lucide-react";
import { api } from "../../api/client";
import { usePresence } from "../../hooks/usePresence";
import { useScrollLock } from "../../hooks/useScrollLock";
import { STRINGS } from "../../i18n/strings";
import { formatBytes, modelMemoryBytes, usageRatio } from "../../lib/format";
import {
  getFocusableElements,
  isTopmostOverlay,
  trapTabKey,
  useOverlayLayer,
} from "../../lib/overlayStack";
import { invalidateModels } from "../../lib/queryInvalidation";
import { useTheme } from "../../lib/theme";
import { BookPlayerBar } from "../player/BookPlayerBar";
import { useToast } from "../../lib/toast";
import { Button, ProgressBar, cn } from "../ui";
import { CommandPalette } from "./CommandPalette";

/** Sidebar width limits (Task D3): sensible bounds so content never breaks. */
const SIDEBAR_DEFAULT_WIDTH = 232;
const SIDEBAR_MIN_WIDTH = 208;
const SIDEBAR_MAX_WIDTH = 320;
const SIDEBAR_COLLAPSED_WIDTH = 56;
const SIDEBAR_WIDTH_STORAGE_KEY = "abogen.sidebarWidth";
const SIDEBAR_COLLAPSED_STORAGE_KEY = "abogen.sidebarCollapsed";

// Some activities are driven from an open, foreground UI surface that already
// shows inline status, error cards, or the CPU fallback dialog (Voice
// Designer, Voice Cloner, Voice Catalog). Toasting them again would repeat the
// very same failure two or three times. Only background work (downloads,
// runtime installs, audiobook jobs) still deserves a toast.
const FOREGROUND_VOICE_KINDS: ReadonlySet<string> = new Set([
  "voice_preview",
  "voice_design",
  "voice_clone",
]);

function clampSidebarWidth(width: number): number {
  return Math.max(SIDEBAR_MIN_WIDTH, Math.min(SIDEBAR_MAX_WIDTH, Math.round(width)));
}

function readStoredSidebarWidth(): number {
  try {
    const raw = window.localStorage.getItem(SIDEBAR_WIDTH_STORAGE_KEY);
    const parsed = raw ? Number(raw) : NaN;
    return Number.isFinite(parsed) ? clampSidebarWidth(parsed) : SIDEBAR_DEFAULT_WIDTH;
  } catch {
    return SIDEBAR_DEFAULT_WIDTH;
  }
}

function readStoredCollapsed(): boolean {
  try {
    return window.localStorage.getItem(SIDEBAR_COLLAPSED_STORAGE_KEY) === "true";
  } catch {
    return false;
  }
}

const NAV_ITEMS = [
  {
    to: "/",
    label: STRINGS.nav.home,
    icon: Home,
    mobileBar: true,
    match: (path: string) => path === "/",
  },
  {
    to: "/reader",
    label: STRINGS.nav.reader,
    icon: BookOpen,
    mobileBar: true,
    match: (path: string) =>
      path === "/reader" ||
      path === "/library/reader" ||
      path.startsWith("/listen/") ||
      /^\/books\/[^/]+\/reader\/?$/.test(path),
  },
  {
    to: "/new",
    label: STRINGS.nav.newAudiobook,
    icon: PlusCircle,
    mobileBar: true,
    match: (path: string) => path.startsWith("/new") || path.startsWith("/studio"),
  },
  {
    to: "/library",
    label: STRINGS.nav.library,
    icon: Library,
    mobileBar: true,
    match: (path: string) =>
      path === "/library" ||
      (path.startsWith("/books") && !/^\/books\/[^/]+\/reader\/?$/.test(path)),
  },
  {
    to: "/voices",
    label: STRINGS.nav.voices,
    icon: Mic2,
    mobileBar: false,
    match: (path: string) => path.startsWith("/voices"),
  },
  {
    to: "/models",
    label: STRINGS.nav.models,
    icon: Cpu,
    mobileBar: false,
    match: (path: string) => path.startsWith("/models"),
  },
  {
    to: "/activity",
    label: STRINGS.nav.activity,
    icon: Activity,
    mobileBar: true,
    match: (path: string) => path.startsWith("/activity"),
  },
  {
    to: "/settings",
    label: STRINGS.nav.settings,
    icon: Settings,
    mobileBar: false,
    match: (path: string) => path.startsWith("/settings"),
  },
];

function getHeaderTitle(pathname: string): string {
  if (pathname === "/") return STRINGS.nav.home;
  if (
    pathname === "/reader" ||
    pathname === "/library/reader" ||
    pathname.startsWith("/listen/") ||
    /^\/books\/[^/]+\/reader\/?$/.test(pathname)
  ) {
    return STRINGS.nav.reader;
  }
  if (pathname.startsWith("/new") || pathname.startsWith("/studio")) {
    return STRINGS.nav.newAudiobook;
  }
  if (pathname.startsWith("/library")) return STRINGS.nav.library;
  if (pathname.startsWith("/voices")) return STRINGS.nav.voices;
  if (pathname.startsWith("/models")) return STRINGS.nav.models;
  if (pathname.startsWith("/activity")) return STRINGS.nav.activity;
  if (pathname.startsWith("/settings")) return STRINGS.nav.settings;
  if (pathname.startsWith("/books/")) return "Audiobook";
  return STRINGS.appName;
}

/**
 * Calm global navigation shell: workflow-first sidebar with the Activity page,
 * a clean header with no model selector, and the persistent BookPlayerBar.
 */
export function AppShell({
  sseConnected,
  children,
}: {
  sseConnected: boolean;
  children: React.ReactNode;
}) {
  const navigate = useNavigate();
  const location = useLocation();
  const { resolvedTheme, setTheme } = useTheme();
  const [collapsed, setCollapsed] = useState<boolean>(() => readStoredCollapsed());
  const [sidebarWidth, setSidebarWidth] = useState<number>(() => readStoredSidebarWidth());
  const [resizing, setResizing] = useState(false);
  const resizeStartRef = useRef<{ x: number; width: number } | null>(null);
  const [mobileOpen, setMobileOpen] = useState(false);
  const drawerRef = useRef<HTMLElement | null>(null);
  const drawerReturnFocusRef = useRef<HTMLElement | null>(null);
  const drawerId = `mobile-drawer-${useId().replace(/[^a-zA-Z0-9_-]/g, "")}`;

  useEffect(() => {
    try {
      window.localStorage.setItem(SIDEBAR_COLLAPSED_STORAGE_KEY, String(collapsed));
    } catch {
      // Storage unavailable (private mode); sidebar still works in-memory.
    }
  }, [collapsed]);

  useEffect(() => {
    try {
      window.localStorage.setItem(SIDEBAR_WIDTH_STORAGE_KEY, String(sidebarWidth));
    } catch {
      // Storage unavailable; keep the in-memory width.
    }
  }, [sidebarWidth]);

  /** Drag the sidebar edge to resize it (Task D3), with keyboard support. */
  const onResizePointerDown = useCallback(
    (event: React.PointerEvent<HTMLDivElement>) => {
      if (collapsed) return;
      event.preventDefault();
      resizeStartRef.current = { x: event.clientX, width: sidebarWidth };
      setResizing(true);
      const handle = event.currentTarget;
      handle.setPointerCapture(event.pointerId);
      const previousCursor = document.body.style.cursor;
      const previousSelect = document.body.style.userSelect;
      document.body.style.cursor = "col-resize";
      document.body.style.userSelect = "none";
      const onMove = (moveEvent: PointerEvent) => {
        const start = resizeStartRef.current;
        if (!start) return;
        setSidebarWidth(clampSidebarWidth(start.width + (moveEvent.clientX - start.x)));
      };
      const onUp = () => {
        resizeStartRef.current = null;
        setResizing(false);
        document.body.style.cursor = previousCursor;
        document.body.style.userSelect = previousSelect;
        handle.removeEventListener("pointermove", onMove);
        handle.removeEventListener("pointerup", onUp);
        handle.removeEventListener("pointercancel", onUp);
      };
      handle.addEventListener("pointermove", onMove);
      handle.addEventListener("pointerup", onUp);
      handle.addEventListener("pointercancel", onUp);
    },
    [collapsed, sidebarWidth],
  );

  const onResizeKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
      event.preventDefault();
      const delta = (event.key === "ArrowRight" ? 1 : -1) * (event.shiftKey ? 24 : 8);
      setSidebarWidth((width) => clampSidebarWidth(width + delta));
    } else if (event.key === "Home") {
      event.preventDefault();
      setSidebarWidth(SIDEBAR_MIN_WIDTH);
    } else if (event.key === "End") {
      event.preventDefault();
      setSidebarWidth(SIDEBAR_MAX_WIDTH);
    }
  };
  const { mounted: mobileDrawerMounted, closing: mobileDrawerClosing } = usePresence(mobileOpen, 120);
  const [paletteOpen, setPaletteOpen] = useState(false);
  useScrollLock(mobileOpen || mobileDrawerMounted);
  useOverlayLayer(drawerId, mobileOpen, () => setMobileOpen(false));

  // Capture the opener before the drawer mounts and focus its close button
  // once it exists; return focus to the opener when the drawer closes.
  useEffect(() => {
    if (!mobileOpen) return;
    const active = document.activeElement;
    if (active instanceof HTMLElement && !drawerRef.current?.contains(active)) {
      drawerReturnFocusRef.current = active;
    }
  }, [mobileOpen]);

  useEffect(() => {
    if (mobileOpen && mobileDrawerMounted) {
      const panel = drawerRef.current;
      if (!panel) return;
      const preferred =
        panel.querySelector<HTMLElement>("[data-autofocus]") ??
        getFocusableElements(panel)[0] ??
        null;
      (preferred ?? panel).focus({ preventScroll: true });
    } else if (!mobileOpen) {
      const target = drawerReturnFocusRef.current;
      drawerReturnFocusRef.current = null;
      if (target && document.contains(target)) {
        target.focus({ preventScroll: true });
      }
    }
  }, [mobileOpen, mobileDrawerMounted]);

  useEffect(() => {
    if (!mobileOpen) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Tab" || !isTopmostOverlay(drawerId)) return;
      const panel = drawerRef.current;
      if (panel) trapTabKey(event, panel);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [mobileOpen, drawerId]);

  const openMobileDrawer = () => {
    const active = document.activeElement;
    drawerReturnFocusRef.current = active instanceof HTMLElement ? active : null;
    setMobileOpen(true);
  };

  const { data: caps } = useQuery({
    queryKey: ["capabilities"],
    queryFn: api.getCapabilities,
    staleTime: 60_000,
  });

  const queryClient = useQueryClient();
  const [unloadingMemoryKey, setUnloadingMemoryKey] = useState<string | null>(null);
  const { data: memoryData } = useQuery({
    queryKey: ["models-memory"],
    queryFn: api.getMemoryStatus,
    staleTime: 5_000,
    refetchInterval: 10_000,
  });
  const loadedModels = memoryData?.loaded_models ?? [];
  const loadedCount = loadedModels.length;

  const { data: activityData } = useQuery({
    queryKey: ["activity", "badge"],
    queryFn: () => api.getActivity({ limit: 150 }),
    staleTime: 3_000,
  });

  const activityItems = activityData?.items ?? [];
  const activeCount = activityItems.filter((item) => item.active).length;
  const failedCount = activityItems.filter((item) => item.needs_attention).length;
  const activityBadge = activeCount + failedCount;

  // Tell the user when something finishes or fails while they are elsewhere.
  const { success: toastSuccess, error: toastError } = useToast();

  const handleSidebarUnload = async (model: {
    engine_id: string;
    variant_id: string;
  }) => {
    const key = `${model.engine_id}:${model.variant_id}`;
    setUnloadingMemoryKey(key);
    try {
      const res = await api.unloadModel({
        engine_id: model.engine_id,
        variant_id: model.variant_id,
        force: true,
      });
      await invalidateModels(queryClient);
      if ((res.unloaded ?? 0) > 0) {
        toastSuccess("Model unloaded.");
      } else {
        toastError("No loaded model was found to unload.");
      }
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Could not unload the model.");
    } finally {
      setUnloadingMemoryKey(null);
    }
  };

  const seenTerminalRef = useRef<Set<string> | null>(null);
  useEffect(() => {
    // Wait for the first real snapshot so old history never toasts on load.
    if (!activityData) return;
    const terminal = activityItems.filter(
      (item) => item.state === "completed" || item.state === "failed",
    );
    if (seenTerminalRef.current === null) {
      seenTerminalRef.current = new Set(terminal.map((item) => item.id));
      return;
    }
    const seen = seenTerminalRef.current;
    const onActivityPage = location.pathname.startsWith("/activity");
    for (const item of terminal) {
      if (seen.has(item.id)) continue;
      seen.add(item.id);
      if (onActivityPage) continue;
      if (FOREGROUND_VOICE_KINDS.has(item.kind)) continue;
      if (item.state === "completed") {
        toastSuccess(item.title, {
          description: item.result_summary || "Finished.",
        });
      } else {
        toastError(item.title, {
          description:
            item.error || "This task failed. Open Activity for details.",
        });
      }
    }
  }, [activityData, activityItems, location.pathname, toastError, toastSuccess]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((prev) => !prev);
      } else if ((e.metaKey || e.ctrlKey) && e.key === ",") {
        e.preventDefault();
        navigate("/settings");
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [navigate]);

  useEffect(() => {
    const handler = () => navigate("/activity");
    window.addEventListener("abogen:open-activity", handler);
    return () => window.removeEventListener("abogen:open-activity", handler);
  }, [navigate]);

  const sectionTitle = getHeaderTitle(location.pathname);
  // Only the actual reader routes fill the viewport without scrolling.
  // Settings sections such as /settings/reader must keep the normal
  // scrollable main area.
  const isReaderRoute =
    location.pathname === "/library/reader" ||
    location.pathname.startsWith("/listen/") ||
    /^\/books\/[^/]+\/reader\/?$/.test(location.pathname);
  const connectionLabel = sseConnected ? "Live updates connected" : "Reconnecting...";
  const hardwareLabel = caps?.gpu_available ? STRINGS.nav.gpuReady : STRINGS.nav.cpuMode;
  const themeToggleLabel =
    resolvedTheme === "dark" ? "Switch to light theme" : "Switch to dark theme";

  const sidebarContent = (
    <div className="flex h-full flex-col">
      {/* Brand & Collapse. The subtitle (Task D1) sits under the app name
          and is hidden cleanly while the panel is minimized. */}
      <div className="flex items-start justify-between px-3 pb-2 pt-3">
        {!collapsed ? (
          <Link to="/" className="flex min-w-0 items-center gap-2.5 rounded-sm text-sm font-semibold tracking-tight ds-focus">
            <img
              src="/icon.png"
              alt="abogen"
              className="h-7 w-7 shrink-0 rounded-sm object-contain"
            />
            <span className="flex min-w-0 flex-col leading-tight">
              <span className="truncate text-[15px] font-semibold text-[var(--c-ink)]">
                {STRINGS.appName}
              </span>
              <span className="truncate text-[11px] font-normal text-[var(--c-ink-3)]">
                Audiobook generator
              </span>
            </span>
          </Link>
        ) : (
          <Link to="/" className="mx-auto flex items-center justify-center rounded-sm ds-focus" title={STRINGS.appName}>
            <img
              src="/icon.png"
              alt="abogen"
              className="h-7 w-7 shrink-0 rounded-sm object-contain"
            />
          </Link>
        )}
        {!collapsed && (
          <Button
            size="sm"
            variant="ghost"
            onClick={() => setCollapsed(true)}
            className="hidden md:inline-flex rounded-sm px-2"
            title="Collapse sidebar"
            aria-label="Collapse sidebar"
          >
            <PanelLeftClose className="h-4 w-4" />
          </Button>
        )}
        <Button
          size="sm"
          variant="ghost"
          type="button"
          onClick={(event) => {
            event.stopPropagation();
            setMobileOpen(false);
          }}
          className="md:hidden min-h-11 min-w-11 rounded-sm px-2"
          aria-label="Close menu"
          data-autofocus=""
        >
          <X className="h-4 w-4" />
        </Button>
      </div>

      {/* Primary Workflow Destinations */}
      <nav className="flex-1 overflow-y-auto px-2 py-2 space-y-1" aria-label="Main navigation">
        {/* Task D2: when minimized, the expand button sits above "New",
            aligned with the other panel items. */}
        {collapsed && (
          <button
            type="button"
            onClick={() => setCollapsed(false)}
            title="Expand sidebar"
            aria-label="Expand sidebar"
            className="flex w-full items-center justify-center rounded-md px-3 py-2 text-[var(--c-ink-2)] transition-colors hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] ds-focus cursor-pointer"
          >
            <PanelLeftOpen className="h-4 w-4" />
          </button>
        )}
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          const isActive = item.match(location.pathname);
          const prefetchRoute = () => {
            if (item.to === "/models") {
              void queryClient.prefetchQuery({
                queryKey: ["models-catalog"],
                queryFn: api.getModelsCatalog,
                staleTime: 30_000,
              });
              void queryClient.prefetchQuery({
                queryKey: ["providers"],
                queryFn: api.getProviders,
                staleTime: 60_000,
              });
            } else if (item.to === "/library" || item.to === "/reader") {
              void queryClient.prefetchQuery({
                queryKey: ["book-folders"],
                queryFn: api.listBookFolders,
                staleTime: 30_000,
              });
              void queryClient.prefetchQuery({
                queryKey: ["library-books", "all"],
                queryFn: () => api.listLibraryBooks(),
                staleTime: 30_000,
              });
            } else if (item.to === "/voices") {
              void queryClient.prefetchQuery({
                queryKey: ["providers"],
                queryFn: api.getProviders,
                staleTime: 60_000,
              });
              void queryClient.prefetchQuery({
                queryKey: ["voice-profiles"],
                queryFn: api.getVoiceProfiles,
                staleTime: 30_000,
              });
            }
          };
          return (
            <NavLink
              key={item.to}
              to={item.to}
              onClick={() => setMobileOpen(false)}
              onMouseEnter={prefetchRoute}
              onFocus={prefetchRoute}
              aria-current={isActive ? "page" : undefined}
              className={cn(
                "relative flex items-center gap-2.5 rounded-md px-3 py-2 text-[13.5px] font-medium transition-colors ds-focus",
                isActive
                  ? "bg-[var(--c-hover)] text-[var(--c-ink)]"
                  : "text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)]",
                collapsed && "justify-center px-0"
              )}
              title={collapsed ? item.label : undefined}
            >
              <Icon className="h-4 w-4 shrink-0" />
              {!collapsed && <span className="truncate">{item.label}</span>}
              {item.to === "/activity" && activityBadge > 0 && (
                <span
                  className={cn(
                    "ml-auto inline-flex min-w-4 items-center justify-center rounded-full px-1 text-[10px] font-semibold tabular-nums",
                    failedCount > 0
                      ? "bg-[var(--c-danger-soft)] text-[var(--c-danger)]"
                      : "bg-[var(--c-accent-soft)] text-[var(--c-accent)]",
                    collapsed && "absolute right-1.5 top-1 h-1.5 min-w-0 p-0",
                  )}
                  aria-label={`${activityBadge} activity items`}
                >
                  {collapsed ? "" : activityBadge}
                </span>
              )}
            </NavLink>
          );
        })}
      </nav>

      {/* Loaded models and GPU memory, always in reach above the footer. */}
      {!collapsed && loadedCount > 0 && memoryData && (
        <section
          aria-label="Loaded models"
          className="mx-2 mb-2 overflow-hidden rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)]"
        >
          <div className="flex items-start gap-2.5 px-3 pt-3">
            <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] text-[var(--c-ink-2)]">
              <MemoryStick className="h-3.5 w-3.5" aria-hidden="true" />
            </span>
            <div className="min-w-0 flex-1 space-y-1.5">
              <div className="flex items-baseline justify-between gap-2">
                <span className="truncate text-[10px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
                  {memoryData.gpu_available ? "GPU memory" : "Memory"}
                </span>
                <span className="shrink-0 text-[10.5px] font-medium tabular-nums text-[var(--c-ink-2)]">
                  {memoryData.gpu_available
                    ? `${formatBytes(memoryData.gpu_used_by_abogen_bytes)} / ${formatBytes(memoryData.gpu_total_bytes)}`
                    : `${formatBytes(memoryData.ram_free_bytes)} free`}
                </span>
              </div>
              <ProgressBar
                className="h-1"
                label={memoryData.gpu_available ? "GPU memory usage" : "Memory usage"}
                valueText={
                  memoryData.gpu_available
                    ? `${formatBytes(memoryData.gpu_used_by_abogen_bytes)} of ${formatBytes(memoryData.gpu_total_bytes)}`
                    : `${formatBytes(memoryData.ram_used_bytes)} of ${formatBytes(memoryData.ram_total_bytes)}`
                }
                value={
                  memoryData.gpu_available
                    ? usageRatio(
                        memoryData.gpu_used_by_abogen_bytes,
                        memoryData.gpu_total_bytes,
                      )
                    : usageRatio(
                        memoryData.ram_used_bytes,
                        memoryData.ram_total_bytes,
                      )
                }
              />
              <div className="flex items-center justify-between gap-2 text-[10px] tabular-nums text-[var(--c-ink-3)]">
                <span className="truncate">
                  {memoryData.gpu_available
                    ? `${formatBytes(memoryData.gpu_used_by_abogen_bytes)} used by Abogen`
                    : `${formatBytes(memoryData.ram_used_bytes)} used`}
                </span>
                <span className="shrink-0">
                  {memoryData.gpu_available
                    ? `${formatBytes(memoryData.gpu_free_bytes)} free`
                    : `${formatBytes(memoryData.ram_free_bytes)} free`}
                </span>
              </div>
            </div>
          </div>
          <ul className="mt-2.5 space-y-0.5 border-t border-[var(--c-border)] p-1.5">
            {loadedModels.map((model) => {
              const key = `${model.engine_id}:${model.variant_id}:${model.device || "gpu"}`;
              const isCpu = String(model.device || "").toLowerCase().startsWith("cpu");
              const label = isCpu ? `${model.variant_name} (CPU)` : model.variant_name;
              const loading = model.state === "loading";
              return (
                <li
                  key={key}
                  className="flex items-center gap-2 rounded-md px-1.5 py-1.5"
                >
                  <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-sm bg-[var(--c-surface)] text-[var(--c-ink-3)]">
                    {isCpu ? (
                      <Cpu className="h-3 w-3" aria-hidden="true" />
                    ) : (
                      <MemoryStick className="h-3 w-3" aria-hidden="true" />
                    )}
                  </span>
                  <div className="min-w-0 flex-1">
                    <div
                      className="truncate text-[11px] font-medium leading-4 text-[var(--c-ink)]"
                      title={label}
                    >
                      {model.variant_name}
                    </div>
                    <div className="flex items-center gap-1.5 text-[10px] tabular-nums leading-4 text-[var(--c-ink-3)]">
                      <span>{isCpu ? "CPU" : "GPU"}</span>
                      <span aria-hidden="true">·</span>
                      <span>
                        {formatBytes(modelMemoryBytes(model))}
                      </span>
                      {loading && (
                        <span className="text-[var(--c-accent)]">Loading</span>
                      )}
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => void handleSidebarUnload(model)}
                    disabled={
                      unloadingMemoryKey === `${model.engine_id}:${model.variant_id}`
                    }
                    aria-label={`Unload ${label}`}
                    title={`Unload ${label}`}
                    className="shrink-0 cursor-pointer rounded-sm px-1.5 py-0.5 text-[10px] font-medium text-[var(--c-ink-3)] transition-colors hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] ds-focus disabled:cursor-not-allowed disabled:opacity-45"
                  >
                    Unload
                  </button>
                </li>
              );
            })}
          </ul>
        </section>
      )}

      {/* Footer Status & Utilities (no top border per design) */}
      <div className="px-2 pb-2.5 pt-1 space-y-1">
        <div className={cn("flex items-center gap-1", collapsed && "flex-col")}>
          {!collapsed && (
            <div
              role="status"
              aria-live="polite"
              aria-label={`${connectionLabel}. ${hardwareLabel}`}
              title={`${connectionLabel} - ${hardwareLabel}`}
              className="flex flex-1 items-center gap-1.5 rounded-md px-2.5 py-1.5 text-[11px] text-[var(--c-ink-3)]"
            >
              <span
                aria-hidden="true"
                className={cn(
                  "h-1.5 w-1.5 shrink-0 rounded-full",
                  sseConnected ? "bg-[var(--c-success)]" : "bg-[var(--c-warning)]"
                )}
              />
              <Cpu className="h-3 w-3 shrink-0" aria-hidden="true" />
              <span className="truncate">{hardwareLabel}</span>
            </div>
          )}
          {collapsed && (
            <span
              role="status"
              aria-live="polite"
              aria-label={`${connectionLabel}. ${hardwareLabel}`}
              title={`${connectionLabel} - ${hardwareLabel}`}
              className="relative inline-flex items-center justify-center rounded-sm px-2 py-1 text-[var(--c-ink-3)]"
            >
              <Cpu className="h-3.5 w-3.5" aria-hidden="true" />
              <span
                aria-hidden="true"
                className={cn(
                  "absolute right-1 top-1 h-1.5 w-1.5 rounded-full",
                  sseConnected ? "bg-[var(--c-success)]" : "bg-[var(--c-warning)]"
                )}
              />
            </span>
          )}
          {collapsed && loadedCount > 0 && (
            <span
              title={`${loadedCount} loaded model${loadedCount === 1 ? "" : "s"} in memory`}
              aria-label={`${loadedCount} loaded model${loadedCount === 1 ? "" : "s"} in memory`}
              className="relative inline-flex items-center justify-center rounded-sm px-2 py-1 text-[var(--c-ink-3)]"
            >
              <MemoryStick className="h-3.5 w-3.5" aria-hidden="true" />
              <span
                aria-hidden="true"
                className="absolute right-1 top-1 h-1.5 w-1.5 rounded-full bg-[var(--c-accent)]"
              />
            </span>
          )}
          <Button
            size="sm"
            variant="ghost"
            onClick={() => setPaletteOpen(true)}
            title="Quick Command (Ctrl+K)"
            aria-label="Quick Command (Ctrl+K)"
            aria-keyshortcuts="Control+K Meta+K"
            className="rounded-sm px-2"
          >
            <Command className="h-3.5 w-3.5" />
          </Button>
          <Button
            size="sm"
            variant="ghost"
            onClick={() => setTheme(resolvedTheme === "dark" ? "light" : "dark")}
            title={themeToggleLabel}
            aria-label={themeToggleLabel}
            className="rounded-sm px-2"
          >
            {resolvedTheme === "dark" ? (
              <Sun className="h-3.5 w-3.5" />
            ) : (
              <Moon className="h-3.5 w-3.5" />
            )}
          </Button>
        </div>
      </div>
    </div>
  );

  return (
    <div className="flex h-full overflow-hidden bg-[var(--c-canvas)] text-[var(--c-ink)]">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:absolute focus:left-3 focus:top-3 focus:z-[200] rounded-md border border-[var(--c-border-strong)] bg-[var(--c-surface)] px-3 py-2 text-sm font-medium text-[var(--c-ink)] ds-focus"
      >
        Skip to main content
      </a>
      {/* Desktop Sidebar (Task D3: resizable by dragging its edge) */}
      <aside
        className={cn(
          "relative hidden shrink-0 flex-col border-r border-[var(--c-border)] bg-[var(--c-surface)] md:flex",
          !resizing && "transition-[width] duration-[var(--duration-normal)] ease-[var(--ease-out)]"
        )}
        style={{ width: collapsed ? SIDEBAR_COLLAPSED_WIDTH : sidebarWidth }}
      >
        {sidebarContent}
        {!collapsed && (
          <div
            role="separator"
            aria-orientation="vertical"
            aria-label="Resize sidebar"
            title="Drag to resize sidebar"
            tabIndex={0}
            aria-valuenow={sidebarWidth}
            aria-valuemin={SIDEBAR_MIN_WIDTH}
            aria-valuemax={SIDEBAR_MAX_WIDTH}
            onPointerDown={onResizePointerDown}
            onKeyDown={onResizeKeyDown}
            onDoubleClick={() => setSidebarWidth(SIDEBAR_DEFAULT_WIDTH)}
            className={cn(
              "group absolute inset-y-0 right-0 z-20 hidden w-2 translate-x-1/2 cursor-col-resize touch-none rounded-full md:block ds-focus",
              resizing && "cursor-col-resize"
            )}
          >
            <span
              className={cn(
                "absolute inset-y-0 left-1/2 w-0.5 -translate-x-1/2 rounded-full bg-transparent transition-colors group-hover:bg-[var(--c-focus-border)] group-focus-visible:bg-[var(--c-focus-border)]",
                resizing && "bg-[var(--c-focus-border)]"
              )}
            />
          </div>
        )}
      </aside>

      {/* Mobile Drawer */}
      {mobileDrawerMounted && (
        <div
          className={cn(
            "fixed inset-0 z-40 flex overflow-hidden overscroll-contain md:hidden bg-black/50 backdrop-blur-[1px]",
            mobileDrawerClosing ? "animate-backdrop-out pointer-events-none" : "animate-backdrop-in"
          )}
          onClick={() => setMobileOpen(false)}
        >
          <aside
            ref={drawerRef}
            id={drawerId}
            role="dialog"
            aria-modal="true"
            aria-label="Navigation menu"
            tabIndex={-1}
            className={cn(
              "h-full w-64 overscroll-contain border-r border-[var(--c-border)] bg-[var(--c-surface)] outline-none focus:outline-none",
              mobileDrawerClosing ? "animate-drawer-left-out" : "animate-drawer-left-in"
            )}
            onClick={(e) => e.stopPropagation()}
          >
            {sidebarContent}
          </aside>
        </div>
      )}

      {/* Main Content */}
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden bg-[var(--c-canvas)]">
        {/* Clean Minimal Global Header (Zero Model Selector) */}
        <header className="flex h-13 shrink-0 items-center justify-between gap-3 border-b border-[var(--c-border)]/70 px-4 md:px-6">
          <div className="flex min-w-0 items-center gap-2.5">
            <Button
              size="sm"
              variant="ghost"
              onClick={openMobileDrawer}
              className="md:hidden min-h-11 min-w-11 rounded-sm px-2"
              aria-label="Open navigation menu"
              aria-haspopup="dialog"
              aria-expanded={mobileOpen}
              aria-controls={mobileOpen ? drawerId : undefined}
            >
              <Menu className="h-4 w-4" />
            </Button>
            <div
              className="truncate text-sm font-semibold tracking-tight text-[var(--c-ink)]"
              title={sectionTitle}
            >
              {sectionTitle}
            </div>
          </div>

        </header>

        <main
          id="main-content"
          tabIndex={-1}
          className={cn(
            "flex-1 focus:outline-none",
            isReaderRoute
              ? "flex min-h-0 flex-col overflow-hidden p-0"
              : "overflow-y-auto px-4 pb-8 pt-5 md:px-8"
          )}
        >
          {children}
        </main>

        {/* Persistent Spotify-like Audiobook Player Bar (above mobile nav) */}
        <BookPlayerBar />

        {/* Mobile Bottom Nav (5 core destinations; Voices/Models/Settings live in the drawer) */}
        <nav
          className="grid grid-flow-col auto-cols-fr md:hidden shrink-0 items-stretch border-t border-[var(--c-border)] bg-[var(--c-surface)] px-1 py-1.5"
          aria-label="Mobile navigation"
        >
          {NAV_ITEMS.filter((item) => item.mobileBar).map((item) => {
            const Icon = item.icon;
            const isActive = item.match(location.pathname);
            return (
              <NavLink
                key={item.to}
                to={item.to}
                aria-current={isActive ? "page" : undefined}
                className={cn(
                  "flex min-w-0 min-h-11 flex-col items-center justify-center gap-0.5 rounded-md px-1 py-1 text-[11px] font-medium leading-tight transition-colors ds-focus",
                  isActive ? "text-[var(--c-accent)]" : "text-[var(--c-ink-2)]"
                )}
              >
                <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span className="max-w-full truncate">{item.label}</span>
                {item.to === "/activity" && activityBadge > 0 && (
                  <span className="sr-only">
                    {`${activityBadge} activity items`}
                  </span>
                )}
              </NavLink>
            );
          })}
        </nav>
      </div>

      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        onOpenActivity={() => navigate("/activity")}
      />
    </div>
  );
}
