"""R9 9a Task 5: SpellCastResolver — single-target spell effects (seeded)."""

from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import pytest

from domain.character.abilities import AbilityScores, AbilityType
from domain.character.character import Character, CharacterClass, CharacterType
from domain.character.vitals import HitPoints
from domain.character.weapon import Weapon
from domain.combat.conditions import apply_condition
from domain.combat.damage import apply_damage_and_drop
from domain.combat.death import confirm_death
from domain.combat.engine import CombatEngine
from domain.combat.state import ActiveHitPointBonus, CombatStatus, DeathSaveTracker
from domain.common.ids import CampaignId, CharacterId, GameId
from domain.rules.effects import (
    EFFECT_KINDS,
    active_effects,
    modifiers_for,
    save_roll_mode,
    speed_bonus,
    speed_doubled,
    target_attack_roll_mode,
)
from domain.events.collector import EventCollector
from domain.rules.actions.base import (
    ActionEconomy,
    ActionType,
    AttackProposal,
    BreathWeaponProposal,
    GenericActionProposal,
    MoveProposal,
    SpellCastProposal,
)
from domain.rules.classes import ClassData
from domain.rules.conditions import ActiveCondition, ConditionType, find
from domain.rules.defense import effective_ac
from domain.rules.dice import DiceRoller, RollMode
from domain.rules.mobility import effective_speed_ft, movement_modes
from domain.rules.spells import (
    SlotTable,
    SpellData,
    magic_weapon_bonus,
    slot_totals,
)
from domain.space.board import Board, CoverLevel, Spawns
from domain.space.square import Square
from domain.world.game import Game
from infrastructure.rules.loader import load_ruleset

DATA = Path("data/rules/dnd5e-srd-5.2")


@pytest.fixture(scope="module")
def ruleset():
    return load_ruleset(DATA)


def _payloads(collector: EventCollector, event_type: str) -> list[dict]:
    return [e.payload for e in collector.events if e.event_type == event_type]


def _types(collector: EventCollector) -> list[str]:
    return [e.event_type for e in collector.events]


def _wizard() -> Character:
    wizard = Character(
        id=CharacterId.generate(),
        name="Wex",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.WIZARD,
        level=1,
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
        hit_points=HitPoints(current=10, maximum=10),
    )
    wizard.prepare_spells(
        cantrips=("fire_bolt", "sacred_flame"),
        prepared=("magic_missile", "guiding_bolt"),
    )
    return wizard


def _goblin(name: str = "Goblin", hp: int = 7) -> Character:
    return Character(
        id=CharacterId.generate(),
        name=name,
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
        hit_points=HitPoints(current=hp, maximum=hp),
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
    """A seed whose initiative order seats the wizard before the goblin.

    Initiative is one d20 per participant in roster order (wizard, goblin);
    the wizard's dex +1 must beat the goblin's +2.
    """
    for seed in range(100_000):
        roller = DiceRoller(seed=seed)
        w, g = (roller.roll_d20().natural for _ in range(2))
        if w + 1 > g + 2:
            return seed
    raise AssertionError("no seed seats the wizard first")


def _spell_setup(
    ruleset, seed: int | None = None, board: Board | None = None,
    spawns: Spawns | None = None,
):
    """Engine + started combat with the wizard seated first."""
    wizard = _wizard()
    goblin = _goblin()
    game = _game(wizard, goblin)
    dice = DiceRoller(seed=seed if seed is not None else _seed_wizard_first())
    engine = CombatEngine(dice, ruleset=ruleset)
    collector = EventCollector(game_id=game.game_id)
    participants: Sequence[CharacterId] = (*game.party_ids, *game.enemy_ids)
    combat = engine.start(game, participants, collector, board=board, spawns=spawns)
    assert combat.active_actor() == wizard.id
    return engine, combat, collector, game, wizard, goblin


def _seed_wizard_then(roll: int) -> int:
    """A seed that seats the wizard first and then rolls `roll` next (d20)."""
    for seed in range(1_000_000):
        roller = DiceRoller(seed=seed)
        w, g = (roller.roll_d20().natural for _ in range(2))
        if w + 1 > g + 2 and roller.roll_d20().natural == roll:
            return seed
    raise AssertionError("no seed seats the wizard then rolls the value")


def _mirror_dice(seed: int) -> DiceRoller:
    """A roller advanced past the two initiative rolls of engine.start()."""
    roller = DiceRoller(seed=seed)
    roller.roll_d20()
    roller.roll_d20()
    return roller


def _slot_capacity(ruleset, wizard: Character) -> int:
    """The wizard's level-1 slot capacity from the ruleset table."""
    return slot_totals("full", wizard.level, ruleset)[0]


class _FakeRuleset:
    """Minimal Ruleset port stub for effects the shipped data lacks."""

    def __init__(self) -> None:
        self._spells = {
            "test_half": SpellData(
                spell_id="test_half",
                name="Test Half",
                level=1,
                classes=("wizard",),
                casting_time="action",
                range_ft=60,
                aoe="",
                concentration=False,
                ritual=False,
                effect="save_damage",
                damage_die_count=2,
                damage_die_size=6,
                damage_type="radiant",
                scaling="none",
                save_ability="dex",
                save_success="half",
                condition="",
                duration_rounds=0,
                status="active",
            ),
            "test_bonus": SpellData(
                spell_id="test_bonus",
                name="Test Bonus",
                level=1,
                classes=("wizard",),
                casting_time="bonus_action",
                range_ft=60,
                aoe="",
                concentration=False,
                ritual=False,
                effect="auto_damage",
                damage_die_count=1,
                damage_die_size=4,
                damage_type="force",
                scaling="none",
                save_ability="",
                save_success="",
                condition="",
                duration_rounds=0,
                status="active",
            ),
            "test_cone": SpellData(
                spell_id="test_cone",
                name="Test Cone",
                level=1,
                classes=("wizard",),
                casting_time="action",
                range_ft=15,
                aoe="cone(15)",
                concentration=False,
                ritual=False,
                effect="aoe_save_damage",
                damage_die_count=1,
                damage_die_size=6,
                damage_type="fire",
                scaling="none",
                save_ability="dex",
                save_success="half",
                condition="",
                duration_rounds=0,
                status="active",
            ),
            "test_action": SpellData(
                spell_id="test_action",
                name="Test Action",
                level=1,
                classes=("wizard",),
                casting_time="action",
                range_ft=60,
                aoe="",
                concentration=False,
                ritual=False,
                effect="auto_damage",
                damage_die_count=1,
                damage_die_size=4,
                damage_type="force",
                scaling="none",
                save_ability="",
                save_success="",
                condition="",
                duration_rounds=0,
                status="active",
            ),
            "test_reaction": SpellData(
                spell_id="test_reaction",
                name="Test Reaction",
                level=1,
                classes=("wizard",),
                casting_time="reaction",
                range_ft=60,
                aoe="",
                concentration=False,
                ritual=False,
                effect="auto_damage",
                damage_die_count=1,
                damage_die_size=4,
                damage_type="force",
                scaling="none",
                save_ability="",
                save_success="",
                condition="",
                duration_rounds=0,
                status="active",
            ),
            "test_heal": SpellData(
                spell_id="test_heal",
                name="Test Heal",
                level=1,
                classes=("wizard",),
                casting_time="action",
                range_ft=5,
                aoe="",
                concentration=False,
                ritual=False,
                effect="heal",
                damage_die_count=1,
                damage_die_size=8,
                damage_type="healing",
                scaling="slot_level",
                save_ability="",
                save_success="",
                condition="",
                duration_rounds=0,
                status="active",
            ),
            "test_buff": SpellData(
                spell_id="test_buff",
                name="Test Buff",
                level=1,
                classes=("wizard",),
                casting_time="action",
                range_ft=0,  # a hypothetical self-range buff row
                aoe="",
                concentration=False,
                ritual=False,
                effect="buff",
                damage_die_count=0,
                damage_die_size=0,
                damage_type="",
                scaling="none",
                save_ability="",
                save_success="",
                condition="",
                duration_rounds=0,
                status="active",
            ),
            "test_utility": SpellData(
                spell_id="test_utility",
                name="Test Utility",
                level=1,
                classes=("wizard",),
                casting_time="action",
                range_ft=0,
                aoe="",
                concentration=False,
                ritual=True,
                effect="utility",
                damage_die_count=0,
                damage_die_size=0,
                damage_type="",
                scaling="none",
                save_ability="",
                save_success="",
                condition="",
                duration_rounds=0,
                status="active",
            ),
        }
        self._classes = {
            "wizard": ClassData(
                class_id="wizard",
                name="Wizard",
                hit_die_size=6,
                caster_type="full",
                spellcasting_ability="intelligence",
                preparation="known_list",
                cantrips_known=tuple([3] * 20),
                prepared_count=tuple([2] * 20),
            )
        }
        self._slots = {
            ("full", 1): SlotTable(
                caster_type="full", level=1, slots=(2, 0, 0, 0, 0, 0, 0, 0, 0)
            ),
            ("full", 3): SlotTable(
                caster_type="full", level=3, slots=(4, 2, 0, 0, 0, 0, 0, 0, 0)
            ),
        }

    def spell(self, spell_id: str) -> SpellData:
        return self._spells[spell_id]

    def character_class(self, class_id: str) -> ClassData:
        return self._classes[class_id]

    def slot_table(self, caster_type: str, level: int) -> SlotTable:
        return self._slots[(caster_type, level)]


# -- cantrip spell attack --------------------------------------------------------


def test_cantrip_attack_resolves_and_damages(ruleset):
    seed = _seed_wizard_then(11)  # 11 + 5 = 16 vs AC 13: hit, no crit
    engine, combat, collector, game, wizard, goblin = _spell_setup(ruleset, seed)
    proposal = SpellCastProposal(
        actor_id=wizard.id, spell_id="fire_bolt", target_id=goblin.id
    )
    hp_before = goblin.hit_points.current

    result = engine.resolve(game, combat, proposal, collector)

    assert result.valid
    attacks = _payloads(collector, "attack_resolved")
    assert attacks and attacks[0]["total"] == 16  # pinned by seed
    assert attacks[0]["attack_bonus"] == 5  # int +3 + prof +2
    assert attacks[0]["hit"] is True
    damage = _payloads(collector, "damage_applied")
    assert damage and damage[0]["hp_before"] == hp_before
    assert goblin.hit_points.current == max(0, hp_before - damage[0]["amount"])


def test_cantrip_spends_no_slot_but_uses_the_action(ruleset):
    seed = _seed_wizard_then(11)
    engine, combat, collector, game, wizard, goblin = _spell_setup(ruleset, seed)
    proposal = SpellCastProposal(
        actor_id=wizard.id, spell_id="fire_bolt", target_id=goblin.id
    )

    result = engine.resolve(game, combat, proposal, collector)

    assert result.valid
    casts = _payloads(collector, "spell_cast")
    assert len(casts) == 1
    assert casts[0]["character_id"] == str(wizard.id)
    assert casts[0]["spell_id"] == "fire_bolt"
    assert casts[0]["slot_level"] == 0
    assert casts[0]["target_ids"] == [str(goblin.id)]
    assert _payloads(collector, "slot_spent") == []
    assert combat.economy.action_taken is True
    assert wizard.spell_slots_used == (0, 0, 0, 0, 0, 0, 0, 0, 0)


# -- slots ------------------------------------------------------------------------


def test_no_slot_no_mutation(ruleset):
    engine, combat, collector, game, wizard, goblin = _spell_setup(ruleset)
    total = _slot_capacity(ruleset, wizard)
    wizard.use_slot(1, total)
    wizard.use_slot(1, total)
    before = goblin.hit_points.current
    proposal = SpellCastProposal(
        actor_id=wizard.id, spell_id="magic_missile", target_id=goblin.id
    )

    result = engine.resolve(game, combat, proposal, collector)

    assert not result.valid
    assert result.error_code == "invalid_action"
    assert goblin.hit_points.current == before
    assert wizard.spell_slots_used[0] == 2
    assert _types(collector)[-1] == "action_rejected"
    assert _payloads(collector, "spell_cast") == []
    assert _payloads(collector, "slot_spent") == []
    assert _payloads(collector, "damage_applied") == []


def test_leveled_spell_spends_slot_and_action(ruleset):
    engine, combat, collector, game, wizard, goblin = _spell_setup(ruleset)
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="magic_missile",
        target_id=goblin.id,
        slot_level=1,
    )

    result = engine.resolve(game, combat, proposal, collector)

    assert result.valid
    spent = _payloads(collector, "slot_spent")
    assert len(spent) == 1
    assert spent[0]["level"] == 1
    assert spent[0]["remaining"] == 1  # two level-1 slots at wizard level 1
    assert wizard.spell_slots_used[0] == 1
    assert combat.economy.action_taken is True


def test_slot_level_below_base_level_rejected(ruleset):
    engine, combat, collector, game, wizard, goblin = _spell_setup(ruleset)
    proposal = SpellCastProposal(
        actor_id=wizard.id, spell_id="guiding_bolt", target_id=goblin.id
    )

    result = engine.validate(game, combat, proposal)

    assert not result.valid
    assert result.error_code == "invalid_action"


def test_slot_level_above_nine_rejected_without_crashing(ruleset):
    # A slot level outside 1-9 is a domain rejection, not an IndexError:
    # slot_totals is a 9-tuple, so an unbounded index would crash validate.
    engine, combat, collector, game, wizard, goblin = _spell_setup(ruleset)
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="magic_missile",
        target_id=goblin.id,
        slot_level=10,
    )

    result = engine.resolve(game, combat, proposal, collector)

    assert not result.valid
    assert result.error_code == "invalid_action"
    assert wizard.spell_slots_used == (0, 0, 0, 0, 0, 0, 0, 0, 0)
    assert _payloads(collector, "slot_spent") == []
    assert _types(collector)[-1] == "action_rejected"


def test_slot_level_zero_on_a_leveled_spell_rejected(ruleset):
    # slot_level 0 means "no slot named"; on a leveled spell it must be a
    # domain rejection, never a totals[-1] read (a phantom 9th-level slot).
    engine, combat, collector, game, wizard, goblin = _spell_setup(ruleset)
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="magic_missile",
        target_id=goblin.id,
        slot_level=0,
    )

    result = engine.resolve(game, combat, proposal, collector)

    assert not result.valid
    assert result.error_code == "invalid_action"
    assert wizard.spell_slots_used == (0, 0, 0, 0, 0, 0, 0, 0, 0)
    assert _payloads(collector, "slot_spent") == []


def test_upcast_adds_dice_and_spends_the_higher_slot(ruleset):
    wizard = _wizard()
    wizard.level = 3  # full-caster level 3: two 2nd-level slots
    goblin = _goblin()
    game = _game(wizard, goblin)
    seed = _seed_wizard_first()
    engine = CombatEngine(DiceRoller(seed=seed), ruleset=ruleset)
    collector = EventCollector(game_id=game.game_id)
    combat = engine.start(game, (*game.party_ids, *game.enemy_ids), collector)
    assert combat.active_actor() == wizard.id
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="guiding_bolt",
        target_id=goblin.id,
        slot_level=2,
    )

    result = engine.resolve(game, combat, proposal, collector)

    assert result.valid
    damage = _payloads(collector, "damage_applied")
    mirror = _mirror_dice(seed)
    mirror.roll_d20()  # the attack roll
    # 4d6 base + 1d6 per level above 1 = 5d6 at slot level 2.
    assert damage[0]["amount"] == mirror.roll(5, 6).total
    spent = _payloads(collector, "slot_spent")
    assert spent[0]["level"] == 2 and spent[0]["remaining"] == 1
    assert wizard.spell_slots_used[1] == 1


# -- save effects -----------------------------------------------------------------


def test_save_failure_deals_full_damage(ruleset):
    seed = _seed_wizard_then(5)  # goblin dex save 5 + 2 = 7 < DC 13: fail
    engine, combat, collector, game, wizard, goblin = _spell_setup(ruleset, seed)
    proposal = SpellCastProposal(
        actor_id=wizard.id, spell_id="sacred_flame", target_id=goblin.id
    )

    result = engine.resolve(game, combat, proposal, collector)

    assert result.valid
    saves = _payloads(collector, "spell_save_resolved")
    assert len(saves) == 1
    assert saves[0]["spell_id"] == "sacred_flame"
    assert saves[0]["ability"] == "dex"
    assert saves[0]["total"] == 7
    assert saves[0]["dc"] == 13  # 8 + int +3 + prof +2
    assert saves[0]["success"] is False
    damage = _payloads(collector, "damage_applied")
    mirror = _mirror_dice(seed)
    mirror.roll_d20()  # the save consumed the third d20
    assert damage[0]["amount"] == mirror.roll(1, 8).total
    assert _payloads(collector, "attack_resolved") == []


def test_save_success_deals_no_damage_when_save_success_is_none(ruleset):
    seed = _seed_wizard_then(15)  # 15 + 2 = 17 >= 13: success
    engine, combat, collector, game, wizard, goblin = _spell_setup(ruleset, seed)
    before = goblin.hit_points.current
    proposal = SpellCastProposal(
        actor_id=wizard.id, spell_id="sacred_flame", target_id=goblin.id
    )

    result = engine.resolve(game, combat, proposal, collector)

    assert result.valid
    saves = _payloads(collector, "spell_save_resolved")
    assert saves[0]["success"] is True
    assert _payloads(collector, "damage_applied") == []
    assert goblin.hit_points.current == before


def test_save_success_deals_half_damage():
    seed = _seed_wizard_then(15)  # success
    engine, combat, collector, game, wizard, goblin = _spell_setup(_FakeRuleset(), seed)
    wizard.prepare_spells(cantrips=(), prepared=("test_half",))
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="test_half",
        target_id=goblin.id,
        slot_level=1,
    )

    result = engine.resolve(game, combat, proposal, collector)

    assert result.valid
    damage = _payloads(collector, "damage_applied")
    mirror = _mirror_dice(seed)
    mirror.roll_d20()  # the save consumed the third d20
    full = mirror.roll(2, 6).total
    assert damage[0]["amount"] == full // 2


# -- auto damage ------------------------------------------------------------------


def test_auto_damage_hits_without_roll(ruleset):
    seed = _seed_wizard_first()
    engine, combat, collector, game, wizard, goblin = _spell_setup(ruleset)
    before = goblin.hit_points.current
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="magic_missile",
        target_id=goblin.id,
        slot_level=1,
    )

    result = engine.resolve(game, combat, proposal, collector)

    assert result.valid
    assert _payloads(collector, "attack_resolved") == []
    assert _payloads(collector, "spell_save_resolved") == []
    damage = _payloads(collector, "damage_applied")
    assert damage[0]["amount"] == _mirror_dice(seed).roll(3, 4, modifier=3).total  # 3 darts
    assert goblin.hit_points.current == max(0, before - damage[0]["amount"])


# -- geometry ---------------------------------------------------------------------


def test_out_of_range_rejected(ruleset):
    wizard = _wizard()
    goblin = _goblin()
    game = _game(wizard, goblin)
    engine = CombatEngine(DiceRoller(seed=_seed_wizard_first()), ruleset=ruleset)
    collector = EventCollector(game_id=game.game_id)
    board = Board(width=40, height=1)
    spawns = Spawns(party=(Square(0, 0),), enemies=(Square(30, 0),))
    combat = engine.start(
        game, (*game.party_ids, *game.enemy_ids), collector,
        board=board, spawns=spawns,
    )
    assert combat.active_actor() == wizard.id
    proposal = SpellCastProposal(
        actor_id=wizard.id, spell_id="fire_bolt", target_id=goblin.id
    )

    result = engine.validate(game, combat, proposal)

    assert not result.valid
    assert result.error_code == "invalid_target"


# -- spell identity and economy guards --------------------------------------------


def test_unknown_spell_rejected(ruleset):
    engine, combat, collector, game, wizard, goblin = _spell_setup(ruleset)
    proposal = SpellCastProposal(
        actor_id=wizard.id, spell_id="no_such_spell", target_id=goblin.id
    )

    result = engine.validate(game, combat, proposal)

    assert not result.valid
    assert result.error_code == "invalid_action"


def test_deferred_spell_rejected(ruleset):
    engine, combat, collector, game, wizard, goblin = _spell_setup(ruleset)
    proposal = SpellCastProposal(
        actor_id=wizard.id, spell_id="wish", target_id=goblin.id
    )

    result = engine.validate(game, combat, proposal)

    assert not result.valid
    assert result.error_code == "invalid_action"


def test_non_action_casting_time_rejected():
    engine, combat, collector, game, wizard, goblin = _spell_setup(_FakeRuleset())
    wizard.prepare_spells(cantrips=(), prepared=("test_reaction",))
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="test_reaction",
        target_id=goblin.id,
        slot_level=1,
    )

    result = engine.validate(game, combat, proposal)

    assert not result.valid
    assert result.error_code == "invalid_action"


def test_range_zero_buff_without_a_target_rejects():
    # A range-0 (self) row skips the geometry target checks, but buff is a
    # targeted effect: a cast without a target_id must be a clean domain
    # rejection, never an AttributeError inside _buff (R9 review).
    engine, combat, collector, game, wizard, goblin = _spell_setup(_FakeRuleset())
    wizard.prepare_spells(cantrips=(), prepared=("test_buff",))
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="test_buff",
        slot_level=1,
    )

    result = engine.resolve(game, combat, proposal, collector)

    assert not result.valid
    assert result.error_code in ("invalid_target", "invalid_action")
    assert wizard.spell_slots_used == (0, 0, 0, 0, 0, 0, 0, 0, 0)
    assert _payloads(collector, "spell_effect_applied") == []
    assert _types(collector)[-1] == "action_rejected"


def test_cone_without_a_direction_rejects_at_validate_time():
    # A cone proposal without a direction must be a clean invalid_action at
    # validate — template_squares would raise inside resolve otherwise,
    # crashing the turn instead of rejecting the proposal (R9 review).
    board = Board(width=10, height=10)
    spawns = Spawns(party=(Square(2, 2),), enemies=(Square(4, 2),))
    engine, combat, collector, game, wizard, goblin = _spell_setup(
        _FakeRuleset(), board=board, spawns=spawns
    )
    wizard.prepare_spells(cantrips=(), prepared=("test_cone",))
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="test_cone",
        slot_level=1,
        origin=Square(2, 2),
    )

    result = engine.validate(game, combat, proposal)

    assert not result.valid
    assert result.error_code == "invalid_action"
    assert "direction" in result.reason


def test_cone_with_a_direction_validates_and_resolves():
    board = Board(width=10, height=10)
    spawns = Spawns(party=(Square(2, 2),), enemies=(Square(4, 2),))
    seed = _seed_wizard_then(5)
    engine, combat, collector, game, wizard, goblin = _spell_setup(
        _FakeRuleset(), seed=seed, board=board, spawns=spawns
    )
    wizard.prepare_spells(cantrips=(), prepared=("test_cone",))
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="test_cone",
        slot_level=1,
        origin=Square(2, 2),
        direction="e",
    )

    result = engine.resolve(game, combat, proposal, collector)

    assert result.valid
    saves = _payloads(collector, "spell_save_resolved")
    assert len(saves) == 1
    assert saves[0]["spell_id"] == "test_cone"


def test_second_cast_is_action_unavailable(ruleset):
    engine, combat, collector, game, wizard, goblin = _spell_setup(ruleset)
    first = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="magic_missile",
        target_id=goblin.id,
        slot_level=1,
    )
    assert engine.resolve(game, combat, first, collector).valid

    second = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="magic_missile",
        target_id=goblin.id,
        slot_level=1,
    )
    result = engine.validate(game, combat, second)

    assert not result.valid
    assert result.error_code == "action_unavailable"


def test_engine_without_ruleset_rejects_cast_spell():
    """The engine integration decision: no ruleset -> invalid_action, no crash."""
    engine, combat, collector, game, wizard, goblin = _spell_setup(None)
    proposal = SpellCastProposal(
        actor_id=wizard.id, spell_id="magic_missile", target_id=goblin.id
    )

    result = engine.validate(game, combat, proposal)

    assert not result.valid
    assert result.error_code == "invalid_action"
    assert "ruleset" in result.reason


def test_boardless_combat_still_rejects_a_nonexistent_target(ruleset):
    """Target identity is checked before the board exists (attack.py's order)."""
    engine, combat, collector, game, wizard, goblin = _spell_setup(ruleset)
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="magic_missile",
        target_id=CharacterId.generate(),
        slot_level=1,
    )

    result = engine.validate(game, combat, proposal)

    assert not result.valid
    assert result.error_code == "invalid_target"
    assert _payloads(collector, "damage_applied") == []


def test_half_cover_flips_a_spell_hit_into_a_miss(ruleset):
    """Half cover adds +2 to the covered target's AC (attack.py's rule).

    Fire bolt +5 vs AC 13: a natural 9 (total 14) hits bare but misses the
    covered 15 — the same seed must flip on the board alone.
    """
    seed = _seed_wizard_then(9)

    bare_engine, bare_combat, bare_collector, game, wizard, goblin = _spell_setup(
        ruleset, seed
    )
    bare = bare_engine.validate(
        game, bare_combat,
        SpellCastProposal(actor_id=wizard.id, spell_id="fire_bolt", target_id=goblin.id),
    )
    assert bare.valid

    covered_engine, covered_combat, collector, game2, wizard2, goblin2 = _spell_setup(
        ruleset, seed, board=Board(width=5, height=1, cover={Square(4, 0): CoverLevel.HALF}),
        spawns=Spawns(party=(Square(0, 0),), enemies=(Square(4, 0),)),
    )
    proposal = SpellCastProposal(
        actor_id=wizard2.id, spell_id="fire_bolt", target_id=goblin2.id
    )
    result = covered_engine.resolve(game2, covered_combat, proposal, collector)

    assert result.valid, "cover is not a rejection"
    resolved = _payloads(collector, "attack_resolved")
    assert resolved[0]["target_ac"] == 15  # 13 + 2 for half cover
    assert resolved[0]["hit"] is False
    assert _payloads(collector, "damage_applied") == []


# -- AoE effects (Task 6) ---------------------------------------------------------


def _seed_where_after_init(n_init: int, wanted: list[int]) -> int:
    """A seed seating the wizard first among n_init initiative rolls, whose
    following d20s equal `wanted` (deterministic AoE helper)."""
    for seed in range(1_000_000):
        roller = DiceRoller(seed=seed)
        rolls = [roller.roll_d20().natural for _ in range(n_init)]
        if not all(rolls[0] + 1 > g + 2 for g in rolls[1:]):
            continue
        if [roller.roll_d20().natural for _ in wanted] == wanted:
            return seed
    raise AssertionError("no seed matched")


def _mirror_dice(seed: int, n_init: int = 2) -> DiceRoller:
    """A roller advanced past the initiative rolls of engine.start()."""
    roller = DiceRoller(seed=seed)
    for _ in range(n_init):
        roller.roll_d20()
    return roller


def _aoe_setup(
    ruleset,
    seed: int,
    board: Board,
    spawns: Spawns,
    goblin_hp: int = 20,
    wizard_level: int = 1,
):
    """Wizard + three goblins on a board; returns the started combat.

    Spawn order maps to roster order: spawns.party[0] is the wizard,
    spawns.enemies[i] is goblin i.
    """
    wizard = _wizard()
    wizard.level = wizard_level
    wizard.prepare_spells(
        cantrips=("fire_bolt", "sacred_flame"),
        prepared=("magic_missile", "guiding_bolt", "fireball", "thunderwave"),
    )
    goblins = [_goblin(f"Goblin {i}", goblin_hp) for i in range(3)]
    game = _game(wizard, *goblins)
    engine = CombatEngine(DiceRoller(seed=seed), ruleset=ruleset)
    collector = EventCollector(game_id=game.game_id)
    combat = engine.start(
        game, (*game.party_ids, *game.enemy_ids), collector,
        board=board, spawns=spawns,
    )
    assert combat.active_actor() == wizard.id
    return engine, combat, collector, game, wizard, goblins


def test_thunderwave_hits_all_creatures_in_cube(ruleset):
    seed = _seed_where_after_init(4, [5, 5])  # both goblins fail the con save
    board = Board(width=10, height=10)
    spawns = Spawns(
        party=(Square(2, 5),),
        enemies=(Square(3, 5), Square(4, 6), Square(8, 5)),
    )
    engine, combat, collector, game, wizard, goblins = _aoe_setup(
        ruleset, seed, board, spawns
    )
    # Thunderwave is self-centered: no target; the cube anchors toward the
    # caster's facing, which the resolver takes from the target square when
    # one is given. With none, the cube anchors east of the caster (default).
    proposal = SpellCastProposal(
        actor_id=wizard.id, spell_id="thunderwave", slot_level=1
    )

    result = engine.resolve(game, combat, proposal, collector)

    assert result.valid
    casts = _payloads(collector, "spell_cast")
    assert casts[0]["target_ids"] == [str(goblins[0].id), str(goblins[1].id)]
    assert len(_payloads(collector, "spell_save_resolved")) == 2
    damage = _payloads(collector, "damage_applied")
    assert len(damage) == 2
    # The caster stands inside their own cube and is not affected.
    assert wizard.hit_points.current == wizard.hit_points.maximum
    # The far goblin is outside the 15-ft cube and is not affected.
    assert goblins[2].hit_points.current == goblins[2].hit_points.maximum
    mirror = _mirror_dice(seed, n_init=4)
    for goblin, payload in zip(goblins[:2], damage, strict=True):
        mirror.roll_d20()  # that goblin's failed con save
        assert goblin.hit_points.current == goblin.hit_points.maximum - (
            goblin.hit_points.maximum - payload["hp_after"]
        )
        assert payload["amount"] == mirror.roll(2, 8).total


def test_push_stops_at_a_wall_or_occupant(ruleset):
    """Thunderwave push (deviation-closures C3d) — the pinned blocked-push
    ruling: the ray is walked square by square and stops at the FIRST
    blocked square, so the creature lands on the last open square along the
    ray; when the very first square out is blocked the creature does not
    move at all."""
    # A wall on the first square out: no push.
    seed = _seed_where_after_init(4, [5])  # goblin 0 fails the con save
    board = Board(width=10, height=10, walls=frozenset({Square(4, 2)}))
    spawns = Spawns(
        party=(Square(2, 2),),
        enemies=(Square(3, 2), Square(9, 8), Square(9, 9)),
    )
    engine, combat, collector, game, wizard, goblins = _aoe_setup(
        ruleset, seed, board, spawns, goblin_hp=60
    )
    proposal = SpellCastProposal(
        actor_id=wizard.id, spell_id="thunderwave", slot_level=1
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    assert combat.positions[goblins[0].id] == Square(3, 2)
    assert _payloads(collector, "moved") == []

    # An occupant on the first square out: no push for the blocked creature,
    # while the occupant itself (also in the cube) is pushed 10 ft onward.
    collector.drain()
    seed = _seed_where_after_init(4, [5, 5])  # both in-cube goblins fail
    board = Board(width=10, height=10)
    spawns = Spawns(
        party=(Square(2, 2),),
        enemies=(Square(3, 2), Square(4, 2), Square(9, 9)),
    )
    engine, combat, collector, game, wizard, goblins = _aoe_setup(
        ruleset, seed, board, spawns, goblin_hp=60
    )
    proposal = SpellCastProposal(
        actor_id=wizard.id, spell_id="thunderwave", slot_level=1
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    assert combat.positions[goblins[0].id] == Square(3, 2)
    assert combat.positions[goblins[1].id] == Square(6, 2)
    moved = _payloads(collector, "moved")
    assert len(moved) == 1
    assert moved[0]["character_id"] == str(goblins[1].id)
    assert moved[0]["feet"] == 10

    # A wall two squares out: the push lands on the last open square.
    collector.drain()
    seed = _seed_where_after_init(4, [5])
    board = Board(width=10, height=10, walls=frozenset({Square(5, 2)}))
    spawns = Spawns(
        party=(Square(2, 2),),
        enemies=(Square(3, 2), Square(9, 8), Square(9, 9)),
    )
    engine, combat, collector, game, wizard, goblins = _aoe_setup(
        ruleset, seed, board, spawns, goblin_hp=60
    )
    proposal = SpellCastProposal(
        actor_id=wizard.id, spell_id="thunderwave", slot_level=1
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    assert combat.positions[goblins[0].id] == Square(4, 2)
    moved = _payloads(collector, "moved")
    assert len(moved) == 1
    assert moved[0]["feet"] == 5


def test_fireball_upcast_adds_a_die(ruleset):
    seed = _seed_where_after_init(4, [5])  # the goblin fails the dex save
    board = Board(width=10, height=10)
    spawns = Spawns(
        party=(Square(0, 0),), enemies=(Square(2, 0), Square(9, 8), Square(9, 9))
    )
    engine, combat, collector, game, wizard, goblins = _aoe_setup(
        ruleset, seed, board, spawns, wizard_level=7, goblin_hp=60
    )
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="fireball",
        slot_level=4,
        target_id=goblins[0].id,
    )

    result = engine.resolve(game, combat, proposal, collector)

    assert result.valid
    damage = _payloads(collector, "damage_applied")
    # 8d6 base + 1d6 per slot level above 3 = 9d6 at slot level 4.
    mirror = _mirror_dice(seed, n_init=4)
    mirror.roll_d20()  # the failed dex save
    assert damage[0]["amount"] == mirror.roll(9, 6).total
    spent = _payloads(collector, "slot_spent")
    assert spent[0]["level"] == 4 and spent[0]["remaining"] == 0
    assert wizard.spell_slots_used[3] == 1


def test_aoe_spares_creatures_behind_walls(ruleset):
    seed = _seed_where_after_init(4, [5])
    board = Board(width=10, height=10, walls=frozenset({Square(4, 2)}))
    spawns = Spawns(
        party=(Square(2, 2),),
        enemies=(Square(2, 3), Square(5, 2), Square(9, 9)),
    )
    engine, combat, collector, game, wizard, goblins = _aoe_setup(
        ruleset, seed, board, spawns, wizard_level=5
    )
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="fireball",
        slot_level=3,
        target_id=goblins[0].id,
        origin=Square(2, 2),  # centered on the caster's square
    )

    result = engine.resolve(game, combat, proposal, collector)

    assert result.valid
    damage = _payloads(collector, "damage_applied")
    assert len(damage) == 1  # only the goblin before the wall
    assert goblins[0].hit_points.current < goblins[0].hit_points.maximum
    # In radius (15 ft) but no line of effect through the wall: spared.
    assert goblins[1].hit_points.current == goblins[1].hit_points.maximum
    assert goblins[2].hit_points.current == goblins[2].hit_points.maximum


def test_aoe_origin_defaults_to_target_square(ruleset):
    seed = _seed_where_after_init(4, [5])
    board = Board(width=10, height=10)
    spawns = Spawns(
        party=(Square(0, 0),),
        enemies=(Square(6, 6), Square(0, 1), Square(9, 0)),
    )
    engine, combat, collector, game, wizard, goblins = _aoe_setup(
        ruleset, seed, board, spawns, wizard_level=5
    )
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="fireball",
        slot_level=3,
        target_id=goblins[0].id,  # no origin: the sphere centers on (6, 6)
    )

    result = engine.resolve(game, combat, proposal, collector)

    assert result.valid
    casts = _payloads(collector, "spell_cast")
    assert casts[0]["target_ids"] == [str(goblins[0].id)]
    damage = _payloads(collector, "damage_applied")
    assert len(damage) == 1
    # The goblin beside the caster is ~55 ft from the target square: outside.
    assert goblins[1].hit_points.current == goblins[1].hit_points.maximum


# -- save_condition effects (9b) ---------------------------------------------------


def _hold_setup(ruleset, seed: int):
    """A level-3 wizard with hold_person prepared, seated before the goblin.

    The wizard's spell DC is 8 + int (+3) + prof (+2) = 13; the goblin's
    Wisdom save modifier is -1, so a natural <= 13 fails and >= 14 saves.
    """
    wizard = _wizard()
    wizard.level = 3
    wizard.prepare_spells(
        cantrips=("fire_bolt", "sacred_flame"),
        prepared=("magic_missile", "hold_person"),
    )
    goblin = _goblin()
    game = _game(wizard, goblin)
    engine = CombatEngine(DiceRoller(seed=seed), ruleset=ruleset)
    collector = EventCollector(game_id=game.game_id)
    combat = engine.start(game, (*game.party_ids, *game.enemy_ids), collector)
    assert combat.active_actor() == wizard.id
    return engine, combat, collector, game, wizard, goblin


def _hold_proposal(wizard, goblin) -> SpellCastProposal:
    return SpellCastProposal(
        actor_id=wizard.id,
        spell_id="hold_person",
        target_id=goblin.id,
        slot_level=2,
    )


def test_hold_person_data_row_loads(ruleset):
    spell = ruleset.spell("hold_person")

    assert spell.name == "Hold Person"
    assert spell.level == 2
    assert spell.effect == "save_condition"
    assert spell.save_ability == "wis"
    assert spell.save_success == "none"
    assert spell.condition == "paralyzed"
    assert spell.duration_rounds == 10
    assert spell.concentration is True
    assert spell.range_ft == 60
    assert spell.damage_die_count == 0 and spell.damage_die_size == 0
    assert "cleric" in spell.classes and "wizard" in spell.classes


def test_hold_person_paralyzes_on_failed_save(ruleset):
    # 5 - 1 = 4 < DC 13: the Wisdom save fails.
    seed = _seed_where_after_init(2, [5])
    engine, combat, collector, game, wizard, goblin = _hold_setup(ruleset, seed)

    result = engine.resolve(game, combat, _hold_proposal(wizard, goblin), collector)

    assert result.valid
    assert goblin.has_condition(ConditionType.PARALYZED)
    condition = find(goblin, ConditionType.PARALYZED)
    assert condition.save_ability is AbilityType.WISDOM
    assert condition.save_dc == 13
    assert condition.rounds_remaining == 10
    assert condition.source_id == wizard.id
    saves = _payloads(collector, "spell_save_resolved")
    assert saves[0]["spell_id"] == "hold_person"
    assert saves[0]["ability"] == "wis"
    assert saves[0]["dc"] == 13
    assert saves[0]["success"] is False
    applied = _payloads(collector, "spell_effect_applied")
    assert applied == [
        {
            "character_id": str(goblin.id),
            "spell_id": "hold_person",
            "kind": "condition",
        }
    ]
    assert _payloads(collector, "condition_applied")[0]["condition_type"] == "paralyzed"
    assert _payloads(collector, "damage_applied") == []
    spent = _payloads(collector, "slot_spent")
    assert spent[0]["level"] == 2 and spent[0]["remaining"] == 1
    assert wizard.spell_slots_used[1] == 1


def test_hold_person_successful_save_applies_nothing(ruleset):
    # 15 - 1 = 14 >= DC 13: the Wisdom save succeeds.
    seed = _seed_where_after_init(2, [15])
    engine, combat, collector, game, wizard, goblin = _hold_setup(ruleset, seed)

    result = engine.resolve(game, combat, _hold_proposal(wizard, goblin), collector)

    assert result.valid
    assert not goblin.has_condition(ConditionType.PARALYZED)
    saves = _payloads(collector, "spell_save_resolved")
    assert saves[0]["success"] is True
    assert _payloads(collector, "spell_effect_applied") == []
    assert _payloads(collector, "condition_applied") == []


def _seed_hold_person_recovery(first: int, fail_all: bool) -> int:
    """A seed seating the wizard first whose cast-save d20 is `first` and
    whose next ten d20s (the recovery saves) all fail (or, with
    ``fail_all=False``, whose first recovery save succeeds)."""
    for seed in range(1_000_000):
        roller = DiceRoller(seed=seed)
        w, g = (roller.roll_d20().natural for _ in range(2))
        if not (w + 1 > g + 2 and roller.roll_d20().natural == first):
            continue
        recoveries = [roller.roll_d20().natural for _ in range(10)]
        if fail_all and all(natural <= 13 for natural in recoveries):
            return seed
        if not fail_all and recoveries[0] >= 14:
            return seed
    raise AssertionError("no seed matched the hold-person recovery pattern")


def test_hold_person_condition_expires_after_duration(ruleset):
    # The cast save fails and all ten recovery saves fail: only the duration
    # can end the condition.
    seed = _seed_hold_person_recovery(5, fail_all=True)
    engine, combat, collector, game, wizard, goblin = _hold_setup(ruleset, seed)
    engine.resolve(game, combat, _hold_proposal(wizard, goblin), collector)

    for _ in range(19):  # nine goblin turn-ends: nine failed recovery saves
        engine.advance_turn(game, combat, collector)
    assert goblin.has_condition(ConditionType.PARALYZED)
    assert find(goblin, ConditionType.PARALYZED).rounds_remaining == 1

    engine.advance_turn(game, combat, collector)  # the tenth turn-end expires it
    assert not goblin.has_condition(ConditionType.PARALYZED)
    removed = _payloads(collector, "condition_removed")
    assert removed[-1]["condition_type"] == "paralyzed"
    assert removed[-1]["reason"] == "removed"


def test_hold_person_recovery_save_ends_condition_early(ruleset):
    # The cast save fails (5), then the goblin's first recovery save
    # succeeds: the R4 repeat-save machinery removes the condition at once.
    seed = _seed_hold_person_recovery(5, fail_all=False)
    engine, combat, collector, game, wizard, goblin = _hold_setup(ruleset, seed)
    engine.resolve(game, combat, _hold_proposal(wizard, goblin), collector)
    assert goblin.has_condition(ConditionType.PARALYZED)

    engine.advance_turn(game, combat, collector)  # the wizard's turn ends
    engine.advance_turn(game, combat, collector)  # the goblin's turn ends

    assert not goblin.has_condition(ConditionType.PARALYZED)
    recoveries = _payloads(collector, "recovery_save_resolved")
    assert recoveries[-1]["condition_type"] == "paralyzed"
    assert recoveries[-1]["success"] is True
    removed = _payloads(collector, "condition_removed")
    assert removed[-1]["condition_type"] == "paralyzed"
    assert removed[-1]["reason"] == "recovered"


def test_hold_person_cannot_target_a_dying_creature(ruleset):
    seed = _seed_where_after_init(2, [5])
    engine, combat, collector, game, wizard, goblin = _hold_setup(ruleset, seed)
    goblin.hit_points = HitPoints(current=0, maximum=7)
    combat.dying[goblin.id] = DeathSaveTracker()

    result = engine.resolve(game, combat, _hold_proposal(wizard, goblin), collector)

    assert not result.valid
    assert result.reason == "invalid target"
    assert not goblin.has_condition(ConditionType.PARALYZED)
    assert wizard.spell_slots_used[1] == 0  # rejected before the slot is spent


def test_save_condition_rejects_an_inactive_combat():
    """The shared condition application refuses to run outside an active
    combat (R4 rule); the target itself is not defeated, only the combat
    status is ENDED."""
    ruleset = load_ruleset(DATA)
    seed = _seed_where_after_init(2, [5])
    engine, combat, collector, game, wizard, goblin = _hold_setup(ruleset, seed)
    engine.resolve(game, combat, _hold_proposal(wizard, goblin), collector)
    assert goblin.has_condition(ConditionType.PARALYZED)
    combat.status = CombatStatus.ENDED

    result = apply_condition(
        game,
        combat,
        EventCollector(game_id=game.game_id),
        goblin.id,
        ActiveCondition(ConditionType.PARALYZED),
    )

    assert not result.valid
    assert result.reason == "combat is not active"


# -- heal / utility / bonus-action casting (9c) ------------------------------------


def _cleric() -> Character:
    cleric = Character(
        id=CharacterId.generate(),
        name="Cara",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.CLERIC,
        level=1,
        ability_scores=AbilityScores(
            strength=8,
            dexterity=13,
            constitution=12,
            intelligence=10,
            wisdom=16,
            charisma=10,
        ),
        armor_class=12,
        speed_ft=30,
        hit_points=HitPoints(current=10, maximum=10),
    )
    cleric.prepare_spells(cantrips=("sacred_flame",), prepared=())
    return cleric


def _wounded_ally(
    hp_current: int = 4, hp_max: int = 20, name: str = "Arin"
) -> Character:
    ally = Character(
        id=CharacterId.generate(),
        name=name,
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.FIGHTER,
        level=1,
        ability_scores=AbilityScores(
            strength=16,
            dexterity=12,
            constitution=14,
            intelligence=10,
            wisdom=10,
            charisma=10,
        ),
        armor_class=16,
        speed_ft=30,
        hit_points=HitPoints(current=hp_current, maximum=hp_max),
    )
    return ally


def _heal_setup(
    ruleset, seed: int, prepared: tuple[str, ...], cleric_level: int = 1
):
    """Cleric + wounded ally (tie on initiative keeps the cleric first)."""
    cleric = _cleric()
    cleric.level = cleric_level
    cleric.prepare_spells(cantrips=("sacred_flame",), prepared=prepared)
    ally = _wounded_ally()
    game = _game(cleric, ally)
    engine = CombatEngine(DiceRoller(seed=seed), ruleset=ruleset)
    collector = EventCollector(game_id=game.game_id)
    combat = engine.start(game, (*game.party_ids,), collector)
    assert combat.active_actor() == cleric.id
    return engine, combat, collector, game, cleric, ally


def _seed_heal(wanted: int, die_size: int = 8) -> int:
    """A seed seating the cleric first (2 party d20s) whose next roll of
    1d<die_size> totals `wanted`.

    Cleric and ally share the +1 dex modifier, so an initiative tie keeps
    the roster order (cleric first); the search requires the cleric's
    natural roll to be at least the ally's.
    """
    for seed in range(1_000_000):
        roller = DiceRoller(seed=seed)
        cleric = roller.roll_d20().natural
        ally = roller.roll_d20().natural
        if cleric < ally:
            continue
        if roller.roll(1, die_size).total == wanted:
            return seed
    raise AssertionError("no seed rolled the wanted d8")


def test_cure_wounds_data_row_loads(ruleset):
    spell = ruleset.spell("cure_wounds")

    assert spell.name == "Cure Wounds"
    assert spell.level == 1
    assert spell.effect == "heal"
    assert spell.casting_time == "action"
    assert spell.range_ft == 5
    assert spell.scaling == "slot_level"
    assert spell.damage_die_count == 1 and spell.damage_die_size == 8
    assert "cleric" in spell.classes


def test_healing_word_data_row_loads(ruleset):
    spell = ruleset.spell("healing_word")

    assert spell.effect == "heal"
    assert spell.casting_time == "bonus_action"
    assert spell.range_ft == 60
    assert spell.scaling == "slot_level"
    assert spell.damage_die_count == 1 and spell.damage_die_size == 4


def test_detect_magic_data_row_loads(ruleset):
    spell = ruleset.spell("detect_magic")

    assert spell.effect == "utility"
    assert spell.ritual is True
    assert spell.range_ft == 0
    assert "cleric" in spell.classes and "wizard" in spell.classes


def test_burning_hands_data_row_loads(ruleset):
    spell = ruleset.spell("burning_hands")

    assert spell.effect == "aoe_save_damage"
    assert spell.aoe == "cone(15)"
    assert spell.save_ability == "dex"
    assert spell.save_success == "half"
    assert spell.damage_die_count == 3 and spell.damage_die_size == 6
    assert spell.scaling == "slot_level"


def test_cure_wounds_heals_clamped(ruleset):
    # 1d8+3 with the d8 seeded to 5: 4/20 -> 12/20.
    seed = _seed_heal(5)
    engine, combat, collector, game, cleric, ally = _heal_setup(
        ruleset, seed, prepared=("cure_wounds",)
    )

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id, spell_id="cure_wounds", slot_level=1,
            target_id=ally.id,
        ),
        collector,
    )

    assert result.valid
    assert ally.hit_points.current == 12
    assert ally.hit_points.maximum == 20
    healing = _payloads(collector, "healing_applied")
    assert len(healing) == 1
    assert healing[0]["amount"] == 8  # 5 + the wisdom modifier 3
    assert healing[0]["hp_before"] == 4
    spent = _payloads(collector, "slot_spent")
    assert spent and spent[0]["level"] == 1 and spent[0]["remaining"] == 1


def test_cure_wounds_upcast_adds_a_die(ruleset):
    seed = _seed_heal(3)
    engine, combat, collector, game, cleric, ally = _heal_setup(
        ruleset, seed, prepared=("cure_wounds",), cleric_level=3
    )
    mirror = DiceRoller(seed=seed)
    mirror.roll_d20()
    mirror.roll_d20()

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id, spell_id="cure_wounds", slot_level=2,
            target_id=ally.id,
        ),
        collector,
    )

    assert result.valid
    expected = mirror.roll(2, 8).total + 3  # 2d8 at slot level 2, +3 wis
    healing = _payloads(collector, "healing_applied")
    assert healing[0]["amount"] == expected
    spent = _payloads(collector, "slot_spent")
    assert spent[0]["level"] == 2


def test_heal_cannot_target_an_enemy(ruleset):
    seed = _seed_heal(5)
    cleric = _cleric()
    cleric.prepare_spells(cantrips=("sacred_flame",), prepared=("cure_wounds",))
    ally = _wounded_ally()
    goblin = _goblin()
    game = _game(cleric, ally, goblin)
    engine = CombatEngine(DiceRoller(seed=seed), ruleset=ruleset)
    collector = EventCollector(game_id=game.game_id)
    combat = engine.start(game, (*game.party_ids, *game.enemy_ids), collector)
    assert combat.active_actor() == cleric.id

    result = engine.validate(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id, spell_id="cure_wounds", slot_level=1,
            target_id=goblin.id,
        ),
    )

    assert not result.valid
    assert result.error_code == "invalid_target"
    assert cleric.spell_slots_used[1] == 0


def test_healing_word_uses_bonus_action(ruleset):
    seed = _seed_heal(2, die_size=4)
    engine, combat, collector, game, cleric, ally = _heal_setup(
        ruleset, seed, prepared=("healing_word",)
    )

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id, spell_id="healing_word", slot_level=1,
            target_id=ally.id,
        ),
        collector,
    )

    assert result.valid
    assert ally.hit_points.current == 4 + 2 + 3  # 1d4(2) + wis 3
    # The bonus pool is spent; the main action stays available.
    assert combat.economy.bonus_action_taken is True
    assert combat.economy.action_taken is False

    second = engine.validate(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id, spell_id="healing_word", slot_level=1,
            target_id=ally.id,
        ),
    )

    assert not second.valid
    assert second.error_code == "action_unavailable"


def test_bonus_action_cast_spends_the_bonus_pool_not_the_action():
    engine, combat, collector, game, wizard, goblin = _spell_setup(_FakeRuleset())
    wizard.prepare_spells(cantrips=(), prepared=("test_bonus",))
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="test_bonus",
        target_id=goblin.id,
        slot_level=1,
    )

    result = engine.resolve(game, combat, proposal, collector)

    assert result.valid
    assert combat.economy.bonus_action_taken is True
    assert combat.economy.action_taken is False
    assert len(_payloads(collector, "damage_applied")) == 1


def test_bonus_action_cast_follows_the_action():
    # SRD action economy: a bonus-action cast is legal after the main action.
    engine, combat, collector, game, wizard, goblin = _spell_setup(_FakeRuleset())
    wizard.prepare_spells(cantrips=(), prepared=("test_action", "test_bonus"))
    first = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=wizard.id, spell_id="test_action", target_id=goblin.id,
            slot_level=1,
        ),
        collector,
    )
    assert first.valid
    assert combat.economy.action_taken is True

    second = engine.validate(
        game,
        combat,
        SpellCastProposal(
            actor_id=wizard.id, spell_id="test_bonus", target_id=goblin.id,
            slot_level=1,
        ),
    )

    assert second.valid


def test_utility_cast_records_the_utility_marker():
    engine, combat, collector, game, wizard, goblin = _spell_setup(_FakeRuleset())
    wizard.prepare_spells(cantrips=(), prepared=("test_utility",))

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(actor_id=wizard.id, spell_id="test_utility", slot_level=1),
        collector,
    )

    assert result.valid
    types = _types(collector)
    assert "spell_cast" in types
    markers = _payloads(collector, "spell_effect_applied")
    assert len(markers) == 1
    assert markers[0]["kind"] == "utility"
    assert markers[0]["spell_id"] == "test_utility"
    # A leveled utility spell still spends its slot.
    spent = _payloads(collector, "slot_spent")
    assert spent and spent[0]["level"] == 1


def test_burning_hands_saves_per_creature(ruleset):
    # Two goblins stand inside the 15-ft cone east of the caster: two saves.
    seed = _seed_where_after_init(3, [5, 5])  # both dex saves fail (5+2 < 13)
    board = Board(width=10, height=10)
    spawns = Spawns(
        party=(Square(2, 5),), enemies=(Square(4, 4), Square(4, 6))
    )
    wizard = _wizard()
    wizard.prepare_spells(
        cantrips=("fire_bolt",), prepared=("burning_hands",)
    )
    goblins = [_goblin(f"Goblin {i}") for i in range(2)]
    game = _game(wizard, *goblins)
    engine = CombatEngine(DiceRoller(seed=seed), ruleset=ruleset)
    collector = EventCollector(game_id=game.game_id)
    combat = engine.start(
        game, (*game.party_ids, *game.enemy_ids), collector,
        board=board, spawns=spawns,
    )
    assert combat.active_actor() == wizard.id

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=wizard.id, spell_id="burning_hands", slot_level=1,
            direction="e",
        ),
        collector,
    )

    assert result.valid
    saves = _payloads(collector, "spell_save_resolved")
    assert len(saves) == 2
    assert all(save["spell_id"] == "burning_hands" for save in saves)
    damage = _payloads(collector, "damage_applied")
    assert len(damage) == 2
    for goblin, payload in zip(goblins, damage, strict=True):
        assert goblin.hit_points.current < goblin.hit_points.maximum
        assert payload["hp_before"] == goblin.hit_points.maximum


# -- multi-target casts (spell-vocabulary-growth Task 1) ---------------------------


def _mirror_after(seed: int, n_init: int) -> DiceRoller:
    """A roller advanced past ``n_init`` initiative d20 rolls."""
    roller = DiceRoller(seed=seed)
    for _ in range(n_init):
        roller.roll_d20()
    return roller


def _party_seed_first(n_init: int) -> int:
    """A seed seating participant 0 first among same-dex party members."""
    for seed in range(1_000_000):
        roller = DiceRoller(seed=seed)
        rolls = [roller.roll_d20().natural for _ in range(n_init)]
        if all(roll <= rolls[0] for roll in rolls[1:]):
            return seed
    raise AssertionError("no seed seated the leader first")


def _multi_heal_setup(ruleset, seed: int, board=None, spawns=None):
    cleric = _cleric()
    cleric.level = 5
    cleric.prepare_spells(
        cantrips=("sacred_flame",), prepared=("mass_healing_word",)
    )
    allies = []
    for index in range(3):
        ally = _wounded_ally()
        ally.name = f"Ally {index + 1}"
        allies.append(ally)
    game = _game(cleric, *allies)
    engine = CombatEngine(DiceRoller(seed=seed), ruleset=ruleset)
    collector = EventCollector(game_id=game.game_id)
    combat = engine.start(
        game, tuple(game.party_ids), collector, board=board, spawns=spawns
    )
    assert combat.active_actor() == cleric.id
    return engine, combat, collector, game, cleric, allies


def test_multi_target_heal_restores_each_named_ally(ruleset):
    seed = _party_seed_first(4)
    engine, combat, collector, game, cleric, allies = _multi_heal_setup(
        ruleset, seed
    )
    order = (allies[2].id, allies[0].id, allies[1].id)
    proposal = SpellCastProposal(
        actor_id=cleric.id,
        spell_id="mass_healing_word",
        slot_level=3,
        target_ids=order,
    )

    result = engine.resolve(game, combat, proposal, collector)

    assert result.valid
    casts = _payloads(collector, "spell_cast")
    assert casts[0]["target_ids"] == [str(target) for target in order]
    healing = _payloads(collector, "healing_applied")
    assert [payload["character_id"] for payload in healing] == [
        str(target) for target in order
    ]
    mirror = _mirror_after(seed, 4)
    expected = [mirror.roll(1, 4).total + 3 for _ in order]  # 1d4 + wis 3
    assert [payload["amount"] for payload in healing] == expected
    by_id = dict(zip(order, expected, strict=True))
    for ally in allies:
        assert ally.hit_points.current == 4 + by_id[ally.id]
    spent = _payloads(collector, "slot_spent")
    assert spent[0]["level"] == 3 and spent[0]["remaining"] == 1


def test_multi_target_count_must_match_targets_count(ruleset):
    seed = _party_seed_first(4)
    engine, combat, collector, game, cleric, allies = _multi_heal_setup(
        ruleset, seed
    )
    proposal = SpellCastProposal(
        actor_id=cleric.id,
        spell_id="mass_healing_word",
        slot_level=3,
        target_ids=(allies[0].id, allies[1].id),  # 2 named for a 3-target row
    )

    result = engine.resolve(game, combat, proposal, collector)

    assert not result.valid
    assert result.error_code == "invalid_action"
    assert "3" in result.reason
    assert cleric.spell_slots_used == (0, 0, 0, 0, 0, 0, 0, 0, 0)
    assert combat.economy.action_taken is False
    assert combat.economy.bonus_action_taken is False
    assert all(ally.hit_points.current == 4 for ally in allies)
    assert _payloads(collector, "healing_applied") == []
    assert _payloads(collector, "slot_spent") == []


def test_multi_target_cast_rejects_when_any_target_is_invalid(ruleset):
    seed = _party_seed_first(4)
    board = Board(width=20, height=1)
    spawns = Spawns(
        party=(Square(0, 0), Square(1, 0), Square(2, 0), Square(13, 0)),
        enemies=(),
    )
    engine, combat, collector, game, cleric, allies = _multi_heal_setup(
        ruleset, seed, board=board, spawns=spawns
    )
    proposal = SpellCastProposal(
        actor_id=cleric.id,
        spell_id="mass_healing_word",
        slot_level=3,
        target_ids=tuple(ally.id for ally in allies),  # ally 2 is 65 ft away
    )

    result = engine.resolve(game, combat, proposal, collector)

    assert not result.valid
    assert result.error_code == "invalid_target"
    assert result.reason == "target is out of range"
    assert cleric.spell_slots_used == (0, 0, 0, 0, 0, 0, 0, 0, 0)
    assert combat.economy.action_taken is False
    assert combat.economy.bonus_action_taken is False
    assert all(ally.hit_points.current == 4 for ally in allies)
    assert _payloads(collector, "spell_cast") == []
    assert _types(collector)[-1] == "action_rejected"


def test_scorching_ray_rolls_in_target_order(ruleset):
    def _scorching_seed() -> int:
        # The attack rolls [15, 5, 15] hit, miss, hit; the first hit's 3d6
        # damage dice sit between the first and second attack d20s.
        for seed in range(1_000_000):
            roller = DiceRoller(seed=seed)
            init = [roller.roll_d20().natural for _ in range(4)]
            if not all(init[0] + 1 > goblin + 2 for goblin in init[1:]):
                continue
            rolls = []
            for _ in range(3):
                roll = roller.roll_d20().natural
                rolls.append(roll)
                if roll + 5 >= 13:
                    roller.roll(3, 6)
            if rolls == [15, 5, 15]:
                return seed
        raise AssertionError("no scorching ray seed")

    seed = _scorching_seed()
    wizard = _wizard()
    wizard.level = 3
    wizard.prepare_spells(
        cantrips=("fire_bolt",), prepared=("scorching_ray",)
    )
    goblins = [_goblin(f"Goblin {i}", hp=60) for i in range(3)]
    game = _game(wizard, *goblins)
    engine = CombatEngine(DiceRoller(seed=seed), ruleset=ruleset)
    collector = EventCollector(game_id=game.game_id)
    combat = engine.start(game, (*game.party_ids, *game.enemy_ids), collector)
    assert combat.active_actor() == wizard.id
    order = (goblins[2].id, goblins[0].id, goblins[1].id)
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="scorching_ray",
        slot_level=2,
        target_ids=order,
    )

    result = engine.resolve(game, combat, proposal, collector)

    assert result.valid
    attacks = _payloads(collector, "attack_resolved")
    assert [payload["target_id"] for payload in attacks] == [
        str(target) for target in order
    ]
    assert [payload["roll"] for payload in attacks] == [15, 5, 15]
    assert [payload["hit"] for payload in attacks] == [True, False, True]
    mirror = _mirror_after(seed, 4)
    mirror.roll_d20()  # 15: hit
    first_damage = mirror.roll(3, 6).total
    mirror.roll_d20()  # 5: miss, no damage dice rolled
    mirror.roll_d20()  # 15: hit
    second_damage = mirror.roll(3, 6).total
    damage = _payloads(collector, "damage_applied")
    assert [payload["character_id"] for payload in damage] == [
        str(goblins[2].id),
        str(goblins[1].id),
    ]
    assert [payload["amount"] for payload in damage] == [
        first_damage,
        second_damage,
    ]
    assert goblins[2].hit_points.current == 60 - first_damage
    assert goblins[1].hit_points.current == 60 - second_damage
    assert goblins[0].hit_points.current == 60


def test_chain_lightning_saves_each_target_independently(ruleset):
    def _chain_seed() -> int:
        for seed in range(1_000_000):
            roller = DiceRoller(seed=seed)
            init = [roller.roll_d20().natural for _ in range(5)]
            if not all(init[0] + 1 > goblin + 2 for goblin in init[1:]):
                continue
            outcomes = []
            for _ in range(4):
                save = roller.roll_d20().natural
                outcomes.append(save + 2 >= 15)  # goblin dex +2 vs DC 15
                roller.roll(10, 8)
            if outcomes == [False, True, False, True]:
                return seed
        raise AssertionError("no chain-lightning save pattern seed")

    seed = _chain_seed()
    wizard = _wizard()
    wizard.level = 11  # one 6th-level slot
    wizard.prepare_spells(
        cantrips=("fire_bolt",), prepared=("chain_lightning",)
    )
    goblins = [_goblin(f"Goblin {i}", hp=100) for i in range(4)]
    game = _game(wizard, *goblins)
    engine = CombatEngine(DiceRoller(seed=seed), ruleset=ruleset)
    collector = EventCollector(game_id=game.game_id)
    combat = engine.start(game, (*game.party_ids, *game.enemy_ids), collector)
    assert combat.active_actor() == wizard.id
    order = (goblins[2].id, goblins[0].id, goblins[3].id, goblins[1].id)
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="chain_lightning",
        slot_level=6,
        target_ids=order,
    )

    result = engine.resolve(game, combat, proposal, collector)

    assert result.valid
    saves = _payloads(collector, "spell_save_resolved")
    assert [payload["character_id"] for payload in saves] == [
        str(target) for target in order
    ]
    assert all(payload["ability"] == "dex" for payload in saves)
    assert all(payload["dc"] == 15 for payload in saves)
    assert [payload["success"] for payload in saves] == [
        False,
        True,
        False,
        True,
    ]
    mirror = _mirror_after(seed, 5)
    expected = []
    for success in (False, True, False, True):
        mirror.roll_d20()  # the target's own save
        rolled = mirror.roll(10, 8).total
        expected.append(rolled // 2 if success else rolled)
    damage = _payloads(collector, "damage_applied")
    assert [payload["character_id"] for payload in damage] == [
        str(target) for target in order
    ]
    assert [payload["amount"] for payload in damage] == expected
    for target, amount in zip(order, expected, strict=True):
        assert game.characters[target].hit_points.current == 100 - amount
    spent = _payloads(collector, "slot_spent")
    assert spent[0]["level"] == 6 and spent[0]["remaining"] == 0
    assert wizard.spell_slots_used[5] == 1


# --- duration-tracked numeric buffs (spell-vocabulary-growth Task 2) -------------


def _buff_wizard(level: int = 1) -> Character:
    wizard = Character(
        id=CharacterId.generate(),
        name="Wex",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.WIZARD,
        level=level,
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
        hit_points=HitPoints(current=10 * level, maximum=10 * level),
    )
    wizard.prepare_spells(
        cantrips=("fire_bolt",),
        prepared=("longstrider", "expeditious_retreat", "haste"),
    )
    return wizard


def _buff_cleric(level: int = 3) -> Character:
    cleric = Character(
        id=CharacterId.generate(),
        name="Cael",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.CLERIC,
        level=level,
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
        hit_points=HitPoints(current=80, maximum=80),
    )
    cleric.prepare_spells(
        cantrips=("sacred_flame",), prepared=("shield_of_faith",)
    )
    return cleric


def _buff_ally() -> Character:
    return Character(
        id=CharacterId.generate(),
        name="Brom",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.FIGHTER,
        level=1,
        ability_scores=AbilityScores(
            strength=16,
            dexterity=14,
            constitution=14,
            intelligence=10,
            wisdom=10,
            charisma=9,
        ),
        armor_class=16,
        speed_ft=30,
        hit_points=HitPoints(current=20, maximum=20),
    )


def _seat_first(combat, character: Character) -> None:
    index = next(
        i for i, entry in enumerate(combat.entries)
        if entry.character_id == character.id
    )
    combat.entries.insert(0, combat.entries.pop(index))
    combat.turn_index = 0
    combat.economy = ActionEconomy(movement_budget_ft=character.speed_ft)


def _buff_scene(ruleset, *party):
    goblin = _goblin()
    game = _game(*party, goblin)
    engine = CombatEngine(DiceRoller(seed=1), ruleset=ruleset)
    collector = EventCollector(game_id=game.game_id)
    combat = engine.start(game, (*game.party_ids, *game.enemy_ids), collector)
    _seat_first(combat, party[0])
    collector.drain()
    return engine, combat, collector, game, goblin


def test_shield_of_faith_adds_two_to_ac_while_concentration_holds(ruleset):
    cleric = _buff_cleric()
    ally = _buff_ally()
    engine, combat, collector, game, goblin = _buff_scene(ruleset, cleric, ally)
    proposal = SpellCastProposal(
        actor_id=cleric.id,
        spell_id="shield_of_faith",
        target_id=ally.id,
        slot_level=1,
    )

    result = engine.resolve(game, combat, proposal, collector)

    assert result.valid
    assert cleric.concentrating_on == "shield_of_faith"
    buff = active_effects(combat, ally.id)[0]
    assert buff.spell_id == "shield_of_faith"
    assert buff.caster_id == cleric.id
    assert buff.kind == "ac" and buff.value == 2
    assert buff.rounds_remaining is None
    assert modifiers_for(combat, ally.id).ac_bonus == 2
    assert [effect.kind for effect in active_effects(combat, ally.id)] == ["ac"]
    assert effective_ac(
        ally, modifiers=modifiers_for(combat, ally.id)
    ) == ally.armor_class + 2
    markers = _payloads(collector, "spell_effect_applied")
    assert markers[-1] == {
        "character_id": str(ally.id),
        "spell_id": "shield_of_faith",
        "kind": "buff",
    }

    # The weapon-attack path reads the same lookup.
    while combat.active_actor() != goblin.id:
        engine.advance_turn(game, combat, collector)
    collector.drain()
    attack = AttackProposal(actor_id=goblin.id, target_id=ally.id)
    assert engine.resolve(game, combat, attack, collector).valid
    resolved = _payloads(collector, "attack_resolved")[-1]
    assert resolved["target_ac"] == ally.armor_class + 2


def test_longstrider_adds_ten_feet_to_the_movement_budget(ruleset):
    wizard = _buff_wizard()
    engine, combat, collector, game, goblin = _buff_scene(ruleset, wizard)
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="longstrider",
        target_id=wizard.id,
        slot_level=1,
    )

    result = engine.resolve(game, combat, proposal, collector)

    assert result.valid
    assert wizard.concentrating_on is None  # longstrider is not concentration
    buff = active_effects(combat, wizard.id)[0]
    assert buff.kind == "speed" and buff.value == 10
    assert buff.rounds_remaining == 600
    assert speed_bonus(combat, wizard.id) == 10

    engine.advance_turn(game, combat, collector)  # wizard's turn ends
    engine.advance_turn(game, combat, collector)  # goblin's turn ends
    assert combat.active_actor() == wizard.id
    assert combat.economy.movement_budget_ft == wizard.speed_ft + 10 == 40

    # Dash adds the buffed speed too (not the unbuffed base).
    dash = GenericActionProposal(actor_id=wizard.id, action_type=ActionType.DASH)
    assert engine.resolve(game, combat, dash, collector).valid
    assert combat.economy.movement_budget_ft == 80


def test_haste_doubles_speed_and_adds_two_ac(ruleset):
    wizard = _buff_wizard(level=5)
    engine, combat, collector, game, goblin = _buff_scene(ruleset, wizard)
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="haste",
        target_id=wizard.id,
        slot_level=3,
    )

    result = engine.resolve(game, combat, proposal, collector)

    assert result.valid
    buff = active_effects(combat, wizard.id)[0]
    assert buff.spell_id == "haste"
    assert buff.kind == "haste" and buff.value == 0
    assert buff.rounds_remaining is None
    assert modifiers_for(combat, wizard.id).ac_bonus == 2
    assert speed_doubled(combat, wizard.id) is True
    assert effective_ac(
        wizard, modifiers=modifiers_for(combat, wizard.id)
    ) == wizard.armor_class + 2

    engine.advance_turn(game, combat, collector)
    engine.advance_turn(game, combat, collector)
    assert combat.active_actor() == wizard.id
    assert combat.economy.movement_budget_ft == wizard.speed_ft * 2


def test_buff_expires_after_duration_rounds(ruleset):
    class _ShortLongstrider:
        def __init__(self, inner):
            self._inner = inner

        def spell(self, spell_id):
            spell = self._inner.spell(spell_id)
            if spell_id == "longstrider":
                return replace(spell, duration_rounds=2)
            return spell

        def __getattr__(self, name):
            return getattr(self._inner, name)

    wizard = _buff_wizard()
    engine, combat, collector, game, goblin = _buff_scene(
        _ShortLongstrider(ruleset), wizard
    )
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="longstrider",
        target_id=wizard.id,
        slot_level=1,
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    assert active_effects(combat, wizard.id)[0].rounds_remaining == 2

    engine.advance_turn(game, combat, collector)  # wizard's turn ends: 2 -> 1
    assert active_effects(combat, wizard.id)[0].rounds_remaining == 1
    engine.advance_turn(game, combat, collector)  # goblin's turn ends
    engine.advance_turn(game, combat, collector)  # wizard's turn starts/ends

    assert active_effects(combat, wizard.id) == []
    assert speed_bonus(combat, wizard.id) == 0


def test_buff_clears_on_concentration_break(ruleset):
    cleric = _buff_cleric()
    ally = _buff_ally()
    engine, combat, collector, game, goblin = _buff_scene(ruleset, cleric, ally)
    proposal = SpellCastProposal(
        actor_id=cleric.id,
        spell_id="shield_of_faith",
        target_id=ally.id,
        slot_level=1,
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    assert active_effects(combat, ally.id)

    applied = engine.apply_condition(
        game,
        combat,
        collector,
        cleric.id,
        ActiveCondition(type=ConditionType.STUNNED),
    )

    assert applied.valid
    assert cleric.concentrating_on is None
    assert active_effects(combat, ally.id) == []
    assert modifiers_for(combat, ally.id).ac_bonus == 0
    broken = _payloads(collector, "concentration_broken")
    assert broken[-1]["spell_id"] == "shield_of_faith"
    assert broken[-1]["reason"] == "incapacitated"


def test_buff_clears_when_the_caster_fails_a_concentration_save(ruleset):
    cleric = _buff_cleric()
    ally = _buff_ally()
    engine, combat, collector, game, goblin = _buff_scene(ruleset, cleric, ally)
    proposal = SpellCastProposal(
        actor_id=cleric.id,
        spell_id="shield_of_faith",
        target_id=ally.id,
        slot_level=1,
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    assert active_effects(combat, ally.id)

    apply_damage_and_drop(
        game, combat, collector, cleric, 60, DiceRoller(seed=1)
    )

    assert cleric.concentrating_on is None
    assert active_effects(combat, ally.id) == []
    assert modifiers_for(combat, ally.id).ac_bonus == 0
    broken = _payloads(collector, "concentration_broken")
    assert broken[-1]["reason"] == "damage"


def test_same_spell_effect_replaces_and_other_spells_coexist(ruleset):
    wizard = _buff_wizard()
    cleric = _buff_cleric()
    ally = _buff_ally()
    engine, combat, collector, game, goblin = _buff_scene(
        ruleset, wizard, cleric, ally
    )
    first = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="longstrider",
        target_id=ally.id,
        slot_level=1,
    )
    assert engine.resolve(game, combat, first, collector).valid
    assert active_effects(combat, ally.id)[0].spell_id == "longstrider"
    assert speed_bonus(combat, ally.id) == 10

    while combat.active_actor() != cleric.id:
        engine.advance_turn(game, combat, collector)
    second = SpellCastProposal(
        actor_id=cleric.id,
        spell_id="shield_of_faith",
        target_id=ally.id,
        slot_level=1,
    )
    assert engine.resolve(game, combat, second, collector).valid

    # Different spells coexist and combine.
    assert [effect.spell_id for effect in active_effects(combat, ally.id)] == [
        "longstrider",
        "shield_of_faith",
    ]
    assert speed_bonus(combat, ally.id) == 10
    assert modifiers_for(combat, ally.id).ac_bonus == 2

    while combat.active_actor() != wizard.id:
        engine.advance_turn(game, combat, collector)
    recast = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="longstrider",
        target_id=ally.id,
        slot_level=1,
    )
    assert engine.resolve(game, combat, recast, collector).valid

    # Same spell replaces instead of stacking; the other spell is untouched.
    assert [effect.spell_id for effect in active_effects(combat, ally.id)] == [
        "longstrider",
        "shield_of_faith",
    ]
    assert speed_bonus(combat, ally.id) == 10
    assert modifiers_for(combat, ally.id).ac_bonus == 2


def test_expeditious_retreat_self_buff_survives_a_concentration_recast(ruleset):
    wizard = _buff_wizard(level=5)
    engine, combat, collector, game, goblin = _buff_scene(ruleset, wizard)
    haste = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="haste",
        target_id=wizard.id,
        slot_level=3,
    )
    assert engine.resolve(game, combat, haste, collector).valid
    assert active_effects(combat, wizard.id)[0].spell_id == "haste"

    engine.advance_turn(game, combat, collector)
    engine.advance_turn(game, combat, collector)
    retreat = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="expeditious_retreat",
        target_id=wizard.id,
        slot_level=1,
    )
    assert engine.resolve(game, combat, retreat, collector).valid

    assert wizard.concentrating_on == "expeditious_retreat"
    assert combat.economy.bonus_action_taken is True
    assert combat.economy.action_taken is False
    buff = active_effects(combat, wizard.id)[0]
    assert buff.spell_id == "expeditious_retreat"
    assert buff.kind == "speed" and buff.value == 30
    assert speed_bonus(combat, wizard.id) == 30
    assert modifiers_for(combat, wizard.id).ac_bonus == 0
    assert speed_doubled(combat, wizard.id) is False
    broken = _payloads(collector, "concentration_broken")
    assert broken[-1]["spell_id"] == "haste"
    assert broken[-1]["reason"] == "new_spell"


# -- damage-type recording (petrified-condition Task 1) ---------------------------


def test_damage_applied_records_damage_type(ruleset):
    # Spell attack damage path: fire_bolt (fire).
    engine, combat, collector, game, wizard, goblin = _spell_setup(
        ruleset, _seed_wizard_then(11)
    )
    proposal = SpellCastProposal(
        actor_id=wizard.id, spell_id="fire_bolt", target_id=goblin.id
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    assert _payloads(collector, "damage_applied")[-1]["damage_type"] == "fire"

    # Auto damage path: magic_missile (force).
    engine, combat, collector, game, wizard, goblin = _spell_setup(ruleset)
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="magic_missile",
        target_id=goblin.id,
        slot_level=1,
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    assert _payloads(collector, "damage_applied")[-1]["damage_type"] == "force"

    # Save damage path: sacred_flame (radiant), failed save deals damage.
    engine, combat, collector, game, wizard, goblin = _spell_setup(
        ruleset, _seed_wizard_then(5)
    )
    proposal = SpellCastProposal(
        actor_id=wizard.id, spell_id="sacred_flame", target_id=goblin.id
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    assert _payloads(collector, "damage_applied")[-1]["damage_type"] == "radiant"


# -- staged-save conditions: flesh_to_stone (petrified-condition Task 2) ---------


def _flesh_wizard() -> Character:
    """A level-11 wizard (slot 6 available, prof +4, INT +3 -> DC 15)."""
    wizard = _wizard()
    wizard.level = 11
    wizard.prepare_spells(
        cantrips=("fire_bolt", "sacred_flame"),
        prepared=("flesh_to_stone",),
    )
    return wizard


def _flesh_setup(ruleset, seed: int):
    wizard = _flesh_wizard()
    goblin = _goblin()
    game = _game(wizard, goblin)
    engine = CombatEngine(DiceRoller(seed=seed), ruleset=ruleset)
    collector = EventCollector(game_id=game.game_id)
    combat = engine.start(game, (*game.party_ids, *game.enemy_ids), collector)
    assert combat.active_actor() == wizard.id
    return engine, combat, collector, game, wizard, goblin


def _flesh_proposal(wizard, goblin) -> SpellCastProposal:
    return SpellCastProposal(
        actor_id=wizard.id,
        spell_id="flesh_to_stone",
        target_id=goblin.id,
        slot_level=6,
    )


def _seed_flesh_staged(initial_success: bool, stages: list[bool]) -> int:
    """A seed seating the wizard first whose cast-save outcome is
    ``initial_success`` and whose next staged-save outcomes match
    ``stages``. DC 15; goblin Con +0, so 15+ succeeds and 14- fails."""
    for seed in range(100_000):
        roller = DiceRoller(seed=seed)
        w, g = (roller.roll_d20().natural for _ in range(2))
        if not (w + 1 > g + 2):
            continue
        if (roller.roll_d20().natural >= 15) != initial_success:
            continue
        rolls = [roller.roll_d20().natural for _ in stages]
        if all((roll >= 15) == ok for roll, ok in zip(rolls, stages, strict=True)):
            return seed
    raise AssertionError("no seed matched the flesh-to-stone pattern")


def test_flesh_to_stone_data_row_loads(ruleset):
    spell = ruleset.spell("flesh_to_stone")

    assert spell.name == "Flesh to Stone"
    assert spell.level == 6
    assert spell.effect == "staged_condition"
    assert spell.condition == "petrified"
    assert spell.initial_condition == "restrained"
    assert spell.stage_fail_threshold == 3
    assert spell.stage_success_threshold == 3
    assert spell.save_ability == "con"
    assert spell.save_success == "none"
    assert spell.duration_rounds == 10
    assert spell.concentration is True
    assert spell.status == "active"
    assert spell.range_ft == 60
    assert spell.damage_die_count == 0 and spell.damage_die_size == 0


def test_flesh_to_stone_initial_save_success_does_nothing(ruleset):
    seed = _seed_flesh_staged(True, [])
    engine, combat, collector, game, wizard, goblin = _flesh_setup(ruleset, seed)

    result = engine.resolve(game, combat, _flesh_proposal(wizard, goblin), collector)

    assert result.valid
    assert not goblin.has_condition(ConditionType.RESTRAINED)
    assert not goblin.has_condition(ConditionType.PETRIFIED)
    assert goblin.id not in combat.staged_conditions
    assert _payloads(collector, "condition_applied") == []
    assert _payloads(collector, "spell_effect_applied") == []
    saves = _payloads(collector, "spell_save_resolved")
    assert saves[0]["success"] is True
    assert wizard.spell_slots_used[5] == 1
    assert wizard.concentrating_on == "flesh_to_stone"


def test_flesh_to_stone_initial_save_fail_restrains_and_tracks(ruleset):
    seed = _seed_flesh_staged(False, [])
    engine, combat, collector, game, wizard, goblin = _flesh_setup(ruleset, seed)

    result = engine.resolve(game, combat, _flesh_proposal(wizard, goblin), collector)

    assert result.valid
    restrained = find(goblin, ConditionType.RESTRAINED)
    assert restrained is not None
    assert restrained.source_id == wizard.id
    assert restrained.save_ability is None and restrained.save_dc is None
    assert restrained.rounds_remaining is None
    tracker = combat.staged_conditions[goblin.id]
    assert tracker.spell_id == "flesh_to_stone"
    assert tracker.caster_id == wizard.id
    assert tracker.condition is ConditionType.PETRIFIED
    assert tracker.initial_condition is ConditionType.RESTRAINED
    assert tracker.save_ability is AbilityType.CONSTITUTION
    assert tracker.save_dc == 15
    assert tracker.failures_to_commit == 3
    assert tracker.successes_to_end == 3
    assert tracker.failures == 0 and tracker.successes == 0
    assert wizard.spell_slots_used[5] == 1
    assert wizard.concentrating_on == "flesh_to_stone"


def test_flesh_to_stone_reaches_petrified_after_three_failed_saves(ruleset):
    seed = _seed_flesh_staged(False, [False, False, False])
    engine, combat, collector, game, wizard, goblin = _flesh_setup(ruleset, seed)
    engine.resolve(game, combat, _flesh_proposal(wizard, goblin), collector)
    assert goblin.has_condition(ConditionType.RESTRAINED)

    for _ in range(3):
        engine.advance_turn(game, combat, collector)  # wizard's turn ends
        engine.advance_turn(game, combat, collector)  # goblin's staged save

    assert not goblin.has_condition(ConditionType.RESTRAINED)
    assert goblin.has_condition(ConditionType.PETRIFIED)
    assert goblin.id not in combat.staged_conditions
    recoveries = _payloads(collector, "recovery_save_resolved")
    assert len(recoveries) == 3
    assert all(r["condition_type"] == "petrified" for r in recoveries)
    assert all(r["success"] is False for r in recoveries)
    applied = _payloads(collector, "condition_applied")
    petrified_events = [a for a in applied if a["condition_type"] == "petrified"]
    assert len(petrified_events) == 1
    assert petrified_events[0]["source_id"] == str(wizard.id)
    removed = _payloads(collector, "condition_removed")
    restrained_removal = [
        r for r in removed if r["condition_type"] == "restrained"
    ]
    assert restrained_removal[-1]["reason"] == "removed"
    effect = _payloads(collector, "spell_effect_applied")[-1]
    assert effect == {
        "character_id": str(goblin.id),
        "spell_id": "flesh_to_stone",
        "kind": "condition",
    }


def test_flesh_to_stone_frees_after_three_successful_saves(ruleset):
    seed = _seed_flesh_staged(False, [True, True, True])
    engine, combat, collector, game, wizard, goblin = _flesh_setup(ruleset, seed)
    engine.resolve(game, combat, _flesh_proposal(wizard, goblin), collector)
    assert goblin.has_condition(ConditionType.RESTRAINED)

    for _ in range(3):
        engine.advance_turn(game, combat, collector)  # wizard's turn ends
        engine.advance_turn(game, combat, collector)  # goblin's staged save

    assert not goblin.has_condition(ConditionType.RESTRAINED)
    assert not goblin.has_condition(ConditionType.PETRIFIED)
    assert goblin.id not in combat.staged_conditions
    recoveries = _payloads(collector, "recovery_save_resolved")
    assert len(recoveries) == 3
    assert all(r["condition_type"] == "petrified" for r in recoveries)
    assert all(r["success"] is True for r in recoveries)
    removed = _payloads(collector, "condition_removed")
    restrained_removal = [
        r for r in removed if r["condition_type"] == "restrained"
    ]
    assert len(restrained_removal) == 1
    assert restrained_removal[0]["reason"] == "recovered"


# -- effect-modifier layer Task 2: choice plumbing + defensive buff spells ------


def _defense_wizard(level: int = 17, armor_class: int = 12) -> Character:
    wizard = Character(
        id=CharacterId.generate(),
        name="Wex",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.WIZARD,
        level=level,
        ability_scores=AbilityScores(
            strength=8,
            dexterity=13,
            constitution=12,
            intelligence=16,
            wisdom=10,
            charisma=10,
        ),
        armor_class=armor_class,
        speed_ft=30,
        hit_points=HitPoints(current=10 * level, maximum=10 * level),
    )
    wizard.prepare_spells(
        cantrips=("fire_bolt",),
        prepared=(
            "mage_armor",
            "blur",
            "foresight",
            "mind_blank",
            "protection_from_energy",
            "stoneskin",
            "enhance_ability",
            "invisibility",
            "greater_invisibility",
        ),
    )
    return wizard


def _defense_cleric(level: int = 17) -> Character:
    cleric = Character(
        id=CharacterId.generate(),
        name="Cael",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.CLERIC,
        level=level,
        ability_scores=AbilityScores(
            strength=10,
            dexterity=12,
            constitution=12,
            intelligence=10,
            wisdom=16,
            charisma=10,
        ),
        armor_class=15,
        speed_ft=30,
        hit_points=HitPoints(current=10 * level, maximum=10 * level),
    )
    cleric.prepare_spells(
        cantrips=("sacred_flame",),
        prepared=(
            "protection_from_poison",
            "protection_from_energy",
            "enhance_ability",
            "freedom_of_movement",
            "protection_from_evil_and_good",
        ),
    )
    return cleric


def _seed_after(prefix: int, rolls: list[int]) -> int:
    for seed in range(1_000_000):
        roller = DiceRoller(seed=seed)
        for _ in range(prefix):
            roller.roll_d20()
        if [roller.roll_d20().natural for _ in rolls] == rolls:
            return seed
    raise AssertionError("no seed produced the requested rolls")


def test_choice_required_and_closed_on_choice_spells(ruleset):
    wizard = _defense_wizard(level=5)
    engine, combat, collector, game, goblin = _buff_scene(ruleset, wizard)

    # Missing choice: rejected before the slot is spent.
    missing = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="protection_from_energy",
        slot_level=3,
        target_id=wizard.id,
    )
    assert not engine.resolve(game, combat, missing, collector).valid
    assert wizard.spell_slots_used == (0, 0, 0, 0, 0, 0, 0, 0, 0)

    # Invalid choice: rejected before the slot is spent.
    unknown = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="protection_from_energy",
        slot_level=3,
        target_id=wizard.id,
        choice="radiant",
    )
    assert not engine.resolve(game, combat, unknown, collector).valid
    assert wizard.spell_slots_used == (0, 0, 0, 0, 0, 0, 0, 0, 0)
    assert active_effects(combat, wizard.id) == []

    # A choice on a spell that takes none is rejected too.
    stray = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="mage_armor",
        slot_level=1,
        target_id=wizard.id,
        choice="cold",
    )
    assert not engine.resolve(game, combat, stray, collector).valid
    assert wizard.spell_slots_used == (0, 0, 0, 0, 0, 0, 0, 0, 0)

    # The closed valid choice is accepted and stored on the effect.
    valid = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="protection_from_energy",
        slot_level=3,
        target_id=wizard.id,
        choice="cold",
    )
    assert engine.resolve(game, combat, valid, collector).valid
    effect = active_effects(combat, wizard.id)[0]
    assert effect.choice == "cold"
    assert wizard.spell_slots_used[2] == 1


def test_mage_armor_sets_base_ac_13_plus_dex_without_armor(ruleset):
    wizard = _defense_wizard(armor_class=10)
    engine, combat, collector, game, goblin = _buff_scene(ruleset, wizard)

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=wizard.id,
            spell_id="mage_armor",
            slot_level=1,
            target_id=wizard.id,
        ),
        collector,
    )

    assert result.valid
    effect = active_effects(combat, wizard.id)[0]
    assert effect.kind == "mage_armor"
    assert effect.rounds_remaining == 4800  # 8 hours
    assert effect.concentration is False
    assert modifiers_for(combat, wizard.id).ac_base == 13
    # DEX 13 -> +1: base AC becomes 13 + 1 = 14 (authored 10 is overridden).
    assert effective_ac(
        wizard, modifiers=modifiers_for(combat, wizard.id)
    ) == 14


def test_blur_gives_attacks_against_disadvantage(ruleset):
    wizard = _defense_wizard()
    engine, combat, collector, game, goblin = _buff_scene(ruleset, wizard)

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=wizard.id,
            spell_id="blur",
            slot_level=2,
            target_id=wizard.id,
        ),
        collector,
    )

    assert result.valid
    assert wizard.concentrating_on == "blur"
    mods = modifiers_for(combat, wizard.id)
    assert mods.attacks_against_disadvantage is True
    assert target_attack_roll_mode(mods) is RollMode.DISADVANTAGE
    assert active_effects(combat, wizard.id)[0].rounds_remaining is None


def test_foresight_grants_advantage_and_disadvantage_against(ruleset):
    wizard = _defense_wizard()
    engine, combat, collector, game, goblin = _buff_scene(ruleset, wizard)

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=wizard.id,
            spell_id="foresight",
            slot_level=9,
            target_id=wizard.id,
        ),
        collector,
    )

    assert result.valid
    assert wizard.concentrating_on is None
    mods = modifiers_for(combat, wizard.id)
    assert mods.attack_roll_advantage is True
    assert mods.check_advantage is True
    assert mods.save_advantage is True
    assert mods.attacks_against_disadvantage is True
    effect = active_effects(combat, wizard.id)[0]
    assert effect.kind == "foresight" and effect.rounds_remaining == 4800


def test_mind_blank_immune_to_psychic_and_charmed(ruleset):
    wizard = _defense_wizard()
    engine, combat, collector, game, goblin = _buff_scene(ruleset, wizard)

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=wizard.id,
            spell_id="mind_blank",
            slot_level=8,
            target_id=wizard.id,
        ),
        collector,
    )

    assert result.valid
    assert active_effects(combat, wizard.id)[0].rounds_remaining == 14400
    apply_damage_and_drop(
        game,
        combat,
        collector,
        wizard,
        20,
        DiceRoller(seed=1),
        damage_type="psychic",
    )
    assert wizard.hit_points.current == wizard.hit_points.maximum
    applied = engine.apply_condition(
        game,
        combat,
        collector,
        wizard.id,
        ActiveCondition(ConditionType.CHARMED, source_id=goblin.id),
    )
    assert applied.valid
    assert not wizard.has_condition(ConditionType.CHARMED)


def test_protection_from_energy_resists_chosen_type(ruleset):
    wizard = _defense_wizard(level=5)
    engine, combat, collector, game, goblin = _buff_scene(ruleset, wizard)

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=wizard.id,
            spell_id="protection_from_energy",
            slot_level=3,
            target_id=wizard.id,
            choice="fire",
        ),
        collector,
    )

    assert result.valid
    effect = active_effects(combat, wizard.id)[0]
    assert effect.kind == "protection_from_energy"
    assert effect.choice == "fire"
    assert modifiers_for(combat, wizard.id).damage_resistances == frozenset(
        {"fire"}
    )
    apply_damage_and_drop(
        game, combat, collector, wizard, 10, DiceRoller(seed=1), damage_type="fire"
    )
    assert wizard.hit_points.current == wizard.hit_points.maximum - 5
    apply_damage_and_drop(
        game, combat, collector, wizard, 10, DiceRoller(seed=1), damage_type="cold"
    )
    assert wizard.hit_points.current == wizard.hit_points.maximum - 15


def test_stoneskin_resists_physical_types(ruleset):
    wizard = _defense_wizard(level=7)
    engine, combat, collector, game, goblin = _buff_scene(ruleset, wizard)

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=wizard.id,
            spell_id="stoneskin",
            slot_level=4,
            target_id=wizard.id,
        ),
        collector,
    )

    assert result.valid
    assert modifiers_for(combat, wizard.id).damage_resistances == frozenset(
        {"bludgeoning", "piercing", "slashing"}
    )
    start = wizard.hit_points.current
    # A con save of 20 keeps concentration through each hit.
    save_dice = DiceRoller(seed=_seed_after(0, [20]))
    for damage_type in ("bludgeoning", "piercing", "slashing"):
        apply_damage_and_drop(
            game,
            combat,
            collector,
            wizard,
            10,
            save_dice,
            damage_type=damage_type,
        )
    assert wizard.hit_points.current == start - 15
    apply_damage_and_drop(
        game, combat, collector, wizard, 10, save_dice, damage_type="fire"
    )
    assert wizard.hit_points.current == start - 25


def _armed_ally() -> Character:
    fighter = _buff_ally()
    fighter.equipped_weapon = Weapon(
        weapon_id="longsword",
        name="Longsword",
        damage_die_count=1,
        damage_die_size=8,
        range_ft=5,
        damage_type="slashing",
    )
    return fighter


def test_invisibility_ends_on_attack_and_on_concentration_break(ruleset):
    wizard = _defense_wizard(level=5)
    fighter = _armed_ally()
    engine, combat, collector, game, goblin = _buff_scene(ruleset, wizard, fighter)

    cast = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="invisibility",
        slot_level=2,
        target_id=fighter.id,
    )
    assert engine.resolve(game, combat, cast, collector).valid
    assert wizard.concentrating_on == "invisibility"
    assert fighter.has_condition(ConditionType.INVISIBLE)
    assert active_effects(combat, fighter.id)[0].kind == "invisibility"

    # The invisible target makes an attack roll: invisibility ends and the
    # INVISIBLE condition is stripped with it.
    while combat.active_actor() != fighter.id:
        engine.advance_turn(game, combat, collector)
    attack = AttackProposal(actor_id=fighter.id, target_id=goblin.id)
    assert engine.resolve(game, combat, attack, collector).valid
    assert not fighter.has_condition(ConditionType.INVISIBLE)
    assert active_effects(combat, fighter.id) == []
    assert wizard.concentrating_on is None

    # Recast, then the caster is incapacitated: concentration breaks and its
    # condition goes with the effect.
    while combat.active_actor() != wizard.id:
        engine.advance_turn(game, combat, collector)
    recast = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="invisibility",
        slot_level=2,
        target_id=fighter.id,
    )
    assert engine.resolve(game, combat, recast, collector).valid
    assert fighter.has_condition(ConditionType.INVISIBLE)
    engine.apply_condition(
        game,
        combat,
        collector,
        wizard.id,
        ActiveCondition(type=ConditionType.STUNNED),
    )
    assert not fighter.has_condition(ConditionType.INVISIBLE)
    assert active_effects(combat, fighter.id) == []


def test_greater_invisibility_survives_attack_but_not_concentration_break(ruleset):
    wizard = _defense_wizard(level=7)
    fighter = _armed_ally()
    engine, combat, collector, game, goblin = _buff_scene(ruleset, wizard, fighter)

    cast = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="greater_invisibility",
        slot_level=4,
        target_id=fighter.id,
    )
    assert engine.resolve(game, combat, cast, collector).valid
    assert fighter.has_condition(ConditionType.INVISIBLE)
    assert active_effects(combat, fighter.id)[0].kind == "greater_invisibility"

    while combat.active_actor() != fighter.id:
        engine.advance_turn(game, combat, collector)
    attack = AttackProposal(actor_id=fighter.id, target_id=goblin.id)
    assert engine.resolve(game, combat, attack, collector).valid
    assert fighter.has_condition(ConditionType.INVISIBLE)
    assert [e.kind for e in active_effects(combat, fighter.id)] == [
        "greater_invisibility"
    ]

    engine.apply_condition(
        game,
        combat,
        collector,
        wizard.id,
        ActiveCondition(type=ConditionType.STUNNED),
    )
    assert not fighter.has_condition(ConditionType.INVISIBLE)
    assert active_effects(combat, fighter.id) == []


def test_protection_from_evil_blocks_fiend_attacks_and_charm(ruleset):
    cleric = _defense_cleric()
    fighter = _buff_ally()
    fiend = Character(
        id=CharacterId.generate(),
        name="Fiend",
        character_type=CharacterType.MONSTER,
        character_class=None,
        level=1,
        creature_type="fiend",
        ability_scores=AbilityScores(
            strength=16,
            dexterity=14,
            constitution=14,
            intelligence=10,
            wisdom=10,
            charisma=10,
        ),
        armor_class=13,
        speed_ft=30,
        hit_points=HitPoints(current=20, maximum=20),
        equipped_weapon=Weapon(
            weapon_id="scimitar",
            name="Scimitar",
            damage_die_count=1,
            damage_die_size=6,
            range_ft=5,
        ),
    )
    seed = _seed_after(3, [19, 3])
    game = _game(cleric, fighter, fiend)
    engine = CombatEngine(DiceRoller(seed=seed), ruleset=ruleset)
    collector = EventCollector(game_id=game.game_id)
    combat = engine.start(game, (*game.party_ids, *game.enemy_ids), collector)
    _seat_first(combat, cleric)
    collector.drain()

    cast = SpellCastProposal(
        actor_id=cleric.id,
        spell_id="protection_from_evil_and_good",
        slot_level=1,
        target_id=fighter.id,
    )
    assert engine.resolve(game, combat, cast, collector).valid
    effect = active_effects(combat, fighter.id)[0]
    assert effect.kind == "protection_from_evil"

    while combat.active_actor() != fiend.id:
        engine.advance_turn(game, combat, collector)
    collector.drain()
    attack = engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=fiend.id, target_id=fighter.id),
        collector,
    )
    assert attack.valid
    resolved = _payloads(collector, "attack_resolved")[-1]
    # Disadvantage keeps the lower d20 (3) over the higher (19).
    assert resolved["roll"] == 3

    # The fiend cannot charm or frighten the protected target.
    for condition_type in (ConditionType.CHARMED, ConditionType.FRIGHTENED):
        result = engine.apply_condition(
            game,
            combat,
            collector,
            fighter.id,
            ActiveCondition(condition_type, source_id=fiend.id),
        )
        assert result.valid
        assert not fighter.has_condition(condition_type)
    # A humanoid source is not blocked.
    result = engine.apply_condition(
        game,
        combat,
        collector,
        fighter.id,
        ActiveCondition(ConditionType.CHARMED, source_id=cleric.id),
    )
    assert result.valid
    assert fighter.has_condition(ConditionType.CHARMED)


def test_enhance_ability_choice_grants_ability_check_advantage(ruleset):
    wizard = _defense_wizard(level=5)
    engine, combat, collector, game, goblin = _buff_scene(ruleset, wizard)

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=wizard.id,
            spell_id="enhance_ability",
            slot_level=2,
            target_id=wizard.id,
            choice="dex",
        ),
        collector,
    )

    assert result.valid
    effect = active_effects(combat, wizard.id)[0]
    assert effect.choice == "dex"
    assert modifiers_for(
        combat, wizard.id
    ).check_advantage_abilities == frozenset({AbilityType.DEXTERITY})


def test_protection_from_poison_grants_poison_save_advantage_and_resistance(ruleset):
    cleric = _defense_cleric(level=3)
    engine, combat, collector, game, goblin = _buff_scene(ruleset, cleric)

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="protection_from_poison",
            slot_level=2,
            target_id=cleric.id,
        ),
        collector,
    )

    assert result.valid
    mods = modifiers_for(combat, cleric.id)
    assert mods.save_advantage_vs_conditions == frozenset({"poisoned"})
    assert mods.save_advantage_vs_damage_types == frozenset({"poison"})
    assert mods.damage_resistances == frozenset({"poison"})
    assert (
        save_roll_mode(mods, AbilityType.CONSTITUTION, condition="poisoned")
        is RollMode.ADVANTAGE
    )
    assert (
        save_roll_mode(mods, AbilityType.CONSTITUTION, damage_type="poison")
        is RollMode.ADVANTAGE
    )
    start = cleric.hit_points.current
    apply_damage_and_drop(
        game, combat, collector, cleric, 10, DiceRoller(seed=1), damage_type="poison"
    )
    assert cleric.hit_points.current == start - 5


def test_freedom_of_movement_immune_to_paralyzed_and_restrained(ruleset):
    cleric = _defense_cleric(level=7)
    engine, combat, collector, game, goblin = _buff_scene(ruleset, cleric)

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="freedom_of_movement",
            slot_level=4,
            target_id=cleric.id,
        ),
        collector,
    )

    assert result.valid
    assert modifiers_for(combat, cleric.id).ignores_difficult_terrain is True
    for condition_type in (ConditionType.PARALYZED, ConditionType.RESTRAINED):
        applied = engine.apply_condition(
            game,
            combat,
            collector,
            cleric.id,
            ActiveCondition(condition_type),
        )
        assert applied.valid
        assert not cleric.has_condition(condition_type)


# -- effect-modifier layer Task 3: roll-modifier spells -------------------------


def _task3_cleric(level: int = 9) -> Character:
    cleric = Character(
        id=CharacterId.generate(),
        name="Cael",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.CLERIC,
        level=level,
        ability_scores=AbilityScores(
            strength=14,
            dexterity=12,
            constitution=14,
            intelligence=10,
            wisdom=16,
            charisma=10,
        ),
        armor_class=15,
        speed_ft=30,
        hit_points=HitPoints(current=100, maximum=100),
        equipped_weapon=Weapon(
            weapon_id="mace",
            name="Mace",
            damage_die_count=1,
            damage_die_size=6,
            ability=AbilityType.STRENGTH,
        ),
    )
    cleric.prepare_spells(
        cantrips=("guidance", "resistance", "sacred_flame"),
        prepared=("bane", "warding_bond", "beacon_of_hope", "cure_wounds"),
    )
    return cleric


def _task3_wizard(level: int = 5) -> Character:
    wizard = Character(
        id=CharacterId.generate(),
        name="Wex",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.WIZARD,
        level=level,
        ability_scores=AbilityScores(
            strength=10,
            dexterity=14,
            constitution=12,
            intelligence=16,
            wisdom=10,
            charisma=10,
        ),
        armor_class=12,
        speed_ft=30,
        hit_points=HitPoints(current=100, maximum=100),
        equipped_weapon=Weapon(
            weapon_id="longsword",
            name="Longsword",
            damage_die_count=1,
            damage_die_size=8,
            ability=AbilityType.STRENGTH,
            damage_type="slashing",
        ),
    )
    wizard.prepare_spells(
        cantrips=("fire_bolt",),
        prepared=("enlarge_reduce", "magic_weapon", "ray_of_enfeeblement"),
    )
    return wizard


def _task3_fighter(level: int = 4) -> Character:
    return Character(
        id=CharacterId.generate(),
        name="Brom",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.FIGHTER,
        level=level,
        ability_scores=AbilityScores(
            strength=16,
            dexterity=14,
            constitution=14,
            intelligence=10,
            wisdom=10,
            charisma=9,
        ),
        armor_class=16,
        speed_ft=30,
        hit_points=HitPoints(current=60, maximum=60),
        equipped_weapon=Weapon(
            weapon_id="longsword",
            name="Longsword",
            damage_die_count=1,
            damage_die_size=8,
            ability=AbilityType.STRENGTH,
            damage_type="slashing",
        ),
    )


def _task3_scene(ruleset, *party, enemies=(), seed=1, board=None, spawns=None):
    game = _game(*party, *enemies)
    engine = CombatEngine(DiceRoller(seed=seed), ruleset=ruleset)
    collector = EventCollector(game_id=game.game_id)
    combat = engine.start(
        game,
        (*game.party_ids, *game.enemy_ids),
        collector,
        board=board,
        spawns=spawns,
    )
    _seat_first(combat, party[0])
    collector.drain()
    return engine, combat, collector, game


def test_guidance_d4_applies_to_next_ability_check_once(ruleset):
    cleric = _task3_cleric()
    ally = _task3_fighter()
    goblin = _goblin()
    seed = _seed_after(3, [20, 10])
    engine, combat, collector, game = _task3_scene(
        ruleset, cleric, ally, enemies=(goblin,), seed=seed
    )

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="guidance",
            target_id=ally.id,
        ),
        collector,
    )

    assert result.valid
    effect = active_effects(combat, ally.id)[0]
    assert effect.kind == "guidance"
    assert effect.concentration is True
    assert modifiers_for(combat, ally.id).check_bonus_die == (1, 4)

    _seat_first(combat, ally)
    assert combat.active_actor() == ally.id
    mirror = DiceRoller(seed=seed)
    for _ in range(3):
        mirror.roll_d20()  # initiative
    bonus = mirror.roll(1, 4).total
    natural = mirror.roll_d20().natural
    collector.drain()
    check = engine.resolve(
        game,
        combat,
        GenericActionProposal(
            actor_id=ally.id,
            action_type=ActionType.ABILITY_CHECK,
            ability=AbilityType.STRENGTH,
            dc=10,
        ),
        collector,
    )

    assert check.valid
    resolved = _payloads(collector, "ability_check_resolved")[-1]
    assert resolved["total"] == natural + 3 + bonus
    assert active_effects(combat, ally.id) == []
    assert modifiers_for(combat, ally.id).check_bonus_die == (0, 0)

    # The die is gone: a second check rolls without it.
    _seat_first(combat, ally)
    natural2 = mirror.roll_d20().natural
    collector.drain()
    assert engine.resolve(
        game,
        combat,
        GenericActionProposal(
            actor_id=ally.id,
            action_type=ActionType.ABILITY_CHECK,
            ability=AbilityType.STRENGTH,
            dc=10,
        ),
        collector,
    ).valid
    resolved2 = _payloads(collector, "ability_check_resolved")[-1]
    assert resolved2["total"] == natural2 + 3


def test_resistance_d4_applies_to_next_saving_throw_once(ruleset):
    cleric = _task3_cleric()
    ally = _task3_fighter()
    goblin = _goblin()
    seed = 7
    engine, combat, collector, game = _task3_scene(
        ruleset, cleric, ally, enemies=(goblin,), seed=seed
    )

    assert engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="resistance",
            target_id=ally.id,
        ),
        collector,
    ).valid
    effect = active_effects(combat, ally.id)[0]
    assert effect.kind == "resistance"
    assert modifiers_for(combat, ally.id).save_bonus_die == (1, 4)

    _seat_first(combat, ally)
    assert combat.active_actor() == ally.id
    mirror = DiceRoller(seed=seed)
    for _ in range(3):
        mirror.roll_d20()  # initiative
    bonus = mirror.roll(1, 4).total
    natural = mirror.roll_d20().natural
    collector.drain()
    save = GenericActionProposal(
        actor_id=ally.id,
        action_type=ActionType.SAVING_THROW,
        ability=AbilityType.CONSTITUTION,
        dc=12,
    )
    assert engine.resolve(game, combat, save, collector).valid
    resolved = _payloads(collector, "saving_throw_resolved")[-1]
    assert resolved["total"] == natural + 2 + bonus
    assert active_effects(combat, ally.id) == []

    natural2 = mirror.roll_d20().natural
    collector.drain()
    assert engine.resolve(game, combat, save, collector).valid
    resolved2 = _payloads(collector, "saving_throw_resolved")[-1]
    assert resolved2["total"] == natural2 + 2


def test_bane_subtracts_d4_from_attacks_and_saves_up_to_three_targets(ruleset):
    cleric = _task3_cleric(level=5)  # WIS +3, prof +3 -> DC 14
    goblins = [_goblin("Goblin A"), _goblin("Goblin B"), _goblin("Goblin C")]
    # init x4; CHA saves [5, 20, 4] -> fail, save, fail.
    seed = _seed_after(4, [5, 20, 4])
    engine, combat, collector, game = _task3_scene(
        ruleset, cleric, enemies=tuple(goblins), seed=seed
    )

    too_few = SpellCastProposal(
        actor_id=cleric.id,
        spell_id="bane",
        slot_level=1,
        target_ids=(goblins[0].id, goblins[1].id),
    )
    assert not engine.resolve(game, combat, too_few, collector).valid
    assert cleric.spell_slots_used == (0, 0, 0, 0, 0, 0, 0, 0, 0)

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="bane",
            slot_level=1,
            target_ids=tuple(goblin.id for goblin in goblins),
        ),
        collector,
    )

    assert result.valid
    saves = _payloads(collector, "spell_save_resolved")
    assert [save["success"] for save in saves] == [False, True, False]
    assert all(save["dc"] == 14 for save in saves)
    for target in (goblins[0], goblins[2]):
        effect = active_effects(combat, target.id)[0]
        assert effect.kind == "bane"
        assert effect.concentration is True
        mods = modifiers_for(combat, target.id)
        assert mods.attack_roll_penalty_die == (1, 4)
        assert mods.save_penalty_die == (1, 4)
    assert active_effects(combat, goblins[1].id) == []

    mirror = DiceRoller(seed=seed)
    for _ in range(4 + 3):
        mirror.roll_d20()  # initiative + three CHA saves

    # The cursed goblin's saving throws subtract a d4 (not consumed).
    _seat_first(combat, goblins[2])
    collector.drain()
    penalty2 = mirror.roll(1, 4).total
    natural2 = mirror.roll_d20().natural
    assert engine.resolve(
        game,
        combat,
        GenericActionProposal(
            actor_id=goblins[2].id,
            action_type=ActionType.SAVING_THROW,
            ability=AbilityType.DEXTERITY,
            dc=13,
        ),
        collector,
    ).valid
    saved = _payloads(collector, "saving_throw_resolved")[-1]
    assert saved["total"] == natural2 + 2 - penalty2
    assert modifiers_for(combat, goblins[2].id).save_penalty_die == (1, 4)

    # ... and its attack rolls subtract a d4.
    _seat_first(combat, goblins[0])
    collector.drain()
    penalty = mirror.roll(1, 4).total
    natural = mirror.roll_d20().natural
    result = engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=goblins[0].id, target_id=cleric.id),
        collector,
    )
    assert result.valid
    resolved = _payloads(collector, "attack_resolved")[-1]
    assert resolved["attack_bonus"] == 1 - penalty  # STR -1, prof +2
    assert resolved["roll"] == natural
    assert resolved["total"] == natural + 1 - penalty


def test_bless_adds_d4_to_spell_attack_roll(ruleset):
    # Final review finding 1: bless's seeded 1d4 rides spell attack rolls
    # like weapon attacks, rolled before the d20 and before any bane die.
    cleric = _task3_cleric(level=5)  # WIS +3, prof +3 -> spell attack +6
    cleric.prepare_spells(
        cantrips=("sacred_flame",), prepared=("bless", "guiding_bolt")
    )
    goblin = _goblin(hp=50)
    seed = 7
    engine, combat, collector, game = _task3_scene(
        ruleset, cleric, enemies=(goblin,), seed=seed
    )

    assert engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="bless",
            slot_level=1,
            target_id=cleric.id,
        ),
        collector,
    ).valid
    engine.advance_turn(game, combat, collector)  # cleric -> goblin
    engine.advance_turn(game, combat, collector)  # goblin -> cleric
    assert combat.active_actor() == cleric.id
    collector.drain()

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="guiding_bolt",
            slot_level=1,
            target_id=goblin.id,
        ),
        collector,
    )

    assert result.valid
    mirror = DiceRoller(seed=seed)
    mirror.roll_d20()  # initiative
    mirror.roll_d20()  # initiative
    bless_die = mirror.roll(1, 4).total
    natural = mirror.roll_d20().natural
    resolved = _payloads(collector, "attack_resolved")[-1]
    assert resolved["roll"] == natural
    assert resolved["attack_bonus"] == 6 + bless_die
    assert resolved["total"] == natural + 6 + bless_die


def test_ray_of_enfeeblement_disadvantages_strength_attacks_and_repeat_save_ends_it(
    ruleset,
):
    for repeat_roll, expected_success in ((18, True), (3, False)):
        wizard = _task3_wizard(level=5)  # INT +3, prof +3 -> DC 14
        goblin = _goblin()
        seed = _seed_after(2, [5, 18, 4, repeat_roll])
        engine, combat, collector, game = _task3_scene(
            ruleset, wizard, enemies=(goblin,), seed=seed
        )

        result = engine.resolve(
            game,
            combat,
            SpellCastProposal(
                actor_id=wizard.id,
                spell_id="ray_of_enfeeblement",
                slot_level=2,
                target_id=goblin.id,
            ),
            collector,
        )

        assert result.valid
        assert _payloads(collector, "spell_save_resolved")[-1]["success"] is False
        effect = active_effects(combat, goblin.id)[0]
        assert effect.kind == "ray_of_enfeeblement"
        assert effect.concentration is True
        assert effect.save_ability is AbilityType.CONSTITUTION
        assert effect.save_dc == 14
        assert modifiers_for(combat, goblin.id).strength_attack_disadvantage is True

        engine.advance_turn(game, combat, collector)  # wizard -> goblin
        assert combat.active_actor() == goblin.id
        collector.drain()
        result = engine.resolve(
            game,
            combat,
            AttackProposal(actor_id=goblin.id, target_id=wizard.id),
            collector,
        )
        assert result.valid
        attack = _payloads(collector, "attack_resolved")[-1]
        assert attack["roll"] == 4  # the lower of 18 and 4: STR attack disadvantaged

        collector.drain()
        engine.advance_turn(game, combat, collector)  # goblin's end-of-turn save
        requested = _payloads(collector, "recovery_save_requested")[-1]
        assert requested["condition_type"] == "ray_of_enfeeblement"
        assert requested["ability"] == "constitution"
        assert requested["dc"] == 14
        recoveries = _payloads(collector, "recovery_save_resolved")
        assert recoveries[-1]["condition_type"] == "ray_of_enfeeblement"
        assert recoveries[-1]["dc"] == 14
        assert recoveries[-1]["success"] is expected_success
        if expected_success:
            assert active_effects(combat, goblin.id) == []
        else:
            assert active_effects(combat, goblin.id)[0].kind == "ray_of_enfeeblement"


def test_enlarge_reduce_changes_damage_by_d4_and_strength_modes(ruleset):
    wizard = _task3_wizard(level=5)
    fighter = _task3_fighter()
    goblin = _goblin(hp=50)
    seed = _seed_after(7, [15])  # the attack roll (7 d20s later) hits
    engine, combat, collector, game = _task3_scene(
        ruleset, wizard, fighter, enemies=(goblin,), seed=seed
    )
    mirror = DiceRoller(seed=seed)
    for _ in range(3):
        mirror.roll_d20()  # initiative
    check_pair = (mirror.roll_d20().natural, mirror.roll_d20().natural)
    save_pair = (mirror.roll_d20().natural, mirror.roll_d20().natural)
    mirror.roll_d20()  # attack roll (15)
    weapon_total = mirror.roll(1, 8, modifier=3).total
    bonus_die = mirror.roll(1, 4).total

    missing = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="enlarge_reduce",
        slot_level=2,
        target_id=fighter.id,
    )
    assert not engine.resolve(game, combat, missing, collector).valid
    unknown = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="enlarge_reduce",
        slot_level=2,
        target_id=fighter.id,
        choice="grow",
    )
    assert not engine.resolve(game, combat, unknown, collector).valid
    assert wizard.spell_slots_used == (0, 0, 0, 0, 0, 0, 0, 0, 0)

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=wizard.id,
            spell_id="enlarge_reduce",
            slot_level=2,
            target_id=fighter.id,
            choice="enlarge",
        ),
        collector,
    )

    assert result.valid
    effect = active_effects(combat, fighter.id)[0]
    assert effect.kind == "enlarge_reduce"
    assert effect.choice == "enlarge"
    mods = modifiers_for(combat, fighter.id)
    assert mods.check_advantage_abilities == frozenset({AbilityType.STRENGTH})
    assert mods.save_advantage_abilities == frozenset({AbilityType.STRENGTH})
    assert mods.damage_dice_bonus == (1, 4)

    # STR check: advantage rolls two d20 (18, 4) and keeps the higher.
    _seat_first(combat, fighter)
    collector.drain()
    assert engine.resolve(
        game,
        combat,
        GenericActionProposal(
            actor_id=fighter.id,
            action_type=ActionType.ABILITY_CHECK,
            ability=AbilityType.STRENGTH,
            dc=10,
        ),
        collector,
    ).valid
    checked = _payloads(collector, "ability_check_resolved")[-1]
    assert checked["roll"] == max(check_pair)
    assert checked["total"] == max(check_pair) + 3

    # STR save: advantage rolls two d20 (16, 2) and keeps the higher.
    collector.drain()
    assert engine.resolve(
        game,
        combat,
        GenericActionProposal(
            actor_id=fighter.id,
            action_type=ActionType.SAVING_THROW,
            ability=AbilityType.STRENGTH,
            dc=10,
        ),
        collector,
    ).valid
    saved = _payloads(collector, "saving_throw_resolved")[-1]
    assert saved["total"] == max(save_pair) + 3

    # Weapon damage adds 1d4.
    _seat_first(combat, fighter)
    collector.drain()
    assert engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=fighter.id, target_id=goblin.id),
        collector,
    ).valid
    damage = _payloads(collector, "damage_applied")[-1]
    assert damage["amount"] == weapon_total + bonus_die

    # Reduce: disadvantage on STR checks/saves and -1d4 weapon damage.
    wizard2 = _task3_wizard(level=5)
    fighter2 = _task3_fighter()
    goblin2 = _goblin(hp=50)
    seed2 = _seed_after(3, [15])
    engine2, combat2, collector2, game2 = _task3_scene(
        ruleset, wizard2, fighter2, enemies=(goblin2,), seed=seed2
    )
    assert engine2.resolve(
        game2,
        combat2,
        SpellCastProposal(
            actor_id=wizard2.id,
            spell_id="enlarge_reduce",
            slot_level=2,
            target_id=fighter2.id,
            choice="reduce",
        ),
        collector2,
    ).valid
    mods2 = modifiers_for(combat2, fighter2.id)
    assert mods2.check_disadvantage_abilities == frozenset({AbilityType.STRENGTH})
    assert mods2.save_disadvantage_abilities == frozenset({AbilityType.STRENGTH})
    assert mods2.damage_dice_bonus == (-1, 4)
    _seat_first(combat2, fighter2)
    mirror2 = DiceRoller(seed=seed2)
    for _ in range(3):
        mirror2.roll_d20()
    mirror2.roll_d20()  # attack roll
    weapon_total2 = mirror2.roll(1, 8, modifier=3).total
    penalty_die = mirror2.roll(1, 4).total
    collector2.drain()
    assert engine2.resolve(
        game2,
        combat2,
        AttackProposal(actor_id=fighter2.id, target_id=goblin2.id),
        collector2,
    ).valid
    damage2 = _payloads(collector2, "damage_applied")[-1]
    assert damage2["amount"] == max(0, weapon_total2 - penalty_die)


def test_magic_weapon_bonus_applies_to_attack_and_damage(ruleset):
    assert [
        magic_weapon_bonus(slot) for slot in (2, 3, 4, 5, 6, 7)
    ] == [1, 2, 2, 2, 3, 3]
    wizard = _task3_wizard(level=5)
    fighter = _task3_fighter()
    goblin = _goblin(hp=50)
    seed = _seed_after(3, [12])
    engine, combat, collector, game = _task3_scene(
        ruleset, wizard, fighter, enemies=(goblin,), seed=seed
    )

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=wizard.id,
            spell_id="magic_weapon",
            slot_level=2,
            target_id=fighter.id,
        ),
        collector,
    )

    assert result.valid
    assert combat.economy.bonus_action_taken is True
    assert combat.economy.action_taken is False
    effect = active_effects(combat, fighter.id)[0]
    assert effect.kind == "magic_weapon"
    assert effect.rounds_remaining == 600
    assert effect.concentration is False
    mods = modifiers_for(combat, fighter.id)
    assert mods.attack_bonus == 1
    assert mods.damage_bonus == 1

    _seat_first(combat, fighter)
    mirror = DiceRoller(seed=seed)
    for _ in range(3):
        mirror.roll_d20()
    mirror.roll_d20()  # attack roll
    weapon_total = mirror.roll(1, 8, modifier=3).total
    collector.drain()
    assert engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=fighter.id, target_id=goblin.id),
        collector,
    ).valid
    attack = _payloads(collector, "attack_resolved")[-1]
    assert attack["attack_bonus"] == 3 + 2 + 1  # STR + prof + magic weapon
    damage = _payloads(collector, "damage_applied")[-1]
    assert damage["amount"] == weapon_total + 1

    # A higher slot raises the bonus (+2 at slot 3 per SRD 5.2).
    wizard2 = _task3_wizard(level=5)
    fighter2 = _task3_fighter()
    goblin2 = _goblin()
    engine2, combat2, collector2, game2 = _task3_scene(
        ruleset, wizard2, fighter2, enemies=(goblin2,), seed=1
    )
    assert engine2.resolve(
        game2,
        combat2,
        SpellCastProposal(
            actor_id=wizard2.id,
            spell_id="magic_weapon",
            slot_level=3,
            target_id=fighter2.id,
        ),
        collector2,
    ).valid
    assert modifiers_for(combat2, fighter2.id).attack_bonus == 2
    assert modifiers_for(combat2, fighter2.id).damage_bonus == 2


def test_warding_bond_bonuses_and_damage_transfer(ruleset):
    from domain.rules.damage import DAMAGE_TYPES

    cleric = _task3_cleric()
    ally = _task3_fighter()
    goblin = _goblin()
    board = Board(width=20, height=2)
    spawns = Spawns(
        party=(Square(0, 0), Square(1, 0)),
        enemies=(Square(5, 0),),
    )
    seed = _seed_after(3, [11])
    engine, combat, collector, game = _task3_scene(
        ruleset,
        cleric,
        ally,
        enemies=(goblin,),
        seed=seed,
        board=board,
        spawns=spawns,
    )

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="warding_bond",
            slot_level=2,
            target_id=ally.id,
        ),
        collector,
    )

    assert result.valid
    effect = active_effects(combat, ally.id)[0]
    assert effect.kind == "warding_bond"
    assert effect.rounds_remaining == 600
    assert effect.concentration is False
    mods = modifiers_for(combat, ally.id)
    assert mods.ac_bonus == 1
    assert mods.save_bonus == 1
    assert mods.damage_resistances == DAMAGE_TYPES
    assert effective_ac(ally, modifiers=mods) == ally.armor_class + 1

    # +1 to saving throws.
    _seat_first(combat, ally)
    mirror = DiceRoller(seed=seed)
    for _ in range(3):
        mirror.roll_d20()
    natural = mirror.roll_d20().natural
    collector.drain()
    assert engine.resolve(
        game,
        combat,
        GenericActionProposal(
            actor_id=ally.id,
            action_type=ActionType.SAVING_THROW,
            ability=AbilityType.CONSTITUTION,
            dc=12,
        ),
        collector,
    ).valid
    saved = _payloads(collector, "saving_throw_resolved")[-1]
    assert saved["total"] == natural + 2 + 1

    # Resistance halves the damage; the caster takes the same amount.
    collector.drain()
    apply_damage_and_drop(
        game, combat, collector, ally, 10, DiceRoller(seed=1), damage_type="slashing"
    )
    assert ally.hit_points.current == 55
    assert cleric.hit_points.current == 95
    damage = _payloads(collector, "damage_applied")
    assert [event["amount"] for event in damage] == [5, 5]
    assert damage[0]["damage_type"] == "slashing"
    assert damage[1]["damage_type"] == ""

    # Past 60 ft at damage time the bond ends and does not transfer.
    combat.positions[ally.id] = Square(14, 0)  # 70 ft from the caster
    collector.drain()
    apply_damage_and_drop(
        game, combat, collector, ally, 10, DiceRoller(seed=1), damage_type="slashing"
    )
    assert ally.hit_points.current == 45
    assert cleric.hit_points.current == 95
    assert active_effects(combat, ally.id) == []

    # Dropping the caster to 0 hit points ends the bond.
    cleric2 = _task3_cleric()
    ally2 = _task3_fighter()
    goblin2 = _goblin()
    engine2, combat2, collector2, game2 = _task3_scene(
        ruleset, cleric2, ally2, enemies=(goblin2,), seed=1
    )
    assert engine2.resolve(
        game2,
        combat2,
        SpellCastProposal(
            actor_id=cleric2.id,
            spell_id="warding_bond",
            slot_level=2,
            target_id=ally2.id,
        ),
        collector2,
    ).valid
    apply_damage_and_drop(
        game2,
        combat2,
        collector2,
        cleric2,
        200,
        DiceRoller(seed=1),
        damage_type="force",
    )
    assert cleric2.hit_points.current == 0
    assert active_effects(combat2, ally2.id) == []


def test_beacon_of_hope_advantage_and_maximized_healing(ruleset):
    cleric = _task3_cleric()
    ally = _task3_fighter()
    goblin = _goblin()
    board = Board(width=20, height=2)
    spawns = Spawns(
        party=(Square(0, 0), Square(1, 0)),
        enemies=(Square(3, 0),),
    )
    seed = _seed_after(3, [4, 18, 2, 15])
    engine, combat, collector, game = _task3_scene(
        ruleset,
        cleric,
        ally,
        enemies=(goblin,),
        seed=seed,
        board=board,
        spawns=spawns,
    )

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="beacon_of_hope",
            slot_level=3,
            target_id=cleric.id,
        ),
        collector,
    )

    assert result.valid
    effect = active_effects(combat, ally.id)[0]
    assert effect.kind == "beacon_of_hope"
    assert effect.concentration is True
    assert active_effects(combat, goblin.id) == []
    mods = modifiers_for(combat, ally.id)
    assert mods.save_advantage_abilities == frozenset({AbilityType.WISDOM})
    assert mods.death_save_advantage is True
    assert mods.healing_maximized is True
    assert modifiers_for(combat, goblin.id).save_advantage_abilities == frozenset()

    # Wisdom saving throws have advantage (4, 18 keeps 18).
    _seat_first(combat, ally)
    collector.drain()
    assert engine.resolve(
        game,
        combat,
        GenericActionProposal(
            actor_id=ally.id,
            action_type=ActionType.SAVING_THROW,
            ability=AbilityType.WISDOM,
            dc=10,
        ),
        collector,
    ).valid
    saved = _payloads(collector, "saving_throw_resolved")[-1]
    assert saved["total"] == 18

    # Death saving throws have advantage (2, 15 keeps 15).
    ally.apply_damage(ally.hit_points.maximum)
    combat.dying[ally.id] = DeathSaveTracker()
    collector.drain()
    engine._roll_death_save(game, combat, collector, ally.id)
    death = _payloads(collector, "death_save_resolved")[-1]
    assert death["roll"] == 15
    assert death["success"] is True

    # Healing dice are maximized: cure wounds restores 8 + WIS 3, no roll.
    _seat_first(combat, cleric)
    collector.drain()
    assert engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="cure_wounds",
            slot_level=1,
            target_id=ally.id,
        ),
        collector,
    ).valid
    assert _payloads(collector, "healing_applied")[-1]["amount"] == 8 + 3
    assert ally.hit_points.current == 11

    # Past 30 ft the aura grants nothing at consult time.
    combat.positions[ally.id] = Square(8, 0)  # 40 ft from the caster
    mods_far = modifiers_for(combat, ally.id)
    assert mods_far.save_advantage_abilities == frozenset()
    assert mods_far.death_save_advantage is False
    assert mods_far.healing_maximized is False


# -- effect-modifier layer Task 4: reactive buff spells -------------------------


def _task4_wizard(level: int = 9) -> Character:
    wizard = Character(
        id=CharacterId.generate(),
        name="Wex",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.WIZARD,
        level=level,
        ability_scores=AbilityScores(
            strength=10,
            dexterity=14,
            constitution=12,
            intelligence=16,
            wisdom=10,
            charisma=10,
        ),
        armor_class=12,
        speed_ft=30,
        hit_points=HitPoints(current=100, maximum=100),
        equipped_weapon=Weapon(
            weapon_id="longsword",
            name="Longsword",
            damage_die_count=1,
            damage_die_size=8,
            ability=AbilityType.STRENGTH,
            damage_type="slashing",
        ),
    )
    wizard.prepare_spells(
        cantrips=("fire_bolt",),
        prepared=("fire_shield", "mirror_image"),
    )
    return wizard


def _task4_cleric(level: int = 9) -> Character:
    cleric = Character(
        id=CharacterId.generate(),
        name="Cael",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.CLERIC,
        level=level,
        ability_scores=AbilityScores(
            strength=14,
            dexterity=12,
            constitution=14,
            intelligence=10,
            wisdom=16,
            charisma=10,
        ),
        armor_class=15,
        speed_ft=30,
        hit_points=HitPoints(current=100, maximum=100),
        equipped_weapon=Weapon(
            weapon_id="mace",
            name="Mace",
            damage_die_count=1,
            damage_die_size=6,
            ability=AbilityType.STRENGTH,
        ),
    )
    cleric.prepare_spells(
        cantrips=("sacred_flame",),
        prepared=("death_ward", "sanctuary"),
    )
    return cleric


def _task4_scene(ruleset, *party, enemies=(), seed=1, board=None, spawns=None):
    game = _game(*party, *enemies)
    engine = CombatEngine(DiceRoller(seed=seed), ruleset=ruleset)
    collector = EventCollector(game_id=game.game_id)
    combat = engine.start(
        game,
        (*game.party_ids, *game.enemy_ids),
        collector,
        board=board,
        spawns=spawns,
    )
    _seat_first(combat, party[0])
    collector.drain()
    return engine, combat, collector, game


def _seed_where(predicate) -> int:
    for seed in range(1_000_000):
        if predicate(DiceRoller(seed=seed)):
            return seed
    raise AssertionError("no seed satisfied the predicate")


def test_fire_shield_resists_chosen_type_and_retaliates_on_melee_hit(ruleset):
    wizard = _task4_wizard()
    goblin = _goblin(hp=50)
    seed = _seed_after(2, [15])  # 2 initiative d20s, then a hitting attack roll
    engine, combat, collector, game = _task4_scene(
        ruleset, wizard, enemies=(goblin,), seed=seed
    )

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=wizard.id,
            spell_id="fire_shield",
            slot_level=4,
            target_id=wizard.id,
            choice="cold",
        ),
        collector,
    )

    assert result.valid
    effect = active_effects(combat, wizard.id)[0]
    assert effect.kind == "fire_shield"
    assert effect.choice == "cold"
    assert effect.rounds_remaining == 100
    assert effect.concentration is False
    assert modifiers_for(combat, wizard.id).damage_resistances == frozenset({"cold"})

    # Resistance halves the chosen cold type and leaves fire untouched.
    wizard.apply_damage(90)  # leave 10 hp for the melee hit
    collector.drain()
    apply_damage_and_drop(
        game, combat, collector, wizard, 10, DiceRoller(seed=1), damage_type="cold"
    )
    assert wizard.hit_points.current == 5
    apply_damage_and_drop(
        game, combat, collector, wizard, 5, DiceRoller(seed=1), damage_type="fire"
    )
    assert wizard.hit_points.current == 0
    # Reset the ward target to a living pool for the retaliation half.
    wizard.hit_points = HitPoints(current=100, maximum=100)
    collector.drain()

    _seat_first(combat, goblin)
    mirror = DiceRoller(seed=seed)
    mirror.roll_d20()
    mirror.roll_d20()  # initiative
    mirror.roll_d20()  # the goblin's attack d20
    weapon_total = mirror.roll(1, 6).total
    retaliation = mirror.roll(2, 8).total

    assert engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=goblin.id, target_id=wizard.id),
        collector,
    ).valid

    assert wizard.hit_points.current == 100 - max(0, weapon_total - 1)
    assert goblin.hit_points.current == 50 - retaliation
    damage = _payloads(collector, "damage_applied")
    assert damage[-1]["character_id"] == str(goblin.id)
    assert damage[-1]["amount"] == retaliation
    assert damage[-1]["damage_type"] == "fire"
    retaliations = [
        e
        for e in _payloads(collector, "spell_effect_applied")
        if e["kind"] == "fire_shield_retaliated"
    ]
    assert retaliations == [
        {
            "character_id": str(wizard.id),
            "spell_id": "fire_shield",
            "kind": "fire_shield_retaliated",
        }
    ]

    # The fire choice resists fire instead and retaliates with cold.
    wizard2 = _task4_wizard()
    goblin2 = _goblin()
    engine2, combat2, collector2, game2 = _task4_scene(
        ruleset, wizard2, enemies=(goblin2,), seed=3
    )
    assert engine2.resolve(
        game2,
        combat2,
        SpellCastProposal(
            actor_id=wizard2.id,
            spell_id="fire_shield",
            slot_level=4,
            target_id=wizard2.id,
            choice="fire",
        ),
        collector2,
    ).valid
    assert active_effects(combat2, wizard2.id)[0].choice == "fire"
    assert modifiers_for(combat2, wizard2.id).damage_resistances == frozenset({"fire"})
    apply_damage_and_drop(
        game2, combat2, collector2, wizard2, 10, DiceRoller(seed=1), damage_type="fire"
    )
    assert wizard2.hit_points.current == 95


def test_death_ward_drops_to_one_hp_once(ruleset):
    cleric = _task4_cleric()
    fighter = _task3_fighter()
    goblin = _goblin()
    engine, combat, collector, game = _task4_scene(
        ruleset, cleric, fighter, enemies=(goblin,), seed=1
    )

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="death_ward",
            slot_level=4,
            target_id=fighter.id,
        ),
        collector,
    )

    assert result.valid
    effect = active_effects(combat, fighter.id)[0]
    assert effect.kind == "death_ward"
    assert effect.rounds_remaining == 4800
    assert effect.concentration is False

    # Damage that does not drop the target leaves the ward in place.
    fighter.apply_damage(fighter.hit_points.current - 5)  # 5/60 hp
    collector.drain()
    apply_damage_and_drop(
        game, combat, collector, fighter, 2, DiceRoller(seed=1), damage_type="slashing"
    )
    assert fighter.hit_points.current == 3
    assert active_effects(combat, fighter.id)[0].kind == "death_ward"

    # The first drop to 0 hp is intercepted: 1 hp, effect consumed, no drop.
    collector.drain()
    apply_damage_and_drop(
        game, combat, collector, fighter, 20, DiceRoller(seed=1), damage_type="slashing"
    )
    assert fighter.hit_points.current == 1
    assert active_effects(combat, fighter.id) == []
    assert fighter.id not in combat.dying
    assert not fighter.has_condition(ConditionType.UNCONSCIOUS)
    assert "dropped_unconscious" not in _types(collector)
    assert "death_save_failed" not in _types(collector)
    damage = _payloads(collector, "damage_applied")[-1]
    assert damage["amount"] == 2  # 3 -> 1: only the damage actually taken
    assert damage["hp_before"] == 3 and damage["hp_after"] == 1
    triggered = [
        e
        for e in _payloads(collector, "spell_effect_applied")
        if e["kind"] == "death_ward_triggered"
    ]
    assert triggered == [
        {
            "character_id": str(fighter.id),
            "spell_id": "death_ward",
            "kind": "death_ward_triggered",
        }
    ]

    # A second drop is no longer intercepted: the ward is spent.
    collector.drain()
    apply_damage_and_drop(
        game, combat, collector, fighter, 10, DiceRoller(seed=1), damage_type="slashing"
    )
    assert fighter.hit_points.current == 0
    assert fighter.has_condition(ConditionType.UNCONSCIOUS)
    assert fighter.id in combat.dying
    assert "dropped_unconscious" in _types(collector)
    assert len(
        [
            e
            for e in _payloads(collector, "spell_effect_applied")
            if e["kind"] == "death_ward_triggered"
        ]
    ) == 1


def test_mirror_image_redirects_hits_and_ends_at_zero(ruleset):
    def _five_attacks(roller: DiceRoller) -> bool:
        roller.roll_d20()
        roller.roll_d20()  # initiative
        for duplicates in (3, 2, 1):
            if not 11 <= roller.roll_d20().natural <= 19:
                return False
            rolls = [roller.roll(1, 6).total for _ in range(duplicates)]
            if not any(value >= 3 for value in rolls):
                return False
        return 11 <= roller.roll_d20().natural <= 19

    wizard = _task4_wizard()
    goblin = _goblin(hp=50)
    seed = _seed_where(_five_attacks)
    engine, combat, collector, game = _task4_scene(
        ruleset, wizard, enemies=(goblin,), seed=seed
    )

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=wizard.id,
            spell_id="mirror_image",
            slot_level=2,
            target_id=wizard.id,
        ),
        collector,
    )

    assert result.valid
    effect = active_effects(combat, wizard.id)[0]
    assert effect.kind == "mirror_image"
    assert effect.value == 3
    assert effect.rounds_remaining == 10
    assert effect.concentration is False

    _seat_first(combat, goblin)
    for remaining in (2, 1):
        combat.economy.action_taken = False
        collector.drain()
        assert engine.resolve(
            game,
            combat,
            AttackProposal(actor_id=goblin.id, target_id=wizard.id),
            collector,
        ).valid
        assert _payloads(collector, "attack_resolved")[-1]["hit"] is False
        assert _payloads(collector, "damage_applied") == []
        assert wizard.hit_points.current == 100
        assert active_effects(combat, wizard.id)[0].value == remaining
        redirected = _payloads(collector, "spell_effect_applied")
        assert redirected[-1]["kind"] == "mirror_image_redirected"
        assert redirected[-1]["character_id"] == str(wizard.id)

    # The last duplicate absorbs a hit and the spell ends at zero.
    combat.economy.action_taken = False
    collector.drain()
    assert engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=goblin.id, target_id=wizard.id),
        collector,
    ).valid
    assert _payloads(collector, "attack_resolved")[-1]["hit"] is False
    assert active_effects(combat, wizard.id) == []
    assert wizard.hit_points.current == 100

    # With no duplicates left, a hit lands: no d6s, normal weapon damage.
    mirror = DiceRoller(seed=seed)
    mirror.roll_d20()
    mirror.roll_d20()
    for duplicates in (3, 2, 1):
        mirror.roll_d20()
        for _ in range(duplicates):
            mirror.roll(1, 6)
    mirror.roll_d20()  # the fourth attack d20
    weapon_total = mirror.roll(1, 6).total  # weapon damage die, no mirror d6s
    combat.economy.action_taken = False
    collector.drain()
    assert engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=goblin.id, target_id=wizard.id),
        collector,
    ).valid
    assert _payloads(collector, "attack_resolved")[-1]["hit"] is True
    assert wizard.hit_points.current == 100 - max(0, weapon_total - 1)


def test_sanctuary_blocks_attacks_on_failed_save(ruleset):
    cleric = _task4_cleric()
    fighter = _task3_fighter()
    goblin = _goblin()
    # 3 initiative d20s, then the goblin's WIS save fails (d20 1 - 1 < DC 15).
    seed = _seed_after(3, [1])
    engine, combat, collector, game = _task4_scene(
        ruleset, cleric, fighter, enemies=(goblin,), seed=seed
    )

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="sanctuary",
            slot_level=1,
            target_id=fighter.id,
        ),
        collector,
    )

    assert result.valid
    assert combat.economy.bonus_action_taken is True
    assert combat.economy.action_taken is False
    effect = active_effects(combat, fighter.id)[0]
    assert effect.kind == "sanctuary"
    assert effect.rounds_remaining == 10
    assert effect.concentration is False
    assert effect.save_dc == 15
    assert effect.save_ability is None

    _seat_first(combat, goblin)
    collector.drain()
    result = engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=goblin.id, target_id=fighter.id),
        collector,
    )

    assert result.valid
    assert combat.economy.action_taken is True
    assert _payloads(collector, "attack_resolved") == []
    assert _payloads(collector, "damage_applied") == []
    assert fighter.hit_points.current == 60
    saves = _payloads(collector, "spell_save_resolved")
    assert saves == [
        {
            "character_id": str(goblin.id),
            "spell_id": "sanctuary",
            "ability": "wis",
            "total": 0,
            "dc": 15,
            "success": False,
        }
    ]
    blocked = [
        e
        for e in _payloads(collector, "spell_effect_applied")
        if e["kind"] == "sanctuary_blocked"
    ]
    assert blocked == [
        {
            "character_id": str(fighter.id),
            "spell_id": "sanctuary",
            "kind": "sanctuary_blocked",
        }
    ]
    # The ward persists after blocking an attack.
    assert active_effects(combat, fighter.id)[0].kind == "sanctuary"

    # A successful save lets the attack proceed normally.
    cleric2 = _task4_cleric()
    fighter2 = _task3_fighter()
    goblin2 = _goblin()
    # 3 initiative d20s, WIS save 16 - 1 = 15 (success), attack 18 + 1 hits.
    seed2 = _seed_after(3, [16, 18])
    engine2, combat2, collector2, game2 = _task4_scene(
        ruleset, cleric2, fighter2, enemies=(goblin2,), seed=seed2
    )
    assert engine2.resolve(
        game2,
        combat2,
        SpellCastProposal(
            actor_id=cleric2.id,
            spell_id="sanctuary",
            slot_level=1,
            target_id=fighter2.id,
        ),
        collector2,
    ).valid
    _seat_first(combat2, goblin2)
    collector2.drain()
    assert engine2.resolve(
        game2,
        combat2,
        AttackProposal(actor_id=goblin2.id, target_id=fighter2.id),
        collector2,
    ).valid
    assert _payloads(collector2, "spell_save_resolved")[-1]["success"] is True
    assert _payloads(collector2, "attack_resolved")[-1]["hit"] is True
    assert fighter2.hit_points.current < 60
    assert not [
        e
        for e in _payloads(collector2, "spell_effect_applied")
        if e["kind"] == "sanctuary_blocked"
    ]


def test_mirror_image_keeps_the_hit_when_every_d6_is_below_three(ruleset):
    def _all_low(roller: DiceRoller) -> bool:
        roller.roll_d20()
        roller.roll_d20()  # initiative
        if not 11 <= roller.roll_d20().natural <= 19:
            return False
        return all(roller.roll(1, 6).total <= 2 for _ in range(3))

    wizard = _task4_wizard()
    goblin = _goblin(hp=50)
    seed = _seed_where(_all_low)
    engine, combat, collector, game = _task4_scene(
        ruleset, wizard, enemies=(goblin,), seed=seed
    )
    assert engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=wizard.id,
            spell_id="mirror_image",
            slot_level=2,
            target_id=wizard.id,
        ),
        collector,
    ).valid
    _seat_first(combat, goblin)
    collector.drain()

    assert engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=goblin.id, target_id=wizard.id),
        collector,
    ).valid

    assert _payloads(collector, "attack_resolved")[-1]["hit"] is True
    assert wizard.hit_points.current < 100
    assert active_effects(combat, wizard.id)[0].value == 3
    assert not [
        e
        for e in _payloads(collector, "spell_effect_applied")
        if e["kind"] == "mirror_image_redirected"
    ]


def test_mirror_image_redirects_a_critical_hit(ruleset):
    def _critical_redirect(roller: DiceRoller) -> bool:
        roller.roll_d20()
        roller.roll_d20()  # initiative
        if roller.roll_d20().natural != 20:
            return False
        return any(roller.roll(1, 6).total >= 3 for _ in range(3))

    wizard = _task4_wizard()
    goblin = _goblin(hp=50)
    seed = _seed_where(_critical_redirect)
    engine, combat, collector, game = _task4_scene(
        ruleset, wizard, enemies=(goblin,), seed=seed
    )
    assert engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=wizard.id,
            spell_id="mirror_image",
            slot_level=2,
            target_id=wizard.id,
        ),
        collector,
    ).valid
    _seat_first(combat, goblin)
    collector.drain()

    assert engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=goblin.id, target_id=wizard.id),
        collector,
    ).valid

    resolved = _payloads(collector, "attack_resolved")[-1]
    assert resolved["hit"] is False and resolved["critical"] is False
    assert wizard.hit_points.current == 100
    assert active_effects(combat, wizard.id)[0].value == 2


def test_fire_shield_does_not_retaliate_on_a_ranged_attack(ruleset):
    wizard = _task4_wizard()
    goblin = _goblin(hp=50)
    goblin.equipped_weapon = Weapon(
        weapon_id="shortbow",
        name="Shortbow",
        damage_die_count=1,
        damage_die_size=6,
        ability=AbilityType.DEXTERITY,
        range_ft=30,
        damage_type="piercing",
    )
    seed = _seed_after(2, [15])
    engine, combat, collector, game = _task4_scene(
        ruleset, wizard, enemies=(goblin,), seed=seed
    )
    assert engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=wizard.id,
            spell_id="fire_shield",
            slot_level=4,
            target_id=wizard.id,
            choice="cold",
        ),
        collector,
    ).valid
    _seat_first(combat, goblin)
    collector.drain()

    assert engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=goblin.id, target_id=wizard.id),
        collector,
    ).valid

    assert _payloads(collector, "attack_resolved")[-1]["hit"] is True
    assert wizard.hit_points.current < 100
    assert goblin.hit_points.current == 50
    assert not [
        e
        for e in _payloads(collector, "spell_effect_applied")
        if e["kind"] == "fire_shield_retaliated"
    ]


def _task4_enemy_wizard() -> Character:
    wizard = _task4_wizard()
    wizard.name = "Vex"
    wizard.character_type = CharacterType.MONSTER
    wizard.prepare_spells(
        cantrips=("fire_bolt",),
        prepared=("guiding_bolt",),
    )
    return wizard


def test_sanctuary_blocks_a_spell_attack_on_failed_save(ruleset):
    cleric = _task4_cleric()
    fighter = _task3_fighter()
    caster = _task4_enemy_wizard()
    # 3 initiative d20s, then the caster's WIS save fails (d20 1 + 0 < DC 15).
    seed = _seed_after(3, [1])
    engine, combat, collector, game = _task4_scene(
        ruleset, cleric, fighter, enemies=(caster,), seed=seed
    )
    assert engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="sanctuary",
            slot_level=1,
            target_id=fighter.id,
        ),
        collector,
    ).valid

    _seat_first(combat, caster)
    collector.drain()
    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=caster.id,
            spell_id="guiding_bolt",
            slot_level=1,
            target_id=fighter.id,
        ),
        collector,
    )

    assert result.valid
    assert combat.economy.action_taken is True
    assert caster.spell_slots_used[0] == 1
    assert _payloads(collector, "slot_spent")[-1]["level"] == 1
    assert _payloads(collector, "attack_resolved") == []
    assert _payloads(collector, "damage_applied") == []
    assert fighter.hit_points.current == 60
    assert _payloads(collector, "spell_save_resolved") == [
        {
            "character_id": str(caster.id),
            "spell_id": "sanctuary",
            "ability": "wis",
            "total": 1,
            "dc": 15,
            "success": False,
        }
    ]
    blocked = [
        e
        for e in _payloads(collector, "spell_effect_applied")
        if e["kind"] == "sanctuary_blocked"
    ]
    assert blocked == [
        {
            "character_id": str(fighter.id),
            "spell_id": "sanctuary",
            "kind": "sanctuary_blocked",
        }
    ]
    assert active_effects(combat, fighter.id)[0].kind == "sanctuary"


def test_mirror_image_redirects_a_spell_attack_hit(ruleset):
    def _hit_and_redirect(roller: DiceRoller) -> bool:
        roller.roll_d20()
        roller.roll_d20()  # initiative
        if roller.roll_d20().natural != 15:  # +7 spell attack vs AC 12: a hit
            return False
        return any(roller.roll(1, 6).total >= 3 for _ in range(3))

    wizard = _task4_wizard()
    caster = _task4_enemy_wizard()
    seed = _seed_where(_hit_and_redirect)
    engine, combat, collector, game = _task4_scene(
        ruleset, wizard, enemies=(caster,), seed=seed
    )
    assert engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=wizard.id,
            spell_id="mirror_image",
            slot_level=2,
            target_id=wizard.id,
        ),
        collector,
    ).valid

    _seat_first(combat, caster)
    collector.drain()
    assert engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=caster.id,
            spell_id="fire_bolt",
            slot_level=0,
            target_id=wizard.id,
        ),
        collector,
    ).valid

    assert combat.economy.action_taken is True
    resolved = _payloads(collector, "attack_resolved")[-1]
    assert resolved["hit"] is False and resolved["critical"] is False
    assert _payloads(collector, "damage_applied") == []
    assert wizard.hit_points.current == 100
    assert active_effects(combat, wizard.id)[0].value == 2
    redirected = _payloads(collector, "spell_effect_applied")
    assert redirected[-1] == {
        "character_id": str(wizard.id),
        "spell_id": "mirror_image",
        "kind": "mirror_image_redirected",
    }


# -- effect-modifier layer Task 5: granted actions and movement -----------------


def _task5_wizard(level: int = 1, *, with_weapon: bool = True) -> Character:
    wizard = Character(
        id=CharacterId.generate(),
        name="Wex",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.WIZARD,
        level=level,
        ability_scores=AbilityScores(
            strength=8,
            dexterity=12,
            constitution=12,
            intelligence=16,
            wisdom=10,
            charisma=10,
        ),
        armor_class=12,
        speed_ft=30,
        hit_points=HitPoints(current=100, maximum=100),
        equipped_weapon=(
            Weapon(
                weapon_id="longsword",
                name="Longsword",
                damage_die_count=1,
                damage_die_size=8,
                ability=AbilityType.STRENGTH,
                damage_type="slashing",
            )
            if with_weapon
            else None
        ),
    )
    wizard.prepare_spells(
        cantrips=("true_strike",),
        prepared=("jump", "dragons_breath"),
    )
    return wizard


def test_jump_spends_ten_feet_for_thirty_foot_move_once_per_turn(ruleset):
    wizard = _task5_wizard(level=1)
    goblin = _goblin()
    board = Board(width=40, height=2)
    spawns = Spawns(party=(Square(0, 0),), enemies=(Square(39, 1),))
    engine, combat, collector, game = _task4_scene(
        ruleset, wizard, enemies=(goblin,), seed=1, board=board, spawns=spawns
    )

    cast = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=wizard.id,
            spell_id="jump",
            slot_level=1,
            target_id=wizard.id,
        ),
        collector,
    )
    assert cast.valid, cast.reason
    effect = active_effects(combat, wizard.id)[0]
    assert effect.kind == "jump"
    assert effect.value == 0
    assert effect.concentration is False
    assert effect.rounds_remaining == 10
    assert combat.economy.bonus_action_taken is True
    assert combat.economy.action_taken is False
    assert combat.economy.remaining_movement_ft() == 30

    def move(square: Square):
        return engine.resolve(
            game,
            combat,
            MoveProposal(actor_id=wizard.id, square=square),
            collector,
        )

    # A normal 10-ft move spends its own distance and does not consume jump.
    assert move(Square(2, 0)).valid
    assert combat.economy.remaining_movement_ft() == 20
    assert wizard.id not in combat.jump_used

    # A 30-ft move with only 20 ft left spends 10 ft of movement via jump.
    collector.drain()
    assert move(Square(8, 0)).valid
    assert combat.positions[wizard.id] == Square(8, 0)
    assert combat.economy.remaining_movement_ft() == 10
    assert wizard.id in combat.jump_used
    moved = _payloads(collector, "moved")[-1]
    assert moved["to_square"] == {"x": 8, "y": 0}
    assert moved["feet"] == 30

    # Once per turn: a second 30-ft jump is rejected (10 ft left, jump spent).
    rejected = move(Square(14, 0))
    assert not rejected.valid
    assert rejected.error_code == "action_unavailable"
    assert combat.positions[wizard.id] == Square(8, 0)
    assert combat.economy.remaining_movement_ft() == 10

    # The turn-scoped flag resets at the actor's next turn start.
    engine.advance_turn(game, combat, collector)  # goblin's turn
    engine.advance_turn(game, combat, collector)  # wizard's next turn
    assert combat.active_actor() == wizard.id
    assert wizard.id not in combat.jump_used
    assert combat.economy.remaining_movement_ft() == 30

    assert move(Square(12, 0)).valid  # 20 ft normal
    assert combat.economy.remaining_movement_ft() == 10
    assert move(Square(18, 0)).valid  # 30 ft jump for 10 ft
    assert combat.positions[wizard.id] == Square(18, 0)
    assert combat.economy.remaining_movement_ft() == 0


def test_jump_is_blocked_by_speed_zero_and_missing_effect(ruleset):
    wizard = _task5_wizard(level=1)
    goblin = _goblin()
    board = Board(width=40, height=2)
    spawns = Spawns(party=(Square(0, 0),), enemies=(Square(39, 1),))
    engine, combat, collector, game = _task4_scene(
        ruleset, wizard, enemies=(goblin,), seed=1, board=board, spawns=spawns
    )
    cast = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=wizard.id,
            spell_id="jump",
            slot_level=1,
            target_id=wizard.id,
        ),
        collector,
    )
    assert cast.valid

    # With a speed-zero condition, jump cannot spend the 10 ft of movement.
    wizard.add_condition(ActiveCondition(type=ConditionType.GRAPPLED))
    assert not engine.resolve(
        game,
        combat,
        MoveProposal(actor_id=wizard.id, square=Square(8, 0)),
        collector,
    ).valid
    wizard.remove_condition(ConditionType.GRAPPLED)

    # Without the effect, the same 30-ft move exceeds the 20-ft budget.
    combat.economy.use_movement(10)  # remaining 20
    assert not engine.resolve(
        game,
        combat,
        MoveProposal(actor_id=wizard.id, square=Square(8, 0)),
        collector,
    ).valid


def test_true_strike_attacks_with_casting_ability_and_scales_radiant(ruleset):
    from domain.rules.progression import proficiency_bonus

    for level, extra_dice in ((1, 0), (5, 1), (11, 2), (17, 3)):
        wizard = _task5_wizard(level=level)
        goblin = _goblin(hp=200)
        seed = _seed_after(2, [15])
        engine, combat, collector, game = _task4_scene(
            ruleset, wizard, enemies=(goblin,), seed=seed
        )

        result = engine.resolve(
            game,
            combat,
            SpellCastProposal(
                actor_id=wizard.id,
                spell_id="true_strike",
                target_id=goblin.id,
            ),
            collector,
        )

        assert result.valid, result.reason
        assert combat.economy.action_taken is True
        resolved = _payloads(collector, "attack_resolved")[-1]
        assert resolved["attack_bonus"] == 3 + proficiency_bonus(level)
        assert resolved["target_ac"] == goblin.armor_class
        assert resolved["hit"] is True and resolved["critical"] is False

        mirror = DiceRoller(seed=seed)
        mirror.roll_d20()
        mirror.roll_d20()
        assert mirror.roll_d20().natural == 15
        weapon_damage = mirror.roll(1, 8).total
        radiant_damage = (
            mirror.roll(extra_dice, 6).total if extra_dice else 0
        )
        damage = _payloads(collector, "damage_applied")[-1]
        assert damage["damage_type"] == "radiant"
        assert damage["amount"] == weapon_damage + 3 + radiant_damage
        assert goblin.hit_points.current == 200 - damage["amount"]

    # A critical hit doubles the weapon dice and the cantrip scaling dice.
    crit_wizard = _task5_wizard(level=5)
    crit_goblin = _goblin(hp=200)
    crit_seed = _seed_after(2, [20])
    engine, combat, collector, game = _task4_scene(
        ruleset, crit_wizard, enemies=(crit_goblin,), seed=crit_seed
    )
    crit = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=crit_wizard.id,
            spell_id="true_strike",
            target_id=crit_goblin.id,
        ),
        collector,
    )
    assert crit.valid, crit.reason
    resolved = _payloads(collector, "attack_resolved")[-1]
    assert resolved["hit"] is True and resolved["critical"] is True
    mirror = DiceRoller(seed=crit_seed)
    mirror.roll_d20()
    mirror.roll_d20()
    assert mirror.roll_d20().natural == 20
    expected = mirror.roll(2, 8).total + 3 + mirror.roll(2, 6).total
    damage = _payloads(collector, "damage_applied")[-1]
    assert damage["amount"] == expected
    assert damage["damage_type"] == "radiant"

    # Without an equipped weapon the spell is rejected before the action.
    unarmed = _task5_wizard(level=1, with_weapon=False)
    goblin = _goblin()
    engine, combat, collector, game = _task4_scene(
        ruleset, unarmed, enemies=(goblin,), seed=1
    )
    rejected = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=unarmed.id,
            spell_id="true_strike",
            target_id=goblin.id,
        ),
        collector,
    )
    assert not rejected.valid
    assert rejected.error_code == "invalid_action"
    assert combat.economy.action_taken is False
    assert _payloads(collector, "attack_resolved") == []

    # Range follows the equipped weapon, not the spell's own range.
    board = Board(width=10, height=2)
    spawns = Spawns(party=(Square(0, 0),), enemies=(Square(5, 0),))
    wizard = _task5_wizard(level=1)
    goblin = _goblin()
    engine, combat, collector, game = _task4_scene(
        ruleset, wizard, enemies=(goblin,), seed=_seed_after(2, [15]),
        board=board, spawns=spawns,
    )
    out_of_range = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=wizard.id,
            spell_id="true_strike",
            target_id=goblin.id,
        ),
        collector,
    )
    assert not out_of_range.valid
    assert out_of_range.error_code == "out_of_range"
    assert combat.economy.action_taken is False


def test_dragons_breath_cone_action_requires_effect_and_deals_damage(ruleset):
    wizard = _task5_wizard(level=3)
    ally = _buff_ally()
    near1 = _goblin("Near One", hp=100)
    near2 = _goblin("Near Two", hp=100)
    far = _goblin("Far", hp=100)
    board = Board(width=10, height=10)
    spawns = Spawns(
        party=(Square(0, 0), Square(0, 1)),
        enemies=(Square(1, 0), Square(2, 0), Square(8, 0)),
    )
    for seed in range(1_000_000):
        mirror = DiceRoller(seed=seed)
        for _ in range(5):
            mirror.roll_d20()
        save1 = mirror.roll_d20().natural
        damage1 = mirror.roll(2, 6).total
        save2 = mirror.roll_d20().natural
        damage2 = mirror.roll(2, 6).total
        if save1 + 2 < 13 and save2 + 2 >= 13:
            break
    else:
        pytest.fail("no seed with one failed and one successful Dexterity save")
    engine, combat, collector, game = _task4_scene(
        ruleset,
        wizard,
        ally,
        enemies=(near1, near2, far),
        seed=seed,
        board=board,
        spawns=spawns,
    )

    # Without the effect the granted action is unavailable and costs nothing.
    no_effect = engine.resolve(
        game,
        combat,
        BreathWeaponProposal(actor_id=wizard.id, direction="e"),
        collector,
    )
    assert not no_effect.valid
    assert no_effect.error_code == "action_unavailable"
    assert combat.economy.action_taken is False

    cast = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=wizard.id,
            spell_id="dragons_breath",
            slot_level=2,
            target_id=wizard.id,
        ),
        collector,
    )
    assert cast.valid, cast.reason
    assert combat.economy.bonus_action_taken is True
    assert combat.economy.action_taken is False
    effect = active_effects(combat, wizard.id)[0]
    assert effect.spell_id == "dragons_breath"
    assert effect.kind == "dragons_breath"
    assert effect.value == 2  # 2d6 base
    assert effect.caster_id == wizard.id
    assert effect.save_dc == 13  # 8 + INT 3 + prof 2
    assert effect.concentration is True
    assert wizard.concentrating_on == "dragons_breath"

    # The cone requires a direction in the closed set (and no action spent).
    no_direction = engine.resolve(
        game,
        combat,
        BreathWeaponProposal(actor_id=wizard.id),
        collector,
    )
    assert not no_direction.valid
    assert no_direction.error_code == "invalid_action"
    assert combat.economy.action_taken is False

    collector.drain()
    result = engine.resolve(
        game,
        combat,
        BreathWeaponProposal(actor_id=wizard.id, direction="e"),
        collector,
    )

    assert result.valid, result.reason
    assert combat.economy.action_taken is True
    used = _payloads(collector, "breath_weapon_used")
    assert len(used) == 1
    assert used[0]["character_id"] == str(wizard.id)
    assert used[0]["direction"] == "e"
    assert used[0]["dice"] == 2

    saves = _payloads(collector, "spell_save_resolved")
    assert [
        (save["character_id"], save["ability"], save["dc"], save["success"])
        for save in saves
    ] == [
        (str(near1.id), "dex", 13, False),
        (str(near2.id), "dex", 13, True),
    ]
    damage = _payloads(collector, "damage_applied")
    assert [
        (event["character_id"], event["amount"], event["damage_type"])
        for event in damage
    ] == [
        (str(near1.id), damage1, "fire"),
        (str(near2.id), damage2 // 2, "fire"),
    ]
    assert near1.hit_points.current == 100 - damage1
    assert near2.hit_points.current == 100 - (damage2 // 2)
    assert far.hit_points.current == 100
    assert ally.hit_points.current == 20

    # Breaking concentration ends the granted breath.
    assert engine.apply_condition(
        game,
        combat,
        collector,
        wizard.id,
        ActiveCondition(type=ConditionType.STUNNED),
    ).valid
    assert active_effects(combat, wizard.id) == []

    # Upcasting stores the scaling dice count (3d6 at slot level 3).
    strong = _task5_wizard(level=5)
    goblin = _goblin(hp=200)
    engine2, combat2, collector2, game2 = _task4_scene(
        ruleset, strong, enemies=(goblin,), seed=1
    )
    upcast = engine2.resolve(
        game2,
        combat2,
        SpellCastProposal(
            actor_id=strong.id,
            spell_id="dragons_breath",
            slot_level=3,
            target_id=strong.id,
        ),
        collector2,
    )
    assert upcast.valid, upcast.reason
    upcast_effect = active_effects(combat2, strong.id)[0]
    assert upcast_effect.kind == "dragons_breath"
    assert upcast_effect.value == 3
    assert upcast_effect.save_dc == 8 + 3 + 3  # INT 3, level-5 prof 3


# -- restoration-life-effects Task 2: extended heal verb -------------------------


class _SpyDice(DiceRoller):
    """DiceRoller that counts roll() calls (flat healing must not roll)."""

    def __init__(self, seed: int) -> None:
        super().__init__(seed=seed)
        self.rolls = 0

    def roll(self, count, die_size, modifier=0, mode=RollMode.NORMAL):
        self.rolls += 1
        return super().roll(count, die_size, modifier=modifier, mode=mode)


def _seed_restoration(wanted: int, count: int, die_size: int, party: int) -> int:
    """A seed seating the cleric first whose next count d<die_size> roll
    totals ``wanted``."""
    for seed in range(1_000_000):
        roller = DiceRoller(seed=seed)
        rolls = [roller.roll_d20().natural for _ in range(party)]
        if all(roll <= rolls[0] for roll in rolls[1:]):
            if roller.roll(count, die_size).total == wanted:
                return seed
    raise AssertionError("no restoration seed rolled the wanted dice")


def _restoration_setup(
    ruleset,
    seed: int,
    prepared: tuple[str, ...],
    cleric_level: int,
    allies,
    cantrips: tuple[str, ...] = ("sacred_flame",),
    board=None,
    spawns=None,
    enemies=(),
):
    """Cleric + named allies; returns the spy dice too (flat-heal assertions)."""
    cleric = _cleric()
    cleric.level = cleric_level
    cleric.prepare_spells(cantrips=cantrips, prepared=prepared)
    game = _game(cleric, *allies, *enemies)
    dice = _SpyDice(seed=seed)
    engine = CombatEngine(dice, ruleset=ruleset)
    collector = EventCollector(game_id=game.game_id)
    combat = engine.start(
        game, tuple(game.party_ids), collector, board=board, spawns=spawns
    )
    assert combat.active_actor() == cleric.id
    return engine, combat, collector, game, cleric, dice


def test_heal_restores_flat_70_without_dice(ruleset):
    ally = _wounded_ally(hp_current=4, hp_max=100)
    seed = _party_seed_first(2)
    engine, combat, collector, game, cleric, dice = _restoration_setup(
        ruleset, seed, ("heal",), 11, [ally]
    )
    rolls_before = dice.rolls

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="heal",
            slot_level=6,
            target_id=ally.id,
        ),
        collector,
    )

    assert result.valid
    assert ally.hit_points.current == 74
    healing = _payloads(collector, "healing_applied")
    assert len(healing) == 1
    assert healing[0]["amount"] == 70
    assert healing[0]["hp_before"] == 4
    assert healing[0]["hp_after"] == 74
    assert dice.rolls == rolls_before  # no dice were rolled


def test_heal_upcast_adds_flat_10_per_slot(ruleset):
    ally = _wounded_ally(hp_current=10, hp_max=200)
    seed = _party_seed_first(2)
    engine, combat, collector, game, cleric, _ = _restoration_setup(
        ruleset, seed, ("heal",), 17, [ally]
    )

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="heal",
            slot_level=9,
            target_id=ally.id,
        ),
        collector,
    )

    assert result.valid
    assert ally.hit_points.current == 110  # 70 + 10 * (9 - 6)
    assert _payloads(collector, "healing_applied")[0]["amount"] == 100
    spent = _payloads(collector, "slot_spent")
    assert spent[0]["level"] == 9


def test_heal_ends_the_six_conditions_on_target(ruleset):
    ally = _wounded_ally(hp_current=4, hp_max=100)
    six = (
        ConditionType.BLINDED,
        ConditionType.CHARMED,
        ConditionType.DEAFENED,
        ConditionType.FRIGHTENED,
        ConditionType.PARALYZED,
        ConditionType.POISONED,
    )
    for condition in (*six, ConditionType.STUNNED):
        ally.add_condition(ActiveCondition(type=condition))
    seed = _party_seed_first(2)
    engine, combat, collector, game, cleric, _ = _restoration_setup(
        ruleset, seed, ("heal",), 11, [ally]
    )

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="heal",
            slot_level=6,
            target_id=ally.id,
        ),
        collector,
    )

    assert result.valid
    assert ally.hit_points.current == 74
    assert not any(ally.has_condition(condition) for condition in six)
    assert ally.has_condition(ConditionType.STUNNED)  # not listed: remains
    removed = _payloads(collector, "condition_removed")
    assert [payload["condition_type"] for payload in removed] == [
        condition.value for condition in six
    ]
    assert all(payload["reason"] == "removed" for payload in removed)
    types = _types(collector)
    assert types.index("healing_applied") < types.index("condition_removed")


def test_mass_heal_pool_fills_targets_in_order_and_ends_conditions(ruleset):
    allies = [
        _wounded_ally(hp_current=4, hp_max=300, name="Ally 1"),
        _wounded_ally(hp_current=10, hp_max=300, name="Ally 2"),
        _wounded_ally(hp_current=186, hp_max=300, name="Ally 3"),
        _wounded_ally(hp_current=300, hp_max=300, name="Ally 4"),
    ]
    allies[2].add_condition(ActiveCondition(type=ConditionType.FRIGHTENED))
    allies[3].add_condition(ActiveCondition(type=ConditionType.POISONED))
    seed = _party_seed_first(5)
    engine, combat, collector, game, cleric, dice = _restoration_setup(
        ruleset, seed, ("mass_heal",), 17, allies
    )
    order = (allies[0].id, allies[1].id, allies[2].id, allies[3].id)
    rolls_before = dice.rolls

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="mass_heal",
            slot_level=9,
            target_ids=order,
        ),
        collector,
    )

    assert result.valid
    # Pool 700 fills in proposal order: 296 + 290 + 114; the fourth gets 0.
    healing = _payloads(collector, "healing_applied")
    assert [payload["character_id"] for payload in healing] == [
        str(target) for target in order[:3]
    ]
    assert [payload["amount"] for payload in healing] == [296, 290, 114]
    assert [ally.hit_points.current for ally in allies] == [300, 300, 300, 300]
    assert dice.rolls == rolls_before
    # Conditions end on every named target, including the zero-grant one.
    removed = _payloads(collector, "condition_removed")
    assert {(payload["character_id"], payload["condition_type"]) for payload in removed} == {
        (str(allies[2].id), "frightened"),
        (str(allies[3].id), "poisoned"),
    }
    assert not allies[2].has_condition(ConditionType.FRIGHTENED)
    assert not allies[3].has_condition(ConditionType.POISONED)
    assert _payloads(collector, "spell_cast")[0]["target_ids"] == [
        str(target) for target in order
    ]


def test_mass_heal_rejects_duplicate_targets(ruleset):
    allies = [
        _wounded_ally(hp_current=4, hp_max=300, name="Ally 1"),
        _wounded_ally(hp_current=10, hp_max=300, name="Ally 2"),
    ]
    seed = _party_seed_first(3)
    engine, combat, collector, game, cleric, _ = _restoration_setup(
        ruleset, seed, ("mass_heal",), 17, allies
    )

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="mass_heal",
            slot_level=9,
            target_ids=(allies[0].id, allies[1].id, allies[0].id),
        ),
        collector,
    )

    assert not result.valid
    assert result.error_code == "invalid_action"
    assert "duplicate target" in result.reason
    assert cleric.spell_slots_used == (0, 0, 0, 0, 0, 0, 0, 0, 0)
    assert combat.economy.action_taken is False
    assert _payloads(collector, "healing_applied") == []
    assert _payloads(collector, "spell_cast") == []
    assert _types(collector)[-1] == "action_rejected"


def test_power_word_heal_fills_to_max_and_ends_listed_conditions(ruleset):
    ally = _wounded_ally(hp_current=3, hp_max=50)
    listed = (
        ConditionType.CHARMED,
        ConditionType.FRIGHTENED,
        ConditionType.PARALYZED,
        ConditionType.STUNNED,
    )
    for condition in (*listed, ConditionType.POISONED):
        ally.add_condition(ActiveCondition(type=condition))
    seed = _party_seed_first(2)
    engine, combat, collector, game, cleric, dice = _restoration_setup(
        ruleset, seed, ("power_word_heal",), 17, [ally]
    )
    rolls_before = dice.rolls

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="power_word_heal",
            slot_level=9,
            target_id=ally.id,
        ),
        collector,
    )

    assert result.valid
    assert ally.hit_points.current == 50
    healing = _payloads(collector, "healing_applied")
    assert len(healing) == 1 and healing[0]["amount"] == 47
    assert dice.rolls == rolls_before
    assert not any(ally.has_condition(condition) for condition in listed)
    assert ally.has_condition(ConditionType.POISONED)  # not listed
    assert {payload["condition_type"] for payload in _payloads(collector, "condition_removed")} == {
        condition.value for condition in listed
    }


def test_regenerate_rolls_4d8_plus_15_without_caster_modifier(ruleset):
    ally = _wounded_ally(hp_current=4, hp_max=100)
    seed = _seed_restoration(18, 4, 8, party=2)
    engine, combat, collector, game, cleric, _ = _restoration_setup(
        ruleset, seed, ("regenerate",), 13, [ally]
    )

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="regenerate",
            slot_level=7,
            target_id=ally.id,
        ),
        collector,
    )

    assert result.valid
    healing = _payloads(collector, "healing_applied")
    assert healing[0]["amount"] == 18 + 15  # 4d8 (18) + 15, no WIS +3
    assert ally.hit_points.current == 4 + 33


# -- restoration-life-effects Task 3: condition restoration ---------------------


def test_lesser_restoration_ends_one_listed_condition(ruleset):
    ally = _wounded_ally(hp_current=20, hp_max=20)
    ally.add_condition(ActiveCondition(type=ConditionType.BLINDED))
    ally.add_condition(ActiveCondition(type=ConditionType.POISONED))
    seed = _party_seed_first(2)
    engine, combat, collector, game, cleric, _ = _restoration_setup(
        ruleset, seed, ("lesser_restoration",), 3, [ally]
    )

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="lesser_restoration",
            slot_level=2,
            target_id=ally.id,
        ),
        collector,
    )

    assert result.valid
    # Row order wins: blinded precedes poisoned in ends_conditions.
    assert not ally.has_condition(ConditionType.BLINDED)
    assert ally.has_condition(ConditionType.POISONED)
    removed = _payloads(collector, "condition_removed")
    assert len(removed) == 1
    assert removed[0]["character_id"] == str(ally.id)
    assert removed[0]["condition_type"] == "blinded"
    assert removed[0]["reason"] == "removed"
    markers = _payloads(collector, "spell_effect_applied")
    assert markers[-1] == {
        "character_id": str(ally.id),
        "spell_id": "lesser_restoration",
        "kind": "restore_condition",
    }
    assert _payloads(collector, "slot_spent")[0]["level"] == 2


def test_lesser_restoration_uses_bonus_action(ruleset):
    ally = _wounded_ally(hp_current=20, hp_max=20)
    ally.add_condition(ActiveCondition(type=ConditionType.POISONED))
    seed = _party_seed_first(2)
    engine, combat, collector, game, cleric, _ = _restoration_setup(
        ruleset, seed, ("lesser_restoration",), 3, [ally]
    )

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="lesser_restoration",
            slot_level=2,
            target_id=ally.id,
        ),
        collector,
    )

    assert result.valid
    assert combat.economy.bonus_action_taken is True
    assert combat.economy.action_taken is False
    assert cleric.spell_slots_used[1] == 1
    assert _payloads(collector, "slot_spent")[0]["level"] == 2


def test_lesser_restoration_choice_selects_condition(ruleset):
    ally = _wounded_ally(hp_current=20, hp_max=20)
    ally.add_condition(ActiveCondition(type=ConditionType.BLINDED))
    ally.add_condition(ActiveCondition(type=ConditionType.POISONED))
    seed = _party_seed_first(2)
    engine, combat, collector, game, cleric, _ = _restoration_setup(
        ruleset, seed, ("lesser_restoration",), 3, [ally]
    )

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="lesser_restoration",
            slot_level=2,
            target_id=ally.id,
            condition_choice="poisoned",
        ),
        collector,
    )

    assert result.valid
    assert ally.has_condition(ConditionType.BLINDED)
    assert not ally.has_condition(ConditionType.POISONED)
    removed = _payloads(collector, "condition_removed")
    assert [payload["condition_type"] for payload in removed] == ["poisoned"]
    assert _payloads(collector, "spell_effect_applied")[-1]["kind"] == "restore_condition"


def test_restore_condition_rejects_unlisted_choice(ruleset):
    ally = _wounded_ally(hp_current=20, hp_max=20)
    ally.add_condition(ActiveCondition(type=ConditionType.BLINDED))
    seed = _party_seed_first(2)
    engine, combat, collector, game, cleric, _ = _restoration_setup(
        ruleset, seed, ("lesser_restoration",), 3, [ally]
    )

    result = engine.resolve(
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

    assert not result.valid
    assert result.error_code == "invalid_action"
    assert "condition is not removable by this spell" in result.reason
    assert cleric.spell_slots_used == (0, 0, 0, 0, 0, 0, 0, 0, 0)
    assert combat.economy.bonus_action_taken is False
    assert ally.has_condition(ConditionType.BLINDED)
    assert _payloads(collector, "condition_removed") == []
    assert _payloads(collector, "spell_effect_applied") == []
    assert _types(collector)[-1] == "action_rejected"


def test_restore_condition_rejects_when_target_lacks_condition(ruleset):
    seed = _party_seed_first(2)

    # Explicit choice the target does not have.
    ally = _wounded_ally(hp_current=20, hp_max=20)
    ally.add_condition(ActiveCondition(type=ConditionType.BLINDED))
    engine, combat, collector, game, cleric, _ = _restoration_setup(
        ruleset, seed, ("lesser_restoration",), 3, [ally]
    )
    missing = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="lesser_restoration",
            slot_level=2,
            target_id=ally.id,
            condition_choice="poisoned",
        ),
        collector,
    )
    assert not missing.valid
    assert missing.error_code == "invalid_target"
    assert "the target does not have that condition" in missing.reason
    assert cleric.spell_slots_used == (0, 0, 0, 0, 0, 0, 0, 0, 0)
    assert combat.economy.bonus_action_taken is False
    assert ally.has_condition(ConditionType.BLINDED)

    # No choice and no listed condition on the target (stunned is not listed).
    ally2 = _wounded_ally(hp_current=20, hp_max=20)
    ally2.add_condition(ActiveCondition(type=ConditionType.STUNNED))
    engine2, combat2, collector2, game2, cleric2, _ = _restoration_setup(
        ruleset, seed, ("lesser_restoration",), 3, [ally2]
    )
    none_present = engine2.resolve(
        game2,
        combat2,
        SpellCastProposal(
            actor_id=cleric2.id,
            spell_id="lesser_restoration",
            slot_level=2,
            target_id=ally2.id,
        ),
        collector2,
    )
    assert not none_present.valid
    assert none_present.error_code == "invalid_target"
    assert "the target has no removable condition" in none_present.reason
    assert ally2.has_condition(ConditionType.STUNNED)
    assert cleric2.spell_slots_used == (0, 0, 0, 0, 0, 0, 0, 0, 0)
    assert combat2.economy.bonus_action_taken is False


def test_greater_restoration_reduces_exhaustion_by_one_level(ruleset):
    ally = _wounded_ally(hp_current=20, hp_max=20)
    ally.add_condition(
        ActiveCondition(type=ConditionType.EXHAUSTED, exhaustion_level=3)
    )
    seed = _party_seed_first(2)
    engine, combat, collector, game, cleric, _ = _restoration_setup(
        ruleset, seed, ("greater_restoration",), 9, [ally]
    )

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="greater_restoration",
            slot_level=5,
            target_id=ally.id,
        ),
        collector,
    )

    assert result.valid
    assert ally.has_condition(ConditionType.EXHAUSTED)
    assert find(ally, ConditionType.EXHAUSTED).exhaustion_level == 2
    removed = _payloads(collector, "condition_removed")
    assert len(removed) == 1
    assert removed[0]["condition_type"] == "exhausted"
    assert removed[0]["reason"] == "removed"
    assert removed[0]["exhaustion_level"] == 3
    applied = _payloads(collector, "condition_applied")
    assert len(applied) == 1
    assert applied[0]["condition_type"] == "exhausted"
    assert applied[0]["source_id"] is None
    assert applied[0]["exhaustion_level"] == 2
    types = _types(collector)
    assert types.index("condition_removed") < types.index("condition_applied")
    assert _payloads(collector, "spell_effect_applied")[-1]["kind"] == "restore_condition"
    assert _payloads(collector, "slot_spent")[0]["level"] == 5


def test_greater_restoration_removes_petrified_and_charmed(ruleset):
    seed = _party_seed_first(2)
    for condition in (ConditionType.PETRIFIED, ConditionType.CHARMED):
        ally = _wounded_ally(hp_current=20, hp_max=20)
        ally.add_condition(ActiveCondition(type=condition))
        engine, combat, collector, game, cleric, _ = _restoration_setup(
            ruleset, seed, ("greater_restoration",), 9, [ally]
        )

        result = engine.resolve(
            game,
            combat,
            SpellCastProposal(
                actor_id=cleric.id,
                spell_id="greater_restoration",
                slot_level=5,
                target_id=ally.id,
            ),
            collector,
        )

        assert result.valid
        assert not ally.has_condition(condition)
        removed = _payloads(collector, "condition_removed")
        assert [payload["condition_type"] for payload in removed] == [condition.value]
        assert removed[0]["reason"] == "removed"
        assert _payloads(collector, "spell_effect_applied")[-1]["kind"] == "restore_condition"


def test_remove_curse_records_noop_marker(ruleset):
    ally = _wounded_ally(hp_current=20, hp_max=20)
    ally.add_condition(ActiveCondition(type=ConditionType.BLINDED))
    seed = _party_seed_first(2)
    engine, combat, collector, game, cleric, _ = _restoration_setup(
        ruleset, seed, ("remove_curse",), 5, [ally]
    )

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="remove_curse",
            slot_level=3,
            target_id=ally.id,
        ),
        collector,
    )

    assert result.valid
    # No curse state exists: the target's conditions are untouched.
    assert ally.has_condition(ConditionType.BLINDED)
    assert _payloads(collector, "condition_removed") == []
    markers = _payloads(collector, "spell_effect_applied")
    assert markers == [
        {
            "character_id": str(ally.id),
            "spell_id": "remove_curse",
            "kind": "remove_curse",
        }
    ]
    assert _payloads(collector, "slot_spent")[0]["level"] == 3
    assert combat.economy.action_taken is True


# -- restoration-life-effects Task 4: stabilization and revival ----------------

def _dying_after_start(ally, combat) -> None:
    """Drop a seated ally to dying after combat has started (0 hp + tracker)."""
    ally.apply_damage(ally.hit_points.current)
    combat.dying[ally.id] = DeathSaveTracker()
    ally.add_condition(ActiveCondition(type=ConditionType.UNCONSCIOUS))


def _dead_after_start(game, combat, collector, ally) -> None:
    """Confirm an ally's death after combat has started (corpse, no tracker)."""
    ally.apply_damage(ally.hit_points.current)
    combat.dying[ally.id] = DeathSaveTracker()
    confirm_death(game, combat, collector, ally.id)
    collector.drain()


def test_spare_the_dying_stabilizes_a_dying_creature(ruleset):
    ally = _wounded_ally(hp_current=20, hp_max=20)
    seed = _party_seed_first(2)
    engine, combat, collector, game, cleric, _ = _restoration_setup(
        ruleset, seed, (), 1, [ally], cantrips=("spare_the_dying",)
    )
    _dying_after_start(ally, combat)
    collector.drain()

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="spare_the_dying",
            slot_level=0,
            target_id=ally.id,
        ),
        collector,
    )

    assert result.valid
    assert ally.id not in combat.dying
    assert ally.hit_points.current == 0
    assert ally.has_condition(ConditionType.UNCONSCIOUS)  # stable, still down
    assert not ally.is_dead()
    assert cleric.spell_slots_used == (0, 0, 0, 0, 0, 0, 0, 0, 0)
    assert _payloads(collector, "slot_spent") == []
    assert combat.economy.action_taken is True
    assert _payloads(collector, "stabilized") == [
        {"character_id": str(ally.id)}
    ]
    markers = _payloads(collector, "spell_effect_applied")
    assert markers[-1] == {
        "character_id": str(ally.id),
        "spell_id": "spare_the_dying",
        "kind": "stabilize",
    }
    assert _payloads(collector, "healing_applied") == []


def test_spare_the_dying_rejects_healthy_or_dead_target(ruleset):
    seed = _party_seed_first(2)

    healthy = _wounded_ally(hp_current=20, hp_max=20)
    engine, combat, collector, game, cleric, _ = _restoration_setup(
        ruleset, seed, (), 1, [healthy], cantrips=("spare_the_dying",)
    )
    healthy_result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="spare_the_dying",
            slot_level=0,
            target_id=healthy.id,
        ),
        collector,
    )
    assert not healthy_result.valid
    assert healthy_result.error_code == "invalid_target"
    assert "not dying" in healthy_result.reason
    assert combat.economy.action_taken is False
    assert _payloads(collector, "stabilized") == []
    assert _payloads(collector, "spell_effect_applied") == []
    assert _types(collector)[-1] == "action_rejected"

    corpse = _wounded_ally(hp_current=20, hp_max=20)
    engine2, combat2, collector2, game2, cleric2, _ = _restoration_setup(
        ruleset, seed, (), 1, [corpse], cantrips=("spare_the_dying",)
    )
    _dead_after_start(game2, combat2, collector2, corpse)
    dead_result = engine2.resolve(
        game2,
        combat2,
        SpellCastProposal(
            actor_id=cleric2.id,
            spell_id="spare_the_dying",
            slot_level=0,
            target_id=corpse.id,
        ),
        collector2,
    )
    assert not dead_result.valid
    assert dead_result.error_code == "invalid_target"
    assert combat2.economy.action_taken is False
    assert corpse.is_dead()
    assert _payloads(collector2, "stabilized") == []
    assert _payloads(collector2, "spell_effect_applied") == []


def test_spare_the_dying_has_15ft_range(ruleset):
    assert ruleset.spell("spare_the_dying").range_ft == 15
    seed = _party_seed_first(2)

    in_range = _wounded_ally(hp_current=20, hp_max=20)
    engine, combat, collector, game, cleric, _ = _restoration_setup(
        ruleset,
        seed,
        (),
        1,
        [in_range],
        cantrips=("spare_the_dying",),
        board=Board(width=20, height=1),
        spawns=Spawns(
            party=(Square(0, 0), Square(3, 0)), enemies=()
        ),
    )
    _dying_after_start(in_range, combat)
    collector.drain()
    assert engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="spare_the_dying",
            slot_level=0,
            target_id=in_range.id,
        ),
        collector,
    ).valid
    assert in_range.id not in combat.dying

    too_far = _wounded_ally(hp_current=20, hp_max=20)
    engine2, combat2, collector2, game2, cleric2, _ = _restoration_setup(
        ruleset,
        seed,
        (),
        1,
        [too_far],
        cantrips=("spare_the_dying",),
        board=Board(width=20, height=1),
        spawns=Spawns(
            party=(Square(0, 0), Square(4, 0)), enemies=()
        ),
    )
    _dying_after_start(too_far, combat2)
    collector2.drain()
    result = engine2.resolve(
        game2,
        combat2,
        SpellCastProposal(
            actor_id=cleric2.id,
            spell_id="spare_the_dying",
            slot_level=0,
            target_id=too_far.id,
        ),
        collector2,
    )
    assert not result.valid
    assert result.error_code == "invalid_target"
    assert result.reason == "target is out of range"
    assert too_far.id in combat2.dying
    assert combat2.economy.action_taken is False


def test_revivify_revives_dead_creature_with_1_hp(ruleset):
    ally = _wounded_ally(hp_current=20, hp_max=20)
    seed = _party_seed_first(2)
    engine, combat, collector, game, cleric, _ = _restoration_setup(
        ruleset, seed, ("revivify",), 5, [ally]
    )
    _dead_after_start(game, combat, collector, ally)
    ally.add_condition(ActiveCondition(type=ConditionType.POISONED))
    collector.drain()

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="revivify",
            slot_level=3,
            target_id=ally.id,
        ),
        collector,
    )

    assert result.valid
    assert not ally.is_dead()
    assert not ally.is_marked_dead()
    assert ally.hit_points.current == 1
    assert ally.id not in combat.dying
    assert ally.has_condition(ConditionType.POISONED)  # revivify ends nothing
    assert _payloads(collector, "healing_applied") == [
        {
            "character_id": str(ally.id),
            "amount": 1,
            "hp_before": 0,
            "hp_after": 1,
        }
    ]
    assert _payloads(collector, "spell_effect_applied")[-1] == {
        "character_id": str(ally.id),
        "spell_id": "revivify",
        "kind": "revive",
    }
    assert _payloads(collector, "slot_spent")[0]["level"] == 3
    assert cleric.spell_slots_used[2] == 1
    assert combat.economy.action_taken is True


def test_revive_rejects_living_or_dying_target(ruleset):
    seed = _party_seed_first(2)

    living = _wounded_ally(hp_current=20, hp_max=20)
    engine, combat, collector, game, cleric, _ = _restoration_setup(
        ruleset, seed, ("revivify",), 5, [living]
    )
    living_result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="revivify",
            slot_level=3,
            target_id=living.id,
        ),
        collector,
    )
    assert not living_result.valid
    assert living_result.error_code == "invalid_target"
    assert living_result.reason == "the target is not dead"
    assert cleric.spell_slots_used == (0, 0, 0, 0, 0, 0, 0, 0, 0)
    assert combat.economy.action_taken is False
    assert living.hit_points.current == 20
    assert _payloads(collector, "healing_applied") == []
    assert _payloads(collector, "spell_effect_applied") == []

    dying = _wounded_ally(hp_current=20, hp_max=20)
    engine2, combat2, collector2, game2, cleric2, _ = _restoration_setup(
        ruleset, seed, ("revivify",), 5, [dying]
    )
    _dying_after_start(dying, combat2)
    collector2.drain()
    dying_result = engine2.resolve(
        game2,
        combat2,
        SpellCastProposal(
            actor_id=cleric2.id,
            spell_id="revivify",
            slot_level=3,
            target_id=dying.id,
        ),
        collector2,
    )
    assert not dying_result.valid
    assert dying_result.error_code == "invalid_target"
    assert dying_result.reason == "the target is not dead"
    assert cleric2.spell_slots_used == (0, 0, 0, 0, 0, 0, 0, 0, 0)
    assert combat2.economy.action_taken is False
    assert dying.id in combat2.dying
    assert dying.is_defeated()
    assert _payloads(collector2, "healing_applied") == []
    assert _payloads(collector2, "spell_effect_applied") == []


def test_resurrection_revives_at_full_hp_and_clears_poisoned(ruleset):
    ally = _wounded_ally(hp_current=20, hp_max=20)
    seed = _party_seed_first(2)
    engine, combat, collector, game, cleric, _ = _restoration_setup(
        ruleset, seed, ("resurrection",), 13, [ally]
    )
    _dead_after_start(game, combat, collector, ally)
    ally.add_condition(ActiveCondition(type=ConditionType.POISONED))
    ally.add_condition(ActiveCondition(type=ConditionType.BLINDED))
    collector.drain()

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="resurrection",
            slot_level=7,
            target_id=ally.id,
        ),
        collector,
    )

    assert result.valid
    assert not ally.is_dead()
    assert ally.hit_points.current == 20
    assert not ally.has_condition(ConditionType.POISONED)
    assert ally.has_condition(ConditionType.BLINDED)  # not listed
    assert _payloads(collector, "healing_applied") == [
        {
            "character_id": str(ally.id),
            "amount": 20,
            "hp_before": 0,
            "hp_after": 20,
        }
    ]
    assert _payloads(collector, "spell_effect_applied")[-1] == {
        "character_id": str(ally.id),
        "spell_id": "resurrection",
        "kind": "revive",
    }
    removed = _payloads(collector, "condition_removed")
    assert removed == [
        {
            "character_id": str(ally.id),
            "condition_type": "poisoned",
            "reason": "removed",
        }
    ]
    types = _types(collector)
    assert types.index("healing_applied") < types.index("condition_removed")
    assert _payloads(collector, "slot_spent")[0]["level"] == 7


def test_true_resurrection_revives_at_full_hp(ruleset):
    ally = _wounded_ally(hp_current=30, hp_max=30)
    seed = _party_seed_first(2)
    engine, combat, collector, game, cleric, _ = _restoration_setup(
        ruleset, seed, ("true_resurrection",), 17, [ally]
    )
    _dead_after_start(game, combat, collector, ally)
    ally.add_condition(ActiveCondition(type=ConditionType.POISONED))
    collector.drain()

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="true_resurrection",
            slot_level=9,
            target_id=ally.id,
        ),
        collector,
    )

    assert result.valid
    assert not ally.is_dead()
    assert ally.hit_points.current == 30
    assert not ally.has_condition(ConditionType.POISONED)
    assert _payloads(collector, "healing_applied")[0]["amount"] == 30
    assert _payloads(collector, "spell_effect_applied")[-1] == {
        "character_id": str(ally.id),
        "spell_id": "true_resurrection",
        "kind": "revive",
    }
    assert _payloads(collector, "slot_spent")[0]["level"] == 9


def test_raise_dead_revives_with_1_hp_and_clears_poisoned(ruleset):
    ally = _wounded_ally(hp_current=20, hp_max=20)
    seed = _party_seed_first(2)
    engine, combat, collector, game, cleric, _ = _restoration_setup(
        ruleset, seed, ("raise_dead",), 9, [ally]
    )
    _dead_after_start(game, combat, collector, ally)
    ally.add_condition(ActiveCondition(type=ConditionType.POISONED))
    ally.add_condition(ActiveCondition(type=ConditionType.FRIGHTENED))
    collector.drain()

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="raise_dead",
            slot_level=5,
            target_id=ally.id,
        ),
        collector,
    )

    assert result.valid
    assert not ally.is_dead()
    assert ally.hit_points.current == 1
    assert not ally.has_condition(ConditionType.POISONED)
    assert ally.has_condition(ConditionType.FRIGHTENED)
    assert _payloads(collector, "healing_applied") == [
        {
            "character_id": str(ally.id),
            "amount": 1,
            "hp_before": 0,
            "hp_after": 1,
        }
    ]
    assert _payloads(collector, "spell_effect_applied")[-1]["kind"] == "revive"
    removed = _payloads(collector, "condition_removed")
    assert [payload["condition_type"] for payload in removed] == ["poisoned"]
    assert _payloads(collector, "slot_spent")[0]["level"] == 5


def test_revived_character_takes_turns_again(ruleset):
    ally = _wounded_ally(hp_current=20, hp_max=20)
    slow_enemy = Character(
        id=CharacterId.generate(),
        name="Slug",
        character_type=CharacterType.MONSTER,
        character_class=None,
        level=1,
        ability_scores=AbilityScores(
            strength=8,
            dexterity=6,
            constitution=8,
            intelligence=6,
            wisdom=6,
            charisma=6,
        ),
        armor_class=8,
        speed_ft=10,
        hit_points=HitPoints(current=5, maximum=5),
    )
    seed = _party_seed_first(3)
    engine, combat, collector, game, cleric, _ = _restoration_setup(
        ruleset, seed, ("revivify",), 5, [ally], enemies=(slow_enemy,)
    )
    _dead_after_start(game, combat, collector, ally)
    assert ally.id in engine._dead_ids(game, combat)

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="revivify",
            slot_level=3,
            target_id=ally.id,
        ),
        collector,
    )
    assert result.valid
    assert ally.id not in engine._dead_ids(game, combat)

    engine.advance_turn(game, combat, collector)

    assert combat.active_actor() == ally.id
    assert combat.economy.action_taken is False
    assert not ally.is_dead()


# -- restoration-life-effects Task 5: temporary HP and max-HP bonus ---------------


def _seed_wizard_with_2d4(total: int) -> int:
    """A seed seating the wizard first whose next 2d4 roll totals ``total``."""
    for seed in range(1_000_000):
        roller = DiceRoller(seed=seed)
        w, g = (roller.roll_d20().natural for _ in range(2))
        if w + 1 > g + 2 and roller.roll(2, 4).total == total:
            return seed
    raise AssertionError("no seed seats the wizard then rolls the 2d4")


def _false_life_setup(ruleset, seed: int, wizard_level: int = 1):
    wizard = _wizard()
    wizard.level = wizard_level
    wizard.prepare_spells(cantrips=("fire_bolt",), prepared=("false_life",))
    goblin = _goblin()
    game = _game(wizard, goblin)
    dice = _SpyDice(seed=seed)
    engine = CombatEngine(dice, ruleset=ruleset)
    collector = EventCollector(game_id=game.game_id)
    combat = engine.start(
        game, (*game.party_ids, *game.enemy_ids), collector
    )
    assert combat.active_actor() == wizard.id
    return engine, combat, collector, game, wizard, dice


def test_false_life_grants_seeded_temporary_hp(ruleset):
    seed = _seed_wizard_with_2d4(6)
    engine, combat, collector, game, wizard, dice = _false_life_setup(
        ruleset, seed
    )
    rolls_before = dice.rolls

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=wizard.id, spell_id="false_life", slot_level=1
        ),
        collector,
    )

    assert result.valid
    assert wizard.hit_points.temporary == 6 + 4  # 2d4 (6) + 4
    assert wizard.hit_points.current == 10
    assert wizard.hit_points.maximum == 10
    assert dice.rolls == rolls_before + 1  # one 2d4 roll
    assert _payloads(collector, "spell_effect_applied")[-1] == {
        "character_id": str(wizard.id),
        "spell_id": "false_life",
        "kind": "temp_hp",
    }
    assert _payloads(collector, "slot_spent")[0]["level"] == 1
    assert wizard.spell_slots_used[0] == 1
    assert combat.economy.action_taken is True


def test_false_life_upcast_adds_five_per_slot(ruleset):
    seed = _seed_wizard_with_2d4(5)
    engine, combat, collector, game, wizard, _ = _false_life_setup(
        ruleset, seed, wizard_level=3
    )

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=wizard.id, spell_id="false_life", slot_level=2
        ),
        collector,
    )

    assert result.valid
    assert wizard.hit_points.temporary == 5 + 4 + 5 * (2 - 1)
    assert _payloads(collector, "slot_spent")[0]["level"] == 2


def test_aid_increases_max_and_current_hp_for_up_to_three_allies(ruleset):
    allies = [
        _wounded_ally(hp_current=4, hp_max=20, name="Ally 1"),
        _wounded_ally(hp_current=20, hp_max=20, name="Ally 2"),
        _wounded_ally(hp_current=1, hp_max=5, name="Ally 3"),
    ]
    seed = _party_seed_first(4)
    engine, combat, collector, game, cleric, dice = _restoration_setup(
        ruleset, seed, ("aid",), 3, allies
    )
    order = tuple(ally.id for ally in allies)
    rolls_before = dice.rolls

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="aid",
            slot_level=2,
            target_ids=order,
        ),
        collector,
    )

    assert result.valid
    assert [(a.hit_points.current, a.hit_points.maximum) for a in allies] == [
        (9, 25),
        (25, 25),
        (6, 10),
    ]
    assert dice.rolls == rolls_before
    for ally in allies:
        assert combat.hp_bonuses[ally.id] == ActiveHitPointBonus(
            spell_id="aid",
            caster_id=cleric.id,
            bonus=5,
            rounds_remaining=4800,
        )
    markers = _payloads(collector, "spell_effect_applied")
    assert [(p["character_id"], p["kind"]) for p in markers] == [
        (str(ally.id), "hp_bonus") for ally in allies
    ]
    assert _payloads(collector, "slot_spent")[0]["level"] == 2


def test_aid_upcast_adds_five_per_slot(ruleset):
    allies = [
        _wounded_ally(hp_current=10, hp_max=20, name="Ally 1"),
        _wounded_ally(hp_current=20, hp_max=20, name="Ally 2"),
    ]
    seed = _party_seed_first(3)
    engine, combat, collector, game, cleric, _ = _restoration_setup(
        ruleset, seed, ("aid",), 5, allies
    )
    order = tuple(ally.id for ally in allies)

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="aid",
            slot_level=3,
            target_ids=order,
        ),
        collector,
    )

    assert result.valid
    # +5 base +5 (slot 3 - spell level 2) = +10 to max and current.
    assert [(a.hit_points.current, a.hit_points.maximum) for a in allies] == [
        (20, 30),
        (30, 30),
    ]
    assert combat.hp_bonuses[allies[0].id].bonus == 10
    assert combat.hp_bonuses[allies[1].id].bonus == 10
    assert _payloads(collector, "slot_spent")[0]["level"] == 3


def test_aid_rejects_more_than_three_targets(ruleset):
    allies = [
        _wounded_ally(hp_current=10, hp_max=20, name=f"Ally {index}")
        for index in range(1, 5)
    ]
    seed = _party_seed_first(5)
    engine, combat, collector, game, cleric, _ = _restoration_setup(
        ruleset, seed, ("aid",), 3, allies
    )

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="aid",
            slot_level=2,
            target_ids=tuple(ally.id for ally in allies),
        ),
        collector,
    )

    assert not result.valid
    assert result.error_code == "invalid_action"
    assert "at most 3 targets" in result.reason
    assert cleric.spell_slots_used == (0,) * 9
    assert combat.economy.action_taken is False
    assert combat.hp_bonuses == {}
    assert all(ally.hit_points.maximum == 20 for ally in allies)
    assert _payloads(collector, "spell_cast") == []
    assert _types(collector)[-1] == "action_rejected"


def test_aid_recast_replaces_not_stacks(ruleset):
    ally = _wounded_ally(hp_current=20, hp_max=20)
    slow_enemy = Character(
        id=CharacterId.generate(),
        name="Slug",
        character_type=CharacterType.MONSTER,
        character_class=None,
        level=1,
        ability_scores=AbilityScores(
            strength=8,
            dexterity=6,
            constitution=8,
            intelligence=6,
            wisdom=6,
            charisma=6,
        ),
        armor_class=8,
        speed_ft=10,
        hit_points=HitPoints(current=5, maximum=5),
    )
    seed = _party_seed_first(3)
    engine, combat, collector, game, cleric, _ = _restoration_setup(
        ruleset, seed, ("aid",), 5, [ally], enemies=(slow_enemy,)
    )

    first = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="aid",
            slot_level=2,
            target_ids=(ally.id,),
        ),
        collector,
    )
    assert first.valid
    assert (ally.hit_points.current, ally.hit_points.maximum) == (25, 25)

    for _ in range(10):
        engine.advance_turn(game, combat, collector)
        if combat.active_actor() == cleric.id:
            break
    assert combat.active_actor() == cleric.id

    second = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="aid",
            slot_level=3,
            target_ids=(ally.id,),
        ),
        collector,
    )

    assert second.valid
    # Old +5 removed before the new +10: 20 + 10, not 20 + 5 + 10.
    assert (ally.hit_points.current, ally.hit_points.maximum) == (30, 30)
    assert len(combat.hp_bonuses) == 1
    assert combat.hp_bonuses[ally.id].bonus == 10
    assert combat.hp_bonuses[ally.id].rounds_remaining == 4800


def test_aid_stands_up_a_dying_ally(ruleset):
    ally = _wounded_ally(hp_current=20, hp_max=20)
    seed = _party_seed_first(2)
    engine, combat, collector, game, cleric, _ = _restoration_setup(
        ruleset, seed, ("aid",), 3, [ally]
    )
    _dying_after_start(ally, combat)
    collector.drain()

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="aid",
            slot_level=2,
            target_ids=(ally.id,),
        ),
        collector,
    )

    assert result.valid
    assert (ally.hit_points.current, ally.hit_points.maximum) == (5, 25)
    assert ally.id not in combat.dying
    assert not ally.has_condition(ConditionType.UNCONSCIOUS)
    assert _payloads(collector, "condition_removed") == [
        {
            "character_id": str(ally.id),
            "condition_type": "unconscious",
            "reason": "removed",
        }
    ]


def test_aid_wakes_a_stabilized_zero_hp_ally(ruleset):
    ally = _wounded_ally(hp_current=20, hp_max=20)
    seed = _party_seed_first(2)
    engine, combat, collector, game, cleric, _ = _restoration_setup(
        ruleset, seed, ("aid",), 3, [ally]
    )
    _dying_after_start(ally, combat)
    del combat.dying[ally.id]  # stabilized: 0 hp, unconscious, no tracker
    collector.drain()

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="aid",
            slot_level=2,
            target_ids=(ally.id,),
        ),
        collector,
    )

    assert result.valid
    assert (ally.hit_points.current, ally.hit_points.maximum) == (5, 25)
    assert not ally.has_condition(ConditionType.UNCONSCIOUS)
    assert _payloads(collector, "condition_removed") == [
        {
            "character_id": str(ally.id),
            "condition_type": "unconscious",
            "reason": "removed",
        }
    ]


# --- mobility and teleport Task 1: fly, levitate, spider_climb -------------------


def _mobility_wizard(level: int = 7) -> Character:
    wizard = Character(
        id=CharacterId.generate(),
        name="Wex",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.WIZARD,
        level=level,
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
        hit_points=HitPoints(current=10 * level, maximum=10 * level),
    )
    wizard.prepare_spells(
        cantrips=("fire_bolt",),
        prepared=("fly", "spider_climb", "levitate"),
    )
    return wizard


def _mobility_scene(
    ruleset,
    seed: int,
    *party,
    enemy: Character | None = None,
    board: Board | None = None,
    spawns: Spawns | None = None,
):
    goblin = enemy if enemy is not None else _goblin()
    game = _game(*party, goblin)
    engine = CombatEngine(DiceRoller(seed=seed), ruleset=ruleset)
    collector = EventCollector(game_id=game.game_id)
    combat = engine.start(
        game,
        (*game.party_ids, *game.enemy_ids),
        collector,
        board=board,
        spawns=spawns,
    )
    _seat_first(combat, party[0])
    collector.drain()
    return engine, combat, collector, game, goblin


def test_fly_grants_sixty_foot_fly_speed_and_upcasts_plus_twenty(ruleset):
    wizard = _mobility_wizard(level=7)
    ally = _buff_ally()
    engine, combat, collector, game, goblin = _mobility_scene(
        ruleset, 1, wizard, ally
    )
    rejected = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=wizard.id,
            spell_id="fly",
            slot_level=3,
            target_id=goblin.id,
        ),
        collector,
    )
    assert (rejected.valid, rejected.error_code) == (False, "invalid_target")

    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="fly",
        slot_level=3,
        target_id=ally.id,
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid, result.reason
    effect = active_effects(combat, ally.id)[0]
    assert effect.kind == "fly" and effect.value == 60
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
    result = engine.resolve(game, combat, upcast, collector)
    assert result.valid, result.reason
    assert active_effects(combat, ally.id)[0].value == 80
    assert effective_speed_ft(combat, ally) == 80
    while combat.active_actor() != ally.id:
        engine.advance_turn(game, combat, collector)
    assert combat.economy.movement_budget_ft == 80


def test_levitate_failed_con_save_suspends_target_and_stops_movement(ruleset):
    wizard = _mobility_wizard(level=7)
    seed = _seed_after(2, [5])
    board = Board(width=10, height=10)
    spawns = Spawns(party=(Square(0, 0),), enemies=(Square(1, 0),))
    engine, combat, collector, game, goblin = _mobility_scene(
        ruleset, seed, wizard, board=board, spawns=spawns
    )
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="levitate",
        slot_level=2,
        target_id=goblin.id,
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid, result.reason
    saves = _payloads(collector, "spell_save_resolved")
    assert saves[-1]["spell_id"] == "levitate"
    assert saves[-1]["success"] is False

    effect = active_effects(combat, goblin.id)[0]
    assert effect.kind == "levitate"
    assert effect.modifiers == EFFECT_KINDS["levitate"]
    assert effect.modifiers.speed_zero is True
    assert effect.concentration is True and effect.caster_id == wizard.id
    assert wizard.concentrating_on == "levitate"
    assert "levitate" in movement_modes(combat, goblin.id)
    assert effective_speed_ft(combat, goblin) == 0

    while combat.active_actor() != goblin.id:
        engine.advance_turn(game, combat, collector)
    assert combat.economy.movement_budget_ft == 0
    move = engine.resolve(
        game,
        combat,
        MoveProposal(actor_id=goblin.id, square=Square(2, 0)),
        collector,
    )
    assert (move.valid, move.error_code) == (False, "action_unavailable")
    assert "movement" in move.reason
    assert combat.positions[goblin.id] == Square(1, 0)
    assert combat.economy.movement_used_ft == 0

    assert engine.apply_condition(
        game,
        combat,
        collector,
        wizard.id,
        ActiveCondition(type=ConditionType.STUNNED),
    ).valid
    assert wizard.concentrating_on is None
    assert active_effects(combat, goblin.id) == []
    assert effective_speed_ft(combat, goblin) == goblin.speed_ft
    assert "walk" in movement_modes(combat, goblin.id)

    # A condition speed-zero leaves no movement mode at all.
    goblin.add_condition(ActiveCondition(type=ConditionType.RESTRAINED))
    blocked = engine.resolve(
        game,
        combat,
        MoveProposal(actor_id=goblin.id, square=Square(2, 0)),
        collector,
    )
    assert (blocked.valid, blocked.error_code) == (False, "action_unavailable")
    assert "has no movement mode" in blocked.reason


def test_spider_climb_grants_climb_mode_and_concentration_break_ends_it(ruleset):
    wizard = _mobility_wizard(level=7)
    ally = _buff_ally()
    engine, combat, collector, game, _goblin = _mobility_scene(
        ruleset, 1, wizard, ally
    )
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="spider_climb",
        slot_level=2,
        target_id=ally.id,
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid, result.reason
    effect = active_effects(combat, ally.id)[0]
    assert effect.kind == "spider_climb" and effect.value == 0
    assert effect.concentration is True and effect.rounds_remaining is None
    assert wizard.concentrating_on == "spider_climb"
    assert movement_modes(combat, ally.id) == frozenset({"walk", "climb"})
    assert effective_speed_ft(combat, ally) == ally.speed_ft
    while combat.active_actor() != ally.id:
        engine.advance_turn(game, combat, collector)
    assert combat.economy.movement_budget_ft == ally.speed_ft == 30

    assert engine.apply_condition(
        game,
        combat,
        collector,
        wizard.id,
        ActiveCondition(type=ConditionType.STUNNED),
    ).valid
    assert wizard.concentrating_on is None
    assert active_effects(combat, ally.id) == []
    assert movement_modes(combat, ally.id) == frozenset({"walk"})
    assert effective_speed_ft(combat, ally) == ally.speed_ft


# --- mobility and teleport Task 2: misty_step, dimension_door --------------------


def _teleport_wizard(level: int = 7) -> Character:
    wizard = Character(
        id=CharacterId.generate(),
        name="Wex",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.WIZARD,
        level=level,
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
        hit_points=HitPoints(current=10 * level, maximum=10 * level),
    )
    wizard.prepare_spells(
        cantrips=("fire_bolt",),
        prepared=("misty_step", "dimension_door"),
    )
    return wizard


def test_misty_step_teleports_thirty_feet_without_opportunity_attacks(ruleset):
    wizard = _teleport_wizard(level=7)
    board = Board(width=12, height=5)
    spawns = Spawns(party=(Square(0, 0),), enemies=(Square(1, 0),))
    engine, combat, collector, game, goblin = _mobility_scene(
        ruleset, 1, wizard, board=board, spawns=spawns
    )
    assert combat.economy.movement_budget_ft == 30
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
    # Bonus action spent, action kept, movement untouched; no opportunity
    # attack even though the caster started adjacent to the enemy.
    assert combat.economy.bonus_action_taken is True
    assert combat.economy.action_taken is False
    assert combat.economy.movement_used_ft == 0
    assert combat.economy.movement_budget_ft == 30
    assert combat.pending_reactions == []
    assert wizard.spell_slots_used[1] == 1
    assert _payloads(collector, "teleported") == [
        {
            "character_id": str(wizard.id),
            "spell_id": "misty_step",
            "from_square": {"x": 0, "y": 0},
            "to_square": {"x": 6, "y": 0},
        }
    ]


def test_misty_step_rejects_wall_occupied_out_of_range_and_unseen_destinations(
    ruleset,
):
    wizard = _teleport_wizard(level=7)
    board = Board(
        width=10,
        height=4,
        walls=frozenset(
            {Square(3, 0), Square(3, 1), Square(3, 2), Square(3, 3)}
        ),
    )
    spawns = Spawns(party=(Square(0, 1),), enemies=(Square(1, 1),))
    engine, combat, collector, game, goblin = _mobility_scene(
        ruleset, 1, wizard, board=board, spawns=spawns
    )
    cases = (
        (None, "teleport needs a destination", "invalid_action"),
        (
            Square(10, 0),
            "destination is outside the battle map",
            "invalid_action",
        ),
        (Square(3, 2), "destination is a wall", "invalid_action"),
        (Square(1, 1), "destination is occupied", "invalid_target"),
        (
            Square(0, 1),
            "destination is your current square",
            "invalid_action",
        ),
        (Square(9, 1), "destination is out of range", "invalid_target"),
        (
            Square(4, 1),
            "no line of sight to destination",
            "invalid_target",
        ),
    )
    for destination, reason, error_code in cases:
        result = engine.resolve(
            game,
            combat,
            SpellCastProposal(
                actor_id=wizard.id,
                spell_id="misty_step",
                slot_level=2,
                destination=destination,
            ),
            collector,
        )
        assert (result.valid, result.error_code) == (False, error_code), destination
        assert result.reason == reason, destination
        assert wizard.spell_slots_used == (0, 0, 0, 0, 0, 0, 0, 0, 0)
        assert combat.economy.bonus_action_taken is False
        assert combat.positions[wizard.id] == Square(0, 1)
    assert _payloads(collector, "teleported") == []

    # A teleport needs a battle map before any destination rule is consulted.
    no_board = _mobility_scene(ruleset, 1, wizard)
    result = no_board[0].resolve(
        no_board[3],
        no_board[1],
        SpellCastProposal(
            actor_id=wizard.id,
            spell_id="misty_step",
            slot_level=2,
            destination=Square(1, 0),
        ),
        no_board[2],
    )
    assert (result.valid, result.error_code) == (False, "invalid_action")
    assert "battle map" in result.reason


def test_dimension_door_carries_one_willing_ally_to_a_landing_square(ruleset):
    wizard = _teleport_wizard(level=7)
    ally = _buff_ally()
    board = Board(
        width=16,
        height=10,
        walls=frozenset(Square(4, y) for y in range(10)),
    )
    spawns = Spawns(
        party=(Square(0, 0), Square(1, 1)),
        enemies=(Square(0, 1),),
    )
    engine, combat, collector, game, goblin = _mobility_scene(
        ruleset, 1, wizard, ally, board=board, spawns=spawns
    )
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="dimension_door",
        slot_level=4,
        target_id=ally.id,
        destination=Square(10, 5),
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid, result.reason
    assert combat.positions[wizard.id] == Square(10, 5)
    # First unoccupied square within 5 ft of the destination in Square order.
    assert combat.positions[ally.id] == Square(9, 4)
    assert combat.positions[goblin.id] == Square(0, 1)
    assert combat.economy.action_taken is True
    assert combat.economy.bonus_action_taken is False
    assert combat.economy.movement_used_ft == 0
    assert combat.economy.movement_budget_ft == 30
    assert combat.pending_reactions == []
    assert wizard.spell_slots_used[3] == 1
    assert _payloads(collector, "teleported") == [
        {
            "character_id": str(wizard.id),
            "spell_id": "dimension_door",
            "from_square": {"x": 0, "y": 0},
            "to_square": {"x": 10, "y": 5},
        },
        {
            "character_id": str(ally.id),
            "spell_id": "dimension_door",
            "from_square": {"x": 1, "y": 1},
            "to_square": {"x": 9, "y": 4},
        },
    ]

    # Rejections: an enemy and an ally beyond 5 ft spend neither slot nor action.
    reject_wizard = _teleport_wizard(level=7)
    reject_ally = _buff_ally()
    reject_enemy = _goblin()
    reject_board = Board(width=12, height=8)
    reject_spawns = Spawns(
        party=(Square(0, 0), Square(2, 0)), enemies=(Square(1, 0),)
    )
    r_engine, r_combat, r_collector, r_game, _ = _mobility_scene(
        ruleset,
        1,
        reject_wizard,
        reject_ally,
        enemy=reject_enemy,
        board=reject_board,
        spawns=reject_spawns,
    )
    for target_id, reason in (
        (reject_enemy.id, "cannot carry a member of the other side"),
        (reject_ally.id, "the carried creature is out of reach"),
    ):
        rejected = r_engine.resolve(
            r_game,
            r_combat,
            SpellCastProposal(
                actor_id=reject_wizard.id,
                spell_id="dimension_door",
                slot_level=4,
                target_id=target_id,
                destination=Square(8, 4),
            ),
            r_collector,
        )
        assert (rejected.valid, rejected.error_code) == (
            False,
            "invalid_target",
        ), target_id
        assert rejected.reason == reason, target_id
        assert reject_wizard.spell_slots_used == (0, 0, 0, 0, 0, 0, 0, 0, 0)
        assert r_combat.economy.action_taken is False
        assert r_combat.positions[reject_wizard.id] == Square(0, 0)
    assert _payloads(r_collector, "teleported") == []

    # The carried ally is optional: the caster may teleport alone.
    alone = r_engine.resolve(
        r_game,
        r_combat,
        SpellCastProposal(
            actor_id=reject_wizard.id,
            spell_id="dimension_door",
            slot_level=4,
            destination=Square(8, 4),
        ),
        r_collector,
    )
    assert alone.valid, alone.reason
    assert r_combat.positions[reject_wizard.id] == Square(8, 4)
    assert r_combat.positions[reject_ally.id] == Square(2, 0)
    assert reject_wizard.spell_slots_used[3] == 1
    assert len(_payloads(r_collector, "teleported")) == 1

    # A carried ally needs a landing square within 5 ft of the destination.
    boxed_wizard = _teleport_wizard(level=7)
    boxed_ally = _buff_ally()
    boxed_enemy = _goblin()
    boxed_board = Board(
        width=5,
        height=5,
        walls=frozenset(
            {
                Square(1, 1),
                Square(1, 2),
                Square(1, 3),
                Square(2, 1),
                Square(2, 3),
                Square(3, 1),
                Square(3, 2),
                Square(3, 3),
            }
        ),
    )
    boxed_spawns = Spawns(
        party=(Square(0, 0), Square(1, 0)), enemies=(Square(4, 4),)
    )
    b_engine, b_combat, b_collector, b_game, _ = _mobility_scene(
        ruleset,
        1,
        boxed_wizard,
        boxed_ally,
        enemy=boxed_enemy,
        board=boxed_board,
        spawns=boxed_spawns,
    )
    boxed = b_engine.resolve(
        b_game,
        b_combat,
        SpellCastProposal(
            actor_id=boxed_wizard.id,
            spell_id="dimension_door",
            slot_level=4,
            target_id=boxed_ally.id,
            destination=Square(2, 2),
        ),
        b_collector,
    )
    assert (boxed.valid, boxed.error_code) == (False, "invalid_target")
    assert boxed.reason == "no room for the carried creature"
    assert boxed_wizard.spell_slots_used == (0, 0, 0, 0, 0, 0, 0, 0, 0)
    assert b_combat.economy.action_taken is False


# --- mobility and teleport Task 3: blink and the Ethereal state ------------------


def _blink_wizard(level: int = 5) -> Character:
    wizard = Character(
        id=CharacterId.generate(),
        name="Wex",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.WIZARD,
        level=level,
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
        hit_points=HitPoints(current=10 * level, maximum=10 * level),
    )
    wizard.prepare_spells(
        cantrips=("fire_bolt",),
        prepared=("blink", "fly", "fireball"),
    )
    return wizard


def _blink_cleric(level: int = 5) -> Character:
    cleric = Character(
        id=CharacterId.generate(),
        name="Cael",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.CLERIC,
        level=level,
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
        hit_points=HitPoints(current=10 * level, maximum=10 * level),
    )
    cleric.prepare_spells(
        cantrips=("sacred_flame",), prepared=("bless", "cure_wounds")
    )
    return cleric


def test_blink_casts_as_self_buff_with_ten_round_duration(ruleset):
    wizard = _blink_wizard(level=5)
    board = Board(width=8, height=8)
    spawns = Spawns(party=(Square(0, 0),), enemies=(Square(5, 5),))
    engine, combat, collector, game, goblin = _mobility_scene(
        ruleset, 1, wizard, board=board, spawns=spawns
    )
    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=wizard.id,
            spell_id="blink",
            slot_level=3,
            target_id=wizard.id,
        ),
        collector,
    )
    assert result.valid, result.reason
    effect = active_effects(combat, wizard.id)[0]
    assert effect.kind == "blink"
    assert effect.modifiers == EFFECT_KINDS["blink"]
    assert effect.concentration is False
    assert effect.rounds_remaining == 10
    assert wizard.concentrating_on is None
    assert _payloads(collector, "spell_effect_applied")[-1] == {
        "character_id": str(wizard.id),
        "spell_id": "blink",
        "kind": "buff",
    }


def test_vanished_caster_and_target_guards(ruleset):
    wizard = _blink_wizard(level=5)
    ally = _buff_ally()
    board = Board(width=10, height=10)
    spawns = Spawns(
        party=(Square(0, 0), Square(0, 1)),
        enemies=(Square(5, 5),),
    )
    engine, combat, collector, game, goblin = _mobility_scene(
        ruleset, 1, wizard, ally, board=board, spawns=spawns
    )
    # A vanished caster cannot cast a targeted spell...
    combat.vanished[wizard.id] = combat.positions[wizard.id]
    targeted = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=wizard.id,
            spell_id="fire_bolt",
            slot_level=0,
            target_id=goblin.id,
        ),
        collector,
    )
    assert (targeted.valid, targeted.error_code) == (False, "invalid_action")
    assert "Ethereal Plane" in targeted.reason
    # ...nor an area spell.
    area = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=wizard.id,
            spell_id="fireball",
            slot_level=3,
            origin=Square(5, 5),
        ),
        collector,
    )
    assert (area.valid, area.error_code) == (False, "invalid_action")
    assert "Ethereal Plane" in area.reason
    assert _payloads(collector, "spell_cast") == []
    del combat.vanished[wizard.id]

    # A vanished enemy cannot be targeted by a spell attack.
    combat.vanished[goblin.id] = combat.positions[goblin.id]
    combat.economy = ActionEconomy(movement_budget_ft=wizard.speed_ft)
    targeted_enemy = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=wizard.id,
            spell_id="fire_bolt",
            slot_level=0,
            target_id=goblin.id,
        ),
        collector,
    )
    assert (targeted_enemy.valid, targeted_enemy.error_code) == (
        False,
        "invalid_target",
    )
    # An area spell excludes vanished creatures from the affected set.
    collector.drain()
    combat.economy = ActionEconomy(movement_budget_ft=wizard.speed_ft)
    area_ok = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=wizard.id,
            spell_id="fireball",
            slot_level=3,
            origin=Square(5, 5),
        ),
        collector,
    )
    assert area_ok.valid, area_ok.reason
    assert _payloads(collector, "spell_save_resolved") == []
    assert _payloads(collector, "damage_applied") == []
    assert _payloads(collector, "spell_cast")[-1]["target_ids"] == []


def test_vanished_ally_cannot_be_buffed_or_healed(ruleset):
    cleric = _blink_cleric(level=5)
    ally = _buff_ally()
    game = _game(cleric, ally, _goblin())
    engine = CombatEngine(DiceRoller(seed=1), ruleset=ruleset)
    collector = EventCollector(game_id=game.game_id)
    combat = engine.start(
        game, (*game.party_ids, *game.enemy_ids), collector
    )
    _seat_first(combat, cleric)
    collector.drain()
    combat.vanished[ally.id] = Square(0, 0)
    bless_result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="bless",
            slot_level=1,
            target_id=ally.id,
        ),
        collector,
    )
    assert (bless_result.valid, bless_result.error_code) == (
        False,
        "invalid_target",
    )
    heal_result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="cure_wounds",
            slot_level=1,
            target_id=ally.id,
        ),
        collector,
    )
    assert (heal_result.valid, heal_result.error_code) == (
        False,
        "invalid_target",
    )
    assert _payloads(collector, "spell_cast") == []
    assert cleric.spell_slots_used == (0, 0, 0, 0, 0, 0, 0, 0, 0)


# --- mobility and teleport Task 4: reverse gravity (aoe_save_buff) ---------------


def _reverse_gravity_wizard(level: int = 13) -> Character:
    wizard = Character(
        id=CharacterId.generate(),
        name="Wex",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.WIZARD,
        level=level,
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
        hit_points=HitPoints(current=10 * level, maximum=10 * level),
    )
    wizard.prepare_spells(
        cantrips=("fire_bolt",),
        prepared=("reverse_gravity",),
    )
    return wizard


def test_reverse_gravity_grounds_failed_dex_savers_in_the_cylinder(ruleset):
    wizard = _reverse_gravity_wizard(level=13)
    ally = _buff_ally()
    board = Board(width=6, height=6)
    spawns = Spawns(
        party=(Square(0, 0), Square(1, 1)),
        enemies=(Square(3, 1),),
    )
    # Initiative rolls for wizard, ally and goblin, then the two DEX saves in
    # _aoe_affected order (ally, goblin): ally rolls 20 (saves), goblin 1 (fails).
    seed = _seed_after(3, [20, 1])
    engine, combat, collector, game, goblin = _mobility_scene(
        ruleset, seed, wizard, ally, board=board, spawns=spawns
    )
    proposal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="reverse_gravity",
        slot_level=7,
        origin=Square(2, 1),
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid, result.reason
    assert wizard.spell_slots_used[6] == 1
    assert combat.economy.action_taken is True
    assert wizard.concentrating_on == "reverse_gravity"
    saves = _payloads(collector, "spell_save_resolved")
    assert [save["character_id"] for save in saves] == [
        str(ally.id),
        str(goblin.id),
    ]
    assert [save["success"] for save in saves] == [True, False]
    assert all(
        save["spell_id"] == "reverse_gravity" and save["ability"] == "dex"
        for save in saves
    )

    effect = active_effects(combat, goblin.id)[0]
    assert effect.kind == "reverse_gravity"
    assert effect.modifiers == EFFECT_KINDS["reverse_gravity"]
    assert effect.modifiers.speed_zero is True
    assert effect.concentration is True and effect.rounds_remaining is None
    assert effect.caster_id == wizard.id and effect.spell_id == "reverse_gravity"
    # The successful saver and the caster are unaffected; the caster is excluded.
    assert active_effects(combat, ally.id) == []
    assert active_effects(combat, wizard.id) == []
    assert _payloads(collector, "spell_effect_applied") == [
        {
            "character_id": str(goblin.id),
            "spell_id": "reverse_gravity",
            "kind": "buff",
        }
    ]
    assert effective_speed_ft(combat, goblin) == 0
    assert movement_modes(combat, goblin.id) == frozenset()
    assert effective_speed_ft(combat, ally) == ally.speed_ft
    assert movement_modes(combat, ally.id) == frozenset({"walk"})

    # The grounded goblin cannot move on its turn.
    while combat.active_actor() != goblin.id:
        engine.advance_turn(game, combat, collector)
    assert combat.economy.movement_budget_ft == 0
    blocked = engine.resolve(
        game,
        combat,
        MoveProposal(actor_id=goblin.id, square=Square(4, 1)),
        collector,
    )
    assert (blocked.valid, blocked.error_code) == (False, "action_unavailable")
    assert "movement" in blocked.reason
    assert combat.positions[goblin.id] == Square(3, 1)
    assert combat.economy.movement_used_ft == 0

    # The successful saver moves normally on its own turn.
    while combat.active_actor() != ally.id:
        engine.advance_turn(game, combat, collector)
    assert combat.economy.movement_budget_ft == ally.speed_ft
    moved = engine.resolve(
        game,
        combat,
        MoveProposal(actor_id=ally.id, square=Square(1, 2)),
        collector,
    )
    assert moved.valid, moved.reason
    assert combat.positions[ally.id] == Square(1, 2)


def test_reverse_gravity_concentration_break_restores_movement(ruleset):
    wizard = _reverse_gravity_wizard(level=13)
    ally = _buff_ally()
    board = Board(width=6, height=6)
    spawns = Spawns(
        party=(Square(0, 0), Square(1, 1)),
        enemies=(Square(3, 1),),
    )
    # Both affected creatures roll a natural 1 and fail the DEX save.
    seed = _seed_after(3, [1, 1])
    engine, combat, collector, game, goblin = _mobility_scene(
        ruleset, seed, wizard, ally, board=board, spawns=spawns
    )
    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=wizard.id,
            spell_id="reverse_gravity",
            slot_level=7,
            origin=Square(2, 1),
        ),
        collector,
    )
    assert result.valid, result.reason
    assert [
        save["success"] for save in _payloads(collector, "spell_save_resolved")
    ] == [False, False]
    for target in (ally, goblin):
        assert [
            effect.kind for effect in active_effects(combat, target.id)
        ] == ["reverse_gravity"]
        assert effective_speed_ft(combat, target) == 0

    assert engine.apply_condition(
        game,
        combat,
        collector,
        wizard.id,
        ActiveCondition(type=ConditionType.STUNNED),
    ).valid
    assert wizard.concentrating_on is None
    assert _payloads(collector, "concentration_broken")[-1]["reason"] == (
        "incapacitated"
    )
    for target in (ally, goblin):
        assert active_effects(combat, target.id) == []
        assert effective_speed_ft(combat, target) == target.speed_ft
        assert movement_modes(combat, target.id) == frozenset({"walk"})


# --- mobility and teleport Task 5: telekinesis (STR save, push, restrain) -------


def _telekinesis_wizard(level: int = 9) -> Character:
    """A wizard with one 5th-level slot: INT 16, level 9 -> DC 15."""
    wizard = Character(
        id=CharacterId.generate(),
        name="Wex",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.WIZARD,
        level=level,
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
        hit_points=HitPoints(current=10 * level, maximum=10 * level),
    )
    wizard.prepare_spells(
        cantrips=("fire_bolt",),
        prepared=("telekinesis",),
    )
    return wizard


def test_telekinesis_moves_and_restrains_failed_strength_saver(ruleset):
    wizard = _telekinesis_wizard(level=9)
    board = Board(width=12, height=4)
    spawns = Spawns(party=(Square(0, 1),), enemies=(Square(2, 1),))
    # Two initiative rolls (wizard, goblin), then a natural 1 on the STR save:
    # 1 - 1 = 0 < DC 15, so the save fails.
    seed = _seed_after(2, [1])
    engine, combat, collector, game, goblin = _mobility_scene(
        ruleset, seed, wizard, board=board, spawns=spawns
    )
    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=wizard.id,
            spell_id="telekinesis",
            slot_level=5,
            target_id=goblin.id,
        ),
        collector,
    )
    assert result.valid, result.reason
    assert wizard.spell_slots_used[4] == 1
    assert combat.economy.action_taken is True
    assert wizard.concentrating_on == "telekinesis"

    saves = _payloads(collector, "spell_save_resolved")
    assert len(saves) == 1
    assert saves[0]["character_id"] == str(goblin.id)
    assert saves[0]["spell_id"] == "telekinesis"
    assert saves[0]["ability"] == "str"
    assert saves[0]["total"] == 0 and saves[0]["dc"] == 15
    assert saves[0]["success"] is False

    # The failed saver is pushed 30 ft directly away from the caster along
    # the east ray: (2, 1) -> (8, 1), six 5-ft squares.
    assert combat.positions[goblin.id] == Square(8, 1)
    assert _payloads(collector, "moved") == [
        {
            "character_id": str(goblin.id),
            "to_square": {"x": 8, "y": 1},
            "feet": 30,
        }
    ]
    assert _payloads(collector, "condition_applied") == [
        {
            "character_id": str(goblin.id),
            "condition_type": "restrained",
            "source_id": str(wizard.id),
        }
    ]
    condition = find(goblin, ConditionType.RESTRAINED)
    assert condition is not None and condition.source_id == wizard.id

    effects = active_effects(combat, goblin.id)
    assert len(effects) == 1
    effect = effects[0]
    assert effect.spell_id == "telekinesis"
    assert effect.caster_id == wizard.id
    assert effect.target_id == goblin.id
    assert effect.kind == "telekinesis"
    assert effect.modifiers == EFFECT_KINDS["telekinesis"]
    assert effect.concentration is True
    assert effect.rounds_remaining is None
    assert _payloads(collector, "spell_effect_applied") == [
        {
            "character_id": str(goblin.id),
            "spell_id": "telekinesis",
            "kind": "telekinesis",
        }
    ]
    types = _types(collector)
    assert types.index("spell_save_resolved") < types.index("moved")
    assert types.index("moved") < types.index("condition_applied")
    assert types.index("condition_applied") < types.index("spell_effect_applied")
    assert types.index("spell_effect_applied") < types.index("concentration_started")

    # A successful save (natural 20: 20 - 1 = 19 >= DC 15) does nothing: no
    # push, no RESTRAINED, no effect. The slot and action are still spent.
    success_wizard = _telekinesis_wizard(level=9)
    success_seed = _seed_after(2, [20])
    engine2, combat2, collector2, game2, goblin2 = _mobility_scene(
        ruleset,
        success_seed,
        success_wizard,
        board=Board(width=12, height=4),
        spawns=Spawns(party=(Square(0, 1),), enemies=(Square(2, 1),)),
    )
    success = engine2.resolve(
        game2,
        combat2,
        SpellCastProposal(
            actor_id=success_wizard.id,
            spell_id="telekinesis",
            slot_level=5,
            target_id=goblin2.id,
        ),
        collector2,
    )
    assert success.valid, success.reason
    assert success_wizard.spell_slots_used[4] == 1
    assert combat2.economy.action_taken is True
    assert success_wizard.concentrating_on == "telekinesis"
    saves2 = _payloads(collector2, "spell_save_resolved")
    assert len(saves2) == 1 and saves2[0]["success"] is True
    assert saves2[0]["ability"] == "str"
    assert combat2.positions[goblin2.id] == Square(2, 1)
    assert _payloads(collector2, "moved") == []
    assert _payloads(collector2, "condition_applied") == []
    assert _payloads(collector2, "spell_effect_applied") == []
    assert not goblin2.has_condition(ConditionType.RESTRAINED)
    assert active_effects(combat2, goblin2.id) == []


def test_telekinesis_push_stops_at_walls_and_occupants(ruleset):
    # A wall five squares along the ray stops the 30-ft push on the last
    # open square: (2, 0) -> (4, 0), 10 ft.
    wizard = _telekinesis_wizard(level=9)
    board = Board(width=10, height=4, walls=frozenset({Square(5, 0)}))
    spawns = Spawns(party=(Square(0, 0),), enemies=(Square(2, 0),))
    seed = _seed_after(2, [1])
    engine, combat, collector, game, goblin = _mobility_scene(
        ruleset, seed, wizard, board=board, spawns=spawns
    )
    cast = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=wizard.id,
            spell_id="telekinesis",
            slot_level=5,
            target_id=goblin.id,
        ),
        collector,
    )
    assert cast.valid, cast.reason
    assert combat.positions[goblin.id] == Square(4, 0)
    assert _payloads(collector, "moved") == [
        {
            "character_id": str(goblin.id),
            "to_square": {"x": 4, "y": 0},
            "feet": 10,
        }
    ]

    # An occupant on the ray clips the push one square earlier: (2, 0) ->
    # (3, 0), 5 ft; the ally does not move.
    wizard2 = _telekinesis_wizard(level=9)
    ally = _buff_ally()
    board2 = Board(width=10, height=4)
    spawns2 = Spawns(
        party=(Square(0, 0), Square(4, 0)), enemies=(Square(2, 0),)
    )
    # Three initiative rolls (wizard, ally, goblin), then the failed save.
    seed2 = _seed_after(3, [1])
    engine2, combat2, collector2, game2, goblin2 = _mobility_scene(
        ruleset, seed2, wizard2, ally, board=board2, spawns=spawns2
    )
    cast2 = engine2.resolve(
        game2,
        combat2,
        SpellCastProposal(
            actor_id=wizard2.id,
            spell_id="telekinesis",
            slot_level=5,
            target_id=goblin2.id,
        ),
        collector2,
    )
    assert cast2.valid, cast2.reason
    assert combat2.positions[goblin2.id] == Square(3, 0)
    assert combat2.positions[ally.id] == Square(4, 0)
    assert _payloads(collector2, "moved") == [
        {
            "character_id": str(goblin2.id),
            "to_square": {"x": 3, "y": 0},
            "feet": 5,
        }
    ]


# --- mobility and teleport Task 6: utility outcomes -----------------------------


def _utility_wizard(
    level: int = 3,
    *,
    prepared: tuple[str, ...] = ("floating_disk", "knock", "rope_trick"),
    cantrips: tuple[str, ...] = ("fire_bolt",),
) -> Character:
    """A wizard prepared with the shipped utility mobility rows."""
    wizard = Character(
        id=CharacterId.generate(),
        name="Wex",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.WIZARD,
        level=level,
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
        hit_points=HitPoints(current=10 * level, maximum=10 * level),
    )
    wizard.prepare_spells(cantrips=cantrips, prepared=prepared)
    return wizard


def test_utility_mobility_spells_record_utility_without_targets(ruleset):
    cases = (
        ("floating_disk", 1),
        ("knock", 2),
        ("rope_trick", 2),
    )
    board = Board(width=8, height=8)
    spawns = Spawns(party=(Square(0, 0),), enemies=(Square(6, 6),))
    for spell_id, slot_level in cases:
        wizard = _utility_wizard(level=3)
        engine, combat, collector, game, _goblin = _mobility_scene(
            ruleset, 1, wizard, board=board, spawns=spawns
        )
        result = engine.resolve(
            game,
            combat,
            SpellCastProposal(
                actor_id=wizard.id, spell_id=spell_id, slot_level=slot_level
            ),
            collector,
        )
        assert result.valid, (spell_id, result.reason)
        assert combat.economy.action_taken is True
        assert wizard.spell_slots_used[slot_level - 1] == 1
        assert _payloads(collector, "spell_cast")[-1]["target_ids"] == []
        assert _payloads(collector, "spell_effect_applied") == [
            {
                "character_id": str(wizard.id),
                "spell_id": spell_id,
                "kind": "utility",
            }
        ]
        spent = _payloads(collector, "slot_spent")
        assert len(spent) == 1
        assert spent[0]["level"] == slot_level
        assert wizard.concentrating_on is None
        assert active_effects(combat, wizard.id) == []

    # floating_disk is a ritual row, but in combat the ritual flag is
    # data-only: the normal cast path spends its action and slot.
    assert ruleset.spell("floating_disk").ritual is True
    assert ruleset.spell("knock").ritual is False
    assert ruleset.spell("rope_trick").ritual is False


def test_utility_range_row_casts_without_board(ruleset):
    cases = (
        ("floating_disk", 1),
        ("knock", 2),
        ("rope_trick", 2),
    )
    for spell_id, slot_level in cases:
        wizard = _utility_wizard(level=3)
        engine, combat, collector, game, _goblin = _mobility_scene(
            ruleset, 1, wizard
        )
        assert combat.board is None
        result = engine.resolve(
            game,
            combat,
            SpellCastProposal(
                actor_id=wizard.id, spell_id=spell_id, slot_level=slot_level
            ),
            collector,
        )
        assert result.valid, (spell_id, result.reason)
        assert wizard.spell_slots_used[slot_level - 1] == 1
        assert _payloads(collector, "spell_effect_applied") == [
            {
                "character_id": str(wizard.id),
                "spell_id": spell_id,
                "kind": "utility",
            }
        ]


def test_existing_utility_targeted_cast_unchanged(ruleset):
    # An existing range>0 utility row keeps validating an explicitly named
    # target: the no-target early return applies only when target_id is None.
    wizard = _utility_wizard(
        level=1, prepared=("floating_disk",), cantrips=("fire_bolt", "message")
    )
    board = Board(width=40, height=4)
    spawns = Spawns(party=(Square(0, 0),), enemies=(Square(10, 0),))
    engine, combat, collector, game, goblin = _mobility_scene(
        ruleset, 1, wizard, board=board, spawns=spawns
    )
    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=wizard.id,
            spell_id="message",
            slot_level=0,
            target_id=goblin.id,
        ),
        collector,
    )
    assert result.valid, result.reason
    assert _payloads(collector, "spell_cast")[-1]["target_ids"] == [
        str(goblin.id)
    ]
    assert _payloads(collector, "spell_effect_applied") == [
        {
            "character_id": str(wizard.id),
            "spell_id": "message",
            "kind": "utility",
        }
    ]
    assert combat.economy.action_taken is True

    # An explicit out-of-range target (150 ft > message's 120 ft) is still
    # rejected before the slot/action is spent.
    wizard2 = _utility_wizard(
        level=1, prepared=("floating_disk",), cantrips=("fire_bolt", "message")
    )
    far_board = Board(width=40, height=4)
    far_spawns = Spawns(party=(Square(0, 0),), enemies=(Square(30, 0),))
    engine2, combat2, collector2, game2, goblin2 = _mobility_scene(
        ruleset, 1, wizard2, board=far_board, spawns=far_spawns
    )
    rejected = engine2.resolve(
        game2,
        combat2,
        SpellCastProposal(
            actor_id=wizard2.id,
            spell_id="message",
            slot_level=0,
            target_id=goblin2.id,
        ),
        collector2,
    )
    assert (rejected.valid, rejected.error_code) == (False, "invalid_target")
    assert "out of range" in rejected.reason
    assert _payloads(collector2, "spell_effect_applied") == []
    assert combat2.economy.action_taken is False
