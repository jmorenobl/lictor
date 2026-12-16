"""The test pyramid, measured from the JUnit reports Lictor already reads (0.38.0)."""

import pytest

from lictor.domain.model import TestCaseResult
from lictor.domain.pyramid import (
    SLOW_KEPT,
    ByScenario,
    FailedCost,
    Layer,
    Pyramid,
    SlowTest,
    Trend,
    TrendPoint,
    case_name,
    doctor_detail,
    pyramid_from_record,
    pyramid_lines,
    pyramid_of,
    pyramid_record,
    seconds_text,
    time_in_tests_line,
    trend_of,
    whole_run_ms,
)


def _case(name: str, seconds: float | None, classname: str = "") -> TestCaseResult:
    return TestCaseResult(name=name, classname=classname, seconds=seconds)


def test_each_junit_control_is_a_layer_and_the_acceptance_goes_on_top() -> None:
    a1, a2 = _case("test_a_001", 2.0), _case("test_a_002", 0.5)
    pyramid = pyramid_of(
        {
            "acceptance": [a1, a2],
            "unit": [_case("test_x", 0.25, "tests.unit"), _case("test_y", None)],
        },
        {"A-001": a1, "A-002": a2},
    )

    assert pyramid == Pyramid(
        layers=(Layer("unit", 2, 1, 0.25), Layer("acceptance", 2, 0, 2.5)),
        by_scenario=ByScenario(
            2, 1.25, (SlowTest("A-001", "acceptance", 2.0), SlowTest("A-002", "acceptance", 0.5))
        ),
        slowest=(
            SlowTest("test_a_001", "acceptance", 2.0),
            SlowTest("test_a_002", "acceptance", 0.5),
            SlowTest("tests.unit::test_x", "unit", 0.25),
        ),
    )


def test_without_reports_there_is_no_pyramid() -> None:
    assert pyramid_of({}, {}) is None


def test_without_the_acceptance_nothing_is_said_by_scenario() -> None:
    pyramid = pyramid_of({"unit": [_case("t", 1.0)]}, {"A-001": _case("t", 1.0)})
    assert pyramid is not None
    assert pyramid.by_scenario is None


def test_an_acceptance_that_maps_no_scenario_names_none() -> None:
    pyramid = pyramid_of({"acceptance": [_case("t", 1.0)]}, {})
    assert pyramid is not None
    assert pyramid.by_scenario is None


def test_a_case_without_time_never_counts_as_zero() -> None:
    pyramid = pyramid_of({"unit": [_case("a", None), _case("b", None)]}, {})
    assert pyramid is not None
    assert pyramid.layers == (Layer("unit", 2, 2, 0.0),)
    assert pyramid.slowest == ()
    assert pyramid_lines(pyramid)[2] == "| unit | 2 | sin tiempos | 2 |"


def test_scenarios_without_time_have_no_mean() -> None:
    case = _case("t", None)
    pyramid = pyramid_of({"acceptance": [case]}, {"A-001": case})
    assert pyramid is not None
    assert pyramid.by_scenario == ByScenario(1, None, ())
    assert pyramid_from_record(pyramid_record(pyramid)) == pyramid
    assert pyramid_lines(pyramid)[3:] == [
        "",
        "**Aceptación por escenario**: 1 escenarios, media sin tiempos.",
    ]


def test_only_the_slowest_ten_are_kept_and_ties_go_by_layer_and_name() -> None:
    cases = [_case(f"t{n:02}", 1.0) for n in range(SLOW_KEPT + 5)]
    pyramid = pyramid_of({"unit": cases, "lint": [_case("z", 1.0)]}, {})
    assert pyramid is not None

    assert len(pyramid.slowest) == SLOW_KEPT
    assert pyramid.slowest[0] == SlowTest("z", "lint", 1.0)
    assert [t.name for t in pyramid.slowest[1:]] == [f"t{n:02}" for n in range(SLOW_KEPT - 1)]


def test_the_slowest_scenarios_are_bounded_too() -> None:
    mapped = {f"A-{n:03}": _case(f"t{n}", float(n)) for n in range(SLOW_KEPT + 3)}
    pyramid = pyramid_of({"acceptance": list(mapped.values())}, mapped)
    assert pyramid is not None
    assert pyramid.by_scenario is not None
    assert len(pyramid.by_scenario.slowest) == SLOW_KEPT
    assert pyramid.by_scenario.slowest[0].name == f"A-{SLOW_KEPT + 2:03}"
    assert pyramid.by_scenario.scenarios == SLOW_KEPT + 3


def test_a_case_is_named_by_its_class_and_name() -> None:
    assert case_name(_case("test_x", None, "tests.unit.test_a")) == "tests.unit.test_a::test_x"
    assert case_name(_case("test_x", None)) == "test_x"


def test_the_record_goes_and_comes_back() -> None:
    a1 = _case("test_a_001", 2.123456)
    pyramid = pyramid_of({"unit": [_case("u", 0.1)], "acceptance": [a1]}, {"A-001": a1})
    assert pyramid is not None

    back = pyramid_from_record(pyramid_record(pyramid))

    assert back is not None
    assert back.layers == (Layer("unit", 1, 0, 0.1), Layer("acceptance", 1, 0, 2.123))
    assert back.by_scenario == ByScenario(1, 2.123, (SlowTest("A-001", "acceptance", 2.123),))
    assert back.slowest[0] == SlowTest("test_a_001", "acceptance", 2.123)


def test_a_record_without_scenarios_comes_back_without_them() -> None:
    pyramid = Pyramid((Layer("unit", 1, 1, 0.0),), None, ())
    assert pyramid_from_record(pyramid_record(pyramid)) == pyramid


def test_the_record_keeps_counts_never_the_cases() -> None:
    many = [_case(f"t{n}", 1.0) for n in range(50)]
    record = pyramid_record(
        Pyramid(
            (Layer("unit", 50, 0, 50.0),), None, tuple(SlowTest(c.name, "unit", 1.0) for c in many)
        )
    )
    slowest = record["slowest"]
    assert isinstance(slowest, list)
    assert len(slowest) == SLOW_KEPT


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "x",
        {},
        {"layers": "x", "slowest": []},
        {"layers": [], "slowest": "x"},
        {"layers": [{"control": "u", "tests": -1, "untimed": 0, "seconds": 1}], "slowest": []},
        {"layers": [{"control": "u", "tests": 1, "untimed": 0, "seconds": -1}], "slowest": []},
        {"layers": [{"control": "u", "tests": True, "untimed": 0, "seconds": 1}], "slowest": []},
        {"layers": [{"control": 1, "tests": 1, "untimed": 0, "seconds": 1}], "slowest": []},
        {"layers": ["x"], "slowest": []},
        {"layers": [], "slowest": [{"name": "a", "layer": "u", "seconds": "1"}]},
        {"layers": [], "slowest": [{"name": "a", "layer": 1, "seconds": 1}]},
        {"layers": [], "slowest": ["x"]},
        {"layers": [], "slowest": [], "by_scenario": "x"},
        {
            "layers": [],
            "slowest": [],
            "by_scenario": {"scenarios": 1, "mean_s": "x", "slowest": []},
        },
        {"layers": [], "slowest": [], "by_scenario": {"scenarios": -1, "slowest": []}},
        {"layers": [], "slowest": [{"name": "a", "layer": "u", "seconds": float("inf")}]},
    ],
)
def test_a_record_out_of_shape_reads_as_none(raw: object) -> None:
    assert pyramid_from_record(raw) is None


def test_the_report_lists_layers_scenarios_and_the_slowest() -> None:
    a1 = _case("test_a_001", 2.0)
    pyramid = pyramid_of({"unit": [_case("u", 0.25)], "acceptance": [a1]}, {"A-001": a1})
    assert pyramid is not None

    assert pyramid_lines(pyramid) == [
        "| Capa | Tests | Segundos | Sin tiempo |",
        "|---|---|---|---|",
        "| unit | 1 | 0,2 s | 0 |",
        "| acceptance (arriba) | 1 | 2,0 s | 0 |",
        "",
        "**Aceptación por escenario**: 1 escenarios, media 2,0 s.",
        "- A-001: 2,0 s",
        "",
        "**Los tests más lentos**:",
        "- `test_a_001` (acceptance): 2,0 s",
        "- `u` (unit): 0,2 s",
    ]


def test_doctor_says_the_layers_in_one_line() -> None:
    pyramid = Pyramid((Layer("unit", 3, 0, 1.5), Layer("lint", 2, 2, 0.0)), None, ())
    assert doctor_detail(pyramid) == "unit 3 tests en 1,5 s · lint 2 tests"


def test_seconds_have_one_decimal_and_a_comma() -> None:
    assert seconds_text(1.25) == "1,2 s"
    assert seconds_text(12.0) == "12,0 s"


def test_a_trend_goes_from_the_first_acceptance_to_the_last() -> None:
    points = [TrendPoint(430, 46_000), TrendPoint(450, 50_000), TrendPoint(480, 67_000)]

    trend = trend_of(points)

    assert trend == Trend(TrendPoint(430, 46_000), TrendPoint(480, 67_000), 3)
    assert trend.line() == (
        "- **Tendencia en el run**: la aceptación tardaba 46 s con 430 verdes al empezar y "
        "1 min 7 s con 480 al terminar (3 ejecuciones)."
    )


def test_two_acceptances_are_already_a_trend() -> None:
    first, last = TrendPoint(1, 1000), TrendPoint(2, 3000)
    assert trend_of([first, last]) == Trend(first, last, 2)


@pytest.mark.parametrize("points", [[], [TrendPoint(1, 1000)]])
def test_one_acceptance_alone_is_no_trend(points: list[TrendPoint]) -> None:
    assert trend_of(points) is None


def test_failed_attempts_say_how_many_and_the_verification_they_paid() -> None:
    cost = FailedCost()
    assert cost.lines() == ["- *Sin fallos registrados.*"]
    cost.add("lint", 2_000)
    cost.add("acceptance", 30_000)
    cost.add("lint", 3_000)

    assert cost.lines() == [
        "- **acceptance**: 1 (30 s de verificación)",
        "- **lint**: 2 (5 s de verificación)",
    ]


@pytest.mark.parametrize(
    ("verify", "red", "whole", "acceptance", "line"),
    [
        (60_000, 0, 0, None, "- **Tiempo en tests**: verificación 1 min."),
        (
            60_000,
            30_000,
            0,
            10_000,
            "- **Tiempo en tests**: verificación 1 min, rojo 30 s.",
        ),
        (
            60_000,
            0,
            3,
            20_000,
            "- **Tiempo en tests**: verificación 1 min; el agente corrió la aceptación entera 3 "
            "veces, unos 1 min por la mediana de la verificación (estimado).",
        ),
        (
            60_000,
            0,
            2,
            None,
            "- **Tiempo en tests**: verificación 1 min; el agente corrió la aceptación entera 2 "
            "veces.",
        ),
    ],
)
def test_how_much_of_the_run_went_to_running_tests(
    verify: int, red: int, whole: int, acceptance: int | None, line: str
) -> None:
    assert time_in_tests_line(verify, red, whole, acceptance) == line


def test_the_time_in_tests_tells_the_runs_end_apart() -> None:
    """Its controls are no scenario's verification: a slow one moved there still counts."""
    assert time_in_tests_line(60_000, 30_000, 0, None, 90_000) == (
        "- **Tiempo en tests**: verificación 1 min, rojo 30 s, final del run 1 min 30 s."
    )
    assert time_in_tests_line(60_000, 0, 2, None, 1_000) == (
        "- **Tiempo en tests**: verificación 1 min, final del run 1 s; el agente corrió la "
        "aceptación entera 2 veces."
    )


def test_one_run_of_the_whole_acceptance_costs_the_median_of_the_verifications() -> None:
    assert whole_run_ms([40_000, 10_000, 20_000]) == 20_000
    assert whole_run_ms([40_000, 10_000]) == 10_000  # of two, the lower: never between them
    assert whole_run_ms([]) is None
