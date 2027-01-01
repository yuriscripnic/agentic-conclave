"""R9 9b: concentration tracking (Task 9) and the bless buff (Task 10).

Casting a ``concentration = true`` spell starts concentration (auto-ending a
held one first, ``reason="new_spell"``); damage to the caster triggers a
Constitution save against ``max(10, damage // 2)`` whose failure breaks
concentration (``reason="damage"``); incapacitation or death breaks it
(``reason="incapacitated"``). The hooks fire only when the caster actually
holds a concentration spell.

Task 10 adds the bless rider: the cast names a same-side ally on the
proposal (``target_id``; the MVP names one ally); while the caster's
concentration holds, that ally adds a seeded 1d4 to attack rolls and to
saving throws -- never to damage -- and the bonus vanishes the moment
concentration ends. Seeded throughout; no LLM anywhere.
"""

from collections.abc import Sequence
from pathlib import Path

import pytest

from domain.character.abilities import AbilityScores, AbilityType
from domain.character.character import Character, CharacterClass, CharacterType
from domain.character.vitals import HitPoints
from domain.character.weapon import Weapon
from domain.combat.damage import apply_damage_and_drop
from domain.combat.engine import CombatEngine
from domain.common.ids import CampaignId, CharacterId, GameId
from domain.events.collector import EventCollector
from domain.rules.actions.base import (
    ActionEconomy,
    ActionType,
    AttackProposal,
    GenericActionProposal,
    SpellCastProposal,
)
from domain.rules.conditions import ActiveCondition, ConditionType, find
from domain.rules.dice import DiceRoller
from domain.rules.effects import active_effects
from domain.rules.spells import active_blessed
from domain.world.game import Game
from infrastructure.rules.loader import load_ruleset

DATA = Path("data/rules/dnd5e-srd-5.2")


@pytest.fixture(scope="module")
def ruleset():
    return load_ruleset(DATA)


def _payloads(collector: EventCollector, event_type: str) -> list[dict]:
    return [e.payload for e in collector.events if e.event_type == event_type]


def _cleric(hp: int = 10) -> Character:
    """A level-3 cleric: DC 13 (WIS +3), con modifier +1, slots (4, 2, 0, ...)."""
    cleric = Character(
        id=CharacterId.generate(),
        name="Cael",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.CLERIC,
        level=3,
        ability_scores=AbilityScores(
            strength=10,
            dexterity=12,
            constitution=12,
            intelligence=10,
            wisdom=16,
            charisma=10,
        ),
        armor_class=14,
        speed_ft=30,
        hit_points=HitPoints(current=hp, maximum=hp),
    )
    cleric.prepare_spells(
        cantrips=("sacred_flame",),
        prepared=("hold_person", "bless"),
    )
    return cleric


def _fighter() -> Character:
    """A level-3 fighter: STR +2, proficiency +2 (attack bonus +4), AC 16."""
    return Character(
        id=CharacterId.generate(),
        name="Brom",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.FIGHTER,
        level=3,
        ability_scores=AbilityScores(
            strength=14,
            dexterity=10,
            constitution=12,
            intelligence=10,
            wisdom=10,
            charisma=10,
        ),
        armor_class=16,
        speed_ft=30,
        hit_points=HitPoints(current=20, maximum=20),
        equipped_weapon=Weapon(
            weapon_id="longsword",
            name="Longsword",
            damage_die_count=1,
            damage_die_size=8,
            range_ft=5,
        ),
    )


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


def _seed_cleric_first() -> int:
    """A seed whose initiative order seats the cleric before the goblin."""
    for seed in range(100_000):
        roller = DiceRoller(seed=seed)
        cleric, goblin = (roller.roll_d20().natural for _ in range(2))
        if cleric + 1 > goblin + 2:
            return seed
    raise AssertionError("no seed seats the cleric first")


def _rolls_match(roller: DiceRoller, pairs: Sequence[tuple[int, int]]) -> bool:
    """Consume dice for each (die_size, value) pair, True when all match."""
    for size, value in pairs:
        if size == 20:
            if roller.roll_d20().natural != value:
                return False
        else:
            if roller.roll(1, size).total != value:
                return False
    return True


def _seed_cleric_then(*pairs: tuple[int, int]) -> int:
    """A seed seating the cleric first whose next dice match ``pairs``.

    Each pair is (die_size, value): ``(20, n)`` pins a d20 natural and
    ``(4, n)`` pins one of bless's d4s. Pairs are consumed in order after
    the two initiative rolls.
    """
    for seed in range(1_000_000):
        roller = DiceRoller(seed=seed)
        cleric, goblin = (roller.roll_d20().natural for _ in range(2))
        if not cleric + 1 > goblin + 2:
            continue
        if _rolls_match(roller, pairs):
            return seed
    raise AssertionError("no seed matches the pinned rolls")


def _mirror_dice(seed: int) -> DiceRoller:
    """A roller advanced past the two initiative rolls of engine.start()."""
    roller = DiceRoller(seed=seed)
    roller.roll_d20()
    roller.roll_d20()
    return roller


def _seed_trio_first() -> int:
    """A seed seating the cleric before the fighter and the goblin."""
    for seed in range(100_000):
        roller = DiceRoller(seed=seed)
        cleric, fighter, goblin = (roller.roll_d20().natural for _ in range(3))
        if cleric + 1 > fighter and fighter > goblin + 2:
            return seed
    raise AssertionError("no seed seats the cleric first in the trio")


def _seed_trio_then(d4: int, d20: int) -> int:
    """A cleric-first trio whose next rolls are a d4 == ``d4``, then a d20."""
    for seed in range(1_000_000):
        roller = DiceRoller(seed=seed)
        cleric, fighter, goblin = (roller.roll_d20().natural for _ in range(3))
        if not (cleric + 1 > fighter and fighter > goblin + 2):
            continue
        if roller.roll(1, 4).total != d4:
            continue
        if roller.roll_d20().natural != d20:
            continue
        return seed
    raise AssertionError("no seed matches the pinned d4/d20 pair")


def _seed_trio_then_d20s(*wanted: int) -> int:
    """A cleric-first trio whose next d20s equal ``wanted`` (no d4s first)."""
    for seed in range(1_000_000):
        roller = DiceRoller(seed=seed)
        cleric, fighter, goblin = (roller.roll_d20().natural for _ in range(3))
        if not (cleric + 1 > fighter and fighter > goblin + 2):
            continue
        if [roller.roll_d20().natural for _ in wanted] == list(wanted):
            return seed
    raise AssertionError("no seed matches the pinned d20s")


def _mirror_trio_dice(seed: int) -> DiceRoller:
    """A roller advanced past the trio's three initiative rolls."""
    roller = DiceRoller(seed=seed)
    for _ in range(3):
        roller.roll_d20()
    return roller


def _conc_setup(ruleset, seed: int | None = None, hp: int = 10):
    """Engine + started combat with the level-3 cleric seated first."""
    cleric = _cleric(hp=hp)
    goblin = _goblin()
    game = _game(cleric, goblin)
    dice = DiceRoller(seed=seed if seed is not None else _seed_cleric_first())
    engine = CombatEngine(dice, ruleset=ruleset)
    collector = EventCollector(game_id=game.game_id)
    participants: Sequence[CharacterId] = (*game.party_ids, *game.enemy_ids)
    combat = engine.start(game, participants, collector)
    assert combat.active_actor() == cleric.id
    return engine, combat, collector, game, cleric, goblin


def _bless_setup(ruleset, seed: int | None = None):
    """Cleric + fighter ally + goblin, with the cleric seated first."""
    cleric = _cleric()
    fighter = _fighter()
    goblin = _goblin()
    game = _game(cleric, fighter, goblin)
    dice = DiceRoller(seed=seed if seed is not None else _seed_trio_first())
    engine = CombatEngine(dice, ruleset=ruleset)
    collector = EventCollector(game_id=game.game_id)
    participants: Sequence[CharacterId] = (*game.party_ids, *game.enemy_ids)
    combat = engine.start(game, participants, collector)
    assert combat.active_actor() == cleric.id
    return engine, combat, collector, game, cleric, fighter, goblin


def _bless_proposal(caster: Character, target: Character) -> SpellCastProposal:
    # Task 10: the caster names the blessed ally on the proposal (MVP: one).
    return SpellCastProposal(
        actor_id=caster.id,
        spell_id="bless",
        target_id=target.id,
        slot_level=1,
    )


def _hold_proposal(caster: Character, goblin: Character) -> SpellCastProposal:
    return SpellCastProposal(
        actor_id=caster.id,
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
    assert spell.duration_rounds == 10  # 1 minute (SRD)
    # SRD 5.2 bless is cleric/paladin; paladin is not a supported class.
    assert set(spell.classes) == {"cleric"}


# -- starting concentration --------------------------------------------------------


def test_casting_bless_names_the_blessed_ally(ruleset):
    # The buff cast names its ally: SpellCast carries the target, the buff
    # marker lands on the blessed ally (not the caster), and the helper
    # answers accordingly.
    engine, combat, collector, game, cleric, fighter, goblin = _bless_setup(ruleset)

    result = engine.resolve(game, combat, _bless_proposal(cleric, fighter), collector)

    assert result.valid
    casts = _payloads(collector, "spell_cast")
    assert casts[-1]["target_ids"] == [str(fighter.id)]
    effects = _payloads(collector, "spell_effect_applied")
    assert effects[-1] == {
        "character_id": str(fighter.id),
        "spell_id": "bless",
        "kind": "buff",
    }
    started = _payloads(collector, "concentration_started")
    assert started == [{"character_id": str(cleric.id), "spell_id": "bless"}]
    assert cleric.concentrating_on == "bless"
    assert active_blessed(game, fighter.id) is True
    assert active_blessed(game, cleric.id) is False
    assert active_blessed(game, goblin.id) is False
    spent = _payloads(collector, "slot_spent")
    assert spent == [{"character_id": str(cleric.id), "level": 1, "remaining": 3}]


def test_casting_second_concentration_ends_first(ruleset):
    # The hold_person save fails (5 - 1 = 4 < DC 13) so the condition lands;
    # the cleric then recasts a concentration spell on their next turn.
    seed = _seed_cleric_then((20, 5))
    engine, combat, collector, game, cleric, goblin = _conc_setup(ruleset, seed)
    engine.resolve(game, combat, _hold_proposal(cleric, goblin), collector)
    assert cleric.concentrating_on == "hold_person"
    engine.advance_turn(game, combat, collector)  # the cleric's turn ends
    engine.advance_turn(game, combat, collector)  # the goblin's turn ends
    assert combat.active_actor() == cleric.id

    engine.resolve(game, combat, _bless_proposal(cleric, cleric), collector)

    events = collector.events
    assert events[-2].event_type == "concentration_broken"
    assert events[-2].payload["spell_id"] == "hold_person"
    assert events[-2].payload["reason"] == "new_spell"
    assert events[-1].event_type == "concentration_started"
    assert events[-1].payload["spell_id"] == "bless"
    assert cleric.concentrating_on == "bless"
    broken = _payloads(collector, "concentration_broken")
    assert len(broken) == 1


# -- the bless rider: attacks ------------------------------------------------------


def test_bless_adds_d4_to_attack_total(ruleset):
    # The blessed fighter's attack rolls the bless d4 first (3), then the
    # d20 (14): total = 14 + 4 (attack bonus) + 3 = 21, a hit on AC 13.
    seed = _seed_trio_then(3, 14)
    engine, combat, collector, game, cleric, fighter, goblin = _bless_setup(
        ruleset, seed
    )
    engine.resolve(game, combat, _bless_proposal(cleric, fighter), collector)
    engine.advance_turn(game, combat, collector)  # the fighter's turn next
    assert combat.active_actor() == fighter.id

    engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=fighter.id, target_id=goblin.id),
        collector,
    )

    mirror = _mirror_trio_dice(seed)
    d4 = mirror.roll(1, 4).total
    attack = mirror.roll_d20().natural
    attacks = _payloads(collector, "attack_resolved")
    assert attacks[-1]["attacker_id"] == str(fighter.id)
    assert attacks[-1]["roll"] == attack
    assert attacks[-1]["attack_bonus"] == 4 + d4
    assert attacks[-1]["total"] == attack + 4 + d4
    assert attacks[-1]["hit"] is True
    assert attacks[-1]["critical"] is False


def test_bless_does_not_touch_damage(ruleset):
    # The d4 rides the attack total only: the damage is exactly the
    # longsword's 1d8 + 2 (no extra die, no +d4), pinned by the mirror
    # roller at the blessed run's own stream position.
    seed = _seed_trio_then(3, 14)
    engine, combat, collector, game, cleric, fighter, goblin = _bless_setup(
        ruleset, seed
    )
    engine.resolve(game, combat, _bless_proposal(cleric, fighter), collector)
    engine.advance_turn(game, combat, collector)  # the fighter's turn next
    assert combat.active_actor() == fighter.id

    engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=fighter.id, target_id=goblin.id),
        collector,
    )

    mirror = _mirror_trio_dice(seed)
    mirror.roll(1, 4)  # the bless d4
    mirror.roll_d20()  # the attack roll
    expected = mirror.roll(1, 8).total + 2
    damage = _payloads(collector, "damage_applied")
    assert damage[-1]["character_id"] == str(goblin.id)
    assert damage[-1]["amount"] == expected


def test_bless_ends_when_concentration_breaks(ruleset):
    # Damage to the cleric breaks the bless (failed con save: 4 + 1 = 5 <
    # DC 10); the fighter's next attack rolls no d4. The save runs on the
    # mirror roller (the engine's stream is untouched by it), so the
    # attack draws the same stream value the pinned save rolled.
    seed = _seed_trio_then_d20s(4)
    engine, combat, collector, game, cleric, fighter, goblin = _bless_setup(
        ruleset, seed
    )
    engine.resolve(game, combat, _bless_proposal(cleric, fighter), collector)
    assert active_blessed(game, fighter.id) is True
    mirror = _mirror_trio_dice(seed)
    apply_damage_and_drop(game, combat, collector, cleric, 8, dice=mirror)
    assert cleric.concentrating_on is None
    assert active_blessed(game, fighter.id) is False
    engine.advance_turn(game, combat, collector)  # the fighter's turn next
    assert combat.active_actor() == fighter.id

    engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=fighter.id, target_id=goblin.id),
        collector,
    )

    save_natural = _payloads(collector, "saving_throw_resolved")[-1]["roll"]
    attacks = _payloads(collector, "attack_resolved")
    assert attacks[-1]["attack_bonus"] == 4  # no bless d4
    assert attacks[-1]["roll"] == save_natural
    assert attacks[-1]["total"] == save_natural + 4


# -- the bless rider: saving throws --------------------------------------------------


def test_bless_adds_d4_to_saving_throw_total(ruleset):
    # The blessed fighter's save rolls the bless d4 (2) then the d20 (11):
    # modifier = d4 (dex +0), total = 11 + 2 = 13 >= DC 13.
    seed = _seed_trio_then(2, 11)
    engine, combat, collector, game, cleric, fighter, goblin = _bless_setup(
        ruleset, seed
    )
    engine.resolve(game, combat, _bless_proposal(cleric, fighter), collector)
    engine.advance_turn(game, combat, collector)  # the fighter's turn next
    assert combat.active_actor() == fighter.id

    engine.resolve(
        game,
        combat,
        GenericActionProposal(
            actor_id=fighter.id,
            action_type=ActionType.SAVING_THROW,
            ability=AbilityType.DEXTERITY,
            dc=13,
        ),
        collector,
    )

    mirror = _mirror_trio_dice(seed)
    d4 = mirror.roll(1, 4).total
    saves = _payloads(collector, "saving_throw_resolved")
    assert saves[-1]["character_id"] == str(fighter.id)
    assert saves[-1]["modifier"] == d4  # dex +0, so the d4 is the whole bonus
    assert saves[-1]["roll"] == 11
    assert saves[-1]["total"] == 11 + d4
    assert saves[-1]["success"] is True


# -- bless targeting ------------------------------------------------------------------


def test_bless_rejects_a_targetless_cast(ruleset):
    engine, combat, collector, game, cleric, fighter, goblin = _bless_setup(ruleset)

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(actor_id=cleric.id, spell_id="bless", slot_level=1),
        collector,
    )

    assert result.valid is False
    assert result.error_code == "invalid_target"
    assert cleric.concentrating_on is None
    assert cleric.spell_slots_used[0] == 0  # no slot spent on a rejected cast


def test_bless_rejects_an_enemy_target(ruleset):
    engine, combat, collector, game, cleric, fighter, goblin = _bless_setup(ruleset)

    result = engine.resolve(game, combat, _bless_proposal(cleric, goblin), collector)

    assert result.valid is False
    assert result.error_code == "invalid_target"
    assert cleric.concentrating_on is None
    assert active_blessed(game, goblin.id) is False


# -- damage save -------------------------------------------------------------------


def test_damage_save_dc_is_max_of_ten_and_half(ruleset):
    # Two successful con saves: the first vs DC 10 (8 // 2, floored at 10),
    # the second vs DC 15 (30 // 2). The cleric blesses themself here (the
    # only same-side target in the pair), so each save rolls its bless d4
    # before the d20. Concentration holds through both.
    seed = _seed_cleric_then((4, 1), (20, 10), (4, 2), (20, 13))
    engine, combat, collector, game, cleric, goblin = _conc_setup(
        ruleset,
        seed,
        hp=40,  # survives both hits without dropping
    )
    engine.resolve(game, combat, _bless_proposal(cleric, cleric), collector)
    mirror = _mirror_dice(seed)

    apply_damage_and_drop(game, combat, collector, cleric, 8, dice=mirror)
    assert cleric.concentrating_on == "bless"
    apply_damage_and_drop(game, combat, collector, cleric, 30, dice=mirror)
    assert cleric.concentrating_on == "bless"

    saves = _payloads(collector, "saving_throw_resolved")
    assert [(s["dc"], s["success"]) for s in saves] == [(10, True), (15, True)]
    assert [_payloads(collector, "concentration_broken")] == [[]]


def test_failed_save_breaks_concentration(ruleset):
    # The con save fails: the bless d4 (1) + 4 + 1 = 6 < DC 10.
    seed = _seed_cleric_then((4, 1), (20, 4))
    engine, combat, collector, game, cleric, goblin = _conc_setup(ruleset, seed)
    engine.resolve(game, combat, _bless_proposal(cleric, cleric), collector)
    mirror = _mirror_dice(seed)

    apply_damage_and_drop(game, combat, collector, cleric, 8, dice=mirror)

    broken = _payloads(collector, "concentration_broken")
    assert len(broken) == 1
    assert broken[0]["character_id"] == str(cleric.id)
    assert broken[0]["spell_id"] == "bless"
    assert broken[0]["reason"] == "damage"
    assert cleric.concentrating_on is None
    assert active_blessed(game, cleric.id) is False
    saves = _payloads(collector, "saving_throw_resolved")
    assert saves[-1]["dc"] == 10 and saves[-1]["success"] is False


def test_damage_to_a_non_concentrating_caster_rolls_no_save(ruleset):
    seed = _seed_cleric_then((20, 4))
    engine, combat, collector, game, cleric, goblin = _conc_setup(ruleset, seed)
    mirror = _mirror_dice(seed)

    apply_damage_and_drop(game, combat, collector, cleric, 8, dice=mirror)

    assert _payloads(collector, "saving_throw_requested") == []
    assert _payloads(collector, "saving_throw_resolved") == []
    assert _payloads(collector, "concentration_broken") == []
    assert _payloads(collector, "concentration_started") == []


def test_goblin_attack_runs_the_concentration_save_on_the_engine_path(ruleset):
    # An engine-path proof: the goblin's scimitar hits the self-blessed
    # cleric on its turn and the failed con save (d4 + d20) breaks the bless.
    seed = _seed_goblin_hit_breaks_bless()
    engine, combat, collector, game, cleric, goblin = _conc_setup(ruleset, seed)
    engine.resolve(game, combat, _bless_proposal(cleric, cleric), collector)
    engine.advance_turn(game, combat, collector)  # the cleric's turn ends
    assert combat.active_actor() == goblin.id

    engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=goblin.id, target_id=cleric.id),
        collector,
    )

    assert cleric.hit_points.current < cleric.hit_points.maximum
    assert cleric.concentrating_on is None
    broken = _payloads(collector, "concentration_broken")
    assert broken[-1]["reason"] == "damage"
    assert broken[-1]["spell_id"] == "bless"


def _seed_goblin_hit_breaks_bless() -> int:
    """Cleric first in initiative; the goblin hits the cleric (AC 14), deals
    < 10 damage (DC stays 10), and the blessed con save (d4 + d20) fails."""
    for seed in range(1_000_000):
        roller = DiceRoller(seed=seed)
        cleric, goblin = (roller.roll_d20().natural for _ in range(2))
        if not cleric + 1 > goblin + 2:
            continue
        attack = roller.roll_d20().natural
        if not 12 <= attack <= 19:  # hits AC 14 without critting
            continue
        roller.roll(1, 6)  # the scimitar's damage die (1d6 + 2 <= 8)
        d4 = roller.roll(1, 4).total
        save = roller.roll_d20().natural
        if save + 1 + d4 < 10:  # the blessed save fails
            return seed
    raise AssertionError("no seed matched the goblin-hit pattern")


# -- incapacitation and death --------------------------------------------------------


def test_incapacitation_breaks_concentration(ruleset):
    engine, combat, collector, game, cleric, goblin = _conc_setup(ruleset)
    engine.resolve(game, combat, _bless_proposal(cleric, cleric), collector)
    assert cleric.concentrating_on == "bless"

    result = engine.apply_condition(
        game,
        combat,
        collector,
        cleric.id,
        ActiveCondition(type=ConditionType.STUNNED),
    )

    assert result.valid
    broken = _payloads(collector, "concentration_broken")
    assert len(broken) == 1
    assert broken[0]["spell_id"] == "bless"
    assert broken[0]["reason"] == "incapacitated"
    assert cleric.concentrating_on is None
    assert active_blessed(game, cleric.id) is False


def test_death_breaks_concentration(ruleset):
    # Massive damage kills the cleric outright: staged to 5 hp, then 30
    # damage — the remaining 25 exceeds the 20 hp maximum (SRD 5.2 counts
    # the damage remaining after the hit reduces the target to 0; R10
    # correction). The con save succeeds first (bless d4 2 + 12 + 1 = 15
    # >= DC 15), so death is the break reason.
    seed = _seed_cleric_then((4, 2), (20, 12))
    engine, combat, collector, game, cleric, goblin = _conc_setup(ruleset, seed, hp=20)
    engine.resolve(game, combat, _bless_proposal(cleric, cleric), collector)
    mirror = _mirror_dice(seed)

    cleric.apply_damage(15)  # 20 -> 5 hp (staging, not assertion)
    apply_damage_and_drop(game, combat, collector, cleric, 30, dice=mirror)

    assert cleric.is_dead()
    broken = _payloads(collector, "concentration_broken")
    assert len(broken) == 1
    assert broken[0]["reason"] == "incapacitated"
    assert broken[0]["spell_id"] == "bless"
    assert cleric.concentrating_on is None


# -- telekinesis RESTRAINED stripping on concentration break (row 36 Task 5) ----


def _seed_after_two_initiative(roll: int) -> int:
    """A seed whose third d20 (the telekinesis STR save) is ``roll``."""
    for seed in range(1_000_000):
        roller = DiceRoller(seed=seed)
        roller.roll_d20()
        roller.roll_d20()
        if roller.roll_d20().natural == roll:
            return seed
    raise AssertionError("no seed pins the post-initiative d20")


def _telekinesis_scene(ruleset, seed: int):
    """Level-9 wizard + goblin, wizard seated first (DC 15, one 5th slot)."""
    wizard = Character(
        id=CharacterId.generate(),
        name="Wex",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.WIZARD,
        level=9,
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
        hit_points=HitPoints(current=90, maximum=90),
    )
    wizard.prepare_spells(
        cantrips=("fire_bolt",), prepared=("telekinesis",)
    )
    goblin = _goblin()
    game = _game(wizard, goblin)
    engine = CombatEngine(DiceRoller(seed=seed), ruleset=ruleset)
    collector = EventCollector(game_id=game.game_id)
    combat = engine.start(game, (*game.party_ids, *game.enemy_ids), collector)
    index = next(
        i for i, entry in enumerate(combat.entries)
        if entry.character_id == wizard.id
    )
    combat.entries.insert(0, combat.entries.pop(index))
    combat.turn_index = 0
    combat.economy = ActionEconomy(movement_budget_ft=wizard.speed_ft)
    collector.drain()
    return engine, combat, collector, game, wizard, goblin


def _telekinesis_proposal(wizard, goblin) -> SpellCastProposal:
    return SpellCastProposal(
        actor_id=wizard.id,
        spell_id="telekinesis",
        slot_level=5,
        target_id=goblin.id,
    )


def test_telekinesis_restrained_stripped_only_for_its_caster_on_break(ruleset):
    # A RESTRAINED condition sourced by the spell's caster is stripped when
    # the concentration breaks, alongside its telekinesis effect.
    seed = _seed_after_two_initiative(1)
    engine, combat, collector, game, wizard, goblin = _telekinesis_scene(
        ruleset, seed
    )
    cast = engine.resolve(
        game, combat, _telekinesis_proposal(wizard, goblin), collector
    )
    assert cast.valid, cast.reason
    restrained = find(goblin, ConditionType.RESTRAINED)
    assert restrained is not None and restrained.source_id == wizard.id
    assert [effect.kind for effect in active_effects(combat, goblin.id)] == [
        "telekinesis"
    ]
    collector.drain()

    stunned = engine.apply_condition(
        game,
        combat,
        collector,
        wizard.id,
        ActiveCondition(type=ConditionType.STUNNED),
    )
    assert stunned.valid
    assert wizard.concentrating_on is None
    assert not goblin.has_condition(ConditionType.RESTRAINED)
    assert active_effects(combat, goblin.id) == []
    removed = [
        payload
        for payload in _payloads(collector, "condition_removed")
        if payload["condition_type"] == "restrained"
    ]
    assert removed == [
        {
            "character_id": str(goblin.id),
            "condition_type": "restrained",
            "reason": "removed",
        }
    ]

    # Another source's RESTRAINED condition survives the same break while
    # the caster's telekinesis effect is still removed.
    other_source = CharacterId.generate()
    seed2 = _seed_after_two_initiative(1)
    engine2, combat2, collector2, game2, wizard2, goblin2 = _telekinesis_scene(
        ruleset, seed2
    )
    goblin2.add_condition(
        ActiveCondition(
            type=ConditionType.RESTRAINED, source_id=other_source
        )
    )
    cast2 = engine2.resolve(
        game2, combat2, _telekinesis_proposal(wizard2, goblin2), collector2
    )
    assert cast2.valid, cast2.reason
    condition = find(goblin2, ConditionType.RESTRAINED)
    assert condition is not None and condition.source_id == other_source
    assert [effect.kind for effect in active_effects(combat2, goblin2.id)] == [
        "telekinesis"
    ]
    collector2.drain()

    stunned2 = engine2.apply_condition(
        game2,
        combat2,
        collector2,
        wizard2.id,
        ActiveCondition(type=ConditionType.STUNNED),
    )
    assert stunned2.valid
    assert active_effects(combat2, goblin2.id) == []
    condition = find(goblin2, ConditionType.RESTRAINED)
    assert condition is not None and condition.source_id == other_source
    assert [
        payload
        for payload in _payloads(collector2, "condition_removed")
        if payload["condition_type"] == "restrained"
    ] == []
