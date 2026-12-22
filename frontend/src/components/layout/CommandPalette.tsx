import { useCallback, useEffect, useId, useMemo, useState, type KeyboardEvent as ReactKeyboardEvent } from "react";
import { useNavigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  BookOpen,
  Cpu,
  Home,
  Library,
  Mic2,
  Moon,
  Plus,
  Search,
  Settings,
  Sun,
  Trash2,
} from "lucide-react";
import { api } from "../../api/client";
import { STRINGS } from "../../i18n/strings";
import { invalidateActivity } from "../../lib/queryInvalidation";
import { useTheme } from "../../lib/theme";
import { cn, Input, Modal, useDialog } from "../ui";

/**
 * Quick command launcher modal triggered via Ctrl+K / Cmd+K. The search
 * field follows the combobox/listbox pattern: focus stays in the input,
 * arrow keys move the active option, and Enter runs it.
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
  const { confirm } = useDialog();
  const { resolvedTheme, setTheme } = useTheme();
  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);
  const listReactId = useId().replace(/[^a-zA-Z0-9_-]/g, "");
  const listId = `command-list-${listReactId}`;

  useEffect(() => {
    if (!open) {
      setQuery("");
      setActiveIndex(0);
    }
  }, [open]);

  useEffect(() => {
    setActiveIndex(0);
  }, [query]);

  const clearFinished = useCallback(async () => {
    await confirm({
      title: "Clear finished activity?",
      description:
        "Finished and failed activity entries and completed jobs will be removed. Active work is untouched.",
      confirmLabel: STRINGS.library.clearFinished,
      destructive: true,
      onConfirm: async () => {
        await Promise.allSettled([api.clearActivity(), api.clearFinishedJobs()]);
        await invalidateActivity(queryClient);
      },
    });
  }, [confirm, queryClient]);

  const actions = useMemo(
    () => [
      { id: "home", label: STRINGS.nav.home, icon: Home, run: () => navigate("/") },
      { id: "reader", label: STRINGS.nav.reader, icon: BookOpen, run: () => navigate("/reader") },
      { id: "new", label: STRINGS.nav.newAudiobook, icon: Plus, run: () => navigate("/new") },
      { id: "library", label: STRINGS.nav.library, icon: Library, run: () => navigate("/library") },
      { id: "voices", label: STRINGS.nav.voices, icon: Mic2, run: () => navigate("/voices") },
      { id: "models", label: STRINGS.nav.models, icon: Cpu, run: () => navigate("/models") },
      {
        id: "activity",
        label: "Open Activity",
        icon: Activity,
        run: () => {
          if (onOpenActivity) onOpenActivity();
          else navigate("/activity");
        },
      },
      { id: "settings", label: STRINGS.nav.settings, icon: Settings, run: () => navigate("/settings") },
      {
        id: "theme",
        label: `Switch to ${resolvedTheme === "dark" ? "light" : "dark"} theme`,
        icon: resolvedTheme === "dark" ? Sun : Moon,
        run: () => setTheme(resolvedTheme === "dark" ? "light" : "dark"),
      },
      {
        id: "clear",
        label: STRINGS.library.clearFinished,
        icon: Trash2,
        run: () => {
          void clearFinished();
        },
      },
    ],
    [clearFinished, navigate, onOpenActivity, resolvedTheme, setTheme]
  );

  const normalizedQuery = query.trim().toLowerCase();
  const filtered = actions.filter((action) =>
    action.label.toLowerCase().includes(normalizedQuery)
  );
  const highlightedIndex =
    filtered.length === 0 ? -1 : Math.min(Math.max(activeIndex, 0), filtered.length - 1);
  const activeOptionId =
    highlightedIndex >= 0 ? `${listId}-option-${highlightedIndex}` : undefined;

  const runItem = (item: { id: string; run: () => void }) => {
    item.run();
    onClose();
  };

  const handleInputKeyDown = (event: ReactKeyboardEvent<HTMLInputElement>) => {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      if (filtered.length > 0) {
        setActiveIndex((highlightedIndex + 1) % filtered.length);
      }
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      if (filtered.length > 0) {
        setActiveIndex((highlightedIndex - 1 + filtered.length) % filtered.length);
      }
    } else if (event.key === "Home") {
      event.preventDefault();
      if (filtered.length > 0) setActiveIndex(0);
    } else if (event.key === "End") {
      event.preventDefault();
      if (filtered.length > 0) setActiveIndex(filtered.length - 1);
    } else if (event.key === "Enter") {
      event.preventDefault();
      const item = filtered[highlightedIndex];
      if (item) runItem(item);
    }
  };

  return (
    <Modal open={open} onClose={onClose} title="Quick Command" maxWidth="max-w-lg">
      <div className="space-y-3">
        <div className="relative">
          <Search
            className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-[var(--c-ink-3)]"
            aria-hidden="true"
          />
          <Input
            autoFocus
            role="combobox"
            aria-label="Search commands"
            aria-expanded={filtered.length > 0}
            aria-controls={filtered.length > 0 ? listId : undefined}
            aria-activedescendant={activeOptionId}
            aria-autocomplete="list"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Jump to a screen or run an action..."
            className="pl-9"
            onKeyDown={handleInputKeyDown}
          />
        </div>
        <div className="max-h-72 overflow-y-auto rounded-md border border-[var(--c-border)]">
          {filtered.length > 0 ? (
            <div
              id={listId}
              role="listbox"
              aria-label="Commands"
              className="divide-y divide-[var(--c-border)]"
            >
              {filtered.map((item, index) => {
                const Icon = item.icon;
                const active = index === highlightedIndex;
                return (
                  <div
                    key={item.id}
                    id={`${listId}-option-${index}`}
                    role="option"
                    aria-selected={active}
                    tabIndex={-1}
                    onMouseEnter={() => setActiveIndex(index)}
                    onMouseDown={(event) => event.preventDefault()}
                    onClick={() => runItem(item)}
                    className={cn(
                      "flex w-full cursor-pointer items-center gap-2.5 px-3 py-2.5 text-left text-sm transition-colors",
                      active
                        ? "bg-[var(--c-hover)] text-[var(--c-ink)]"
                        : "text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)]",
                    )}
                  >
                    <Icon className="h-4 w-4 shrink-0 text-[var(--c-ink-2)]" aria-hidden="true" />
                    <span className="truncate">{item.label}</span>
                  </div>
                );
              })}
            </div>
          ) : (
            <div role="status" className="p-4 text-center text-xs text-[var(--c-ink-3)]">
              No matches
            </div>
          )}
        </div>
      </div>
    </Modal>
  );
}
