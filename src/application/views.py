"""Read models for interfaces — never leak domain objects (CLAUDE.md §41)."""

from __future__ import annotations

from dataclasses import dataclass, field

from domain.events.collector import EventEnvelope


@dataclass(frozen=True)
class CharacterView:
    id: str
    name: str
    character_class: str | None
    level: int
    hp_current: int
    hp_max: int
    armor_class: int
    conditions: list[str]
    is_defeated: bool
    is_dead: bool = False
    xp: int = 0
    hit_dice_available: int = 0
    # R9 spellcasting (spec §7): prepared ids sorted for a stable view; the
    # slot pool is REMAINING slots per spell level 1..9 (zeros for non-casters).
    prepared_spells: tuple[str, ...] = ()
    spell_slots: tuple[int, ...] = ()
    concentrating_on: str | None = None


@dataclass(frozen=True)
class InitiativeEntryView:
    character_id: str
    name: str
    total: int


@dataclass(frozen=True)
class BattleMapView:
    width: int
    height: int
    walls: tuple[tuple[int, int], ...]
    positions: dict[str, tuple[int, int]]


@dataclass(frozen=True)
class CombatView:
    round_number: int
    status: str
    active_actor_id: str | None
    initiative_order: list[InitiativeEntryView]
    map: BattleMapView | None = None


@dataclass(frozen=True)
class SceneView:
    location_id: str
    name: str
    description: str
    exits: list[tuple[str, str]]


@dataclass(frozen=True)
class PendingReactionView:
    enemy_id: str
    mover_id: str
    message: str = ""
    # Additive (reaction-economy §6.4): trigger kind and reaction spell id;
    # defaults keep legacy opportunity-attack views equal.
    kind: str = "opportunity_attack"
    spell_id: str = ""


@dataclass(frozen=True)
class GameView:
    game_id: str
    campaign_name: str
    status: str
    party: list[CharacterView]
    enemies: list[CharacterView]
    combat: CombatView | None
    scene: SceneView | None = None
    pending_reactions: list[PendingReactionView] = field(default_factory=list)


@dataclass(frozen=True)
class TurnReport:
    game_id: str
    accepted: bool
    error_code: str
    reason: str
    events: list[EventEnvelope]
    view: GameView
    game_over: bool
