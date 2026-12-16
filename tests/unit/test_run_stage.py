"""The check at the run's end, as the domain decides it (0.38.0, amendment of ADR-0007)."""

from dataclasses import replace

import pytest

from lictor.domain.controls import CommandControl, ReaderControl
from lictor.domain.run_stage import (
    ENVIRONMENT_REASON,
    TAMPERED_REASON,
    ControlRuns,
    RunStageVerdict,
    run_stage_blocked,
    run_stage_due,
    run_stage_failed_ids,
    run_stage_pending,
    run_stage_record,
    run_stage_unavailable,
    run_stage_waits_problem,
    spoiled_reason,
    stage_suggestions,
)


@pytest.mark.parametrize(
    ("run_ids", "start", "head", "verified", "due"),
    [
        pytest.param([], "s", "h", None, False, id="without-run-controls"),
        pytest.param(["unit"], None, "h", None, False, id="without-a-start"),
        pytest.param(["unit"], "h", "h", None, False, id="tree-unchanged"),
        pytest.param(["unit"], "s", "h", "h", False, id="tree-already-verified"),
        pytest.param(["unit"], "s", "h", None, True, id="new-tree"),
        pytest.param(["unit"], "s", "h", "o", True, id="another-tree-verified"),
    ],
)
def test_the_runs_end_runs_only_over_a_tree_the_run_changed_and_nobody_verified(
    run_ids: list[str], start: str | None, head: str, verified: str | None, due: bool
) -> None:
    assert run_stage_due(run_ids, start, head, verified) is due
    assert run_stage_pending(run_ids, start, head, verified) == (tuple(run_ids) if due else ())


def test_a_run_control_where_a_test_waits_is_sent_back_to_attempt() -> None:
    assert run_stage_waits_problem("unit", ["IVA-002"]) == (
        "El control unit tiene tests que esperan a IVA-002: déjalo en `attempt`, o pon esos "
        "tests en un control de `attempt`."
    )
    assert "esperan a IVA-001 y IVA-002:" in run_stage_waits_problem(
        "unit", ["IVA-002", "IVA-001", "IVA-002"]
    )
    assert "esperan a A, B y C:" in run_stage_waits_problem("unit", ["C", "A", "B"])


def test_an_environment_that_changed_before_names_no_culprit() -> None:
    assert run_stage_unavailable("cambió") == (
        "Los controles del final del run no se ejecutaron: cambió. Ninguno tiene la culpa, y el "
        "trabajo está en su rama."
    )


def test_what_spoils_the_runs_end() -> None:
    assert spoiled_reason(tampered=False, environment=None) is None
    assert spoiled_reason(tampered=True, environment="x") == TAMPERED_REASON
    assert spoiled_reason(tampered=False, environment="x") == f"{ENVIRONMENT_REASON}: x"


ORDER = ["unit", "lint", "cov"]


@pytest.mark.parametrize(
    ("failed", "waits", "spoiled", "blocked"),
    [
        pytest.param({}, {}, None, (), id="nothing"),
        pytest.param({"lint": "falló"}, {}, None, ("lint",), id="a-failure"),
        pytest.param({}, {"unit": ["IVA-002"]}, None, ("unit",), id="a-test-waits"),
        pytest.param({}, {"unit": []}, None, (), id="nothing-waits"),
        pytest.param({}, {}, "manipuló", ("unit", "lint"), id="spoiled-blocks-what-ran"),
        pytest.param(
            {"lint": "falló"}, {"unit": ["X"]}, None, ("unit", "lint"), id="in-config-order"
        ),
    ],
)
def test_what_blocks_at_the_runs_end(
    failed: dict[str, str],
    waits: dict[str, list[str]],
    spoiled: str | None,
    blocked: tuple[str, ...],
) -> None:
    verdict = run_stage_blocked(failed, waits, ran=["lint", "unit"], order=ORDER, spoiled=spoiled)

    assert verdict.blocked == blocked
    assert set(verdict.reasons) == set(blocked)


def test_a_failure_keeps_its_own_reason() -> None:
    verdict = run_stage_blocked({"lint": "falló x"}, {}, ran=["lint"], order=ORDER)

    assert verdict.reasons == {"lint": "falló x"}


def test_a_spoiled_run_tells_why_over_any_failure() -> None:
    verdict = run_stage_blocked({"lint": "falló"}, {}, ran=["lint"], order=ORDER, spoiled="x")

    assert verdict.reasons == {"lint": "x"}


def test_a_waiting_test_says_why_over_the_failure_it_causes() -> None:
    verdict = run_stage_blocked({"unit": "falló"}, {"unit": ["A"]}, ran=[], order=ORDER)

    assert verdict.reasons["unit"].startswith("El control unit tiene tests que esperan a A")


def test_the_record_keeps_the_head_the_tree_what_blocked_and_where() -> None:
    verdict = RunStageVerdict(("unit",), {"unit": "falló"})

    assert run_stage_record("h", "t", verdict, "runs/x/run-stage") == {
        "head": "h",
        "tree": "t",
        "blocked": ["unit"],
        "reasons": {"unit": "falló"},
        "step": "runs/x/run-stage",
    }


@pytest.mark.parametrize(
    ("record", "failed"),
    [
        pytest.param(None, (), id="never-ran"),
        pytest.param({}, (), id="empty"),
        pytest.param({"tree": "o", "blocked": ["unit"]}, (), id="another-tree"),
        pytest.param({"tree": "t", "blocked": []}, (), id="passed"),
        pytest.param({"tree": "t", "blocked": ["unit"]}, ("unit",), id="failed-over-head"),
        pytest.param({"tree": "t", "blocked": "unit"}, (), id="not-a-list"),
    ],
)
def test_only_a_failure_over_heads_tree_is_told(
    record: dict[str, object] | None, failed: tuple[str, ...]
) -> None:
    assert run_stage_failed_ids(record, "t") == failed


# The suggestion: one row per condition (01-momento-run.md, «La sugerencia»).

UNIT = CommandControl(id="unit", level="L2", run="pytest {out}", report="junit")
HEAVY = ControlRuns("unit", runs=20, total_ms=200_000, failed=0)


@pytest.mark.parametrize(
    ("controls", "runs", "verifications", "waited", "suggested"),
    [
        pytest.param([UNIT], HEAVY, 20, (), True, id="all-met"),
        pytest.param(
            [UNIT, ReaderControl(id="cov", level="L2", reads="unit", adds="--cov")],
            HEAVY,
            20,
            (),
            False,
            id="1-read-by-the-attempt",
        ),
        pytest.param(
            [ReaderControl(id="unit", level="L2", reads="x", adds="--cov")],
            HEAVY,
            20,
            (),
            False,
            id="1-a-reader",
        ),
        pytest.param([UNIT], replace(HEAVY, failed=1), 20, (), False, id="2-failed-once"),
        pytest.param([UNIT], HEAVY, 9, (), False, id="2-under-ten-verifications"),
        pytest.param([UNIT], HEAVY, 10, (), True, id="2-ten-verifications"),
        pytest.param([UNIT], HEAVY, 20, ("unit",), False, id="3-a-test-waits"),
        pytest.param([replace(UNIT, agent_fix="fix")], HEAVY, 20, (), False, id="4-agent-fix"),
        pytest.param([replace(UNIT, min_score=90)], HEAVY, 20, (), False, id="4-min-score"),
        pytest.param([replace(UNIT, report="api")], HEAVY, 20, (), False, id="4-the-api"),
        pytest.param([replace(UNIT, stage="run")], HEAVY, 20, (), False, id="already-run"),
        pytest.param([UNIT], replace(HEAVY, total_ms=59_999), 20, (), False, id="5-under-a-minute"),
    ],
)
def test_the_suggestion_moves_a_heavy_control_that_never_failed(
    controls: list[CommandControl | ReaderControl],
    runs: ControlRuns,
    verifications: int,
    waited: tuple[str, ...],
    suggested: bool,
) -> None:
    found = stage_suggestions(
        controls, [runs], verifications=verifications, verify_ms=1_000_000, waited=waited
    )

    assert bool(found) is suggested


def test_the_suggestion_asks_five_percent_of_the_verification() -> None:
    found = stage_suggestions([UNIT], [HEAVY], verifications=20, verify_ms=4_000_001)

    assert found == ()


def test_the_suggestion_takes_exactly_a_minute_and_exactly_five_percent() -> None:
    minute = ControlRuns("unit", runs=20, total_ms=60_000, failed=0)

    assert stage_suggestions([UNIT], [minute], verifications=20, verify_ms=1_200_000)
    assert stage_suggestions([UNIT], [minute], verifications=20, verify_ms=1_200_001) == ()


@pytest.mark.parametrize(
    "first",
    [
        pytest.param(ControlRuns("lint", 20, 200_000, failed=1), id="one-that-failed"),
        pytest.param(ControlRuns("lint", 20, 1_000, failed=0), id="a-light-one"),
    ],
)
def test_a_control_that_isnt_suggested_doesnt_hide_the_next(first: ControlRuns) -> None:
    lint = CommandControl(id="lint", level="L1", run="lint", report="exit-code")

    found = stage_suggestions([lint, UNIT], [first, HEAVY], verifications=20, verify_ms=1_000_000)

    assert [suggestion.control_id for suggestion in found] == ["unit"]


def test_the_suggestion_says_what_the_move_costs() -> None:
    [found] = stage_suggestions(
        [UNIT], [ControlRuns("unit", 62, 601_400, 0)], verifications=62, verify_ms=1_000_000
    )

    assert found.text == (
        "unit tardó 10 s \N{MULTIPLICATION SIGN} 62 ejecuciones (10 min 1 s) y no falló en "
        'ninguna: con `"stage": '
        '"run"` correría una vez al final. Si entonces falla, ningún escenario se culpa y lo '
        "arreglas tú."
    )
