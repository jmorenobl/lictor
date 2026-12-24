from types import SimpleNamespace
from typing import Any

import pytest

from lictor.domain.results import VerifyResult, judges_conflict
from lictor.domain.routing import (
    END,
    conflict_stands,
    route_after_scenarios,
    route_assert_scenarios,
    route_build_driver,
    route_commit,
    route_commit_assertions,
    route_commit_consolidation,
    route_commit_refactor,
    route_consolidate,
    route_implement,
    route_load_spec,
    route_pause,
    route_red_check,
    route_refactor,
    route_verify,
    route_verify_consolidation,
    route_verify_refactor,
    route_verify_run,
)


def test_route_load_spec_exit_code() -> None:
    assert route_load_spec({"exit_code": 10, "seal_ok": True}) == END


def test_route_load_spec_seal_ok() -> None:
    state = {"exit_code": None, "seal_ok": True, "driver_fresh": False}
    assert route_load_spec(state) == "red_check"


def test_route_load_spec_seal_not_ok() -> None:
    assert route_load_spec({"exit_code": None, "seal_ok": False, "driver_fresh": True}) == (
        "build_driver"
    )


def test_route_load_spec_runs_heads_driver_with_nothing_pending_even_unsealed() -> None:
    """0.36.0: nothing to write builds no driver; HEAD's runs, as a sealed one."""
    state = {"seal_ok": False, "driver_fresh": False, "idle_reason": "Nada pendiente"}
    assert route_load_spec(state) == "red_check"


def test_route_load_spec_judges_heads_fresh_driver_first() -> None:
    """0.36.0: attempt 0 enters the red check by the same rule, with no agent call."""
    state = {"seal_ok": False, "driver_fresh": True, "head_first": True, "driver_attempts": 0}
    assert route_load_spec(state) == "red_check"


def test_route_load_spec_calls_the_agent_only_for_a_fresh_driver_head_doesnt_hold() -> None:
    """One rule: the red check first, unless a fresh driver must be written by the agent."""
    cases = [
        ({"driver_fresh": True}, "build_driver"),
        ({"driver_fresh": True, "head_first": False}, "build_driver"),
        ({"driver_fresh": True, "head_first": True}, "red_check"),
        ({"driver_fresh": False}, "red_check"),
        ({"driver_fresh": False, "head_first": True}, "red_check"),
    ]
    assert [route_load_spec(state) for state, _ in cases] == [want for _, want in cases]


def test_route_red_check_exit_code() -> None:
    assert route_red_check({"exit_code": 10, "last_verify": None}) == END


def test_route_red_check_pauses_a_seal_with_a_conflict_a_person_decides() -> None:
    """0.32.0: right after the seal, before anything is implemented on it."""
    state = {"exit_code": None, "agent_signal": "sealed_conflict", "last_verify": {"ok": True}}

    assert route_red_check(state) == "pause"
    assert route_red_check({**state, "exit_code": 11}) == END


def test_route_pause_pauses_again_a_sealed_conflict_without_a_decision() -> None:
    """M5: anything but a valid decision leaves the signal, and the run waits again."""
    assert route_pause({"agent_signal": "sealed_conflict", "resume_to": "pick_next"}) == "pause"
    assert route_pause({"agent_signal": None, "resume_to": "pick_next"}) == "pick_next"


def test_route_pause_pauses_again_an_assertion_without_a_decision() -> None:
    """0.33.0: only a person's decision over what waits lets the run go on to commit it."""
    waiting = {"agent_signal": "awaiting_assertion", "resume_to": "commit_assertions"}
    assert route_pause(waiting) == "pause"
    decided = {"agent_signal": None, "resume_to": "commit_assertions"}
    assert route_pause(decided) == "commit_assertions"


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ({"exit_code": 10, "agent_signal": "awaiting_assertion"}, END),
        ({"exit_code": 0}, END),
        ({"agent_signal": "awaiting_assertion"}, "pause"),
        ({"agent_signal": "blocked"}, "pause"),
        ({"agent_signal": None}, "report"),
        ({"agent_signal": "spec_conflict"}, "report"),
        ({}, "report"),
    ],
)
def test_route_assert_scenarios(state: dict[str, object], expected: str) -> None:
    """After the probe at the end: an exit ends, a person asserts at a pause, a branch that can't
    advance waits, and with nothing to ask the run goes to its report."""
    assert route_assert_scenarios(state) == expected


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ({"exit_code": 10, "agent_signal": "blocked"}, END),
        ({"exit_code": 0}, END),
        ({"agent_signal": "blocked"}, "pause"),
        ({"agent_signal": "awaiting_assertion"}, "report"),
        ({"agent_signal": None}, "report"),
        ({}, "report"),
    ],
)
def test_route_commit_assertions(state: dict[str, object], expected: str) -> None:
    """After the assertion's commit: an exit ends, a branch that can't advance waits, else the
    report."""
    assert route_commit_assertions(state) == expected


def test_route_red_check_last_verify_failed_verifyresult() -> None:
    last_verify = VerifyResult(ok=False)
    assert route_red_check({"exit_code": None, "last_verify": last_verify}) == "build_driver"


def test_route_red_check_last_verify_failed_dict() -> None:
    assert route_red_check({"exit_code": None, "last_verify": {"ok": False}}) == "build_driver"


def test_route_red_check_passed() -> None:
    last_verify = VerifyResult(ok=True)
    assert route_red_check({"exit_code": None, "last_verify": last_verify}) == "pick_next"
    assert route_red_check({"exit_code": None, "last_verify": None}) == "pick_next"


def test_route_implement_exit_code() -> None:
    assert route_implement({"exit_code": 10}) == END
    assert route_implement({"exit_code": 10, "agent_signal": "ok"}) == END


def test_route_implement_rate_limited() -> None:
    assert route_implement({"agent_signal": "rate_limited"}) == "pause"


def test_route_implement_spec_conflict_without_a_tree_is_quarantined() -> None:
    assert route_implement({"agent_signal": "spec_conflict"}) == "quarantine"
    assert route_implement({"agent_signal": "spec_conflict", "attempt_tree": None}) == "quarantine"


def test_route_implement_spec_conflict_with_a_tree_is_verified() -> None:
    # F54: «LICTOR: SPEC_CONFLICT no aplica» put a scenario its tree met in quarantine.
    state = {"agent_signal": "spec_conflict", "attempt_tree": "a" * 40}
    assert route_implement(state) == "verify"


def test_route_verify_a_declared_conflict_that_passes_is_committed() -> None:
    state = {"agent_signal": "spec_conflict", "last_verify": VerifyResult(ok=True), "attempt": 1}
    assert route_verify(state, max_attempts=3) == "commit"


def test_route_verify_a_declared_conflict_that_fails_is_quarantined_with_attempts_left() -> None:
    state = {"agent_signal": "spec_conflict", "last_verify": VerifyResult(ok=False), "attempt": 1}
    assert route_verify(state, max_attempts=3) == "quarantine"


def test_route_verify_a_declared_conflict_its_attempt_couldnt_judge_is_retried() -> None:
    """An environment that couldn't be built, or an acceptance that didn't end, judges nothing."""
    unjudged = {"ok": False, "failed_at": "L0-entorno", "judged": False}
    state = {"agent_signal": "spec_conflict", "last_verify": unjudged, "attempt": 1}
    assert route_verify(state, max_attempts=3) == "implement"
    assert route_verify({**state, "attempt": 3}, max_attempts=3) == "quarantine"


def test_judges_conflict_leaves_out_what_judged_no_attempt() -> None:
    assert judges_conflict("red_check") is True
    assert judges_conflict(None) is True
    assert judges_conflict("L0-entorno") is False
    assert judges_conflict("suite_caida") is False


def test_route_implement_ok_or_error() -> None:
    assert route_implement({"agent_signal": "ok"}) == "verify"
    assert route_implement({"agent_signal": "error"}) == "verify"
    assert route_implement({"agent_signal": "timeout"}) == "verify"
    assert route_implement({"agent_signal": None}) == "verify"


def test_route_verify_success() -> None:
    last_verify = VerifyResult(ok=True)
    assert route_verify({"last_verify": last_verify, "attempt": 1}, max_attempts=3) == "commit"


def test_route_verify_retry_when_under_max_attempts() -> None:
    last_verify = VerifyResult(ok=False)
    assert (
        route_verify({"last_verify": last_verify, "attempt": 1, "max_attempts": 3}) == "implement"
    )
    assert route_verify({"last_verify": last_verify, "attempt": 2}, max_attempts=3) == "implement"


def test_route_verify_quarantine_when_attempts_exhausted() -> None:
    last_verify = VerifyResult(ok=False)
    assert (
        route_verify({"last_verify": last_verify, "attempt": 3, "max_attempts": 3}) == "quarantine"
    )
    assert route_verify({"last_verify": last_verify, "attempt": 4}, max_attempts=3) == "quarantine"


def test_route_verify_with_config_limits() -> None:
    class DummyLimits:
        max_attempts = 4

    class DummyConfig:
        limits = DummyLimits()

    last_verify = VerifyResult(ok=False)
    assert (
        route_verify({"last_verify": last_verify, "attempt": 3, "config": DummyConfig()})
        == "implement"
    )
    assert (
        route_verify({"last_verify": last_verify, "attempt": 4, "config": DummyConfig()})
        == "quarantine"
    )


def test_route_verify_default_fallback_limit() -> None:
    last_verify = VerifyResult(ok=False)
    # Default limit is 3
    assert route_verify({"last_verify": last_verify, "attempt": 2}) == "implement"
    assert route_verify({"last_verify": last_verify, "attempt": 3}) == "quarantine"


def test_route_verify_with_other_objects() -> None:
    # Not None and no .ok attribute
    assert (
        route_verify({"last_verify": "invalid_verify_obj", "attempt": 1}, max_attempts=3)
        == "implement"
    )
    assert route_verify({"last_verify": None, "attempt": 1}, max_attempts=3) == "implement"


def test_route_pause_returns_resume_to() -> None:
    assert route_pause({"resume_to": "implement"}) == "implement"
    assert route_pause({"resume_to": "build_driver"}) == "build_driver"
    assert route_pause({}) == "implement"


def test_route_implement_unavailable_agent_pauses() -> None:
    assert route_implement({"agent_signal": "unavailable"}) == "pause"


def test_route_implement_rejected_retries_like_a_failed_verification() -> None:
    state = {"agent_signal": "rejected", "attempt": 1}
    assert route_implement(state, max_attempts=3) == "implement"


def test_route_implement_rejected_quarantines_when_attempts_run_out() -> None:
    state = {"agent_signal": "rejected", "attempt": 3}
    assert route_implement(state, max_attempts=3) == "quarantine"


def test_route_implement_rejected_obeys_the_given_limit_over_the_default() -> None:
    state = {"agent_signal": "rejected", "attempt": 2}
    assert route_implement(state, max_attempts=2) == "quarantine"


def test_route_verify_obeys_the_given_limit_over_the_default() -> None:
    last_verify = VerifyResult(ok=False)
    assert route_verify({"last_verify": last_verify, "attempt": 2}, max_attempts=2) == "quarantine"


def test_route_verify_obeys_the_limit_in_the_state_over_the_default() -> None:
    last_verify = VerifyResult(ok=False)
    state = {"last_verify": last_verify, "attempt": 2, "max_attempts": 2}
    assert route_verify(state) == "quarantine"


def test_route_verify_without_attempts_counts_from_zero() -> None:
    assert route_verify({"last_verify": VerifyResult(ok=False)}, max_attempts=1) == "implement"


def test_route_red_check_blocked_waits_for_the_user() -> None:
    state = {"agent_signal": "blocked", "last_verify": {"ok": False}}
    assert route_red_check(state) == "pause"


def test_route_commit_blocked_waits_for_the_user() -> None:
    assert route_commit({"agent_signal": "blocked"}) == "pause"


def test_route_commit_goes_on_otherwise() -> None:
    assert route_commit({"agent_signal": None}) == "pick_next"


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ({"exit_code": 10, "agent_signal": "rejected"}, END),
        ({"agent_signal": "rate_limited"}, "pause"),
        ({"agent_signal": "budget"}, "pause"),
        ({"agent_signal": "unavailable", "agent_failures": 2}, "pause"),
        ({"agent_signal": "rejected"}, "build_driver"),
        ({"agent_signal": "error", "agent_failures": 1}, "build_driver"),
        ({"agent_signal": "error", "agent_failures": 0}, "red_check"),
        ({"agent_signal": "error"}, "red_check"),
        ({"agent_signal": "ok", "agent_failures": 0}, "red_check"),
        ({}, "red_check"),
    ],
)
def test_route_build_driver_retries_a_call_that_kept_its_attempt(
    state: dict[str, object], expected: str
) -> None:
    assert route_build_driver(state) == expected


def test_route_verify_ends_when_the_verification_stopped_the_run() -> None:
    state = {"exit_code": 10, "last_verify": {"ok": False}, "attempt": 2}

    assert route_verify(state, max_attempts=3) == END


# The refactor after each implemented green (ADR-0010).


def test_route_commit_goes_to_the_refactor_only_when_it_is_on() -> None:
    assert route_commit({"agent_signal": None}) == "pick_next"
    assert route_commit({"agent_signal": None}, refactor=True) == "refactor"
    assert route_commit({"agent_signal": "blocked"}, refactor=True) == "pause"


def test_route_refactor_ends_with_the_run() -> None:
    assert route_refactor({"exit_code": 10, "agent_signal": "ok"}) == END


@pytest.mark.parametrize("signal", ["rate_limited", "unavailable"])
def test_route_refactor_pauses_when_the_backend_fails(signal: str) -> None:
    assert route_refactor({"agent_signal": signal}) == "pause"


def test_route_refactor_repeats_a_failed_call_that_keeps_its_attempt() -> None:
    assert route_refactor({"agent_signal": "error", "agent_failures": 1}) == "refactor"


def test_route_refactor_verifies_an_error_that_spent_its_attempt() -> None:
    assert route_refactor({"agent_signal": "error", "agent_failures": 0}) == "verify_refactor"


def test_route_refactor_goes_on_once_the_call_settled_it() -> None:
    assert route_refactor({"agent_signal": "ok", "refactor_outcome": "unchanged"}) == "pick_next"
    assert (
        route_refactor({"agent_signal": "rejected", "refactor_outcome": "discarded"}) == "pick_next"
    )
    # A refactor with nothing to ask made no call (amendment of 0.31.0 of ADR-0010).
    assert route_refactor({"agent_signal": None, "refactor_outcome": "skipped"}) == "pick_next"


@pytest.mark.parametrize("signal", ["ok", "spec_conflict"])
def test_route_refactor_verifies_a_tree_it_left(signal: str) -> None:
    assert route_refactor({"agent_signal": signal, "refactor_outcome": None}) == "verify_refactor"


def test_route_verify_refactor_commits_what_passed_and_drops_what_failed() -> None:
    assert route_verify_refactor({"last_verify": {"ok": True}}) == "commit_refactor"
    assert route_verify_refactor({"last_verify": {"ok": False}}) == "pick_next"
    assert route_verify_refactor({"exit_code": 40, "last_verify": {"ok": True}}) == END


def test_route_commit_refactor_waits_for_a_blocked_branch() -> None:
    assert route_commit_refactor({"agent_signal": "blocked"}) == "pause"
    assert route_commit_refactor({"agent_signal": None}) == "pick_next"


@pytest.mark.parametrize("target", ["refactor", "commit_refactor"])
def test_route_pause_resumes_the_refactor(target: str) -> None:
    assert route_pause({"resume_to": target}) == target


def test_route_refactor_verifies_an_error_with_no_failures_counted() -> None:
    assert route_refactor({"agent_signal": "error"}) == "verify_refactor"


@pytest.mark.parametrize(
    ("last_verify", "stands"),
    [
        ({"ok": False}, True),  # an older record, without `judged`: it was judged
        ({"ok": False, "judged": False}, False),
        ({"ok": False, "judged": True}, True),
        (None, True),
        (SimpleNamespace(judged=False), False),
        (SimpleNamespace(judged=True), True),
    ],
)
def test_a_declared_conflict_stands_by_whether_its_attempt_was_judged(
    last_verify: object, stands: bool
) -> None:
    assert conflict_stands({"agent_signal": "spec_conflict", "last_verify": last_verify}) is stands


def test_only_a_verification_can_be_ok() -> None:
    assert route_verify_refactor({"last_verify": ["ok"]}) == "pick_next"
    assert route_verify_refactor({"last_verify": {"ok": True}}) == "commit_refactor"


def test_an_empty_resume_target_resumes_the_implementation() -> None:
    assert route_pause({"resume_to": ""}) == "implement"


_IDLE_VERIFY = {"ok": False, "failed_at": "L0-sin-cambios", "judged": True}


@pytest.mark.parametrize(
    ("idle", "attempt", "max_attempts", "route"),
    [
        (0, 1, 1, "quarantine"),
        (1, 1, 1, "quarantine"),  # one attempt only: out of attempts, not `sin_cambios`
        (1, 1, 2, "implement"),  # the first idle attempt is retried once
        (2, 2, 2, "quarantine"),
        (1, 1, 5, "implement"),
        (2, 2, 5, "quarantine"),  # the second in a row stops, with three attempts left
        (0, 3, 5, "implement"),  # real work in between broke the streak
        (1, 4, 5, "implement"),
    ],
)
def test_route_verify_stops_after_idle_attempts_in_a_row(
    idle: int, attempt: int, max_attempts: int, route: str
) -> None:
    """Amendment of ADR-0004 (0.36.0): two idle attempts in a row stop, whatever is left."""
    state = {
        "agent_signal": "ok",
        "last_verify": _IDLE_VERIFY,
        "attempt": attempt,
        "idle_attempts": idle,
    }
    assert route_verify(state, max_attempts=max_attempts) == route


# The consolidation at the end of the run (0.36.0).


def test_with_nothing_left_the_run_consolidates_first_when_it_is_on() -> None:
    assert route_after_scenarios({}, consolidate=True) == "consolidate"
    assert route_after_scenarios({"consolidation_outcome": "applied"}, True) == "consolidate"
    assert route_after_scenarios({"consolidation_outcome": "discarded"}, True) == "consolidate"


def test_with_nothing_left_and_the_consolidation_off_or_stopped_the_run_checks_its_end() -> None:
    assert route_after_scenarios({}) == "verify_run"
    assert route_after_scenarios({"consolidation_outcome": "spent"}, True) == "verify_run"
    assert route_after_scenarios({"consolidation_outcome": "budget"}, True) == "verify_run"


def test_what_is_left_to_assert_waits_for_the_check_at_the_run_s_end() -> None:
    left = {"excluded": {"IVA-002": "to_assert"}, "status": {"IVA-002": "pending"}}

    assert route_after_scenarios(left) == "verify_run"
    assert route_after_scenarios(left, consolidate=True) == "consolidate"
    stopped = {**left, "consolidation_outcome": "nothing"}
    assert route_after_scenarios(stopped, consolidate=True) == "verify_run"


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        pytest.param({"exit_code": 40}, END, id="the-environment-ended-it"),
        pytest.param({}, "report", id="nothing-left"),
        pytest.param(
            {"excluded": {"IVA-002": "to_assert"}, "status": {"IVA-002": "pending"}},
            "assert_scenarios",
            id="left-to-assert",
        ),
        pytest.param(
            {
                "excluded": {"IVA-002": "to_assert"},
                "status": {"IVA-002": "pending"},
                "assertion_decision": {"asserted": []},
            },
            "report",
            id="already-decided",
        ),
        pytest.param(
            {"excluded": {"IVA-002": "to_assert"}, "status": {"IVA-002": "green"}},
            "report",
            id="asserted-green",
        ),
        pytest.param({"run_stage": {"blocked": ["unit"]}}, "report", id="a-failure-still-ends"),
    ],
)
def test_route_verify_run(state: dict[str, object], expected: str) -> None:
    assert route_verify_run(state) == expected


def test_route_consolidate() -> None:
    assert route_consolidate({"exit_code": 10}) == END
    assert route_consolidate({"agent_signal": "rate_limited"}) == "pause"
    assert route_consolidate({"agent_signal": "unavailable"}) == "pause"
    assert route_consolidate({"consolidation_outcome": "unchanged"}) == "verify_run"
    assert route_consolidate({"attempt_tree": "t"}) == "verify_consolidation"
    # Discarded before verifying, or a backend error that keeps the attempt: called again.
    assert route_consolidate({"attempt_tree": None, "agent_signal": "error"}) == "consolidate"
    assert route_consolidate({"consolidation_outcome": "discarded"}) == "consolidate"
    # A backend error with a tree no one finished never reaches verification (0.36.0).
    failed = {"attempt_tree": "t", "agent_signal": "error", "agent_failures": 1}
    assert route_consolidate(failed) == "consolidate"
    # The second error in a row spends the attempt: its tree is verified (Fable's review of P3b).
    again = {"attempt_tree": "t", "agent_signal": "error", "agent_failures": 0}
    assert route_consolidate(again) == "verify_consolidation"


def test_route_verify_consolidation() -> None:
    assert route_verify_consolidation({"exit_code": 40}) == END
    ok = {"last_verify": {"ok": True}}
    assert route_verify_consolidation(ok) == "commit_consolidation"
    assert route_verify_consolidation({"last_verify": {"ok": False}}) == "consolidate"
    # Nothing to judge it against: the consolidation stopped, whatever the last verification said.
    stopped = {"last_verify": {"ok": True}, "consolidation_outcome": "unmeasured"}
    assert route_verify_consolidation(stopped) == "verify_run"


def test_route_commit_consolidation() -> None:
    assert route_commit_consolidation({"agent_signal": "blocked"}) == "pause"
    assert route_commit_consolidation({"consolidation_outcome": "applied"}) == "consolidate"
    assert route_commit_consolidation({"consolidation_outcome": "closed_none"}) == "verify_run"


def test_a_pause_resumes_the_consolidation_where_it_stopped() -> None:
    assert route_pause({"resume_to": "consolidate"}) == "consolidate"
    assert route_pause({"resume_to": "commit_consolidation"}) == "commit_consolidation"


@pytest.mark.parametrize(
    "route",
    [
        route_red_check,
        route_verify,
        route_verify_refactor,
        route_verify_consolidation,
        route_assert_scenarios,
    ],
)
def test_a_service_from_outside_that_doesnt_answer_pauses_any_verification(route: Any) -> None:
    """0.39.0 (ADR-0031): whatever the last verification said; an exit goes first."""
    state = {"agent_signal": "external_service", "last_verify": {"ok": True}, "attempt": 9}

    assert route(state) == "pause"
    assert route({**state, "exit_code": 40}) == END
