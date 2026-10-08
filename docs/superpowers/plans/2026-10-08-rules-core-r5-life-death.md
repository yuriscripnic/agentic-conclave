# R5 Life & Death Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The full down-and-recover cycle — 0 HP → unconscious/dying, death saves (3/3), damage-at-0, massive damage, stabilization, heal-up, long rest — deterministic and replayable.

**Architecture:** `Combat.dying: dict[CharacterId, DeathSaveTracker]` holds the dying; `Character.is_dead()` splits "down" from "dead"; the engine's wipe/skip rules switch to deadness. Drop/stabilize/heal all flow through the existing resolver registry and event collector; death saves run in `advance_turn`'s end-of-turn slot.

**Tech Stack:** Python 3.12+, pytest, no new dependencies.

**Spec:** `docs/superpowers/specs/2026-10-08-rules-core-r5-life-death-design.md` — the plan argues from the spec; executors read both.

## Global Constraints

- CLAUDE.md mandatory; TDD; seeded determinism; domain purity.
- `clear_turn_effects` never touches `dying` — the death-save tracker persists across rounds.
- Death saves are unmodified d20 rolls (no modifier, no mode); recovery-save machinery (R4) does not apply to them.
- `CharacterDefeated`'s meaning narrows to DEATH; a mere drop records `DroppedUnconscious`.
- Reused error codes only; no new error types.
- Every commit ends with `Co-Authored-By: Claude Code <noreply@anthropic.com>`.

## Review Focus

1. **Tracker persistence** — the death-save tracker survives across rounds; a two-round test pins it (spec §8). Task 5.
2. **Massive damage uses hp MAXIMUM** — a 12-max character hit for 12+ dies instantly even at full HP. Task 4.
3. **Dying-turn deadlock** — a human-controlled dying actor's turn auto-passes; no prompt loop. Task 5.
4. **Heal-up clears dying AND unconscious** — a stable-but-unconscious character healed back returns to the fight. Task 7.
5. **Combat end = side dead, not side down** — the wipe checks use deadness. Tasks 1 and 5.

---

## File Structure

```text
src/domain/character/character.py      # is_dead()
src/domain/world/game.py               # living_*_ids accept a dead set
src/domain/combat/state.py             # Combat.dying, DeathSaveTracker
src/domain/combat/engine.py            # drop/death-save/heal/long-rest; skip-dead
src/domain/rules/actions/__init__.py   # STABILIZE joins ActionType (base.py)
src/domain/rules/actions/stabilize.py  # NEW resolver
src/domain/rules/actions/attack.py     # drop + damage-at-0 + massive damage
src/domain/rules/actions/protocol.py   # blocks_actions covers unconscious (table row)
src/domain/rules/conditions.py         # UNCONSCIOUS row
src/application/game_service.py        # dying-turn guard; apply_healing; long_rest
src/session/play.py                    # dying human turn auto-pass in advance()
src/domain/events/events.py            # 8 new events
src/interfaces/cli/renderer.py         # formatters for the new events
tests/domain/test_life_death.py        # NEW: the cycle tests
tests/domain/test_combat.py            # wipe/skip updates
tests/domain/test_actions.py           # drop/attack updates
tests/application/test_game_service.py # dying-turn guard, long_rest
```

---

### Task 1: Predicates and the dying state

**Files:**
- Modify: `src/domain/character/character.py` (`is_dead`), `src/domain/world/game.py` (`living_party_ids`/`living_enemy_ids` gain `dead: set | None = None` kwarg? — they're properties; convert to methods with an optional parameter, keeping the property call sites working via a same-name method with a default), `src/domain/combat/state.py` (`Combat.dying`, `DeathSaveTracker`)
- Test: `tests/domain/test_combat.py`, `tests/domain/test_character.py`

**Interfaces:**
- Produces: `Character.is_dead() -> bool` (False everywhere until Task 4/5 set it — hp==0 alone is NOT dead); `Game.living_party_ids(dead: set[CharacterId] | None = None)` / `living_enemy_ids(...)` — same-name methods with a default parameter replacing the properties (all existing call sites keep working); `Combat.dying: dict[CharacterId, DeathSaveTracker] = field(default_factory=dict)`; `DeathSaveTracker(successes=0, failures=0)` mutable dataclass. Engine `advance_turn`/`start` side-wipe checks pass the dead set (derived: `{cid for cid, tracker in combat.dying.items() if tracker.failures >= 3}` — dead characters leave `dying` in Task 5, so until then the set is derived this way in a helper `engine._dead_ids(combat)`).

- [ ] **Step 1: Write the failing tests**

```python
def test_is_dead_requires_three_failures() -> None:
    arin = _fighter()
    assert not arin.is_dead()          # alive
    arin.apply_damage(999)             # down, not dead
    assert not arin.is_dead()


def test_living_ids_exclude_only_the_dead_set() -> None:
    fighter = _fighter()
    goblin = _goblin()
    game = _game(fighter, goblin)
    assert game.living_party_ids() == [fighter.id]
    assert game.living_party_ids(dead={fighter.id}) == []
    assert game.living_enemy_ids(dead={goblin.id}) == []


def test_combat_has_a_dying_map_defaulting_empty() -> None:
    combat = Combat(entries=[], economy=ActionEconomy(movement_budget_ft=30))
    assert combat.dying == {}
```

- [ ] **Step 2: Run to verify they fail** (`AttributeError`/`TypeError`).
- [ ] **Step 3: Implement** per the Interfaces block.
- [ ] **Step 4: Run** `pytest tests/domain -q` then `pytest -q` — PASS (existing call sites unchanged; the engine's wipe checks still use the no-arg form until Task 5 — this task only adds capability).
- [ ] **Step 5: Commit**

```bash
git add src/domain/character/character.py src/domain/world/game.py src/domain/combat/state.py tests/domain/test_combat.py tests/domain/test_character.py
git commit -m "feat(combat): split dead from defeated and add the dying state

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 2: Life-and-death events

**Files:**
- Modify: `src/domain/events/events.py`
- Test: `tests/domain/test_events.py`

**Interfaces:**
- Produces (frozen BaseEvents, per spec §5): `DroppedUnconscious(character_id)`, `DeathSaveFailed(character_id, automatic: bool)`, `DeathSaveResolved(character_id, roll: int, success: bool | None)`, `Stabilized(character_id)`, `StabilizeRequested(actor_id, target_id)`, `StabilizeResolved(actor_id, target_id, roll, modifier, total, success)`, `HealingApplied(character_id, amount, hp_before, hp_after)`, `LongRestCompleted(character_ids: tuple[CharacterId, ...])`.

- [ ] **Step 1: Write the failing tests** (event_type derivations + one payload each, mirroring the R3 event tests).
- [ ] **Step 2: Run to verify they fail** (ImportError).
- [ ] **Step 3: Implement** the eight events.
- [ ] **Step 4: Run** `pytest tests/domain/test_events.py -v` then `pytest -q`.
- [ ] **Step 5: Commit**

```bash
git add src/domain/events/events.py tests/domain/test_events.py
git commit -m "feat(events): add the life-and-death events

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 3: The unconscious condition + the drop

**Files:**
- Modify: `src/domain/rules/conditions.py` (UNCONSCIOUS member + row: `blocks_actions=True`, `speed_zero=True`, `attacks_within_5ft_auto_crit=True`, `attacks_within_5ft_advantage=True`)
- Modify: `src/domain/rules/actions/attack.py` (after `target.apply_damage`: hp == 0 and not massive → `DroppedUnconscious` + `unconscious` applied + `combat.dying[target.id] = DeathSaveTracker()`; `CharacterDefeated` NOT recorded for a mere drop)
- Test: `tests/domain/test_actions.py`, `tests/domain/test_combat.py`

**Interfaces:**
- Consumes: Tasks 1-2; R4's `engine.apply_condition` is NOT used here (the drop applies the condition directly — the engine's apply_condition validates combat/alive which is already true on this path; the drop code calls `target.add_condition` directly and records `ConditionApplied`? Decision: the drop records ONLY `DroppedUnconscious` — the condition's presence is recorded by the drop event; no duplicate `ConditionApplied`).
- Produces: the drop path in `attack.py`'s damage block; massive damage (Task 4) decides dead-vs-dying AFTER this task's default (drop). Order the code: compute massive first (Task 4 adds it) — Task 3's version treats every 0-hp hit as a drop.

- [ ] **Step 1: Write the failing tests**: attack reduces the goblin to 0 → `dropped_unconscious` event, goblin has `unconscious`, `combat.dying` has the tracker, NO `character_defeated` event, combat NOT ended after advance_turn (a down-but-alive enemy keeps the fight going).
- [ ] **Step 2: Run to verify they fail**.
- [ ] **Step 3: Implement** the UNCONSCIOUS row + the drop path.
- [ ] **Step 4: Run the full suite** — EXPECT some existing tests to fail here (tests that ended combat on a drop, and tests asserting `CharacterDefeated` on a drop): update THOSE tests in this task to the new semantics (drive to death via stabilized-then... no: simplest is to keep them meaningful — a test that wanted "combat ends" now kills the enemy dead by attacking the dying enemy repeatedly: unconscious enemies auto-crit within 5 ft, so a few more attack lines kill them; each dying enemy's turn auto-passes (Task 5) — until Task 5 lands, a dying enemy's turn advances normally with no action). Name every updated test in the report. `pytest -q` PASS.
- [ ] **Step 5: Commit**

```bash
git add src/domain/rules/conditions.py src/domain/rules/actions/attack.py tests
git commit -m "feat(rules): dropping to 0 hp renders a character unconscious

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 4: Damage at 0 HP and massive damage

**Files:**
- Modify: `src/domain/rules/actions/attack.py`
- Test: `tests/domain/test_actions.py`

**Interfaces:**
- Consumes: Task 3's drop path.
- Produces: in the damage block, BEFORE the drop: if the target was already at 0 hp (dying or stable-unconscious) → automatic death-save failure: `tracker.failures += 1`, `DeathSaveFailed(automatic=True)`; two failures when the hit was critical. If the hit's damage >= target's hp MAXIMUM (Review Focus 2) → instant death: remove the unconscious condition (reason "defeated"), NO dying entry, `CharacterDefeated` recorded. 3 failures at any point → dead: same death path (leave `dying`, `CharacterDefeated`).

- [ ] **Step 1: Write the failing tests**: hitting a dying goblin again → `death_save_failed(automatic=True)` and failures == 1; critical hit on a dying target → two failures; a hit dealing >= max hp to a full-hp target → instant `character_defeated`, no dying entry; a third accumulated failure → death.
- [ ] **Step 2: Run to verify they fail**.
- [ ] **Step 3: Implement** the three branches.
- [ ] **Step 4: Run** `pytest tests/domain -q` then `pytest -q`.
- [ ] **Step 5: Commit**

```bash
git add src/domain/rules/actions/attack.py tests/domain/test_actions.py
git commit -m "feat(rules): damage at 0 hp and massive damage kill

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 5: Death saves, dying turns, and the wipe checks

**Files:**
- Modify: `src/domain/combat/engine.py` (end-of-turn death saves; skip-dead; wipe checks pass the dead set), `src/application/game_service.py` (dying-turn guard in `submit_action`), `src/session/play.py` (`advance()` treats a dying human actor as auto-pass)
- Test: `tests/domain/test_combat.py`, `tests/application/test_game_service.py`

**Interfaces:**
- Consumes: Tasks 1-4; R4's recovery-save slot in `advance_turn` (death saves join it: recovery saves first, then death saves — a character is never both recovering and dying since dying requires 0 hp and conditions with save specs gate on being alive... a poisoned dying character rolls BOTH: recovery save (alive check? recovery currently doesn't check alive) — decision: dying characters roll death saves only; recovery saves skip characters in `combat.dying`).
- Produces:
  - `advance_turn`: for the ENDING actor (before `TurnEnded`): if in `combat.dying` → roll death save (d20 no modifier): nat 20 → `apply_healing(1)`, leave `dying`, remove `unconscious` (reason "removed"), `DeathSaveResolved(roll=20, success=None)`; nat 1 → two failures, `DeathSaveResolved(roll=1, success=False)`; >= 10 → success (3 → `Stabilized`, leave `dying`, stay unconscious); <= 9 → failure (3 → dead: leave `dying`, remove unconscious reason "defeated", `CharacterDefeated`). `DeathSaveFailed` is NOT used here (that event is for damage-at-0 automatic failures only).
  - Skip rule: `advance_turn`'s loop skips DEAD characters only (`is_dead()` OR failures >= 3 — until the tracker leaves `dying` on death, use `is_dead()` which Task 4 makes true on the death path).
  - Wipe checks: `game.living_enemy_ids(dead=self._dead_ids(combat))` / party equivalent.
  - `submit_action` guard: active actor is dying → run the death-save turn (call the same end-of-turn logic via `advance_turn` which now includes the death save — so: just `engine.advance_turn(...)` + enemy chain, no proposal) and return the report.
  - `session.advance()`: active actor is dying (0 hp, not dead) → auto-pass via `service.yield_turn(game_id)` (which advances + enemy chain) — returning a PendingTurn(kind="dying", turn_report=report).

- [ ] **Step 1: Write the failing tests**: seeded death-save sequences (pass/fail/nat-20/nat-1, accounting for initiative consumption); 3-success stability; 3-failure death; tracker persistence across two rounds (Review Focus 1); combat continues while a side has down-but-not-dead members and ends when the last member dies (Review Focus 5); `submit_action` on a dying actor's turn auto-passes (Review Focus 3).
- [ ] **Step 2: Run to verify they fail**.
- [ ] **Step 3: Implement** all four pieces.
- [ ] **Step 4: Run the full suite** — the CLI fight tests may need line-count adjustments (dying enemies take extra attacks to kill dead); adjust and name them. `pytest -q` PASS.
- [ ] **Step 5: Commit**

```bash
git add src/domain/combat/engine.py src/application/game_service.py src/session/play.py tests
git commit -m "feat(combat): death saving throws and the dying turn

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 6: Stabilize action

**Files:**
- Modify: `src/domain/rules/actions/base.py` (`ActionType.STABILIZE = "stabilize"`, `ACTION_CATEGORY` → ACTION), `src/domain/rules/actions/stabilize.py` (NEW), engine registration, `src/application/game_service.py` (`_GENERIC_ACTION_TYPES` picks up stabilize automatically — verify), `src/session/play.py` (`parse_input` verb `stabilize <target>`), `src/interfaces/cli/app.py` (`/help` text)
- Test: `tests/domain/test_actions.py`, `tests/session/test_play.py`

**Interfaces:**
- Consumes: Tasks 1-5; the R3 resolver pattern (`validate_turn` + economy use); `CheckResolver.ability_check`.
- Produces: `StabilizeResolver` — validate: `validate_turn`; target present/alive (not dead); target at 0 hp AND in `combat.dying` (else `invalid_action` "not dying"); same side (else `invalid_target`); board → within 5 ft (else `out_of_range`). Resolve: `StabilizeRequested` → flat wis check DC 10 → economy used → success: leave `dying`, `Stabilized(target)`; failure: nothing. `StabilizeResolved` always. CLI verb: `stabilize <target>` routes through the shared submission block (kind "action").

- [ ] **Step 1: Write the failing tests**: reject paths (not dying, dead target, enemy target, out of reach, not your turn); seeded success (stable) and failure; CLI verb test reaching the engine.
- [ ] **Step 2: Run to verify they fail**.
- [ ] **Step 3: Implement** the resolver + verb.
- [ ] **Step 4: Run** `pytest tests/domain -q`, `pytest tests/session -q`, then `pytest -q`.
- [ ] **Step 5: Commit**

```bash
git add src/domain/rules/actions src/application/game_service.py src/session/play.py src/interfaces/cli/app.py tests
git commit -m "feat(rules): allies can stabilize the dying

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 7: Healing and the long rest

**Files:**
- Modify: `src/domain/combat/engine.py` (`apply_healing`), `src/application/game_service.py` (`long_rest`)
- Test: `tests/domain/test_combat.py`, `tests/application/test_game_service.py`

**Interfaces:**
- Consumes: Tasks 1-6.
- Produces:
  - `CombatEngine.apply_healing(game, combat, collector, target_id, amount) -> ValidationResult`: combat active; target exists/alive-not-dead (`invalid_target`); amount > 0; then `target.apply_healing(amount)`, `HealingApplied`; if hp went 0 → above 0: leave `dying`, remove `unconscious` (reason "removed").
  - `GameService.long_rest(game_id) -> TurnReport`: no active combat (`InvalidActionError` otherwise); every living party member heals to full: `HealingApplied` per member + `LongRestCompleted(character_ids)`; returns a TurnReport with accepted=True.
  - Short rest: NOT implemented (deferred to R8 with hit dice) — the plan documents it; no stub code.

- [ ] **Step 1: Write the failing tests**: healing a dying character → conscious, tracker gone, events; healing a stable-unconscious character → conscious; healing a dead character → `invalid_target`; long_rest heals to full with events; long_rest during combat → `InvalidActionError`.
- [ ] **Step 2: Run to verify they fail**.
- [ ] **Step 3: Implement** both operations.
- [ ] **Step 4: Run** `pytest -q`.
- [ ] **Step 5: Commit**

```bash
git add src/domain/combat/engine.py src/application/game_service.py tests
git commit -m "feat(rules): healing wakes the dying and long rests restore

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 8: Renderer formatters, full suite, README row

**Files:**
- Modify: `src/interfaces/cli/renderer.py` (one-line formatters for the new events; unknown events still silent), `docs/superpowers/plans/README.md` (R5 row → Complete)
- Test: `tests/interfaces/test_renderer.py`, whole suite

- [ ] **Step 1: Write the failing renderer test** (non-None for each new event type, mirroring the R3 renderer test).
- [ ] **Step 2: Run to verify it fails.**
- [ ] **Step 3: Implement** the formatters.
- [ ] **Step 4: Full suite** `pytest -q` — PASS, counts reported.
- [ ] **Step 5: README row + commit**

```bash
git add src/interfaces/cli/renderer.py tests/interfaces/test_renderer.py docs/superpowers/plans/README.md
git commit -m "docs(plans): mark R5 life and death complete

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

## Self-Review Checklist (run before execution)

1. **Spec coverage** — §2 predicates/state → Task 1; §3 cycle → Tasks 3-7; §4 turn flow → Tasks 5; §5 events → Task 2; §6 errors → throughout; §7 testing → every task; §8 failure modes → Review Focus 1-5 pinned in Tasks 5, 4, 5, 7, 1/5.
2. **Placeholder scan** — Tasks 4-7's test steps are behavioral pins (helpers exist and are named); implementation steps name exact consultation points. No TBD/TODO.
3. **Type consistency** — `DeathSaveTracker(successes, failures)`, `combat.dying`, `is_dead()`, `living_*(dead=...)` used identically across tasks; event fields match Task 2's lists.
4. **Review Focus** — tracker persistence (T5), massive-damage maximum (T4), dying-turn deadlock (T5), heal-up clears both (T7), wipe-by-deadness (T1/T5).