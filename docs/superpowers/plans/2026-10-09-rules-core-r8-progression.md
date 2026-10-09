# R8 Progression Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A character levels 1 to 20 deterministically — XP thresholds, defeat awards with auto-level, hit dice, ASIs, Fighter Extra Attack, Rogue Sneak Attack, short rest, long-rest hit-dice refill.

**Architecture:** `progression.py` gains the XP table and helpers; `Character` gains xp/hit-dice state with domain methods; the engine's death path awards XP (auto-leveling at thresholds); the attack resolver gains Extra Attack and Sneak Attack; the service gains `level_up`/`short_rest` and extends `long_rest`.

**Tech Stack:** Python 3.12+, pytest, no new dependencies.

**Spec:** `docs/superpowers/specs/2026-10-09-rules-core-r8-progression-design.md` — the plan argues from the spec; executors read both.

## Global Constraints

- CLAUDE.md mandatory; TDD; seeded determinism; domain purity.
- Level-up HP is the hit-die AVERAGE + con mod (min 1) — no roll at level-up.
- Ability scores cap at 20; ASI levels {4, 8, 12, 16, 19}; ASIs queue (pending_asi) and are applied via the service.
- Auto-level on XP threshold crossing (class average hp); ASI bumps never auto-apply.
- Reused error codes only; no new error types.
- Every commit ends with `Co-Authored-By: Claude Code <noreply@anthropic.com>`.

## Review Focus

1. **XP split determinism** — remainder to the earlier roster order; dead recipients excluded. Task 3.
2. **Extra Attack does not chain** — a level-5+ fighter's second attack never triggers a third. Task 4.
3. **Sneak Attack requires ADVANTAGE at roll time** — a dodging target's disadvantage attack never sneak-attacks. Task 4.
4. **HP minimum 1 per level** — a con-mod -2 wizard still gains 1 hp. Task 2.
5. **Short rest dice clamp/reject** — spending more dice than available rejects; nothing changes. Task 5.

---

## File Structure

```text
src/domain/rules/progression.py     # XP_THRESHOLDS, ASI_LEVELS, level_from_xp, average_hit_die, CLASS_HIT_DIE
src/domain/character/character.py   # xp, xp_value, hit_dice_total/spent, pending_asi; domain methods
src/domain/combat/engine.py         # XP award in the death path (via combat/death.py's confirm_death)
src/domain/combat/death.py          # confirm_death gains the award hook
src/domain/rules/actions/attack.py  # Extra Attack, Sneak Attack
src/domain/events/events.py         # 5 new events
src/application/game_service.py     # level_up, short_rest; long_rest hit-dice restore
src/application/views.py            # additive xp/hit_dice fields
src/infrastructure/persistence/postgres/mapping.py  # new fields round-trip
tests/domain/test_progression.py    # thresholds/level math
tests/domain/test_character.py      # domain methods
tests/domain/test_combat.py         # XP award, extra attack, sneak attack
tests/application/test_game_service.py  # level_up, short_rest, long_rest extension
tests/infrastructure/test_postgres_mapping.py
```

---

### Task 1: XP thresholds and progression helpers

**Files:**
- Modify: `src/domain/rules/progression.py`
- Test: `tests/domain/test_progression.py`

**Interfaces:**
- Produces (spec §2): `XP_THRESHOLDS: tuple[int, ...]` (the 20 SRD values, index i = xp needed to reach level i+1); `ASI_LEVELS = frozenset({4, 8, 12, 16, 19})`; `level_from_xp(xp: int) -> int` (largest level whose threshold <= xp, min 1); `average_hit_die(size: int) -> int = size // 2 + 1`; `CLASS_HIT_DIE: dict[CharacterClass, int]` — fighter 10, rogue 8, wizard 6, cleric 8 (mirroring data/rules/dnd5e-srd-5.2/classes.toml; add a data-file conformance test asserting the dict matches classes.toml if the loader exists, else the dict is the source and a comment says so).

- [ ] **Step 1: Write the failing tests**: the 20 thresholds verbatim; level_from_xp at boundaries (0→1, 299→1, 300→2, 900→3, 355000→20, 400000→20); average_hit_die (10→6, 8→5, 6→4, 12→7); ASI_LEVELS content.
- [ ] **Step 2: Run to verify they fail.**
- [ ] **Step 3: Implement** per the Interfaces block.
- [ ] **Step 4: Run** `pytest tests/domain/test_progression.py -v` then `pytest -q`.
- [ ] **Step 5: Commit**

```bash
git add src/domain/rules/progression.py tests/domain/test_progression.py
git commit -m "feat(rules): add XP thresholds and progression helpers

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 2: Character progression state and domain methods

**Files:**
- Modify: `src/domain/character/character.py` (fields + methods), `src/infrastructure/persistence/postgres/mapping.py` (round-trip with legacy defaults)
- Test: `tests/domain/test_character.py`, `tests/infrastructure/test_postgres_mapping.py`

**Interfaces:**
- Consumes: Task 1.
- Produces: `Character.xp: int = 0`, `xp_value: int = 0` (the defeat award value), `hit_dice_total: int = 0`, `hit_dice_spent: int = 0`, `pending_asi: int = 0`; methods:
  - `gain_xp(amount: int) -> None` (negative → `ValidationError`; no event here — the engine records).
  - `apply_level_up(hp_gained: int) -> int` — level +1 (cap 20 → raises `ValidationError` past cap? Decision: the SERVICE validates; the method raises past MAX_LEVEL), max/current hp += hp_gained (hp_gained >= 1 enforced), `pending_asi += 2 if new_level in ASI_LEVELS`, one hit die added to the pool (total += 1), returns hp_gained.
  - `spend_hit_dice(n: int) -> None` / `available_hit_dice() -> int` (total - spent) / `restore_hit_dice(n: int) -> None` (spent -= n, floored at 0).
  - `apply_asi(bumps: Mapping[str, int]) -> None` — consumes `pending_asi` points (sum of bumps <= pending_asi, else `ValidationError`); each named ability +n (score cap 20 → `ValidationError`); unknown name → `ValidationError`.
- Persistence: all five fields round-trip; legacy documents default 0.

- [ ] **Step 1: Write the failing tests**: gain_xp/negative; level_up hp/cap/asi-queue/hit-die; spend/available/restore arithmetic; apply_asi consumption, cap, unknown; round-trip; legacy defaults.
- [ ] **Step 2: Run to verify they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `pytest tests/domain -q`, `pytest tests/infrastructure -q`, then `pytest -q`.
- [ ] **Step 5: Commit**

```bash
git add src/domain/character/character.py src/infrastructure/persistence/postgres/mapping.py tests
git commit -m "feat(character): XP, hit dice, and ASI state with domain methods

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 3: XP award on defeat + auto-level

**Files:**
- Modify: `src/domain/combat/death.py` (confirm_death gains the award), `src/domain/events/events.py` (`XPAwarded(character_id, amount, source_id)`, `LevelGained(character_id, level, hp_gained)`), `src/application/game_service.py` (enemy creation sets `xp_value` — check `_build_character`/the statblock path; statblocks.toml gains `xp` per statblock if the loader reads it, else a default of 0 and the statblock loader maps a new field)
- Test: `tests/domain/test_combat.py`, `tests/domain/test_ruleset_data_files.py`

**Interfaces:**
- Consumes: Tasks 1-2; R5's `confirm_death`.
- Produces (spec §3): on death, each LIVING member of the opposing side gains the dead character's `xp_value` split evenly (remainder to earlier roster order — Review Focus 1); `XPAwarded` per recipient (no event when amount 0); threshold crossing → auto `apply_level_up(average_hit_die(class die) + con mod, min 1)` + `LevelGained` (repeatable for multi-level crossings in one award — a 3000-xp award from level 1 crosses to 3: two LevelGained events).

- [ ] **Step 1: Write the failing tests**: a defeated goblin (xp_value 50) awards 50 to each living party member (2 members → 50 each? 100 split by 2 = 50 each — pick numbers where the split and remainder are visible: 3 members, 100 xp → 34/33/33 by roster order); dead recipients excluded; auto-level at the level-2 threshold with the fighter's average hp (6 + con mod); a huge award crossing two levels emits two LevelGained events; xp_value 0 → no event.
- [ ] **Step 2: Run to verify they fail.**
- [ ] **Step 3: Implement** the award in `confirm_death` (it has `game` in scope) + the events + the statblock xp field.
- [ ] **Step 4: Run** `pytest tests/domain -q`, `pytest tests/infrastructure -q`, then `pytest -q`.
- [ ] **Step 5: Commit**

```bash
git add src/domain src/infrastructure tests
git commit -m "feat(rules): defeat awards XP with deterministic auto-level

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 4: Fighter Extra Attack, Rogue Sneak Attack

**Files:**
- Modify: `src/domain/rules/actions/attack.py`, `src/domain/events/events.py` (`SneakAttackApplied(character_id, dice, amount)`)
- Test: `tests/domain/test_combat.py`, `tests/domain/test_actions.py`

**Interfaces:**
- Consumes: Tasks 1-3; R4's mode assembly (the roll's mode is known at roll time).
- Produces (spec §3):
  - Extra Attack: after the first attack's full resolution (hit/miss, damage, drop), if the actor's class is FIGHTER and level >= 5 AND the target is attackable (not dead; dying/stabilized allowed — pre-ruled) → repeat the attack roll + damage block ONCE (no chaining). The second roll consumes the next d20(s).
  - Sneak Attack: on a HIT by a ROGUE whose roll mode was ADVANTAGE: extra `ceil(level/2)` d6 rolled and added to the damage; `SneakAttackApplied` recorded before `DamageApplied` (the damage event's amount includes it).

- [ ] **Step 1: Write the failing tests**: a level-5 fighter's attack emits TWO attack_resolved events (seeded); a level-4 fighter one; the second attack does not trigger a third; a rogue's advantage hit adds sneak dice (seeded: pin the damage delta); a rogue's normal-mode hit does not; a fighter's advantage hit does not; sneak dice count at levels 1/2/3 (1,1,2).
- [ ] **Step 2: Run to verify they fail.**
- [ ] **Step 3: Implement** both features in the attack resolver (a `_extra_attack`/`_sneak_attack` helper each; Review Focus 2/3 pinned).
- [ ] **Step 4: Run** `pytest tests/domain -q` then `pytest -q`.
- [ ] **Step 5: Commit**

```bash
git add src/domain/rules/actions/attack.py src/domain/events/events.py tests
git commit -m "feat(rules): fighter extra attack and rogue sneak attack

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 5: Short rest, long-rest hit-dice restore, level_up/ASI service

**Files:**
- Modify: `src/application/game_service.py` (`level_up`, `apply_asi`, `short_rest`; `long_rest` gains hit-dice restore), `src/domain/events/events.py` (`HitDiceSpent(character_id, dice, healing)`, `ShortRestCompleted(character_ids)`), `src/application/views.py` (additive `xp`, `hit_dice_available` on CharacterView)
- Test: `tests/application/test_game_service.py`

**Interfaces:**
- Consumes: Tasks 1-4.
- Produces (spec §4):
  - `level_up(game_id, character_id) -> None`: character exists (`invalid_target`); xp >= next threshold (else `InvalidActionError`); applies `apply_level_up(average + con, min 1)`; records `LevelGained` (the auto-level path in Task 3 already records — this service path is for MANUAL level-up when auto did not fire, e.g. GM-granted xp? Decision: keep it simple — the service path validates the threshold and applies; if auto-level already brought them current, it rejects `invalid_action` "already at level for xp").
  - `apply_asi(game_id, character_id, bumps: Mapping[str, int]) -> None`: consumes pending_asi (domain validates).
  - `short_rest(game_id, hit_dice_spent: int) -> TurnReport`: no active combat; each living party member spends min(hit_dice_spent, available) dice — Review Focus 5: `hit_dice_spent > ANY member's available` → `InvalidActionError`, nothing changes (explicit reject, not clamp — the spec's decision); rolls (class die + con mod) per die via the game's seeded roller, heals the sum, `HitDiceSpent` per member + `ShortRestCompleted(character_ids)`; persists.
  - `long_rest` extension: after the full-hp restore, each living party member `restore_hit_dice(max(1, total // 2) - available)` to reach half their total (min 1 die available).

- [ ] **Step 1: Write the failing tests**: level_up threshold reject + happy (hp/proficiency/hit-die); apply_asi; short_rest reject paths (combat active, over-spend) + happy (seeded healing sum, events); long_rest restores hit dice to half-total; view fields present.
- [ ] **Step 2: Run to verify they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `pytest -q`.
- [ ] **Step 5: Commit**

```bash
git add src/application src/domain/events/events.py tests
git commit -m "feat(application): level-up, ASI, and rests with hit dice

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 6: The 1→20 march, renderer, README row

**Files:**
- Modify: `tests/domain/test_progression.py` (the march test), `src/interfaces/cli/renderer.py` (formatters: xp_awarded, level_gained, sneak_attack_applied, hit_dice_spent, short_rest_completed), `docs/superpowers/plans/README.md` (R8 row → Complete)
- Test: `tests/interfaces/test_renderer.py`, whole suite

- [ ] **Step 1: Write the march test**: a fighter gains XP through every threshold (gain_xp + apply_level_up loop via the domain), asserting level 20, hp accumulation (20 levels of average+con), proficiency +4 at 9/13/17, ASI queue at the five levels; deterministic (no dice).
- [ ] **Step 2: Renderer test** (failing first) → formatters.
- [ ] **Step 3: Full suite** `pytest -q` — PASS, counts reported.
- [ ] **Step 4: README row + commit**

```bash
git add tests/domain/test_progression.py src/interfaces/cli/renderer.py tests/interfaces/test_renderer.py docs/superpowers/plans/README.md
git commit -m "docs(plans): mark R8 progression complete

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

## Self-Review Checklist (run before execution)

1. **Spec coverage** — §2 model → Tasks 1-2; §3 resolution → Tasks 3-4; §4 rests → Task 5; §5 events → Tasks 3-5; §6 CLI/view → Task 5; §7 errors → throughout; §8 testing → each task + the march (Task 6); §9 failure modes → Review Focus 1-5 in Tasks 3, 4, 4, 2, 5.
2. **Placeholder scan** — test steps are behavioral pins over named helpers; implementation steps name exact touch-points. No TBD/TODO.
3. **Type consistency** — `XP_THRESHOLDS`/`level_from_xp`/`average_hit_die`/`CLASS_HIT_DIE`; `pending_asi`; event fields match spec §5.
4. **Review Focus** — XP split (T3), extra-attack no-chain (T4), sneak-advantage-only (T4), hp min 1 (T2), short-rest reject (T5).