# DESIGN.md - Abogen Design System

Abogen is a calm, local-first audiobook creation and reading workspace. The design system prioritizes legibility, predictable density, crisp hairline hierarchy, and zero visual clutter so long reading and narration sessions stay effortless.

For implementation mechanics (concentric corner utilities, shared `SETTINGS_REGISTRY` / `<SettingsField>` wiring, the connection gate, and toast behavior), see [docs/design-system.md](docs/design-system.md). `DESIGN.md` is the single source of truth for visual identity, color tokens, typography, depth rules, and layout grammar.

---

## 1. Visual Theme & Atmosphere

- **Monochrome Minimal design:** Pure neutral light (`#f7f7f7` canvas / `#ffffff` surfaces) and dark (`#0f0f0f` canvas / `#181818` surfaces) palettes with zero blue, indigo, purple, pink, cyan, or teal chrome. Content (book covers, chapter prose, voice catalogs, and controls) takes center stage with generous negative space and zero marketing chrome.
- **Strictly flat craft:** No `box-shadow`, no drop shadows, no blur halos, and no glow rings. Depth and grouping are communicated exclusively through subtle surface-step contrast, 1px hairline borders (`--border-width`), and spatial rhythm.
- **One unified background surface:** Every raised or inset item - cards, panels, modals, the left navigation rail, inputs, dropdowns, menus, alerts, badges, pills and selected options - shares the single `--c-surface` color over the `--c-canvas` page background. `--c-hover` is the only translucent interactive tint. There are no separate near-duplicate neutral background tokens.
- **Restrained semantic color:** UI chrome stays monochrome (`--c-accent` is charcoal in light mode and soft white in dark mode, paired with `--c-accent-ink`). Green (`--c-local` / `--c-local-hover`) is reserved for active play/playback controls and local engine/model/voice icons; amber and red appear only for warnings and errors.

---

## 2. Color Palette & Roles

All colors live once in `:root` (light) and `html.dark` (dark) inside `frontend/src/styles/globals.css`. Components must reference CSS custom properties and never hardcode raw hex palettes.

### Surface & Canvas Hierarchy

| Token | Light Mode | Dark Mode | Functional Role |
|---|---|---|---|
| `--c-canvas` | `#f7f7f7` | `#0f0f0f` | Main workspace background behind cards and pages, and inset segmented tracks |
| `--c-surface` | `#ffffff` | `#181818` | The one item background: sidebar, cards, panels, modals, inputs, dropdowns, menus, alerts, badges, pills, and selected options |
| `--c-hover` | `rgba(0, 0, 0, 0.045)` | `rgba(255, 255, 255, 0.06)` | Single subtle interactive hover/active overlay and muted inset fill (tracks, skeletons) |

### Borders & Neutral Focus

| Token | Light Mode | Dark Mode | Functional Role |
|---|---|---|---|
| `--c-border` | `rgba(0, 0, 0, 0.085)` | `rgba(255, 255, 255, 0.09)` | Hairline dividers, card borders, list separators |
| `--c-border-strong` | `rgba(0, 0, 0, 0.16)` | `rgba(255, 255, 255, 0.18)` | Secondary button outlines, dropdown/select triggers, and pop-up/modal borders |
| `--c-focus-border` | `#737373` | `#a3a3a3` | Neutral keyboard focus outline for `.ds-focus` controls and range slider thumbs (`--outline-width` + `--outline-offset`) |
| `--c-field-border-active` | `rgba(0, 0, 0, 0.28)` | `rgba(255, 255, 255, 0.28)` | Shared subdued hover and active/focus outline for text boxes, textareas and select triggers |

### Text & Primary Actions

| Token | Light Mode | Dark Mode | Functional Role |
|---|---|---|---|
| `--c-ink` | `#141414` | `#f5f5f5` | Headings, body prose, input values, active labels |
| `--c-ink-2` | `#525252` | `#a3a3a3` | Supporting copy, descriptions, secondary icon/button labels |
| `--c-ink-3` | `#737373` | `#737373` | Captions, metadata, timestamps, muted hints |
| `--c-primary` | `#141414` | `#f5f5f5` | High-contrast monochrome primary button fill |
| `--c-primary-hover` | `#2b2b2b` | `#e5e5e5` | Primary button hover fill |
| `--c-primary-ink` | `#ffffff` | `#0f0f0f` | Text color on primary action fill |

### Accent & Semantic Status

| Token | Light Mode | Dark Mode | Functional Role |
|---|---|---|---|
| `--c-accent` | `#171717` | `#e5e5e5` | Monochrome highlight for `accent` buttons, active reader cues, active progress bars, restore button |
| `--c-accent-hover` | `#2e2e2e` | `#d4d4d4` | Accent button hover state |
| `--c-accent-ink` | `#ffffff` | `#111111` | Text and thumb contrast color on `--c-accent` fills |
| `--c-accent-soft` | `rgba(0, 0, 0, 0.065)` | `rgba(255, 255, 255, 0.1)` | Soft neutral badge and highlight tint |
| `--c-success` | `#15803d` | `#4ade80` | Installed models, verified states, completed conversions |
| `--c-success-soft` | `rgba(21, 128, 61, 0.1)` | `rgba(74, 222, 128, 0.14)` | Success badge & inline banner background |
| `--c-warning` | `#b45309` | `#fbbf24` | Missing runtime, dirty state, non-blocking warnings |
| `--c-warning-soft` | `rgba(180, 83, 9, 0.1)` | `rgba(251, 191, 36, 0.14)` | Warning badge & alert banner background |
| `--c-danger` | `#b91c1c` | `#f87171` | Destructive actions, errors, missing files |
| `--c-danger-soft` | `rgba(185, 28, 28, 0.1)` | `rgba(248, 113, 113, 0.14)` | Error badge & inline error banner background |
| `--c-api` | `#525252` | `#a3a3a3` | Neutral API/cloud marker (no blue hue) |
| `--c-api-strong` | `#171717` | `#f5f5f5` | Emphasized API labels on neutral tints |
| `--c-api-soft` | `rgba(0, 0, 0, 0.06)` | `rgba(255, 255, 255, 0.08)` | Soft neutral API/cloud chip and icon background |
| `--c-local` | `#15803d` | `#4ade80` | Local engine, model and voice icons only, never text; distinct from `--c-success` checkmarks (>= 3:1 contrast on surfaces), also used for active play/selected buttons |
| `--c-local-hover` | `#166534` | `#22c55e` | Hover fill for active green play buttons |
| `--c-local-soft` | `rgba(21, 128, 61, 0.1)` | `rgba(74, 222, 128, 0.14)` | Soft local engine/model/voice chip background |

---

## 3. Typography Rules

All fonts are bundled locally for offline-first desktop and web reliability:

- **UI Sans (`Inter`):** `@fontsource/inter` weights 400, 500, 600, 700.
- **Technical Mono (`JetBrains Mono`):** `@fontsource/jetbrains-mono` weights 400, 500 - used for paths, formula strings, SHA/ID tokens, and keyboard shortcuts.
- **Numeric alignment:** Always apply Tailwind `tabular-nums` (`font-variant-numeric: tabular-nums`) on durations, file sizes, speeds (`1.2x`), disk free capacity, progress percentages, and chapter/voice counters.

| Token | Value | Role |
|---|---|---|
| `--font-title` | `20px` | Page header titles (`PageHeader`, `tracking: var(--tracking-tight)`, weight 600) |
| `--font-lg` | `15px` | Subtitles, modal headings, card headers |
| `--font-section` | `14px` | Section headings inside cards and drawers |
| `--font-md` | `13.5px` | Standard body text, input text, primary control labels |
| `--font-sm` | `12px` | Helper copy, dense list metadata, secondary buttons (`sm`) |
| `--font-xs` | `11px` | Uppercase section kickers, badges, status pills, keyboard hints |
| `--tracking-tight` | `-0.015em` | Optical tightening on page titles and large headings |

---

## 4. Component Stylings

Every control imports from `frontend/src/components/ui/` (`primitives.tsx`, `Dropdown.tsx`, `Modal.tsx`, `Dialog.tsx`, `StatusBadge.tsx`, `ToastContainer.tsx`, `SelectionPill.tsx`). Never build raw HTML `<select>` or `<input type="range">` in feature pages.

- **Buttons (`Button`, `ButtonLink`, `IconButton`):** Fixed shared height `--control-height` (`36px`; square icon `--control-height-icon` `36px`) and `rounded-md` (`--radius-md`). Variants: `primary`, `accent`, `secondary`, `ghost`, `danger`. `ButtonLink` and `buttonClassName` reuse the same recipe for router links and custom triggers so interactive controls are never nested inside one another. All interactive states use clean color transitions + flat active press opacity, plus `.ds-focus` for keyboard navigation.
- **Inputs & Textareas (`Input`, `Textarea`, `SearchInput`):** Control height `--control-height`, `--c-surface` background and `--c-border` resting border matching the surrounding container, with the same subdued `--c-field-border-active` outline for both hover and active/focus and no browser outline. Disabled controls drop to 55% opacity with `cursor-not-allowed`.
- **Language selection:** One shared language system normalizes codes across models, keeps provider lists scoped to supported languages only, maps equivalent base languages (`en-US`/`en-GB`/`en`, `pt-BR`/`pt`) when the narrator model changes, and falls back to a supported language instead of keeping a stale unsupported value.
- **Playback & Voice Preview Controls:** Voice preview buttons and reader/player play buttons keep the monochrome primary fill (`--c-primary`) while idle. Selected voice preview buttons and active playing/loading buttons use the shared green (`--c-local`, hover `--c-local-hover`, glyph `--c-primary-ink`). Selected idle rows render a flat `--c-local` outline ring pulse on selection, transitioning smoothly back to the default primary surface on hover to reveal Play. Loading/buffering states dim the green fill (60% or 75% opacity) with a wait cursor.
- **Dropdowns, Popovers & Sliders (`Select`, `Dropdown`, `ActionMenu`, `Popover`, `Slider`):** Custom accessible popovers (`--c-surface` triggers and menus, selected options stay on `--c-surface` with an accent check), anchored panels with viewport-safe placement, and track sliders (`--c-accent` fill via `.ds-slider`) with mouse-wheel step support and zero browser default chrome. `Dropdown`, `ActionMenu`, and `Popover` share placement, re-measure, outside-click and presence internals through `anchoredPanel.ts`.
- **Badges & Status (`Badge`, `StatusBadge`, `StatusDot`, `Alert`, `ProgressBar`):** Compact pill badges (`--radius-full`), flat inline `Alert` banners (`--radius-md`) powered strictly by semantic `--c-success`, `--c-warning`, `--c-danger`, and `--c-accent` tokens, and `ProgressBar` with progressbar ARIA values (min, max, now, value text).
- **Overlays & Escape layering (`overlayStack`):** Modals, dialogs, Popovers, Dropdowns, ActionMenus, the mobile drawer and `SelectionPill` register on one shared overlay stack. Escape closes only the topmost layer, so a nested menu or popover closes before its hosting modal, and Tab stays trapped inside the topmost modal.
- **Lists & Selection (`ListRow`, `SelectionPill`):** Shared row padding, active selection fill (`--c-hover`) with a subtle reserved `--c-border` border, Shift/Ctrl range support, consistent dirty/invalid row states across Chapters and the Kokoro Voice Mixer, and alphabetical ordering for Models lists and model groups using the shared case-insensitive comparator, while each model's voices keep their existing language-category order, split categories by language variant and gender (for example American English female/male, British English female/male), and sort alphabetically inside each category.
- **Choice cards (`RadioCard`, `RadioCardGroup`):** Flat bordered cards (`rounded-md`, `--c-border`, `--c-surface`) for richer single-choice options with a title, description, icon or badge. The selected card keeps the shared `--c-surface` background with an `--c-accent` border and radio indicator (the `tile` layout centers the icon above a short label for compact visual choices); arrow keys move and select within the group, and `.ds-focus` keeps focus neutral.
- **Dialogs & Modals (`Modal`, `ModalFooter`, `useDialog`):** Smooth keyframe presence transitions (`--duration-fast` / `--duration-normal` / `--duration-slow` with `--ease-out` / `--ease-in-out`) using `--radius-xl` containers with zero backdrop-blur distortion.
- **Toasts (`ToastContainer`):** Minimal neutral cards anchored bottom-right above the persistent player bar and mobile navigation using their measured height, a `--space-4` gap and safe-area inset, so notifications stay visible without covering playback or navigation controls.

### Unified Corner Scale

| Token | Circular Radius | Squircle (`@supports (corner-shape: squircle)`) | Used For |
|---|---|---|---|
| `--radius-2xs` | `4px` | `4px` (round) | Inline highlights, tiny flags |
| `--radius-xs` | `8px` | `11px` | Micro icon buttons (~24px), checkboxes, restore button |
| `--radius-sm` | `12px` | `16px` | Compact icon buttons (28-32px), close buttons, single-line rows |
| `--radius-md` | `16px` | `21px` | Standard `--control-height` buttons, inputs, menus, alerts, segmented tracks |
| `--radius-lg` | `20px` | `27px` | `Card`, drawers, popovers, toasts, dropzones |
| `--radius-xl` | `24px` | `32px` | `Modal` and confirmation dialogs |
| `--radius-2xl` | `32px` | `43px` | Full-bleed showcase cards when needed |
| `--radius-full` | `9999px` | `9999px` (round) | Badges, chips, pills, progress bars, slider thumbs |

---

## 5. Layout Principles

- **Spacing scale:** Defined cleanly from `--space-1` (`4px`) through `--space-2` (`8px`), `--space-3` (`12px`), `--space-4` (`16px`), and `--space-5` (`20px`).
- **Page rhythm:** Pages sit inside a centered `max-w-4xl` or `max-w-5xl` column with `PageHeader` at the top, followed by hairline-separated or `Card`-grouped controls (`space-y-5` / `space-y-6`).
- **Essentials-first settings layouts:** Everyday settings stay directly visible at the top of each section, while power-user and technical settings (`advanced=True`) live inside a calm collapsible "Advanced settings" disclosure that opens automatically during search or when an advanced value differs from default.

---

## 6. Depth & Elevation

Abogen intentionally uses **0dp flat elevation**:
1. Canvas (`--c-canvas`) sits at the bottom.
2. Workspace cards and modals (`--c-surface`) step subtly in value and carry a 1px `--c-border` hairline.
3. Nested controls separate with hairline borders and the single `--c-hover` tint without drop shadows or extra neutral background shades.
4. No element anywhere in CSS or TSX may declare `shadow-*`, `box-shadow`, or `drop-shadow`.

---

## 7. Do's and Don'ts

- **DO** compose controls from `frontend/src/components/ui/` and use `PageHeader`, `Alert`, `LoadingState`, `EmptyState`, `Card`, `Button`, `Badge`.
- **DO** render every user setting through `<SettingsField>` from `SETTINGS_REGISTRY` instead of duplicating labels or option lists.
- **DO** use `.ds-focus` on interactive controls and `--c-focus-border` on text inputs.
- **DO** use `tabular-nums` for changing numeric readouts (duration, speed, file sizes, percentages).
- **DON'T** add `shadow-sm/md/lg`, `box-shadow`, `drop-shadow`, or `ring-*` utilities anywhere.
- **DON'T** introduce blue, indigo, purple, pink, cyan, or teal UI accents for normal chrome; keep main surfaces neutral and reserve green for active playback and local/ready icons.
- **DON'T** hardcode radii like `rounded-[14px]`, pixel heights like `h-[38px]`, or raw `<select>` / `<input type="range">` elements outside `ui/primitives.tsx`.

---

## 8. Responsive Behavior

- **Desktop (`>= 768px`):** Persistent collapsible/resizable left sidebar (`--c-surface`) holding the brand header, Quick Search (`Ctrl+K`) trigger, Workspace (`Home`, `Reader`, `Create`, `Library`) and Studio (`Voices`, `Models`, `Activity`, `Settings`) nav groups with a flat accent bar on the active item, a bottom-docked narrator voice selector (`NarratorChip`) showing the active voice's flag or mix icon, and compact status/theme footer. There is no desktop top header bar, and generous page top padding gives main content breathing room. Stable scrollbar gutter (`.stable-scroll-gutter`) prevents horizontal shift between short and tall pages; sticky bottom player bar when audio is active; multi-column grids where content density benefits. Book covers and Library cards use deterministic editorial bookcloth themes scoped via `[data-book-theme]` so every book is visually distinguishable while app chrome stays minimal. Toasts clear the player bar instead of overlapping it.
- **Mobile (`< 768px`):** Sidebar collapses cleanly into an off-canvas slide-over drawer triggered by a compact mobile-only top bar with menu button, section title, and quick search icon; header action bars wrap cleanly via `flex-wrap`; stacked single-column forms preserve full `--control-height` (`36px+`) tap targets and prevent horizontal overflow (`overflow-x-hidden`). Toasts sit above the combined player bar and bottom navigation with safe-area padding.

---

## 9. Agent Prompt Guide

When building or updating any UI surface in Abogen:
1. Check `DESIGN.md` first for color tokens (`--c-*`), type sizes (`--font-*`), spacing (`--space-*`), and corner rules (`--radius-*`).
2. Import primitives (`Button`, `ButtonLink`, `Input`, `Textarea`, `Select`, `Dropdown`, `ActionMenu`, `Switch`, `Slider`, `Card`, `Badge`, `ProgressBar`, `Alert`, `LoadingState`, `PageHeader`, `Modal`, `Popover`, `useDialog`, `ListRow`, `RadioCardGroup`, `SelectionPill`) from `frontend/src/components/ui`.
3. Reuse shared helpers for formatting (`lib/format.ts`), query invalidation (`lib/queryInvalidation.ts`), structured preview errors (`lib/previewErrorPayload.ts`, `lib/voicePreviewErrors.ts`), overlay Escape/focus layering (`lib/overlayStack.ts`) and scroll memory (`lib/scrollMemory.ts`, `useScrollMemoryKey`) instead of adding local copies.
4. Never hand-roll settings widgets (`<SettingsField>` handles them cleanly from `SETTINGS_REGISTRY`).
5. Verify in both **light and dark** themes, **desktop and mobile** viewports, and run `cd frontend && npm run typecheck && npm test && npm run build`.
