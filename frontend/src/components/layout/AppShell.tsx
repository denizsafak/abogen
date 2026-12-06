import React, { useEffect, useState } from "react";
import { Link, NavLink, useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  BookOpen,
  Command,
  Cpu,
  Headphones,
  ListOrdered,
  Menu,
  Mic2,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  Settings,
  Sliders,
  Sparkles,
  Sun,
  X,
} from "lucide-react";
import { api } from "../../api/client";
import { useTheme } from "../../lib/theme";
import { AudioDock } from "../AudioDock";
import { ApiProviderModal } from "../models/ApiProviderModal";
import { ModelPicker } from "../models/ModelPicker";
import { Button, StatusDot, cn } from "../ui";
import { CommandPalette } from "./CommandPalette";

const NAV_ITEMS = [
  { to: "/queue", label: "Library & Queue", icon: ListOrdered },
  { to: "/voices", label: "Voices", icon: Mic2 },
  { to: "/models", label: "Models & APIs", icon: Sparkles },
  { to: "/overrides", label: "Pronunciations", icon: Sliders },
  { to: "/books", label: "Calibre Books", icon: BookOpen },
];

export function AppShell({
  sseConnected,
  children,
}: {
  sseConnected: boolean;
  children: React.ReactNode;
}) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { resolvedTheme, setTheme } = useTheme();
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [addApiOpen, setAddApiOpen] = useState(false);

  const { data: caps } = useQuery({
    queryKey: ["capabilities"],
    queryFn: api.getCapabilities,
    staleTime: 60_000,
  });

  const { data: providersData } = useQuery({
    queryKey: ["providers"],
    queryFn: api.getProviders,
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
  const runningJob = activeJobs.find((j) => j.state.status === "running") ?? activeJobs[0];
  const recentJobs = jobs.slice(0, 6);

  const providers = providersData?.providers ?? [];
  const activeProvider = providersData?.default_provider || providers[0]?.id || "kokoro";
  const activeModel = providersData?.default_model || undefined;
  const presets = providersData?.presets ?? [];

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

  const handleSelectDefaultModel = async (providerId: string, modelId: string) => {
    const target = providers.find((p) => p.id === providerId);
    await api.setDefaultProvider(
      providerId,
      target?.default_voice || undefined,
      modelId || undefined
    );
    await queryClient.invalidateQueries({ queryKey: ["providers"] });
    await queryClient.invalidateQueries({ queryKey: ["settings"] });
  };

  const sidebarContent = (
    <div className="flex h-full flex-col">
      {/* Brand & Sidebar Collapse */}
      <div className="flex h-13 items-center justify-between px-3">
        {!collapsed && (
          <Link to="/" className="flex items-center gap-2.5 text-sm font-semibold tracking-tight">
            <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-[var(--c-accent)] text-xs font-bold text-white shadow-sm">
              a
            </span>
            <span className="text-[15px] font-semibold text-[var(--c-ink)]">abogen</span>
          </Link>
        )}
        <Button
          size="sm"
          variant="ghost"
          onClick={() => setCollapsed((c) => !c)}
          className="hidden md:inline-flex rounded-lg px-2"
          title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
        >
          {collapsed ? <PanelLeftOpen className="h-4 w-4" /> : <PanelLeftClose className="h-4 w-4" />}
        </Button>
        <Button
          size="sm"
          variant="ghost"
          onClick={() => setMobileOpen(false)}
          className="md:hidden rounded-lg px-2"
        >
          <X className="h-4 w-4" />
        </Button>
      </div>

      {/* Primary New Audiobook CTA */}
      <div className="px-2.5 pb-2.5">
        <Link to="/" onClick={() => setMobileOpen(false)}>
          <button
            type="button"
            className={cn(
              "flex w-full items-center gap-2 rounded-xl border border-[var(--c-border-strong)] bg-[var(--c-elevated)]/70 px-3 py-2 text-[13px] font-medium text-[var(--c-ink)] hover:bg-[var(--c-active)] transition-colors cursor-pointer",
              collapsed && "justify-center px-0"
            )}
            title="New audiobook"
          >
            <Plus className="h-4 w-4 shrink-0 text-[var(--c-accent)]" />
            {!collapsed && <span>New Audiobook</span>}
          </button>
        </Link>
      </div>

      {/* Main Nav + Recent Books */}
      <nav className="flex-1 overflow-y-auto px-2 py-1 space-y-5">
        <div className="space-y-0.5">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            return (
              <NavLink
                key={item.to}
                to={item.to}
                onClick={() => setMobileOpen(false)}
                className={({ isActive }) =>
                  cn(
                    "flex items-center justify-between rounded-xl px-2.5 py-2 text-[13px] font-medium transition-colors",
                    isActive
                      ? "bg-[var(--c-active)] text-[var(--c-ink)]"
                      : "text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)]"
                  )
                }
                title={collapsed ? item.label : undefined}
              >
                <span className="flex items-center gap-2.5 min-w-0">
                  <Icon className="h-4 w-4 shrink-0" />
                  {!collapsed && <span className="truncate">{item.label}</span>}
                </span>
                {!collapsed && item.to === "/queue" && activeJobs.length > 0 && (
                  <span className="rounded-full bg-[var(--c-accent)] px-1.5 py-0.2 text-[10px] font-semibold text-white">
                    {activeJobs.length}
                  </span>
                )}
              </NavLink>
            );
          })}
        </div>

        {!collapsed && recentJobs.length > 0 && (
          <div className="space-y-1">
            <div className="px-2.5 text-[11px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
              Recent Books
            </div>
            <div className="space-y-0.5">
              {recentJobs.map((job) => {
                const isLive = ["running", "paused", "completed"].includes(job.state.status);
                const target = isLive
                  ? `/jobs/${encodeURIComponent(job.id)}/reader`
                  : `/jobs/${encodeURIComponent(job.id)}`;
                return (
                  <NavLink
                    key={job.id}
                    to={target}
                    onClick={() => setMobileOpen(false)}
                    className={({ isActive }) =>
                      cn(
                        "flex items-center justify-between gap-2 rounded-xl px-2.5 py-1.5 text-xs transition-colors",
                        isActive
                          ? "bg-[var(--c-active)] text-[var(--c-ink)] font-medium"
                          : "text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)]"
                      )
                    }
                  >
                    <span className="flex min-w-0 items-center gap-2">
                      <StatusDot status={job.state.status} />
                      <span className="truncate">{job.original_filename || "Untitled"}</span>
                    </span>
                    {job.state.status === "running" && (
                      <span className="shrink-0 font-mono text-[10px] text-[var(--c-accent)]">
                        {Math.round(job.state.progress * 100)}%
                      </span>
                    )}
                  </NavLink>
                );
              })}
            </div>
          </div>
        )}
      </nav>

      {/* Footer */}
      <div className="border-t border-[var(--c-border)] p-2 space-y-1">
        <NavLink
          to="/settings"
          onClick={() => setMobileOpen(false)}
          className={({ isActive }) =>
            cn(
              "flex items-center justify-between rounded-xl px-2.5 py-2 text-[13px] font-medium transition-colors",
              isActive
                ? "bg-[var(--c-active)] text-[var(--c-ink)]"
                : "text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)]"
            )
          }
          title={collapsed ? "Settings (Ctrl+,)" : undefined}
        >
          <span className="flex items-center gap-2.5">
            <Settings className="h-4 w-4 shrink-0" />
            {!collapsed && <span>Settings</span>}
          </span>
          {!collapsed && (
            <kbd className="rounded border border-[var(--c-border)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--c-ink-3)]">
              Ctrl+,
            </kbd>
          )}
        </NavLink>

        <div className={cn("flex items-center gap-1 pt-0.5", collapsed && "flex-col")}>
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
              <span className="truncate">{caps?.gpu_available ? "GPU Ready" : "CPU Mode"}</span>
            </div>
          )}
          <Button
            size="sm"
            variant="ghost"
            onClick={() => setPaletteOpen(true)}
            title="Quick Command Search (Ctrl+K)"
            className="rounded-lg px-2"
          >
            <Command className="h-3.5 w-3.5" />
          </Button>
          <Button
            size="sm"
            variant="ghost"
            onClick={() => setTheme(resolvedTheme === "dark" ? "light" : "dark")}
            title="Switch light/dark theme"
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
      {/* Desktop Sidebar (Lighter panel than content canvas) */}
      <aside
        className={cn(
          "hidden md:flex shrink-0 flex-col border-r border-[var(--c-border)] bg-[var(--c-sidebar)] transition-all duration-150",
          collapsed ? "w-14" : "w-62"
        )}
      >
        {sidebarContent}
      </aside>

      {/* Mobile Drawer */}
      {mobileOpen && (
        <div
          className="fixed inset-0 z-40 flex md:hidden bg-black/50"
          onClick={() => setMobileOpen(false)}
        >
          <aside
            className="h-full w-64 border-r border-[var(--c-border)] bg-[var(--c-sidebar)]"
            onClick={(e) => e.stopPropagation()}
          >
            {sidebarContent}
          </aside>
        </div>
      )}

      {/* Main Content (Darker area in dark mode) */}
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden bg-[var(--c-canvas)]">
        <header className="flex h-13 shrink-0 items-center justify-between gap-3 border-b border-[var(--c-border)]/70 px-4 md:px-6">
          <div className="flex min-w-0 items-center gap-2.5">
            <Button
              size="sm"
              variant="ghost"
              onClick={() => setMobileOpen(true)}
              className="md:hidden rounded-lg px-2"
            >
              <Menu className="h-4 w-4" />
            </Button>
            {providers.length > 0 && (
              <ModelPicker
                compact
                providers={providers}
                providerId={activeProvider}
                modelId={activeModel}
                onChange={(pid, mid) => void handleSelectDefaultModel(pid, mid)}
                onAddProvider={() => setAddApiOpen(true)}
                onManageModels={() => navigate("/models")}
                onReloadProviders={async () => {
                  await api.reloadProviders();
                  await queryClient.invalidateQueries({ queryKey: ["providers"] });
                }}
              />
            )}
          </div>

          <div className="flex items-center gap-2 text-xs text-[var(--c-ink-2)]">
            {runningJob && (
              <Link
                to={`/jobs/${encodeURIComponent(runningJob.id)}/reader`}
                className="inline-flex items-center gap-1.5 rounded-full border border-[var(--c-accent)]/40 bg-[var(--c-accent-soft)] px-3 py-1 text-xs font-medium text-[var(--c-accent)] hover:brightness-110 transition-all"
                title="Open Live Reader & Listen while processing"
              >
                <Headphones className="h-3.5 w-3.5" />
                <span className="hidden sm:inline">Listen Live</span>
                <span className="font-mono text-[11px]">
                  {Math.round(runningJob.state.progress * 100)}%
                </span>
              </Link>
            )}
            <Link
              to="/settings"
              title="Settings (Ctrl+,)"
              className="inline-flex h-8 w-8 items-center justify-center rounded-full border border-[var(--c-border)] bg-[var(--c-surface)] text-[var(--c-ink-2)] hover:bg-[var(--c-elevated)] hover:text-[var(--c-ink)] transition-colors"
            >
              <Settings className="h-3.5 w-3.5" />
            </Link>
            <span className="hidden md:inline text-[11px] text-[var(--c-ink-3)]">
              v{caps?.version ?? "-"}
            </span>
          </div>
        </header>

        <main className="flex-1 overflow-y-auto px-4 pb-10 pt-4 md:px-8">{children}</main>
        <AudioDock />
      </div>

      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} />

      <ApiProviderModal
        open={addApiOpen}
        onClose={() => setAddApiOpen(false)}
        presets={presets}
        onSaved={(pid, mid) => {
          if (pid) {
            void handleSelectDefaultModel(pid, mid || "");
          }
        }}
      />
    </div>
  );
}
