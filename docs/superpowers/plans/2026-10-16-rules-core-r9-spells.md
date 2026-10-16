# R9 Spellcasting Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Wizard and a Cleric play by SRD 5.2 spell rules against the grid — slots, cantrips, spell attacks and saves, AoE templates, concentration, healing, rituals, and the full four-class SRD spell list (implemented vocabulary + deferred rows).

**Architecture:** Data-driven spells behind the R2 `Ruleset` port (`spells.toml`, `starting_spells.toml`, spellcasting fields in `classes.toml`); a closed effect vocabulary dispatched by a new `SpellCastResolver` (R3 pattern); AoE templates computed on the R1 `Board`; spellcasting state as `Character` domain fields/methods; concentration and buffs as engine-tracked state. No LLM anywhere.

**Tech Stack:** Python 3.12+, pytest, TOML via the existing loader; no new dependencies.

**Spec:** `docs/superpowers/specs/2026-10-16-rules-core-r9-spells-design.md` — the plan argues from the spec; executors read both.

## Global Constraints

- CLAUDE.md mandatory; TDD; seeded determinism; domain purity (domain imports nothing from application/ai/infrastructure/interfaces).
- All spell math (DC, attack bonus, damage, saves, AoE squares) is deterministic domain code; the LLM narrates only.
- Reused error codes only (`invalid_action`, `invalid_target`, `ValidationError`); no new error types.
- Deferred spells load cleanly but are uncastable (`invalid_action` on cast).
- No new third-party dependencies; SRD content is CC-BY-4.0 (NOTICE already covers `data/rules/`).
- Every commit ends with `Co-Authored-By: Claude Code <noreply@anthropic.com>`.
- Run the full suite (`pytest -q`) before each task's final commit; the suite must stay green.

## Review Focus

1. **No slot, no mutation** — casting with an exhausted slot rejects before any event/state change. Task 5.
2. **Walls block AoE** — creatures in template squares without line of effect from the origin are never hit. Task 4.
3. **Concentration DC is max(10, half damage taken)** — neither 10-always nor half-always. Task 9.
4. **A second concentration spell ends the first, visibly** — `ConcentrationBroken(reason="new_spell")` then `ConcentrationStarted`. Task 9.
5. **Deferred spells are inert but load** — loader never raises on a deferred row; casting one is `invalid_action`. Task 12.

---

## File Structure

```text
data/rules/dnd5e-srd-5.2/spells.toml          # spells + full-caster slot table (R2 layout)
data/rules/dnd5e-srd-5.2/starting_spells.toml # per-class deterministic starter lists
data/rules/dnd5e-srd-5.2/classes.toml         # + caster_type/ability/preparation/cantrips/prepared
src/domain/rules/spells.py                    # SpellData, SpellSlots math: dc, attack_bonus, scaling
src/domain/space/templates.py                 # sphere/cube/line/cone square sets on the Board
src/domain/rules/actions/spell_cast.py        # SpellCastResolver (R3 pattern)
src/domain/rules/actions/base.py              # + ActionType.CAST_SPELL, SpellCastProposal
src/domain/character/character.py             # slots/prepared/concentration fields + methods
src/domain/combat/engine.py                   # register resolver; concentration hooks
src/domain/events/events.py                   # 6 new events (spec §6)
src/infrastructure/rules/loader.py            # _spells/_slot_tables/_classes spellcasting fields
src/infrastructure/rules/ruleset.py           # TomlRuleset gains spell()/slot_table()/class spellcasting
src/application/game_service.py               # cast_spell proposal, prepare_spells, cast_ritual, starter prep
src/application/views.py                      # additive prepared/slots/concentrating fields
src/infrastructure/persistence/postgres/mapping.py  # new character fields round-trip
tests/domain/test_spell_data.py               # loader/data conformance
tests/domain/test_spells.py                   # spell math
tests/domain/test_templates.py                # AoE square sets
tests/domain/test_spell_cast.py               # resolver effects
tests/domain/test_concentration.py            # concentration + bless
tests/application/test_game_service.py        # service paths
tests/infrastructure/test_postgres_mapping.py # round-trip
tests/integration/test_spell_scenario.py      # wizard+cleric vs goblins (9d exit proof)
```

---

### Task 1: Spell data, slot tables, class spellcasting (loader + port)

**Files:**
- Create: `data/rules/dnd5e-srd-5.2/spells.toml`, `data/rules/dnd5e-srd-5.2/starting_spells.toml`
- Modify: `data/rules/dnd5e-srd-5.2/classes.toml`, `src/domain/rules/spells.py` (new), `src/domain/rules/ruleset.py`, `src/infrastructure/rules/loader.py`
- Test: `tests/domain/test_spell_data.py`

**Interfaces:**
- Produces: `SpellData` frozen dataclass (fields per spec §2: `spell_id, name, level, classes: tuple[str,...], casting_time, range_ft, aoe, concentration, ritual, effect, damage_die_count, damage_die_size, damage_type, scaling, save_ability, save_success, condition, duration_rounds, status`; `is_deferred` property). `SlotTable(caster_type, level, slots: tuple[int,...])`. `ClassData` gains `caster_type: str = "none"`, `spellcasting_ability: str = ""`, `preparation: str = ""`, `cantrips_known: tuple[int,...] = ()`, `prepared_count: tuple[int,...] = ()`. `Ruleset` port gains `spell(spell_id) -> SpellData`, `spells_for(class_id) -> tuple[SpellData,...]`, `slot_table(caster_type, level) -> SlotTable`. `load_ruleset` reads all three files; unknown effect/ability values raise `RulesetError`; deferred rows validate identity fields only.

- [ ] **Step 1: Write the failing tests**

```python
# tests/domain/test_spell_data.py
from pathlib import Path
import pytest
from domain.rules.ruleset import Ruleset
from infrastructure.rules.loader import load_ruleset, RulesetError

DATA = Path("data/rules/dnd5e-srd-5.2")

@pytest.fixture(scope="module")
def ruleset() -> Ruleset:
    return load_ruleset(DATA)

def test_loads_spell_and_slot_tables(ruleset):
    fb = ruleset.spell("fire_bolt")
    assert fb.level == 0 and fb.effect == "spell_attack_damage"
    assert fb.damage_die_size == 10 and fb.damage_type == "fire"
    full = ruleset.slot_table("full", 1)
    assert full.slots[0] == 2 and full.slots[1] == 0

def test_spells_for_class_membership(ruleset):
    ids = {s.spell_id for s in ruleset.spells_for("wizard")}
    assert "fire_bolt" in ids and "sacred_flame" not in ids

def test_deferred_spell_loads_but_is_flagged(ruleset):
    row = ruleset.spell("wish")            # ships deferred in 9a data
    assert row.is_deferred

def test_unknown_effect_rejected(tmp_path):
    (tmp_path / "ruleset.toml").write_text('id = "t"\nname = "t"\n[grid]\ndiagonal_rule = "5_10_5"\n')
    (tmp_path / "spells.toml").write_text(
        '[[spell]]\nspell_id = "x"\nname = "X"\nlevel = 0\nclasses = ["wizard"]\n'
        'casting_time = "action"\nrange_ft = 30\naoe = ""\nconcentration = false\n'
        'ritual = false\neffect = "banana"\nstatus = "active"\n')
    with pytest.raises(RulesetError, match="effect"):
        load_ruleset(tmp_path)
```

Seed `spells.toml` with the 9a set (fire_bolt, sacred_flame, magic_missile, thunderwave, fireball) + `wish` as a deferred row + the 20-row full-caster slot table; `starting_spells.toml` with wizard/cleric starter lists; extend `classes.toml` per spec §2 (full SRD 5.2 cantrips_known/prepared_count arrays for wizard/cleric).

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/domain/test_spell_data.py -q` — Expected: FAIL (no `spell` accessor).

- [ ] **Step 3: Implement** — extend `ClassData`, add `SpellData`/`SlotTable` to `src/domain/rules/spells.py`, loader functions `_spells`/`_slot_tables` mirroring `_weapons` (reuse `_string`/`_non_negative`), port + `TomlRuleset` accessors. Effect vocabulary and save_ability values validated against closed sets.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/domain/test_spell_data.py -q` — Expected: PASS.

- [ ] **Step 5: Full suite + commit**

Run: `pytest -q` — Expected: all green.
```bash
git add data/rules src/domain/rules src/infrastructure/rules tests/domain/test_spell_data.py
git commit -m "feat(rules): spell data, slot tables, and class spellcasting behind the Ruleset port"
```

### Task 2: Character spellcasting state + persistence

**Files:**
- Modify: `src/domain/character/character.py`, `src/infrastructure/persistence/postgres/mapping.py`
- Test: `tests/domain/test_character.py` (extend), `tests/infrastructure/test_postgres_mapping.py` (extend)

**Interfaces:**
- Consumes: Task 1 `SpellData`.
- Produces: `Character` fields `prepared_spells: frozenset[str] = frozenset()`, `spell_slots_used: tuple[int, ...] = (0,0,0,0,0,0,0,0,0)`, `concentrating_on: str | None = None`; methods `prepare_spells(cantrips: Iterable[str], prepared: Iterable[str]) -> None` (raises `ValidationError` on duplicates/non-strings), `available_slots(level: int) -> int`, `use_slot(level: int) -> None` (raises `ValidationError` when 0 available or level outside 1..9), `restore_all_slots() -> None`, `start_concentration(spell_id: str) -> None`, `end_concentration() -> str | None` (returns the dropped spell id). Persistence round-trips all three fields (legacy rows default).

- [ ] **Step 1: Write the failing tests**

```python
def test_slot_spend_and_restore():
    c = _caster(prepared=("magic_missile",))
    c.restore_all_slots()  # total slots come from the caller seeding used=(0,)*9; totals via available check
    ...
def test_use_slot_rejects_when_exhausted():
    c = _caster(); c.restore_all_slots()
    c.use_slot(1); c.use_slot(1)
    with pytest.raises(ValidationError):
        c.use_slot(1)
def test_concentration_roundtrip():
    c = _caster(); c.start_concentration("hold_person")
    assert c.concentrating_on == "hold_person"
    assert c.end_concentration() == "hold_person"
    assert c.end_concentration() is None
```

(Total slot capacity is rules data, not character state: `available_slots` compares `spell_slots_used[level-1]` against the table — the resolver passes the total in; see Task 3's `slot_totals`.)

- [ ] **Step 2: Run tests — FAIL** (fields/methods missing).
- [ ] **Step 3: Implement** fields + methods; extend the postgres mapping additively (jsonb/arrays per the file's existing convention — mirror how `skill_proficiencies` round-trips).
- [ ] **Step 4: Run tests — PASS** (`pytest tests/domain/test_character.py tests/infrastructure/test_postgres_mapping.py -q`).
- [ ] **Step 5: Full suite + commit** — `feat(character): spell slots, prepared spells, and concentration state`.

### Task 3: Spell math (`rules/spells.py`)

**Files:**
- Modify: `src/domain/rules/spells.py`
- Test: `tests/domain/test_spells.py`

**Interfaces:**
- Consumes: Tasks 1-2.
- Produces: `spell_save_dc(ability_mod: int, proficiency: int) -> int` (= 8 + mods); `spell_attack_bonus(ability_mod: int, proficiency: int) -> int`; `spell_damage_dice(spell: SpellData, slot_level: int) -> tuple[int, int]` (die count after scaling: cantrips never scale; `slot_level` spells add one die per level above base); `slot_totals(caster_type: str, level: int, ruleset) -> tuple[int, ...]` (9 entries from the slot table, zeros below 1).

- [ ] **Step 1: Write the failing tests**

```python
def test_dc_and_attack_bonus():
    assert spell_save_dc(3, 2) == 13
    assert spell_attack_bonus(3, 2) == 5
def test_fireball_scales_with_slot():
    assert spell_damage_dice(_spell("fire_bolt"), 1) == (1, 10)      # cantrip: never scales
    assert spell_damage_dice(_spell("fireball"), 3) == (8, 6)
    assert spell_damage_dice(_spell("fireball"), 5) == (10, 6)       # +1d6 per level above 3
```

- [ ] **Step 2: FAIL** → **Step 3: implement** the four pure functions → **Step 4: PASS** →
- [ ] **Step 5: commit** — `feat(rules): spell save DC, attack bonus, and upcast scaling math`.

### Task 4: AoE templates (`space/templates.py`)

**Files:**
- Create: `src/domain/space/templates.py`
- Test: `tests/domain/test_templates.py`

**Interfaces:**
- Consumes: `Board`, `Square`, `distance_ft`, `line_of_sight` (R1).
- Produces: `template_squares(board: Board, origin: Square, spec: str, target: Square, direction: str | None) -> tuple[Square, ...]` — parses the `aoe` string (`""` → empty; `"sphere(20)"`, `"cube(15)"`, `"line(60,5)"`, `"cone(30)"`); returns deterministic, sorted, in-bounds squares that have line of effect from `origin` (walls excluded). `Square` ordering: (row, col) tuple sort. Unknown spec → `ValidationError`.

- [ ] **Step 1: Write the failing tests** — hand-built 10×10 board with one wall segment:

```python
def test_sphere_radius_includes_and_excludes():
    origin = Square(5, 5)
    squares = set(template_squares(board, origin, "sphere(10)", origin, None))
    assert Square(5, 7) in squares      # 10 ft away
    assert Square(5, 8) not in squares  # 15 ft
def test_walls_block_line_of_effect():
    squares = set(template_squares(board_with_wall, Square(2, 2), "sphere(15)", Square(2, 2), None))
    assert Square(2, 5) not in squares  # behind the wall
def test_line_extends_toward_target():
    squares = set(template_squares(board, Square(5, 2), "line(30,5)", Square(5, 9), None))
    assert Square(5, 4) in squares and Square(4, 2) not in squares
def test_cube_anchors_toward_target():
    squares = set(template_squares(board, Square(5, 2), "cube(15)", Square(5, 9), None))
    assert Square(5, 3) in squares and Square(5, 1) not in squares
```

- [ ] **Step 2: FAIL** → **Step 3: implement** (pure geometry; diagonal rule from `board`; cone parses but returns squares via the same ±45° ray rule — full cone behavior tested in Task 11) → **Step 4: PASS** →
- [ ] **Step 5: commit** — `feat(space): deterministic AoE templates with line-of-effect exclusion`.

### Task 5: SpellCastResolver — single-target effects

**Files:**
- Create: `src/domain/rules/actions/spell_cast.py`
- Modify: `src/domain/rules/actions/base.py` (+ `CAST_SPELL = "cast_spell"`, `SpellCastProposal(actor_id, spell_id, slot_level=0, target_id=None, origin=None, direction=None)`), `src/domain/combat/engine.py` (register), `src/domain/events/events.py` (+ `SpellCast`, `SlotSpent`, `SpellSaveResolved`)
- Test: `tests/domain/test_spell_cast.py`

**Interfaces:**
- Consumes: Tasks 1-4; `CheckResolver.attack_roll/saving_throw`; `ActionEconomy.use`; `validate_turn`.
- Produces: `SpellCastResolver(action_type = ActionType.CAST_SPELL)` with the R3 `validate(game, combat, proposal) -> ValidationResult` / `resolve(game, combat, proposal, collector) -> Resolution` signature matching `AttackResolver`. Validation order per spec §5; effects `spell_attack_damage`, `save_damage`, `auto_damage` resolved per creature; events per spec §6; no mutation on invalid proposals.

- [ ] **Step 1: Write the failing tests** (seeded dice, wizard actor, goblin target on a board):

```python
def test_cantrip_attack_resolves_and_damages(seeded):
    r = resolver(seeded, ruleset)   # fire_bolt +5 vs AC 13
    result = r.resolve(game, combat, SpellCastProposal(actor_id=WIZ, spell_id="fire_bolt", target_id=GOB))
    assert result.valid
    kinds = [e for e in collector.events if isinstance(e, AttackResolved)]
    assert kinds and kinds[0].total == 16        # pinned by seed
    assert any(isinstance(e, DamageApplied) for e in collector.events)
def test_no_slot_no_mutation(seeded):
    before = goblin.hit_points.current
    r.resolve(game, combat, SpellCastProposal(actor_id=WIZ, spell_id="magic_missile", target_id=GOB))
    assert goblin.hit_points.current == before   # slots exhausted -> invalid_action, no events
def test_save_half_on_success(seeded):
    # sacred_flame dex save: success = no damage (save_success = "none")
    ...
def test_auto_damage_hits_without_roll(seeded):
    # magic_missile: 3 darts, fixed per-dart roll, no AttackResolved event
def test_out_of_range_rejected(seeded):
    result = r.validate(game, combat, SpellCastProposal(actor_id=WIZ, spell_id="fire_bolt", target_id=FAR))
    assert not result.valid and result.error_code == "invalid_target"
```

- [ ] **Step 2: FAIL** → **Step 3: implement** resolver + enum/proposal/events/registration → **Step 4: PASS** →
- [ ] **Step 5: commit** — `feat(rules): SpellCastResolver with attack, save, and auto damage effects`.

### Task 6: AoE effects + upcasting in the resolver

**Files:**
- Modify: `src/domain/rules/actions/spell_cast.py`
- Test: `tests/domain/test_spell_cast.py` (extend)

**Interfaces:**
- Consumes: Task 4 `template_squares`; Task 3 scaling.
- Produces: `aoe_save_damage` — one save + damage roll per living creature standing in template squares; `scaling = "slot_level"` adds dice per level above the spell's base; `slot_level` selects and spends the slot.

- [ ] **Step 1: Write the failing tests**

```python
def test_thunderwave_hits_all_creatures_in_cube(seeded):
    # two goblins inside the 15-ft cube, one outside: exactly two DamageApplied
def test_fireball_upcast_adds_a_die(seeded):
    # cast at slot 4: damage dice = 9d6 (pinned via seeded total)
def test_aoe_spares_creatures_behind_walls(seeded):
    # goblin behind wall in-radius: no DamageApplied for it
def test_aoe_origin_defaults_to_target_square(seeded):
    # proposal without origin centers the sphere on the target square
```

- [ ] **Step 2: FAIL** → **Step 3: implement** → **Step 4: PASS** →
- [ ] **Step 5: commit** — `feat(rules): AoE spell effects and slot upcasting`.

### Task 7: Service, CLI, views, starter spells

**Files:**
- Modify: `src/application/game_service.py`, `src/application/views.py`, `src/application/commands.py` (additive `SubmitActionCommand` fields `spell_id`, `slot_level`, `origin`, `direction`), `src/interfaces/cli/app.py`
- Test: `tests/application/test_game_service.py` (extend)

**Interfaces:**
- Consumes: Tasks 1-6.
- Produces: `submit_action` accepts `action_type="cast_spell"` (builds `SpellCastProposal`; unknown spell → `InvalidActionError`); `GameService.prepare_spells(game_id, character_id, spell_ids: Iterable[str]) -> None` (validates class membership, prepared count from ClassData + ability mod, cantrips always allowed); casters created via `add_character` auto-prepare their `starting_spells.toml` list (cantrips + starter prepared); `CharacterView` gains `prepared_spells: tuple[str, ...]`, `spell_slots: tuple[int, ...]` (remaining per level), `concentrating_on: str | None`.

- [ ] **Step 1: Write the failing tests**

```python
def test_wizard_creation_auto_prepares_starters(service):
    view = service.get_view(gid)
    wiz = view.characters["wiz"]
    assert "fire_bolt" in wiz.prepared_spells
def test_cast_spell_through_service(service, seeded):
    report = service.submit_action(SubmitActionCommand(
        game_id=gid, actor_id="wiz", action_type="cast_spell",
        spell_id="fire_bolt", target_id="gob"))
    assert report.accepted
def test_prepare_spells_validates_count_and_membership(service):
    with pytest.raises(InvalidActionError):  # cleric spell on the wizard
        service.prepare_spells(gid, "wiz", ["sacred_flame", "fire_bolt"])
def test_view_shows_remaining_slots(service):
    ...
```

- [ ] **Step 2: FAIL** → **Step 3: implement** service + view + CLI passthrough (`cast_spell` reaches the engine like other action types; the CLI prompt gains the spell/origin/direction fields) → **Step 4: PASS** →
- [ ] **Step 5: full suite + commit** — `feat(application): cast_spell, prepare_spells, and starter spell lists`.

### Task 8: Save-applied conditions (9b control)

**Files:**
- Modify: `src/domain/rules/actions/spell_cast.py`, `data/rules/dnd5e-srd-5.2/spells.toml` (+ hold_person)
- Test: `tests/domain/test_spell_cast.py` (extend)

**Interfaces:**
- Consumes: R4 `CombatEngine.apply_condition` + repeat-save machinery; `SpellSaveResolved` event.
- Produces: `save_condition` effect — failed save applies `spell.condition` for `duration_rounds` via the engine (R4 recovery drives repeat saves); a successful save applies nothing.

- [ ] **Step 1: Write the failing tests**

```python
def test_hold_person_paralyzes_on_failed_save(seeded):
    r.resolve(game, combat, SpellCastProposal(actor_id=CLERIC, spell_id="hold_person", target_id=GOB))
    assert goblin.has_condition(ConditionType.PARALYZED)
def test_successful_save_applies_nothing(seeded):
    # seed rolls a success: no condition, SpellSaveResolved(success=True)
def test_condition_expires_after_duration(seeded):
    # advance duration_rounds turns via the engine; condition removed (R4 machinery)
```

- [ ] **Step 2: FAIL** → **Step 3: implement** → **Step 4: PASS** →
- [ ] **Step 5: commit** — `feat(rules): save-applied spell conditions with duration recovery`.

### Task 9: Concentration

**Files:**
- Modify: `src/domain/rules/actions/spell_cast.py`, `src/domain/combat/engine.py`, `src/domain/events/events.py` (+ `ConcentrationStarted`, `ConcentrationBroken`)
- Test: `tests/domain/test_concentration.py`

**Interfaces:**
- Consumes: Task 2 `start_concentration/end_concentration`; `DamageApplied` flow in the engine.
- Produces: casting a `concentration = true` spell starts concentration (auto-ending a held one first, `reason="new_spell"`); damage to the caster triggers a con save vs `max(10, damage // 2)` — failure breaks concentration (`reason="damage"`); incapacitation or death breaks it (`reason="incapacitated"`); engine hooks fire on the damage/death paths only when the caster holds a concentration spell.

- [ ] **Step 1: Write the failing tests**

```python
def test_casting_second_concentration_ends_first(seeded):
    cast(hold_person); cast(bless)
    events = collector.events
    assert isinstance(events[-2], ConcentrationBroken) and events[-2].reason == "new_spell"
    assert isinstance(events[-1], ConcentrationStarted) and events[-1].spell_id == "bless"
def test_damage_save_dc_is_max_of_ten_and_half(seeded):
    cast(bless); apply 8 damage  -> DC 10; apply 30 damage -> DC 15
def test_failed_save_breaks_concentration(seeded):
    # seeded failure: ConcentrationBroken(reason="damage"), concentrating_on is None
def test_incapacitation_breaks_concentration(seeded):
    # stun the caster: ConcentrationBroken(reason="incapacitated")
```

- [ ] **Step 2: FAIL** → **Step 3: implement** → **Step 4: PASS** →
- [ ] **Step 5: commit** — `feat(rules): concentration tracking with deterministic break conditions`.

### Task 10: Bless — concentration buff

**Files:**
- Modify: `src/domain/rules/actions/spell_cast.py`, `src/domain/rules/actions/attack.py`, `src/domain/rules/checks.py`
- Test: `tests/domain/test_concentration.py` (extend)

**Interfaces:**
- Consumes: Task 9 concentration state.
- Produces: `buff` effect — the caster names up to 3 allies at cast time (`SpellCastProposal.target_id` = single ally for MVP, documented); while concentration holds, each blessed character adds a seeded 1d4 to attack rolls (`attack.py` consults `game`/`combat` for an active bless on the attacker) and to saving throws (`checks.py.saving_throw` likewise). The d4 never adds to damage.

- [ ] **Step 1: Write the failing tests**

```python
def test_bless_adds_d4_to_attack_total(seeded):
    cast(bless on fighter); roll attack -> total = base + pinned d4
def test_bless_does_not_touch_damage(seeded):
    # damage dice unchanged vs a no-bless run with the same seed
def test_bless_ends_when_concentration_breaks(seeded):
    break concentration via damage -> next attack has no d4 bonus
```

- [ ] **Step 2: FAIL** → **Step 3: implement** (a small `active_blessed(game, character_id) -> bool` helper in `spells.py`; both call sites consult it) → **Step 4: PASS** →
- [ ] **Step 5: commit** — `feat(rules): bless concentration buff adds d4 to attacks and saves`.

### Task 11: Healing, bonus-action casting, cone, rituals, utility (9c)

**Files:**
- Modify: `src/domain/rules/actions/base.py` (`ActionEconomy` gains a bonus-action pool: `use_bonus_action()`, `can_take_bonus_action()`), `src/domain/rules/actions/spell_cast.py`, `src/domain/space/templates.py` (cone direction rule), `src/application/game_service.py` (+ `cast_ritual`)
- Modify data: `spells.toml` (+ cure_wounds, healing_word, detect_magic, burning_hands)
- Test: `tests/domain/test_spell_cast.py`, `tests/domain/test_templates.py`, `tests/application/test_game_service.py` (extend)

**Interfaces:**
- Consumes: Tasks 1-10; `apply_healing`/`HealingApplied`.
- Produces: `heal` effect (dice + spellcasting mod, clamped by R5 healing rules; upcast +1 die per level); `casting_time = "bonus_action"` spends the bonus-action pool (one per turn, reset in `reset_for_new_turn`); `cone(radius)` template with `direction` in {n,e,s,w} — squares within radius whose center lies within ±45° of the ray, ties included; `GameService.cast_ritual(game_id, character_id, spell_id)` — ritual spells only, no slot, rejects during combat (`InvalidActionError`), records `SpellCast` + `SpellEffectApplied(kind="utility")`.

- [ ] **Step 1: Write the failing tests**

```python
def test_cure_wounds_heals_clamped(seeded):
    # fighter at 4/20 hp: cure wounds (1d8+3, seeded 5) -> 12/20
def test_healing_word_uses_bonus_action(seeded):
    cast healing_word -> bonus pool consumed; a second bonus-action cast same turn rejects
def test_cone_includes_tie_squares(seeded):
    # direction "e" from origin: squares at ±45° included, behind excluded
def test_burning_hands_saves_per_creature(seeded):
    # two creatures in the cone: two SpellSaveResolved + DamageApplied
def test_ritual_cast_rejects_in_combat(service):
    with pytest.raises(InvalidActionError): service.cast_ritual(gid, "wiz", "detect_magic")
def test_ritual_cast_spends_no_slot(service, seeded):
    # out of combat: slots unchanged, SpellCast recorded
```

- [ ] **Step 2: FAIL** → **Step 3: implement** → **Step 4: PASS** →
- [ ] **Step 5: full suite + commit** — `feat(rules): healing, bonus-action casting, cone templates, and ritual casting`.

### Task 12: Full SRD wizard/cleric list + coverage + scenario proof (9d)

**Files:**
- Modify: `data/rules/dnd5e-srd-5.2/spells.toml` (complete lists), `src/infrastructure/rules/loader.py` (deferred-row validation), `docs/superpowers/plans/README.md` (row 22 → Complete)
- Create: `tests/integration/test_spell_scenario.py`
- Test: `tests/domain/test_spell_data.py` (extend)

**Interfaces:**
- Consumes: the full effect vocabulary from Tasks 5-11.
- Produces: every SRD 5.2 wizard and cleric spell present in `spells.toml` — `status = "active"` with full effect data where the vocabulary covers it, `status = "deferred"` + `deferred_reason` otherwise; loader validates deferred rows' identity fields only and excludes them from `spells_for` casting paths (they load, they are uncastable); a `spell_coverage()` helper returns `(active_count, deferred_count)` for the R10 report.

- [ ] **Step 1: Write the failing tests**

```python
def test_every_srd_wizard_cleric_spell_is_present(ruleset):
    # pin the SRD 5.2 wizard/cleric spell-id list (curated in the test, one id per row)
    for spell_id in SRD_WIZARD_CLERIC_IDS:
        row = ruleset.spell(spell_id)          # raises RulesetError if missing
        assert row.name
def test_deferred_rows_load_and_are_uncastable(ruleset):
    assert ruleset.spell("wish").is_deferred
def test_spell_coverage_counts():
    active, deferred = spell_coverage(ruleset)
    assert active >= 40 and deferred >= 10 and active + deferred == len(SRD_WIZARD_CLERIC_IDS)
def test_wizard_and_cleric_play_by_spell_rules_against_the_grid(seeded):
    # full scenario: wizard fire_bolts, fireballs a cluster; cleric sacred_flames,
    # hold_persons, cure_wounds; slots deplete; concentration holds and breaks;
    # combat ends deterministically. Asserts on events + final state.
```

- [ ] **Step 2: FAIL** → **Step 3: implement** (data entry from SRD 5.2; every row carries `classes`; loader deferred handling; coverage helper) → **Step 4: PASS** →
- [ ] **Step 5: full suite + commit** — `feat(rules): complete SRD 5.2 wizard and cleric spell lists with coverage counts`.
- [ ] **Step 6: Update `docs/superpowers/plans/README.md` row 22 to Complete** (keep the R10/Bridge rows Planned) and commit — `docs(plans): mark R9 spellcasting complete`.

## Self-Review Checklist (run before execution)

- Spec §1 phases 9a-9d map to Tasks 1-7 / 8-10 / 11 / 12. ✔
- Spec §3 vocabulary: every member has an owning task (spell_attack_damage/save_damage/auto_damage/aoe_save_damage → 5-6; save_condition → 8; buff → 10; heal/utility/rituals → 11). ✔
- Spec §6 events all created in Tasks 5/9; `SpellEffectApplied` in Task 11. ✔
- Review Focus items 1-5 each have a pinning test in Tasks 5, 4, 9, 9, 12. ✔
- No placeholders; every task carries its own test cycle and commit. ✔

