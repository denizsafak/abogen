import { useEffect, useMemo, useRef, useState } from "react";
import { useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import ePub, { type Book, type NavItem, type Rendition } from "epubjs";
import JSZip from "jszip";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { api } from "../api/client";
import { ReaderPlayerBar } from "../components/reader/ReaderPlayerBar";
import { ReaderToc } from "../components/reader/ReaderToc";
import {
  ReaderToolbar,
  type ReaderPaperTheme,
  type ReaderViewMode,
  type ReaderWidth,
} from "../components/reader/ReaderToolbar";
import { ReaderTranscript } from "../components/reader/ReaderTranscript";
import { useLiveAudioPlayer } from "../components/reader/useLiveAudioPlayer";
import { Button, Card } from "../components/ui";

export function ReaderPage() {
  const { jobId } = useParams<{ jobId: string }>();
  const epubViewerRef = useRef<HTMLDivElement | null>(null);
  const renditionRef = useRef<Rendition | null>(null);

  const [tocOpen, setTocOpen] = useState(true);
  const [epubToc, setEpubToc] = useState<NavItem[]>([]);
  const [viewMode, setViewMode] = useState<ReaderViewMode>("synced");
  const [paperTheme, setPaperTheme] = useState<ReaderPaperTheme>("app");
  const [fontFamily, setFontFamily] = useState<"serif" | "sans">("serif");
  const [fontSizePx, setFontSizePx] = useState(19);
  const [widthMode, setWidthMode] = useState<ReaderWidth>("comfortable");
  const [followAlong, setFollowAlong] = useState(true);

  const [searchOpen, setSearchOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [matchIdx, setMatchIdx] = useState(0);

  const { data: manifest, isLoading } = useQuery({
    queryKey: ["reader-manifest", jobId],
    queryFn: () => api.getReaderManifest(jobId!),
    enabled: Boolean(jobId),
    refetchInterval: (query) => (query.state.data?.is_live ? 4000 : false),
  });

  const player = useLiveAudioPlayer({
    audioUrl: manifest?.audio_url ?? null,
    liveChunks: manifest?.live_chunks ?? [],
    isLive: Boolean(manifest?.is_live),
  });

  // Render optional EPUB view when user toggles to EPUB mode
  useEffect(() => {
    if (viewMode !== "epub" || !manifest?.epub_url || !epubViewerRef.current) return;
    (window as unknown as Record<string, unknown>).JSZip = JSZip;

    const book: Book = ePub(manifest.epub_url);
    const rendition = book.renderTo(epubViewerRef.current, {
      width: "100%",
      height: "100%",
      spread: "none",
    });
    renditionRef.current = rendition;
    void rendition.display();
    book.loaded.navigation
      .then((nav) => setEpubToc(nav.toc ?? []))
      .catch(() => setEpubToc([]));

    return () => {
      renditionRef.current = null;
      try {
        book.destroy();
      } catch {
        // ignore
      }
    };
  }, [viewMode, manifest?.epub_url]);

  useEffect(() => {
    if (renditionRef.current) {
      renditionRef.current.themes.fontSize(`${Math.round((fontSizePx / 18) * 100)}%`);
    }
  }, [fontSizePx]);

  // Keyboard shortcuts for comfortable reading/listening
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (target && ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName)) return;
      if (e.code === "Space") {
        e.preventDefault();
        player.togglePlay();
      } else if (e.code === "ArrowLeft") {
        e.preventDefault();
        player.skipBy(-15);
      } else if (e.code === "ArrowRight") {
        e.preventDefault();
        player.skipBy(15);
      } else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "f") {
        e.preventDefault();
        setSearchOpen(true);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [player]);

  const cues = manifest?.cues ?? [];
  const chapters = manifest?.chapters ?? manifest?.metadata?.chapters ?? [];

  const matchingCueIds = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return [];
    return cues.filter((c) => c.text.toLowerCase().includes(q)).map((c) => c.id);
  }, [cues, searchQuery]);

  useEffect(() => {
    setMatchIdx(0);
  }, [searchQuery]);

  const activeMatchCueId =
    matchingCueIds.length > 0 ? matchingCueIds[matchIdx % matchingCueIds.length] : null;

  if (isLoading || !manifest) {
    return (
      <div className="mx-auto max-w-5xl py-16 text-center text-sm text-[var(--c-ink-2)]">
        Loading book reader...
      </div>
    );
  }

  return (
    <div className="flex h-[calc(100vh-6.2rem)] flex-col gap-3">
      <ReaderToolbar
        jobId={manifest.job_id}
        title={manifest.title}
        isLive={manifest.is_live}
        progress={manifest.progress}
        hasEpub={Boolean(manifest.epub_url)}
        hasAudioUrl={Boolean(manifest.audio_url)}
        viewMode={viewMode}
        onViewModeChange={setViewMode}
        tocOpen={tocOpen}
        onToggleToc={() => setTocOpen((o) => !o)}
        paperTheme={paperTheme}
        onPaperThemeChange={setPaperTheme}
        fontFamily={fontFamily}
        onFontFamilyChange={setFontFamily}
        fontSizePx={fontSizePx}
        onFontSizeChange={setFontSizePx}
        widthMode={widthMode}
        onWidthModeChange={setWidthMode}
        searchOpen={searchOpen}
        onToggleSearch={() => setSearchOpen((o) => !o)}
        searchQuery={searchQuery}
        onSearchQueryChange={setSearchQuery}
        matchCount={matchingCueIds.length}
        activeMatchIdx={matchIdx % Math.max(1, matchingCueIds.length)}
        onNextMatch={() => {
          if (matchingCueIds.length > 0) {
            setMatchIdx((i) => (i + 1) % matchingCueIds.length);
          }
        }}
      />

      <div className="flex min-h-0 flex-1 gap-3">
        {tocOpen && (
          <ReaderToc
            chapters={chapters}
            epubToc={epubToc}
            useEpubToc={viewMode === "epub" && Boolean(manifest.epub_url)}
            currentTime={player.currentTime}
            isLive={manifest.is_live}
            onSelectChapterTime={(start) => player.seek(start, true)}
            onSelectEpubHref={(href) => void renditionRef.current?.display(href)}
          />
        )}

        {viewMode === "epub" && manifest.epub_url ? (
          <Card className="relative flex-1 overflow-hidden bg-white dark:bg-[#171819]">
            <div ref={epubViewerRef} className="h-full w-full" />
            <div className="absolute bottom-3 right-3 flex gap-1.5">
              <Button size="sm" variant="secondary" onClick={() => void renditionRef.current?.prev()}>
                <ChevronLeft className="h-4 w-4" />
              </Button>
              <Button size="sm" variant="secondary" onClick={() => void renditionRef.current?.next()}>
                <ChevronRight className="h-4 w-4" />
              </Button>
            </div>
          </Card>
        ) : (
          <ReaderTranscript
            title={manifest.title}
            chapters={chapters}
            cues={cues}
            currentTime={player.currentTime}
            playing={player.playing}
            isLive={manifest.is_live}
            followAlong={followAlong}
            paperTheme={paperTheme}
            fontFamily={fontFamily}
            fontSizePx={fontSizePx}
            widthMode={widthMode}
            searchQuery={searchQuery}
            activeMatchCueId={activeMatchCueId}
            onSeekToTime={(sec) => player.seek(sec, true)}
          />
        )}
      </div>

      {/* Hidden managed audio element driving either full audio or live chunks */}
      {player.activeSrc && (
        <audio
          ref={player.audioRef}
          src={player.activeSrc}
          preload="auto"
          className="hidden"
          {...player.audioHandlers}
        />
      )}

      <ReaderPlayerBar
        playing={player.playing}
        waitingForChunk={player.waitingForChunk}
        isLive={manifest.is_live}
        currentTime={player.currentTime}
        duration={player.loadedDuration}
        playbackRate={player.playbackRate}
        volume={player.volume}
        followAlong={followAlong}
        onTogglePlay={player.togglePlay}
        onSeek={(sec) => player.seek(sec, player.playing)}
        onSkipBy={player.skipBy}
        onPlaybackRateChange={player.setPlaybackRate}
        onVolumeChange={player.setVolume}
        onToggleFollowAlong={() => setFollowAlong((f) => !f)}
      />
    </div>
  );
}
