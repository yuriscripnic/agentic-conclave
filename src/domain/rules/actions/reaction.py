"""Reaction trigger -> proposal builders (reaction-economy design §2.3).

A pure domain helper: it turns a pending reaction trigger into the proposal
the engine resolves. Opportunity attacks and readied weapon attacks are
supported here; reaction spells grow in the reaction-spell tasks.
"""

from __future__ import annotations

from domain.combat.state import (
    OpportunityAttackTrigger,
    ReactionSpellTrigger,
    ReactionTrigger,
    ReadiedActionTrigger,
)
from domain.common.ids import CharacterId
from domain.rules.actions.base import (
    OpportunityAttackProposal,
    ReactionSpellProposal,
    ReadiedAttackProposal,
)
from domain.rules.ruleset import Ruleset

ReactionProposal = (
    OpportunityAttackProposal | ReadiedAttackProposal | ReactionSpellProposal
)

#: Maximum falling creatures feather fall can affect (SRD 5.2: up to five).
_FEATHER_FALL_MAX_TARGETS = 5


def build_reaction_proposal(
    trigger: ReactionTrigger,
    ruleset: Ruleset | None = None,
) -> ReactionProposal:
    """Build the reaction proposal for ``trigger`` (§2.3).

    Reaction-spell triggers need ``ruleset`` for the spell's base level and
    slot level; opportunity attacks and readied weapon attacks need no data.
    """
    if isinstance(trigger, ReadiedActionTrigger):
        return ReadiedAttackProposal(
            actor_id=trigger.actor_id,
            target_id=trigger.target_id,
        )
    if isinstance(trigger, OpportunityAttackTrigger):
        return OpportunityAttackProposal(
            actor_id=trigger.enemy_id,
            target_id=trigger.mover_id,
            provoking_square=trigger.from_square,
        )
    if isinstance(trigger, ReactionSpellTrigger):
        if ruleset is None:
            raise ValueError("reaction spell triggers require a ruleset")
        spell = ruleset.spell(trigger.spell_id)
        target_id: CharacterId | None
        if trigger.spell_id == "shield":
            target_id = trigger.actor_id
            target_ids: tuple[CharacterId, ...] = ()
        elif trigger.spell_id == "counterspell":
            target_id = trigger.source_id
            target_ids = ()
        elif trigger.spell_id == "feather_fall":
            target_id = None
            target_ids = trigger.falling_ids[:_FEATHER_FALL_MAX_TARGETS]
        else:
            raise ValueError(
                f"unsupported reaction spell trigger: {trigger.spell_id!r}"
            )
        return ReactionSpellProposal(
            actor_id=trigger.actor_id,
            spell_id=trigger.spell_id,
            slot_level=spell.level,
            target_id=target_id,
            target_ids=target_ids,
            trigger_kind=trigger.spell_id,
            source_spell_id=trigger.source_spell_id,
        )
    raise ValueError(f"unsupported reaction trigger: {trigger!r}")
