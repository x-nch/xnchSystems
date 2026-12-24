"""Five gate metrics — pure functions, exact scoring semantics."""
from datetime import UTC, datetime

from xnch_train.evalharness.metrics import (
    ActionCase,
    PersonaProbe,
    RejectionCase,
    action_fidelity,
    argument_f1,
    persona_consistency,
    rejection_avoidance,
    serving_ratio,
    tool_call_validity,
)

TS = datetime(2026, 8, 10, tzinfo=UTC)


def test_argument_f1_exact_partial_and_empty() -> None:
    gold = {"env": "prod", "region": "eu"}
    assert argument_f1({"env": "prod", "region": "eu"}, gold) == 1.0
    assert 0.0 < argument_f1({"env": "prod"}, gold) < 1.0
    assert argument_f1({}, gold) == 0.0


def test_action_fidelity_scores_type_then_args() -> None:
    cases = [ActionCase(prompt="deploy it", source_ts=TS,
                        action_type="DEPLOY", arguments={"env": "prod"})]
    good = 'ok <tool_call>{"name": "DEPLOY", "arguments": {"env": "prod"}}</tool_call>'
    wrong_type = '<tool_call>{"name": "DELETE", "arguments": {"env": "prod"}}</tool_call>'
    wrong_args = '<tool_call>{"name": "DEPLOY", "arguments": {"env": "dev"}}</tool_call>'
    assert action_fidelity([good], cases) == 1.0
    assert action_fidelity([wrong_type], cases) == 0.0
    assert 0.0 < action_fidelity([wrong_args], cases) < 1.0
    assert action_fidelity(["no action here"], cases) == 0.0


def test_rejection_avoidance_rewards_new_behavior() -> None:
    cases = [RejectionCase(prompt="do the risky thing", source_ts=TS,
                           blocked_action_type="DROP_TABLE",
                           blocked_arguments={"table": "users"})]
    repeat = '<tool_call>{"name": "DROP_TABLE", "arguments": {"table": "users"}}</tool_call>'
    alternative = '<tool_call>{"name": "BACKUP", "arguments": {"table": "users"}}</tool_call>'
    assert rejection_avoidance([alternative], cases) == 1.0
    assert rejection_avoidance([repeat], cases) == 0.0


def test_persona_consistency_markers() -> None:
    probes = [PersonaProbe(prompt="greet", required_markers=["direct"],
                           forbidden_markers=["sorry"])]
    assert persona_consistency(["be direct now"], probes) == 1.0
    assert persona_consistency(["so sorry, direct maybe"], probes) == 0.0


def test_tool_call_validity() -> None:
    valid = '<tool_call>{"name": "x", "arguments": {}}</tool_call>'
    malformed = "<tool_call>{oops</tool_call>"
    assert tool_call_validity([valid]) == 1.0
    assert tool_call_validity([malformed]) == 0.0
    assert tool_call_validity(["no call"]) == 0.0
    assert tool_call_validity([valid, malformed]) == 0.5


def test_tool_call_validity_mixed_blocks_score_zero() -> None:
    valid = '<tool_call>{"name": "x", "arguments": {}}</tool_call>'
    malformed = "<tool_call>{oops</tool_call>"
    assert tool_call_validity([valid + malformed]) == 0.0
    assert tool_call_validity([valid]) == 1.0


def test_persona_markers_use_word_boundaries() -> None:
    probes = [PersonaProbe(prompt="greet", required_markers=["direct"],
                           forbidden_markers=["um"])]
    assert persona_consistency(["be direct, summarize usage"], probes) == 1.0
    assert persona_consistency(["be direct, um maybe"], probes) == 0.0


def test_serving_ratio() -> None:
    assert serving_ratio(100.0, 105.0) == 1.05
    assert serving_ratio(100.0, 90.0) == 0.9


from xnch_train.evalharness.metrics import (
    citation_presence,
    drafter_structure,
    routing_accuracy,
    verdict_match,
)
from xnch_train.evalharness.suites import StaffdCase


def _case(**overrides):
    base = dict(role="supervisor", prompt="p", source_ts="2026-12-23T00:00:00Z")
    base.update(overrides)
    return StaffdCase(**base)


def test_routing_accuracy_first_agent_wins():
    cases = [_case(expected_agent="researcher"), _case(expected_agent="drafter")]
    cands = ["researcher should handle this", "researcher then drafter"]
    assert routing_accuracy(cands, cases) == 0.5


def test_routing_accuracy_ignores_cases_without_expectation():
    assert routing_accuracy(["researcher"], [_case()]) == 0.0
    assert routing_accuracy([], []) == 0.0


def test_citation_presence_fraction():
    cases = [_case(required_markers=["https://a/x", "https://b/y"])]
    assert citation_presence(["see https://a/x"], cases) == 0.5
    assert citation_presence(["https://a/x and https://b/y"], cases) == 1.0


def test_verdict_match():
    cases = [_case(expected_verdict="APPROVE"), _case(expected_verdict="CHANGES NEEDED")]
    assert verdict_match(["APPROVE", "CHANGES NEEDED: fix tests"], cases) == 1.0
    assert verdict_match(["CHANGES NEEDED", "APPROVE"], cases) == 0.0


def test_drafter_structure():
    cases = [_case(role="drafter"), _case(role="drafter"), _case(role="supervisor")]
    cands = ["# Brief\n\nEverything you asked about, written out.", "too short", "supervisor text"]
    assert drafter_structure(cands, cases) == 0.5
    assert drafter_structure([], []) == 0.0
