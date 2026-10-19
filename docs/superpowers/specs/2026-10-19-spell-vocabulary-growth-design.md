# Spell Vocabulary Growth — design

Programme: Part IV Backlog Resumption, row 30 ("Activate deferred spells by
bucket — largest vocabulary gaps first").

Authorities: `docs/rules-coverage.md` (the not-in-vocabulary table), the R9
spell design (`docs/superpowers/specs/2026-10-16-rules-core-r9-spells-design.md`
§3 closed effect vocabulary, §5 resolution), the R10 conformance suite
(standing gate), and the parallel deviation-closures plan
(`docs/superpowers/plans/2026-10-19-deviation-closures.md` — its condition
riders on `aoe_save_damage` and `spell_attack_damage` are assumed to exist
when this plan executes; nothing here duplicates or contradicts them).

## 1. The deferred list, bucketed by resolver work

`spells.toml` carries 241 deferred rows in nine reason buckets. Each bucket
needs different machinery; the buckets below are ordered by
**spells-unlocked per unit of new machinery**, computed from the actual
list:

| Machinery | Deferred rows it touches | Spells it actually activates | Why fewer than the row count |
|---|---|---|---|
| Multi-target proposals | 59 (multi-target/sustained) | 5 | most of the 59 also need sustained effects, vision machinery, or ritual/out-of-combat flows |
| Duration-tracked numeric buffs | 84 (effect not in vocabulary) | 4 | most of the 84 need senses, resistance, one-shot triggers, or per-cast choices |
| Cylinder AoE template | 15 (cylinder) | 3 | most of the 15 are vision-blocking or sustained clouds |

Everything else stays deferred with its documented reason (§5).

## 2. Bucket 1 — multi-target casts (5 spells)

**Machinery:** `SpellCastProposal.target_ids: tuple[CharacterId, ...] = ()`
(additive; `target_id` keeps its meaning for single-target rows), and
`SpellData.targets_count: int = 1`. A row with `targets_count > 1` is a
multi-target cast: validation requires `len(target_ids) == targets_count`
(the engine's deterministic reading of "creatures of your choice" — the
proposing agent chooses; no implicit everyone-but-caster rule for targeted
spells), and each named target is validated independently (identity, range,
LOS) before the slot is spent.

**Activated spells:**

- `mass_healing_word`, `prayer_of_healing`, `mass_cure_wounds` — effect
  `heal`, `targets_count` 3/6/6 (SRD counts); each target healed
  independently through the existing `heal_and_wake` path.
- `scorching_ray` — effect `spell_attack_damage`, `targets_count` 3: one
  attack roll + damage per target, in proposal order (seeded stream order
  is pinned by test).
- `chain_lightning` — effect `save_damage`, `targets_count` 4 (the primary
  target plus three SRD secondary targets; the SRD 5.2 wording resolves
  them as four independent saves at the same DC — the jump/bounce
  geometry is not modeled and is documented as a deviation note in the
  coverage report).

**Loader validation:** `targets_count > 1` only on `heal`,
`spell_attack_damage`, and `save_damage` rows; `aoe` must be empty for
multi-target rows; `targets_count` must be empty (=1) for everything else.

**Events:** `SpellCast.target_ids` already carries the tuple — reused
verbatim; per-target `HealingApplied` / `AttackResolved` / 
`SpellSaveResolved` events are the existing per-creature events.

## 3. Bucket 2 — duration-tracked numeric buffs (4 spells)

**Machinery:** the `buff` effect generalizes beyond bless. `SpellData` gains
`buff_kind: str = ""` and `buff_value: int = 0`; the closed kinds are
`ac` (flat AC bonus), `speed` (flat speed bonus in feet), `speed_double`
(speed ×2). A buff is held as:

```python
@dataclass
class ActiveBuff:
    spell_id: str
    caster_id: CharacterId
    kind: str          # ac | speed | speed_double
    value: int         # 0 for speed_double
    rounds_remaining: int | None   # None only while concentration holds
```

stored on `Combat.buffs: dict[CharacterId, ActiveBuff]` (one buff per
character; a second buff cast on the same character replaces the first,
like concentration). `duration_rounds > 0` rows are non-concentration
buffs ticked down by the existing end-of-turn duration machinery (the
condition tick site in `domain/combat/engine.py`); `concentration = true`
rows ride the existing concentration lifecycle (break paths clear the
buff). Bless keeps its dedicated d4 path — it is not migrated.

**Consult sites (deterministic, domain-pure):**

- `domain/rules/spells.py` gains `spell_buff_bonus(combat, character_id,
  kind) -> int` and `spell_buff_speed_double(combat, character_id) -> bool`
  — the single lookup surface, mirroring `bless_d4_bonus`.
- AC: `effective_ac` gains an optional `buff_bonus: int = 0` parameter;
  the attack/spell-attack call sites pass the lookup.
- Speed: the movement-budget sites (`generic.py` Dash/normal budget,
  `engine.py` round start and the speed-zero interplay) add the flat
  bonus or double the base.

**Activated spells:** `longstrider` (+10 ft speed, 1 h → duration capped
in rounds like other buffs), `expeditious_retreat` (+30 ft speed,
concentration, bonus action), `shield_of_faith` (+2 AC, concentration),
`haste` (+2 AC and speed doubled, concentration — the extra-Attack rider
is a documented deviation; haste's detrimental-end round is deferred with
the spell active until concentration breaks, documented).

**Loader validation:** `buff` rows carry exactly one `buff_kind`
(`RulesetError` otherwise), `buff_value` ≥ 0 and 0 for `speed_double`,
`damage dice/bonus/type` empty, `duration_rounds > 0` or `concentration`.
`auto_condition` stays reserved (no SRD row needs it yet).

## 4. Bucket 3 — cylinder AoE template (3 spells)

**Machinery:** `cylinder(radius_ft)` joins the `templates.py` spec pattern
and `_ARGUMENT_COUNTS` (1 argument): every square within `radius_ft` of the
origin's column, in line of effect — a sphere's disc with no vertical
extension (the grid is 2D; SRD cylinder height is not represented, and
that is a documented deviation note). `_aoe_save_damage` dispatches it
unchanged.

**Activated spells:** `flame_strike` (cylinder 10 ft, dex save half +
fire damage), `ice_storm` (cylinder 20 ft, dex save, bludgeoning+cold —
modeled as the row's single `damage_type`; the split damage is a
documented simplification), `stinking_cloud` (cylinder 20 ft, con save,
poisoned condition rider — this consumes the deviation-closures Task 3
`aoe_save_damage` condition rider; no new resolver work).

**Still deferred among the 15:** `fog_cloud`, `darkness`, `daylight`,
`sleet_storm`, `spirit_guardians`, `cloudkill`, `aura_of_life`,
`insect_plague`, `sunbeam`, `antipathy_sympathy`, `earthquake`,
`holy_aura` — each needs vision-blocking, sustained round-over-round
movement, or bespoke semantics (§5).

## 5. What stays deferred, and why (one line each)

- **travel/planar (13), wall/barrier terrain (13), summoning (14),
  undead (2), transformation (14)** — genuinely new vocabulary (terrain
  creation, runtime creatures, planar state); not touched this row.
- **condition/forced-behavior (26 minus none activated)** — charm,
  suggestion, command, sleep's HP-pool, phantasmal killer, dominate:
  each needs per-spell semantics or actor-control machinery; the
  condition registry does not carry them.
- **sustained effects** (flaming_sphere, cloudkill, spirit_guardians,
  insect_plague, sunbeam, incendiary_cloud, delayed_blast_fireball,
  vampiric_touch, contagion, eyebite) — round-over-round repositioning
  or re-resolution is its own machinery item.
- **vision/senses** (invisibility, greater_invisibility, darkvision,
  see_invisibility, true_seeing, blur's miss-chance, mirror_image,
  misty_step, blink, gaseous_form) — perception/vision machinery.
- **resistance/immunity buffs** (stoneskin, protection_from_energy,
  protection_from_evil_and_good, mind_blank, freedom_of_movement,
  death_ward, heroes_feast) — a damage/condition-modifier layer that
  does not exist.
- **per-cast choices** (enhance_ability's ability pick, guidance's
  check pick, bless-style multi-ally buffs beyond the MVP's one ally),
  **max-HP/HP-pool changes** (aid, false_life's temp HP), **AC formula
  overrides** (mage_armor), **reaction casts** (shield), **flat
  no-dice heals** (heal, mass_heal, power_word_heal, regenerate),
  **out-of-combat/ritual-only utility** — each is a small, separate
  vocabulary decision, not part of this row's buckets.

## 6. Errors / Testing

No new error codes: rejections reuse `invalid_action` / `invalid_target`
with new reason strings; loader violations raise `RulesetError`. Every
bucket is covered by focused unit tests (`tests/domain/test_spell_cast.py`,
`test_spells.py`, `test_templates.py`, `test_combat.py`), loader tests
(`tests/infrastructure/rules/test_ruleset_loader.py`), and conformance
cases (`tests/conformance/test_spell_conformance.py`). The coverage
report's not-in-vocabulary counts shrink in lockstep with the register
(`tests/docs/test_rules_coverage.py` + regenerated `docs/rules-coverage.md`,
final task). Seeded determinism throughout: multi-attack/multi-save rolls
consume the dice stream in proposal/roster order, pinned by tests.
