import { useEffect, useId, useMemo, useRef, useState } from "react";
import { Plus, Sparkles, X } from "lucide-react";
import { Button, Input, Textarea, cn } from "../ui";

export type TagPromptMode = "free_text" | "choices_only";

/**
 * Prompt input made of free text or curated attribute choices.
 *
 * `free_text` (default) keeps the original behaviour: the prompt is plain,
 * editable text (engines receive exactly what is shown), recognised tokens
 * are rendered as removable tags, unknown tokens are flagged softly and the
 * attribute menu is generated from one group definition per engine.
 *
 * `choices_only` hides the textarea entirely (no arbitrary typing) and lets
 * the user compose the prompt from the generated attribute list only, with an
 * exclusive-group mode that swaps any previous pick in the same category.
 *
 * The whole control is one focal box: chosen tags and the top-right actions
 * live on the bar inside it, and the attribute picker opens as an anchored
 * popover so the surrounding page never shifts.
 */
export function TagPromptInput({
  id,
  value,
  onChange,
  groups,
  groupLabels,
  separator = ", ",
  placeholder,
  rows = 3,
  attributesLabel = "Add attribute",
  mode = "free_text",
  exclusiveGroups = false,
  onSurpriseMe,
  surpriseLabel = "Surprise me",
  warnUnknown = true,
}: {
  id?: string;
  value: string;
  onChange: (next: string) => void;
  groups: Record<string, string[]>;
  groupLabels?: Record<string, string>;
  separator?: string;
  placeholder?: string;
  rows?: number;
  attributesLabel?: string;
  mode?: TagPromptMode;
  exclusiveGroups?: boolean;
  onSurpriseMe?: () => void;
  surpriseLabel?: string;
  warnUnknown?: boolean;
}) {
  const [menuOpen, setMenuOpen] = useState(false);
  const [query, setQuery] = useState("");
  const rootRef = useRef<HTMLDivElement | null>(null);
  const triggerRef = useRef<HTMLSpanElement | null>(null);
  const generatedId = useId();
  const baseId = id ?? generatedId;
  const menuId = `${baseId}-attributes`;
  const warningId = `${baseId}-unknown`;

  const knownTokens = useMemo(() => {
    const map = new Map<string, string>();
    for (const [group, tokens] of Object.entries(groups)) {
      for (const token of tokens) {
        if (!map.has(token)) map.set(token, group);
      }
    }
    return map;
  }, [groups]);

  const tokens = useMemo(
    () =>
      value
        .split(separator.trim() || ",")
        .map((part) => part.trim())
        .filter(Boolean),
    [value, separator],
  );

  const unknownTokens = tokens.filter((token) => !knownTokens.has(token));
  const showUnknownWarning =
    warnUnknown && mode === "free_text" && unknownTokens.length > 0 && knownTokens.size > 0;

  const writeTokens = (next: string[]) => {
    const unique = next.filter((token, index) => next.indexOf(token) === index);
    onChange(unique.join(separator));
  };

  const removeToken = (token: string) =>
    writeTokens(tokens.filter((item) => item !== token));

  const focusTrigger = () =>
    triggerRef.current?.querySelector<HTMLButtonElement>("button")?.focus();

  const closeMenu = (restoreFocus = false) => {
    setMenuOpen(false);
    if (restoreFocus) focusTrigger();
  };

  const openMenu = () => {
    setMenuOpen(true);
  };

  const addToken = (token: string) => {
    const group = knownTokens.get(token);
    const remaining =
      exclusiveGroups && group
        ? tokens.filter((item) => knownTokens.get(item) !== group)
        : tokens;
    if (remaining.includes(token)) {
      writeTokens(remaining);
      return;
    }
    writeTokens([...remaining, token]);
  };

  useEffect(() => {
    if (!menuOpen) return;
    const onPointerDown = (event: MouseEvent | TouchEvent) => {
      const target = event.target as Node | null;
      if (target && !rootRef.current?.contains(target)) setMenuOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setMenuOpen(false);
        focusTrigger();
      }
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("touchstart", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("touchstart", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [menuOpen]);

  const visibleGroups = Object.entries(groups)
    .map(([group, groupTokens]) => [
      group,
      groupTokens.filter((token) =>
        query.trim() ? token.toLowerCase().includes(query.trim().toLowerCase()) : true,
      ),
    ] as const)
    .filter(([, groupTokens]) => groupTokens.length > 0);

  return (
    <div ref={rootRef} className="relative space-y-1.5">
      <div className="rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] p-3 transition-colors focus-within:border-[var(--c-focus-border)]">
        <div className="flex items-start justify-between gap-2">
          <div className="flex min-w-0 flex-1 flex-wrap items-center gap-1.5">
            {tokens.map((token) => {
              const known = knownTokens.has(token);
              return (
                <span
                  key={token}
                  className={cn(
                    "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px]",
                    known
                      ? "border-[var(--c-border)] text-[var(--c-ink-2)]"
                      : "border-[var(--c-warning)]/40 text-[var(--c-warning)]",
                  )}
                  title={known ? undefined : "Unknown attribute; the engine may reject it."}
                >
                  {token}
                  <button
                    type="button"
                    onClick={() => removeToken(token)}
                    aria-label={`Remove ${token}`}
                    title={`Remove ${token}`}
                    className="cursor-pointer text-[var(--c-ink-3)] hover:text-[var(--c-ink)] ds-focus"
                  >
                    <X className="h-3 w-3" />
                  </button>
                </span>
              );
            })}
          </div>

          <div className="flex shrink-0 items-center gap-1">
            {onSurpriseMe && (
              <Button
                type="button"
                size="sm"
                variant="ghost"
                onClick={onSurpriseMe}
                className="h-7 gap-1 px-2 text-[11px]"
                title={surpriseLabel}
              >
                <Sparkles className="h-3 w-3" />
                {surpriseLabel}
              </Button>
            )}
            <span ref={triggerRef} className="relative inline-flex">
              <Button
                type="button"
                size="sm"
                variant="ghost"
                aria-expanded={menuOpen}
                aria-haspopup="dialog"
                aria-controls={menuOpen ? menuId : undefined}
                onClick={() => (menuOpen ? closeMenu() : openMenu())}
                onKeyDown={(event) => {
                  if (event.key === "Escape" && menuOpen) {
                    event.stopPropagation();
                    closeMenu(true);
                  }
                }}
                className="h-7 gap-1 px-2 text-[11px]"
              >
                <Plus className="h-3 w-3" />
                {attributesLabel}
              </Button>

              {menuOpen && (
                <div
                  id={menuId}
                  role="dialog"
                  aria-label={attributesLabel}
                  className="absolute right-0 top-full z-40 mt-1 w-72 max-w-[calc(100vw-2rem)] space-y-2 rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] p-2.5"
                  onKeyDown={(event) => {
                    if (event.key === "Escape") {
                      event.stopPropagation();
                      event.preventDefault();
                      closeMenu(true);
                    }
                  }}
                >
                  <Input
                    value={query}
                    onChange={(event) => setQuery(event.target.value)}
                    placeholder="Search attributes..."
                    aria-label="Search attributes"
                    autoFocus
                    className="h-8 text-xs"
                  />
                  <div className="max-h-52 space-y-2 overflow-y-auto">
                    {visibleGroups.length === 0 ? (
                      <p className="px-1 py-2 text-[11px] text-[var(--c-ink-3)]">
                        No attributes match.
                      </p>
                    ) : (
                      visibleGroups.map(([group, groupTokens]) => (
                        <div key={group} className="space-y-1">
                          <div className="text-[10px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
                            {groupLabels?.[group] || group}
                          </div>
                          <div className="flex flex-wrap gap-1">
                            {groupTokens.map((token) => (
                              <button
                                key={token}
                                type="button"
                                aria-pressed={tokens.includes(token)}
                                onClick={() => addToken(token)}
                                className={cn(
                                  "cursor-pointer rounded-full border border-[var(--c-border)] px-2 py-0.5 text-[11px] text-[var(--c-ink-2)] transition-colors hover:border-[var(--c-border-strong)] hover:text-[var(--c-ink)] ds-focus",
                                  tokens.includes(token) &&
                                    "bg-[var(--c-active)] text-[var(--c-ink)]",
                                )}
                              >
                                {token}
                              </button>
                            ))}
                          </div>
                        </div>
                      ))
                    )}
                  </div>
                </div>
              )}
            </span>
          </div>
        </div>

        {mode === "free_text" ? (
          <>
            <Textarea
              id={baseId}
              rows={rows}
              value={value}
              placeholder={placeholder}
              onChange={(event) => {
                const next = event.target.value;
                if (next.endsWith("/")) {
                  openMenu();
                  onChange(next.slice(0, -1));
                  return;
                }
                onChange(next);
              }}
              onKeyDown={(event) => {
                if (event.key === "Escape" && menuOpen) {
                  event.stopPropagation();
                  closeMenu();
                }
              }}
              aria-describedby={showUnknownWarning ? warningId : undefined}
              className="mt-2 resize-none border-0 bg-transparent p-0 hover:border-transparent focus:border-transparent focus:outline-none"
            />
            <p className="mt-1 text-[10.5px] text-[var(--c-ink-3)]">
              Type freely, or type / to insert an attribute
            </p>
          </>
        ) : tokens.length === 0 ? (
          <p className="mt-2 text-[13px] text-[var(--c-ink-3)]">
            {onSurpriseMe
              ? "Pick attributes from Add attribute or click Surprise me"
              : "Pick attributes from Add attribute"}
          </p>
        ) : (
          <p
            className="mt-2 truncate text-[11px] text-[var(--c-ink-3)]"
            title={`Engine text: ${value}`}
          >
            Engine text: {value}
          </p>
        )}
      </div>

      {showUnknownWarning && (
        <p id={warningId} className="text-[10.5px] text-[var(--c-warning)]">
          Unknown attribute{unknownTokens.length > 1 ? "s" : ""}:{" "}
          {unknownTokens.join(", ")}. The engine may reject these.
        </p>
      )}
    </div>
  );
}
