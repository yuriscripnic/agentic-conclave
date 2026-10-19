# Conditions Completion (charmed + exhaustion) — design

Programme: Part IV Backlog Resumption, row 27.

Authorities: `docs/superpowers/plans/README.md` (Part IV ordering), the R4
conditions design (`docs/superpowers/specs/2026-10-08-rules-core-r4-conditions-design.md` —
the vocabulary/registry approach followed here, unchanged), the R10 conformance
suite (standing gate), `docs/rules-coverage.md` (the not-implemented register
this plan clears).

## 1. Scope

Add the two remaining SRD 5.2 conditions whose mechanical subset the existing
resolver vocabulary can express: `charmed` and `exhaustion`. `petrified` stays
deferred (documented deviation) — no petrification source can exist and no
vocabulary growth is planned, so the row-27 deferral condition "unless
vocabulary grows" does not fire.

**Out of scope:** new rules-content sources that apply these conditions (no
charm spell, no forced-march travel rule — spells.toml is untouched); new
errors; new resolver classes; any Part II gate / FROZEN block content.

## 2. What the existing vocabulary can and cannot express

The R4 machinery is a per-condition `ConditionEffects` row consulted at fixed
resolution points: attack-roll mode (attacker and target sides), ability-check
mode, save auto-fail membership, speed zero, action blocking, 5-ft adjacency
effects. There is:

- **No** partial speed reduction (only `speed_zero`) — exhaustion level 1's
  "speed −10 ft" is not expressible.
- **No** roll-mode on saving throws (only `auto_fail_saves` membership) —
  exhaustion level 3's "disadvantage on saving throws" is not expressible.
- **No** hit-point-maximum reduction — exhaustion level 4 is not expressible.
- **No** check-with-target resolver: `AbilityCheckResolver` has no target, and
  contests are grapple/shove/escape-specific — the charmed rider "the charmer
  has advantage on social interaction checks with the target" is not
  expressible.
- **Expressible:** can't-attack-the-charmer (targeting validation in
  `AttackResolver` and the spell-attack path), disadvantage on ability checks
  and attack rolls (exhaustion 2-3), speed zero (exhaustion 5), and death
  (exhaustion 6, routed through the existing `confirm_death` path).

Everything not expressible is documented as deferred (§6), not invented: the
plan adds no new `ConditionEffects` fields.

## 3. Condition model changes

`src/domain/rules/conditions.py`:

```python
class ConditionType(StrEnum):
    ...
    CHARMED = "charmed"      # new
    EXHAUSTED = "exhausted"  # new (SRD names the condition "exhaustion";
                             #  the registry names states by what the
                             #  creature is — prone, grappled — so EXHAUSTED)
```

`ActiveCondition` gains one field:

```python
exhaustion_level: int | None = None   # EXHAUSTED only: 1..6
```

`CHARMED`'s effects row is the empty `ConditionEffects()` — its mechanical
effect is a targeting gate (§4), not a roll mode, exactly as `grappled`'s
row is speed-only. `EXHAUSTED` has no static row; `effects_for` derives the
row from the level (§4).

Exhaustion levels per SRD 5.2 (Appendix A, Exhaustion):

```text
1  Speed −10 feet
2  Speed −10 feet; Disadvantage on ability checks
3  Speed −10 feet; Disadvantage on ability checks, attack rolls, saving throws
4  Hit Point maximum halved
5  Speed 0
6  Death
```

## 4. Resolution points

- **Charmed targeting gate.** `AttackResolver.validate` (the target block
  after the own-side check) and the spell-attack target validation in
  `SpellCastResolver` reject when the actor carries `CHARMED` with
  `source_id == proposal.target_id`: reason "you are charmed by the target",
  error code `invalid_target` (the same code the own-side rule uses). No
  roll is made; no event beyond `ActionRejected`. A charmed actor may still
  attack everyone else, cast non-attack spells, and use every other action.
  A charmed condition with `source_id=None` gates nothing (same ruling as
  frightened's source-less case).
- **Exhaustion 2-3.** `EXHAUSTION_EFFECTS[level]` rows set
  `your_ability_checks` (levels 2+) and `your_attack_rolls` (level 3) to
  `RollMode.DISADVANTAGE`. These flow through `effects_for` automatically at
  the existing points: `_attacker_mode` in `AttackResolver`/`SpellCastResolver`,
  `AbilityCheckResolver`'s check mode. Stacking with other conditions follows
  the R4 combine rule unchanged.
- **Exhaustion 5.** The level-5 row sets `speed_zero=True`; the turn-start
  economy rebuild (`CombatEngine.advance_turn`, which already reads
  `effects_for(...).speed_zero`) zeroes the budget with no new code.
- **Exhaustion 6.** `apply_condition` (`src/domain/combat/conditions.py`)
  special-cases an `EXHAUSTED` condition at level 6: instead of attaching the
  condition it calls `confirm_death(game, combat, collector, target_id)` — the
  one shared death path (R5) — recording `CharacterDefeated` and paying XP.
  No condition is stored (a corpse carries no exhaustion), so the existing
  "rejects a defeated target" guard is bypassed only for this level.
- **Level escalation.** Re-applying a non-exhaustion condition type stays the
  idempotent no-op. Re-applying `EXHAUSTED` with a higher level replaces the
  stored condition (level up); a lower or equal level is a no-op. Each change
  records `ConditionApplied` with the new level. Removal (`remove_condition`)
  is unchanged.
- **Events.** `ConditionApplied` and `ConditionRemoved` gain an optional
  `exhaustion_level: int | None = None` field (events pin ints; None for every
  other condition keeps existing payloads identical).

## 5. Errors and testing

No new error types (`invalid_target`, `combat_not_active`, `invalid_target`
reused). No new events beyond the field addition. TDD throughout; seeded dice;
every case played through the public entry points (`CombatEngine`, its
resolvers) like the existing conformance file.

- Table level: `EXHAUSTED` rows per level; `CHARMED` empty row; a level-0 or
  level-7 condition is unrepresentable by construction (validated at
  application: `apply_condition` rejects an `EXHAUSTED` without a level in
  1..6 with `invalid_action`).
- Charmed: attack on the charmer rejected before any roll; spell attack on the
  charmer rejected; attack on a third party still legal; charmed with no
  source gates nothing.
- Exhaustion: level-2 check keeps the lower of a seeded pair; level-3 attack
  keeps the lower of a seeded pair; level-5 turn-start economy is 0; level 6
  at application kills the target through `confirm_death` (event + XP paid);
  escalation 2→3 replaces the stored level; a lower re-application is a no-op.
- Stacking: exhausted-3 + poisoned still resolves to DISADVANTAGE (two
  disadvantages); exhaustion removal restores the normal modes.

## 6. Documented deviations (added to the register)

- charmed's "charmer has advantage on social interaction checks with the
  target" is deferred: no check-with-target vocabulary exists (row 27 plan);
- charmed's "charmer can't hear the charmed creature's telepathy"-class
  narrative text has no mechanical substrate and is not modeled;
- exhaustion levels 1 and 3's saving-throw half and level 4 (hit-point
  maximum halved) are deferred: no partial-speed, save-mode, or hp-max
  vocabulary exists (row 27 plan);
- level 6 death at application is the only exhaustion transition shipped;
  no forced-march or food-and-water rule advances levels in play.

`docs/rules-coverage.md` is regenerated by the freshness test after the
register grows; the conditions section's "Not implemented" list shrinks to
`petrified` alone.
