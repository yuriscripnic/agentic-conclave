---
name: autonomous-implementation
description: Use when the user asks to continue implementing a plan or milestone roadmap unattended or without user intervention — e.g. "continue with the implementation without user intervention", "implement all the milestones", "work autonomously", "run the plan to completion", "don't stop to ask". Covers unattended plan/milestone execution with subagents, OpenCode Go quota checks via opencode-go-usage, context compaction, and commit/push checkpoints.
---

# Autonomous Implementation

## Overview

Drive the repository's remaining implementation milestones to completion without
stopping for user input, using the recommended subagent-driven workflow, respecting
the OpenCode Go quota, keeping context lean, and committing/pushing at sensible
checkpoints.

**Core principle:** The plan files, checkboxes, roadmap status table, and git
history are the durable state. Update them after every unit so context can be
compacted and work can always resume from disk. The user's request to run
unattended is authorization to implement, test, commit, and push — do not ask
for confirmation between tasks.

This repository's runway lives in:

- `CLAUDE.md` — mandatory architecture/rules (highest priority after user requirements and domain correctness; see §72).
- `docs/superpowers/plans/README.md` — roadmap table; rows with status other than `Complete` are the open milestones.
- `docs/superpowers/plans/<active-plan>.md` — task list with `- [ ]` checkboxes.
- `docs/superpowers/specs/<active-plan>-design.md` — the design spec the plan argues from.

## Preflight (once at start, then repeat after compaction)

1. **Inspect state cheaply:** `git status --short --branch`, `git log --oneline -5`,
   roadmap status (`grep -nE 'Planned|In Progress|Partial|Complete' docs/superpowers/plans/README.md`).
2. **Find the active milestone:** earliest roadmap row not `Complete`; then its
   earliest unchecked task (`grep -n '\[ \]' <plan>`). Read only that task's section,
   not the whole plan, unless you own the spec review.
3. **Handle existing WIP:**
   - If the dirty working tree belongs to the active task, finish that task first
     (tests → full suite → focused commit including those specific files).
   - If it is unrelated user work, leave it untouched; never `git stash`, discard,
     reset, or commit it. Stage only files you changed explicitly.
4. **Check quota first** (see Quota Discipline below) via the `opencode-go-usage` skill.
5. **Baseline the suite:** run the repo test command (here `.venv/bin/python -m pytest -q`).
   Note any pre-existing failures/warnings before changing code.

## Execution Loop

Invoke `superpowers:subagent-driven-development` (fallback `superpowers:executing-plans`
if no subagents are available) and follow its task-by-task loop.

For each open milestone, until all roadmap rows are `Complete`:

1. **Read the milestone plan and spec.** Extract the next unchecked task only.
2. **Dispatch a fresh implementer subagent** (one per task; do not fork unless it
   genuinely needs your full context). Brief it with:
   - repo root and the exact plan path + task section, spec path;
   - files/interfaces/tests from the task;
   - constraints: `CLAUDE.md` (domain purity, no new dependencies, deterministic
     tests, seeded RNG, no LLM state mutation), TDD per `superpowers:test-driven-development`;
   - exact verification: focus tests, then full suite `pytest -q` (`.venv/bin/python -m pytest -q`);
   - commit instruction: conventional commit scoped by layer, focused staging of
     only this task's files (never `git add -A`), end message with
     `Co-Authored-By: Claude Code <noreply@anthropic.com>`;
   - "Never ask the user. Resolve ambiguity from `CLAUDE.md` §72, record any
     assumption in the plan or commit message. Report: files changed, tests run
     and results, commit hash, deviations."
3. **Verify the subagent's work yourself** before trusting the report:
   - Confirm the commit exists and contains only task files; inspect `git show --stat`.
   - Run the full suite (or have a verifier subagent do it) and confirm green.
   - Check architectural boundaries and that tests are real (not weakened/deleted).
   - On failure, invoke `superpowers:systematic-debugging`, then dispatch a focused
     fix subagent. Retry at most 2–3 fix cycles, then review/defer with a documented note.
4. **Update durable state:** tick the task's checkboxes `- [x]`, add a brief note if
   useful, and commit the plan/bookkeeping change (or include it in the task commit).
   Regenerate generated docs the repo gates on (e.g. `docs/rules-coverage.md`) when
   rules change.
5. **Parallelism:** independent tasks with disjoint files may run in parallel
   subagents/worktrees, integrated sequentially (cherry-pick/merge with tests).
   Plan tasks with dependencies or shared files run sequentially. Keep fan-out
   proportional to quota headroom.
6. **Milestone closeout:** when all tasks are checked:
   - Run `superpowers:verification-before-completion` and the full suite; capture
     actual command output.
   - Dispatch a fresh reviewer subagent (`superpowers:requesting-code-review` /
     code review) against the milestone diff, plan, and `CLAUDE.md`; fix real findings.
   - Flip the roadmap row to `Complete` with a completion note (plan/commit range),
     commit `docs: mark <milestone> complete`, and run roadmap-consistency tests.
   - **Push** the green milestone commits (see Commits and Push).
   - Check quota, then continue to the next open milestone.

Stop only when every roadmap row is `Complete` (or a documented blocker is hit),
the full suite is green, and the final push has succeeded.

## Subagent Brief Skeleton

```text
Repo: <absolute path>. You are implementing Task N of <plan path>.
Read first: CLAUDE.md, <spec path>, Task N section of the plan.
Scope: <files/interfaces/tests>. Touch nothing else; leave unrelated WIP alone.
Method: TDD (failing test -> implement -> focused tests -> full suite
`.venv/bin/python -m pytest -q`). Follow CLAUDE.md: no new deps, domain layer
free of framework/provider imports, deterministic tests.
Commit: stage only your files; conventional commit `feat|fix|test|docs(scope): ...`;
end with `Co-Authored-By: Claude Code <noreply@anthropic.com>`. Do not push.
Never ask the user; resolve ambiguity via CLAUDE.md §72 and note it.
Report (concise): changed files, exact tests run/results, commit hash, deviations.
```

For review subagents, pass the plan/spec paths, commit range, and `CLAUDE.md`;
ask for CONFIRMED bugs/violations with file:line only, no style nits.

## Quota Discipline (opencode-go-usage)

Invoke the `opencode-go-usage` skill and check:

```bash
curl -s -X GET "https://opencode.ai/zen/go/v1/usage" \
  -H "Authorization: Bearer $OPENCODE_API_KEY"
```

Check **before starting**, **before each milestone**, **before parallel fan-out**,
and after large subagent batches or rate-limit errors. Report the small
rolling/weekly/monthly table once per check if useful.

- **Healthy** (all `ok`, all < 50%): proceed normally with subagents.
- **Elevated** (any window >= 50% or trending fast): serialize tasks, one
  implementer at a time, shorter briefs, avoid parallel fan-out, prefer local
  deterministic work/tests.
- **Near limit** (any window >= 80% even if `ok`): do not launch new subagents;
  finish and commit the current unit, push, then pause until reset or report
  clearly. Wait for `resetsAt` if continuing.
- **Limited/exhausted or non-ok status:** stop launching LLM calls; continue only
  local verification/commits if safe, otherwise wait/report. Never retry in a loop
  or try to bypass limits.
- If `OPENCODE_API_KEY` is unset, report it as a blocker for quota checks and
  proceed conservatively; do not guess credentials.

## Context Compaction

Keep the controller context lean to conserve quota:

- Read only the current task section of a plan, not whole long files.
- Delegate large reads, exploration, diffs, and reviews to subagents; ask for
  concise reports (paths, decisions, results) instead of file dumps.
- Keep your own inter-tool messages short (the repo plans warn about output-token caps).
- Never let required state live only in context. Before compacting, ensure:
  plan checkboxes/notes are updated, commits are made, and the next step + quota
  state are written in the plan/README or a short status note.
- Compact at natural boundaries (completed task/milestone) or when context grows
  large: use `/compact` if the harness provides it with instructions to preserve:
  active plan/milestone, next unchecked task, dirty/stashed state, base commit,
  test command and last result, quota snapshot, and next step. If compaction is
  unavailable, continue delegating to keep context small; after any compaction
  re-read only the roadmap status and active task section.

## Commits and Push

- **Commit per task/unit**, focused, conventional message scoped by layer, with
  the trailer `Co-Authored-By: Claude Code <noreply@anthropic.com>`.
- Never commit unrelated WIP, secrets, caches, `eval-results/`, or generated junk.
- Full suite green before each commit; never `--no-verify`; never weaken tests.
- **Push when suitable:** after each completed milestone/plan with green tests, or
  any coherent green batch, push the current branch to its remote (`git push`; set
  upstream if missing). Push the existing branch flow; do not switch/rewrite
  branches unless the plan says so.
- If push is rejected non-fast-forward: `git pull --rebase`, rerun tests, push.
  Never force-push. If push fails auth/network, keep committing locally, retry at
  the next milestone, and report in the final summary.

## Failure and Stop Conditions

Resolve and continue without asking the user for normal design choices; choose
the minimal approach consistent with the plan/spec and `CLAUDE.md` §72.

Stop and report only for:

- quota exhausted/non-ok and waiting is not viable (finish current unit first);
- missing credentials/remote permission that blocks push after local commits;
- a genuine contradiction among authority documents that `CLAUDE.md` §72 cannot
  resolve, or a requested action that violates `CLAUDE.md` (never silently break it);
- a task still failing after documented retries and no other independent milestone
  work remains.

When stopping early, record the exact blocker, current commit/state, and next step
in the plan/README and in your report.

## Common Rationalizations

| Excuse | Reality |
|---|---|
| "Subagent left changes uncommitted; I'll batch later" | Commit per task now; uncommitted work can be lost. |
| "Dirty unrelated files are in the way; I'll stash them" | Never stash/discard user WIP; stage only your files. Finish active-task WIP instead. |
| "Quota is probably fine, skip the check" | Explicit requirement; one cheap GET at each boundary. |
| "I'll ask the user about this ambiguity" | Unattended means decide from CLAUDE.md §72 and record the assumption. |
| "Touched tests pass; full suite can wait" | Full suite green before task commit and milestone closeout. |
| "Checkboxes/roadmap flips are bookkeeping" | They are the durable state that makes compaction/resume safe. |
| "Context is long; I'll just push through" | Compact/delegate at the next boundary; keep durable state on disk. |
| "Tests are green, skip review" | Milestone closeout includes fresh review per subagent-driven-development. |
| "Push at the very end only" | Push each green milestone (and never force-push). |

## Red Flags

- Asking the user "should I continue?" between tasks.
- `git add -A`, `git stash`, `git reset --hard`, or amending pushed commits.
- Marking a checkbox `[x]` or roadmap row `Complete` without running verification.
- Launching parallel subagents while a quota window is >= 80% or non-ok.
- Giant multi-task commits, missing attribution trailer, or committing red tests.
- Letting context fill with raw file dumps/long diffs instead of delegating.
- Ignoring `CLAUDE.md` layer rules or letting a subagent add dependencies.
