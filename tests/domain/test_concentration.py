"""R9 9b Task 9: concentration tracking and its deterministic break paths.

Casting a ``concentration = true`` spell starts concentration (auto-ending a
held one first, ``reason="new_spell"``); damage to the caster triggers a
Constitution save against ``max(10, damage // 2)`` whose failure breaks
concentration (``reason="damage"``); incapacitation or death breaks it
(``reason="incapacitated"``). The hooks fire only when the caster actually
holds a concentration spell. Seeded throughout; no LLM anywhere.
"""

from collections.abc import Sequence
from pathlib import Path

import pytest

from domain.character.abilities import AbilityScores
from domain.character.character import Character, CharacterClass, CharacterType
from domain.character.vitals import HitPoints
from domain.character.weapon import Weapon
from domain.combat.damage import apply_damage_and_drop
from domain.combat.engine import CombatEngine
from domain.common.ids import CampaignId, CharacterId, GameId
from domain.events.collector import EventCollector
from domain.rules.actions.base import AttackProposal, SpellCastProposal
from domain.rules.conditions import ActiveCondition, ConditionType
from domain.rules.dice import DiceRoller
from domain.world.game import Game
from infrastructure.rules.loader import load_ruleset

DATA = Path("data/rules/dnd5e-srd-5.2")


@pytest.fixture(scope="module")
def ruleset():
    return load_ruleset(DATA)


def _payloads(collector: EventCollector, event_type: str) -> list[dict]:
    return [e.payload for e in collector.events if e.event_type == event_type]


def _events(collector: EventCollector, event_type: str) -> list[dict]:
    return _payloads(collector, event_type)


def _wizard(hp: int = 10) -> Character:
    """A level-3 wizard: DC 13, con modifier +1, slots (4, 2, 0, ...)."""
    wizard = Character(
        id=CharacterId.generate(),
        name="Wex",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.WIZARD,
        level=3,
        ability_scores=AbilityScores(
            strength=8,
            dexterity=13,
            constitution=12,
            intelligence=16,
            wisdom=10,
            charisma=10,
        ),
        armor_class=12,
        speed_ft=30,
        hit_points=HitPoints(current=hp, maximum=hp),
    )
    wizard.prepare_spells(
        cantrips=("fire_bolt", "sacred_flame"),
        prepared=("hold_person", "bless"),
    )
    return wizard


def _goblin() -> Character:
    return Character(
        id=CharacterId.generate(),
        name="Goblin",
        character_type=CharacterType.MONSTER,
        character_class=None,
        level=1,
        ability_scores=AbilityScores(
            strength=8,
            dexterity=14,
            constitution=10,
            intelligence=10,
            wisdom=8,
            charisma=8,
        ),
        armor_class=13,
        speed_ft=30,
        hit_points=HitPoints(current=7, maximum=7),
        equipped_weapon=Weapon(
            weapon_id="scimitar",
            name="Scimitar",
            damage_die_count=1,
            damage_die_size=6,
            range_ft=5,
        ),
    )


def _game(*members: Character) -> Game:
    game = Game(
        game_id=GameId.generate(),
        campaign_id=CampaignId.generate(),
        campaign_name="Test",
        seed=1,
    )
    for member in members:
        if member.character_type is CharacterType.MONSTER:
            game.add_enemy(member)
        else:
            game.add_party_member(member)
    return game


def _seed_wizard_first() -> int:
    """A seed whose initiative order seats the wizard before the goblin."""
    for seed in range(100_000):
        roller = DiceRoller(seed=seed)
        w, g = (roller.roll_d20().natural for _ in range(2))
        if w + 1 > g + 2:
            return seed
    raise AssertionError("no seed seats the wizard first")


def _seed_wizard_then(*wanted: int) -> int:
    """A seed seating the wizard first whose following d20s equal `wanted`."""
    for seed in range(1_000_000):
        roller = DiceRoller(seed=seed)
        w, g = (roller.roll_d20().natural for _ in range(2))
        if w + 1 > g + 2 and [roller.roll_d20().natural for _ in wanted] == list(wanted):
            return seed
    raise AssertionError("no seed seats the wizard then rolls the values")


def _mirror_dice(seed: int) -> DiceRoller:
    """A roller advanced past the two initiative rolls of engine.start()."""
    roller = DiceRoller(seed=seed)
    roller.roll_d20()
    roller.roll_d20()
    return roller


def _conc_setup(ruleset, seed: int | None = None, hp: int = 10):
    """Engine + started combat with the level-3 wizard seated first."""
    wizard = _wizard(hp=hp)
    goblin = _goblin()
    game = _game(wizard, goblin)
    dice = DiceRoller(seed=seed if seed is not None else _seed_wizard_first())
    engine = CombatEngine(dice, ruleset=ruleset)
    collector = EventCollector(game_id=game.game_id)
    participants: Sequence[CharacterId] = (*game.party_ids, *game.enemy_ids)
    combat = engine.start(game, participants, collector)
    assert combat.active_actor() == wizard.id
    return engine, combat, collector, game, wizard, goblin


def _bless_proposal(wizard: Character) -> SpellCastProposal:
    # Task 9's buff cast is targetless; Task 10 names bless's allies.
    return SpellCastProposal(actor_id=wizard.id, spell_id="bless", slot_level=1)


def _hold_proposal(wizard: Character, goblin: Character) -> SpellCastProposal:
    return SpellCastProposal(
        actor_id=wizard.id,
        spell_id="hold_person",
        target_id=goblin.id,
        slot_level=2,
    )


# -- data ------------------------------------------------------------------------


def test_bless_row_loads_as_a_concentration_buff(ruleset):
    spell = ruleset.spell("bless")
    assert spell.effect == "buff"
    assert spell.concentration is True
    assert spell.level == 1
    assert spell.casting_time == "action"
    assert spell.range_ft == 30
    assert set(spell.classes) == {"cleric", "wizard"}


# -- starting concentration --------------------------------------------------------


def test_casting_concentration_spell_starts_concentration(ruleset):
    engine, combat, collector, game, wizard, goblin = _conc_setup(ruleset)

    result = engine.resolve(game, combat, _bless_proposal(wizard), collector)

    assert result.valid
    started = _events(collector, "concentration_started")
    assert len(started) == 1
    assert started[0]["character_id"] == str(wizard.id)
    assert started[0]["spell_id"] == "bless"
    assert wizard.concentrating_on == "bless"
    effects = _events(collector, "spell_effect_applied")
    assert effects[-1]["kind"] == "buff"
    assert effects[-1]["character_id"] == str(wizard.id)
    assert effects[-1]["spell_id"] == "bless"
    spent = _events(collector, "slot_spent")
    assert spent == [{"character_id": str(wizard.id), "level": 1, "remaining": 3}]


def test_casting_second_concentration_ends_first(ruleset):
    # The hold_person save fails (5 - 1 = 4 < DC 13) so the condition lands;
    # the wizard then recasts a concentration spell on their next turn.
    seed = _seed_wizard_then(5)
    engine, combat, collector, game, wizard, goblin = _conc_setup(ruleset, seed)
    engine.resolve(game, combat, _hold_proposal(wizard, goblin), collector)
    assert wizard.concentrating_on == "hold_person"
    engine.advance_turn(game, combat, collector)  # the wizard's turn ends
    engine.advance_turn(game, combat, collector)  # the goblin's turn ends
    assert combat.active_actor() == wizard.id

    engine.resolve(game, combat, _bless_proposal(wizard), collector)

    events = collector.events
    assert events[-2].event_type == "concentration_broken"
    assert events[-2].payload["spell_id"] == "hold_person"
    assert events[-2].payload["reason"] == "new_spell"
    assert events[-1].event_type == "concentration_started"
    assert events[-1].payload["spell_id"] == "bless"
    assert wizard.concentrating_on == "bless"
    broken = _events(collector, "concentration_broken")
    assert len(broken) == 1


# -- damage save -------------------------------------------------------------------


def test_damage_save_dc_is_max_of_ten_and_half(ruleset):
    # Two successful con saves: the first vs DC 10 (8 // 2, floored at 10),
    # the second vs DC 15 (30 // 2). Concentration holds through both.
    seed = _seed_wizard_then(9, 14)  # 9 + 1 = 10 >= 10; 14 + 1 = 15 >= 15
    engine, combat, collector, game, wizard, goblin = _conc_setup(
        ruleset,
        seed,
        hp=40,  # survives both hits without dropping
    )
    engine.resolve(game, combat, _bless_proposal(wizard), collector)
    mirror = _mirror_dice(seed)

    apply_damage_and_drop(game, combat, collector, wizard, 8, dice=mirror)
    assert wizard.concentrating_on == "bless"
    apply_damage_and_drop(game, combat, collector, wizard, 30, dice=mirror)
    assert wizard.concentrating_on == "bless"

    saves = _events(collector, "saving_throw_resolved")
    assert [(s["dc"], s["success"]) for s in saves] == [(10, True), (15, True)]
    assert [_events(collector, "concentration_broken")] == [[]]


def test_failed_save_breaks_concentration(ruleset):
    # The con save fails: 4 + 1 = 5 < DC 10.
    seed = _seed_wizard_then(4)
    engine, combat, collector, game, wizard, goblin = _conc_setup(ruleset, seed)
    engine.resolve(game, combat, _bless_proposal(wizard), collector)
    mirror = _mirror_dice(seed)

    apply_damage_and_drop(game, combat, collector, wizard, 8, dice=mirror)

    broken = _events(collector, "concentration_broken")
    assert len(broken) == 1
    assert broken[0]["character_id"] == str(wizard.id)
    assert broken[0]["spell_id"] == "bless"
    assert broken[0]["reason"] == "damage"
    assert wizard.concentrating_on is None
    saves = _events(collector, "saving_throw_resolved")
    assert saves[-1]["dc"] == 10 and saves[-1]["success"] is False


def test_damage_to_a_non_concentrating_caster_rolls_no_save(ruleset):
    seed = _seed_wizard_then(4)
    engine, combat, collector, game, wizard, goblin = _conc_setup(ruleset, seed)
    mirror = _mirror_dice(seed)

    apply_damage_and_drop(game, combat, collector, wizard, 8, dice=mirror)

    assert _events(collector, "saving_throw_requested") == []
    assert _events(collector, "saving_throw_resolved") == []
    assert _events(collector, "concentration_broken") == []
    assert _events(collector, "concentration_started") == []


def test_goblin_attack_runs_the_concentration_save_on_the_engine_path(ruleset):
    # An engine-path proof: the goblin's scimitar hits the concentrating
    # wizard on its turn and the failed con save breaks the bless.
    seed = _seed_goblin_hit_breaks_bless()
    engine, combat, collector, game, wizard, goblin = _conc_setup(ruleset, seed)
    engine.resolve(game, combat, _bless_proposal(wizard), collector)
    engine.advance_turn(game, combat, collector)  # the wizard's turn ends
    assert combat.active_actor() == goblin.id

    engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=goblin.id, target_id=wizard.id),
        collector,
    )

    assert wizard.hit_points.current < wizard.hit_points.maximum
    assert wizard.concentrating_on is None
    broken = _events(collector, "concentration_broken")
    assert broken[-1]["reason"] == "damage"
    assert broken[-1]["spell_id"] == "bless"


def _seed_goblin_hit_breaks_bless() -> int:
    """Wizard first in initiative; the goblin hits, deals < 10 damage, and the
    wizard's con save (DC max(10, damage // 2)) fails."""
    for seed in range(1_000_000):
        roller = DiceRoller(seed=seed)
        w, g = (roller.roll_d20().natural for _ in range(2))
        if not w + 1 > g + 2:
            continue
        attack = roller.roll_d20().natural
        if attack + 2 < 12:  # goblin attack vs the wizard's AC 12
            continue
        damage = roller.roll(1, 6).total + 2
        if damage >= 10:  # the wizard must stay standing
            continue
        save = roller.roll_d20().natural
        if save + 1 >= max(10, damage // 2):
            continue
        return seed
    raise AssertionError("no seed matched the goblin-hit pattern")


# -- incapacitation and death --------------------------------------------------------


def test_incapacitation_breaks_concentration(ruleset):
    engine, combat, collector, game, wizard, goblin = _conc_setup(ruleset)
    engine.resolve(game, combat, _bless_proposal(wizard), collector)
    assert wizard.concentrating_on == "bless"

    result = engine.apply_condition(
        game,
        combat,
        collector,
        wizard.id,
        ActiveCondition(type=ConditionType.STUNNED),
    )

    assert result.valid
    broken = _events(collector, "concentration_broken")
    assert len(broken) == 1
    assert broken[0]["spell_id"] == "bless"
    assert broken[0]["reason"] == "incapacitated"
    assert wizard.concentrating_on is None


def test_death_breaks_concentration(ruleset):
    # Massive damage (30 >= hp 20) kills the wizard outright; the con save
    # succeeds first (14 + 1 = 15 >= DC 15), so death is the break reason.
    seed = _seed_wizard_then(14)
    engine, combat, collector, game, wizard, goblin = _conc_setup(ruleset, seed, hp=20)
    engine.resolve(game, combat, _bless_proposal(wizard), collector)
    mirror = _mirror_dice(seed)

    apply_damage_and_drop(game, combat, collector, wizard, 30, dice=mirror)

    assert wizard.is_dead()
    broken = _events(collector, "concentration_broken")
    assert len(broken) == 1
    assert broken[0]["reason"] == "incapacitated"
    assert broken[0]["spell_id"] == "bless"
    assert wizard.concentrating_on is None
