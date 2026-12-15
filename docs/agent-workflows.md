# Agent Workflows: Cost-Aware Delegation and Isolation

This playbook explains when to work directly, when to use subagents or worktrees, and how to keep quality high without paying avoidable token or latency costs. It complements [AGENTS.md](../AGENTS.md) and [testing.md](testing.md).

## Core rule: default to one agent in one checkout

Most requests, including multi-part "Task 1, Task 2, ..." lists, should be implemented directly by one agent in the current checkout. Subagents are not free: each child starts with fresh context, rereads instructions and routed docs, re-explores files, makes its own API calls, and returns through the orchestrator, which still must review the diff and rerun verification. Worktrees add setup, dependency linking, separate builds/tests, and integration overhead.

The agent makes this decision automatically from the task content. The user only gives tasks and never needs to prompt for orchestration, subagents, worktrees, or skills. Do not block or ask the user to choose a mode for ordinary work; pick the mode and proceed.

Use direct single-agent work unless one of these applies:

- There are 3+ genuinely large independent workstreams (each needing broad exploration or many files) where wall-clock time matters more than duplicated context cost.
- A single huge self-contained investigation (for example scanning a large unfamiliar area) would otherwise flood the main context. Use one read-only `explore` child.
- A high-risk change genuinely benefits from independent review. Use one `reviewer` child, or skip it when the main agent's targeted checks are enough.
- The user explicitly asks for subagents, parallel agents, or worktrees. Honor that, but it is never a prerequisite.

Load the `swarm-orchestration` skill automatically when orchestration mode is chosen. Prefer too few children over too many. Parallelism is an exception for wall-clock-heavy work, not a default for task lists.

## Typical "Task 1, Task 2, ..." request

1. Read instructions and only the routed docs that apply to all tasks once. Do not re-read the same docs per task.
2. Map affected files with CodeGraph and targeted reads; note shared files and dependencies.
3. Implement the tasks directly in the current checkout, in order or by batching cohesive edits. Reuse context across tasks.
4. Run targeted checks for each affected area. Run the full suite only for broad changes; do not repeat checks that cannot have changed.
5. Report per task: what changed, files touched, commands/results, open risks.

Do not create one subagent or worktree per numbered task by default.

## Choosing an execution mode

| Situation | Recommended mode |
|---|---|
| Small/medium tasks, including several listed independent items | Single agent, direct work |
| Task list spans frontend and backend but items are small or share docs/types | Single agent, batch edits |
| User explicitly asks for subagents or parallel agents | Follow request, keep swarm small |
| 3+ large independent workstreams, wall-clock matters more than token cost | Orchestrate with 1-3 children; isolate only overlapping writes |
| One huge self-contained read-only investigation | One `explore` child |
| High-risk change with explicit review request | One `reviewer` child |
| Tightly coupled changes, shared files, one feature flow | Single agent, sequential |
| Task B depends on files or behavior from Task A | Sequential: finish and integrate A first |

## Roles and lightweight orchestration

| Role | Access | Responsibilities |
|---|---|---|
| Orchestrator | Full session | Plan, route docs, map files, split minimally, review diffs, verify, integrate |
| Explorer | Read-only | Locate code, tests, and docs; return paths, line references, and risks |
| Implementer | Write inside assigned files/worktree | Implement one scoped workstream; run targeted checks; report changes and results |
| Reviewer / Verifier | Read-only, may run shell checks | Inspect diff against acceptance criteria; run targeted tests/build; report findings |

A child does not share the parent conversation. Keep every child prompt short and self-contained: goal, owned files, forbidden files, docs to read first, constraints, acceptance criteria, exact verification commands, and report format (summary, files changed, commands/results, risks). Remind children of repo rules and not to commit or push unless their isolated job contract explicitly requires a worktree commit.

### Orchestration loop

1. **Plan:** read routed docs once, restate goals, inspect the active branch and working tree, and pick verification commands.
2. **Map:** use CodeGraph and targeted reads; spawn a read-only explorer only when the search space is genuinely large or unknown.
3. **Split minimally:** independent units only. Shared files belong to the orchestrator or one writer.
4. **Launch:** run only independent units in parallel and keep the swarm small (usually 1-2 children; up to 3-5 only for clearly large work).
5. **Keep moving:** while children run, handle shared files or integration prep; do not duplicate a child's work.
6. **Review:** inspect each child's actual diff and verification output. Treat summaries as claims, not evidence. Child completion notifications are mandatory inbox items.
7. **Accept, revise, or reject:** accept only after verification. Send concrete feedback to the same child session for revisions; discard only that child's scoped changes/worktree when abandoning.
8. **Integrate and verify:** combine accepted work, resolve conflicts, rerun affected checks, clean up, and report changes, checks, and open risks.

## Isolation and worktrees

- Same checkout is the default for read-only children and for implementers with disjoint owned files when parallelism is worth it. Never let two writers edit the same file in one checkout.
- Use a separate worktree per write workstream only when writes would overlap, work is long-running/conflict-prone, or the user asks for isolation.
- Worktree setup details live in the `swarm-orchestration` skill: create the worktree, move the child session there, verify `pwd` before edits, symlink/reuse `.venv`, `frontend/node_modules`, `.codegraph` when safe, and check imports resolve to the worktree with `.venv/bin/python -c "import abogen.bootstrap; print(abogen.bootstrap.__file__)"`. Prefer `.venv/bin/python -m pytest ...` from the worktree root and run `npm run build` inside the worktree after `frontend/` edits.
- **Base branch:** use the branch the user names, otherwise the branch checked out in the main/canonical checkout (`git worktree list` identifies it; run `git branch --show-current` there), not a task worktree.
- **No shared background services:** test servers use free ports, are never left running, and never kill a server another agent or the user started.
- **Cleanup:** remove temporary files, stop your test servers, and remove finished worktrees/branches after integration or rejection.

## Git policy in parallel work

- **Main checkout:** never commit automatically. Ask the user for confirmation first.
- **Isolated worktree job with a commit-based contract:** the child commits only its own files to its job branch so the orchestrator can review and integrate. Never push, and never treat that commit as authorization to commit in the main checkout.
- **Integration target:** once child work is accepted, apply/merge it into the user's current branch working tree as uncommitted changes so it appears in the current checkout's `git diff`. Do not leave accepted work only on a side branch or worktree, and do not create a commit unless the user asks.
- **Showing new files in `git diff`:** plain `git diff` omits untracked files. After applying accepted work, run `git add -N <new-files>` so new files appear in `git diff` while remaining uncommitted.
- **Review before integrate:** inspect the diff, apply/merge in dependency order, resolve conflicts without discarding existing uncommitted work (if edits overlap, use a 3-way check or stop and ask), rerun affected verification after conflicts, remove finished side worktrees, and report the result.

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

## Anti-patterns that raise cost and time

- One subagent per numbered task for small or medium lists.
- Spawning explorer children when CodeGraph or targeted reads locate files immediately.
- Spawning a reviewer child on every change; the main agent can inspect the diff and run targeted checks itself.
- Creating a worktree per task and symlinking dependencies or running builds in each when edits are small or sequential.
- Loading heavy orchestration instructions when working directly.
- Large swarms (3-5+) for routine work; each worker rereads instructions and re-explores code.
- Orchestrator and children duplicating the same exploration or doc reads.
- Long multi-stage review cycles before reporting; report concise facts once verified.
