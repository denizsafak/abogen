import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type SettingSchemaItem } from "../../api/client";
import { DeferredValueInput } from "../../components/settings/DeferredValueInput";
import { ModelFoldersControl } from "../../components/models/ModelFoldersControl";
import { FolderPicker } from "../../components/FolderPicker";
import { Button, RestoreDefaultButton, Switch, useDialog } from "../../components/ui";
import { Trash2 } from "lucide-react";
import { STRINGS } from "../../i18n/strings";
import { useSettings } from "../../lib/settings";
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
  const queryClient = useQueryClient();
  const { confirm } = useDialog();
  const { success, error: toastError } = useToast();
  const { values: settingValues, setIntegrationValue } = useSettings();
  const [newFolderPath, setNewFolderPath] = useState("");
  const [absFolders, setAbsFolders] = useState<
    { id: string; name?: string; fullPath?: string }[]
  >([]);

  const { data: foldersData } = useQuery({
    queryKey: ["book-folders"],
    queryFn: api.listBookFolders,
  });

  const { data: schemaData } = useQuery<IntegrationSchema>({
    queryKey: ["settings-schema"],
    queryFn: api.getSettingsSchema as () => Promise<IntegrationSchema>,
  });

  const folders = foldersData?.folders ?? [];

  const setIntegrationField = (
    name: "audiobookshelf" | "calibre_opds",
    key: string,
    val: unknown,
    options?: { notifyTitle?: string; entryExtra?: Record<string, unknown> },
  ) => setIntegrationValue(name, key, val, options);

  const abs = ((settingValues.integrations as Record<string, Record<string, unknown>> | undefined)
    ?.audiobookshelf ?? {}) as Record<string, unknown>;
  const calibre = ((settingValues.integrations as Record<string, Record<string, unknown>> | undefined)
    ?.calibre_opds ?? {}) as Record<string, unknown>;

  const integrationDefaults = schemaData?.integration_defaults ?? {};
  const integrationDefault = (name: string, field: string): unknown =>
    integrationDefaults[name]?.[field];

  const restoreIntegrationField = (
    name: "audiobookshelf" | "calibre_opds",
    field: string,
    label: string,
  ) => {
    const secretField = field === "api_token" || field === "password";
    void setIntegrationField(name, field, integrationDefault(name, field) ?? "", {
      notifyTitle: `${label} restored to default`,
      ...(secretField ? { entryExtra: { [`clear_${field}`]: true } } : {}),
    });
  };

  const renderIntegrationRestore = (
    name: "audiobookshelf" | "calibre_opds",
    field: string,
    label: string,
  ) => {
    const current = name === "audiobookshelf" ? abs[field] : calibre[field];
    const modified =
      JSON.stringify(current ?? integrationDefault(name, field)) !==
      JSON.stringify(integrationDefault(name, field));
    return (
      <RestoreDefaultButton
        title={label}
        visible={modified}
        onRestore={() => restoreIntegrationField(name, field, label)}
      />
    );
  };

  const linkBookFolder = async (path: string) => {
    setNewFolderPath(path);
    if (!path) return;
    try {
      await api.addBookFolder(path);
      setNewFolderPath("");
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["book-folders"] }),
        queryClient.invalidateQueries({ queryKey: ["folder-books"] }),
        queryClient.invalidateQueries({ queryKey: ["library-books"] }),
      ]);
      success("Book folder linked to Library.");
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to add folder");
    }
  };

  return (
    <div className="space-y-6">
      <div className="space-y-3">
        <div>
          <h3 className="text-sm font-semibold">Model Storage Folder</h3>
          <p className="text-xs text-[var(--c-ink-2)]">
            Where voice engines, model weights and their runtimes are stored.
            Choose the folder once, before installing models. It is locked
            while any model is installed, until all installed models are
            removed.
          </p>
        </div>
        <ModelFoldersControl mode="full" />
      </div>

      <div className="space-y-3 border-t border-[var(--c-border)] pt-5">
        <div>
          <h3 className="text-sm font-semibold">Main Book Folders</h3>
          <p className="text-xs text-[var(--c-ink-2)]">
            Folders scanned for EPUB/PDF books and existing audiobooks in your Library.
          </p>
        </div>
      <FolderPicker
        value={newFolderPath}
        onChange={(path) => void linkBookFolder(path)}
        placeholder="Link a folder on disk..."
        buttonLabel={STRINGS.library.addFolder}
        modalTitle="Link Book Folder"
      />
      <div className="overflow-hidden divide-y divide-[var(--c-border)] rounded-lg border border-[var(--c-border)]">
        {folders.length === 0 ? (
          <div className="p-5 text-center text-xs text-[var(--c-ink-3)]">
            No main book folders configured yet.
          </div>
        ) : (
          folders.map((folder) => (
            <div
              key={folder.path}
              className="flex items-center justify-between gap-3 p-3 text-xs"
            >
              <div className="min-w-0">
                <div className="font-semibold text-[var(--c-ink)]">{folder.name}</div>
                <div className="truncate font-mono text-[11px] text-[var(--c-ink-3)]">
                  {folder.path}
                </div>
              </div>
              <Button
                size="sm"
                variant="ghost"
                aria-label={`Remove ${folder.name} folder`}
                onClick={async () => {
                  await confirm({
                    title: `Remove "${folder.name}"?`,
                    description:
                      "Books in this folder will no longer appear in your Library. Files on disk are not deleted.",
                    confirmLabel: "Remove Folder",
                    destructive: true,
                    onConfirm: async () => {
                      await api.removeBookFolder(folder.path);
                      await queryClient.invalidateQueries({ queryKey: ["book-folders"] });
                    },
                  });
                }}
              >
                <Trash2 className="h-3.5 w-3.5" />
              </Button>
            </div>
          ))
        )}
      </div>
    </div>

    {/* Audiobookshelf */}
    <div className="border-t border-[var(--c-border)] pt-5 space-y-3">
      <div className="flex items-center justify-between">
        <div>
          <h3 className="flex items-center gap-1.5 text-sm font-semibold">Audiobookshelf {renderIntegrationRestore("audiobookshelf", "enabled", "Audiobookshelf")}</h3>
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
          defaultValue={String(integrationDefault("audiobookshelf", "base_url") ?? "")}
          onRestoreDefault={() => restoreIntegrationField("audiobookshelf", "base_url", "Audiobookshelf server URL")}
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
          defaultValue={String(integrationDefault("audiobookshelf", "api_token") ?? "")}
          onRestoreDefault={() => restoreIntegrationField("audiobookshelf", "api_token", "Audiobookshelf API token")}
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
          defaultValue={String(integrationDefault("audiobookshelf", "library_id") ?? "")}
          onRestoreDefault={() => restoreIntegrationField("audiobookshelf", "library_id", "Audiobookshelf library ID")}
          savedValue={String(abs.library_id ?? "")}
          onSave={(text) =>
            setIntegrationField("audiobookshelf", "library_id", text, {
              notifyTitle: "Audiobookshelf library ID updated",
            })
          }
        />
        <DeferredValueInput
          label="Folder"
          defaultValue={String(integrationDefault("audiobookshelf", "folder_id") ?? "")}
          onRestoreDefault={() => restoreIntegrationField("audiobookshelf", "folder_id", "Audiobookshelf folder")}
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
          <span className="flex items-center gap-1.5">Automatically upload finished books {renderIntegrationRestore("audiobookshelf", "auto_send", "Automatically send finished jobs")}</span>
        </div>
        <div className="flex gap-2">
          <Button
            size="sm"
            onClick={async () => {
              try {
                const res = await api.testAudiobookshelf({
                  ...abs,
                  use_saved_token: true,
                });
                success(res.message);
              } catch (err) {
                toastError(err instanceof Error ? err.message : "Test failed");
              }
            }}
          >
            Test Connection
          </Button>
          <Button
            size="sm"
            onClick={async () => {
              try {
                const res = await api.getAudiobookshelfFolders({
                  ...abs,
                  use_saved_token: true,
                });
                setAbsFolders(res.folders);
              } catch (err) {
                toastError(err instanceof Error ? err.message : "Failed to load folders");
              }
            }}
          >
            Load Folders
          </Button>
        </div>
      </div>
      {absFolders.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {absFolders.map((f) => (
            <Button
              key={f.id}
              size="sm"
              variant="ghost"
              onClick={() => setIntegrationField("audiobookshelf", "folder_id", f.id)}
            >
              {f.name || f.fullPath || f.id}
            </Button>
          ))}
        </div>
      )}

      <div className="border-t border-[var(--c-border)]/70 pt-3">
        <h4 className="pb-2 text-[11px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
          Delivery options
        </h4>
        <div className="space-y-3">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <DeferredValueInput
                label="Collection ID (optional)"
                defaultValue={String(integrationDefault("audiobookshelf", "collection_id") ?? "")}
                onRestoreDefault={() => restoreIntegrationField("audiobookshelf", "collection_id", "Audiobookshelf collection ID")}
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
                defaultValue={String(integrationDefault("audiobookshelf", "timeout") ?? 30)}
                onRestoreDefault={() => restoreIntegrationField("audiobookshelf", "timeout", "Audiobookshelf request timeout")}
                inputType="number"
                savedValue={String(abs.timeout ?? integrationDefault("audiobookshelf", "timeout") ?? 30)}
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
                  <span className="flex items-center gap-1.5">{label} {renderIntegrationRestore("audiobookshelf", fieldKey, label)}</span>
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
    </div>

    {/* Calibre OPDS */}
    <div className="border-t border-[var(--c-border)] pt-5 space-y-3">
      <div className="flex items-center justify-between">
        <div>
          <h3 className="flex items-center gap-1.5 text-sm font-semibold">Calibre OPDS {renderIntegrationRestore("calibre_opds", "enabled", "Calibre OPDS")}</h3>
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
          defaultValue={String(integrationDefault("calibre_opds", "base_url") ?? "")}
          onRestoreDefault={() => restoreIntegrationField("calibre_opds", "base_url", "Calibre OPDS URL")}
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
          defaultValue={String(integrationDefault("calibre_opds", "username") ?? "")}
          onRestoreDefault={() => restoreIntegrationField("calibre_opds", "username", "Calibre username")}
          savedValue={String(calibre.username ?? "")}
          onSave={(text) =>
            setIntegrationField("calibre_opds", "username", text, {
              notifyTitle: "Calibre username updated",
            })
          }
        />
        <DeferredValueInput
          label="Password"
          defaultValue={String(integrationDefault("calibre_opds", "password") ?? "")}
          onRestoreDefault={() => restoreIntegrationField("calibre_opds", "password", "Calibre password")}
          secret
          savedValue={String(calibre.password ?? "")}
          onSave={(text) =>
            setIntegrationField("calibre_opds", "password", text, {
              notifyTitle: "Calibre password updated",
            })
          }
        />
      </div>
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2 text-xs text-[var(--c-ink-2)]">
          <Switch
            checked={Boolean(calibre.verify_ssl ?? true)}
            onChange={(v) => setIntegrationField("calibre_opds", "verify_ssl", v)}
            label="Verify SSL certificates"
          />
          <span className="flex items-center gap-1.5">Verify SSL certificates {renderIntegrationRestore("calibre_opds", "verify_ssl", "Verify SSL certificates")}</span>
        </div>
        <Button
          size="sm"
          onClick={async () => {
            try {
              const res = await api.testCalibre({
                ...calibre,
                use_saved_password: true,
              });
              success(res.message);
            } catch (err) {
              toastError(err instanceof Error ? err.message : "Test failed");
            }
          }}
        >
          Test Calibre OPDS
        </Button>
      </div>
    </div>
  </div>
  );
}
