# tests/conformance/test_spell_conformance.py
"""R9 spell conformance: the spell system plays by the SRD 5.2 tables.

Every case is a rulebook play through the public entry points (the spell
math, SpellCastResolver, CombatEngine) with seeded dice; golden values are
transcribed from SRD 5.2 (CC-BY-4.0) — never echoed from the implementation.
The documented deviations of R9 are pinned here (R10 spec §3), each with a
comment naming it.
"""

from __future__ import annotations

import pytest

from conformance._helpers import (
    fighter as _fighter,
)
from conformance._helpers import (
    game as _game,
)
from conformance._helpers import (
    goblin as _goblin,
)
from conformance._helpers import (
    last as _last,
)
from conformance._helpers import (
    load_srd_ruleset,
)
from conformance._helpers import (
    scene as _scene,
)
from conformance._helpers import (
    seed_after as _seed_after,
)
from conformance._helpers import (
    seed_with_rolls as _seed_with_rolls,
)
from conformance._helpers import (
    types as _types,
)
from domain.rules.conditions import ActiveCondition, ConditionType, find
from domain.character.abilities import AbilityScores, AbilityType
from domain.character.character import Character, CharacterClass, CharacterType
from domain.character.vitals import HitPoints
from domain.character.weapon import Weapon
from domain.combat.damage import apply_damage_and_drop
from domain.combat.death import confirm_death
from domain.combat.engine import CombatEngine
from domain.combat.state import (
    Combat,
    ReactionSpellTrigger,
    SuspendedSpellCast,
    SuspendedWeaponAttack,
)
from domain.common.ids import CharacterId
from domain.events.collector import EventCollector
from domain.rules.actions import (
    AttackProposal,
    MoveProposal,
    ReactionSpellProposal,
    SpellCastProposal,
    build_reaction_proposal,
)
from domain.rules.dice import DiceRoller
from domain.rules.effects import active_effects, modifiers_for
from domain.rules.mobility import effective_speed_ft, movement_modes
from domain.rules.spells import (
    spell_attack_bonus,
    spell_damage_dice,
    spell_save_dc,
)
from domain.space.board import Board, CoverLevel, Spawns
from domain.space.square import Square
from infrastructure.rules.loader import spell_coverage

# SRD 5.2, ch. 3 "Full caster" spell-slot table (wizard and cleric share it):
# slots of spell levels 1..9 per class level 1..20, transcribed as literals.
SRD_FULL_CASTER_SLOTS: dict[int, tuple[int, ...]] = {
    1: (2, 0, 0, 0, 0, 0, 0, 0, 0),
    2: (3, 0, 0, 0, 0, 0, 0, 0, 0),
    3: (4, 2, 0, 0, 0, 0, 0, 0, 0),
    4: (4, 3, 0, 0, 0, 0, 0, 0, 0),
    5: (4, 3, 2, 0, 0, 0, 0, 0, 0),
    6: (4, 3, 3, 0, 0, 0, 0, 0, 0),
    7: (4, 3, 3, 1, 0, 0, 0, 0, 0),
    8: (4, 3, 3, 2, 0, 0, 0, 0, 0),
    9: (4, 3, 3, 3, 1, 0, 0, 0, 0),
    10: (4, 3, 3, 3, 2, 0, 0, 0, 0),
    11: (4, 3, 3, 3, 2, 1, 0, 0, 0),
    12: (4, 3, 3, 3, 2, 1, 0, 0, 0),
    13: (4, 3, 3, 3, 2, 1, 1, 0, 0),
    14: (4, 3, 3, 3, 2, 1, 1, 0, 0),
    15: (4, 3, 3, 3, 2, 1, 1, 1, 0),
    16: (4, 3, 3, 3, 2, 1, 1, 1, 0),
    17: (4, 3, 3, 3, 2, 1, 1, 1, 1),
    18: (4, 3, 3, 3, 3, 1, 1, 1, 1),
    19: (4, 3, 3, 3, 3, 2, 1, 1, 1),
    20: (4, 3, 3, 3, 3, 2, 2, 1, 1),
}

# SRD 5.2 full-caster tables, shipped in classes.toml (R9): cantrips known
# per class level, and the prepared count's LEVEL component (the runtime
# adds the ability modifier and clamps the total to a minimum of one — the
# wizard's level-1 entry is 0, the cleric's is 1).
SRD_CANTRIPS_KNOWN: tuple[int, ...] = (
    3, 3, 3, 4, 4, 4, 4, 4, 4, 4, 5, 5, 5, 5, 5, 5, 5, 5, 5, 5,
)
SRD_PREPARED_LEVEL_COMPONENT: dict[str, tuple[int, ...]] = {
    "wizard": (0, 2, 3, 4, 4, 4, 4, 5, 5, 5, 6, 6, 6, 6, 7, 7, 7, 8, 8, 8),
    "cleric": (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20),
}


def _caster(
    character_class: CharacterClass,
    level: int,
    ability_score: int,
) -> Character:
    """A full caster of `character_class` at `level` with a 16 casting ability."""
    ability = (
        AbilityScores(
            strength=8,
            dexterity=13,
            constitution=12,
            intelligence=ability_score,
            wisdom=10,
            charisma=10,
        )
        if character_class is CharacterClass.WIZARD
        else AbilityScores(
            strength=10,
            dexterity=13,
            constitution=12,
            intelligence=10,
            wisdom=ability_score,
            charisma=10,
        )
    )
    die = 6 if character_class is CharacterClass.WIZARD else 8
    return Character(
        id=CharacterId.generate(),
        name="Caster",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=character_class,
        level=level,
        ability_scores=ability,
        armor_class=12,
        speed_ft=30,
        hit_points=HitPoints(current=die * level, maximum=die * level),
    )


def _wizard(level: int = 1, intelligence: int = 16) -> Character:
    return _caster(CharacterClass.WIZARD, level, intelligence)


def _cleric(level: int = 1, wisdom: int = 16) -> Character:
    return _caster(CharacterClass.CLERIC, level, wisdom)


# --- the full-caster slot table -------------------------------------------------


@pytest.mark.parametrize("level", sorted(SRD_FULL_CASTER_SLOTS))
def test_full_caster_slot_tables_match_srd(level: int) -> None:
    """SRD 5.2 full-caster table: the loaded ruleset's slot table for BOTH
    supported full casters equals the transcribed SRD row at every class
    level 1-20 (a rules-data drift away from SRD fails here, not just at
    loader-schema level)."""
    ruleset = load_srd_ruleset()
    for class_id in ("wizard", "cleric"):
        class_data = ruleset.character_class(class_id)
        assert class_data.caster_type == "full"
        slots = tuple(
            ruleset.slot_table(class_data.caster_type, level).slots
        )
        assert slots == SRD_FULL_CASTER_SLOTS[level], (class_id, level)


# --- cantrips known and prepared counts -----------------------------------------


@pytest.mark.parametrize("class_id", ["wizard", "cleric"])
def test_cantrips_and_prepared_counts_match_srd(class_id: str) -> None:
    """SRD 5.2 full-caster table: the classes.toml cantrips_known array and
    the prepared_count array (the LEVEL component; the runtime adds the
    ability modifier and clamps to a minimum of one — the R9-corrected
    semantics) equal the transcribed SRD columns at every class level."""
    ruleset = load_srd_ruleset()
    class_data = ruleset.character_class(class_id)
    assert class_data.cantrips_known == SRD_CANTRIPS_KNOWN
    assert class_data.prepared_count == SRD_PREPARED_LEVEL_COMPONENT[class_id]
    # The R9-corrected semantics: the array is the level component only.
    assert class_data.prepared_count[0] == (0 if class_id == "wizard" else 1)

    # The runtime semantics (R9-corrected): the service caps the prepared
    # list at max(1, prepared_count[level-1] + ability modifier) — a level-1
    # wizard with INT 16 (+3) prepares max(1, 0 + 3) = 3; a level-1 cleric
    # with WIS 16 (+3) prepares max(1, 1 + 3) = 4.
    from application.commands import AddCharacterCommand, CreateGameCommand
    from application.game_service import GameService
    from domain.common.errors import InvalidActionError
    from infrastructure.events.in_memory import InMemoryEventRepository
    from infrastructure.persistence.in_memory import InMemoryGameRepository

    event_store = InMemoryEventRepository()
    service = GameService(
        InMemoryGameRepository(event_store), event_store, ruleset=ruleset
    )
    game_id = service.create_game(CreateGameCommand(seed=1, campaign_name="Ruins"))
    command = AddCharacterCommand(
        name="Caster",
        character_type="player",
        character_class=class_id,
        level=1,
        strength=8 if class_id == "wizard" else 10,
        dexterity=13,
        constitution=12,
        intelligence=16 if class_id == "wizard" else 10,
        wisdom=10 if class_id == "wizard" else 16,
        charisma=10,
        armor_class=12,
        speed_ft=30,
        max_hp=6 if class_id == "wizard" else 8,
    )
    caster_id = service.add_character(game_id, command)
    menu = [s.spell_id for s in ruleset.spells_for(class_id) if s.level > 0]
    cap = 3 if class_id == "wizard" else 4
    with pytest.raises(InvalidActionError, match=f"at {cap}"):
        service.prepare_spells(game_id, caster_id, menu[: cap + 1])
    service.prepare_spells(game_id, caster_id, menu[:cap])
    caster = service._game(game_id).characters[caster_id]
    assert len(caster.prepared_spells) == cap


# --- spell save DC and attack bonus formulas -------------------------------------


def test_spell_dc_and_attack_bonus_formulas() -> None:
    """SRD 5.2, ch. 7 "Spell save DC" and "Spell attack bonus": DC = 8 +
    spellcasting-ability modifier + proficiency; attack = ability modifier +
    proficiency. Pinned as pure math and through a real cast's events."""
    # Pure math: a +3 caster at level 1 (prof +2) and level 5 (prof +3).
    assert spell_save_dc(3, 2) == 13
    assert spell_save_dc(3, 3) == 14
    assert spell_attack_bonus(3, 2) == 5
    assert spell_attack_bonus(3, 3) == 6

    # Through a real cast: the cleric's sacred flame save carries the DC,
    # the wizard's fire bolt attack carries the attack bonus.
    cleric = _cleric(level=1)  # WIS 16 (+3), prof +2 -> DC 13
    cleric.prepare_spells(["sacred_flame"], [])
    goblin = _goblin()
    seed = _seed_with_rolls([15, 3, 10])  # cleric first; the save rolls a 10
    game, engine, combat, collector = _scene(
        seed, cleric, goblin, first=cleric, ruleset=load_srd_ruleset()
    )
    proposal = SpellCastProposal(actor_id=cleric.id, spell_id="sacred_flame", target_id=goblin.id)
    assert engine.resolve(game, combat, proposal, collector).valid
    save = _last(collector, "spell_save_resolved")
    assert save.payload["dc"] == 13
    assert save.payload["ability"] == "dex"

    wizard = _wizard(level=5)  # INT 16 (+3), prof +3 -> attack +6
    wizard.prepare_spells(["fire_bolt"], [])
    goblin = _goblin()
    seed = _seed_with_rolls([15, 3, 12])  # wizard first; the attack rolls 12
    game, engine, combat, collector = _scene(
        seed, wizard, goblin, first=wizard, ruleset=load_srd_ruleset()
    )
    proposal = SpellCastProposal(actor_id=wizard.id, spell_id="fire_bolt", target_id=goblin.id)
    assert engine.resolve(game, combat, proposal, collector).valid
    attack = _last(collector, "attack_resolved")
    assert attack.payload["attack_bonus"] == 6
    assert attack.payload["total"] == 18  # 12 + 6: hits AC 13


# --- upcast scaling ---------------------------------------------------------------


def test_upcast_scaling_fireball_9d6_at_slot_4() -> None:
    """SRD 5.2 fireball: 8d6 fire damage, +1d6 per slot level above 3rd —
    9d6 in a 4th-level slot. (The plan's "7d6" label is a transcription
    slip: SRD 5.2 fireball is 8d6, and the shipped spells.toml row carries
    damage_die_count 8 at level 3.) Pinned through a real cast: the goblin
    fails its Dexterity save, so the full 9d6 lands."""
    # Pure math first: the scaling rule.
    ruleset = load_srd_ruleset()
    fireball = ruleset.spell("fireball")
    assert spell_damage_dice(fireball, 3) == (8, 6)
    assert spell_damage_dice(fireball, 4) == (9, 6)
    assert spell_damage_dice(fireball, 5) == (10, 6)

    wizard = _wizard(level=7)  # slots 4/3/3/1; DC 8+3+3 = 14
    wizard.prepare_spells(["fire_bolt"], ["fireball"])
    goblin = _goblin(hp=60)
    # A dex +2 goblin fails DC 14 on a natural < 12 (a 55% hit rate, so the
    # 200_000-candidate hunt always lands); the 9d6 sum is read
    # back from the seeded roller (mirrored past the 2 initiative rolls and
    # the save), so the golden amount is the seed's own arithmetic.
    seed = 0
    for candidate in range(200_000):
        roller = DiceRoller(seed=candidate)
        for _ in range(2):
            roller.roll_d20()
        if roller.roll_d20().natural + 2 < 14:
            seed = candidate
            break
    else:
        pytest.fail("no seed with a failed fireball save")
    game, engine, combat, collector = _scene(
        seed, wizard, goblin, first=wizard, ruleset=ruleset
    )
    proposal = SpellCastProposal(
        actor_id=wizard.id, spell_id="fireball", slot_level=4, target_id=goblin.id
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    damage = [e for e in collector.events if e.event_type == "damage_applied"]
    assert len(damage) == 1
    mirror = DiceRoller(seed=seed)
    mirror.roll_d20()
    mirror.roll_d20()  # the two initiative rolls
    mirror.roll_d20()  # the failed dex save
    assert damage[0].payload["amount"] == mirror.roll(9, 6).total
    spent = _last(collector, "slot_spent")
    assert spent.payload["level"] == 4 and spent.payload["remaining"] == 0
    assert wizard.spell_slots_used[3] == 1


# --- concentration ----------------------------------------------------------------


def test_concentration_save_dc_is_max_ten_or_half() -> None:
    """SRD 5.2, ch. 10 Concentration: when a concentrating caster takes
    damage, the Constitution save DC is max(10, half the damage taken).
    One seeded play: the wizard holds mind_spike, then takes a light wound
    (DC floor 10) and a heavy one (DC 15)."""
    wizard = _wizard(level=5)  # CON 12 (+1)
    wizard.prepare_spells(["mind_spike"], [])  # concentration, 3d8 psychic
    goblin = _goblin(hp=60)
    seed = _seed_with_rolls([15, 3])  # any seed: setup only
    game, engine, combat, collector = _scene(
        seed, wizard, goblin, first=wizard, ruleset=load_srd_ruleset()
    )
    proposal = SpellCastProposal(
        actor_id=wizard.id, spell_id="mind_spike", slot_level=2, target_id=goblin.id
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    assert wizard.concentrating_on == "mind_spike"
    collector.drain()  # discard the cast's own events

    # A light wound: DC max(10, damage // 2) — the floor is 10.
    from domain.combat.damage import apply_damage_and_drop

    apply_damage_and_drop(game, combat, collector, wizard, 4, dice=DiceRoller(seed=0))
    save = [e for e in collector.events if e.event_type == "saving_throw_resolved"][-1]
    assert save.payload["dc"] == 10  # max(10, 4 // 2)
    assert save.payload["success"] is True  # d10 + 1 vs DC 10: the seed's roll
    assert wizard.concentrating_on == "mind_spike"

    # A heavy wound raises the DC above the floor: 30 damage -> DC 15.
    apply_damage_and_drop(game, combat, collector, wizard, 30, dice=DiceRoller(seed=0))
    save = [e for e in collector.events if e.event_type == "saving_throw_resolved"][-1]
    assert save.payload["dc"] == 15  # max(10, 30 // 2)


# --- one template case per spell type, through a real cast ------------------------


def test_one_template_case_per_spell_type() -> None:
    """SRD 5.2 area spells: each template shape resolves through a real
    cast — sphere (fireball), cube (thunderwave), line (lightning bolt),
    cone (burning hands) — affecting exactly the creatures the shape's
    geometry reaches and sparing the ones it does not. A successful Dex
    save still deals half damage, so 'affected' reads off the damage
    events, not the save outcomes."""
    ruleset = load_srd_ruleset()

    def _play(spell_id: str, slot_level: int, goblin_squares: tuple[Square, ...]):
        wizard = _wizard(level=5)
        wizard.prepare_spells(["fire_bolt"], [spell_id])
        goblins = []
        for index, _ in enumerate(goblin_squares):
            goblin = _goblin(hp=60)
            goblin.name = f"Goblin {index + 1}"
            goblins.append(goblin)
        seed = _seed_with_rolls([15, 3, 3, 3])  # any seed: outcomes not pinned
        game = _game(wizard, *goblins)
        engine = CombatEngine(DiceRoller(seed=seed), ruleset=ruleset)
        collector = EventCollector(game_id=game.game_id)
        combat = engine.start(
            game,
            (*game.party_ids, *game.enemy_ids),
            collector,
            board=Board(10, 10),
            spawns=Spawns(
                party=(Square(0, 0),),
                enemies=goblin_squares,
            ),
        )
        from conformance._helpers import seat_first

        seat_first(combat, game, wizard.id)
        collector.drain()
        proposal = SpellCastProposal(
            actor_id=wizard.id,
            spell_id=spell_id,
            slot_level=slot_level,
            target_id=goblins[0].id if spell_id != "thunderwave" else None,
            direction="e" if spell_id == "burning_hands" else None,
        )
        result = engine.resolve(game, combat, proposal, collector)
        assert result.valid, (spell_id, result.reason)
        hit = {
            e.payload["character_id"]
            for e in collector.events
            if e.event_type == "damage_applied"
        }
        return hit, {str(g.id) for g in goblins}

    # Sphere (fireball, sphere(20) centered on the target square): the
    # target is inside; the far goblin is 80 ft away.
    hit, goblin_ids = _play("fireball", 3, (Square(2, 0), Square(9, 9)))
    assert len(hit) == 1 and hit <= goblin_ids
    # Cube (thunderwave, cube(15) self-centered, anchored east+south):
    # the adjacent goblin is inside, the one at (3, 0) is outside.
    hit, goblin_ids = _play("thunderwave", 1, (Square(1, 0), Square(3, 0)))
    assert len(hit) == 1 and hit <= goblin_ids
    # Line (lightning bolt, line(100,5): 20 squares east, 1 square wide):
    # the goblin on the ray is hit, the one a square off it is spared.
    hit, goblin_ids = _play("lightning_bolt", 3, (Square(7, 0), Square(7, 1)))
    assert len(hit) == 1 and hit <= goblin_ids
    # Cone (burning hands, cone(15) east): the goblin ahead is inside,
    # the one perpendicular to the ray is outside the 45-degree wedge.
    hit, goblin_ids = _play("burning_hands", 1, (Square(2, 0), Square(0, 2)))
    assert len(hit) == 1 and hit <= goblin_ids


# --- the active/deferred split matches the SRD curation ---------------------------


def test_active_deferred_split_matches_curation() -> None:
    """The R9 SRD curation plus the spell-vocabulary-growth activations,
    flesh_to_stone's activation, the effect-modifier layer's 27 buff/debuff
    activations, the restoration-life-effects row's 14 activations, and the
    reaction-economy row's 3 reaction-cast activations, the mobility
    Task 1 activation of fly, levitate and spider_climb, Task 2's
    activation of misty_step and dimension_door, Task 3's activation
    of blink, Task 4's activation of reverse_gravity, Task 5's
    activation of telekinesis, and Task 6's activation of floating_disk,
    knock, and rope_trick: 112 spells active
    (mechanically shippable under the closed effect vocabulary), 173
    deferred with a reason — 285 rows, the SRD 5.2 wizard/cleric list.
    wish is the canonical deferred 9th-level row: its open-ended effect
    has no engine vocabulary, so it is uncastable."""
    ruleset = load_srd_ruleset()
    assert spell_coverage(ruleset) == (112, 173)
    wish = ruleset.spell("wish")
    assert wish.is_deferred
    assert wish.deferred_reason.strip()
    # Every deferred row names its reason; every active row is castable data.
    for spell in ruleset.spells().values():
        if spell.is_deferred:
            assert spell.deferred_reason.strip(), spell.spell_id
        else:
            assert not spell.deferred_reason, spell.spell_id


# --- documented deviations, pinned (R10 spec §3, R9 carry-ins) --------------------


def test_ruleset_spells_accessor_matches_private_registry() -> None:
    """The public ``spells()`` accessor is the registry — Bridge carry-in 2:
    downstream readers (coverage report, conformance) stop touching
    ``ruleset._spells`` directly."""
    ruleset = load_srd_ruleset()
    assert ruleset.spells() == ruleset._spells
    assert set(ruleset.spells()) == set(ruleset._spells)
    assert ruleset.spells()["wish"] is ruleset.spell("wish")


def test_spells_accessor_is_read_only() -> None:
    """Mutating through the public accessor must not touch the registry."""
    ruleset = load_srd_ruleset()
    wish = ruleset.spell("wish")
    with pytest.raises(TypeError):
        ruleset.spells()["wish"] = ruleset.spell("cure_wounds")  # type: ignore[index]
    assert ruleset.spell("wish") is wish


def _blessed_death_save(
    blessed: bool, rolls: list[int]
) -> tuple[dict[str, object], Combat, Character]:
    """The death save of an ally dropped to 0 hp, blessed or not.

    Returns the ``death_save_resolved`` payload plus the combat and the ally
    so callers can pin the specials (stand-up, double failure) too."""
    from domain.combat.damage import apply_damage_and_drop

    cleric = _cleric(level=1)
    cleric.prepare_spells(["bless"] if blessed else ["cure_wounds"], [])
    ally = _wizard(level=1)
    ally.name = "Ally"
    goblin = _goblin(hp=60)
    game, engine, combat, collector = _scene(
        _seed_with_rolls(rolls), cleric, ally, goblin, first=cleric,
        ruleset=load_srd_ruleset(),
    )
    if blessed:
        proposal = SpellCastProposal(
            actor_id=cleric.id, spell_id="bless", slot_level=1, target_id=ally.id
        )
        assert engine.resolve(game, combat, proposal, collector).valid
        assert cleric.concentrating_on == "bless"
        assert ally.id in cleric.concentration_targets  # the ally is blessed
        collector.drain()

    # Drop the ally to 0 hp; their end-of-turn death save then resolves.
    apply_damage_and_drop(game, combat, collector, ally, 6, dice=DiceRoller(seed=0))
    collector.drain()
    assert ally.id in combat.dying
    # Seat the dying ally directly (no initiative-order dependence): ending
    # their turn is their death save.
    combat.turn_index = [
        i for i, e in enumerate(combat.entries) if e.character_id == ally.id
    ][0]
    engine.advance_turn(game, combat, collector)
    death_saves = [
        e for e in collector.events if e.event_type == "death_save_resolved"
    ]
    assert len(death_saves) == 1
    return death_saves[0].payload, combat, ally


def test_bless_d4_rides_death_saves() -> None:
    """Deviation C5 (closed): bless's 1d4 rides death saving throws like any
    other saving throw (SRD 5.2 bless: "whenever they make an attack roll or
    a saving throw"). A natural 9 fails bare but succeeds with any d4, so the
    blessed run's total differs AND the outcome flips; the same-seed stream
    shift is the proof the rider applies."""
    blessed_payload, _, _ = _blessed_death_save(True, [15, 14, 13, 9])
    plain_payload, _, _ = _blessed_death_save(False, [15, 14, 13, 9])
    assert plain_payload["roll"] == 9  # the bare d20 (three initiative d20s precede)
    assert plain_payload["success"] is False
    # The blessed run's total is 9 + d4 (10..13) and the outcome flips: the
    # stream shift is the proof the rider applies.
    assert blessed_payload["roll"] != 9
    assert 10 <= blessed_payload["roll"] <= 13
    assert blessed_payload["success"] is True


def test_bless_death_save_nat_20_still_stands_up() -> None:
    """The nat-20 special stays keyed on the NATURAL d20: a blessed dying
    ally rolling a natural 20 stands up regardless of the d4 rider."""
    payload, combat, ally = _blessed_death_save(True, [15, 14, 13, 20])
    assert payload["success"] is None
    assert 21 <= payload["roll"] <= 24  # natural 20 + the d4, recorded as the total
    assert ally.id not in combat.dying
    assert ally.hit_points.current == 1
    assert not ally.has_condition(ConditionType.UNCONSCIOUS)


def test_bless_death_save_nat_1_still_double_fails() -> None:
    """The nat-1 special stays keyed on the NATURAL d20: a blessed dying
    ally rolling a natural 1 counts two failures even though the d4 lifts
    the total above 1."""
    payload, combat, ally = _blessed_death_save(True, [15, 14, 13, 1])
    assert payload["success"] is False
    assert 2 <= payload["roll"] <= 5  # natural 1 + the d4, recorded as the total
    assert combat.dying[ally.id].failures == 2
    assert not ally.is_dead()


def _guiding_bolt_scene(seed: int):
    cleric = _cleric(level=1)
    cleric.prepare_spells(["guiding_bolt"], [])
    fighter = _fighter()
    goblin = _goblin(hp=60)
    game, engine, combat, collector = _scene(
        seed, cleric, fighter, goblin, first=cleric, ruleset=load_srd_ruleset()
    )
    return game, engine, combat, collector, cleric, fighter, goblin


def _fighter_attack_after_guiding_bolt(seed: int, illuminated: bool) -> dict:
    """Cast guiding bolt, then have the fighter attack the hit target.

    With ``illuminated`` the rider marker is left in place; without it the
    marker is stripped right after the cast, so the two runs differ ONLY in
    the illumination the fighter's attack sees — the seeded stream is
    identical up to that attack roll.
    """
    game, engine, combat, collector, cleric, fighter, goblin = _guiding_bolt_scene(
        seed
    )
    proposal = SpellCastProposal(
        actor_id=cleric.id, spell_id="guiding_bolt", slot_level=1, target_id=goblin.id
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    if not illuminated:
        combat.illuminated.clear()
    while combat.active_actor() != fighter.id:
        engine.advance_turn(game, combat, collector)
    assert engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=fighter.id, target_id=goblin.id),
        collector,
    ).valid
    return [e for e in collector.events if e.event_type == "attack_resolved"][-1].payload


def test_guiding_bolt_grants_advantage_to_the_next_attack() -> None:
    """Deviation closure C3c: guiding bolt's hit marks the target — the next
    attack roll against it by an attacker other than the caster rolls with
    advantage and consumes the marker (a second attack rolls normally)."""
    # The cleric must out-initiative both the fighter (dex +3) and the
    # goblin (dex +2); the hunt below searches for a seed that seats the
    # cleric first AND separates the two variants of the fighter's next
    # attack: with the illumination the advantaged roll hits while the same
    # seed's plain roll misses — the advantage demonstrably changed the roll.
    for seed in range(200_000):
        roller = DiceRoller(seed=seed)
        c, f, g = (roller.roll_d20().natural for _ in range(3))
        if not (c + 0 > f + 3 and c + 0 > g + 2):
            continue
        game, engine, combat, collector, cleric, fighter, goblin = _guiding_bolt_scene(
            seed
        )
        proposal = SpellCastProposal(
            actor_id=cleric.id, spell_id="guiding_bolt", slot_level=1, target_id=goblin.id
        )
        assert engine.resolve(game, combat, proposal, collector).valid
        assert "attack_resolved" in _types(collector)  # plain spell attack
        if combat.illuminated != {goblin.id: cleric.id}:
            continue  # the cast missed; hunt on
        # The hit marks the target for the next attack.
        riders = [
            e for e in collector.events if e.event_type == "spell_effect_applied"
        ]
        assert len(riders) == 1
        assert riders[0].payload["kind"] == "rider"
        assert riders[0].payload["character_id"] == str(goblin.id)
        with_advantage = _fighter_attack_after_guiding_bolt(seed, illuminated=True)
        plain = _fighter_attack_after_guiding_bolt(seed, illuminated=False)
        if with_advantage["hit"] and not plain["hit"]:
            # The same seed, the same stream: only the illumination differs.
            assert with_advantage["total"] > plain["total"]
            # Consumed: the marker is gone after the fighter's attack.
            (
                game2,
                engine,
                combat,
                consumed,
                cleric2,
                fighter,
                goblin,
            ) = _guiding_bolt_scene(seed)
            engine.resolve(
                game2,
                combat,
                SpellCastProposal(
                    actor_id=cleric2.id,
                    spell_id="guiding_bolt",
                    slot_level=1,
                    target_id=goblin.id,
                ),
                consumed,
            )
            while combat.active_actor() != fighter.id:
                engine.advance_turn(game2, combat, consumed)
            engine.resolve(
                game2,
                combat,
                AttackProposal(actor_id=fighter.id, target_id=goblin.id),
                consumed,
            )
            assert combat.illuminated == {}
            break
    else:
        pytest.fail("no seed separates the illuminated attack from the plain one")


def test_cantrips_scale_with_character_level() -> None:
    """SRD 5.2 (R9 spec §5, deviation closed): a cantrip's damage dice step
    with CHARACTER level — a level-1 wizard's fire bolt rolls 1d10 while a
    level-11 wizard's rolls 3d10 (spell_damage_dice applies the cantrip
    tier table)."""
    ruleset = load_srd_ruleset()
    fire_bolt = ruleset.spell("fire_bolt")
    assert fire_bolt.scaling == "cantrip"
    # Through a real cast: a level-1 wizard rolls 1d10, a level-11 wizard
    # rolls 3d10 (the level-1 case pins no change; the pinned golden sums
    # below are the seed's own rolls).
    for level, expected_dice in ((1, 1), (11, 3)):
        wizard = _wizard(level=level)
        wizard.prepare_spells(["fire_bolt"], [])
        goblin = _goblin(hp=60)
        seed = _seed_with_rolls([15, 3, 12])  # wizard first; attack natural 12
        game, engine, combat, collector = _scene(
            seed, wizard, goblin, first=wizard, ruleset=ruleset
        )
        proposal = SpellCastProposal(
            actor_id=wizard.id, spell_id="fire_bolt", target_id=goblin.id
        )
        assert engine.resolve(game, combat, proposal, collector).valid
        mirror = DiceRoller(seed=seed)
        mirror.roll_d20()
        mirror.roll_d20()  # initiative
        mirror.roll_d20()  # the attack roll
        damage = [e for e in collector.events if e.event_type == "damage_applied"]
        assert len(damage) == 1
        assert damage[0].payload["amount"] == mirror.roll(expected_dice, 10).total


def test_cover_bumps_dex_spell_saves() -> None:
    """SRD 5.2 cover: a target with cover adds +2 (half) or +5 (three-
    quarters) to Dexterity saving throws — a save-backed spell's effective
    difficulty rises with the target's cover (deviation R9 closed)."""
    wizard = _wizard(level=1)  # INT 16 -> DC 13
    wizard.prepare_spells(["fire_bolt"], ["burning_hands"])
    goblin = _goblin(hp=60)
    covered = Board(
        10, 10, cover={Square(1, 0): CoverLevel.THREE_QUARTERS}
    )
    seed = _seed_with_rolls([15, 3, 10])  # wizard first; the save rolls a 10
    # Built directly on the covered board (not via _scene, which always
    # builds an open board).
    game = _game(wizard, goblin)
    engine = CombatEngine(DiceRoller(seed=seed), ruleset=load_srd_ruleset())
    collector = EventCollector(game_id=game.game_id)
    combat = engine.start(
        game,
        (*game.party_ids, *game.enemy_ids),
        collector,
        board=covered,
        spawns=Spawns(party=(Square(0, 0),), enemies=(Square(1, 0),)),
    )
    from conformance._helpers import seat_first

    seat_first(combat, game, wizard.id)
    collector.drain()
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="burning_hands",
        slot_level=1,
        target_id=goblin.id,
        direction="e",
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    save = _last(collector, "spell_save_resolved")
    # Three-quarters cover adds +5 to the dex save: 10 + 2 (dex) + 5 = 17
    # against DC 13 — the pinned save now succeeds.
    assert save.payload["dc"] == 13
    assert save.payload["total"] == 17
    assert save.payload["success"] is True


def test_sacred_flame_bypasses_cover() -> None:
    """SRD 5.2, sacred flame: the target gains no benefit from cover for
    this saving throw — the rider bypasses the cover bump entirely."""
    cleric = _cleric(level=1)  # WIS 16 -> DC 13
    cleric.prepare_spells(["sacred_flame"], [])
    goblin = _goblin(hp=60)
    covered = Board(
        10, 10, cover={Square(1, 0): CoverLevel.THREE_QUARTERS}
    )
    seed = _seed_with_rolls([15, 3, 10])  # cleric first; the save rolls a 10
    # Built directly on the covered board (not via _scene, which always
    # builds an open board).
    game = _game(cleric, goblin)
    engine = CombatEngine(DiceRoller(seed=seed), ruleset=load_srd_ruleset())
    collector = EventCollector(game_id=game.game_id)
    combat = engine.start(
        game,
        (*game.party_ids, *game.enemy_ids),
        collector,
        board=covered,
        spawns=Spawns(party=(Square(0, 0),), enemies=(Square(1, 0),)),
    )
    from conformance._helpers import seat_first

    seat_first(combat, game, cleric.id)
    collector.drain()
    proposal = SpellCastProposal(
        actor_id=cleric.id, spell_id="sacred_flame", target_id=goblin.id
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    save = _last(collector, "spell_save_resolved")
    # No cover bump: the plain dex save 10 + 2 = 12 fails DC 13.
    assert save.payload["dc"] == 13
    assert save.payload["total"] == 12
    assert save.payload["success"] is False


def test_thunderwave_pushes_on_a_failed_save() -> None:
    """SRD 5.2 thunderwave (deviation-closures C3d): on a failed save the
    creature is pushed 10 feet directly away from the spell's origin — the
    move is the spell's effect (a `Moved` event, no movement or action
    cost); a made save leaves the creature standing where it was."""
    wizard = _wizard(level=1)
    wizard.prepare_spells(["fire_bolt"], ["thunderwave"])
    goblin = _goblin(hp=60)
    # The goblin's constitution save (+0) fails DC 13 on a natural < 13.
    seed = 0
    for candidate in range(200_000):
        roller = DiceRoller(seed=candidate)
        for _ in range(2):
            roller.roll_d20()
        if roller.roll_d20().natural < 13:  # con +0 fails DC 13
            seed = candidate
            break
    else:
        pytest.fail("no seed with a failed thunderwave save")
    game, engine, combat, collector = _scene(
        seed, wizard, goblin, first=wizard, ruleset=load_srd_ruleset()
    )
    proposal = SpellCastProposal(actor_id=wizard.id, spell_id="thunderwave", slot_level=1)
    assert engine.resolve(game, combat, proposal, collector).valid
    assert any(
        e.event_type == "damage_applied" for e in collector.events
    )  # the failed save dealt damage
    # Pushed 10 ft due east, away from the origin (the caster's square).
    assert combat.positions[goblin.id] == Square(3, 0)
    moved = [e for e in collector.events if e.event_type == "moved"]
    assert len(moved) == 1
    assert moved[0].payload["character_id"] == str(goblin.id)
    assert moved[0].payload["to_square"] == {"x": 3, "y": 0}
    assert moved[0].payload["feet"] == 10

    # A made save moves nobody.
    seed = 0
    for candidate in range(200_000):
        roller = DiceRoller(seed=candidate)
        for _ in range(2):
            roller.roll_d20()
        if roller.roll_d20().natural >= 13:  # con +0 makes DC 13
            seed = candidate
            break
    else:
        pytest.fail("no seed with a made thunderwave save")
    game, engine, combat, collector = _scene(
        seed, wizard, goblin, first=wizard, ruleset=load_srd_ruleset()
    )
    positions_before = dict(combat.positions)
    proposal = SpellCastProposal(actor_id=wizard.id, spell_id="thunderwave", slot_level=1)
    assert engine.resolve(game, combat, proposal, collector).valid
    assert combat.positions == positions_before  # nobody moved
    assert not [e for e in collector.events if e.event_type == "moved"]


def test_magic_missile_is_one_roll_not_per_dart() -> None:
    """Deviation (R9): SRD 5.2 magic missile fires three darts of 1d4+1
    each, assignable to targets; the shipped engine rolls ONE auto_damage
    roll of 3d4 + 3 (the flat bonus) at the single target — no per-dart
    assignment exists."""
    ruleset = load_srd_ruleset()
    missile = ruleset.spell("magic_missile")
    assert missile.effect == "auto_damage"
    assert missile.damage_die_count == 3 and missile.damage_die_size == 4
    assert missile.damage_bonus == 3
    wizard = _wizard(level=1)
    wizard.prepare_spells(["magic_missile"], [])
    goblin = _goblin(hp=60)
    seed = _seed_with_rolls([15, 3])  # any seed: no rolls but the damage
    game, engine, combat, collector = _scene(
        seed, wizard, goblin, first=wizard, ruleset=ruleset
    )
    proposal = SpellCastProposal(
        actor_id=wizard.id, spell_id="magic_missile", slot_level=1, target_id=goblin.id
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    damage = [e for e in collector.events if e.event_type == "damage_applied"]
    # One damage event for the whole volley, one 3d4 roll + the flat 3.
    assert len(damage) == 1
    mirror = DiceRoller(seed=seed)
    mirror.roll_d20()
    mirror.roll_d20()  # initiative
    assert damage[0].payload["amount"] == mirror.roll(3, 4).total + 3


# --- dropped riders closed (deviation-closures C3a/C3b) ---------------------------


def test_sunburst_blinds_on_a_failed_save() -> None:
    """SRD 5.2 sunburst: a failed Constitution save takes 12d6 radiant AND
    is blinded (until the end of the caster's next... 1 minute); a made
    save takes half with no blinding. Two goblins in the sphere: the one
    that fails the save ends blinded for 10 rounds, the one that makes it
    is damaged only."""
    ruleset = load_srd_ruleset()
    sunburst = ruleset.spell("sunburst")
    assert sunburst.condition == "blinded"
    assert sunburst.duration_rounds == 10
    wizard = _wizard(level=17)  # one 8th-level slot; INT 16 -> DC 14
    wizard.prepare_spells(["fire_bolt"], ["sunburst"])
    goblin_a = _goblin(hp=100)
    goblin_a.name = "Goblin A"
    goblin_b = _goblin(hp=100)
    goblin_b.name = "Goblin B"
    # Both goblins (Con +0) inside the sphere(60) centered on goblin_a's
    # square: the save d20s are 3 (a fails DC 14) and 15 (b makes it).
    seed = _seed_with_rolls([15, 3, 9, 3, 15])
    game, engine, combat, collector = _scene(
        seed, wizard, goblin_a, goblin_b, first=wizard, ruleset=ruleset
    )
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="sunburst",
        slot_level=8,
        target_id=goblin_a.id,
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    saves = [e for e in collector.events if e.event_type == "spell_save_resolved"]
    assert len(saves) == 2
    failed = next(e for e in saves if not e.payload["success"])
    made = next(e for e in saves if e.payload["success"])
    a = game.characters[goblin_a.id]
    b = game.characters[goblin_b.id]
    assert a.has_condition(ConditionType.BLINDED)
    assert not b.has_condition(ConditionType.BLINDED)
    assert str(failed.payload["character_id"]) == str(goblin_a.id)
    assert str(made.payload["character_id"]) == str(goblin_b.id)
    condition = a.conditions[0]
    assert condition.rounds_remaining == 10
    applied = _last(collector, "spell_effect_applied")
    assert applied.payload["kind"] == "condition"
    # Both goblins took the damage (12d6, half for the made save).
    damage = [e for e in collector.events if e.event_type == "damage_applied"]
    assert {str(e.payload["character_id"]) for e in damage} == {
        str(goblin_a.id),
        str(goblin_b.id),
    }


def test_ray_of_sickness_poisons_on_a_hit_failed_save() -> None:
    """SRD 5.2 ray of sickness: on a hit, 2d8 poison AND a Constitution
    save or the target is poisoned (until the end of the caster's next
    turn — one round). A made save takes the damage only; a miss rolls no
    save at all (the mirror stream consumes no third d20 after the attack)."""
    ruleset = load_srd_ruleset()
    ray = ruleset.spell("ray_of_sickness")
    assert ray.condition == "poisoned"
    assert ray.save_ability == "con"
    assert ray.duration_rounds == 1
    assert ray.save_success == ""

    def _ray_seed(save_succeeds: bool) -> int:
        """A seed whose stream is: 2 initiative d20s, an attack d20 that
        hits AC 13, the 2d8 damage dice, then a save d20 with the wanted
        outcome (the damage dice share the stream, so the save's d20 is
        hunted after them, not indexed)."""
        for candidate in range(200_000):
            roller = DiceRoller(seed=candidate)
            roller.roll_d20()
            roller.roll_d20()  # the two initiative rolls
            attack = roller.roll_d20().natural
            if attack + 5 < 13:  # wizard attack +5 vs AC 13: a hit
                continue
            roller.roll(2, 8)  # the damage dice
            if (roller.roll_d20().natural >= 13) is save_succeeds:
                return candidate
        pytest.fail("no ray_of_sickness seed with the wanted save outcome")

    def _play(seed: int):
        wizard = _wizard(level=1)  # INT 16 -> DC 13, attack +5
        wizard.prepare_spells(["fire_bolt"], ["ray_of_sickness"])
        goblin = _goblin(hp=60)  # Con +0, AC 13
        game, engine, combat, collector = _scene(
            seed, wizard, goblin, first=wizard, ruleset=ruleset
        )
        proposal = SpellCastProposal(
            actor_id=wizard.id,
            spell_id="ray_of_sickness",
            slot_level=1,
            target_id=goblin.id,
        )
        assert engine.resolve(game, combat, proposal, collector).valid
        return game, collector, goblin

    # Hit + failed save: attack natural 8 (+5 = 13, hits AC 13), save 3
    # (+0 vs DC 13) fails -> poisoned for 1 round.
    game, collector, goblin = _play(_ray_seed(save_succeeds=False))
    assert goblin.has_condition(ConditionType.POISONED)
    assert game.characters[goblin.id].conditions[0].rounds_remaining == 1
    save = _last(collector, "spell_save_resolved")
    assert save.payload["ability"] == "con"
    assert save.payload["dc"] == 13
    assert save.payload["success"] is False
    assert any(e.event_type == "damage_applied" for e in collector.events)
    applied = _last(collector, "spell_effect_applied")
    assert applied.payload["kind"] == "condition"

    # Hit + made save: damage only, no condition.
    game, collector, goblin = _play(_ray_seed(save_succeeds=True))
    assert not game.characters[goblin.id].has_condition(ConditionType.POISONED)
    assert any(e.event_type == "damage_applied" for e in collector.events)
    assert not any(
        e.event_type == "spell_effect_applied" for e in collector.events
    )

    # Miss: no damage, no save roll — the seed's fourth d20 is untouched.
    seed = _seed_with_rolls([15, 3, 2, 11])  # attack 2 + 5 = 7 < AC 13
    game, collector, goblin = _play(seed)
    assert not any(
        e.event_type == "damage_applied" for e in collector.events
    )
    assert not any(
        e.event_type == "spell_save_resolved" for e in collector.events
    )
    mirror = DiceRoller(seed=seed)
    for _ in range(3):
        mirror.roll_d20()
    assert mirror.roll_d20().natural == 11


# --- multi-target casts (spell-vocabulary-growth Task 1) ---------------------------


def test_multi_target_spell_rows_match_srd() -> None:
    """SRD 5.2 multi-target rows: the five activated spells carry their
    effect, target count, dice, and casting shape."""
    ruleset = load_srd_ruleset()
    expected = {
        "mass_healing_word": (3, "heal", 3, 1, 4, "healing", "bonus_action"),
        "prayer_of_healing": (2, "heal", 6, 2, 8, "healing", "action"),
        "mass_cure_wounds": (5, "heal", 6, 5, 8, "healing", "action"),
        "scorching_ray": (2, "spell_attack_damage", 3, 3, 6, "fire", "action"),
        "chain_lightning": (6, "save_damage", 4, 10, 8, "lightning", "action"),
    }
    for spell_id, values in expected.items():
        spell = ruleset.spell(spell_id)
        assert not spell.is_deferred, spell_id
        assert (
            spell.level,
            spell.effect,
            spell.targets_count,
            spell.damage_die_count,
            spell.damage_die_size,
            spell.damage_type,
            spell.casting_time,
        ) == values, spell_id
    chain = ruleset.spell("chain_lightning")
    assert chain.save_ability == "dex" and chain.save_success == "half"
    assert chain.range_ft == 150
    assert ruleset.spell("scorching_ray").range_ft == 120


def test_mass_healing_word_heals_three_named_allies() -> None:
    """SRD 5.2 mass healing word: a bonus-action 3rd-level spell healing up
    to three chosen creatures for 1d4 + spellcasting modifier each."""
    ruleset = load_srd_ruleset()
    cleric = _cleric(level=5)
    cleric.prepare_spells(["sacred_flame"], ["mass_healing_word"])
    allies = []
    for index in range(3):
        ally = _fighter()
        ally.name = f"Ally {index + 1}"
        ally.hit_points = HitPoints(current=4, maximum=12)
        allies.append(ally)
    seed = _seed_with_rolls([15, 3, 2, 1])
    game, engine, combat, collector = _scene(
        seed, cleric, *allies, first=cleric, ruleset=ruleset
    )
    order = (allies[2].id, allies[0].id, allies[1].id)
    proposal = SpellCastProposal(
        actor_id=cleric.id,
        spell_id="mass_healing_word",
        slot_level=3,
        target_ids=order,
    )

    assert engine.resolve(game, combat, proposal, collector).valid

    healing = [
        e for e in collector.events if e.event_type == "healing_applied"
    ]
    assert [e.payload["character_id"] for e in healing] == [
        str(target) for target in order
    ]
    mirror = DiceRoller(seed=seed)
    for _ in range(4):
        mirror.roll_d20()
    expected = [mirror.roll(1, 4).total + 3 for _ in order]  # WIS 16 (+3)
    assert [e.payload["amount"] for e in healing] == expected
    by_id = dict(zip(order, expected, strict=True))
    for ally in allies:
        assert ally.hit_points.current == 4 + by_id[ally.id]
    spent = _last(collector, "slot_spent").payload
    assert spent["level"] == 3 and spent["remaining"] == 1
    assert combat.economy.bonus_action_taken is True
    assert combat.economy.action_taken is False


# --- duration-tracked numeric buffs (spell-vocabulary-growth Task 2) --------------


def test_buff_spell_rows_match_srd() -> None:
    """SRD 5.2 numeric buff rows: the four activated spells carry their
    buff kind/value, concentration, casting time, and duration."""
    ruleset = load_srd_ruleset()
    expected = {
        # spell_id: (level, kind, value, concentration, casting_time, rounds, classes)
        "longstrider": (1, "speed", 10, False, "action", 600, {"wizard"}),
        "expeditious_retreat": (
            1, "speed", 30, True, "bonus_action", 100, {"wizard"}
        ),
        "shield_of_faith": (1, "ac", 2, True, "bonus_action", 100, {"cleric"}),
        "haste": (3, "haste", 0, True, "action", 10, {"wizard"}),
    }
    for spell_id, values in expected.items():
        spell = ruleset.spell(spell_id)
        assert not spell.is_deferred, spell_id
        assert spell.effect == "buff", spell_id
        assert (
            spell.level,
            spell.buff_kind,
            spell.buff_value,
            spell.concentration,
            spell.casting_time,
            spell.duration_rounds,
            set(spell.classes),
        ) == values, spell_id
        assert spell.damage_die_count == 0 and spell.damage_die_size == 0
        assert spell.damage_bonus == 0 and spell.damage_type == ""
        assert spell.targets_count == 1


def test_shield_of_faith_raises_weapon_attack_ac_by_two() -> None:
    """SRD 5.2 shield of faith: +2 AC while concentration holds — the
    attack path reads the effect through effective_ac's modifiers."""
    from domain.rules.actions import AttackProposal
    from domain.rules.defense import effective_ac
    from domain.rules.effects import modifiers_for

    ruleset = load_srd_ruleset()
    cleric = _cleric(level=3)
    cleric.prepare_spells(["sacred_flame"], ["shield_of_faith"])
    ally = _fighter()
    goblin = _goblin()
    seed = _seed_with_rolls([20, 19, 18])
    game, engine, combat, collector = _scene(
        seed, cleric, ally, goblin, first=cleric, ruleset=ruleset
    )
    cast = SpellCastProposal(
        actor_id=cleric.id,
        spell_id="shield_of_faith",
        target_id=ally.id,
        slot_level=1,
    )
    assert engine.resolve(game, combat, cast, collector).valid
    assert modifiers_for(combat, ally.id).ac_bonus == 2

    while combat.active_actor() != goblin.id:
        engine.advance_turn(game, combat, collector)
    collector.drain()
    attack = AttackProposal(actor_id=goblin.id, target_id=ally.id)
    assert engine.resolve(game, combat, attack, collector).valid

    resolved = _last(collector, "attack_resolved").payload
    assert resolved["target_ac"] == effective_ac(
        ally, modifiers=modifiers_for(combat, ally.id)
    )
    assert resolved["target_ac"] == ally.armor_class + 2


def test_expeditious_retreat_adds_thirty_feet_speed() -> None:
    """SRD 5.2 expeditious retreat: a bonus-action self concentration buff
    adding 30 feet to the movement budget on the caster's next turn."""
    from domain.rules.effects import speed_bonus, speed_doubled

    ruleset = load_srd_ruleset()
    wizard = _wizard(level=3)
    wizard.prepare_spells(["fire_bolt"], ["expeditious_retreat"])
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        _seed_with_rolls([20, 1]), wizard, goblin, first=wizard, ruleset=ruleset
    )
    cast = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="expeditious_retreat",
        target_id=wizard.id,
        slot_level=1,
    )
    assert engine.resolve(game, combat, cast, collector).valid
    assert combat.economy.bonus_action_taken is True
    assert combat.economy.action_taken is False
    assert speed_bonus(combat, wizard.id) == 30
    assert speed_doubled(combat, wizard.id) is False

    engine.advance_turn(game, combat, collector)  # wizard's turn ends
    engine.advance_turn(game, combat, collector)  # goblin's turn ends
    assert combat.active_actor() == wizard.id
    assert combat.economy.movement_budget_ft == wizard.speed_ft + 30


# --- cylinder AoE template (spell-vocabulary-growth Task 3) -----------------------


def test_cylinder_spell_rows_match_srd() -> None:
    """SRD 5.2 cylinder spells: flame strike, ice storm, and stinking
    cloud are active rows on the cylinder template with their save and
    damage shapes (stinking cloud carries the poisoned condition rider)."""
    ruleset = load_srd_ruleset()
    expected = {
        # spell_id: (level, aoe, save, success, dice, type, scaling,
        #             condition, rounds, concentration, classes)
        "flame_strike": (
            5, "cylinder(10)", "dex", "half", (4, 6), "fire",
            "slot_level", "", 0, False, {"cleric"},
        ),
        "ice_storm": (
            4, "cylinder(20)", "dex", "half", (2, 8), "bludgeoning",
            "slot_level", "", 0, False, {"wizard"},
        ),
        "stinking_cloud": (
            3, "cylinder(20)", "con", "none", (0, 0), "",
            "none", "poisoned", 10, True, {"wizard"},
        ),
    }
    for spell_id, values in expected.items():
        spell = ruleset.spell(spell_id)
        assert not spell.is_deferred, spell_id
        assert spell.effect == "aoe_save_damage", spell_id
        assert (
            spell.level,
            spell.aoe,
            spell.save_ability,
            spell.save_success,
            (spell.damage_die_count, spell.damage_die_size),
            spell.damage_type,
            spell.scaling,
            spell.condition,
            spell.duration_rounds,
            spell.concentration,
            set(spell.classes),
        ) == values, spell_id


def test_flame_strike_saves_and_damages_the_cylinder() -> None:
    """SRD 5.2 flame strike (cylinder 10 ft): each creature in the
    cylinder makes a Dex save, taking 4d6 fire (half on a success); a
    creature 15 ft from the origin is outside the cylinder."""
    ruleset = load_srd_ruleset()
    spell = ruleset.spell("flame_strike")
    assert spell.aoe == "cylinder(10)"
    cleric = _cleric(level=9)  # WIS 16, prof +4 -> DC 15; one 5th slot
    cleric.prepare_spells(["sacred_flame"], ["flame_strike"])
    goblins = [_goblin(hp=100) for _ in range(4)]
    for index, goblin in enumerate(goblins):
        goblin.name = f"Goblin {index + 1}"
    # Default spawns put enemies at (1,0)..(1,3); the cylinder centered on
    # goblin 1's square (1,0) reaches y=0..2 (0/5/10 ft), not y=3 (15 ft).
    seed = 0
    for candidate in range(200_000):
        roller = DiceRoller(seed=candidate)
        for _ in range(5):  # five initiative d20s
            roller.roll_d20()
        if roller.roll_d20().natural + 2 >= 15:  # goblin 1 (Dex +2) must fail
            continue
        roller.roll(4, 6)  # goblin 1's 4d6 damage
        if roller.roll_d20().natural + 2 < 15:  # goblin 2 must succeed
            continue
        seed = candidate
        break
    else:
        pytest.fail("no seed with flame_strike fail then success")
    game, engine, combat, collector = _scene(
        seed, cleric, *goblins, first=cleric, ruleset=ruleset
    )
    proposal = SpellCastProposal(
        actor_id=cleric.id,
        spell_id="flame_strike",
        slot_level=5,
        target_id=goblins[0].id,
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    saves = [e for e in collector.events if e.event_type == "spell_save_resolved"]
    assert [str(e.payload["character_id"]) for e in saves] == [
        str(goblin.id) for goblin in goblins[:3]
    ]
    assert all(e.payload["ability"] == "dex" and e.payload["dc"] == 15 for e in saves)
    assert [e.payload["success"] for e in saves][:2] == [False, True]
    mirror = DiceRoller(seed=seed)
    for _ in range(5):
        mirror.roll_d20()
    expected_hp = {}
    for goblin in goblins[:3]:
        natural = mirror.roll_d20().natural
        damage = mirror.roll(4, 6).total
        expected_hp[goblin.id] = 100 - (
            damage // 2 if natural + 2 >= 15 else damage
        )
    assert expected_hp[goblins[0].id] < 100
    assert {
        goblin.id: game.characters[goblin.id].hit_points.current
        for goblin in goblins[:3]
    } == expected_hp
    assert game.characters[goblins[3].id].hit_points.current == 100
    damaged = {
        str(e.payload["character_id"])
        for e in collector.events
        if e.event_type == "damage_applied"
    }
    assert damaged == {str(goblin.id) for goblin in goblins[:3]}


def test_stinking_cloud_poisons_failed_saves_in_the_cylinder() -> None:
    """SRD 5.2 stinking cloud (cylinder 20 ft, Con save): a failed save is
    poisoned for 10 rounds, a made save is unaffected, and the row deals
    no damage; a creature 25 ft from the origin is outside the cylinder."""
    ruleset = load_srd_ruleset()
    spell = ruleset.spell("stinking_cloud")
    assert spell.aoe == "cylinder(20)"
    assert spell.condition == "poisoned"
    wizard = _wizard(level=5)  # INT 16, prof +3 -> DC 14; one 3rd slot
    wizard.prepare_spells(["fire_bolt"], ["stinking_cloud"])
    goblins = [_goblin(hp=60) for _ in range(6)]
    for index, goblin in enumerate(goblins):
        goblin.name = f"Goblin {index + 1}"
    # Enemies at (1,0)..(1,5); cylinder centered on goblin 1 reaches y=4
    # (20 ft) and excludes y=5 (25 ft).
    seed = 0
    for candidate in range(200_000):
        roller = DiceRoller(seed=candidate)
        for _ in range(7):  # seven initiative d20s
            roller.roll_d20()
        if roller.roll_d20().natural >= 14:  # goblin 1 (Con +0) must fail
            continue
        if roller.roll_d20().natural < 14:  # goblin 2 must succeed
            continue
        seed = candidate
        break
    else:
        pytest.fail("no seed with stinking_cloud fail then success")
    game, engine, combat, collector = _scene(
        seed, wizard, *goblins, first=wizard, ruleset=ruleset
    )
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="stinking_cloud",
        slot_level=3,
        target_id=goblins[0].id,
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    saves = [e for e in collector.events if e.event_type == "spell_save_resolved"]
    assert len(saves) == 5
    assert all(e.payload["ability"] == "con" and e.payload["dc"] == 14 for e in saves)
    assert [e.payload["success"] for e in saves][:2] == [False, True]
    failed = game.characters[goblins[0].id]
    made = game.characters[goblins[1].id]
    outside = game.characters[goblins[5].id]
    assert failed.has_condition(ConditionType.POISONED)
    assert failed.conditions[0].rounds_remaining == 10
    assert not made.has_condition(ConditionType.POISONED)
    assert not outside.has_condition(ConditionType.POISONED)
    assert not any(e.event_type == "damage_applied" for e in collector.events)
    assert wizard.concentrating_on == "stinking_cloud"


def test_flesh_to_stone_staged_saves_commit_petrified() -> None:
    """SRD 5.2 flesh to stone: a failed initial Con save restrains the
    target; three failed end-of-turn Con saves turn it to stone (petrified),
    removing restrained and leaving the caster's concentration held."""
    ruleset = load_srd_ruleset()
    wizard = _wizard(level=11)
    wizard.prepare_spells(["fire_bolt"], ["flesh_to_stone"])
    goblin = _goblin(hp=60)
    # Two initiative d20s, the initial save, then three staged saves; the
    # goblin's Con is +0 and the wizard's DC is 15, so <= 14 fails.
    seed = 0
    for candidate in range(200_000):
        roller = DiceRoller(seed=candidate)
        for _ in range(2):
            roller.roll_d20()
        if roller.roll_d20().natural >= 15:
            continue
        if any(roller.roll_d20().natural >= 15 for _ in range(3)):
            continue
        seed = candidate
        break
    else:
        pytest.fail("no seed with four failed flesh_to_stone saves")
    game, engine, combat, collector = _scene(
        seed, wizard, goblin, first=wizard, ruleset=ruleset
    )
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="flesh_to_stone",
        slot_level=6,
        target_id=goblin.id,
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    target = game.characters[goblin.id]
    assert target.has_condition(ConditionType.RESTRAINED)
    assert wizard.concentrating_on == "flesh_to_stone"

    for _ in range(3):
        engine.advance_turn(game, combat, collector)  # caster's turn ends
        engine.advance_turn(game, combat, collector)  # target's staged save

    assert not target.has_condition(ConditionType.RESTRAINED)
    assert target.has_condition(ConditionType.PETRIFIED)
    assert goblin.id not in combat.staged_conditions
    saves = [
        e for e in collector.events if e.event_type == "recovery_save_resolved"
    ]
    assert len(saves) == 3
    assert all(e.payload["condition_type"] == "petrified" for e in saves)
    assert all(e.payload["success"] is False for e in saves)
    applied = [
        e for e in collector.events
        if e.event_type == "condition_applied"
        and e.payload["condition_type"] == "petrified"
    ]
    assert len(applied) == 1 and applied[0].payload["source_id"] == str(wizard.id)


def _flesh_to_stone_seed(
    initial_succeeds: bool, stages: tuple[bool, ...]
) -> int:
    """A seed whose stream seats the wizard first (via _scene), gives the
    initial flesh_to_stone save outcome, then each staged end-of-turn Con
    save outcome. Wizard DC 15; goblin Con +0, so 15+ succeeds."""
    for candidate in range(200_000):
        roller = DiceRoller(seed=candidate)
        for _ in range(2):
            roller.roll_d20()  # initiative
        if (roller.roll_d20().natural >= 15) != initial_succeeds:
            continue
        if [
            roller.roll_d20().natural >= 15 for _ in stages
        ] == list(stages):
            return candidate
    raise AssertionError("no seed matched the flesh_to_stone pattern")


def test_flesh_to_stone_frees_target_after_three_successful_saves() -> None:
    """SRD 5.2 flesh to stone: three successful end-of-turn Con saves end
    the progression — restrained is removed with reason "recovered", the
    tracker is dropped, and the target never turns to stone."""
    ruleset = load_srd_ruleset()
    wizard = _wizard(level=11)
    wizard.prepare_spells(["fire_bolt"], ["flesh_to_stone"])
    goblin = _goblin(hp=60)
    seed = _flesh_to_stone_seed(False, (True, True, True))
    game, engine, combat, collector = _scene(
        seed, wizard, goblin, first=wizard, ruleset=ruleset
    )
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="flesh_to_stone",
        slot_level=6,
        target_id=goblin.id,
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    target = game.characters[goblin.id]
    assert target.has_condition(ConditionType.RESTRAINED)

    for _ in range(3):
        engine.advance_turn(game, combat, collector)  # caster's turn ends
        engine.advance_turn(game, combat, collector)  # target's staged save

    assert not target.has_condition(ConditionType.RESTRAINED)
    assert not target.has_condition(ConditionType.PETRIFIED)
    assert goblin.id not in combat.staged_conditions
    saves = [
        e for e in collector.events
        if e.event_type == "recovery_save_resolved"
    ]
    assert len(saves) == 3
    assert all(e.payload["condition_type"] == "petrified" for e in saves)
    assert all(e.payload["success"] is True for e in saves)
    removed = [
        e for e in collector.events if e.event_type == "condition_removed"
    ]
    assert len(removed) == 1
    assert removed[0].payload["condition_type"] == "restrained"
    assert removed[0].payload["reason"] == "recovered"


def test_flesh_to_stone_concentration_break_frees_restrained_not_petrified() -> None:
    """SRD 5.2 flesh to stone (concentration, up to 1 minute): ending
    concentration frees a staged target (restrained removed, tracker
    dropped), but a target already turned to stone stays petrified — the
    committed condition persists until removed (documented deviation; no
    restoration removal is shipped yet)."""
    ruleset = load_srd_ruleset()

    def _play(stages: tuple[bool, ...]):
        wizard = _wizard(level=11)
        wizard.prepare_spells(["fire_bolt"], ["flesh_to_stone"])
        goblin = _goblin(hp=60)
        seed = _flesh_to_stone_seed(False, stages)
        game, engine, combat, collector = _scene(
            seed, wizard, goblin, first=wizard, ruleset=ruleset
        )
        proposal = SpellCastProposal(
            actor_id=wizard.id,
            spell_id="flesh_to_stone",
            slot_level=6,
            target_id=goblin.id,
        )
        assert engine.resolve(game, combat, proposal, collector).valid
        return game, engine, combat, collector, wizard, goblin

    # Staged but uncommitted: one failed save, then the caster is stunned
    # (incapacitated) — concentration breaks and the restrained target frees.
    game, engine, combat, collector, wizard, goblin = _play((False,))
    engine.advance_turn(game, combat, collector)  # caster's turn ends
    engine.advance_turn(game, combat, collector)  # target fails staged save 1
    target = game.characters[goblin.id]
    assert target.has_condition(ConditionType.RESTRAINED)
    assert wizard.concentrating_on == "flesh_to_stone"
    assert engine.apply_condition(
        game,
        combat,
        collector,
        wizard.id,
        ActiveCondition(type=ConditionType.STUNNED),
    ).valid
    assert wizard.concentrating_on is None
    assert not target.has_condition(ConditionType.RESTRAINED)
    assert not target.has_condition(ConditionType.PETRIFIED)
    assert goblin.id not in combat.staged_conditions

    # Committed: three failed saves turn the target to stone; ending
    # concentration afterwards leaves the petrified condition in place.
    game, engine, combat, collector, wizard, goblin = _play(
        (False, False, False)
    )
    for _ in range(3):
        engine.advance_turn(game, combat, collector)
        engine.advance_turn(game, combat, collector)
    target = game.characters[goblin.id]
    assert target.has_condition(ConditionType.PETRIFIED)
    assert engine.apply_condition(
        game,
        combat,
        collector,
        wizard.id,
        ActiveCondition(type=ConditionType.STUNNED),
    ).valid
    assert wizard.concentrating_on is None
    assert target.has_condition(ConditionType.PETRIFIED)
    assert not target.has_condition(ConditionType.RESTRAINED)


# --- effect-modifier layer (effect-modifier design §4-§5) -------------------------


def test_save_buff_bane_penalizes_up_to_three_targets() -> None:
    """SRD 5.2 bane: up to three creatures make Charisma saves; a failed
    save subtracts 1d4 from attack rolls and saving throws while the
    caster concentrates. Fewer than three targets is rejected before the
    slot is spent (shipped all-or-nothing multi-target validation)."""
    ruleset = load_srd_ruleset()
    cleric = _cleric(level=5)  # WIS 16 (+3), prof +3 -> DC 14
    cleric.prepare_spells(["sacred_flame"], ["bane"])
    goblins = [_goblin() for _ in range(3)]
    for index, goblin in enumerate(goblins):
        goblin.name = f"Goblin {index + 1}"
    # Four initiative d20s, then three CHA saves: 5 (fail), 20 (make), 4
    # (fail); goblins have CHA -1 so the totals are 4, 19, 3 against DC 14.
    seed = _seed_after(4, [5, 20, 4])
    game, engine, combat, collector = _scene(
        seed, cleric, *goblins, first=cleric, ruleset=ruleset
    )

    too_few = SpellCastProposal(
        actor_id=cleric.id,
        spell_id="bane",
        slot_level=1,
        target_ids=(goblins[0].id, goblins[1].id),
    )
    assert not engine.resolve(game, combat, too_few, collector).valid
    assert cleric.spell_slots_used == (0,) * 9

    proposal = SpellCastProposal(
        actor_id=cleric.id,
        spell_id="bane",
        slot_level=1,
        target_ids=tuple(goblin.id for goblin in goblins),
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    saves = [e for e in collector.events if e.event_type == "spell_save_resolved"]
    assert [e.payload["success"] for e in saves] == [False, True, False]
    assert all(e.payload["ability"] == "cha" for e in saves)
    assert all(e.payload["dc"] == 14 for e in saves)
    for target in (goblins[0], goblins[2]):
        mods = modifiers_for(combat, target.id)
        assert mods.attack_roll_penalty_die == (1, 4)
        assert mods.save_penalty_die == (1, 4)
    assert active_effects(combat, goblins[1].id) == []
    assert cleric.concentrating_on == "bane"


def test_save_buff_ray_of_enfeeblement_repeat_save_ends_it() -> None:
    """SRD 5.2 ray of enfeeblement: a failed Constitution save gives STR
    attack disadvantage; the target repeats the save at the end of each of
    its turns, and a success removes the effect."""
    ruleset = load_srd_ruleset()
    wizard = _wizard(level=5)  # INT 16 (+3), prof +3 -> DC 14
    wizard.prepare_spells(["fire_bolt"], ["ray_of_enfeeblement"])
    goblin = _goblin(hp=60)
    # Two initiative d20s, the initial CON save 5 (fail), then the
    # end-of-turn CON save 18 (success).
    seed = _seed_after(2, [5, 18])
    game, engine, combat, collector = _scene(
        seed, wizard, goblin, first=wizard, ruleset=ruleset
    )
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="ray_of_enfeeblement",
        slot_level=2,
        target_id=goblin.id,
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    effect = active_effects(combat, goblin.id)[0]
    assert effect.kind == "ray_of_enfeeblement"
    assert effect.save_ability is AbilityType.CONSTITUTION
    assert effect.save_dc == 14
    assert modifiers_for(combat, goblin.id).strength_attack_disadvantage is True

    engine.advance_turn(game, combat, collector)  # wizard -> goblin
    collector.drain()
    engine.advance_turn(game, combat, collector)  # goblin's end-of-turn save
    requested = _last(collector, "recovery_save_requested")
    assert requested.payload["condition_type"] == "ray_of_enfeeblement"
    assert requested.payload["ability"] == "constitution"
    assert requested.payload["dc"] == 14
    resolved = _last(collector, "recovery_save_resolved")
    assert resolved.payload["condition_type"] == "ray_of_enfeeblement"
    assert resolved.payload["dc"] == 14
    assert resolved.payload["success"] is True
    assert active_effects(combat, goblin.id) == []
    assert modifiers_for(combat, goblin.id).strength_attack_disadvantage is False


def test_weapon_attack_true_strike_uses_casting_ability_and_radiant_damage() -> None:
    """SRD 5.2 true strike: one weapon attack using the spellcasting ability
    for attack and damage, dealing radiant damage with cantrip scaling (+1d6
    at character level 5)."""
    ruleset = load_srd_ruleset()
    wizard = _wizard(level=5)  # INT 16 (+3), prof +3 -> spell attack +6
    wizard.equipped_weapon = Weapon(
        weapon_id="longsword",
        name="Longsword",
        damage_die_count=1,
        damage_die_size=8,
        range_ft=5,
        ability=AbilityType.STRENGTH,
        damage_type="slashing",
    )
    wizard.prepare_spells(["true_strike"], [])
    goblin = _goblin(hp=60)
    # Two initiative d20s, then the attack roll 12: 12 + 6 hits AC 13.
    seed = _seed_after(2, [12])
    game, engine, combat, collector = _scene(
        seed, wizard, goblin, first=wizard, ruleset=ruleset
    )
    proposal = SpellCastProposal(
        actor_id=wizard.id, spell_id="true_strike", target_id=goblin.id
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    assert combat.economy.action_taken is True
    attack = _last(collector, "attack_resolved")
    assert attack.payload["attack_bonus"] == 6  # INT +3 + proficiency +3
    assert attack.payload["hit"] is True

    mirror = DiceRoller(seed=seed)
    mirror.roll_d20()
    mirror.roll_d20()  # initiative
    assert mirror.roll_d20().natural == 12
    expected = mirror.roll(1, 8).total + 3 + mirror.roll(1, 6).total
    damage = _last(collector, "damage_applied")
    assert damage.payload["damage_type"] == "radiant"
    assert damage.payload["amount"] == expected
    assert goblin.hit_points.current == 60 - expected


def test_choice_buff_stores_choice_and_applies_it() -> None:
    """The closed per-spell choice is validated before slot spend, stored
    on the active effect, and selects the modifier row: protection_from_energy
    resists the chosen damage type and enhance_ability grants advantage on
    checks with the chosen ability."""
    ruleset = load_srd_ruleset()

    # protection_from_energy: missing choice rejects; "cold" resists cold.
    wizard = _wizard(level=5)
    wizard.prepare_spells(["fire_bolt"], ["protection_from_energy"])
    goblin = _goblin(hp=60)
    game, engine, combat, collector = _scene(
        _seed_with_rolls([15, 3]), wizard, goblin, first=wizard, ruleset=ruleset
    )
    missing = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="protection_from_energy",
        slot_level=3,
        target_id=wizard.id,
    )
    assert not engine.resolve(game, combat, missing, collector).valid
    assert wizard.spell_slots_used == (0,) * 9
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="protection_from_energy",
        slot_level=3,
        target_id=wizard.id,
        choice="cold",
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    effect = active_effects(combat, wizard.id)[0]
    assert effect.kind == "protection_from_energy"
    assert effect.choice == "cold"
    assert modifiers_for(combat, wizard.id).damage_resistances == frozenset(
        {"cold"}
    )
    # Both concentration saves roll natural 20 (CON +1) so the effect holds.
    save_dice = DiceRoller(seed=_seed_with_rolls([20, 20]))
    start = wizard.hit_points.current
    apply_damage_and_drop(
        game, combat, collector, wizard, 10, save_dice, damage_type="cold"
    )
    assert wizard.hit_points.current == start - 5
    apply_damage_and_drop(
        game, combat, collector, wizard, 10, save_dice, damage_type="fire"
    )
    assert wizard.hit_points.current == start - 15

    # enhance_ability: choice "int" grants advantage on INT checks.
    wizard2 = _wizard(level=5)
    wizard2.prepare_spells(["fire_bolt"], ["enhance_ability"])
    goblin2 = _goblin()
    game2, engine2, combat2, collector2 = _scene(
        _seed_with_rolls([15, 3]), wizard2, goblin2, first=wizard2, ruleset=ruleset
    )
    proposal2 = SpellCastProposal(
        actor_id=wizard2.id,
        spell_id="enhance_ability",
        slot_level=2,
        target_id=wizard2.id,
        choice="int",
    )
    assert engine2.resolve(game2, combat2, proposal2, collector2).valid
    effect2 = active_effects(combat2, wizard2.id)[0]
    assert effect2.kind == "enhance_ability"
    assert effect2.choice == "int"
    assert modifiers_for(
        combat2, wizard2.id
    ).check_advantage_abilities == frozenset({AbilityType.INTELLIGENCE})


def test_invisibility_lifecycle_ends_on_attack_and_on_cast() -> None:
    """SRD 5.2 invisibility: the target is invisible until it makes an
    attack roll or casts a spell; the spell ends and the INVISIBLE
    condition is stripped with it."""
    ruleset = load_srd_ruleset()

    # Ends on the target's attack roll.
    wizard = _wizard(level=5)
    wizard.prepare_spells(["fire_bolt"], ["invisibility"])
    fighter = _fighter()
    goblin = _goblin()
    seed = _seed_with_rolls([15])
    game, engine, combat, collector = _scene(
        seed, wizard, fighter, goblin, first=wizard, ruleset=ruleset
    )
    cast = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="invisibility",
        slot_level=2,
        target_id=fighter.id,
    )
    assert engine.resolve(game, combat, cast, collector).valid
    assert fighter.has_condition(ConditionType.INVISIBLE)
    assert wizard.concentrating_on == "invisibility"
    while combat.active_actor() != fighter.id:
        engine.advance_turn(game, combat, collector)
    assert engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=fighter.id, target_id=goblin.id),
        collector,
    ).valid
    assert not fighter.has_condition(ConditionType.INVISIBLE)
    assert active_effects(combat, fighter.id) == []
    assert wizard.concentrating_on is None

    # Ends when the invisible target casts a spell.
    wizard2 = _wizard(level=5)
    wizard2.prepare_spells(["fire_bolt"], ["invisibility"])
    goblin2 = _goblin(hp=60)
    seed2 = _seed_with_rolls([15])
    game2, engine2, combat2, collector2 = _scene(
        seed2, wizard2, goblin2, first=wizard2, ruleset=ruleset
    )
    self_cast = SpellCastProposal(
        actor_id=wizard2.id,
        spell_id="invisibility",
        slot_level=2,
        target_id=wizard2.id,
    )
    assert engine2.resolve(game2, combat2, self_cast, collector2).valid
    assert wizard2.has_condition(ConditionType.INVISIBLE)
    engine2.advance_turn(game2, combat2, collector2)  # wizard -> goblin
    engine2.advance_turn(game2, combat2, collector2)  # goblin -> wizard
    assert combat2.active_actor() == wizard2.id
    bolt = SpellCastProposal(
        actor_id=wizard2.id, spell_id="fire_bolt", target_id=goblin2.id
    )
    assert engine2.resolve(game2, combat2, bolt, collector2).valid
    assert not wizard2.has_condition(ConditionType.INVISIBLE)
    assert active_effects(combat2, wizard2.id) == []
    assert wizard2.concentrating_on is None


# --- restoration and life effects (restoration-life-effects design §5-§6) --------


def test_heal_flat_and_upcast_conformance() -> None:
    """SRD 5.2 heal: a 6th-level action, range 60 ft, restores 70 Hit Points
    (100 in a 9th-level slot: +10 per slot above 6th) and ends blinded,
    charmed, deafened, frightened, paralyzed, and poisoned. Flat healing
    rolls no dice."""
    ruleset = load_srd_ruleset()
    spell = ruleset.spell("heal")
    assert spell.effect == "heal"
    assert spell.level == 6 and spell.casting_time == "action"
    assert spell.range_ft == 60 and spell.scaling == "none"
    assert spell.flat_heal == 70 and spell.flat_heal_per_slot == 10
    listed = (
        ConditionType.BLINDED,
        ConditionType.CHARMED,
        ConditionType.DEAFENED,
        ConditionType.FRIGHTENED,
        ConditionType.PARALYZED,
        ConditionType.POISONED,
    )
    assert spell.ends_conditions == tuple(c.value for c in listed)

    # 6th-level slot: 4 -> 74, the six listed conditions end (stunned stays).
    cleric = _cleric(level=11)
    cleric.prepare_spells(["sacred_flame"], ["heal"])
    ally = _fighter()
    ally.hit_points = HitPoints(current=4, maximum=100)
    for condition in (*listed, ConditionType.STUNNED):
        ally.add_condition(ActiveCondition(type=condition))
    game, engine, combat, collector = _scene(
        _seed_with_rolls([15, 3]), cleric, ally, first=cleric, ruleset=ruleset
    )
    proposal = SpellCastProposal(
        actor_id=cleric.id, spell_id="heal", slot_level=6, target_id=ally.id
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    healing = _last(collector, "healing_applied").payload
    assert healing == {
        "character_id": str(ally.id),
        "amount": 70,
        "hp_before": 4,
        "hp_after": 74,
    }
    assert ally.hit_points.current == 74
    assert not any(ally.has_condition(condition) for condition in listed)
    assert ally.has_condition(ConditionType.STUNNED)
    assert _last(collector, "slot_spent").payload["level"] == 6

    # 9th-level slot: +10 per slot above 6th -> 100 (70 + 3 * 10).
    cleric2 = _cleric(level=17)
    cleric2.prepare_spells(["sacred_flame"], ["heal"])
    ally2 = _fighter()
    ally2.hit_points = HitPoints(current=10, maximum=200)
    game2, engine2, combat2, collector2 = _scene(
        _seed_with_rolls([15, 3]), cleric2, ally2, first=cleric2, ruleset=ruleset
    )
    proposal2 = SpellCastProposal(
        actor_id=cleric2.id, spell_id="heal", slot_level=9, target_id=ally2.id
    )
    assert engine2.resolve(game2, combat2, proposal2, collector2).valid
    assert ally2.hit_points.current == 110
    assert _last(collector2, "healing_applied").payload["amount"] == 100
    assert _last(collector2, "slot_spent").payload["level"] == 9


def test_mass_heal_pool_and_conditions_conformance() -> None:
    """SRD 5.2 mass heal: a 9th-level action, range 60 ft, restores up to 700
    Hit Points among any number of creatures and ends the six conditions.
    Documented deviation: the pool is spent in proposal order up to each
    target's missing Hit Points; the caster's chosen division is not
    modeled."""
    ruleset = load_srd_ruleset()
    spell = ruleset.spell("mass_heal")
    assert spell.effect == "heal" and spell.level == 9
    assert spell.range_ft == 60 and spell.scaling == "none"
    assert spell.heal_pool == 700 and spell.max_targets == -1
    assert spell.ends_conditions == (
        "blinded", "charmed", "deafened", "frightened", "paralyzed", "poisoned",
    )

    cleric = _cleric(level=17)
    cleric.prepare_spells(["sacred_flame"], ["mass_heal"])
    allies = []
    for index, current in enumerate((4, 10, 186, 300), start=1):
        ally = _fighter()
        ally.name = f"Ally {index}"
        ally.hit_points = HitPoints(current=current, maximum=300)
        allies.append(ally)
    allies[2].add_condition(ActiveCondition(type=ConditionType.FRIGHTENED))
    allies[3].add_condition(ActiveCondition(type=ConditionType.POISONED))
    game, engine, combat, collector = _scene(
        _seed_with_rolls([15, 3]), cleric, *allies, first=cleric, ruleset=ruleset
    )
    order = tuple(ally.id for ally in allies)
    proposal = SpellCastProposal(
        actor_id=cleric.id, spell_id="mass_heal", slot_level=9, target_ids=order
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    healing = [
        e.payload for e in collector.events if e.event_type == "healing_applied"
    ]
    # 296 + 290 + 114 = 700; the fourth target gets a zero grant and still
    # has its listed condition ended.
    assert [payload["character_id"] for payload in healing] == [
        str(target) for target in order[:3]
    ]
    assert [payload["amount"] for payload in healing] == [296, 290, 114]
    assert [ally.hit_points.current for ally in allies] == [300, 300, 300, 300]
    assert not allies[2].has_condition(ConditionType.FRIGHTENED)
    assert not allies[3].has_condition(ConditionType.POISONED)
    assert _last(collector, "slot_spent").payload["level"] == 9


def test_power_word_heal_conformance() -> None:
    """SRD 5.2 power word heal: a 9th-level action, range 60 ft, one creature
    regains all Hit Points and charmed, frightened, paralyzed, stunned end.
    Documented deviation: the Prone reaction stand-up is not modeled."""
    ruleset = load_srd_ruleset()
    spell = ruleset.spell("power_word_heal")
    assert spell.effect == "heal" and spell.level == 9
    assert spell.range_ft == 60 and spell.heal_to_max is True
    listed = (
        ConditionType.CHARMED,
        ConditionType.FRIGHTENED,
        ConditionType.PARALYZED,
        ConditionType.STUNNED,
    )
    assert spell.ends_conditions == tuple(c.value for c in listed)

    cleric = _cleric(level=17)
    cleric.prepare_spells(["sacred_flame"], ["power_word_heal"])
    ally = _fighter()
    ally.hit_points = HitPoints(current=3, maximum=50)
    for condition in (*listed, ConditionType.POISONED):
        ally.add_condition(ActiveCondition(type=condition))
    game, engine, combat, collector = _scene(
        _seed_with_rolls([15, 3]), cleric, ally, first=cleric, ruleset=ruleset
    )
    proposal = SpellCastProposal(
        actor_id=cleric.id,
        spell_id="power_word_heal",
        slot_level=9,
        target_id=ally.id,
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    assert ally.hit_points.current == 50
    assert _last(collector, "healing_applied").payload["amount"] == 47
    assert not any(ally.has_condition(condition) for condition in listed)
    assert ally.has_condition(ConditionType.POISONED)


def test_regenerate_dice_conformance() -> None:
    """SRD 5.2 regenerate: a 7th-level action, touch range, 4d8 + 15 Hit
    Points (no spellcasting-ability modifier) and no upcast dice scaling;
    the 4d8 share the seeded stream. Documented deviation: only the
    immediate healing ships, not the one-hour riders."""
    ruleset = load_srd_ruleset()
    spell = ruleset.spell("regenerate")
    assert spell.effect == "heal" and spell.level == 7
    assert spell.range_ft == 5 and spell.casting_time == "action"
    assert (spell.damage_die_count, spell.damage_die_size) == (4, 8)
    assert spell.heal_dice_bonus == 15
    assert spell.heal_uses_caster_modifier is False
    assert spell.scaling == "none"
    assert spell.duration_rounds == 4800

    cleric = _cleric(level=13)  # WIS 16 (+3): must NOT be added to the roll
    cleric.prepare_spells(["sacred_flame"], ["regenerate"])
    ally = _fighter()
    ally.hit_points = HitPoints(current=4, maximum=100)
    seed = _seed_with_rolls([15, 3])
    game, engine, combat, collector = _scene(
        seed, cleric, ally, first=cleric, ruleset=ruleset
    )
    proposal = SpellCastProposal(
        actor_id=cleric.id,
        spell_id="regenerate",
        slot_level=7,
        target_id=ally.id,
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    mirror = DiceRoller(seed=seed)
    mirror.roll_d20()
    mirror.roll_d20()  # the two initiative rolls
    expected = mirror.roll(4, 8).total + 15
    assert _last(collector, "healing_applied").payload["amount"] == expected
    assert ally.hit_points.current == 4 + expected
    assert _last(collector, "slot_spent").payload["level"] == 7


def test_spare_the_dying_conformance() -> None:
    """SRD 5.2 spare the dying: a cantrip action, range 15 ft, stabilizes a
    non-dead 0-HP creature (dropping its death-save tracker and recording
    Stabilized) without spending a slot."""
    ruleset = load_srd_ruleset()
    spell = ruleset.spell("spare_the_dying")
    assert spell.effect == "stabilize" and spell.level == 0
    assert spell.casting_time == "action" and spell.range_ft == 15
    assert spell.scaling == "cantrip"

    cleric = _cleric(level=1)
    cleric.prepare_spells(["spare_the_dying"], [])
    ally = _fighter()
    game, engine, combat, collector = _scene(
        _seed_with_rolls([15, 3]), cleric, ally, first=cleric, ruleset=ruleset
    )
    apply_damage_and_drop(
        game, combat, collector, ally, ally.hit_points.current, dice=DiceRoller(seed=0)
    )
    assert ally.id in combat.dying
    collector.drain()
    proposal = SpellCastProposal(
        actor_id=cleric.id,
        spell_id="spare_the_dying",
        slot_level=0,
        target_id=ally.id,
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    assert ally.id not in combat.dying
    assert ally.hit_points.current == 0
    assert not ally.is_dead()
    assert not any(e.event_type == "slot_spent" for e in collector.events)
    assert combat.economy.action_taken is True
    assert _last(collector, "stabilized").payload["character_id"] == str(ally.id)
    assert _last(collector, "spell_effect_applied").payload["kind"] == "stabilize"


def _dead_ally(game, combat, collector, ally) -> None:
    """Confirm an ally's death after combat started (corpse, no tracker)."""
    apply_damage_and_drop(
        game, combat, collector, ally, ally.hit_points.current, dice=DiceRoller(seed=0)
    )
    confirm_death(game, combat, collector, ally.id)
    collector.drain()


def test_revive_ladder_conformance() -> None:
    """SRD 5.2 revive ladder: revivify (3rd, 1 HP), raise_dead (5th, 1 HP,
    poison neutralized), resurrection (7th, all HP, poison neutralized), and
    true_resurrection (9th, all HP, poison neutralized) each touch a dead
    creature and restore it to life; the revived creature re-enters turn
    order. Documented deviations: casting times are modeled as actions,
    time-since-death/old-age/missing-body clauses are not modeled, and only
    the poisoned condition is ended."""
    ruleset = load_srd_ruleset()
    rows = {
        "revivify": (3, 5, 1, ()),
        "raise_dead": (5, 9, 1, ("poisoned",)),
        "resurrection": (7, 13, 0, ("poisoned",)),
        "true_resurrection": (9, 17, 0, ("poisoned",)),
    }
    for spell_id, (spell_level, caster_level, revive_hp, ends) in rows.items():
        spell = ruleset.spell(spell_id)
        assert spell.effect == "revive", spell_id
        assert spell.level == spell_level, spell_id
        assert spell.casting_time == "action" and spell.range_ft == 5, spell_id
        assert spell.revive_hp == revive_hp, spell_id
        assert spell.ends_conditions == ends, spell_id

        cleric = _cleric(level=caster_level)
        cleric.prepare_spells(["sacred_flame"], [spell_id])
        ally = _fighter()
        ally.name = "Fallen"
        ally.hit_points = HitPoints(current=20, maximum=20)
        ally.add_condition(ActiveCondition(type=ConditionType.POISONED))
        ally.add_condition(ActiveCondition(type=ConditionType.BLINDED))
        goblin = _goblin(hp=60)
        game, engine, combat, collector = _scene(
            _seed_with_rolls([15, 3]), cleric, ally, goblin, first=cleric,
            ruleset=ruleset,
        )
        _dead_ally(game, combat, collector, ally)
        assert ally.is_dead(), spell_id

        proposal = SpellCastProposal(
            actor_id=cleric.id,
            spell_id=spell_id,
            slot_level=spell_level,
            target_id=ally.id,
        )
        assert engine.resolve(game, combat, proposal, collector).valid, spell_id
        expected_hp = revive_hp if revive_hp else 20
        assert not ally.is_dead(), spell_id
        assert ally.hit_points.current == expected_hp, spell_id
        assert _last(collector, "healing_applied").payload == {
            "character_id": str(ally.id),
            "amount": expected_hp,
            "hp_before": 0,
            "hp_after": expected_hp,
        }, spell_id
        assert _last(collector, "spell_effect_applied").payload["kind"] == "revive"
        if "poisoned" in ends:
            assert not ally.has_condition(ConditionType.POISONED), spell_id
        else:
            assert ally.has_condition(ConditionType.POISONED), spell_id
        assert ally.has_condition(ConditionType.BLINDED), spell_id
        assert _last(collector, "slot_spent").payload["level"] == spell_level

        # The revived character re-enters the initiative order.
        assert ally.id not in engine._dead_ids(game, combat), spell_id
        for _ in range(2):
            engine.advance_turn(game, combat, collector)
            if combat.active_actor() == ally.id:
                break
        assert combat.active_actor() == ally.id, spell_id


def test_restoration_condition_choice_conformance() -> None:
    """SRD 5.2 restoration: lesser_restoration (2nd, bonus action, one of
    blinded/deafened/paralyzed/poisoned), greater_restoration (5th, one
    exhaustion level, charmed, or petrified), and remove_curse (3rd, a
    recorded no-op: no curse state exists). Documented deviations: one
    condition per cast, no condition_choice ends the first present condition
    in row order, and a cast with no removable condition is rejected before
    the slot is spent."""
    ruleset = load_srd_ruleset()
    lesser = ruleset.spell("lesser_restoration")
    greater = ruleset.spell("greater_restoration")
    curse = ruleset.spell("remove_curse")
    assert lesser.effect == "restore_condition" and lesser.level == 2
    assert lesser.casting_time == "bonus_action" and lesser.range_ft == 5
    assert lesser.ends_conditions == ("blinded", "deafened", "paralyzed", "poisoned")
    assert greater.effect == "restore_condition" and greater.level == 5
    assert greater.ends_conditions == ("exhausted", "charmed", "petrified")
    assert curse.effect == "remove_curse" and curse.level == 3
    assert set(curse.classes) == {"cleric", "wizard"}

    def _lesser_scene():
        cleric = _cleric(level=3)
        cleric.prepare_spells(["sacred_flame"], ["lesser_restoration"])
        ally = _fighter()
        ally.hit_points = HitPoints(current=20, maximum=20)
        ally.add_condition(ActiveCondition(type=ConditionType.BLINDED))
        ally.add_condition(ActiveCondition(type=ConditionType.POISONED))
        game, engine, combat, collector = _scene(
            _seed_with_rolls([15, 3]), cleric, ally, first=cleric, ruleset=ruleset
        )
        return cleric, ally, game, engine, combat, collector

    # No choice: row order ends blinded; poisoned remains; bonus action used.
    cleric, ally, game, engine, combat, collector = _lesser_scene()
    proposal = SpellCastProposal(
        actor_id=cleric.id,
        spell_id="lesser_restoration",
        slot_level=2,
        target_id=ally.id,
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    assert not ally.has_condition(ConditionType.BLINDED)
    assert ally.has_condition(ConditionType.POISONED)
    assert _last(collector, "condition_removed").payload["condition_type"] == "blinded"
    assert _last(collector, "spell_effect_applied").payload["kind"] == "restore_condition"
    assert combat.economy.bonus_action_taken is True
    assert combat.economy.action_taken is False

    # Explicit condition_choice selects poisoned instead.
    cleric, ally, game, engine, combat, collector = _lesser_scene()
    proposal = SpellCastProposal(
        actor_id=cleric.id,
        spell_id="lesser_restoration",
        slot_level=2,
        target_id=ally.id,
        condition_choice="poisoned",
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    assert ally.has_condition(ConditionType.BLINDED)
    assert not ally.has_condition(ConditionType.POISONED)

    # Unlisted choice and absent condition both reject before the slot.
    cleric, ally, game, engine, combat, collector = _lesser_scene()
    unlisted = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="lesser_restoration",
            slot_level=2,
            target_id=ally.id,
            condition_choice="exhausted",
        ),
        collector,
    )
    assert not unlisted.valid and unlisted.error_code == "invalid_action"
    absent = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="lesser_restoration",
            slot_level=2,
            target_id=ally.id,
            condition_choice="paralyzed",
        ),
        collector,
    )
    assert not absent.valid and absent.error_code == "invalid_target"
    assert cleric.spell_slots_used == (0,) * 9
    assert ally.has_condition(ConditionType.BLINDED)
    assert ally.has_condition(ConditionType.POISONED)

    # greater_restoration decrements exhaustion by one level (3 -> 2).
    cleric2 = _cleric(level=9)
    cleric2.prepare_spells(["sacred_flame"], ["greater_restoration"])
    ally2 = _fighter()
    ally2.add_condition(
        ActiveCondition(type=ConditionType.EXHAUSTED, exhaustion_level=3)
    )
    game2, engine2, combat2, collector2 = _scene(
        _seed_with_rolls([15, 3]), cleric2, ally2, first=cleric2, ruleset=ruleset
    )
    proposal2 = SpellCastProposal(
        actor_id=cleric2.id,
        spell_id="greater_restoration",
        slot_level=5,
        target_id=ally2.id,
    )
    assert engine2.resolve(game2, combat2, proposal2, collector2).valid
    assert ally2.has_condition(ConditionType.EXHAUSTED)
    assert find(ally2, ConditionType.EXHAUSTED).exhaustion_level == 2
    removed = _last(collector2, "condition_removed").payload
    assert removed["condition_type"] == "exhausted"
    assert removed["exhaustion_level"] == 3
    applied = _last(collector2, "condition_applied").payload
    assert applied["condition_type"] == "exhausted"
    assert applied["source_id"] is None and applied["exhaustion_level"] == 2

    # greater_restoration also removes petrified.
    cleric3 = _cleric(level=9)
    cleric3.prepare_spells(["sacred_flame"], ["greater_restoration"])
    ally3 = _fighter()
    ally3.add_condition(ActiveCondition(type=ConditionType.PETRIFIED))
    game3, engine3, combat3, collector3 = _scene(
        _seed_with_rolls([15, 3]), cleric3, ally3, first=cleric3, ruleset=ruleset
    )
    proposal3 = SpellCastProposal(
        actor_id=cleric3.id,
        spell_id="greater_restoration",
        slot_level=5,
        target_id=ally3.id,
    )
    assert engine3.resolve(game3, combat3, proposal3, collector3).valid
    assert not ally3.has_condition(ConditionType.PETRIFIED)

    # remove_curse is a recorded no-op; no condition is stripped.
    cleric4 = _cleric(level=5)
    cleric4.prepare_spells(["sacred_flame"], ["remove_curse"])
    ally4 = _fighter()
    ally4.add_condition(ActiveCondition(type=ConditionType.BLINDED))
    game4, engine4, combat4, collector4 = _scene(
        _seed_with_rolls([15, 3]), cleric4, ally4, first=cleric4, ruleset=ruleset
    )
    proposal4 = SpellCastProposal(
        actor_id=cleric4.id,
        spell_id="remove_curse",
        slot_level=3,
        target_id=ally4.id,
    )
    assert engine4.resolve(game4, combat4, proposal4, collector4).valid
    assert ally4.has_condition(ConditionType.BLINDED)
    assert not any(
        e.event_type == "condition_removed" for e in collector4.events
    )
    assert _last(collector4, "spell_effect_applied").payload["kind"] == "remove_curse"


def test_false_life_and_aid_conformance() -> None:
    """SRD 5.2 false life (1st-level action, self, 2d4+4 temporary HP, +5
    per slot above 1st) and aid (2nd-level action, range 30 ft, up to three
    creatures gain +5 to Hit Point maximum and current Hit Points, +5 per
    slot above 2nd, for 8 hours). Documented deviations: false_life's
    duration is not ticked and the larger temporary pool is kept; aid's
    bonus is combat-scoped and targets only the caster's side."""
    ruleset = load_srd_ruleset()
    false_life = ruleset.spell("false_life")
    aid = ruleset.spell("aid")
    assert false_life.effect == "temp_hp" and false_life.level == 1
    assert false_life.casting_time == "action" and false_life.range_ft == 0
    assert (false_life.temp_hp_die_count, false_life.temp_hp_die_size) == (2, 4)
    assert false_life.temp_hp_bonus == 4 and false_life.temp_hp_per_slot == 5
    assert false_life.duration_rounds == 600
    assert aid.effect == "hp_bonus" and aid.level == 2
    assert aid.casting_time == "action" and aid.range_ft == 30
    assert aid.max_targets == 3 and aid.hp_bonus == 5
    assert aid.hp_bonus_per_slot == 5 and aid.duration_rounds == 4800

    def _cast_false_life(wizard_level: int, slot_level: int) -> None:
        wizard = _wizard(level=wizard_level)
        wizard.prepare_spells(["fire_bolt"], ["false_life"])
        goblin = _goblin(hp=60)
        seed = _seed_with_rolls([15, 3])
        game, engine, combat, collector = _scene(
            seed, wizard, goblin, first=wizard, ruleset=ruleset
        )
        proposal = SpellCastProposal(
            actor_id=wizard.id, spell_id="false_life", slot_level=slot_level
        )
        assert engine.resolve(game, combat, proposal, collector).valid
        mirror = DiceRoller(seed=seed)
        mirror.roll_d20()
        mirror.roll_d20()  # the two initiative rolls
        expected = mirror.roll(2, 4).total + 4 + 5 * (slot_level - 1)
        assert wizard.hit_points.temporary == expected
        assert wizard.hit_points.current == 6 * wizard_level
        assert _last(collector, "spell_effect_applied").payload["kind"] == "temp_hp"
        assert _last(collector, "slot_spent").payload["level"] == slot_level

    _cast_false_life(1, 1)
    _cast_false_life(3, 2)

    # aid: +5 to max and current for up to three allies, combat-scoped.
    cleric = _cleric(level=3)
    cleric.prepare_spells(["sacred_flame"], ["aid"])
    allies = []
    for index, (current, maximum) in enumerate(((4, 20), (20, 20), (1, 5)), start=1):
        ally = _fighter()
        ally.name = f"Ally {index}"
        ally.hit_points = HitPoints(current=current, maximum=maximum)
        allies.append(ally)
    game, engine, combat, collector = _scene(
        _seed_with_rolls([15, 3]), cleric, *allies, first=cleric, ruleset=ruleset
    )
    proposal = SpellCastProposal(
        actor_id=cleric.id,
        spell_id="aid",
        slot_level=2,
        target_ids=tuple(ally.id for ally in allies),
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    assert [(ally.hit_points.current, ally.hit_points.maximum) for ally in allies] == [
        (9, 25),
        (25, 25),
        (6, 10),
    ]
    for ally in allies:
        bonus = combat.hp_bonuses[ally.id]
        assert bonus.spell_id == "aid" and bonus.bonus == 5
        assert bonus.rounds_remaining == 4800
    assert [
        e.payload["kind"]
        for e in collector.events
        if e.event_type == "spell_effect_applied"
    ] == ["hp_bonus"] * 3

    # Upcast aid: +10 (+5 base, +5 for a 3rd-level slot).
    cleric2 = _cleric(level=5)
    cleric2.prepare_spells(["sacred_flame"], ["aid"])
    ally2 = _fighter()
    ally2.hit_points = HitPoints(current=10, maximum=20)
    game2, engine2, combat2, collector2 = _scene(
        _seed_with_rolls([15, 3]), cleric2, ally2, first=cleric2, ruleset=ruleset
    )
    proposal2 = SpellCastProposal(
        actor_id=cleric2.id,
        spell_id="aid",
        slot_level=3,
        target_ids=(ally2.id,),
    )
    assert engine2.resolve(game2, combat2, proposal2, collector2).valid
    assert (ally2.hit_points.current, ally2.hit_points.maximum) == (20, 30)
    assert combat2.hp_bonuses[ally2.id].bonus == 10

    # More than three targets is rejected before the slot is spent.
    extra = []
    for index in range(4):
        ally = _fighter()
        ally.name = f"Ally {index + 1}"
        extra.append(ally)
    cleric3 = _cleric(level=3)
    cleric3.prepare_spells(["sacred_flame"], ["aid"])
    game3, engine3, combat3, collector3 = _scene(
        _seed_with_rolls([15, 3]), cleric3, *extra, first=cleric3, ruleset=ruleset
    )
    too_many = SpellCastProposal(
        actor_id=cleric3.id,
        spell_id="aid",
        slot_level=2,
        target_ids=tuple(ally.id for ally in extra),
    )
    result = engine3.resolve(game3, combat3, too_many, collector3)
    assert not result.valid and result.error_code == "invalid_action"
    assert cleric3.spell_slots_used == (0,) * 9
    assert combat3.hp_bonuses == {}
    assert all(ally.hit_points.maximum == 12 for ally in extra)


# --- reaction-cast spells (reaction-economy completion §3) ----------------------


def test_shield_conformance() -> None:
    """SRD 5.2 shield: reaction when hit by an attack roll or targeted by
    Magic Missile; +5 AC until the start of your next turn, including against
    the triggering attack, and no damage from Magic Missile."""
    ruleset = load_srd_ruleset()
    shield_row = ruleset.spell("shield")
    assert shield_row.casting_time == "reaction"
    assert shield_row.effect == "buff" and shield_row.buff_kind == "shield"
    assert shield_row.until_turn_start is True
    assert shield_row.duration_rounds == 0

    # A goblin attack roll of 13 (+1 = 14) hits the wizard's AC 12; shield's
    # +5 raises AC to 17 and turns the hit into a miss.
    wizard = _wizard(level=1)  # AC 12, hp 6
    wizard.prepare_spells(["fire_bolt"], ["shield"])
    goblin = _goblin()
    seed = _seed_after(2, [13])
    game, engine, combat, collector = _scene(
        seed, wizard, goblin, first=goblin, ruleset=ruleset
    )
    result = engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=goblin.id, target_id=wizard.id),
        collector,
    )
    assert result.valid, result.reason
    assert isinstance(combat.suspended_resolution, SuspendedWeaponAttack)
    assert combat.pending_reactions == [
        ReactionSpellTrigger(
            actor_id=wizard.id, spell_id="shield", source_id=goblin.id
        )
    ]
    trigger = combat.pending_reactions[0]
    answer = engine.answer_reaction(
        game,
        combat,
        trigger,
        collector,
        take=True,
        proposal=build_reaction_proposal(trigger, ruleset),
    )
    assert answer.valid, answer.reason
    assert combat.suspended_resolution is None
    resolved = _last(collector, "attack_resolved").payload
    assert resolved["roll"] == 13
    assert resolved["total"] == 14
    assert resolved["target_ac"] == 17  # AC 12 + shield's +5
    assert resolved["hit"] is False
    assert not any(e.event_type == "damage_applied" for e in collector.events)
    assert wizard.hit_points.current == 6
    assert modifiers_for(combat, wizard.id).ac_bonus == 5
    assert wizard.spell_slots_used[0] == 1
    assert combat.can_take_reaction(wizard.id) is False

    # The +5 AC lasts exactly until the start of the caster's next turn.
    engine.advance_turn(game, combat, collector)  # goblin -> wizard
    assert combat.active_actor() == wizard.id
    assert modifiers_for(combat, wizard.id).ac_bonus == 0
    assert active_effects(combat, wizard.id) == []

    # Magic Missile: taking shield negates that cast's damage to the warded
    # target (the caster's slot is still spent).
    caster = _wizard(level=1)
    caster.prepare_spells(["fire_bolt"], ["magic_missile"])
    shielded = _wizard(level=1)
    shielded.name = "Shielded"
    shielded.prepare_spells(["fire_bolt"], ["shield"])
    shielded.character_type = CharacterType.MONSTER
    game2, engine2, combat2, collector2 = _scene(
        _seed_with_rolls([15, 3]),
        caster,
        shielded,
        first=caster,
        ruleset=ruleset,
    )
    cast = engine2.resolve(
        game2,
        combat2,
        SpellCastProposal(
            actor_id=caster.id,
            spell_id="magic_missile",
            slot_level=1,
            target_id=shielded.id,
        ),
        collector2,
    )
    assert cast.valid, cast.reason
    assert isinstance(combat2.suspended_resolution, SuspendedSpellCast)
    assert combat2.suspended_resolution.phase == "shield"
    assert not any(e.event_type == "damage_applied" for e in collector2.events)
    trigger2 = combat2.pending_reactions[0]
    assert (trigger2.actor_id, trigger2.spell_id) == (shielded.id, "shield")
    answer2 = engine2.answer_reaction(
        game2,
        combat2,
        trigger2,
        collector2,
        take=True,
        proposal=build_reaction_proposal(trigger2, ruleset),
    )
    assert answer2.valid, answer2.reason
    assert not any(e.event_type == "damage_applied" for e in collector2.events)
    assert shielded.hit_points.current == 6
    assert shielded.spell_slots_used[0] == 1
    assert caster.spell_slots_used[0] == 1
    assert modifiers_for(combat2, shielded.id).ac_bonus == 5


def test_counterspell_conformance() -> None:
    """SRD 5.2 counterspell: reaction when a creature within 60 ft casts a
    spell; the caster makes a Constitution save against the counterspeller's
    spell save DC. On a failure the spell dissipates with no effect, the
    action is wasted and its slot is not expended; on a success the spell
    resolves (the counterspell's reaction and slot stay spent)."""
    ruleset = load_srd_ruleset()
    row = ruleset.spell("counterspell")
    assert row.casting_time == "reaction"
    assert row.effect == "counter_spell"
    assert row.level == 3 and row.range_ft == 60

    def _play(save_roll: int):
        caster = _wizard(level=5)  # INT 16, prof +3 -> DC 14; CON 12 (+1)
        caster.prepare_spells(["fire_bolt"], ["magic_missile"])
        counter = _wizard(level=5)  # DC 14; one 3rd-level slot
        counter.name = "Counter"
        counter.prepare_spells(["fire_bolt"], ["counterspell"])
        counter.character_type = CharacterType.MONSTER
        goblin = _goblin(hp=30)
        seed = _seed_after(3, [save_roll])  # 3 initiative rolls, then the save
        game, engine, combat, collector = _scene(
            seed, caster, counter, goblin, first=caster, ruleset=ruleset
        )
        result = engine.resolve(
            game,
            combat,
            SpellCastProposal(
                actor_id=caster.id,
                spell_id="magic_missile",
                slot_level=1,
                target_id=goblin.id,
            ),
            collector,
        )
        assert result.valid, result.reason
        assert isinstance(combat.suspended_resolution, SuspendedSpellCast)
        assert combat.suspended_resolution.phase == "counterspell"
        assert combat.economy.action_taken is True
        # Paused before slot spend and before any damage lands.
        assert caster.spell_slots_used == (0,) * 9
        assert not any(e.event_type == "damage_applied" for e in collector.events)
        trigger = combat.pending_reactions[0]
        assert trigger.actor_id == counter.id
        assert trigger.spell_id == "counterspell"
        assert trigger.source_spell_id == "magic_missile"
        answer = engine.answer_reaction(
            game,
            combat,
            trigger,
            collector,
            take=True,
            proposal=build_reaction_proposal(trigger, ruleset),
        )
        assert answer.valid, answer.reason
        assert combat.suspended_resolution is None
        save = _last(collector, "spell_save_resolved").payload
        assert save == {
            "character_id": str(caster.id),
            "spell_id": "counterspell",
            "ability": "con",
            "total": save_roll + 1,
            "dc": 14,
            "success": save_roll + 1 >= 14,
        }
        # The counterspell always spends its reaction and 3rd-level slot.
        assert combat.can_take_reaction(counter.id) is False
        assert counter.spell_slots_used[2] == 1
        return caster, counter, goblin, combat, collector

    # Failed save (5 + 1 = 6 < DC 14): countered, slot preserved, action wasted.
    caster, counter, goblin, combat, collector = _play(5)
    assert caster.spell_slots_used == (0,) * 9
    assert combat.economy.action_taken is True
    assert goblin.hit_points.current == 30
    assert not any(e.event_type == "damage_applied" for e in collector.events)
    assert _last(collector, "spell_countered").payload == {
        "caster_id": str(caster.id),
        "spell_id": "magic_missile",
        "counterspeller_id": str(counter.id),
    }

    # Made save (18 + 1 = 19 >= DC 14): the spell resolves and spends its slot.
    caster, counter, goblin, combat, collector = _play(18)
    assert caster.spell_slots_used[0] == 1
    assert combat.economy.action_taken is True
    assert not any(e.event_type == "spell_countered" for e in collector.events)
    assert goblin.hit_points.current < 30
    assert counter.spell_slots_used[2] == 1
    assert combat.can_take_reaction(counter.id) is False


def test_feather_fall_conformance() -> None:
    """SRD 5.2 feather fall: reaction when you or a creature within 60 ft
    falls; up to five falling creatures slow their descent. The engine has no
    vertical/falling model (documented deviation), so the visible contract is
    the trigger entry point and a 10-round marker on at most five creatures."""
    ruleset = load_srd_ruleset()
    row = ruleset.spell("feather_fall")
    assert row.casting_time == "reaction"
    assert row.effect == "slow_fall"
    assert row.duration_rounds == 10 and row.max_targets == 5
    assert row.range_ft == 60

    wizard = _wizard(level=1)
    wizard.prepare_spells(["fire_bolt"], ["feather_fall"])
    allies = [_fighter() for _ in range(3)]
    for index, ally in enumerate(allies, start=1):
        ally.name = f"Ally {index}"
    goblins = [_goblin() for _ in range(3)]
    for index, goblin in enumerate(goblins, start=1):
        goblin.name = f"Goblin {index}"
    game, engine, combat, collector = _scene(
        _seed_with_rolls([15, 3]),
        wizard,
        *allies,
        *goblins,
        first=wizard,
        ruleset=ruleset,
    )
    falling = (
        wizard.id,
        allies[0].id,
        goblins[0].id,
        allies[1].id,
        goblins[1].id,
        allies[2].id,
        goblins[2].id,
    )
    triggers = engine.raise_fall_trigger(game, combat, collector, falling)
    assert len(triggers) == 1
    trigger = triggers[0]
    assert isinstance(trigger, ReactionSpellTrigger)
    assert (trigger.actor_id, trigger.spell_id) == (wizard.id, "feather_fall")
    assert trigger.falling_ids == falling
    proposal = build_reaction_proposal(trigger, ruleset)
    assert isinstance(proposal, ReactionSpellProposal)
    assert proposal.target_ids == falling[:5]
    result = engine.answer_reaction(
        game, combat, trigger, collector, take=True, proposal=proposal
    )
    assert result.valid, result.reason
    assert wizard.spell_slots_used[0] == 1
    assert combat.can_take_reaction(wizard.id) is False
    for target in falling[:5]:
        effects = active_effects(combat, target)
        assert [
            (effect.spell_id, effect.kind, effect.rounds_remaining)
            for effect in effects
        ] == [("feather_fall", "feather_fall", 10)]
    for target in falling[5:]:
        assert active_effects(combat, target) == []
    applied = [
        e.payload["character_id"]
        for e in collector.events
        if e.event_type == "spell_effect_applied"
    ]
    assert applied == [str(target) for target in falling[:5]]


# --- mobility and teleport row 36: the eleven activated rows --------------------


def test_mobility_spell_rows_match_srd() -> None:
    """SRD 5.2 mobility and teleport rows (row 36): all eleven rows are
    active wizard rows with the transcribed level, casting time, range,
    template, concentration, duration and effect fields."""
    ruleset = load_srd_ruleset()
    expected = {
        # spell_id: (level, casting_time, range_ft, aoe, concentration,
        #            duration_rounds, effect)
        "fly": (3, "action", 5, "", True, 100, "buff"),
        "levitate": (2, "action", 60, "", True, 100, "save_buff"),
        "spider_climb": (2, "action", 5, "", True, 600, "buff"),
        "misty_step": (2, "bonus_action", 0, "", False, 0, "teleport"),
        "dimension_door": (4, "action", 500, "", False, 0, "teleport"),
        "blink": (3, "action", 0, "", False, 10, "buff"),
        "reverse_gravity": (
            7, "action", 100, "cylinder(50)", True, 10, "aoe_save_buff",
        ),
        "telekinesis": (5, "action", 60, "", True, 100, "telekinesis"),
        "floating_disk": (1, "action", 30, "", False, 600, "utility"),
        "knock": (2, "action", 60, "", False, 0, "utility"),
        "rope_trick": (2, "action", 5, "", False, 600, "utility"),
    }
    for spell_id, values in expected.items():
        spell = ruleset.spell(spell_id)
        assert spell.status == "active" and not spell.is_deferred, spell_id
        assert (
            spell.level,
            spell.casting_time,
            spell.range_ft,
            spell.aoe,
            spell.concentration,
            spell.duration_rounds,
            spell.effect,
        ) == values, spell_id
        assert spell.scaling == "none", spell_id
        assert set(spell.classes) == {"wizard"}, spell_id
        assert spell.condition == "", spell_id
        assert (spell.damage_die_count, spell.damage_die_size) == (0, 0)
        assert spell.damage_type == "" and spell.damage_bonus == 0

    fly = ruleset.spell("fly")
    assert (fly.buff_kind, fly.buff_value, fly.buff_value_per_slot) == (
        "fly", 60, 20,
    )
    assert fly.save_ability == "" and fly.save_success == ""
    levitate = ruleset.spell("levitate")
    assert (
        levitate.save_ability,
        levitate.save_success,
        levitate.buff_kind,
        levitate.targets_count,
    ) == ("con", "none", "levitate", 1)
    spider_climb = ruleset.spell("spider_climb")
    assert (spider_climb.buff_kind, spider_climb.buff_value) == (
        "spider_climb", 0,
    )
    assert spider_climb.save_ability == "" and spider_climb.save_success == ""
    misty_step = ruleset.spell("misty_step")
    assert (
        misty_step.teleport_range_ft,
        misty_step.teleport_requires_sight,
        misty_step.teleport_carries_ally,
    ) == (30, True, False)
    dimension_door = ruleset.spell("dimension_door")
    assert (
        dimension_door.teleport_range_ft,
        dimension_door.teleport_requires_sight,
        dimension_door.teleport_carries_ally,
    ) == (500, False, True)
    blink = ruleset.spell("blink")
    assert (blink.buff_kind, blink.buff_value) == ("blink", 0)
    assert blink.save_ability == "" and blink.save_success == ""
    reverse_gravity = ruleset.spell("reverse_gravity")
    assert (
        reverse_gravity.save_ability,
        reverse_gravity.save_success,
        reverse_gravity.buff_kind,
    ) == ("dex", "none", "reverse_gravity")
    telekinesis = ruleset.spell("telekinesis")
    assert (
        telekinesis.save_ability,
        telekinesis.save_success,
        telekinesis.targets_count,
    ) == ("str", "none", 1)
    assert ruleset.spell("floating_disk").ritual is True
    assert ruleset.spell("knock").ritual is False
    assert ruleset.spell("rope_trick").ritual is False


def test_fly_grants_a_60_foot_fly_speed() -> None:
    """SRD 5.2 fly: a 3rd-level touch buff granting a 60-foot Fly Speed for
    concentration (up to 10 minutes); the 2D grid models the fly speed for
    movement and Dash (upcast +20 ft per slot above 3 is a design choice;
    no extra target)."""
    ruleset = load_srd_ruleset()
    wizard = _wizard(level=7)
    wizard.prepare_spells(["fire_bolt"], ["fly"])
    ally = _fighter()
    ally.name = "Ally"
    goblin = _goblin(hp=60)
    seed = _seed_with_rolls([15, 3, 3])
    game, engine, combat, collector = _scene(
        seed, wizard, ally, goblin, first=wizard, ruleset=ruleset
    )
    cast = SpellCastProposal(
        actor_id=wizard.id, spell_id="fly", slot_level=3, target_id=ally.id
    )
    assert engine.resolve(game, combat, cast, collector).valid
    effect = active_effects(combat, ally.id)[0]
    assert (effect.kind, effect.value) == ("fly", 60)
    assert effect.concentration is True and effect.rounds_remaining is None
    assert wizard.concentrating_on == "fly"
    assert movement_modes(combat, ally.id) == frozenset({"walk", "fly"})
    assert effective_speed_ft(combat, ally) == 60

    while combat.active_actor() != ally.id:
        engine.advance_turn(game, combat, collector)
    assert combat.economy.movement_budget_ft == 60

    while combat.active_actor() != wizard.id:
        engine.advance_turn(game, combat, collector)
    upcast = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="fly",
        slot_level=4,
        target_id=ally.id,
    )
    assert engine.resolve(game, combat, upcast, collector).valid
    assert active_effects(combat, ally.id)[0].value == 80
    assert effective_speed_ft(combat, ally) == 80
    while combat.active_actor() != ally.id:
        engine.advance_turn(game, combat, collector)
    assert combat.economy.movement_budget_ft == 80


def test_misty_step_teleports_without_opportunity_attack() -> None:
    """SRD 5.2 misty step: a bonus-action teleport up to 30 feet to an
    unoccupied space you can see — it spends no movement and never provokes
    an opportunity attack, even when leaving an enemy's reach."""
    ruleset = load_srd_ruleset()
    wizard = _wizard(level=3)
    wizard.prepare_spells(["fire_bolt"], ["misty_step"])
    goblin = _goblin(hp=60)
    seed = _seed_with_rolls([15, 3])
    game, engine, combat, collector = _scene(
        seed, wizard, goblin, first=wizard, ruleset=ruleset
    )
    assert combat.positions[wizard.id] == Square(0, 0)
    assert combat.positions[goblin.id] == Square(1, 0)
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="misty_step",
        slot_level=2,
        destination=Square(6, 0),
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid, result.reason
    assert combat.positions[wizard.id] == Square(6, 0)
    assert combat.positions[goblin.id] == Square(1, 0)
    assert combat.economy.bonus_action_taken is True
    assert combat.economy.action_taken is False
    assert combat.economy.movement_used_ft == 0
    assert combat.economy.movement_budget_ft == 30
    assert wizard.spell_slots_used[1] == 1
    assert "opportunity_attack_triggered" not in _types(collector)
    assert combat.pending_reactions == []
    assert _last(collector, "teleported").payload == {
        "character_id": str(wizard.id),
        "spell_id": "misty_step",
        "from_square": {"x": 0, "y": 0},
        "to_square": {"x": 6, "y": 0},
    }


def test_blink_vanishes_and_returns() -> None:
    """SRD 5.2 blink: at the end of each of your turns while the spell
    lasts, roll 1d6; on a 4-6 you vanish to the Ethereal Plane (untargetable
    and unable to target, no opportunity attacks) and return at the start of
    your next turn to the origin square or the nearest open one."""
    ruleset = load_srd_ruleset()
    seed = None
    for candidate in range(200_000):
        roller = DiceRoller(seed=candidate)
        roller.roll_d20()
        roller.roll_d20()  # initiative
        if roller.roll(1, 6).total >= 4:
            seed = candidate
            break
    assert seed is not None, "no seed produced a vanish blink roll"

    wizard = _wizard(level=5)
    wizard.prepare_spells(["fire_bolt"], ["blink"])
    goblin = _goblin(hp=60)
    game, engine, combat, collector = _scene(
        seed, wizard, goblin, first=wizard, ruleset=ruleset
    )
    cast = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="blink",
        slot_level=3,
        target_id=wizard.id,
    )
    assert engine.resolve(game, combat, cast, collector).valid
    effect = active_effects(combat, wizard.id)[0]
    assert (effect.kind, effect.rounds_remaining) == ("blink", 10)
    assert wizard.concentrating_on is None
    collector.drain()

    engine.advance_turn(game, combat, collector)  # wizard's turn ends
    rolled = _last(collector, "blink_rolled").payload
    assert rolled["character_id"] == str(wizard.id)
    assert 4 <= rolled["roll"] <= 6 and rolled["vanished"] is True
    assert combat.vanished[wizard.id] == Square(0, 0)
    assert combat.active_actor() == goblin.id
    rejected = engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=goblin.id, target_id=wizard.id),
        collector,
    )
    assert (rejected.valid, rejected.error_code) == (False, "invalid_target")

    engine.advance_turn(game, combat, collector)  # goblin ends: wizard returns
    assert combat.active_actor() == wizard.id
    assert wizard.id not in combat.vanished
    assert combat.positions[wizard.id] == Square(0, 0)
    assert _last(collector, "blink_returned").payload == {
        "character_id": str(wizard.id),
        "to_square": {"x": 0, "y": 0},
    }


def test_reverse_gravity_grounds_failed_savers() -> None:
    """SRD 5.2 reverse gravity: a 50-foot-radius, 100-foot-range cylinder
    where creatures make a Dexterity save or fall upward (modeled as speed 0
    for the concentration duration) — a successful saver is unaffected."""
    ruleset = load_srd_ruleset()
    wizard = _wizard(level=13)
    wizard.prepare_spells(["fire_bolt"], ["reverse_gravity"])
    goblin = _goblin(hp=60)
    # Two initiative d20s, then a natural 1 DEX save (1 + 2 < DC 16).
    seed = _seed_after(2, [1])
    game, engine, combat, collector = _scene(
        seed, wizard, goblin, first=wizard, ruleset=ruleset
    )
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="reverse_gravity",
        slot_level=7,
        origin=Square(1, 0),
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid, result.reason
    assert wizard.spell_slots_used[6] == 1
    assert wizard.concentrating_on == "reverse_gravity"
    save = _last(collector, "spell_save_resolved").payload
    assert (
        save["character_id"], save["spell_id"], save["ability"],
    ) == (str(goblin.id), "reverse_gravity", "dex")
    assert save["success"] is False
    effect = active_effects(combat, goblin.id)[0]
    assert effect.kind == "reverse_gravity"
    assert effect.modifiers.speed_zero is True
    assert effect.concentration is True and effect.rounds_remaining is None
    assert active_effects(combat, wizard.id) == []  # the caster is excluded
    assert effective_speed_ft(combat, goblin) == 0
    assert movement_modes(combat, goblin.id) == frozenset()

    while combat.active_actor() != goblin.id:
        engine.advance_turn(game, combat, collector)
    assert combat.economy.movement_budget_ft == 0
    blocked = engine.resolve(
        game,
        combat,
        MoveProposal(actor_id=goblin.id, square=Square(2, 0)),
        collector,
    )
    assert (blocked.valid, blocked.error_code) == (False, "action_unavailable")
    assert combat.positions[goblin.id] == Square(1, 0)


def test_telekinesis_push_and_restrain() -> None:
    """SRD 5.2 telekinesis: the target makes a Strength saving throw; on a
    failure the caster moves it up to 30 feet in a direction of choice
    (modeled as a deterministic push directly away) and it is Restrained
    while concentration holds."""
    ruleset = load_srd_ruleset()
    wizard = _wizard(level=9)
    wizard.prepare_spells(["fire_bolt"], ["telekinesis"])
    goblin = _goblin(hp=60)
    # Two initiative d20s (wizard, goblin), then a natural 1 STR save.
    seed = _seed_after(2, [1])
    game, engine, combat, collector = _scene(
        seed, wizard, goblin, first=wizard, ruleset=ruleset
    )
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="telekinesis",
        slot_level=5,
        target_id=goblin.id,
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid, result.reason
    assert wizard.spell_slots_used[4] == 1
    assert wizard.concentrating_on == "telekinesis"
    save = _last(collector, "spell_save_resolved").payload
    assert (save["spell_id"], save["ability"], save["success"]) == (
        "telekinesis", "str", False,
    )
    # Pushed 30 ft directly away from the caster along the east ray.
    assert combat.positions[goblin.id] == Square(7, 0)
    assert _last(collector, "moved").payload == {
        "character_id": str(goblin.id),
        "to_square": {"x": 7, "y": 0},
        "feet": 30,
    }
    applied = _last(collector, "condition_applied").payload
    assert (applied["condition_type"], applied["source_id"]) == (
        "restrained", str(wizard.id),
    )
    assert goblin.has_condition(ConditionType.RESTRAINED)
    assert _last(collector, "spell_effect_applied").payload == {
        "character_id": str(goblin.id),
        "spell_id": "telekinesis",
        "kind": "telekinesis",
    }
    effect = active_effects(combat, goblin.id)[0]
    assert (effect.kind, effect.concentration) == ("telekinesis", True)


def test_utility_mobility_rows_record_utility() -> None:
    """SRD 5.2 floating disc, knock and rope trick are modeled as
    deterministic recorded utility outcomes (kind="utility") with no object,
    lock, door, extradimensional space or sound entity."""
    ruleset = load_srd_ruleset()
    cases = (
        ("floating_disk", 1, True),
        ("knock", 2, False),
        ("rope_trick", 2, False),
    )
    for spell_id, slot_level, ritual in cases:
        wizard = _wizard(level=3)
        wizard.prepare_spells(["fire_bolt"], [spell_id])
        goblin = _goblin(hp=60)
        game, engine, combat, collector = _scene(
            _seed_with_rolls([15, 3]),
            wizard,
            goblin,
            first=wizard,
            ruleset=ruleset,
        )
        proposal = SpellCastProposal(
            actor_id=wizard.id, spell_id=spell_id, slot_level=slot_level
        )
        result = engine.resolve(game, combat, proposal, collector)
        assert result.valid, (spell_id, result.reason)
        assert combat.economy.action_taken is True
        assert wizard.spell_slots_used[slot_level - 1] == 1
        assert wizard.concentrating_on is None
        assert active_effects(combat, wizard.id) == []
        assert ruleset.spell(spell_id).ritual is ritual, spell_id
        assert _last(collector, "spell_cast").payload["target_ids"] == []
        assert _last(collector, "spell_effect_applied").payload == {
            "character_id": str(wizard.id),
            "spell_id": spell_id,
            "kind": "utility",
        }
