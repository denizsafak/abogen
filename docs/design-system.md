# Abogen design system

One shared theme for the whole frontend. Every button, input, slider,
toggle, dropdown, pop-up, card, list, menu and tooltip is built from the
components in `frontend/src/components/ui/` and the tokens in
`frontend/src/styles/globals.css`. Pages must not hardcode heights,
radii, spacing, animation timings or focus colours.

**Flat design rule:** no glow or shadow effects on any element - no
`box-shadow`, drop shadows, or halo rings. Hover states change
background/border/text color; keyboard focus uses a thin neutral
outline (`.ds-focus`) or a thin neutral border (inputs).

## Tokens (`styles/globals.css`)

Defined once on `:root` (light) and `html.dark` (dark), with the corner
radius scale in Tailwind's `@theme` block at the top of the same file:

| Token | Meaning |
| --- | --- |
| `--space-1` ... `--space-6` | Spacing scale (4px to 24px) |
| `--radius-2xs` ... `--radius-full` | Corner radius scale (see Corner system below); controls use `rounded-md` |
| `--border-width`, `--outline-width`, `--outline-offset` | Border and focus-outline geometry shared by every surface |
| `--control-height` / `--control-height-icon` | The height of every button, input and dropdown trigger (36px) |
| `--font-xs/sm/md/lg` | Type sizes |
| `--duration-fast/normal/slow`, `--ease-out`, `--ease-in-out` | The one shared animation token set for pop-ups, dialogs, notifications, dropdowns, panels and page elements. `lib/motion.ts` mirrors the millisecond values for JS timers that must match exit animations - keep them in sync |
| `--c-*` | Colour palette (canvas, sidebar, surface, surface-hover, ink, accent, ...). `--c-surface-hover` is the opaque hover surface that brightens rather than darkens |
| `--c-focus-border` | Neutral focus outline/border (never the orange accent). Inputs show only a thin neutral border; buttons/controls use the `.ds-focus` thin outline |

## Corner system

There is exactly one corner system, in `styles/globals.css`. Radius values
exist only as the `@theme` scale tokens below; no component or page may
hardcode a radius, use an arbitrary `rounded-[...]` value, or draw corners
with `clip-path`, masks or SVG.

| Level | Token (circular) | Used by |
| --- | --- | --- |
| `2xs` (4px) | `--radius-2xs` | Inline text highlights, tiny flags |
| `xs` (8px) | `--radius-xs` | Tiny icon buttons (~24px boxes: `p-1` buttons, 24px squares), checkboxes, restore-default button, small book covers |
| `sm` (12px) | `--radius-sm` | Compact icon buttons (28-32px boxes), h-8 text buttons, logos, single-line list rows, modal close button |
| `md` (16px) | `--radius-md` | Controls at control height (buttons, inputs, textareas, dropdown triggers), dropdown menus and small menus, segmented tracks, alerts and inset panels, primary navigation rows, multiline list rows, medium book covers |
| `lg` (20px) | `--radius-lg` | Cards, rich popovers, toasts, drawer/job panels, dropzone, large book covers, icon tiles (40px+) |
| `xl` (24px) | `--radius-xl` | Modals/dialogs |
| `2xl` (32px) | `--radius-2xl` | Largest standalone surfaces, when needed |
| `full` | `--radius-full` | Pills, badges, chips, toggles and slider thumbs, progress bars, player transport buttons, circular avatars/buttons |

Levels are chosen by the element's smaller dimension and role, not by
taste per instance: interactive elements sit near a third of their height
(24px box -> `xs`, 28-32px -> `sm`, 36px control height -> `md`), rows use
`sm` when single-line and `md` when taller, multiline, or primary
navigation, images scale with their size (book covers `xs`/`xs`/`md`/`lg`
for xs/sm/md/lg), and containers step up by role (menu `md`, card/popover
`lg`, modal `xl`).

- **Continuous corners:** inside `@supports (corner-shape: squircle)` the
  shared block retunes the scale tokens (roughly 1.33x, e.g. `md` 16px to
  21px, so a squircle reads as round as the circular original) and sets
  `corner-shape: squircle` once for the app. Engines without support
  (Firefox today; older WebKit/WebView runtimes) keep clean circular
  corners from the same tokens. `rounded-full` and `rounded-2xs` keep
  `corner-shape: round` explicitly. Borders, outlines, focus rings and
  overflow clipping follow `corner-shape` natively.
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
| `Button` | All buttons. Variants: `primary`, `accent`, `secondary`, `ghost`, `danger`. Sizes only change padding - the height is always `--control-height`. |
| `IconButton` | Square icon-only buttons at the control height. |
| `Input` / `Textarea` | Text fields with the shared height, radius and thin neutral focus border. |
| `Dropdown` | The one dropdown. Options array API, portal menu, keyboard navigation, outside-click/Escape close, viewport-safe placement. |
| `ActionMenu` | Three-dot trigger (`orientation`: vertical for list rows, horizontal for header/toolbar overflow) opening a portal menu of imperative actions (Export/Rename/Delete, Import/Export All), sharing `Dropdown`'s placement, keyboard and motion behaviour. Items support icons, `disabled`, and a `destructive` danger tone; open state is internal unless controlled; no item is pre-highlighted on open. Use it instead of hand-rolled popovers or rows of icon buttons. |
| `Select` | Compatibility wrapper with the classic `<select>`/`<option>` API, rendered through `Dropdown`. Prefer `Dropdown` for new code. |
| `Slider` | Range inputs. No outline, shared track/thumb, mouse-wheel support that respects min/max/step and does not scroll the page. |
| `Switch` | Toggles (44x24px) with hover and neutral focus states. |
| `SegmentedControl` | Mutually exclusive choice groups (the Appearance Theme design): bordered track, raised bordered active segment, radio-group keyboard support. Sizes `md`/`sm`, optional grid layout. Use for theme/enum pickers, reader appearance groups, filter groups, view toggles and presets - never hand-roll button rows. |
| `UnderlineTabs` | Page/filter/view tab rows with an accent underline on the active tab. |
| `ToggleChip` | Pill toggle for tag/multi-select rows (language chips, quick templates, shortcuts), with `accent` (default) and `amber` (favorite) tones. |
| `Checkbox` | Shared checkbox. |
| `Card`, `Badge`, `ProgressBar`, `StatusDot`, `EmptyState` | Surfaces and status primitives. |
| `Modal` | Pop-ups/dialogs with shared header/body/footer, Escape handling, a Tab focus trap, initial focus and focus return to the opener (nested modals close one layer at a time). Two body layouts: `bodyLayout="scroll"` (default) makes the body the scroll container with `p-5` padding and scrollbar compensation; `bodyLayout="fill"` makes a fixed app shell - the body never scrolls or pads, the panel takes the `height` class (mirroring `maxWidth`), and the content fills the body height with its own internal scroll regions. Use fill for workspace pop-ups (the Kokoro Voice Mixer); never fake flush edges inside a scrolling body with negative margins or scrollbar-width variables. Entrance/exit are the shared `animate-modal-*` / `animate-backdrop-*` keyframe animations driven by `usePresence`, so they play on every open - including first mount and quick reopen - and respect reduced-motion. |
| `ModalFooter` | The shared footer layout for every pop-up and dialog: optional info on the left, actions (Cancel/Save) right-aligned. |
| `Dialog` / `useDialog` | The shared in-app confirm/alert/prompt system replacing operating-system dialogs. Promise API (`confirm`/`alert`/`prompt`), destructive styling, busy state, and initial focus on the safe action for destructive dialogs. Native file open/save dialogs stay native. |
| `RestoreDefaultButton` | Icon-only restore-to-default button with tooltip and accessible label. Render it next to a setting's title only while the value differs from its default; it disappears when they match. |
| `DeferredValueInput` | Text setting entry: typing edits a local draft; Save/Cancel appear when the text differs from the saved value; nothing persists or notifies per key press. |
| `CommitSlider` | Persisted slider: previews locally while adjusting, commits once when the adjustment ends (wheel steps commit immediately). |

Feature dropdowns with icons (for example `LanguageSelect`) are built on
`Dropdown` by passing an `icon` per option, so they inherit the same
height, focus, keyboard and portal behaviour.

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
override mode alike - animating the child open/closed, indented under
its parent, while keeping its saved value. Never hand-roll
parent/child conditionals in page code, and backend consumers ignore a
child value while its rule is unmet.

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
No setting anywhere hides behind a
collapsible "Advanced options" disclosure - the registry `advanced`
flag is ignored by the web UI and every field shows flat, grouped by
category.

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
`toast-out` token animations.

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
  keyboard-adjustable) and remembers its width and minimized state in
  `localStorage`. When minimized it collapses to 56px, hides the
  "Audiobook generator" subtitle, and shows the expand button above the
  "New" nav item.
- Marks such as a book's finished state live next to the book's audio in
  its `.abogen.json` sidecar (see `abogen/application/book_sidecar.py`),
  never in app storage.
- Connection-screen retries use bounded backoff (1s doubling to a 10s cap in `lib/connection.ts` `retryDelayMs`); screens show only the bounded "next check in Xs" countdown, never an ever-growing elapsed counter.
