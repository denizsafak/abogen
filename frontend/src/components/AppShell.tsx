import React, { useEffect, useState } from "react";
import { Link, NavLink, useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  BookOpen,
  Command,
  Cpu,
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
import { api } from "../api/client";
import { useTheme } from "../lib/theme";
import { AudioDock } from "./AudioDock";
import { CommandPalette } from "./CommandPalette";
import { Button, ModelPicker, StatusDot, cn } from "./ui";

const NAV_ITEMS = [
  { to: "/", label: "New", icon: Plus, end: true },
  { to: "/queue", label: "Queue", icon: ListOrdered, end: false },
  { to: "/models", label: "AI Models", icon: Sparkles, end: false },
  { to: "/voices", label: "Voices", icon: Mic2, end: false },
  { to: "/overrides", label: "Pronunciations", icon: Sliders, end: false },
  { to: "/books", label: "Books", icon: BookOpen, end: false },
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
  const activeCount = jobs.filter((j) =>
    ["pending", "running", "paused"].includes(j.state.status)
  ).length;
  const recentJobs = jobs.slice(0, 6);

  const providers = providersData?.providers ?? [];
  const activeProvider = providersData?.default_provider || providers[0]?.id || "kokoro";

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((prev) => !prev);
      } else if (e.key === "Escape") {
        setPaletteOpen(false);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const handleSelectDefaultProvider = async (providerId: string) => {
    const target = providers.find((p) => p.id === providerId);
    await api.setDefaultProvider(providerId, target?.default_voice || undefined);
    await queryClient.invalidateQueries({ queryKey: ["providers"] });
    await queryClient.invalidateQueries({ queryKey: ["settings"] });
  };

  const sidebarContent = (
    <div className="flex h-full flex-col">
      {/* Sidebar Header */}
      <div className="flex h-13 items-center justify-between px-3">
        {!collapsed && (
          <Link to="/" className="flex items-center gap-2 text-sm font-semibold tracking-tight">
            <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-[var(--accent)] text-xs font-bold text-[var(--accent-ink)]">
              a
            </span>
            <span>abogen</span>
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

      {/* Primary New Conversion CTA */}
      <div className="px-2.5 pb-2">
        <Link to="/" onClick={() => setMobileOpen(false)}>
          <button
            type="button"
            className={cn(
              "flex w-full items-center gap-2 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-xs font-medium hover:bg-[var(--surface-hover)] transition-colors cursor-pointer",
              collapsed && "justify-center px-0"
            )}
            title="New conversion"
          >
            <Plus className="h-4 w-4 shrink-0" />
            {!collapsed && <span>New conversion</span>}
          </button>
        </Link>
      </div>

      {/* Navigation + Recent Conversions */}
      <nav className="flex-1 overflow-y-auto px-2 py-1 space-y-4">
        <div className="space-y-0.5">
          {NAV_ITEMS.filter((i) => i.to !== "/").map((item) => {
            const Icon = item.icon;
            return (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.end}
                onClick={() => setMobileOpen(false)}
                className={({ isActive }) =>
                  cn(
                    "flex items-center justify-between rounded-xl px-2.5 py-2 text-[13px] font-medium transition-colors",
                    isActive
                      ? "bg-[var(--accent-soft)] text-[var(--text)]"
                      : "text-[var(--text-muted)] hover:bg-[var(--surface-elevated)] hover:text-[var(--text)]"
                  )
                }
                title={collapsed ? item.label : undefined}
              >
                <span className="flex items-center gap-2.5 min-w-0">
                  <Icon className="h-4 w-4 shrink-0" />
                  {!collapsed && <span className="truncate">{item.label}</span>}
                </span>
                {!collapsed && item.to === "/queue" && activeCount > 0 && (
                  <span className="rounded-full bg-[var(--accent)] px-1.5 py-0.2 text-[10px] font-semibold text-[var(--accent-ink)]">
                    {activeCount}
                  </span>
                )}
              </NavLink>
            );
          })}
        </div>

        {!collapsed && recentJobs.length > 0 && (
          <div className="space-y-1">
            <div className="px-2.5 text-[11px] font-medium text-[var(--text-muted)]">
              Recent
            </div>
            <div className="space-y-0.5">
              {recentJobs.map((job) => (
                <NavLink
                  key={job.id}
                  to={`/jobs/${encodeURIComponent(job.id)}`}
                  onClick={() => setMobileOpen(false)}
                  className={({ isActive }) =>
                    cn(
                      "flex items-center gap-2 rounded-xl px-2.5 py-1.5 text-xs transition-colors",
                      isActive
                        ? "bg-[var(--accent-soft)] text-[var(--text)] font-medium"
                        : "text-[var(--text-muted)] hover:bg-[var(--surface-elevated)] hover:text-[var(--text)]"
                    )
                  }
                >
                  <StatusDot status={job.state.status} />
                  <span className="truncate">{job.original_filename || "Untitled"}</span>
                </NavLink>
              ))}
            </div>
          </div>
        )}
      </nav>

      {/* Footer */}
      <div className="border-t border-[var(--border)] p-2 space-y-1">
        <NavLink
          to="/settings"
          onClick={() => setMobileOpen(false)}
          className={({ isActive }) =>
            cn(
              "flex items-center gap-2.5 rounded-xl px-2.5 py-2 text-[13px] font-medium transition-colors",
              isActive
                ? "bg-[var(--accent-soft)] text-[var(--text)]"
                : "text-[var(--text-muted)] hover:bg-[var(--surface-elevated)] hover:text-[var(--text)]"
            )
          }
          title={collapsed ? "Settings" : undefined}
        >
          <Settings className="h-4 w-4 shrink-0" />
          {!collapsed && <span>Settings</span>}
        </NavLink>

        <div className={cn("flex items-center gap-1 pt-0.5", collapsed && "flex-col")}>
          {!collapsed && (
            <div className="flex flex-1 items-center gap-1.5 rounded-xl px-2.5 py-1.5 text-[11px] text-[var(--text-muted)]">
              <span
                className={cn(
                  "h-1.5 w-1.5 rounded-full",
                  sseConnected ? "bg-emerald-500" : "bg-amber-500"
                )}
              />
              <Cpu className="h-3 w-3" />
              <span className="truncate">{caps?.gpu_available ? "GPU" : "CPU"}</span>
            </div>
          )}
          <Button
            size="sm"
            variant="ghost"
            onClick={() => setPaletteOpen(true)}
            title="Command Palette (Ctrl+K)"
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
    <div className="flex h-full overflow-hidden bg-[var(--bg)] text-[var(--text)]">
      {/* Desktop Sidebar */}
      <aside
        className={cn(
          "hidden md:flex shrink-0 flex-col border-r border-[var(--border)] bg-[var(--sidebar-bg)] transition-all duration-150",
          collapsed ? "w-14" : "w-60"
        )}
      >
        {sidebarContent}
      </aside>

      {/* Mobile Drawer */}
      {mobileOpen && (
        <div
          className="fixed inset-0 z-40 flex md:hidden bg-black/45"
          onClick={() => setMobileOpen(false)}
        >
          <aside
            className="h-full w-64 border-r border-[var(--border)] bg-[var(--sidebar-bg)]"
            onClick={(e) => e.stopPropagation()}
          >
            {sidebarContent}
          </aside>
        </div>
      )}

      {/* Main Content */}
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        <header className="flex h-13 shrink-0 items-center justify-between gap-3 px-4 md:px-6">
          <div className="flex items-center gap-2.5">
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
                providers={providers.map((p) => ({
                  id: p.id,
                  name: p.name,
                  description: p.description,
                  version: p.version,
                  source: p.source,
                  voiceCount: p.voices.length,
                }))}
                value={activeProvider}
                onChange={(id) => void handleSelectDefaultProvider(id)}
                onManageModels={() => navigate("/models")}
              />
            )}
          </div>

          <div className="flex items-center gap-2 text-xs text-[var(--text-muted)]">
            {activeCount > 0 && (
              <Link
                to="/queue"
                className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border)] bg-[var(--surface-elevated)] px-3 py-1 text-xs font-medium text-[var(--text)] hover:bg-[var(--surface-hover)]"
              >
                <span className="h-1.5 w-1.5 rounded-full bg-emerald-500 animate-pulse" />
                {activeCount} running
              </Link>
            )}
            <span className="hidden sm:inline text-[11px]">v{caps?.version ?? "—"}</span>
          </div>
        </header>

        <main className="flex-1 overflow-y-auto px-4 pb-8 pt-2 md:px-8">{children}</main>
        <AudioDock />
      </div>

      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} />
    </div>
  );
}
