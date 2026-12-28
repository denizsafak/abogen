import { useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { ArrowLeft, BookOpen, ChevronRight, Download, Search } from "lucide-react";
import { api, type DraftDTO } from "../../api/client";
import {
  Alert,
  Badge,
  Button,
  ButtonLink,
  EmptyState,
  Input,
  LoadingState,
  cn,
} from "../ui";
import { useToast } from "../../lib/toast";

interface OpdsEntry {
  id?: string;
  title?: string;
  authors?: string[];
  summary?: string;
  acquisition_links?: { href: string; type?: string; title?: string }[];
  links?: { href: string; rel?: string; title?: string }[];
}

interface CalibreLocation {
  href?: string;
  query: string;
  title: string;
}

export interface CalibreCatalogTabProps {
  calibreConfigured: boolean;
  calibreQuery: string;
  calibreHref?: string;
  onQueryChange: (query: string) => void;
  onHrefChange: (href: string | undefined) => void;
  onStageDraft: (draft: DraftDTO) => void;
}

/**
 * Self-contained Calibre OPDS catalog browser tab for the Create studio.
 * Keeps search submission explicit (never refetches per keystroke) and never
 * requests the feed while Calibre OPDS is unconfigured.
 */
export function CalibreCatalogTab({
  calibreConfigured,
  calibreQuery,
  calibreHref,
  onQueryChange,
  onHrefChange,
  onStageDraft,
}: CalibreCatalogTabProps) {
  const { error: toastError } = useToast();
  const [calibreQueryDraft, setCalibreQueryDraft] = useState(calibreQuery);
  const [calibreHistory, setCalibreHistory] = useState<CalibreLocation[]>([]);
  const [importingCalibreHref, setImportingCalibreHref] = useState<string | null>(null);

  const {
    data: calibreData,
    isLoading: calibreLoading,
    error: calibreError,
    refetch: refetchCalibre,
  } = useQuery({
    queryKey: ["calibre-feed", calibreHref ?? "", calibreQuery.trim()],
    queryFn: () =>
      api.getCalibreFeed({
        href: calibreHref,
        q: calibreQuery.trim() || undefined,
      }),
    enabled: calibreConfigured,
    retry: false,
    staleTime: 30_000,
    refetchOnWindowFocus: false,
    placeholderData: keepPreviousData,
  });

  const calibreFeed = (calibreData?.feed ?? {}) as {
    title?: string;
    entries?: OpdsEntry[];
  };
  const calibreEntries = calibreFeed.entries ?? [];
  const calibreAtRoot = !calibreHref && !calibreQuery.trim();
  const calibreCurrentLabel = calibreQuery.trim()
    ? `Search: "${calibreQuery.trim()}"`
    : calibreHref
      ? calibreFeed.title || "Catalog results"
      : "Calibre Library";

  const handleCalibreSearch = () => {
    setCalibreHistory([]);
    onHrefChange(undefined);
    onQueryChange(calibreQueryDraft.trim());
  };

  const openCalibreHref = (href: string) => {
    setCalibreHistory((previous) => [
      ...previous,
      {
        href: calibreHref,
        query: calibreQuery,
        title: calibreFeed.title || "Calibre Library",
      },
    ]);
    onHrefChange(href);
    onQueryChange("");
    setCalibreQueryDraft("");
  };

  const goCalibreRoot = () => {
    setCalibreHistory([]);
    onHrefChange(undefined);
    onQueryChange("");
    setCalibreQueryDraft("");
  };

  const goCalibreBack = () => {
    if (calibreHistory.length === 0) {
      goCalibreRoot();
      return;
    }
    const previous = calibreHistory[calibreHistory.length - 1];
    setCalibreHistory((history) => history.slice(0, -1));
    onHrefChange(previous.href);
    onQueryChange(previous.query);
    setCalibreQueryDraft(previous.query);
  };

  return (
    <div className="space-y-4" aria-busy={calibreLoading || undefined}>
      <form
        className="flex flex-wrap gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          handleCalibreSearch();
        }}
      >
        <Input
          value={calibreQueryDraft}
          onChange={(e) => setCalibreQueryDraft(e.target.value)}
          placeholder="Search Calibre books or authors..."
          aria-label="Search Calibre books or authors"
          className="min-w-40 flex-1"
        />
        <Button
          type="submit"
          variant="primary"
          size="sm"
          disabled={!calibreConfigured}
          className="min-h-11 sm:min-h-0"
        >
          <Search className="h-3.5 w-3.5" aria-hidden="true" />
          Search
        </Button>
      </form>

      {calibreConfigured && !calibreAtRoot && (
        <div className="flex flex-wrap items-center justify-between gap-2">
          <Button
            size="sm"
            variant="ghost"
            className="min-h-11 sm:min-h-0"
            onClick={goCalibreBack}
          >
            <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
            Back
          </Button>
          <nav aria-label="Calibre feed path" className="min-w-0">
            <ol className="flex flex-wrap items-center gap-1 text-xs text-[var(--c-ink-3)]">
              <li>
                <button
                  type="button"
                  onClick={goCalibreRoot}
                  className="min-h-11 cursor-pointer rounded-md px-1.5 hover:text-[var(--c-ink)] ds-focus sm:min-h-0"
                >
                  Calibre Library
                </button>
              </li>
              <li className="flex min-w-0 items-center gap-1">
                <ChevronRight className="h-3 w-3 shrink-0" aria-hidden="true" />
                <span
                  aria-current="page"
                  className="max-w-64 truncate font-medium text-[var(--c-ink)]"
                >
                  {calibreCurrentLabel}
                </span>
              </li>
            </ol>
          </nav>
        </div>
      )}

      {!calibreConfigured ? (
        <EmptyState
          icon={<BookOpen className="h-5 w-5" />}
          title="Calibre OPDS not connected"
          description="Configure your Calibre OPDS server URL in Settings."
          action={
            <ButtonLink to="/settings/folders" size="sm" variant="secondary">
              Open Settings
            </ButtonLink>
          }
        />
      ) : calibreError ? (
        <Alert
          tone="danger"
          title="Calibre catalog could not be loaded"
          action={
            <div className="flex flex-wrap gap-2">
              <Button
                size="sm"
                variant="secondary"
                onClick={() => void refetchCalibre()}
              >
                Try again
              </Button>
              <ButtonLink to="/settings/folders" size="sm" variant="ghost">
                Open Settings
              </ButtonLink>
            </div>
          }
        >
          {calibreError instanceof Error
            ? calibreError.message
            : "Check the OPDS URL and credentials in Settings, then try again."}
        </Alert>
      ) : calibreLoading && !calibreData ? (
        <LoadingState label="Loading Calibre catalog..." />
      ) : calibreEntries.length === 0 ? (
        <EmptyState
          icon={<BookOpen className="h-5 w-5" />}
          title="No Calibre books found"
          description={
            calibreQuery.trim()
              ? `No books matched "${calibreQuery.trim()}". Try another search or go back to the catalog.`
              : "This catalog did not return any books to stage."
          }
          action={
            !calibreAtRoot ? (
              <Button size="sm" variant="secondary" onClick={goCalibreBack}>
                Go back
              </Button>
            ) : undefined
          }
        />
      ) : (
        <div
          className={cn(
            "grid grid-cols-1 gap-2.5 sm:grid-cols-2",
            calibreLoading && "opacity-60",
          )}
        >
          {calibreEntries.map((entry, idx) => {
            const dl = entry.acquisition_links?.[0];
            const navLink = entry.links?.find(
              (link) =>
                link.href &&
                !String(link.rel ?? "")
                  .toLowerCase()
                  .includes("acquisition"),
            );
            return (
              <div
                key={entry.id ?? idx}
                className="flex flex-col justify-between gap-2.5 rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] p-3.5"
              >
                <div>
                  <div className="flex items-start justify-between gap-2">
                    <h3 className="text-[13px] font-semibold line-clamp-2">
                      {entry.title || "Untitled"}
                    </h3>
                    {dl?.type && <Badge>{dl.type.split("/").pop()}</Badge>}
                  </div>
                  {entry.authors && entry.authors.length > 0 && (
                    <p className="mt-0.5 text-xs text-[var(--c-ink-2)]">
                      {entry.authors.join(", ")}
                    </p>
                  )}
                </div>
                <div className="flex justify-end gap-2">
                  {navLink && !dl && (
                    <Button
                      size="sm"
                      className="min-h-11 sm:min-h-0"
                      onClick={() => openCalibreHref(navLink.href)}
                    >
                      Open
                    </Button>
                  )}
                  {dl && (
                    <Button
                      size="sm"
                      variant="primary"
                      disabled={importingCalibreHref !== null}
                      aria-busy={importingCalibreHref === dl.href || undefined}
                      className="min-h-11 sm:min-h-0"
                      onClick={async () => {
                        if (importingCalibreHref !== null) return;
                        setImportingCalibreHref(dl.href);
                        try {
                          const draft = await api.importCalibreBook(dl.href, {
                            title: entry.title,
                            authors: entry.authors,
                          });
                          onStageDraft(draft);
                        } catch (err) {
                          toastError(
                            err instanceof Error ? err.message : "Calibre import failed",
                          );
                        } finally {
                          setImportingCalibreHref(null);
                        }
                      }}
                    >
                      <Download className="h-3.5 w-3.5" aria-hidden="true" />
                      {importingCalibreHref === dl.href ? "Importing..." : "Stage Book"}
                    </Button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
