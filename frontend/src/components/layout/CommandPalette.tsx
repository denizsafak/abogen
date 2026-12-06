import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  BookOpen,
  ListOrdered,
  Mic2,
  Moon,
  Plus,
  Search,
  Settings,
  Sliders,
  Sparkles,
  Trash2,
} from "lucide-react";
import { api } from "../../api/client";
import { useTheme } from "../../lib/theme";
import { Input, Modal } from "../ui";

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
      { id: "new", label: "New Audiobook", icon: Plus, run: () => navigate("/") },
      { id: "queue", label: "Library & Queue", icon: ListOrdered, run: () => navigate("/queue") },
      { id: "models", label: "AI Models & API Providers", icon: Sparkles, run: () => navigate("/models") },
      { id: "voices", label: "Voices & Formula Mixer", icon: Mic2, run: () => navigate("/voices") },
      { id: "overrides", label: "Pronunciation Dictionary", icon: Sliders, run: () => navigate("/overrides") },
      { id: "books", label: "Calibre Books (OPDS)", icon: BookOpen, run: () => navigate("/books") },
      { id: "settings", label: "Settings & Search", icon: Settings, run: () => navigate("/settings") },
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
    <Modal open={open} onClose={onClose} title="Quick Command" maxWidth="max-w-lg">
      <div className="space-y-3">
        <div className="relative">
          <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-[var(--c-ink-3)]" />
          <Input
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Jump to a page or run an action..."
            className="pl-9"
            onKeyDown={(e) => {
              if (e.key === "Enter" && filtered[0]) {
                filtered[0].run();
                onClose();
              }
            }}
          />
        </div>
        <div className="max-h-72 overflow-y-auto divide-y divide-[var(--c-border)] rounded-xl border border-[var(--c-border)]">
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
                className="flex w-full items-center gap-2.5 px-3 py-2.5 text-left text-sm hover:bg-[var(--c-hover)] cursor-pointer"
              >
                <Icon className="h-4 w-4 text-[var(--c-ink-2)]" />
                <span>{item.label}</span>
              </button>
            );
          })}
          {filtered.length === 0 && (
            <div className="p-4 text-center text-xs text-[var(--c-ink-3)]">No matches</div>
          )}
        </div>
      </div>
    </Modal>
  );
}
