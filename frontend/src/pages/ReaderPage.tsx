import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import ePub, { type Book, type NavItem, type Rendition } from "epubjs";
import JSZip from "jszip";
import { ArrowLeft, ChevronLeft, ChevronRight, List } from "lucide-react";
import { api } from "../api/client";
import { Button, Card } from "../components/ui";

export function ReaderPage() {
  const { jobId } = useParams<{ jobId: string }>();
  const viewerRef = useRef<HTMLDivElement | null>(null);
  const renditionRef = useRef<Rendition | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);

  const [toc, setToc] = useState<NavItem[]>([]);
  const [tocOpen, setTocOpen] = useState(true);
  const [fontSize, setFontSize] = useState(105);

  const { data: manifest, isLoading } = useQuery({
    queryKey: ["reader-manifest", jobId],
    queryFn: () => api.getReaderManifest(jobId!),
    enabled: Boolean(jobId),
  });

  useEffect(() => {
    if (!manifest?.epub_url || !viewerRef.current) return;
    (window as unknown as Record<string, unknown>).JSZip = JSZip;

    const book: Book = ePub(manifest.epub_url);
    const rendition = book.renderTo(viewerRef.current, {
      width: "100%",
      height: "100%",
      spread: "none",
    });
    renditionRef.current = rendition;
    void rendition.display();
    book.loaded.navigation
      .then((nav) => setToc(nav.toc ?? []))
      .catch(() => setToc([]));

    return () => {
      renditionRef.current = null;
      try {
        book.destroy();
      } catch {
        // ignore destroy errors
      }
    };
  }, [manifest?.epub_url]);

  useEffect(() => {
    if (renditionRef.current) {
      renditionRef.current.themes.fontSize(`${fontSize}%`);
    }
  }, [fontSize]);

  if (isLoading || !manifest) {
    return (
      <div className="mx-auto max-w-5xl py-10 text-center text-sm text-[var(--text-muted)]">
        Loading reader...
      </div>
    );
  }

  const chapters = manifest.metadata?.chapters ?? [];

  return (
    <div className="flex h-[calc(100vh-7rem)] flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2">
        <div className="flex items-center gap-2 min-w-0">
          <Link to={`/jobs/${encodeURIComponent(manifest.job_id)}`}>
            <Button size="sm" variant="ghost">
              <ArrowLeft className="h-4 w-4" />
            </Button>
          </Link>
          <Button size="sm" variant="ghost" onClick={() => setTocOpen((o) => !o)}>
            <List className="h-4 w-4" />
          </Button>
          <h1 className="truncate text-sm font-semibold">{manifest.title}</h1>
        </div>

        <div className="flex items-center gap-2">
          {manifest.epub_url && (
            <>
              <Button size="sm" onClick={() => setFontSize((s) => Math.max(80, s - 10))}>
                A-
              </Button>
              <Button size="sm" onClick={() => setFontSize((s) => Math.min(180, s + 10))}>
                A+
              </Button>
              <Button size="sm" onClick={() => void renditionRef.current?.prev()}>
                <ChevronLeft className="h-4 w-4" />
              </Button>
              <Button size="sm" onClick={() => void renditionRef.current?.next()}>
                <ChevronRight className="h-4 w-4" />
              </Button>
            </>
          )}
        </div>
      </div>

      <div className="flex min-h-0 flex-1 gap-3">
        {tocOpen && (
          <Card className="w-64 shrink-0 overflow-y-auto p-2 space-y-1">
            <div className="px-2 py-1 text-xs font-semibold text-[var(--text-muted)]">
              Chapters
            </div>
            {manifest.epub_url && toc.length > 0
              ? toc.map((item, i) => (
                  <button
                    key={`${item.href}-${i}`}
                    type="button"
                    onClick={() => void renditionRef.current?.display(item.href)}
                    className="block w-full truncate rounded-lg px-2.5 py-1.5 text-left text-xs hover:bg-[var(--surface-elevated)] cursor-pointer"
                  >
                    {item.label}
                  </button>
                ))
              : chapters.map((ch) => (
                  <button
                    key={ch.index}
                    type="button"
                    onClick={() => {
                      if (audioRef.current) {
                        audioRef.current.currentTime = ch.start;
                        void audioRef.current.play();
                      }
                    }}
                    className="flex w-full items-center justify-between rounded-lg px-2.5 py-1.5 text-left text-xs hover:bg-[var(--surface-elevated)] cursor-pointer"
                  >
                    <span className="truncate">{ch.title}</span>
                    <span className="ml-2 font-mono text-[10px] text-[var(--text-muted)]">
                      {Math.floor(ch.start / 60)}:{String(Math.floor(ch.start % 60)).padStart(2, "0")}
                    </span>
                  </button>
                ))}
          </Card>
        )}

        <Card className="flex-1 overflow-hidden bg-white dark:bg-slate-900">
          {manifest.epub_url ? (
            <div ref={viewerRef} className="h-full w-full" />
          ) : (
            <div className="flex h-full flex-col items-center justify-center p-8 text-center">
              <h2 className="text-base font-semibold">{manifest.title}</h2>
              <p className="mt-1 text-xs text-[var(--text-muted)]">
                Audio-only playback mode (enable &ldquo;Generate EPUB 3 package&rdquo; for synchronized text view).
              </p>
            </div>
          )}
        </Card>
      </div>

      {manifest.audio_url && (
        <Card className="p-2.5">
          <audio ref={audioRef} controls src={manifest.audio_url} className="h-9 w-full" />
        </Card>
      )}
    </div>
  );
}
