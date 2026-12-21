import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import {
  AlertCircle,
  ArrowDown,
  ArrowUp,
  Copy,
  Download,
  GripVertical,
  Loader2,
  Pencil,
  Play,
  Plus,
  Search,
  Square,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { api } from "../../api/client";
import type { VoiceCatalogItem } from "../../api/types";
import {
  adoptStoredOrder,
  moveBlockToIndex,
  moveSelectionInOrder,
  selectionOnClick,
  stepInList,
} from "../../lib/listSelection";
import { MOTION, prefersReducedMotion } from "../../lib/motion";
import { usePresence } from "../../hooks/usePresence";
import { invalidateVoices } from "../../lib/queryInvalidation";
import { useSettings } from "../../lib/settings";
import { useToast } from "../../lib/toast";
import { useVoicePreview } from "../../lib/voicePreviewPlayer";
import { presentVoicePreviewFailure } from "../../lib/voicePreviewErrors";
import {
  ActionMenu,
  Alert,
  Button,
  Checkbox,
  Input,
  ListRow,
  Modal,
  ModalFooter,
  DragCountPill,
  SelectionPill,
  Slider,
  cn,
  useDialog,
  type ActionMenuItem,
} from "../ui";
import { useModelSetup } from "../models/ModelSetupProvider";
import {
  GlobalNarratorSettingsButton,
  GlobalNarratorSettingsModal,
} from "./GlobalNarratorSettingsModal";
import { confirmCpuFallback, extractGpuFallback } from "./gpuFallback";
import { GenderIcon, LanguageFlagIcon } from "./VoiceIcons";
import {
  buildKokoroFormula,
  kokoroMixLanguageWarning,
  type KokoroProfileEntry,
} from "./voiceUtils";

const MIX_NAME_RE = /^[\w\- ]+$/;

/** Drag activation distance (px) before a grip press becomes a drag. */
const MIX_DRAG_THRESHOLD_PX = 5;
/** Edge distance (px) from the mixes scroller where auto-scroll kicks in. */
const MIX_DRAG_SCROLL_EDGE_PX = 56;
/** Max auto-scroll speed (px per frame) while dragging near an edge. */
const MIX_DRAG_SCROLL_MAX_PX = 18;

/** Pointer-drag session for saved-mix reordering (mirrors the chapters drag). */
interface MixDragSession {
  pointerId: number;
  startX: number;
  startY: number;
  lastClientY: number;
  /** Mix names being dragged, in display order. */
  block: string[];
  active: boolean;
  cancelled: boolean;
  /** Insertion index in display order, or null before first move. */
  dropIndex: number | null;
}

function triggerBlobDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.style.display = "none";
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/**
 * One mix being edited in this session. Saved mixes get a draft lazily on
 * first edit; brand-new mixes are drafts from creation. `touched` marks
 * real edits, so a pristine auto-created mix can close without prompting.
 */
interface MixDraft {
  name: string;
  weights: Record<string, number>;
  touched: boolean;
}

function weightsFromEntry(entry: KokoroProfileEntry): Record<string, number> {
  const weights: Record<string, number> = {};
  for (const [vid, w] of entry.voices ?? []) {
    if (vid && Number(w) > 0) weights[vid] = Number(w);
  }
  return weights;
}

function pairsFromWeights(weights: Record<string, number>): [string, number][] {
  return Object.entries(weights)
    .filter(([, w]) => w > 0)
    .sort((a, b) => b[1] - a[1]);
}

/** Names contained in an import payload (wrapper, flat map, or single mix). */
function importedNames(data: Record<string, unknown>): string[] {
  if (data && typeof data === "object" && "abogen_voice_profiles" in data) {
    const inner = data.abogen_voice_profiles;
    if (inner && typeof inner === "object" && !Array.isArray(inner)) {
      return Object.keys(inner as Record<string, unknown>);
    }
    return [];
  }
  if ("voices" in data && ("name" in data || "language" in data || "provider" in data)) {
    return [String(data.name || "Imported Mix").trim()];
  }
  return Object.keys(data);
}

export interface KokoroVoiceMixerModalProps {
  open: boolean;
  onClose: () => void;
  kokoroVoices: VoiceCatalogItem[];
  profiles: Record<string, KokoroProfileEntry>;
  initialProfileName?: string | null;
  sampleText?: string;
  onUseProfile?: (profileName: string) => void;
}

/**
 * Kokoro Voice Mixer, mirroring the desktop mixer's state model: every
 * mix keeps its own unsaved edits while you switch between mixes; dirty
 * rows are tinted with a "*" prefix and a per-row Save button; renaming,
 * duplicating, deleting, clearing, importing over existing mixes, and
 * closing with unsaved changes all go through the shared dialog system.
 * A brand-new mix appears in the list immediately as an unsaved item and
 * disappears again if discarded. Opening the mixer starts no TTS engine:
 * audio preview runs only when the user presses Preview.
 */
export function KokoroVoiceMixerModal({
  open,
  onClose,
  kokoroVoices,
  profiles,
  initialProfileName,
  sampleText = "Hello! This is a sample of my custom narrator voice mix.",
  onUseProfile,
}: KokoroVoiceMixerModalProps) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const { openEngineSetup } = useModelSetup();
  const { values: settingValues } = useSettings();
  const appLanguage = String(settingValues.language || "en-US");
  const appSpeed = typeof settingValues.speed === "number" ? settingValues.speed : 1.0;
  const { success, error: toastError, toasts } = useToast();
  const hasToast = toasts.some((t) => !t.closing);
  const { confirm, alert, prompt } = useDialog();
  const {
    playingKey,
    loadingKey,
    error: previewError,
    structuredError,
    errorId,
    togglePreview,
    consumeError,
    retryWithCpuFallback,
  } = useVoicePreview();
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [narratorSettingsOpen, setNarratorSettingsOpen] = useState(false);

  const kokoroProfiles = useMemo(() => {
    const entries: Record<string, KokoroProfileEntry> = {};
    for (const [name, entry] of Object.entries(profiles)) {
      if ((entry.provider || "kokoro").toLowerCase() === "kokoro") {
        entries[name] = entry;
      }
    }
    return entries;
  }, [profiles]);

  // Stored (insertion) order for selection fallbacks and backend
  // identity; the DISPLAY order below is one unified natural-name
  // sort across saved and unsaved mixes alike.
  const savedNames = useMemo(() => Object.keys(kokoroProfiles), [kokoroProfiles]);
  const profilesRef = useRef(kokoroProfiles);
  profilesRef.current = kokoroProfiles;
  // The order seeded at open; reconcile adopts newer stored orders
  // only while the session order still equals this seed.
  const seededOrderRef = useRef<string[]>(Object.keys(kokoroProfiles));

  const [drafts, setDrafts] = useState<Record<string, MixDraft>>({});
  const [newNames, setNewNames] = useState<string[]>([]);
  // The pristine mix seeded automatically on open when nothing is
  // saved yet. It does not count as unsaved work until the user edits
  // or renames it; explicitly created mixes always count.
  const [seededNewName, setSeededNewName] = useState<string | null>(null);
  const [pendingScrollMix, setPendingScrollMix] = useState<string | null>(null);
  // Voice to centre in the voice list on open (first enabled voice of
  // the mix being opened, e.g. via Edit on the Voices page).
  const [pendingVoiceCenter, setPendingVoiceCenter] = useState<string | null>(null);
  // Display order by creation ("added order"): seeded from the stored
  // order on open, appended to on create/duplicate/import, and never
  // reordered by saving, editing, or renaming - so rows never jump.
  const [orderedNames, setOrderedNames] = useState<string[]>([]);
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [voiceFilter, setVoiceFilter] = useState("");
  // Multi-selection of saved mixes for bulk actions (shared pill +
  // logic). It can diverge from `selectedKey` (the mix being edited)
  // via Shift/Ctrl clicks, but plain "open this mix" transitions go
  // through selectMixForEditing below so the edited row always carries
  // the active fill.
  const [selectedMixNames, setSelectedMixNames] = useState<string[]>([]);
  // The mix whose three-dot action menu is open (one at a time); the
  // row keeps its dots button visible while its menu is open.
  const [openMixMenu, setOpenMixMenu] = useState<string | null>(null);
  const [mixAnchorName, setMixAnchorName] = useState<string | null>(null);
  const [mixFocusName, setMixFocusName] = useState<string | null>(null);
  const mixListRef = useRef<HTMLDivElement | null>(null);
  const mixLongPressTimerRef = useRef<number | null>(null);
  // Set when a long-press fires: the click that follows the press must
  // not collapse the multi-selection the long-press just built.
  const suppressNextMixClickRef = useRef(false);
  const [mixDropLineTop, setMixDropLineTop] = useState<number | null>(null);
  const [draggedMixNames, setDraggedMixNames] = useState<string[]>([]);
  const [mixDragCount, setMixDragCount] = useState<{ x: number; y: number; count: number } | null>(null);
  const mixDragRef = useRef<MixDragSession | null>(null);
  const mixDragFrameRef = useRef<number | null>(null);
  const [savingKey, setSavingKey] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);
  const [importError, setImportError] = useState<string | null>(null);

  // Open one mix for editing as the single selection: editor, active
  // fill, and bulk-selection anchor all point at the same row.
  const selectMixForEditing = (name: string) => {
    setSelectedKey(name);
    setSelectedMixNames([name]);
    setMixAnchorName(name);
  };

  const isNewKey = (key: string) => newNames.includes(key);
  const allNames = useMemo(
    () => [...savedNames, ...newNames.filter((n) => !savedNames.includes(n))],
    [savedNames, newNames]
  );
  // The rendered order: creation sequence (orderedNames), with any
  // mix not yet tracked appended after it in stored/creation order.
  const displayNames = useMemo(() => {
    const valid = new Set(allNames);
    const ordered = orderedNames.filter((n) => valid.has(n));
    const missing = allNames.filter((n) => !ordered.includes(n));
    return [...ordered, ...missing];
  }, [orderedNames, allNames]);

  const snapshotDraft = (key: string): MixDraft => {
    const entry = profilesRef.current[key];
    if (entry) {
      return {
        name: key,
        weights: weightsFromEntry(entry),
        touched: false,
      };
    }
    return { name: key, weights: {}, touched: false };
  };

  const uniqueNewName = (existing: string[]): string => {
    const taken = new Set(existing);
    if (!taken.has("New Mix")) return "New Mix";
    let n = 2;
    while (taken.has(`New Mix ${n}`)) n += 1;
    return `New Mix ${n}`;
  };

  // One failed preview produces at most one toast/fallback prompt across the
  // app; the first surface to claim the ticket presents it.
  useEffect(() => {
    if (!open) return;
    if (!previewError && !structuredError) return;
    if (!consumeError(errorId)) return;
    void presentVoicePreviewFailure(previewError, structuredError, {
      toastError,
      openEngineSetup,
      openModels: () => navigate("/models"),
      confirm,
      retryWithCpuFallback,
      extractGpuFallback,
      confirmCpuFallback,
      plainTitle: "Could not preview this mix",
    });
  }, [
    open,
    previewError,
    structuredError,
    errorId,
    consumeError,
    toastError,
    navigate,
    openEngineSetup,
    confirm,
    retryWithCpuFallback,
  ]);

  // Fresh session state on every open: select the requested (or first)
  // saved mix, or seed one pristine unsaved mix when nothing is saved.
  useEffect(() => {
    if (!open) {
      setImportError(null);
      setNarratorSettingsOpen(false);
      return;
    }
    setDrafts({});
    setVoiceFilter("");
    setSelectedMixNames([]);
    setOpenMixMenu(null);
    setMixAnchorName(null);
    const saved = Object.keys(profilesRef.current);
    const firstEnabledVoiceOf = (weights: Record<string, number>): string | null =>
      kokoroVoices.find((v) => (weights[v.id] ?? 0) > 0)?.id ??
      Object.keys(weights).find((id) => weights[id] > 0) ??
      null;
    if (initialProfileName && profilesRef.current[initialProfileName]) {
      setNewNames([]);
      setSeededNewName(null);
      setOrderedNames([...saved]);
      seededOrderRef.current = [...saved];
      selectMixForEditing(initialProfileName);
      setPendingScrollMix(initialProfileName);
      setPendingVoiceCenter(
        firstEnabledVoiceOf(weightsFromEntry(profilesRef.current[initialProfileName]))
      );
    } else if (saved.length > 0) {
      setNewNames([]);
      setSeededNewName(null);
      setOrderedNames([...saved]);
      seededOrderRef.current = [...saved];
      selectMixForEditing(saved[0]);
      setPendingVoiceCenter(
        firstEnabledVoiceOf(weightsFromEntry(profilesRef.current[saved[0]]))
      );
    } else {
      const name = uniqueNewName(saved);
      setNewNames([name]);
      setSeededNewName(name);
      setOrderedNames([name]);
      seededOrderRef.current = [name];
      setDrafts({ [name]: { name, weights: {}, touched: false } });
      selectMixForEditing(name);
      setPendingVoiceCenter(null);
    }
    // Runs once per open transition; profiles are read via the ref.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, initialProfileName]);

  const currentDraft: MixDraft | null = useMemo(() => {
    if (!selectedKey) return null;
    return drafts[selectedKey] ?? snapshotDraft(selectedKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedKey, drafts]);

  const weights = currentDraft?.weights ?? {};
  const activePairs = useMemo(() => pairsFromWeights(weights), [weights]);
  const totalWeight = useMemo(
    () => activePairs.reduce((acc, [, w]) => acc + w, 0),
    [activePairs]
  );
  const formula = useMemo(() => buildKokoroFormula(activePairs), [activePairs]);
  const languageWarning = useMemo(
    () => kokoroMixLanguageWarning(activePairs, appLanguage),
    [activePairs, appLanguage],
  );

  const filteredVoices = useMemo(() => {
    const q = voiceFilter.trim().toLowerCase();
    const list = q
      ? kokoroVoices.filter((v) =>
          [v.display_name, v.id, v.language_label, v.gender]
            .join(" ")
            .toLowerCase()
            .includes(q)
        )
      : kokoroVoices;
    // Catalog order, exactly as the desktop mixer receives it from
    // `get_voices("kokoro")`: grouped by language (af_*, am_*, bf_*, ...)
    // and stable - toggling a voice never moves its row. Filtering
    // preserves this order.
    return list;
  }, [kokoroVoices, voiceFilter]);

  // Keep the mix selection valid as mixes are added/removed/renamed.
  useEffect(() => {
    setSelectedMixNames((prev) => {
      const next = prev.filter((n) => displayNames.includes(n));
      return next.length === prev.length ? prev : next;
    });
  }, [displayNames]);

  // Adopt a freshly persisted stored order (e.g. after a drag reorder
  // + reopen race) unless the user reordered this session.
  useEffect(() => {
    const stored = Object.keys(kokoroProfiles);
    setOrderedNames((prev) => adoptStoredOrder(prev, seededOrderRef.current, stored));
    seededOrderRef.current = stored;
  }, [kokoroProfiles]);

  // The keyboard focus ring follows the mix being edited.
  useEffect(() => {
    if (selectedKey) setMixFocusName(selectedKey);
  }, [selectedKey]);

  /**
   * Enabled-voice navigation pills: counts of enabled voices currently
   * scrolled out of view above/below the voice list viewport. The list
   * is long (54 voices) and stays in catalog order, so enabled voices
   * are often off-screen; the pills jump straight to the nearest one.
   */
  const voiceListRef = useRef<HTMLDivElement | null>(null);
  const [enabledNav, setEnabledNav] = useState({ above: 0, below: 0 });
  // Pill presence: keep each pill mounted through its exit animation
  // (the *-out duration matches MOTION.fast) instead of snapping off.
  const abovePill = usePresence(enabledNav.above > 0, MOTION.fast);
  const belowPill = usePresence(enabledNav.below > 0, MOTION.fast);

  const enabledRenderedVoices = useMemo(
    () => filteredVoices.filter((v) => (weights[v.id] ?? 0) > 0),
    [filteredVoices, weights]
  );

  const rowContentBox = useCallback((container: HTMLElement, row: HTMLElement) => {
    const cRect = container.getBoundingClientRect();
    const rRect = row.getBoundingClientRect();
    const top = rRect.top - cRect.top + container.scrollTop;
    return { top, bottom: top + rRect.height };
  }, []);

  const measureEnabledNav = useCallback(() => {
    const container = voiceListRef.current;
    if (!container) return;
    const viewTop = container.scrollTop;
    const viewBottom = viewTop + container.clientHeight;
    let above = 0;
    let below = 0;
    for (const voice of enabledRenderedVoices) {
      const row = container.querySelector<HTMLElement>(`[data-voice-id="${voice.id}"]`);
      if (!row) continue;
      const { top, bottom } = rowContentBox(container, row);
      if (bottom <= viewTop + 4) above += 1;
      else if (top >= viewBottom - 4) below += 1;
    }
    setEnabledNav((prev) =>
      prev.above === above && prev.below === below ? prev : { above, below }
    );
  }, [enabledRenderedVoices, rowContentBox]);

  useEffect(() => {
    measureEnabledNav();
  }, [measureEnabledNav]);

  /** Centre a voice row in the list viewport (clamped to the scroll range). */
  const centerRowInList = useCallback(
    (container: HTMLElement, row: HTMLElement) => {
      const { top, bottom } = rowContentBox(container, row);
      const rowHeight = bottom - top;
      const maxScroll = Math.max(0, container.scrollHeight - container.clientHeight);
      const centered = top - Math.max(0, (container.clientHeight - rowHeight) / 2);
      container.scrollTo({
        top: Math.min(maxScroll, Math.max(0, centered)),
        behavior: prefersReducedMotion() ? "auto" : "smooth",
      });
    },
    [rowContentBox]
  );

  const scrollToEnabled = (direction: "above" | "below") => {
    const container = voiceListRef.current;
    if (!container) return;
    const viewTop = container.scrollTop;
    const viewBottom = viewTop + container.clientHeight;
    const entries: { row: HTMLElement; top: number; bottom: number }[] = [];
    for (const voice of enabledRenderedVoices) {
      const row = container.querySelector<HTMLElement>(`[data-voice-id="${voice.id}"]`);
      if (row) entries.push({ row, ...rowContentBox(container, row) });
    }
    const target =
      direction === "below"
        ? entries.find((b) => b.top >= viewBottom - 4)
        : [...entries].reverse().find((b) => b.bottom <= viewTop + 4);
    if (!target) return;
    centerRowInList(container, target.row);
  };

  // On open, centre the first enabled voice of the opened mix in the
  // voice list (e.g. when coming from Edit on the Voices page). Wait
  // out the modal entrance animation first so the measurement uses
  // settled layout instead of mid-animation rects.
  useEffect(() => {
    if (!pendingVoiceCenter) return;
    const timer = window.setTimeout(() => {
      const container = voiceListRef.current;
      const row = container?.querySelector<HTMLElement>(
        `[data-voice-id="${pendingVoiceCenter}"]`
      );
      if (!container || !row) return;
      centerRowInList(container, row);
      setPendingVoiceCenter(null);
    }, 260);
    return () => window.clearTimeout(timer);
  }, [pendingVoiceCenter, filteredVoices, centerRowInList]);

  /**
   * Every mix that is not saved yet: edited saved mixes and all new
   * mixes, except the untouched mix seeded automatically on open.
   * These drive the footer warning, the close confirmation, and the
   * Save (n) & Use Mix count.
   */
  const unsavedKeys = useMemo(() => {
    const unsaved: string[] = [];
    for (const name of savedNames) if (drafts[name]) unsaved.push(name);
    for (const name of newNames) {
      if (name === seededNewName && !drafts[name]?.touched) continue;
      unsaved.push(name);
    }
    return unsaved;
  }, [savedNames, newNames, drafts, seededNewName]);

  /** How many mixes Save & Use will write: all unsaved, plus the selected mix when it still needs its first save. */
  const saveAndUseCount =
    unsavedKeys.length +
    (selectedKey &&
    !unsavedKeys.includes(selectedKey) &&
    (isNewKey(selectedKey) || Boolean(drafts[selectedKey]))
      ? 1
      : 0);

  const updateCurrentDraft = (mutate: (draft: MixDraft) => MixDraft) => {
    if (!selectedKey) return;
    setDrafts((prev) => {
      const base = prev[selectedKey] ?? snapshotDraft(selectedKey);
      const next = mutate({ ...base, weights: { ...base.weights } });
      return { ...prev, [selectedKey]: { ...next, touched: true } };
    });
  };

  const setVoiceWeight = (voiceId: string, nextWeight: number) => {
    updateCurrentDraft((draft) => {
      const weights = { ...draft.weights };
      if (nextWeight <= 0) delete weights[voiceId];
      else weights[voiceId] = Math.min(1, Math.max(0.01, Math.round(nextWeight * 100) / 100));
      return { ...draft, weights };
    });
  };

  /** Saved-mix row click: plain click opens that mix for editing (and
   *  selects only it); Shift/Ctrl/Cmd build a bulk selection without
   *  switching the editor - the shared list-selection rules. Clicks on
   *  row action buttons keep their own behaviour. */
  const handleMixRowClick = (event: React.MouseEvent, name: string) => {
    if (suppressNextMixClickRef.current) {
      suppressNextMixClickRef.current = false;
      return;
    }
    const target = event.target as HTMLElement;
    if (target.closest("input, button, select, textarea")) return;
    if (event.shiftKey || event.ctrlKey || event.metaKey) {
      const result = selectionOnClick(displayNames, selectedMixNames, mixAnchorName, name, event);
      setSelectedMixNames(result.selected);
      if (result.anchor !== null) setMixAnchorName(result.anchor);
      setMixFocusName(name);
      return;
    }
    setSelectedKey(name);
    setSelectedMixNames([name]);
    setMixAnchorName(name);
  };

  /** Touch long-press (or mouse hold) toggles the mix in the bulk
   *  selection without switching the editor. */
  const handleMixPressStart = (name: string) => {
    if (mixLongPressTimerRef.current !== null) return;
    mixLongPressTimerRef.current = window.setTimeout(() => {
      mixLongPressTimerRef.current = null;
      suppressNextMixClickRef.current = true;
      setSelectedMixNames((prev) =>
        prev.includes(name)
          ? prev.filter((n) => n !== name)
          : displayNames.filter((n) => [...prev, name].includes(n)),
      );
      setMixAnchorName(name);
      setMixFocusName(name);
    }, 450);
  };

  const handleMixPressEnd = () => {
    if (mixLongPressTimerRef.current !== null) {
      window.clearTimeout(mixLongPressTimerRef.current);
      mixLongPressTimerRef.current = null;
    }
  };

  const handleMixListKeyDown = (event: React.KeyboardEvent) => {
    if (displayNames.length === 0) return;
    const current =
      mixFocusName && displayNames.includes(mixFocusName)
        ? mixFocusName
        : (selectedKey ?? displayNames[0]);
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "a") {
      event.preventDefault();
      setSelectedMixNames([...displayNames]);
      return;
    }
    if (event.altKey && (event.key === "ArrowDown" || event.key === "ArrowUp")) {
      event.preventDefault();
      const targets = selectedMixNames.includes(current)
        ? displayNames.filter((n) => selectedMixNames.includes(n))
        : [current];
      const next = moveSelectionInOrder(
        displayNames,
        targets,
        event.key === "ArrowDown" ? 1 : -1,
      );
      if (!next.every((n, i) => n === displayNames[i])) {
        setOrderedNames(next);
        persistMixOrder(next);
      }
      return;
    }
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const next = stepInList(displayNames, current, event.key === "ArrowDown" ? 1 : -1);
      if (!next) return;
      setMixFocusName(next);
      if (event.shiftKey) {
        const result = selectionOnClick(displayNames, selectedMixNames, mixAnchorName, next, { shiftKey: true });
        setSelectedMixNames(result.selected);
      } else {
        setSelectedKey(next);
        setSelectedMixNames([next]);
        setMixAnchorName(next);
      }
      mixListRef.current
        ?.querySelector<HTMLElement>(`[data-mix-name="${CSS.escape(next)}"]`)
        ?.focus();
      return;
    }
    if (event.key === "Escape") {
      setSelectedMixNames(selectedKey ? [selectedKey] : []);
    }
  };

  /**
   * Persist the saved-mix list order into voice_profiles.json itself
   * (key order IS the list order - no numbering). Unsaved new mixes
   * are session-only and excluded; they take their stored position
   * once saved via the normal save path.
   */
  const persistMixOrder = (orderNames: string[]) => {
    const savedOrder = orderNames.filter((n) => !isNewKey(n));
    void api
      .reorderVoiceProfiles(savedOrder)
      .then((res) => publishProfiles(res.profiles as Record<string, unknown>))
      .catch((err) =>
        toastError(err instanceof Error ? err.message : "Could not save mix order."),
      );
  };

  // ---- Drag to reorder saved mixes (pointer events on the grip only) ----

  const mixRowElements = (): HTMLElement[] =>
    mixListRef.current
      ? Array.from(mixListRef.current.querySelectorAll<HTMLElement>("[data-mix-name]"))
      : [];

  const mixInsertionIndexForClientY = (clientY: number): number => {
    const rows = mixRowElements();
    for (let i = 0; i < rows.length; i++) {
      const rect = rows[i].getBoundingClientRect();
      if (clientY < rect.top + rect.height / 2) return i;
    }
    return rows.length;
  };

  const mixDropLineTopForInsert = (insertIndex: number): number | null => {
    const rows = mixRowElements();
    if (rows.length === 0) return null;
    const before = rows[insertIndex];
    if (before) return before.offsetTop;
    const last = rows[rows.length - 1];
    return last.offsetTop + last.offsetHeight;
  };

  const updateMixDropIndicator = (clientY: number) => {
    const drag = mixDragRef.current;
    if (!drag || drag.cancelled) return;
    drag.dropIndex = mixInsertionIndexForClientY(clientY);
    setMixDropLineTop(mixDropLineTopForInsert(drag.dropIndex));
  };

  const stopMixAutoScroll = () => {
    if (mixDragFrameRef.current !== null) {
      cancelAnimationFrame(mixDragFrameRef.current);
      mixDragFrameRef.current = null;
    }
  };

  /** rAF loop: edge auto-scroll while dragging, then refresh drop line. */
  const runMixAutoScrollLoop = () => {
    const drag = mixDragRef.current;
    if (!drag || !drag.active || drag.cancelled) {
      mixDragFrameRef.current = null;
      return;
    }
    const list = mixListRef.current;
    if (list && list.scrollHeight > list.clientHeight + 4) {
      const rect = list.getBoundingClientRect();
      const y = drag.lastClientY;
      let dy = 0;
      if (y < rect.top + MIX_DRAG_SCROLL_EDGE_PX) {
        dy = -Math.max(2, Math.round(MIX_DRAG_SCROLL_MAX_PX * (1 - (y - rect.top) / MIX_DRAG_SCROLL_EDGE_PX)));
      } else if (y > rect.bottom - MIX_DRAG_SCROLL_EDGE_PX) {
        dy = Math.max(2, Math.round(MIX_DRAG_SCROLL_MAX_PX * (1 - (rect.bottom - y) / MIX_DRAG_SCROLL_EDGE_PX)));
      }
      if (dy !== 0) list.scrollBy(0, dy);
    }
    updateMixDropIndicator(drag.lastClientY);
    mixDragFrameRef.current = requestAnimationFrame(runMixAutoScrollLoop);
  };

  const endMixDrag = (commit: boolean) => {
    const drag = mixDragRef.current;
    stopMixAutoScroll();
    mixDragRef.current = null;
    setMixDropLineTop(null);
    setDraggedMixNames([]);
    setMixDragCount(null);
    if (!drag || drag.cancelled || !commit || !drag.active || drag.dropIndex === null) {
      return;
    }
    const next = moveBlockToIndex(displayNames, drag.block, drag.dropIndex);
    if (next.every((n, i) => n === displayNames[i])) return;
    setOrderedNames(next);
    persistMixOrder(next);
  };

  const handleMixGripPointerDown = (
    event: React.PointerEvent<HTMLButtonElement>,
    name: string,
  ) => {
    if (event.button !== undefined && event.button !== 0) return;
    // Selection follows the same rules as a row click (minus editor switch
    // on modifier clicks), mirroring the chapters grip.
    if (event.shiftKey || event.ctrlKey || event.metaKey) {
      const result = selectionOnClick(displayNames, selectedMixNames, mixAnchorName, name, event);
      setSelectedMixNames(result.selected);
      if (result.anchor !== null) setMixAnchorName(result.anchor);
      setMixFocusName(name);
    } else if (!selectedMixNames.includes(name)) {
      setSelectedMixNames([name]);
      setMixAnchorName(name);
      setMixFocusName(name);
      setSelectedKey(name);
    } else {
      setMixFocusName(name);
    }
    const block = displayNames.filter(
      (n) => n === name || selectedMixNames.includes(n),
    );
    startMixDragSession(event, selectedMixNames.includes(name) ? block : [name]);
  };

  /** Begin a mix drag session for `block` (row grips and the pill grip). */
  const startMixDragSession = (
    event: React.PointerEvent<HTMLButtonElement>,
    block: string[],
  ) => {
    mixDragRef.current = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      lastClientY: event.clientY,
      block,
      active: false,
      cancelled: false,
      dropIndex: null,
    };
    try {
      event.currentTarget.setPointerCapture?.(event.pointerId);
    } catch {
      // Synthetic or already-released pointers: grip handlers still track.
    }
  };

  const handleMixGripPointerMove = (event: React.PointerEvent<HTMLButtonElement>) => {
    const drag = mixDragRef.current;
    if (!drag || drag.pointerId !== event.pointerId || drag.cancelled) return;
    drag.lastClientY = event.clientY;
    if (!drag.active) {
      const dist = Math.hypot(event.clientX - drag.startX, event.clientY - drag.startY);
      if (dist < MIX_DRAG_THRESHOLD_PX) return;
      drag.active = true;
      setDraggedMixNames(drag.block);
      runMixAutoScrollLoop();
    }
    setMixDragCount({ x: event.clientX, y: event.clientY, count: drag.block.length });
    updateMixDropIndicator(event.clientY);
  };

  const handleMixGripPointerUp = (event: React.PointerEvent<HTMLButtonElement>) => {
    const drag = mixDragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    if (drag.active) suppressNextMixClickRef.current = true;
    endMixDrag(true);
  };

  const handleMixGripPointerCancel = () => {
    endMixDrag(false);
  };

  // Escape cancels an in-progress mix drag (capture phase on window, so it
  // runs before the pill's and the Modal's Escape handlers).
  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      const drag = mixDragRef.current;
      if (event.key === "Escape" && drag && drag.active) {
        event.preventDefault();
        event.stopPropagation();
        drag.cancelled = true;
        suppressNextMixClickRef.current = true;
        setMixDropLineTop(null);
        setDraggedMixNames([]);
        setMixDragCount(null);
        stopMixAutoScroll();
        mixDragRef.current = null;
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => {
      window.removeEventListener("keydown", onKey, true);
      stopMixAutoScroll();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const handleExportSelectedMixes = async () => {
    const names = displayNames.filter(
      (n) => selectedMixNames.includes(n) && !isNewKey(n),
    );
    if (names.length === 0) {
      toastError("Save at least one selected mix before exporting.");
      return;
    }
    await downloadMixes(
      names,
      `Exported ${names.length} voice ${names.length === 1 ? "mix" : "mixes"}.`,
    );
  };

  /** Delete/discard every selected mix after one shared confirmation. */
  const handleDeleteSelectedMixes = async () => {
    const names = displayNames.filter((n) => selectedMixNames.includes(n));
    if (names.length === 0) return;
    const saved = names.filter((n) => !isNewKey(n));
    const unsaved = names.filter((n) => isNewKey(n));
    const parts: string[] = [];
    if (saved.length > 0) {
      parts.push(`${saved.length} saved ${saved.length === 1 ? "mix will" : "mixes will"} be permanently deleted`);
    }
    if (unsaved.length > 0) {
      parts.push(`${unsaved.length} unsaved ${unsaved.length === 1 ? "mix will" : "mixes will"} be discarded`);
    }
    const ok = await confirm({
      title: `Delete ${names.length} ${names.length === 1 ? "mix" : "mixes"}?`,
      description: `${parts.join(" and ")}. This cannot be undone.`,
      confirmLabel: "Delete mixes",
      destructive: true,
    });
    if (!ok) return;
    try {
      for (const key of saved) {
        const res = await api.deleteVoiceProfile(key);
        publishProfiles(res.profiles as Record<string, unknown>);
        setDrafts((prev) => {
          const next = { ...prev };
          delete next[key];
          return next;
        });
      }
      if (unsaved.length > 0) {
        setDrafts((prev) => {
          const next = { ...prev };
          for (const key of unsaved) delete next[key];
          return next;
        });
        setNewNames((prev) => prev.filter((n) => !unsaved.includes(n)));
        if (seededNewName && unsaved.includes(seededNewName)) setSeededNewName(null);
      }
      setOrderedNames((prev) => prev.filter((n) => !names.includes(n)));
      setSelectedMixNames([]);
      setMixAnchorName(null);
      if (selectedKey && names.includes(selectedKey)) {
        const remaining = displayNames.filter((n) => !names.includes(n));
        if (remaining.length > 0) {
          selectMixForEditing(remaining[0]);
        } else {
          const name = uniqueNewName([]);
          setNewNames([name]);
          setSeededNewName(name);
          setOrderedNames([name]);
          setDrafts({
            [name]: { name, weights: {}, touched: false },
          });
          selectMixForEditing(name);
        }
      }
      success(`Deleted ${names.length} ${names.length === 1 ? "mix" : "mixes"}.`);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Could not delete mixes.");
    }
  };

  const handleReset = async () => {
    if (activePairs.length === 0) return;
    const ok = await confirm({
      title: "Reset all voices?",
      description: "Every voice weight in this mix returns to zero. Nothing is saved yet: cancelling the mixer restores the saved version.",
      confirmLabel: "Reset all",
      destructive: true,
    });
    if (!ok) return;
    updateCurrentDraft((draft) => ({ ...draft, weights: {} }));
  };

  const validateMixName = (raw: string, excludeKey: string | null): string | null => {
    const name = raw.trim();
    if (!name) return "Enter a name for this voice mix.";
    if (!MIX_NAME_RE.test(name)) {
      return "Mix names can use letters, numbers, spaces, hyphens, and underscores.";
    }
    if (name !== excludeKey && allNames.includes(name)) {
      return `A voice mix named "${name}" already exists.`;
    }
    return null;
  };

  const publishProfiles = (nextProfiles: Record<string, unknown> | undefined) => {
    if (nextProfiles) {
      queryClient.setQueryData(["voice-profiles"], { profiles: nextProfiles });
    }
    void invalidateVoices(queryClient);
  };

  /**
   * Save one mix (selected or not). Returns its saved name, or null.
   * With `silent`, per-mix notifications are suppressed so batch saves
   * (Save & Use) report once at the end instead.
   */
  const saveMix = async (
    key: string,
    options?: { silent?: boolean; alsoSaving?: string[] }
  ): Promise<string | null> => {
    const draft = key === selectedKey && currentDraft ? currentDraft : (drafts[key] ?? snapshotDraft(key));
    // The mix's own current name is never a duplicate of itself, whether
    // it is already saved or still an unsaved list item.
    const nameProblem = validateMixName(draft.name, key);
    if (nameProblem) {
      if (!options?.silent) toastError(nameProblem);
      return null;
    }
    const pairs = pairsFromWeights(draft.weights);
    if (pairs.length === 0) {
      if (!options?.silent) toastError("Select at least one voice with a weight above zero.");
      return null;
    }
    // New mixes are stored at their creation-order position among
    // saved mixes, so saving (even out of order) never moves rows.
    let position: number | undefined;
    if (isNewKey(key)) {
      const futureSaved = new Set([...savedNames, ...(options?.alsoSaving ?? []), key]);
      const seq = orderedNames.filter((n) => futureSaved.has(n));
      const idx = seq.indexOf(key);
      position = idx >= 0 ? idx : undefined;
    }
    setSavingKey(key);
    try {
      const res = await api.saveVoiceProfile({
        name: draft.name.trim(),
        provider: "kokoro",
        voices: pairs,
        ...(position !== undefined ? { position } : {}),
      });
      publishProfiles(res.profiles as Record<string, unknown>);
      setDrafts((prev) => {
        const next = { ...prev };
        delete next[key];
        return next;
      });
      if (isNewKey(key)) {
        setNewNames((prev) => prev.filter((n) => n !== key));
      }
      selectMixForEditing(draft.name.trim());
      if (key === seededNewName) setSeededNewName(null);
      if (!options?.silent) success(`Saved voice mix "${draft.name.trim()}".`);
      return draft.name.trim();
    } catch (err) {
      if (!options?.silent) {
        toastError(err instanceof Error ? err.message : "Could not save voice mix.");
      }
      return null;
    } finally {
      setSavingKey(null);
    }
  };

  const removeNewMix = (key: string) => {
    setDrafts((prev) => {
      const next = { ...prev };
      delete next[key];
      return next;
    });
    setNewNames((prev) => prev.filter((n) => n !== key));
    setOrderedNames((prev) => prev.filter((n) => n !== key));
    if (key === selectedKey) {
      const fallback =
        savedNames[0] ?? newNames.find((n) => n !== key) ?? null;
      if (fallback) {
        selectMixForEditing(fallback);
      } else {
        const name = uniqueNewName(savedNames);
        setNewNames([name]);
        setOrderedNames((prev) => [...prev, name]);
        setSeededNewName(name);
        setDrafts({ [name]: { name, weights: {}, touched: false } });
        selectMixForEditing(name);
      }
    }
  };

  const selectAfterRemoval = (removed: string): string | null => {
    const remainingSaved = savedNames.filter((n) => n !== removed);
    if (remainingSaved.length > 0) return remainingSaved[0];
    const remainingNew = newNames.filter((n) => n !== removed);
    return remainingNew[0] ?? null;
  };

  const handleDelete = async (key: string) => {
    if (isNewKey(key)) {
      const ok = await confirm({
        title: `Discard unsaved mix "${key}"?`,
        description: "This mix was never saved and will be removed from the list.",
        confirmLabel: "Discard mix",
        destructive: true,
      });
      if (ok) removeNewMix(key);
      return;
    }
    const hasDraft = Boolean(drafts[key]);
    const ok = await confirm({
      title: `Delete mix "${key}"?`,
      description: hasDraft
        ? "The saved mix will be deleted and its unsaved edits discarded. This cannot be undone."
        : "The saved mix will be permanently deleted. This cannot be undone.",
      confirmLabel: "Delete mix",
      destructive: true,
    });
    if (!ok) return;
    try {
      const res = await api.deleteVoiceProfile(key);
      publishProfiles(res.profiles as Record<string, unknown>);
      setDrafts((prev) => {
        const next = { ...prev };
        delete next[key];
        return next;
      });
      success(`Deleted mix "${key}".`);
      setOrderedNames((prev) => prev.filter((n) => n !== key));
      if (key === selectedKey) {
        const fallback = selectAfterRemoval(key);
        if (fallback) selectMixForEditing(fallback);
        else {
          const name = uniqueNewName(savedNames.filter((n) => n !== key));
          setNewNames([name]);
          setOrderedNames((prev) => [...prev, name]);
          setSeededNewName(name);
          setDrafts({ [name]: { name, weights: {}, touched: false } });
          selectMixForEditing(name);
        }
      }
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Could not delete mix.");
    }
  };

  /**
   * Discard one row's unsaved work from its dirty-state X button:
   * edits on a saved mix revert to the saved version (the draft is
   * dropped, so the editor falls back to the stored entry), while a
   * never-saved mix is removed entirely (with the usual confirmation).
   */
  const handleDiscardDraft = async (key: string) => {
    if (isNewKey(key)) {
      await handleDelete(key);
      return;
    }
    setDrafts((prev) => {
      const next = { ...prev };
      delete next[key];
      return next;
    });
  };

  const handleDuplicate = async (key: string) => {
    if (isNewKey(key) || drafts[key]) {
      await alert({
        title: "Unsaved changes",
        description: "Please save the mix before duplicating it.",
        confirmLabel: "OK",
      });
      return;
    }
    const base = `${key}_duplicate`;
    let copyName = base;
    let counter = 1;
    while (allNames.includes(copyName)) {
      counter += 1;
      copyName = `${base}${counter - 1}`;
    }
    try {
      const srcIndex = savedNames.indexOf(key);
      const res = await api.duplicateVoiceProfile(
        key,
        copyName,
        srcIndex >= 0 ? srcIndex + 1 : undefined
      );
      publishProfiles(res.profiles as Record<string, unknown>);
      // The copy sits directly under the original in the list.
      setOrderedNames((prev) => {
        const copy = [...prev];
        const at = copy.indexOf(key);
        if (at >= 0) copy.splice(at + 1, 0, copyName);
        else copy.push(copyName);
        return copy;
      });
      success(`Duplicated "${key}" as "${copyName}".`);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Could not duplicate mix.");
    }
  };

  const handleRename = async (key: string) => {
    if (!isNewKey(key) && drafts[key]) {
      await alert({
        title: "Unsaved changes",
        description: "Please save the mix before renaming it. Use the Save button on its row first.",
        confirmLabel: "OK",
      });
      return;
    }
    const renamed = await prompt({
      title: "Rename voice mix",
      description: `Current name: ${key}`,
      inputLabel: "Mix name",
      inputInitialValue: key,
      confirmLabel: "Rename",
      validateInput: (value) => validateMixName(value, key),
    });
    if (renamed === null) return;
    const name = renamed.trim();
    if (name === key) return;

    if (isNewKey(key)) {
      // Renaming makes the mix explicitly the user's, so it counts as
      // unsaved work from now on even if it was the seeded mix.
      if (key === seededNewName) setSeededNewName(null);
      setNewNames((prev) => prev.map((n) => (n === key ? name : n)));
      setOrderedNames((prev) => prev.map((n) => (n === key ? name : n)));
      setDrafts((prev) => {
        const draft = prev[key];
        if (!draft) return prev;
        const next = { ...prev };
        delete next[key];
        next[name] = { ...draft, name };
        return next;
      });
      if (key === selectedKey) setSelectedKey(name);
      // Keep selection/anchor membership under the new name.
      setSelectedMixNames((prev) => prev.map((n) => (n === key ? name : n)));
      setMixAnchorName((prev) => (prev === key ? name : prev));
      return;
    }

    const entry = kokoroProfiles[key];
    if (!entry) return;
    try {
      const res = await api.saveVoiceProfile({
        name,
        original_name: key,
        provider: "kokoro",
        voices: pairsFromWeights(weightsFromEntry(entry)),
      });
      publishProfiles(res.profiles as Record<string, unknown>);
      setOrderedNames((prev) => prev.map((n) => (n === key ? name : n)));
      if (key === selectedKey) setSelectedKey(name);
      // Keep selection/anchor membership under the new name.
      setSelectedMixNames((prev) => prev.map((n) => (n === key ? name : n)));
      setMixAnchorName((prev) => (prev === key ? name : prev));
      success(`Renamed mix "${key}" to "${name}".`);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Could not rename mix.");
    }
  };

  const handleNewMix = async () => {
    const suggestion = uniqueNewName(allNames);
    const name = await prompt({
      title: "New voice mix",
      description: "Name the mix, then adjust its voices. It appears in the list right away as unsaved.",
      inputLabel: "Mix name",
      inputInitialValue: suggestion,
      confirmLabel: "Create mix",
      validateInput: (value) => validateMixName(value, null),
    });
    if (name === null) return;
    const trimmed = name.trim();
    setNewNames((prev) => [...prev, trimmed]);
    setOrderedNames((prev) => [...prev, trimmed]);
    setDrafts((prev) => ({
      ...prev,
      [trimmed]: { name: trimmed, weights: {}, touched: false },
    }));
    selectMixForEditing(trimmed);
    setPendingScrollMix(trimmed);
  };

  // Bring a newly created mix into view once its row has committed:
  // on desktop it may sit below the saved-list viewport, on mobile
  // below the modal body's fold.
  useEffect(() => {
    if (!pendingScrollMix) return;
    const row = document.querySelector(`[data-mix-name="${pendingScrollMix}"]`);
    if (!row) return;
    row.scrollIntoView({
      block: "center",
      behavior: prefersReducedMotion() ? "auto" : "smooth",
    });
    setPendingScrollMix(null);
  }, [pendingScrollMix, allNames]);

  const runImport = async (parsed: Record<string, unknown>, replaceExisting: boolean) => {
    setImportError(null);
    const res = await api.importVoiceProfiles(parsed, replaceExisting);
    publishProfiles(res.profiles as Record<string, unknown>);

    if (res.conflicts && res.conflicts.length > 0 && !replaceExisting) {
      // Lost a race with the pre-check: confirm the overwrite now.
      const ok = await confirm({
        title: "Overwrite existing mixes?",
        description: `${res.conflicts.join(", ")} already exist. Replace them with the imported versions?`,
        confirmLabel: "Overwrite",
        destructive: true,
      });
      if (ok) return runImport(parsed, true);
      setImportError(null);
      return;
    }

    if (!res.imported || res.imported.length === 0) {
      const msg = res.errors?.[0] || "No voice mixes were imported.";
      setImportError(msg);
      toastError(msg);
      return;
    }

    // Imported mixes replace any local drafts for the same names.
    setDrafts((prev) => {
      const next = { ...prev };
      for (const name of res.imported) delete next[name];
      return next;
    });
    setNewNames((prev) => prev.filter((n) => !res.imported.includes(n)));
    setOrderedNames((prev) => [
      ...prev,
      ...res.imported.filter((n) => !prev.includes(n)),
    ]);
    const firstImported =
      res.imported.find((n) => n in kokoroProfiles || savedNames.includes(n)) ?? res.imported[0];
    if (firstImported) selectMixForEditing(firstImported);
    success(
      `Imported ${res.imported.length} voice ${res.imported.length === 1 ? "mix" : "mixes"}: ${res.imported.join(", ")}.`
    );
  };

  const handleImportFile = async (file: File) => {
    setImportError(null);
    let parsed: unknown;
    try {
      const text = await file.text();
      parsed = JSON.parse(text);
    } catch {
      const msg = "That file is not valid JSON. Choose a .json file exported from Abogen.";
      setImportError(msg);
      toastError(msg);
      return;
    }
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      const msg = "Invalid voice mix file format. Expected a JSON object of voice mixes.";
      setImportError(msg);
      toastError(msg);
      return;
    }
    const data = parsed as Record<string, unknown>;
    const conflicts = importedNames(data).filter((n) => savedNames.includes(n));
    try {
      if (conflicts.length > 0) {
        const ok = await confirm({
          title: "Overwrite existing mixes?",
          description: `${conflicts.join(", ")} already exist. Importing will replace ${conflicts.length === 1 ? "it" : "them"} with the imported version${conflicts.length === 1 ? "" : "s"}.`,
          confirmLabel: "Overwrite and import",
          destructive: true,
        });
        if (!ok) return;
        await runImport(data, true);
      } else {
        await runImport(data, false);
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Could not import voice mixes.";
      setImportError(msg);
      toastError(msg);
    }
  };

  const downloadMixes = async (names: string[], label: string) => {
    setExporting(true);
    try {
      const blob = await api.exportVoiceProfilesBlob(names);
      const filename =
        names.length === 1
          ? `${names[0].replace(/[^\w\-]+/g, "_")}.json`
          : "abogen-voice-mixes.json";
      triggerBlobDownload(blob, filename);
      success(label);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to export voice mixes.");
    } finally {
      setExporting(false);
    }
  };

  /** Export one mix from its row; unsaved mixes are saved first. */
  const handleExportOne = async (key: string) => {
    let savedName = key;
    if (isNewKey(key) || (key === selectedKey && drafts[key]) || drafts[key]) {
      const saved = await saveMix(key);
      if (!saved) return;
      savedName = saved;
    }
    await downloadMixes([savedName], `Exported "${savedName}".`);
  };

  const handleExportAll = async () => {
    const invalid = savedNames.find((n) => pairsFromWeights(weightsFromEntry(kokoroProfiles[n])).length === 0);
    if (invalid) {
      toastError(`Mix "${invalid}" has no voices selected. Fix or delete it before exporting.`);
      return;
    }
    if (savedNames.length === 0) {
      toastError("Save at least one voice mix before exporting.");
      return;
    }
    await downloadMixes(savedNames, `Exported ${savedNames.length} voice ${savedNames.length === 1 ? "mix" : "mixes"}.`);
  };

  /** Close only after dealing with unsaved work (desktop-mixer parity). */
  const requestClose = async () => {
    const lost = unsavedKeys;
    if (lost.length === 0) {
      setDrafts({});
      setNewNames([]);
      setSeededNewName(null);
      onClose();
      return;
    }
    const ok = await confirm({
      title: "Discard unsaved mixes?",
      description: `${lost.length === 1 ? `"${lost[0]} is` : `${lost.length} mixes (${lost.map((n) => `"${n}"`).join(", ")}) are`} not saved yet and will be lost. Save ${lost.length === 1 ? "it" : "them"} first if you want to keep ${lost.length === 1 ? "it" : "them"}.`,
      confirmLabel: "Discard changes",
      destructive: true,
    });
    if (!ok) return;
    setDrafts({});
    setNewNames([]);
    setSeededNewName(null);
    onClose();
  };

  /**
   * Save every unsaved mix (not just the selected one), then use the
   * selected mix. The button label shows the count: "Save (n) & Use Mix".
   */
  const handleSaveAndUse = async () => {
    if (!selectedKey || !currentDraft) return;
    const targetName = selectedKey;
    const needsOwnSave =
      !unsavedKeys.includes(targetName) &&
      (isNewKey(targetName) || Boolean(drafts[targetName]));
    const toSave = [...new Set([...(needsOwnSave ? [targetName] : []), ...unsavedKeys])];
    const failures: string[] = [];
    for (const key of toSave) {
      const saved = await saveMix(key, { silent: true, alsoSaving: toSave });
      if (!saved) failures.push(key);
    }
    if (failures.length > 0) {
      toastError(
        `Could not save: ${failures.join(", ")}. Fix those mixes and try again.`
      );
      return;
    }
    if (toSave.length > 0) {
      success(
        `Saved ${toSave.length} voice ${toSave.length === 1 ? "mix" : "mixes"}: ${toSave.join(", ")}.`
      );
    }
    setDrafts({});
    setNewNames([]);
    setSeededNewName(null);
    onUseProfile?.(targetName);
    onClose();
  };

  // Persistent warning while any mix is not saved yet. Saving happens
  // per row (the Save button on unsaved rows) or all at once via
  // Save & Use; closing with unsaved mixes additionally asks for
  // confirmation (see requestClose).
  const footerStart =
    unsavedKeys.length > 0 ? (
      <span
        role="status"
        className="flex items-center gap-1.5 font-medium text-[var(--c-warning)]"
      >
        <AlertCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        Unsaved changes in: {unsavedKeys.join(", ")}
      </span>
    ) : (
      <span>{selectedKey ? `Editing "${selectedKey}"` : "No mix selected"}</span>
    );

  const footerContent = (
    <ModalFooter
      start={
        <div className="min-w-0 space-y-1.5">
          <div className="text-xs text-[var(--c-ink-3)]">{footerStart}</div>
          {languageWarning && (
            <div
              role="alert"
              className="max-w-md rounded-md border border-[var(--c-warning)] px-2.5 py-1.5 text-[11.5px] leading-relaxed text-[var(--c-warning)]"
            >
              {languageWarning}
            </div>
          )}
        </div>
      }
    >
      <Button variant="ghost" onClick={() => void requestClose()}>
        Cancel
      </Button>
      {onUseProfile && (
        <Button
          variant="primary"
          disabled={!selectedKey || savingKey !== null}
          onClick={() => void handleSaveAndUse()}
        >
          {saveAndUseCount > 0 ? `Save (${saveAndUseCount}) & Use Mix` : "Save & Use Mix"}
        </Button>
      )}
    </ModalFooter>
  );

  // Preview sits in the modal header actions (it wraps below the title on
  // narrow panels). The import/export menu and Global narrator settings
  // button are close actions: pinned immediately left of the X on the title
  // row at every width, including mobile.
  const mixerPreviewLoading = loadingKey === "kokoro-mixer-preview";
  const mixerPreviewPlaying = playingKey === "kokoro-mixer-preview";
  const headerActions = (
    <Button
      size="sm"
      variant={mixerPreviewLoading || mixerPreviewPlaying ? "accent" : "secondary"}
      disabled={!formula}
      aria-busy={mixerPreviewLoading || undefined}
      onClick={() =>
        currentDraft &&
        void togglePreview("kokoro-mixer-preview", {
          text: sampleText,
          voice: formula,
          language: appLanguage,
          speed: appSpeed,
          tts_provider: "kokoro",
        })
      }
      className={cn(
        "h-9 text-xs",
        mixerPreviewLoading && "cursor-wait opacity-60",
      )}
    >
      {mixerPreviewLoading ? (
        <Loader2
          className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none"
          aria-hidden="true"
        />
      ) : mixerPreviewPlaying ? (
        <Square
          className="h-3 w-3 fill-current"
          aria-hidden="true"
        />
      ) : (
        <Play
          className="h-3.5 w-3.5 fill-current"
          aria-hidden="true"
        />
      )}
      {mixerPreviewPlaying ? "Stop" : "Preview Mix"}
    </Button>
  );

  const headerCloseActions = (
    <>
      <ActionMenu
        ariaLabel="Import and export actions"
        title="Import / Export"
        orientation="horizontal"
        triggerClassName="h-[var(--control-height-icon)] w-[var(--control-height-icon)] min-h-11 min-w-11 rounded-sm sm:min-h-0 sm:min-w-0"
        items={[
          {
            id: "import",
            label: "Import",
            icon: (
              <Upload
                className="h-3.5 w-3.5 shrink-0"
                aria-hidden="true"
              />
            ),
            onSelect: () => fileInputRef.current?.click(),
          },
          {
            id: "export-all",
            label: exporting ? "Exporting..." : "Export All",
            icon: (
              <Download
                className="h-3.5 w-3.5 shrink-0"
                aria-hidden="true"
              />
            ),
            disabled: exporting || savedNames.length === 0,
            onSelect: () => void handleExportAll(),
          },
        ]}
      />
      {/* Global narrator settings */}
      <GlobalNarratorSettingsButton
        compact
        onClick={() => setNarratorSettingsOpen(true)}
      />
    </>
  );

  return (
    <>
    <Modal
      open={open}
      onClose={() => void requestClose()}
      title="Kokoro Voice Mixer"
      subtitle="Blend multiple Kokoro voices with custom proportions to create your own narrator."
      maxWidth="max-w-4xl"
      footer={footerContent}
      headerActions={headerActions}
      closeActions={headerCloseActions}
      bodyLayout="fill"
      height="h-[90dvh] md:h-[min(40rem,90dvh)]"
    >
      {/* Import target for the header close-actions menu (no visible section). */}
      <input
        ref={fileInputRef}
        type="file"
        accept=".json,application/json"
        className="hidden"
        onChange={(e) => {
          const file = e.target.files?.[0];
          if (file) void handleImportFile(file);
          e.target.value = "";
        }}
      />
      {/* App-shell layout: the Modal body does not scroll (bodyLayout
          "fill" + the definite panel height above), so no outer
          scrollbar ever insets the flush section lines. Desktop is a
          grid row of two panes, each owning its scroll region. Mobile
          is plain document flow inside this scrolling root: Custom
          Mixes flows at natural height (never a scroll region of its
          own) and the voice list keeps its own bounded scroll region
          below it. Both pane headers use the same px-4/py-3 + border-b
          rhythm around a 36px control, so their bottom borders form
          one continuous line across the column divider at every size. */}
      <div className="h-full min-h-0 overflow-y-auto md:grid md:grid-cols-12 md:grid-rows-[minmax(0,1fr)] md:overflow-visible">
        {/* Left: Custom Mixes (flush panel, no outer padding) */}
        <div className="flex flex-col border-[var(--c-border)] max-md:border-b md:col-span-4 md:min-h-0 md:border-r">
            <div className="flex shrink-0 items-center justify-between border-b border-[var(--c-border)] px-4 py-3">
              <span className="text-[11px] uppercase tracking-wider text-[var(--c-ink-3)]">
                Custom Mixes ({savedNames.length})
              </span>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => void handleNewMix()}
                className="min-h-11 px-2 text-xs sm:min-h-0"
              >
                <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                New
              </Button>
            </div>

            <div
              ref={mixListRef}
              onKeyDown={handleMixListKeyDown}
              className="relative space-y-0.5 px-2 py-2 md:min-h-0 md:flex-1 md:overflow-y-auto"
            >
              {displayNames.length === 0 ? (
                <div className="py-6 text-center text-xs text-[var(--c-ink-3)]">
                  No mixes yet. Create one with New.
                </div>
              ) : (
                displayNames.map((name) => {
                  const isNew = isNewKey(name);
                  const dirty = Boolean(drafts[name]) || isNew;
                  const entry = kokoroProfiles[name];
                  const savedWeights = entry ? weightsFromEntry(entry) : {};
                  const invalid = !isNew && pairsFromWeights(savedWeights).length === 0;
                  const voiceCount = isNew
                    ? pairsFromWeights(drafts[name]?.weights ?? {}).length
                    : pairsFromWeights(savedWeights).length;
                  const editing = selectedKey === name;
                  const selected = selectedMixNames.includes(name);
                  const showDuplicateAction = !isNew && !drafts[name];
                  const menuOpen = openMixMenu === name;
                  // The row's actions live in one three-dot menu.
                  const mixMenuItems: ActionMenuItem[] = [
                    {
                      id: "export",
                      label: "Export",
                      icon: <Download className="h-3.5 w-3.5 shrink-0" />,
                      onSelect: () => void handleExportOne(name),
                    },
                    {
                      id: "rename",
                      label: "Rename",
                      icon: <Pencil className="h-3.5 w-3.5 shrink-0" />,
                      onSelect: () => void handleRename(name),
                    },
                    ...(showDuplicateAction
                      ? [
                          {
                            id: "duplicate",
                            label: "Duplicate",
                            icon: <Copy className="h-3.5 w-3.5 shrink-0" />,
                            onSelect: () => void handleDuplicate(name),
                          },
                        ]
                      : []),
                    {
                      id: "delete",
                      label: isNew ? "Discard" : "Delete",
                      icon: isNew ? (
                        <X className="h-3.5 w-3.5 shrink-0" />
                      ) : (
                        <Trash2 className="h-3.5 w-3.5 shrink-0" />
                      ),
                      destructive: true,
                      onSelect: () => void handleDelete(name),
                    },
                  ];
                  // Hover/focus right-side reserve, sized by what the
                  // row actually shows at its right edge: dirty rows
                  // carry Save/Discard in flow, so flex already shrinks
                  // the text by exactly their width and nothing extra
                  // is reserved; clean rows overlay their single dots
                  // button on hover, so reserve that button's width
                  // (28px) plus the row's right padding (10px, matching
                  // the left padding) plus a small gap. While the menu
                  // is open the reserve stays (focus leaves the row for
                  // the portalled menu).
                  const hoverReserveClass = dirty
                    ? ""
                    : menuOpen
                      ? "pr-[2.75rem]"
                      : "md:focus-within:pr-[2.75rem] md:group-hover:pr-[2.75rem]";
                  return (
                    <ListRow
                      key={name}
                      active={selected}
                      dirty={dirty}
                      invalid={invalid}
                      onClick={(e) => handleMixRowClick(e, name)}
                      onPointerDown={(e) => {
                        if (!(e.target as HTMLElement).closest("input, button, select, textarea")) {
                          handleMixPressStart(name);
                        }
                      }}
                      onPointerUp={handleMixPressEnd}
                      onPointerLeave={handleMixPressEnd}
                      onPointerCancel={handleMixPressEnd}
                      tabIndex={mixFocusName === name ? 0 : -1}
                      onFocus={() => setMixFocusName(name)}
                      data-mix-name={name}
                      data-selection-anchor={name}
                      className={cn(
                        "group relative gap-2 px-2.5 py-1.5",
                        draggedMixNames.includes(name) && "opacity-60",
                      )}
                      aria-current={editing || undefined}
                      aria-label={`${name}${dirty ? " (unsaved changes)" : ""}${selected ? ", selected" : ""}`}
                    >
                      {/* Reserve the hover dots-button zone instantly on
                          hover/focus (no transition) so the overlaid
                          button never covers truncated text; idle text
                          uses full width. Dirty rows reserve nothing:
                          their in-flow Save/Discard actions already
                          size the text via flex. */}
                                              <button
                          type="button"
                          data-mix-grip=""
                          tabIndex={-1}
                          onPointerDown={(e) => handleMixGripPointerDown(e, name)}
                          onPointerMove={handleMixGripPointerMove}
                          onPointerUp={handleMixGripPointerUp}
                          onPointerCancel={handleMixGripPointerCancel}
                          onClick={(e) => e.stopPropagation()}
                          title="Drag to reorder"
                          aria-label={`Drag to reorder ${name}`}
                          className="flex h-8 w-6 min-h-11 min-w-11 shrink-0 cursor-grab touch-none items-center justify-center rounded-sm text-[var(--c-ink-3)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] active:cursor-grabbing ds-focus sm:min-h-0 sm:min-w-0"
                        >
                          <GripVertical className="h-4 w-4" aria-hidden="true" />
                        </button>
                        <span className={cn("min-w-0 flex-1 text-left", hoverReserveClass)}>
                        <span
                          className={cn(
                            "block truncate text-xs font-medium text-[var(--c-ink)]",
                            editing && "font-semibold",
                          )}
                        >
                          {dirty ? `* ${name}` : name}
                        </span>
                        <span className="flex items-center gap-1.5 text-[11px] text-[var(--c-ink-3)]">
                          <span className="truncate">
                            {isNew ? "Unsaved mix" : `${voiceCount} ${voiceCount === 1 ? "voice" : "voices"}`}
                          </span>
                        </span>
                      </span>

                      {dirty && (
                        <>
                          <Button
                            size="sm"
                            variant="ghost"
                            disabled={savingKey === name}
                            onClick={(e) => {
                              e.stopPropagation();
                              void handleDiscardDraft(name);
                            }}
                            title={isNew ? `Discard "${name}"` : `Discard changes to "${name}"`}
                            aria-label={isNew ? `Discard ${name}` : `Discard changes to ${name}`}
                            className="h-7 min-h-11 shrink-0 px-2 text-[11px] sm:min-h-0"
                          >
                            Cancel
                          </Button>
                          <Button
                            size="sm"
                            variant="primary"
                            disabled={savingKey === name}
                            onClick={(e) => {
                              e.stopPropagation();
                              void saveMix(name);
                            }}
                            className="h-7 min-h-11 shrink-0 px-2 text-[11px] sm:min-h-0"
                          >
                            {savingKey === name ? "Saving..." : "Save"}
                          </Button>
                        </>
                      )}

                      {/* While the row shows its Save/Discard actions, no
                          other row actions are shown at all. Otherwise the
                          three-dot menu button overlays the row's right
                          edge on hover-capable wide screens (opacity only,
                          no layout animation, so no flicker/reflow) and
                          the title/subtitle keep the full row width; on
                          mobile and touch devices it stays in flow and
                          visible. It stays visible while its menu is open. */}
                      {!dirty && (
                      <span className={cn(
                        "flex shrink-0 items-center gap-0.5 md:absolute md:inset-y-0 md:right-2.5 md:pointer-events-none md:opacity-0 md:transition-opacity md:duration-[var(--duration-fast)] md:ease-[var(--ease-out)] md:group-hover:pointer-events-auto md:group-hover:opacity-100 md:focus-within:pointer-events-auto md:focus-within:opacity-100 [@media(hover:none)]:static! [@media(hover:none)]:opacity-100! [@media(hover:none)]:pointer-events-auto! motion-reduce:transition-none",
                        menuOpen && "md:pointer-events-auto md:opacity-100",
                      )}>
                        <ActionMenu
                          ariaLabel={`Actions for "${name}"`}
                          title={`Actions for "${name}"`}
                          orientation="horizontal"
                          open={menuOpen}
                          onOpenChange={(next) => setOpenMixMenu(next ? name : null)}
                          triggerClassName="h-7 w-7 min-h-11 min-w-11 rounded-sm sm:min-h-0 sm:min-w-0"
                          items={mixMenuItems}
                        />
                      </span>
                      )}
                    </ListRow>
                  );
                })
              )}
              {mixDropLineTop !== null && (
                <div
                  className="pointer-events-none absolute inset-x-2 h-0.5 rounded-full bg-[var(--c-accent)]"
                  style={{ top: mixDropLineTop - 1 }}
                  aria-hidden="true"
                />
              )}
              <SelectionPill
                open={selectedMixNames.length > 1 && draggedMixNames.length === 0}
                count={selectedMixNames.length}
                containerRef={mixListRef}
                anchorId={mixFocusName ?? selectedKey}
                ariaLabel="Selected mixes actions"
                onClose={() => setSelectedMixNames(selectedKey ? [selectedKey] : [])}
                actions={[
                  {
                    id: "export",
                    label: "Export selected mixes",
                    icon: <Download className="h-4 w-4" />,
                    onClick: () => void handleExportSelectedMixes(),
                  },
                  {
                    id: "delete",
                    label: "Delete selected mixes",
                    icon: <Trash2 className="h-4 w-4" />,
                    destructive: true,
                    onClick: () => void handleDeleteSelectedMixes(),
                  },
                  {
                    id: "clear",
                    label: "Clear selection",
                    icon: <X className="h-4 w-4" />,
                    onClick: () => setSelectedMixNames(selectedKey ? [selectedKey] : []),
                  },
                ]}
              />
            </div>
        </div>

        {/* Right: Mixer Workspace. No outer padding or gaps: each
            section below owns its padding and borders, so every line
            ends exactly at its container's edges. */}
        <div className="flex flex-col md:col-span-8 md:min-h-0">
          {/* Voice Search + batch actions + Sliders. The search header
              is the first section so its border always aligns with the
              Custom Mixes header; the import error (below) never
              pushes it down. */}
          <div className="flex min-h-0 flex-1 flex-col">
            {/* Section header with the same px-4/py-3 + border-b rhythm
                as the Custom Mixes header on the left: both headers
                hold one 36px control, so their bottom borders land on
                exactly the same line, spanning this column from the
                divider to the panel edge by construction. */}
            <div className="shrink-0 border-b border-[var(--c-border)] px-4 py-3">
              <div className="flex items-center gap-2">
                <div className="relative flex-1">
                  <Search
                    className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--c-ink-3)]"
                    aria-hidden="true"
                  />
                  <Input
                    value={voiceFilter}
                    onChange={(e) => setVoiceFilter(e.target.value)}
                    placeholder="Search Kokoro voices by name or accent..."
                    aria-label="Search Kokoro voices"
                    className="pl-8 pr-8 text-xs"
                  />
                  {voiceFilter && (
                    <button
                      type="button"
                      onClick={() => setVoiceFilter("")}
                      aria-label="Clear voice search"
                      title="Clear search"
                      className="absolute right-2 top-1/2 inline-flex min-h-11 min-w-11 -translate-y-1/2 cursor-pointer items-center justify-center rounded-xs text-[var(--c-ink-3)] hover:text-[var(--c-ink)] ds-focus sm:min-h-0 sm:min-w-0"
                    >
                      <X className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
                  )}
                </div>
                {activePairs.length > 0 && (
                  <Button
                    size="sm"
                    variant="ghost"
                    title="Reset voices in this mix"
                    onClick={() => void handleReset()}
                    className="min-h-11 shrink-0 text-xs sm:min-h-0"
                  >
                    Reset
                  </Button>
                )}
              </div>
            </div>

            {importError && (
              <Alert
                tone="danger"
                className="mx-4 mt-3 shrink-0"
                action={
                  <button
                    type="button"
                    onClick={() => setImportError(null)}
                    aria-label="Dismiss import error"
                    className="inline-flex min-h-11 min-w-11 shrink-0 cursor-pointer items-center justify-center rounded-xs text-[var(--c-ink-3)] hover:text-[var(--c-ink)] ds-focus sm:min-h-0 sm:min-w-0"
                  >
                    <X className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                }
              >
                {importError}
              </Alert>
            )}

            <div className="relative flex min-h-0 flex-1 flex-col">
            <div
              ref={voiceListRef}
              onScroll={measureEnabledNav}
              className="relative max-h-[50vh] min-h-0 flex-1 space-y-0.5 overflow-y-auto px-2 py-2 md:max-h-none"
            >
              {filteredVoices.length === 0 ? (
                <div className="py-8 text-center text-xs text-[var(--c-ink-3)]">
                  No Kokoro voices match your search.
                </div>
              ) : (
                filteredVoices.map((v) => {
                  const w = weights[v.id] ?? 0;
                  const enabled = w > 0;
                  const share = enabled && totalWeight > 0 ? Math.round((w / totalWeight) * 100) : 0;
                  return (
                    <ListRow key={v.id} active={enabled} data-voice-id={v.id} className="text-xs"                    >
                      <Checkbox
                        checked={enabled}
                        onChange={(e) => setVoiceWeight(v.id, e.target.checked ? 0.5 : 0)}
                        aria-label={`Include ${v.display_name || v.id}`}
                      />
                      <div className="flex w-44 min-w-0 items-center gap-1.5 sm:w-52">
                        <GenderIcon gender={v.gender} className="h-3.5 w-3.5" />
                        <LanguageFlagIcon
                          code={v.language}
                          label={v.language_label}
                          decorative
                        />
                        <div className="min-w-0">
                          <div className="truncate font-medium text-[var(--c-ink)]">
                            {v.display_name || v.id}
                          </div>
                          <div className="truncate text-[10.5px] text-[var(--c-ink-3)]">
                            {v.language_label}
                          </div>
                        </div>
                      </div>
                      <Slider
                        min={0}
                        max={1}
                        step={0.01}
                        value={w}
                        onChange={(e) => setVoiceWeight(v.id, Number(e.target.value))}
                        aria-label={`Weight for ${v.display_name || v.id}`}
                        className="flex-1"
                      />
                      <span className="w-12 text-right font-mono text-[11px] tabular-nums text-[var(--c-ink-2)]">
                        {enabled ? `${share}%` : "0%"}
                      </span>
                    </ListRow>
                  );
                })
              )}
            </div>

            {/* Navigation pills for enabled voices scrolled out of view.
                Presence keeps each pill mounted through its exit
                animation; while closing it takes no pointer events. */}
            {abovePill.mounted && (
              <Button
                size="sm"
                variant="primary"
                onClick={() => scrollToEnabled("above")}
                aria-label={`Scroll to ${enabledNav.above} enabled voice${enabledNav.above === 1 ? "" : "s"} above`}
                aria-hidden={abovePill.closing || undefined}
                tabIndex={abovePill.closing ? -1 : undefined}
                title="Scroll to enabled voices above"
                className={cn(
                  "absolute left-1/2 top-2 z-10 h-8 w-8 -translate-x-1/2 rounded-full px-0",
                  abovePill.closing
                    ? "animate-nav-pill-above-out pointer-events-none"
                    : "animate-nav-pill-above-in"
                )}
              >
                <ArrowUp className="h-4 w-4" aria-hidden="true" />
              </Button>
            )}
            {belowPill.mounted && (
              <Button
                size="sm"
                variant="primary"
                onClick={() => scrollToEnabled("below")}
                aria-label={`Scroll to ${enabledNav.below} enabled voice${enabledNav.below === 1 ? "" : "s"} below`}
                aria-hidden={belowPill.closing || undefined}
                tabIndex={belowPill.closing ? -1 : undefined}
                title="Scroll to enabled voices below"
                className={cn(
                  "absolute left-1/2 z-10 h-8 w-8 -translate-x-1/2 rounded-full px-0 transition-[bottom] duration-[var(--duration-normal)] ease-[var(--ease-out)] motion-reduce:transition-none",
                  belowPill.closing
                    ? "animate-nav-pill-below-out pointer-events-none"
                    : "animate-nav-pill-below-in",
                  // Toasts render bottom-right over the list's lower
                  // edge; lift the pill clear of them while one shows.
                  hasToast ? "bottom-24" : "bottom-2"
                )}
              >
                <ArrowDown className="h-4 w-4" aria-hidden="true" />
              </Button>
            )}
            </div>
          </div>
        </div>
      </div>
      {mixDragCount && (
        <DragCountPill
          x={mixDragCount.x}
          y={mixDragCount.y}
          count={mixDragCount.count}
          singular="mix"
          plural="mixes"
        />
      )}
    </Modal>

    <GlobalNarratorSettingsModal
      open={open && narratorSettingsOpen}
      onClose={() => setNarratorSettingsOpen(false)}
    />
    </>
  );
}
