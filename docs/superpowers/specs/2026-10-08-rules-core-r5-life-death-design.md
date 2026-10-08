# R5 Life & Death — design

Date: 2026-10-08
Programme: Rules Core (R1-R10), item R5
Status: written autonomously per standing directive (no interactive review)
Authorities: `docs/Agentic Conclave-Implementation Plan.md` (Part II, R5),
CLAUDE.md, R3/R4 designs.

## 1. Scope

The full down-and-recover cycle: 0 HP → unconscious and dying, death saving
throws (3 successes / 3 failures), damage at 0 HP, massive damage,
stabilization, healing, and dropping the dead.

**In scope:**

- `unconscious` joins `ConditionType` (R4 reserved it) with its SRD effects.
- A dying state with death-saving-throw tracking on `Combat`.
- Damage-at-0 automatic death-save failure (two on a critical hit); massive
  damage → instant death.
- End-of-turn death saves for dying characters (SRD 5.2: end of turn).
- Nat 20 → regain 1 HP and stop dying; nat 1 → two failures.
- Stabilization as a new `ActionType.STABILIZE` (ally action, flat Wisdom
  check DC 10 — R6 replaces the stub with Medicine).
- Healing a 0-HP character back up clears dying and the unconscious
  condition.
- Long rest (full HP restore) as a domain operation; short rest is deferred
  to R8 (it heals via hit dice, which R8 supplies — documented, not silent).

**Out of scope:**

- Short rest with hit dice — R8.
- NPC/enemy death-save behavior differences (monsters die at 0 per table
  convention in many tables; here EVERYONE uses the same dying rules — one
  deterministic cycle, replayable).
- Exhaustion, disease, lingering injuries.

Exit criterion (impl plan): the down-and-recover cycle is deterministic and
replayable.

## 2. Dying state

`Combat` gains:

```python
dying: dict[CharacterId, DeathSaveTracker]   # 0-hp, not-dead characters

@dataclass
class DeathSaveTracker:
    successes: int = 0
    failures: int = 0
```

`clear_turn_effects` does NOT touch `dying` — it is not turn-scoped.

Dead vs. defeated: today `Character.is_defeated()` is `hp == 0` and the
engine treats it as out-of-combat. R5 splits the predicates:

```python
# Character
def is_defeated(self) -> bool:      # hp == 0 (kept: "down")
def is_dead(self) -> bool:          # hp == 0 AND 3 death-save failures
                                    # or instant death
```

The engine's side-wipe checks (`living_enemy_ids`/`living_party_ids`) and
`advance_turn`'s skip rule now skip only DEAD characters; a merely-defeated
(down) character stays in initiative. `Game.living_*_ids` predicates update
to deadness via a new `Game.living_combatants` rule: the character is not
dead. (Where the game object cannot see combat state — it does not track
death saves — the engine passes the dead set; `Game.living_*_ids` gains an
optional `dead: set[CharacterId]` parameter, defaulting to empty, so
existing callers are unchanged.)

## 3. The cycle

**Dropping to 0 HP** (in `AttackResolver.resolve` after `apply_damage`):
the target gains `unconscious` (idempotent) and a `DeathSaveTracker` in
`combat.dying`; `CharacterDefeated` is no longer recorded for merely
dropping — it is recorded only for DEATH (renamed event? No: the event name
stays `CharacterDefeated` but its meaning becomes "left the fight by death";
the plan pins this). A new event `DroppedUnconscious(character_id)` records
the drop.

**Damage at 0 HP** (an already-dying or stable-unconscious character takes
damage): one automatic death-save failure, two when the hit was a critical.
The damage event already records; a new event
`DeathSaveFailed(character_id, automatic: bool)` records the failure
(counting toward 3).

**Massive damage**: if a single hit's damage >= the target's hp MAXIMUM
after reduction to 0 → dead immediately: `CharacterDefeated`, no dying
state.

**Death saves** (end of the dying character's turn, in `advance_turn`
before `TurnEnded` — same slot as R4 recovery saves): d20, no modifier.
- nat 20: regain 1 HP (`apply_healing(1)`), leave `dying`, keep
  `unconscious`? SRD: regaining HP removes unconscious — remove it; events:
  `DeathSaveResolved(character_id, roll, success=None, critical=True)` +
  `ConditionRemoved(unconscious, reason="recovered")`.
- nat 1: two failures.
- >= 10: success; <= 9: failure. `DeathSaveResolved(character_id, roll,
  success)`.
- 3 successes: stable — leave `dying`, stay unconscious; event
  `Stabilized(character_id)`.
- 3 failures: dead — `CharacterDefeated(character_id)`, leave `dying`,
  remove the unconscious condition with reason `"defeated"`.

**Stabilization** (`ActionType.STABILIZE`, category ACTION): validate —
target present, alive (not dead), at 0 hp, same side, within 5 ft on a
board; resolve — flat Wisdom check DC 10 → success: leave `dying`,
`Stabilized(target)`; failure: nothing (the attempt consumed the action).
Events: `StabilizeRequested(actor_id, target_id)` →
`StabilizeResolved(actor_id, target_id, roll, modifier, total, success)`.

**Healing up**: any path that raises a character's hp above 0 (healing
arrives as a domain operation in R5: `CombatEngine.apply_healing(game,
combat, collector, target_id, amount)`) → hp restored, leave `dying`,
remove `unconscious` (reason `"removed"`), events: `HealingApplied`
(character_id, amount, hp_before, hp_after) + the removal event.

**Long rest**: `GameService.long_rest(game_id)` — every living party member
heals to full; out-of-combat only; events `LongRestCompleted` +
`HealingApplied` per member. No CLI verb yet (no scene loop hook) — the
service path is the deliverable.

## 4. Turn flow changes

- A dying actor's turn: they cannot act (unconscious blocks actions via
  R4's `validate_turn`), so the turn auto-passes — the engine runs the
  death save at end of turn and advances. `GameService.submit_action`
  guards at entry: active actor is dying → run the dying turn (death save
  + advance + enemy chain) and return the report; no proposal is built.
  `session.advance()` treats a dying human-controlled actor like an
  agent/enemy turn (auto-pass), so the CLI never deadlocks.
- `advance_turn` skips only dead characters (§2).
- Combat ends when every member of a side is dead (not merely down).

## 5. Events

```text
DroppedUnconscious(character_id)
DeathSaveFailed(character_id, automatic: bool)
DeathSaveResolved(character_id, roll: int, success: bool | None)  # None on nat-20 rally
Stabilized(character_id)
StabilizeRequested(actor_id, target_id)
StabilizeResolved(actor_id, target_id, roll, modifier, total, success)
HealingApplied(character_id, amount, hp_before, hp_after)
LongRestCompleted(character_ids: tuple)
```

`CharacterDefeated`'s meaning narrows to death (§3). `CombatEnded` unchanged.

## 6. Errors

Reused codes: `invalid_target` (dead/missing/absent/foreign target),
`invalid_action` (target not dying), `action_unavailable` (out of reach),
`combat_not_active`, `not_your_turn`, `invalid_action` (long rest during
combat → `GameNotRunningError`? no: combat active → `InvalidActionError`).
No new error types.

## 7. Testing

TDD; seeded.

- Drop: damage to 0 → unconscious + tracker + `DroppedUnconscious`; combat
  does NOT end while a side still has down-but-not-dead members.
- Death saves: seeded pass/fail/nat-20/nat-1 sequences; 3-success stability;
  3-failure death; the tracker persists across rounds.
- Damage at 0: automatic failure (and the critical two-failure case).
- Massive damage: instant death, no dying entry.
- Stabilize: reject paths (not dying, dead, enemy, out of reach, not your
  turn) + success/failure seeded; consumed action.
- Heal-up: dying → healed → conscious; stable-unconscious → healed →
  conscious.
- Dying turn auto-pass: submit_action on a dying actor's turn runs the
  death save and advances without a proposal; the CLI never deadlocks.
- Long rest: full heal out of combat; rejected during combat.
- Existing suite: the `is_defeated`-vs-dead split touches the engine's
  side-wipe and skip logic — existing tests where a character drops to 0 hp
  and combat ends immediately are updated IN THIS PLAN (the defeat tests now
  drive the character to death, or assert the new no-end behavior) — the
  plan names every such test file; all other tests byte-for-byte.

## 8. Failure modes

- Healing a dead character → `invalid_target`.
- Stabilizing a character who is not dying → `invalid_action`.
- A dying character's tracker lost across rounds → the tracker lives on
  `Combat`, never in turn-scoped state; pinned by a two-round test.
- Massive-damage check uses hp MAXIMUM (not current) — pinned.
- Death save at the wrong turn end (next actor's) → placement pinned by
  event ordering in the tests.
