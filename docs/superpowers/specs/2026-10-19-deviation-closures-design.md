# Deviation Closures — design

Programme: Part IV Backlog Resumption, row 26.

Authorities: `docs/rules-coverage.md` ("Documented deviations" register, R10
spec §3), the R9 spells design (§5, §10) and the R8 progression design (§3) as
the deviation rationale, the R10 conformance suite (standing gate — every
closure keeps it green, with the deviation-pinning tests UPDATED, not merely
kept green), CLAUDE.md.

## 1. Scope

Close the documented SRD 5.2 deviations the shipped vocabulary already
supports. Each closure adopts the SRD rule, changes the resolver/data that
currently pins the deviation, and REWRITES the conformance test that pins the
deviation into a test that pins the corrected behavior. The deviations
register in the coverage report shrinks accordingly.

In scope (the row-26 list):

1. cantrip level scaling;
2. cover on spell saving throws + sacred flame's cover-bypass rider;
3. dropped riders: sunburst's blindness, ray_of_sickness's poison, guiding
   bolt's advantage-on-next-attack rider, thunderwave's push;
4. Extra Attack's third attack at fighter level 17;
5. bless's d4 on death saving throws;
6. the deviations-register/coverage-report updates those closures force.

Out of scope (still documented deviations, each owned by a later row): magic
missile per-dart rolls, thunderwave's cube anchoring and the corner-touch
exemption, everyone-but-caster AoE targeting, Sneak Attack's
other-adjacent-enemy trigger, unarmored AC and the armor data file (row 28),
petrified/charmed/exhaustion conditions (row 27), paralyzed/stunned auto-fail
reachability, even-line-width template rulings.

No new dependencies; domain purity holds (every change is in
`src/domain/**`, `data/rules/**`, the loader/report validators, and tests);
all dice stay seeded; only SRD 5.2 CC-BY-4.0 content enters `data/rules/`.

## 2. Closures

### C1 — Cantrip level scaling (SRD 5.2: cantrips scale with character level)

**Rule:** a cantrip's damage improves with the CASTER's character level —
base dice at levels 1-4, ×2 at 5-10, ×3 at 11-16, ×4 at 17-20.

**Mechanical change:** `domain.rules.spells` gains the tier table. The
cleanest shape: `spell_damage_dice(spell, slot_level, *, character_level)`
gains a keyword param; for `scaling == "cantrip"` it returns
`base_count × tier(character_level)` dice; for `slot_level`/`none` it is
unchanged. `SpellCastResolver._damage_dice` stops special-casing cantrips and
passes `actor.level` for every cast (cantrips have slot_level 0, which the
slot path already rejects — the cantrip branch never touches slot math).

**Files:** `src/domain/rules/spells.py`, `src/domain/rules/actions/spell_cast.py`.
**Data:** none (`scaling = "cantrip"` already flags the rows).
**Tests updated:** `test_cantrips_never_scale_with_character_level` →
`test_cantrips_scale_with_character_level` (fire bolt 1d10 at caster level 1,
2d10 at 11, through a real cast with the mirror-stream pinning kept). A new
unit test pins the tier table directly (`test_cantrip_tiers_match_srd`,
parametrised 1/4/5/10/11/16/17/20).
**Edges:** a level-5+ caster's cantrip crit doubles the SCALED count; heal
cantrips (none shipped) would scale the same way — the shared function is the
single scale point; `spell_damage_dice`'s existing slot-level validation is
untouched (cantrips never enter it).

### C2 — Cover on spell saves + sacred flame's cover-bypass (SRD 5.2 cover)

**Rule:** cover grants +2 (half) / +5 (three-quarters) to Dexterity saving
throws against effects that originate on the opposite side of the cover.
Sacred flame: "cover doesn't benefit from this spell" — its Dex save ignores
cover.

**Mechanical change:** in `SpellCastResolver._resolve_save_on`, when
`spell.save_ability == "dex"` and the spell does not bypass cover, add the
`cover_between(caster_square, target_square)` bump (HALF +2,
THREE_QUARTERS +5) to the saver's modifier. `SpellData` gains
`cover_bypass: bool = False`; the loader validates it only on save-backed
effects (`save_damage`, `aoe_save_damage`) and rejects it elsewhere.
`sacred_flame`'s row gains `cover_bypass = true`.

**Files:** `src/domain/rules/spells.py`, `src/domain/rules/actions/spell_cast.py`,
`src/infrastructure/rules/loader.py`, `data/rules/dnd5e-srd-5.2/spells.toml`.
**Tests updated:** `test_cover_is_not_applied_to_spell_saves` splits into
`test_cover_bumps_dex_spell_saves` (three-quarters cover on the target: the
save modifier gains +5 — the pinned save total now fails where the deviation
let it succeed) and `test_sacred_flame_bypasses_cover` (same board, sacred
flame: DC stays 13). The dead `_scene` build removed by row 25's hygiene
batch stays removed.
**Edges:** thunderwave (con) and sunburst (con) get no bump — the rule is
Dex-save-only; total cover against a save-backed spell is NOT rejection
(that rule stays attack-only, as shipped); the bump uses the same
`cover_between` lookup attack.py already uses; bless's d4 stacks with the
cover bump (both are modifiers on the save).

### C3a — Sunburst's blindness (SRD 5.2 sunburst)

**Rule:** a failed Con save takes 12d6 radiant AND is blinded; a successful
save takes half with no blinding.

**Mechanical change:** `aoe_save_damage` gains the shared condition-on-failed
-save behavior: on a failed save, after the damage, apply the spell's
condition through `domain.combat.conditions.apply_condition` with the spell's
save ability/DC and `duration_rounds` — exactly the `save_condition` path,
reused per affected creature. The loader's `_CONDITION_EFFECTS` gains
`aoe_save_damage`. Sunburst's row gains `condition = "blinded"`,
`duration_rounds = 10` (1 minute).

**Files:** `src/infrastructure/rules/loader.py`,
`src/domain/rules/actions/spell_cast.py` (`_resolve_save_on` grows the
condition branch), `data/rules/dnd5e-srd-5.2/spells.toml`.
**Tests added:** `test_sunburst_blinds_on_a_failed_save` (seeded AoE cast on
a two-goblin board: the failing goblin ends with blinded, the succeeding one
does not); a loader test pins that `aoe_save_damage` rows may carry a
condition.
**Edges:** a creature DOWNED by the damage must not receive the condition
(apply_condition refuses defeated targets, R4) — order is damage first,
condition second, and a now-dying creature skips the condition without
rejecting the cast; blinded's repeat-save machinery is dormant here (no
repeat saves in the SRD text; the duration cap drives expiry).

### C3b — Ray of sickness's poison (SRD 5.2 ray of sickness)

**Rule:** on a hit, 2d8 poison damage AND the target must succeed on a Con
save or be poisoned (until the end of the caster's next turn).

**Mechanical change:** `spell_attack_damage` gains a post-hit save rider:
when the row carries a condition, a hit deals damage then rolls the save vs
the spell DC; failure applies the condition through the shared path. The
loader relaxes `_SAVE_EFFECTS`/`_CONDITION_EFFECTS` so a
`spell_attack_damage` row MAY carry `save_ability` + `condition` +
`duration_rounds` (but `save_success` stays empty — the rider is
condition-or-nothing, never half damage). Ray of sickness's row gains
`condition = "poisoned"`, `save_ability = "con"`, `duration_rounds = 1`.

**Files:** loader, `spell_cast.py` (`_spell_attack_damage` grows the rider),
`spells.toml`.
**Tests added:** `test_ray_of_sickness_poisons_on_a_hit_failed_save` (hit +
failed save → poisoned; hit + made save → damaged only; miss → no save roll
at all, pinned by the mirror stream consuming no third d20).
**Edges:** a critical hit does not change the save; a downed-by-the-damage
target skips the condition (same guard as C3a); the rider's d20 comes after
the damage dice in the seeded stream — the mirror pins the order.

### C3c — Guiding bolt's advantage rider (SRD 5.2 guiding bolt)

**Rule:** attack rolls against the target have advantage until the end of
the caster's next turn, and the next attack roll made against the target by
an attacker other than the caster has advantage.

**Mechanical change:** `Combat` gains a turn-scoped field
`illuminated: dict[CharacterId, CharacterId]` (target id → granting caster
id), cleared by `clear_turn_effects` with the other turn-scoped effects (the
grant expires at the caster's next turn start). `_spell_attack_damage`
records `SpellEffectApplied(kind="rider")` on the hit target and sets the
marker. `attack.py`'s mode computation consults it: if the target is
illuminated by someone other than the attacker, the mode gains ADVANTAGE and
the marker is consumed (popped) — only the next attack benefits.
`spell_cast.py`'s mirrored `_attack_mode` consults it too.

**Files:** `src/domain/combat/state.py` (field + clear rule),
`src/domain/rules/actions/attack.py`, `src/domain/rules/actions/spell_cast.py`.
**Data:** none.
**Tests updated:** `test_guiding_bolt_resolves_as_plain_spell_attack_damage`
→ `test_guiding_bolt_grants_advantage_to_the_next_attack` (the fighter's
following attack rolls with advantage and consumes the marker; a second
attack by the same fighter rolls normally). New edge test:
`test_illumination_expires_at_the_casters_next_turn`.
**Edges:** the caster's own attacks never benefit (excluded attacker); the
marker is consumed by the first attack roll against the target regardless of
hit/miss; a target re-illuminated by a second guiding bolt keeps the newest
grant (deterministic overwrite, documented); the caster's death does not
extend the marker — clear_turn_effects still expires it.

### C3d — Thunderwave's push (SRD 5.2 thunderwave)

**Rule:** on a failed save, the creature is pushed 10 feet away from the
spell's origin.

**Mechanical change:** after a failed `aoe_save_damage` save for a creature
still standing, push it: walk the straight squares from the creature's
square directly away from the origin, up to 10 ft (ruleset diagonal rule);
move to the FARTHEST such square that is in bounds, not a wall, and
unoccupied; if none exists, no push (deterministic ruling, documented —
SRD 5.2 leaves blocked pushes to the table). The move records `Moved` and
updates `combat.positions` directly (the push costs no movement and no
action — it is the spell's effect, not the creature's move). A pushed
creature that would leave the board or enter a wall/occupant stops short.

**Files:** `src/domain/rules/actions/spell_cast.py` (a `_push` helper beside
`_resolve_save_on`), possibly a small shared helper in
`src/domain/space/geometry.py` for the away-ray step.
**Data:** none.
**Tests updated:** `test_thunderwave_push_is_unimplemented` →
`test_thunderwave_pushes_on_a_failed_save` (failed save: the goblin's square
moves 10 ft away, `Moved` recorded; made save: no movement). New edge test:
`test_push_stops_at_a_wall_or_occupant` (blocked direction: the creature
ends on the last open square, or does not move at all when even one square
is blocked — the plan pins the exact ruling chosen).
**Edges:** a creature dropped to 0 hp by the damage is NOT pushed (dying
creatures do not move); the push never dislodges a creature into another
creature; the diagonal rule comes from the resolver's `diagonal_rule`
(already threaded).

### C4 — Extra Attack at 17 (SRD 5.2 fighter Extra Attack)

**Rule:** a fighter's Extra Attack improves at level 17: three attacks with
the Attack action.

**Mechanical change:** `_extra_attack` becomes `_extra_attack_count(actor)`
→ 0 (non-fighter or below 5), 1 (levels 5-16), 2 (level 17+); the resolver
loops the extra resolutions. The no-chaining property is preserved by
construction (the loop calls `_resolve_single_attack` directly, not the
top-level `resolve`).

**Files:** `src/domain/rules/actions/attack.py`.
**Data:** none (the class feature table already carries the level-17 entry).
**Tests updated:** the level-17 case in
`tests/conformance/test_progression_conformance.py` (parametrised
`expected_attacks`) now expects 3 and its deviation comment is deleted;
`tests/domain/test_combat.py`'s level-5 pin is untouched (still exactly two).
**Edges:** each extra attack re-checks target attackability (a target killed
by the first attack ends the sequence — the existing dead-target guard
covers the loop); action economy unchanged (one Attack action); Sneak
Attack and bless riders behave per attack as shipped.

### C5 — Bless's d4 on death saving throws (SRD 5.2 bless)

**Rule:** bless adds 1d4 to every saving throw a blessed creature makes —
death saving throws included (SRD 5.2 bless: "whenever they make an attack
roll or a saving throw").

**Mechanical change:** `CombatEngine._roll_death_save` adds
`bless_d4_bonus(game, actor_id, dice)` to the roll. The nat-20 and nat-1
specials stay keyed on the NATURAL d20; the 10+ success threshold applies
to the total (natural + d4). The docstring's "bare d20, no modifier" is
corrected to "bare d20 unless bless grants a d4".

**Files:** `src/domain/combat/engine.py`.
**Data:** none.
**Tests updated:** `test_bless_d4_never_rides_death_saves` →
`test_bless_d4_rides_death_saves` (inverted: the blessed run's death save
resolves with the d4 in the stream and the totals differ where the d4
matters; the same-seed stream-shift assertion stays — it is now the PROOF
the rider applies). The concentration-save bless call site is untouched.
**Edges:** a nat 20 still stands the character up even if the d4 would not
change the total; a nat 1 still counts as two failures; the d4 is consumed
only when the character is actually blessed (the existing
`bless_d4_bonus` contract) so non-blessed death saves keep their stream.

### C6 — Deviations register and coverage report

**Mechanical change:** the six closed entries leave `_DEVIATIONS` in
`src/infrastructure/rules/coverage_report.py` and the mirrored register in
`tests/docs/test_rules_coverage.py`; the class/spell section lines that
describe the closed deviations (e.g. the Extra Attack class-feature line)
are corrected; `docs/rules-coverage.md` is regenerated byte-for-byte; the
freshness gate and `test_report_lists_documented_deviations` stay green.

**Files:** `src/infrastructure/rules/coverage_report.py`,
`tests/docs/test_rules_coverage.py`, `docs/rules-coverage.md`.
**Tests updated:** the register tuples in both files shrink in lockstep (the
freshness test fails if they drift).

## 3. Events

No new event types. `Moved` (push), `SpellEffectApplied(kind="rider" |
"condition")`, `SpellSaveResolved`, `AttackResolved`, `DeathSaveResolved`,
`DamageApplied` cover every closure. The rider marker reuses the existing
`kind` field rather than inventing an event.

## 4. Errors

No new error codes. All rejections reuse `invalid_action`/`invalid_target`;
the push is never an error (blocked push = no push).

## 5. Testing posture

Every closure is test-first, seeded, and LLM-free. The updated conformance
tests keep their mirror-stream style (a second DiceRoller replaying the
expected consumption) so the seeded determinism contract is preserved.
Agent-facing surfaces are untouched: no proposal schema, tool, or context
change — the closures only change what the deterministic engine does with
the same validated proposals.
