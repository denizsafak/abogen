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
| `--duration-fast/normal`, `--ease-out` | Animation timings |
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
| `Modal` | Pop-ups/dialogs with shared header/body/footer padding and Escape handling. |

Feature dropdowns with icons (for example `LanguageSelect`) are built on
`Dropdown` by passing an `icon` per option, so they inherit the same
height, focus, keyboard and portal behaviour.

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
