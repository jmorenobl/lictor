"""The test pyramid, measured from what Lictor already runs (0.38.0).

Each JUnit control is a layer, and the acceptance the one on top: how many tests each has and how
long they took, the acceptance's seconds by scenario, and the slowest tests of any layer. It only
reads: no verdict, route or exit code depends on it, and Lictor never moves a scenario's test to
another layer (the acceptance is the contract). It says which tests cost; the person decides.

What the journal keeps is bounded: counts and sums by layer, and at most `SLOW_KEPT` tests and
scenarios, never the cases. A case whose report gives no time doesn't count as 0 s: its layer
says how many don't give one.
"""

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from statistics import median_low

from lictor.domain.controls import ACCEPTANCE_ID
from lictor.domain.model import TestCaseResult
from lictor.domain.progress import duration_text

# How many of the slowest tests, and of the slowest scenarios, the journal and the report keep.
SLOW_KEPT = 10
_DECIMALS = 3
_TREND_POINTS = 2  # a first and a last
_LAYER_HEADER = ("| Capa | Tests | Segundos | Sin tiempo |", "|---|---|---|---|")


@dataclass(frozen=True)
class Layer:
    """One layer: a JUnit control, or the acceptance; `untimed` cases gave no time."""

    control_id: str
    tests: int
    untimed: int
    seconds: float


@dataclass(frozen=True)
class SlowTest:
    """A test, or a scenario of the acceptance, and how long it took."""

    name: str
    layer: str
    seconds: float


@dataclass(frozen=True)
class ByScenario:
    """The acceptance by scenario: how many map to a test, their mean and the slowest."""

    scenarios: int
    mean_s: float | None
    slowest: tuple[SlowTest, ...]


@dataclass(frozen=True)
class Pyramid:
    """The layers of a verification, the acceptance last, and what costs most of it."""

    layers: tuple[Layer, ...]
    by_scenario: ByScenario | None
    slowest: tuple[SlowTest, ...]


def case_name(case: TestCaseResult) -> str:
    """A case as a person finds it: its class and its name."""
    return f"{case.classname}::{case.name}" if case.classname else case.name


def pyramid_of(
    reports: Mapping[str, Sequence[TestCaseResult]], mapped: Mapping[str, TestCaseResult]
) -> Pyramid | None:
    """The pyramid of a verification's JUnit reports, by control id (the acceptance's as
    `ACCEPTANCE_ID`), with the acceptance's cases by scenario; None without any report."""
    if not reports:
        return None
    order = [cid for cid in reports if cid != ACCEPTANCE_ID]
    if ACCEPTANCE_ID in reports:
        order.append(ACCEPTANCE_ID)
    layers = tuple(_layer(cid, reports[cid]) for cid in order)
    slowest = _slowest(
        SlowTest(case_name(case), cid, case.seconds)
        for cid in order
        for case in reports[cid]
        if case.seconds is not None
    )
    by_scenario = _by_scenario(mapped) if ACCEPTANCE_ID in reports else None
    return Pyramid(layers, by_scenario, slowest)


def _layer(control_id: str, cases: Sequence[TestCaseResult]) -> Layer:
    timed = [case.seconds for case in cases if case.seconds is not None]
    return Layer(control_id, len(cases), len(cases) - len(timed), sum(timed))


def _slowest(tests: Iterable[SlowTest]) -> tuple[SlowTest, ...]:
    """The slowest first; a tie goes by layer and name, so the same run always lists the same."""
    ordered = sorted(tests, key=lambda test: (-test.seconds, test.layer, test.name))
    return tuple(ordered[:SLOW_KEPT])


def _by_scenario(mapped: Mapping[str, TestCaseResult]) -> ByScenario | None:
    if not mapped:
        return None
    timed = [
        SlowTest(sid, ACCEPTANCE_ID, case.seconds)
        for sid, case in mapped.items()
        if case.seconds is not None
    ]
    mean = sum(test.seconds for test in timed) / len(timed) if timed else None
    return ByScenario(len(mapped), mean, _slowest(timed))


# The journal's projection, bounded, and how it reads back.


def _slow_record(test: SlowTest) -> dict[str, object]:
    return {"name": test.name, "layer": test.layer, "seconds": round(test.seconds, _DECIMALS)}


def pyramid_record(pyramid: Pyramid) -> dict[str, object]:
    """What `run.finished` keeps of a pyramid: counts and sums, and the slowest few."""
    scenarios = pyramid.by_scenario
    return {
        "layers": [
            {
                "control": layer.control_id,
                "tests": layer.tests,
                "untimed": layer.untimed,
                "seconds": round(layer.seconds, _DECIMALS),
            }
            for layer in pyramid.layers
        ],
        "by_scenario": None
        if scenarios is None
        else {
            "scenarios": scenarios.scenarios,
            "mean_s": None if scenarios.mean_s is None else round(scenarios.mean_s, _DECIMALS),
            "slowest": [_slow_record(test) for test in scenarios.slowest[:SLOW_KEPT]],
        },
        "slowest": [_slow_record(test) for test in pyramid.slowest[:SLOW_KEPT]],
    }


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) and value >= 0 else None


def _count(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _layer_from(raw: object) -> Layer | None:
    if not isinstance(raw, Mapping):
        return None
    control, tests = raw.get("control"), _count(raw.get("tests"))
    untimed, seconds = _count(raw.get("untimed")), _number(raw.get("seconds"))
    if not isinstance(control, str) or tests is None or untimed is None or seconds is None:
        return None
    return Layer(control, tests, untimed, seconds)


def _slow_from(raw: object) -> SlowTest | None:
    if not isinstance(raw, Mapping):
        return None
    name, layer, seconds = raw.get("name"), raw.get("layer"), _number(raw.get("seconds"))
    if not isinstance(name, str) or not isinstance(layer, str) or seconds is None:
        return None
    return SlowTest(name, layer, seconds)


def _slow_list(raw: object) -> tuple[SlowTest, ...] | None:
    if not isinstance(raw, list):
        return None
    found = [_slow_from(item) for item in raw[:SLOW_KEPT]]
    return None if None in found else tuple(test for test in found if test is not None)


def _scenarios_from(raw: object) -> ByScenario | None:
    if not isinstance(raw, Mapping):
        return None
    count, mean_raw = _count(raw.get("scenarios")), raw.get("mean_s")
    mean = _number(mean_raw)
    slowest = _slow_list(raw.get("slowest"))
    if count is None or slowest is None or (mean_raw is not None and mean is None):
        return None
    return ByScenario(count, mean, slowest)


def pyramid_from_record(raw: object) -> Pyramid | None:
    """A pyramid read back, or None if there is none or it doesn't follow its shape."""
    if not isinstance(raw, Mapping) or not isinstance(raw.get("layers"), list):
        return None
    layers_raw: list[object] = raw["layers"]
    layers = [_layer_from(item) for item in layers_raw]
    slowest = _slow_list(raw.get("slowest"))
    scenarios_raw = raw.get("by_scenario")
    scenarios = _scenarios_from(scenarios_raw)
    if None in layers or slowest is None or (scenarios_raw is not None and scenarios is None):
        return None
    return Pyramid(tuple(layer for layer in layers if layer is not None), scenarios, slowest)


# What a person reads.


def seconds_text(seconds: float) -> str:
    """Seconds with one decimal and a decimal comma: `1,5 s`."""
    return f"{seconds:.1f} s".replace(".", ",")


def _layer_row(layer: Layer) -> str:
    name = f"{layer.control_id} (arriba)" if layer.control_id == ACCEPTANCE_ID else layer.control_id
    took = (
        "sin tiempos"
        if layer.tests and layer.untimed == layer.tests
        else seconds_text(layer.seconds)
    )
    return f"| {name} | {layer.tests} | {took} | {layer.untimed} |"


def pyramid_lines(pyramid: Pyramid) -> list[str]:
    """The layers, the acceptance by scenario and the slowest tests, as `report.md` says them."""
    lines = [*_LAYER_HEADER, *(_layer_row(layer) for layer in pyramid.layers)]
    scenarios = pyramid.by_scenario
    if scenarios is not None:
        mean = "sin tiempos" if scenarios.mean_s is None else seconds_text(scenarios.mean_s)
        lines += [
            "",
            f"**Aceptación por escenario**: {scenarios.scenarios} escenarios, media {mean}.",
        ]
        lines += [f"- {test.name}: {seconds_text(test.seconds)}" for test in scenarios.slowest]
    if pyramid.slowest:
        lines += ["", "**Los tests más lentos**:"]
        lines += [
            f"- `{test.name}` ({test.layer}): {seconds_text(test.seconds)}"
            for test in pyramid.slowest
        ]
    return lines


def doctor_detail(pyramid: Pyramid) -> str:
    """What `doctor` says of HEAD's layers in one line: tests and seconds by layer."""
    return " · ".join(
        f"{layer.control_id} {layer.tests} tests"
        + ("" if layer.untimed == layer.tests else f" en {seconds_text(layer.seconds)}")
        for layer in pyramid.layers
    )


# How the acceptance grew in the run, and what the failed attempts cost.


@dataclass(frozen=True)
class TrendPoint:
    """A verification's acceptance: how many greens there were and how long it took."""

    greens: int
    acceptance_ms: int


@dataclass(frozen=True)
class Trend:
    """The acceptance at the run's first verification and at its last."""

    first: TrendPoint
    last: TrendPoint
    runs: int

    def line(self) -> str:
        return (
            f"- **Tendencia en el run**: la aceptación tardaba "
            f"{duration_text(self.first.acceptance_ms)} con {self.first.greens} verdes al empezar "
            f"y {duration_text(self.last.acceptance_ms)} con {self.last.greens} al terminar "
            f"({self.runs} ejecuciones)."
        )


def trend_of(points: Sequence[TrendPoint]) -> Trend | None:
    """From the first to the last of a run's acceptances; one alone isn't a trend."""
    if len(points) < _TREND_POINTS:
        return None
    return Trend(points[0], points[-1], len(points))


@dataclass
class FailedCost:
    """The failed attempts by the level they failed at: how many, and the verification they paid.

    The count that reopens «primero lo que decide» (note 05 of 0.38.0): when what failed in
    `acceptance` paid more than running each scenario's test alone would.
    """

    _by_level: dict[str, list[int]] = field(default_factory=dict)

    def add(self, failed_at: str, duration_ms: int) -> None:
        self._by_level.setdefault(failed_at, []).append(duration_ms)

    def lines(self) -> list[str]:
        if not self._by_level:
            return ["- *Sin fallos registrados.*"]
        return [
            f"- **{level}**: {len(paid)} ({duration_text(sum(paid))} de verificación)"
            for level, paid in sorted(self._by_level.items())
        ]


def whole_run_ms(acceptance_ms: Sequence[int]) -> int | None:
    """What one run of the whole acceptance is taken to cost the agent: the median of the run's
    verifications; None when none ran it, so nothing is estimated."""
    return median_low(acceptance_ms) if acceptance_ms else None


def time_in_tests_line(
    verify_ms: int, red_ms: int, whole_runs: int, whole_ms: int | None, end_ms: int = 0
) -> str:
    """How much of the run went to running tests: the verifications, the red checks, the controls
    of the run's end (`end_ms`, no scenario's) and, an estimate, the agent's runs of the whole
    acceptance at what one costs (`whole_run_ms`)."""
    line = f"- **Tiempo en tests**: verificación {duration_text(verify_ms)}"
    if red_ms:
        line += f", rojo {duration_text(red_ms)}"
    if end_ms:
        line += f", final del run {duration_text(end_ms)}"
    if whole_runs and whole_ms is not None:
        line += (
            f"; el agente corrió la aceptación entera {whole_runs} veces, unos "
            f"{duration_text(whole_runs * whole_ms)} por la mediana de la verificación (estimado)"
        )
    elif whole_runs:
        line += f"; el agente corrió la aceptación entera {whole_runs} veces"
    return f"{line}."
