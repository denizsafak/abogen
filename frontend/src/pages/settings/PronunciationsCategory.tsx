import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Sparkles, Trash2, Volume2 } from "lucide-react";
import { api } from "../../api/client";
import { Button, Input, Textarea } from "../../components/ui";
import { LanguageSelect } from "../../components/voices/LanguageSelect";
import { useSettings } from "../../lib/settings";
import { useVoicePreview } from "../../lib/voicePreviewPlayer";

const PRONUNCIATION_LANGS = ["en", "es", "fr", "hi", "it", "ja", "pt", "zh"];

/**
 * Pronunciations category: the global dictionary for the selected language
 * plus the live text cleanup tester. All copy and controls live here; labels
 * for registry settings stay with the shared field renderer.
 */
export function PronunciationsCategory() {
  const queryClient = useQueryClient();
  const { values } = useSettings();
  const { playingKey, togglePreview } = useVoicePreview();

  const [language, setLanguage] = useState("en");
  const [token, setToken] = useState("");
  const [spoken, setSpoken] = useState("");
  const [voice, setVoice] = useState("");
  const [sample, setSample] = useState(
    "Dr. Evans paid $240 in 1998 for St. Jude's 2nd volume.",
  );
  const [cleaned, setCleaned] = useState<string | null>(null);

  const selectedProviderId = String(values.tts_provider ?? "kokoro");
  const selectedVoiceId = String(values.voice ?? "af_heart");

  const { data } = useQuery({
    queryKey: ["pronunciations", language],
    queryFn: () => api.listPronunciations(language),
  });

  const overrides = data?.overrides ?? [];

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="text-xs font-semibold">Global pronunciation dictionary</div>
        <LanguageSelect
          value={language}
          onChange={setLanguage}
          options={PRONUNCIATION_LANGS.map((code) => ({
            code,
            label: code.toUpperCase(),
          }))}
          ariaLabel="Pronunciation dictionary language"
          className="w-32"
        />
      </div>

      <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
        <Input
          value={token}
          onChange={(event) => setToken(event.target.value)}
          placeholder="Word (e.g. Acheron)"
          aria-label="Word to pronounce"
        />
        <Input
          value={spoken}
          onChange={(event) => setSpoken(event.target.value)}
          placeholder="Speak as (e.g. Ack-uh-ron)"
          aria-label="Spoken pronunciation"
        />
        <Input
          value={voice}
          onChange={(event) => setVoice(event.target.value)}
          placeholder="Voice filter (optional)"
          aria-label="Voice filter"
        />
      </div>
      <Button
        size="sm"
        variant="primary"
        disabled={!token.trim()}
        onClick={async () => {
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
        }}
      >
        <Plus className="h-3.5 w-3.5" />
        Add pronunciation rule
      </Button>

      <div className="max-h-64 divide-y divide-[var(--c-border)] overflow-y-auto rounded-md border border-[var(--c-border)]">
        {overrides.length === 0 ? (
          <div className="p-5 text-center text-xs text-[var(--c-ink-3)]">
            No pronunciation rules saved for {language.toUpperCase()}.
          </div>
        ) : (
          overrides.map((item, index) => {
            const itemToken = String(item.token ?? "");
            return (
              <div
                key={`${itemToken}-${index}`}
                className="flex items-center justify-between p-2.5 text-xs"
              >
                <div>
                  <span className="font-medium">{itemToken}</span>
                  <span className="mx-2 text-[var(--c-ink-3)]">-&gt;</span>
                  <span className="font-mono">
                    {String(item.pronunciation ?? "")}
                  </span>
                </div>
                <Button
                  size="sm"
                  variant="ghost"
                  aria-label={`Remove ${itemToken}`}
                  onClick={async () => {
                    await api.deletePronunciation(itemToken, language);
                    await queryClient.invalidateQueries({
                      queryKey: ["pronunciations", language],
                    });
                  }}
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </Button>
              </div>
            );
          })
        )}
      </div>

      <div className="space-y-2.5 border-t border-[var(--c-border)] pt-4">
        <div className="text-xs font-semibold">Live text cleanup tester</div>
        <Textarea
          rows={2}
          value={sample}
          onChange={(event) => setSample(event.target.value)}
          aria-label="Text cleanup sample"
        />
        <div className="flex flex-wrap gap-2">
          <Button
            size="sm"
            variant="secondary"
            onClick={async () => {
              const res = await api.previewNormalization(sample);
              setCleaned(res.normalized_text);
            }}
          >
            <Sparkles className="h-3.5 w-3.5" />
            Preview cleaned text
          </Button>
          {cleaned && (
            <Button
              size="sm"
              onClick={() =>
                void togglePreview("settings:norm", {
                  text: cleaned,
                  voice: selectedVoiceId,
                  tts_provider: selectedProviderId,
                })
              }
            >
              <Volume2 className="h-3.5 w-3.5" />
              {playingKey === "settings:norm" ? "Stop" : "Listen"}
            </Button>
          )}
        </div>
        {cleaned !== null && (
          <div className="rounded-md border border-[var(--c-border)] bg-[var(--c-elevated)]/60 p-3 font-mono text-xs">
            {cleaned}
          </div>
        )}
      </div>
    </div>
  );
}
