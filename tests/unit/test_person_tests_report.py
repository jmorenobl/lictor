"""What `report.md` tells of the person's tests that wait for a scenario (ADR-0026)."""

from lictor.application.person_tests_report import PersonTestsReport, second_run_line


def _waits(*cases: tuple[str, str, str]) -> dict[str, list[dict[str, str]]]:
    record: dict[str, list[dict[str, str]]] = {}
    for scenario, control, name in cases:
        record.setdefault(scenario, []).append(
            {"control": control, "classname": "tests.p", "name": name}
        )
    return record


def test_each_control_tells_what_still_waits_and_how_many_stopped_waiting() -> None:
    report = PersonTestsReport()
    report.started(
        {
            "person_waits": _waits(
                ("A", "personas", "t1"), ("B", "personas", "t2"), ("C", "arq", "t3")
            )
        }
    )
    report.finished(
        {"person_waits": _waits(("B", "personas", "t2")), "waited_at_end": {"C": "ausente"}}
    )

    assert report.lines(greens={"A"}) == [
        "- **arq**: ninguno sigue esperando; 1 caso dejó de esperar en esta ejecución.",
        "- **personas**: siguen esperando 1 caso a B; 1 caso dejó de esperar en esta ejecución.",
        "- **C**, al final: no se pidió afirmarlo; un test que lo esperaba no corrió, y ausente "
        "no es probado.",
    ]


def test_a_run_that_didnt_reach_its_end_tells_what_waited_at_its_start_but_the_greens() -> None:
    report = PersonTestsReport()
    report.started({"person_waits": _waits(("A", "personas", "t1"), ("B", "personas", "t2"))})
    report.finished({"exit_code": 0})

    assert report.lines(greens={"A"}) == [
        "- **personas**: siguen esperando 1 caso a B; 1 caso dejó de esperar en esta ejecución."
    ]
    assert PersonTestsReport().lines(greens=set()) == []


def test_a_second_run_tells_what_it_proved_and_what_it_held_and_why() -> None:
    report = PersonTestsReport()
    record = {
        "candidates": ["A", "B"],
        "held": {"B": "falla"},
        "passes": 2,
        "evidence": ".lictor/runs/r/w",
    }
    report.second_run("de X, intento 1", record)
    report.second_run("al sellar el driver", None)

    assert report.lines(greens=set()) == [
        "- Segunda pasada de X, intento 1: probó A; retuvo B (un test que lo espera falla); "
        "`.lictor/runs/r/w`."
    ]
    assert second_run_line("w", {"candidates": [], "held": {}}) == (
        "- Segunda pasada w: nada que probar."
    )
    assert second_run_line("w", {"candidates": "A", "held": {}}) is None
