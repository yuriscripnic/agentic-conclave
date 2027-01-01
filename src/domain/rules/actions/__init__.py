"""Action model, economy, and resolvers (R3 spec §2).

`combat.state` imports `ActionEconomy` from this package, while the resolvers
(`attack`, `protocol`) import `Combat` from `combat.state`. To keep both
directions loadable, the base model is re-exported eagerly and the resolver
names are re-exported lazily via module `__getattr__` (PEP 562) — attribute
access and `from domain.rules.actions import X` both work unchanged.
"""

from domain.rules.actions.base import (
    ACTION_CATEGORY,
    READY_RESPONSES,
    READY_TRIGGERS,
    ActionCategory,
    ActionEconomy,
    ActionType,
    AttackProposal,
    BreathWeaponProposal,
    GenericActionProposal,
    MoveProposal,
    OpportunityAttackProposal,
    ReadyResponse,
    ReadyTrigger,
    ReactionSpellProposal,
    ReadiedAttackProposal,
    SpellCastProposal,
    ValidationResult,
)

_LAZY = (
    "ActionResolver",
    "AbilityCheckResolver",
    "AttackResolver",
    "BreathWeaponResolver",
    "DashResolver",
    "DisengageResolver",
    "DodgeResolver",
    "EscapeResolver",
    "GrappleResolver",
    "HelpResolver",
    "HideResolver",
    "ReadyResolver",
    "SavingThrowResolver",
    "SearchResolver",
    "ShoveResolver",
    "SpellCastResolver",
    "StabilizeResolver",
    "UseItemResolver",
    "UnequipArmorResolver",
    "build_reaction_proposal",
    "validate_turn",
)

__all__ = [
    "ACTION_CATEGORY",
    "ActionCategory",
    "ActionEconomy",
    "ActionResolver",
    "ActionType",
    "AbilityCheckResolver",
    "AttackProposal",
    "AttackResolver",
    "BreathWeaponProposal",
    "BreathWeaponResolver",
    "DashResolver",
    "DisengageResolver",
    "DodgeResolver",
    "EscapeResolver",
    "GenericActionProposal",
    "GrappleResolver",
    "HelpResolver",
    "HideResolver",
    "MoveProposal",
    "MoveResolver",
    "OpportunityAttackProposal",
    "READY_RESPONSES",
    "READY_TRIGGERS",
    "ReadyResponse",
    "ReadyResolver",
    "ReadyTrigger",
    "ReactionSpellProposal",
    "ReadiedAttackProposal",
    "SavingThrowResolver",
    "SearchResolver",
    "ShoveResolver",
    "SpellCastProposal",
    "SpellCastResolver",
    "StabilizeResolver",
    "UseItemResolver",
    "UnequipArmorResolver",
    "ValidationResult",
    "build_reaction_proposal",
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
    if name == "SpellCastResolver":
        from domain.rules.actions.spell_cast import SpellCastResolver

        return SpellCastResolver
    if name == "BreathWeaponResolver":
        from domain.rules.actions.breath import BreathWeaponResolver

        return BreathWeaponResolver
    if name == "AbilityCheckResolver":
        from domain.rules.actions.checks_actions import AbilityCheckResolver

        return AbilityCheckResolver
    if name == "SavingThrowResolver":
        from domain.rules.actions.checks_actions import SavingThrowResolver

        return SavingThrowResolver
    if name == "SearchResolver":
        from domain.rules.actions.checks_actions import SearchResolver

        return SearchResolver
    if name == "StabilizeResolver":
        from domain.rules.actions.stabilize import StabilizeResolver

        return StabilizeResolver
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
    if name == "HideResolver":
        from domain.rules.actions.hide import HideResolver

        return HideResolver
    if name == "MoveResolver":
        from domain.rules.actions.move import MoveResolver

        return MoveResolver
    if name == "ReadyResolver":
        from domain.rules.actions.generic import ReadyResolver

        return ReadyResolver
    if name == "UseItemResolver":
        from domain.rules.actions.generic import UseItemResolver

        return UseItemResolver
    if name == "UnequipArmorResolver":
        from domain.rules.actions.generic import UnequipArmorResolver

        return UnequipArmorResolver
    if name == "GrappleResolver":
        from domain.rules.actions.contests import GrappleResolver

        return GrappleResolver
    if name == "ShoveResolver":
        from domain.rules.actions.contests import ShoveResolver

        return ShoveResolver
    if name == "EscapeResolver":
        from domain.rules.actions.contests import EscapeResolver

        return EscapeResolver
    if name == "build_reaction_proposal":
        from domain.rules.actions.reaction import build_reaction_proposal

        return build_reaction_proposal
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
