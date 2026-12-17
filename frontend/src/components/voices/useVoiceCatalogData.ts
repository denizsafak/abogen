import { useMemo } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../../api/client";
import type {
  ApiProviderPreset,
  ProviderDescriptor,
  VoiceCatalogItem,
} from "../../api/types";
import { errorMessage } from "../../lib/errors";
import { invalidateProviders } from "../../lib/queryInvalidation";
import { useSettings } from "../../lib/settings";
import {
  selectCatalogProviders,
  type KokoroProfileEntry,
} from "./voiceUtils";

export interface UseVoiceCatalogDataOptions {
  /** Lazy loading for pop-ups: only query while the modal is open. */
  enabled?: boolean;
}

export interface VoiceCatalogData {
  /** Raw provider descriptors (for engine management surfaces). */
  allProviders: ProviderDescriptor[];
  /** Canonical visible provider list shared by every voice surface. */
  providers: ProviderDescriptor[];
  profiles: Record<string, KokoroProfileEntry>;
  favoriteVoices: string[];
  disabledVoices: string[];
  presets: ApiProviderPreset[];
  kokoroVoices: VoiceCatalogItem[];
  /** True once the providers request has produced data. */
  loaded: boolean;
  providersLoading: boolean;
  providersError: string | null;
  profilesLoading: boolean;
  profilesError: string | null;
  refetchProviders: () => Promise<unknown>;
  refetchProfiles: () => Promise<unknown>;
  refetchAll: () => void;
  toggleFavorite: (voiceKey: string) => Promise<void>;
}

/**
 * The one shared voice-catalog data source: providers, the canonical visible
 * provider list, Kokoro profiles, favorites and presets, plus the one favorite
 * toggle handler. The Voices page and every "Choose a Voice" popup consume
 * this hook, so both always render the exact same models and voices.
 */
export function useVoiceCatalogData(
  options: UseVoiceCatalogDataOptions = {},
): VoiceCatalogData {
  const { enabled = true } = options;
  const queryClient = useQueryClient();
  const { values: settingValues, setValue: setSetting } = useSettings();

  const providersQuery = useQuery({
    queryKey: ["providers"],
    queryFn: api.getProviders,
    enabled,
    staleTime: 60_000,
  });

  const profilesQuery = useQuery({
    queryKey: ["voice-profiles"],
    // Profile order is object key order; structural sharing would reuse the
    // old object for reorder-only changes and hide the new order.
    structuralSharing: false,
    queryFn: api.getVoiceProfiles,
    enabled,
    staleTime: 30_000,
  });

  const allProviders = providersQuery.data?.providers ?? [];
  const providers = useMemo(
    () => selectCatalogProviders(allProviders),
    [allProviders],
  );
  const profiles = (profilesQuery.data?.profiles ?? {}) as Record<
    string,
    KokoroProfileEntry
  >;
  const favoriteVoices = providersQuery.data?.favorite_voices ?? [];
  const disabledVoices = providersQuery.data?.disabled_voices ?? [];
  const presets = providersQuery.data?.presets ?? [];
  const kokoroVoices = useMemo(
    () => allProviders.find((provider) => provider.id === "kokoro")?.voices ?? [],
    [allProviders],
  );

  const providersLoading = providersQuery.isLoading;
  const providersError = providersQuery.isError
    ? errorMessage(providersQuery.error, "Could not load voice providers.")
    : null;
  const profilesLoading = profilesQuery.isLoading;
  const profilesError = profilesQuery.isError
    ? errorMessage(profilesQuery.error, "Custom voice mixes could not be loaded.")
    : null;

  const toggleFavorite = async (voiceKey: string) => {
    const current = Array.isArray(settingValues.favorite_voices)
      ? settingValues.favorite_voices.filter(
          (value): value is string => typeof value === "string",
        )
      : favoriteVoices;
    const next = current.includes(voiceKey)
      ? current.filter((key) => key !== voiceKey)
      : [...current, voiceKey];
    // Silent store write: the star toggle itself is the feedback.
    await setSetting("favorite_voices", next, { notify: false });
    await invalidateProviders(queryClient);
  };

  return {
    allProviders,
    providers,
    profiles,
    favoriteVoices,
    disabledVoices,
    presets,
    kokoroVoices,
    loaded: providersQuery.data !== undefined,
    providersLoading,
    providersError,
    profilesLoading,
    profilesError,
    refetchProviders: () => providersQuery.refetch(),
    refetchProfiles: () => profilesQuery.refetch(),
    refetchAll: () => {
      void providersQuery.refetch();
      void profilesQuery.refetch();
    },
    toggleFavorite,
  };
}
