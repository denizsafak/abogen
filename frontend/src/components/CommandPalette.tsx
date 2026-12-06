import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  BookOpen,
  Download,
  ListOrdered,
  Mic2,
  Moon,
  Plus,
  Search,
  Settings,
  Sliders,
  Trash2,
} from "lucide-react";
import { api } from "../api/client";
import { useTheme } from "../lib/theme";
import { Input, Modal } from "./ui";

export function CommandPalette({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const navigate = useNavigate();
  const { resolvedTheme, setTheme } = useTheme();
  const [query, setQuery] = useState("");

  useEffect(() => {
    if (!open) setQuery("");
  }, [open]);

  const actions = useMemo(
    () => [
      { id: "new", label: "New Conversion", icon: Plus, run: () => navigate("/") },
      { id: "queue", label: "Queue & History", icon: ListOrdered, run: () => navigate("/queue") },
      { id: "voices", label: "Voices & Formula Mixer", icon: Mic2, run: () => navigate("/voices") },
      { id: "overrides", label: "Pronunciation Overrides", icon: Sliders, run: () => navigate("/overrides") },
      { id: "books", label: "Find Books (Calibre OPDS)", icon: BookOpen, run: () => navigate("/books") },
      { id: "models", label: "Offline Models Manager", icon: Download, run: () => navigate("/models") },
      { id: "settings", label: "Settings & Integrations", icon: Settings, run: () => navigate("/settings") },
      {
        id: "theme",
        label: `Switch to ${resolvedTheme === "dark" ? "Light" : "Dark"} Theme`,
        icon: Moon,
        run: () => setTheme(resolvedTheme === "dark" ? "light" : "dark"),
      },
      {
        id: "clear",
        label: "Clear Finished Jobs",
        icon: Trash2,
        run: () => void api.clearFinishedJobs(),
      },
    ],
    [navigate, resolvedTheme, setTheme]
  );

  const filtered = actions.filter((a) =>
    a.label.toLowerCase().includes(query.trim().toLowerCase())
  );

  return (
    <Modal open={open} onClose={onClose} title="Command Palette" maxWidth="max-w-lg">
      <div className="space-y-3">
        <div className="relative">
          <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-[var(--text-muted)]" />
          <Input
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Jump to screen or run action..."
            className="pl-9"
            onKeyDown={(e) => {
              if (e.key === "Enter" && filtered[0]) {
                filtered[0].run();
                onClose();
              }
            }}
          />
        </div>
        <div className="max-h-72 overflow-y-auto divide-y divide-[var(--border)] rounded-lg border border-[var(--border)]">
          {filtered.map((item) => {
            const Icon = item.icon;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => {
                  item.run();
                  onClose();
                }}
                className="flex w-full items-center gap-2.5 px-3 py-2.5 text-left text-sm hover:bg-[var(--surface-elevated)] cursor-pointer"
              >
                <Icon className="h-4 w-4 text-[var(--text-muted)]" />
                <span>{item.label}</span>
              </button>
            );
          })}
          {filtered.length === 0 && (
            <div className="p-4 text-center text-xs text-[var(--text-muted)]">No matches</div>
          )}
        </div>
      </div>
    </Modal>
  );
}
