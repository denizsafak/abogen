import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import {
  CheckCircle2,
  FolderPlus,
  Loader2,
  PlusCircle,
  Radio,
} from "lucide-react";
import { api, type BookFolderInfo } from "../../api/client";
import { useLiveReaderLauncher } from "../../hooks/useLiveReaderLauncher";
import { STRINGS } from "../../i18n/strings";
import { errorMessage } from "../../lib/errors";
import { invalidateLibrary } from "../../lib/queryInvalidation";
import { useSettings } from "../../lib/settings";
import { useToast } from "../../lib/toast";
import {
  Alert,
  BookDropzone,
  Button,
  ButtonLink,
  Modal,
  ModalFooter,
  Select,
  UnderlineTabs,
} from "../ui";
import { BookFoldersManager } from "./BookFoldersManager";

type AddTab = "upload" | "folder" | "calibre";

interface UploadedEntry {
  name: string;
  path: string;
  kind: "source" | "audiobook";
}

const ACCEPTED_TYPES =
  ".epub,.pdf,.txt,.md,.markdown,.srt,.ass,.vtt,.m4b,.mp3,.wav,.flac,.opus";

export interface AddToLibraryModalProps {
  open: boolean;
  onClose: () => void;
  initialTab?: AddTab;
  folders: BookFolderInfo[];
  foldersLoading?: boolean;
  foldersError?: string | null;
  onRetryFolders?: () => void;
  onFolderRemoved?: (path: string) => void;
}

/**
 * Unified modal for adding books to the Library: upload files using the
 * shared BookDropzone, link an existing folder (or create the default folder),
 * or open the Calibre catalog.
 */
export function AddToLibraryModal({
  open,
  onClose,
  initialTab = "upload",
  folders,
  foldersLoading = false,
  foldersError = null,
  onRetryFolders,
  onFolderRemoved,
}: AddToLibraryModalProps) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { success, error: toastError } = useToast();
  const { values: settingValues } = useSettings();
  const { busy: liveBusy, busyKey: liveBusyKey, launchPath } = useLiveReaderLauncher();

  const [tab, setTab] = useState<AddTab>(initialTab);
  const [targetFolder, setTargetFolder] = useState<string>("");
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [uploaded, setUploaded] = useState<UploadedEntry[]>([]);
  const [convertingPath, setConvertingPath] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setTab(initialTab);
      setUploadError(null);
      setUploaded([]);
    }
  }, [open, initialTab]);

  useEffect(() => {
    if (folders.length > 0 && !folders.some((f) => f.path === targetFolder)) {
      setTargetFolder(folders[0].path);
    }
  }, [folders, targetFolder]);

  const calibreConfig = (
    (settingValues.integrations as Record<string, Record<string, unknown>> | undefined)
      ?.calibre_opds ?? {}
  ) as Record<string, unknown>;
  const calibreConfigured = Boolean(String(calibreConfig.base_url ?? "").trim());

  const handleUploadFiles = async (files: File[]) => {
    if (files.length === 0 || uploading) return;
    setUploading(true);
    setUploadError(null);
    const added: UploadedEntry[] = [];
    const errors: string[] = [];
    for (const file of files) {
      try {
        const res = await api.importLibraryBook(file, targetFolder || undefined);
        added.push({ name: res.name, path: res.path, kind: res.kind });
      } catch (err) {
        errors.push(
          `${file.name}: ${errorMessage(err, "Could not add this file.")}`,
        );
      }
    }
    if (added.length > 0) {
      setUploaded((prev) => [...prev, ...added]);
      await invalidateLibrary(queryClient);
      success(
        added.length === 1
          ? `Added "${added[0].name}" to Library.`
          : `Added ${added.length} files to Library.`,
      );
    }
    if (errors.length > 0) {
      setUploadError(errors.join(" "));
      toastError(errors[0]);
    }
    setUploading(false);
  };

  const handleConvertInCreate = async (entry: UploadedEntry) => {
    if (convertingPath || liveBusy) return;
    setConvertingPath(entry.path);
    try {
      const draft = await api.createPathDraft(entry.path);
      onClose();
      navigate(`/new/${encodeURIComponent(draft.id)}`);
    } catch (err) {
      toastError(errorMessage(err, "Could not open this book in Create."));
    } finally {
      setConvertingPath(null);
    }
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={STRINGS.library.addBooks}
      subtitle="Upload books or audiobooks directly into your Library, link an existing folder, or open Calibre."
      maxWidth="max-w-xl"
      footer={
        <ModalFooter>
          <Button variant="secondary" onClick={onClose}>
            Done
          </Button>
        </ModalFooter>
      }
    >
      <div className="space-y-4">
        <UnderlineTabs
          ariaLabel="Add books method"
          value={tab}
          onChange={(v) => setTab(v as AddTab)}
          options={[
            { value: "upload", label: "Upload Files" },
            { value: "folder", label: "Link a Folder" },
            { value: "calibre", label: "Calibre" },
          ]}
        />

        {tab === "upload" && (
          <div className="space-y-4">
            {folders.length > 0 ? (
              <div className="space-y-1.5">
                <label
                  htmlFor="add-library-folder-select"
                  className="block text-xs font-medium text-[var(--c-ink-2)]"
                >
                  Save to folder
                </label>
                <Select
                  id="add-library-folder-select"
                  value={targetFolder}
                  onChange={(e) => setTargetFolder(e.target.value)}
                  aria-label="Target library folder"
                >
                  {folders.map((folder) => (
                    <option key={folder.path} value={folder.path}>
                      {folder.name}
                    </option>
                  ))}
                </Select>
              </div>
            ) : (
              <p className="text-xs text-[var(--c-ink-2)]">
                A default Library folder will be created automatically when you upload your first file.
              </p>
            )}

            <BookDropzone
              title="Drop books or audiobooks here"
              subtitle="EPUB, PDF, TXT, Markdown, subtitles, or M4B, MP3, WAV, FLAC, Opus"
              accept={ACCEPTED_TYPES}
              multiple
              compact
              busy={uploading}
              busyTitle="Adding files to your Library..."
              busyLabel="Uploading..."
              primaryLabel="Choose Files"
              onFiles={(files) => void handleUploadFiles(files)}
            />

            {uploadError && (
              <Alert tone="danger" title="Some files could not be added">
                {uploadError}
              </Alert>
            )}

            {uploaded.length > 0 && (
              <ul className="divide-y divide-[var(--c-border)] rounded-md border border-[var(--c-border)]">
                {uploaded.map((entry) => {
                  const openingLive = liveBusyKey === `path:${entry.path}`;
                  const openingCreate = convertingPath === entry.path;
                  return (
                    <li
                      key={entry.path}
                      className="flex flex-wrap items-center justify-between gap-2 px-3 py-2.5 text-xs"
                    >
                      <div className="flex min-w-0 items-center gap-2">
                        <CheckCircle2
                          className="h-4 w-4 shrink-0 text-[var(--c-success)]"
                          aria-hidden="true"
                        />
                        <span className="truncate font-medium text-[var(--c-ink)]">
                          {entry.name}
                        </span>
                      </div>
                      {entry.kind === "source" && (
                        <div className="flex flex-wrap items-center gap-1.5">
                          <Button
                            size="sm"
                            variant="primary"
                            disabled={liveBusy || convertingPath !== null}
                            onClick={async () => {
                              const ok = await launchPath(entry.path);
                              if (ok) onClose();
                            }}
                          >
                            {openingLive ? (
                              <Loader2
                                className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none"
                                aria-hidden="true"
                              />
                            ) : (
                              <Radio className="h-3.5 w-3.5" aria-hidden="true" />
                            )}
                            {STRINGS.library.readLive}
                          </Button>
                          <Button
                            size="sm"
                            variant="secondary"
                            disabled={liveBusy || convertingPath !== null}
                            onClick={() => void handleConvertInCreate(entry)}
                          >
                            {openingCreate ? (
                              <Loader2
                                className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none"
                                aria-hidden="true"
                              />
                            ) : (
                              <PlusCircle className="h-3.5 w-3.5" aria-hidden="true" />
                            )}
                            Convert
                          </Button>
                        </div>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        )}

        {tab === "folder" && (
          <BookFoldersManager
            folders={folders}
            loading={foldersLoading}
            error={foldersError}
            onRetry={onRetryFolders}
            onFolderRemoved={onFolderRemoved}
          />
        )}

        {tab === "calibre" && (
          <div className="space-y-3 py-3 text-center">
            <FolderPlus
              className="mx-auto h-6 w-6 text-[var(--c-ink-3)]"
              aria-hidden="true"
            />
            {calibreConfigured ? (
              <>
                <p className="text-sm font-medium text-[var(--c-ink)]">
                  Browse your Calibre library
                </p>
                <p className="text-xs text-[var(--c-ink-2)]">
                  Open the Calibre browser in Create to stage and convert any book.
                </p>
                <div className="pt-1">
                  <ButtonLink
                    to="/new?source=calibre"
                    variant="accent"
                    size="sm"
                    onClick={onClose}
                  >
                    Open Calibre Browser
                  </ButtonLink>
                </div>
              </>
            ) : (
              <>
                <p className="text-sm font-medium text-[var(--c-ink)]">
                  Calibre OPDS is not configured yet
                </p>
                <p className="text-xs text-[var(--c-ink-2)]">
                  Add your Calibre Content Server URL in Settings to browse and import books from Calibre.
                </p>
                <div className="pt-1">
                  <ButtonLink
                    to="/settings/folders"
                    variant="secondary"
                    size="sm"
                    onClick={onClose}
                  >
                    Configure Calibre
                  </ButtonLink>
                </div>
              </>
            )}
          </div>
        )}
      </div>
    </Modal>
  );
}
