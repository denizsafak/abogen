import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Sparkles, Trash2 } from "lucide-react";
import { api } from "../api/client";
import { Badge, Button, Card, Input, Select, Textarea } from "../components/ui";

const LANG_OPTIONS = ["en", "es", "fr", "hi", "it", "ja", "pt", "zh"];

export function OverridesPage() {
  const queryClient = useQueryClient();
  const [language, setLanguage] = useState("en");
  const [token, setToken] = useState("");
  const [pronunciation, setPronunciation] = useState("");
  const [voice, setVoice] = useState("");

  const [sampleInput, setSampleInput] = useState(
    "Dr. Smith paid $1,250 in 1995 for Mr. Jones's 1st edition."
  );
  const [normalizedOut, setNormalizedOut] = useState<string | null>(null);
  const [normError, setNormError] = useState<string | null>(null);

  const { data } = useQuery({
    queryKey: ["pronunciations", language],
    queryFn: () => api.listPronunciations(language),
  });

  const overrides = data?.overrides ?? [];

  return (
    <div className="mx-auto max-w-5xl space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Pronunciation Overrides</h1>
          <p className="text-sm text-[var(--text-muted)]">
            Global dictionary of custom pronunciations and text normalization preview.
          </p>
        </div>
        <Select
          value={language}
          onChange={(e) => setLanguage(e.target.value)}
          className="w-32"
        >
          {LANG_OPTIONS.map((l) => (
            <option key={l} value={l}>
              {l.toUpperCase()}
            </option>
          ))}
        </Select>
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Card className="p-4 space-y-3">
          <h2 className="text-sm font-semibold">Add Override</h2>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
            <Input
              value={token}
              onChange={(e) => setToken(e.target.value)}
              placeholder="Word / Token"
            />
            <Input
              value={pronunciation}
              onChange={(e) => setPronunciation(e.target.value)}
              placeholder="Pronunciation"
            />
            <Input
              value={voice}
              onChange={(e) => setVoice(e.target.value)}
              placeholder="Voice (optional)"
            />
          </div>
          <Button
            variant="primary"
            size="sm"
            disabled={!token.trim()}
            onClick={async () => {
              await api.savePronunciation({
                language,
                token: token.trim(),
                pronunciation: pronunciation.trim(),
                voice: voice.trim() || null,
              });
              setToken("");
              setPronunciation("");
              setVoice("");
              await queryClient.invalidateQueries({ queryKey: ["pronunciations", language] });
            }}
          >
            <Plus className="h-3.5 w-3.5" />
            Save Override
          </Button>

          <div className="max-h-96 divide-y divide-[var(--border)] overflow-y-auto rounded-lg border border-[var(--border)]">
            {overrides.length === 0 ? (
              <div className="p-6 text-center text-xs text-[var(--text-muted)]">
                No overrides saved for &ldquo;{language}&rdquo;.
              </div>
            ) : (
              overrides.map((item, idx) => {
                const tok = String(item.token ?? "");
                return (
                  <div key={`${tok}-${idx}`} className="flex items-center justify-between p-2.5 text-sm">
                    <div className="min-w-0">
                      <span className="font-medium">{tok}</span>
                      <span className="mx-2 text-[var(--text-muted)]">→</span>
                      <span className="font-mono text-xs text-[var(--accent)]">
                        {String(item.pronunciation ?? "")}
                      </span>
                      {item.voice ? <Badge className="ml-2">{String(item.voice)}</Badge> : null}
                    </div>
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={async () => {
                        await api.deletePronunciation(tok, language);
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
        </Card>

        <Card className="p-4 space-y-3">
          <h2 className="text-sm font-semibold">Normalization Pipeline Preview</h2>
          <Textarea
            rows={5}
            value={sampleInput}
            onChange={(e) => setSampleInput(e.target.value)}
          />
          <Button
            variant="secondary"
            size="sm"
            onClick={async () => {
              setNormError(null);
              try {
                const res = await api.previewNormalization(sampleInput);
                setNormalizedOut(res.normalized_text);
              } catch (err) {
                setNormError(err instanceof Error ? err.message : "Normalization failed");
              }
            }}
          >
            <Sparkles className="h-3.5 w-3.5" />
            Test Normalization
          </Button>
          {normError && <div className="text-xs text-red-500">{normError}</div>}
          {normalizedOut !== null && (
            <div className="rounded-lg border border-[var(--border)] bg-[var(--bg)] p-3 font-mono text-xs whitespace-pre-wrap">
              {normalizedOut}
            </div>
          )}
        </Card>
      </div>
    </div>
  );
}
