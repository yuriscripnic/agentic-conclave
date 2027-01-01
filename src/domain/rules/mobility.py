"""Movement modes and the single speed consult (row 36, design §2.1).

Domain-pure helpers shared by the turn-start movement budget, Dash, and the
grid MoveResolver. The closed ``MOVEMENT_MODES`` token set names the movement
types the 2D grid understands; there is no vertical axis, and every mode
licenses the same 2D MoveResolver rules.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from domain.rules.conditions import effects_for
from domain.rules.effects import (
    active_effects,
    modifiers_for,
    speed_bonus,
    speed_doubled,
)

if TYPE_CHECKING:
    from domain.character.character import Character
    from domain.combat.state import Combat
    from domain.common.ids import CharacterId

#: Closed movement-mode vocabulary (design §2.1).
MOVEMENT_MODES: frozenset[str] = frozenset({"walk", "fly", "climb", "levitate"})


def movement_modes(
    combat: Combat,
    character_id: CharacterId,
    *,
    character: Character | None = None,
) -> frozenset[str]:
    """Movement modes available to ``character_id``.

    A character can always walk unless a condition or an active effect sets
    ``speed_zero``; the modes declared by every active effect's modifier row
    are unioned in. When the caller has the ``Character`` at hand, passing
    it lets the condition-derived ``speed_zero`` remove the walk mode too.
    """
    modifiers = modifiers_for(combat, character_id)
    condition_speed_zero = (
        character is not None and effects_for(character).speed_zero
    )
    modes = set(modifiers.movement_modes)
    if not (modifiers.speed_zero or condition_speed_zero):
        modes.add("walk")
    return frozenset(modes)


def effective_speed_ft(combat: Combat, character: Character) -> int:
    """The single speed consult in feet (design §2.1).

    Zero on condition or effect ``speed_zero``. Otherwise walking speed is
    doubled by haste and receives the flat speed bonus; an active ``fly``
    effect contributes its ``ActiveEffect.value`` (the maximum if several),
    doubled and bonused the same way, and the faster of walk and fly wins.
    """
    modifiers = modifiers_for(combat, character.id)
    if effects_for(character).speed_zero or modifiers.speed_zero:
        return 0
    doubled = speed_doubled(combat, character.id)
    bonus = speed_bonus(combat, character.id)
    factor = 2 if doubled else 1
    walk = character.speed_ft * factor + bonus
    fly_values = [
        effect.value
        for effect in active_effects(combat, character.id)
        if effect.kind == "fly"
    ]
    if not fly_values:
        return walk
    fly = max(fly_values) * factor + bonus
    return max(walk, fly)
