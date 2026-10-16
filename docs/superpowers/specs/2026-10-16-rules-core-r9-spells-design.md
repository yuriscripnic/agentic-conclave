# R9 Spellcasting — design

Date: 2026-10-16
Programme: Rules Core (R1-R10), item R9
Status: written autonomously per standing directive (no interactive review)
Authorities: `docs/Agentic Conclave-Implementation Plan.md` (Part II, R9),
CLAUDE.md, R2 ruleset data (loader/TOML layout), R3 (resolvers/events),
R4 (conditions + repeat-save machinery), R6 (CheckResolver), R8 (progression,
class resources).

## 1. Scope

Spell model, slots, known/prepared, cantrips, spell attacks and saves, grid
AoE templates, concentration, rituals. Phased exactly as the Implementation
Plan requires:

- **9a — slots and damage**: spell data (`spells.toml`), slot tables, slot
  spending, `CAST_SPELL` action, cantrips, spell attack rolls, save-for-half
  damage, single-target plus sphere/cube/line AoE templates, slot upcasting.
- **9b — control and concentration**: save-applied conditions with repeat
  saves (reusing R4 recovery machinery), concentration tracking/breaking,
  one concentration buff (bless).
- **9c — utility and rituals**: healing spells, bonus-action casting pool,
  cone templates (direction parameter), ritual casting (out-of-combat path).
- **9d — full four-class SRD list**: every SRD 5.2 wizard and cleric spell
  whose effect fits the implemented vocabulary gets full data; the rest are
  recorded as `deferred` rows with a reason; a coverage count lands in the
  R10 report.

**Exit criterion (impl plan):** a Wizard and a Cleric play by SRD spell
rules against the grid.

**Out of scope:** multiclassing, spellbooks (wizard "known" = their prepared
count; documented), spell material components, reaction-triggered spells
(shield, hellish rebuke — deferred, no reaction pool exists), spell scrolls,
counterspell/dispel magic interactions, area push/prone riders beyond what
R6 already built, enemy caster statblocks with spells.

## 2. Data model (`data/rules/dnd5e-srd-5.2/spells.toml`)

One row per spell; the loader validates strictly (R2 pattern). Vocabulary:

```toml
[[spell]]
spell_id = "fire_bolt"
name = "Fire Bolt"
level = 0                      # 0 = cantrip
classes = ["wizard"]           # class list membership
casting_time = "action"        # action | bonus_action | reaction | ritual_note
range_ft = 120                 # 5 = melee/touch squares; 0 = self
aoe = ""                       # "" | sphere(radius_ft) | cube(side_ft) | line(len_ft,width_ft)
concentration = false
ritual = false
effect = "spell_attack_damage" # closed vocabulary, see §3
damage_die_count = 1
damage_die_size = 10
damage_type = "fire"
scaling = "cantrip"            # cantrip | none | slot_level (+dice per level above base)
save_ability = ""              # for save effects: dex|con|wis|cha|str|int
save_success = ""              # none | half
condition = ""                 # condition applied on FAILED save (9b)
duration_rounds = 0            # >0 only for condition/concentration effects
status = "active"              # active | deferred
deferred_reason = ""           # required when status = "deferred"
```

`classes.toml` gains per-class spellcasting data:

```toml
[[class]]
class_id = "wizard"
...existing...
caster_type = "full"           # full | none
spellcasting_ability = "intelligence"
preparation = "known_list"     # known_list (wizard: prepared = known) | whole_list (cleric)
cantrips_known = [3,3,3,4,4,4,4,4,4,4,5,5,5,5,5,5,5,5,5,5]   # index = level-1
prepared_count = [0,2,3,4,4,4,4,5,5,5,6,6,6,6,7,7,7,8,8,8]   # SRD; +ability mod at runtime
```

The full-caster slot table (identical for wizard and cleric) lives in
`spells.toml`:

```toml
[[slot_table]]
caster_type = "full"
level = 1
slots = [2,0,0,0,0,0,0,0,0]    # slots of spell levels 1..9
```

(20 rows, levels 1-20, SRD 5.2 full-caster table.)

## 3. Effect vocabulary (closed set, engine dispatch)

```text
spell_attack_damage   attack roll vs AC, damage on hit (fire bolt, guiding bolt*)
save_damage           save or damage; success = half or none (sacred flame, fireball)
auto_damage           no roll; per-dart fixed damage (magic missile)
save_condition        save or condition; repeat saves via R4 recovery (hold person)
aoe_save_damage       AoE template + save per creature (thunderwave, fireball)
auto_condition        no save, condition (command is deferred; none in 9a-9c)
heal                  restore hit points (cure wounds, healing word)
buff                  concentration bonus to allies' rolls (bless)
utility               non-mechanical or out-of-combat only (detect magic)
```

(*guiding bolt's advantage-rider is deferred; it resolves as plain
spell_attack_damage in 9a — documented.)

Spells whose SRD effect does not fit any member ship as
`status = "deferred"` with a reason; the loader validates only identity
fields for deferred rows and excludes them from the castable registry.

## 4. Model

`Character` gains (domain methods only, CLAUDE.md §62):

```python
prepared_spells: frozenset[str] = frozenset()   # spell ids, cantrips included
spell_slots_used: tuple[int, ...] = (0,0,0,0,0,0,0,0,0)  # per level 1..9
concentrating_on: str | None = None             # spell id
```

- `prepare_spells(ids)` — validates count (prepared_count[level-1] + ability
  mod) and class membership; cantrips always allowed.
- `use_slot(level)`, `available_slots(level)`, `restore_all_slots()`.
- `start_concentration(spell_id)`, `end_concentration()` — casting a second
  concentration spell auto-ends the first (SRD), event recorded either way.
- Slots refill on a long rest (R5's `long_rest` extends). Arcane recovery
  (wizard) is deferred.

**Spell save DC** = 8 + spellcasting-ability modifier + proficiency bonus.
**Spell attack bonus** = spellcasting-ability modifier + proficiency bonus.
Both computed in a new `src/domain/rules/spells.py` from the character +
ClassData; no LLM involvement anywhere.

## 5. Resolution

`CAST_SPELL` joins `ActionType`; `SpellCastResolver` follows the R3
resolver pattern (`validate` → `resolve`, `validate_turn`, ActionEconomy,
EventCollector). Proposal: `SpellCastProposal(actor_id, spell_id,
slot_level, target_id, origin, direction)`.

Validation order (all deterministic): actor is a caster with the spell
prepared → slot available (cantrips skip) → casting time fits the economy
(action now; bonus_action in 9c) → range/LOS from the actor's square to the
target/origin square (R1 geometry) → AoE template squares computed
deterministically → per-creature resolution.

Per-creature resolution dispatches on `effect`:

- **spell_attack_damage**: `CheckResolver.attack_roll` with the spell
  attack bonus; crit doubles dice (R3 rule); reuse `AttackResolved` +
  `DamageApplied`.
- **save_damage / aoe_save_damage**: `CheckResolver.saving_throw` vs the
  spell DC per creature; failure = full damage, success per `save_success`;
  `SpellSaveResolved` + `DamageApplied`.
- **auto_damage**: no roll; darts hit the target(s) deterministically.
- **save_condition** (9b): failed save applies the condition via
  `CombatEngine.apply_condition`; R4 repeat-save machinery handles
  recovery; `duration_rounds` drives it.
- **heal** (9c): `apply_healing` + `HealingApplied` (exists).
- **buff** (9b): concentration-held typed effect; bless adds 1d4 to attack
  rolls and saving throws of named allies while concentration holds —
  attack.py and checks.py consult `active_spell_effects`.
- **utility** (9c): records `SpellCast` + a descriptive event only.

Upcasting: `scaling = "slot_level"` adds `damage_die_count` per slot level
above the spell's base level (fireball +1d6); cantrips never scale.

AoE templates (deterministic, on the Board):

- **sphere(radius_ft)**: every square whose center distance from the origin
  square is <= radius (5e diagonal rule) and in line of effect (walls
  block; no corner-peeking for templates — centers only, documented).
- **cube(side_ft)**: the side×side block of squares anchored at the origin
  corner chosen toward the target (origin parameter).
- **line(len_ft, width_ft)** (9a): len in the direction from origin to
  target, width squares perpendicular, symmetric around the ray.
- **cone** (9c): direction parameter (n/s/e/w), squares within range whose
  center lies within ±45° of the ray; ties included (documented).

Walls: squares without line of effect from the origin are excluded;
creatures in excluded squares are unaffected.

## 6. Events

```text
SpellCast(character_id, spell_id, slot_level, target_ids)
SlotSpent(character_id, level, remaining)
SpellSaveResolved(character_id, spell_id, ability, total, dc, success)
ConcentrationStarted(character_id, spell_id)
ConcentrationBroken(character_id, spell_id, reason)   # damage | new_spell | incapacitated
SpellEffectApplied(character_id, spell_id, kind)      # condition/buff/utility marker
```

`AttackResolved`/`DamageApplied`/`HealingApplied`/condition events are
reused verbatim.

## 7. Service + CLI

`GameService.submit_action` gains `cast_spell` (additive
`SubmitActionCommand` fields: `spell_id`, `slot_level`, `origin`,
`direction`); `_proposal_from` builds `SpellCastProposal`. A caster
creation path seeds `prepared_spells` (cantrips + a starter list from
`data/rules/dnd5e-srd-5.2/starting_spells.toml`, one row per class —
deterministic defaults); `GameService.prepare_spells` re-prepares after a
long rest. `GameService.cast_ritual` (9c) casts ritual spells without a
slot, out of combat only. The CLI passes the new fields through; the
character view gains `prepared_spells`, `slots`, `concentrating_on`.

## 8. Errors

Reused codes only: `invalid_action` (not a caster, spell not prepared, no
slot, wrong economy, ritual in combat), `invalid_target` (unknown/out of
range/no line of effect), `ValidationError` (domain: bad slot level,
unknown spell id at prepare time).

## 9. Testing

TDD; seeded. Slot tables pinned against classes.toml/spells.toml; DC and
attack-bonus math; cantrip vs slot spending; upcast scaling; save-half
arithmetic; AoE square sets on a hand-built board (sphere/cube/line/cone);
concentration broken by damage (DC = max(10, half damage)), by a new
concentration spell, by incapacitation; bless adds 1d4 to attacks/saves;
healing; ritual rejects in combat; persistence round-trip of the new
character fields; a Wizard+Cleric-vs-goblins grid scenario test as the
9d exit proof. No LLM anywhere.

## 10. Failure modes pinned

- Casting without a slot → `invalid_action`; nothing mutates.
- AoE never hits creatures behind walls (line-of-effect exclusion).
- Concentration save DC uses half damage taken, floor 10, max of the two.
- A second concentration spell ends the first, never both silently dropped.
- Deferred spells are uncastable (`invalid_action`), but load cleanly.
- Bless d4 applies to rolls, not to damage.
