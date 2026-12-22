import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { BookOpen, FolderOpen, Headphones, Loader2, Radio } from "lucide-react";
import { api } from "../../api/client";
import { useLiveReaderLauncher } from "../../hooks/useLiveReaderLauncher";
import { STRINGS } from "../../i18n/strings";
import { useBookPlayerCore } from "../../lib/bookPlayer";
import { readerRouteForActiveBook } from "../../lib/workflowUtils";
import { BookCover } from "../books/BookCover";
import { FileBrowserModal } from "../FileBrowserModal";
import {
  Badge,
  BookDropzone,
  Button,
  ButtonLink,
  Card,
  EmptyState,
  Input,
  PageHeader,
  SearchInput,
  SegmentedControl,
  Textarea,
  UnderlineTabs,
} from "../ui";
import { NarratorChip } from "../voices/NarratorChip";

type LaunchTab = "file" | "paste";
type LibraryFilter = "all" | "audiobooks" | "books";

/**
 * Pure Reader launchpad on `/reader`: drop any file, browse locally, or paste
 * text to start Live Reading immediately (RAM-only, zero files saved), resume
 * the active book, or open a readable book from the Library.
 */
export function ReaderLaunchpad() {
  const { activeBook, playing } = useBookPlayerCore();
  const { busy, busyKey, launchFile, launchPath, launchText } = useLiveReaderLauncher();

  const [launchTab, setLaunchTab] = useState<LaunchTab>("file");
  const [pasteTitle, setPasteTitle] = useState("");
  const [pasteText, setPasteText] = useState("");
  const [fileBrowserOpen, setFileBrowserOpen] = useState(false);
  const [libraryFilter, setLibraryFilter] = useState<LibraryFilter>("all");
  const [search, setSearch] = useState("");

  const { data: caps } = useQuery({
    queryKey: ["capabilities"],
    queryFn: api.getCapabilities,
    staleTime: 60_000,
  });

  const { data: libraryBooksData } = useQuery({
    queryKey: ["library-books", "all"],
    queryFn: () => api.listLibraryBooks(),
    staleTime: 30_000,
  });

  const { data: jobsData } = useQuery({
    queryKey: ["jobs"],
    queryFn: () => api.listJobs(),
    staleTime: 10_000,
  });

  const folderBooks = useMemo(() => libraryBooksData?.books ?? [], [libraryBooksData]);
  const activeJobs = useMemo(
    () =>
      (jobsData?.jobs ?? []).filter(
        (j) =>
          (j.state.status === "running" || j.state.status === "paused") &&
          !j.state.cancel_requested,
      ),
    [jobsData],
  );

  const activeReaderUrl = readerRouteForActiveBook(activeBook);

  const filteredBooks = useMemo(() => {
    const q = search.trim().toLowerCase();
    return folderBooks.filter((fb) => {
      if (libraryFilter === "audiobooks") {
        if (fb.kind !== "audiobook" || !(fb.subtitle_path || fb.has_subtitles)) return false;
      } else if (libraryFilter === "books") {
        if (fb.kind !== "source") return false;
      } else if (fb.kind === "audiobook" && !(fb.subtitle_path || fb.has_subtitles)) {
        return false;
      }
      if (!q) return true;
      return `${fb.title || ""} ${fb.name} ${fb.author || ""}`.toLowerCase().includes(q);
    });
  }, [folderBooks, libraryFilter, search]);

  return (
    <div className="mx-auto max-w-3xl space-y-6 animate-fade-up">
      <PageHeader
        title={STRINGS.reader.launchpadTitle}
        subtitle="Read any file or pasted text aloud live in memory with zero files saved, or open a book from your library."
        actions={<NarratorChip className="min-h-11 sm:min-h-0" />}
      />

      {activeBook && activeReaderUrl && (
        <Card className="flex flex-wrap items-center justify-between gap-4 p-4">
          <div className="flex min-w-0 items-center gap-3">
            <BookCover
              title={activeBook.title}
              author={activeBook.author}
              coverUrl={activeBook.coverUrl}
              size="sm"
              decorative
            />
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <span className="truncate text-sm font-medium text-[var(--c-ink)]">
                  {activeBook.title}
                </span>
                <Badge tone="accent">{playing ? "Playing" : "Paused"}</Badge>
              </div>
              <p className="truncate text-xs text-[var(--c-ink-3)]">
                Currently loaded in the player.
              </p>
            </div>
          </div>
          <ButtonLink to={activeReaderUrl} variant="accent" size="sm" className="min-h-11 sm:min-h-0">
            <BookOpen className="h-3.5 w-3.5" aria-hidden="true" />
            {STRINGS.reader.returnToReader}
          </ButtonLink>
        </Card>
      )}

      <section className="space-y-4">
        <UnderlineTabs
          ariaLabel="Live reader input"
          value={launchTab}
          onChange={(v) => setLaunchTab(v as LaunchTab)}
          options={[
            { value: "file", label: "Open File" },
            { value: "paste", label: "Paste Text" },
          ]}
        />

        {launchTab === "file" ? (
          <BookDropzone
            title="Drop a book to read aloud live"
            subtitle="EPUB, PDF, TXT, or Markdown. Streams in memory and leaves zero files on disk."
            accept=".epub,.pdf,.txt,.md,.markdown"
            busy={busy && busyKey?.startsWith("file:")}
            busyTitle="Starting Live Reading..."
            busyLabel="Opening..."
            primaryLabel="Choose File"
            icon={<Radio className="h-5 w-5" aria-hidden="true" />}
            onFiles={(files) => {
              const first = files[0];
              if (first) void launchFile(first);
            }}
            secondaryAction={
              caps?.local_machine ? (
                <Button
                  variant="secondary"
                  disabled={busy}
                  className="min-h-11 sm:min-h-0"
                  onClick={() => setFileBrowserOpen(true)}
                >
                  <FolderOpen className="h-4 w-4" aria-hidden="true" />
                  Browse Computer
                </Button>
              ) : undefined
            }
          />
        ) : (
          <Card className="space-y-3 p-4">
            <div className="space-y-1">
              <label
                htmlFor="reader-paste-title"
                className="block text-xs font-medium text-[var(--c-ink-2)]"
              >
                Title (optional)
              </label>
              <Input
                id="reader-paste-title"
                value={pasteTitle}
                onChange={(e) => setPasteTitle(e.target.value)}
                placeholder="Article, note, or chapter title..."
              />
            </div>
            <div className="space-y-1">
              <label
                htmlFor="reader-paste-text"
                className="block text-xs font-medium text-[var(--c-ink-2)]"
              >
                Text to read aloud
              </label>
              <Textarea
                id="reader-paste-text"
                rows={7}
                value={pasteText}
                onChange={(e) => setPasteText(e.target.value)}
                placeholder="Paste any article, book passage, or script here..."
              />
            </div>
            <div className="flex justify-end">
              <Button
                variant="accent"
                disabled={busy || !pasteText.trim()}
                aria-busy={busyKey === "text" || undefined}
                onClick={() => void launchText(pasteTitle, pasteText)}
                className="min-h-11 sm:min-h-0"
              >
                {busyKey === "text" ? (
                  <Loader2
                    className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none"
                    aria-hidden="true"
                  />
                ) : (
                  <Radio className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                {STRINGS.reader.readLiveNow}
              </Button>
            </div>
          </Card>
        )}
      </section>

      <section className="space-y-3 border-t border-[var(--c-border)] pt-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-sm font-semibold text-[var(--c-ink)]">
            {STRINGS.reader.fromLibrary}
          </h2>
          <SegmentedControl
            ariaLabel="Filter readable library items"
            size="sm"
            className="w-auto"
            value={libraryFilter}
            onChange={(v) => setLibraryFilter(v as LibraryFilter)}
            options={[
              { value: "all", label: "All" },
              { value: "audiobooks", label: "Audiobooks" },
              { value: "books", label: "Books" },
            ]}
          />
        </div>

        <SearchInput
          value={search}
          onChange={setSearch}
          placeholder="Filter library books..."
          aria-label="Filter library books"
        />

        {activeJobs.length > 0 && libraryFilter !== "books" && (
          <div className="space-y-2">
            {activeJobs.map((job) => (
              <div
                key={job.id}
                className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] px-3.5 py-2.5"
              >
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <span className="truncate text-sm font-medium text-[var(--c-ink)]">
                      {job.book_meta?.title || job.original_filename}
                    </span>
                    <Badge tone="accent">Converting</Badge>
                  </div>
                  <div className="text-xs tabular-nums text-[var(--c-ink-3)]">
                    {Math.round(job.state.progress * 100)}% complete
                  </div>
                </div>
                <ButtonLink
                  to={`/books/${encodeURIComponent(job.id)}/reader`}
                  size="sm"
                  variant="accent"
                >
                  <Headphones className="h-3.5 w-3.5" aria-hidden="true" />
                  Listen Live
                </ButtonLink>
              </div>
            ))}
          </div>
        )}

        {filteredBooks.length === 0 ? (
          <EmptyState
            icon={<BookOpen className="h-5 w-5" aria-hidden="true" />}
            title={
              folderBooks.length === 0
                ? "No readable books in your Library yet"
                : "No matching books"
            }
            description={
              folderBooks.length === 0
                ? "Drop a file above to read aloud immediately, or add books in Library."
                : "Try a different search term or switch filters."
            }
            action={
              folderBooks.length === 0 ? (
                <ButtonLink to="/library" variant="secondary" size="sm">
                  Open Library
                </ButtonLink>
              ) : undefined
            }
          />
        ) : (
          <div className="divide-y divide-[var(--c-border)] border-y border-[var(--c-border)]">
            {filteredBooks.slice(0, 20).map((book) => {
              const isAudio = book.kind === "audiobook";
              const isOpening = busyKey === `path:${book.path}`;
              return (
                <div
                  key={book.path}
                  className="flex flex-wrap items-center justify-between gap-3 py-3"
                >
                  <div className="flex min-w-0 flex-1 items-center gap-3">
                    <BookCover
                      title={book.title || book.name}
                      author={book.author}
                      coverUrl={book.cover_url ?? null}
                      size="sm"
                      decorative
                    />
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <span className="truncate text-sm font-medium text-[var(--c-ink)]">
                          {book.title || book.name}
                        </span>
                        <Badge>
                          {isAudio ? "AUDIO" : book.extension.replace(".", "").toUpperCase()}
                        </Badge>
                      </div>
                      <div className="truncate text-xs text-[var(--c-ink-3)]">
                        {book.author || book.name}
                      </div>
                    </div>
                  </div>
                  {isAudio ? (
                    <ButtonLink
                      to={`/library/reader?path=${encodeURIComponent(book.path)}`}
                      size="sm"
                      variant="secondary"
                    >
                      <BookOpen className="h-3.5 w-3.5" aria-hidden="true" />
                      Open Reader
                    </ButtonLink>
                  ) : (
                    <Button
                      size="sm"
                      variant="primary"
                      disabled={busy}
                      onClick={() => void launchPath(book.path)}
                    >
                      {isOpening ? (
                        <Loader2
                          className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none"
                          aria-hidden="true"
                        />
                      ) : (
                        <Radio className="h-3.5 w-3.5" aria-hidden="true" />
                      )}
                      {isOpening ? "Opening..." : STRINGS.library.readLive}
                    </Button>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </section>

      <FileBrowserModal
        open={fileBrowserOpen}
        onClose={() => setFileBrowserOpen(false)}
        mode="file"
        title="Choose a book to read"
        acceptExtensions={[".epub", ".pdf", ".txt", ".md", ".markdown"]}
        onSelect={(path) => {
          setFileBrowserOpen(false);
          void launchPath(path);
        }}
      />
    </div>
  );
}
