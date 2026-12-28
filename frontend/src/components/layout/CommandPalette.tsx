import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
} from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  BookOpen,
  Cpu,
  Headphones,
  Home,
  Library,
  Mic2,
  Moon,
  Plus,
  Search,
  Settings,
  SlidersHorizontal,
  Sun,
  Trash2,
} from "lucide-react";
import { api } from "../../api/client";
import { useLiveReaderLauncher } from "../../hooks/useLiveReaderLauncher";
import { STRINGS } from "../../i18n/strings";
import { useBookPlayerCore } from "../../lib/bookPlayer";
import {
  buildCommandGroups,
  flattenCommandGroups,
  type CommandActionInput,
  type CommandEntry,
} from "../../lib/commandSearch";
import { resolveProviderLanguage } from "../../lib/languageSystem";
import { invalidateActivity } from "../../lib/queryInvalidation";
import { useSettings } from "../../lib/settings";
import { useTheme } from "../../lib/theme";
import { useToast } from "../../lib/toast";
import { Badge, cn, Input, Modal, useDialog } from "../ui";

/**
 * Universal quick command launcher triggered via Ctrl+K / Cmd+K.
 * Searches across pages & actions, library books, settings, and narrator
 * voices using the combobox/listbox pattern with IME-safe Enter handling.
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
  const { success, error: toastError } = useToast();
  const { resolvedTheme, setTheme } = useTheme();
  const { loadBook } = useBookPlayerCore();
  const { launchPath } = useLiveReaderLauncher();
  const {
    values: settingValues,
    setValues: setSettings,
    schema,
    sections,
    schemaByKey,
  } = useSettings();

  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);
  const listRef = useRef<HTMLDivElement | null>(null);
  const listReactId = useId().replace(/[^a-zA-Z0-9_-]/g, "");
  const listId = `command-list-${listReactId}`;

  const { data: libraryBooksData } = useQuery({
    queryKey: ["library-books", "all"],
    queryFn: () => api.listLibraryBooks(),
    enabled: open,
    staleTime: 30_000,
  });

  const { data: providersData } = useQuery({
    queryKey: ["providers"],
    queryFn: api.getProviders,
    enabled: open,
    staleTime: 60_000,
  });

  const books = useMemo(() => libraryBooksData?.books ?? [], [libraryBooksData]);
  const providers = useMemo(() => providersData?.providers ?? [], [providersData]);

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

  const actions = useMemo<
    Array<CommandActionInput & { icon: typeof Home; run: () => void }>
  >(
    () => [
      { id: "home", label: STRINGS.nav.home, icon: Home, keywords: ["start", "overview"], run: () => navigate("/") },
      { id: "reader", label: STRINGS.nav.reader, icon: BookOpen, keywords: ["listen", "read live"], run: () => navigate("/reader") },
      { id: "new", label: STRINGS.nav.newAudiobook, icon: Plus, keywords: ["new", "create", "convert", "studio"], run: () => navigate("/new") },
      { id: "library", label: STRINGS.nav.library, icon: Library, keywords: ["books", "shelf", "folders"], run: () => navigate("/library") },
      { id: "voices", label: STRINGS.nav.voices, icon: Mic2, keywords: ["narrator", "clone", "design", "mixer"], run: () => navigate("/voices") },
      { id: "models", label: STRINGS.nav.models, icon: Cpu, keywords: ["engines", "api", "download", "spacy"], run: () => navigate("/models") },
      {
        id: "activity",
        label: "Open Activity",
        icon: Activity,
        keywords: ["queue", "jobs", "progress", "logs"],
        run: () => {
          if (onOpenActivity) onOpenActivity();
          else navigate("/activity");
        },
      },
      {
        id: "settings",
        label: STRINGS.nav.settings,
        icon: Settings,
        shortcut: "Ctrl+,",
        keywords: ["preferences", "config", "options"],
        run: () => navigate("/settings"),
      },
      {
        id: "theme",
        label: `Switch to ${resolvedTheme === "dark" ? "light" : "dark"} theme`,
        icon: resolvedTheme === "dark" ? Sun : Moon,
        keywords: ["dark", "light", "appearance", "color"],
        run: () => setTheme(resolvedTheme === "dark" ? "light" : "dark"),
      },
      {
        id: "clear",
        label: STRINGS.library.clearFinished,
        icon: Trash2,
        keywords: ["clean", "remove", "history"],
        run: () => {
          void clearFinished();
        },
      },
    ],
    [clearFinished, navigate, onOpenActivity, resolvedTheme, setTheme],
  );

  const actionById = useMemo(
    () => new Map(actions.map((action) => [action.id, action])),
    [actions],
  );

  const groups = useMemo(
    () =>
      open
        ? buildCommandGroups({
            query,
            actions,
            books,
            settings: schema,
            sections,
            providers,
          })
        : [],
    [open, query, actions, books, schema, sections, providers],
  );

  const flatItems = useMemo(() => flattenCommandGroups(groups), [groups]);

  const highlightedIndex =
    flatItems.length === 0 ? -1 : Math.min(Math.max(activeIndex, 0), flatItems.length - 1);
  const activeOptionId =
    highlightedIndex >= 0 ? `${listId}-option-${highlightedIndex}` : undefined;

  useEffect(() => {
    if (!activeOptionId || !listRef.current) return;
    const el = listRef.current.querySelector<HTMLElement>(`#${CSS.escape(activeOptionId)}`);
    el?.scrollIntoView({ block: "nearest" });
  }, [activeOptionId]);

  const runEntry = (entry: CommandEntry) => {
    if (entry.payload?.actionId) {
      actionById.get(entry.payload.actionId)?.run();
      onClose();
      return;
    }
    if (entry.payload?.book) {
      const book = entry.payload.book;
      if (book.kind === "audiobook") {
        const readable = Boolean(book.subtitle_path || book.has_subtitles);
        if (readable) {
          navigate(`/library/reader?path=${encodeURIComponent(book.path)}`);
        } else {
          const bookId = book.book_id || `fs:${book.path}`;
          loadBook({
            id: bookId,
            bookId,
            jobId: book.job_id ?? undefined,
            audioPath: book.path,
            readable: false,
            title: book.title || book.name,
            author: book.author,
            coverUrl: book.cover_url ?? null,
            audioUrl: `/api/library/folders/audio?path=${encodeURIComponent(book.path)}`,
          });
        }
      } else {
        void launchPath(book.path);
      }
      onClose();
      return;
    }
    if (entry.payload?.setting) {
      const { sectionId, label } = entry.payload.setting;
      navigate(
        `/settings/${encodeURIComponent(sectionId)}?q=${encodeURIComponent(label)}`,
      );
      onClose();
      return;
    }
    if (entry.payload?.voice) {
      const { providerId, modelId, voiceId, label, providerName } = entry.payload.voice;
      const nextProvider = providers.find((item) => item.id === providerId);
      const nextLanguage = resolveProviderLanguage(
        nextProvider,
        String(settingValues.language || "en-US"),
        schemaByKey.get("language")?.option_labels ?? {},
      );
      void setSettings(
        {
          tts_provider: providerId,
          tts_model: modelId,
          voice: voiceId,
          language: nextLanguage,
        },
        { notify: false },
      ).then((ok) => {
        if (ok) success(`Active narrator set to ${label} (${providerName}).`);
        else toastError("Failed to update narrator voice.");
      });
      onClose();
    }
  };

  const handleInputKeyDown = (event: ReactKeyboardEvent<HTMLInputElement>) => {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      if (flatItems.length > 0) {
        setActiveIndex((highlightedIndex + 1) % flatItems.length);
      }
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      if (flatItems.length > 0) {
        setActiveIndex((highlightedIndex - 1 + flatItems.length) % flatItems.length);
      }
    } else if (event.key === "Home") {
      event.preventDefault();
      if (flatItems.length > 0) setActiveIndex(0);
    } else if (event.key === "End") {
      event.preventDefault();
      if (flatItems.length > 0) setActiveIndex(flatItems.length - 1);
    } else if (event.key === "Enter") {
      event.preventDefault();
      if (event.nativeEvent.isComposing || event.keyCode === 229) {
        return;
      }
      const item = flatItems[highlightedIndex];
      if (item) runEntry(item);
    }
  };

  let runningIndex = 0;

  return (
    <Modal open={open} onClose={onClose} title="Quick Command" maxWidth="max-w-lg">
      <div className="space-y-3">
        <div className="relative">
          <Search
            className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-[var(--c-ink-3)]"
            aria-hidden="true"
          />
          <Input
            data-autofocus
            role="combobox"
            aria-label="Search pages, books, settings, or voices"
            aria-expanded={flatItems.length > 0}
            aria-controls={flatItems.length > 0 ? listId : undefined}
            aria-activedescendant={activeOptionId}
            aria-autocomplete="list"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Jump to a page, book, setting, or voice..."
            className="pl-9"
            onKeyDown={handleInputKeyDown}
          />
        </div>

        <div
          ref={listRef}
          className="max-h-80 overflow-y-auto rounded-md border border-[var(--c-border)]"
        >
          {flatItems.length > 0 ? (
            <div id={listId} role="listbox" aria-label="Commands" className="divide-y divide-[var(--c-border)]">
              {groups.map((group) => (
                <div key={group.id} role="group" aria-label={group.label}>
                  <div className="px-3 pb-1 pt-2 text-[10.5px] font-semibold text-[var(--c-ink-3)]">
                    {group.label}
                  </div>
                  {group.items.map((item) => {
                    const index = runningIndex++;
                    const active = index === highlightedIndex;
                    const Icon =
                      item.group === "pages" && item.payload?.actionId
                        ? (actionById.get(item.payload.actionId)?.icon ?? Home)
                        : item.group === "books"
                          ? (item.payload?.book?.kind === "audiobook" ? Headphones : BookOpen)
                          : item.group === "settings"
                            ? SlidersHorizontal
                            : Mic2;
                    return (
                      <div
                        key={item.id}
                        id={`${listId}-option-${index}`}
                        role="option"
                        aria-selected={active}
                        tabIndex={-1}
                        onMouseEnter={() => setActiveIndex(index)}
                        onMouseDown={(event) => event.preventDefault()}
                        onClick={() => runEntry(item)}
                        className={cn(
                          "flex w-full cursor-pointer items-center gap-2.5 px-3 py-2 text-left text-sm transition-colors",
                          active
                            ? "bg-[var(--c-hover)] text-[var(--c-ink)]"
                            : "text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)]",
                        )}
                      >
                        <Icon className="h-4 w-4 shrink-0 text-[var(--c-ink-3)]" aria-hidden="true" />
                        <div className="min-w-0 flex-1">
                          <div className="truncate text-[13px] font-medium text-[var(--c-ink)]">
                            {item.label}
                          </div>
                          {item.subtitle && (
                            <div className="truncate text-[11px] text-[var(--c-ink-3)]">
                              {item.subtitle}
                            </div>
                          )}
                        </div>
                        {item.badge && <Badge>{item.badge}</Badge>}
                        {item.shortcut && (
                          <kbd className="shrink-0 rounded-xs border border-[var(--c-border)] bg-[var(--c-surface)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--c-ink-3)]">
                            {item.shortcut}
                          </kbd>
                        )}
                      </div>
                    );
                  })}
                </div>
              ))}
            </div>
          ) : (
            <div role="status" className="p-4 text-center text-xs text-[var(--c-ink-3)]">
              No matching pages, books, settings, or voices.
            </div>
          )}
        </div>
      </div>
    </Modal>
  );
}
