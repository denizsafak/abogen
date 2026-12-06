import type { SettingSchemaItem } from "../../api/types";
import { Badge, Input, Select, Switch, Textarea } from "../ui";

interface SettingRowProps {
  item: SettingSchemaItem;
  value: unknown;
  onChange: (value: unknown) => void;
  categoryLabel?: string;
}

/** Beginner-friendly setting row with plain-English label, explanation, and typed control. */
export function SettingRow({ item, value, onChange, categoryLabel }: SettingRowProps) {
  const title = item.label || item.description || item.key;
  const help = item.help_text || (item.label && item.description !== item.label ? item.description : "");

  return (
    <div className="flex flex-col gap-3 border-b border-[var(--c-border)] py-4 last:border-b-0 sm:flex-row sm:items-start sm:justify-between">
      <div className="min-w-0 flex-1 sm:pr-6">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-[13.5px] font-medium text-[var(--c-ink)]">{title}</span>
          {categoryLabel && <Badge>{categoryLabel}</Badge>}
          {item.advanced && <Badge tone="neutral">Advanced</Badge>}
        </div>
        {help && (
          <p className="mt-1 max-w-xl text-xs leading-relaxed text-[var(--c-ink-2)]">{help}</p>
        )}
      </div>

      <div className="shrink-0 sm:w-64 sm:pt-0.5">
        {item.widget === "toggle" ? (
          <div className="flex justify-start sm:justify-end">
            <Switch
              checked={Boolean(value)}
              onChange={(v) => onChange(v)}
              label={title}
            />
          </div>
        ) : item.widget === "select" && (item.valid_values || item.option_labels) ? (
          <Select
            value={String(value ?? item.default ?? "")}
            onChange={(e) => onChange(e.target.value)}
            aria-label={title}
          >
            {(item.valid_values ?? Object.keys(item.option_labels ?? {})).map((v) => (
              <option key={v} value={v}>
                {item.option_labels?.[v] ?? v}
              </option>
            ))}
          </Select>
        ) : item.widget === "textarea" ? (
          <Textarea
            rows={3}
            value={String(value ?? "")}
            onChange={(e) => onChange(e.target.value)}
            aria-label={title}
            className="text-xs"
          />
        ) : item.widget === "slider" ? (
          <div className="flex items-center gap-2.5 pt-1">
            <input
              type="range"
              min={item.min_value ?? 0.5}
              max={item.max_value ?? 3.0}
              step={0.05}
              value={Number(value ?? item.default ?? 1)}
              onChange={(e) => onChange(Number(e.target.value))}
              aria-label={title}
              className="flex-1 accent-[var(--c-accent)]"
            />
            <span className="w-11 text-right font-mono text-xs text-[var(--c-ink)]">
              {Number(value ?? item.default ?? 1).toFixed(2)}x
            </span>
          </div>
        ) : item.widget === "number" ? (
          <Input
            type="number"
            value={String(value ?? item.default ?? 0)}
            min={item.min_value ?? undefined}
            max={item.max_value ?? undefined}
            step={item.type === "float" ? "0.1" : "1"}
            aria-label={title}
            onChange={(e) =>
              onChange(
                item.type === "int"
                  ? parseInt(e.target.value || "0", 10)
                  : parseFloat(e.target.value || "0")
              )
            }
          />
        ) : item.widget === "list" ? (
          <Input
            value={Array.isArray(value) ? value.join(", ") : String(value ?? "")}
            aria-label={title}
            placeholder="Comma-separated values"
            onChange={(e) =>
              onChange(
                e.target.value
                  .split(",")
                  .map((s) => s.trim())
                  .filter(Boolean)
              )
            }
          />
        ) : (
          <Input
            type={item.widget === "secret" ? "password" : "text"}
            value={String(value ?? "")}
            aria-label={title}
            onChange={(e) => onChange(e.target.value)}
          />
        )}
      </div>
    </div>
  );
}
