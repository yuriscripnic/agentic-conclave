# tests/evaluation/test_runner.py
"""Runner end-to-end over offline scripted gateways (spec §4.3)."""

import re
from collections.abc import Callable, Mapping
from typing import Any

import pytest

import session.factory as factory_module
from ai.models.fake import FakeModelGateway
from ai.models.types import ModelRequest, ModelResponse, StructuredModelResponse
from evaluation import runner as runner_module
from evaluation.errors import EvaluationError
from evaluation.model import Scenario
from evaluation.runner import run_scenario
from evaluation.scenarios import get_scenario


def _rejection_scenario(*steps: str) -> Scenario:
    return Scenario(
        name="rejections",
        description="human actions the rules engine rejects deterministically",
        seed=42,
        steps=steps,
    )


def test_run_scenario_goblin_skirmish_offline() -> None:
    scenario = get_scenario("goblin-skirmish")

    result = run_scenario(scenario, seed=42, repeat=2, provider="fake")

    assert result.status == "ok"
    assert result.error is None
    assert len(result.runs) == 2
    assert result.runs[0].seed == 42
    assert result.runs[0].event_summaries  # a real fight happened
    assert result.runs[0].invocation_summaries  # gateway calls were recorded
    assert result.runs[0].party_messages  # scripted agents post chatter
    assert result.runs[0].turn_reports
    assert all(check.passed for check in result.checks)
    assert result.metrics["consistency_agreement"] == 1.0
    assert result.rejection_reasons == {}


def test_rejected_events_carry_action_type() -> None:
    scenario = _rejection_scenario("attack arin", "escape")

    result = run_scenario(scenario, seed=42, repeat=1, provider="fake")

    rejected = [
        event
        for event in result.runs[0].event_summaries
        if event.event_type == "action_rejected"
    ]
    assert [event.action_type for event in rejected] == ["attack", "escape"]
    assert all(
        event.action_type is None
        for event in result.runs[0].event_summaries
        if event.event_type != "action_rejected"
    )


def test_rejections_are_broken_down_by_action_type() -> None:
    scenario = _rejection_scenario("attack arin", "attack arin", "escape")

    result = run_scenario(scenario, seed=42, repeat=1, provider="fake")

    assert result.rejection_action_types == {"attack": 2, "escape": 1}
    assert result.rejection_reasons == {
        "invalid target": 2,
        "you are not grappled": 1,
    }


def test_run_scenario_is_reproducible_across_calls() -> None:
    scenario = get_scenario("goblin-skirmish")

    first = run_scenario(scenario, seed=42, repeat=1, provider="fake")
    second = run_scenario(scenario, seed=42, repeat=1, provider="fake")

    assert [event.event_type for event in first.runs[0].event_summaries] == [
        event.event_type for event in second.runs[0].event_summaries
    ]


def test_failing_run_reports_error_status(monkeypatch: pytest.MonkeyPatch) -> None:
    scenario = get_scenario("goblin-skirmish")

    def _boom(*args: object, **kwargs: object) -> object:
        raise RuntimeError("gateway exploded")

    monkeypatch.setattr(runner_module, "_run_once", _boom)

    result = run_scenario(scenario, seed=42, repeat=2, provider="fake")

    assert result.status == "error"
    assert "gateway exploded" in str(result.error)
    assert result.checks == ()


def test_unknown_provider_raises_evaluation_error() -> None:
    scenario = get_scenario("goblin-skirmish")

    with pytest.raises(EvaluationError, match="unknown provider"):
        run_scenario(scenario, seed=42, repeat=1, provider="ollama")


def test_repeat_below_one_raises_evaluation_error() -> None:
    scenario = get_scenario("goblin-skirmish")

    with pytest.raises(EvaluationError, match="repeat"):
        run_scenario(scenario, seed=42, repeat=0, provider="fake")


def test_runner_collects_agent_turn_summaries() -> None:
    scenario = get_scenario("goblin-skirmish")

    result = run_scenario(scenario, seed=42, repeat=1, provider="fake")

    turns = result.runs[0].turns
    assert turns
    assert {turn.actor_name for turn in turns} <= {"Brix", "Mira", "Sera"}
    assert all(turn.proposal_source in {"model", "fallback"} for turn in turns)
    assert all(turn.action_attempts >= 1 for turn in turns)
    assert all(turn.rejection_count >= 0 for turn in turns)
    assert all(turn.memory_retrieved >= 0 for turn in turns)
    assert all(
        not turn.accepted for turn in turns if turn.proposal_source == "fallback"
    )
    assert result.metrics["rule_adherence"] == pytest.approx(
        sum(1 for turn in turns if turn.accepted) / len(turns)
    )
    assert result.metrics["fallback_rate"] == pytest.approx(
        sum(1 for turn in turns if turn.proposal_source == "fallback") / len(turns)
    )
    assert result.metrics["invalid_decision_count"] == sum(
        turn.action_attempts - 1 if turn.accepted else turn.action_attempts
        for turn in turns
    )


class _ScriptedSequence:
    """Test double replacing ScriptedAgentGateway with a scripted decision source."""

    def __init__(
        self,
        inner: FakeModelGateway,
        decision: Callable[[str], Mapping[str, Any]],
    ) -> None:
        self._inner = inner
        self._decision = decision

    async def generate(self, request: ModelRequest) -> ModelResponse:
        return await self._inner.generate(request)

    async def generate_structured(
        self, request: ModelRequest, schema: Mapping[str, Any]
    ) -> StructuredModelResponse:
        self._inner.enqueue_structured(dict(self._decision(request.messages[-1].content)))
        return await self._inner.generate_structured(request, schema)


def _valid_target(prompt: str) -> str:
    standing: list[tuple[str, int | None]] = []
    for line in prompt.splitlines():
        match = re.match(
            r"^- ([^:]+): .*\(standing\)(?: at \([^)]*\), (\d+) ft)?$", line
        )
        if match is not None:
            distance = int(match.group(2)) if match.group(2) is not None else None
            standing.append((match.group(1), distance))
    reachable = [tid for tid, ft in standing if ft is not None and ft <= 5]
    if reachable:
        return reachable[0]
    return standing[0][0] if standing else "nobody"


def test_runner_summarizes_retried_and_fallback_turns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = {"count": 0}

    def _decision(prompt: str) -> dict[str, Any]:
        calls["count"] += 1
        if calls["count"] in (1, 3, 4, 5):
            return {
                "action_type": "attack",
                "target_id": "nobody",
                "public_message": "Who?",
            }
        target = _valid_target(prompt)
        if target == "nobody":
            return {
                "action_type": "dodge",
                "public_message": "I brace.",
            }
        return {
            "action_type": "attack",
            "target_id": target,
            "public_message": "I strike.",
        }

    monkeypatch.setattr(
        factory_module,
        "ScriptedAgentGateway",
        lambda inner, decision: _ScriptedSequence(inner, _decision),
    )
    scenario = _rejection_scenario("attack any", "attack any")

    result = run_scenario(scenario, seed=42, repeat=1, provider="fake")

    turns = result.runs[0].turns
    assert len(turns) >= 2
    assert turns[0].actor_name in {"Brix", "Mira", "Sera"}
    assert turns[0].accepted is True
    assert turns[0].proposal_source == "model"
    assert turns[0].action_attempts == 2
    assert turns[0].rejection_count == 1
    assert turns[1].accepted is False
    assert turns[1].proposal_source == "fallback"
    assert turns[1].action_attempts == 3
    assert turns[1].rejection_count == 3
    assert result.metrics["invalid_decision_count"] == 4
    assert result.metrics["fallback_rate"] == pytest.approx(
        sum(1 for t in turns if t.proposal_source == "fallback") / len(turns)
    )
    assert result.metrics["rule_adherence"] == pytest.approx(
        sum(1 for t in turns if t.accepted) / len(turns)
    )