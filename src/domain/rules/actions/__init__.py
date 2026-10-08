"""Action model, economy, and resolvers (R3 spec §2).

`combat.state` imports `ActionEconomy` from this package, while the resolvers
(`attack`, `protocol`) import `Combat` from `combat.state`. To keep both
directions loadable, the base model is re-exported eagerly and the resolver
names are re-exported lazily via module `__getattr__` (PEP 562) — attribute
access and `from domain.rules.actions import X` both work unchanged.
"""

from domain.rules.actions.base import (
    ACTION_CATEGORY,
    ActionCategory,
    ActionEconomy,
    ActionType,
    AttackProposal,
    GenericActionProposal,
    ValidationResult,
)

_LAZY = (
    "ActionResolver",
    "AttackResolver",
    "DashResolver",
    "DisengageResolver",
    "DodgeResolver",
    "HelpResolver",
    "ReadyResolver",
    "UseItemResolver",
    "validate_turn",
)

__all__ = [
    "ACTION_CATEGORY",
    "ActionCategory",
    "ActionEconomy",
    "ActionResolver",
    "ActionType",
    "AttackProposal",
    "AttackResolver",
    "DashResolver",
    "DisengageResolver",
    "DodgeResolver",
    "GenericActionProposal",
    "ValidationResult",
    "validate_turn",
]


def __getattr__(name: str):  # noqa: ANN202 - PEP 562 hook
    if name == "ActionResolver":
        from domain.rules.actions.protocol import ActionResolver

        return ActionResolver
    if name == "validate_turn":
        from domain.rules.actions.protocol import validate_turn

        return validate_turn
    if name == "AttackResolver":
        from domain.rules.actions.attack import AttackResolver

        return AttackResolver
    if name == "DashResolver":
        from domain.rules.actions.generic import DashResolver

        return DashResolver
    if name == "DodgeResolver":
        from domain.rules.actions.generic import DodgeResolver

        return DodgeResolver
    if name == "DisengageResolver":
        from domain.rules.actions.generic import DisengageResolver

        return DisengageResolver
    if name == "HelpResolver":
        from domain.rules.actions.generic import HelpResolver

        return HelpResolver
    if name == "ReadyResolver":
        from domain.rules.actions.generic import ReadyResolver

        return ReadyResolver
    if name == "UseItemResolver":
        from domain.rules.actions.generic import UseItemResolver

        return UseItemResolver
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
