import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, type SettingSchemaItem } from "../../api/client";
import { BookFoldersManager } from "../../components/books/BookFoldersManager";
import { ModelFoldersControl } from "../../components/models/ModelFoldersControl";
import { DeferredValueInput } from "../../components/settings/DeferredValueInput";
import {
  Alert,
  Button,
  Card,
  LoadingState,
  RestoreDefaultButton,
  Switch,
} from "../../components/ui";
import { useSettings } from "../../lib/settings";
import {
  integrationDefault,
  integrationDefaultText,
  isIntegrationFieldModified,
  restoreIntegrationField,
} from "../../lib/settingsIntegration";
import { useToast } from "../../lib/toast";

interface IntegrationSchema {
  integration_defaults?: Record<string, Record<string, unknown>>;
  schema: SettingSchemaItem[];
  sections: unknown[];
}

/**
 * Library & Integrations category: main book folders plus the Audiobookshelf
 * and Calibre OPDS connections. Owns its queries and state, so the category
 * loads only when its route is opened.
 */
export function FoldersCategory() {
  const { success } = useToast();
  const { values: settingValues, setIntegrationValue } = useSettings();
  const [absFolders, setAbsFolders] = useState<
    { id: string; name?: string; fullPath?: string }[]
  >([]);
  const [absBusy, setAbsBusy] = useState<"test" | "folders" | null>(null);
  const [absError, setAbsError] = useState<string | null>(null);
  const [calibreTesting, setCalibreTesting] = useState(false);
  const [calibreError, setCalibreError] = useState<string | null>(null);

  const foldersQuery = useQuery({
    queryKey: ["book-folders"],
    queryFn: api.listBookFolders,
  });

  const schemaQuery = useQuery<IntegrationSchema>({
    queryKey: ["settings-schema"],
    queryFn: api.getSettingsSchema as () => Promise<IntegrationSchema>,
    staleTime: 300_000,
  });

  const folders = foldersQuery.data?.folders ?? [];
  const integrationDefaults = schemaQuery.data?.integration_defaults;

  const abs = ((settingValues.integrations as Record<string, Record<string, unknown>> | undefined)
    ?.audiobookshelf ?? {}) as Record<string, unknown>;
  const calibre = ((settingValues.integrations as Record<string, Record<string, unknown>> | undefined)
    ?.calibre_opds ?? {}) as Record<string, unknown>;

  const setIntegrationField = (
    name: "audiobookshelf" | "calibre_opds",
    key: string,
    val: unknown,
    options?: { notifyTitle?: string; entryExtra?: Record<string, unknown> },
  ) => setIntegrationValue(name, key, val, options);

  const restoreField = (
    name: "audiobookshelf" | "calibre_opds",
    field: string,
    label: string,
  ) => {
    void restoreIntegrationField({
      setIntegrationValue,
      defaults: integrationDefaults,
      name,
      field,
      label,
    });
  };

  const renderIntegrationRestore = (
    name: "audiobookshelf" | "calibre_opds",
    field: string,
    label: string,
  ) => {
    const current = name === "audiobookshelf" ? abs[field] : calibre[field];
    const defaultValue = integrationDefault(
      integrationDefaults,
      name,
      field,
    );
    return (
      <RestoreDefaultButton
        title={label}
        visible={isIntegrationFieldModified(current, defaultValue)}
        onRestore={() => restoreField(name, field, label)}
      />
    );
  };

  if (schemaQuery.isLoading || foldersQuery.isLoading) {
    return <LoadingState label="Loading folders and integrations..." />;
  }

  if (schemaQuery.isError) {
    return (
      <Alert
        tone="danger"
        title="Could not load integration settings"
        action={
          <Button size="sm" onClick={() => void schemaQuery.refetch()}>
            Try again
          </Button>
        }
      >
        {schemaQuery.error instanceof Error
          ? schemaQuery.error.message
          : "Could not load the settings schema."}
      </Alert>
    );
  }

  return (
    <div className="space-y-4">
      <Card
        className="space-y-4 p-5"
        role="group"
        aria-labelledby="settings-main-book-folders-heading"
      >
        <div>
          <h3
            id="settings-main-book-folders-heading"
            className="text-sm font-semibold text-[var(--c-ink)]"
          >
            Main Book Folders
          </h3>
          <p className="mt-0.5 text-xs text-[var(--c-ink-2)]">
            Folders scanned for EPUB/PDF books and existing audiobooks in your Library.
          </p>
        </div>
        <BookFoldersManager
          folders={folders}
          loading={foldersQuery.isLoading && !foldersQuery.data}
          error={
            foldersQuery.isError
              ? foldersQuery.error instanceof Error
                ? foldersQuery.error.message
                : "Book folders could not be loaded."
              : null
          }
          onRetry={() => void foldersQuery.refetch()}
        />
      </Card>

      <Card className="space-y-4 p-5">
        <div>
          <h3 className="text-sm font-semibold text-[var(--c-ink)]">
            Model Storage Folder
          </h3>
          <p className="mt-0.5 text-xs text-[var(--c-ink-2)]">
            Where downloaded GGUF model files and the shared audio.cpp runner
            are stored. Choose the folder once, before installing models. It is
            locked while any model is installed, until all installed models are
            removed.
          </p>
        </div>
        <ModelFoldersControl mode="full" />
      </Card>

      {/* Audiobookshelf */}
      <Card className="p-5">
      <section
        aria-labelledby="settings-audiobookshelf-heading"
        className="space-y-4"
      >
        <div className="flex items-center justify-between gap-3">
          <div>
            <h3
              id="settings-audiobookshelf-heading"
              className="flex items-center gap-1.5 text-sm font-semibold text-[var(--c-ink)]"
            >
              Audiobookshelf{" "}
              {renderIntegrationRestore("audiobookshelf", "enabled", "Audiobookshelf")}
            </h3>
            <p className="text-xs text-[var(--c-ink-2)]">
              Push finished audiobooks, covers, and chapters to your Audiobookshelf server.
            </p>
          </div>
          <Switch
            checked={Boolean(abs.enabled)}
            onChange={(v) => setIntegrationField("audiobookshelf", "enabled", v)}
            label="Enable Audiobookshelf"
          />
        </div>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <DeferredValueInput
            label="Server URL"
            defaultValue={integrationDefaultText(integrationDefaults, "audiobookshelf", "base_url")}
            onRestoreDefault={() => restoreField("audiobookshelf", "base_url", "Audiobookshelf server URL")}
            savedValue={String(abs.base_url ?? "")}
            placeholder="https://abs.example.com"
            onSave={(text) =>
              setIntegrationField("audiobookshelf", "base_url", text, {
                notifyTitle: "Audiobookshelf server URL updated",
              })
            }
          />
          <DeferredValueInput
            label="API Token"
            defaultValue={integrationDefaultText(integrationDefaults, "audiobookshelf", "api_token")}
            onRestoreDefault={() => restoreField("audiobookshelf", "api_token", "Audiobookshelf API token")}
            secret
            savedValue={String(abs.api_token ?? "")}
            placeholder="Leave blank to keep saved token"
            onSave={(text) =>
              setIntegrationField("audiobookshelf", "api_token", text, {
                notifyTitle: "Audiobookshelf API token updated",
              })
            }
          />
          <DeferredValueInput
            label="Library ID"
            defaultValue={integrationDefaultText(integrationDefaults, "audiobookshelf", "library_id")}
            onRestoreDefault={() => restoreField("audiobookshelf", "library_id", "Audiobookshelf library ID")}
            savedValue={String(abs.library_id ?? "")}
            onSave={(text) =>
              setIntegrationField("audiobookshelf", "library_id", text, {
                notifyTitle: "Audiobookshelf library ID updated",
              })
            }
          />
          <DeferredValueInput
            label="Folder"
            defaultValue={integrationDefaultText(integrationDefaults, "audiobookshelf", "folder_id")}
            onRestoreDefault={() => restoreField("audiobookshelf", "folder_id", "Audiobookshelf folder")}
            savedValue={String(abs.folder_id ?? "")}
            onSave={(text) =>
              setIntegrationField("audiobookshelf", "folder_id", text, {
                notifyTitle: "Audiobookshelf folder updated",
              })
            }
          />
        </div>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-xs text-[var(--c-ink-2)]">
            <Switch
              checked={Boolean(abs.auto_send)}
              onChange={(v) => setIntegrationField("audiobookshelf", "auto_send", v)}
              label="Automatically send finished jobs"
            />
            <span className="flex items-center gap-1.5">
              Automatically upload finished books{" "}
              {renderIntegrationRestore("audiobookshelf", "auto_send", "Automatically send finished jobs")}
            </span>
          </div>
          <div className="flex flex-wrap gap-2">
            <Button
              size="sm"
              disabled={absBusy !== null}
              aria-busy={absBusy === "test" || undefined}
              className="min-h-11 sm:min-h-0"
              onClick={async () => {
                setAbsBusy("test");
                setAbsError(null);
                try {
                  const rawToken = String(abs.api_token ?? "");
                  const res = await api.testAudiobookshelf({
                    ...abs,
                    api_token: rawToken.includes("\u2022") ? undefined : rawToken,
                    use_saved_token: true,
                  });
                  success(res.message);
                } catch (err) {
                  setAbsError(err instanceof Error ? err.message : "Test failed");
                } finally {
                  setAbsBusy(null);
                }
              }}
            >
              {absBusy === "test" ? "Testing..." : "Test Connection"}
            </Button>
            <Button
              size="sm"
              disabled={absBusy !== null}
              aria-busy={absBusy === "folders" || undefined}
              className="min-h-11 sm:min-h-0"
              onClick={async () => {
                setAbsBusy("folders");
                setAbsError(null);
                try {
                  const rawToken = String(abs.api_token ?? "");
                  const res = await api.getAudiobookshelfFolders({
                    ...abs,
                    api_token: rawToken.includes("\u2022") ? undefined : rawToken,
                    use_saved_token: true,
                  });
                  setAbsFolders(res.folders);
                } catch (err) {
                  setAbsError(err instanceof Error ? err.message : "Failed to load folders");
                } finally {
                  setAbsBusy(null);
                }
              }}
            >
              {absBusy === "folders" ? "Loading..." : "Load Folders"}
            </Button>
          </div>
        </div>
        {absError && (
          <Alert tone="danger" title="Audiobookshelf request failed">
            {absError}
          </Alert>
        )}
        {absFolders.length > 0 && (
          <div className="flex flex-wrap gap-1.5" role="group" aria-label="Audiobookshelf folders">
            {absFolders.map((f) => (
              <Button
                key={f.id}
                size="sm"
                variant="ghost"
                className="min-h-11 sm:min-h-0"
                onClick={() => setIntegrationField("audiobookshelf", "folder_id", f.id)}
              >
                {f.name || f.fullPath || f.id}
              </Button>
            ))}
          </div>
        )}

        <div className="border-t border-[var(--c-border)] pt-3">
          <h4 className="pb-2 text-[11px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
            Delivery options
          </h4>
          <div className="space-y-3">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <DeferredValueInput
                label="Collection ID (optional)"
                defaultValue={integrationDefaultText(integrationDefaults, "audiobookshelf", "collection_id")}
                onRestoreDefault={() => restoreField("audiobookshelf", "collection_id", "Audiobookshelf collection ID")}
                savedValue={String(abs.collection_id ?? "")}
                placeholder="Add uploaded items to a collection"
                onSave={(text) =>
                  setIntegrationField("audiobookshelf", "collection_id", text, {
                    notifyTitle: "Audiobookshelf collection ID updated",
                  })
                }
              />
              <DeferredValueInput
                label="Request Timeout (seconds)"
                defaultValue={integrationDefaultText(integrationDefaults, "audiobookshelf", "timeout")}
                onRestoreDefault={() => restoreField("audiobookshelf", "timeout", "Audiobookshelf request timeout")}
                inputType="number"
                savedValue={String(
                  abs.timeout ??
                    integrationDefault(integrationDefaults, "audiobookshelf", "timeout") ??
                    "",
                )}
                validate={(text) => {
                  const value = Number(text);
                  if (!Number.isInteger(value) || value < 5 || value > 300) {
                    return "Request timeout must be a whole number between 5 and 300 seconds.";
                  }
                  return null;
                }}
                onSave={(text) =>
                  setIntegrationField("audiobookshelf", "timeout", Number(text), {
                    notifyTitle: "Audiobookshelf request timeout updated",
                  })
                }
              />
            </div>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              {(
                [
                  ["send_cover", "Upload cover image"],
                  ["send_chapters", "Upload chapter metadata"],
                  ["send_subtitles", "Upload subtitle files"],
                  ["verify_ssl", "Verify SSL certificates"],
                ] as const
              ).map(([fieldKey, label]) => (
                <div
                  key={fieldKey}
                  className="flex items-center justify-between gap-3 py-1.5 text-xs text-[var(--c-ink-2)]"
                >
                  <span className="flex items-center gap-1.5">
                    {label}{" "}
                    {renderIntegrationRestore("audiobookshelf", fieldKey, label)}
                  </span>
                  <Switch
                    checked={Boolean(abs[fieldKey] ?? true)}
                    onChange={(v) => setIntegrationField("audiobookshelf", fieldKey, v)}
                    label={label}
                  />
                </div>
              ))}
            </div>
          </div>
        </div>
      </section>
      </Card>

      {/* Calibre OPDS */}
      <Card className="p-5">
      <section
        aria-labelledby="settings-calibre-heading"
        className="space-y-4"
      >
        <div className="flex items-center justify-between gap-3">
          <div>
            <h3
              id="settings-calibre-heading"
              className="flex items-center gap-1.5 text-sm font-semibold text-[var(--c-ink)]"
            >
              Calibre OPDS{" "}
              {renderIntegrationRestore("calibre_opds", "enabled", "Calibre OPDS")}
            </h3>
            <p className="text-xs text-[var(--c-ink-2)]">
              Browse your Calibre catalog inside New Audiobook.
            </p>
          </div>
          <Switch
            checked={Boolean(calibre.enabled)}
            onChange={(v) => setIntegrationField("calibre_opds", "enabled", v)}
            label="Enable Calibre OPDS"
          />
        </div>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <DeferredValueInput
            label="OPDS URL"
            defaultValue={integrationDefaultText(integrationDefaults, "calibre_opds", "base_url")}
            onRestoreDefault={() => restoreField("calibre_opds", "base_url", "Calibre OPDS URL")}
            savedValue={String(calibre.base_url ?? "")}
            placeholder="http://localhost:8080/opds"
            onSave={(text) =>
              setIntegrationField("calibre_opds", "base_url", text, {
                notifyTitle: "Calibre OPDS URL updated",
              })
            }
          />
          <DeferredValueInput
            label="Username"
            defaultValue={integrationDefaultText(integrationDefaults, "calibre_opds", "username")}
            onRestoreDefault={() => restoreField("calibre_opds", "username", "Calibre username")}
            savedValue={String(calibre.username ?? "")}
            onSave={(text) =>
              setIntegrationField("calibre_opds", "username", text, {
                notifyTitle: "Calibre username updated",
              })
            }
          />
          <DeferredValueInput
            label="Password"
            defaultValue={integrationDefaultText(integrationDefaults, "calibre_opds", "password")}
            onRestoreDefault={() => restoreField("calibre_opds", "password", "Calibre password")}
            secret
            savedValue={String(calibre.password ?? "")}
            onSave={(text) =>
              setIntegrationField("calibre_opds", "password", text, {
                notifyTitle: "Calibre password updated",
              })
            }
          />
        </div>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-xs text-[var(--c-ink-2)]">
            <Switch
              checked={Boolean(calibre.verify_ssl ?? true)}
              onChange={(v) => setIntegrationField("calibre_opds", "verify_ssl", v)}
              label="Verify SSL certificates"
            />
            <span className="flex items-center gap-1.5">
              Verify SSL certificates{" "}
              {renderIntegrationRestore("calibre_opds", "verify_ssl", "Verify SSL certificates")}
            </span>
          </div>
          <Button
            size="sm"
            disabled={calibreTesting}
            aria-busy={calibreTesting || undefined}
            className="min-h-11 sm:min-h-0"
            onClick={async () => {
              setCalibreTesting(true);
              setCalibreError(null);
              try {
                const rawPassword = String(calibre.password ?? "");
                const res = await api.testCalibre({
                  ...calibre,
                  password: rawPassword.includes("\u2022") ? undefined : rawPassword,
                  use_saved_password: true,
                });
                success(res.message);
              } catch (err) {
                setCalibreError(err instanceof Error ? err.message : "Test failed");
              } finally {
                setCalibreTesting(false);
              }
            }}
          >
            {calibreTesting ? "Testing..." : "Test Calibre OPDS"}
          </Button>
        </div>
        {calibreError && (
          <Alert tone="danger" title="Calibre OPDS request failed">
            {calibreError}
          </Alert>
        )}
      </section>
      </Card>
    </div>
  );
}
