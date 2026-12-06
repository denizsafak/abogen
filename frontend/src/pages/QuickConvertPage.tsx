import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowUp,
  BookOpen,
  ChevronDown,
  ChevronUp,
  FileText,
  FolderOpen,
  Headphones,
  Layers,
  Paperclip,
  SlidersHorizontal,
  Sparkles,
  Volume2,
  X,
} from "lucide-react";
import { api } from "../api/client";
import { FileBrowserModal } from "../components/FileBrowserModal";
import { ApiProviderModal } from "../components/models/ApiProviderModal";
import { ModelPicker } from "../components/models/ModelPicker";
import { Badge, Button, Input, Select, StatusDot, cn } from "../components/ui";
import { useAudioDock } from "../lib/audio";
import { getPlatformBridge } from "../lib/bridge";

const LANGUAGES = [
  { code: "en-US", label: "English (US)" },
  { code: "en-GB", label: "English (UK)" },
  { code: "es", label: "Spanish" },
  { code: "fr", label: "French" },
  { code: "de", label: "German" },
  { code: "it", label: "Italian" },
  { code: "pt-BR", label: "Portuguese (BR)" },
  { code: "ja", label: "Japanese" },
  { code: "zh", label: "Chinese" },
  { code: "hi", label: "Hindi" },
];

const OUTPUT_FORMATS = [
  { value: "m4b", label: "M4B (Book)" },
  { value: "mp3", label: "MP3" },
  { value: "wav", label: "WAV" },
  { value: "flac", label: "FLAC" },
  { value: "opus", label: "OPUS" },
];

const SUBTITLE_MODES = [
  { value: "Sentence", label: "Sentence Sync (Recommended)" },
  { value: "Sentence + Comma", label: "Phrase Sync" },
  { value: "Sentence + Highlighting", label: "Word-by-Word Karaoke" },
  { value: "Line", label: "Line by Line" },
  { value: "Disabled", label: "Off (Audio only)" },
];

type SelectedSource =
  | { kind: "upload"; file: File; name: string }
  | { kind: "path"; path: string; name: string };

export function QuickConvertPage() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const queryClient = useQueryClient();
  const bridge = getPlatformBridge();
  const { playWavBlob } = useAudioDock();
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const [sources, setSources] = useState<SelectedSource[]>([]);
  const [dragOver, setDragOver] = useState(false);

  const [directTitle, setDirectTitle] = useState("");
  const [directText, setDirectText] = useState("");

  const [provider, setProvider] = useState("kokoro");
  const [modelId, setModelId] = useState("kokoro-82m");
  const [language, setLanguage] = useState("en-US");
  const [voice, setVoice] = useState("af_heart");
  const [speed, setSpeed] = useState(1.0);
  const [supertonicSteps, setSupertonicSteps] = useState(5);
  const [outputFormat, setOutputFormat] = useState("m4b");
  const [subtitleMode, setSubtitleMode] = useState("Sentence");
  const [subtitleFormat, setSubtitleFormat] = useState("srt");
  const [saveMode, setSaveMode] = useState("save_next_to_input");
  const [outputFolder, setOutputFolder] = useState("");
  const [useGpu, setUseGpu] = useState(true);
  const [generateEpub3, setGenerateEpub3] = useState(false);
  const [listenLiveOnStart, setListenLiveOnStart] = useState(true);
  const [showOptions, setShowOptions] = useState(false);

  const [browserOpen, setBrowserOpen] = useState<"file" | "folder" | null>(null);
  const [addApiOpen, setAddApiOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [previewBusy, setPreviewBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const draftId = searchParams.get("draft");
    if (draftId) {
      navigate(`/studio/${encodeURIComponent(draftId)}`, { replace: true });
    }
  }, [navigate, searchParams]);

  const { data: settingsData } = useQuery({
    queryKey: ["settings"],
    queryFn: api.getSettings,
    staleTime: 30_000,
  });

  const { data: providersData } = useQuery({
    queryKey: ["providers"],
    queryFn: api.getProviders,
    staleTime: 60_000,
  });

  const { data: profilesData } = useQuery({
    queryKey: ["voice-profiles"],
    queryFn: api.getVoiceProfiles,
    staleTime: 30_000,
  });

  const { data: caps } = useQuery({
    queryKey: ["capabilities"],
    queryFn: api.getCapabilities,
    staleTime: 60_000,
  });

  const { data: jobsData } = useQuery({
    queryKey: ["jobs"],
    queryFn: () => api.listJobs(),
    staleTime: 10_000,
  });

  useEffect(() => {
    const s = settingsData?.settings;
    if (!s) return;
    if (typeof s.default_tts_provider === "string" && s.default_tts_provider) {
      setProvider(s.default_tts_provider);
    }
    if (typeof s.default_tts_model === "string" && s.default_tts_model) {
      setModelId(s.default_tts_model);
    }
    if (typeof s.default_voice === "string" && s.default_voice) setVoice(s.default_voice);
    if (typeof s.speed === "number") setSpeed(s.speed);
    if (typeof s.supertonic_total_steps === "number") setSupertonicSteps(s.supertonic_total_steps);
    if (typeof s.output_format === "string") setOutputFormat(s.output_format);
    if (typeof s.subtitle_mode === "string") setSubtitleMode(s.subtitle_mode);
    if (typeof s.subtitle_format === "string") setSubtitleFormat(s.subtitle_format);
    if (typeof s.save_mode === "string") setSaveMode(s.save_mode);
    if (typeof s.use_gpu === "boolean") setUseGpu(s.use_gpu);
    if (typeof s.generate_epub3 === "boolean") setGenerateEpub3(s.generate_epub3);
  }, [settingsData]);

  const providers = providersData?.providers ?? [];
  const activeProviderMeta = providers.find((p) => p.id === provider) ?? providers[0];

  const voiceOptions = useMemo(() => {
    const profiles = Object.entries(profilesData?.profiles ?? {})
      .filter(([, cfg]) => !cfg.provider || String(cfg.provider) === provider)
      .map(([name]) => ({
        value: `profile:${name}`,
        label: `Profile · ${name}`,
      }));

    const baseVoices = (activeProviderMeta?.voices ?? []).map((v) => ({
      value: v.id,
      label:
        v.language_label && v.gender && v.gender !== "Neutral"
          ? `${v.display_name} (${v.language_label}, ${v.gender})`
          : v.display_name || v.id,
    }));
    return [...profiles, ...baseVoices];
  }, [activeProviderMeta, profilesData, provider]);

  const handleModelChange = (nextProviderId: string, nextModelId: string) => {
    setProvider(nextProviderId);
    setModelId(nextModelId);
    const meta = providers.find((p) => p.id === nextProviderId);
    if (meta?.default_voice) {
      setVoice(meta.default_voice);
    } else if (meta?.voices?.[0]) {
      setVoice(meta.voices[0].id);
    }
  };

  const currentOptions = useMemo(
    () => ({
      tts_provider: provider,
      tts_model: modelId,
      language,
      voice,
      speed,
      supertonic_total_steps: supertonicSteps,
      output_format: outputFormat,
      subtitle_mode: subtitleMode,
      subtitle_format: subtitleFormat,
      save_mode: saveMode,
      output_folder: saveMode === "choose_output_folder" && outputFolder ? outputFolder : null,
      use_gpu: useGpu,
      generate_epub3: generateEpub3,
    }),
    [
      generateEpub3,
      language,
      modelId,
      outputFolder,
      outputFormat,
      provider,
      saveMode,
      speed,
      subtitleFormat,
      subtitleMode,
      supertonicSteps,
      useGpu,
      voice,
    ]
  );

  const addLocalFiles = (files: FileList | File[]) => {
    const next: SelectedSource[] = Array.from(files).map((file) => ({
      kind: "upload",
      file,
      name: file.name,
    }));
    setSources((prev) => [...prev, ...next]);
  };

  const handleNativeOrBrowserPick = async () => {
    if (bridge.pickFiles) {
      const picked = await bridge.pickFiles({
        multiple: true,
        accept: [".epub", ".pdf", ".txt", ".md", ".srt", ".ass", ".vtt"],
      });
      if (picked && picked.length > 0) {
        setSources((prev) => [
          ...prev,
          ...picked.map((p) => ({
            kind: "path" as const,
            path: p,
            name: p.split(/[\\/]/).pop() || p,
          })),
        ]);
        return;
      }
    }
    fileInputRef.current?.click();
  };

  const handleFolderPick = async () => {
    if (bridge.pickFolder) {
      const picked = await bridge.pickFolder();
      if (picked) {
        setOutputFolder(picked);
        return;
      }
    }
    setBrowserOpen("folder");
  };

  const insertMarker = (snippet: string) => {
    setDirectText((prev) => (prev ? `${prev.trimEnd()}\n${snippet}\n` : `${snippet}\n`));
  };

  const handlePreviewVoice = async () => {
    setError(null);
    setPreviewBusy(true);
    try {
      const sample =
        directText.trim().slice(0, 140) ||
        "Hello! This is a quick preview of your selected narrator voice.";
      const blob = await api.previewVoice({
        text: sample,
        voice,
        language,
        speed,
        tts_provider: provider,
        tts_model: modelId,
        supertonic_total_steps: supertonicSteps,
      });
      playWavBlob(blob, `${activeProviderMeta?.name ?? provider} · ${voice}`, modelId || voice);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Voice preview failed");
    } finally {
      setPreviewBusy(false);
    }
  };

  const hasContent = sources.length > 0 || directText.trim().length > 0;

  const navigateAfterJobCreated = (jobId: string) => {
    if (listenLiveOnStart) {
      navigate(`/jobs/${encodeURIComponent(jobId)}/reader`);
    } else {
      navigate(`/jobs/${encodeURIComponent(jobId)}`);
    }
  };

  const handleConvertNow = async () => {
    setError(null);
    setSubmitting(true);
    try {
      if (sources.length === 0) {
        if (!directText.trim()) throw new Error("Attach a book file or paste text first.");
        const job = await api.createJob({
          direct_text: directText,
          original_filename: directTitle.trim() ? `${directTitle.trim()}.txt` : "direct_text.txt",
          ...currentOptions,
        });
        await queryClient.invalidateQueries({ queryKey: ["jobs"] });
        navigateAfterJobCreated(job.id);
        return;
      }

      const allPaths = sources.every((s) => s.kind === "path");
      if (allPaths) {
        const payloads = sources.map((s) => ({
          source_path: (s as { kind: "path"; path: string }).path,
          original_filename: s.name,
          ...currentOptions,
        }));
        if (payloads.length === 1) {
          const job = await api.createJob(payloads[0]);
          await queryClient.invalidateQueries({ queryKey: ["jobs"] });
          navigateAfterJobCreated(job.id);
        } else {
          await api.createBatchJobs(payloads);
          await queryClient.invalidateQueries({ queryKey: ["jobs"] });
          navigate("/queue");
        }
        return;
      }

      const createdIds: string[] = [];
      for (const item of sources) {
        const draft =
          item.kind === "upload"
            ? await api.uploadDraft(item.file)
            : await api.createPathDraft(item.path, currentOptions);
        const job = await api.commitDraft(draft.id, currentOptions);
        createdIds.push(job.id);
      }
      await queryClient.invalidateQueries({ queryKey: ["jobs"] });
      if (createdIds.length === 1) {
        navigateAfterJobCreated(createdIds[0]);
      } else {
        navigate("/queue");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to start conversion");
    } finally {
      setSubmitting(false);
    }
  };

  const handleOpenInStudio = async () => {
    setError(null);
    setSubmitting(true);
    try {
      let draft;
      if (sources.length > 0) {
        const first = sources[0];
        draft =
          first.kind === "upload"
            ? await api.uploadDraft(first.file)
            : await api.createPathDraft(first.path, currentOptions);
        await api.updateDraft(draft.id, { options: currentOptions });
      } else {
        if (!directText.trim()) throw new Error("Attach a file or enter text to open in Studio.");
        draft = await api.createTextDraft(
          directText,
          directTitle.trim() || "Direct Text",
          currentOptions
        );
      }
      navigate(`/studio/${encodeURIComponent(draft.id)}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to open Studio");
    } finally {
      setSubmitting(false);
    }
  };

  const recentJobs = (jobsData?.jobs ?? []).slice(0, 3);

  return (
    <div className="mx-auto flex min-h-[calc(100vh-8rem)] max-w-3xl flex-col justify-center py-6 space-y-6 animate-fade-up">
      {/* Centered Hero Prompt */}
      <div className="text-center space-y-2">
        <h1 className="text-2xl sm:text-3xl font-semibold tracking-tight text-[var(--c-ink)]">
          Turn any book into natural audio
        </h1>
        <p className="text-sm text-[var(--c-ink-2)]">
          Drop an EPUB, PDF, or text file below - or paste text and start listening live right away.
        </p>
      </div>

      {error && (
        <div className="rounded-2xl border border-red-500/30 bg-red-500/10 px-4 py-3 text-sm text-red-500">
          {error}
        </div>
      )}

      {/* Unified Floating Composer */}
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDragOver(true);
        }}
        onDragLeave={() => setDragOver(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragOver(false);
          if (e.dataTransfer.files?.length) addLocalFiles(e.dataTransfer.files);
        }}
        style={{ boxShadow: "var(--composer-shadow)" }}
        className={cn(
          "rounded-3xl border bg-[var(--c-surface)] transition-all",
          dragOver
            ? "border-[var(--c-accent)] ring-2 ring-[var(--c-accent)]/25"
            : "border-[var(--c-border-strong)]"
        )}
      >
        <input
          ref={fileInputRef}
          type="file"
          multiple
          accept=".epub,.pdf,.txt,.md,.markdown,.srt,.ass,.vtt"
          className="hidden"
          onChange={(e) => {
            if (e.target.files?.length) addLocalFiles(e.target.files);
            e.target.value = "";
          }}
        />

        {/* Attached Files Strip */}
        {sources.length > 0 && (
          <div className="flex flex-wrap gap-2 border-b border-[var(--c-border)] px-4 pt-3.5 pb-3">
            {sources.map((item, idx) => (
              <div
                key={`${item.name}-${idx}`}
                className="inline-flex items-center gap-2 rounded-full border border-[var(--c-border-strong)] bg-[var(--c-elevated)] px-3 py-1 text-xs"
              >
                <FileText className="h-3.5 w-3.5 text-[var(--c-accent)]" />
                <span className="max-w-48 truncate font-medium">{item.name}</span>
                <button
                  type="button"
                  onClick={() => setSources((prev) => prev.filter((_, i) => i !== idx))}
                  className="text-[var(--c-ink-3)] hover:text-[var(--c-ink)] cursor-pointer"
                  aria-label="Remove file"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>
            ))}
          </div>
        )}

        {/* Text Input Area */}
        <div className="px-4 pt-4 pb-2">
          {directText.length > 0 && sources.length === 0 && (
            <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
              <Input
                value={directTitle}
                onChange={(e) => setDirectTitle(e.target.value)}
                placeholder="Book or article title (optional)..."
                className="h-8 max-w-xs border-transparent bg-[var(--c-elevated)] text-xs"
              />
              <div className="flex gap-1.5">
                <button
                  type="button"
                  onClick={() => insertMarker(`<<VOICE:${voice}>>`)}
                  className="rounded-full bg-[var(--c-elevated)] px-2.5 py-1 text-[11px] font-medium text-[var(--c-ink-2)] hover:text-[var(--c-ink)] cursor-pointer"
                >
                  + Voice Tag
                </button>
                <button
                  type="button"
                  onClick={() => insertMarker("<<CHAPTER_MARKER:New Chapter>>")}
                  className="rounded-full bg-[var(--c-elevated)] px-2.5 py-1 text-[11px] font-medium text-[var(--c-ink-2)] hover:text-[var(--c-ink)] cursor-pointer"
                >
                  + Chapter Break
                </button>
              </div>
            </div>
          )}

          <textarea
            rows={directText ? 6 : 3}
            value={directText}
            onChange={(e) => setDirectText(e.target.value)}
            placeholder={
              sources.length > 0
                ? "Ready! Click Start & Listen Live, or open Studio to pick chapters & character voices."
                : "Paste text, Markdown, or drag and drop EPUB, PDF, TXT, or SRT files here..."
            }
            disabled={sources.length > 0}
            className="w-full resize-none bg-transparent text-sm leading-relaxed text-[var(--c-ink)] placeholder:text-[var(--c-ink-3)] focus:outline-none disabled:opacity-60"
          />
        </div>

        {/* Inline Pill Controls Bar */}
        <div className="flex flex-wrap items-center justify-between gap-2 px-3.5 pb-3.5 pt-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <Button
              size="sm"
              variant="secondary"
              onClick={() => void handleNativeOrBrowserPick()}
              className="rounded-full"
              title="Pick an EPUB, PDF, TXT, or SRT file"
            >
              <Paperclip className="h-3.5 w-3.5" />
              Attach Book
            </Button>

            {(caps?.local_machine || (caps?.fs_roots.length ?? 0) > 0) && (
              <Button
                size="sm"
                variant="ghost"
                onClick={() => setBrowserOpen("file")}
                className="rounded-full border border-[var(--c-border)]"
                title="Browse server/local folders"
              >
                <FolderOpen className="h-3.5 w-3.5" />
                Browse
              </Button>
            )}

            {providers.length > 0 && (
              <ModelPicker
                compact
                providers={providers}
                providerId={provider}
                modelId={modelId}
                onChange={handleModelChange}
                onAddProvider={() => setAddApiOpen(true)}
                onManageModels={() => navigate("/models")}
                onReloadProviders={async () => {
                  await api.reloadProviders();
                  await queryClient.invalidateQueries({ queryKey: ["providers"] });
                }}
              />
            )}

            <div className="inline-flex h-8 items-center rounded-full border border-[var(--c-border-strong)] bg-[var(--c-elevated)]/80 pl-2.5 pr-1">
              <select
                value={voice}
                onChange={(e) => setVoice(e.target.value)}
                aria-label="Narrator Voice"
                className="max-w-44 bg-transparent text-xs font-medium text-[var(--c-ink)] focus:outline-none cursor-pointer"
              >
                {voiceOptions.length === 0 ? (
                  <option value={voice}>{voice}</option>
                ) : (
                  voiceOptions.map((v) => (
                    <option key={v.value} value={v.value}>
                      {v.label}
                    </option>
                  ))
                )}
              </select>
              <button
                type="button"
                disabled={previewBusy}
                onClick={() => void handlePreviewVoice()}
                title="Listen to voice sample"
                className="ml-1 inline-flex h-6 w-6 items-center justify-center rounded-full hover:bg-[var(--c-active)] text-[var(--c-ink-2)] hover:text-[var(--c-ink)] cursor-pointer disabled:opacity-40"
              >
                <Volume2 className={cn("h-3.5 w-3.5", previewBusy && "animate-pulse")} />
              </button>
            </div>

            <select
              value={outputFormat}
              onChange={(e) => setOutputFormat(e.target.value)}
              aria-label="Output format"
              className="h-8 rounded-full border border-[var(--c-border-strong)] bg-[var(--c-elevated)]/80 px-2.5 text-xs font-medium text-[var(--c-ink)] focus:outline-none cursor-pointer"
            >
              {OUTPUT_FORMATS.map((fmt) => (
                <option key={fmt.value} value={fmt.value}>
                  {fmt.label}
                </option>
              ))}
            </select>

            <button
              type="button"
              onClick={() => setShowOptions((v) => !v)}
              className={cn(
                "inline-flex h-8 items-center gap-1 rounded-full border px-2.5 text-xs font-medium transition-colors cursor-pointer",
                showOptions
                  ? "border-[var(--c-accent)]/50 bg-[var(--c-accent-soft)] text-[var(--c-accent)]"
                  : "border-[var(--c-border)] text-[var(--c-ink-2)] hover:bg-[var(--c-elevated)] hover:text-[var(--c-ink)]"
              )}
            >
              <SlidersHorizontal className="h-3.5 w-3.5" />
              Options
              {showOptions ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
            </button>
          </div>

          <div className="flex items-center gap-2">
            {hasContent && (
              <Button
                size="sm"
                variant="secondary"
                disabled={submitting}
                onClick={() => void handleOpenInStudio()}
                className="rounded-full"
                title="Pick chapters, assign character voices, and fix pronunciations"
              >
                <Layers className="h-3.5 w-3.5" />
                Studio
              </Button>
            )}
            <button
              type="button"
              disabled={submitting || !hasContent}
              onClick={() => void handleConvertNow()}
              title="Start converting and open live reader"
              className="inline-flex h-8 items-center gap-1.5 rounded-full bg-[var(--c-accent)] px-4 text-xs font-medium text-white shadow-sm hover:bg-[var(--c-accent-hover)] transition-colors cursor-pointer disabled:opacity-35 disabled:cursor-not-allowed"
            >
              {submitting ? (
                <Sparkles className="h-3.5 w-3.5 animate-spin" />
              ) : listenLiveOnStart ? (
                <Headphones className="h-3.5 w-3.5" />
              ) : (
                <ArrowUp className="h-3.5 w-3.5" />
              )}
              <span>
                {sources.length > 1
                  ? `Convert ${sources.length} Books`
                  : listenLiveOnStart
                    ? "Start & Listen Live"
                    : "Convert"}
              </span>
            </button>
          </div>
        </div>

        {/* Collapsible Clear Options Drawer */}
        {showOptions && (
          <div className="border-t border-[var(--c-border)] bg-[var(--c-elevated)]/40 rounded-b-3xl p-4 space-y-3.5">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <label className="space-y-1">
                <span className="text-xs font-medium text-[var(--c-ink-2)]">Book Language</span>
                <Select value={language} onChange={(e) => setLanguage(e.target.value)}>
                  {LANGUAGES.map((l) => (
                    <option key={l.code} value={l.code}>
                      {l.label}
                    </option>
                  ))}
                </Select>
              </label>

              <label className="space-y-1">
                <span className="text-xs font-medium text-[var(--c-ink-2)]">Reader &amp; Subtitles</span>
                <Select value={subtitleMode} onChange={(e) => setSubtitleMode(e.target.value)}>
                  {SUBTITLE_MODES.map((m) => (
                    <option key={m.value} value={m.value}>
                      {m.label}
                    </option>
                  ))}
                </Select>
              </label>

              <label className="space-y-1">
                <span className="text-xs font-medium text-[var(--c-ink-2)]">Subtitle File Format</span>
                <Select value={subtitleFormat} onChange={(e) => setSubtitleFormat(e.target.value)}>
                  <option value="srt">SRT (Standard)</option>
                  <option value="vtt">WebVTT</option>
                  <option value="ass">ASS (Karaoke)</option>
                </Select>
              </label>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <label className="space-y-1">
                <div className="flex items-center justify-between text-xs font-medium text-[var(--c-ink-2)]">
                  <span>Reading Speed</span>
                  <span className="font-mono text-[var(--c-ink)]">{speed.toFixed(2)}x</span>
                </div>
                <input
                  type="range"
                  min={0.5}
                  max={2.5}
                  step={0.05}
                  value={speed}
                  onChange={(e) => setSpeed(Number(e.target.value))}
                  className="w-full accent-[var(--c-accent)]"
                />
              </label>

              <div className="space-y-1">
                <span className="text-xs font-medium text-[var(--c-ink-2)]">Where to Save Output</span>
                <div className="flex gap-2">
                  <Select value={saveMode} onChange={(e) => setSaveMode(e.target.value)}>
                    <option value="save_next_to_input">Same folder as input file</option>
                    <option value="save_to_desktop">Desktop folder</option>
                    <option value="choose_output_folder">Pick a custom folder...</option>
                    <option value="default_output">Abogen default output folder</option>
                  </Select>
                  {saveMode === "choose_output_folder" && (
                    <Button size="sm" variant="secondary" onClick={() => void handleFolderPick()}>
                      <FolderOpen className="h-3.5 w-3.5" />
                    </Button>
                  )}
                </div>
                {saveMode === "choose_output_folder" && outputFolder && (
                  <div className="truncate font-mono text-[11px] text-[var(--c-ink-3)]">
                    {outputFolder}
                  </div>
                )}
              </div>
            </div>

            {provider === "supertonic" && (
              <label className="block space-y-1">
                <div className="flex items-center justify-between text-xs font-medium text-[var(--c-ink-2)]">
                  <span>SuperTonic Quality Steps (higher = richer, slower)</span>
                  <span className="font-mono text-[var(--c-ink)]">{supertonicSteps}</span>
                </div>
                <input
                  type="range"
                  min={2}
                  max={15}
                  step={1}
                  value={supertonicSteps}
                  onChange={(e) => setSupertonicSteps(Number(e.target.value))}
                  className="w-full accent-[var(--c-accent)]"
                />
              </label>
            )}

            <div className="flex flex-wrap gap-5 pt-1 text-xs text-[var(--c-ink-2)]">
              <label className="flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={listenLiveOnStart}
                  onChange={(e) => setListenLiveOnStart(e.target.checked)}
                />
                <span>Open Live Book Reader immediately when starting</span>
              </label>
              <label className="flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={useGpu}
                  onChange={(e) => setUseGpu(e.target.checked)}
                />
                <span>Use GPU acceleration</span>
              </label>
              <label className="flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={generateEpub3}
                  onChange={(e) => setGenerateEpub3(e.target.checked)}
                />
                <span>Export EPUB 3 package</span>
              </label>
            </div>
          </div>
        )}
      </div>

      {/* Quick Starter Chips */}
      {!hasContent && (
        <div className="flex flex-wrap items-center justify-center gap-2 text-xs">
          <button
            type="button"
            onClick={() => void handleNativeOrBrowserPick()}
            className="rounded-full border border-[var(--c-border)] bg-[var(--c-surface)] px-3.5 py-1.5 text-[var(--c-ink-2)] hover:bg-[var(--c-elevated)] hover:text-[var(--c-ink)] transition-colors cursor-pointer"
          >
            Convert an EPUB or PDF
          </button>
          <button
            type="button"
            onClick={() => setAddApiOpen(true)}
            className="rounded-full border border-[var(--c-border)] bg-[var(--c-surface)] px-3.5 py-1.5 text-[var(--c-ink-2)] hover:bg-[var(--c-elevated)] hover:text-[var(--c-ink)] transition-colors cursor-pointer"
          >
            Connect OpenAI / API TTS
          </button>
          <button
            type="button"
            onClick={() => navigate("/voices")}
            className="rounded-full border border-[var(--c-border)] bg-[var(--c-surface)] px-3.5 py-1.5 text-[var(--c-ink-2)] hover:bg-[var(--c-elevated)] hover:text-[var(--c-ink)] transition-colors cursor-pointer"
          >
            Explore &amp; Blend Voices
          </button>
          <button
            type="button"
            onClick={() => navigate("/settings")}
            className="rounded-full border border-[var(--c-border)] bg-[var(--c-surface)] px-3.5 py-1.5 text-[var(--c-ink-2)] hover:bg-[var(--c-elevated)] hover:text-[var(--c-ink)] transition-colors cursor-pointer"
          >
            Search Settings
          </button>
        </div>
      )}

      {/* Recent Books Strip */}
      {recentJobs.length > 0 && (
        <div className="space-y-2.5 pt-2">
          <div className="flex items-center justify-between text-xs text-[var(--c-ink-2)] px-1">
            <span>Recent books</span>
            <Link to="/queue" className="hover:text-[var(--c-ink)]">
              View library &rarr;
            </Link>
          </div>
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
            {recentJobs.map((job) => {
              const canRead = ["running", "paused", "completed"].includes(job.state.status);
              return (
                <Link
                  key={job.id}
                  to={
                    canRead
                      ? `/jobs/${encodeURIComponent(job.id)}/reader`
                      : `/jobs/${encodeURIComponent(job.id)}`
                  }
                  className="flex items-center justify-between gap-2 rounded-2xl border border-[var(--c-border)] bg-[var(--c-surface)] px-3.5 py-2.5 text-xs hover:border-[var(--c-border-strong)] hover:bg-[var(--c-elevated)]/60 transition-colors"
                >
                  <span className="flex items-center gap-2 min-w-0">
                    <StatusDot status={job.state.status} />
                    <span className="truncate font-medium">
                      {job.original_filename || "Untitled"}
                    </span>
                  </span>
                  <span className="flex shrink-0 items-center gap-1.5">
                    {canRead && <BookOpen className="h-3.5 w-3.5 text-[var(--c-accent)]" />}
                    <Badge>{String(job.request.output_format ?? "wav").toUpperCase()}</Badge>
                  </span>
                </Link>
              );
            })}
          </div>
        </div>
      )}

      <FileBrowserModal
        open={browserOpen !== null}
        mode={browserOpen === "folder" ? "folder" : "file"}
        acceptExtensions={[".epub", ".pdf", ".txt", ".md", ".markdown", ".srt", ".ass", ".vtt"]}
        onClose={() => setBrowserOpen(null)}
        onSelect={(picked) => {
          if (browserOpen === "folder") {
            setOutputFolder(picked);
          } else {
            setSources((prev) => [
              ...prev,
              { kind: "path", path: picked, name: picked.split(/[\\/]/).pop() || picked },
            ]);
          }
        }}
      />

      <ApiProviderModal
        open={addApiOpen}
        onClose={() => setAddApiOpen(false)}
        presets={providersData?.presets ?? []}
        onSaved={(pid, mid) => {
          if (pid) {
            handleModelChange(pid, mid || "");
          }
        }}
      />
    </div>
  );
}
