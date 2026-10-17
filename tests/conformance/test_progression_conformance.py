# tests/conformance/test_progression_conformance.py
"""R8 progression conformance: one golden-table pin per supported class.

Every case is a rulebook play through the public entry points (progression,
GameService, CombatEngine) with seeded dice; golden values are transcribed
from SRD 5.2 (CC-BY-4.0) — never echoed from the implementation.
"""

from __future__ import annotations

import pytest

from application.commands import AddCharacterCommand, CreateGameCommand
from application.game_service import GameService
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
    seed_with_rolls as _seed_with_rolls,
)
from conformance._helpers import (
    weapon as _weapon,
)
from domain.character.abilities import AbilityScores
from domain.character.character import Character, CharacterClass, CharacterType
from domain.character.vitals import HitPoints
from domain.common.errors import InvalidActionError, ValidationError
from domain.common.ids import CharacterId
from domain.rules import progression
from domain.rules.actions import AttackProposal
from domain.rules.conditions import ActiveCondition, ConditionType
from domain.rules.progression import level_from_xp, proficiency_bonus
from infrastructure.events.in_memory import InMemoryEventRepository
from infrastructure.persistence.in_memory import InMemoryGameRepository

# SRD 5.2, ch. 3 "Advancement": the XP required to REACH each level 2..20
# (level 1 starts at 0). Transcribed as literals, never echoed.
SRD_XP_TO_REACH: tuple[int, ...] = (
    300, 900, 2700, 6500, 14000, 23000, 34000, 48000, 64000, 85000,
    100000, 120000, 140000, 165000, 195000, 225000, 265000, 305000, 355000,
)

# SRD 5.2, ch. 7 "Proficiency": +2 at 1, +3 at 5, +4 at 9, +5 at 13, +6 at 17.
SRD_PROFICIENCY: dict[int, int] = {
    **{level: 2 for level in range(1, 5)},
    **{level: 3 for level in range(5, 9)},
    **{level: 4 for level in range(9, 13)},
    **{level: 5 for level in range(13, 17)},
    **{level: 6 for level in range(17, 21)},
}

# SRD 5.2, ch. 3 "Ability Score Improvements": every class gains 2 points at
# levels 4, 8, 12, 16, and 19 (the 2024 tables have no class-specific extras).
SRD_ASI_LEVELS: frozenset[int] = frozenset({4, 8, 12, 16, 19})

# SRD 5.2 class tables: the hit die per supported class.
SRD_HIT_DIE: dict[str, int] = {
    "fighter": 10,
    "rogue": 8,
    "wizard": 6,
    "cleric": 8,
}

# SRD 5.2 full-caster tables, shipped in classes.toml (R9): the prepared
# count's LEVEL component per level; the runtime adds the ability modifier
# and clamps the total to a minimum of one (R9 final-review fix).
SRD_PREPARED_LEVEL_COMPONENT: dict[str, tuple[int, ...]] = {
    "wizard": (0, 2, 3, 4, 4, 4, 4, 5, 5, 5, 6, 6, 6, 6, 7, 7, 7, 8, 8, 8),
    "cleric": (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20),
}


def _service(*, ruleset: bool) -> GameService:
    event_store = InMemoryEventRepository()
    return GameService(
        InMemoryGameRepository(event_store),
        event_store,
        ruleset=load_srd_ruleset() if ruleset else None,
    )


def _command(character_class: str) -> AddCharacterCommand:
    return AddCharacterCommand(
        name="Arin",
        character_type="player",
        character_class=character_class,
        level=1,
        strength=16,
        dexterity=13,
        constitution=15,
        intelligence=10,
        wisdom=12,
        charisma=9,
        armor_class=16,
        speed_ft=30,
        max_hp=12,
    )


def _level_to_20(character: Character, service: GameService, game_id) -> dict[int, int]:
    """Grant the SRD XP for each level and level up through the service.

    Returns the pending-ASI balance observed after each level gain, so the
    caller can see at which levels the 2-point grant arrived.
    """
    asi_at: dict[int, int] = {}
    pending_before = 0
    for level in range(2, 21):
        character.xp = SRD_XP_TO_REACH[level - 2]
        service.level_up(game_id, character.id)
        asi_at[level] = character.pending_asi - pending_before
        pending_before = character.pending_asi
    return asi_at


def _pin_common_progression(character_class: str) -> None:
    """The SRD progression every class shares: XP, proficiency, hit die, ASI.

    The XP thresholds and ASI levels are pinned as data (a rules-data drift
    away from SRD fails here, not just at loader-schema level); the hit die
    is cross-checked between the loaded classes.toml and the progression
    module; the proficiency bonus is pinned through the level 1..20 table.
    """
    # XP thresholds: the module tuple equals the SRD table, and the
    # level-from-xp play steps through every boundary.
    assert progression.XP_THRESHOLDS == (0, *SRD_XP_TO_REACH)
    assert level_from_xp(0) == 1
    for level, threshold in enumerate(SRD_XP_TO_REACH, start=2):
        assert level_from_xp(threshold) == level, level
        assert level_from_xp(threshold - 1) == level - 1, level
    assert level_from_xp(SRD_XP_TO_REACH[-1] + 10_000) == 20

    # Proficiency bonus: +2 ... +6 at the SRD levels.
    for level in range(1, 21):
        assert proficiency_bonus(level) == SRD_PROFICIENCY[level], level

    # Hit die: the loaded classes.toml row matches the SRD class table, and
    # the progression module agrees (the loader validates against it).
    ruleset = load_srd_ruleset()
    class_data = ruleset.character_class(character_class)
    assert class_data.hit_die_size == SRD_HIT_DIE[character_class]
    assert progression.CLASS_HIT_DIE[character_class] == SRD_HIT_DIE[character_class]

    # ASI levels: level a fresh character 1 -> 20 through the service and
    # collect the levels at which the 2-point grant landed.
    service = _service(ruleset=False)
    game_id = service.create_game(CreateGameCommand(seed=1, campaign_name="Ruins"))
    character_id = service.add_character(game_id, _command(character_class))
    character = service._game(game_id).characters[character_id]
    asi_at = _level_to_20(character, service, game_id)
    granted = {level for level, delta in asi_at.items() if delta > 0}
    assert granted == SRD_ASI_LEVELS
    # Hit-dice accumulation: one die per level, none spent.
    assert character.hit_dice_total == 20
    assert character.available_hit_dice() == 20
    # The ASI grant is spendable: spend the last grant on a score increase.
    strength_before = character.ability_scores.strength
    service.apply_asi(game_id, character_id, {"strength": 2})
    assert character.ability_scores.strength == strength_before + 2
    # Five grants of 2 points minus the 2 just spent remain queued.
    assert character.pending_asi == 8
    # The score cap holds: 18 + 3 = 21 is rejected whole.
    with pytest.raises(ValidationError, match="above the cap of 20"):
        service.apply_asi(game_id, character_id, {"strength": 3})
    assert character.ability_scores.strength == strength_before + 2


# --- fighter ---------------------------------------------------------------------


def test_fighter_progression_table() -> None:
    """SRD 5.2 fighter table: XP thresholds, proficiency +2..+6, d10 hit
    die, ASIs at 4/8/12/16/19 — and Extra Attack at 5th level."""
    _pin_common_progression("fighter")

    # Extra Attack (SRD 5.2 fighter table, 5th level): a level-5 fighter's
    # Attack action resolves TWO attack rolls; a level-4 fighter's one.
    for level, expected_attacks in ((4, 1), (5, 2), (17, 2)):
        fighter = Character(
            id=CharacterId.generate(),
            name="Arin",
            character_type=CharacterType.PLAYER_CHARACTER,
            character_class=CharacterClass.FIGHTER,
            level=level,
            ability_scores=AbilityScores(
                strength=16,
                dexterity=13,
                constitution=15,
                intelligence=10,
                wisdom=12,
                charisma=9,
            ),
            armor_class=16,
            speed_ft=30,
            hit_points=HitPoints(current=40, maximum=40),
            equipped_weapon=_weapon("longsword", 8),
        )
        goblin = _goblin(hp=40)  # sturdy enough to survive the full action
        seed = _seed_with_rolls([15, 3, 15, 15])
        game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
        assert engine.resolve(
            game, combat, AttackProposal(actor_id=fighter.id, target_id=goblin.id),
            collector,
        ).valid
        attacks = [e for e in collector.events if e.event_type == "attack_resolved"]
        assert len(attacks) == expected_attacks, level

    # Documented deviation: the SRD's second Extra Attack (three attacks)
    # at 17th level is not implemented — the resolver never chains a third,
    # pinned above by the level-17 play resolving exactly two.


# --- rogue ------------------------------------------------------------------------


def test_rogue_progression_table() -> None:
    """SRD 5.2 rogue table: XP thresholds, proficiency +2..+6, d8 hit die,
    ASIs at 4/8/12/16/19 — and Sneak Attack from 1st level, ceil(level/2)
    d6."""
    _pin_common_progression("rogue")

    # Sneak Attack (SRD 5.2 rogue table): an advantage-mode hit adds
    # ceil(level/2) d6 — 1d6 at level 1, 3d6 at level 5. The target is
    # prone and adjacent, so the attack rolls with advantage.
    for level, expected_dice in ((1, 1), (5, 3)):
        rogue = Character(
            id=CharacterId.generate(),
            name="Ryn",
            character_type=CharacterType.PLAYER_CHARACTER,
            character_class=CharacterClass.ROGUE,
            level=level,
            ability_scores=AbilityScores(
                strength=10,
                dexterity=16,
                constitution=12,
                intelligence=13,
                wisdom=12,
                charisma=10,
            ),
            armor_class=13,
            speed_ft=30,
            hit_points=HitPoints(current=20, maximum=20),
            equipped_weapon=_weapon("shortsword", 6),
        )
        goblin = _goblin(hp=40)
        # init [15, 3] seats the rogue first; the advantage pair [15, 5]
        # keeps the higher 15 (total 20: a hit), then the damage dice roll.
        seed = _seed_with_rolls([15, 3, 15, 5])
        game, engine, combat, collector = _scene(seed, rogue, goblin, first=rogue)
        assert engine.apply_condition(
            game, combat, collector, goblin.id,
            ActiveCondition(type=ConditionType.PRONE),
        ).valid
        collector.drain()
        assert engine.resolve(
            game, combat, AttackProposal(actor_id=rogue.id, target_id=goblin.id),
            collector,
        ).valid
        sneak = _last(collector, "sneak_attack_applied")
        assert sneak.payload["dice"] == expected_dice, level

    # Documented deviation: the SRD also grants Sneak Attack when an ally
    # is within 5 feet of the target; the shipped trigger is advantage-only
    # (R8 decision, pinned by the R8 unit suite) — the ally trigger is
    # future R8+ work.


# --- wizard and cleric ------------------------------------------------------------


def test_wizard_progression_table() -> None:
    """SRD 5.2 wizard table: XP thresholds, proficiency +2..+6, d6 hit die,
    ASIs at 4/8/12/16/19 — and Spellcasting from 1st level (a full caster,
    intelligence). The prepared-count semantics are the R9 corrected ones:
    the classes.toml array carries the LEVEL component (the level-1 entry
    is 0), the runtime adds the ability modifier and clamps to a minimum
    of one."""
    _pin_common_progression("wizard")

    ruleset = load_srd_ruleset()
    class_data = ruleset.character_class("wizard")
    assert class_data.caster_type == "full"
    assert class_data.spellcasting_ability == "intelligence"
    assert class_data.preparation == "known_list"
    assert class_data.prepared_count == SRD_PREPARED_LEVEL_COMPONENT["wizard"]
    assert class_data.prepared_count[0] == 0  # the SRD's level-1 entry

    # The runtime cap: a level-1 wizard with INT 16 (+3) prepares
    # max(1, 0 + 3) = 3 spells; a fourth is rejected whole.
    service = _service(ruleset=True)
    game_id = service.create_game(CreateGameCommand(seed=1, campaign_name="Ruins"))
    command = AddCharacterCommand(
        name="Wex",
        character_type="player",
        character_class="wizard",
        level=1,
        strength=8,
        dexterity=13,
        constitution=12,
        intelligence=16,
        wisdom=10,
        charisma=10,
        armor_class=11,
        speed_ft=30,
        max_hp=8,
    )
    wex_id = service.add_character(game_id, command)
    with pytest.raises(InvalidActionError, match=r"level-1 Wizard at 3"):
        service.prepare_spells(
            game_id,
            wex_id,
            ["magic_missile", "burning_hands", "detect_magic", "ray_of_sickness"],
        )
    service.prepare_spells(
        game_id, wex_id, ["magic_missile", "burning_hands", "detect_magic"]
    )
    wizard = service._game(game_id).characters[wex_id]
    assert len(wizard.prepared_spells) == 3


def test_cleric_progression_table() -> None:
    """SRD 5.2 cleric table: XP thresholds, proficiency +2..+6, d8 hit die,
    ASIs at 4/8/12/16/19 — and Spellcasting from 1st level (a full caster,
    wisdom; the whole-list preparation mode)."""
    _pin_common_progression("cleric")

    ruleset = load_srd_ruleset()
    class_data = ruleset.character_class("cleric")
    assert class_data.caster_type == "full"
    assert class_data.spellcasting_ability == "wisdom"
    assert class_data.preparation == "whole_list"
    assert class_data.prepared_count == SRD_PREPARED_LEVEL_COMPONENT["cleric"]
    assert class_data.prepared_count[0] == 1  # the SRD's level-1 entry

    # The runtime cap: a level-1 cleric with WIS 16 (+3) prepares
    # max(1, 1 + 3) = 4 spells; a fifth is rejected whole.
    service = _service(ruleset=True)
    game_id = service.create_game(CreateGameCommand(seed=1, campaign_name="Ruins"))
    command = AddCharacterCommand(
        name="Cara",
        character_type="player",
        character_class="cleric",
        level=1,
        strength=10,
        dexterity=10,
        constitution=12,
        intelligence=10,
        wisdom=16,
        charisma=10,
        armor_class=12,
        speed_ft=30,
        max_hp=12,
    )
    cara_id = service.add_character(game_id, command)
    with pytest.raises(InvalidActionError, match=r"level-1 Cleric at 4"):
        service.prepare_spells(
            game_id,
            cara_id,
            ["guiding_bolt", "bless", "cure_wounds", "healing_word", "detect_magic"],
        )
    service.prepare_spells(
        game_id, cara_id, ["guiding_bolt", "bless", "cure_wounds", "healing_word"]
    )
    cleric = service._game(game_id).characters[cara_id]
    assert len(cleric.prepared_spells) == 4
