# Reaction Economy — design

Programme: Part IV Backlog Resumption, row 29 (`reaction-economy` — Reaction
pool, opportunity attacks, reaction trigger wiring).

Authorities: `docs/superpowers/plans/README.md` (Part IV ordering), the R3
actions design (`2026-10-07-rules-core-r3-actions-design.md` — §1 deferred
"opportunity attack" explicitly), the R1 grid design, the R10 conformance
suite (standing gate), SRD 5.2 ch. 9 "Reactions" and "Opportunity Attacks"
(CC-BY-4.0).

## 1. Scope

Wire the last unfinished piece of R3's action economy: a real per-combatant
reaction pool and the one reaction trigger R3 deferred — the opportunity
attack. After this, an agent that moves out of an enemy's melee reach can be
attacked by that enemy, through the normal decision pipeline.

Out of scope (documented, deferred):

- **Readied-action triggers.** `ActionType.READY` exists and `ReadiedAction`
  records the mark, but the trigger vocabulary (arbitrary conditions the
  agent names) is open-ended. The pool this design builds is shared
  infrastructure readied actions will consume later; the trigger matching is
  not built here.
- **Reaction spells.** `data/rules/.../spells.toml` has no reaction-casting
  spell in play; the R9 casting table already reserves the `"reaction"`
  action value ("waits for a reaction pool" — `spell_cast.py:124`), so
  wiring one later is a data change plus a dispatch case, not new machinery.
- **Weapon reach > 5 ft.** `weapons.toml` carries no `reach` property; every
  melee weapon in play has `range_ft = 5`. This design defines the OA reach
  as a flat 5 ft (SRD: "within 5 feet of you"); a future `reach` weapon
  property extends the helper without touching callers.
- **Other reaction triggers** (making an OA against a creature that casts a
  spell within reach, mounted combat, etc.).
- **Human-held reactions via the web UI.** Pending reactions surface in the
  game view; a human player's decision path reuses
  `GameService.submit_reaction` exactly like the AI path. No new UI is built.

## 2. Design

### 2.1 Per-combatant reaction pool

Today `ActionEconomy.reaction_taken` is a *turn* pool: it lives on the single
shared `combat.economy`, is rebuilt at every `advance_turn`
(`engine.py:310`), and nothing spends it. SRD 5.2 gives each combatant **one
reaction per round, taken on someone else's turn**. A single shared economy
object cannot express that, so the pool moves to `Combat`:

```python
# Combat (state.py)
reaction_used: set[CharacterId] = field(default_factory=set)
pending_reactions: list[OpportunityAttackTrigger] = field(default_factory=list)
```

- `Combat.can_take_reaction(character_id) -> bool` — true while the id is
  not in `reaction_used` and the character is not defeated.
- `Combat.spend_reaction(character_id) -> None` — raises
  `ActionNotAvailableError` if already spent.
- Reset point: `CombatEngine.advance_turn` clears the *actor's own* entry
  when their turn starts (alongside `clear_turn_effects`). This matches the
  SRD round model: a combatant who reacts during round N on someone else's
  turn gets the reaction back at the start of their next turn (round N+1);
  they cannot react again until then.
- `ActionEconomy.reaction_taken` is removed. Its only consumer is the
  conformance economy test (§3), which this programme updates. The
  `ActionCategory.REACTION` branch in `ActionEconomy.use` /
  `can_take_action` is deleted with it — after this change no turn-scoped
  pool answers for reactions, and `ACTION_CATEGORY` gains a REACTION member
  (§2.2), so leaving the branch would silently double-count.

`OpportunityAttackTrigger` (new frozen dataclass, `domain/combat/state.py`):

```python
@dataclass(frozen=True)
class OpportunityAttackTrigger:
    mover_id: CharacterId      # the combatant who left reach
    enemy_id: CharacterId      # the combatant entitled to the reaction
    from_square: Square
    to_square: Square
```

### 2.2 New action type

`ActionType.OPPORTUNITY_ATTACK = "opportunity_attack"`, category REACTION in
`ACTION_CATEGORY`. New proposal (frozen, `base.py`, subclassing
`AttackProposal` so the resolver's attack plumbing is reused):

```python
@dataclass(frozen=True)
class OpportunityAttackProposal(AttackProposal):
    @property
    def action_type(self) -> ActionType:
        return ActionType.OPPORTUNITY_ATTACK
```

No new resolver class: `AttackResolver` resolves it. The engine's
registration maps both `ActionType.ATTACK` and
`ActionType.OPPORTUNITY_ATTACK` to the same `AttackResolver` instance.

### 2.3 Reaction validation path

`validate_turn` rejects any proposal whose actor is not the active actor
(`not_your_turn`, `protocol.py:52`). A reaction is by definition taken on
someone else's turn, so the shared pre-check gains one parameter:

```python
def validate_turn(game, combat, proposal, category=None, *, reaction: bool = False) -> ValidationResult
```

When `reaction=True` the active-actor check is replaced by:

- combat is active;
- the actor exists, is not defeated and is not the mover themselves;
- no `blocks_actions` condition (an incapacitated combatant cannot react —
  SRD);
- `combat.can_take_reaction(proposal.actor_id)` (else
  `ActionNotAvailableError` → `action_unavailable`);
- the actor's side differs from the mover's (the trigger already guarantees
  this; the check is cheap insurance).

`AttackResolver.validate` gains a `reaction: bool = False` parameter
forwarded to `validate_turn`; everything else (weapon equipped, hostile
target, in reach, line of sight, cover) is identical — an OA is just an
attack. The engine's `resolve`/`validate` pass `reaction=True` for
`OPPORTUNITY_ATTACK`. The reaction pool is spent only on a *successful*
resolve, after validation, next to where the action pool is spent.

### 2.4 The trigger (MoveResolver hook)

`MoveResolver.resolve` already computes the mover's old square, the
destination, and the distance. After the move succeeds (position updated,
`Moved` recorded), it scans the *other* sides' positioned combatants:

for each hostile enemy E with a position, not defeated, not incapacitated:

- within reach before: `distance_ft(old_square, E.square) <= 5`
- outside reach after: `distance_ft(new_square, E.square) > 5`
- the mover is not in `combat.disengaging`

then append `OpportunityAttackTrigger(mover_id, enemy_id, old, new)` to
`combat.pending_reactions` and record the event
`OpportunityAttackTriggered` (§2.5). Notes:

- The straight-line distance model is the standing R3 deviation: a hop that
  "passes through" reach and out again in one proposal (e.g. a 10 ft hop
  from one side of an enemy to the other, both squares out of reach) does
  not trigger. This is the same deviation the cost model already carries
  (`move.py` docstring); a future path-aware movement replaces the trigger
  computation without touching callers.
- Disengage is the existing turn-scoped set; the SRD's "without Disengaging"
  condition is exactly `mover_id not in combat.disengaging`. (The teleport
  note in the task brief: there is no teleport vocabulary in the codebase —
  movement is the only way to change squares — so movement is the only
  hook, as instructed.)
- The trigger is appended, never auto-resolved. The domain decides *whether
  the reaction is available*; the application layer decides *who answers
  it*; the agent decides *whether to take it* (§2.6).
- Multiple enemies leaving reach of multiple hostiles in one move produce
  multiple triggers, one per enemy, appended in `combat.positions`
  iteration order (deterministic).

### 2.5 Events (CLAUDE.md §12 — past tense)

Two new event types in `domain/events/events.py`:

```python
class OpportunityAttackTriggered(BaseEvent):
    mover_id: CharacterId
    enemy_id: CharacterId
    from_square: Square
    to_square: Square

class OpportunityAttackDeclined(BaseEvent):
    enemy_id: CharacterId
    mover_id: CharacterId
```

The resolution itself reuses the existing `AttackResolved` /
`DamageApplied` / `CharacterDefeated` chain (an OA *is* an attack); a
rejected OA proposal records the existing `ActionRejected` with
`action_type = "opportunity_attack"`. No `OpportunityAttackResolved` event
is added: the attack chain already records what happened, and a duplicate
event would say it twice.

### 2.6 Trigger wiring — agents are asked, never auto-executed

Flow after a legal move resolves:

```text
MoveResolver.resolve
    ↓ appends OpportunityAttackTrigger + OpportunityAttackTriggered
GameService.submit_action (after engine.resolve returns valid)
    ↓ drains combat.pending_reactions
for each trigger:
    enemy is AI-controlled?
        yes → ReactionTurnService.decide(game, combat, trigger)
                  ↓ builds a ReactionContext (enemy's view of the mover)
                  ↓ CharacterAgent decides: "opportunity_attack" or "decline"
                  ↓ on model error / invalid decision / retries exhausted:
                      deterministic fallback = DECLINE (no attack)
        no  → stays in combat.pending_reactions, surfaced in the view
    proposal = OpportunityAttackProposal(actor=enemy, target=mover)
    engine.resolve(game, combat, proposal, collector)   # reaction=True path
    pop the trigger from pending_reactions either way
```

Key decisions:

- **Decline is the default.** SRD: "you can make an opportunity attack" —
  taking it is optional. The deterministic fallback policy is therefore
  *decline and record `OpportunityAttackDeclined`*: a model failure must
  never auto-execute an attack (CLAUDE.md §28, §66 — a poor AI decision
  must not change game mechanics, and the safest no-op is not attacking).
  The fallback is deterministic, free, and needs no dice.
- **The agent pipeline is the only path to "attack".** The reaction decision
  goes through the same `CharacterAgent` structured-output pipeline
  (`DECISION_SCHEMA` gains an `"opportunity_attack"` action_type with the
  mover as target; the mapper builds the proposal from the
  `ReactionContext`, never from raw model text). Invalid or unsupported
  decisions retry within the existing configurable retry count, then fall
  back to decline.
- **Draining is atomic per trigger and ordered.** Triggers are processed in
  the order appended; each is popped after its decision (attack or decline)
  so a crash mid-chain cannot replay a spent reaction. If the mover's own
  side wins/ends combat mid-chain, remaining triggers are discarded.
- **Enemy chain integration.** `_run_enemy_chain` already loops AI enemies
  after an action; the reaction loop slots into
  `GameService.submit_action` immediately after `engine.resolve` succeeds
  for a move, before the turn advances, so the mover's own turn continues
  with the OA already resolved (matching table order: the OA interrupts the
  move).

### 2.7 Application surface

- `SubmitReactionCommand(game_id, actor_id, take: bool)` +
  `GameService.submit_reaction(command) -> TurnReport` — the human/AI
  answer to a pending trigger for the *asking* combatant; validates the
  actor owns the oldest pending reaction, builds the proposal (take) or
  records the decline, resolves, pops the trigger.
- `GameView` gains `pending_reactions: list[PendingReactionView]`
  (`enemy_id`, `mover_id`, message) so the CLI/API can show "Goblin-1 may
  make an opportunity attack against you".
- `application/agents/reaction_service.py`: `ReactionTurnService.decide(...)`
  — builds the reaction context (reuse `perception.build_perception` for the
  enemy's view; the mover brief is `OpponentBrief`-shaped), runs the agent
  decision loop (same retry/fallback shape as `AgentTurnService`), returns
  the `OpportunityAttackProposal` or `None` (decline). It never touches
  state directly; it returns a proposal and `GameService` resolves it.

### 2.8 Determinism & purity

- The trigger scan is a pure function of positions, sides, disengaging, and
  the 5 ft reach — no dice, no LLM. Seeded determinism is untouched: the
  only new rolls are the OA attack rolls inside the existing
  `AttackResolver` (seeded `DiceRoller`).
- Domain purity: everything above lives in `domain/` (state, resolvers,
  events) or `application/` (wiring, agent service). No FastAPI/Rich/
  provider import. `spell_cast.py`'s "waits for a reaction pool" comment
  becomes true.
- Roadmap-consistency tests: row 29 flips to Done in the plans README as
  part of the final task; the consistency tests pin structure, not dates.

## 3. Test plan (names are contracts)

- `tests/domain/test_opportunity_attack.py` (new):
  - `test_leaving_reach_appends_one_trigger_per_hostile_enemy`
  - `test_disengaging_move_raises_no_trigger`
  - `test_move_within_reach_raises_no_trigger`
  - `test_trigger_records_from_and_to_squares`
  - `test_reaction_pool_spends_once_per_round` (spend on A's turn; B's turn
    start does not restore it; the spender's own next turn start does)
  - `test_reaction_available_again_after_own_turn_starts`
  - `test_opportunity_attack_resolves_through_attack_chain` (reuses
    `AttackResolved`/`DamageApplied` events; reaction pool spent)
  - `test_second_reaction_same_round_is_rejected` (`action_unavailable`)
  - `test_incapacitated_enemy_raises_no_trigger`
  - `test_rejected_opportunity_attack_does_not_spend_reaction`
- `tests/conformance/test_actions_conformance.py` (update): the economy
  test's reaction assertions move from `combat.economy.reaction_taken` to
  the `Combat` pool; a new conformance block pins the SRD OA sentence
  (leave reach → trigger; disengage → none) in the seeded conformance scene.
- `tests/application/test_game_service.py` (extend):
  - `test_move_out_of_reach_surfaces_pending_reaction`
  - `test_submit_reaction_take_resolves_attack`
  - `test_submit_reaction_decline_records_declined_event`
  - `test_pending_reactions_cleared_when_combat_ends`
- `tests/application/agents/test_reaction_service.py` (new):
  - `test_agent_proposal_resolves_opportunity_attack` (FakeModelGateway)
  - `test_model_failure_falls_back_to_decline` (no attack, declined event)
  - `test_invalid_decision_retries_then_declines`
  - `test_agent_cannot_attack_a_non_mover_target` (schema mapper only
    offers the mover)

## 4. Errors

No new error types. Reuse `ActionNotAvailableError` (pool spent),
`InvalidActionError` (a reaction answered by the wrong combatant / no
pending trigger), `CombatNotActiveError`.
