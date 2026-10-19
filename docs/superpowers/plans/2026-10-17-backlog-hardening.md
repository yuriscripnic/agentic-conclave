# Backlog Hardening Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Clear the Part III backlog, the cheap test-hygiene minors, the suite warning, and the historical markers before rules-content work begins.

**Architecture:** Small, independent hardening changes across perception/ruleset/service/agent layers plus one mechanical test-hygiene batch and two doc edits. Each task is independently testable; no game-behavior change except the perception diagonal-rule correction.

**Tech Stack:** Python 3, pytest; no new dependencies.

**Spec:** `docs/superpowers/specs/2026-10-17-backlog-hardening-design.md` (the plan argues from it; executors read both)

## Global Constraints

- CLAUDE.md mandatory; TDD; seeded determinism; domain purity; no new dependencies.
- Every commit ends with `Co-Authored-By: Claude Code <noreply@anthropic.com>`.
- Full suite (`pytest -q`) green before each task's final commit (currently 1384 passed, 3 deselected, 1 warning). The R10 conformance suite and the coverage-report freshness gate stay green.
- **Keep every response SHORT (one line between tool calls)** — a prior agent died twice on the 32000 output-token cap. Commit incrementally.

## Review Focus

1. **Perception distances must match the engine's cost model under any ruleset** — a 5_5_5-configured game shows 10 ft (not 15) for a (2,2)-offset in both perception and fallback. Test: Task 1, `test_perception_distances_honor_the_ruleset_diagonal_rule`.
2. **The spells accessor must be a true boundary** — mutation through it fails or does not affect the registry. Test: Task 2, `test_spells_accessor_is_read_only`.
3. **Deferral must be per-game** — a registration in game A does not defer an actor in game B. Test: Task 3, `test_deferral_is_scoped_to_one_game`.
4. **The hygiene batch is behavior-neutral** — same seeds, same assertions, only names/comments/duplication change. Test: Task 5, the touched suites pass unchanged.
5. **The warning fix must not change behavior** — the warning's owning tests pass unchanged. Test: Task 6, suite output pristine or documented.

---

## File Structure

```text
src/application/agents/perception.py          # diagonal_rule threading (T1)
src/application/agents/fallback.py            # consolidation (T1)
src/application/agents/agent_turn_service.py  # thread diagonal_rule (T1)
src/infrastructure/rules/loader.py            # spells() read-only (T2)
src/application/game_service.py               # per-game deferral (T3)
src/application/agents/character_agent.py     # schema bounds (T4)
tests/... (hygiene batch, T5)
docs/superpowers/plans/README.md              # historical markers (T7)
docs/Agentic Conclave-Implementation Plan.md  # historical markers (T7)
```

### Task 1: Perception diagonal-rule + fallback consolidation

**Files:** Modify `src/application/agents/perception.py`, `src/application/agents/fallback.py`, `src/application/agents/agent_turn_service.py`; Test `tests/application/agents/test_perception.py` (extend).

**Interfaces:** Consumes `domain.space.geometry.distance_ft(*, diagonal_rule)`; `GameService.ruleset` (exists). Produces: `build_perception(view, actor_id, *, diagonal_rule: str = "5_10_5")`; `AgentTurnService` passes its game's ruleset rule; fallback distances use the same rule; fallback lookups consolidated onto shared helpers.

- [ ] **Step 1: failing tests** — `test_perception_distances_honor_the_ruleset_diagonal_rule` (5_5_5 game: (2,2)-offset opponent reads 10 ft); `test_fallback_distances_match_perception` (same rule through the fallback path).
- [ ] **Step 2: FAIL** → **Step 3: implement** (thread the parameter; consolidate the duplicated lookups in `deterministic_fallback` onto one shared context helper) → **Step 4: PASS** →
- [ ] **Step 5: full suite + commit** — `fix(agents): perception and fallback honor the ruleset diagonal rule`.

### Task 2: spells() read-only

**Files:** Modify `src/infrastructure/rules/loader.py`; Test `tests/conformance/test_spell_conformance.py` (extend).

- [ ] **Step 1: failing test** — `test_spells_accessor_is_read_only` (mutation attempt through the accessor does not change what `spell()` returns).
- [ ] **Step 2: FAIL** → **Step 3: implement** (`MappingProxyType` or equivalent; update the identity-based asserts to mapping-equality) → **Step 4: PASS** →
- [ ] **Step 5: full suite incl. coverage freshness + commit** — `fix(rules): spells accessor returns a read-only view`.

### Task 3: per-game deferral

**Files:** Modify `src/application/game_service.py`; Test `tests/application/test_game_service.py` (extend).

- [ ] **Step 1: failing test** — `test_deferral_is_scoped_to_one_game` (register in game A; game B's identical actor id is NOT deferred).
- [ ] **Step 2: FAIL** → **Step 3: implement** (`dict[GameId, set[CharacterId]]`) → **Step 4: PASS** →
- [ ] **Step 5: full suite + commit** — `fix(application): deferral registration is scoped per game`.

### Task 4: schema array bounds

**Files:** Modify `src/application/agents/character_agent.py`; Test `tests/application/agents/test_character_agent.py` (extend).

- [ ] **Step 1: failing test** — `test_schema_rejects_wrong_length_square` (a 3-element `square` array fails schema validation before mapping; assert against the schema constant directly, no gateway needed).
- [ ] **Step 2: FAIL** → **Step 3: implement** (`minItems`/`maxItems: 2` on `square` and `origin`) → **Step 4: PASS** →
- [ ] **Step 5: full suite + commit** — `fix(agents): decision schema bounds square and origin arrays`.

### Task 5: hygiene batch (one dispatch, mechanical)

**Files:** `tests/conformance/test_spell_conformance.py` (dead `_scene` build, seed-hunt comments), `tests/domain/test_concentration.py` (`_events` alias removal, guiding-bolt comment), `tests/domain/test_spell_cast.py` (rename the misdescribed defeated/not-active test), `tests/application/agents/test_perception.py` (enemy-side comment reword), `tests/conformance/test_grid_conformance.py` + `test_actions_conformance.py` + `test_conditions_conformance.py` + `test_death_conformance.py` (switch `DATA`/`_ruleset()` to `_helpers.load_srd_ruleset()`).

- [ ] **Step 1: make each hygiene edit** (behavior-neutral: same seeds, same assertions) →
- [ ] **Step 2: full suite + commit** — `test: hygiene batch — names, comments, dead setup, shared ruleset helper`.

### Task 6: suite warning

**Files:** whatever the investigation names.

- [x] **Step 1: identify** the `StarletteDeprecationWarning` source (`pytest -W error::DeprecationWarning` on the offending test, or `-W error` scoped run) — source: `starlette.testclient` falls back to `httpx` with a warning when `httpx2` is absent.
- [x] **Step 2: fix if it is a call-shape change** (behavior-neutral; owning tests unchanged); **if it needs a dependency upgrade, do not upgrade** — document the required upgrade in the completion note — outcome: the only fix is installing `httpx2` (a new test-path dependency); deferred and documented in the plans README row 25 note.
- [x] **Step 3: full suite pristine (or documented) + commit** — `docs: document the deferred starlette upgrade`.

### Task 7: historical markers

**Files:** `docs/superpowers/plans/README.md`, `docs/Agentic Conclave-Implementation Plan.md`.

- [ ] **Step 1: add the one-line marker** under each PART II GATE / FROZEN ADAPTER LICENCE blockquote: `(historical — satisfied by R10 + the Bridge, 2026-10)` →
- [ ] **Step 2: roadmap-consistency tests still pass** (they pin structure, not the absence of markers — verify) →
- [ ] **Step 3: full suite + commit** — `docs: mark the Part II gate and adapter licence as historical`.

## Self-Review Checklist

- Spec §2 items 1-5 → Tasks 1-4; §3 → Task 5; §4 → Task 6; §5 → Task 7. ✔
- Review Focus 1-5 have owning tests. ✔
- No step writes a body the signature+tests determine. ✔
