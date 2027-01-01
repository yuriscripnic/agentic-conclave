"""The rules-coverage report (R10 spec §5).

A pure function over the loaded ``TomlRuleset`` plus the domain registries
that renders ``docs/rules-coverage.md``: what the deterministic core covers
against SRD 5.2, and what it deliberately does not (the documented-deviations
register, spec §3). The output is deterministic markdown; the freshness test
(``tests/docs/test_rules_coverage.py``) regenerates it and fails on drift.

Infrastructure code: it may import the domain and the ruleset loader; it
must not import ``ai``, ``application``, or ``interfaces``.
"""

from __future__ import annotations

from collections import Counter

from domain.character.character import CharacterClass
from domain.rules.actions import ActionResolver
from domain.rules.actions.base import ActionType
from domain.rules.classes import ClassData
from domain.rules.conditions import ConditionType
from domain.rules.skills import SkillType
from domain.rules.spells import SpellData
from infrastructure.rules.loader import TomlRuleset, spell_coverage

__all__ = ["build_coverage_report"]

# --- SRD 5.2 reference lists (pinned as data, with the SRD table named) --------

# SRD 5.2, Appendix A: Conditions.
SRD_CONDITIONS: tuple[str, ...] = (
    "blinded",
    "charmed",
    "deafened",
    "exhaustion",
    "frightened",
    "grappled",
    "incapacitated",
    "invisible",
    "paralyzed",
    "petrified",
    "poisoned",
    "prone",
    "restrained",
    "stunned",
    "unconscious",
)

# SRD 5.2, ch. 2 ability-check skills (full list).
SRD_SKILLS: tuple[str, ...] = (
    "acrobatics",
    "animal_handling",
    "arcana",
    "athletics",
    "deception",
    "history",
    "insight",
    "intimidation",
    "investigation",
    "medicine",
    "nature",
    "perception",
    "performance",
    "persuasion",
    "religion",
    "slight_of_hand",
    "stealth",
    "survival",
)

# --- actions -------------------------------------------------------------------
# Each resolver class carries a class-level ``action_type``; this map is derived
# from the resolver registry the CombatEngine registers (R3, plus the Bridge's
# grid-move resolver). MOVE spends the turn's movement budget, not the action
# pool (R3 spec §1), but it resolves through MoveResolver like every other
# member (Bridge design §3).


def _resolver_classes() -> tuple[type[ActionResolver], ...]:
    from domain.rules.actions import (
        AbilityCheckResolver,
        AttackResolver,
        BreathWeaponResolver,
        DashResolver,
        DisengageResolver,
        DodgeResolver,
        EscapeResolver,
        GrappleResolver,
        HelpResolver,
        HideResolver,
        MoveResolver,
        ReadyResolver,
        SavingThrowResolver,
        SearchResolver,
        ShoveResolver,
        SpellCastResolver,
        StabilizeResolver,
        UnequipArmorResolver,
        UseItemResolver,
    )

    return (
        AttackResolver,
        AbilityCheckResolver,
        SavingThrowResolver,
        DashResolver,
        DodgeResolver,
        DisengageResolver,
        HelpResolver,
        HideResolver,
        MoveResolver,
        ReadyResolver,
        SearchResolver,
        UseItemResolver,
        StabilizeResolver,
        GrappleResolver,
        ShoveResolver,
        EscapeResolver,
        UnequipArmorResolver,
        SpellCastResolver,
        BreathWeaponResolver,
    )


_RESOLVER_CLASSES: tuple[type[ActionResolver], ...] = _resolver_classes()


def _resolver_map() -> dict[ActionType, str]:
    resolvers = {
        resolver.action_type: resolver.__name__ for resolver in _RESOLVER_CLASSES
    }
    # `readied_attack` reuses the AttackResolver instance on the reaction
    # path, like `opportunity_attack` (reaction-economy design §2.3).
    resolvers[ActionType.READIED_ATTACK] = "AttackResolver"
    return resolvers


def _actions_section() -> list[str]:
    resolvers = _resolver_map()
    lines = [
        "## Actions",
        "",
        "Every `ActionType` member and the resolver that owns it. All 21 members",
        "resolve; none is deferred. `move` spends the turn's movement budget, not",
        "the action pool (R3 spec §1), and resolves through `MoveResolver`",
        "(Bridge design §3). `opportunity_attack` resolves through the same",
        "`AttackResolver` instance as `attack` (reaction-economy design §2.2).",
        "",
        "| ActionType | Resolver |",
        "|---|---|",
    ]
    for member in ActionType:
        if member is ActionType.MOVE:
            lines.append(
                "| move | MoveResolver (SRD deviation: path-independent "
                "straight-line cost, no line-of-path check) |"
            )
        elif member is ActionType.OPPORTUNITY_ATTACK:
            lines.append(
                "| opportunity_attack | AttackResolver "
                "(shared instance; reaction-economy design §2.2) |"
            )
        elif member is ActionType.READIED_ATTACK:
            lines.append(
                "| readied_attack | AttackResolver "
                "(shared instance; reaction-economy design §2.3) |"
            )
        else:
            lines.append(f"| {member.value} | {resolvers[member]} |")
    return lines


# --- conditions ----------------------------------------------------------------


def _conditions_section() -> list[str]:
    implemented = {member.value for member in ConditionType}
    # `exhaustion` is covered by the `exhausted` level-keyed track
    # (EXHAUSTION_EFFECTS), so it does not count as a gap.
    missing = [
        name
        for name in SRD_CONDITIONS
        if name not in implemented
        and not (name == "exhaustion" and "exhausted" in implemented)
    ]
    lines = [
        "## Conditions",
        "",
        f"Implemented: {len(implemented)} of the {len(SRD_CONDITIONS)} SRD 5.2 "
        "conditions (SRD 5.2, Appendix A).",
        "",
        "Implemented: " + ", ".join(sorted(implemented)) + ".",
        "",
        (
            "Not implemented: " + ", ".join(missing) + "."
            if missing
            else "Not implemented: none — the SRD 5.2 condition list is fully covered."
        ),
        "`charmed` gates attacks and spell attacks at the charmer; `exhaustion`",
        "is implemented as a level-keyed track (EXHAUSTION_EFFECTS) resolving",
        "at its SRD 5.2 points, so its row lives outside the single-row table",
        "counted above.",
    ]
    return lines


# --- skills --------------------------------------------------------------------


def _skills_section() -> list[str]:
    implemented = {member.value for member in SkillType}
    missing = [name for name in SRD_SKILLS if name not in implemented]
    lines = [
        "## Skills",
        "",
        f"Implemented: {len(implemented)} of the {len(SRD_SKILLS)} SRD 5.2 "
        "skills (SRD 5.2, ch. 2 ability checks).",
        "",
        "Implemented: " + ", ".join(sorted(implemented)) + ".",
    ]
    if missing:
        lines.append("Not implemented: " + ", ".join(missing) + ".")
    else:
        lines.append("Not implemented: none — the SRD 5.2 skill list is fully covered.")
    return lines


# --- classes -------------------------------------------------------------------

# Shipped class features (R8): the conformance suite pins each of these.
_CLASS_FEATURES: dict[CharacterClass, str] = {
    CharacterClass.FIGHTER: ("Extra Attack at levels 5, 11, and 17 (two, three, then four attacks)"),
    CharacterClass.ROGUE: (
        "Sneak Attack dice (ceil(level/2)d6), advantage-only trigger (documented deviation)"
    ),
    CharacterClass.WIZARD: (
        "full-caster spellcasting (slots, DC/attack, upcast, concentration, AoE templates)"
    ),
    CharacterClass.CLERIC: (
        "full-caster spellcasting (slots, DC/attack, upcast, concentration, AoE templates)"
    ),
}


def _classes_section(ruleset: TomlRuleset) -> list[str]:
    lines = [
        "## Classes",
        "",
        "Supported classes and the features shipped for each (pinned by the R8",
        "progression conformance cases).",
        "",
    ]
    for class_id in (member.value for member in CharacterClass):
        data: ClassData = ruleset.character_class(class_id)
        features = _CLASS_FEATURES[CharacterClass(class_id)]
        if data.caster_type == "none":
            features += "; no spellcasting (caster_type 'none')"
        else:
            features += (
                f"; caster_type '{data.caster_type}' "
                f"({data.spellcasting_ability}-based preparation '{data.preparation}')"
            )
        lines.append(f"- **{data.name}** (`{class_id}`): {features}.")
    return lines


# --- spells --------------------------------------------------------------------

# The vocabulary gap each deferred-reason bucket represents (R9 curation).
_DEFERRED_GAPS: dict[str, str] = {
    "effect is not in implemented vocabulary": (
        "the spell's mechanical effect has no implemented effect verb"
    ),
    "effect not in implemented vocabulary": (
        "the spell's mechanical effect has no implemented effect verb"
    ),
    "condition or forced behavior is not in implemented vocabulary": (
        "the condition or forced behavior it applies is outside the condition registry"
    ),
    "wall or barrier template is not in implemented vocabulary": (
        "no wall/barrier template that creates blocking terrain"
    ),
    "summoning a creature or object is not in implemented vocabulary": (
        "no runtime creature/object summoning"
    ),
    "raising or creating undead is not in implemented vocabulary": (
        "no undead creation (a summoning gap plus an NPC-spawning gap)"
    ),
    "transformation or terrain change is not in implemented vocabulary": (
        "no polymorph-style transformation or terrain mutation"
    ),
    "travel or planar effect is not in implemented vocabulary": (
        "no travel/planar movement mechanics"
    ),
    "AC formula override is not in implemented vocabulary": (
        "no AC-replacement or formula-override effect"
    ),
    "bespoke buff effect is not in implemented vocabulary": (
        "the spell's bespoke buff semantics exceed the flat AC/speed buff layer"
    ),
    "bespoke spell semantics are not in implemented vocabulary": (
        "the spell's bespoke semantics need a dedicated resolver"
    ),
    "enemy roll-penalty debuff is not in implemented vocabulary": (
        "no debuff that penalizes a hostile creature's rolls"
    ),
    "flat no-dice healing is not in implemented vocabulary": (
        "no flat, non-dice healing effect"
    ),
    "max-HP or temporary-HP change is not in implemented vocabulary": (
        "no maximum-HP or temporary-HP modification"
    ),
    "movement modifier buff is not in implemented vocabulary": (
        "no movement-distance modifier buff (for example, a jump-distance bonus)"
    ),
    "multi-area template placement is not in implemented vocabulary": (
        "no single cast placing multiple AoE templates"
    ),
    "out-of-combat or ritual utility is not in implemented vocabulary": (
        "no out-of-combat or ritual utility effect"
    ),
    "protective ward or forced-target effect is not in implemented vocabulary": (
        "no protective ward that forces attackers to target another creature"
    ),
    "resistance or immunity buff is not in implemented vocabulary": (
        "no damage-resistance or condition-immunity buff layer"
    ),
    "sustained effect is not in implemented vocabulary": (
        "no round-over-round sustained effect (repositioning or re-resolution)"
    ),
    "sustained illusion is not in implemented vocabulary": (
        "no sustained, controllable illusion"
    ),
    "vision or sense effect is not in implemented vocabulary": (
        "no vision or sense enhancement or detection effects"
    ),
    "vision-blocking or light-level effect is not in implemented vocabulary": (
        "no vision-blocking or light-level effect on the map"
    ),
}


def _spells_section(ruleset: TomlRuleset) -> list[str]:
    active, deferred = spell_coverage(ruleset)
    deferred_spells: list[SpellData] = [
        spell for spell in ruleset.spells().values() if spell.is_deferred
    ]
    buckets = Counter(spell.deferred_reason for spell in deferred_spells)
    lines = [
        "## Spells",
        "",
        f"The registry holds {active} active and {deferred} deferred spells "
        f"({active + deferred} total); the SRD 5.2 wizard/cleric list is the "
        "only spell data shipped. Deferred spells are uncastable; each carries",
        "a `deferred_reason` naming the engine vocabulary gap it waits on.",
        "",
        "Deferred spells by first deferred reason:",
        "",
        "| Reason | Count | Vocabulary gap |",
        "|---|---|---|",
    ]
    for reason in sorted(buckets):
        gap = _DEFERRED_GAPS.get(reason, "unmapped vocabulary gap")
        lines.append(f"| {reason} | {buckets[reason]} | {gap} |")
    return lines


# --- documented deviations (spec §3 register, extended by R9 tasks) -------------

_DEVIATIONS: tuple[str, ...] = (
    '- "creatures of your choice" AoE targeting resolves to'
    " everyone-but-caster, with per-creature independent damage rolls"
    " (R9 Task 6);",
    "- thunderwave's cube anchors east by default (R9 Task 4);",
    "- magic missile rolls one damage roll for all darts, not one per dart (R9);",
    '- corner-touch exemption in `_cell_blocks` vs the "no corner-peeking"'
    " template docstring (R9 Task 4);",
    "- petrified's narrative clauses (weight multiplied by 10 and aging"
    " stops) have no mechanical substrate and are not modeled (row 32);",
    "- flesh_to_stone's initial-save speed-0 rider and the Magic-action retry"
    " clause are not modeled: a staged target gets one end-of-turn save per"
    " turn (row 32);",
    "- a committed petrification persists until removed: breaking concentration"
    " frees a staged-but-uncommitted target, not one already petrified"
    " (row 32);",
    "- even line widths and origin-walled sphere/cube asymmetry are pinned by"
    " the property cases rather than left ambiguous (R9 Task 4);",
    "- paralyzed/stunned STR/DEX save auto-fail is unreachable through public entry points (R4);",
    "- unarmored AC is the authored statblock state, not a computed 10 + Dex"
    " (R7); armored AC is data-driven from armor.toml (row 28);",
    "- Sneak Attack triggers only on advantage-mode hits, not on the"
    " other-adjacent-enemy rule (R8);",
    "- charmed's \"charmer has advantage on social interaction checks with the"
    " target\" is deferred: no check-with-target vocabulary exists (row 27);",
    "- charmed's narrative text (the charmer can't hear the charmed creature's"
    " telepathy and the like) has no mechanical substrate and is not modeled"
    " (row 27);",
    "- exhaustion levels 1 and 3's saving-throw half and level 4's hit-point"
    " maximum halved are deferred: no partial-speed, save-mode, or hp-max"
    " vocabulary exists (row 27);",
    "- level-6 death at application is the only exhaustion transition shipped;"
    " no forced-march or food-and-water rule advances levels in play (row 27);",
    "- reaction economy (row 29) now uses weapon reach for opportunity attacks"
    " (one attack per reaction; Extra Attack does not apply) and raises no"
    " trigger for a hidden mover; readied triggers and the reaction spells"
    " shield, counterspell, and feather_fall are live (reaction-economy"
    " completion);",
    "- haste's extra-Attack rider is not modeled: the buff grants +2 AC and"
    " doubled speed only (row 30);",
    "- haste's detrimental end is deferred: the spell stays active until"
    " concentration breaks or its duration expires, with no lethargy round"
    " afterwards (row 30);",
    "- chain_lightning's jump geometry is not modeled: four targets take"
    " independent saves at the same DC chosen by the caster rather than the"
    " bolt bouncing from the primary target (row 30);",
    "- cylinder AoE templates have no height: on the 2D grid a cylinder is its"
    " radius disc with no vertical extension (row 30);",
    "- ice_storm's split damage is simplified to its primary type: 2d8"
    " bludgeoning is rolled and the 2d6 cold is omitted (row 30);",
    "- prayer_of_healing's 10-minute casting time is modeled as an action: the"
    " casting-time vocabulary has no long-cast value (row 30);",
    "- scorching_ray and chain_lightning scale damage dice by slot level on"
    " upcast; SRD 5.2 upcasting adds rays (scorching_ray) or targets"
    " (chain_lightning) instead (row 30);",
    "- invisibility ends when the target makes an attack roll or casts a spell"
    " (breaking the caster's concentration with reason `spell_ended`) rather"
    " than on any damage roll; greater_invisibility ignores both triggers"
    " (effect-modifier layer);",
    "- freedom_of_movement sets `ignores_difficult_terrain` but the engine"
    " has no difficult-terrain movement model, so the flag has no consult"
    " site; its auto-escape from grapples is not modeled and the existing"
    " Escape action applies (effect-modifier layer);",
    "- protection_from_evil (protection_from_evil_and_good) gives creature"
    " types from the SRD list disadvantage on attack rolls against the target"
    " and blocks charm/frightened only; the SRD possession/dominate clause is"
    " not modeled (effect-modifier layer);",
    "- guidance and resistance apply their d4 to the target's next ability"
    " check or saving throw respectively and then remove the effect; the SRD"
    " choice of skill for guidance and damage type for resistance is not"
    " modeled (effect-modifier layer);",
    "- enlarge_reduce targets allies only (buff validation) and does not model"
    " size categories; enlarge applies STR check/save advantage and +1d4"
    " weapon/spell-attack damage, reduce the inverse (effect-modifier layer);",
    "- magic_weapon follows the SRD 5.2 upcast schedule (+1 at 2nd, +2 at"
    " 3rd-5th, +3 at 6th+) and its attack/damage bonus is shared through the"
    " effect lookup by spell attacks as well as weapon attacks"
    " (effect-modifier layer);",
    "- warding_bond's 60-ft separation is checked at damage and consult time,"
    " not on movement; the transferred damage is untyped, ignores the caster's"
    " resistances, and does not chain to further warding bonds"
    " (effect-modifier layer);",
    "- ray_of_enfeeblement applies STR-attack disadvantage only on a failed"
    " save; the SRD 2024 success-side clause is not modeled"
    " (effect-modifier layer);",
    "- beacon_of_hope's allies-within-30-ft aura is attached to all living"
    " same-side creatures at cast time and filtered by range at consult time"
    " (30 ft per shipped row); without a board range cannot be measured and"
    " effects stay active (effect-modifier layer);",
    "- fire_shield resists the chosen type and retaliates with 2d8 of the"
    " other type on a melee hit; a melee-range weapon (range <= 5 ft) counts"
    " as within 5 ft when no board is present (effect-modifier layer);",
    "- mirror_image applies to spell attack hits as well as weapon attack"
    " hits; a redirected hit records AttackResolved as a miss without a"
    " critical (effect-modifier layer);",
    "- sanctuary forces a WIS save before weapon and spell attack rolls only;"
    " save-based/area spells and auto-damage bypass it, and the SRD clause"
    " ending the spell when the warded creature attacks or casts is not"
    " modeled (effect-modifier layer);",
    "- jump is modeled as spending 10 ft of movement for one move of up to"
    " 30 ft once per turn; normal moves within budget do not consume it and"
    " speed 0 blocks it (effect-modifier layer);",
    "- true_strike makes one equipped-weapon attack using the casting ability"
    " with fixed radiant damage and cantrip scaling of 0/1d6/2d6/3d6 extra"
    " radiant dice at levels 1/5/11/17 (effect-modifier layer);",
    "- dragons_breath grants a 15-ft cone breath action that costs the action"
    " (not a bonus action), deals fixed fire damage equal to the effect's"
    " stored d6 count, and uses the caster's spell save DC captured at cast"
    " time; the cone also affects allies (effect-modifier layer);",
    "- bane requires three targets (all-or-nothing multi-target validation) and"
    " subtracts a rolled d4 from attack rolls and saving throws until"
    " concentration ends (effect-modifier layer);",
    "- death_ward clamps the triggering DamageApplied event to the damage"
    " actually taken (HP ends at 1) and records"
    " SpellEffectApplied(kind='death_ward_triggered') afterwards"
    " (effect-modifier layer);",
    "- bane's save penalty die is not subtracted from death saving throws:"
    " a dying bane'd combatant rolls death saves without the penalty die"
    " while bless's d4 still applies (effect-modifier layer);",
    "- concentration effects do not expire at their spell's duration: a"
    " concentration effect keeps `rounds_remaining = None` and lasts while"
    " concentration holds, even past the row's duration_rounds"
    " (effect-modifier layer);",
    "- the stabilize check is a flat Wisdom check: Medicine proficiency and"
    " effect check modifiers such as guidance's d4 or check advantage are"
    " not applied (effect-modifier layer);",
    "- the breath weapon's cone origin is accepted from the proposal when in"
    " bounds, not pinned to the breather's square (effect-modifier layer).",
    "- `mass_heal`'s 700-point pool is allocated to the named targets in proposal"
    " order up to each target's missing Hit Points; the caster's chosen division"
    " is not modeled.",
    "- `power_word_heal`'s Prone reaction stand-up is not modeled; the target"
    " stays Prone.",
    "- `aid` targets are restricted to the caster's side, and its 8-hour bonus is"
    " combat-scoped: it ends when combat ends or after its duration ticks out.",
    "- `regenerate`'s one-hour riders (advantage on saves to avoid/end the six"
    " conditions, the first drop to 0 becoming 1, and instant-death negation) are"
    " not modeled; only the 4d8+15 immediate healing ships.",
    "- `revivify`, `resurrection` and `true_resurrection` ignore the"
    " time-since-death limits and the old-age and missing-body clauses; a dead"
    " target on the board is revivable regardless of elapsed rounds.",
    "- `resurrection`'s -4 penalty to D20 Tests and its long-rest decay are not"
    " modeled; `true_resurrection` has no replacement-body clause.",
    "- `raise_dead`'s one-hour casting time is modeled as an action and its"
    " ten-day limit and willingness clause are not modeled; its poison"
    " neutralization is the `poisoned` end only.",
    "- `resurrection`'s and `true_resurrection`'s one-hour casting times are"
    " modeled as actions (like `prayer_of_healing`'s 10-minute cast).",
    "- `resurrection` and `true_resurrection` have no disease, magical-contagion"
    " or curse vocabulary: only `poisoned` is ended on revival.",
    "- `remove_curse` succeeds as a recorded no-op: the engine has no curse,"
    " cursed-item or attunement state.",
    "- `greater_restoration` has no Hit-Point-maximum-reduction vocabulary: it"
    " removes one exhaustion level, `charmed`, or `petrified`.",
    "- `lesser_restoration` and `greater_restoration` end one condition per cast;"
    " without a `condition_choice` the first present condition in the row's"
    " `ends_conditions` order is ended, and a cast with no removable condition is"
    " rejected before the slot is spent.",
    "- `false_life`'s 1-hour duration is not ticked; temporary Hit Points persist"
    " until consumed or a long rest, and the SRD keep-or-replace choice is pinned"
    " to keeping the larger pool.",
    "- Revive spells clear the dead marker and restore HP, but do not reverse XP"
    " already awarded at death.",
    "- `spells.toml` rows list only the shipped cleric/wizard classes until the"
    " class framework (row 48) completes the SRD class lists.",
    "- Material components (diamonds, prayer wheel, white cloth, alcohol) are"
    " out of scope programme-wide; no component data exists.",
    "- readied-action vocabulary is intentionally narrow: triggers are only"
    " `hostile_enters_reach` and `hostile_leaves_reach` and the only response"
    " is `weapon_attack`; readied spells (with concentration), readied"
    " movement, release-object, arbitrary/DM triggers, and responses to"
    " non-movement events are deferred, and legacy free-text triggers remain"
    " stored but never fire (reaction-economy completion);",
    "- readied triggers fire only on grid `move`, not on forced movement from"
    " spell pushes; visibility requires `line_of_sight` on a board (a hidden"
    " mover suppresses the trigger) and the trigger ignores Disengage"
    " (reaction-economy completion);",
    "- counterspell has no component data: every non-reaction cast is"
    " counterable, only opposing-side creatures are offered the reaction"
    " (same-side/ally counterspell is not offered), and a counterspell"
    " cannot be counterspelled (single-level window, no recursion); on a"
    " failed save the caster's action/bonus action/reaction is wasted and"
    " its slot is not expended, while a made save leaves the counterspell's"
    " slot and reaction spent (reaction-economy completion);",
    "- shield triggers only on an attack-roll hit (weapon attacks including"
    " True Strike's weapon attack, and spell attacks) or on Magic Missile"
    " targeting the caster: +5 AC applies to the triggering attack (a natural"
    " 20 still hits), a shield effect is not re-offered while already active,"
    " and taking shield against Magic Missile negates that cast's damage to"
    " the warded target (reaction-economy completion);",
    "- feather_fall has no vertical or falling model: the reaction exists"
    " only through `CombatEngine.raise_fall_trigger` (no rule calls it yet),"
    " the effect is a 10-round marker on up to five targets, and descent"
    " rate, landing on feet, and fall-damage prevention are not modeled"
    " (reaction-economy completion);",
    "- reach is a property of the equipped melee weapon (`reach_ft`, 10 ft"
    " for the shipped glaive/halberd/pike/whip rows): unarmed reach is 5 ft,"
    " the shipped goblin/orc statblocks keep their 5 ft weapons, and the"
    " path-independent straight-line movement deviation from row 29 is"
    " unchanged (a hop through reach without ending outside it does not"
    " provoke) (reaction-economy completion);",
    "- nested reaction windows are suppressed while a suspension is active:"
    " an older pending trigger answered mid-suspension resolves without"
    " opening its own shield/counterspell window, and the outer suspension"
    " survives by trigger identity (reaction-economy completion);",
    "- no new AI capability beyond reaction decisions is added: enemy and"
    " party agent reaction prompts use the existing structured decision"
    " pipeline with the same deterministic decline fallback; a human"
    " reaction has no timeout, so combat stays suspended until answered or"
    " declined, and out-of-combat reaction casting, material components,"
    " class-list completion (row 48), and fall/vertical physics are out of"
    " scope (reaction-economy completion);",
    "- mobility spells use the 2D grid with no vertical axis: `fly`,"
    " `levitate`, `spider_climb` and `reverse_gravity` record movement modes"
    " and `speed_zero` only; altitude, ceiling collision, falling/fall"
    " damage, prone landing, wall/ceiling traversal and difficult terrain are"
    " not modeled (row 36);",
    "- `fly`'s concentration end does not drop a flying target (no altitude to"
    " fall from); its upcast speed scaling and the fly speed's use for"
    " movement and Dash are modeled, but flight never bypasses walls or"
    " occupied squares (row 36);",
    "- `levitate` targets one creature with a CON save through `save_buff`:"
    " willing-target waivers/self-levitation, the 500-lb limit, the 20-ft"
    " altitude change and the push/pull-along-a-surface clause are not"
    " modeled; a suspended creature simply has speed 0 while concentration"
    " holds (row 36);",
    "- `spider_climb`'s extra target per slot above 2 is not modeled (the row"
    " upcasts nothing); climb speed equals walking speed on the 2D grid"
    " (row 36);",
    "- `misty_step` and `dimension_door` teleport only to in-bounds,"
    " unoccupied, non-wall board squares; `dimension_door`'s"
    " describe/visualise (no-sight) destinations are restricted to board"
    " squares, a carried creature lands on the first unoccupied square within"
    " 5 ft of the destination in Square sort order instead of sharing the"
    " square, and objects/weight limits are not modeled (row 36);",
    "- `blink`'s Ethereal Plane is a `Combat.vanished` flag: the vanished"
    " creature cannot target or be targeted by attacks/spells and provokes no"
    " opportunity attacks; its 60-ft grey-shaded vision and plane-perception"
    " clauses are not modeled; tie-breaks for the return square use distance"
    " then Square sort order (not a random choice), and if no unoccupied"
    " square exists the return is deferred (row 36);",
    "- `reverse_gravity` affects everyone in the `cylinder(50)` except the"
    " caster (existing AoE convention), models \"falls upward\" as speed 0 for"
    " failed DEX saves, and does not model upward movement, ceiling"
    " collisions or falling damage when the spell ends (row 36);",
    "- `telekinesis` resolves once at cast as a Strength saving throw and"
    " holds the target Restrained while concentration lasts (not \"until the"
    " end of your next turn\"); the 30-ft move is a deterministic push"
    " directly away from the caster (collision-clipped), the per-turn repeat"
    " Magic action and target-switching are not modeled, and the"
    " object/worn-object clause (spellcasting-ability contest with a bearer's"
    " Strength check) has no object entities and is unreachable (row 36);",
    "- `floating_disk`, `rope_trick` and `knock` are deterministic recorded"
    " utility outcomes (`SpellEffectApplied(kind=\"utility\")`): no disk,"
    " rope, extradimensional space, lock/door object or sound is created;"
    " `knock`'s nonmagical/Arcane Lock unlock clauses and 300-ft sound are"
    " not modeled (row 36);",
    "- the rows list only the shipped wizard class until the class framework"
    " (row 48) completes the SRD class lists; material components are"
    " programme-wide out of scope (row 36);",
)


def _deviations_section() -> list[str]:
    return [
        "## Documented deviations",
        "",
        "SRD 5.2 deviations the R1-R9 programmes, the Part IV closure plans,"
        " the effect-modifier layer, the reaction-economy completion, and the"
        " mobility-and-teleport row 36 deliberately shipped, pinned by the"
        " conformance suite (R10 spec §3)."
        " The report documents them rather than hides them:",
        "",
        *_DEVIATIONS,
    ]


# --- the report ----------------------------------------------------------------


def build_coverage_report(ruleset: TomlRuleset) -> str:
    """Render the deterministic rules-coverage report (R10 spec §5)."""
    sections = [
        "# Rules coverage — dnd5e-srd-5.2",
        "",
        "Generated by `src/infrastructure/rules/coverage_report.py` (R10 spec §5).",
        "Regenerating must reproduce this file byte-for-byte; the freshness test",
        "(`tests/docs/test_rules_coverage.py`) enforces it.",
        "",
        *_actions_section(),
        "",
        *_conditions_section(),
        "",
        *_skills_section(),
        "",
        *_classes_section(ruleset),
        "",
        *_spells_section(ruleset),
        "",
        *_deviations_section(),
        "",
    ]
    return "\n".join(sections)
