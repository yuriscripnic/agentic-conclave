"""Reaction trigger -> proposal builders (reaction-economy design §2.3).

A pure domain helper: it turns a pending reaction trigger into the proposal
the engine resolves. Opportunity attacks and readied weapon attacks are
supported here; reaction spells grow in the reaction-spell tasks.
"""

from __future__ import annotations

from domain.combat.state import (
    OpportunityAttackTrigger,
    ReactionTrigger,
    ReadiedActionTrigger,
)
from domain.rules.actions.base import (
    OpportunityAttackProposal,
    ReadiedAttackProposal,
)
from domain.rules.ruleset import Ruleset

ReactionProposal = OpportunityAttackProposal | ReadiedAttackProposal


def build_reaction_proposal(
    trigger: ReactionTrigger,
    ruleset: Ruleset | None = None,
) -> ReactionProposal:
    """Build the reaction proposal for ``trigger`` (§2.3).

    ``ruleset`` is carried for reaction-spell triggers (added with reaction
    casting); opportunity attacks and readied weapon attacks need no data.
    """
    del ruleset  # unused until reaction spells join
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
    raise ValueError(f"unsupported reaction trigger: {trigger!r}")
