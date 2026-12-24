"""Unit tests for pure domain rules."""

from typing import Any, Literal

import pytest

from lictor.domain.errors import AmbiguousMappingError, DriverError, ExitCode
from lictor.domain.model import (
    AgentSignal,
    AgentStatus,
    CoverageScore,
    MutationScore,
    PreconditionProblem,
    ScenarioId,
    TestCaseResult,
)
from lictor.domain.rules import (
    AGENT_FAILURE_LIMIT,
    ANCHOR_FORMAT,
    CONFIG_GUIDANCE,
    DECLARED_DRIVER,
    DRIVER_DECLARED_REMEDY,
    PERSON_ONLY_STREAK,
    ROUTES_GUIDANCE,
    STATE_CHANGED_OUTSIDE_COPY,
    SUSPICIOUS_DRIVER,
    SYNTHETIC_MODEL,
    CheckpointNames,
    HarnessRoutes,
    HeadCommit,
    RedOracle,
    RejectedAttempt,
    ScenarioClass,
    acceptance_failure,
    acceptance_pending,
    agent_may_write,
    also_ambiguous,
    always_a_persons,
    ambiguous_with_sealed_driver,
    anchor_from_older_version,
    anchor_problems,
    banned_matches,
    baseline_head_accepted,
    broken_guarded,
    carved_out,
    classify_agent,
    classify_scenarios,
    collateral_candidates,
    collateral_greens,
    condense_error,
    config_changed,
    config_exempt_message,
    config_paths_message,
    control_path_status,
    count_agent_failures,
    coverage_score,
    describe_score,
    describe_suppressions,
    driver_value,
    error_for_agent,
    forbidden_paths,
    guarded_quarantine_note,
    guarded_regression,
    guidance_conflicts,
    harness_exempt_message,
    impostor_problem,
    impostor_source,
    integrated_files,
    is_agent_unavailable,
    judge_red,
    keeps_attempt,
    map_test_cases_to_scenarios,
    mapping_failure_reason,
    missing_executables,
    missing_inherit_warnings,
    missing_plugin,
    model_responded,
    mutation_score,
    nothing_pending_reason,
    path_within,
    paths_only_a_person_can_change,
    pause_reason,
    person_only_reason,
    person_stop_reason,
    plugin_skip_reason,
    precondition_exit_code,
    present_scenarios,
    project_unstarted,
    reason_room,
    red_failure_problem,
    registration_problems,
    registration_subject,
    released_from_quarantine,
    released_note,
    render_full_error,
    retired_name,
    retired_rule,
    retired_text,
    retired_to_prune,
    routes_rejected,
    run_outcome,
    runs_to_prune,
    same_as_red_text,
    same_error_groups,
    score_from_record,
    score_meets,
    sealed_driver_cases,
    sealed_driver_reason,
    standing_reasons,
    stub_lines,
    suppression_matches,
    suppressions_not_moved,
    suspicious_driver,
    unmapped_cases,
    with_mapping,
)
from lictor.domain.verdicts import Failed, Passed, enforce_min_score


def test_map_missing_case_says_what_the_test_must_be_called() -> None:
    with pytest.raises(DriverError, match="debe contener 'iva_002'"):
        map_test_cases_to_scenarios([TestCaseResult(name="test_otro")], ["IVA-002"])


def test_map_test_cases_success() -> None:
    test_cases = [
        TestCaseResult(name="test_iva_001", status="passed"),
        TestCaseResult(name="test_iva_002_other", status="failure"),
    ]
    scenario_ids = [ScenarioId("IVA-001"), "IVA-002"]

    mapping = map_test_cases_to_scenarios(test_cases, scenario_ids)
    assert len(mapping) == 2
    assert mapping["IVA-001"].name == "test_iva_001"
    assert mapping["IVA-002"].name == "test_iva_002_other"


def test_map_test_cases_classname_matching() -> None:
    test_cases = [
        TestCaseResult(name="test_case", classname="tests.acceptance.test_iva_001"),
    ]
    scenario_ids = ["IVA-001"]

    mapping = map_test_cases_to_scenarios(test_cases, scenario_ids)
    assert mapping["IVA-001"].classname == "tests.acceptance.test_iva_001"


def test_map_test_cases_boundary_prevents_partial_match() -> None:
    # iva_001 should not match test_iva_0010
    test_cases = [
        TestCaseResult(name="test_iva_0010", status="passed"),
    ]
    scenario_ids = ["IVA-001"]

    with pytest.raises(DriverError, match="No se encontró caso de test para el escenario"):
        map_test_cases_to_scenarios(test_cases, scenario_ids)


def test_map_test_cases_missing_scenario_raises_driver_error() -> None:
    test_cases = [
        TestCaseResult(name="test_iva_001", status="passed"),
    ]
    scenario_ids = ["IVA-001", "IVA-002"]

    with pytest.raises(DriverError, match="IVA-002"):
        map_test_cases_to_scenarios(test_cases, scenario_ids)


def test_map_test_cases_duplicate_for_scenario_raises_driver_error() -> None:
    test_cases = [
        TestCaseResult(name="test_iva_001_first", status="passed"),
        TestCaseResult(name="test_iva_001_second", status="passed"),
    ]
    scenario_ids = ["IVA-001"]

    with pytest.raises(AmbiguousMappingError) as raised:
        map_test_cases_to_scenarios(test_cases, scenario_ids)

    assert raised.value.scenario == "IVA-001"
    assert raised.value.cases == ("test_iva_001_first", "test_iva_001_second")
    assert "un subtest o un test parametrizado sale como otro caso" in str(raised.value)


def test_every_scenario_with_several_cases_is_kept_and_the_others_named() -> None:
    """Fable's review of #116: the other ambiguous scenarios are kept, and told one per line."""
    names = ["test_iva_001_a", "test_iva_001_b", "test_iva_002_a", "test_iva_002_b", "test_x_3"]
    cases = [TestCaseResult(name=name, status="passed") for name in names]

    with pytest.raises(AmbiguousMappingError) as raised:
        map_test_cases_to_scenarios(cases, ["IVA-001", "IVA-002"])

    assert raised.value.others == (("IVA-002", ("test_iva_002_a", "test_iva_002_b")),)
    assert also_ambiguous([("A-1", ["x", "w", "v"]), ("B-2", ("y", "z"))]) == [
        "El escenario 'A-1' también sale en 3 casos: ['x', 'w', 'v'].",
        "El escenario 'B-2' también sale en 2 casos: ['y', 'z'].",
    ]
    assert also_ambiguous([]) == []


def test_a_go_subtest_is_another_case_of_the_same_scenario_and_the_message_says_so() -> None:
    """G1 of 0.23.2: gotestsum writes `Test_X/fila` beside `Test_X`, and by name both are X."""
    cases = [
        TestCaseResult(name="Test_PLZ_007/despido", classname="acceptance"),
        TestCaseResult(name="Test_PLZ_007", classname="acceptance"),
    ]

    with pytest.raises(AmbiguousMappingError, match="Recorre los casos dentro de un solo test"):
        map_test_cases_to_scenarios(cases, ["PLZ-007"])


def test_map_test_cases_same_test_for_multiple_scenarios_raises_driver_error() -> None:
    test_cases = [
        TestCaseResult(name="test_iva_001_and_iva_002", status="passed"),
    ]
    scenario_ids = ["IVA-001", "IVA-002"]

    with pytest.raises(DriverError):
        map_test_cases_to_scenarios(test_cases, scenario_ids)


def test_condense_error_exit_code_tail_lines() -> None:
    lines = [f"line {i}" for i in range(100)]
    raw_error = "\n".join(lines)

    condensed = condense_error("lint", raw_error, max_chars=4000)
    assert condensed.startswith("Falló lint\n")
    # Should contain line 99 and line 60 (last 40 lines), but not line 50
    assert "line 99" in condensed
    assert "line 60" in condensed
    assert "line 50" not in condensed


def test_condense_error_junit_details_first_15_lines() -> None:
    details_lines = [f"trace line {i}" for i in range(30)]
    details = "\n".join(details_lines)

    test_cases = [
        TestCaseResult(name="test_pass", status="passed"),
        TestCaseResult(
            name="test_fail",
            status="failure",
            message="AssertionError",
            details=details,
        ),
    ]

    condensed = condense_error("unit", raw_error="", test_cases=test_cases, max_chars=4000)
    assert condensed.startswith("Falló unit\n")
    assert "test_fail" in condensed
    assert "AssertionError" in condensed
    assert "trace line 0" in condensed
    assert "trace line 14" in condensed
    assert "trace line 20" not in condensed
    assert "test_pass" not in condensed


def test_condense_error_strict_truncation() -> None:
    raw_error = "x" * 5000
    condensed = condense_error("L1", raw_error, max_chars=200)
    assert len(condensed) <= 200
    assert condensed.startswith("Falló L1")


def test_condense_error_truncation_keeps_both_ends_of_a_long_reason() -> None:
    raw_error = "motivo inicial " + "x" * 5000 + " resumen final"
    condensed = condense_error("L1", raw_error, max_chars=200)
    assert "motivo inicial" in condensed
    assert "resumen final" in condensed
    assert "[…]" in condensed


def test_condense_error_keeps_the_first_line_of_a_long_output() -> None:
    raw_error = "\n".join(["La suite se cayó", *(f"line {i}" for i in range(100))])
    condensed = condense_error("acceptance", raw_error)
    assert "La suite se cayó" in condensed
    assert "line 99" in condensed
    assert "line 40" not in condensed


def test_condense_error_reason_goes_before_the_cases() -> None:
    cases = [TestCaseResult("test_a", status="failure", message="m")]
    condensed = condense_error("x", "el motivo", cases)
    assert condensed.index("el motivo") < condensed.index("test_a")


def test_e12_current_scenario_survives_many_pending() -> None:
    """e12 (phase 2 of the audit): the failing scenario's reason and assertion survive 29 more."""
    long_trace = "\n".join(f"traza {line}" for line in range(40))
    cases = [
        TestCaseResult(
            f"test_iva_{index:03d}",
            status="failure",
            message="NotImplementedError",
            details=long_trace,
        )
        for index in range(1, 30)
    ]
    cases.append(
        TestCaseResult("test_iva_030", status="failure", message="assert 3 == 4 CLAVE", details="x")
    )

    condensed = condense_error("acceptance", "Escenario IVA-030 no pasó", cases)

    assert "no pasó" in condensed
    assert "CLAVE" in condensed


def test_e12_regression_reason_is_kept() -> None:
    cases = [TestCaseResult("test_iva_001", status="failure", message="m")]
    condensed = condense_error(
        "acceptance", "Regresión detectada en escenario verde previo: IVA-001", cases
    )
    assert "Regresión" in condensed


def test_e12_assertion_line_survives_long_details() -> None:
    details = "\n".join(f"    línea {line}" for line in range(30)) + "\nE   assert 110.1 == 110"
    cases = [TestCaseResult("t", status="error", details=details)]
    assert "E   assert" in condense_error("x", "", cases)


def test_condense_error_without_reason_or_cases_is_the_header() -> None:
    assert condense_error("x", "") == "Falló x"


def test_condense_error_ignores_cases_that_did_not_fail() -> None:
    cases = [
        TestCaseResult("test_ok", status="passed"),
        TestCaseResult("test_skip", status="skipped"),
        TestCaseResult("test_bad", status="error"),
    ]
    condensed = condense_error("x", "", cases)
    assert "test_bad" in condensed
    assert "test_ok" not in condensed
    assert "test_skip" not in condensed


def test_condense_error_every_failed_case_keeps_its_message_before_any_detail() -> None:
    cases = [
        TestCaseResult(f"test_{i}", status="failure", message=f"motivo-{i}", details="d\n" * 400)
        for i in range(30)
    ]
    condensed = condense_error("x", "", cases, max_chars=2000)
    assert len(condensed) <= 2000
    assert all(f"motivo-{i}\n" in condensed for i in range(30))


def test_condense_error_counts_the_cases_that_do_not_fit() -> None:
    cases = [TestCaseResult(f"test_{i}", status="failure") for i in range(100)]
    condensed = condense_error("x", "", cases, max_chars=300)
    assert len(condensed) <= 300
    assert "test_0" in condensed
    shown = sum(f"test_{i}\n" in condensed for i in range(100))
    assert f"y {100 - shown} casos fallidos más" in condensed


def test_condense_error_long_reason_leaves_room_for_the_cases() -> None:
    cases = [TestCaseResult("test_a", status="failure", message="CLAVE")]
    condensed = condense_error("x", "r" * 10000, cases, max_chars=500)
    assert "CLAVE" in condensed
    assert len(condensed) <= 500


def test_condense_error_detail_budget_is_shared_between_cases() -> None:
    cases = [
        TestCaseResult("test_a", status="failure", details="primero\n" + "a\n" * 14),
        TestCaseResult("test_b", status="failure", details="segundo\n" + "b\n" * 14),
    ]
    condensed = condense_error("x", "", cases, max_chars=4000)
    assert "primero" in condensed
    assert "segundo" in condensed


def test_condense_error_long_message_is_bounded_per_case() -> None:
    cases = [
        TestCaseResult("test_a", status="failure", message="a" * 2000),
        TestCaseResult("test_b", status="failure", message="SEGUNDO"),
    ]
    assert "SEGUNDO" in condense_error("x", "", cases, max_chars=1000)


def test_condense_error_tiny_limit_is_still_strict() -> None:
    assert condense_error("control-con-nombre-largo", "motivo", max_chars=5) == "Falló"


@pytest.mark.parametrize(
    "line",
    ["E   assert 1 == 2", "assert total == 3", "ValueError: mal", "RuntimeException in x"],
)
def test_condense_error_assertion_lines_survive_past_the_head(line: str) -> None:
    details = "\n".join([*(f"marco {i}" for i in range(30)), line, "pie"])
    cases = [TestCaseResult("t", status="failure", details=details)]
    condensed = condense_error("x", "", cases)
    assert line in condensed
    assert "marco 14" in condensed
    assert "marco 15" not in condensed
    assert "pie" not in condensed


def test_condense_error_assertion_lines_are_capped_from_the_end() -> None:
    lines = [f"marco {i}" for i in range(20)] + [f"E   linea-{i}x" for i in range(30)]
    cases = [TestCaseResult("t", status="failure", details="\n".join(lines))]
    condensed = condense_error("x", "", cases)
    assert "linea-29x" in condensed
    assert "linea-20x" in condensed
    assert "linea-19x" not in condensed


def test_condense_error_exact_format() -> None:
    long_details = "\n".join([*(f"m{i}" for i in range(16)), "E   assert 1 == 2"])
    cases = [
        TestCaseResult("test_a", status="failure", message=" corto ", details=long_details),
        TestCaseResult("test_b", status="error"),
    ]
    head = "\n".join(f"    m{i}" for i in range(15))
    assert condense_error("x", "el motivo", cases) == (
        "Falló x\n\nel motivo\n\n"
        f"- test_a\n  Mensaje: corto\n  Detalle:\n{head}\n    ...\n    E   assert 1 == 2"
        "\n\n- test_b"
    )


def test_condense_error_blank_details_add_no_section() -> None:
    cases = [TestCaseResult("test_a", status="failure", details="")]
    assert condense_error("x", "", cases) == "Falló x\n\n- test_a"


def test_condense_error_keeps_a_40_line_reason_verbatim() -> None:
    reason = "\n".join(f"linea {i}" for i in range(40))
    assert condense_error("x", reason) == f"Falló x\n\n{reason}"


def test_condense_error_of_41_lines_adds_nothing_between_reason_and_tail() -> None:
    lines = [f"linea {i}" for i in range(41)]
    assert condense_error("x", "\n".join(lines)) == "\n".join(
        ["Falló x", "", "linea 0", *lines[1:]]
    )


def test_condense_error_fills_the_limit_exactly_with_a_long_reason() -> None:
    condensed = condense_error("L1", "x" * 5000, max_chars=200)
    assert len(condensed) == 200


def test_condense_error_text_at_the_limit_is_not_clipped() -> None:
    reason = "x" * (200 - len("Falló L1\n\n"))
    assert condense_error("L1", reason, max_chars=200) == f"Falló L1\n\n{reason}"


def test_condense_error_clip_keeps_as_much_of_the_end_as_of_the_start() -> None:
    condensed = condense_error("x", "a" * 3000 + "z" * 3000, max_chars=200)
    assert abs(condensed.count("a") - condensed.count("z")) <= 1


def test_condense_error_limit_too_small_for_the_clip_marker() -> None:
    condensed = condense_error("x", "abcdefghij", max_chars=len("Falló x\n\n") + 3)
    assert condensed.endswith("abc")


def test_condense_error_limit_of_exactly_the_clip_marker() -> None:
    condensed = condense_error("x", "abcdefghij", max_chars=len("Falló x\n\n") + 5)
    assert condensed.endswith("abcde")


def test_condense_error_long_reason_does_not_push_the_count_out() -> None:
    cases = [TestCaseResult(f"test_{i}", status="failure") for i in range(100)]
    condensed = condense_error("x", "r" * 5000, cases, max_chars=600)
    assert "casos fallidos más" in condensed


def test_condense_error_reason_gets_half_of_the_budget() -> None:
    cases = [TestCaseResult("test_a", status="failure", details="d\n" * 500)]
    condensed = condense_error("x", "r" * 5000, cases, max_chars=1000)
    assert condensed.count("r") >= 480


def test_condense_error_last_case_gets_its_share_of_detail() -> None:
    cases = [
        TestCaseResult(f"test_{i}", status="failure", details="\n".join(["y" * 80] * 15))
        for i in range(3)
    ]
    condensed = condense_error("x", "", cases, max_chars=1500)
    shares = [len(part) for part in condensed.split("\n\n- ")[1:]]
    assert min(shares) > max(shares) / 2


def test_full_error_exact_format() -> None:
    cases = [TestCaseResult("test_a", status="failure", message=" m ", details="  d1\nd2\n")]
    assert render_full_error("x", " r ", cases, " salida ") == (
        "Falló x\n\nr\n\n- test_a\n  Mensaje: m\n  d1\nd2\n\nSalida:\nsalida\n"
    )


def test_full_error_keeps_everything() -> None:
    cases = [
        TestCaseResult(
            f"test_{i}",
            status="failure",
            message=f"mensaje-{i}",
            details="\n".join(f"detalle-{i}-{n}" for n in range(50)),
        )
        for i in range(40)
    ]
    full = render_full_error("acceptance", "el motivo", cases, output="salida cruda")
    assert full.startswith("Falló acceptance\n")
    assert full.index("el motivo") < full.index("test_0")
    assert all(f"mensaje-{i}" in full and f"detalle-{i}-49" in full for i in range(40))
    assert full.endswith("salida cruda\n")


def test_full_error_skips_cases_that_did_not_fail() -> None:
    full = render_full_error("x", "m", [TestCaseResult("test_ok", status="passed")])
    assert "test_ok" not in full
    assert "Salida:" not in full


def test_acceptance_failure_is_none_when_current_and_greens_pass() -> None:
    mapped = {
        "IVA-001": TestCaseResult("test_iva_001"),
        "IVA-002": TestCaseResult("test_iva_002"),
        "IVA-003": TestCaseResult("test_iva_003", status="failure"),
    }
    assert acceptance_failure("IVA-002", ["IVA-001"], mapped) is None


def test_acceptance_failure_keeps_only_the_current_scenario() -> None:
    current = TestCaseResult("test_iva_002", status="failure", message="m")
    pending = TestCaseResult("test_iva_003", status="failure")
    failure = acceptance_failure("IVA-002", [], {"IVA-002": current, "IVA-003": pending})
    assert failure == ("Escenario IVA-002 no pasó (failure)", (current,))


def test_acceptance_failure_names_a_skipped_current_scenario() -> None:
    current = TestCaseResult("test_iva_001", status="skipped")
    failure = acceptance_failure("IVA-001", [], {"IVA-001": current})
    assert failure is not None
    assert "skipped" in failure[0]
    assert failure[1] == (current,)


def test_acceptance_failure_reports_every_regression() -> None:
    mapped = {
        "IVA-001": TestCaseResult("test_iva_001", status="failure"),
        "IVA-002": TestCaseResult("test_iva_002", status="error"),
        "IVA-003": TestCaseResult("test_iva_003"),
    }
    failure = acceptance_failure("IVA-003", ["IVA-001", "IVA-002"], mapped)
    assert failure is not None
    reason, cases = failure
    assert "Regresión detectada en escenario verde previo: IVA-001" in reason
    assert "Regresión detectada en escenario verde previo: IVA-002" in reason
    assert cases == (mapped["IVA-001"], mapped["IVA-002"])


def test_acceptance_failure_guards_the_tests_a_person_still_has_to_assert() -> None:
    """A1 (0.33.0): a candidate that breaks one is rejected as a regression, naming it."""
    guarded = TestCaseResult("test_iva_003", status="failure")
    mapped = {"IVA-002": TestCaseResult("test_iva_002"), "IVA-003": guarded}

    failure = acceptance_failure("IVA-002", [], mapped, ["IVA-003"])

    assert failure is not None
    assert failure[0] == guarded_regression("IVA-003")
    assert "el test de IVA-003, que el código ya cumplía, deja de pasar" in failure[0]
    assert failure[1] == (guarded,)
    assert acceptance_failure("IVA-002", [], mapped) is None, "unguarded it is only pending"
    passing = {**mapped, "IVA-003": TestCaseResult("test_iva_003")}
    assert acceptance_failure("IVA-002", [], passing, ["IVA-003"]) is None


def test_a_guarded_test_without_a_result_is_broken_too() -> None:
    failure = acceptance_failure(None, [], {}, ["IVA-003"])
    assert failure == (guarded_regression("IVA-003"), ())
    assert broken_guarded(["A", "B", "C"], {"A": "passed", "B": "failure"}) == ["B", "C"]
    assert broken_guarded(["A"], {"A": TestCaseResult("t")}) == []


def test_a_quarantine_names_the_guarded_tests_its_attempt_broke() -> None:
    assert guarded_quarantine_note(["C"]) == (
        "El intento rompió el test de C, que el código ya cumplía y que espera la afirmación de "
        "una persona: mira esa afirmación primero."
    )
    assert guarded_quarantine_note(["C", "D"]).startswith("El intento rompió los tests de C, D,")


def test_acceptance_failure_lists_one_reason_per_line() -> None:
    failure = acceptance_failure("IVA-002", ["IVA-001"], {})
    assert failure is not None
    assert failure[0] == (
        "Escenario IVA-002 no pasó (sin resultado)\n"
        "Regresión detectada en escenario verde previo: IVA-001"
    )


def test_acceptance_failure_puts_the_current_scenario_before_regressions() -> None:
    current = TestCaseResult("test_iva_002", status="failure")
    green = TestCaseResult("test_iva_001", status="failure")
    failure = acceptance_failure("IVA-002", ["IVA-001"], {"IVA-001": green, "IVA-002": current})
    assert failure is not None
    assert failure[0].index("IVA-002") < failure[0].index("Regresión")
    assert failure[1] == (current, green)


def test_acceptance_failure_without_results_for_the_ids() -> None:
    failure = acceptance_failure("IVA-002", ["IVA-001"], {})
    assert failure is not None
    assert "sin resultado" in failure[0]
    assert "IVA-001" in failure[0]
    assert failure[1] == ()


FAILED_CASE = TestCaseResult("t", status="failure")
ERROR_CASE = TestCaseResult("t", status="error")
PASSED_CASE = TestCaseResult("t")


def test_run_outcome_spec_conflict_wins() -> None:
    code, reason = run_outcome(
        {"IVA-001": "quarantined", "IVA-002": "quarantined"},
        {"IVA-001": "spec_conflict", "IVA-002": "intentos agotados"},
    )
    assert code == ExitCode.SPEC_CONFLICT
    assert "IVA-001" in reason
    assert "IVA-002" not in reason


def test_run_outcome_exhausted_attempts() -> None:
    code, reason = run_outcome(
        {"IVA-001": "green", "IVA-002": "quarantined"}, {"IVA-002": "intentos agotados"}
    )
    assert code == ExitCode.QUARANTINED
    assert "IVA-002" in reason
    assert "IVA-001" not in reason
    assert "report.md" in reason


def test_run_outcome_quarantined_status_without_reason() -> None:
    code, _ = run_outcome({"IVA-001": "quarantined"}, {})
    assert code == ExitCode.QUARANTINED


def test_run_outcome_reason_without_status_still_quarantines() -> None:
    code, _ = run_outcome({}, {"IVA-001": "intentos agotados"})
    assert code == ExitCode.QUARANTINED


@pytest.mark.parametrize(
    "path",
    ["src/x.pth", "src/a-1.0.dist-info/METADATA", "tests/unit/conftest.py", "src/a/.gitignore"],
)
def test_forbidden_paths_match_any_component(path: str) -> None:
    patterns = ["*.pth", "*.dist-info", "conftest.py", ".gitignore"]
    assert forbidden_paths([path, "src/bien.py"], patterns) == [path]


def test_forbidden_paths_do_not_match_substrings() -> None:
    assert forbidden_paths(["src/myconftest.py.txt"], ["conftest.py"]) == []
    assert forbidden_paths(["src/x.pth.bak"], ["*.pth"]) == []


def test_forbidden_paths_with_no_patterns() -> None:
    assert forbidden_paths(["src/x.pth"], []) == []


@pytest.mark.parametrize("line", ["x = 1  # NOQA", "y  #noqa", "z  # NoQa: E501"])
def test_banned_matches_ignore_case(line: str) -> None:
    assert banned_matches([line], [r"#\s*noqa"]) == [r"#\s*noqa"]


def test_banned_matches_lists_each_pattern_once_and_sorted() -> None:
    lines = ["# b", "# a", "# b"]
    assert banned_matches(lines, ["# b", "# a", "# c"]) == ["# a", "# b"]


def test_banned_matches_clean_lines() -> None:
    assert banned_matches(["x = 1"], [r"#\s*noqa"]) == []


def test_suppression_matches_joins_literals_and_patterns_once_and_sorted() -> None:
    lines = ["x = 1  # noqa", "sys.path.insert(0, 'src')", "y = 2  # noqa"]

    found = suppression_matches(lines, ["# noqa", "# type: ignore"], [r"\bsys\.path\b"])

    assert found == ["# noqa", r"\bsys\.path\b"]
    assert suppression_matches(["x = 1"], ["# noqa"], [r"\bsys\.path\b"]) == []


_LITERALS = ["# noqa", "# type: ignore"]
_PATTERNS = [r"#\s*noqa", r"\bsys\.path\.(insert|append)\b"]
_IMPORT = "            from verifactu_py.services.xml_validator import (  # noqa: PLC0415"

# F72: what a change adds and removes, and what the suppressions rule refuses of it.
_MOVES: list[tuple[str, list[str], list[str], list[str]]] = [
    ("juntar tres en una", [_IMPORT.strip()], [_IMPORT] * 3, []),
    ("mover a otro módulo", ["    def f(x):  # noqa: ARG001"], ["def f(x):  # noqa: ARG001"], []),
    ("reindentar", ["        y = g()  # noqa: E501"], ["    y = g()  # noqa: E501"], []),
    ("sin supresiones", ["x = 1"], ["y = 2"], []),
    ("quitar una", [], ["x = 1  # noqa"], []),
    ("añadir una", ["x = 1  # noqa: E501"], [], ["# noqa: E501"]),
    (
        "una más de las que había",
        ["a  # noqa: E501", "b  # noqa: E501"],
        ["a  # noqa: E501"],
        ["# noqa: E501"],
    ),
    ("cambiar su código", ["x = 1  # noqa: F401"], ["x = 1  # noqa: E501"], ["# noqa: F401"]),
    ("ampliarla", ["x = 1  # noqa"], ["x = 1  # noqa: E501"], ["# noqa"]),
    (
        "type: ignore con código",
        ["x = f()  # type: ignore[arg-type]"],
        ["x = f()  # type: ignore"],
        ["# type: ignore[arg-type]"],
    ),
    (
        "un patrón con otro argumento",
        ["sys.path.insert(0, 'otro')"],
        ["sys.path.insert(0, 'src')"],
        ["sys.path.insert(0, 'otro')"],
    ),
    ("un patrón movido", ["    sys.path.append(p)"], ["sys.path.append(p)"], []),
]


@pytest.mark.parametrize(
    ("added", "removed", "found"), [m[1:] for m in _MOVES], ids=[m[0] for m in _MOVES]
)
def test_suppressions_not_moved_refuses_only_what_the_change_adds(
    added: list[str], removed: list[str], found: list[str]
) -> None:
    assert suppressions_not_moved(added, removed, _LITERALS, _PATTERNS) == found


def test_suppressions_not_moved_counts_literal_and_pattern_of_one_line_once_each() -> None:
    """`# noqa` is both a literal and a pattern of the profile: both keys are its same text."""
    assert suppressions_not_moved(
        ["x  # noqa", "y  # noqa"], ["x  # noqa"], _LITERALS, _PATTERNS
    ) == ["# noqa"]


def test_describe_suppressions_names_each_finding_once() -> None:
    assert describe_suppressions(["b", "a", "b"]) == (
        "Se detectaron supresiones no permitidas: a, b"
    )


def test_run_outcome_exact_reasons() -> None:
    conflict = {"IVA-001": "spec_conflict", "IVA-002": "spec_conflict"}
    assert run_outcome({}, conflict)[1] == (
        "Conflicto de especificación en IVA-001, IVA-002. Detalle en .lictor/report.md"
    )
    status = {"IVA-001": "quarantined", "IVA-002": "quarantined"}
    assert run_outcome(status, {})[1] == (
        "Escenarios en cuarentena: IVA-001, IVA-002. Detalle en .lictor/report.md"
    )


def test_run_outcome_all_green() -> None:
    code, reason = run_outcome({"IVA-001": "green", "IVA-002": "green"}, {})
    assert code == ExitCode.OK
    assert "2" in reason


@pytest.mark.parametrize(
    ("status", "failures", "expected"),
    [
        ("error", 0, 1),
        ("error", 1, 2),
        ("ok", 1, 0),
        ("max_turns", 1, 0),
        ("timeout", 1, 0),
        ("rate_limited", 1, 0),
    ],
)
def test_count_agent_failures_only_counts_consecutive_errors(
    status: AgentStatus, failures: int, expected: int
) -> None:
    assert count_agent_failures(status, failures) == expected


def test_agent_failure_limit_stops_before_a_third_call() -> None:
    assert AGENT_FAILURE_LIMIT == 2


@pytest.mark.parametrize(
    ("status", "failures", "expected"),
    [
        ("auth", 0, True),
        ("error", AGENT_FAILURE_LIMIT, True),
        ("error", AGENT_FAILURE_LIMIT - 1, False),
        ("ok", 0, False),
        ("max_turns", 0, False),
    ],
)
def test_is_agent_unavailable(status: AgentStatus, failures: int, expected: bool) -> None:
    assert is_agent_unavailable(status, failures) is expected


_ANCHOR = {"head": "a" * 40, "seal": "sha256:s", "repo": "sha256:r"}


def test_anchor_without_differences_has_no_problems() -> None:
    assert anchor_problems(_ANCHOR, _ANCHOR, {"a" * 40}) == []


def test_anchor_accepts_a_head_the_run_knows() -> None:
    observed = {**_ANCHOR, "head": "b" * 40}
    assert anchor_problems(_ANCHOR, observed, {"a" * 40, "b" * 40}) == []


def test_anchor_reports_a_moved_head_with_both_values() -> None:
    observed = {**_ANCHOR, "head": "b" * 40}
    problems = anchor_problems(_ANCHOR, observed, {"a" * 40})
    assert problems == [f"HEAD está en {'b' * 12} y la ejecución lo dejó en {'a' * 12}"]


def test_anchor_reports_a_head_that_could_not_be_read() -> None:
    problems = anchor_problems(_ANCHOR, {"seal": _ANCHOR["seal"]}, {"a" * 40})
    assert problems == [f"HEAD está en  y la ejecución lo dejó en {'a' * 12}"]


def test_anchor_reports_a_forged_seal() -> None:
    observed = {**_ANCHOR, "seal": "sha256:otro"}
    assert anchor_problems(_ANCHOR, observed, {"a" * 40}) == [
        ".lictor/seal.json no es el que escribió la ejecución"
    ]


def test_anchor_reports_a_missing_seal() -> None:
    observed = {**_ANCHOR, "seal": ""}
    assert len(anchor_problems(_ANCHOR, observed, {"a" * 40})) == 1


def test_anchor_before_sealing_ignores_the_seal() -> None:
    assert anchor_problems({**_ANCHOR, "seal": ""}, _ANCHOR, {"a" * 40}) == []


def test_anchor_of_a_run_that_recorded_nothing_has_no_problems() -> None:
    assert anchor_problems({}, _ANCHOR, set()) == []


@pytest.mark.parametrize(
    ("path", "in_tree", "deleted", "expected"),
    [
        ("tests/unit", True, [], "present"),
        ("tests/unit", True, ["tests/unit/test_a.py"], "present"),
        ("tests/unit", False, [], "absent"),
        ("tests/unit", False, ["tests/unit/test_a.py"], "removed"),
        ("tests/unit/", False, ["tests/unit/test_a.py"], "removed"),
        ("tests/unit", False, ["tests/unit"], "removed"),
        ("tests/unit", False, ["tests/unittest/test_a.py", "src/tests/unit/x.py"], "absent"),
    ],
)
def test_control_path_status_tells_absent_from_removed(
    path: str, in_tree: bool, deleted: list[str], expected: str
) -> None:
    """Only a path the base never had lets a control be skipped; removing one fails it."""
    assert control_path_status(path, in_tree=in_tree, deleted=deleted) == expected


@pytest.mark.parametrize(
    ("required", "installed", "expected"),
    [
        (None, (), None),
        ("pytest_cov.plugin", ("pytest_cov.plugin", "xdist.plugin"), None),
        ("pytest_cov.plugin", ("xdist.plugin",), "pytest_cov.plugin"),
        ("pytest_cov.plugin", (), "pytest_cov.plugin"),
    ],
)
def test_missing_plugin_is_only_what_the_environment_is_known_to_lack(
    required: str | None, installed: tuple[str, ...], expected: str | None
) -> None:
    assert missing_plugin(required, installed) == expected


# --- Phase 5: the oracle and the cycle of scenarios ---

IDS = ["IVA-001", "IVA-002"]
FILES = dict.fromkeys(IDS, "features/iva.feature")
Status = Literal["passed", "failure", "error", "skipped"]


def _linked(name: str, sid: str = "", feature: str = "features/iva.feature") -> TestCaseResult:
    props = {"lictor.scenario": sid, "lictor.feature": feature} if sid else {}
    return TestCaseResult(name=name, properties=props)


def test_map_by_scenario_follows_the_scenario_executed() -> None:
    first, second = _linked("test_uno", "IVA-001"), _linked("test_dos", "IVA-002")

    mapped = map_test_cases_to_scenarios([second, first], IDS, link="scenario", files=FILES)

    assert mapped == {"IVA-001": first, "IVA-002": second}


def test_map_by_scenario_ignores_tests_that_execute_no_scenario() -> None:
    helper = _linked("test_ayuda")
    first, second = _linked("test_iva_001", "IVA-001"), _linked("test_iva_002", "IVA-002")

    mapped = map_test_cases_to_scenarios([helper, first, second], IDS, link="scenario", files=FILES)

    assert unmapped_cases([helper, first, second], mapped) == [helper]


def test_map_by_scenario_rejects_a_test_named_after_a_scenario_it_does_not_execute() -> None:
    with pytest.raises(DriverError, match=r"test_iva_001 lleva el ID de IVA-001.*no ejecuta"):
        map_test_cases_to_scenarios([_linked("test_iva_001")], IDS, link="scenario", files=FILES)


def test_map_by_scenario_rejects_a_name_that_contradicts_the_scenario() -> None:
    cases = [_linked("test_iva_001", "IVA-002"), _linked("test_x", "IVA-001")]
    with pytest.raises(DriverError, match="nombre, pero ejecuta el escenario IVA-002"):
        map_test_cases_to_scenarios(cases, IDS, link="scenario", files=FILES)


def test_map_by_scenario_accepts_a_name_that_agrees() -> None:
    cases = [_linked("test_iva_001", "IVA-001"), _linked("test_iva_002", "IVA-002")]
    assert (
        map_test_cases_to_scenarios(cases, IDS, link="scenario", files=FILES)["IVA-001"] is cases[0]
    )


@pytest.mark.parametrize(
    "feature",
    ["", "features/copia.txt", "features/otra.feature", "otros/iva.feature", "features/iva"],
)
def test_map_by_scenario_requires_the_scenario_s_own_file(feature: str) -> None:
    """Before the seal a driver may write another file with the same tag, `.feature` or not."""
    cases = [_linked("test_a", "IVA-001", feature), _linked("test_b", "IVA-002")]
    with pytest.raises(
        DriverError, match=r"ejecuta IVA-001 desde .*no desde features/iva\.feature"
    ):
        map_test_cases_to_scenarios(cases, IDS, link="scenario", files=FILES)


def test_map_by_scenario_reads_each_scenario_from_its_own_file() -> None:
    files = {"IVA-001": "features/a.feature", "IVA-002": "features/sub/b.feature"}
    first = _linked("test_a", "IVA-001", "features/a.feature")
    second = _linked("test_b", "IVA-002", "features/sub/b.feature")

    assert map_test_cases_to_scenarios([first, second], IDS, link="scenario", files=files) == {
        "IVA-001": first,
        "IVA-002": second,
    }
    swapped = [_linked("test_a", "IVA-001", "features/sub/b.feature"), second]
    with pytest.raises(DriverError, match=r"no desde features/a\.feature"):
        map_test_cases_to_scenarios(swapped, IDS, link="scenario", files=files)


@pytest.mark.parametrize("files", [None, {"IVA-002": "features/iva.feature"}])
def test_map_by_scenario_links_no_scenario_whose_file_it_does_not_know(
    files: dict[str, str] | None,
) -> None:
    cases = [_linked("test_a", "IVA-001"), _linked("test_b", "IVA-002")]
    with pytest.raises(DriverError) as raised:
        map_test_cases_to_scenarios(cases, IDS, link="scenario", files=files)
    told = str(raised.value)
    if files is None:
        # Both tests have the same problem: one line names them (Fable's review of #116).
        assert told == (
            "2 tests ejecutan su escenario desde otro fichero que el suyo: test_a (IVA-001 desde "
            "features/iva.feature, no desde el fichero de su escenario), test_b (IVA-002 desde "
            "features/iva.feature, no desde el fichero de su escenario)"
        )
    else:
        assert told == (
            "El test test_a ejecuta IVA-001 desde features/iva.feature, "
            "no desde el fichero de su escenario"
        )


def test_map_by_name_ignores_the_files() -> None:
    case = TestCaseResult(name="test_iva_001")
    files = {"IVA-001": "features/otra.feature"}
    assert map_test_cases_to_scenarios([case], ["IVA-001"], files=files) == {"IVA-001": case}


def test_map_by_scenario_requires_one_test_per_scenario() -> None:
    with pytest.raises(DriverError, match="Ningún test ejecuta el escenario 'IVA-002'"):
        map_test_cases_to_scenarios(
            [_linked("test_a", "IVA-001")], IDS, link="scenario", files=FILES
        )
    twice = [_linked("a", "IVA-001"), _linked("b", "IVA-001"), _linked("c", "IVA-002")]
    with pytest.raises(AmbiguousMappingError, match=r"'IVA-001' sale en 2 casos.*\['a', 'b'\]"):
        map_test_cases_to_scenarios(twice, IDS, link="scenario", files=FILES)


def test_map_by_scenario_rejects_a_test_that_executes_two_scenarios() -> None:
    both = TestCaseResult(
        name="t", properties={"lictor.scenario": "IVA-001 IVA-002", "lictor.feature": "features/f"}
    )
    with pytest.raises(DriverError, match="varios escenarios"):
        map_test_cases_to_scenarios([both], IDS, link="scenario", files=FILES)


def test_map_by_name_stays_the_default() -> None:
    case = TestCaseResult(name="test_iva_001")
    assert map_test_cases_to_scenarios([case], ["IVA-001"]) == {"IVA-001": case}


def test_unmapped_cases_compares_identity_not_equality() -> None:
    first, twin = TestCaseResult(name="t"), TestCaseResult(name="t")
    assert unmapped_cases([first, twin], {"IVA-001": first}) == [twin]


def test_classify_scenarios_by_their_recorded_hash() -> None:
    current = {"A-1": "h1", "A-2": "h2", "A-3": "h3", "A-4": "h4"}
    recorded: dict[str, str | None] = {"A-1": "h1", "A-2": "viejo", "A-4": None}

    assert classify_scenarios(current, recorded) == {
        "A-1": "green",
        "A-2": "reopened",
        "A-3": "new",
        "A-4": "reopened",
    }


ORACLE = RedOracle(
    red_kinds=("assertion", "not_implemented"), writable=("src/",), driver=("tests/acceptance/",)
)


def _failed(kind: str = "", origin: str = "") -> TestCaseResult:
    props = {"lictor.failure": kind, "lictor.origin": origin} if kind or origin else {}
    return TestCaseResult(name="test_iva_001", status="failure", properties=props)


@pytest.mark.parametrize(
    ("kind", "origin"),
    [
        ("assertion", "tests/acceptance/test_iva.py"),
        ("assertion", ""),
        ("not_implemented", "src/iva/__init__.py"),
        ("not_implemented", "src"),
    ],
)
def test_valid_red_kinds(kind: str, origin: str) -> None:
    assert red_failure_problem(_failed(kind, origin), ORACLE) is None


@pytest.mark.parametrize(
    ("kind", "origin", "expected"),
    [
        (
            "error",
            "tests/acceptance/test_iva.py",
            "falla con error en tests/acceptance/test_iva.py",
        ),
        ("error", "", "falla con error"),
        ("", "", "falla con un fallo sin clasificar"),
        ("not_implemented", "tests/acceptance/test_iva.py", "desde tests/acceptance/test_iva.py"),
        ("not_implemented", "", "desde fuera del proyecto, no desde la interfaz en src/"),
        ("not_implemented", "srcx/iva.py", "desde srcx/iva.py"),
    ],
)
def test_invalid_red_kinds(kind: str, origin: str, expected: str) -> None:
    problem = red_failure_problem(_failed(kind, origin), ORACLE)
    assert problem is not None
    assert expected in problem


def test_not_implemented_inside_a_driver_nested_in_writable_is_invalid() -> None:
    oracle = RedOracle(("not_implemented",), writable=("tests/",), driver=("tests/acceptance/",))
    assert red_failure_problem(_failed("not_implemented", "tests/acceptance/x.py"), oracle)


# S38: `python-uv` lets the agent write its unit tests in `tests/unit/`; a helper there that raises
# NotImplementedError is no interface, and the red it gives proves nothing of the code.
CODE_ORACLE = RedOracle(
    ("not_implemented",),
    writable=("src/", "tests/unit/"),
    driver=("tests/acceptance/",),
    code=("src/",),
)


def test_not_implemented_from_the_agents_tests_is_no_valid_red() -> None:
    problem = red_failure_problem(_failed("not_implemented", "tests/unit/helpers.py"), CODE_ORACLE)

    assert problem == (
        "lanza NotImplementedError desde tests/unit/helpers.py, no desde la interfaz en src/"
    )


def test_not_implemented_from_the_code_is_a_valid_red() -> None:
    assert red_failure_problem(_failed("not_implemented", "src/iva/x.py"), CODE_ORACLE) is None


def test_code_excluded_from_the_code_paths_is_no_interface() -> None:
    oracle = RedOracle(
        ("not_implemented",), writable=("pkg/",), code=("pkg/",), code_exclude=("*_test.go",)
    )

    assert red_failure_problem(_failed("not_implemented", "pkg/x_test.go"), oracle) is not None
    assert red_failure_problem(_failed("not_implemented", "pkg/x.go"), oracle) is None


def test_without_red_kinds_any_failure_is_a_red() -> None:
    assert red_failure_problem(_failed("error", "tests/acceptance/x.py"), RedOracle()) is None


def _case(status: Status, kind: str = "assertion") -> TestCaseResult:
    props = {"lictor.failure": kind} if status != "passed" else {}
    return TestCaseResult(name=f"t_{status}", status=status, properties=props)


def test_judge_red_keeps_greens_passing_and_pendings_failing() -> None:
    mapped = {"G": _case("passed"), "N": _case("failure"), "R": _case("error", "not_implemented")}
    classes: dict[str, ScenarioClass] = {"G": "green", "N": "new", "R": "reopened"}

    verdict = judge_red(mapped, classes, RedOracle(), driver_fresh=True)

    assert verdict.ok
    assert verdict.pending == ("N", "R")
    assert (verdict.register, verdict.unproven, verdict.cases) == ((), (), ())
    assert verdict.respecified == ()


def test_judge_red_reports_a_broken_green_with_its_case() -> None:
    broken = _case("failure")
    verdict = judge_red({"G": broken}, {"G": "green"}, RedOracle(), driver_fresh=False)

    assert not verdict.ok
    assert verdict.problems == ("El escenario G estaba en verde y ahora no pasa: t_failure",)
    assert verdict.cases == (broken,)
    assert verdict.problem_of == {"G": verdict.problems[0]}


def _undefined(*steps: str) -> TestCaseResult:
    """A test whose scenario has steps without a definition, under a stub that raised first."""
    return TestCaseResult(
        name="test_con_004",
        status="failure",
        properties={
            "lictor.failure": "not_implemented",
            "lictor.origin": "src/x.py",
            "lictor.undefined_step": "[" + ", ".join(steps) + "]",
        },
    )


def test_judge_red_names_an_undefined_step_before_the_rule_of_the_red() -> None:
    """Phase 7: a stub in the Given hid an undefined When; the red now names it first."""
    case = _undefined('["Cuando", 47, "calculo el riesgo"]')
    oracle = RedOracle(red_kinds=("not_implemented",), writable=("src",), driver=("tests/acc",))

    verdict = judge_red({"CON-004": case}, {"CON-004": "new"}, oracle, driver_fresh=True)

    assert verdict.undefined == ("CON-004",)
    assert verdict.problems == (
        "El test test_con_004 del escenario CON-004 no tiene definido el paso «Cuando calculo el "
        "riesgo» (línea 47): defínelo en tests/acc",
    )
    assert verdict.cases == (case,)
    assert verdict.pending == ()


def test_judge_red_names_every_undefined_step_of_a_scenario() -> None:
    """M3: a second undefined step would cost a second attempt if only the first were named."""
    case = _undefined('["Cuando", 47, "a"]', '["Entonces", 48, "b"]')

    verdict = judge_red({"G": case}, {"G": "green"}, RedOracle(), driver_fresh=False)

    assert verdict.undefined == ("G",)
    assert verdict.problems[0].endswith(
        "no tiene definidos los pasos «Cuando a» (línea 47), «Entonces b» (línea 48): defínelos "
        "en el driver"
    )


def test_judge_red_reports_a_scenario_without_result() -> None:
    verdict = judge_red({}, {"N": "new"}, RedOracle(), driver_fresh=True)
    assert verdict.problems == ("El escenario N no tiene resultado",)


def test_judge_red_registers_a_reopened_scenario_a_sealed_driver_passes() -> None:
    verdict = judge_red({"R": _case("passed")}, {"R": "reopened"}, ORACLE, driver_fresh=False)
    assert (verdict.ok, verdict.register, verdict.pending) == (True, ("R",), ())
    assert (verdict.unproven, verdict.respecified) == ((), ())


def test_judge_red_leaves_a_reopened_scenario_that_passes_a_fresh_driver_to_a_person() -> None:
    """The step may still hold the old value: nothing tells it from a test that doesn't check."""
    verdict = judge_red({"R": _case("passed")}, {"R": "reopened"}, ORACLE, driver_fresh=True)
    assert (verdict.ok, verdict.respecified) == (True, ("R",))
    assert (verdict.register, verdict.unproven, verdict.pending) == ((), (), ())


def test_judge_red_registers_a_new_scenario_a_sealed_driver_already_proved() -> None:
    verdict = judge_red({"N": _case("passed")}, {"N": "new"}, ORACLE, driver_fresh=False)
    assert (verdict.ok, verdict.register, verdict.unproven) == (True, ("N",), ())


def test_judge_red_cannot_prove_a_new_scenario_that_passes_with_a_fresh_driver() -> None:
    verdict = judge_red({"N": _case("passed")}, {"N": "new"}, ORACLE, driver_fresh=True)
    assert (verdict.ok, verdict.register, verdict.unproven) == (True, (), ("N",))
    assert verdict.respecified == ()


@pytest.mark.parametrize("cls", ["new", "reopened"])
def test_judge_red_leaves_to_a_person_what_the_seal_was_sealed_without(cls: ScenarioClass) -> None:
    """0.33.0: it passes as it did at the seal; the sealed driver never proved it."""
    verdict = judge_red(
        {"N": _case("passed"), "M": _case("passed")},
        {"N": cls, "M": cls},
        ORACLE,
        driver_fresh=False,
        unproved={"N"},
    )
    assert (verdict.ok, verdict.to_assert, verdict.register) == (True, ("N",), ("M",))


def test_judge_red_judges_one_the_seal_was_sealed_without_as_any_pending_once_it_fails() -> None:
    red = _case("failure")
    bad = _case("failure", "error")
    verdict = judge_red(
        {"N": red, "B": bad}, {"N": "new", "B": "new"}, ORACLE, driver_fresh=False, unproved="NB"
    )
    assert (verdict.pending, verdict.to_assert) == (("N",), ())
    assert verdict.problems == (
        "El test t_failure del escenario B no falla por un rojo válido: falla con error",
    )


def test_judge_red_ignores_what_a_seal_names_for_a_fresh_driver() -> None:
    verdict = judge_red(
        {"N": _case("passed")}, {"N": "new"}, ORACLE, driver_fresh=True, unproved={"N"}
    )
    assert (verdict.unproven, verdict.to_assert) == (("N",), ())


@pytest.mark.parametrize("status", ["passed", "failure", "error", "skipped"])
@pytest.mark.parametrize("cls", ["green", "new", "reopened"])
def test_judge_red_never_registers_with_a_fresh_driver(status: Status, cls: ScenarioClass) -> None:
    """Only a sealed driver has proved its tests: nothing is green without the agent before."""
    verdict = judge_red({"S": _case(status)}, {"S": cls}, ORACLE, driver_fresh=True)
    assert verdict.register == ()


def test_judge_red_rejects_a_skipped_pending_test() -> None:
    verdict = judge_red({"N": _case("skipped")}, {"N": "new"}, ORACLE, driver_fresh=True)
    assert verdict.problems == (
        "El test t_skipped del escenario N debía fallar, pero su estado es skipped",
    )


@pytest.mark.parametrize("cls", ["new", "reopened"])
def test_judge_red_rejects_a_pending_that_fails_with_an_error(cls: ScenarioClass) -> None:
    bad = _case("failure", "error")
    verdict = judge_red({"N": bad}, {"N": cls}, ORACLE, driver_fresh=True)
    assert verdict.problems == (
        "El test t_failure del escenario N no falla por un rojo válido: falla con error",
    )
    assert verdict.cases == (bad,)
    assert verdict.pending == ()


def test_stub_lines_are_the_ones_impostor_source_replaces() -> None:
    pattern = r"^(\s*)raise NotImplementedError\b.*$"
    text = "def f():\n    raise NotImplementedError\n    # raise NotImplementedError\r\nx\n"
    assert stub_lines(text, pattern) == [2]
    assert stub_lines("", pattern) == []


def test_impostor_source_replaces_whole_matching_lines_only() -> None:
    pattern = r"^(\s*)raise NotImplementedError\b.*$"
    text = (
        "def f():\n    raise NotImplementedError\n"
        "def g():\n\traise NotImplementedError('x')\r\n"
        "    # raise NotImplementedError\n"
        "    raise NotImplementedErrorX\n"
        "raise NotImplementedError"
    )

    result, count = impostor_source(text, pattern, r"\1return None")

    assert count == 3
    assert result == (
        "def f():\n    return None\n"
        "def g():\n\treturn None\r\n"
        "    # raise NotImplementedError\n"
        "    raise NotImplementedErrorX\n"
        "return None"
    )


def test_impostor_source_without_matches_leaves_the_text() -> None:
    assert impostor_source("x = 1\n", r"^raise\b.*$", "return None") == ("x = 1\n", 0)


def test_impostor_problem_needs_a_run_that_maps_and_lost_every_stub() -> None:
    stub = TestCaseResult(
        name="t1", status="failure", properties={"lictor.failure": "not_implemented"}
    )
    fine = TestCaseResult(name="t2", status="failure", properties={"lictor.failure": "assertion"})

    assert impostor_problem("caída", None, [fine]) == "caída"
    assert impostor_problem(None, "sin mapeo", [fine]) == "sin mapeo"
    problem = impostor_problem(None, None, [fine, stub])
    assert problem is not None
    assert problem.startswith("t1 siguen lanzando NotImplementedError")
    assert "una sola línea" in problem
    assert impostor_problem(None, None, [fine, TestCaseResult(name="t3")]) is None


def test_collateral_greens_are_other_pendings_that_pass() -> None:
    results = {"A": "passed", "B": "passed", "C": "failure", "D": "passed"}
    assert collateral_greens(results, ["A", "B", "C", "E"], "A") == ["B"]


def test_collateral_candidates_are_the_pending_and_the_quarantined_in_the_spec_order() -> None:
    """S70: a quarantine is looked at again in every verification that passes."""
    status = {"D": "quarantined", "B": "green", "A": "pending", "E": "reopened"}
    assert collateral_candidates(["A", "B", "C", "D", "E"], status) == ["A", "C", "D"]


def test_released_from_quarantine_are_the_collaterals_that_were_quarantined() -> None:
    status = {"A": "quarantined", "B": "pending", "C": "quarantined"}
    reasons = {"A": "intentos agotados"}
    released = released_from_quarantine(["A", "B", "C"], status, reasons)
    assert released == {"A": "intentos agotados", "C": "cuarentena"}


def test_released_from_quarantine_is_nothing_without_a_quarantined_collateral() -> None:
    assert released_from_quarantine(["B"], {"A": "quarantined"}, {"A": "spec_conflict"}) == {}


def test_run_outcome_exits_0_once_every_quarantine_was_released() -> None:
    """S70: the state keeps the reason of a scenario a later green's tree made pass."""
    code, reason = run_outcome(
        {"A": "green", "B": "green"}, {"A": "intentos agotados", "B": "spec_conflict"}
    )
    assert code == ExitCode.OK
    assert reason == (
        "Ejecución completada: 2 escenarios en verde. A, B salieron de cuarentena: pasan con el "
        "código de un verde o un refactor posterior. El conflicto declarado en B quedó refutado "
        "por ese código. Detalle en .lictor/report.md"
    )


def test_run_outcome_still_quarantines_what_stayed_and_names_what_left() -> None:
    code, reason = run_outcome(
        {"A": "green", "B": "quarantined"}, {"A": "spec_conflict", "B": "intentos agotados"}
    )
    assert code == ExitCode.QUARANTINED
    assert reason == (
        "Escenarios en cuarentena: B. A salió de cuarentena: pasa con el código de un verde o un "
        "refactor posterior. El conflicto declarado en A quedó refutado por ese código. Detalle "
        "en .lictor/report.md"
    )


def test_run_outcome_a_conflict_that_stays_still_exits_11() -> None:
    code, reason = run_outcome(
        {"A": "quarantined", "B": "green"}, {"A": "spec_conflict", "B": "intentos agotados"}
    )
    assert code == ExitCode.SPEC_CONFLICT
    assert reason.startswith("Conflicto de especificación en A. B salió de cuarentena")


def test_released_note_counts_several_refuted_conflicts() -> None:
    reasons = {"A": "spec_conflict", "B": "spec_conflict", "C": "intentos agotados"}
    assert released_note(["A", "B", "C"], reasons) == (
        "A, B, C salieron de cuarentena: pasan con el código de un verde o un refactor posterior. "
        "Los conflictos declarados en A, B quedaron refutados por ese código."
    )


def test_released_note_of_one_scenario_is_in_the_singular() -> None:
    """E1 of the code review: «Salieron de cuarentena…: RED-001.»"""
    assert released_note(["C"], {"C": "intentos agotados"}) == (
        "C salió de cuarentena: pasa con el código de un verde o un refactor posterior."
    )


def test_standing_reasons_are_those_still_in_quarantine() -> None:
    status = {"A": "green", "B": "quarantined", "D": "pending"}
    reasons = {"A": "spec_conflict", "B": "intentos agotados", "C": "spec_conflict"}

    assert standing_reasons(status, reasons) == {"B": "intentos agotados", "C": "spec_conflict"}


@pytest.mark.parametrize(
    ("failures", "expected"),
    [
        ([("error", "tests/acceptance/test_iva.py")] * 3, True),
        ([("error", "tests/acceptance/x.py"), ("error", "src/iva.py")], False),
        ([("error", "tests/acceptance/x.py"), ("assertion", "tests/acceptance/x.py")], False),
        ([("error", "tests/acceptance/x.py"), None], False),
        ([("error", "")], False),
        ([], False),
    ],
)
def test_suspicious_driver_needs_every_attempt_to_fail_inside_it(
    failures: list[tuple[str, str] | None], expected: bool
) -> None:
    assert suspicious_driver(failures, ["tests/acceptance/"]) is expected


def test_run_outcome_names_a_suspicious_driver_without_claiming_it() -> None:
    code, reason = run_outcome(
        {"IVA-001": "quarantined", "IVA-002": "quarantined"},
        {"IVA-001": SUSPICIOUS_DRIVER, "IVA-002": "intentos agotados"},
    )

    assert code == ExitCode.QUARANTINED
    assert "Escenarios en cuarentena: IVA-001, IVA-002." in reason
    assert "Posible driver defectuoso en IVA-001:" in reason
    assert "IVA-002:" not in reason


def test_run_outcome_without_suspicion_says_nothing_of_the_driver() -> None:
    _, reason = run_outcome({"IVA-001": "quarantined"}, {"IVA-001": "intentos agotados"})
    assert "driver" not in reason


def test_a_then_that_never_moved_tells_the_person_to_look_at_the_driver() -> None:
    """S69: only the person reads it, with the remedy of a driver the agent blames."""
    text = same_as_red_text(["IVA-001"])

    assert text.startswith(
        "El Entonces de IVA-001 falló siempre igual que en el rojo, antes de tocar el código: "
        "puede que lea algo que ningún paso escribe (o que el código no llegue a lo que lee). "
        "Revisa el driver antes de reintentar.\n"
    )
    assert text.endswith(DRIVER_DECLARED_REMEDY)
    assert same_as_red_text(["IVA-001", "IVA-002"]).startswith(
        "Los Entonces de IVA-001, IVA-002 fallaron siempre igual que en el rojo, antes de tocar el "
        "código: puede que lean algo que ningún paso escribe (o que el código no llegue a lo que "
        "leen). "
    )


def test_run_outcome_names_the_standing_quarantines_whose_then_never_moved() -> None:
    code, reason = run_outcome(
        {"IVA-001": "quarantined", "IVA-002": "green", "IVA-003": "quarantined"},
        {"IVA-001": "intentos agotados", "IVA-002": "intentos agotados", "IVA-003": "x"},
        same_as_red=["IVA-002", "IVA-001"],
    )

    assert code == ExitCode.QUARANTINED
    # IVA-002 left its quarantine: only what still stands is told, on one line.
    assert " El Entonces de IVA-001 falló siempre igual que en el rojo" in reason
    assert "IVA-002 falló" not in reason
    assert f"reintentar. {DRIVER_DECLARED_REMEDY}" in reason
    assert "\n" not in reason
    _, without = run_outcome({"IVA-001": "quarantined"}, {"IVA-001": "intentos agotados"})
    assert "rojo" not in without


def _baseline(
    *,
    pending_node: str | None = "red_check",
    head_parent: str = "ancla",
    head_tree: str = "arbol",
    trailers: dict[str, tuple[str, ...]] | None = None,
    names: CheckpointNames | None = None,
) -> bool:
    found = trailers or {}
    return baseline_head_accepted(
        pending_node=pending_node,
        head=HeadCommit(
            head_parent,
            head_tree,
            scenarios=found.get("Scenario", ()),
            proof=found.get("Lictor-Proof", ()),
            asserted_by=found.get("Lictor-Asserted-By", ()),
        ),
        anchored_head="ancla",
        anchored_tree="arbol",
        names=names,
    )


def test_baseline_head_is_accepted_on_top_of_the_anchor_during_red_check() -> None:
    assert _baseline() is True


def test_baseline_head_is_refused_otherwise() -> None:
    assert _baseline(pending_node="implement") is False
    assert _baseline(pending_node=None) is False
    assert _baseline(head_parent="otro") is False
    assert _baseline(head_tree="x") is False


_PROVED = {"Scenario": ("B",), "Lictor-Proof": ("interfaz",)}
_ASSERTED = {"Scenario": ("B",), "Lictor-Asserted-By": ("Ana <ana@x>",)}


def test_the_proved_commit_at_the_end_is_accepted_only_of_what_was_left_to_assert() -> None:
    """F1 of the third review: a kill after the probe's commit, before its checkpoint."""
    left = CheckpointNames(to_assert=("B", "C"))
    assert _baseline(pending_node="assert_scenarios", trailers=_PROVED, names=left) is True
    assert _baseline(pending_node="assert_scenarios", trailers=_PROVED) is False
    unproved = {"Scenario": ("B",)}
    assert _baseline(pending_node="assert_scenarios", trailers=unproved, names=left) is False
    other = {**_PROVED, "Scenario": ("B", "D")}
    assert _baseline(pending_node="assert_scenarios", trailers=other, names=left) is False
    assert _baseline(pending_node="assert_scenarios", names=left) is False
    assert (
        _baseline(pending_node="assert_scenarios", trailers=_PROVED, names=left, head_tree="x")
        is False
    )


def test_the_asserted_commit_is_accepted_only_of_what_the_person_asserted() -> None:
    asserted = CheckpointNames(asserted=("B",))
    assert _baseline(pending_node="commit_assertions", trailers=_ASSERTED, names=asserted) is True
    assert _baseline(pending_node="commit_assertions", trailers=_PROVED, names=asserted) is False
    assert _baseline(pending_node="commit_assertions", trailers=_ASSERTED) is False
    assert _baseline(pending_node="assert_scenarios", trailers=_ASSERTED, names=asserted) is False


def test_judge_red_lists_each_offender_once_in_the_order_of_the_scenarios() -> None:
    mapped = {"A": _case("failure"), "B": _case("passed"), "C": _case("skipped")}
    classes: dict[str, ScenarioClass] = {"C": "new", "A": "green", "B": "green"}

    verdict = judge_red(mapped, classes, RedOracle(), driver_fresh=True)

    assert [problem.split()[2] for problem in verdict.problems] == ["t_skipped", "A"]
    assert verdict.cases == (mapped["A"],)


def test_map_by_scenario_says_exactly_what_is_missing() -> None:
    with pytest.raises(DriverError) as unlinked:
        map_test_cases_to_scenarios([_linked("test_iva_001")], IDS, link="scenario", files=FILES)
    assert str(unlinked.value) == (
        "Ningún test ejecuta el escenario 'IVA-002': cada escenario necesita un test enlazado con "
        "su escenario del Gherkin\n"
        "El test test_iva_001 lleva el ID de IVA-001 en el nombre, pero no ejecuta "
        "ningún escenario del Gherkin: enlázalo con su escenario"
    )
    with pytest.raises(DriverError) as missing:
        map_test_cases_to_scenarios([_linked("a", "IVA-001")], IDS, link="scenario", files=FILES)
    assert str(missing.value) == (
        "Ningún test ejecuta el escenario 'IVA-002': cada escenario necesita un test "
        "enlazado con su escenario del Gherkin"
    )
    with pytest.raises(DriverError) as outside:
        map_test_cases_to_scenarios(
            [_linked("a", "IVA-001", ""), _linked("b", "IVA-002")],
            IDS,
            link="scenario",
            files=FILES,
        )
    assert str(outside.value) == (
        "El test a ejecuta IVA-001 desde un fichero fuera del proyecto, "
        "no desde features/iva.feature"
    )


def test_map_by_scenario_tells_ids_apart_by_their_letters() -> None:
    """`test_abc_001` carries no ID of these scenarios, whatever its digits."""
    other = _linked("test_abc_001", "IVA-002")
    first = _linked("test_iva_001", "IVA-001")
    assert (
        map_test_cases_to_scenarios([first, other], IDS, link="scenario", files=FILES)["IVA-002"]
        is other
    )


# S59: a file of the person inside what the agent writes, as a migration only another database runs.
@pytest.mark.parametrize(
    ("path", "may"),
    [
        ("src/app/models.py", True),
        ("src/app/migrations/0003_triggers.py", False),
        ("src/app/migrations/0003_triggers.py/x", False),
        ("src/app/migrations/0004_otra.py", True),
        ("features/a.feature", False),
        ("tests/acceptance/test_a.py", False),
    ],
)
def test_the_agent_may_write_inside_writable_except_what_is_protected_there(
    path: str, may: bool
) -> None:
    writable = ("src/", "tests/unit/")
    protected = ("features/", "tests/acceptance/", "src/app/migrations/0003_triggers.py")

    assert agent_may_write(path, writable, protected) is may


def test_a_protected_path_inside_writable_is_carved_out_of_it() -> None:
    assert carved_out(("src/",), ("features/", "src/a.py", "src/")) == ("src/a.py",)


def test_under_keeps_every_character_of_the_root_but_its_slashes() -> None:
    oracle = RedOracle(("not_implemented",), writable=("srcX/",), driver=("tests/X",))
    assert red_failure_problem(_failed("not_implemented", "srcX/iva.py"), oracle) is None
    assert red_failure_problem(_failed("not_implemented", "src/iva.py"), oracle) is not None
    assert control_path_status("unitX/", in_tree=False, deleted=["unitX/a.py"]) == "removed"
    assert control_path_status("Xunit", in_tree=False, deleted=["Xunit/a.py"]) == "removed"


def test_invalid_red_names_every_writable_root() -> None:
    oracle = RedOracle(("not_implemented",), writable=("src/", "lib/"), driver=("tests/",))
    assert red_failure_problem(_failed("not_implemented", "tests/x.py"), oracle) == (
        "lanza NotImplementedError desde tests/x.py, no desde la interfaz en src/, lib/"
    )


def test_impostor_source_drops_the_trailing_spaces_of_the_line_it_replaces() -> None:
    result, count = impostor_source(
        "    raise NotImplementedError  \n", r"^(\s*)raise\b.*$", r"\1x"
    )
    assert (result, count) == ("    x\n", 1)


def test_impostor_problem_says_exactly_how_to_write_a_stub() -> None:
    def stub(name: str) -> TestCaseResult:
        return TestCaseResult(
            name=name, status="failure", properties={"lictor.failure": "not_implemented"}
        )

    assert impostor_problem(None, None, [stub("t1"), stub("t2")]) == (
        "t1, t2 siguen lanzando NotImplementedError: escribe cada "
        "`raise NotImplementedError` en una sola línea"
    )


def test_run_outcome_suspicion_message_is_exact() -> None:
    _, reason = run_outcome(
        {"A-1": "quarantined", "A-2": "quarantined"},
        {"A-1": SUSPICIOUS_DRIVER, "A-2": SUSPICIOUS_DRIVER},
    )
    assert reason == (
        "Escenarios en cuarentena: A-1, A-2. Posible driver defectuoso en A-1, A-2: sus tests "
        "fallaron por un error del propio driver en cada intento. Detalle en .lictor/report.md"
    )


@pytest.mark.parametrize(
    ("status", "failures", "flags", "expected"),
    [
        ("ok", 0, {}, "ok"),
        ("max_turns", 0, {}, "error"),
        ("timeout", 0, {}, "error"),
        ("error", 1, {}, "error"),
        ("error", AGENT_FAILURE_LIMIT, {}, "unavailable"),
        ("auth", 0, {}, "unavailable"),
        ("rate_limited", 0, {}, "rate_limited"),
        ("ok", 0, {"spec_conflict": True}, "spec_conflict"),
        ("ok", 0, {"unreadable": True}, "rejected"),
        ("error", 1, {"unreadable": True}, "rejected"),
        ("ok", 0, {"tampered": True}, "rejected"),
        ("rate_limited", 0, {"tampered": True}, "rejected"),
        ("auth", 0, {"tampered": True}, "rejected"),
        ("ok", 0, {"spec_conflict": True, "tampered": True}, "rejected"),
        ("rate_limited", 0, {"unreadable": True}, "rate_limited"),
        ("auth", 0, {"unreadable": True}, "unavailable"),
        ("rate_limited", 0, {"spec_conflict": True}, "rate_limited"),
        ("auth", 0, {"spec_conflict": True}, "unavailable"),
        ("ok", 0, {"spec_conflict": True, "unreadable": True}, "spec_conflict"),
        ("ok", 0, {"harness_blocked": True}, "unavailable"),
        ("max_turns", 0, {"harness_blocked": True}, "unavailable"),
        ("rate_limited", 0, {"harness_blocked": True}, "unavailable"),
        ("ok", 0, {"harness_blocked": True, "spec_conflict": True}, "unavailable"),
        ("ok", 0, {"harness_blocked": True, "unreadable": True}, "unavailable"),
        ("ok", 0, {"harness_blocked": True, "tampered": True}, "rejected"),
        ("ok", 0, {"harness_blocked": False}, "ok"),
        ("rate_limited", 0, {"harness_blocked": False}, "rate_limited"),
    ],
)
def test_classify_agent_puts_tampering_first_then_the_backend(
    status: AgentStatus, failures: int, flags: dict[str, bool], expected: AgentSignal
) -> None:
    assert classify_agent(status, failures, **flags) == expected


@pytest.mark.parametrize(
    ("signal", "failures", "expected"),
    [
        ("rate_limited", 0, True),
        ("unavailable", 0, True),
        ("error", 1, True),
        ("error", 0, False),
        ("ok", 0, False),
        ("ok", 1, False),
        ("rejected", 1, False),
        ("spec_conflict", 0, False),
    ],
)
def test_keeps_attempt_only_when_the_backend_failed(
    signal: AgentSignal, failures: int, expected: bool
) -> None:
    assert keeps_attempt(signal, failures) is expected


def _assistant(model: str | None) -> dict[str, Any]:
    message: dict[str, Any] = {"content": []}
    if model is not None:
        message["model"] = model
    return {"type": "assistant", "message": message}


@pytest.mark.parametrize(
    ("events", "expected"),
    [
        ([], False),
        ([{"type": "system", "subtype": "init", "model": "claude"}], False),
        ([{"type": "rate_limit_event", "rate_limit_info": {"status": "allowed"}}], False),
        ([{"type": "system", "subtype": "init"}, _assistant(SYNTHETIC_MODEL)], False),
        ([{"type": "assistant", "message": "texto"}], True),
        ([_assistant("claude-haiku-5-5")], True),
        ([_assistant(None)], True),
        ([_assistant(SYNTHETIC_MODEL), _assistant("claude-haiku-5-5")], True),
        ([{"type": "user", "message": {"model": "claude"}}], False),
        ([{"type": "system", "subtype": "init"}, _assistant("claude-haiku-5-5")], True),
    ],
)
def test_model_responded_ignores_what_the_backend_wrote_itself(
    events: list[dict[str, Any]], expected: bool
) -> None:
    assert model_responded(events) is expected


def test_synthetic_model_is_the_backend_s_marker() -> None:
    assert SYNTHETIC_MODEL == "<synthetic>"


@pytest.mark.parametrize(
    ("path", "roots", "expected"),
    [
        ("src/a.py", ["src/"], True),
        ("src", ["src/"], True),
        ("src/x/y.py", ["/src"], True),
        ("srcx/a.py", ["src/"], False),
        ("tests/a.py", ["src/", "tests/unit/"], False),
        ("tests/unit/a.py", ["src/", "tests/unit/"], True),
        ("a.py", [""], True),
        ("a.py", [], False),
        ("lib/src/a.py", ["src"], False),
        ("a.py", ["X"], False),
        ("X/a.py", ["X"], True),
    ],
)
def test_path_within(path: str, roots: list[str], expected: bool) -> None:
    assert path_within(path, roots) is expected


def test_mutation_score_counts_timeouts_and_untested_as_not_killed() -> None:
    counts = {
        "killed": 80,
        "survived": 5,
        "timeout": 4,
        "no_tests": 3,
        "suspicious": 2,
        "segfault": 1,
        "skipped": 5,
        "total": 100,
    }

    assert mutation_score(counts) == MutationScore(**counts, percent=100 * 80 / 95)


def test_mutation_score_reads_missing_counts_as_zero() -> None:
    assert mutation_score({"killed": 3, "total": 4}) == MutationScore(
        killed=3, total=4, percent=75.0
    )


@pytest.mark.parametrize("counts", [{}, {"total": 2, "skipped": 2}, {"total": 1, "skipped": 3}])
def test_mutation_score_without_tried_mutants_is_zero(counts: dict[str, int]) -> None:
    assert mutation_score(counts).percent == 0.0


def test_describe_score_names_what_was_not_killed() -> None:
    score = mutation_score({"killed": 923, "survived": 57, "total": 980})

    assert describe_score(score) == "94,1 % (923 de 980 muertos; 57 vivos, 0 por tiempo)"


def test_describe_score_adds_the_other_outcomes_only_when_there_are_some() -> None:
    counts = {
        "killed": 80,
        "survived": 5,
        "timeout": 4,
        "no_tests": 3,
        "suspicious": 2,
        "segfault": 1,
        "skipped": 5,
        "total": 100,
    }

    assert describe_score(mutation_score(counts)) == (
        "84,2 % (80 de 95 muertos; 5 vivos, 4 por tiempo, 3 sin tests, 2 sospechosos, "
        "1 con segfault, 5 omitidos)"
    )


def test_mutation_score_of_a_single_tried_mutant() -> None:
    assert mutation_score({"killed": 1, "total": 1}).percent == 100.0


def test_the_smallest_error_budget_keeps_the_reason_and_the_first_case() -> None:
    cases = [
        TestCaseResult(
            name=f"test_iva_00{n}",
            status="failure",
            message="AssertionError: " + "x" * 280,
            details="\n".join(f"linea {i} de la traza" for i in range(40)),
        )
        for n in range(1, 4)
    ]

    text = condense_error("L2-unit", "Fallaron 3 casos de test", cases, max_chars=500)

    assert len(text) <= 500
    assert "Falló L2-unit" in text
    assert "Fallaron 3 casos de test" in text
    assert "test_iva_001" in text
    assert "AssertionError: xxxxxxxx" in text


def test_no_problem_exits_zero() -> None:
    assert precondition_exit_code([]) == 0


@pytest.mark.parametrize(
    ("kinds", "expected"),
    [
        (["environment"], 40),
        (["environment", "environment"], 40),
        (["config"], 10),
        (["repository"], 10),
        (["environment", "config"], 10),
        (["environment", "repository", "environment"], 10),
    ],
)
def test_the_project_decides_before_the_machine(
    kinds: list[Literal["config", "repository", "environment"]], expected: int
) -> None:
    problems = [PreconditionProblem(kind, "x") for kind in kinds]

    assert precondition_exit_code(problems) == expected


def test_a_command_whose_program_is_found_is_no_problem() -> None:
    assert (
        missing_executables(
            {"del control 'lint'": "uv run ruff check src"}, lambda word: word == "uv"
        )
        == []
    )


def test_a_command_whose_program_is_missing_names_it_and_the_command() -> None:
    problems = missing_executables(
        {"del control 'secrets'": "gitleaks detect --no-banner"}, lambda _word: False
    )

    assert problems == [
        PreconditionProblem(
            "environment",
            "No se encuentra 'gitleaks', con el que empieza el comando del control 'secrets' "
            "('gitleaks detect --no-banner'). Instálalo o corrige el comando en lictor.json.",
        )
    ]


def test_an_empty_command_is_a_configuration_problem() -> None:
    asked: list[str] = []

    problems = missing_executables(
        {"de la aceptación": "  "}, lambda word: asked.append(word) is None
    )

    assert problems == [PreconditionProblem("config", "El comando de la aceptación está vacío")]
    assert asked == []


def test_only_the_first_word_is_resolved() -> None:
    asked: list[str] = []

    missing_executables(
        {"a": "'./scripts/run tests.sh' --flag x", "b": "uv run pytest"},
        lambda word: asked.append(word) is None,
    )

    assert asked == ["./scripts/run tests.sh", "uv"]


def test_a_program_inside_the_environment_is_left_for_the_build() -> None:
    asked: list[str] = []

    problems = missing_executables(
        {"x": "{env_dir}/bin/python -c 1"}, lambda word: asked.append(word) is None
    )

    assert problems == []
    assert asked == []


def test_every_command_is_checked() -> None:
    problems = missing_executables({"a": "x", "b": "", "c": "y"}, lambda _word: False)

    assert [p.kind for p in problems] == ["environment", "config", "environment"]


RUNS = [f"2026110{d}-120000-abc{d}" for d in range(1, 6)]


def test_runs_past_the_most_recent_are_pruned_oldest_first() -> None:
    assert runs_to_prune(list(reversed(RUNS)), keep=2, protected=()) == RUNS[:3]


def test_keeping_as_many_runs_as_there_are_prunes_nothing() -> None:
    assert runs_to_prune(RUNS, keep=5, protected=()) == []
    assert runs_to_prune(RUNS, keep=4, protected=()) == RUNS[:1]


def test_keeping_none_prunes_all_but_the_protected() -> None:
    assert runs_to_prune(RUNS, keep=0, protected=[RUNS[0]]) == RUNS[1:]
    assert runs_to_prune(RUNS, keep=-1, protected=()) == RUNS


def test_a_protected_run_is_never_pruned_and_still_counts() -> None:
    assert runs_to_prune(RUNS, keep=1, protected=[RUNS[1]]) == [RUNS[0], RUNS[2], RUNS[3]]


def test_names_without_the_shape_of_a_run_are_left_alone() -> None:
    others = ["check", "20261101-120000-abc", "x20261101-120000-abc1", "20261101-120000-abc1x"]

    assert runs_to_prune([*others, *RUNS], keep=4, protected=()) == RUNS[:1]


@pytest.mark.parametrize(
    ("percent", "minimum", "expected"),
    [(95.0, 95.0, True), (94.99, 95.0, False), (96.3, 95.0, True), (0.0, None, True)],
)
def test_a_score_meets_its_minimum_when_it_reaches_it(
    percent: float, minimum: float | None, expected: bool
) -> None:
    assert score_meets(MutationScore(percent=percent), minimum) is expected


CLASSES: dict[str, ScenarioClass] = {"A-1": "new", "A-2": "reopened", "A-3": "green"}


def test_new_and_reopened_scenarios_can_be_registered() -> None:
    assert registration_problems(["A-1", "A-2", "A-1"], CLASSES) == []


def test_registering_nothing_is_refused() -> None:
    assert registration_problems([], CLASSES) == ["Indica al menos un escenario que registrar."]


def test_every_scenario_that_cant_be_registered_is_named_once() -> None:
    assert registration_problems(["A-3", "X-9", "A-1", "X-9"], CLASSES) == [
        "A-3 ya está en verde para su especificación actual.",
        "No existe el escenario X-9 en features/ de HEAD.",
    ]


SCORE_94 = mutation_score({"killed": 94, "survived": 6, "total": 100})


def test_a_score_below_the_minimum_fails_the_control_and_says_both() -> None:
    assert enforce_min_score(Passed(), SCORE_94, 95.5) == Failed(
        "La puntuación de mutación, 94,0 % (94 de 100 muertos; 6 vivos, 0 por tiempo), "
        "no llega al mínimo de 95,5 %"
    )


def test_a_minimum_leaves_alone_a_verdict_that_already_failed() -> None:
    failed = Failed("la pasada cayó")
    assert enforce_min_score(failed, SCORE_94, 99.0) == failed
    assert enforce_min_score(failed, None, 99.0) == failed


def test_without_a_minimum_a_pass_stays_a_pass() -> None:
    assert enforce_min_score(Passed(), SCORE_94, None) == Passed()


def test_a_score_at_the_minimum_passes() -> None:
    assert enforce_min_score(Passed(), SCORE_94, 94) == Passed()


def test_error_for_agent_hides_the_state_files_the_agent_never_sees() -> None:
    error = "Falló L0-estado\n\nEl estado fue modificado: .lictor/checkpoints.sqlite"

    assert error_for_agent("L0-estado", error) == (
        f"{STATE_CHANGED_OUTSIDE_COPY} Implementa el escenario de nuevo."
    )
    assert ".lictor" not in STATE_CHANGED_OUTSIDE_COPY
    # The driver's block says what to do its own way (N9 of 0.33.0's second review).
    assert error_for_agent("L0-estado", error, then="") == STATE_CHANGED_OUTSIDE_COPY


@pytest.mark.parametrize("failed_at", [None, "L0-rutas", "red_check", "L2 (unit)"])
def test_error_for_agent_keeps_any_other_failure(failed_at: str | None) -> None:
    assert error_for_agent(failed_at, "Falló algo") == "Falló algo"


@pytest.mark.parametrize(
    "path",
    ["CLAUDE.md", "src/claude.md", "src/.Claude/settings.json", "tests/unit/CONFTEST.py", "a.PTH"],
)
def test_forbidden_paths_ignore_case(path: str) -> None:
    patterns = ["CLAUDE.md", ".claude", "conftest.py", "*.pth"]

    assert forbidden_paths([path], patterns) == [path]


@pytest.mark.parametrize(
    "path",
    [
        "src/mcp.json",
        "src/x.mcp.json",
        "src/.mcp.json.bak",
        "src/CLAUDE.mdx",
        "src/NOTCLAUDE.md",
        "src/.claude.json",
        "src/.githubx/ci.yml",
        "src/github/ci.yml",
        "src/vscode.py",
    ],
)
def test_forbidden_paths_match_whole_components_only(path: str) -> None:
    patterns = [".mcp.json", "CLAUDE.md", ".claude", ".github", ".vscode"]

    assert forbidden_paths([path], patterns) == []


@pytest.mark.parametrize(
    ("rejected", "expected"),
    [
        ([], []),
        ([["pyproject.toml"]], []),
        ([None, ["pyproject.toml"]], []),
        ([["pyproject.toml"], None], []),
        ([["pyproject.toml"], []], []),
        ([["src/conftest.py"], ["README.md"]], []),
        ([["pyproject.toml"], ["pyproject.toml"]], ["pyproject.toml"]),
        ([["b", "a", "c"], ["c", "a"]], ["a", "c"]),
        ([["x"], ["README.md"], ["x", "README.md"]], ["README.md"]),
        ([None, ["uv.lock"], ["uv.lock"]], ["uv.lock"]),
    ],
)
def test_paths_only_a_person_can_change(
    rejected: list[list[str] | None], expected: list[str]
) -> None:
    assert paths_only_a_person_can_change(rejected) == expected


def test_the_streak_is_two_attempts() -> None:
    assert PERSON_ONLY_STREAK == 2


def test_person_only_reason_names_the_scenario_and_the_paths() -> None:
    assert person_only_reason("ROM-007", [".github/workflows/x.yml", "uv.lock"]) == (
        "ROM-007 necesita cambiar .github/workflows/x.yml, uv.lock, que solo puede tocar una "
        "persona. Haz tú el cambio, confírmalo y vuelve a lanzar `lictor run`; si el escenario no "
        "debería necesitarlo, revisa el escenario."
    )


def test_routes_rejected_lists_the_paths_and_says_what_to_do() -> None:
    assert routes_rejected(["pyproject.toml", "uv.lock"]) == (
        "Archivos modificados fuera de las rutas permitidas: pyproject.toml, uv.lock. Esos "
        "cambios se han descartado: solo una persona puede hacerlos. Si el escenario no se puede "
        "cumplir sin ellos, repite exactamente el mismo cambio y Lictor parará para pedírselo a "
        "una persona; si no hacen falta, no los toques."
    )


def test_routes_rejected_on_a_generated_file_says_only_new_ones_are_added() -> None:
    message = routes_rejected(["gen/a.py", "gen/b.py"], generated=["gen/a.py", "gen/b.py"])

    assert message.startswith(
        "Archivos modificados fuera de las rutas permitidas: gen/a.py, gen/b.py. gen/a.py, "
        "gen/b.py los escribió un generador y ya existían: en esas rutas solo se añaden "
        "ficheros nuevos. Esos cambios"
    )


_ROOTS = (".claude", "CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", ".mcp.json")


def test_routes_rejected_on_the_harness_says_only_a_person_configures_the_agent() -> None:
    message = routes_rejected([".claude/settings.json", "uv.lock"], harness=HarnessRoutes(_ROOTS))

    assert message == (
        "Archivos modificados fuera de las rutas permitidas: .claude/settings.json, uv.lock. "
        "Las instrucciones y la configuración del agente las cambia solo una persona "
        "(.claude/settings.json). Si lo deja una herramienta de tu arnés y no el agente, "
        "ignóralo en el `.gitignore` del proyecto. Esos cambios se han descartado: solo una "
        "persona puede hacerlos. Si el escenario no se puede cumplir sin ellos, repite "
        "exactamente el mismo cambio y Lictor parará para pedírselo a una persona; si no hacen "
        "falta, no los toques."
    )


@pytest.mark.parametrize(
    ("paths", "named"),
    [
        (["src/iva/claude.md"], "src/iva/claude.md"),  # what macOS opens as CLAUDE.md
        (["src/.Claude/agents/x.md", "src/a.py"], "src/.Claude/agents/x.md"),
        (["tests/acceptance/AGENTS.md"], "tests/acceptance/AGENTS.md"),
        ([".mcp.json", "docs/CLAUDE.local.md"], ".mcp.json, docs/CLAUDE.local.md"),
    ],
)
def test_routes_rejected_names_each_path_of_the_harness(paths: list[str], named: str) -> None:
    assert f"solo una persona ({named})." in routes_rejected(paths, harness=HarnessRoutes(_ROOTS))


@pytest.mark.parametrize("path", ["src/claude.py", "docs/MCP.json", "src/CLAUDE.mdx"])
def test_routes_rejected_outside_the_harness_says_nothing_of_it(path: str) -> None:
    assert "configuración del agente" not in routes_rejected([path], harness=HarnessRoutes(_ROOTS))


def test_routes_rejected_names_a_path_the_harness_names() -> None:
    """An imported file or a hook's script is the harness's too, exactly: not its folder."""
    harness = HarnessRoutes(_ROOTS, ("docs/reglas.md", "scripts/revisa.sh"))

    message = routes_rejected(
        ["docs/reglas.md", "docs/otra.md", "scripts/revisa.sh"], (), (), harness
    )

    assert "solo una persona (docs/reglas.md, scripts/revisa.sh)." in message
    assert "configuración del agente" not in routes_rejected(["docs/otra.md"], harness=harness)


def test_harness_routes_name_a_named_folder_whole() -> None:
    harness = HarnessRoutes((), ("plugins/mio",))

    assert harness.configures(["plugins/mio/x.md", "plugins/otro.md", "plugins/mio"]) == [
        "plugins/mio/x.md",
        "plugins/mio",
    ]


def test_person_only_reason_on_the_harness_gives_the_remedy() -> None:
    """C7: what a tool of the harness leaves stops the run too; the `.gitignore` is the remedy."""
    reason = person_only_reason(
        "ROM-007", [".claude/agent-memory/x.md", "uv.lock"], HarnessRoutes(_ROOTS)
    )

    assert reason == (
        "ROM-007 necesita cambiar .claude/agent-memory/x.md, uv.lock, que solo puede tocar una "
        "persona. Haz tú el cambio, confírmalo y vuelve a lanzar `lictor run`; si el escenario no "
        "debería necesitarlo, revisa el escenario. Las instrucciones y la configuración del "
        "agente las cambia solo una persona (.claude/agent-memory/x.md). Si lo deja una "
        "herramienta de tu arnés y no el agente, ignóralo en el `.gitignore` del proyecto."
    )
    assert "gitignore" not in person_only_reason("ROM-007", ["uv.lock"], HarnessRoutes(_ROOTS))


def test_person_stop_reason_tells_the_harness_apart() -> None:
    harness = HarnessRoutes((), ("docs/reglas.md",))

    reason = person_stop_reason("B-002", ["docs/reglas.md"], [], None, RejectedAttempt(harness))

    assert reason == person_only_reason("B-002", ["docs/reglas.md"], harness)
    assert reason is not None
    assert "gitignore" in reason


@pytest.mark.parametrize(
    ("paths", "found"),
    [
        (["lictor.json"], ["lictor.json"]),
        (["src/a.py", "./lictor.json"], ["./lictor.json"]),
        # A folder in its place deletes it.
        (["lictor.json/x"], ["lictor.json/x"]),
        (["examples/iva/lictor.json", "src/lictor.json", "lictor.json.bak", "lictor.jso"], []),
        # Exact on purpose, unlike `config_exempt_message`: where the filesystem ignores case the
        # tree still names it `lictor.json`, as HEAD's index does; elsewhere it is another file.
        (["Lictor.json"], []),
        ([], []),
    ],
)
def test_the_configuration_is_the_one_at_the_root(paths: list[str], found: list[str]) -> None:
    assert config_changed(paths) == found


def test_what_configures_the_agent_and_lictor_is_always_a_persons() -> None:
    harness = HarnessRoutes(_ROOTS, ("docs/reglas.md",))
    paths = ["src/a.py", "lictor.json", "src/CLAUDE.md", "docs/reglas.md", "x/lictor.json"]

    assert always_a_persons(paths, harness) == {"lictor.json", "src/CLAUDE.md", "docs/reglas.md"}


def test_routes_rejected_on_the_configuration_never_invites_to_repeat_the_change() -> None:
    """0.39.0, P2-1: what an agent wants of it is a lower threshold; the way out is the conflict."""
    message = routes_rejected(["lictor.json"], ["tests/acceptance"], (), HarnessRoutes(_ROOTS))

    assert message == (
        "Archivos modificados fuera de las rutas permitidas: lictor.json. `lictor.json` dice qué "
        "verifica Lictor y solo lo cambia una persona: no lo toques. Si un control, un umbral o "
        "una ruta te impide cumplir el escenario, declara el conflicto como se indica al final, "
        "con qué lo impide."
    )
    # A path of the driver that holds it doesn't make it the oracle's.
    assert routes_rejected(["lictor.json"], [""]) == message


def test_routes_rejected_on_the_configuration_and_another_path_says_both() -> None:
    message = routes_rejected(["lictor.json", "uv.lock"])

    assert message.endswith(f"{ROUTES_GUIDANCE} {CONFIG_GUIDANCE}")


@pytest.mark.parametrize("driver", [["tests/acceptance"], [""]])
def test_insisting_on_the_configuration_is_a_persons_even_under_the_driver(
    driver: list[str],
) -> None:
    rejected: list[list[str] | None] = [["lictor.json", "features/a"]] * 2

    assert paths_only_a_person_can_change(rejected, driver) == ["lictor.json"]


_CONFIG_REASON = (
    "ROM-007 insistió en cambiar `lictor.json`, que decide qué verifica Lictor. Mira qué cambiaba "
    "el intento (`git diff HEAD t1 -- lictor.json`) antes de hacer nada: si rebaja un control o "
    "un umbral, lo que hay que revisar es el escenario o el código, no la configuración."
)


def test_person_only_reason_on_the_configuration_never_asks_for_the_change() -> None:
    assert person_only_reason("ROM-007", ["lictor.json"], tree="t1") == _CONFIG_REASON
    without_tree = person_only_reason("ROM-007", ["lictor.json"])
    assert "Mira qué cambiaba el intento antes de hacer nada" in without_tree


def test_person_only_reason_tells_the_configuration_apart_from_another_path() -> None:
    reason = person_stop_reason(
        "ROM-007", ["lictor.json", "uv.lock"], [], None, RejectedAttempt(tree="t1")
    )

    assert reason == f"{person_only_reason('ROM-007', ['uv.lock'])} {_CONFIG_REASON}"


@pytest.mark.parametrize("named", ["lictor.json", "./lictor.json", "/lictor.json", "lictor.json/"])
def test_a_configuration_that_names_itself_among_the_agents_paths_is_refused(named: str) -> None:
    assert config_paths_message("writable", ["src/", named]) == (
        "paths.writable nombra 'lictor.json': ese fichero solo lo cambia una persona, en "
        "cualquier perfil. Quítalo."
    )
    assert config_paths_message("driver", ["", "examples/lictor.json"]) is None


@pytest.mark.parametrize("exempt", ["lictor.json", "Lictor.json", "*.json"])
def test_a_driver_exemption_over_the_configuration_is_refused(exempt: str) -> None:
    assert config_exempt_message(["conftest.py", exempt]) == (
        f"El perfil exime al driver de {exempt} en `driver_exempt_paths`, que incluye "
        "`lictor.json`: ese fichero solo lo cambia una persona, en cualquier perfil. Quítalo de "
        "`driver_exempt_paths`."
    )
    assert config_exempt_message(["conftest.py"]) is None


def test_insisting_on_a_harness_root_is_a_persons_change() -> None:
    rejected: list[list[str] | None] = [[".claude/settings.json"], [".claude/settings.json"]]

    assert paths_only_a_person_can_change(rejected, ["tests/acceptance"]) == [
        ".claude/settings.json"
    ]


@pytest.mark.parametrize(
    "exempt", [["CLAUDE.md"], ["conftest.py", "claude.md"], ["*.md"], [".claude"], ["*"]]
)
def test_a_driver_exemption_over_a_harness_root_is_refused(exempt: list[str]) -> None:
    message = harness_exempt_message(exempt, _ROOTS)

    assert message is not None
    assert "`driver_exempt_paths`" in message
    assert "solo una persona" in message


def test_the_refusal_names_only_the_exemptions_over_a_root() -> None:
    message = harness_exempt_message(["AGENTS.md", "conftest.py", ".mcp.json"], _ROOTS)

    assert message == (
        "El perfil exime al driver de AGENTS.md, .mcp.json en `driver_exempt_paths`, que es una "
        "ruta del arnés del agente: las instrucciones y la configuración del agente las cambia "
        "solo una persona, también en los tests del driver. Quítalo de `driver_exempt_paths`."
    )


@pytest.mark.parametrize(
    ("exempt", "roots"),
    [
        (["conftest.py"], _ROOTS),
        ([], _ROOTS),
        (["CLAUDE.md"], ()),
        (["claude.py", "mcp.json"], _ROOTS),
        # A root that is a pattern: what an exemption names may match it from either side.
        (["conftest.py"], ("*.md",)),
    ],
)
def test_a_driver_exemption_outside_the_harness_loads(
    exempt: list[str], roots: tuple[str, ...]
) -> None:
    assert harness_exempt_message(exempt, roots) is None


def test_a_root_given_as_a_pattern_refuses_what_it_matches() -> None:
    assert harness_exempt_message(["NOTES.md"], ("*.md",)) is not None


@pytest.mark.parametrize(
    "path",
    ["features/iva.feature", "tests/acceptance/test_iva.py", "tests/acceptance/conftest.py"],
)
def test_insisting_on_the_oracle_is_never_a_persons_change(path: str) -> None:
    rejected: list[list[str] | None] = [[path, "uv.lock"], [path, "uv.lock"]]

    assert paths_only_a_person_can_change(rejected, ["tests/acceptance"]) == ["uv.lock"]
    assert paths_only_a_person_can_change([[path], [path]], ["tests/acceptance"]) == []


def test_routes_rejected_on_the_oracle_says_to_declare_the_conflict() -> None:
    message = routes_rejected(["tests/acceptance/test_iva.py"], ["tests/acceptance"])

    assert message == (
        "Archivos modificados fuera de las rutas permitidas: tests/acceptance/test_iva.py. Los "
        "tests de aceptación y los features no se tocan nunca: si contradicen el escenario, "
        "declara el conflicto como se indica al final."
    )


def test_routes_rejected_on_both_says_both() -> None:
    message = routes_rejected(["features/a.feature", "uv.lock"], ["tests/acceptance"])

    assert "repite exactamente el mismo cambio" in message
    assert message.endswith("declara el conflicto como se indica al final.")


def test_an_anchor_without_format_comes_from_an_older_version() -> None:
    assert anchor_from_older_version({"head": "a", "seal": "", "repo": "sha256:x"})
    assert anchor_from_older_version({"repo": "sha256:x", "format": "1"})
    # 0.31.0 stops hashing `info/exclude`: an anchor of format 3 would read as tampering.
    assert anchor_from_older_version({"repo": "sha256:x", "format": "3"})
    assert ANCHOR_FORMAT == "4"
    assert not anchor_from_older_version({"repo": "sha256:x", "format": ANCHOR_FORMAT})


def test_a_run_not_anchored_yet_is_not_from_an_older_version() -> None:
    """Before `preflight` there is no anchor to compare, whatever version wrote the checkpoint."""
    assert not anchor_from_older_version({})
    assert not anchor_from_older_version({"head": "a", "repo": ""})


def test_a_registration_of_one_scenario_names_it_in_the_subject() -> None:
    assert registration_subject(["DNI-005"], "verde colateral") == "test(DNI-005): verde colateral"


def test_a_registration_of_several_counts_them_and_leaves_the_ids_to_the_trailers() -> None:
    """F38: eleven IDs made a 120-character subject; the `Scenario:` trailers already name them."""
    ids = [f"DNI-{n:03d}" for n in range(14, 25)]

    assert registration_subject(ids, "verde colateral") == "test: verde colateral, 11 escenarios"


def test_a_retired_run_is_named_after_its_run_and_its_id() -> None:
    assert retired_name("uno", RUNS[0]) == f"uno-{RUNS[0]}"


def test_retired_runs_past_the_most_recent_go_oldest_first_by_their_id() -> None:
    names = [retired_name(n, rid) for n, rid in zip("edcba", RUNS, strict=True)]

    assert retired_to_prune(names, keep=2) == sorted(names[:3])
    assert retired_to_prune(names, keep=5) == []
    assert retired_to_prune(names, keep=0) == sorted(names)


def test_a_name_without_a_run_id_at_its_end_is_not_a_retired_run() -> None:
    names = ["notas", f"{RUNS[0]}-copia", retired_name("uno", RUNS[1])]

    assert retired_to_prune(names, keep=0) == [retired_name("uno", RUNS[1])]


def _collection_failure(
    name: str, cause: str = "E   PackageNotFoundError: agentix"
) -> TestCaseResult:
    return TestCaseResult(
        name, status="error", message="collection failure", details=f"Traceback\n  x\n{cause}\n"
    )


def test_condense_error_counts_cases_that_failed_alike_once_with_every_name_that_fits() -> None:
    cases = [_collection_failure(f"tests.unit.test_{i}") for i in range(24)]

    condensed = condense_error("unit", "", cases, max_chars=4000)

    assert condensed.count("Mensaje: collection failure") == 1
    assert "- 24 casos con el mismo error: tests.unit.test_0, tests.unit.test_1," in condensed
    assert "tests.unit.test_23" in condensed
    assert "Causa: E   PackageNotFoundError: agentix" in condensed
    assert "más" not in condensed.split("Mensaje")[0]
    assert "Detalle" not in condensed  # the cause says it


def test_condense_error_names_that_dont_fit_are_counted() -> None:
    cases = [_collection_failure(f"tests.unit.test_modulo_largo_{i}") for i in range(40)]

    condensed = condense_error("unit", "", cases, max_chars=800)

    assert len(condensed) <= 800
    assert "- 40 casos con el mismo error: tests.unit.test_modulo_largo_0," in condensed
    shown = sum(
        f"test_modulo_largo_{i}," in condensed or f"test_modulo_largo_{i} y" in condensed
        for i in range(40)
    )
    assert f" y {40 - shown} más\n  Mensaje" in condensed
    assert "casos fallidos más" not in condensed


def test_condense_error_groups_keep_their_place_beside_a_lone_case() -> None:
    cases = [
        _collection_failure("a"),
        TestCaseResult("solo", status="failure", message="assert 1 == 2"),
        _collection_failure("b"),
        _collection_failure("c", cause="E   ImportError: otro"),
        _collection_failure("d", cause="E   ImportError: otro"),
    ]

    condensed = condense_error("unit", "", cases)

    first, lone, second = (
        condensed.index("2 casos con el mismo error: a, b"),
        condensed.index("- solo"),
        condensed.index("2 casos con el mismo error: c, d"),
    )
    assert first < lone < second


def test_condense_error_same_message_and_another_cause_are_apart() -> None:
    cases = [_collection_failure("a"), _collection_failure("b", cause="E   ImportError: otro")]

    condensed = condense_error("unit", "", cases)

    assert "casos con el mismo error" not in condensed
    assert "- a\n" in condensed
    assert "- b\n" in condensed


def test_condense_error_cases_with_nothing_to_share_are_not_grouped() -> None:
    cases = [TestCaseResult("a", status="failure"), TestCaseResult("b", status="failure")]

    assert "casos con el mismo error" not in condense_error("x", "", cases)


def test_same_error_groups_needs_message_or_cause() -> None:
    by_message = [TestCaseResult(n, status="failure", message="m") for n in "ab"]
    assert [[c.name for c in g] for g in same_error_groups(by_message)] == [["a", "b"]]


def test_same_error_groups_parts_cases_that_failed_alike_in_two_places() -> None:
    """M2 of 0.20.0: `AssertionError` with no message in two tests are two failures."""

    def failed(name: str, frame: str = "", line: str = "") -> TestCaseResult:
        properties = {"lictor.frame": frame, "lictor.line": line} if frame else {}
        return TestCaseResult(
            name, status="failure", details="E   AssertionError", properties=properties
        )

    cases = [
        failed("a", "tests/test_x.py", "3"),
        failed("b", "tests/test_x.py", "9"),
        failed("c", "tests/test_x.py", "3"),
        failed("d"),
        failed("e"),
    ]

    assert [[c.name for c in g] for g in same_error_groups(cases)] == [
        ["a", "c"],
        ["b"],
        ["d", "e"],
    ]


def test_same_error_groups_keeps_going_after_a_case_with_nothing_to_share() -> None:
    cases = [
        TestCaseResult("a", status="failure"),
        TestCaseResult("b", status="failure", message="m"),
        TestCaseResult("c", status="failure", message="m"),
    ]

    assert [[c.name for c in g] for g in same_error_groups(cases)] == [["a"], ["b", "c"]]


_TESTMAIN = TestCaseResult(name="TestMain", classname="example.com/toy/acceptance", status="failed")
_NIF_001 = TestCaseResult(name="Test_NIF_001", classname="acceptance", status="failed")


def test_a_sealed_driver_with_cases_missing_was_cut_short_not_misnamed() -> None:
    present = present_scenarios([_NIF_001], ["NIF-001", "NIF-002"], "name")

    reason = mapping_failure_reason(
        "No se encontró caso de test para el escenario 'NIF-002'",
        ["NIF-001", "NIF-002"],
        present,
        sealed=True,
        output="panic: runtime error: index out of range\n",
    )

    assert present == {"NIF-001"}
    assert reason.startswith(
        "La aceptación se cortó antes de ejecutar 1 test: su informe no tiene caso de NIF-002."
    )
    assert "no es el nombre de un test" in reason
    assert reason.endswith(
        "Final de la salida de la aceptación:\npanic: runtime error: index out of range"
    )


def test_a_fresh_driver_whose_report_has_no_scenario_gets_the_output() -> None:
    ids = ["NIF-001", "NIF-002"]
    output = "=== Errors\nacceptance/nif_test.go:16:16: undefined: nif.NoExiste\n"

    reason = mapping_failure_reason(
        "No se encontró",
        ids,
        present_scenarios([_TESTMAIN], ids, "name"),
        sealed=False,
        output=output,
    )

    assert reason.startswith("No se encontró\nNingún caso del informe es de un escenario.")
    assert reason.endswith("undefined: nif.NoExiste")
    assert mapping_failure_reason("x", ids, set(), sealed=False, output=" ") == "x"
    assert mapping_failure_reason("x", ids, {"NIF-001"}, sealed=False, output=output) == "x"
    assert mapping_failure_reason("x", ids, set(ids), sealed=True, output=output) == "x"


def test_two_missing_cases_are_counted() -> None:
    reason = mapping_failure_reason("x", ["A-001", "A-002"], set(), sealed=True, output="")

    assert reason.startswith(
        "La aceptación se cortó antes de ejecutar 2 tests: su informe no tiene caso de "
        "A-001, A-002."
    )
    assert reason.endswith("antes de llegar a ellos.")


def test_by_scenario_a_case_is_present_by_what_it_executed() -> None:
    case = TestCaseResult(name="t", classname="c", properties={"lictor.scenario": "A-001"})

    assert present_scenarios([case], ["A-001", "A-002"], "scenario") == {"A-001"}
    assert present_scenarios([case], ["A-002"], "scenario") == frozenset()


@pytest.mark.parametrize(
    ("history", "expected"),
    [
        ([], None),
        (["A-001"], None),
        ([None, "A-001"], None),
        (["A-001", None], None),
        (["A-001", "A-001"], "A-001"),
        (["B-002", "A-001", "A-001"], "A-001"),
        (["A-001", "B-002"], None),
        ([None, None], None),
    ],
)
def test_the_sealed_driver_stops_the_run_after_two_verifications_agree(
    history: list[str | None], expected: str | None
) -> None:
    assert sealed_driver_cases(history) == expected


def test_only_a_verification_that_reached_the_mapping_counts_for_the_streak() -> None:
    found = ("A-001", ("a", "b"))
    assert with_mapping(["A-001"], None, mapped=False) == ["A-001"]
    assert with_mapping(["A-001"], None, mapped=True) == ["A-001", None]
    assert with_mapping(["A-001"], found, mapped=False) == ["A-001", "A-001"]
    assert with_mapping([], ("B-002", ()), mapped=True) == ["B-002"]


def test_a_person_stops_the_run_for_a_path_first_and_for_the_sealed_driver_after() -> None:
    found = ("A-001", ("a", "b"))
    assert person_stop_reason("B-002", [], ["A-001"], found) is None
    assert person_stop_reason("B-002", [], ["A-001", "A-001"], None) is None
    sealed = person_stop_reason("B-002", [], ["A-001", "A-001"], found)
    assert sealed == sealed_driver_reason("A-001", ("a", "b"))
    paths = person_stop_reason("B-002", ["pyproject.toml"], ["A-001", "A-001"], found)
    assert paths == person_only_reason("B-002", ["pyproject.toml"])


def test_the_implementer_hears_both_causes_and_the_person_what_to_do() -> None:
    cases = ["Test_PLZ_007/a", "Test_PLZ_007"]
    assert ambiguous_with_sealed_driver("PLZ-007", cases) == (
        "El escenario 'PLZ-007' sale en 2 casos del informe de la aceptación: "
        "['Test_PLZ_007/a', 'Test_PLZ_007'], y cada escenario tiene que ser un solo caso. Si un "
        "test tuyo lleva el ID en el nombre y la aceptación lo ejecuta, renómbralo. Si los casos "
        "son del driver sellado (un subtest aparece cuando el código ya llega a él), no puedes "
        "cambiarlos: no toques nada por eso, y si vuelve a pasar Lictor parará para pedírselo a "
        "una persona."
    )
    assert sealed_driver_reason("PLZ-007", cases) == (
        "El driver sellado da 2 casos para el escenario PLZ-007: ['Test_PLZ_007/a', "
        "'Test_PLZ_007'], y cada escenario tiene que ser un solo caso (un subtest o un test "
        "parametrizado sale como otro). El implementador no puede cambiar un driver sellado, y "
        "así no se verifica ningún escenario. Los verdes ya confirmados en la rama siguen "
        "valiendo: intégrala o descártala, retira esta ejecución y lanza otra, que construye su "
        "driver de nuevo; antes, corrige `driver_hints` para que no lo repita."
    )
    assert str(AmbiguousMappingError("PLZ-007", cases)) == (
        "El escenario 'PLZ-007' sale en 2 casos del informe: ['Test_PLZ_007/a', "
        "'Test_PLZ_007']. Cada escenario es un solo caso: un subtest o un test parametrizado sale "
        "como otro caso con el mismo ID. Recorre los casos dentro de un solo test, y que el "
        "mensaje de cada fallo diga cuál falló."
    )


@pytest.mark.parametrize(
    ("specified", "driver_files", "any_green", "shallow", "pending"),
    [
        (True, False, False, False, True),
        # A driver, or a scenario once green, is a project that started: its acceptance runs.
        (True, True, False, False, False),
        (True, False, True, False, False),
        # Without the whole history no green can be seen: nothing passes for not started.
        (True, False, False, True, False),
        # Without scenarios the acceptance is the project's own suite (Lictor's, its repro cases).
        (False, False, False, False, False),
    ],
)
def test_the_acceptance_is_pending_only_before_a_first_run(
    specified: bool, driver_files: bool, any_green: bool, shallow: bool, pending: bool
) -> None:
    told = acceptance_pending(
        specified=specified, driver_files=driver_files, any_green=any_green, shallow=shallow
    )
    assert told is pending


def test_what_is_said_of_a_retired_scenario() -> None:
    """S23: `doctor` warns of it; the driver's order tells it to take its tests out."""
    assert retired_text(["A-1", "B-2"]) == (
        "A-1, B-2 estaban en verde y ya no están en features/: se retiraron. El próximo run "
        "quita sus tests del driver y lo deja escrito; hasta entonces, si el driver aún los lee, "
        "la aceptación no carga. Si no querías retirarlos, devuélvelos a features/."
    )
    assert retired_rule([]) == ""
    assert retired_rule(["A-1", "B-2"]).startswith("- Los escenarios A-1, B-2 se retiraron")
    assert retired_rule(["A-1"]) == (
        "- Los escenarios A-1 se retiraron de la especificación: quita del driver sus tests y lo "
        "que solo usaban ellos. Ningún otro test cambia por eso."
    )


@pytest.mark.parametrize(
    ("specified", "any_green", "shallow", "unstarted"),
    [
        (True, False, False, True),
        (True, True, False, False),
        (True, False, True, False),
        # Fable's N1 of the PR: without scenarios nothing will ever be green.
        (False, False, False, False),
    ],
)
def test_a_project_is_unstarted_only_with_scenarios_none_green_and_the_whole_history(
    specified: bool, any_green: bool, shallow: bool, unstarted: bool
) -> None:
    told = project_unstarted(specified=specified, any_green=any_green, shallow=shallow)
    assert told is unstarted


def test_a_backend_that_couldnt_start_is_unavailable_on_its_first_call() -> None:
    """Another call would fail the same way: 0.25.0's driver retried it."""
    assert classify_agent("not_started", count_agent_failures("not_started", 0)) == "unavailable"
    assert count_agent_failures("not_started", 0) == 0
    assert keeps_attempt("unavailable", 0)


@pytest.mark.parametrize(
    ("signal", "status", "reason"),
    [
        ("rate_limited", "rate_limited", "rate_limited"),
        ("blocked", None, "branch_blocked"),
        ("budget", None, "budget"),
        ("unavailable", "not_started", "agent_not_started"),
        ("unavailable", "auth", "agent_unavailable"),
        ("unavailable", "error", "agent_unavailable"),
        (None, None, "agent_unavailable"),
    ],
)
def test_a_pause_is_named_by_the_signal_and_a_process_that_never_started(
    signal: str | None, status: AgentStatus | None, reason: str
) -> None:
    assert pause_reason(signal, status) == reason


@pytest.mark.parametrize(
    ("signal", "status", "reason"),
    [
        ("unavailable", "ok", "harness_blocked"),
        ("unavailable", "not_started", "harness_blocked"),
        (None, None, "harness_blocked"),
        ("rate_limited", "rate_limited", "rate_limited"),
        ("blocked", None, "branch_blocked"),
        ("budget", None, "budget"),
        ("sealed_conflict", None, "sealed_conflict"),
        ("awaiting_assertion", None, "awaiting_assertion"),
    ],
)
def test_a_call_the_harness_blocked_pauses_with_its_reason_unless_its_signal_names_one(
    signal: str | None, status: AgentStatus | None, reason: str
) -> None:
    """C14: the fact is a parameter, given by the caller, never read from a text."""
    assert pause_reason(signal, status, harness_blocked=True) == reason


def test_a_call_the_harness_blocked_doesn_t_spend_the_attempt() -> None:
    """A rewritten granted command pauses the run with 40, and the call repeats on resume."""
    signal = classify_agent("ok", count_agent_failures("ok", 0), harness_blocked=True)

    assert signal == "unavailable"
    assert keeps_attempt(signal, 0)
    assert pause_reason(signal, "ok", harness_blocked=True) == "harness_blocked"


def test_guidance_that_asks_for_what_the_profile_refuses_is_named() -> None:
    """S51: `hints` asked for a `skipif` the profile's patterns refuse in the agent's lines."""
    texts = {
        "hints": "Marca el test con pytest.mark.skipif(connection.vendor != 'sqlite').",
        "scoped_hints[0]": "Sin supresiones.",
    }

    assert guidance_conflicts(texts, ["# noqa"], [r"pytest\.mark\.(skip|skipif|xfail)\b"]) == [
        "hints pide algo que el perfil prohíbe en lo que escribe el agente "
        "(`pytest\\.mark\\.(skip|skipif|xfail)\\b`): el intento que lo escriba se rechaza en "
        "L0-supresiones. Cambia la indicación, o deja ese código a una persona."
    ]
    assert guidance_conflicts({"hints": "usa # noqa: E741"}, ["# noqa"], [])[0].startswith(
        "hints pide algo que el perfil prohíbe en lo que escribe el agente (`# noqa`)"
    )
    assert guidance_conflicts({"hints": "nada"}, ["# noqa"], []) == []


_PYTHON_SUPPRESSIONS = ["# noqa", "# type: ignore", "# pragma: no cover"]
_PYTHON_PATTERNS = [r"#\s*noqa", r"#\s*type:\s*ignore", r"#\s*pragma:\s*no\s*cover"]


def test_an_instruction_file_that_forbids_a_suppression_names_it_once_and_may_be_ignored() -> None:
    """Lictor's own `AGENTS.md` forbids them: the warning says it names them, each once."""
    texts = {"AGENTS.md": "- **Suppressions:** Avoid `# noqa`, `# type: ignore`."}

    assert guidance_conflicts(texts, _PYTHON_SUPPRESSIONS, _PYTHON_PATTERNS, instructions=True) == [
        "AGENTS.md nombra algo que el perfil prohíbe en lo que escribe el agente "
        "(`# noqa`, `# type: ignore`): el intento que lo escriba se rechaza en L0-supresiones. "
        "Si lo nombra para prohibirlo, ignora este aviso; si lo pide, cambia la instrucción, o "
        "deja ese código a una persona."
    ]


def test_a_pattern_is_named_where_no_literal_covers_its_match() -> None:
    """`#noqa` is no literal of the profile's: only its pattern says it."""
    texts = {"CLAUDE.md": "Usa # noqa en la cabecera.\nY #noqa: E501 en las líneas largas."}

    [warning] = guidance_conflicts(texts, _PYTHON_SUPPRESSIONS, _PYTHON_PATTERNS, instructions=True)

    assert "(`# noqa`, `#\\s*noqa`)" in warning


def test_a_feature_file_is_integrated_when_every_scenario_in_it_is_green() -> None:
    """S65: the driver gets those as one line each, not whole: their drivers are sealed."""
    files = {
        "A-1": "features/a.feature",
        "A-2": "features/a.feature",
        "B-1": "features/b.feature",
        "B-2": "features/b.feature",
        "C-1": "features/c.feature",
    }
    status = {"A-1": "green", "A-2": "green", "B-1": "green", "B-2": "pending", "C-1": "green"}

    assert integrated_files(files, status, reopened=["C-1"]) == ("features/a.feature",)


def test_a_held_scenario_is_never_a_collateral_candidate() -> None:
    """0.32.0: S70 would turn it green as it is written, as SUS-003 entered in phase 10."""
    status = {"A": "pending", "B": "quarantined", "C": "pending"}

    assert collateral_candidates(["A", "B", "C"], status, excluded=["C", "B"]) == ["A"]
    left_out = {"C": "to_assert", "B": "held"}
    assert collateral_candidates(["A", "B", "C"], status, left_out) == ["A"]


def test_a_run_that_ends_with_held_scenarios_exits_11_naming_them() -> None:
    code, reason = run_outcome({"A": "green", "B": "pending"}, {}, {"B": "held"})

    assert code == 11
    assert reason == (
        "Retenido por la persona: B. Un run nuevo lo implementará tal como está: corrige su "
        ".feature antes. Detalle en .lictor/report.md"
    )
    _, several = run_outcome({"A": "pending", "B": "pending"}, {}, {"A": "held", "B": "held"})
    assert several.startswith(
        "Retenidos por la persona: A, B. Un run nuevo los implementará tal como están: corrige "
        "sus .feature antes."
    ), "M10: «el driver sigue sellado» isn't so after `--new --replace`, the way the pause offers"


def test_held_scenarios_win_over_quarantines_and_the_reason_names_both() -> None:
    """M12: 11 over 30, and the quarantines are still told."""
    code, reason = run_outcome(
        {"A": "quarantined", "B": "pending", "C": "quarantined"},
        {"A": "intentos agotados", "C": "spec_conflict"},
        {"B": "held"},
    )

    assert code == 11
    assert reason.startswith("Conflicto de especificación en C. Retenido por la persona: B.")
    assert "Escenarios en cuarentena: A." in reason


def test_an_implementer_that_blames_the_sealed_driver_is_a_quarantine_with_its_remedy() -> None:
    """S68 (0.33.0): 30, not 11; only a person may change the sealed driver."""
    code, reason = run_outcome({"A": "quarantined", "B": "green"}, {"A": "driver_declarado"}, {})

    assert code == 30
    assert reason.startswith(
        "Escenarios en cuarentena: A. El agente dice que el driver sellado le impide cumplir A: "
        "integra la rama del run, corrige el driver en el checkout sin tocar el escenario y lanza "
        "`lictor run --new`."
    )


def test_a_scenario_whose_implementer_blamed_the_driver_released_as_collateral_exits_0() -> None:
    code, reason = run_outcome({"A": "green"}, {"A": "driver_declarado"}, {})

    assert code == 0
    assert "A salió de cuarentena" in reason
    assert "El driver sellado no le impedía cumplir A, como decía el agente" in reason


def test_a_run_that_ends_with_tests_to_assert_exits_10_naming_them() -> None:
    """0.33.0: what a person didn't assert at the pause stays pending, named, with 10 (M4)."""
    code, reason = run_outcome(
        {"A": "green", "B": "pending", "C": "green"}, {}, {"B": "to_assert", "C": "to_assert"}
    )

    assert code == 10
    assert reason.startswith("Sin afirmar: B. Su test pasa, Lictor no pudo probar que compruebe")
    assert "El run siguiente en este worktree te volverá a preguntar." in reason
    assert "`lictor run --new --branch <nombre> --replace` desde el checkout principal" in reason
    assert "C" not in reason.split(".")[0], "one a person already asserted isn't named"
    assert reason.endswith("Detalle en .lictor/report.md")
    _, several = run_outcome({"A": "pending", "B": "pending"}, {}, dict.fromkeys("AB", "to_assert"))
    assert several.startswith("Sin afirmar: A, B. Sus tests pasan")


def test_held_and_quarantines_win_over_what_is_left_to_assert_and_name_it() -> None:
    """After the assertion's pause: 11, 30, then 10, each naming what wasn't asserted."""
    excluded = {"B": "held", "C": "to_assert"}
    held, held_reason = run_outcome({"B": "pending", "C": "pending"}, {}, excluded)
    quarantined, reason = run_outcome(
        {"A": "quarantined", "C": "pending"}, {"A": "intentos agotados"}, {"C": "to_assert"}
    )

    assert (held, quarantined) == (11, 30)
    assert "Sin afirmar: C." in held_reason
    assert reason.startswith("Escenarios en cuarentena: A. Sin afirmar: C.")


def test_without_anything_left_out_a_run_ends_as_before() -> None:
    assert run_outcome({"A": "green"}, {}, None)[0] == 0
    assert run_outcome({"A": "green"}, {}, {})[0] == 0


def test_the_pause_for_an_assertion_has_its_reason() -> None:
    assert pause_reason("awaiting_assertion", None) == "awaiting_assertion"


def test_the_pause_for_a_sealed_conflict_has_its_reason() -> None:
    assert pause_reason("sealed_conflict", None) == "sealed_conflict"
    assert pause_reason("sealed_conflict", "not_started") == "sealed_conflict"


def test_a_reason_gets_half_the_room_when_failed_cases_follow_it() -> None:
    failed = [TestCaseResult("t", status="failure")]
    passed = [TestCaseResult("t")]
    # «Falló red_check» and the blank line after it leave 1000 - 15 - 2.
    assert reason_room("red_check", passed, 1000) == 983
    assert reason_room("red_check", [], 1000) == 983
    assert reason_room("red_check", [*passed, *failed], 1000) == 491


def test_released_note_says_both_a_refuted_conflict_and_a_refuted_blame_of_the_driver() -> None:
    reasons = {"A": "spec_conflict", "B": DECLARED_DRIVER, "C": DECLARED_DRIVER}

    assert released_note(["A", "B", "C"], reasons).endswith(
        " El conflicto declarado en A quedó refutado por ese código. El driver sellado no le "
        "impedía cumplir B, C, como decía el agente: ese código lo cumple."
    )


def test_map_by_scenario_names_every_scenario_without_a_test() -> None:
    """aip §7.1 (0.36.0): a rejection that named one scenario cost a whole run per scenario."""
    ids = ["IVA-001", "IVA-002", "IVA-003"]
    files = dict.fromkeys(ids, "features/iva.feature")
    with pytest.raises(DriverError) as raised:
        map_test_cases_to_scenarios([_linked("a", "IVA-002")], ids, link="scenario", files=files)
    assert not isinstance(raised.value, AmbiguousMappingError)
    assert str(raised.value) == (
        "Ningún test ejecuta 2 escenarios: 'IVA-001', 'IVA-003': cada escenario necesita un test "
        "enlazado con su escenario del Gherkin"
    )


def test_map_by_name_names_every_scenario_without_a_test() -> None:
    cases = [TestCaseResult(name="test_iva_002")]
    with pytest.raises(DriverError) as raised:
        map_test_cases_to_scenarios(cases, ["IVA-001", "IVA-002", "IVA-003"])
    assert str(raised.value) == (
        "No se encontró caso de test para 2 escenarios: 'IVA-001', 'IVA-003'. El nombre de cada "
        "test debe contener el ID de su escenario normalizado, como 'iva_001' para 'IVA-001'"
    )


def test_a_scenario_with_several_cases_keeps_its_type_and_carries_the_rest() -> None:
    """With the driver sealed it's for a person (G1); the message still names every problem."""
    ids = ["IVA-001", "IVA-002", "IVA-003", "IVA-004"]
    files = dict.fromkeys(ids, "features/iva.feature")
    cases = [
        _linked("a", "IVA-002"),
        _linked("b", "IVA-002"),
        _linked("c", "IVA-003"),
        _linked("d", "IVA-003"),
    ]
    with pytest.raises(AmbiguousMappingError) as raised:
        map_test_cases_to_scenarios(cases, ids, link="scenario", files=files)
    assert (raised.value.scenario, raised.value.cases) == ("IVA-002", ("a", "b"))
    lines = str(raised.value).splitlines()
    assert lines[0].startswith(
        "2 escenarios salen en varios casos del informe: 'IVA-002' en ['a', 'b'], 'IVA-003' en "
        "['c', 'd']. Cada escenario es un solo caso"
    )
    assert lines[0].count("Recorre los casos") == 1
    assert lines[1].startswith("Ningún test ejecuta 2 escenarios: 'IVA-001', 'IVA-004'")
    assert len(lines) == 2
    by_name = [TestCaseResult(name="test_iva_002_a"), TestCaseResult(name="test_iva_002_b")]
    with pytest.raises(AmbiguousMappingError, match=r"(?s)'IVA-002' sale en 2.*'IVA-001'"):
        map_test_cases_to_scenarios(by_name, ["IVA-001", "IVA-002"])


def test_map_by_name_tells_a_case_shared_by_two_scenarios_and_keeps_going() -> None:
    cases = [TestCaseResult(name="test_iva_001_iva_002")]
    with pytest.raises(DriverError) as raised:
        map_test_cases_to_scenarios(cases, ["IVA-001", "IVA-002", "IVA-003"])
    assert str(raised.value).splitlines() == [
        "No se encontró caso de test para el escenario 'IVA-003': el nombre del test debe "
        "contener 'iva_003'",
        "El caso de test 'test_iva_001_iva_002' coincide con múltiples escenarios",
    ]


def test_a_run_has_nothing_pending_only_with_every_scenario_green_and_none_retired() -> None:
    """aip §9.1 (0.36.0): then no agent is called, and HEAD still runs every green."""
    greens: dict[str, ScenarioClass] = {"A-1": "green", "A-2": "green"}
    assert nothing_pending_reason(greens, ()) == (
        "Nada pendiente: sus 2 escenarios siguen en verde en HEAD, con la aceptación pasada sobre "
        "HEAD, y ninguno se ha retirado. No se ha llamado a ningún agente."
    )
    assert nothing_pending_reason({"A-1": "green"}, ()) == (
        "Nada pendiente: su escenario sigue en verde en HEAD, con la aceptación pasada sobre "
        "HEAD, y ninguno se ha retirado. No se ha llamado a ningún agente."
    )
    assert nothing_pending_reason(greens, ["A-0"]) is None
    assert nothing_pending_reason({**greens, "A-3": "new"}, ()) is None
    assert nothing_pending_reason({**greens, "A-3": "reopened"}, ()) is None


def test_a_case_shared_by_three_scenarios_is_told_once() -> None:
    cases = [TestCaseResult(name="test_iva_001_iva_002_iva_003")]
    with pytest.raises(DriverError) as raised:
        map_test_cases_to_scenarios(cases, ["IVA-001", "IVA-002", "IVA-003"])
    assert str(raised.value) == (
        "El caso de test 'test_iva_001_iva_002_iva_003' coincide con múltiples escenarios"
    )
    two = [TestCaseResult(name="t_a_1_a_2"), TestCaseResult(name="t_b_1_b_2")]
    with pytest.raises(DriverError) as both:
        map_test_cases_to_scenarios(two, ["A-1", "A-2", "B-1", "B-2"])
    assert str(both.value) == (
        "2 casos de test coinciden con varios escenarios: 't_a_1_a_2' (A-1, A-2), "
        "'t_b_1_b_2' (B-1, B-2)"
    )


def test_an_unlinked_test_names_every_scenario_it_is_named_after() -> None:
    case = TestCaseResult(name="test_iva_001_iva_002")
    with pytest.raises(DriverError) as raised:
        map_test_cases_to_scenarios([case], IDS, link="scenario", files=FILES)
    assert str(raised.value) == (
        "El test test_iva_001_iva_002 lleva el ID de IVA-001, IVA-002 en el nombre, pero no "
        "ejecuta ningún escenario del Gherkin: enlázalo con su escenario"
    )


@pytest.mark.parametrize(
    ("status", "reasons", "excluded", "code"),
    [
        pytest.param({"A": "green"}, {}, {}, 20, id="0-becomes-20"),
        pytest.param({"A": "quarantined"}, {"A": "intentos agotados"}, {}, 30, id="30-stays"),
        pytest.param({"A": "quarantined"}, {"A": "spec_conflict"}, {}, 11, id="11-stays"),
        pytest.param({"A": "pending"}, {}, {"A": "to_assert"}, 10, id="10-stays"),
    ],
)
def test_a_failure_of_the_runs_end_turns_only_the_0_into_20(
    status: dict[str, str], reasons: dict[str, str], excluded: dict[str, str], code: int
) -> None:
    """11 > 30 > 10 > 20 > 0 (amendment of 0.38.0 of ADR-0007); the reason doesn't change."""
    blocked = run_outcome(status, reasons, excluded, run_blocked=True)
    passed = run_outcome(status, reasons, excluded)

    assert blocked[0] == code
    assert blocked[1] == passed[1]
    assert passed[0] == (0 if code == 20 else code)


def test_a_scenario_id_with_punctuation_at_its_ends_is_matched_without_it() -> None:
    case = TestCaseResult(name="test_iva_001")

    assert map_test_cases_to_scenarios([case], ["IVA-001."]) == {"IVA-001.": case}
    with pytest.raises(DriverError) as missing:
        map_test_cases_to_scenarios([TestCaseResult(name="test_x")], ["IVA-001."])
    assert str(missing.value) == (
        "No se encontró caso de test para el escenario 'IVA-001.': el nombre del test debe "
        "contener 'iva_001'"
    )


@pytest.mark.parametrize(
    ("cases", "told"),
    [
        (
            [_linked("test_iva_001"), _linked("test_iva_002")],
            "2 tests llevan el ID de un escenario en el nombre, pero no ejecutan ningún escenario "
            "del Gherkin; enlaza cada uno con su escenario: test_iva_001 (IVA-001), test_iva_002 "
            "(IVA-002)",
        ),
        (
            [_linked("t1", "IVA-001 IVA-002"), _linked("t2", "IVA-001 IVA-002")],
            "2 tests ejecutan varios escenarios: t1 (IVA-001, IVA-002), t2 (IVA-001, IVA-002)",
        ),
        (
            [_linked("test_iva_001", "IVA-002"), _linked("test_iva_002", "IVA-001")],
            "2 tests llevan en el nombre el ID de un escenario y ejecutan otro: test_iva_001 "
            "(nombre IVA-001, ejecuta IVA-002), test_iva_002 (nombre IVA-002, ejecuta IVA-001)",
        ),
    ],
)
def test_tests_with_the_same_link_problem_are_listed_with_what_each_one_does(
    cases: list[TestCaseResult], told: str
) -> None:
    with pytest.raises(DriverError) as raised:
        map_test_cases_to_scenarios(cases, IDS, link="scenario", files=FILES)

    assert str(raised.value) == told


def test_undefined_steps_name_every_folder_of_the_driver() -> None:
    case = _undefined('["Cuando", 47, "a"]', '["Entonces", 48, "b"]')
    oracle = RedOracle(red_kinds=("not_implemented",), driver=("tests/a", "tests/b"))

    verdict = judge_red({"G": case}, {"G": "new"}, oracle, driver_fresh=True)

    assert verdict.problems[0].endswith(": defínelos en tests/a, tests/b")


def test_breaking_a_test_left_to_assert_is_told_in_full() -> None:
    assert guarded_regression("IVA-003") == (
        "Regresión: el test de IVA-003, que el código ya cumplía, deja de pasar (espera que una "
        "persona lo afirme: no es un verde, pero no lo rompas)"
    )


def _alike(name: str) -> TestCaseResult:
    return TestCaseResult(
        name,
        status="error",
        message="collection failure",
        details="Traceback\n  x\nE   PackageNotFoundError: agentix\n",
    )


def _lone(name: str, lines: int = 30) -> TestCaseResult:
    details = "\n".join([f"linea {i} de {name}" for i in range(lines)] + ["E   assert 1 == 2"])
    return TestCaseResult(name, status="failure", message=f"fallo de {name}", details=details)


_GROUP = "\n  Mensaje: collection failure\n  Causa: E   PackageNotFoundError: agentix"


@pytest.mark.parametrize(
    ("cases", "max_chars", "condensed"),
    [
        (
            [_alike(f"tests.unit.test_mod_{i}") for i in range(8)],
            293,
            "Falló unit\n\nmotivo del fallo\n\n- 8 casos con el mismo error: "
            "tests.unit.test_mod_0, tests.unit.test_mod_1, tests.unit.test_mod_2, "
            "tests.unit.test_mod_3 y 4 más" + _GROUP,
        ),
        (
            [_alike(f"tests.unit.test_mod_{i}") for i in range(12)],
            271,
            "Falló unit\n\nmotivo del fallo\n\n- 12 casos con el mismo error: "
            "tests.unit.test_mod_0, tests.unit.test_mod_1, tests.unit.test_mod_2 y 9 más" + _GROUP,
        ),
        (
            [*(_alike(f"tests.unit.test_mod_{i}") for i in range(5)), _lone("test_solo")],
            316,
            "Falló unit\n\nmotivo del fallo\n\n- 5 casos con el mismo error: "
            "tests.unit.test_mod_0, tests.unit.test_mod_1, tests.unit.test_mod_2, "
            "tests.unit.test_mod_3, "
            "tests.unit.test_mod_4" + _GROUP + "\n\n… y 1 casos fallidos más",
        ),
        (
            [_lone("test_a", 40)],
            123,
            "Falló unit\n\nmotivo del fallo\n\n… y 1 casos fallidos más",
        ),
        (
            [_lone("test_a", 40)],
            134,
            "Falló unit\n\nmotivo del fallo\n\n- test_a\n  Mensaje: fallo de test_a\n  […] ",
        ),
    ],
)
def test_condense_error_fills_its_room_to_the_character(
    cases: list[TestCaseResult], max_chars: int, condensed: str
) -> None:
    assert condense_error("unit", "motivo del fallo", cases, max_chars=max_chars) == condensed


def test_condense_error_shares_what_a_bounded_reason_leaves_among_the_cases() -> None:
    cases = [_lone("test_a"), _lone("test_b"), _lone("test_c")]

    condensed = condense_error("unit", "m" * 300, cases, max_chars=489, bounded=True)

    assert condensed == (
        f"Falló unit\n\n{'m' * 300}\n\n- test_a\n  Mensaje: fallo de test_a\n\n- test_b\n  "
        "Mensaje: fallo de test_b\n \n\n- test_c\n  Mensaje: fallo de test_c\n "
    )


def test_condense_error_keeps_every_line_of_a_bounded_reason_and_4000_characters() -> None:
    reason = "\n".join(f"línea {i}" for i in range(50))

    assert condense_error("x", reason, bounded=True) == f"Falló x\n\n{reason}"
    assert len(condense_error("x", "y" * 5000)) == 4000


def test_a_run_that_ends_with_everything_green_says_only_that() -> None:
    assert run_outcome({"IVA-001": "green", "IVA-002": "green"}, {}) == (
        0,
        "Ejecución completada: 2 escenarios en verde",
    )


def test_a_run_that_ends_with_held_scenarios_names_the_quarantines_too() -> None:
    status = {"A-1": "quarantined", "B-1": "quarantined", "C-1": "pending"}

    assert run_outcome(status, {"A-1": "x", "B-1": "y"}, {"C-1": "held"}) == (
        11,
        "Retenido por la persona: C-1. Un run nuevo lo implementará tal como está: corrige su "
        ".feature antes. Escenarios en cuarentena: A-1, B-1. Detalle en .lictor/report.md",
    )


def test_a_run_whose_implementers_blame_the_driver_names_every_one() -> None:
    status = {"A-1": "quarantined", "B-1": "quarantined"}

    assert run_outcome(status, {"A-1": DECLARED_DRIVER, "B-1": DECLARED_DRIVER}) == (
        30,
        "Escenarios en cuarentena: A-1, B-1. El agente dice que el driver sellado le impide "
        "cumplir A-1, B-1: integra la rama del run, corrige el driver en el checkout sin tocar el "
        "escenario y lanza `lictor run --new`. Detalle en .lictor/report.md",
    )


def test_a_missing_plugin_says_only_a_person_adds_it() -> None:
    assert plugin_skip_reason("pytest_cov.plugin") == (
        "El entorno de verificación no tiene el plugin pytest_cov.plugin: es una dependencia de "
        "desarrollo que solo puede añadir una persona"
    )


def test_the_driver_variable_joins_its_paths_with_colons() -> None:
    assert driver_value(["tests/acc", "tests/b"]) == "tests/acc:tests/b"


@pytest.mark.parametrize(
    ("hint", "suppressions", "patterns", "named"),
    [
        ("usa # NOQA", [], [r"#\s*noqa"], r"`#\s*noqa`"),
        (
            "a # noqa  # type: ignore",
            ["# noqa"],
            [r"#\s*type:\s*ignore"],
            r"`# noqa`, `#\s*type:\s*ignore`",
        ),
        ("pragma# noqa", ["# noqa"], ["pragma"], "`# noqa`, `pragma`"),
        ("# noqapragma", ["# noqa"], ["pragma"], "`# noqa`, `pragma`"),
    ],
)
def test_guidance_names_a_pattern_wherever_no_literal_covers_its_match(
    hint: str, suppressions: list[str], patterns: list[str], named: str
) -> None:
    (found,) = guidance_conflicts({"hints": hint}, suppressions, patterns)

    assert f"({named}):" in found


def test_a_suppression_is_keyed_from_its_first_place_in_the_line_whatever_its_case() -> None:
    added = ["x = 1  # noqa: E1  # noqa: E2"]

    assert suppressions_not_moved(added, ["x = 1  # noqa: E2"], ["# noqa"], []) == [
        "# noqa: E1 # noqa: E2"
    ]
    assert suppressions_not_moved(["x = 1  # NOQA"], [], [], [r"#\s*noqa"]) == ["# NOQA"]


def test_a_protected_path_equal_to_a_writable_one_is_no_carve_out() -> None:
    assert carved_out(("genX",), ("genX",)) == ()


def test_a_coverage_score_counts_what_its_totals_dont_name_as_zero() -> None:
    assert coverage_score({"num_statements": 10}) == CoverageScore(0, 10, 0, 0, 0.0)
    assert coverage_score({"covered_lines": 0, "num_statements": 1}).percent == 0.0


def test_a_recorded_score_reads_back_without_its_kind() -> None:
    score = coverage_score({"covered_lines": 3, "num_statements": 4})
    record = {"kind": "coverage", **vars(score)}

    assert score_from_record(record) == score


def test_the_proved_commit_may_name_exactly_what_was_left_to_assert() -> None:
    left = CheckpointNames(to_assert=("B",))
    assert _baseline(pending_node="assert_scenarios", trailers=_PROVED, names=left) is True
    assert _baseline(pending_node="implement", trailers=_PROVED, names=left) is False


def test_each_key_that_asks_for_a_missing_variable_tells_its_own_line() -> None:
    missing = {"verification.inherit": ("A", "B"), "verification.prepare_inherit": ("A",)}

    assert missing_inherit_warnings(missing) == (
        "Falta en el entorno lo que lictor.json pide heredar (`verification.inherit`): A, B. "
        "Los comandos de verificación correrán sin ello: expórtalo antes de lanzar, o quítalo de "
        "lictor.json.",
        "Falta en el entorno lo que lictor.json pide heredar (`verification.prepare_inherit`): A. "
        "`verification.prepare` correrá sin ello: expórtalo antes de lanzar, o quítalo de "
        "lictor.json.",
    )
    assert missing_inherit_warnings({}) == ()


def test_a_service_from_outside_that_doesnt_answer_has_a_reason_of_its_own() -> None:
    assert pause_reason("external_service", None) == "external_service"
