"""Sight gating for the frightened condition (R4 spec Review Focus 5)."""

from __future__ import annotations

from domain.combat.state import Combat
from domain.common.ids import CharacterId
from domain.space.geometry import line_of_sight
from domain.world.game import Game


def fear_source_in_sight(
    game: Game, combat: Combat, actor_id: CharacterId, source_id: CharacterId | None
) -> bool:
    """Frightened's effects apply only to a seen, living, opposing fear
    source on a gridded encounter (R4 spec Review Focus 5)."""
    board = combat.board
    if board is None or source_id is None:
        return False
    if actor_id not in combat.positions or source_id not in combat.positions:
        return False
    source = game.characters.get(source_id)
    if source is None or source.is_defeated():
        return False
    if game.side_of(source_id) == game.side_of(actor_id):
        return False
    return line_of_sight(
        board, combat.positions[actor_id], combat.positions[source_id]
    )
