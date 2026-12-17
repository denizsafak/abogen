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
 * Every attribute group is shown inline below the selected-tag bar (compact
 * labelled chip rows) instead of hiding behind an add-attribute popover, so
 * the whole vocabulary is visible and one click away.
 *
 * The whole control is one focal box: chosen tags and the top-right actions
 * live on the bar inside it, while free-text mode opens its attribute picker
 * as an anchored popover so the surrounding page never shifts. The picker is
 * fully keyboard navigable (arrow keys move between attributes, Enter adds
 * one, Escape closes only the picker and returns focus to its trigger), and
 * tag removal works from the keyboard both through the labelled remove
 * buttons and with Backspace in an empty prompt field.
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
  labelId,
  describedBy,
  invalid = false,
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
  /** Id of a visible heading that names the prompt field. */
  labelId?: string;
  /** Id of a visible validation or helper message for the prompt field. */
  describedBy?: string;
  /** Marks the prompt field invalid so assistive tech announces the error. */
  invalid?: boolean;
}) {
  const [menuOpen, setMenuOpen] = useState(false);
  const [query, setQuery] = useState("");
  const rootRef = useRef<HTMLDivElement | null>(null);
  const panelRef = useRef<HTMLDivElement | null>(null);
  const triggerRef = useRef<HTMLSpanElement | null>(null);
  const optionRefs = useRef<Array<HTMLButtonElement | null>>([]);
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

  const visibleGroups = Object.entries(groups)
    .map(([group, groupTokens]) => [
      group,
      groupTokens.filter((token) =>
        query.trim() ? token.toLowerCase().includes(query.trim().toLowerCase()) : true,
      ),
    ] as const)
    .filter(([, groupTokens]) => groupTokens.length > 0);

  const visibleOptions = visibleGroups.flatMap(([group, groupTokens]) =>
    groupTokens.map((token) => ({ group, token })),
  );
  const optionIndex = new Map(
    visibleOptions.map((option, index) => [`${option.group}\u0000${option.token}`, index]),
  );

  const describedByIds = [describedBy, showUnknownWarning ? warningId : undefined]
    .filter(Boolean)
    .join(" ");
  const resolvedDescribedBy = describedByIds || undefined;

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

  const focusOption = (index: number) => {
    if (visibleOptions.length === 0) return;
    const next =
      ((index % visibleOptions.length) + visibleOptions.length) % visibleOptions.length;
    optionRefs.current[next]?.focus();
  };

  const focusableInPanel = () =>
    Array.from(
      panelRef.current?.querySelectorAll<HTMLElement>(
        'button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex="-1"])',
      ) ?? [],
    ).filter((el) => el.offsetParent !== null || el === document.activeElement);

  const handlePanelKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (event.key === "Escape") {
      // Close the picker first. Stopping propagation keeps the hosting
      // Modal open and focus returns to the button that opened it.
      event.stopPropagation();
      event.preventDefault();
      closeMenu(true);
      return;
    }

    if (event.key === "Tab") {
      const items = focusableInPanel();
      if (items.length === 0) return;
      const first = items[0];
      const last = items[items.length - 1];
      const active = document.activeElement as HTMLElement | null;
      if (!event.shiftKey && active === last) {
        event.preventDefault();
        first.focus();
      } else if (event.shiftKey && active === first) {
        event.preventDefault();
        last.focus();
      }
      return;
    }

    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const current = optionRefs.current.findIndex(
        (el) => el === document.activeElement,
      );
      if (current === -1) {
        focusOption(event.key === "ArrowDown" ? 0 : visibleOptions.length - 1);
      } else {
        focusOption(current + (event.key === "ArrowDown" ? 1 : -1));
      }
      return;
    }

    if (event.key === "Home" || event.key === "End") {
      if (visibleOptions.length === 0) return;
      event.preventDefault();
      focusOption(event.key === "Home" ? 0 : visibleOptions.length - 1);
      return;
    }

    if (event.key === "Enter") {
      // Attribute chips are native buttons, so Enter already activates the
      // focused one. From the search field, Enter adds the first match.
      const active = document.activeElement as HTMLElement | null;
      if (active?.tagName !== "BUTTON" && visibleOptions.length > 0) {
        event.preventDefault();
        addToken(visibleOptions[0].token);
      }
    }
  };

  useEffect(() => {
    if (!menuOpen) return;
    const onPointerDown = (event: MouseEvent | TouchEvent) => {
      const target = event.target as Node | null;
      if (target && !rootRef.current?.contains(target)) setMenuOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        // Capture phase: the picker closes before the hosting Modal sees
        // Escape, so one key press never closes both layers.
        event.preventDefault();
        event.stopPropagation();
        setMenuOpen(false);
        focusTrigger();
      }
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("touchstart", onPointerDown);
    document.addEventListener("keydown", onKeyDown, true);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("touchstart", onPointerDown);
      document.removeEventListener("keydown", onKeyDown, true);
    };
  }, [menuOpen]);

  const removeLastToken = () => {
    if (tokens.length === 0) return;
    removeToken(tokens[tokens.length - 1]);
  };

  const attributeChipClass = (active: boolean) =>
    cn(
      "inline-flex min-h-[44px] min-w-[44px] cursor-pointer items-center justify-center rounded-full border px-2.5 py-1 text-[11px] transition-colors ds-focus sm:min-h-0 sm:min-w-0 motion-reduce:transition-none",
      active
        ? "border-[var(--c-accent)] bg-[var(--c-surface)] text-[var(--c-accent)]"
        : "border-[var(--c-border)] bg-[var(--c-surface)] text-[var(--c-ink-2)] hover:border-[var(--c-border-strong)] hover:text-[var(--c-ink)]",
    );

  const inlineAttributeGroups = (
    <div className="mt-3 space-y-2.5 border-t border-[var(--c-border)] pt-3">
      {Object.entries(groups)
        .filter(([, groupTokens]) => groupTokens.length > 0)
        .map(([group, groupTokens]) => {
          const label = groupLabels?.[group] || group;
          return (
            <div
              key={group}
              role="group"
              aria-label={label}
              className="flex flex-col gap-1.5 sm:flex-row sm:items-start"
            >
              <span className="w-24 shrink-0 pt-1 text-[10px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
                {label}
              </span>
              <div className="flex flex-wrap gap-1.5">
                {groupTokens.map((token) => {
                  const active = tokens.includes(token);
                  return (
                    <button
                      key={token}
                      type="button"
                      aria-pressed={active}
                      onClick={() => addToken(token)}
                      className={attributeChipClass(active)}
                    >
                      {token}
                    </button>
                  );
                })}
              </div>
            </div>
          );
        })}
    </div>
  );

  return (
    <div ref={rootRef} className="relative space-y-1.5">
      <div
        role={mode === "choices_only" ? "group" : undefined}
        aria-labelledby={mode === "choices_only" ? labelId : undefined}
        aria-describedby={mode === "choices_only" ? resolvedDescribedBy : undefined}
        aria-invalid={mode === "choices_only" && invalid ? true : undefined}
        className="rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] p-3 transition-colors hover:border-[var(--c-field-border-active)] focus-within:border-[var(--c-field-border-active)] motion-reduce:transition-none"
      >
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
                    className="inline-flex min-h-[44px] min-w-[44px] cursor-pointer items-center justify-center rounded-full text-[var(--c-ink-3)] hover:text-[var(--c-ink)] ds-focus sm:min-h-0 sm:min-w-0 motion-reduce:transition-none"
                  >
                    <X className="h-3 w-3" aria-hidden="true" />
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
                className="h-7 min-h-[44px] min-w-[44px] gap-1 px-2 text-[11px] sm:min-h-0 sm:min-w-0 motion-reduce:transition-none"
                title={surpriseLabel}
              >
                <Sparkles className="h-3 w-3" aria-hidden="true" />
                {surpriseLabel}
              </Button>
            )}
            {mode === "free_text" && (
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
                      event.preventDefault();
                      closeMenu(true);
                    }
                  }}
                  className="h-7 min-h-[44px] min-w-[44px] gap-1 px-2 text-[11px] sm:min-h-0 sm:min-w-0 motion-reduce:transition-none"
                >
                  <Plus className="h-3 w-3" aria-hidden="true" />
                  {attributesLabel}
                </Button>

                {menuOpen && (
                  <div
                    ref={panelRef}
                    id={menuId}
                    role="dialog"
                    aria-label={attributesLabel}
                    className="absolute right-0 top-full z-40 mt-1 w-72 max-w-[calc(100vw-2rem)] space-y-2 rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] p-2.5 motion-reduce:transition-none"
                    onKeyDown={handlePanelKeyDown}
                  >
                  <Input
                    value={query}
                    onChange={(event) => setQuery(event.target.value)}
                    placeholder="Search attributes..."
                    aria-label="Search attributes"
                    autoFocus
                    className="h-8 min-h-[44px] text-xs sm:min-h-0"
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
                            {groupTokens.map((token) => {
                              const index = optionIndex.get(`${group}\u0000${token}`);
                              return (
                                <button
                                  key={token}
                                  ref={(node) => {
                                    if (index !== undefined) optionRefs.current[index] = node;
                                  }}
                                  type="button"
                                  aria-pressed={tokens.includes(token)}
                                  onClick={() => addToken(token)}
                                  className={cn(
                                    "inline-flex min-h-[44px] min-w-[44px] cursor-pointer items-center justify-center rounded-full border border-[var(--c-border)] bg-[var(--c-surface)] px-2 py-0.5 text-[11px] text-[var(--c-ink-2)] transition-colors hover:border-[var(--c-border-strong)] hover:text-[var(--c-ink)] ds-focus sm:min-h-0 sm:min-w-0 motion-reduce:transition-none",
                                    tokens.includes(token) &&
                                      "border-[var(--c-accent)] text-[var(--c-accent)]",
                                  )}
                                >
                                  {token}
                                </button>
                              );
                            })}
                          </div>
                        </div>
                      ))
                    )}
                  </div>
                </div>
                )}
              </span>
            )}
          </div>
        </div>

        {mode === "free_text" ? (
          <>
            <Textarea
              id={baseId}
              rows={rows}
              value={value}
              placeholder={placeholder}
              aria-labelledby={labelId}
              aria-describedby={resolvedDescribedBy}
              aria-invalid={invalid || undefined}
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
                if (event.key === "Backspace" && event.currentTarget.value.length === 0) {
                  if (tokens.length > 0) {
                    event.preventDefault();
                    removeLastToken();
                  }
                  return;
                }
                if (event.key === "Escape" && menuOpen) {
                  event.stopPropagation();
                  event.preventDefault();
                  closeMenu();
                }
              }}
              className="mt-2 resize-none border-0 bg-transparent p-0 hover:border-transparent focus:border-transparent focus:outline-none"
            />
            <p className="mt-1 text-[10.5px] text-[var(--c-ink-3)]">
              Type freely, or type / to insert an attribute
            </p>
          </>
        ) : (
          <>
            {inlineAttributeGroups}
            {tokens.length === 0 ? (
              <p className="mt-2 text-[13px] text-[var(--c-ink-3)]">
                {onSurpriseMe
                  ? "Pick attributes below or click Surprise me"
                  : "Pick attributes below"}
              </p>
            ) : (
              <p
                className="mt-2 truncate text-[11px] text-[var(--c-ink-3)]"
                title={`Engine text: ${value}`}
              >
                Engine text: {value}
              </p>
            )}
          </>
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
