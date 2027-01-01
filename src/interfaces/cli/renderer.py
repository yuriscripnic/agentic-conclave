"""Rich rendering of application views — presentation only (CLAUDE.md §42)."""

from __future__ import annotations

from collections.abc import Sequence

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from application.gm.director import GmResult
from application.views import CharacterView, CombatView, GameView, TurnReport
from domain.events.collector import EventEnvelope


def render_game_view(console: Console, view: GameView) -> None:
    console.print(
        Panel(
            f"[bold]{view.campaign_name}[/bold] — game {view.game_id}"
            f" — status: {view.status}",
            expand=False,
        )
    )
    console.print(_roster_table("Party", view.party))
    console.print(_roster_table("Enemies", view.enemies))
    if view.scene is not None:
        scene = view.scene
        exits_text = ", ".join(
            f"{direction} -> {destination}" for direction, destination in scene.exits
        )
        console.print(
            f"Scene: [bold]{scene.name}[/bold] — {scene.description}"
            f"\nExits: {exits_text or 'none'}"
        )
        if view.combat is None:
            console.print("Actions: go <exit>, say <text> — /status /help /quit")
            return
    if view.combat is None:
        return
    combat = view.combat
    header = f"Round {combat.round_number} — combat {combat.status}"
    if combat.active_actor_id is not None:
        header += f" — {_name_for(view, combat.active_actor_id)}'s turn"
    console.print(header)
    console.print(
        "Initiative: "
        + ", ".join(f"{e.name} ({e.total})" for e in combat.initiative_order)
    )
    _render_battle_map(console, view, combat)
    if view.pending_reactions:
        for pending in view.pending_reactions:
            console.print(f"Pending reaction: {pending.message}")
        console.print("Answer with: react take | react decline")
    console.print("Actions: attack <target> — /status /help /quit")


def _render_battle_map(console: Console, view: GameView, combat: CombatView) -> None:
    board = combat.map
    if board is None:
        return
    party_ids = {member.id for member in view.party}
    enemy_initials = {
        member.id: (member.name[:1] or "?").upper() for member in view.enemies
    }
    for y in reversed(range(board.height)):
        row = ""
        for x in range(board.width):
            occupant = next(
                (cid for cid, sq in board.positions.items() if sq == (x, y)), None
            )
            if (x, y) in board.walls:
                row += "#"
            elif occupant is not None and occupant in party_ids:
                row += "@"
            elif occupant is not None:
                row += enemy_initials.get(occupant, "?")
            else:
                row += "."
        console.print(row)


def _roster_table(title: str, members: Sequence[CharacterView]) -> Table:
    table = Table(title=title)
    table.add_column("Name")
    table.add_column("Class")
    table.add_column("Level")
    table.add_column("HP")
    table.add_column("AC")
    table.add_column("Conditions")
    table.add_column("Spells")
    for member in members:
        table.add_row(
            member.name,
            member.character_class or "-",
            str(member.level),
            f"{member.hp_current}/{member.hp_max}",
            str(member.armor_class),
            ", ".join(member.conditions) or "-",
            _spells_cell(member),
        )
    return table


def _spells_cell(member: CharacterView) -> str:
    """Compact spellcasting cell; '-' for non-casters (R9 spec §7)."""
    if not member.prepared_spells and not any(member.spell_slots):
        return "-"
    parts = [f"{len(member.prepared_spells)} prep", f"{sum(member.spell_slots)} slots"]
    if member.concentrating_on is not None:
        parts.append(f"conc {member.concentrating_on}")
    return ", ".join(parts)


def _name_for(view: GameView, character_id: str) -> str:
    for member in (*view.party, *view.enemies):
        if member.id == character_id:
            return member.name
    return character_id


def _name(
    payload: dict[str, object], name_by_id: dict[str, str], key: str
) -> str:
    raw = str(payload[key])
    return name_by_id.get(raw, raw)


def render_report(console: Console, report: TurnReport, view: GameView) -> None:
    name_by_id = {m.id: m.name for m in (*view.party, *view.enemies)}
    for envelope in report.events:
        line = describe_event(envelope, name_by_id)
        if line is not None:
            console.print(line)


def describe_event(
    envelope: EventEnvelope, name_by_id: dict[str, str]
) -> str | None:
    payload = envelope.payload
    if envelope.event_type == "attack_resolved":
        attacker = name_by_id.get(
            str(payload["attacker_id"]), str(payload["attacker_id"])
        )
        target = name_by_id.get(str(payload["target_id"]), str(payload["target_id"]))
        if payload["critical"]:
            outcome = "CRITICAL HIT"
        elif payload["hit"]:
            outcome = "HIT"
        else:
            outcome = "MISS"
        return (
            f"⚔ {attacker} attacks {target}: d20 {payload['roll']} +"
            f"{payload['attack_bonus']} = {payload['total']} vs AC {payload['target_ac']}"
            f" — {outcome}"
        )
    if envelope.event_type == "damage_applied":
        name = name_by_id.get(
            str(payload["character_id"]), str(payload["character_id"])
        )
        return (
            f"💥 {name} takes {payload['amount']} damage"
            f" ({payload['hp_before']} → {payload['hp_after']})"
        )
    if envelope.event_type == "character_defeated":
        name = name_by_id.get(
            str(payload["character_id"]), str(payload["character_id"])
        )
        return f"☠ {name} is defeated!"
    if envelope.event_type == "action_rejected":
        return f"✗ Action rejected: {payload['reason']}"
    if envelope.event_type == "combat_ended":
        return (
            f"🏆 {payload['winner_side']} wins the combat"
            f" in round {payload['round_number']}!"
        )
    # R3 action events: one line each; unknown events stay silent.
    if envelope.event_type == "dodge_resolved":
        return f"🛡 {_name(payload, name_by_id, 'character_id')} takes up a defensive stance."
    if envelope.event_type == "dash_resolved":
        return f"💨 {_name(payload, name_by_id, 'character_id')} dashes — movement doubles for this turn."
    if envelope.event_type == "disengage_resolved":
        return f"🚶 {_name(payload, name_by_id, 'character_id')} disengages."
    if envelope.event_type == "help_resolved":
        actor = name_by_id.get(str(payload["actor_id"]), str(payload["actor_id"]))
        target = name_by_id.get(str(payload["target_id"]), str(payload["target_id"]))
        return f"🤝 {actor} helps {target}."
    if envelope.event_type == "hide_attempted":
        return f"🙈 {_name(payload, name_by_id, 'character_id')} tries to hide..."
    if envelope.event_type == "hide_resolved":
        name = _name(payload, name_by_id, "character_id")
        return (
            f"🙈 {name} hides successfully."
            if payload["hidden"]
            else f"🙈 {name} fails to hide."
        )
    if envelope.event_type == "readied_action":
        actor = name_by_id.get(str(payload["actor_id"]), str(payload["actor_id"]))
        response = payload.get("response", "")
        detail = f" ({response})" if response else ""
        return f"⏳ {actor} readies an action: {payload['trigger']}{detail}"
    # Reaction-economy completion events: one line each; unknown stay silent.
    if envelope.event_type in ("reaction_spell_triggered", "reaction_spell_declined"):
        actor = _name(payload, name_by_id, "actor_id")
        source = payload.get("source_id")
        against = (
            f" against {name_by_id.get(str(source), str(source))}" if source else ""
        )
        verb = "can cast" if envelope.event_type.endswith("triggered") else "declines to cast"
        return f"✨ {actor} {verb} {payload['spell_id']}{against}."
    if envelope.event_type == "spell_countered":
        caster = _name(payload, name_by_id, "caster_id")
        counterspeller = _name(payload, name_by_id, "counterspeller_id")
        return f"⛔ {caster}'s {payload['spell_id']} is countered by {counterspeller}."
    if envelope.event_type == "readied_action_triggered":
        actor = _name(payload, name_by_id, "actor_id")
        target = _name(payload, name_by_id, "target_id")
        return (
            f"⏳ {actor}'s readied action triggers"
            f" ({payload['trigger']}) on {target}."
        )
    if envelope.event_type == "readied_action_declined":
        actor = _name(payload, name_by_id, "actor_id")
        target = _name(payload, name_by_id, "target_id")
        return (
            f"⏳ {actor} declines the readied action"
            f" ({payload['trigger']}) on {target}."
        )
    if envelope.event_type == "ability_check_resolved":
        detail = f" vs DC {payload['dc']}" if payload["dc"] is not None else ""
        return (
            f"🎲 {_name(payload, name_by_id, 'character_id')}"
            f" ability check: {payload['total']}{detail}"
        )
    if envelope.event_type == "saving_throw_resolved":
        outcome = "success" if payload["success"] else "failure"
        return (
            f"🎲 {_name(payload, name_by_id, 'character_id')}"
            f" saving throw: {payload['total']} vs DC {payload['dc']} — {outcome}"
        )
    if envelope.event_type == "search_resolved":
        return (
            f"🔎 {_name(payload, name_by_id, 'character_id')}"
            f" searches (total {payload['total']})."
        )
    if envelope.event_type == "item_used":
        actor = name_by_id.get(str(payload["actor_id"]), str(payload["actor_id"]))
        detail = str(payload.get("detail", ""))
        verb = {"consumed": "consumes", "equipped": "equips"}.get(detail)
        if verb is not None:
            return f"🎒 {actor} {verb} {payload['item_id']}."
        return f"🎒 {actor} uses {payload['item_id']}."
    # R7 inventory events: one line each; unknown events stay silent.
    if envelope.event_type == "item_gained":
        name = _name(payload, name_by_id, "character_id")
        return f"🎒 {name} gains {payload['item_id']} ×{payload['quantity']}."
    if envelope.event_type == "armor_unequipped":
        return f"🧥 {_name(payload, name_by_id, 'character_id')} doffs their armor."
    # R5 life & death events: one line each; unknown events stay silent.
    if envelope.event_type == "dropped_unconscious":
        return (
            f"💫 {_name(payload, name_by_id, 'character_id')}"
            f" drops unconscious at 0 hp."
        )
    if envelope.event_type == "death_save_failed":
        name = _name(payload, name_by_id, "character_id")
        detail = " (damage at 0 hp)" if payload["automatic"] else ""
        return f"☠ {name} fails a death saving throw{detail}."
    if envelope.event_type == "death_save_resolved":
        name = _name(payload, name_by_id, "character_id")
        if payload["success"] is None:
            # success=None is the nat-20 rally, not "no change".
            return f"💀 {name} death saving throw: {payload['roll']} — rallies!"
        outcome = "success" if payload["success"] else "failure"
        return f"💀 {name} death saving throw: {payload['roll']} — {outcome}."
    if envelope.event_type == "stabilized":
        return (
            f"🩹 {_name(payload, name_by_id, 'character_id')} is stabilized"
            f" (still unconscious at 0 hp)."
        )
    if envelope.event_type == "stabilize_requested":
        actor = name_by_id.get(str(payload["actor_id"]), str(payload["actor_id"]))
        target = name_by_id.get(str(payload["target_id"]), str(payload["target_id"]))
        return f"🩺 {actor} tries to stabilize {target}..."
    if envelope.event_type == "stabilize_resolved":
        actor = name_by_id.get(str(payload["actor_id"]), str(payload["actor_id"]))
        target = name_by_id.get(str(payload["target_id"]), str(payload["target_id"]))
        outcome = "succeeds" if payload["success"] else "fails"
        return (
            f"🩺 {actor} stabilize attempt on {target}: d20 {payload['roll']}"
            f" +{payload['modifier']} = {payload['total']} — {outcome}."
        )
    if envelope.event_type == "healing_applied":
        name = _name(payload, name_by_id, "character_id")
        return (
            f"✨ {name} regains {payload['amount']} hp"
            f" ({payload['hp_before']} → {payload['hp_after']})."
        )
    if envelope.event_type == "long_rest_completed":
        rested = ", ".join(
            name_by_id.get(str(cid), str(cid)) for cid in payload["character_ids"]
        )
        return f"🌙 Long rest completed — recovered: {rested}."
    # R6 contest events: one line each; unknown events stay silent.
    if envelope.event_type == "grapple_contested":
        actor = name_by_id.get(str(payload["actor_id"]), str(payload["actor_id"]))
        target = name_by_id.get(str(payload["target_id"]), str(payload["target_id"]))
        return f"🤼 {actor} tries to grapple {target}..."
    if envelope.event_type == "shove_contested":
        actor = name_by_id.get(str(payload["actor_id"]), str(payload["actor_id"]))
        target = name_by_id.get(str(payload["target_id"]), str(payload["target_id"]))
        return f"🤼 {actor} tries to shove {target}..."
    if envelope.event_type == "escape_contested":
        return f"🤼 {_name(payload, name_by_id, 'actor_id')} tries to break free..."
    if envelope.event_type in ("grapple_resolved", "shove_resolved"):
        actor = name_by_id.get(str(payload["actor_id"]), str(payload["actor_id"]))
        target = name_by_id.get(str(payload["target_id"]), str(payload["target_id"]))
        verb = "grapple" if envelope.event_type == "grapple_resolved" else "shove"
        if payload["success"]:
            outcome = (
                f"{target} is grappled (speed 0)."
                if verb == "grapple"
                else f"{target} is knocked prone."
            )
            return (
                f"🤼 {actor} {verb}s {target}:"
                f" {payload['a_total']} vs {payload['b_total']} — {outcome}"
            )
        return (
            f"🤼 {actor} fails to {verb} {target}:"
            f" {payload['a_total']} vs {payload['b_total']}."
        )
    if envelope.event_type == "escape_resolved":
        name = _name(payload, name_by_id, "actor_id")
        detail = f": {payload['a_total']} vs {payload['b_total']}"
        if payload["success"]:
            return f"🤼 {name} breaks free of the grapple{detail}."
        return f"🤼 {name} fails to break free{detail}."
    # R8 progression events: one line each; unknown events stay silent.
    if envelope.event_type == "xp_awarded":
        name = _name(payload, name_by_id, "character_id")
        source = _name(payload, name_by_id, "source_id")
        return f"⭐ {name} gains {payload['amount']} xp (from {source})."
    if envelope.event_type == "level_gained":
        name = _name(payload, name_by_id, "character_id")
        return (
            f"🌟 {name} reaches level {payload['level']}"
            f" (+{payload['hp_gained']} hp)."
        )
    if envelope.event_type == "sneak_attack_applied":
        name = _name(payload, name_by_id, "character_id")
        return (
            f"🗡 {name} sneak attack: +{payload['amount']} damage"
            f" ({payload['dice']}d6)."
        )
    if envelope.event_type == "hit_dice_spent":
        name = _name(payload, name_by_id, "character_id")
        dice = int(payload["dice"])  # type: ignore[call-overload]
        die_word = "hit die" if dice == 1 else "hit dice"
        return (
            f"🩸 {name} spends {dice} {die_word},"
            f" regaining {payload['healing']} hp."
        )
    if envelope.event_type == "short_rest_completed":
        rested = ", ".join(
            name_by_id.get(str(cid), str(cid)) for cid in payload["character_ids"]
        )
        return f"☕ Short rest completed — recovered: {rested}."
    # initiative_rolled / game_* / turn_* / attack_requested events stay silent
    return None


def render_gm_result(console: Console, result: GmResult, view: GameView) -> None:
    """Render GM narration/NPC replies; prints nothing for an empty GmResult (D10).

    `view` is reserved for future scene-aware styling (spec §3.6).
    """
    if result.npc_reply is not None:
        speaker = result.addressed_to or "gm"
        console.print(f"[magenta]{speaker}:[/magenta] {result.npc_reply}")
    if result.narration is not None:
        console.print(f"[dim italic]{result.narration}[/dim italic]")
