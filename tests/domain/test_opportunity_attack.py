"""Task 1: the opportunity attack action type and proposal."""

from domain.common.ids import CharacterId
from domain.rules.actions.base import (
    ACTION_CATEGORY,
    ActionCategory,
    ActionType,
    AttackProposal,
    OpportunityAttackProposal,
)


def test_opportunity_attack_is_a_reaction_category_action() -> None:
    assert ActionType.OPPORTUNITY_ATTACK == "opportunity_attack"
    assert ACTION_CATEGORY[ActionType.OPPORTUNITY_ATTACK] is ActionCategory.REACTION


def test_opportunity_attack_proposal_carries_attack_fields() -> None:
    proposal = OpportunityAttackProposal(
        actor_id=CharacterId("fighter-1"),
        target_id=CharacterId("goblin-1"),
        weapon_id="longsword",
    )
    assert isinstance(proposal, AttackProposal)
    assert proposal.action_type is ActionType.OPPORTUNITY_ATTACK
    assert proposal.weapon_id == "longsword"
