# Frontend Agent Instructions

Follow the root [AGENTS.md](../AGENTS.md) policies first (no em dashes, no third-party AI product names, no automatic commits, server cleanup).

## Read before editing

- [DESIGN.md](../DESIGN.md): visual specification, color roles, typography, flat depth rules.
- [docs/design-system.md](../docs/design-system.md): technical wiring, tokens, components, concentric corners.
- [docs/settings-single-source.md](../docs/settings-single-source.md): settings must come from the shared registry/store/field, never duplicated labels, options, or defaults.

## Implementation rules

- Build UI from the shared primitives in `src/components/ui/` and design tokens in `src/styles/globals.css`. Do not hardcode colors, radii, spacing, heights, animation timings, or focus colors.
- Use shared surfaces (`Modal`, `Button`, `Card`, `Input`, `Switch`, `SettingsField`, etc.) rather than one-off styling that bypasses the design system.
- Distinguish loading, empty, and error states. Show a loading indicator/skeleton while data is loading; render "no matches" empty states only after loading completes.
- Keep API access in `src/api/` and shared state hooks, not ad hoc fetches in presentational components.
- React components and tests use TypeScript. Match existing naming and file organization under `src/pages/`, `src/components/`, `src/hooks/`, `src/lib/`.

## Verification

- `cd frontend && npm test`
- `cd frontend && npm run build` (mandatory after any frontend edit; the Python server serves built assets)
- `cd frontend && npm run typecheck` for quick type checks

Add or update tests in `src/__tests__/` when changing logic, settings wiring, design tokens, or dialog behavior.
