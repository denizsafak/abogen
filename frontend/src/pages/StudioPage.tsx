import { useMemo, useRef, useState, useEffect } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CheckSquare,
  ChevronDown,
  ChevronRight,
  ImagePlus,
  Play,
  Plus,
  Sliders,
  Sparkles,
  Users,
  Volume2,
  Wand2,
} from "lucide-react";
import { api, type ChapterEntry } from "../api/client";
import { Badge, Button, Card, Input, ModelPicker, Select, Switch, Textarea, cn } from "../components/ui";
import { useAudioDock } from "../lib/audio";

type StudioTab = "chapters" | "speakers" | "overrides" | "output";

export function StudioPage() {
  const { draftId } = useParams<{ draftId: string }>();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { playWavBlob } = useAudioDock();
  const coverInputRef = useRef<HTMLInputElement | null>(null);

  const [tab, setTab] = useState<StudioTab>("chapters");
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [chapters, setChapters] = useState<ChapterEntry[]>([]);
  const [chapterSearch, setChapterSearch] = useState("");
  const [expandedChapterId, setExpandedChapterId] = useState<string | null>(null);
  const [metadata, setMetadata] = useState<Record<string, string>>({});
  const [speakerMode, setSpeakerMode] = useState("single");
  const [speakers, setSpeakers] = useState<Record<string, Record<string, unknown>>>({});
  const [chunks, setChunks] = useState<Record<string, unknown>[]>([]);
  const [options, setOptions] = useState<Record<string, unknown>>({});
  const [manualOverridesText, setManualOverridesText] = useState("");
  const [presetName, setPresetName] = useState("");
  const [coverStamp, setCoverStamp] = useState(0);

  const { data: draft, isLoading } = useQuery({
    queryKey: ["draft", draftId],
    queryFn: () => api.getDraft(draftId!),
    enabled: Boolean(draftId),
  });

  const { data: providersData } = useQuery({
    queryKey: ["providers"],
    queryFn: api.getProviders,
    staleTime: 60_000,
  });

  const { data: profilesData } = useQuery({
    queryKey: ["voice-profiles"],
    queryFn: api.getVoiceProfiles,
  });

  const { data: speakerConfigsData } = useQuery({
    queryKey: ["speaker-configs"],
    queryFn: api.getSpeakerConfigs,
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
    setChunks(draft.chunks ?? []);
    setOptions(draft.options ?? {});
    setManualOverridesText(
      (draft.manual_overrides ?? [])
        .map((m) => `${String(m.token ?? "")}=${String(m.pronunciation ?? "")}`)
        .filter((s) => s !== "=")
        .join("\n")
    );
  }, [draft]);

  const providers = providersData?.providers ?? [];
  const activeProviderId = String(
    options.tts_provider || providersData?.default_provider || "kokoro"
  );
  const activeProviderMeta =
    providers.find((p) => p.id === activeProviderId) ?? providers[0];

  const allVoiceOptions = useMemo(() => {
    const out: { value: string; label: string }[] = [];
    for (const name of Object.keys(profilesData?.profiles ?? {})) {
      out.push({ value: `profile:${name}`, label: `Profile · ${name}` });
    }
    for (const p of providers) {
      for (const v of p.voices) {
        out.push({
          value: v.id,
          label: `${p.name} · ${v.display_name || v.id}`,
        });
      }
    }
    return out;
  }, [profilesData, providers]);

  if (isLoading || !draft) {
    return (
      <div className="mx-auto max-w-6xl py-16 text-center text-sm text-[var(--text-muted)]">
        Loading workspace draft...
      </div>
    );
  }

  const totalSelectedChars = chapters
    .filter((c) => c.enabled)
    .reduce((acc, c) => acc + (c.characters || 0), 0);

  const filteredChapters = chapters.filter((ch) =>
    !chapterSearch.trim()
      ? true
      : ch.title.toLowerCase().includes(chapterSearch.trim().toLowerCase())
  );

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
      chunks,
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
      setChunks(updated.chunks ?? []);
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
      setError(err instanceof Error ? err.message : "Entity scan failed");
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
      setError(err instanceof Error ? err.message : "Failed to start conversion");
      setBusy(null);
    }
  };

  const handleAddEntityOverride = (term: string) => {
    const clean = term.trim();
    if (!clean) return;
    setManualOverridesText((prev) => {
      const existing = prev.split("\n").map((l) => l.split("=")[0]?.trim());
      if (existing.includes(clean)) return prev;
      return prev.trim() ? `${prev.trimEnd()}\n${clean}=${clean}` : `${clean}=${clean}`;
    });
    setNotice(`Added "${clean}" to manual pronunciation rules.`);
  };

  const entityPeople = ((draft.entity_summary?.people as Record<string, unknown>[]) ?? []).slice(0, 40);
  const entityTerms = ((draft.entity_summary?.entities as Record<string, unknown>[]) ?? []).slice(0, 40);
  const speakerConfigs = speakerConfigsData?.configs ?? {};

  return (
    <div className="mx-auto max-w-6xl space-y-5">
      {/* Studio Sticky Header */}
      <div className="flex flex-wrap items-center justify-between gap-4 border-b border-[var(--border)] pb-4">
        <div className="flex items-center gap-3.5 min-w-0">
          <div className="relative h-14 w-11 shrink-0 overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--surface-elevated)] flex items-center justify-center">
            {draft.cover_image_path ? (
              <img
                src={`/api/drafts/${encodeURIComponent(draft.id)}/cover?v=${coverStamp}`}
                alt="Cover"
                className="h-full w-full object-cover"
              />
            ) : (
              <ImagePlus className="h-4 w-4 text-[var(--text-muted)]" />
            )}
            <button
              type="button"
              onClick={() => coverInputRef.current?.click()}
              title="Upload custom cover art"
              className="absolute inset-0 bg-black/0 hover:bg-black/35 transition-colors cursor-pointer"
            />
            <input
              ref={coverInputRef}
              type="file"
              accept="image/png,image/jpeg,image/webp"
              className="hidden"
              onChange={async (e) => {
                const f = e.target.files?.[0];
                if (!f) return;
                try {
                  await api.uploadDraftCover(draft.id, f);
                  setCoverStamp((c) => c + 1);
                  await queryClient.invalidateQueries({ queryKey: ["draft", draft.id] });
                  setNotice("Cover image updated.");
                } catch (err) {
                  setError(err instanceof Error ? err.message : "Failed to upload cover");
                }
              }}
            />
          </div>

          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <h1 className="truncate text-lg font-semibold tracking-tight">
                {draft.original_filename}
              </h1>
              <Badge>{draft.source_type.toUpperCase()}</Badge>
            </div>
            <p className="text-xs text-[var(--text-muted)]">
              {draft.is_subtitle || draft.is_timestamp_text
                ? `${draft.subtitle_count} timed cues`
                : `${chapters.filter((c) => c.enabled).length}/${chapters.length} chapters · ${totalSelectedChars.toLocaleString()} characters`}
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {providers.length > 0 && (
            <ModelPicker
              compact
              providers={providers.map((p) => ({
                id: p.id,
                name: p.name,
                description: p.description,
                version: p.version,
                source: p.source,
                voiceCount: p.voices.length,
              }))}
              value={activeProviderId}
              onChange={(id) => {
                const meta = providers.find((p) => p.id === id);
                setOptions((o) => ({
                  ...o,
                  tts_provider: id,
                  voice: meta?.default_voice || o.voice,
                }));
              }}
              onManageModels={() => navigate("/models")}
            />
          )}
          <Button
            variant="secondary"
            disabled={busy !== null}
            onClick={async () => {
              setBusy("save");
              await saveDraftState();
              setBusy(null);
              setNotice("Draft saved.");
            }}
          >
            {busy === "save" ? "Saving..." : "Save Draft"}
          </Button>
          <Button variant="primary" disabled={busy !== null} onClick={() => void handleCommit()}>
            <Play className="h-4 w-4" />
            {busy === "commit" ? "Starting..." : "Start Conversion"}
          </Button>
        </div>
      </div>

      {notice && (
        <div className="rounded-2xl border border-emerald-500/30 bg-emerald-500/10 px-4 py-2.5 text-xs text-emerald-600 dark:text-emerald-400">
          {notice}
        </div>
      )}
      {error && (
        <div className="rounded-2xl border border-red-500/30 bg-red-500/10 px-4 py-2.5 text-xs text-red-500">
          {error}
        </div>
      )}

      {/* Pill Navigation Tabs */}
      <div className="flex flex-wrap gap-1.5">
        {(
          [
            { id: "chapters", label: "Chapters & Metadata", icon: CheckSquare },
            { id: "speakers", label: "Speakers & Dialogue", icon: Users },
            { id: "overrides", label: "Pronunciations & NER", icon: Wand2 },
            { id: "output", label: "Model & Output", icon: Sliders },
          ] as const
        ).map((item) => {
          const Icon = item.icon;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => setTab(item.id)}
              className={cn(
                "inline-flex items-center gap-2 rounded-full px-3.5 py-1.5 text-xs font-medium transition-colors cursor-pointer",
                tab === item.id
                  ? "bg-[var(--accent)] text-[var(--accent-ink)]"
                  : "bg-[var(--surface-elevated)] text-[var(--text-muted)] hover:text-[var(--text)]"
              )}
            >
              <Icon className="h-3.5 w-3.5" />
              {item.label}
            </button>
          );
        })}
      </div>

      {tab === "chapters" && (
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
          <Card className="p-4 lg:col-span-2 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <h2 className="text-sm font-semibold">Chapters ({chapters.length})</h2>
                <Input
                  value={chapterSearch}
                  onChange={(e) => setChapterSearch(e.target.value)}
                  placeholder="Filter chapters..."
                  className="h-8 w-44 text-xs"
                />
              </div>
              <div className="flex gap-1.5">
                <Button
                  size="sm"
                  onClick={() => setChapters((c) => c.map((x) => ({ ...x, enabled: true })))}
                >
                  All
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

            {filteredChapters.length === 0 ? (
              <p className="py-10 text-center text-sm text-[var(--text-muted)]">
                {draft.subtitle_count > 0
                  ? `Timed subtitle/script source (${draft.subtitle_count} cues). Adjust options under Model & Output.`
                  : "No matching chapters."}
              </p>
            ) : (
              <div className="max-h-[560px] divide-y divide-[var(--border)] overflow-y-auto rounded-xl border border-[var(--border)]">
                {filteredChapters.map((ch) => {
                  const idx = chapters.findIndex((item) => item.id === ch.id);
                  const isOpen = expandedChapterId === ch.id;
                  return (
                    <div key={ch.id || idx} className="p-2.5 space-y-2">
                      <div className="flex items-center gap-2.5">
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
                        <button
                          type="button"
                          onClick={() => setExpandedChapterId(isOpen ? null : ch.id)}
                          className="text-[var(--text-muted)] hover:text-[var(--text)] cursor-pointer"
                          title="Edit chapter text"
                        >
                          {isOpen ? (
                            <ChevronDown className="h-4 w-4" />
                          ) : (
                            <ChevronRight className="h-4 w-4" />
                          )}
                        </button>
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
                          className="h-8 w-44 text-xs"
                        >
                          <option value="">Default voice</option>
                          {allVoiceOptions.map((v) => (
                            <option key={v.value} value={v.value}>
                              {v.label}
                            </option>
                          ))}
                        </Select>
                        <span className="w-16 text-right font-mono text-[11px] text-[var(--text-muted)]">
                          {ch.characters.toLocaleString()}
                        </span>
                      </div>

                      {isOpen && (
                        <Textarea
                          rows={6}
                          value={ch.text}
                          onChange={(e) =>
                            setChapters((prev) =>
                              prev.map((item, i) =>
                                i === idx
                                  ? {
                                      ...item,
                                      text: e.target.value,
                                      characters: e.target.value.length,
                                    }
                                  : item
                              )
                            )
                          }
                          className="text-xs leading-relaxed"
                        />
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </Card>

          <Card className="p-4 space-y-3 h-fit">
            <h2 className="text-sm font-semibold">Audiobook Metadata</h2>
            {["title", "artist", "album", "series", "series_index", "year", "genre"].map((field) => (
              <label key={field} className="block space-y-1">
                <span className="text-xs font-medium capitalize text-[var(--text-muted)]">
                  {field.replace("_", " ")}
                </span>
                <Input
                  value={metadata[field] ?? ""}
                  onChange={(e) => setMetadata((m) => ({ ...m, [field]: e.target.value }))}
                />
              </label>
            ))}
            <label className="block space-y-1">
              <span className="text-xs font-medium text-[var(--text-muted)]">Description</span>
              <Textarea
                rows={3}
                value={metadata.description ?? ""}
                onChange={(e) => setMetadata((m) => ({ ...m, description: e.target.value }))}
              />
            </label>
          </Card>
        </div>
      )}

      {tab === "speakers" && (
        <div className="space-y-4">
          <Card className="p-4 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-3">
                <span className="text-sm font-medium">Multi-Speaker Narration</span>
                <Switch
                  checked={speakerMode === "multi"}
                  onChange={(v) => setSpeakerMode(v ? "multi" : "single")}
                />
              </div>

              <div className="flex flex-wrap items-center gap-2">
                {Object.keys(speakerConfigs).length > 0 && (
                  <Select
                    defaultValue=""
                    onChange={(e) => {
                      const cfg = speakerConfigs[e.target.value];
                      if (cfg && typeof cfg.speakers === "object" && cfg.speakers !== null) {
                        setSpeakers(cfg.speakers as Record<string, Record<string, unknown>>);
                        setNotice(`Applied speaker preset "${e.target.value}".`);
                      }
                    }}
                    className="h-8 w-44 text-xs"
                  >
                    <option value="">Load preset...</option>
                    {Object.keys(speakerConfigs).map((name) => (
                      <option key={name} value={name}>
                        {name}
                      </option>
                    ))}
                  </Select>
                )}

                <Button
                  size="sm"
                  variant="secondary"
                  disabled={busy !== null}
                  onClick={() => void handleAnalyzeSpeakers()}
                >
                  <Sparkles className="h-3.5 w-3.5" />
                  {busy === "speakers" ? "Analyzing..." : "Detect Speakers"}
                </Button>
              </div>
            </div>

            {Object.keys(speakers).length === 0 ? (
              <p className="py-6 text-center text-sm text-[var(--text-muted)]">
                Click &ldquo;Detect Speakers&rdquo; to scan dialogue and assign distinct voices to each character.
              </p>
            ) : (
              <>
                <div className="divide-y divide-[var(--border)] rounded-xl border border-[var(--border)]">
                  {Object.entries(speakers).map(([sid, info]) => {
                    const currentVoice = String(info.voice ?? "");
                    return (
                      <div key={sid} className="flex flex-wrap items-center justify-between gap-3 p-3">
                        <div>
                          <div className="text-sm font-medium">{String(info.label ?? sid)}</div>
                          <div className="text-xs text-[var(--text-muted)]">
                            Gender: {String(info.gender ?? "unknown")} · Lines:{" "}
                            {String(info.count ?? 0)}
                          </div>
                        </div>
                        <div className="flex items-center gap-2">
                          <Select
                            value={currentVoice}
                            onChange={(e) =>
                              setSpeakers((prev) => ({
                                ...prev,
                                [sid]: { ...info, voice: e.target.value },
                              }))
                            }
                            className="w-56"
                          >
                            <option value="">Default voice</option>
                            {allVoiceOptions.map((v) => (
                              <option key={v.value} value={v.value}>
                                {v.label}
                              </option>
                            ))}
                          </Select>
                          {currentVoice && (
                            <Button
                              size="sm"
                              onClick={async () => {
                                const blob = await api.previewVoice({
                                  text: `Hello, I am speaking as ${String(info.label ?? sid)}.`,
                                  voice: currentVoice,
                                  tts_provider: activeProviderId,
                                });
                                playWavBlob(blob, String(info.label ?? sid), currentVoice);
                              }}
                            >
                              <Volume2 className="h-3.5 w-3.5" />
                            </Button>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>

                <div className="flex flex-wrap items-center gap-2 border-t border-[var(--border)] pt-3">
                  <Input
                    value={presetName}
                    onChange={(e) => setPresetName(e.target.value)}
                    placeholder="Save speaker cast as preset..."
                    className="max-w-xs"
                  />
                  <Button
                    size="sm"
                    disabled={!presetName.trim()}
                    onClick={async () => {
                      await api.saveSpeakerConfig(presetName.trim(), {
                        name: presetName.trim(),
                        language: String(options.language ?? "en-US"),
                        speakers,
                        version: 1,
                      });
                      setPresetName("");
                      await queryClient.invalidateQueries({ queryKey: ["speaker-configs"] });
                      setNotice("Speaker preset saved.");
                    }}
                  >
                    Save Cast Preset
                  </Button>
                </div>
              </>
            )}
          </Card>

          {chunks.length > 0 && (
            <Card className="p-4 space-y-3">
              <h2 className="text-sm font-semibold">
                Dialogue Segments ({chunks.length})
              </h2>
              <div className="max-h-72 divide-y divide-[var(--border)] overflow-y-auto rounded-xl border border-[var(--border)]">
                {chunks.slice(0, 80).map((chunk, idx) => (
                  <div key={idx} className="flex items-center justify-between gap-3 p-2.5 text-xs">
                    <p className="flex-1 line-clamp-2 text-[var(--text)]">
                      {String(chunk.text ?? "")}
                    </p>
                    <Select
                      value={String(chunk.speaker ?? "")}
                      onChange={(e) =>
                        setChunks((prev) =>
                          prev.map((c, i) => (i === idx ? { ...c, speaker: e.target.value } : c))
                        )
                      }
                      className="h-8 w-40 text-xs"
                    >
                      <option value="">Narrator / Default</option>
                      {Object.entries(speakers).map(([sid, s]) => (
                        <option key={sid} value={sid}>
                          {String(s.label ?? sid)}
                        </option>
                      ))}
                    </Select>
                  </div>
                ))}
              </div>
            </Card>
          )}
        </div>
      )}

      {tab === "overrides" && (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <Card className="p-4 space-y-3">
            <h2 className="text-sm font-semibold">Manual Pronunciations &amp; Word Substitutions</h2>
            <p className="text-xs text-[var(--text-muted)]">
              Add one rule per line in <code className="font-mono">word=pronunciation</code> format.
            </p>
            <Textarea
              rows={6}
              value={manualOverridesText}
              onChange={(e) => setManualOverridesText(e.target.value)}
              placeholder="Acheron=Ack-uh-ron"
            />
            <div className="border-t border-[var(--border)] pt-3 space-y-3">
              <div className="flex items-center justify-between">
                <span className="text-sm font-medium">Enable Word Substitutions</span>
                <Switch
                  checked={Boolean(options.word_substitutions_enabled)}
                  onChange={(v) => setOptions((o) => ({ ...o, word_substitutions_enabled: v }))}
                />
              </div>
              {Boolean(options.word_substitutions_enabled) && (
                <>
                  <Textarea
                    rows={4}
                    value={String(options.word_substitutions_list ?? "")}
                    onChange={(e) =>
                      setOptions((o) => ({ ...o, word_substitutions_list: e.target.value }))
                    }
                    placeholder="Dr.|Doctor"
                  />
                  <div className="grid grid-cols-2 gap-2 text-xs">
                    {[
                      ["case_sensitive_substitutions", "Case-sensitive match"],
                      ["replace_caps", "Expand ALL CAPS words"],
                      ["replace_numerals", "Convert numerals to words"],
                      ["fix_punctuation", "Fix nonstandard punctuation"],
                    ].map(([key, label]) => (
                      <label key={key} className="flex items-center gap-2">
                        <input
                          type="checkbox"
                          checked={Boolean(options[key])}
                          onChange={(e) => setOptions((o) => ({ ...o, [key]: e.target.checked }))}
                        />
                        <span>{label}</span>
                      </label>
                    ))}
                  </div>
                </>
              )}
            </div>
          </Card>

          <Card className="p-4 space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold">Detected Names &amp; Terms (NER)</h2>
              <Button
                size="sm"
                variant="secondary"
                disabled={busy !== null}
                onClick={() => void handleAnalyzeEntities()}
              >
                {busy === "entities" ? "Scanning..." : "Scan Book"}
              </Button>
            </div>
            {entityPeople.length === 0 && entityTerms.length === 0 ? (
              <p className="py-8 text-center text-xs text-[var(--text-muted)]">
                Scan the book to discover character names and technical terms, then click + Override.
              </p>
            ) : (
              <div className="max-h-96 overflow-y-auto space-y-1.5 text-xs">
                {[...entityPeople, ...entityTerms].map((item, i) => {
                  const label = String(item.label ?? "");
                  return (
                    <div
                      key={i}
                      className="flex items-center justify-between rounded-xl border border-[var(--border)] px-3 py-1.5"
                    >
                      <div className="min-w-0 flex items-center gap-2">
                        <span className="truncate font-medium">{label}</span>
                        <Badge>{String(item.count ?? 1)}x</Badge>
                      </div>
                      <Button size="sm" variant="ghost" onClick={() => handleAddEntityOverride(label)}>
                        <Plus className="h-3 w-3" />
                        Override
                      </Button>
                    </div>
                  );
                })}
              </div>
            )}
          </Card>
        </div>
      )}

      {tab === "output" && (
        <Card className="p-5 space-y-5">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
            <label className="space-y-1">
              <span className="text-xs font-medium text-[var(--text-muted)]">AI Voice Model</span>
              <Select
                value={activeProviderId}
                onChange={(e) => {
                  const meta = providers.find((p) => p.id === e.target.value);
                  setOptions((o) => ({
                    ...o,
                    tts_provider: e.target.value,
                    voice: meta?.default_voice || o.voice,
                  }));
                }}
              >
                {providers.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </Select>
            </label>

            <label className="space-y-1">
              <span className="text-xs font-medium text-[var(--text-muted)]">Default Voice</span>
              <Select
                value={String(options.voice ?? activeProviderMeta?.default_voice ?? "")}
                onChange={(e) => setOptions((o) => ({ ...o, voice: e.target.value }))}
              >
                {allVoiceOptions.map((v) => (
                  <option key={v.value} value={v.value}>
                    {v.label}
                  </option>
                ))}
              </Select>
            </label>

            <label className="space-y-1">
              <span className="text-xs font-medium text-[var(--text-muted)]">Output Format</span>
              <Select
                value={String(options.output_format ?? "m4b")}
                onChange={(e) => setOptions((o) => ({ ...o, output_format: e.target.value }))}
              >
                {["m4b", "mp3", "wav", "flac", "opus"].map((f) => (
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

            <label className="space-y-1">
              <span className="text-xs font-medium text-[var(--text-muted)]">
                Subtitle Speed Adjustment
              </span>
              <Select
                value={String(options.subtitle_speed_method ?? "tts")}
                onChange={(e) =>
                  setOptions((o) => ({ ...o, subtitle_speed_method: e.target.value }))
                }
              >
                <option value="tts">TTS Regeneration (higher quality)</option>
                <option value="ffmpeg">FFmpeg Time-Stretch (faster)</option>
              </Select>
            </label>
          </div>

          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
            {[
              ["save_chapters_separately", "Save chapters separately"],
              ["merge_chapters_at_end", "Merge chapters into one file"],
              ["save_as_project", "Save inside project folder"],
              ["generate_epub3", "Generate synchronized EPUB 3"],
              ["read_title_intro", "Read book title intro"],
              ["read_closing_outro", "Read closing outro"],
              ["use_silent_gaps", "Use silent gaps (subtitles)"],
              ["use_gpu", "Use GPU acceleration"],
            ].map(([key, label]) => (
              <div
                key={key}
                className="flex items-center justify-between rounded-xl border border-[var(--border)] px-3 py-2.5"
              >
                <span className="text-xs font-medium">{label}</span>
                <Switch
                  checked={Boolean(
                    options[key] ??
                      (key === "merge_chapters_at_end" ||
                        key === "read_closing_outro" ||
                        key === "use_gpu")
                  )}
                  onChange={(v) => setOptions((o) => ({ ...o, [key]: v }))}
                />
              </div>
            ))}
          </div>
        </Card>
      )}
    </div>
  );
}
