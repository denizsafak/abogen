import { useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2, Plus, Sparkles, Trash2, Volume2 } from "lucide-react";
import { api } from "../../api/client";
import {
  Alert,
  Button,
  Card,
  CopyButton,
  Dropdown,
  EmptyState,
  Input,
  LoadingState,
  Textarea,
  cn,
} from "../../components/ui";
import { LanguageSelect } from "../../components/voices/LanguageSelect";
import { useSettings } from "../../lib/settings";
import { useToast } from "../../lib/toast";
import { useVoicePreview } from "../../lib/voicePreviewPlayer";

/**
 * Pronunciations category: the global dictionary for the selected language
 * plus the live text cleanup tester. All copy and controls live here; labels
 * for registry settings stay with the shared field renderer.
 */
export function PronunciationsCategory() {
  const queryClient = useQueryClient();
  const { values, schemaByKey } = useSettings();
  const { success, error: toastError } = useToast();
  const { playingKey, loadingKey, togglePreview } = useVoicePreview();

  const { data: providersData } = useQuery({
    queryKey: ["providers"],
    queryFn: api.getProviders,
    staleTime: 60_000,
  });
  const voiceFilterOptions = useMemo(() => {
    const opts = [{ value: "", label: "All voices" }];
    for (const provider of providersData?.providers ?? []) {
      for (const v of provider.voices ?? []) {
        opts.push({
          value: v.id,
          label: `${v.display_name || v.id} (${provider.name})`,
        });
      }
    }
    return opts;
  }, [providersData]);

  const [language, setLanguage] = useState("en");
  const [token, setToken] = useState("");
  const [spoken, setSpoken] = useState("");
  const [voice, setVoice] = useState("");
  const [sample, setSample] = useState(
    "Dr. Evans paid $240 in 1998 for St. Jude's 2nd volume.",
  );
  const [cleaned, setCleaned] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [deletingToken, setDeletingToken] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const [previewError, setPreviewError] = useState<string | null>(null);

  const selectedProviderId = String(values.tts_provider ?? "kokoro");
  const selectedVoiceId = String(values.voice ?? "af_heart");

  const languageOptions = useMemo(() => {
    const options = Object.entries(
      schemaByKey.get("language")?.option_labels ?? {},
    ).map(([code, label]) => ({ code, label }));
    if (!options.some((opt) => opt.code === language)) {
      options.unshift({ code: language, label: language });
    }
    return options;
  }, [schemaByKey, language]);

  const selectedLanguageLabel =
    languageOptions.find((opt) => opt.code === language)?.label ?? language;

  const {
    data,
    isLoading,
    isError,
    error,
    refetch,
  } = useQuery({
    queryKey: ["pronunciations", language],
    queryFn: () => api.listPronunciations(language),
  });

  const overrides = data?.overrides ?? [];

  const handleSave = async () => {
    if (!token.trim() || saving) return;
    setSaving(true);
    setFormError(null);
    try {
      await api.savePronunciation({
        language,
        token: token.trim(),
        pronunciation: spoken.trim(),
        voice: voice.trim() || null,
      });
      setToken("");
      setSpoken("");
      setVoice("");
      await queryClient.invalidateQueries({
        queryKey: ["pronunciations", language],
      });
      success("Pronunciation rule saved.");
    } catch (err) {
      const message =
        err instanceof Error ? err.message : "Could not save pronunciation rule";
      setFormError(message);
      toastError(message);
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (itemToken: string) => {
    if (deletingToken !== null) return;
    setDeletingToken(itemToken);
    setListError(null);
    try {
      await api.deletePronunciation(itemToken, language);
      await queryClient.invalidateQueries({
        queryKey: ["pronunciations", language],
      });
      success(`Removed pronunciation rule for "${itemToken}".`);
    } catch (err) {
      const message =
        err instanceof Error ? err.message : "Could not remove pronunciation rule";
      setListError(message);
      toastError(message);
    } finally {
      setDeletingToken(null);
    }
  };

  const handlePreview = async () => {
    if (previewing || !sample.trim()) return;
    setPreviewing(true);
    setPreviewError(null);
    try {
      const res = await api.previewNormalization(sample);
      setCleaned(res.normalized_text);
    } catch (err) {
      const message =
        err instanceof Error ? err.message : "Could not preview cleaned text";
      setPreviewError(message);
      toastError(message);
    } finally {
      setPreviewing(false);
    }
  };

  return (
    <div className="space-y-4">
      <Card className="space-y-4 p-5">
      <div className="space-y-3">
        <div className="flex flex-wrap items-end justify-between gap-2">
          <div>
            <h3 className="text-xs font-semibold text-[var(--c-ink)]">
              Global pronunciation dictionary
            </h3>
            <p className="mt-0.5 text-[11px] text-[var(--c-ink-2)]">
              Rules apply when the narrator reads this language.
            </p>
          </div>
          <div className="flex flex-col gap-1">
            <label
              htmlFor="pronunciation-language"
              className="text-[11px] font-medium text-[var(--c-ink-2)]"
            >
              Dictionary language
            </label>
            <LanguageSelect
              id="pronunciation-language"
              value={language}
              onChange={setLanguage}
              options={languageOptions}
              ariaLabel="Pronunciation dictionary language"
              className="w-44"
            />
          </div>
        </div>

        <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
          <div className="space-y-1">
            <label
              htmlFor="pronunciation-token"
              className="block text-[11px] font-medium text-[var(--c-ink-2)]"
            >
              Word
            </label>
            <Input
              id="pronunciation-token"
              value={token}
              onChange={(event) => setToken(event.target.value)}
              placeholder="e.g. Acheron"
              aria-label="Word to pronounce"
            />
          </div>
          <div className="space-y-1">
            <label
              htmlFor="pronunciation-spoken"
              className="block text-[11px] font-medium text-[var(--c-ink-2)]"
            >
              Speak as
            </label>
            <Input
              id="pronunciation-spoken"
              value={spoken}
              onChange={(event) => setSpoken(event.target.value)}
              placeholder="e.g. Ack-uh-ron"
              aria-label="Spoken pronunciation"
            />
          </div>
          <div className="space-y-1">
            <label
              htmlFor="pronunciation-voice"
              className="block text-[11px] font-medium text-[var(--c-ink-2)]"
            >
              Voice (optional)
            </label>
            <Dropdown
              id="pronunciation-voice"
              value={voice}
              onValueChange={(val) => setVoice(val)}
              options={voiceFilterOptions}
              searchable
              ariaLabel="Voice filter"
            />
          </div>
        </div>
        {formError && (
          <Alert tone="danger" title="Could not save pronunciation rule">
            {formError}
          </Alert>
        )}
        <Button
          size="sm"
          variant="primary"
          disabled={!token.trim() || saving}
          aria-busy={saving || undefined}
          className="min-h-11 sm:min-h-0"
          onClick={() => void handleSave()}
        >
          {saving ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" />
          ) : (
            <Plus className="h-3.5 w-3.5" />
          )}
          {saving ? "Adding..." : "Add pronunciation rule"}
        </Button>
      </div>

      {listError && (
        <Alert tone="danger" title="Could not remove pronunciation rule">
          {listError}
        </Alert>
      )}

      <div className="rounded-md border border-[var(--c-border)]">
        {isLoading ? (
          <LoadingState label="Loading pronunciation rules..." className="py-6" />
        ) : isError ? (
          <Alert
            tone="danger"
            title="Could not load pronunciation rules"
            className="m-3"
            action={
              <Button size="sm" onClick={() => void refetch()}>
                Try again
              </Button>
            }
          >
            {error instanceof Error
              ? error.message
              : "Pronunciation rules could not be loaded."}
          </Alert>
        ) : overrides.length === 0 ? (
          <EmptyState
            icon={<Volume2 className="h-5 w-5" />}
            title={`No pronunciation rules for ${selectedLanguageLabel}`}
            description="Add a word and its spoken form above to teach the narrator how to say it."
          />
        ) : (
          <ul
            aria-label={`Pronunciation rules for ${selectedLanguageLabel}`}
            className="max-h-64 divide-y divide-[var(--c-border)] overflow-y-auto"
          >
            {overrides.map((item, index) => {
              const itemToken = String(item.token ?? "");
              const itemVoice = item.voice ? String(item.voice) : "";
              const deleting = deletingToken === itemToken;
              return (
                <li
                  key={`${itemToken}-${itemVoice}-${index}`}
                  className="flex items-center justify-between gap-3 p-2.5 text-xs"
                >
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                      <span className="font-medium text-[var(--c-ink)]">
                        {itemToken}
                      </span>
                      <span aria-hidden="true" className="text-[var(--c-ink-3)]">
                        -&gt;
                      </span>
                      <span className="font-mono text-[var(--c-ink)]">
                        {String(item.pronunciation ?? "")}
                      </span>
                    </div>
                    {itemVoice && (
                      <div className="mt-0.5 text-[11px] text-[var(--c-ink-3)]">
                        Voice filter: <span className="font-mono">{itemVoice}</span>
                      </div>
                    )}
                  </div>
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={deleting}
                    aria-busy={deleting || undefined}
                    className="min-h-11 min-w-11 sm:min-h-0 sm:min-w-0"
                    aria-label={`Remove ${itemToken}${
                      itemVoice ? ` for ${itemVoice}` : ""
                    }`}
                    onClick={() => void handleDelete(itemToken)}
                  >
                    {deleting ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" />
                    ) : (
                      <Trash2 className="h-3.5 w-3.5" />
                    )}
                  </Button>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      </Card>

      <Card className="space-y-3 p-5">
        <h3 className="text-sm font-semibold text-[var(--c-ink)]">
          Live text cleanup tester
        </h3>
        <div className="space-y-1">
          <label
            htmlFor="pronunciation-sample"
            className="block text-[11px] font-medium text-[var(--c-ink-2)]"
          >
            Sample text
          </label>
          <Textarea
            id="pronunciation-sample"
            rows={2}
            value={sample}
            onChange={(event) => setSample(event.target.value)}
            aria-label="Text cleanup sample"
          />
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            size="sm"
            variant="secondary"
            disabled={previewing || !sample.trim()}
            aria-busy={previewing || undefined}
            className="min-h-11 sm:min-h-0"
            onClick={() => void handlePreview()}
          >
            {previewing ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" />
            ) : (
              <Sparkles className="h-3.5 w-3.5" />
            )}
            {previewing ? "Previewing..." : "Preview cleaned text"}
          </Button>
          {cleaned && (
            <Button
              size="sm"
              variant={
                loadingKey === "settings:norm" || playingKey === "settings:norm"
                  ? "accent"
                  : "secondary"
              }
              aria-busy={loadingKey === "settings:norm" || undefined}
              className={cn(
                "min-h-11 sm:min-h-0",
                loadingKey === "settings:norm" && "cursor-wait opacity-60",
              )}
              onClick={() =>
                void togglePreview("settings:norm", {
                  text: cleaned,
                  voice: selectedVoiceId,
                  tts_provider: selectedProviderId,
                })
              }
            >
              {loadingKey === "settings:norm" ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" />
              ) : (
                <Volume2 className="h-3.5 w-3.5" />
              )}
              {loadingKey === "settings:norm"
                ? "Loading..."
                : playingKey === "settings:norm"
                  ? "Stop"
                  : "Listen"}
            </Button>
          )}
        </div>
        {previewError && (
          <Alert tone="danger" title="Could not preview cleaned text">
            {previewError}
          </Alert>
        )}
        {cleaned !== null && (
          <div className="space-y-1.5">
            <div className="flex items-center justify-between gap-2">
              <span className="text-[11px] font-semibold text-[var(--c-ink)]">
                Cleaned text
              </span>
              <CopyButton
                text={cleaned}
                label="Copy cleaned text"
                title="Copy cleaned text"
              />
            </div>
            <div
              role="status"
              aria-label="Cleaned text output"
              className="whitespace-pre-wrap rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] p-3 font-mono text-xs text-[var(--c-ink)]"
            >
              {cleaned}
            </div>
          </div>
        )}
      </Card>
    </div>
  );
}
