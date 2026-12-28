import React, { useEffect, useId, useRef, useState } from "react";
import { Link, NavLink, useLocation, useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  BookOpen,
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
  Search,
  Settings,
  Sun,
  X,
} from "lucide-react";
import { api } from "../../api/client";
import { usePresence } from "../../hooks/usePresence";
import { useScrollLock } from "../../hooks/useScrollLock";
import {
  SIDEBAR_COLLAPSED_WIDTH,
  SIDEBAR_MAX_WIDTH,
  SIDEBAR_MIN_WIDTH,
  useSidebarResize,
} from "../../hooks/useSidebarResize";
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
import { NarratorChip } from "../voices/NarratorChip";
import { useToast } from "../../lib/toast";
import { Button, Popover, ProgressBar, cn } from "../ui";
import { CommandPalette } from "./CommandPalette";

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

type NavGroup = "workspace" | "studio";

const NAV_ITEMS: Array<{
  to: string;
  label: string;
  icon: typeof Home;
  mobileBar: boolean;
  group: NavGroup;
  match: (path: string) => boolean;
}> = [
  {
    to: "/",
    label: STRINGS.nav.home,
    icon: Home,
    mobileBar: true,
    group: "workspace",
    match: (path: string) => path === "/",
  },
  {
    to: "/reader",
    label: STRINGS.nav.reader,
    icon: BookOpen,
    mobileBar: true,
    group: "workspace",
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
    group: "workspace",
    match: (path: string) => path.startsWith("/new") || path.startsWith("/studio"),
  },
  {
    to: "/library",
    label: STRINGS.nav.library,
    icon: Library,
    mobileBar: true,
    group: "workspace",
    match: (path: string) =>
      path === "/library" ||
      (path.startsWith("/books") && !/^\/books\/[^/]+\/reader\/?$/.test(path)),
  },
  {
    to: "/voices",
    label: STRINGS.nav.voices,
    icon: Mic2,
    mobileBar: false,
    group: "studio",
    match: (path: string) => path.startsWith("/voices"),
  },
  {
    to: "/models",
    label: STRINGS.nav.models,
    icon: Cpu,
    mobileBar: false,
    group: "studio",
    match: (path: string) => path.startsWith("/models"),
  },
  {
    to: "/activity",
    label: STRINGS.nav.activity,
    icon: Activity,
    mobileBar: true,
    group: "studio",
    match: (path: string) => path.startsWith("/activity"),
  },
  {
    to: "/settings",
    label: STRINGS.nav.settings,
    icon: Settings,
    mobileBar: false,
    group: "studio",
    match: (path: string) => path.startsWith("/settings"),
  },
];

const PRELOADED_ROUTES = new Set<string>();

function preloadRouteChunk(to: string): void {
  if (PRELOADED_ROUTES.has(to)) return;
  PRELOADED_ROUTES.add(to);
  if (to === "/models") void import("../../pages/ModelsPage");
  else if (to === "/library") void import("../../pages/LibraryPage");
  else if (to === "/reader") void import("../../pages/ReaderPage");
  else if (to === "/voices") void import("../../pages/VoicesPage");
  else if (to === "/new") void import("../../pages/NewAudiobookPage");
  else if (to === "/activity") void import("../../pages/ActivityPage");
  else if (to === "/settings") void import("../../pages/SettingsPage");
}

const NAV_GROUPS: Array<{ id: NavGroup; label: string }> = [
  { id: "workspace", label: "Workspace" },
  { id: "studio", label: "Studio" },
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
  const {
    collapsed,
    setCollapsed,
    sidebarWidth,
    resizing,
    onResizePointerDown,
    onResizeKeyDown,
    resetWidth,
  } = useSidebarResize();
  const [mobileOpen, setMobileOpen] = useState(false);
  const drawerRef = useRef<HTMLElement | null>(null);
  const drawerReturnFocusRef = useRef<HTMLElement | null>(null);
  const drawerId = `mobile-drawer-${useId().replace(/[^a-zA-Z0-9_-]/g, "")}`;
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
    refetchInterval: (query) =>
      (query.state.data?.loaded_models?.length ?? 0) > 0 ? 30_000 : false,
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
  useEffect(() => {
    document.title = `${sectionTitle} | Abogen`;
  }, [sectionTitle]);
  // Only the actual reader routes fill the viewport without scrolling.
  // Settings sections such as /settings/appearance must keep the normal
  // scrollable main area.
  const isReaderRoute =
    location.pathname === "/library/reader" ||
    location.pathname.startsWith("/listen/") ||
    /^\/books\/[^/]+\/reader\/?$/.test(location.pathname);
  const connectionLabel = sseConnected ? "Live updates connected" : "Reconnecting...";
  const hardwareLabel = caps?.gpu_available ? STRINGS.nav.gpuReady : STRINGS.nav.cpuMode;
  const statusLabel = sseConnected ? "Ready" : "Reconnecting...";
  const themeToggleLabel =
    resolvedTheme === "dark" ? "Switch to light theme" : "Switch to dark theme";

  const sidebarContent = (
    <div className="flex h-full flex-col">
      {/* Brand & Collapse. The subtitle (Task D1) sits under the app name
          and is hidden cleanly while the panel is minimized. */}
      <div className="flex items-start justify-between px-3 pb-2.5 pt-4">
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

      {/* Quick Search */}
      <div className={cn("px-2 pt-1", collapsed ? "pb-1" : "pb-2")}>
        {collapsed ? (
          <button
            type="button"
            onClick={() => {
              setMobileOpen(false);
              setPaletteOpen(true);
            }}
            aria-label="Quick search (Ctrl+K)"
            aria-keyshortcuts="Control+K Meta+K"
            title="Quick search (Ctrl+K)"
            className="flex w-full cursor-pointer items-center justify-center rounded-md px-3 py-2 text-[var(--c-ink-2)] transition-colors hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] ds-focus"
          >
            <Search className="h-4 w-4" aria-hidden="true" />
          </button>
        ) : (
          <button
            type="button"
            onClick={() => {
              setMobileOpen(false);
              setPaletteOpen(true);
            }}
            aria-label="Quick search (Ctrl+K)"
            aria-keyshortcuts="Control+K Meta+K"
            title="Quick search (Ctrl+K)"
            className="flex h-[var(--control-height)] w-full cursor-pointer items-center justify-between gap-2 rounded-md border border-[var(--c-border)] bg-[var(--c-canvas)] px-2.5 text-xs text-[var(--c-ink-3)] transition-colors hover:border-[var(--c-border-strong)] hover:text-[var(--c-ink)] ds-focus"
          >
            <span className="flex min-w-0 items-center gap-2">
              <Search className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span className="truncate">Search...</span>
            </span>
            <kbd className="shrink-0 rounded-xs border border-[var(--c-border)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--c-ink-3)]">
              Ctrl+K
            </kbd>
          </button>
        )}
      </div>

      {/* Primary Workflow Destinations */}
      <nav className="flex-1 overflow-y-auto px-2 py-2 space-y-3" aria-label="Main navigation">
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
        {NAV_GROUPS.map((group, groupIndex) => {
          const items = NAV_ITEMS.filter((item) => item.group === group.id);
          return (
            <div key={group.id} className="space-y-0.5">
              {groupIndex > 0 && collapsed && (
                <div className="mx-2 my-2 h-px bg-[var(--c-border)]" aria-hidden="true" />
              )}
              {!collapsed && (
                <div className="px-3 pb-1 text-[11px] font-medium text-[var(--c-ink-3)]">
                  {group.label}
                </div>
              )}
              {items.map((item) => {
                const Icon = item.icon;
                const isActive = item.match(location.pathname);
                const prefetchRoute = () => preloadRouteChunk(item.to);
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
                    {isActive && (
                      <span
                        aria-hidden="true"
                        className="absolute left-0 top-1/2 h-4 w-0.5 -translate-y-1/2 rounded-full bg-[var(--c-ink)]"
                      />
                    )}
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
            </div>
          );
        })}
      </nav>

      {/* Compact loaded-model status popover above the footer. */}
      {!collapsed && loadedCount > 0 && memoryData && (
        <div className="mx-2 mb-1.5">
          <Popover
            ariaLabel="Loaded voice models and memory"
            align="start"
            panelClassName="w-72 p-3"
            trigger={(triggerProps) => (
              <button
                {...triggerProps}
                type="button"
                className="flex w-full cursor-pointer items-center justify-between gap-2 rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] px-2.5 py-1.5 text-left text-[11.5px] text-[var(--c-ink-2)] transition-colors hover:border-[var(--c-border-strong)] hover:text-[var(--c-ink)] ds-focus"
              >
                <span className="flex min-w-0 items-center gap-1.5">
                  <MemoryStick className="h-3.5 w-3.5 shrink-0 text-[var(--c-accent)]" aria-hidden="true" />
                  <span className="truncate font-medium">
                    {loadedCount} voice {loadedCount === 1 ? "model" : "models"} active
                  </span>
                </span>
                <span className="shrink-0 tabular-nums text-[10.5px] text-[var(--c-ink-3)]">
                  Manage
                </span>
              </button>
            )}
          >
            <div className="space-y-3" aria-label="Loaded models">
                <div className="space-y-1.5">
                  <div className="flex items-baseline justify-between gap-2">
                    <span className="text-xs font-semibold text-[var(--c-ink)]">
                      {memoryData.gpu_available ? "GPU memory" : "System memory"}
                    </span>
                    <span className="text-[11px] tabular-nums text-[var(--c-ink-2)]">
                      {memoryData.gpu_available
                        ? `${formatBytes(memoryData.gpu_used_by_abogen_bytes)} / ${formatBytes(memoryData.gpu_total_bytes)}`
                        : `${formatBytes(memoryData.ram_free_bytes)} free`}
                    </span>
                  </div>
                  <ProgressBar
                    className="h-1.5"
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
                </div>
                <ul className="space-y-1 border-t border-[var(--c-border)] pt-2">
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
                        <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-sm bg-[var(--c-hover)] text-[var(--c-ink-3)]">
                          {isCpu ? (
                            <Cpu className="h-3 w-3" aria-hidden="true" />
                          ) : (
                            <MemoryStick className="h-3 w-3" aria-hidden="true" />
                          )}
                        </span>
                        <div className="min-w-0 flex-1">
                          <div
                            className="truncate text-xs font-medium text-[var(--c-ink)]"
                            title={label}
                          >
                            {model.variant_name}
                          </div>
                          <div className="flex items-center gap-1.5 text-[10.5px] tabular-nums text-[var(--c-ink-3)]">
                            <span>{isCpu ? "CPU" : "GPU"}</span>
                            <span aria-hidden="true">·</span>
                            <span>{formatBytes(modelMemoryBytes(model))}</span>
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
                          className="shrink-0 cursor-pointer rounded-sm px-2 py-1 text-[11px] font-medium text-[var(--c-ink-2)] transition-colors hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] ds-focus disabled:cursor-not-allowed disabled:opacity-45"
                        >
                          Unload
                        </button>
                      </li>
                    );
                  })}
                </ul>
              </div>
          </Popover>
        </div>
      )}

      {/* Bottom-Docked Narrator Voice Selector */}
      <div className="border-t border-[var(--c-border)] px-2 pb-1.5 pt-2">
        <NarratorChip variant="sidebar" compact={collapsed} />
      </div>

      {/* Footer Status & Utilities */}
      <div className="px-2 pb-2.5 pt-0.5 space-y-1">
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
              <span className="truncate">{statusLabel}</span>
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
        className="visually-hidden focus:absolute focus:left-3 focus:top-3 focus:z-[200] rounded-md border border-[var(--c-border-strong)] bg-[var(--c-surface)] px-3 py-2 text-sm font-medium text-[var(--c-ink)] ds-focus"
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
            onDoubleClick={resetWidth}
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
            "fixed inset-0 z-40 flex overflow-hidden overscroll-contain md:hidden bg-black/55",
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
        {/* Mobile-only navigation bar (no desktop top header) */}
        {!isReaderRoute && (
          <header className="flex h-12 shrink-0 items-center justify-between gap-2 border-b border-[var(--c-border)]/70 px-3 md:hidden">
            <div className="flex min-w-0 items-center gap-2">
              <Button
                size="sm"
                variant="ghost"
                onClick={openMobileDrawer}
                className="min-h-11 min-w-11 rounded-sm px-2"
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

            <Button
              size="sm"
              variant="ghost"
              onClick={() => setPaletteOpen(true)}
              aria-label="Quick search (Ctrl+K)"
              title="Quick search (Ctrl+K)"
              className="min-h-11 min-w-11 rounded-sm px-2 text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
            >
              <Search className="h-4 w-4" aria-hidden="true" />
            </Button>
          </header>
        )}

        <main
          id="main-content"
          tabIndex={-1}
          className={cn(
            "flex-1 focus:outline-none",
            isReaderRoute
              ? "flex min-h-0 flex-col overflow-hidden p-0"
              : "stable-scroll-gutter overflow-y-auto px-5 pb-14 pt-8 md:px-10 md:pt-12"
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
                  isActive ? "text-[var(--c-ink)]" : "text-[var(--c-ink-2)]"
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
