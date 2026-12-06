import React, { useEffect, useState } from "react";
import { NavLink } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  BookOpen,
  Command,
  Cpu,
  Download,
  ListOrdered,
  Menu,
  Mic2,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  Settings,
  Sliders,
  Sun,
  X,
} from "lucide-react";
import { api } from "../api/client";
import { useTheme } from "../lib/theme";
import { AudioDock } from "./AudioDock";
import { CommandPalette } from "./CommandPalette";
import { Badge, Button, cn } from "./ui";

const NAV_ITEMS = [
  { to: "/", label: "New Conversion", icon: Plus, end: true },
  { to: "/queue", label: "Queue & History", icon: ListOrdered, end: false },
  { to: "/voices", label: "Voices & Mixer", icon: Mic2, end: false },
  { to: "/overrides", label: "Pronunciations", icon: Sliders, end: false },
  { to: "/books", label: "Find Books", icon: BookOpen, end: false },
  { to: "/models", label: "Models", icon: Download, end: false },
  { to: "/settings", label: "Settings", icon: Settings, end: false },
];

export function AppShell({
  sseConnected,
  children,
}: {
  sseConnected: boolean;
  children: React.ReactNode;
}) {
  const { resolvedTheme, setTheme } = useTheme();
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);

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

  const activeCount = (jobsData?.jobs ?? []).filter((j) =>
    ["pending", "running", "paused"].includes(j.state.status)
  ).length;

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

  const sidebarContent = (
    <div className="flex h-full flex-col">
      <div className="flex h-14 items-center justify-between border-b border-[var(--border)] px-3">
        {!collapsed && (
          <div className="flex items-center gap-2">
            <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-[var(--accent)] text-xs font-bold text-white">
              A
            </span>
            <div className="leading-tight">
              <div className="text-sm font-semibold tracking-tight">abogen</div>
              <div className="text-[10px] text-[var(--text-muted)]">
                v{caps?.version ?? "—"}
              </div>
            </div>
          </div>
        )}
        <Button
          size="sm"
          variant="ghost"
          onClick={() => setCollapsed((c) => !c)}
          className="hidden md:inline-flex"
          title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
        >
          {collapsed ? <PanelLeftOpen className="h-4 w-4" /> : <PanelLeftClose className="h-4 w-4" />}
        </Button>
        <Button
          size="sm"
          variant="ghost"
          onClick={() => setMobileOpen(false)}
          className="md:hidden"
        >
          <X className="h-4 w-4" />
        </Button>
      </div>

      <nav className="flex-1 space-y-1 overflow-y-auto p-2">
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          return (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              onClick={() => setMobileOpen(false)}
              className={({ isActive }) =>
                cn(
                  "flex items-center justify-between rounded-lg px-2.5 py-2 text-sm font-medium transition-colors",
                  isActive
                    ? "bg-[var(--accent-soft)] text-[var(--accent)]"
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
                <Badge tone="accent">{activeCount}</Badge>
              )}
            </NavLink>
          );
        })}
      </nav>

      <div className="border-t border-[var(--border)] p-2.5 space-y-2">
        {!collapsed && (
          <div className="flex items-center justify-between rounded-lg bg-[var(--surface-elevated)] px-2.5 py-1.5 text-xs">
            <span className="flex items-center gap-1.5 text-[var(--text-muted)]">
              <Cpu className="h-3.5 w-3.5" />
              {caps?.gpu_available ? "GPU Ready" : "CPU Mode"}
            </span>
            <span className="flex items-center gap-1 text-[11px]">
              <span
                className={cn(
                  "h-2 w-2 rounded-full",
                  sseConnected ? "bg-emerald-500" : "bg-amber-500"
                )}
              />
              {sseConnected ? "Live" : "Reconnecting"}
            </span>
          </div>
        )}
        <div className="flex items-center gap-1">
          <Button
            size="sm"
            variant="ghost"
            className="flex-1 justify-start"
            onClick={() => setPaletteOpen(true)}
            title="Command Palette (Ctrl+K)"
          >
            <Command className="h-3.5 w-3.5" />
            {!collapsed && <span className="text-xs">Ctrl+K</span>}
          </Button>
          <Button
            size="sm"
            variant="ghost"
            onClick={() => setTheme(resolvedTheme === "dark" ? "light" : "dark")}
            title="Toggle theme"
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
          "hidden md:flex shrink-0 flex-col border-r border-[var(--border)] bg-[var(--surface)] transition-all duration-150",
          collapsed ? "w-14" : "w-60"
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
            className="h-full w-64 border-r border-[var(--border)] bg-[var(--surface)]"
            onClick={(e) => e.stopPropagation()}
          >
            {sidebarContent}
          </aside>
        </div>
      )}

      {/* Main Content */}
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        <header className="flex h-12 items-center justify-between border-b border-[var(--border)] bg-[var(--surface)] px-4 md:hidden">
          <Button size="sm" variant="ghost" onClick={() => setMobileOpen(true)}>
            <Menu className="h-4 w-4" />
          </Button>
          <span className="text-sm font-semibold">abogen</span>
          <Button size="sm" variant="ghost" onClick={() => setPaletteOpen(true)}>
            <Command className="h-4 w-4" />
          </Button>
        </header>

        <main className="flex-1 overflow-y-auto p-4 md:p-6">{children}</main>
        <AudioDock />
      </div>

      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} />
    </div>
  );
}
