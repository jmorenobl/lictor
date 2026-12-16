"""`report.md` tells the suite's budget and the measured pyramid, from the journal (0.38.0)."""

from pathlib import Path

from lictor.application.usecases.build_report import BuildReport, BuildReportRequest
from lictor.domain.model import Event, TestCaseResult
from lictor.domain.pyramid import pyramid_of, pyramid_record
from tests.unit.test_build_report import InMemoryEventLog


def _event(kind: str, data: dict[str, object], scenario: str | None = None) -> Event:
    return Event(
        id=kind,
        type=kind,
        source="lictor/0.38.0",
        time="2026-12-16T10:00:00Z",
        runid="run-1",
        scenarioid=scenario,
        data=data,
    )


def _ran(duration_ms: int, budget_s: int | None = None) -> dict[str, object]:
    budget = {} if budget_s is None else {"budget_s": budget_s}
    return {
        "exit_code": 0,
        "duration_ms": duration_ms,
        "timed_out": False,
        "output_path": "r/x.log",
        **budget,
    }


def _control(duration_ms: int, budget_s: int | None = None, *, passed: bool = True) -> object:
    return {
        "outcome": "executed",
        "mode": "block",
        **_ran(duration_ms, budget_s),
        "judgement": "judged",
        "passed": passed,
        "reason": None if passed else "falló",
        "score": None,
        "cases": {},
    }


def _verify(
    at: tuple[str, int],
    *,
    lint_ms: int,
    acceptance_ms: int | None = None,
    failed_at: str | None = None,
    budget_s: int | None = None,
) -> Event:
    acceptance = (
        None
        if acceptance_ms is None
        else {**_ran(acceptance_ms, budget_s), "judgement": "reported", "cases": {"passed": 2}}
    )
    sid, attempt = at
    return _event(
        "lictor.verify.finished.v2",
        {
            "attempt": attempt,
            "ok": failed_at is None,
            "failed_at": failed_at,
            "controls": {"lint": _control(lint_ms, 30 if budget_s else None)},
            "acceptance": acceptance,
        },
        sid,
    )


def _run(*, budget_s: int | None, pyramid: bool = True) -> list[Event]:
    a1 = TestCaseResult(name="test_a_1", seconds=40.0)
    a2 = TestCaseResult(name="test_a_2", seconds=20.0)
    unit = [TestCaseResult(name="test_u", classname="tests.unit", seconds=0.5)]
    measured = pyramid_of({"unit": unit, "acceptance": [a1, a2]}, {"A-1": a1, "A-2": a2})
    assert measured is not None
    extra = {"pyramid": pyramid_record(measured)} if pyramid else {}
    return [
        _event("lictor.run.started.v1", {}),
        _event("lictor.spec.loaded.v1", {"scenarios": [{"id": "A-1"}, {"id": "A-2"}]}),
        _verify(("A-1", 1), lint_ms=2_000, failed_at="lint", budget_s=budget_s),
        _verify(("A-1", 2), lint_ms=41_000, acceptance_ms=46_000, budget_s=budget_s),
        _event("lictor.scenario.green.v1", {"commit": "a" * 40, "attempt": 2}, "A-1"),
        _verify(("A-2", 1), lint_ms=3_000, acceptance_ms=67_000, budget_s=budget_s),
        _event("lictor.scenario.green.v1", {"commit": "b" * 40, "attempt": 1}, "A-2"),
        _event("lictor.run.finished.v1", {"exit_code": 0, "reason": "Todo en verde", **extra}),
    ]


def _report(tmp_path: Path, events: list[Event]) -> str:
    use_case = BuildReport(InMemoryEventLog(events))
    return use_case.execute(BuildReportRequest(project_root=tmp_path, run_id="run-1")).content


def _section(report: str, title: str) -> str:
    return report.split(f"## {title}\n")[1].split("\n## ", maxsplit=1)[0]


def test_the_report_counts_each_run_above_its_suite_budget_and_the_run_ends_well(
    tmp_path: Path,
) -> None:
    report = _report(tmp_path, _run(budget_s=60))

    assert "**Código de salida**: 0" in report
    budget = _section(report, "Presupuesto de la suite")
    assert "| acceptance | 60 s | 2 | 1 | 67 s |" in budget
    assert "| lint | 30 s | 3 | 1 | 41 s |" in budget
    summary = _section(report, "Resumen")
    assert "- **Por encima del presupuesto de la suite**: acceptance (1 de 2" in summary
    assert "lint (1 de 3, la más lenta 41 s de 30 s)" in summary


def test_the_pyramid_has_its_layers_scenarios_slowest_trend_and_time_in_tests(
    tmp_path: Path,
) -> None:
    report = _report(tmp_path, _run(budget_s=None))

    pyramid = _section(report, "Pirámide de tests")
    assert "| unit | 1 | 0,5 s | 0 |" in pyramid
    assert "| acceptance (arriba) | 2 | 60,0 s | 0 |" in pyramid
    assert "**Aceptación por escenario**: 2 escenarios, media 30,0 s." in pyramid
    assert "- A-1: 40,0 s" in pyramid
    assert "- `tests.unit::test_u` (unit): 0,5 s" in pyramid
    assert (
        "- **Tendencia en el run**: la aceptación tardaba 46 s con 0 verdes al empezar y "
        "1 min 7 s con 1 al terminar (2 ejecuciones)."
    ) in pyramid
    assert "- **Tiempo en tests**: verificación" in pyramid


def test_the_agents_runs_of_the_whole_acceptance_say_what_they_cost_by_role(
    tmp_path: Path,
) -> None:
    """Of the two acceptances the run verified with, 46 s and 67 s, the median is the lower."""
    call = _event(
        "lictor.agent.finished.v1",
        {
            "role": "implement",
            "attempt": 1,
            "turns": 9,
            "max_turns": 40,
            "whole_acceptance_runs": 3,
        },
        "A-1",
    )
    events = _run(budget_s=None)

    report = _report(tmp_path, [*events[:2], call, *events[2:]])

    turns = _section(report, "Turnos del agente")
    assert "| implementación | 1 | 9 | 40 | 0 | 0 | 0 | 0,00 $ | 3 (unos 2 min 18 s) | 0 |" in turns
    pyramid = _section(report, "Pirámide de tests")
    assert (
        "el agente corrió la aceptación entera 3 veces, unos 2 min 18 s por la mediana de la "
        "verificación (estimado)."
    ) in pyramid


def test_failed_attempts_say_the_seconds_of_verification_they_paid(tmp_path: Path) -> None:
    report = _report(tmp_path, _run(budget_s=None))

    assert "- **lint**: 1 (2 s de verificación)" in _section(report, "Intentos fallidos por nivel")


def test_without_any_budget_the_report_says_so_and_the_summary_doesnt(tmp_path: Path) -> None:
    report = _report(tmp_path, _run(budget_s=None))

    assert "Ningún control tiene presupuesto de la suite" in report
    assert "Por encima del presupuesto" not in report


def test_a_run_with_no_verification_accepted_says_it_has_no_pyramid(tmp_path: Path) -> None:
    events = [
        _event("lictor.run.started.v1", {}),
        _event("lictor.run.finished.v1", {"exit_code": 0, "reason": "Nada pendiente"}),
    ]

    pyramid = _section(_report(tmp_path, events), "Pirámide de tests")

    assert "Ninguna verificación aceptada" in pyramid
    assert "Tendencia" not in pyramid
