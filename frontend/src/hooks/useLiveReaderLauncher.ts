import { useCallback, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import { errorMessage } from "../lib/errors";
import { resolveProviderLanguage } from "../lib/languageSystem";
import { useSettings } from "../lib/settings";
import { useToast } from "../lib/toast";

/**
 * Single shared launcher for RAM-only Live Reading sessions from a File,
 * a Library/local file path, or pasted text.
 */
export function useLiveReaderLauncher() {
  const navigate = useNavigate();
  const { error: toastError } = useToast();
  const { values: settingValues, schemaByKey } = useSettings();
  const [busyKey, setBusyKey] = useState<string | null>(null);

  const { data: providersData } = useQuery({
    queryKey: ["providers"],
    queryFn: api.getProviders,
    staleTime: 60_000,
  });

  const getVoicePayload = useCallback(() => {
    const providerId = String(settingValues.tts_provider || "kokoro");
    const modelId = String(settingValues.tts_model || "");
    const voiceId = String(settingValues.voice || "af_heart");
    const speed = Number(settingValues.speed ?? 1.0);
    const activeProvider = (providersData?.providers ?? []).find(
      (p) => p.id === providerId,
    );
    const language = resolveProviderLanguage(
      activeProvider,
      String(settingValues.language || "en-US"),
      schemaByKey.get("language")?.option_labels ?? {},
    );
    return {
      tts_provider: providerId,
      tts_model: modelId,
      voice: voiceId,
      language,
      speed,
      auto_start: true,
    };
  }, [providersData?.providers, schemaByKey, settingValues]);

  const launchFile = useCallback(
    async (file: File): Promise<boolean> => {
      if (busyKey) return false;
      setBusyKey(`file:${file.name}`);
      try {
        const session = await api.uploadListenOnly(file, getVoicePayload());
        navigate(`/listen/${encodeURIComponent(session.session_id)}`);
        return true;
      } catch (err) {
        toastError(errorMessage(err, "Could not start Live Reading for this file."));
        return false;
      } finally {
        setBusyKey(null);
      }
    },
    [busyKey, getVoicePayload, navigate, toastError],
  );

  const launchPath = useCallback(
    async (path: string): Promise<boolean> => {
      if (busyKey) return false;
      setBusyKey(`path:${path}`);
      try {
        const session = await api.createListenOnlySession({
          source_path: path,
          ...getVoicePayload(),
        });
        navigate(`/listen/${encodeURIComponent(session.session_id)}`);
        return true;
      } catch (err) {
        toastError(errorMessage(err, "Could not start Live Reading for this book."));
        return false;
      } finally {
        setBusyKey(null);
      }
    },
    [busyKey, getVoicePayload, navigate, toastError],
  );

  const launchText = useCallback(
    async (title: string, text: string): Promise<boolean> => {
      if (busyKey || !text.trim()) return false;
      setBusyKey("text");
      try {
        const session = await api.createListenOnlySession({
          title: title.trim() || "Live Reading",
          text: text.trim(),
          ...getVoicePayload(),
        });
        navigate(`/listen/${encodeURIComponent(session.session_id)}`);
        return true;
      } catch (err) {
        toastError(errorMessage(err, "Could not start Live Reading for this text."));
        return false;
      } finally {
        setBusyKey(null);
      }
    },
    [busyKey, getVoicePayload, navigate, toastError],
  );

  return {
    busy: busyKey !== null,
    busyKey,
    launchFile,
    launchPath,
    launchText,
  };
}
