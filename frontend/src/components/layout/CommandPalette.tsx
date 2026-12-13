import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  Library,
  Mic2,
  Moon,
  Plus,
  Search,
  Settings,
  Trash2,
} from "lucide-react";
import { api } from "../../api/client";
import { STRINGS } from "../../i18n/strings";
import { useTheme } from "../../lib/theme";
import { Input, Modal } from "../ui";

/**
 * Quick command launcher modal triggered via Ctrl+K / Cmd+K.
 */
export function CommandPalette({
  open,
  onClose,
  onOpenActivity,
}: {
  open: boolean;
  onClose: () => void;
  onOpenActivity?: () => void;
}) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { resolvedTheme, setTheme } = useTheme();
  const [query, setQuery] = useState("");

  useEffect(() => {
    if (!open) setQuery("");
  }, [open]);

  const actions = useMemo(
    () => [
      { id: "new", label: STRINGS.nav.newAudiobook, icon: Plus, run: () => navigate("/") },
      { id: "library", label: STRINGS.nav.library, icon: Library, run: () => navigate("/library") },
      { id: "voices", label: STRINGS.nav.voices, icon: Mic2, run: () => navigate("/voices") },
      { id: "settings", label: STRINGS.nav.settings, icon: Settings, run: () => navigate("/settings") },
      {
        id: "activity",
        label: "Open Activity & Queue Drawer",
        icon: Activity,
        run: () => onOpenActivity?.(),
      },
      {
        id: "theme",
        label: `Switch to ${resolvedTheme === "dark" ? "Light" : "Dark"} Theme`,
        icon: Moon,
        run: () => setTheme(resolvedTheme === "dark" ? "light" : "dark"),
      },
      {
        id: "clear",
        label: STRINGS.library.clearFinished,
        icon: Trash2,
        run: () => {
          void Promise.allSettled([
            api.clearActivity(),
            api.clearFinishedJobs(),
          ]).then(() =>
            Promise.all([
              queryClient.invalidateQueries({ queryKey: ["activity"] }),
              queryClient.invalidateQueries({ queryKey: ["activity-summary"] }),
              queryClient.invalidateQueries({ queryKey: ["jobs"] }),
            ]),
          );
        },
      },
    ],
    [navigate, onOpenActivity, queryClient, resolvedTheme, setTheme]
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
            placeholder="Jump to a screen or run an action..."
            className="pl-9"
            onKeyDown={(e) => {
              if (e.key === "Enter" && filtered[0]) {
                filtered[0].run();
                onClose();
              }
            }}
          />
        </div>
        <div className="max-h-72 overflow-y-auto divide-y divide-[var(--c-border)] rounded-md border border-[var(--c-border)]">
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
