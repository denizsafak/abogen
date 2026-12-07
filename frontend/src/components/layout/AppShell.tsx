import React, { useEffect, useState } from "react";
import { Link, NavLink, useLocation, useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  Command,
  Cpu,
  Library,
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
import { STRINGS } from "../../i18n/strings";
import { useTheme } from "../../lib/theme";
import { BookPlayerBar } from "../player/BookPlayerBar";
import { Button, cn } from "../ui";
import { ActivityDrawer } from "./ActivityDrawer";
import { CommandPalette } from "./CommandPalette";

const NAV_ITEMS = [
  {
    to: "/",
    label: STRINGS.nav.newAudiobook,
    icon: PlusCircle,
    match: (path: string) => path === "/" || path.startsWith("/new"),
  },
  {
    to: "/library",
    label: STRINGS.nav.library,
    icon: Library,
    match: (path: string) => path.startsWith("/library") || path.startsWith("/books"),
  },
  {
    to: "/voices",
    label: STRINGS.nav.voices,
    icon: Mic2,
    match: (path: string) => path.startsWith("/voices"),
  },
  {
    to: "/settings",
    label: STRINGS.nav.settings,
    icon: Settings,
    match: (path: string) => path.startsWith("/settings"),
  },
];

function getHeaderTitle(pathname: string): string {
  if (pathname === "/" || pathname.startsWith("/new")) return STRINGS.nav.newAudiobook;
  if (pathname.includes("/reader") || pathname.startsWith("/listen/")) return "Reader";
  if (pathname.startsWith("/library")) return STRINGS.nav.library;
  if (pathname.startsWith("/voices")) return STRINGS.nav.voices;
  if (pathname.startsWith("/settings")) return STRINGS.nav.settings;
  if (pathname.startsWith("/books/")) return "Audiobook";
  return STRINGS.appName;
}

/**
 * Calm global navigation shell: workflow-first 4-item sidebar, clean header
 * with no model selector, global Activity drawer, and persistent BookPlayerBar.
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
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const { mounted: mobileDrawerMounted, visible: mobileDrawerVisible } = usePresence(mobileOpen, 200);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [activityOpen, setActivityOpen] = useState(false);

  const { data: caps } = useQuery({
    queryKey: ["capabilities"],
    queryFn: api.getCapabilities,
    staleTime: 60_000,
  });

  const { data: jobsData } = useQuery({
    queryKey: ["jobs"],
    queryFn: () => api.listJobs(),
    staleTime: 10_000,
  });

  const jobs = jobsData?.jobs ?? [];
  const activeJobs = jobs.filter((j) =>
    ["pending", "running", "paused"].includes(j.state.status)
  );
  const actuallyRunning = activeJobs.some((j) => j.state.status === "running");
  const runningJob = activeJobs.find((j) => j.state.status === "running") ?? activeJobs[0];
  const failedCount = jobs.filter((j) => j.state.status === "failed").length;
  const ringProgress = runningJob ? Math.max(0.05, Math.min(1, runningJob.state.progress)) : 0;
  const ringCircumference = 2 * Math.PI * 6;

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((prev) => !prev);
      } else if ((e.metaKey || e.ctrlKey) && e.key === ",") {
        e.preventDefault();
        navigate("/settings");
      } else if (e.key === "Escape") {
        setPaletteOpen(false);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [navigate]);

  useEffect(() => {
    const handler = () => setActivityOpen(true);
    window.addEventListener("abogen:open-activity", handler);
    return () => window.removeEventListener("abogen:open-activity", handler);
  }, []);

  const sectionTitle = getHeaderTitle(location.pathname);
  const isReaderRoute =
    location.pathname.includes("/reader") || location.pathname.startsWith("/listen/");

  const sidebarContent = (
    <div className="flex h-full flex-col">
      {/* Brand & Collapse */}
      <div className="flex h-13 items-center justify-between px-3">
        {!collapsed ? (
          <Link to="/" className="flex items-center gap-2.5 text-sm font-semibold tracking-tight">
            <img
              src="/icon.png"
              alt="abogen"
              className="h-7 w-7 shrink-0 rounded-lg object-contain"
            />
            <span className="text-[15px] font-semibold text-[var(--c-ink)]">
              {STRINGS.appName}
            </span>
          </Link>
        ) : (
          <Link to="/" className="mx-auto flex items-center justify-center" title={STRINGS.appName}>
            <img
              src="/icon.png"
              alt="abogen"
              className="h-7 w-7 shrink-0 rounded-lg object-contain"
            />
          </Link>
        )}
        <Button
          size="sm"
          variant="ghost"
          onClick={() => setCollapsed((c) => !c)}
          className="hidden md:inline-flex rounded-lg px-2"
          title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
        >
          {collapsed ? <PanelLeftOpen className="h-4 w-4" /> : <PanelLeftClose className="h-4 w-4" />}
        </Button>
        <Button
          size="sm"
          variant="ghost"
          onClick={() => setMobileOpen(false)}
          className="md:hidden rounded-lg px-2"
          aria-label="Close menu"
        >
          <X className="h-4 w-4" />
        </Button>
      </div>

      {/* Primary Workflow Destinations */}
      <nav className="flex-1 overflow-y-auto px-2 py-2 space-y-1" aria-label="Main navigation">
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          const isActive = item.match(location.pathname);
          return (
            <NavLink
              key={item.to}
              to={item.to}
              onClick={() => setMobileOpen(false)}
              className={cn(
                "flex items-center gap-2.5 rounded-xl px-3 py-2 text-[13.5px] font-medium transition-colors",
                isActive
                  ? "bg-[var(--c-active)] text-[var(--c-ink)]"
                  : "text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)]",
                collapsed && "justify-center px-0"
              )}
              title={collapsed ? item.label : undefined}
            >
              <Icon className="h-4 w-4 shrink-0" />
              {!collapsed && <span className="truncate">{item.label}</span>}
            </NavLink>
          );
        })}
      </nav>

      {/* Footer Status & Utilities (no top border per design) */}
      <div className="px-2 pb-2.5 pt-1 space-y-1">
        <div className={cn("flex items-center gap-1", collapsed && "flex-col")}>
          {!collapsed && (
            <div className="flex flex-1 items-center gap-1.5 rounded-xl px-2.5 py-1.5 text-[11px] text-[var(--c-ink-3)]">
              <span
                className={cn(
                  "h-1.5 w-1.5 rounded-full",
                  sseConnected ? "bg-emerald-500" : "bg-amber-500"
                )}
                title={sseConnected ? "Live updates connected" : "Reconnecting..."}
              />
              <Cpu className="h-3 w-3" />
              <span className="truncate">
                {caps?.gpu_available ? STRINGS.nav.gpuReady : STRINGS.nav.cpuMode}
              </span>
            </div>
          )}
          <Button
            size="sm"
            variant="ghost"
            onClick={() => setPaletteOpen(true)}
            title={STRINGS.nav.commandSearch}
            aria-label={STRINGS.nav.commandSearch}
            className="rounded-lg px-2"
          >
            <Command className="h-3.5 w-3.5" />
          </Button>
          <Button
            size="sm"
            variant="ghost"
            onClick={() => setTheme(resolvedTheme === "dark" ? "light" : "dark")}
            title={STRINGS.nav.switchTheme}
            aria-label={STRINGS.nav.switchTheme}
            className="rounded-lg px-2"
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
      {/* Desktop Sidebar */}
      <aside
        className={cn(
          "hidden md:flex shrink-0 flex-col border-r border-[var(--c-border)] bg-[var(--c-sidebar)] transition-all duration-150",
          collapsed ? "w-14" : "w-58"
        )}
      >
        {sidebarContent}
      </aside>

      {/* Mobile Drawer */}
      {mobileDrawerMounted && (
        <div
          className={cn(
            "fixed inset-0 z-40 flex md:hidden bg-black/50 backdrop-blur-[1px] transition-opacity duration-200 ease-out",
            mobileDrawerVisible ? "opacity-100" : "opacity-0 pointer-events-none"
          )}
          onClick={() => setMobileOpen(false)}
        >
          <aside
            className={cn(
              "h-full w-64 border-r border-[var(--c-border)] bg-[var(--c-sidebar)] transition-transform duration-200 ease-out",
              mobileDrawerVisible ? "translate-x-0" : "-translate-x-full"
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
              onClick={() => setMobileOpen(true)}
              className="md:hidden rounded-lg px-2"
              aria-label="Open navigation menu"
            >
              <Menu className="h-4 w-4" />
            </Button>
            <h1 className="truncate text-sm font-semibold tracking-tight text-[var(--c-ink)]">
              {sectionTitle}
            </h1>
          </div>

          <div className="flex items-center gap-2">
            {/* Minimal Borderless Activity Indicator */}
            <button
              type="button"
              onClick={() => setActivityOpen(true)}
              aria-label="Open activity queue"
              className={cn(
                "inline-flex h-8 items-center gap-1.5 rounded-lg px-2 text-xs font-medium transition-colors cursor-pointer",
                activeJobs.length > 0
                  ? "text-[var(--c-accent)] hover:bg-[var(--c-hover)]"
                  : failedCount > 0
                    ? "text-red-500 hover:bg-[var(--c-hover)]"
                    : "text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)]"
              )}
            >
              {activeJobs.length > 0 ? (
                <svg className="h-3.5 w-3.5 -rotate-90" viewBox="0 0 16 16" aria-hidden="true">
                  <circle
                    cx="8"
                    cy="8"
                    r="6"
                    fill="none"
                    stroke="currentColor"
                    strokeOpacity="0.22"
                    strokeWidth="2"
                  />
                  <circle
                    cx="8"
                    cy="8"
                    r="6"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeDasharray={ringCircumference}
                    strokeDashoffset={ringCircumference * (1 - ringProgress)}
                    strokeLinecap="round"
                  />
                </svg>
              ) : (
                <Activity className="h-3.5 w-3.5" />
              )}
              <span>
                {activeJobs.length > 0
                  ? `${activeJobs.length} active`
                  : failedCount > 0
                    ? `${failedCount} failed`
                    : STRINGS.nav.activity}
              </span>
              {actuallyRunning && (
                <span className="h-1.5 w-1.5 rounded-full bg-[var(--c-accent)] live-pulse-dot" />
              )}
            </button>
          </div>
        </header>

        <main
          className={cn(
            "flex-1",
            isReaderRoute
              ? "flex min-h-0 flex-col overflow-hidden p-0"
              : "overflow-y-auto px-4 pb-8 pt-5 md:px-8"
          )}
        >
          {children}
        </main>

        {/* Mobile Bottom Nav */}
        <nav
          className="flex md:hidden shrink-0 items-center justify-around border-t border-[var(--c-border)] bg-[var(--c-sidebar)] px-2 py-1.5"
          aria-label="Mobile navigation"
        >
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const isActive = item.match(location.pathname);
            return (
              <NavLink
                key={item.to}
                to={item.to}
                className={cn(
                  "flex flex-col items-center gap-0.5 rounded-xl px-3 py-1 text-[11px] font-medium transition-colors",
                  isActive ? "text-[var(--c-accent)]" : "text-[var(--c-ink-2)]"
                )}
              >
                <Icon className="h-4 w-4" />
                <span>{item.label}</span>
              </NavLink>
            );
          })}
        </nav>

        {/* Persistent Spotify-like Audiobook Player Bar */}
        <BookPlayerBar />
      </div>

      <ActivityDrawer open={activityOpen} onClose={() => setActivityOpen(false)} />
      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        onOpenActivity={() => setActivityOpen(true)}
      />
    </div>
  );
}
