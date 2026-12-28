import type {
  FolderBookItem,
  ProviderDescriptor,
  SettingSchemaItem,
  SettingsSectionDef,
} from "../api/types";

/**
 * Pure, testable search and grouping engine for the universal Command Palette.
 * Searches across Pages & Actions, Library Books, Settings, and Voices with
 * zero React or DOM dependencies.
 */

export type CommandGroupId = "pages" | "books" | "settings" | "voices";

export interface CommandEntry {
  id: string;
  group: CommandGroupId;
  label: string;
  subtitle?: string;
  badge?: string;
  shortcut?: string;
  payload?: {
    actionId?: string;
    book?: FolderBookItem;
    setting?: { key: string; label: string; sectionId: string };
    voice?: { providerId: string; modelId: string; voiceId: string; label: string; providerName: string };
  };
}

export interface CommandGroup {
  id: CommandGroupId;
  label: string;
  items: CommandEntry[];
}

export interface CommandActionInput {
  id: string;
  label: string;
  subtitle?: string;
  shortcut?: string;
  keywords?: string[];
}

export interface CommandSearchInput {
  query: string;
  actions: CommandActionInput[];
  books: FolderBookItem[];
  settings: SettingSchemaItem[];
  sections: SettingsSectionDef[];
  providers: ProviderDescriptor[];
}

const GROUP_LABELS: Record<CommandGroupId, string> = {
  pages: "Pages & Actions",
  books: "Library Books",
  settings: "Settings",
  voices: "Voices",
};

const MAX_BOOKS_EMPTY = 4;
const MAX_ENTITY_RESULTS = 6;

function tokenize(query: string): string[] {
  return query
    .trim()
    .toLowerCase()
    .split(/\s+/)
    .filter(Boolean);
}

function matchesAll(haystack: string, terms: string[]): boolean {
  if (terms.length === 0) return true;
  const lower = haystack.toLowerCase();
  return terms.every((term) => lower.includes(term));
}

function scoreMatch(label: string, terms: string[]): number {
  const lower = label.toLowerCase();
  const joined = terms.join(" ");
  if (lower === joined) return 0;
  if (lower.startsWith(joined)) return 1;
  if (terms.every((t) => lower.includes(t))) return 2;
  return 3;
}

export function buildCommandGroups(input: CommandSearchInput): CommandGroup[] {
  const terms = tokenize(input.query);
  const isEmpty = terms.length === 0;
  const groups: CommandGroup[] = [];

  // 1. Pages & Actions
  const pageItems: CommandEntry[] = input.actions
    .filter((action) =>
      matchesAll(
        [action.label, action.subtitle ?? "", ...(action.keywords ?? [])].join(" "),
        terms,
      ),
    )
    .sort((a, b) => (isEmpty ? 0 : scoreMatch(a.label, terms) - scoreMatch(b.label, terms)))
    .map((action) => ({
      id: `action:${action.id}`,
      group: "pages",
      label: action.label,
      subtitle: action.subtitle,
      shortcut: action.shortcut,
      payload: { actionId: action.id },
    }));
  if (pageItems.length > 0) {
    groups.push({ id: "pages", label: GROUP_LABELS.pages, items: pageItems });
  }

  // 2. Library Books
  const bookCandidates = isEmpty
    ? [...input.books].sort((a, b) => (b.modified_at ?? 0) - (a.modified_at ?? 0)).slice(0, MAX_BOOKS_EMPTY)
    : input.books
        .filter((book) =>
          matchesAll(
            [book.title || "", book.name || "", book.author || "", book.extension || ""].join(" "),
            terms,
          ),
        )
        .sort(
          (a, b) =>
            scoreMatch(a.title || a.name, terms) - scoreMatch(b.title || b.name, terms),
        )
        .slice(0, MAX_ENTITY_RESULTS);

  if (bookCandidates.length > 0) {
    groups.push({
      id: "books",
      label: isEmpty ? "Recent Books" : GROUP_LABELS.books,
      items: bookCandidates.map((book) => ({
        id: `book:${book.path}`,
        group: "books",
        label: book.title || book.name,
        subtitle: book.author || (book.kind === "audiobook" ? "Open in Reader" : "Read Live"),
        badge: book.kind === "audiobook" ? "Audiobook" : "Book",
        payload: { book },
      })),
    });
  }

  if (isEmpty) {
    return groups;
  }

  // 3. Settings
  const sectionByCategory = new Map<string, { id: string; label: string }>();
  for (const section of input.sections) {
    for (const category of section.categories) {
      sectionByCategory.set(category, { id: section.id, label: section.label });
    }
  }

  const settingItems: CommandEntry[] = input.settings
    .filter((item) => !item.hidden_in_settings || item.key === "voice" || item.widget === "slider")
    .filter((item) => !(item.widget === "voice" && item.key !== "voice"))
    .filter((item) => {
      const section = sectionByCategory.get(item.category);
      return matchesAll(
        [
          item.label || "",
          item.key,
          item.description || "",
          item.help_text || "",
          item.category,
          section?.label || "",
          ...(item.keywords ?? []),
        ].join(" "),
        terms,
      );
    })
    .sort(
      (a, b) =>
        scoreMatch(a.label || a.key, terms) - scoreMatch(b.label || b.key, terms),
    )
    .slice(0, MAX_ENTITY_RESULTS)
    .map((item) => {
      const section = sectionByCategory.get(item.category);
      const label = item.label || item.description || item.key;
      return {
        id: `setting:${item.key}`,
        group: "settings",
        label,
        subtitle: section?.label ?? item.category,
        badge: "Setting",
        payload: {
          setting: {
            key: item.key,
            label,
            sectionId: section?.id ?? "appearance",
          },
        },
      };
    });

  if (settingItems.length > 0) {
    groups.push({ id: "settings", label: GROUP_LABELS.settings, items: settingItems });
  }

  // 4. Voices (from ready or API providers)
  const voiceItems: CommandEntry[] = [];
  for (const provider of input.providers) {
    const isApi = provider.source === "api" || provider.kind === "openai-compatible";
    const hasVariants = (provider.variants?.length ?? 0) > 0;
    const isReady = isApi || !hasVariants || (provider.variants ?? []).some((v) => v.ready);
    if (!isReady) continue;
    for (const voice of provider.voices ?? []) {
      const displayName = voice.display_name || voice.id;
      const hay = [
        displayName,
        voice.id,
        provider.name,
        provider.id,
        voice.language_label ?? "",
        voice.language ?? "",
      ].join(" ");
      if (!matchesAll(hay, terms)) continue;
      voiceItems.push({
        id: `voice:${provider.id}:${voice.id}`,
        group: "voices",
        label: displayName,
        subtitle: `${provider.name}${voice.language_label ? ` - ${voice.language_label}` : ""}`,
        badge: "Voice",
        payload: {
          voice: {
            providerId: provider.id,
            modelId: voice.model_id ?? "",
            voiceId: voice.id,
            label: displayName,
            providerName: provider.name,
          },
        },
      });
    }
  }
  voiceItems.sort((a, b) => scoreMatch(a.label, terms) - scoreMatch(b.label, terms));
  if (voiceItems.length > 0) {
    groups.push({
      id: "voices",
      label: GROUP_LABELS.voices,
      items: voiceItems.slice(0, MAX_ENTITY_RESULTS),
    });
  }

  return groups;
}

export function flattenCommandGroups(groups: CommandGroup[]): CommandEntry[] {
  return groups.flatMap((group) => group.items);
}
