"""Damage types and SRD 5.2 resistance/immunity arithmetic.

The closed SRD 5.2 damage-type vocabulary (CC-BY-4.0) and the deterministic
resistance/immunity rule used by ``apply_damage_and_drop``. This module
imports nothing else in the domain so condition rows can reference
``DAMAGE_TYPES`` without a cycle.
"""

from __future__ import annotations

#: Closed SRD 5.2 damage-type vocabulary (lowercase).
DAMAGE_TYPES: frozenset[str] = frozenset(
    {
        "acid",
        "bludgeoning",
        "cold",
        "fire",
        "force",
        "lightning",
        "necrotic",
        "piercing",
        "poison",
        "psychic",
        "radiant",
        "slashing",
        "thunder",
    }
)


def resisted_amount(
    amount: int,
    damage_type: str | None,
    *,
    resistances: frozenset[str],
    immunities: frozenset[str],
) -> int:
    """Apply SRD 5.2 resistance (halve, round down) / immunity (zero).

    An absent, empty, or unknown type is unaffected (``amount`` unchanged).
    Immunity is checked before resistance: an immune target takes 0 even
    when the same type is also listed as a resistance.
    """
    if not damage_type or damage_type not in DAMAGE_TYPES:
        return amount
    if damage_type in immunities:
        return 0
    if damage_type in resistances:
        return amount // 2
    return amount
