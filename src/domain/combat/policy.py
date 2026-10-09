"""Deterministic MVP-0 enemy behaviour (Implementation Plan §8)."""

from __future__ import annotations

from domain.common.errors import AgentDecisionFailedError
from domain.common.ids import CharacterId
from domain.rules.actions import AttackProposal
from domain.world.game import Game


class SimpleMeleeEnemyPolicy:
    """Attack the first opponent still in the fight; deterministic, no LLM.

    A down-but-not-dead opponent (0 hp, dying or stabilized) counts: the
    AttackResolver accepts them and re-enters them dying, so a fight whose
    every party member is down still terminates (R5 final review).
    """

    def decide(self, game: Game, actor_id: CharacterId) -> AttackProposal:
        for opponent_id in game.opponents_of(actor_id):
            if not game.characters[opponent_id].is_dead():
                return AttackProposal(actor_id=actor_id, target_id=opponent_id)
        raise AgentDecisionFailedError(
            f"{actor_id} has no opponents left to attack"
        )
