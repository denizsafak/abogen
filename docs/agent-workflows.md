# Agent Workflows: Orchestration, Subagents, and Worktrees

This playbook explains how agents should split, run, review, and integrate work in parallel without stepping on each other. It complements [AGENTS.md](../AGENTS.md) and [testing.md](testing.md).

## Core rule

**Orchestration is the default, not an optional optimization.** A request containing multiple independent tasks, spanning multiple repo surfaces, or asking for a broad implementation/refactor/audit-and-improve pass must be split across subagents and isolated worktrees by an orchestrator. Do not implement such requests serially in one checkout, and do not wait for the user to ask for subagents.

Parallelism must be safe before it is fast. Split only work that can be described with explicit ownership and acceptance criteria. The orchestrator owns the final diff, verification, and integration.

### Analysis versus implementation

- A request that only says "analyze" or "scan" is satisfied by read-only children and a report.
- If the user asks to apply findings, implement fixes, restructure, or improve the project, run read-only discovery only as needed, then turn the findings into write workstreams with isolated worktrees and PR-style handoffs.
- Never stop at a report when the user's request includes implementation language.

### Default worktree handoff

Each independent write child gets its own branch/worktree and one scoped job. The child may commit only its own files to its job branch when the job contract requires a commit for integration; it never commits in the main checkout and never pushes. The child returns a PR-style handoff: summary, changed files, commands and results, and risks. The orchestrator reviews the actual diff and tests, accepts/revises/rejects, then integrates accepted work into the user's current checkout as uncommitted changes.

## Roles

| Role | Access | Responsibilities |
|---|---|---|
| Orchestrator | Full session | Plan, route docs, map files, split work, spawn children, review diffs, run final checks, integrate |
| Explorer | Read-only | Locate code, tests, and docs; return paths, line references, and risks; edit nothing |
| Implementer | Write inside assigned files/worktree | Implement one scoped workstream; run targeted checks; report exact changes and results |
| Reviewer / Verifier | Read-only, may run shell checks | Inspect the diff against acceptance criteria; run targeted tests/build; report findings by severity; edit nothing |

A child does not share the parent conversation. Every child prompt must stand on its own.

## Orchestration loop

1. **Plan:** read the routed docs in `AGENTS.md`, restate the user's goals, and identify verification commands.
2. **Map:** use CodeGraph and/or a read-only explorer to find the exact files, components, and tests involved.
3. **Split:** define workstreams with file ownership, forbidden files, dependencies, and acceptance criteria. Shared files belong to the orchestrator or one writer.
4. **Launch:** start independent workstreams in parallel. Use read-only children freely; use write children only with disjoint files or separate worktrees.
5. **Keep moving:** while children run, the orchestrator handles shared files, integration prep, or additional exploration. Do not duplicate a child's work.
6. **Review:** for each child result, inspect the actual diff and its stated checks. Treat summaries as claims, not evidence. Child completion notifications are mandatory inbox items: process them in the same turn or at the next safe point, and never leave a completed child unreviewed across turns.
7. **Accept, reject, or revise:** accept only after verification. For rejections, send concrete feedback to the same child session so it keeps context. If abandoning the approach, discard only that child's scoped changes/worktree.
8. **Integrate and verify:** combine accepted work, resolve conflicts, run the full relevant verification, and report what changed, what was tested, and what remains open.

## Choosing an execution mode

| Situation | Recommended mode |
|---|---|
| Read-only discovery, audits, reviews | Parallel read-only subagents in the same checkout |
| Independent edits touching disjoint files | Parallel implementer subagents in the same checkout with explicit file ownership |
| Independent, long-running, or conflict-prone write workstreams | Separate worktree per workstream (or isolated background worktree job) |
| Task B depends on files/behavior created by Task A | Sequential: finish and integrate A, then launch B from the updated branch |
| Heavy shared files (parent component, shared types, styles, hooks) | One writer owns shared files, or scaffold the split first, then parallelize behind disjoint files |
| Many coupled changes in one flow | Sequential single-agent work; do not force parallelism |

When in doubt, isolate writers in separate worktrees and let the orchestrator merge in dependency order.

## Subagent prompt template

```text
Role: <implementer | explorer | reviewer>
Goal: <one sentence outcome>
Owned files (edit only these): <exact paths or globs>
Forbidden files: <paths the child must not touch>
Context to read first: <AGENTS.md, relevant docs, key source files>
Requirements / constraints: <behavior, style, compatibility rules>
Acceptance criteria: <observable outcomes>
Verification: <exact commands to run and expected result>
Report back with:
- Summary of changes
- Files changed
- Commands run and their results
- Open questions or risks
Do not commit, push, merge, or touch anything outside your scope unless the job contract explicitly requires a commit in your isolated worktree.
```

For read-only reviewers, add: "Do not edit files. List findings in severity order with `file:line` references."

## Isolation and worktrees

- **One writer per worktree**, or strictly disjoint file ownership inside a shared worktree. Two writers touching the same file in one checkout create races and unreviewable diffs.
- **Base branch:** detect the active branch instead of hardcoding one. Use the branch the user names, otherwise the branch checked out in the main/canonical checkout (`git worktree list` identifies it; `git branch --show-current` there). Start new branches/worktrees from that active branch.
- **Environment:** a fresh worktree may not contain untracked dependencies (`.venv`, `frontend/node_modules`, `.codegraph`). Reuse or symlink them for speed when safe.
- **Import check in Python worktrees:** verify that tests import the worktree checkout, not the main editable install:
  ```bash
  .venv/bin/python -c "import abogen.bootstrap; print(abogen.bootstrap.__file__)"
  ```
  The path must be inside the worktree. Prefer `.venv/bin/python -m pytest ...` from the worktree root for that reason.
- **Frontend build output:** `frontend/` edits require `npm run build` in that worktree. Do not rely on stale built assets copied from the main checkout.
- **No shared background services:** test servers must use free ports, never be left running, and never kill a server another agent or the user started.
- **Cleanup:** remove temporary files, stop your test servers, and remove finished worktrees after their branch is integrated or rejected.

## Git policy in parallel work

- **Main checkout:** never commit automatically. Ask the user for confirmation first.
- **Isolated worktree job with a commit-based job contract:** commit only the job's own files to that job branch so the orchestrator can review and integrate the work. Never push, and never treat that commit as authorization to modify or commit in the main checkout.
- **Integration target:** once child work is accepted, the orchestrator applies/merges it into the user's current branch working tree as uncommitted changes so it appears in the current checkout's `git diff`. Do not leave accepted work only on a side branch or worktree, and do not create a commit unless the user asks.
- **Showing new files in `git diff`:** plain `git diff` omits untracked files. After applying accepted work, run `git add -N <new-files>` (intent-to-add) so new files appear in `git diff` while remaining uncommitted.
- **Review before integrate:** the orchestrator inspects the diff, applies/merges in dependency order, resolves conflicts without discarding the user's existing uncommitted work, reruns verification after conflicts, removes finished side worktrees, and reports the result to the user. If the current checkout has overlapping uncommitted changes, apply with a 3-way check or stop and ask before overwriting anything.

## Repository verification matrix

| Area changed | Minimum verification |
|---|---|
| Python backend logic | `.venv/bin/python -m pytest tests/<targeted>.py -q`, then affected contract/integration tests |
| Conversion, subtitles, segmentation, batching | The matching tests in [testing.md](testing.md) and the guards listed in [AGENTS.md](../AGENTS.md) |
| Model/engine runtime or memory | `.venv/bin/python -m pytest tests/test_model_manager.py tests/test_model_residency.py tests/test_engine_runtime_architecture.py -q` (plus targeted new tests) |
| Frontend UI/state | `cd frontend && npm test` and `cd frontend && npm run build` |
| Settings | `pytest tests/test_single_source_settings.py tests/test_settings_registry.py -q` and `cd frontend && npm test` |
| Security-sensitive code | `.venv/bin/python -m pytest tests/test_security_hardening.py -q` |
| Before finishing a broad change | `.venv/bin/pytest tests/ -q` |

## Example decomposition

For a request containing several mixed tasks (UI fixes, loading-state fixes, and a backend memory-management change):

1. An explorer maps which frontend pages/components and backend model/runtime files each task touches.
2. The orchestrator groups tasks with overlapping files under one writer, and separates backend work that does not touch frontend files into another workstream.
3. Independent workstreams run in parallel (in separate worktrees if their files may overlap during development).
4. Each implementer runs targeted tests and the frontend build.
5. The orchestrator (or a read-only reviewer) checks diffs against each task's acceptance criteria and runs final verification after integration.
6. Rejected work gets concrete feedback in the same child session or is discarded with its worktree; accepted work is merged and the final summary lists changes and checks.
