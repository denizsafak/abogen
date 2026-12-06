import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CheckSquare,
  Play,
  Sliders,
  Sparkles,
  Users,
  Wand2,
} from "lucide-react";
import { api, type ChapterEntry } from "../api/client";
import { Badge, Button, Card, Input, Select, Switch, Textarea, cn } from "../components/ui";

type StudioTab = "chapters" | "speakers" | "overrides" | "output";

export function StudioPage() {
  const { draftId } = useParams<{ draftId: string }>();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [tab, setTab] = useState<StudioTab>("chapters");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [chapters, setChapters] = useState<ChapterEntry[]>([]);
  const [metadata, setMetadata] = useState<Record<string, string>>({});
  const [speakerMode, setSpeakerMode] = useState("single");
  const [speakers, setSpeakers] = useState<Record<string, Record<string, unknown>>>({});
  const [options, setOptions] = useState<Record<string, unknown>>({});
  const [manualOverridesText, setManualOverridesText] = useState("");

  const { data: draft, isLoading } = useQuery({
    queryKey: ["draft", draftId],
    queryFn: () => api.getDraft(draftId!),
    enabled: Boolean(draftId),
  });

  const { data: catalog } = useQuery({
    queryKey: ["voice-catalog"],
    queryFn: api.getVoiceCatalog,
    staleTime: 120_000,
  });

  useEffect(() => {
    if (!draft) return;
    setChapters(draft.chapters ?? []);
    const tags: Record<string, string> = {};
    for (const [k, v] of Object.entries(draft.metadata_tags ?? {})) {
      if (v != null) tags[k] = String(v);
    }
    setMetadata(tags);
    setSpeakerMode(draft.speaker_mode || "single");
    setSpeakers(draft.speakers ?? {});
    setOptions(draft.options ?? {});
    setManualOverridesText(
      (draft.manual_overrides ?? [])
        .map((m) => `${String(m.token ?? "")}=${String(m.pronunciation ?? "")}`)
        .filter((s) => s !== "=")
        .join("\n")
    );
  }, [draft]);

  if (isLoading || !draft) {
    return (
      <div className="mx-auto max-w-6xl py-10 text-center text-sm text-[var(--text-muted)]">
        Loading studio draft...
      </div>
    );
  }

  const totalSelectedChars = chapters
    .filter((c) => c.enabled)
    .reduce((acc, c) => acc + (c.characters || 0), 0);

  const parseManualOverrides = () =>
    manualOverridesText
      .split("\n")
      .map((line) => line.trim())
      .filter((line) => line.includes("="))
      .map((line) => {
        const [token, ...rest] = line.split("=");
        return { token: token.trim(), pronunciation: rest.join("=").trim() };
      })
      .filter((item) => item.token && item.pronunciation);

  const saveDraftState = async () => {
    await api.updateDraft(draft.id, {
      chapters,
      metadata_tags: metadata,
      speaker_mode: speakerMode,
      speakers,
      manual_overrides: parseManualOverrides(),
      options,
    });
    await queryClient.invalidateQueries({ queryKey: ["draft", draft.id] });
  };

  const handleAnalyzeSpeakers = async () => {
    setError(null);
    setBusy("speakers");
    try {
      await saveDraftState();
      const updated = await api.analyzeDraftSpeakers(draft.id);
      const detected = (updated.speaker_analysis?.speakers ?? {}) as Record<
        string,
        Record<string, unknown>
      >;
      setSpeakers((prev) => ({ ...detected, ...prev }));
      if (updated.speaker_analysis?.suggest_multi) {
        setSpeakerMode("multi");
      }
      await queryClient.invalidateQueries({ queryKey: ["draft", draft.id] });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Speaker analysis failed");
    } finally {
      setBusy(null);
    }
  };

  const handleAnalyzeEntities = async () => {
    setError(null);
    setBusy("entities");
    try {
      await saveDraftState();
      await api.analyzeDraftEntities(draft.id);
      await queryClient.invalidateQueries({ queryKey: ["draft", draft.id] });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Entity analysis failed");
    } finally {
      setBusy(null);
    }
  };

  const handleCommit = async () => {
    setError(null);
    setBusy("commit");
    try {
      await saveDraftState();
      const job = await api.commitDraft(draft.id, options);
      await queryClient.invalidateQueries({ queryKey: ["jobs"] });
      navigate(`/jobs/${encodeURIComponent(job.id)}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to enqueue conversion");
      setBusy(null);
    }
  };

  const entityPeople = ((draft.entity_summary?.people as Record<string, unknown>[]) ?? []).slice(0, 30);
  const entityTerms = ((draft.entity_summary?.entities as Record<string, unknown>[]) ?? []).slice(0, 30);

  return (
    <div className="mx-auto max-w-6xl space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <h1 className="text-xl font-semibold tracking-tight">{draft.original_filename}</h1>
            <Badge tone="accent">{draft.source_type.toUpperCase()}</Badge>
          </div>
          <p className="text-xs text-[var(--text-muted)]">
            {draft.is_subtitle || draft.is_timestamp_text
              ? `${draft.subtitle_count} timed entries`
              : `${chapters.length} chapters · ${totalSelectedChars.toLocaleString()} selected characters`}
          </p>
        </div>

        <div className="flex items-center gap-2">
          <Button variant="secondary" disabled={busy !== null} onClick={() => void saveDraftState()}>
            Save Draft
          </Button>
          <Button variant="primary" disabled={busy !== null} onClick={() => void handleCommit()}>
            <Play className="h-4 w-4" />
            {busy === "commit" ? "Starting..." : "Start Conversion"}
          </Button>
        </div>
      </div>

      {error && (
        <div className="rounded-xl border border-red-500/30 bg-red-500/10 px-4 py-2.5 text-sm text-red-500">
          {error}
        </div>
      )}

      {/* Tabs */}
      <div className="flex flex-wrap gap-1 border-b border-[var(--border)] pb-2">
        {(
          [
            { id: "chapters", label: "Chapters & Metadata", icon: CheckSquare },
            { id: "speakers", label: "Multi-Speaker", icon: Users },
            { id: "overrides", label: "Pronunciations & Substitutions", icon: Wand2 },
            { id: "output", label: "Output & Timing", icon: Sliders },
          ] as const
        ).map((item) => {
          const Icon = item.icon;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => setTab(item.id)}
              className={cn(
                "inline-flex items-center gap-2 rounded-lg px-3 py-1.5 text-sm font-medium cursor-pointer",
                tab === item.id
                  ? "bg-[var(--accent-soft)] text-[var(--accent)]"
                  : "text-[var(--text-muted)] hover:bg-[var(--surface-elevated)]"
              )}
            >
              <Icon className="h-4 w-4" />
              {item.label}
            </button>
          );
        })}
      </div>

      {tab === "chapters" && (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
          <Card className="p-4 lg:col-span-2 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-semibold">Chapters ({chapters.length})</h2>
              <div className="flex gap-1.5">
                <Button
                  size="sm"
                  onClick={() => setChapters((c) => c.map((x) => ({ ...x, enabled: true })))}
                >
                  Select All
                </Button>
                <Button
                  size="sm"
                  onClick={() => setChapters((c) => c.map((x) => ({ ...x, enabled: false })))}
                >
                  None
                </Button>
                <Button
                  size="sm"
                  onClick={() => setChapters((c) => c.map((x) => ({ ...x, enabled: !x.enabled })))}
                >
                  Invert
                </Button>
              </div>
            </div>

            {chapters.length === 0 ? (
              <p className="py-8 text-center text-sm text-[var(--text-muted)]">
                Timed subtitle/script source ({draft.subtitle_count} entries). Adjust options in Output &amp; Timing.
              </p>
            ) : (
              <div className="max-h-[540px] divide-y divide-[var(--border)] overflow-y-auto rounded-lg border border-[var(--border)]">
                {chapters.map((ch, idx) => (
                  <div key={ch.id || idx} className="flex items-center gap-3 p-2.5">
                    <input
                      type="checkbox"
                      checked={ch.enabled}
                      onChange={(e) =>
                        setChapters((prev) =>
                          prev.map((item, i) =>
                            i === idx ? { ...item, enabled: e.target.checked } : item
                          )
                        )
                      }
                    />
                    <Input
                      value={ch.title}
                      onChange={(e) =>
                        setChapters((prev) =>
                          prev.map((item, i) =>
                            i === idx ? { ...item, title: e.target.value } : item
                          )
                        )
                      }
                      className="h-8 flex-1 text-xs"
                    />
                    <Select
                      value={ch.voice || ""}
                      onChange={(e) =>
                        setChapters((prev) =>
                          prev.map((item, i) =>
                            i === idx ? { ...item, voice: e.target.value || null } : item
                          )
                        )
                      }
                      className="h-8 w-40 text-xs"
                    >
                      <option value="">Default voice</option>
                      {(catalog?.kokoro ?? []).map((v) => (
                        <option key={v.id} value={v.id}>
                          {v.display_name}
                        </option>
                      ))}
                    </Select>
                    <span className="w-16 text-right font-mono text-xs text-[var(--text-muted)]">
                      {ch.characters.toLocaleString()}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </Card>

          <Card className="p-4 space-y-3">
            <h2 className="text-sm font-semibold">Audiobook Metadata</h2>
            {["title", "artist", "album", "year", "genre"].map((field) => (
              <label key={field} className="block space-y-1">
                <span className="text-xs font-medium capitalize text-[var(--text-muted)]">
                  {field}
                </span>
                <Input
                  value={metadata[field] ?? ""}
                  onChange={(e) => setMetadata((m) => ({ ...m, [field]: e.target.value }))}
                />
              </label>
            ))}
          </Card>
        </div>
      )}

      {tab === "speakers" && (
        <Card className="p-4 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <span className="text-sm font-medium">Multi-Speaker Mode</span>
              <Switch
                checked={speakerMode === "multi"}
                onChange={(v) => setSpeakerMode(v ? "multi" : "single")}
              />
            </div>
            <Button
              variant="secondary"
              disabled={busy !== null}
              onClick={() => void handleAnalyzeSpeakers()}
            >
              <Sparkles className="h-4 w-4" />
              {busy === "speakers" ? "Analyzing..." : "Analyze Dialogue Speakers"}
            </Button>
          </div>

          {Object.keys(speakers).length === 0 ? (
            <p className="py-6 text-center text-sm text-[var(--text-muted)]">
              Click &ldquo;Analyze Dialogue Speakers&rdquo; to detect speakers and assign per-character voices.
            </p>
          ) : (
            <div className="divide-y divide-[var(--border)] rounded-lg border border-[var(--border)]">
              {Object.entries(speakers).map(([sid, info]) => (
                <div key={sid} className="flex flex-wrap items-center justify-between gap-3 p-3">
                  <div>
                    <div className="text-sm font-medium">{String(info.label ?? sid)}</div>
                    <div className="text-xs text-[var(--text-muted)]">
                      Gender: {String(info.gender ?? "unknown")} · Mentions:{" "}
                      {String(info.count ?? 0)}
                    </div>
                  </div>
                  <Select
                    value={String(info.voice ?? "")}
                    onChange={(e) =>
                      setSpeakers((prev) => ({
                        ...prev,
                        [sid]: { ...info, voice: e.target.value },
                      }))
                    }
                    className="w-56"
                  >
                    <option value="">Default voice</option>
                    {(catalog?.kokoro ?? []).map((v) => (
                      <option key={v.id} value={v.id}>
                        {v.display_name} ({v.gender})
                      </option>
                    ))}
                  </Select>
                </div>
              ))}
            </div>
          )}
        </Card>
      )}

      {tab === "overrides" && (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <Card className="p-4 space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold">Manual Pronunciation Overrides</h2>
            </div>
            <p className="text-xs text-[var(--text-muted)]">
              One rule per line in <code className="font-mono">word=pronunciation</code> format.
            </p>
            <Textarea
              rows={7}
              value={manualOverridesText}
              onChange={(e) => setManualOverridesText(e.target.value)}
              placeholder="Acheron=Ack-uh-ron"
            />
            <div className="border-t border-[var(--border)] pt-3 space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-sm font-medium">Enable Word Substitutions</span>
                <Switch
                  checked={Boolean(options.word_substitutions_enabled)}
                  onChange={(v) => setOptions((o) => ({ ...o, word_substitutions_enabled: v }))}
                />
              </div>
              {Boolean(options.word_substitutions_enabled) && (
                <Textarea
                  rows={5}
                  value={String(options.word_substitutions_list ?? "")}
                  onChange={(e) =>
                    setOptions((o) => ({ ...o, word_substitutions_list: e.target.value }))
                  }
                  placeholder="Dr.=Doctor"
                />
              )}
            </div>
          </Card>

          <Card className="p-4 space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold">Detected Entities (NER)</h2>
              <Button
                size="sm"
                variant="secondary"
                disabled={busy !== null}
                onClick={() => void handleAnalyzeEntities()}
              >
                {busy === "entities" ? "Scanning..." : "Scan Entities"}
              </Button>
            </div>
            {entityPeople.length === 0 && entityTerms.length === 0 ? (
              <p className="py-6 text-center text-xs text-[var(--text-muted)]">
                Run entity scan to inspect names and specialized terms in this book.
              </p>
            ) : (
              <div className="max-h-72 overflow-y-auto space-y-2 text-xs">
                {[...entityPeople, ...entityTerms].map((item, i) => (
                  <div
                    key={i}
                    className="flex items-center justify-between rounded-lg border border-[var(--border)] px-3 py-1.5"
                  >
                    <span className="font-medium">{String(item.label ?? "")}</span>
                    <Badge>{String(item.count ?? 1)}x</Badge>
                  </div>
                ))}
              </div>
            )}
          </Card>
        </div>
      )}

      {tab === "output" && (
        <Card className="p-4 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          <label className="space-y-1">
            <span className="text-xs font-medium text-[var(--text-muted)]">Output Format</span>
            <Select
              value={String(options.output_format ?? "wav")}
              onChange={(e) => setOptions((o) => ({ ...o, output_format: e.target.value }))}
            >
              {["wav", "mp3", "flac", "opus", "m4b"].map((f) => (
                <option key={f} value={f}>
                  {f.toUpperCase()}
                </option>
              ))}
            </Select>
          </label>

          <label className="space-y-1">
            <span className="text-xs font-medium text-[var(--text-muted)]">
              Silence Between Chapters (s)
            </span>
            <Input
              type="number"
              step="0.5"
              min="0"
              value={String(options.silence_between_chapters ?? 2.0)}
              onChange={(e) =>
                setOptions((o) => ({ ...o, silence_between_chapters: Number(e.target.value) }))
              }
            />
          </label>

          <label className="space-y-1">
            <span className="text-xs font-medium text-[var(--text-muted)]">
              Chapter Intro Delay (s)
            </span>
            <Input
              type="number"
              step="0.25"
              min="0"
              value={String(options.chapter_intro_delay ?? 0.5)}
              onChange={(e) =>
                setOptions((o) => ({ ...o, chapter_intro_delay: Number(e.target.value) }))
              }
            />
          </label>

          {[
            ["save_chapters_separately", "Save chapters separately"],
            ["merge_chapters_at_end", "Merge chapters at end"],
            ["save_as_project", "Save as project folder"],
            ["generate_epub3", "Generate EPUB 3 package"],
            ["read_title_intro", "Read title intro"],
            ["read_closing_outro", "Read closing outro"],
            ["use_silent_gaps", "Use silent gaps (subtitles)"],
          ].map(([key, label]) => (
            <div key={key} className="flex items-center justify-between rounded-lg border border-[var(--border)] px-3 py-2">
              <span className="text-sm">{label}</span>
              <Switch
                checked={Boolean(options[key] ?? (key === "merge_chapters_at_end" || key === "read_closing_outro"))}
                onChange={(v) => setOptions((o) => ({ ...o, [key]: v }))}
              />
            </div>
          ))}
        </Card>
      )}
    </div>
  );
}
