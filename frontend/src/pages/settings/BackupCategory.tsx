import { useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Download, ShieldCheck, Upload } from "lucide-react";
import { api } from "../../api/client";
import { Alert, Button } from "../../components/ui";
import {
  invalidateLibrary,
  invalidateProviders,
  invalidateVoices,
} from "../../lib/queryInvalidation";
import { useToast } from "../../lib/toast";

export interface BackupSummary {
  imported_sections: string[];
  warnings: string[];
  migrated_from_version: number;
  secrets_preserved: boolean;
}

const BACKUP_SECTION_LABELS: Record<string, string> = {
  settings: "Settings",
  voice_profiles: "Custom voice mixes",
  speaker_configs: "Cast presets",
  pronunciations: "Pronunciations",
  api_providers: "API providers",
};

/** Current backup schema version mirrored from the backend contract. */
const CURRENT_BACKUP_VERSION = 2;

function formatBackupSection(section: string): string {
  return (
    BACKUP_SECTION_LABELS[section] ??
    section.replace(/_/g, " ").replace(/^./, (char) => char.toUpperCase())
  );
}

function formatBackupSections(sections: string[]): string {
  if (sections.length === 0) return "Settings";
  return sections.map(formatBackupSection).join(", ");
}

/**
 * Backup & Import category: self-contained export/import flow rendered as
 * one flat single-column list of actions on the shared surface. No
 * multi-column split, no extra tinted containers: each action reads like a
 * regular settings row.
 */
export function BackupCategory() {
  const queryClient = useQueryClient();
  const { success, error: toastError } = useToast();
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [busyAction, setBusyAction] = useState<"export" | "import" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [summary, setSummary] = useState<BackupSummary | null>(null);

  const busy = busyAction !== null;

  const exportBackup = async () => {
    setBusyAction("export");
    setError(null);
    try {
      const blob = await api.exportSettingsBackup();
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = "abogen-settings-backup.json";
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
      success("Settings backup downloaded.");
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to export settings";
      setError(msg);
      toastError(msg);
    } finally {
      setBusyAction(null);
    }
  };

  const importBackupFile = async (file: File) => {
    setBusyAction("import");
    setError(null);
    setSummary(null);
    try {
      const text = await file.text();
      const parsed = JSON.parse(text) as unknown;
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
        throw new Error("Backup file must contain a JSON object.");
      }
      const res = await api.importSettingsBackup(parsed as Record<string, unknown>);
      setSummary({
        imported_sections: res.imported_sections,
        warnings: res.warnings,
        migrated_from_version: res.migrated_from_version,
        secrets_preserved: res.secrets_preserved,
      });
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["settings"] }),
        queryClient.invalidateQueries({ queryKey: ["pronunciations"] }),
        invalidateProviders(queryClient),
        invalidateVoices(queryClient),
        invalidateLibrary(queryClient),
      ]);
      success("Settings backup imported.");
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to import backup";
      setError(msg);
      toastError(msg);
    } finally {
      setBusyAction(null);
    }
  };

  const migratedFromOlder =
    summary !== null &&
    summary.migrated_from_version > 0 &&
    summary.migrated_from_version < CURRENT_BACKUP_VERSION;

  return (
    <div className="space-y-4">
      <div>
        <div className="flex flex-col gap-3 border-b border-[var(--c-border)] pb-4 sm:flex-row sm:items-start sm:justify-between">
          <div className="min-w-0 sm:pr-8">
            <h3 className="text-[13.5px] font-medium text-[var(--c-ink)]">
              Export settings backup
            </h3>
            <p className="mt-1 max-w-xl text-xs leading-relaxed text-[var(--c-ink-2)]">
              Save your preferences, Reader style, voice mixes, cast presets,
              pronunciations, and non-secret integration settings to a JSON file.
            </p>
          </div>
          <Button
            variant="primary"
            size="sm"
            disabled={busy}
            aria-busy={busyAction === "export" || undefined}
            className="min-h-11 shrink-0 sm:min-h-0"
            onClick={() => void exportBackup()}
          >
            <Download className="h-3.5 w-3.5" />
            {busyAction === "export" ? "Exporting..." : "Export backup"}
          </Button>
        </div>

        <div className="flex flex-col gap-3 border-b border-[var(--c-border)] py-4 sm:flex-row sm:items-start sm:justify-between">
          <div className="min-w-0 sm:pr-8">
            <h3 className="text-[13.5px] font-medium text-[var(--c-ink)]">
              Import settings backup
            </h3>
            <p className="mt-1 max-w-xl text-xs leading-relaxed text-[var(--c-ink-2)]">
              Restore preferences from a previous backup file. Invalid files are
              rejected upfront so your current setup is never left half-applied.
            </p>
          </div>
          <input
            ref={fileInputRef}
            type="file"
            accept=".json,application/json"
            className="hidden"
            onChange={(event) => {
              const file = event.target.files?.[0];
              event.target.value = "";
              if (file) void importBackupFile(file);
            }}
          />
          <Button
            variant="secondary"
            size="sm"
            disabled={busy}
            aria-busy={busyAction === "import" || undefined}
            className="min-h-11 shrink-0 sm:min-h-0"
            onClick={() => fileInputRef.current?.click()}
          >
            <Upload className="h-3.5 w-3.5" />
            {busyAction === "import" ? "Importing..." : "Choose backup file"}
          </Button>
        </div>

        <p className="flex items-start gap-2 pt-4 text-xs leading-relaxed text-[var(--c-ink-3)]">
          <ShieldCheck
            className="mt-0.5 h-3.5 w-3.5 shrink-0"
            aria-hidden="true"
          />
          <span>
            Secrets are excluded from exports. Backup files never include API
            keys, integration passwords, Audiobookshelf tokens, or custom HTTP
            authorization headers. Importing keeps your existing local secrets
            untouched.
          </span>
        </p>
      </div>

      {error && (
        <Alert tone="danger" title="Backup action failed">
          {error}
        </Alert>
      )}

      {summary && (
        <div className="space-y-2">
          <Alert tone="success" title="Backup imported successfully">
            <div className="space-y-1 text-[var(--c-ink-2)]">
              <div>
                Sections applied: {formatBackupSections(summary.imported_sections)}
              </div>
              {migratedFromOlder && (
                <div>
                  Migrated from backup format version{" "}
                  {summary.migrated_from_version}.
                </div>
              )}
              {summary.secrets_preserved && (
                <div>Existing local secrets and API keys were preserved.</div>
              )}
            </div>
          </Alert>
          {summary.warnings.length > 0 && (
            <Alert tone="warning" title="Import notes">
              <ul className="list-disc space-y-1 pl-4">
                {summary.warnings.map((warning, index) => (
                  <li key={index}>{warning}</li>
                ))}
              </ul>
            </Alert>
          )}
        </div>
      )}
    </div>
  );
}
