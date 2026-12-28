# Abogen design system

> Visual identity, color roles, typography scale, depth rules, responsive
> behavior, and do/don't rules live in [DESIGN.md](../DESIGN.md) as the single
> visual specification. This document covers the technical wiring and CSS/React
> architecture implementing that specification.

One shared theme for the whole frontend. Every button, input, slider,
toggle, dropdown, pop-up, card, list, menu and tooltip is built from the
components in `frontend/src/components/ui/` and the tokens in
`frontend/src/styles/globals.css`. Pages must not hardcode heights,
radii, spacing, animation timings or focus colours.

## Tokens & Corner System (`styles/globals.css`)

All color (`--c-*`), semantic status (`--c-success`, `--c-warning`,
`--c-danger` + `-soft`), API/cloud accent (`--c-api`, `--c-api-strong`,
`--c-api-soft`), spacing (`--space-1`..`--space-5`), typography
(`--font-xs/sm/md/section/lg/title`, `--tracking-tight`), and flat geometry
tokens are defined once in `:root` (light) and `html.dark` (dark) inside
`frontend/src/styles/globals.css` and cataloged with hex values in
[DESIGN.md](../DESIGN.md). `lib/motion.ts` mirrors `--duration-fast`,
`--duration-normal`, and `--duration-slow` for JS timers that match exit
animations; keep both in sync.

There is exactly one corner system, in `styles/globals.css`. Radius values
exist only as the `@theme` scale tokens (`--radius-2xs` through
`--radius-full`); no component or page may hardcode a radius, use an
arbitrary `rounded-[...]` value, or draw corners with `clip-path`, masks,
or SVG.

| Level | Circular -> Squircle | Used by |
| --- | --- | --- |
| `2xs` | `4px` -> `4px` | Inline text highlights, tiny flags |
| `xs` | `8px` -> `11px` | Tiny icon buttons (~24px), checkboxes, restore-default button, small covers |
| `sm` | `12px` -> `16px` | Compact icon buttons (28-32px), modal close button, single-line rows |
| `md` | `16px` -> `21px` | Controls at `--control-height` (`36px`), menus, segmented tracks, alerts |
| `lg` | `20px` -> `27px` | `Card`, rich popovers, toasts, drawers, dropzone, large covers |
| `xl` | `24px` -> `32px` | `Modal` and confirmation dialogs |
| `2xl` | `32px` -> `43px` | Largest standalone surfaces, when needed |
| `full` | `9999px` | Pills, badges, chips, toggles, progress bars, slider thumbs |

- **Continuous corners:** inside `@supports (corner-shape: squircle)` the
  shared block retunes the scale tokens (~1.33x) and sets
  `corner-shape: squircle` on the rounded utility classes
  (`.rounded-xs`..`.rounded-2xl`, `.rounded-concentric`) rather than a
  universal `*` selector so unrounded text/layout nodes stay fast.
  Engines without support keep clean circular corners from the same tokens.
  `rounded-full` and `rounded-2xs` keep `corner-shape: round` explicitly.
  Borders, outlines, focus rings and overflow clipping follow `corner-shape`
  natively.
- **Concentric nesting:** a child flush near a rounded parent's corner
  uses `inner = max(--radius-xs, outer - gap - --border-width)`, where
  `outer` is the parent's scale level and `gap` is the full distance
  between the outer edges (parent border + padding + child margin). The
  parent declares `corner-outer-lg` (or `md`/`xl`/`2xl`) and `corner-gap-*`
  (`05`=2px, `1`=4px, `15`=6px, `2`..`5` = the space tokens); the child
  uses the shared `rounded-concentric` utility, which computes the radius
  from those tokens - change the parent level or padding and the child
  follows. This is exact for circular corners and approximate for
  squircles. Elements farther from the parent corner than the parent
  radius (book covers inset by a full card padding, modal close buttons,
  icon boxes) use their own scale level instead.
- **Clipping:** rounded parents whose content reaches the edges (cover
  images, divide-y lists, scroll panes) must clip with `overflow-hidden`
  or a scrollable overflow so children cannot poke out of the corners.
- **Focus rings:** `.ds-focus` uses `--outline-width`/`--outline-offset`;
  the engine offsets the outline radius from the element radius and
  follows the same corner shape. No per-element ring CSS.

### Adding a new element

1. Compose the primitives in `components/ui/` first; if none fits, add a
   documented variant there instead of styling a one-off in a page.
2. Give it a scale level from the table above (`rounded-md` for controls,
   `rounded-lg` for cards/popovers, `rounded-xl` for modals). If the
   element sits flush inside a rounded parent, declare the parent's
   `corner-outer-*`/`corner-gap-*` and use `rounded-concentric` on the
   child instead of a level.
3. Reference tokens (`var(--control-height)`, `var(--space-4)`, ...) rather
   than literal pixel values, and check it in dark and light mode, at
   small and large window sizes, with and without `corner-shape` support
   (the circular fallback must still look right).


## Components (`components/ui/`)

| Component | Use |
| --- | --- |
| `Button` | All buttons. Variants: `primary`, `accent`, `secondary`, `ghost`, `danger`. Sizes only change padding - the height is always `--control-height`. `buttonClassName` exposes the shared recipe for custom triggers. |
| `ButtonLink` | Router link styled through the same button recipe. Use it instead of wrapping a `<Button>` inside a `<Link>`, so links keep link semantics without nested interactive controls. |
| `IconButton` | Square icon-only buttons at the control height. |
| `Input` / `Textarea` | Text fields with the shared height, radius, container-matched resting border and thin neutral focus border. |
| `Dropdown` | The one dropdown. Options array API, portal menu, keyboard navigation and typeahead, outside-click/Escape close, viewport-safe placement. Anchored-panel internals are shared through `anchoredPanel.ts`. |
| `Popover` | Anchored pop-up panel (`rounded-lg`, `--c-border-strong`, `--c-surface`, no shadow or blur) opened from a trigger render prop. Rendered in a portal with outside-click and Escape close, viewport-safe start/end placement and the shared popover motion, so it never clips inside scroll areas or modals and never closes the hosting modal. Use it for rich anchored content that is not a select list or action menu. Shares anchored placement, re-measure, outside-click and presence helpers with `Dropdown` and `ActionMenu` via `anchoredPanel.ts`. |
| `ActionMenu` | Three-dot trigger (`orientation`: vertical for list rows, horizontal for header/toolbar overflow) opening a portal menu of imperative actions (Export/Rename/Delete, Import/Export All), sharing `Dropdown`'s placement, keyboard and motion behaviour through `anchoredPanel.ts`. Items support icons, `disabled`, and a `destructive` danger tone; open state is internal unless controlled; no item is pre-highlighted on open. Use it instead of hand-rolled popovers or rows of icon buttons. |
| `Select` | Compatibility wrapper with the classic `<select>`/`<option>` API, rendered through `Dropdown`. Prefer `Dropdown` for new code. |
| `Slider` | Range inputs. No outline, shared track/thumb, mouse-wheel support that respects min/max/step and does not scroll the page. |
| `Switch` | Toggles (44x24px) with hover and neutral focus states. |
| `SegmentedControl` | Mutually exclusive choice groups: bordered canvas track with a surface-filled active segment, radio-group keyboard support. Sizes `md`/`sm`, optional grid layout. Use for enum pickers, reader appearance groups, filter groups, view toggles and presets - never hand-roll button rows. |
| `RadioCard` / `RadioCardGroup` | Flat single-choice cards for options that need a title plus description, icon or badge: `rounded-md`, `--c-border` and `--c-surface`, selected with the accent border and a radio indicator dot. The `tile` layout centers the icon above a short label for compact visual choices. The group adds arrow/Home/End navigation and roving tab focus, and stays neutral under `.ds-focus`. |
| `UnderlineTabs` | Page/filter/view tab rows with an accent underline on the active tab. |
| `ToggleChip` | Pill toggle for tag/multi-select rows (language chips, quick templates, shortcuts), with `accent` (default) and `amber` (favorite) tones. |
| `Checkbox` | Shared checkbox. |
| `Card`, `Badge`, `ProgressBar`, `EmptyState`, `ErrorBoundary` | Surfaces, error recovery, and status primitives. `ProgressBar` renders `role="progressbar"` with `aria-label`, `aria-valuemin`, `aria-valuemax`, `aria-valuenow` and optional `aria-valuetext`; its 0..1 ratio is clamped before painting. |
| `ListSection` / `ListSectionRow` | The one grouped list surface (Models local engines, API providers and spaCy languages): a single `Card` supplies the `lg` corner level and clipping, optional header kicker/description, and flat rows separated by hairline dividers. Never nest another bordered, rounded container inside a list; rows stay flat so the outer radius is the only radius. |
| `Modal` | Pop-ups/dialogs with shared header/body/footer, Escape handling, a Tab focus trap, initial focus and focus return to the opener (nested modals close one layer at a time). Two body layouts: `bodyLayout="scroll"` (default) makes the body the scroll container with `p-5` padding and scrollbar compensation; `bodyLayout="fill"` makes a fixed app shell - the body never scrolls or pads, the panel takes the `height` class (mirroring `maxWidth`), and the content fills the body height with its own internal scroll regions. Use fill for workspace pop-ups (the Kokoro Voice Mixer); never fake flush edges inside a scrolling body with negative margins or scrollbar-width variables. Entrance/exit are the shared `animate-modal-*` / `animate-backdrop-*` keyframe animations driven by `usePresence`, so they play on every open - including first mount and quick reopen - and respect reduced-motion. |
| `ModalFooter` | The shared footer layout for every pop-up and dialog: optional info on the left, actions (Cancel/Save) right-aligned. |
| `Dialog` / `useDialog` | The shared in-app confirm/alert/prompt system replacing operating-system dialogs. Promise API (`confirm`/`alert`/`prompt`), destructive styling, busy state, and initial focus on the safe action for destructive dialogs. Native file open/save dialogs stay native. |
| `RestoreDefaultButton` | Icon-only restore-to-default button with tooltip and accessible label. Render it next to a setting's title only while the value differs from its default; it disappears when they match. |
| `DeferredValueInput` | Text setting entry: typing edits a local draft; Save/Cancel appear when the text differs from the saved value; nothing persists or notifies per key press. |
| `CommitSlider` | Persisted slider: previews locally while adjusting, commits once when the adjustment ends (wheel steps commit immediately). |

Feature dropdowns with icons (for example `LanguageSelect`) are built on
`Dropdown` by passing an `icon` per option, so they inherit the same
height, focus, keyboard and portal behaviour.

## Shared interaction and data helpers

- **Anchored panels (`components/ui/anchoredPanel.ts`):** shared constants
  (`ANCHORED_VIEWPORT_MARGIN`, `ANCHORED_GAP`, `ANCHORED_MIN_HEIGHT`),
  `placeAnchoredPanel` viewport placement, `useAnchoredPanelPosition` rAF
  re-measure loop, `useOutsideClick` and `useAnchoredPanelPresence`. Used by
  `Dropdown`, `ActionMenu` and `Popover`; component-specific sizing, trigger
  keyboard navigation and menu roles stay in each component. `SelectionPill`
  is container-anchored rather than portalled and keeps its own scroll-clamp
  and drag logic.
- **Overlay Escape layering (`lib/overlayStack.ts`):** `useOverlayLayer`,
  `isTopmostOverlay`, `getFocusableElements` and `trapTabKey` provide one
  window Escape listener and topmost-only Tab trap. Modals, dialogs, popovers,
  dropdowns, action menus, selection pills and the mobile drawer register on
  this stack instead of installing local Escape listeners, so a nested overlay
  closes before its hosting modal.
- **Formatting (`lib/format.ts`):** canonical display helpers (`formatBytes`,
  `formatFileSize`, `formatDuration`, `formatClockTime`, `formatRelativeTime`,
  `formatShortDate`, `modelMemoryBytes`, `usageRatio`) keep numeric readouts
  consistent across pages.
- **Query invalidation (`lib/queryInvalidation.ts`):** canonical query-key
  groups and invalidation helpers (`invalidateModels`, `invalidateProviders`,
  `invalidateVoices`, `invalidateActivity`, `invalidateLibrary`) refresh every
  related React Query cache prefix so callers do not drift.
- **Preview errors (`lib/previewErrorPayload.ts`, `lib/voicePreviewErrors.ts`,
  `components/voices/gpuFallback.ts`):** parse structured snake_case preview
  failure payloads, extract the real `gpu_error` text, recognise missing
  engine setup and confirm CPU fallback through the shared dialog. The shared
  failure presenter turns those errors into one toast, setup action or CPU
  retry prompt per failure.
- **Scroll memory (`lib/scrollMemory.ts`,
  `components/layout/ScrollManager.tsx`):** stores only numeric scroll offsets
  per route and inner tab in `sessionStorage` under
  `abogen.scrollPositions.v1`, disables native history restoration, retries
  async content restoration for a bounded window and cancels on user intent.
  Pages with inner tabs declare their scope with `useScrollMemoryKey`.
- **Toast placement (`components/ui/ToastContainer.tsx`):** measures the
  actual height of the persistent player bar and mobile bottom navigation,
  then positions the fixed stack above them with a `--space-4` gap and a
  safe-area bottom inset. Stacking, dedupe, swipe and presence transitions are
  unchanged.

## Voice studio components (`components/voices/`)

The Voice Cloner and Voice Designer are their own job-fitted guided
workspaces, not copies of the Kokoro Voice Mixer shell. Each opens in the
shared `Modal` fill layout but walks through the steps for its own job
(record or upload a reference clip, or describe and generate a designed
voice), with its own saved-work list, editor pane and settings pop-up. The
mixer's blend formula, preset catalog and mix rows stay in the mixer.

Their shared pieces:

- `TagPromptInput`: the editable design prompt with removable attribute tags,
  a generated attribute menu, `/` as an insert trigger and soft warnings for
  unknown tokens. The prompt is plain text; recognised tokens become tags.
- `ReferenceAudio` (`AudioWaveform`, `clipLengthAdvice`): decode the local
  reference clip, draw the peak overview with the trim range dimmed, and give
  plain length advice before saving.
- `duplicate*`, `export` and the unsaved-change guard are shared behaviour in
  both studios; destructive actions use the shared dialog system.

## Shared settings system

Every setting is defined once in the backend registry
(`SETTINGS_REGISTRY` in `abogen/domain/settings_core.py`: key, type,
default, title/label, description, allowed values, range, widget) and
served from `GET /api/settings/schema` (which also carries
`integration_defaults` for the nested Audiobookshelf/Calibre objects).
The frontend renders settings through `SettingsField`, reading and
writing the one shared store in `lib/settings.tsx` (React Query cache):
changes apply and persist immediately everywhere, validate against the
schema before saving (rolling back with a clear error on failure), and
notify once per setting (repeated changes update the same toast).
Sliders commit when the adjustment ends; text inputs are deferred
behind Save/Cancel. Option lists and ranges come only from the schema
(`getSettingOptions` in `lib/settingsCore.ts`); page code never keeps
its own copy of a list or range. The server validates every write
against the same registry and rejects unknown keys, wrong types, and
out-of-range or not-allowed values.

Child settings (shown only while a parent setting has a certain value,
for example "Create a merged version at the end" under "Save each
chapter separately") declare a `visible_when` rule in the registry
(`{"key": ..., "equals": ...}` or `{"key": ..., "not_equals": ...}`).
`SettingsField` evaluates it everywhere - store mode and per-book
override mode alike - animating the child open/closed while keeping its
saved value; the child row renders exactly like every other setting with no
special indentation. Never hand-roll parent/child conditionals in page code,
and backend consumers ignore a child value while its rule is unmet.

Adding a setting:

1. Add one `Setting(...)` entry to `SETTINGS_REGISTRY` with key, type,
   default, label, help text, and (for choices) `valid_values` +
   `option_labels` or (for numbers) `min_value`/`max_value`. Add a
   `visible_when` rule when the setting belongs under a parent.
2. Place `SettingsField` with that schema item where it belongs. For a
   slider, declare `step`, `unit` and `presets` on the registry entry
   itself; `SettingsField` holds no numeric spec of its own.

Per-book overrides (the New page): most fields are per-book overrides.
`BookSettingsPanel` renders the same schema fields through
`SettingsField` in controlled override mode
(`value`/`onValueChange`/`restoreValue`): identical titles, help,
options and ranges, bound to a local per-book value that stays
separate from the global one. Untouched fields follow global changes;
the shared restore button returns a field to the current global value.
The exceptions are the narrator voice, language and speech speed: those
are the global settings themselves on this page (the narrator card
opens the one voice picker and writes the shared selection; language
and speed write through the store), so edits there update Settings,
Voices and the Reader immediately. The language option list on this
page is provider-derived (the chosen engine's supported languages).
Everyday settings render at the top of each section; technical `advanced`
settings sit inside a collapsible "Advanced settings" disclosure that opens
automatically when searching or when an advanced value is modified.

## Connection gate and notifications

The router only renders behind `ConnectionGate`
(`components/layout/ConnectionGate.tsx`, screens in
`ConnectionScreens.tsx`, probe in `lib/connection.ts`): until the
backend answers a full probe (`/api/health` + authorized
`/api/capabilities`) a landing screen shows staged progress; if it
never answers, or an established connection stays down past a 2.5s
grace period, a full-screen "Cannot connect / Connection lost" error
replaces the shell (auto-retrying, with Try again / Reload escape
hatches); a backend answering 401 gets a distinct sign-in screen whose
token prompt redirects through the backend's `/?t=...` exchange. This
prevents the bare data-less shell a fresh browser (Firefox without a
session cookie, or static files served without the backend) used to
show. Providers above the gate stay mounted across reconnects.

Notifications (`ToastContainer`) are minimal neutral cards: one shared
thin neutral border for every tone (no colored outlines, no blur, no
shadows), tone carried only by a small soft-tinted glyph chip,
title/detail typography, low-key copy/dismiss icon buttons, hover or
focus pauses auto-dismiss, and the shared fade/slide `toast-in` /
`toast-out` token animations. The fixed stack measures the persistent
player bar and mobile bottom navigation and sits above them with a
`--space-4` gap plus safe-area bottom inset, so it clears the bottom
chrome at every breakpoint.

## Rules for new elements

1. Compose the primitives above. If none fits, add a documented variant
   to `primitives.tsx`/`Dropdown.tsx` instead of styling a one-off
   element in a page.
2. Reference tokens (`var(--control-height)`, `var(--space-4)`, ...) and
   the Corner system scale/concentric utilities above rather than literal
   pixel values or arbitrary radius values.
3. Focus must use `--c-focus-border` (thin border/outline only, no glow or shadow). Never
   use the accent colour for focus outlines on inputs or controls.
4. Sliders must use `<Slider>` so wheel scrolling works everywhere,
   including the player bar.
5. Check new elements in dark and light mode and at small and large
   window sizes.

## Layout notes

- The left panel is resizable by dragging its edge (208px to 320px,
  keyboard-adjustable via `hooks/useSidebarResize.ts`) and remembers its
  width and minimized state in `localStorage`. When minimized it collapses
  to 56px, hides the "Audiobook generator" subtitle, separates Workspace
  and Studio nav groups with a hairline divider, and shows the expand
  button above the first nav item.
- The universal Command Palette (`Ctrl+K` / `Cmd+K`, powered by
  `lib/commandSearch.ts`) searches Pages & Actions, Library Books,
  Settings (deep-linking to `/settings/<section>?q=<label>`), and Voices
  (updating the global narrator selection), with IME-safe Enter handling.
- Settings exposes a `Modified (N)` filter chip, per-section modified
  counts on the category rail, a confirmed `Reset section` action, and
  `?q=` deep-linking.
- Home displays `GettingStartedCard` when no local voice engine or Library
  folder is set up yet (auto-hides once both are ready, dismissible for
  the session), and includes a one-click narrator voice preview.
- Create's `BookSettingsPanel` surfaces a live count of per-book overrides
  (`countBookOverrides` in `components/studio/studioOptions.ts`) with a
  one-click `Reset overrides` control.
- Marks such as a book's finished state live next to the book's audio in
  its `.abogen.json` sidecar (see `abogen/application/book_sidecar.py`),
  never in app storage.
- Connection-screen retries use bounded backoff (1s doubling to a 10s cap in `lib/connection.ts` `retryDelayMs`); screens show only the bounded "next check in Xs" countdown, never an ever-growing elapsed counter.
