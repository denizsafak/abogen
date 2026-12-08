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

Defined once on `:root` (light) and `html.dark` (dark):

| Token | Meaning |
| --- | --- |
| `--space-1` ... `--space-6` | Spacing scale (4px to 24px) |
| `--radius-xs/sm/md/lg/xl` | Corner radii (6px to 20px); `--radius-control` for controls |
| `--control-height` / `--control-height-icon` | The height of every button, input and dropdown trigger (36px) |
| `--font-xs/sm/md/lg` | Type sizes |
| `--duration-fast/normal/slow`, `--ease-out`, `--ease-in-out` | The one shared animation token set for pop-ups, dialogs, notifications, dropdowns, panels and page elements. `lib/motion.ts` mirrors the millisecond values for JS timers that must match exit animations - keep them in sync |
| `--c-*` | Colour palette (canvas, sidebar, surface, surface-hover, ink, accent, ...). `--c-surface-hover` is the opaque hover surface that brightens rather than darkens |
| `--c-focus-border` | Neutral focus outline/border (never the orange accent). Inputs show only a thin neutral border; buttons/controls use the `.ds-focus` thin outline |

`lib/squircleMath.ts` (`CORNER_RADIUS`) mirrors the radius tokens for the
continuous-corner `Squircle`/`Card` containers. Keep the two in sync.

## Components (`components/ui/`)

| Component | Use |
| --- | --- |
| `Button` | All buttons. Variants: `primary`, `accent`, `secondary`, `ghost`, `danger`. Sizes only change padding - the height is always `--control-height`. |
| `IconButton` | Square icon-only buttons at the control height. |
| `Input` / `Textarea` | Text fields with the shared height, radius and thin neutral focus border. |
| `Dropdown` | The one dropdown. Options array API, portal menu, keyboard navigation, outside-click/Escape close, viewport-safe placement. |
| `Select` | Compatibility wrapper with the classic `<select>`/`<option>` API, rendered through `Dropdown`. Prefer `Dropdown` for new code. |
| `Slider` | Range inputs. No outline, shared track/thumb, mouse-wheel support that respects min/max/step and does not scroll the page. |
| `Switch` | Toggles (44x24px) with hover and neutral focus states. |
| `SegmentedControl` | Mutually exclusive choice groups (the Appearance Theme design): bordered track, raised bordered active segment, radio-group keyboard support. Sizes `md`/`sm`, optional grid layout. Use for theme/enum pickers, reader appearance groups, filter groups, view toggles and presets - never hand-roll button rows. |
| `UnderlineTabs` | Page/filter/view tab rows with an accent underline on the active tab. |
| `ToggleChip` | Pill toggle for tag/multi-select rows (language chips, quick templates, shortcuts), with `accent` (default) and `amber` (favorite) tones. |
| `Checkbox` | Shared checkbox. |
| `Card`, `Badge`, `ProgressBar`, `StatusDot`, `EmptyState` | Surfaces and status primitives. |
| `Modal` | Pop-ups/dialogs with shared header/body/footer padding, Escape handling, a Tab focus trap, initial focus and focus return to the opener (nested modals close one layer at a time). Entrance/exit are the shared `animate-modal-*` / `animate-backdrop-*` keyframe animations driven by `usePresence`, so they play on every open - including first mount and quick reopen - and respect reduced-motion. |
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
behind Save/Cancel. Adding a setting means adding the registry entry
and placing `SettingsField` where it belongs. Per-book values on the
New page are intentional overrides seeded from the globals: they stay
local to the book until it is created, untouched fields follow global
changes, and the shared restore button resets a field to the global
default.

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
2. Reference tokens (`var(--control-height)`, `var(--radius-control)`,
   `var(--space-4)`, ...) rather than literal pixel values.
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
