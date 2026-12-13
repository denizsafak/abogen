import { useRef } from "react";
import { Download, ShieldCheck, Upload } from "lucide-react";
import { Button } from "../../components/ui";

export interface BackupSummary {
  imported_sections: string[];
  warnings: string[];
  migrated_from_version: number;
  secrets_preserved: boolean;
}

/**
 * Backup & Import category. Renders only this category's layout and custom
 * controls; every setting label and option still comes from the registry.
 */
export function BackupCategory({
  busy,
  error,
  summary,
  onExport,
  onImport,
}: {
  busy: boolean;
  error: string | null;
  summary: BackupSummary | null;
  onExport: () => void;
  onImport: (file: File) => void;
}) {
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  return (
    <div className="space-y-5">
      <div className="flex items-start gap-3 rounded-md border border-[var(--c-border)] bg-[var(--c-elevated)]/40 p-3.5 text-xs text-[var(--c-ink-2)]">
        <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-[var(--c-accent)]" />
        <div className="space-y-1">
          <div className="font-semibold text-[var(--c-ink)]">
            Secrets are excluded from exports
          </div>
          <p className="leading-relaxed">
            Exported backup files never include API keys, integration passwords,
            Audiobookshelf tokens, or custom HTTP authorization headers. When you
            import a backup, your existing local secrets stay untouched.
          </p>
        </div>
      </div>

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
          <Button variant="primary" size="sm" disabled={busy} onClick={onExport}>
            <Download className="h-3.5 w-3.5" />
            Export settings backup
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
            onClick={() => fileInputRef.current?.click()}
          >
            <Upload className="h-3.5 w-3.5" />
            {busy ? "Importing..." : "Choose backup file"}
          </Button>
        </div>
      </div>

      {error && (
        <div className="rounded-md border border-red-500/30 bg-red-500/10 px-3.5 py-2.5 text-xs text-red-500">
          {error}
        </div>
      )}

      {summary && (
        <div className="space-y-1 rounded-md border border-emerald-500/30 bg-emerald-500/10 px-3.5 py-3 text-xs text-emerald-700 dark:text-emerald-300">
          <div className="font-semibold">
            Backup imported successfully (schema v{summary.migrated_from_version})
          </div>
          <div>
            Sections applied:{" "}
            {summary.imported_sections.length > 0
              ? summary.imported_sections.join(", ")
              : "settings"}
          </div>
          {summary.secrets_preserved && (
            <div>Existing local secrets and API keys were preserved.</div>
          )}
          {summary.warnings.length > 0 && (
            <ul className="list-disc pl-4 pt-1 text-amber-700 dark:text-amber-300">
              {summary.warnings.map((warning, index) => (
                <li key={index}>{warning}</li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
