import { useRef } from "react";
import { Download, Upload } from "lucide-react";
import { Alert, Button } from "../../components/ui";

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
 * Backup & Import category. Renders only this category's layout and custom
 * controls; every setting label and option still comes from the registry.
 */
export function BackupCategory({
  busy,
  busyAction,
  error,
  summary,
  onExport,
  onImport,
}: {
  busy: boolean;
  busyAction?: "export" | "import" | null;
  error: string | null;
  summary: BackupSummary | null;
  onExport: () => void;
  onImport: (file: File) => void;
}) {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const migratedFromOlder =
    summary !== null &&
    summary.migrated_from_version > 0 &&
    summary.migrated_from_version < CURRENT_BACKUP_VERSION;

  return (
    <div className="space-y-5">
      <Alert tone="info" title="Secrets are excluded from exports">
        Exported backup files never include API keys, integration passwords,
        Audiobookshelf tokens, or custom HTTP authorization headers. When you
        import a backup, your existing local secrets stay untouched.
      </Alert>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <div className="space-y-3 border-b border-[var(--c-border)] pb-4 sm:border-b-0 sm:border-r sm:pb-0 sm:pr-4">
          <div>
            <h3 className="text-sm font-semibold text-[var(--c-ink)]">
              Export settings backup
            </h3>
            <p className="mt-1 text-xs leading-relaxed text-[var(--c-ink-2)]">
              Save your preferences, Reader style, voice mixes, cast presets,
              pronunciations, and non-secret integration settings to a JSON file.
            </p>
          </div>
          <Button
            variant="primary"
            size="sm"
            disabled={busy}
            aria-busy={busyAction === "export" || undefined}
            className="min-h-11 sm:min-h-0"
            onClick={onExport}
          >
            <Download className="h-3.5 w-3.5" />
            {busyAction === "export" ? "Exporting..." : "Export settings backup"}
          </Button>
        </div>

        <div className="space-y-3">
          <div>
            <h3 className="text-sm font-semibold text-[var(--c-ink)]">
              Import settings backup
            </h3>
            <p className="mt-1 text-xs leading-relaxed text-[var(--c-ink-2)]">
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
              if (file) onImport(file);
            }}
          />
          <Button
            variant="secondary"
            size="sm"
            disabled={busy}
            aria-busy={busyAction === "import" || undefined}
            className="min-h-11 sm:min-h-0"
            onClick={() => fileInputRef.current?.click()}
          >
            <Upload className="h-3.5 w-3.5" />
            {busyAction === "import" ? "Importing..." : "Choose backup file"}
          </Button>
        </div>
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
