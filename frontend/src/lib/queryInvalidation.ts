import type { QueryClient } from "@tanstack/react-query";

/**
 * Canonical query-key prefixes and invalidation helpers shared by pages and
 * components. Each helper invalidates every related prefix through the React
 * Query cache so callers never drift on which keys to refresh.
 */

type QueryKey = readonly unknown[];

export const modelsQueryKeys: readonly QueryKey[] = [
  ["models-catalog"],
  ["models-status"],
  ["models-memory"],
  ["model-storage"],
];

export const providersQueryKeys: readonly QueryKey[] = [["providers"]];

export const voicesQueryKeys: readonly QueryKey[] = [
  ["providers"],
  ["voice-profiles"],
  ["cloned-voices"],
  ["designed-voices"],
  ["speaker-configs"],
];

export const activityQueryKeys: readonly QueryKey[] = [
  ["activity"],
  ["activity-summary"],
  ["jobs"],
];

export const libraryQueryKeys: readonly QueryKey[] = [
  ["library-books"],
  ["book-folders"],
  ["folder-books"],
  ["jobs"],
  ["progress"],
];

async function invalidateKeys(queryClient: QueryClient, keys: readonly QueryKey[]): Promise<void> {
  await Promise.all(
    keys.map((queryKey) => queryClient.invalidateQueries({ queryKey: [...queryKey] })),
  );
}

/** Refresh model catalog, status, memory and storage queries. */
export function invalidateModels(queryClient: QueryClient): Promise<void> {
  return invalidateKeys(queryClient, modelsQueryKeys);
}

/** Refresh provider descriptors (local engines and API providers). */
export function invalidateProviders(queryClient: QueryClient): Promise<void> {
  return invalidateKeys(queryClient, providersQueryKeys);
}

/** Refresh voice lists, profiles, clones, designed voices and cast configs. */
export function invalidateVoices(queryClient: QueryClient): Promise<void> {
  return invalidateKeys(queryClient, voicesQueryKeys);
}

/** Refresh activity feeds, the sidebar badge and job lists. */
export function invalidateActivity(queryClient: QueryClient): Promise<void> {
  return invalidateKeys(queryClient, activityQueryKeys);
}

/** Refresh library books, folders and related job/progress queries. */
export function invalidateLibrary(queryClient: QueryClient): Promise<void> {
  return invalidateKeys(queryClient, libraryQueryKeys);
}
