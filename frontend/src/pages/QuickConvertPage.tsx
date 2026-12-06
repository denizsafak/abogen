import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  FileText,
  FolderOpen,
  Layers,
  Play,
  SlidersHorizontal,
  Sparkles,
  Upload,
  X,
} from "lucide-react";
import { api } from "../api/client";
import { FileBrowserModal } from "../components/FileBrowserModal";
import { Badge, Button, Card, Input, Select, Textarea, cn } from "../components/ui";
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

const OUTPUT_FORMATS = ["wav", "mp3", "flac", "opus", "m4b"];
const SUBTITLE_MODES = [
  "Disabled",
  "Line",
  "Sentence",
  "Sentence + Comma",
  "Sentence + Highlighting",
];

type SelectedSource =
  | { kind: "upload"; file: File; name: string }
  | { kind: "path"; path: string; name: string };

export function QuickConvertPage() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const queryClient = useQueryClient();
  const bridge = getPlatformBridge();
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const [inputMode, setInputMode] = useState<"files" | "text">("files");
  const [sources, setSources] = useState<SelectedSource[]>([]);
  const [dragOver, setDragOver] = useState(false);

  const [directTitle, setDirectTitle] = useState("Untitled Text");
  const [directText, setDirectText] = useState("");

  const [language, setLanguage] = useState("en-US");
  const [voice, setVoice] = useState("af_heart");
  const [speed, setSpeed] = useState(1.0);
  const [outputFormat, setOutputFormat] = useState("wav");
  const [subtitleMode, setSubtitleMode] = useState("Sentence");
  const [saveMode, setSaveMode] = useState("save_next_to_input");
  const [outputFolder, setOutputFolder] = useState("");
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [subtitleFormat, setSubtitleFormat] = useState("srt");
  const [useGpu, setUseGpu] = useState(true);
  const [generateEpub3, setGenerateEpub3] = useState(false);

  const [browserOpen, setBrowserOpen] = useState<"file" | "folder" | null>(null);
  const [submitting, setSubmitting] = useState(false);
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

  useEffect(() => {
    const s = settingsData?.settings;
    if (!s) return;
    if (typeof s.default_voice === "string" && s.default_voice) setVoice(s.default_voice);
    if (typeof s.speed === "number") setSpeed(s.speed);
    if (typeof s.output_format === "string") setOutputFormat(s.output_format);
    if (typeof s.subtitle_mode === "string") setSubtitleMode(s.subtitle_mode);
    if (typeof s.subtitle_format === "string") setSubtitleFormat(s.subtitle_format);
    if (typeof s.save_mode === "string") setSaveMode(s.save_mode);
    if (typeof s.use_gpu === "boolean") setUseGpu(s.use_gpu);
    if (typeof s.generate_epub3 === "boolean") setGenerateEpub3(s.generate_epub3);
  }, [settingsData]);

  const { data: catalogData } = useQuery({
    queryKey: ["voice-catalog"],
    queryFn: api.getVoiceCatalog,
    staleTime: 120_000,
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

  const voiceOptions = useMemo(() => {
    const profiles = Object.keys(profilesData?.profiles ?? {}).map((name) => ({
      value: `profile:${name}`,
      label: `Profile: ${name}`,
    }));
    const kokoro = (catalogData?.kokoro ?? []).map((v) => ({
      value: v.id,
      label: `${v.display_name} (${v.language_label}, ${v.gender})`,
    }));
    return [...profiles, ...kokoro];
  }, [catalogData, profilesData]);

  const currentOptions = useMemo(
    () => ({
      language,
      voice,
      speed,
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
      outputFolder,
      outputFormat,
      saveMode,
      speed,
      subtitleFormat,
      subtitleMode,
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

  const handleConvertNow = async () => {
    setError(null);
    setSubmitting(true);
    try {
      if (inputMode === "text") {
        if (!directText.trim()) throw new Error("Enter some text to convert.");
        const job = await api.createJob({
          direct_text: directText,
          original_filename: directTitle.trim() ? `${directTitle.trim()}.txt` : "direct_text.txt",
          ...currentOptions,
        });
        await queryClient.invalidateQueries({ queryKey: ["jobs"] });
        navigate(`/jobs/${encodeURIComponent(job.id)}`);
        return;
      }

      if (sources.length === 0) throw new Error("Add at least one file first.");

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
          navigate(`/jobs/${encodeURIComponent(job.id)}`);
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
        navigate(`/jobs/${encodeURIComponent(createdIds[0])}`);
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
      if (inputMode === "text") {
        if (!directText.trim()) throw new Error("Enter some text first.");
        draft = await api.createTextDraft(directText, directTitle.trim() || "Direct Text", currentOptions);
      } else {
        const first = sources[0];
        if (!first) throw new Error("Select a file to open in Studio.");
        draft =
          first.kind === "upload"
            ? await api.uploadDraft(first.file)
            : await api.createPathDraft(first.path, currentOptions);
        await api.updateDraft(draft.id, { options: currentOptions });
      }
      navigate(`/studio/${encodeURIComponent(draft.id)}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to prepare studio draft");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="mx-auto max-w-3xl space-y-5 py-2">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">New Conversion</h1>
          <p className="text-sm text-[var(--text-muted)]">
            Drop an EPUB, PDF, Markdown, text, or subtitle file—or paste text directly.
          </p>
        </div>
        <div className="inline-flex rounded-lg border border-[var(--border)] bg-[var(--surface)] p-0.5">
          <button
            type="button"
            onClick={() => setInputMode("files")}
            className={cn(
              "rounded-md px-3 py-1.5 text-xs font-medium cursor-pointer",
              inputMode === "files"
                ? "bg-[var(--accent-soft)] text-[var(--accent)]"
                : "text-[var(--text-muted)]"
            )}
          >
            Files &amp; Books
          </button>
          <button
            type="button"
            onClick={() => setInputMode("text")}
            className={cn(
              "rounded-md px-3 py-1.5 text-xs font-medium cursor-pointer",
              inputMode === "text"
                ? "bg-[var(--accent-soft)] text-[var(--accent)]"
                : "text-[var(--text-muted)]"
            )}
          >
            Paste Text
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded-xl border border-red-500/30 bg-red-500/10 px-4 py-3 text-sm text-red-500">
          {error}
        </div>
      )}

      {inputMode === "files" ? (
        <Card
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
          className={cn(
            "border-dashed p-6 transition-colors",
            dragOver && "border-[var(--accent)] bg-[var(--accent-soft)]"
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

          <div className="flex flex-col items-center text-center">
            <div className="mb-3 rounded-xl bg-[var(--surface-elevated)] p-3 text-[var(--accent)]">
              <Upload className="h-6 w-6" />
            </div>
            <p className="text-sm font-medium">
              Drag &amp; drop files here (single or batch)
            </p>
            <p className="mt-1 text-xs text-[var(--text-muted)]">
              Supports .epub, .pdf, .txt, .md, .srt, .vtt, .ass
            </p>
            <div className="mt-4 flex flex-wrap justify-center gap-2">
              <Button variant="secondary" onClick={() => void handleNativeOrBrowserPick()}>
                <Upload className="h-4 w-4" />
                Choose Files
              </Button>
              {(caps?.local_machine || (caps?.fs_roots.length ?? 0) > 0) && (
                <Button variant="secondary" onClick={() => setBrowserOpen("file")}>
                  <FolderOpen className="h-4 w-4" />
                  Browse Path
                </Button>
              )}
            </div>
          </div>

          {sources.length > 0 && (
            <div className="mt-5 divide-y divide-[var(--border)] rounded-lg border border-[var(--border)] bg-[var(--bg)]">
              {sources.map((item, idx) => (
                <div
                  key={`${item.name}-${idx}`}
                  className="flex items-center justify-between px-3 py-2 text-sm"
                >
                  <span className="flex items-center gap-2 truncate">
                    <FileText className="h-4 w-4 shrink-0 text-[var(--text-muted)]" />
                    <span className="truncate font-medium">{item.name}</span>
                    <Badge>{item.kind === "path" ? "Path" : "Upload"}</Badge>
                  </span>
                  <button
                    type="button"
                    onClick={() => setSources((prev) => prev.filter((_, i) => i !== idx))}
                    className="rounded p-1 text-[var(--text-muted)] hover:text-red-500 cursor-pointer"
                    aria-label="Remove file"
                  >
                    <X className="h-4 w-4" />
                  </button>
                </div>
              ))}
            </div>
          )}
        </Card>
      ) : (
        <Card className="p-4 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <Input
              value={directTitle}
              onChange={(e) => setDirectTitle(e.target.value)}
              placeholder="Title"
              className="max-w-xs"
            />
            <div className="flex flex-wrap gap-1.5">
              <Button
                size="sm"
                variant="secondary"
                onClick={() => insertMarker(`<<VOICE:${voice}>>`)}
              >
                + Voice Marker
              </Button>
              <Button
                size="sm"
                variant="secondary"
                onClick={() => insertMarker("<<CHAPTER_MARKER:New Chapter>>")}
              >
                + Chapter Marker
              </Button>
            </div>
          </div>
          <Textarea
            rows={9}
            value={directText}
            onChange={(e) => setDirectText(e.target.value)}
            placeholder="Paste text, Markdown, or timestamped script here..."
          />
          <div className="text-right text-xs text-[var(--text-muted)]">
            {directText.length.toLocaleString()} characters
          </div>
        </Card>
      )}

      {/* Inline Quick Options */}
      <Card className="p-4 space-y-4">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <label className="space-y-1">
            <span className="text-xs font-medium text-[var(--text-muted)]">Language</span>
            <Select value={language} onChange={(e) => setLanguage(e.target.value)}>
              {LANGUAGES.map((l) => (
                <option key={l.code} value={l.code}>
                  {l.label}
                </option>
              ))}
            </Select>
          </label>

          <label className="space-y-1">
            <span className="text-xs font-medium text-[var(--text-muted)]">Voice / Profile</span>
            <Select value={voice} onChange={(e) => setVoice(e.target.value)}>
              {voiceOptions.length === 0 ? (
                <option value={voice}>{voice}</option>
              ) : (
                voiceOptions.map((v) => (
                  <option key={v.value} value={v.value}>
                    {v.label}
                  </option>
                ))
              )}
            </Select>
          </label>

          <label className="space-y-1">
            <span className="text-xs font-medium text-[var(--text-muted)]">Format</span>
            <Select value={outputFormat} onChange={(e) => setOutputFormat(e.target.value)}>
              {OUTPUT_FORMATS.map((fmt) => (
                <option key={fmt} value={fmt}>
                  {fmt.toUpperCase()}
                </option>
              ))}
            </Select>
          </label>

          <label className="space-y-1">
            <span className="text-xs font-medium text-[var(--text-muted)]">Subtitles</span>
            <Select value={subtitleMode} onChange={(e) => setSubtitleMode(e.target.value)}>
              {SUBTITLE_MODES.map((m) => (
                <option key={m} value={m}>
                  {m}
                </option>
              ))}
            </Select>
          </label>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <label className="space-y-1">
            <div className="flex items-center justify-between text-xs font-medium text-[var(--text-muted)]">
              <span>Speed</span>
              <span className="font-mono text-[var(--text)]">{speed.toFixed(2)}x</span>
            </div>
            <input
              type="range"
              min={0.5}
              max={2.5}
              step={0.05}
              value={speed}
              onChange={(e) => setSpeed(Number(e.target.value))}
              className="w-full accent-[var(--accent)]"
            />
          </label>

          <div className="space-y-1">
            <span className="text-xs font-medium text-[var(--text-muted)]">Save Location</span>
            <div className="flex gap-2">
              <Select value={saveMode} onChange={(e) => setSaveMode(e.target.value)}>
                <option value="save_next_to_input">Save next to input</option>
                <option value="save_to_desktop">Save to Desktop</option>
                <option value="choose_output_folder">Choose output folder</option>
                <option value="default_output">Default output directory</option>
              </Select>
              {saveMode === "choose_output_folder" && (
                <Button size="sm" variant="secondary" onClick={() => void handleFolderPick()}>
                  <FolderOpen className="h-4 w-4" />
                </Button>
              )}
            </div>
            {saveMode === "choose_output_folder" && outputFolder && (
              <div className="truncate font-mono text-[11px] text-[var(--text-muted)]">
                {outputFolder}
              </div>
            )}
          </div>
        </div>

        {showAdvanced && (
          <div className="grid grid-cols-1 gap-3 border-t border-[var(--border)] pt-3 sm:grid-cols-3">
            <label className="space-y-1">
              <span className="text-xs font-medium text-[var(--text-muted)]">Subtitle Format</span>
              <Select value={subtitleFormat} onChange={(e) => setSubtitleFormat(e.target.value)}>
                <option value="srt">SRT</option>
                <option value="vtt">WebVTT</option>
                <option value="ass">ASS (Centered / Karaoke)</option>
              </Select>
            </label>
            <label className="flex items-center gap-2 pt-5 text-sm">
              <input
                type="checkbox"
                checked={useGpu}
                onChange={(e) => setUseGpu(e.target.checked)}
              />
              <span>Use GPU acceleration</span>
            </label>
            <label className="flex items-center gap-2 pt-5 text-sm">
              <input
                type="checkbox"
                checked={generateEpub3}
                onChange={(e) => setGenerateEpub3(e.target.checked)}
              />
              <span>Generate EPUB 3 package</span>
            </label>
          </div>
        )}

        <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
          <Button
            size="sm"
            variant="ghost"
            onClick={() => setShowAdvanced((v) => !v)}
          >
            <SlidersHorizontal className="h-3.5 w-3.5" />
            {showAdvanced ? "Hide Advanced" : "Advanced"}
          </Button>

          <div className="flex flex-wrap items-center gap-2">
            <Button
              variant="secondary"
              disabled={submitting || (inputMode === "files" && sources.length === 0)}
              onClick={() => void handleOpenInStudio()}
            >
              <Layers className="h-4 w-4" />
              Open in Studio
            </Button>
            <Button
              variant="primary"
              size="lg"
              disabled={submitting}
              onClick={() => void handleConvertNow()}
            >
              {submitting ? (
                <Sparkles className="h-4 w-4 animate-spin" />
              ) : (
                <Play className="h-4 w-4" />
              )}
              {sources.length > 1 && inputMode === "files"
                ? `Convert ${sources.length} Files`
                : "Convert Now"}
            </Button>
          </div>
        </div>
      </Card>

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
    </div>
  );
}
