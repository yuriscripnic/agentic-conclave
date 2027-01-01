"""Reaction-cast spell eligibility and range helpers (reaction-economy §3).

Pure domain helpers shared by the reaction windows (Task 4) and the
feather-fall trigger producer: whether a combatant can answer with a
reaction-cast spell, and whether a target is within a reaction spell's
range with line of sight.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from domain.rules.conditions import effects_for
from domain.rules.effects import effects_of_kind
from domain.rules.errors import RulesetError
from domain.rules.spells import slot_totals
from domain.space.geometry import distance_ft, line_of_sight

if TYPE_CHECKING:
    from domain.combat.state import Combat
    from domain.common.ids import CharacterId
    from domain.rules.ruleset import Ruleset
    from domain.world.game import Game


def reaction_spell_available(
    ruleset: Ruleset | None,
    game: Game,
    combat: Combat,
    actor_id: CharacterId,
    spell_id: str,
) -> bool:
    """True when ``actor_id`` can answer with the reaction spell ``spell_id``.

    Requires a loaded ruleset, an active (non-deferred) reaction-cast spell,
    the actor knowing it, an unspent reaction, the actor alive and able to
    act, a full caster with a slot at the spell's base level, and no shield
    effect already active on the actor (SRD shield is not re-offered).
    """
    if ruleset is None:
        return False
    actor = game.characters.get(actor_id)
    if actor is None or actor.is_defeated():
        return False
    if effects_for(actor).blocks_actions:
        return False
    if not combat.can_take_reaction(actor_id):
        return False
    if not actor.knows_spell(spell_id):
        return False
    if actor.character_class is None:
        return False
    if spell_id == "shield" and effects_of_kind(combat, actor_id, "shield"):
        return False
    try:
        spell = ruleset.spell(spell_id)
    except (RulesetError, KeyError):
        return False
    if spell.is_deferred or spell.casting_time != "reaction":
        return False
    try:
        class_data = ruleset.character_class(actor.character_class.value)
        if class_data.caster_type != "full" or not class_data.spellcasting_ability:
            return False
        if spell.level > 0:
            totals = slot_totals(class_data.caster_type, actor.level, ruleset)
            total = totals[spell.level - 1]
            if actor.available_slots(spell.level, total) <= 0:
                return False
    except (RulesetError, KeyError, IndexError):
        return False
    return True


def counterspell_available(
    ruleset: Ruleset | None,
    game: Game,
    combat: Combat,
    actor_id: CharacterId,
    caster_id: CharacterId,
) -> bool:
    """True when ``actor_id`` may counterspell ``caster_id``'s cast (§3.5).

    Requires the shared reaction-spell eligibility on the opposing side plus
    the counterspell row's range (60 ft) and line of sight when a board
    exists (without a board range cannot be measured, so it is allowed).
    """
    if ruleset is None:
        return False
    if actor_id not in game.characters or caster_id not in game.characters:
        return False
    if game.side_of(actor_id) == game.side_of(caster_id):
        return False
    if not reaction_spell_available(
        ruleset, game, combat, actor_id, "counterspell"
    ):
        return False
    try:
        range_ft = ruleset.spell("counterspell").range_ft
    except (RulesetError, KeyError):
        return False
    return within_spell_range(combat, actor_id, caster_id, range_ft)


def within_spell_range(
    combat: Combat,
    actor_id: CharacterId,
    target_id: CharacterId,
    range_ft: int,
) -> bool:
    """True when ``target_id`` is within ``range_ft`` and in line of sight.

    Without a board no range or sight can be measured, so the same
    deterministic fallback as the geometry checks applies: True.
    """
    if combat.board is None:
        return True
    actor_square = combat.positions.get(actor_id)
    target_square = combat.positions.get(target_id)
    if actor_square is None or target_square is None:
        return False
    if distance_ft(actor_square, target_square) > range_ft:
        return False
    return line_of_sight(combat.board, actor_square, target_square)
