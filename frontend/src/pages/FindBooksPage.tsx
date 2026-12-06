import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { BookOpen, Download, Search } from "lucide-react";
import { api } from "../api/client";
import { Badge, Button, Card, EmptyState, Input } from "../components/ui";

interface OpdsEntry {
  title?: string;
  authors?: string[];
  summary?: string;
  acquisition_links?: { href: string; type?: string; title?: string }[];
  links?: { href: string; rel?: string; title?: string }[];
}

export function FindBooksPage() {
  const navigate = useNavigate();
  const [query, setQuery] = useState("");
  const [href, setHref] = useState<string | undefined>(undefined);
  const [importingHref, setImportingHref] = useState<string | null>(null);
  const [importError, setImportError] = useState<string | null>(null);

  const { data, isLoading, error, refetch } = useQuery({
    queryKey: ["calibre-feed", href ?? "", query],
    queryFn: () => api.getCalibreFeed({ href, q: query.trim() || undefined }),
    retry: false,
  });

  const feed = (data?.feed ?? {}) as {
    title?: string;
    entries?: OpdsEntry[];
    links?: { href: string; rel?: string; title?: string }[];
  };
  const entries = feed.entries ?? [];

  const handleImport = async (downloadHref: string, entry: OpdsEntry) => {
    setImportError(null);
    setImportingHref(downloadHref);
    try {
      const draft = await api.importCalibreBook(downloadHref, {
        title: entry.title,
        authors: entry.authors,
      });
      navigate(`/studio/${encodeURIComponent(draft.id)}`);
    } catch (err) {
      setImportError(err instanceof Error ? err.message : "Failed to import book");
      setImportingHref(null);
    }
  };

  return (
    <div className="mx-auto max-w-5xl space-y-5 animate-fade-up">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Calibre Books (OPDS)</h1>
          <p className="text-sm text-[var(--c-ink-2)]">
            Browse your Calibre library and import ebooks straight into Studio.
          </p>
        </div>

        <form
          className="flex gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            setHref(undefined);
            void refetch();
          }}
        >
          <Input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search books or authors..."
            className="w-64"
          />
          <Button type="submit" variant="primary" size="sm">
            <Search className="h-3.5 w-3.5" />
            Search
          </Button>
        </form>
      </div>

      {importError && (
        <div className="rounded-2xl border border-red-500/30 bg-red-500/10 px-4 py-2.5 text-xs text-red-500">
          {importError}
        </div>
      )}

      {error ? (
        <EmptyState
          icon={<BookOpen className="h-6 w-6" />}
          title="Calibre OPDS not connected"
          description={
            error instanceof Error
              ? error.message
              : "Configure your Calibre OPDS URL in Settings to browse your library."
          }
          action={
            <Link to="/settings">
              <Button variant="accent">Open Settings</Button>
            </Link>
          }
        />
      ) : isLoading ? (
        <Card className="p-10 text-center text-sm text-[var(--c-ink-2)]">Loading library...</Card>
      ) : (
        <div className="space-y-3">
          {feed.title && (
            <div className="flex items-center justify-between">
              <span className="text-sm font-medium text-[var(--c-ink-2)]">{feed.title}</span>
              {href && (
                <Button size="sm" variant="ghost" onClick={() => setHref(undefined)}>
                  Root Catalog
                </Button>
              )}
            </div>
          )}

          <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
            {entries.map((entry, idx) => {
              const dl = entry.acquisition_links?.[0];
              const navLink = entry.links?.find((l) => l.href);
              return (
                <Card key={idx} className="flex flex-col justify-between p-4 space-y-3">
                  <div>
                    <div className="flex items-start justify-between gap-2">
                      <h3 className="text-sm font-semibold">{entry.title || "Untitled"}</h3>
                      {dl?.type && <Badge>{dl.type.split("/").pop()}</Badge>}
                    </div>
                    {entry.authors && entry.authors.length > 0 && (
                      <div className="mt-0.5 text-xs text-[var(--c-ink-2)]">
                        {entry.authors.join(", ")}
                      </div>
                    )}
                    {entry.summary && (
                      <p className="mt-2 line-clamp-3 text-xs text-[var(--c-ink-2)]">
                        {entry.summary}
                      </p>
                    )}
                  </div>

                  <div className="flex justify-end gap-2">
                    {navLink && !dl && (
                      <Button size="sm" onClick={() => setHref(navLink.href)}>
                        Open
                      </Button>
                    )}
                    {dl && (
                      <Button
                        size="sm"
                        variant="primary"
                        disabled={importingHref !== null}
                        onClick={() => void handleImport(dl.href, entry)}
                      >
                        <Download className="h-3.5 w-3.5" />
                        {importingHref === dl.href ? "Importing..." : "Import to Studio"}
                      </Button>
                    )}
                  </div>
                </Card>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
