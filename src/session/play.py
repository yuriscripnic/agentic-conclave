"""Session play engine: drive non-player turns and apply human input (spec §4.1)."""

from __future__ import annotations

from dataclasses import dataclass

from application.agents.agent_turn_service import AgentTurnReport
from application.commands import (
    SubmitActionCommand,
    SubmitReactionCommand,
    TravelCommand,
)
from application.gm.director import GmResult
from application.telemetry import new_correlation_id
from application.views import GameView, TurnReport
from domain.character.abilities import AbilityType
from domain.combat.state import (
    OpportunityAttackTrigger,
    SuspendedSpellCast,
    SuspendedWeaponAttack,
)
from domain.common.errors import DomainError
from domain.common.ids import CharacterId
from domain.rules.skills import SkillType
from session.factory import GameSession


@dataclass(frozen=True)
class PendingTurn:
    """One driven non-player turn, ready for the caller to render."""

    kind: str  # "enemy" | "agent"
    turn_report: TurnReport
    agent_report: AgentTurnReport | None = None
    gm_result: GmResult | None = None


@dataclass(frozen=True)
class InputOutcome:
    """The effect of one human input line, for the caller to render."""

    # "empty"|"command"|"unknown"|"attack"|"action"|"reaction"|"usage"|"say"
    # "travel"|"no_target"|"unknown_exit"|"error"|"cast"
    kind: str
    argument: str = ""
    turn_report: TurnReport | None = None
    gm_result: GmResult | None = None
    error: str | None = None


#: Cone directions the cast verb accepts after `dir` (R9 templates n|e|s|w).
_CAST_DIRECTIONS = frozenset({"n", "e", "s", "w"})


def parse_input(raw: str) -> tuple[str, str]:
    """Classify one raw input line (moved verbatim from interfaces.cli.app)."""
    stripped = raw.strip()
    if not stripped:
        return ("empty", "")
    if stripped.startswith("/"):
        return ("command", stripped)
    parts = stripped.split(None, 1)
    verb = parts[0].lower()
    rest = parts[1].strip() if len(parts) == 2 else ""
    if verb == "attack" and len(parts) == 2:
        return ("attack", rest)
    if verb == "say" and len(parts) == 2:
        return ("say", rest)
    if verb == "go" and len(parts) == 2:
        return ("travel", rest)
    if verb == "cast" and len(parts) == 2:
        return ("cast", rest)
    if verb in ("dash", "dodge", "disengage", "hide", "search"):
        return ("action", verb)
    if verb == "stabilize" and len(parts) == 2:
        return ("stabilize", rest)
    if verb == "grapple" and len(parts) == 2:
        return ("grapple", rest)
    if verb == "shove" and len(parts) == 2:
        return ("shove", rest)
    if verb == "escape":
        # Escape takes no argument: an argument is a usage error.
        return ("escape", "") if len(parts) == 1 else ("usage", stripped)
    if verb == "help":
        return ("help", rest) if rest else ("usage", stripped)
    if verb == "use":
        return ("use", rest) if rest else ("usage", stripped)
    if verb == "unequip":
        # R7: bare `unequip` targets armor (the implied object); the argument
        # is optional and currently only "armor" makes sense — anything else
        # is a usage error.
        return ("unequip", rest) if rest in ("", "armor") else ("usage", stripped)
    if verb == "ready":
        return ("ready", rest) if rest else ("usage", stripped)
    if verb == "react":
        token = rest.lower()
        if token in ("take", "decline") and len(rest.split()) == 1:
            return ("react", token)
        return ("usage", stripped)
    if verb == "check":
        tokens = rest.split()
        if not tokens or len(tokens) > 2:
            return ("usage", stripped)
        if len(tokens) == 2 and not tokens[1].isdigit():
            return ("usage", stripped)
        return ("check", rest)
    if verb == "save":
        tokens = rest.split()
        if len(tokens) != 2 or not tokens[1].isdigit():
            return ("usage", stripped)
        return ("save", rest)
    return ("unknown", stripped)


def _resolve_target(view: GameView, token: str) -> str | None:
    for member in (*view.party, *view.enemies):
        if member.id == token or member.name.lower() == token.lower():
            return member.id
    return None


def _traveler_id(session: GameSession) -> str | None:
    """The living party member whose move the human controls (first by roster)."""
    view = session.game_service.get_view(session.game_id)
    living = [member for member in view.party if not member.is_defeated]
    return living[0].id if living else None


def _is_enemy(view: GameView, character_id: str) -> bool:
    return any(member.id == character_id for member in view.enemies)


def _gm_react(
    session: GameSession, report: TurnReport, *, correlation_id: str
) -> GmResult | None:
    """React to a finished turn; None when the GM is off or nothing is notable."""
    if session.gm_director is None:
        return None
    return session.gm_director.on_turn_report(
        session.game_id, report, correlation_id=correlation_id
    )


def _suspension_blocking_owner(session: GameSession) -> str | None:
    """The owner of the oldest pending trigger blocking a suspension, if any."""
    combats = getattr(session.game_service, "_combats", None)
    if not isinstance(combats, dict):
        return None
    combat = combats.get(session.game_id)
    if combat is None or combat.suspended_resolution is None:
        return None
    suspension = combat.suspended_resolution
    if isinstance(suspension, SuspendedWeaponAttack):
        triggers: tuple = (suspension.trigger,)
    elif isinstance(suspension, SuspendedSpellCast):
        triggers = tuple(suspension.triggers)
    else:
        triggers = ()
    for pending in combat.pending_reactions:
        if any(pending is candidate for candidate in triggers):
            if isinstance(pending, OpportunityAttackTrigger):
                return str(pending.enemy_id)
            return str(pending.actor_id)
    return None


def _is_human_owned(session: GameSession, view: GameView, owner_id: str) -> bool:
    """A party actor not controlled by the agent turn service (spec §6.4)."""
    if not any(member.id == owner_id for member in view.party):
        return False
    if session.turn_service is None:
        return True
    return not session.turn_service.is_agent_controlled(CharacterId(owner_id))


def advance(session: GameSession) -> PendingTurn | None:
    """Drive non-player turns until it is the human's turn or the fight is over.

    Exceptions propagate: the CLI catches DomainError on the agent path exactly
    as today, and the evaluation runner converts them to "error" status.
    """
    service = session.game_service
    view = service.get_view(session.game_id)
    if view.status == "ended":
        return None
    combat = view.combat
    if combat is None or combat.status != "active":
        return None
    actor = combat.active_actor_id
    if actor is None:
        return None
    # Reaction-economy §6.4: a suspended resolution waits for its oldest
    # blocking trigger; when a human owns it, stop so the caller can answer
    # (`react take` / `react decline`) instead of driving another turn.
    owner_id = _suspension_blocking_owner(session)
    if owner_id is not None and _is_human_owned(session, view, owner_id):
        return None
    # R5 first (review round 1): a downed actor — dying or stabilized, party
    # OR a deferred enemy — proposes nothing, whether or not an agent controls
    # them; their turn auto-passes and the death save rolls at its end. This
    # check must precede the agent branch or a downed agent-controlled actor
    # would be fed into the decision loop no downed proposer was designed for.
    if service.active_actor_is_down(session.game_id):
        # R5: a downed (dying or stabilized) human actor proposes nothing —
        # the turn auto-passes, rolling the death save at its end.
        report = service.yield_turn(session.game_id)
        return PendingTurn(kind="dying", turn_report=report)
    # Bridge design §5: an agent-controlled actor (party OR a deferred enemy)
    # takes its turn through the pipeline; the rest of the enemy side runs the
    # chain. The check precedes the enemy branch so a deferred enemy is not
    # consumed by run_active_enemy_turns.
    if session.turn_service is not None and session.turn_service.is_agent_controlled(
        CharacterId(actor)
    ):
        correlation_id = new_correlation_id()
        agent_report = session.turn_service.take_turn(
            session.game_id, CharacterId(actor), correlation_id=correlation_id
        )
        gm_result = _gm_react(
            session, agent_report.turn_report, correlation_id=correlation_id
        )
        return PendingTurn(
            kind="agent",
            turn_report=agent_report.turn_report,
            agent_report=agent_report,
            gm_result=gm_result,
        )
    if _is_enemy(view, actor):
        report = service.run_active_enemy_turns(session.game_id)
        gm_result = _gm_react(session, report, correlation_id=new_correlation_id())
        return PendingTurn(kind="enemy", turn_report=report, gm_result=gm_result)
    return None


def _is_ability(token: str) -> bool:
    try:
        AbilityType(token)
    except ValueError:
        return False
    return True


def _submit(
    session: GameSession,
    view: GameView,
    *,
    action_type: str,
    argument: str,
    target_id: str | None = None,
    ability: str | None = None,
    skill: str | None = None,
    dc: int | None = None,
    item_id: str | None = None,
    trigger: str | None = None,
    spell_id: str | None = None,
    slot_level: int = 0,
    origin: tuple[int, int] | None = None,
    direction: str | None = None,
) -> InputOutcome:
    """One shared action submission (R3 verb routing; R9 adds spell fields)."""
    combat = view.combat
    if combat is None or combat.active_actor_id is None:
        # Honest feedback instead of a silent no-op (CLAUDE.md §28).
        return InputOutcome(
            kind="error",
            argument=argument,
            error="No combat is active — there is nothing to do.",
        )
    actor_id = combat.active_actor_id
    try:
        report = session.game_service.submit_action(
            SubmitActionCommand(
                game_id=session.game_id,
                actor_id=CharacterId(actor_id),
                action_type=action_type,
                target_id=CharacterId(target_id) if target_id else None,
                ability=ability,
                skill=skill,
                dc=dc,
                item_id=item_id,
                trigger=trigger,
                spell_id=spell_id,
                slot_level=slot_level,
                origin=origin,
                direction=direction,
            )
        )
    except DomainError as error:
        return InputOutcome(kind="error", argument=argument, error=str(error))
    gm_result = _gm_react(session, report, correlation_id=new_correlation_id())
    return InputOutcome(
        kind="action",
        argument=argument,
        turn_report=report,
        gm_result=gm_result,
    )


def _is_skill(token: str) -> bool:
    try:
        SkillType(token)
    except ValueError:
        return False
    return True


def apply_input(session: GameSession, raw: str) -> InputOutcome:
    """Translate one human input into engine work; the caller renders the outcome."""
    kind, argument = parse_input(raw)
    if kind in ("empty", "command", "unknown"):
        return InputOutcome(kind=kind, argument=argument)
    view = session.game_service.get_view(session.game_id)
    if kind == "say":
        if session.gm_director is None:
            return InputOutcome(kind="say", argument=argument)
        gm_result: GmResult | None = session.gm_director.on_player_say(
            session.game_id, argument, correlation_id=new_correlation_id()
        )
        return InputOutcome(kind="say", argument=argument, gm_result=gm_result)
    if kind == "travel":
        actor_id = (
            _traveler_id(session)
        )
        if actor_id is None:
            return InputOutcome(kind="error", argument=argument,
                                error="no living party member to move")
        try:
            report = session.game_service.travel(
                TravelCommand(
                    game_id=session.game_id,
                    actor_id=CharacterId(actor_id),
                    direction=argument,
                )
            )
        except DomainError as error:
            return InputOutcome(kind="error", argument=argument, error=str(error))
        if not report.accepted:
            return InputOutcome(kind="unknown_exit", argument=argument,
                                turn_report=report)
        gm_result = _gm_react(session, report, correlation_id=new_correlation_id())
        return InputOutcome(
            kind="travel", argument=argument, turn_report=report, gm_result=gm_result
        )
    if kind == "usage":
        return InputOutcome(kind="usage", argument=argument)
    if kind == "react":
        if not view.pending_reactions:
            return InputOutcome(
                kind="error",
                argument=argument,
                error="There is no pending reaction to answer.",
            )
        owner = view.pending_reactions[0].enemy_id
        try:
            report = session.game_service.submit_reaction(
                SubmitReactionCommand(
                    game_id=session.game_id,
                    actor_id=CharacterId(owner),
                    take=argument == "take",
                )
            )
        except DomainError as error:
            return InputOutcome(kind="error", argument=argument, error=str(error))
        return InputOutcome(kind="reaction", argument=argument, turn_report=report)
    if kind == "cast":
        # R9: `cast <spell> [target] [slot] [at x,y [dir d]]` — the target
        # resolves by name or id like an attack's; a trailing all-digit token
        # is the slot level (upcast); `at x,y` carries the AoE origin and
        # `dir d` (d in n|e|s|w) the cone direction. An omitted slot stays 0
        # and the service boundary defaults it to the spell's base level.
        tokens = argument.split()
        spell_id = tokens[0]
        slot_level = 0
        rest = tokens[1:]
        if rest and rest[-1].isdigit():
            slot_level = int(rest[-1])
            rest = rest[:-1]
        origin: tuple[int, int] | None = None
        direction: str | None = None
        if (
            len(rest) >= 2
            and rest[-1].lower() in _CAST_DIRECTIONS
            and rest[-2].lower() == "dir"
        ):
            direction = rest[-1].lower()
            rest = rest[:-2]
        if len(rest) >= 2 and rest[-2].lower() == "at":
            # `at x,y` (with the optional `dir d` already consumed): the pair
            # is the token before `at` in source order, i.e. rest[-1] now.
            pair = rest[-1].split(",")
            if len(pair) != 2 or not all(part.isdigit() for part in pair):
                return InputOutcome(kind="usage", argument=argument)
            origin = (int(pair[0]), int(pair[1]))
            rest = rest[:-2]
        elif len(rest) == 1 and rest[0].lower() == "at":
            return InputOutcome(kind="usage", argument=argument)
        if len(rest) > 1 or (direction is not None and origin is None):
            # Leftover tokens beyond spell/target, or a direction without the
            # `at` origin clause — both usage errors.
            return InputOutcome(kind="usage", argument=argument)
        target_id = _resolve_target(view, rest[0]) if rest else None
        if rest and target_id is None:
            return InputOutcome(kind="no_target", argument=rest[0])
        return _submit(
            session,
            view,
            action_type="cast_spell",
            argument=argument,
            spell_id=spell_id,
            slot_level=slot_level,
            target_id=target_id,
            origin=origin,
            direction=direction,
        )
    # R3 verb routing: every non-attack verb resolves into one shared
    # submission through GameService.submit_action below. The attack path
    # keeps its outcome kind ("attack") so the CLI and evaluation runner
    # are unaffected.
    action_type: str | None = None
    target_id: str | None = None
    ability: str | None = None
    skill: str | None = None
    dc: int | None = None
    item_id: str | None = None
    trigger: str | None = None
    if kind == "action":
        action_type = argument  # dash | dodge | disengage | hide | search
        # (grapple/shove/escape have their own kinds below)
    elif kind == "help":
        target_id = _resolve_target(view, argument)
        if target_id is None:
            return InputOutcome(kind="no_target", argument=argument)
        action_type = "help"
    elif kind == "use":
        action_type = "use_item"
        item_id = argument
    elif kind == "unequip":
        # R7: armor is the implied target; the argument ("armor") is accepted
        # but ignored — the resolver acts on the equipped armor slot.
        action_type = "unequip_armor"
    elif kind == "ready":
        action_type = "ready"
        trigger = argument
    elif kind == "stabilize":
        target_id = _resolve_target(view, argument)
        if target_id is None:
            return InputOutcome(kind="no_target", argument=argument)
        action_type = "stabilize"
    elif kind in ("grapple", "shove"):
        target_id = _resolve_target(view, argument)
        if target_id is None:
            return InputOutcome(kind="no_target", argument=argument)
        action_type = kind
    elif kind == "escape":
        action_type = "escape"
    elif kind in ("check", "save"):
        tokens = argument.split()
        token = tokens[0]
        if kind == "check":
            # R6: `check <skill|ability>` — a token that is not an ability
            # but is a skill routes as a skill-tagged check; the boundary
            # and resolver validate the token, never the CLI.
            if not _is_ability(token) and _is_skill(token):
                skill = token
            else:
                ability = token
        else:
            ability = token  # saves are ability-only until R8
        if len(tokens) == 2:
            dc = int(tokens[1])
        action_type = "ability_check" if kind == "check" else "saving_throw"
    else:  # "attack"
        target_id = _resolve_target(view, argument)
        if target_id is None:
            return InputOutcome(kind="no_target", argument=argument)
        action_type = "attack"
    outcome = _submit(
        session,
        view,
        action_type=action_type,
        argument=argument,
        target_id=target_id,
        ability=ability,
        skill=skill,
        dc=dc,
        item_id=item_id,
        trigger=trigger,
    )
    if kind == "attack" and outcome.kind == "action":
        # The attack path keeps its outcome kind so the CLI and evaluation
        # runner are unaffected; failures keep their own kinds.
        outcome = InputOutcome(
            kind="attack",
            argument=outcome.argument,
            turn_report=outcome.turn_report,
            gm_result=outcome.gm_result,
            error=outcome.error,
        )
    return outcome
