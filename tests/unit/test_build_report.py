from dataclasses import replace
from pathlib import Path

import pytest

from lictor.application.ports import EventLog
from lictor.application.seal import hash_file, hash_tree
from lictor.application.usecases.build_report import (
    RETIRED_NOTE,
    BuildReport,
    BuildReportRequest,
)
from lictor.domain.assertion import UNATTENDED_NOTE, unattended_line
from lictor.domain.controls import CommandControl
from lictor.domain.declared_conflict import conflict_record, judge_declaration, read_declaration
from lictor.domain.driver_measures import (
    Crowded,
    DeclaredMeasure,
    DriverMeasures,
    InterfaceMeasure,
    RedMeasure,
    StubMeasure,
    measures_record,
)
from lictor.domain.gherkin_proof import GherkinFacts
from lictor.domain.given_effect import GivenFacts
from lictor.domain.harness_record import DENIALS_NOTE, declaration_record
from lictor.domain.line_span import LineSpan
from lictor.domain.model import Event, HarnessDeclaration, JournalDamage, StepCounts, StepValue
from lictor.domain.results import FIX_SCOPE_HINT
from lictor.domain.rewritten import Rewritten


class InMemoryEventLog(EventLog):
    def __init__(self, events: list[Event], damage: JournalDamage | None = None) -> None:
        self._events = events
        self.journal_damage = damage or JournalDamage()

    def append(self, event: Event) -> None:
        self._events.append(event)

    def events(self, run_id: str | None = None) -> list[Event]:
        if run_id is None:
            return list(self._events)
        return [e for e in self._events if e.runid == run_id]

    def damage(self) -> JournalDamage:
        return self.journal_damage


def test_build_report_generates_markdown_with_metrics(tmp_path: Path) -> None:
    events = [
        Event(
            id="1",
            type="lictor.run.started.v1",
            source="lictor/0.1.0",
            time="2026-10-30T10:00:00Z",
            runid="run-1",
            data={
                "lictor_version": "0.1.0",
                "cli_version": "claude-code 1.0.0",
                "profile": "python-uv@0.5",
                "config_hash": "cfg123",
            },
        ),
        Event(
            id="2",
            type="lictor.spec.loaded.v1",
            source="lictor/0.1.0",
            time="2026-10-30T10:00:01Z",
            runid="run-1",
            data={
                "scenario_count": 2,
                "scenarios": [
                    {
                        "id": "IVA-001",
                        "name": "IVA general",
                        "file": "features/iva.feature",
                        "line": 5,
                    },
                    {
                        "id": "IVA-002",
                        "name": "IVA reducido",
                        "file": "features/iva.feature",
                        "line": 10,
                    },
                ],
            },
        ),
        # An earlier attempt of IVA-001 that failed and got repeated (deduplication check)
        Event(
            id="3",
            type="lictor.agent.finished.v1",
            source="lictor/0.1.0",
            time="2026-10-30T10:00:10Z",
            runid="run-1",
            scenarioid="IVA-001",
            data={
                "role": "implement",
                "attempt": 1,
                "status": "ok",
                "model": "claude-3-5-sonnet",
                "prompt_sha": "sha_imp_1",
                "tokens": {"input": 100, "output": 50, "cache_read": 0, "cache_write": 0},
                "cost_usd": 0.001,
                "duration_ms": 1000,
            },
        ),
        Event(
            id="4",
            type="lictor.verify.finished.v2",
            source="lictor/0.1.0",
            time="2026-10-30T10:00:15Z",
            runid="run-1",
            scenarioid="IVA-001",
            data={
                "attempt": 1,
                "ok": True,
                "failed_at": None,
                "controls": {"unit": _executed(duration_ms=200)},
                "reverted_files": [],
            },
        ),
        Event(
            id="5",
            type="lictor.scenario.green.v1",
            source="lictor/0.1.0",
            time="2026-10-30T10:00:20Z",
            runid="run-1",
            scenarioid="IVA-001",
            data={"commit": "abc1234", "attempt": 2},
        ),
        # IVA-002 failed and quarantined
        Event(
            id="6",
            type="lictor.agent.finished.v1",
            source="lictor/0.1.0",
            time="2026-10-30T10:00:25Z",
            runid="run-1",
            scenarioid="IVA-002",
            data={
                "role": "implement",
                "attempt": 1,
                "status": "ok",
                "model": "claude-3-5-sonnet",
                "prompt_sha": "sha_imp_1",
                "tokens": {"input": 150, "output": 75, "cache_read": 0, "cache_write": 0},
                "cost_usd": 0.0015,
                "duration_ms": 1500,
            },
        ),
        Event(
            id="7",
            type="lictor.verify.finished.v2",
            source="lictor/0.1.0",
            time="2026-10-30T10:00:30Z",
            runid="run-1",
            scenarioid="IVA-002",
            data={
                "attempt": 1,
                "ok": False,
                "failed_at": "L1",
                "controls": {"lint": _executed(passed=False, duration_ms=50)},
                "reverted_files": [],
            },
        ),
        Event(
            id="8",
            type="lictor.scenario.quarantined.v1",
            source="lictor/0.1.0",
            time="2026-10-30T10:00:35Z",
            runid="run-1",
            scenarioid="IVA-002",
            data={"reason": "intentos agotados", "details": "SyntaxError in test"},
        ),
        Event(
            id="9",
            type="lictor.run.finished.v1",
            source="lictor/0.1.0",
            time="2026-10-30T10:00:40Z",
            runid="run-1",
            data={
                "exit_code": 30,
                "totals": {
                    "tokens": {"input": 250, "output": 125},
                    "cost_usd": 0.0025,
                    "agent_duration_ms": 2500,
                    "verify_duration_ms": 250,
                },
            },
        ),
    ]

    event_log = InMemoryEventLog(events)
    use_case = BuildReport(event_log=event_log)

    res = use_case.execute(BuildReportRequest(project_root=tmp_path, run_id="run-1"))

    assert res.report_path == tmp_path / ".lictor" / "report.md"
    assert res.report_path.is_file()

    md = res.report_path.read_text(encoding="utf-8")
    assert "IVA-001" in md
    assert "IVA-002" in md
    assert "| 2 |" in md
    assert "30" in md
    assert "abc1234" in md
    assert "intentos agotados" in md
    assert "SyntaxError in test" in md
    assert "Duración total" in md
    assert "claude-code 1.0.0" in md
    assert "sha_imp_1" in md


def _event(event_type: str, data: dict[str, object], scenario: str | None = None) -> Event:
    return Event(
        id=event_type,
        type=event_type,
        source="lictor/0.1.0",
        time="2026-10-31T10:00:00Z",
        runid="run-1",
        scenarioid=scenario,
        data=data,
    )


def _report(tmp_path: Path, events: list[Event]) -> str:
    use_case = BuildReport(InMemoryEventLog(events))
    return use_case.execute(BuildReportRequest(project_root=tmp_path, run_id="run-1")).content


def test_report_gives_the_reason_of_the_exit(tmp_path: Path) -> None:
    finished = _event("lictor.run.finished.v1", {"exit_code": 10, "reason": "Árbol sucio"})

    report = _report(tmp_path, [finished])

    assert "**Código de salida**: 10" in report
    assert "**Motivo**: Árbol sucio" in report


def test_report_says_how_long_each_red_check_took(tmp_path: Path) -> None:
    timing = {"duration_ms": 12_000, "phases": {"red": {"runs": 1, "duration_ms": 9_000}}}
    events = [
        _event("lictor.run.started.v1", {}),
        _event("lictor.driver.rejected.v1", {"attempt": 1, "reason": "no_llama", **timing}),
        _event("lictor.driver.sealed.v1", {"commit": "abc", **timing}),
    ]

    report = _report(tmp_path, events)

    assert "## Comprobaciones del rojo" in report
    assert "- intento 1, rechazado (no_llama): rojo en 12 s: aceptación 9 s" in report
    assert "- sellado: rojo en 12 s: aceptación 9 s" in report


def test_report_tells_an_interference_of_the_probe_at_the_end(tmp_path: Path) -> None:
    hit = {"runs": 3, "duration_ms": 1, "workers": 3, "interfered": True}
    calm = {**hit, "interfered": False}
    events = [
        _event("lictor.run.started.v1", {}),
        _event("lictor.assertion.batches.v1", {"step": "a/001", "phases": {"stubs": hit}}),
        _event("lictor.assertion.batches.v1", {"step": "a/002", "phases": {"interface": hit}}),
        _event("lictor.assertion.batches.v1", {"step": "a/003", "phases": {"stubs": calm}}),
    ]

    report = _report(tmp_path, events)

    assert report.count("- prueba del final: ⚠ las ejecuciones de los impostores") == 2
    assert "se pisaron (stubs)" in report
    assert "se pisaron (interfaz)" in report


def test_report_warns_of_the_runs_that_stepped_on_each_other(tmp_path: Path) -> None:
    """0.38.2: how many runs went at once, and an interference with the service it names."""
    interface = {"runs": 3, "duration_ms": 6_000, "workers": 3, "interfered": True}
    timing = {"duration_ms": 12_000, "phases": {"interface": {**interface, "service_down": "db"}}}
    events = [
        _event("lictor.run.started.v1", {}),
        _event("lictor.driver.sealed.v1", {"commit": "abc", **timing}),
    ]

    report = _report(tmp_path, events)

    assert "- sellado: rojo en 12 s: interfaz 6 s en 3 ejecuciones, 3 a la vez\n" in report
    assert (
        "  - ⚠ las ejecuciones de los impostores a la vez se pisaron (interfaz); el servicio 'db' "
        "no arrancó en una de ellas: se repitieron una a una, y el resto de la invocación va en "
        "serie." in report
    )


def test_a_report_without_timed_red_checks_says_so(tmp_path: Path) -> None:
    report = _report(tmp_path, [_event("lictor.driver.sealed.v1", {"commit": "abc"})])

    assert "- *Ninguna comprobación del rojo dice su duración.*" in report


def test_report_omits_the_reason_when_there_is_none(tmp_path: Path) -> None:
    assert "Motivo" not in _report(tmp_path, [_event("lictor.run.finished.v1", {"exit_code": 0})])


def test_report_gives_the_reason_of_a_stopped_run(tmp_path: Path) -> None:
    stopped = _event("lictor.run.stopped.v1", {"exit_code": 50, "reason": "Cuota agotada"})

    report = _report(tmp_path, [stopped])

    assert "**Código de salida**: 50" in report
    assert "**Motivo**: Cuota agotada" in report


_EXECUTED: dict[str, object] = {
    "outcome": "executed",
    "mode": "block",
    "exit_code": 0,
    "duration_ms": 0,
    "timed_out": False,
    "output_path": "r/x.log",
    "judgement": "judged",
    "passed": True,
    "reason": None,
    "score": None,
    "cases": {},
}


def _executed(
    *, passed: bool = True, output: str = "r/x.log", **fields: object
) -> dict[str, object]:
    """A control that ran and was judged, as `verify.finished.v2` records it."""
    failed = {} if passed else {"reason": "falló"}
    return {**_EXECUTED, "passed": passed, "output_path": output, **failed, **fields}


def _verify_event(controls: dict[str, object], **data: object) -> Event:
    return _event(
        "lictor.verify.finished.v2",
        {"attempt": 1, "ok": True, "controls": controls, **data},
        "IVA-001",
    )


def test_report_lists_measure_controls_with_result_and_output(tmp_path: Path) -> None:
    controls: dict[str, object] = {
        "mut": _executed(passed=False, mode="measure", exit_code=7, output="r/mut.log"),
        "cov": _executed(mode="measure", output="r/cov.log"),
        "lint": _executed(output="r/lint.log"),
    }

    report = _report(tmp_path, [_verify_event(controls)])

    section = report.split("## Controles en medición")[1].split("##")[0]
    assert "**mut** (IVA-001, intento 1): fallo, código 7, salida en `r/mut.log`" in section
    assert "**cov** (IVA-001, intento 1): correcto, código 0, salida en `r/cov.log`" in section
    assert "lint" not in section


def test_report_shows_the_mutation_score_beside_the_result(tmp_path: Path) -> None:
    score = {
        "killed": 923,
        "survived": 57,
        "timeout": 0,
        "no_tests": 0,
        "suspicious": 0,
        "segfault": 0,
        "skipped": 0,
        "total": 980,
        "percent": 100 * 923 / 980,
        "kind": "mutation",
    }
    controls: dict[str, object] = {
        "mutation": _executed(mode="measure", output="r/m.log", score=score),
        "odd": _executed(mode="measure", output="r/o.log", score={}),
        "bad": _executed(mode="measure", output="r/b.log", score={"x": 1}),
    }

    report = _report(tmp_path, [_verify_event(controls)])

    section = report.split("## Controles en medición")[1].split("##")[0]
    assert (
        "**mutation** (IVA-001, intento 1): correcto, 94,1 % (923 de 980 muertos; 57 vivos, "
        "0 por tiempo), código 0, salida en `r/m.log`"
    ) in section
    # A record whose score can't be read doesn't follow the schema: it isn't shown as if it did.
    assert "odd" not in section
    assert "bad" not in section


def test_report_shows_the_score_of_a_blocking_control(tmp_path: Path) -> None:
    score = {"killed": 3, "survived": 1, "total": 4, "percent": 75.0, "kind": "mutation"}
    controls: dict[str, object] = {
        "mutation": _executed(passed=False, score=score),
        "lint": _executed(),
    }

    report = _report(tmp_path, [_verify_event(controls)])

    section = report.split("## Puntuaciones")[1].split("##")[0]
    assert "**mutation** (IVA-001, intento 1): fallo, 75,0 % (3 de 4 muertos; 1 vivos" in section
    assert "lint" not in section
    assert "*Ningún control en medición.*" in report


def test_report_shows_the_coverage_score(tmp_path: Path) -> None:
    score = {
        "kind": "coverage",
        "covered_lines": 9,
        "num_statements": 10,
        "covered_branches": 1,
        "num_branches": 2,
        "percent": 100 * 10 / 12,
    }
    controls: dict[str, object] = {"coverage": _executed(mode="measure", score=score)}

    report = _report(tmp_path, [_verify_event(controls)])

    section = report.split("## Puntuaciones")[1].split("##")[0]
    assert "**coverage** (IVA-001, intento 1): correcto, 83,3 % (9 de 10 líneas, 1 de 2 ramas)" in (
        section
    )


_COVERAGE_SCORE = {
    "kind": "coverage",
    "covered_lines": 3,
    "num_statements": 4,
    "covered_branches": 0,
    "num_branches": 0,
    "percent": 75.0,
}


def _read(*, passed: bool = True, **fields: object) -> dict[str, object]:
    """A reader's verdict, as `verify.finished.v2` records it: no exit code, duration or log."""
    failed = {} if passed else {"reason": "Sin informe de cobertura"}
    return {
        "outcome": "read",
        "mode": "measure",
        "reads": "unit",
        "passed": passed,
        **failed,
        "score": None,
        **fields,
    }


def test_report_shows_a_reader_as_reading_its_control(tmp_path: Path) -> None:
    """ADR-0008, point 8: «lee unit», with its verdict and its score."""
    controls: dict[str, object] = {
        "unit": _executed(output="r/unit.log"),
        "coverage": _read(score=_COVERAGE_SCORE),
    }

    report = _report(tmp_path, [_verify_event(controls)])

    scores = report.split("## Puntuaciones")[1].split("##")[0]
    assert "- **coverage** (IVA-001, intento 1): lee unit, correcto, 75,0 % (3 de 4 líneas)\n" in (
        scores
    )
    measures = report.split("## Controles en medición")[1].split("##")[0]
    assert "**coverage** (IVA-001, intento 1): lee unit, correcto, 75,0 %" in measures
    assert "código" not in measures


def test_report_marks_a_score_read_from_a_failed_run(tmp_path: Path) -> None:
    controls: dict[str, object] = {
        "unit": _executed(passed=False, mode="measure", exit_code=1),
        "coverage": _read(score=_COVERAGE_SCORE),
    }

    report = _report(tmp_path, [_verify_event(controls)])

    scores = report.split("## Puntuaciones")[1].split("##")[0]
    assert "lee unit, correcto, 75,0 % (3 de 4 líneas) (de un unit fallido)" in scores


def test_report_shows_why_a_reader_failed(tmp_path: Path) -> None:
    controls: dict[str, object] = {"unit": _executed(), "coverage": _read(passed=False)}

    report = _report(tmp_path, [_verify_event(controls)])

    measures = report.split("## Controles en medición")[1].split("##")[0]
    assert "**coverage** (IVA-001, intento 1): lee unit, fallo: Sin informe de cobertura" in (
        measures
    )


def test_a_score_below_its_minimum_is_shown_once(tmp_path: Path) -> None:
    """The reason of a minimum not met carries the score: «Puntuaciones» doesn't repeat it."""
    reason = "La cobertura, 75,0 % (3 de 4 líneas), no llega al mínimo de 80 %"
    controls: dict[str, object] = {
        "unit": _executed(),
        "coverage": _read(passed=False, mode="block", reason=reason, score=_COVERAGE_SCORE),
    }

    report = _report(tmp_path, [_verify_event(controls)])

    scores = report.split("## Puntuaciones")[1].split("##")[0]
    assert scores.strip() == (
        "- **coverage** (IVA-001, intento 1): lee unit, fallo, 75,0 % (3 de 4 líneas)"
    )


def test_report_says_when_no_control_was_scored(tmp_path: Path) -> None:
    assert "*Ningún control registró puntuación.*" in _report(tmp_path, [_verify_event({})])


def test_report_says_when_nothing_was_measured(tmp_path: Path) -> None:
    assert "*Ningún control en medición.*" in _report(tmp_path, [_verify_event({})])


def _started(**data: object) -> Event:
    return _event("lictor.run.started.v1", {"lictor_version": "0.4.0", **data})


def test_report_lists_the_controls_only_check_runs_before_the_measures(tmp_path: Path) -> None:
    started = _started(
        check_controls=[
            {"id": "mutation", "level": "L5", "mode": "block", "min_score": 95.0},
            {"id": "audit", "level": "L4", "mode": "measure", "min_score": None},
            {"id": "cov", "level": "L4", "mode": "block", "min_score": 90.5},
            {"id": "raro", "level": "L4", "mode": "block", "min_score": True},
        ]
    )

    report = _report(tmp_path, [started, _verify_event({})])

    assert report.index("## Controles solo en `lictor check`") < report.index(
        "## Controles en medición"
    )
    section = report.split("## Controles solo en `lictor check`")[1].split("##")[0]
    assert "- **mutation** (L5, bloquea, mínimo 95 %)" in section
    assert "- **audit** (L4, mide)" in section
    assert "- **cov** (L4, bloquea, mínimo 90,5 %)" in section
    assert "- **raro** (L4, bloquea)" in section


def test_check_controls_are_not_skipped_controls(tmp_path: Path) -> None:
    started = _started(check_controls=[{"id": "mutation", "level": "L5", "mode": "block"}])

    report = _report(tmp_path, [started, _verify_event({})])

    assert "mutation" not in report.split("## Controles omitidos")[1].split("##")[0]


@pytest.mark.parametrize("data", [{}, {"check_controls": []}, {"check_controls": "roto"}])
def test_a_journal_without_check_controls_lists_none(
    tmp_path: Path, data: dict[str, object]
) -> None:
    report = _report(tmp_path, [_started(**data), _verify_event({})])

    section = report.split("## Controles solo en `lictor check`")[1].split("##")[0]
    assert "*Ninguno: todos los controles corren en cada intento.*" in section


def test_report_lists_every_attempt_with_its_error(tmp_path: Path) -> None:
    failed = _event(
        "lictor.verify.finished.v2",
        {"attempt": 1, "ok": False, "failed_at": "acceptance", "error_path": "r/error.txt"},
        "IVA-001",
    )
    passed = _event("lictor.verify.finished.v2", {"attempt": 2, "ok": True}, "IVA-001")

    report = _report(tmp_path, [failed, passed])

    section = report.split("## Verificaciones")[1].split("##")[0]
    assert "| IVA-001 | 1 | acceptance | `r/error.txt` |" in section
    assert "| IVA-001 | 2 | verde | - |" in section


def test_report_lists_rejected_drivers(tmp_path: Path) -> None:
    rejected = _event(
        "lictor.driver.rejected.v1",
        {"attempt": 1, "reason": "mapeo", "final": False, "error_path": "r/error.txt"},
    )

    report = _report(tmp_path, [rejected])

    section = report.split("## Drivers rechazados")[1].split("##")[0]
    assert "- Intento 1: mapeo (`r/error.txt`)" in section


def test_the_report_names_attempt_0_as_heads_driver_and_its_seal_without_a_commit(
    tmp_path: Path,
) -> None:
    """0.36.0: HEAD's driver judged with no agent call, rejected or sealed as it is."""
    timed = {"duration_ms": 9_000, "phases": {"red": {"runs": 1, "duration_ms": 9_000}}}
    rejected = _event(
        "lictor.driver.rejected.v1",
        {"attempt": 0, "reason": "mapeo", "final": False, "error_path": "r/e.txt", **timed},
    )
    sealed = _event(
        "lictor.driver.sealed.v1",
        {
            "attempt": 0,
            "commit": "a" * 40,
            "no_driver_commit": True,
            "public_names": None,
            "driver_changed": ["tests/acceptance/test_iva.py"],
            **timed,
        },
    )

    report = _report(tmp_path, [rejected, sealed])

    assert "- Driver de HEAD (sin agente): mapeo (`r/e.txt`)" in report
    checks = report.split("## Comprobaciones del rojo")[1].split("##")[0]
    assert "- driver de HEAD (sin agente), rechazado (mapeo):" in checks
    assert "- driver de HEAD (sin agente), sellado:" in checks
    section = report.split("## Interfaz que creó el driver")[1].split("##")[0]
    assert section.strip().splitlines() == [
        f"- Driver de HEAD (`{'a' * 12}`), sellado sin llamar a ningún agente: no tiene commit "
        "propio, y ninguna interfaz se le atribuye.",
        "- Ficheros del driver cambiados desde el último commit de un run: "
        "`tests/acceptance/test_iva.py`.",
    ]


def test_an_attempt_that_changed_nothing_is_never_told_as_heads_driver(tmp_path: Path) -> None:
    """Fable's review (M1): an agent was called, so no «sin llamar a ningún agente»."""
    sealed = _event(
        "lictor.driver.sealed.v1",
        {
            "attempt": 1,
            "commit": "a" * 40,
            "no_driver_commit": True,
            "public_names": None,
            "driver_changed": None,
        },
    )

    section = _report(tmp_path, [sealed]).split("## Interfaz que creó el driver")[1]

    assert section.split("##")[0].strip().splitlines() == [
        f"- El intento 1 no cambió nada; se selló el driver de HEAD (`{'a' * 12}`): no tiene "
        "commit propio, y ninguna interfaz se le atribuye."
    ]


def test_the_measures_of_attempt_0_are_headed_as_heads_driver(tmp_path: Path) -> None:
    """Fable's review (B2): attempt 0 is never «Intento 0»."""
    events = [
        _measured(0, ".lictor/runs/run-1/driver/000-red", _MEASURES),
        _measured(1, ".lictor/runs/run-1/driver/001-red", DriverMeasures(red={})),
    ]

    report = _report(tmp_path, events)

    assert "### Driver de HEAD (sin agente) (`.lictor/runs/run-1/driver/000-red`)" in report
    assert "### Intento 0" not in report


def test_a_seal_from_head_with_no_run_before_names_no_changed_file(tmp_path: Path) -> None:
    sealed = _event(
        "lictor.driver.sealed.v1",
        {
            "commit": "a" * 40,
            "no_driver_commit": True,
            "public_names": None,
            "driver_changed": None,
        },
    )

    section = _report(tmp_path, [sealed]).split("## Interfaz que creó el driver")[1]

    assert "Ficheros del driver cambiados" not in section.split("##")[0]


def test_report_says_when_no_driver_was_rejected(tmp_path: Path) -> None:
    assert "*Ningún driver rechazado.*" in _report(tmp_path, [])


def _verified(path: str, digest: str) -> Event:
    return Event(
        id="v",
        type="lictor.verify.finished.v2",
        source="lictor/0.1.0",
        time="2026-10-30T10:00:00Z",
        runid="run-1",
        scenarioid="IVA-001",
        data={"attempt": 1, "ok": True, "evidence": {"path": path, "hash": digest}},
    )


def _report(tmp_path: Path, events: list[Event]) -> str:
    use_case = BuildReport(event_log=InMemoryEventLog(events))
    return use_case.execute(BuildReportRequest(project_root=tmp_path, run_id="run-1")).content


def test_report_says_when_the_evidence_is_intact(tmp_path: Path) -> None:
    step = tmp_path / ".lictor" / "runs" / "paso"
    step.mkdir(parents=True)
    (step / "acceptance.log").write_text("ok", encoding="utf-8")

    report = _report(tmp_path, [_verified(".lictor/runs/paso", hash_tree(step))])

    assert "coincide con lo registrado" in report
    assert "Alterada" not in report


def test_report_names_evidence_changed_after_it_was_recorded(tmp_path: Path) -> None:
    step = tmp_path / ".lictor" / "runs" / "paso"
    step.mkdir(parents=True)
    log = step / "acceptance.log"
    log.write_text("ok", encoding="utf-8")
    digest = hash_tree(step)
    log.write_text("todo fue bien", encoding="utf-8")

    report = _report(tmp_path, [_verified(".lictor/runs/paso", digest)])

    assert "**Alterada tras registrarse**: `.lictor/runs/paso`" in report


def _agent_call(path: str, digest: str) -> Event:
    return Event(
        id="p1",
        type="lictor.agent.finished.v1",
        source="lictor",
        time="2026-10-30T10:00:00Z",
        runid="run-1",
        scenarioid="IVA-001",
        data={"role": "implement", "attempt": 1, "prompt": {"path": path, "hash": digest}},
    )


def test_report_names_a_prompt_changed_after_the_call(tmp_path: Path) -> None:
    prompt = tmp_path / ".lictor" / "runs" / "run-1" / "IVA-001" / "001-implement.prompt.md"
    prompt.parent.mkdir(parents=True)
    prompt.write_text("Objetivo: que pase el escenario IVA-001.", encoding="utf-8")
    path = prompt.relative_to(tmp_path).as_posix()
    digest = hash_file(prompt)

    assert "Alterada" not in _report(tmp_path, [_agent_call(path, digest)])

    prompt.write_text("Objetivo: cualquier cosa.", encoding="utf-8")
    assert f"- **Alterada tras registrarse**: `{path}`" in _report(
        tmp_path, [_agent_call(path, digest)]
    )
    prompt.unlink()
    assert f"- **Alterada tras registrarse**: `{path}`" in _report(
        tmp_path, [_agent_call(path, digest)]
    )


def test_report_names_evidence_that_is_gone(tmp_path: Path) -> None:
    report = _report(tmp_path, [_verified(".lictor/runs/borrado", "sha256:x")])

    assert "`.lictor/runs/borrado`" in report


def test_report_says_when_no_journal_line_was_discarded(tmp_path: Path) -> None:
    assert "Ninguna línea descartada" in _report(tmp_path, [])


def test_report_counts_discarded_lines_by_kind(tmp_path: Path) -> None:
    log = InMemoryEventLog([], JournalDamage(corrupt=2, foreign=5))
    use_case = BuildReport(event_log=log)

    report = use_case.execute(BuildReportRequest(project_root=tmp_path, run_id="run-1")).content

    assert "**Líneas descartadas**: 7" in report
    assert "(escritura cortada o edición): 2" in report
    assert "(forjadas): 5" in report


def test_report_lists_skipped_controls_with_the_reason(tmp_path: Path) -> None:
    controls: dict[str, object] = {
        "unit": {"outcome": "skipped", "mode": "block", "reason": "no existe tests/unit"},
        "lint": _executed(),
    }

    report = _report(tmp_path, [_verify_event(controls)])

    section = report.split("## Controles omitidos")[1].split("##")[0]
    assert "- **unit** (IVA-001, intento 1): no existe tests/unit" in section
    assert "lint" not in section


def test_report_counts_the_skipped_cases_of_each_control_in_its_last_verification(
    tmp_path: Path,
) -> None:
    """S33: a skipped test never fails, so the report says which ones a control left skipped."""
    first = _executed(cases={"passed": 1, "skipped": 3})
    last = _executed(
        cases={"passed": 2, "skipped": 12},
        skipped_cases=[
            {"name": "test_prestamo", "reason": "no existe todavía"},
            {"name": "test_prorroga", "reason": None},
        ],
    )
    events = [
        _verify_event({"person": first, "lint": _executed()}),
        _verify_event({"person": last}, attempt=2),
    ]

    section = _report(tmp_path, events).split("## Casos omitidos")[1].split("\n## ")[0]

    assert "- **person** (IVA-001, intento 2): 12 casos omitidos" in section
    assert "  - test_prestamo: no existe todavía" in section
    assert "  - test_prorroga\n" in section
    assert "  - y 10 más" in section
    assert "intento 1" not in section
    assert "lint" not in section


def test_report_says_when_no_case_was_skipped(tmp_path: Path) -> None:
    report = _report(tmp_path, [_verify_event({"lint": _executed()})])

    assert "- *Ningún caso omitido.*" in report.split("## Casos omitidos")[1]


def test_report_tells_a_control_that_tampered_from_one_that_failed(tmp_path: Path) -> None:
    """ADR-0009: a result with no verdict is no failure of the control."""
    tampered = {**_executed(mode="measure"), "judgement": "unjudged", "changes": ["seal.json"]}
    for key in ("passed", "reason", "score", "cases"):
        tampered.pop(key)
    removed = {"outcome": "not_executed", "mode": "measure", "reason": "borró tests/unit"}

    report = _report(tmp_path, [_verify_event({"mut": tampered, "unit": removed})])

    section = report.split("## Controles en medición")[1].split("##")[0]
    assert "**mut** (IVA-001, intento 1): manipuló el estado; sin veredicto, código 0" in section
    assert "**unit** (IVA-001, intento 1): fallo, no se ejecutó: borró tests/unit" in section


def test_a_verification_of_an_earlier_version_is_counted_and_not_read(tmp_path: Path) -> None:
    older = _event(
        "lictor.verify.finished.v1",
        {"attempt": 1, "ok": False, "failed_at": "L1", "control_durations": {"lint": 9}},
        "IVA-001",
    )

    report = _report(tmp_path, [older])

    assert "De una versión anterior, sin interpretar: 1" in report
    assert "| IVA-001 | 1 |" not in report


def test_report_says_when_no_control_was_skipped(tmp_path: Path) -> None:
    assert "*Ningún control omitido.*" in _report(tmp_path, [_verify_event({})])


def test_report_lists_reopened_and_reregistered_scenarios(tmp_path: Path) -> None:
    loaded = _event("lictor.spec.loaded.v1", {"scenarios": [{"id": "IVA-001", "name": "General"}]})
    reopened = _event("lictor.scenario.reopened.v1", {"commit": "a" * 40}, "IVA-001")
    again = _event("lictor.scenario.reregistered.v1", {"commit": "b" * 40}, "IVA-001")

    report = _report(tmp_path, [loaded, reopened, again])

    section = report.split("## Escenarios reabiertos")[1].split("##")[0]
    assert f"- **IVA-001**: su especificación cambió desde el verde de `{'a' * 12}`" in section
    section = report.split("## Verdes registrados de nuevo")[1].split("##")[0]
    assert (
        "- **IVA-001**: sigue pasando con la especificación nueva; "
        f"registrado sin agente en `{'b' * 12}`" in section
    )
    assert "| IVA-001 | General | verde | - | - |" in report


def test_report_says_when_nothing_was_reopened_or_reregistered(tmp_path: Path) -> None:
    report = _report(tmp_path, [])
    assert "*Ningún escenario reabierto.*" in report
    assert "*Ningún verde registrado de nuevo.*" in report


def test_report_lists_collateral_greens(tmp_path: Path) -> None:
    """0.36.0: each names the commit that turned it green and its scenario, or its refactor."""
    ids = ["IVA-001", "IVA-002", "IVA-003"]
    loaded = _event("lictor.spec.loaded.v1", {"scenarios": [{"id": i, "name": "R"} for i in ids]})
    green = _event(
        "lictor.scenario.green.v1",
        {
            "commit": "c" * 40,
            "attempt": 0,
            "collateral": True,
            "origin": {"kind": "implementation", "commit": "db4787d" + "0" * 33, "scenario": "X-1"},
        },
        "IVA-002",
    )
    after_refactor = _event(
        "lictor.scenario.green.v1",
        {
            "commit": "e" * 40,
            "collateral": True,
            "origin": {"kind": "refactor", "commit": "f" * 40, "scenario": "X-1"},
        },
        "IVA-003",
    )

    report = _report(tmp_path, [loaded, green, after_refactor])

    section = report.split("## Verdes colaterales")[1].split("##")[0]
    assert (
        f"- **IVA-002**: en verde por db4787d, de X-1, sin llamar al agente; registrado en "
        f"`{'c' * 12}`"
    ) in section
    assert (
        f"- **IVA-003**: en verde por fffffff, del refactor de X-1, sin llamar al agente; "
        f"registrado en `{'e' * 12}`"
    ) in section
    assert f"| IVA-002 | R | verde (colateral) | - | - | - | - | - | - | - | {'c' * 12} |" in report
    assert "*Ningún verde colateral.*" in _report(tmp_path, [])


def test_collateral_greens_are_listed_by_id_not_by_commit(tmp_path: Path) -> None:
    """F38: DNI-024 went green in an earlier commit than DNI-005 and was listed first."""
    ids = ["DNI-024", "DNI-005", "DNI-014"]
    loaded = _event("lictor.spec.loaded.v1", {"scenarios": [{"id": i, "name": i} for i in ids]})
    greens = [
        _event("lictor.scenario.green.v1", {"commit": "c" * 40, "collateral": True}, sid)
        for sid in ids
    ]

    section = _report(tmp_path, [loaded, *greens]).split("## Verdes colaterales")[1].split("##")[0]

    listed = [line.split("**")[1] for line in section.splitlines() if line.startswith("- **")]
    assert listed == ["DNI-005", "DNI-014", "DNI-024"]


def test_a_green_the_code_met_before_the_run_is_no_collateral(tmp_path: Path) -> None:
    """0.36.0: a sealed driver's test passing at the red check is no sibling's work."""
    loaded = _event("lictor.spec.loaded.v1", {"scenarios": [{"id": "IVA-002", "name": "R"}]})
    green = _event(
        "lictor.scenario.green.v1",
        {
            "commit": "c" * 40,
            "collateral": True,
            "origin": {"kind": "before_run", "commit": "a" * 40},
        },
        "IVA-002",
    )

    report = _report(tmp_path, [loaded, green])

    assert "*Ningún verde colateral.*" in _section(report, "Verdes colaterales")
    assert _section(report, "Ya se cumplían") == (
        "- **IVA-002**: ya se cumplía antes del run: el test del driver sellado ya pasaba en "
        f"`{'a' * 12}`, y se registró sin llamar al agente en `{'c' * 12}`"
    )
    assert "| IVA-002 | R | verde (ya se cumplía) |" in report


def _verification(path: str, ok: bool, failed_at: str | None = None) -> Event:
    return _event(
        "lictor.verify.finished.v2",
        {"attempt": 1, "ok": ok, "failed_at": failed_at, "evidence": {"path": path, "hash": "h"}},
        "IVA-001",
    )


def test_a_verification_repeated_in_the_same_attempt_shows_twice_in_one_attempt(
    tmp_path: Path,
) -> None:
    loaded = _event("lictor.spec.loaded.v1", {"scenarios": [{"id": "IVA-001", "name": "General"}]})
    first = _verification("r/IVA-001/001-verify", False, "L1")
    again = _verification("r/IVA-001/001-verify-r1", True)
    call = _event("lictor.agent.finished.v1", {"role": "implement", "attempt": 1}, "IVA-001")

    report = _report(tmp_path, [loaded, call, first, again])

    rows = report.split("## Verificaciones")[1].split("##")[0]
    assert "| IVA-001 | 1 | L1 | - |" in rows
    assert "| IVA-001 | 1 | verde | - |" in rows
    assert "| IVA-001 | General |" in report
    assert report.split("| IVA-001 | General |")[1].split("|")[3].strip() == "1"


def test_an_event_repeated_by_a_resumed_node_counts_once(tmp_path: Path) -> None:
    same = _verification("r/IVA-001/001-verify", True)

    report = _report(tmp_path, [same, same])

    rows = report.split("## Verificaciones")[1].split("##")[0]
    assert rows.count("| IVA-001 | 1 | verde | - |") == 1


def _pruned(runs: list[str], keep: int = 3) -> Event:
    return Event(
        id="p",
        type="lictor.runs.pruned.v1",
        source="lictor/0.1.0",
        time="2026-11-04T09:00:00Z",
        runid="run-9",
        data={"pruned": runs, "keep_runs": keep},
    )


def test_evidence_of_a_retired_run_is_retired_not_altered(tmp_path: Path) -> None:
    report = _report(
        tmp_path, [_verified(".lictor/runs/run-1/IVA-001/001-verify", "x"), _pruned(["run-1"])]
    )

    assert "Alterada" not in report
    assert (
        "La evidencia de la ejecución run-1 se retiró el 2026-11-04T09:00:00Z al conservar las "
        "3 más recientes" in report
    )
    assert "coincide con lo registrado" not in report


def test_a_step_that_differs_in_a_retired_run_is_still_altered(tmp_path: Path) -> None:
    step = tmp_path / ".lictor" / "runs" / "run-1" / "IVA-001" / "001-verify"
    step.mkdir(parents=True)
    (step / "acceptance.log").write_text("cambiado", encoding="utf-8")
    path = ".lictor/runs/run-1/IVA-001/001-verify"

    report = _report(tmp_path, [_verified(path, "otro"), _pruned(["run-1"])])

    assert f"- **Alterada tras registrarse**: `{path}`" in report


def test_a_step_missing_from_a_run_that_wasnt_retired_is_altered(tmp_path: Path) -> None:
    path = ".lictor/runs/run-1/IVA-001/001-verify"

    report = _report(tmp_path, [_verified(path, "x"), _pruned(["run-0"])])

    assert f"- **Alterada tras registrarse**: `{path}`" in report
    assert "se retiró" not in report


def test_evidence_outside_runs_is_never_taken_for_retired(tmp_path: Path) -> None:
    report = _report(tmp_path, [_verified("otra/run-1/paso", "x"), _pruned(["run-1"])])

    assert "- **Alterada tras registrarse**: `otra/run-1/paso`" in report


def _denied(scenario: str | None, denials: list[dict[str, str]]) -> Event:
    return Event(
        id="d1",
        type="lictor.agent.denied.v1",
        source="lictor",
        time="2026-10-30T10:00:00Z",
        runid="run-1",
        scenarioid=scenario,
        data={
            "role": "implement" if scenario else "driver",
            "attempt": 1,
            "denials": denials,
        },
    )


def test_report_lists_what_the_backend_denied_the_agent(tmp_path: Path) -> None:
    heredoc = "python3 - <<'E'\n" + "x = 1\n" * 3 + "E"
    events = [
        _denied("IVA-001", [{"tool": "Bash", "target": "sed -i s/a/b/ src/`x`.py"}]),
        _denied(None, [{"tool": "Bash", "target": heredoc}, {"tool": "Write", "target": ""}]),
    ]

    lines = _report(tmp_path, events).splitlines()

    start = lines.index("## Denegaciones")
    assert lines[start + 1 : start + 4] == [
        "- **IVA-001, intento 1**: Bash `sed -i s/a/b/ src/'x'.py`",
        "- **driver, intento 1**: Bash `python3 - <<'E'…`",
        "- **driver, intento 1**: Write",
    ]
    assert lines[start + 4 : start + 6] == ["", DENIALS_NOTE]
    assert "no las abre ninguna regla" in DENIALS_NOTE


def test_report_says_when_nothing_was_denied(tmp_path: Path) -> None:
    report = _report(tmp_path, [])

    assert "- *El backend no denegó nada al agente.*" in report
    assert DENIALS_NOTE not in report


def test_report_cuts_a_long_denied_command(tmp_path: Path) -> None:
    report = _report(tmp_path, [_denied("IVA-001", [{"tool": "Bash", "target": "a" * 200}])])

    assert f"Bash `{'a' * 120}…`" in report
    assert "a" * 121 not in report


def _call(scenario: str | None, attempt: int, cost: float, tokens: dict[str, int]) -> Event:
    return Event(
        id=f"call-{scenario}-{attempt}",
        type="lictor.agent.finished.v1",
        source="lictor/0.2.0",
        time="2026-11-06T10:00:00Z",
        runid="run-1",
        scenarioid=scenario,
        data={
            "role": "implement" if scenario else "driver",
            "attempt": attempt,
            "tokens": tokens,
            "cost_usd": cost,
            "duration_ms": 61_000,
        },
    )


def _timed(event: Event, time: str) -> Event:
    return Event(
        id=event.id,
        type=event.type,
        source=event.source,
        time=time,
        runid=event.runid,
        scenarioid=event.scenarioid,
        data=event.data,
    )


def _summary_run() -> list[Event]:
    loaded = _event(
        "lictor.spec.loaded.v1",
        {"scenarios": [{"id": "IVA-001", "name": "General"}, {"id": "IVA-002", "name": "R"}]},
    )
    tokens = {"input": 8, "output": 1783, "cache_read": 40_000, "cache_write": 2000}
    return [
        _timed(
            _event("lictor.run.started.v1", {"lictor_version": "0.2.0"}), "2026-11-06T10:00:00Z"
        ),
        loaded,
        _call(None, 1, 0.072, tokens),
        _event("lictor.driver.sealed.v1", {"commit": "d" * 40}),
        _call("IVA-001", 1, 0.05, tokens),
        _event(
            "lictor.verify.finished.v2",
            {"attempt": 1, "ok": True, "controls": {"unit": _executed(duration_ms=4000)}},
            "IVA-001",
        ),
        _event("lictor.scenario.green.v1", {"commit": "a" * 40, "attempt": 1}, "IVA-001"),
        _event("lictor.scenario.green.v1", {"commit": "b" * 40, "collateral": True}, "IVA-002"),
        _timed(
            _event("lictor.run.finished.v1", {"exit_code": 0, "totals": {}}),
            "2026-11-06T10:02:07Z",
        ),
    ]


def _with_conflict(event: Event, text: str, pending: set[str]) -> Event:
    role = "implement" if event.scenarioid else "driver"
    conflict = judge_declaration(
        read_declaration(text), role=role, pending=pending, driver_roots=()
    )
    return replace(event, data={**event.data, "conflict": conflict_record(conflict)})


def test_report_tells_the_conflict_the_driver_was_sealed_with(tmp_path: Path) -> None:
    """N1: phase 10's report never said «conflict»; the run ended with 0 all the same."""
    declared = '{"scenarios": ["IVA-001", "IVA-002"], "reason": "IVA-002 ya fija el tipo"}'
    events = _summary_run()
    events[2] = _with_conflict(events[2], declared, {"IVA-001"})
    events[3] = _with_conflict(events[3], declared, {"IVA-001"})

    report = _report(tmp_path, events)

    summary = report.split("## Resumen")[1].split("\n## ")[0]
    assert (
        "- **Conflicto del driver**: en IVA-001 (con IVA-002): IVA-002 ya fija el tipo; se selló "
        "igual"
    ) in summary
    section = report.split("## Conflictos declarados")[1].split("\n## ")[0]
    assert section.strip() == (
        "- **driver**, intento 1 (escenarios): conflicto en IVA-001 (con IVA-002): IVA-002 ya "
        "fija el tipo. Destino: sellado igual."
    )
    assert report.index("## Conflictos declarados") < report.index("## Escenarios")
    assert "| IVA-001 | General | verde (conflicto declarado) |" in report
    assert "| IVA-002 | R | verde (colateral) |" in report


def test_report_without_declarations_has_no_section_of_them(tmp_path: Path) -> None:
    report = _report(tmp_path, _summary_run())

    assert "Conflictos declarados" not in report
    assert "Conflicto del driver" not in report


def test_report_gives_the_calls_and_cost_of_the_whole_run(tmp_path: Path) -> None:
    report = _report(tmp_path, _summary_run())

    # S24: the split adds up to the total, the implementer's calls included.
    assert "- **Llamadas al agente**: 2 (driver: 1, implementación: 1)" in report
    assert "- **Coste total**: 0,1220 $" in report
    assert "- **Duración total**: 2 min 7 s (agente 2 min 2 s, verificación 4 s)" in report


def _driver_call(raw: str, status: str, cost: float) -> Event:
    call = _call(None, 0, cost, {"input": 1, "output": 1})
    return Event(
        id=f"call-{raw}",
        type=call.type,
        source=call.source,
        time=call.time,
        runid=call.runid,
        scenarioid=None,
        data={**call.data, "status": status, "raw": raw},
    )


def test_report_counts_every_call_that_kept_its_attempt(tmp_path: Path) -> None:
    """S41: two calls of the same attempt are two calls, not one event repeated."""
    events = [
        _driver_call(".lictor/runs/r/driver/a.jsonl", "rate_limited", 0.25),
        _driver_call(".lictor/runs/r/driver/b.jsonl", "rate_limited", 0.5),
    ]

    report = _report(tmp_path, events)

    assert "- **Llamadas al agente**: 2 (driver: 2)" in report
    assert "- **Coste total**: 0,7500 $" in report


def test_report_counts_apart_the_calls_that_never_started(tmp_path: Path) -> None:
    events = [
        _driver_call(".lictor/runs/r/driver/a.jsonl", "not_started", 0.0),
        _driver_call(".lictor/runs/r/driver/b.jsonl", "not_started", 0.0),
        _driver_call(".lictor/runs/r/driver/c.jsonl", "ok", 0.5),
    ]

    report = _report(tmp_path, events)

    assert "- **Llamadas al agente**: 1 (driver: 1), más 2 que no arrancaron" in report


_BEFORE_RUN = {"kind": "before_run", "commit": "a" * 40}


def test_report_tells_each_feature_file_what_was_implemented_and_what_came_along(
    tmp_path: Path,
) -> None:
    """S53: the first scenario of a file built nearly all of it; the rest came as collaterals."""
    scenarios = [
        {"id": "A-001", "name": "Base", "file": "features/a.feature"},
        {"id": "A-002", "name": "Dos", "file": "features/a.feature"},
        {"id": "A-003", "name": "Tres", "file": "features/a.feature"},
        {"id": "B-001", "name": "Otra", "file": "features/b.feature"},
        *({"id": f"C-00{n}", "name": "C", "file": "features/c.feature"} for n in (1, 2, 3)),
        {
            "id": "V-001",
            "name": "Vieja",
            "file": "features/v.feature",
            "green": {"commit": "e" * 40, "by_lictor": True},
        },
    ]
    tokens = {"input": 1, "output": 1}
    events = [
        _event("lictor.spec.loaded.v1", {"scenarios": scenarios}),
        _call("A-001", 1, 0.5, tokens),
        _event("lictor.scenario.green.v1", {"commit": "a" * 40, "attempt": 1}, "A-001"),
        _event("lictor.scenario.green.v1", {"commit": "b" * 40, "collateral": True}, "A-002"),
        _event("lictor.scenario.green.v1", {"commit": "c" * 40, "collateral": True}, "A-003"),
        _call("B-001", 1, 0.25, tokens),
        _event("lictor.scenario.green.v1", {"commit": "d" * 40, "attempt": 1}, "C-001"),
        # The code met these before the run (0.36.0): no sibling's work, no warning.
        *(
            _event(
                "lictor.scenario.green.v1",
                {"commit": "f" * 40, "collateral": True, "origin": _BEFORE_RUN},
                sid,
            )
            for sid in ("C-002", "C-003")
        ),
    ]

    section = _report(tmp_path, events).split("## Por fichero")[1].split("\n## ")[0]

    assert "| features/a.feature | 1 | 2 | 0 | 0 | 0 | 0,5000 $ |" in section
    assert "| features/b.feature | 0 | 0 | 0 | 0 | 1 | 0,2500 $ |" in section
    assert "| features/c.feature | 1 | 0 | 2 | 0 | 0 | 0,0000 $ |" in section
    assert "features/c.feature: " not in section
    assert "v.feature" not in section
    assert (
        "⚠ features/a.feature: 2 de sus 3 escenarios salieron en verde colateral tras el "
        "primero, sin rojo ni refactor propios."
    ) in section
    assert "- **Coste por escenario implementado**: 0,3750 $" in section  # 0,75 $ over 2


def test_report_has_a_row_for_the_driver_and_one_for_the_total(tmp_path: Path) -> None:
    report = _report(tmp_path, _summary_run())

    assert (
        "| driver | Driver de aceptación | sellado | - | 1 | 1 | 42008 / 1783 | 0,0720 $ "
        f"| 1 min 1 s | - | {'d' * 12} |"
    ) in report
    assert (
        f"| IVA-001 | General | verde | - | 1 | 1 | 42008 / 1783 | 0,0500 $ | 1 min 1 s | 4 s "
        f"| {'a' * 12} |"
    ) in report
    assert "| **Total** | | | | | 2 | 84016 / 3566 | 0,1220 $ | 2 min 2 s | 4 s | |" in report
    assert "La entrada incluye la caché" in report
    assert "a" * 13 not in report


def test_report_names_statuses_in_spanish(tmp_path: Path) -> None:
    loaded = _event(
        "lictor.spec.loaded.v1",
        {"scenarios": [{"id": "IVA-001", "name": "General"}, {"id": "IVA-002", "name": "R"}]},
    )
    quarantined = _event("lictor.scenario.quarantined.v1", {"reason": "x"}, "IVA-002")

    report = _report(tmp_path, [loaded, quarantined])

    assert "| IVA-001 | General | pendiente |" in report
    assert "| IVA-002 | R | en cuarentena |" in report
    assert "| green |" not in report
    assert "| driver |" not in report  # a run that never called the driver has no row for it


def test_a_sealed_driver_that_was_only_checked_says_so(tmp_path: Path) -> None:
    report = _report(tmp_path, [_event("lictor.driver.checked.v1", {"attempt": 1})])

    assert (
        "| driver | Driver de aceptación | comprobado | - | - | - | - | - | - | - | - |" in report
    )


def test_a_driver_rejected_for_good_says_so(tmp_path: Path) -> None:
    rejected = _event(
        "lictor.driver.rejected.v1",
        {"attempt": 2, "reason": "sin_prueba", "final": True, "error_path": "e"},
    )

    report = _report(tmp_path, [_call(None, 2, 0.01, {}), rejected])

    assert "| driver | Driver de aceptación | rechazado | - | 2 | 1 |" in report


def test_each_run_keeps_a_copy_of_its_report(tmp_path: Path) -> None:
    """`report.md` is overwritten by every run; the copy lets two runs be compared (F03)."""
    first = Event(
        id="1",
        source="lictor/test",
        type="lictor.run.started.v1",
        time="2026-11-10T10:00:00Z",
        runid="run-1",
        data={},
    )
    second = Event(
        id="2",
        source="lictor/test",
        type="lictor.run.started.v1",
        time="2026-11-10T11:00:00Z",
        runid="run-2",
        data={},
    )
    use_case = BuildReport(event_log=InMemoryEventLog([first, second]))

    one = use_case.execute(BuildReportRequest(project_root=tmp_path, run_id="run-1"))
    two = use_case.execute(BuildReportRequest(project_root=tmp_path, run_id="run-2"))

    runs = tmp_path / ".lictor" / "runs"
    assert (runs / "run-1" / "report.md").read_text(encoding="utf-8") == one.content
    assert (runs / "run-2" / "report.md").read_text(encoding="utf-8") == two.content
    assert two.report_path.read_text(encoding="utf-8") == two.content
    assert one.content != two.content


# The refactor after each implemented green (ADR-0010): its own column, row and section.


def _refactor_run(outcome: str, failed_at: str | None = None) -> list[Event]:
    tokens = {"input": 1, "output": 2, "cache_read": 0, "cache_write": 0}
    refactor_call = _call("IVA-001", 1, 0.03, tokens)
    refactor_call = Event(
        id="refactor-call",
        type=refactor_call.type,
        source=refactor_call.source,
        time=refactor_call.time,
        runid=refactor_call.runid,
        scenarioid="IVA-001",
        data={**refactor_call.data, "role": "refactor", "duration_ms": 2000},
    )
    refactor_verify = _event(
        "lictor.verify.finished.v2",
        {
            "role": "refactor",
            "attempt": 1,
            "ok": failed_at is None,
            "failed_at": failed_at,
            "controls": {"unit": _executed(duration_ms=3000)},
        },
        "IVA-001",
    )
    refactored = _event(
        "lictor.scenario.refactored.v1",
        {
            "outcome": outcome,
            "attempt": 1,
            "commit": "e" * 40 if outcome == "applied" else None,
            "failed_at": failed_at,
            "collateral": [],
        },
        "IVA-001",
    )
    run = _summary_run()
    return [*run[:-1], refactor_call, refactor_verify, refactored, run[-1]]


def test_the_implementers_call_and_the_refactors_are_both_kept(tmp_path: Path) -> None:
    """Same scenario and attempt: only the role tells them apart, and both count."""
    report = _report(tmp_path, _refactor_run("applied"))

    assert "- **Llamadas al agente**: 3 (driver: 1, implementación: 1, refactor: 1)" in report
    assert "- **Coste total**: 0,1520 $" in report


def test_the_scenario_row_keeps_its_own_spend_and_says_how_its_refactor_ended(
    tmp_path: Path,
) -> None:
    report = _report(tmp_path, _refactor_run("applied"))

    assert (
        f"| IVA-001 | General | verde | aplicado | 1 | 1 | 42008 / 1783 | 0,0500 $ | 1 min 1 s "
        f"| 4 s | {'a' * 12} |"
    ) in report
    assert (
        "| refactor | Todos los refactors | - | - | - | 1 | 1 / 2 | 0,0300 $ | 2 s | 3 s | - |"
        in (report)
    )
    section = report.split("## Refactors")[1].split("##")[0]
    assert f"- **IVA-001**: aplicado en `{'e' * 12}`; 1 llamada, 0,0300 $, 5 s" in section


def test_a_discarded_refactor_names_where_it_failed_and_costs_no_attempt(tmp_path: Path) -> None:
    report = _report(tmp_path, _refactor_run("discarded", "L0-regresión"))

    assert "| IVA-001 | General | verde | descartado (L0-regresión) | 1 |" in report
    assert "- **IVA-001**: descartado (L0-regresión); 1 llamada" in report
    levels = report.split("## Intentos fallidos por nivel")[1].split("##")[0]
    assert "L0-regresión" not in levels
    assert "| IVA-001 | 1 (refactor) | L0-regresión |" in report


def test_a_refactor_says_what_it_rewrote_that_its_scenario_didnt_write(tmp_path: Path) -> None:
    """S63, S43, S88: nothing is discarded for it; the review knows where to look."""
    run = _refactor_run("applied")
    refactored = run[-2]
    rewritten = {
        "base": "b" * 40,
        "ref": None,
        "prior": {"src/prestamos.py": [[9, 12], [20, 20]]},
        "prior_driver": {},
        "driver": {"src/tarifas.py": [[2, 2]]},
        "work": {"src/prestamos.py": [[30, 31]]},
    }
    added = {"names": ["p.plazo"], "modules": ["src/p/ayudas.py"]}
    data = {**refactored.data, "rewritten": rewritten, "added": added}
    run[-2] = replace(refactored, data=data)

    section = _report(tmp_path, run).split("## Refactors")[1].split("##")[0]

    assert (
        "  - Nombres públicos nuevos: `p.plazo`\n  - Módulos nuevos: `src/p/ayudas.py`" in section
    )

    assert (
        f"  - Reescribió código anterior a este run (base `{'b' * 12}`): "
        "`src/prestamos.py` 9-12, 20"
    ) in section
    assert "  - Reescribió líneas del driver: `src/tarifas.py` 2" in section
    assert "  - Reescribió 2 líneas escritas antes en este run" in section


def _skipped_run(data: dict[str, object]) -> list[Event]:
    """A run whose refactor was never called: no agent call, no verification."""
    refactored = _event(
        "lictor.scenario.refactored.v1",
        {
            "outcome": "skipped",
            "attempt": 1,
            "commit": None,
            "failed_at": None,
            "collateral": [],
            **data,
        },
        "IVA-001",
    )
    run = _summary_run()
    return [*run[:-1], refactored, run[-1]]


def test_a_skipped_refactor_says_why_and_costs_nothing(tmp_path: Path) -> None:
    """Amendment of 0.31.0 of ADR-0010: no call when there is nothing to ask."""
    report = _report(
        tmp_path,
        _skipped_run({"skipped": "no_findings", "outside": {"functions": 2, "clones": 1}}),
    )

    assert "| IVA-001 | General | verde | omitido (sin hallazgos) | 1 |" in report
    section = report.split("## Refactors")[1].split("##")[0]
    assert "- **IVA-001**: omitido (sin hallazgos); 0 llamadas, 0,0000 $, 0 s" in section
    assert "  - Fuera de lo que cambió su escenario: 2 funciones, 1 clon" in section
    assert "- **Llamadas al agente**: 2 (driver: 1, implementación: 1)" in report


def test_a_refactor_skipped_for_no_measures_says_so(tmp_path: Path) -> None:
    report = _report(
        tmp_path, _skipped_run({"skipped": "no_measures", "outside": {"functions": 0}})
    )

    assert "| IVA-001 | General | verde | omitido (sin medidas) | 1 |" in report
    assert "Fuera de lo que cambió" not in report


def test_a_refactor_that_rewrote_only_its_scenario_says_nothing_more(tmp_path: Path) -> None:
    run = _refactor_run("applied")
    refactored = run[-2]
    nothing = {
        "base": "b" * 40,
        "ref": None,
        "prior": {},
        "prior_driver": {},
        "driver": {},
        "work": {},
    }
    run[-2] = replace(refactored, data={**refactored.data, "rewritten": nothing})

    section = _report(tmp_path, run).split("## Refactors")[1].split("##")[0]

    assert "Reescribió" not in section


def test_the_report_names_the_interface_each_driver_created(tmp_path: Path) -> None:
    """S64: what the driver wrote as the interface, for the review the greens don't give it."""
    run = _summary_run()
    # Each seal names its own step: the journal keeps both.
    data = {"commit": "f" * 40, "public_names": [], "evidence": {"path": "driver/002"}}
    second = replace(_event("lictor.driver.sealed.v1", data), id="sealed-2")
    run = [
        *[
            replace(ev, data={**ev.data, "public_names": ["p.Prestamo", "p.prestar"]})
            if ev.type == "lictor.driver.sealed.v1"
            else ev
            for ev in run[:-1]
        ],
        second,
        run[-1],
    ]

    section = _report(tmp_path, run).split("## Interfaz que creó el driver")[1].split("##")[0]

    assert f"- `{'d' * 12}`: `p.Prestamo`, `p.prestar`" in section
    assert f"- `{'f' * 12}`: ningún nombre público nuevo" in section


def test_without_a_measure_of_the_interface_the_report_says_so(tmp_path: Path) -> None:
    section = _report(tmp_path, _summary_run()).split("## Interfaz que creó el driver")[1]

    assert section.split("##")[0].strip() == (
        "- *Sin medir: no hay control de API, o su medida falló.*"
    )


def test_the_report_says_how_long_each_control_took(tmp_path: Path) -> None:
    """S14: by control, from every verification of the run, the acceptance included."""
    section = _report(tmp_path, _refactor_run("applied")).split("## Duración de los controles")[1]

    assert section.split("##")[0].strip().splitlines() == [
        "| Control | Ejecuciones | Mediana | p95 | Máximo |",
        "|---|---|---|---|---|",
        "| unit | 2 | 3 s | 4 s | 4 s |",
    ]


def _turned(call: Event, **fields: object) -> Event:
    return Event(
        id=call.id,
        type=call.type,
        source=call.source,
        time=call.time,
        runid=call.runid,
        scenarioid=call.scenarioid,
        data={**call.data, **fields},
    )


def test_the_report_sets_each_roles_turns_against_their_limit(tmp_path: Path) -> None:
    """The cut attempts cost 3.74 $ and 9.18 $ in two runs of a real project, and nothing said."""
    tokens = {"input": 1, "output": 1}
    events = [
        _turned(_call(None, 1, 2.5, tokens), turns=57, max_turns=100),
        _turned(_call("IVA-001", 1, 1.87, tokens), turns=40, max_turns=40, status="max_turns"),
        _event("lictor.verify.finished.v2", {"attempt": 1, "ok": False}, "IVA-001"),
        _turned(_call("IVA-002", 1, 1.5, tokens), turns=40, max_turns=40, status="max_turns"),
        _event("lictor.verify.finished.v2", {"attempt": 1, "ok": True}, "IVA-002"),
        _turned(
            _call("IVA-001", 2, 0.9, tokens),
            turns=25,
            max_turns=40,
            status="ok",
            whole_acceptance_runs=2,
            subagent_turns={"claude-haiku-5-5": 3, "claude-sonnet-5-5": 4},
        ),
    ]

    section = _report(tmp_path, events).split("## Turnos del agente")[1].split("\n## ")[0]

    lines = section.strip().splitlines()
    # IVA-002's cut attempt passed its verification, and was committed: not lost. The driver's
    # 57 calls of 100 are far from its own limit, and the warning names only the implementer's.
    assert lines[2:4] == [
        "| driver | 1 | 57 | 100 | 0 | 0 | — | — | 0 | 0 |",
        "| implementación | 3 | 40 | 40 | 2 | 2 | 1 | 1,87 $ | 2 | 7 |",
    ]
    assert lines[-1].startswith("- ⚠ 2 llamadas llegaron al 80 %")
    assert lines[-1].endswith("valora subir `backend.max_turns.implement`.")


def test_the_report_gives_each_roles_calls_turns_and_cost_by_model(tmp_path: Path) -> None:
    """aip §6.7: runs with different models compare only by role and model."""
    tokens = {"input": 1, "output": 1}
    events = [
        _turned(_call(None, 1, 2.5, tokens), turns=57, model="claude-opus-5-5", effort="high"),
        _turned(_call("IVA-001", 1, 0.5, tokens), turns=10, model="claude-sonnet-5-5"),
        _turned(_call("IVA-002", 1, 0.25, tokens), turns=6, model="claude-sonnet-5-5"),
        _turned(_call("IVA-002", 2, 0.0, tokens), model="claude-sonnet-5-5", status="not_started"),
        _turned(_call("IVA-003", 1, 0.125, tokens), turns=4, model="claude-haiku-4-5-20251001"),
    ]

    report = _report(tmp_path, events)
    section = report.split("## Por papel y modelo")[1].split("\n## ")[0]

    # The call that never started reached no model: it counts nowhere.
    assert section.strip().splitlines() == [
        "| Papel | Modelo | Esfuerzo | Llamadas | Turnos | Coste |",
        "|---|---|---|---|---|---|",
        "| driver | claude-opus-5-5 | high | 1 | 57 | 2,5000 $ |",
        "| implementación | claude-haiku-4-5-20251001 | — | 1 | 4 | 0,1250 $ |",
        "| implementación | claude-sonnet-5-5 | — | 2 | 16 | 0,7500 $ |",
    ]
    assert "- **Modelos**: claude-opus-5-5, claude-haiku-4-5-20251001, claude-sonnet-5-5" in report


def test_a_run_without_calls_says_so_by_role_and_model(tmp_path: Path) -> None:
    report = _report(tmp_path, [])

    assert "- *Ninguna llamada al agente.*" in report.split("## Por papel y modelo")[1]
    assert "- **Modelos**: desconocido" in report


def test_a_run_without_refactors_says_so(tmp_path: Path) -> None:
    report = _report(tmp_path, _summary_run())

    assert "- *Ningún refactor.*" in report.split("## Refactors")[1]


def test_report_lists_the_scenarios_the_code_already_met(tmp_path: Path) -> None:
    loaded = _event("lictor.spec.loaded.v1", {"scenarios": [{"id": "IVA-002", "name": "R"}]})
    green = _event(
        "lictor.scenario.green.v1",
        {"commit": "c" * 40, "attempt": 0, "collateral": True, "proof": "interface"},
        "IVA-002",
    )

    report = _report(tmp_path, [loaded, green])

    section = report.split("## Ya se cumplían")[1].split("##")[0]
    assert "- **IVA-002**: el código ya lo cumplía; su test falla cuando" in section
    assert f"`{'c' * 12}`" in section
    assert "verde (ya se cumplía)" in report
    assert "*Ningún verde colateral.*" in report
    assert "*Ningún escenario nuevo que el código ya cumpliera.*" in _report(tmp_path, [])


def test_report_names_the_tests_the_stubs_accepted_unchecked(tmp_path: Path) -> None:
    sealed = _event("lictor.driver.sealed.v1", {"commit": "d" * 40, "stub_unchecked": ["MUL-006"]})

    report = _report(tmp_path, [sealed])

    section = report.split("## Tests aceptados sin comprobar")[1].split("##")[0]
    assert "Lictor aceptó MUL-006 sin comprobarlos" in section
    checked = _report(tmp_path, [_event("lictor.driver.sealed.v1", {"commit": "d" * 40})])
    assert "*Ninguno: cada test pendiente del driver se comprobó.*" in checked


def test_report_warns_of_the_tests_a_single_constant_proves(tmp_path: Path) -> None:
    """S50: the sealed driver's last red check, not an earlier one, says which."""
    earlier = DriverMeasures(
        red={}, stubs={"VIE-001": StubMeasure({"None": "entonces", "True": "pasa"}, "probado")}
    )
    last = DriverMeasures(
        red={},
        stubs={
            "NEG-001": StubMeasure({"None": "no_aserta", "EMPTY": "entonces"}, "probado"),
            "POS-001": StubMeasure({"None": "entonces", "EMPTY": "entonces"}, "probado"),
        },
    )

    report = _report(tmp_path, [_measured(1, "", earlier), _measured(2, "", last)])

    section = report.split("## Tests que prueba un solo valor")[1].split("\n## ")[0]
    assert "- **NEG-001**: solo con `EMPTY`" in section
    assert "POS-001" not in section
    assert "VIE-001" not in section
    both = _report(tmp_path, [_measured(1, "", replace(last, stubs={"POS-001": _BOTH_CATCH}))])
    assert _section(both, "Tests que prueba un solo valor") == "- *Ninguno.*"


_BOTH_CATCH = StubMeasure({"None": "entonces", "EMPTY": "entonces"}, "probado")
_UNCHECKED = "Tests aceptados sin comprobar"
_LONE = "Tests que prueba un solo valor"
_GIVEN = "Datos de un Dado que no llegan al código"
_ALL_CHECKED = "- *Ninguno: cada test pendiente del driver se comprobó.*"
_NOTHING_SEALED = "- *Sin medir: este run no selló ningún driver.*"
_LONE_UNMEASURED = "- *Sin medir: los impostores de los stubs no corrieron.*"
_GIVEN_UNMEASURED = (
    "- *Sin medir: ninguna comprobación del rojo cambió los valores de los Dados{why}.*"
)


def _sealed(stub_impostors: int | None, attempt: int = 1, **kinds: str) -> Event:
    """A seal of the tests `A`, `B`… with the kind of each."""
    scenarios = {
        sid: {"verdict": "accepted" if kind in ("red", "proved") else "to_assert", "kind": kind}
        for sid, kind in kinds.items()
    }
    data: dict[str, object] = {"stub_impostors": stub_impostors, "scenarios": scenarios}
    return _event("lictor.driver.sealed.v1", {"commit": "d" * 40, "attempt": attempt, **data})


# An attempt whose stubs' impostors ran and whose Givens were weighed, both with what to tell.
_WITH_STUBS = DriverMeasures(
    red={},
    stubs={"OLD-1": StubMeasure({"None": "pasa", "EMPTY": "entonces"}, "probado")},
    given={"OLD-1": GivenFacts(2, (StepValue("un socio", "n", "Ana"),), unjudged=1)},
)
_WITHOUT_STUBS = DriverMeasures(red={})


def test_what_a_rejected_attempt_measured_says_nothing_of_the_sealed_driver(tmp_path: Path) -> None:
    """The retry sealed without stubs: its attempt is the one that counts, also after a check of
    the sealed driver, which measures nothing."""
    events = [
        _measured(1, "a", _WITH_STUBS),
        _measured(2, "b", _WITHOUT_STUBS),
        _sealed(0, attempt=2, A="red"),
    ]
    checked = _event("lictor.driver.checked.v1", {"attempt": 1})

    for journal in (events, [*events, checked]):
        report = _report(tmp_path, journal)
        assert "1 test se aceptó solo por su rojo" in _section(report, _UNCHECKED)
        assert _section(report, _LONE).endswith("\n\n- **A**: solo con el código que había")
        assert _section(report, _GIVEN) == _GIVEN_UNMEASURED.format(why=": el driver no creó stubs")
        assert "OLD-1" not in _section(report, _LONE)


@pytest.mark.parametrize(
    ("seal", "unchecked"),
    [([_sealed(1, attempt=2, A="red")], _ALL_CHECKED), ([], _NOTHING_SEALED)],
)
def test_an_attempt_with_stubs_is_told_when_it_is_the_sealed_one_or_none_is(
    tmp_path: Path, seal: list[Event], unchecked: str
) -> None:
    measured = [_measured(1, "a", _WITHOUT_STUBS), _measured(2, "b", _WITH_STUBS)]

    report = _report(tmp_path, [*measured, *seal])

    assert _section(report, _UNCHECKED) == unchecked
    assert "- **OLD-1**: solo con `EMPTY`" in _section(report, _LONE)
    assert "- **OLD-1**: el Dado «un socio»" in _section(report, _GIVEN)
    assert "- *1 de 2 valores de un Dado sin juzgar: " in _section(report, _GIVEN)


def test_without_a_seal_the_measures_of_every_attempt_count(tmp_path: Path) -> None:
    measured = [_measured(1, "a", _WITH_STUBS), _measured(2, "b", _WITHOUT_STUBS)]

    assert "- **OLD-1**: solo con `EMPTY`" in _section(_report(tmp_path, measured), _LONE)


def test_a_driver_without_stubs_is_told_as_unmeasured_and_its_tests_named(tmp_path: Path) -> None:
    """E2: no impostor ran, so the report never says each test was checked."""
    red = _measured(1, "", DriverMeasures(red={}))
    sealed = _sealed(0, B="red", A="red", C="proved", D="respecified")

    report = _report(tmp_path, [red, sealed])

    assert _section(report, _UNCHECKED) == (
        "- *Sin medir: el driver no creó stubs y ningún impostor corrió. 2 tests se aceptaron "
        "solo por su rojo; están en «Tests que prueba un solo valor».*"
    )
    assert _section(report, _LONE) == (
        "*Su test falló en el rojo contra el código que había, y ningún impostor corrió "
        "porque el driver no creó stubs: los prueba un solo valor, el de ese código.*\n\n"
        "- **A**: solo con el código que había\n- **B**: solo con el código que había"
    )
    assert _section(report, _GIVEN) == _GIVEN_UNMEASURED.format(why=": el driver no creó stubs")
    one = _report(tmp_path, [red, _sealed(0, A="red")])
    assert "1 test se aceptó solo por su rojo; está en «Tests que" in _section(one, _UNCHECKED)


@pytest.mark.parametrize(
    "last", [_sealed(2, attempt=2, A="red"), _sealed(None, attempt=2, A="red")]
)
def test_only_the_last_seal_without_stubs_names_the_tests_of_its_red(
    tmp_path: Path, last: Event
) -> None:
    report = _report(tmp_path, [_sealed(0, A="red"), last])

    assert _section(report, _UNCHECKED) == _ALL_CHECKED
    assert _section(report, _LONE) == _LONE_UNMEASURED
    assert _section(report, _GIVEN) == _GIVEN_UNMEASURED.format(why="")


@pytest.mark.parametrize("events", [[], [_event("lictor.driver.checked.v1", {})]])
def test_a_run_that_sealed_no_driver_measured_neither_the_stubs_nor_the_givens(
    tmp_path: Path, events: list[Event]
) -> None:
    """O1: a new run over a driver already sealed can't say how its tests were accepted."""
    report = _report(tmp_path, events)

    assert _section(report, _UNCHECKED) == _NOTHING_SEALED
    assert _section(report, _LONE) == _LONE_UNMEASURED
    assert _section(report, _GIVEN) == _GIVEN_UNMEASURED.format(why="")


def test_a_run_whose_attempts_were_all_rejected_sealed_none(tmp_path: Path) -> None:
    rejected = _event("lictor.driver.rejected.v1", {"attempt": 1, "reason": "x", "final": True})

    report = _report(tmp_path, [_measured(1, "a", _WITH_STUBS), rejected])

    assert _section(report, _UNCHECKED) == _NOTHING_SEALED
    assert "- **OLD-1**: solo con `EMPTY`" in _section(report, _LONE)


@pytest.mark.parametrize("why", ["sin_marca", "sin_marca_con_codigo"])
def test_a_driver_that_marked_no_constant_isnt_why_the_givens_went_unweighed(
    tmp_path: Path, why: str
) -> None:
    """P1: the profile of the driver's own constants never weighs them."""
    data = {"commit": "d", "stub_impostors": 0, "stub_unchecked": ["A"], "unchecked_why": why}

    report = _report(tmp_path, [_BASIC_START, _event("lictor.driver.sealed.v1", data)])

    assert _section(report, _GIVEN) == _GIVEN_UNMEASURED.format(why="")


def test_a_basic_level_without_impostors_says_so_of_its_sealed_driver(tmp_path: Path) -> None:
    report = _report(tmp_path, [_BASIC_START, _sealed(None, A="red")])

    assert _section(report, _UNCHECKED) == (
        "- *Este perfil no comprueba los tests del driver: nivel básico.*"
    )
    assert _section(report, _LONE) == _LONE_UNMEASURED


def test_the_drivers_own_constants_check_the_tests_but_no_stub(tmp_path: Path) -> None:
    declared = DriverMeasures(red={}, declared={"A": DeclaredMeasure(("falla",), "probado")})

    report = _report(tmp_path, [_BASIC_START, _measured(1, "", declared), _sealed(1, A="red")])

    assert _section(report, _UNCHECKED) == _ALL_CHECKED
    assert _section(report, _LONE) == _LONE_UNMEASURED


@pytest.mark.parametrize(
    "measures",
    [
        DriverMeasures(red={}, stubs={"A": _BOTH_CATCH}),
        DriverMeasures(red={}, declared={"A": DeclaredMeasure(("falla",), "probado")}),
    ],
)
def test_any_constant_that_ran_checked_the_tests_whatever_the_level_or_the_seal(
    tmp_path: Path, measures: DriverMeasures
) -> None:
    report = _report(tmp_path, [_BASIC_START, _measured(1, "", measures), _sealed(0, A="red")])

    assert _section(report, _UNCHECKED) == _ALL_CHECKED


def test_the_givens_weighed_with_none_unused_are_none(tmp_path: Path) -> None:
    weighed = DriverMeasures(red={}, given={"A": GivenFacts(2)})

    report = _report(tmp_path, [_measured(1, "", weighed), _sealed(1, A="red")])

    assert _section(report, _GIVEN) == "- *Ninguno.*"


def test_report_says_which_runs_told_to_be_alone_ran_more(tmp_path: Path) -> None:
    """0.36.0: of the last red check, and of the probe at the end, each in its paragraph."""
    earlier = DriverMeasures(red={}, crowded=(Crowded("impostor-1-solos", 1, 9),))
    last = DriverMeasures(red={}, crowded=(Crowded("impostor-1-solos", 2, 17),))
    probe = _event(
        "lictor.assertion.crowded.v1",
        {"crowded": [{"run": "interfaz-mas", "told": 1, "ran": 17}]},
    )

    report = _report(tmp_path, [_measured(1, "", earlier), _measured(2, "", last), probe])

    section = report.split("## Tests que prueba un solo valor")[1].split("\n## ")[0]
    assert section.endswith(
        "\n\n*Ejecuciones que debían juzgar solos los tests nuevos y corrieron más: "
        "`impostor-1-solos` corrió 17 tests de 2.*\n\n*En la prueba del final: ejecuciones que "
        "debían juzgar solos los tests nuevos y corrieron más: `interfaz-mas` corrió 17 tests "
        "de 1.*\n"
    )
    assert "9 tests" not in section
    alone = _report(tmp_path, [_measured(1, "", DriverMeasures(red={}))])
    assert "corrieron más" not in alone


def test_report_names_the_given_values_no_code_received(tmp_path: Path) -> None:
    """S55: the last red check that weighed the Givens says which values reached no call."""
    earlier = DriverMeasures(
        red={}, given={"VIE-001": GivenFacts(1, (StepValue("un socio", "n", "Ana"),))}
    )
    last = DriverMeasures(
        red={},
        given={
            "PRE-001": GivenFacts(2, (StepValue("la espera es de 10 minutos", "espera", "10"),)),
            "PRE-002": GivenFacts(1),
            "PRE-003": GivenFacts(3, unjudged=2),
        },
    )

    report = _report(tmp_path, [_measured(1, "", earlier), _measured(2, "", last)])

    section = report.split("## Datos de un Dado que no llegan al código")[1].split("\n## ")[0]
    assert (
        "- **PRE-001**: el Dado «la espera es de 10 minutos» fija `espera` = «10», y cambiarlo "
        "no cambia ninguna llamada a la interfaz" in section
    )
    assert "VIE-001" not in section
    assert "PRE-002" not in section
    assert section.rstrip().endswith(
        "- *2 de 6 valores de un Dado sin juzgar: su test hace una llamada con un objeto que la "
        "traza solo nombra por su clase (no se ejecutó el cambio), el cambio rompió un Dado o "
        "cortó el test antes de sus llamadas, las llamadas del test cambian solas de una "
        "ejecución a otra, o la ejecución no dijo nada.*"
    )


def _measured(attempt: int, step: str, measures: DriverMeasures) -> Event:
    data: dict[str, object] = {"attempt": attempt, "step": step, **measures_record(measures)}
    return _event("lictor.driver.measured.v1", data)


_MEASURES = DriverMeasures(
    red={"PRE-008": RedMeasure("then", "sin_implementar")},
    stubs={
        "PRE-008": StubMeasure({"None": "entonces", "True": "no_aserta"}, "probado"),
        "MUL-006": StubMeasure({"None": "pasa", "True": "pasa"}, "a_la_interfaz", "sin_alterar"),
    },
    interface={
        "PRE-004": InterfaceMeasure(
            outcome="sin_alterar",
            calls=StepCounts(given=3, when=1, then=1),
            altered={"mas": StepCounts(), "menos": StepCounts()},
            failed_step={"mas": None, "menos": None},
        ),
        "PRE-001": InterfaceMeasure(
            outcome="probado",
            calls=StepCounts(given=1, when=1, then=2),
            altered={"mas": StepCounts(when=1), "menos": StepCounts(when=1)},
            failed_step={"mas": "then", "menos": "when"},
        ),
        "APA-001": InterfaceMeasure(
            outcome="fuera_del_entonces",
            calls=StepCounts(given=2, when=1),
            altered={"mas": StepCounts(when=1), "menos": StepCounts(when=1)},
            failed_step={"mas": "when", "menos": "when"},
        ),
        "CLI-001": InterfaceMeasure(
            outcome="a_traves",
            calls=StepCounts(given=3),
            altered={"mas": StepCounts(), "menos": StepCounts()},
            failed_step={"mas": None, "menos": None},
            via=StepCounts(given=4, when=31),
            handed=StepCounts(then=1),
            libraries=("typer.testing",),
        ),
        "ENR-005": InterfaceMeasure(
            outcome="solo_el_valor",
            calls=StepCounts(when=1),
            altered={"mas": StepCounts(when=1), "menos": StepCounts(when=1)},
            failed_step={"mas": None, "menos": None},
            interface="sobrevive",
            gherkin=GherkinFacts(4, read=(0, 1, 2), inputs=(3,), unreceived=1),
        ),
        "FP-002": InterfaceMeasure(
            outcome="provocada",
            calls=StepCounts(then=2),
            altered={"mas": StepCounts(then=1), "menos": StepCounts(then=1)},
            failed_step={"mas": "then", "menos": "then"},
            interface="probado",
            provoked=("mas", "menos"),
            gherkin=GherkinFacts(1),
        ),
        "VER-005": InterfaceMeasure(
            outcome="ignora_el_valor",
            calls=StepCounts(when=1),
            altered={"mas": StepCounts(when=1), "menos": StepCounts(when=1)},
            failed_step={"mas": "then", "menos": "then"},
            interface="probado",
            gherkin=GherkinFacts(2, unread=(StepValue("paso", "tipo", "alta"),)),
        ),
    },
)


def test_report_shows_what_the_red_saw_and_what_c_decided_of_each_driver_measured(
    tmp_path: Path,
) -> None:
    events = [
        _measured(2, ".lictor/runs/run-1/driver/002-red", DriverMeasures(red={})),
        _measured(1, ".lictor/runs/run-1/driver/001-red", _MEASURES),
    ]

    report = _report(tmp_path, events)

    section = report.split("## Medidas del driver")[1].split("\n## ")[0]
    assert "ADR-0012" in section
    first, second = section.split("### Intento 2")
    assert "### Intento 1 (`.lictor/runs/run-1/driver/001-red`)" in first
    assert "- **Con C**: 1 aceptado, 1 aceptado sin comprobar" in first
    assert (
        "- **Interfaz**: 1 `a_traves`, 1 `fuera_del_entonces`, 1 `ignora_el_valor`, "
        "1 `probado`, 1 `provocada`, 1 `sin_alterar`, 1 `solo_el_valor`" in first
    )
    assert (
        "| PRE-001 | - | - | - | `probado` | mas: Entonces; menos: Cuando | 1 / 1 / 2 / 0 | - "
        "| - |" in first
    )
    assert (
        "| ENR-005 | - | - | - | `solo_el_valor` (interfaz: `sobrevive`) | mas: sin fallo en un "
        "paso; menos: sin fallo en un paso | 0 / 1 / 0 / 0 | - | 3 de 4 leídos, 1 entrada, "
        "1 no recibido |" in first
    )
    assert (
        "| FP-002 | - | - | - | `provocada` (interfaz: `probado`), lanzó por lo alterado en "
        "mas, menos |" in first
    )
    assert "| 0 / 0 / 2 / 0 | - | 1 valor |" in first
    assert "| VER-005 | - | - | - | `ignora_el_valor` (interfaz: `probado`) |" in first
    assert "| - | 2 valores, 1 sin leer |" in first
    assert (
        "| CLI-001 | - | - | - | `a_traves` | mas: sin fallo en un paso; menos: sin fallo en un "
        "paso | 3 / 0 / 0 / 0 | 31 desde el código, 1 de lo que entrega (typer.testing) | - |"
        in first
    )
    assert "| APA-001 | - | - | - | `fuera_del_entonces` | mas: Cuando; menos: Cuando |" in first
    assert (
        "| PRE-004 | - | - | - | `sin_alterar` | mas: sin fallo en un paso; menos: sin fallo en "
        "un paso | 3 / 1 / 1 / 0 |" in first
    )
    assert (
        "| PRE-008 | sin implementar (Entonces) | `None`: aserción de un Entonces; "
        "`True`: falla sin una aserción del driver | aceptado | - |" in first
    )
    assert (
        "| MUL-006 | - | `None`: pasa; `True`: pasa | aceptado sin comprobar (interfaz: "
        "`sin_alterar`) | - |" in first
    )
    assert "- *Solo el rojo: ningún impostor corrió.*" in second


def test_report_without_a_fresh_driver_measured_says_so(tmp_path: Path) -> None:
    report = _report(tmp_path, [])

    assert "## Medidas del driver\n- *Ningún driver nuevo medido.*" in report


def test_report_keeps_each_red_check_of_one_attempt_and_skips_what_doesn_t_follow(
    tmp_path: Path,
) -> None:
    """A red check run again after a crash leaves another step: both happened."""
    events = [
        _measured(1, ".lictor/runs/run-1/driver/001-red", _MEASURES),
        _measured(1, ".lictor/runs/run-1/driver/001-red-r1", _MEASURES),
        _event("lictor.driver.measured.v1", {"attempt": 3, "red": "roto"}),
    ]

    report = _report(tmp_path, events)

    assert report.count("### Intento 1") == 2
    assert "### Intento 3" not in report


def test_report_shows_how_much_code_is_repeated(tmp_path: Path) -> None:
    """ADR-0014: the measure of duplication, in one phrase beside its result."""
    controls: dict[str, object] = {
        "duplication": _executed(
            mode="measure",
            passed=False,
            output="r/d.log",
            duplication={"clones": 2, "in_clones": 250, "code_tokens": 1800},
        ),
    }

    report = _report(tmp_path, [_verify_event(controls)])

    section = report.split("## Puntuaciones")[1].split("##")[0]
    assert (
        "**duplication** (IVA-001, intento 1): fallo, 2 clones, 250 de 1800 tokens en clones"
        in (section)
    )


def test_report_shows_how_many_modules_are_dead(tmp_path: Path) -> None:
    """0.36.0: the structure measure, in one phrase beside its result, like the other two."""
    controls: dict[str, object] = {
        "structure": _executed(
            mode="measure", passed=False, output="r/s.log", structure={"modules": 2}
        ),
    }

    report = _report(tmp_path, [_verify_event(controls)])

    section = report.split("## Puntuaciones")[1].split("##")[0]
    assert "**structure** (IVA-001, intento 1): fallo, 2 módulos muertos" in section


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({}, ["- *No se miró al empezar el run.*"]),
        ({"blind_spots": None}, ["- *No se miró al empezar el run.*"]),
        (
            {"blind_spots": {"skipped": None, "spots": [], "lines": []}},
            ["- *Nada: algún control ve cada test y cada fichero que usa el código.*"],
        ),
        (
            {"blind_spots": {"skipped": "no comprobado: no hay código", "lines": []}},
            ["- no comprobado: no hay código"],
        ),
        (
            {"blind_spots": {"skipped": None, "spots": [], "lines": ["Uno.", "Dos."]}},
            ["- Uno.", "- Dos."],
        ),
        # 0.38.2: what lictor.json declares a command executes, always, after the rest.
        (
            {"blind_spots": {"skipped": None, "lines": [], "declared": ["Declarado."]}},
            [
                "- *Nada: algún control ve cada test y cada fichero que usa el código.*",
                "- Declarado.",
            ],
        ),
        (
            {"blind_spots": {"skipped": None, "lines": ["Uno."], "declared": ["Declarado."]}},
            ["- Uno.", "- Declarado."],
        ),
    ],
)
def test_report_says_what_the_controls_didnt_see_at_the_start(
    tmp_path: Path, data: dict[str, object], expected: list[str]
) -> None:
    report = _report(tmp_path, [_started(**data), _verify_event({})])

    section = report.split("## Lo que los controles no ven")[1].split("##")[0]
    assert [line for line in section.splitlines() if line] == expected


class _Search:
    """Where each word is written in HEAD, as a search of the commit would say."""

    def __init__(self, found: dict[str, list[str]]) -> None:
        self.found = found
        self.asked: list[str] = []

    def cited_in(self, word: str) -> list[str]:
        self.asked.append(word)
        return self.found.get(word, [])


def _api_record(**fields: object) -> dict[str, object]:
    removed = {"name": "p.storage.save_chain", "change": "removed", "detail": "ya no existe"}
    api: dict[str, object] = {
        "symbols": 40,
        "base": "c" * 40,
        "broken": [removed],
        "accepted": [],
        "problem": None,
        **fields,
    }
    return _executed(mode="measure", passed=False, output="r/api.log", api=api)


def test_report_says_what_the_run_broke_of_the_public_api_and_where_it_is_cited(
    tmp_path: Path,
) -> None:
    """ADR-0017: what the last passing verification broke, and where it is still named."""
    search = _Search({"save_chain": ["CHANGELOG.md", "docs/storage.md", "src/p/storage.py"]})
    log = InMemoryEventLog([_verify_event({"api": _api_record()})])
    use_case = BuildReport(log, search, ["src/"])

    report = use_case.execute(BuildReportRequest(project_root=tmp_path, run_id="run-1")).content

    section = report.split("## API pública")[1].split("\n## ")[0]
    assert section.strip().splitlines() == [
        f"- **api**: 40 nombres públicos; 1 rotura respecto a {'c' * 12}",
        "- `p.storage.save_chain`: ya no existe",
        "  - citado fuera de lo escribible en: CHANGELOG.md, docs/storage.md",
    ]
    assert search.asked == ["save_chain"]
    scores = report.split("## Puntuaciones")[1].split("\n## ")[0]
    assert "**api** (IVA-001, intento 1): fallo, 40 nombres públicos; 1 rotura" in scores


def test_report_marks_an_accepted_break_and_ignores_a_failed_verification(tmp_path: Path) -> None:
    accepted = {"name": "p.f", "change": "removed", "detail": "ya no existe"}
    events = [
        _verify_event({"api": _api_record(broken=[], accepted=[accepted])}),
        _verify_event({"api": _api_record()}, ok=False, attempt=2),
    ]

    report = _report(tmp_path, events)

    section = report.split("## API pública")[1].split("\n## ")[0]
    assert "- `p.f`: ya no existe (aceptada en `api.accepted`)" in section
    assert "save_chain" not in section


def test_report_without_a_comparison_says_so(tmp_path: Path) -> None:
    facts = _executed(mode="measure", api={"symbols": 3, "base": None})

    report = _report(tmp_path, [_verify_event({"api": facts})])

    section = report.split("## API pública")[1].split("\n## ")[0]
    assert section.strip() == "- *Ningún control de API comparó con la base del run.*"


def test_the_summary_says_the_level_and_right_after_what_it_doesnt_check(tmp_path: Path) -> None:
    proof = {"level": "basico", "gaps": [{"code": "sin_controles"}]}

    report = _report(tmp_path, [_event("lictor.run.started.v1", {"proof": proof})])

    assert "- **Nivel de prueba**: básico" in report
    section = report.split("## Lo que este nivel no comprueba\n", 1)[1].split("\n\n", 1)[0]
    assert section.splitlines()[0].startswith("- No se comprueba que el test compare nada")
    assert section.splitlines()[1].startswith("- Un verde solo pasó la aceptación")
    assert report.index("## Lo que este nivel no comprueba") < report.index("## Escenarios")


def test_a_run_from_before_the_level_says_none(tmp_path: Path) -> None:
    report = _report(tmp_path, [_event("lictor.run.started.v1", {})])

    assert "Nivel de prueba" not in report
    assert "## Lo que este nivel no comprueba" not in report


_BASIC_START = _event(
    "lictor.run.started.v1",
    {"proof": {"level": "basico", "gaps": [{"code": "rojo_sin_clase"}]}},
)


def test_without_the_classes_of_each_failure_the_red_is_the_junit_status(tmp_path: Path) -> None:
    measures = DriverMeasures(
        red={
            "NIF-001": RedMeasure(None, "no_aserta", "failure"),
            "NIF-002": RedMeasure(None, "no_aserta", "error"),
            "NIF-003": RedMeasure(None, "sin_resultado", ""),
        }
    )

    report = _report(tmp_path, [_BASIC_START, _measured(1, "driver/001-red", measures)])

    section = report.split("## Medidas del driver")[1].split("\n## ")[0]
    assert "Este perfil no lee cómo falla cada test (nivel básico)" in section
    assert "| Escenario | Rojo |" in section
    assert "| NIF-001 | falla |" in section
    assert "| NIF-002 | error |" in section
    assert "| NIF-003 | sin resultado |" in section
    assert "Con C" not in section
    assert "falla sin una aserción del driver" not in section


def test_with_the_classes_the_measures_keep_every_column(tmp_path: Path) -> None:
    report = _report(tmp_path, [_measured(1, "driver/001-red", _MEASURES)])

    assert "| Escenario | Rojo | Stubs, por constante | Con C |" in report


def test_a_basic_level_whose_impostors_never_ran_says_it_checks_no_test(tmp_path: Path) -> None:
    report = _report(tmp_path, [_BASIC_START])

    section = report.split("## Tests aceptados sin comprobar")[1].split("##")[0]
    assert "*Este perfil no comprueba los tests del driver: nivel básico.*" in section


def test_the_retired_scenarios_are_listed(tmp_path: Path) -> None:
    """S23: the seal says which scenarios this run's driver retired."""
    sealed = _event("lictor.driver.sealed.v1", {"commit": "abc", "retired": ["IVA-003"]})

    section = _report(tmp_path, [sealed]).split("## Escenarios retirados")[1].split("\n## ")[0]

    assert RETIRED_NOTE in section
    assert "IVA-003" in section
    none = _event("lictor.driver.sealed.v1", {"commit": "abc", "retired": []})
    assert "Ningún escenario retirado" in _report(tmp_path, [none])


def _section(report: str, title: str) -> str:
    return report.split(f"## {title}\n")[1].split("\n## ", maxsplit=1)[0].rstrip("\n")


def _quarantined_then_released(reason: str, details: str) -> list[Event]:
    loaded = _event(
        "lictor.spec.loaded.v1",
        {"scenarios": [{"id": "RED-001", "name": "A"}, {"id": "RED-002", "name": "B"}]},
    )
    quarantined = _event(
        "lictor.scenario.quarantined.v1", {"reason": reason, "details": details}, "RED-001"
    )
    own = _event("lictor.scenario.green.v1", {"commit": "b" * 40, "attempt": 1}, "RED-002")
    released = _event(
        "lictor.scenario.green.v1",
        {
            "commit": "c" * 40,
            "attempt": 0,
            "collateral": True,
            "quarantined": reason,
            "origin": {"kind": "implementation", "commit": "b" * 40, "scenario": "RED-002"},
        },
        "RED-001",
    )
    return [loaded, quarantined, own, released]


def test_a_released_quarantine_leaves_the_count_and_is_told_apart(tmp_path: Path) -> None:
    """S70: what a later green's tree made pass is green, not quarantined, and says why."""
    report = _report(tmp_path, _quarantined_then_released("intentos agotados", "falló format"))

    assert "**Escenarios en verde**: 2" in report
    assert "**Escenarios en cuarentena**: 0" in report
    assert "**Salieron de cuarentena**: 1" in report
    assert "*Ningún escenario en cuarentena.*" in _section(report, "Cuarentenas")
    assert _section(report, "Salieron de cuarentena") == (
        "- **RED-001**: estaba en cuarentena (intentos agotados); en verde por bbbbbbb, de "
        f"RED-002, registrado en `{'c' * 12}`"
    )
    assert "RED-001" not in _section(report, "Verdes colaterales")


def test_a_released_conflict_says_the_tree_refuted_it(tmp_path: Path) -> None:
    report = _report(tmp_path, _quarantined_then_released("spec_conflict", "El driver no guarda"))

    assert _section(report, "Salieron de cuarentena") == (
        "- **RED-001**: estaba en cuarentena (spec_conflict); en verde por bbbbbbb, de RED-002, "
        f"registrado en `{'c' * 12}`. El conflicto que declaró quedó refutado por ese árbol:\n"
        "  ```\n  El driver no guarda\n  ```"
    )


def test_without_a_released_quarantine_or_a_fix_the_report_leaves_their_sections_out(
    tmp_path: Path,
) -> None:
    """E5 of the code review: as «Conflictos declarados», only when there is something."""
    report = _report(tmp_path, [])

    assert "Salieron de cuarentena" not in report
    assert "Arreglos de Lictor" not in report
    assert "Intentos salvados" not in report


def _fixed_verification(attempt: int, ok: bool, **fixed: object) -> Event:
    record: dict[str, object] = {
        "controls": ["format"],
        "commands": ["fmt"],
        "files": ["src/a.py"],
        "first_failed_at": "format",
        "discarded": None,
        "outside": [],
        "enough": True,
        **fixed,
    }
    return _event(
        "lictor.verify.finished.v2",
        {"attempt": attempt, "ok": ok, "failed_at": None if ok else "unit", "fixed": record},
        "IVA-001",
    )


def test_lictors_fixes_are_counted_marked_and_listed(tmp_path: Path) -> None:
    """S71: an attempt a fix saved, one it didn't, and one whose fix was discarded (N3)."""
    discarded = _fixed_verification(
        3, False, discarded="cambió ficheros que el intento no tocó", outside=["tests/x.py"]
    )
    report = _report(
        tmp_path,
        [_fixed_verification(1, True), _fixed_verification(2, False), discarded],
    )

    assert "**Intentos salvados por un arreglo de Lictor**: 1" in report
    assert "**Arreglos que no salvaron el intento**: 2" in report
    assert "| IVA-001 | 1 | verde (arreglado por Lictor; antes format) | - |" in report
    assert "| IVA-001 | 3 | unit (arreglo descartado; antes format) | - |" in report
    assert _section(report, "Arreglos de Lictor").splitlines() == [
        "- **IVA-001**, intento 1: format: salvó el intento; cambió `src/a.py`",
        "- **IVA-001**, intento 2: format: cambió `src/a.py`; el árbol arreglado falla en otro "
        "sitio",
        "- **IVA-001**, intento 3: format: no se aplicó, cambió ficheros que el intento no tocó "
        f"(`tests/x.py`); {FIX_SCOPE_HINT}",
    ]


def test_a_fix_that_wasnt_enough_says_so(tmp_path: Path) -> None:
    report = _report(tmp_path, [_fixed_verification(1, False, enough=False)])

    assert _section(report, "Arreglos de Lictor") == (
        "- **IVA-001**, intento 1: format: no bastó, el árbol arreglado vuelve a fallar en un "
        "control con arreglo"
    )


def test_report_of_a_run_paused_for_its_drivers_conflict(tmp_path: Path) -> None:
    """0.32.0: rebuilt at the pause, it says the run waits for a person, and the 11."""
    declared = '{"scenarios": ["IVA-001", "IVA-002"], "reason": "IVA-002 ya fija el tipo"}'
    events = _summary_run()[:4]
    events[2] = _with_conflict(events[2], declared, {"IVA-001"})
    events[3] = _with_conflict(events[3], declared, {"IVA-001"})
    conflict = events[3].data["conflict"]
    events.append(
        _event(
            "lictor.run.stopped.v1",
            {
                "exit_code": 11,
                "reason": "detenida",
                "pause": "sealed_conflict",
                "conflict": conflict,
            },
        )
    )

    report = _report(tmp_path, events)

    assert "**Código de salida**: 11" in report
    assert "Destino: sellado; pausa con 11 para que decida una persona." in report
    assert "Decisión de la persona" not in report


def test_report_of_held_scenarios_and_what_their_tests_did(tmp_path: Path) -> None:
    declared = '{"scenarios": ["IVA-001", "IVA-002"]}'
    events = _summary_run()[:4]
    events[3] = _with_conflict(events[3], declared, {"IVA-001", "IVA-002"})
    decided = {"decision": "hold", "held": ["IVA-002"], "conflict": events[3].data["conflict"]}
    events += [
        _event("lictor.conflict.decided.v1", {"decision": "dismiss", "held": []}),
        _event("lictor.conflict.decided.v1", decided),
        _event(
            "lictor.verify.finished.v2",
            {"attempt": 1, "ok": True, "held_passed": ["IVA-002"], "candidate": "a" * 40},
            "IVA-001",
        ),
        _event("lictor.scenario.green.v1", {"commit": "a" * 40, "attempt": 1}, "IVA-001"),
        _event("lictor.run.finished.v1", {"exit_code": 11, "reason": "Retenidos", "totals": {}}),
    ]

    report = _report(tmp_path, events)

    summary = _section(report, "Resumen")
    assert "- **Escenarios retenidos**: 1" in summary
    assert "- **Escenarios pendientes**: 0" in summary
    assert "- **Decisión de la persona**: retuvo IVA-002" in summary
    assert "| IVA-002 | R | pendiente (retenido) |" in report
    assert _section(report, "Retenidos").strip().splitlines()[0] == (
        f"- **IVA-002**: retenido por la persona; su test pasa desde `{'a' * 12}`, el árbol "
        "verificado de IVA-001"
    )


def test_report_of_code_an_implementation_rewrote_before_the_base(tmp_path: Path) -> None:
    rewritten = Rewritten(
        prior={"services.py": (LineSpan(840, 840),)}, base="2" * 40, owners=("CON-006",)
    ).record()
    events = _summary_run()
    events[6] = _event(
        "lictor.scenario.green.v1",
        {"commit": "a" * 40, "attempt": 1, "rewritten": rewritten, "conflict_owners": ["CON-006"]},
        "IVA-001",
    )

    report = _report(tmp_path, events)

    section = _section(report, "Código anterior reescrito por la implementación")
    assert f"- **IVA-001** (`{'a' * 12}`):" in section
    assert "`services.py` 840" in section
    assert "- **Código del conflicto reescrito**: IVA-001 reescribió código de CON-006" in report


def test_report_tells_the_three_cases_of_a_registered_green(tmp_path: Path) -> None:
    """0.33.0: asserted, with its run if it has one; by hand; or Lictor's. 0.38.1: asserted at a
    terminal, or before 0.38.1 with nothing that says how; never «una persona»."""

    def green(sid: str, **marks: object) -> dict[str, object]:
        return {"id": sid, "name": sid, "file": "features/a.feature", "green": marks}

    ana, bea = "Ana <ana@x>", "Bea <b@x>"
    scenarios = [
        green("A-001", commit="a" * 40, by_lictor=True, run="r-1", asserted_by=ana),
        green("A-002", commit="b" * 40, by_lictor=False, run=None, asserted_by=ana),
        green("A-003", commit="c" * 40, by_lictor=False, run=None, asserted_by=None),
        green("A-004", commit="d" * 40, by_lictor=True, run="r-1", asserted_by=None),
        green("A-005", commit="e" * 40, by_lictor=True, run="register-1", asserted_by=bea),
        green(
            "A-006",
            commit="6" * 40,
            by_lictor=True,
            run="r-1",
            asserted_by=ana,
            asserted_via="terminal",
        ),
    ]

    report = _report(tmp_path, [_event("lictor.spec.loaded.v1", {"scenarios": scenarios})])
    section = report.split("## Verdes registrados a mano")[1].split("\n## ")[0]

    unknown = "sin registro de cómo (anterior a la 0.38.1); Lictor no lo ha probado"
    assert (
        f"- **A-001**: afirmado con la identidad {ana} en un run en `{'a' * 12}`; {unknown}"
    ) in section
    assert f"- **A-002**: afirmado con la identidad {ana} en `{'b' * 12}`; {unknown}" in section
    assert f"- **A-003**: registrado a mano en `{'c' * 12}`; Lictor no lo ha probado" in section
    assert "A-004" not in section
    assert (
        f"- **A-005**: afirmado con la identidad {bea} con `lictor register` en `{'e' * 12}`; "
        f"{unknown}"
    ) in section
    assert (
        f"- **A-006**: afirmado en un terminal, con la identidad {ana} en un run en "
        f"`{'6' * 12}`; Lictor no lo ha probado"
    ) in section
    before = [line for line in section.splitlines() if line.startswith(("- **A-001", "- **A-005"))]
    assert not any("terminal" in line or "persona" in line for line in before), before
    assert "Lictor registra cómo llegó la respuesta, no quién la dio." in section


def _asserted_run(decided: dict[str, object], *asserted: str) -> list[Event]:
    """A run sealed without A-001 and A-002, paused for a person, who decides at the end."""
    scenarios = [
        {"id": sid, "name": sid, "file": "features/a.feature"} for sid in ("A-001", "A-002")
    ]
    return [
        _event("lictor.spec.loaded.v1", {"scenarios": scenarios}),
        _event("lictor.driver.sealed.v1", {"commit": "f" * 40, "to_assert": ["A-001", "A-002"]}),
        _event("lictor.run.stopped.v1", {"exit_code": 11, "pause": "awaiting_assertion"}),
        _event("lictor.assertion.decided.v1", decided),
        *(
            _event(
                "lictor.scenario.asserted.v1",
                {
                    "commit": "a" * 40,
                    "by": "Ana <ana@x>",
                    "via": "terminal",
                    "interface": "sin impostor",
                },
                sid,
            )
            for sid in asserted
        ),
        _event("lictor.run.finished.v1", {"exit_code": 0 if len(asserted) == 2 else 10}),
    ]


@pytest.mark.parametrize(
    ("via", "told"),
    [
        (
            "terminal",
            "- **A-001**: afirmado en un terminal, con la identidad Ana <ana@x> en esta ejecución "
            f"en `{'a' * 12}`; Lictor no lo ha probado: sin impostor",
        ),
        (
            None,
            "- **A-001**: afirmado con la identidad Ana <ana@x> en esta ejecución en "
            f"`{'a' * 12}`; sin registro de cómo (anterior a la 0.38.1); Lictor no lo ha probado: "
            "sin impostor",
        ),
    ],
    ids=["terminal", "before-0.38.1"],
)
def test_a_green_asserted_in_this_run_says_how_or_that_nothing_says_it(
    tmp_path: Path, via: str | None, told: str
) -> None:
    """Review of P7-A, C1: ALI-013 of the real pass came from a `scenario.asserted` of 0.38.0,
    with `by` and no `via`; its line says so, as a green read from the trailers does."""
    data: dict[str, object] = {"commit": "a" * 40, "by": "Ana <ana@x>", "interface": "sin impostor"}
    if via is not None:
        data["via"] = via
    events = [
        _event("lictor.spec.loaded.v1", {"scenarios": [{"id": "A-001", "name": "A-001"}]}),
        _event("lictor.scenario.asserted.v1", data, "A-001"),
    ]

    section = _section(_report(tmp_path, events), "Verdes registrados a mano")

    assert told in section
    line = next(line for line in section.splitlines() if line.startswith("- **A-001**"))
    assert ("terminal" in line) is (via is not None)
    assert "persona" not in line


def test_report_counts_what_a_person_asserted_at_the_pause_as_green(tmp_path: Path) -> None:
    """I2: the run in which the person asserts says so, and how, as its exit does."""
    decided = {"asserted": ["A-001", "A-002"], "declined": [], "by": "Ana <ana@x>"}

    report = _report(tmp_path, _asserted_run(decided, "A-001", "A-002"))

    assert "- **Escenarios en verde**: 2" in report
    assert "- **Escenarios pendientes**: 0\n" in report
    assert "| A-001 | A-001 | verde (afirmado) |" in report
    section = _section(report, "Verdes registrados a mano")
    assert (
        "- **A-001**: afirmado en un terminal, con la identidad Ana <ana@x> en esta ejecución en "
        f"`{'a' * 12}`; Lictor no lo ha probado: sin impostor"
    ) in section


def test_report_tells_what_the_person_did_not_assert(tmp_path: Path) -> None:
    decided = {"asserted": ["A-001"], "declined": ["A-002"], "by": "Ana <ana@x>"}

    report = _report(tmp_path, _asserted_run(decided, "A-001"))

    assert "- **Escenarios en verde**: 1" in report
    # P-A5 of the 0.33.0 pass: what isn't asserted stays pending, as the exit says (ADR-0025).
    assert "- **Escenarios pendientes**: 1 (1 sin afirmar)" in report
    assert "Escenarios sin probar" not in report
    assert "| A-002 | A-002 | pendiente (sin afirmar) |" in report


def test_report_reads_what_a_sealed_drivers_red_check_leaves_to_assert(tmp_path: Path) -> None:
    """I2: a run over a sealed driver asks again; its `driver.checked` names them."""
    scenarios = [{"id": "A-001", "name": "A-001", "file": "features/a.feature"}]
    events = [
        _event("lictor.spec.loaded.v1", {"scenarios": scenarios}),
        _event("lictor.driver.checked.v1", {"to_assert": ["A-001"]}),
    ]

    report = _report(tmp_path, events)

    assert "- **Escenarios pendientes**: 1 (1 sin probar)" in report
    assert "| A-001 | A-001 | pendiente (sin probar) |" in report


def test_report_tells_the_person_tests_that_wait_and_each_second_run(tmp_path: Path) -> None:
    """ADR-0026: per control what still waits, what stopped waiting, and what each second run
    proved and held, from the journal."""
    waits = {
        "IVA-002": [{"control": "personas", "classname": "tests.p", "name": "test_b"}],
        "IVA-003": [{"control": "personas", "classname": "tests.p", "name": "test_c"}],
    }
    started = _event("lictor.run.started.v1", {"person_waits": waits})
    waited = {"candidates": ["IVA-003"], "held": {}, "passes": 1, "evidence": "w/1"}
    verified = _event(
        "lictor.verify.finished.v2", {"ok": True, "attempt": 1, "waited": waited}, "IVA-001"
    )
    sealed = _event(
        "lictor.driver.sealed.v1",
        {"waited": {"candidates": ["IVA-004"], "held": {"IVA-004": "salta"}}},
    )
    finished = _event(
        "lictor.run.finished.v1",
        {"exit_code": 0, "person_waits": {"IVA-002": waits["IVA-002"]}, "waited_at_end": {}},
    )

    report = _report(tmp_path, [started, sealed, verified, finished])

    section = report.split("## Tests de la persona")[1].split("\n## ")[0]
    assert "- **personas**: siguen esperando 1 caso a IVA-002; 1 caso dejó de esperar" in section
    assert "- Segunda pasada de IVA-001, intento 1: probó IVA-003; `w/1`." in section
    assert (
        "- Segunda pasada al sellar el driver: retuvo IVA-004 (un test que lo espera volvió a "
        "saltar)." in section
    )
    plain = _event("lictor.run.finished.v1", {"exit_code": 0})
    assert "## Tests de la persona" not in _report(tmp_path, [plain])


def test_report_tells_the_second_run_of_a_green_registered_at_the_end_once(tmp_path: Path) -> None:
    """M7 of the review of 0.34.0 B: a green the probe at the end proved or a person asserted
    tells the second run that let it through, once though it proved two."""
    waited = {"candidates": ["IVA-001", "IVA-002"], "held": {}, "passes": 1, "evidence": "a/1"}
    data = {"commit": "c", "collateral": True, "proof": "interface", "moment": "pause"}
    events = [
        _event("lictor.scenario.green.v1", {**data, "waited": waited}, "IVA-001"),
        _event("lictor.scenario.asserted.v1", {"commit": "c", "waited": waited}, "IVA-002"),
        _event("lictor.run.finished.v1", {"exit_code": 0}),
    ]

    section = _report(tmp_path, events).split("## Tests de la persona")[1].split("\n## ")[0]

    line = "- Segunda pasada al final de la ejecución: probó IVA-001, IVA-002; `a/1`."
    assert section.count(line) == 1


def test_an_answer_with_its_own_fences_stays_inside_its_block(tmp_path: Path) -> None:
    answer = "Mira:\n```python\nx = 1\n```\nY esto: `````"
    stopped = _event(
        "lictor.scenario.quarantined.v1",
        {"reason": "sin_cambios", "details": "x", "idle_attempts": 2, "answer": answer},
        "A-001",
    )

    section = _section(_report(tmp_path, [stopped]), "Cuarentenas")

    fence = "  " + "`" * 6
    assert f"{fence}\n  Mira:\n  ```python\n  x = 1\n  ```\n  Y esto: `````\n{fence}" in section


def test_a_quarantine_whose_last_attempt_was_idle_shows_the_agents_answer(tmp_path: Path) -> None:
    """0.36.0: whatever its class; the count comes from the quarantine's event."""
    loaded = _event(
        "lictor.spec.loaded.v1",
        {"scenarios": [{"id": "A-001", "name": "A"}, {"id": "A-002", "name": "B"}]},
    )
    stopped = _event(
        "lictor.scenario.quarantined.v1",
        {
            "reason": "sin_cambios",
            "details": "el agente terminó 2 intentos seguidos",
            "idle_attempts": 2,
            "answer": "No he cambiado nada.\nDime A o B.",
        },
        "A-001",
    )
    one_attempt = _event(
        "lictor.scenario.quarantined.v1",
        {"reason": "intentos agotados", "details": "x", "idle_attempts": 1, "answer": "¿A?"},
        "A-002",
    )

    section = _section(_report(tmp_path, [loaded, stopped, one_attempt]), "Cuarentenas")

    assert section.splitlines()[:8] == [
        "- **A-001**: sin_cambios (2 intentos sin cambios ni declaración al final)",
        "  ```",
        "  el agente terminó 2 intentos seguidos",
        "  ```",
        "  Lo que respondió el agente, sin que Lictor lo lea:",
        "  ````",
        "  No he cambiado nada.",
        "  Dime A o B.",
    ]
    one = "- **A-002**: intentos agotados (1 intento sin cambios ni declaración al final)"
    assert one in section
    assert "  ¿A?" in section


def _open_finding(**fields: object) -> dict[str, object]:
    return {
        "kind": "complexity",
        "control": "complexity",
        "path": "src/iva.py",
        "line": 3,
        "end_line": 20,
        "subject": "`calcular`",
        "key": "src/iva.py::calcular",
        "amount": "12 (límite 10)",
        "reason": None,
        **fields,
    }


def test_the_design_section_names_what_stays_open_with_the_refactors_reason(
    tmp_path: Path,
) -> None:
    """0.36.0: the run's end measures afresh; the reason is the last refactor's for that key."""
    run = _refactor_run("applied")
    refactored = run[-2]
    left = [_open_finding(reason="bajarla rompe la API pública")]
    run[-2] = replace(refactored, data={**refactored.data, "open": left})
    finished = run[-1]
    run[-1] = replace(finished, data={**finished.data, "design_open": [_open_finding()]})

    report = _report(tmp_path, run)

    refactors = report.split("## Refactors")[1].split("##")[0]
    assert (
        "  - Abierto: complejidad: `src/iva.py:3` `calcular`: 12 (límite 10) "
        "(motivo: bajarla rompe la API pública)"
    ) in refactors
    design = report.split("## Diseño")[1].split("##")[0]
    assert (
        "- complejidad: `src/iva.py:3` `calcular`: 12 (límite 10) "
        "(motivo: bajarla rompe la API pública)"
    ) in design


@pytest.mark.parametrize(
    ("design_open", "gap", "line"),
    [
        (None, "unmeasured", "- *Sin medir en este run.*"),
        (None, None, "- *Sin medir en este run.*"),
        (None, "no_controls", "- *Ningún control mide el código.*"),
        ([], None, "- *Nada abierto en lo que cambió el trabajo.*"),
    ],
)
def test_the_design_section_says_when_nothing_was_measured_or_nothing_stays(
    tmp_path: Path, design_open: list[object] | None, gap: str | None, line: str
) -> None:
    run = _refactor_run("applied")
    finished = run[-1]
    data = {**finished.data, "design_open": design_open, "design_gap": gap}
    run[-1] = replace(finished, data=data)

    design = _report(tmp_path, run).split("## Diseño")[1].split("##")[0]

    assert line in design


@pytest.mark.parametrize(
    ("data", "line"),
    [
        ({"open": None}, "  - Abierto: sin medir"),
        (
            {"open": None, "open_error": "CalledProcessError: git"},
            "  - Abierto: sin medir (CalledProcessError: git)",
        ),
    ],
)
def test_a_refactor_whose_open_list_nothing_measured_says_so(
    tmp_path: Path, data: dict[str, object], line: str
) -> None:
    """0.36.0: «sin medir» is not «nothing open»; a skipped refactor was never asked anything."""
    run = _refactor_run("applied")
    refactored = run[-2]
    run[-2] = replace(refactored, data={**refactored.data, **data})

    refactors = _report(tmp_path, run).split("## Refactors")[1].split("##")[0]

    assert line in refactors.splitlines()


def test_a_skipped_refactor_says_nothing_of_what_stays_open(tmp_path: Path) -> None:
    run = _refactor_run("skipped")
    refactored = run[-2]
    data = {**refactored.data, "open": None, "skipped": "no_measures"}
    run[-2] = replace(refactored, data=data)

    refactors = _report(tmp_path, run).split("## Refactors")[1].split("##")[0]

    assert "Abierto" not in refactors


def test_the_consolidation_has_its_section_and_its_reasons_reach_the_design(
    tmp_path: Path,
) -> None:
    """0.36.0: each attempt, why it stopped and its cost; its declared reasons go to «Diseño»."""
    tokens = {"input": 1, "output": 2, "cache_read": 0, "cache_write": 0}
    call = _call("IVA-001", 1, 0.05, tokens)
    data = {**call.data, "role": "refactor", "phase": "consolidation", "duration_ms": 4000}
    consolidation_call = replace(call, id="consolidation-call", scenarioid=None, data=data)
    left = _open_finding(reason="separarla duplica el cálculo")
    applied = _event(
        "lictor.run.consolidated.v1",
        {
            "phase": "consolidation",
            "attempt": 1,
            "outcome": "applied",
            "commit": "f" * 40,
            "asked": [_open_finding(), _open_finding(key="src/iva.py::otra")],
            "open": [left],
        },
    )
    stopped = _event(
        "lictor.run.consolidated.v1",
        {"phase": "consolidation", "attempt": 1, "outcome": "stopped", "stopped": "spent"},
    )
    run = _summary_run()
    finished = replace(run[-1], data={**run[-1].data, "design_open": [_open_finding()]})

    report = _report(tmp_path, [*run[:-1], consolidation_call, applied, stopped, finished])

    section = report.split("## Consolidación")[1].split("\n## ")[0]
    assert "- Intento 1: aplicado en `ffffffffffff`; cerró 1 de 2; 1 queda abierto." in section
    assert "- Terminada: intentos agotados." in section
    assert "- Coste: 1 llamada" in section
    design = report.split("## Diseño")[1].split("\n## ")[0]
    assert "(motivo: separarla duplica el cálculo)" in design


def test_the_consolidations_verification_is_told_as_a_refactors_is(tmp_path: Path) -> None:
    """0.36.0: one body for every verification, so what the consolidation's measured, the fix
    Lictor applied and a cut call it kept reach `report.md` as a scenario's would."""
    tokens = {"input": 1, "output": 1}
    call = _turned(
        _call(None, 1, 0.5, tokens),
        role="refactor",
        phase="consolidation",
        turns=40,
        max_turns=40,
        status="max_turns",
    )
    verified = replace(
        _fixed_verification(1, True),
        scenarioid=None,
        data={
            **_fixed_verification(1, True).data,
            "role": "refactor",
            "phase": "consolidation",
            "controls": {"cov": _executed(mode="measure", output="r/cov.log")},
        },
    )

    report = _report(tmp_path, [call, verified])

    assert "| consolidación | 1 (consolidación) | verde (arreglado por Lictor; antes format) |" in (
        report
    )
    measures = report.split("## Controles en medición")[1].split("##")[0]
    assert "**cov** (consolidación, intento 1 (consolidación)): correcto" in measures
    assert _section(report, "Arreglos de Lictor").startswith(
        "- **consolidación**, intento 1 (consolidación): format: salvó el intento"
    )
    turns = report.split("## Turnos del agente")[1].split("\n## ")[0]
    # The cut call's attempt passed its verification: not lost.
    assert "| refactor | 1 | 40 | 40 | 1 | 1 | 0 |" in turns


def test_the_report_records_the_agents_harness_and_says_it_doesnt_verify_it(
    tmp_path: Path,
) -> None:
    """0.37.0: the first declaration, its changes by call, and the rules a run doesn't apply."""
    decl = HarnessDeclaration(cli_version="2.1.346", model="claude-haiku-5-5", skills=("demo",))
    tokens = {"input": 1, "output": 1}
    events = [
        _event("lictor.run.started.v1", {"ignored_allow": {".claude/settings.json": 2}}),
        _turned(
            _call(None, 1, 0.5, tokens),
            harness=declaration_record(decl),
            harness_sha="a",
            context_at_start=18_000,
        ),
        _turned(
            _call("IVA-001", 1, 0.5, tokens),
            harness_changed=[{"field": "skills", "added": ["deploy"], "removed": []}],
            subagent_turns={"claude-sonnet-5-5": 2},
        ),
    ]

    report = _report(tmp_path, events)

    section = report.split("## Arnés del agente\n")[1].split("\n## ")[0]
    assert section.startswith("*Lictor registra el arnés; no lo verifica.*")
    assert "las instrucciones de usuario" in section
    assert "`.claude/settings.json` permite 2 reglas que no se aplican en un run" in section
    assert "- Skills: `demo`" in section
    assert "- Contexto al empezar: 18000 tokens" in section
    assert "- IVA-001, intento 1: skills +deploy" in section
    assert "- implementación: turnos de subagentes: claude-sonnet-5-5 2" in section


def test_the_report_sets_the_prompts_measure_beside_the_context_the_backend_declared(
    tmp_path: Path,
) -> None:
    """0.38.2, H4c and H5 of P7: what the run's start measured of the driver's prompt, the
    context its first call read against the window the backend declared."""
    decl = HarnessDeclaration(cli_version="2.1.346", model="claude-haiku-5-5")
    measure = {"bytes": 147_276, "tokens": 49_092, "window": 200_000}
    events = [
        _event("lictor.run.started.v1", {"driver_prompt_measure": measure}),
        _turned(
            _call(None, 1, 0.5, {"input": 1, "output": 1}),
            harness=declaration_record(decl),
            harness_sha="a",
            context_at_start=83_859,
            context_window=1_000_000,
        ),
    ]

    section = _report(tmp_path, events).split("## Arnés del agente\n")[1].split("\n## ")[0]

    assert (
        "- Contexto al empezar: 83859 tokens de 1000000 (lo que declara el backend)\n"
        "- El prompt del driver, medido al empezar el run en su peor caso y con las "
        "instrucciones del proyecto: unos 49092 tokens\n"
    ) in section


def test_the_report_tells_what_every_call_started_with_whatever_its_role(tmp_path: Path) -> None:
    """0.39.0, D2: an implementer's call counts as a driver's, from its own prompt's size."""
    events = [
        _event("lictor.run.started.v1", {"instruction_bytes": 6_300}),
        _turned(
            _call("IVA-001", 1, 0.37, {}), context_at_start=39_379, prompt={"bytes": 9_190}, turns=3
        ),
        _turned(
            _call(None, 1, 1.02, {}), context_at_start=44_340, prompt={"bytes": 20_779}, turns=14
        ),
    ]

    section = _report(tmp_path, events).split("## Contexto de partida\n")[1].split("\n## ")[0]

    assert section.startswith(
        "- En el run `run-1`, 2 llamadas medidas: cada una empezó con entre 39.379 y 44.340 "
        "tokens, y al menos 36.315 no eran del prompt de Lictor."
    )
    assert "las instrucciones del proyecto (unos 2.100)" in section
    assert "arnés del agente" not in section.lower()
    assert "- *Sin medir:" in _report(tmp_path, [])


def test_a_consolidation_stopped_before_any_attempt_has_no_section(tmp_path: Path) -> None:
    """0.38.2, H8 of P7: the journal keeps the stop; the report says nothing of a consolidation
    the run never needed, as before. One stopped by the budget is told."""
    quiet = _event(
        "lictor.run.consolidated.v1",
        {"phase": "consolidation", "attempt": 0, "outcome": "stopped", "stopped": "nothing"},
    )
    budget = _event(
        "lictor.run.consolidated.v1",
        {"phase": "consolidation", "attempt": 0, "outcome": "stopped", "stopped": "budget"},
    )
    run = _summary_run()

    assert "## Consolidación" not in _report(tmp_path, [*run[:-1], quiet, run[-1]])
    told = _report(tmp_path, [*run[:-1], budget, run[-1]])
    assert "- Terminada: detenida por presupuesto." in told.split("## Consolidación")[1]


# The controls of the run's end (0.38.0, amendment of ADR-0007).

_RUN_CONTROLS = [{"id": "unit", "level": "L2", "mode": "block", "min_score": None}]


def _run_verified(step: str, *, failed: bool = False, ms: int = 9_000) -> Event:
    return _event(
        "lictor.run.verified.v1",
        {
            "head": "a" * 40,
            "tree": "t",
            "blocked": ["unit"] if failed else [],
            "reasons": {"unit": "falló el test x"} if failed else {},
            "step": step,
            "controls": {"unit": _executed(passed=not failed, duration_ms=ms)},
            "duration_ms": ms,
        },
    )


def test_a_journal_without_run_controls_has_no_section_of_the_runs_end(tmp_path: Path) -> None:
    report = _report(tmp_path, [_started(), _verify_event({})])

    assert "## Controles del final del run" not in report


def test_the_section_tells_each_control_as_its_execution_left_it(tmp_path: Path) -> None:
    events = [
        _started(run_controls=_RUN_CONTROLS),
        _run_verified(".lictor/runs/run-1/run-stage", failed=True),
        _event("lictor.run.finished.v1", {"exit_code": 20}),
    ]

    report = _report(tmp_path, events)

    section = _section(report, "Controles del final del run")
    assert section == (
        f"Sobre `{'a' * 12}`, en `.lictor/runs/run-1/run-stage`:\n"
        "- **unit**: falla, falló el test x"
    )
    assert report.index("## Controles del final del run") < report.index(
        "## Controles solo en `lictor check`"
    )
    assert "| unit | 1 |" in _section(report, "Duración de los controles")


_NOT_NEEDED = "No hizo falta: el run no cambió el árbol que comprobó al empezar."
_NOT_RUN = "No se ejecutaron: el run paró antes de su final."


@pytest.mark.parametrize(
    ("finished", "said"),
    [
        pytest.param({"exit_code": 0, "run_unchecked": []}, _NOT_NEEDED, id="tree-unchanged"),
        # The fact, never the code: a run that ends in 11 or 10 with its tree as it started.
        pytest.param({"exit_code": 11, "run_unchecked": []}, _NOT_NEEDED, id="unchanged-with-11"),
        pytest.param({"exit_code": 10, "run_unchecked": ["unit"]}, _NOT_RUN, id="stopped-early"),
        pytest.param({"exit_code": 30, "run_unchecked": ["unit"]}, _NOT_RUN, id="early-with-30"),
        pytest.param(None, _NOT_RUN, id="not-finished"),
        pytest.param({"exit_code": 0, "run_unchecked": "unit"}, _NOT_RUN, id="not-a-list"),
    ],
)
def test_without_an_execution_the_section_says_why(
    tmp_path: Path, finished: dict[str, object] | None, said: str
) -> None:
    events = [
        _started(run_controls=_RUN_CONTROLS),
        *([_event("lictor.run.finished.v1", finished)] if finished is not None else []),
    ]

    section = _section(_report(tmp_path, events), "Controles del final del run")

    assert section == f"- **unit** (L2, bloquea)\n- *{said}*"


def test_an_execution_over_a_tree_that_changed_afterwards_says_so(tmp_path: Path) -> None:
    events = [
        _started(run_controls=_RUN_CONTROLS),
        _run_verified("r/run-stage"),
        _event("lictor.run.finished.v1", {"exit_code": 10, "run_unchecked": ["unit"]}),
    ]

    section = _section(_report(tmp_path, events), "Controles del final del run")

    assert section.endswith(
        "- *El árbol cambió después de esa ejecución: sobre el último HEAD quedan sin comprobar.*"
    )


def test_two_executions_of_the_same_tree_tell_the_last_and_time_both(tmp_path: Path) -> None:
    events = [
        _started(run_controls=_RUN_CONTROLS),
        _run_verified("r/run-stage", failed=True, ms=5_000),
        _run_verified("r/run-stage-r1", ms=7_000),
    ]

    report = _report(tmp_path, events)

    section = _section(report, "Controles del final del run")
    assert "- **unit**: correcto, 7 s" in section
    assert "Se ejecutaron 2 veces sobre el mismo árbol" in section
    assert "| unit | 2 |" in _section(report, "Duración de los controles")
    # No scenario's verification: the report's times tell both executions apart.
    assert "- **Duración total**: agente 0 s, verificación 0 s, final del run 12 s" in report
    assert "- **Tiempo en tests**: verificación 0 s, final del run 12 s." in report


def test_a_run_whose_end_ran_nothing_tells_no_time_of_it(tmp_path: Path) -> None:
    odd = _run_verified("r/run-stage")
    events = [
        _started(run_controls=_RUN_CONTROLS),
        replace(odd, data={**odd.data, "duration_ms": "9"}),
        _event("lictor.run.finished.v1", {"exit_code": 0, "run_unchecked": []}),
    ]

    assert "final del run" not in _section(_report(tmp_path, events), "Pirámide de tests")


def test_the_report_suggests_the_runs_end_for_a_heavy_control_that_never_failed(
    tmp_path: Path,
) -> None:
    unit = CommandControl("unit", "L2", "pytest {out}", "junit")
    lint = CommandControl("lint", "L1", "ruff", "exit-code")
    verifications = [
        _event(
            "lictor.verify.finished.v2",
            {
                "attempt": n,
                "ok": True,
                "controls": {
                    "unit": _executed(duration_ms=9_700),
                    "lint": _executed(passed=n != 3, duration_ms=9_700),
                },
            },
            "IVA-001",
        )
        for n in range(1, 11)
    ]
    log = InMemoryEventLog([_started(), *verifications])
    use_case = BuildReport(log, controls=[unit, lint])

    report = use_case.execute(BuildReportRequest(project_root=tmp_path, run_id="run-1")).content

    durations = _section(report, "Duración de los controles")
    told = "- unit tardó 10 s \N{MULTIPLICATION SIGN} 10 ejecuciones (1 min 37 s) y no falló"
    assert told in durations
    assert "lint tardó" not in durations


def test_the_report_tells_what_the_services_did_and_nothing_without_them(tmp_path: Path) -> None:
    """0.38.1: per service, its starts per verification and in the red, and what went wrong."""
    served = _verify_event({}, services={"db": {"starts": 2, "start_ms": 3000, "died": 1}})
    measured = _event(
        "lictor.driver.measured.v1", {"attempt": 1, "services": {"db": {"starts": 3}}}
    )

    report = _report(tmp_path, [measured, served])
    plain = _report(tmp_path, [_verify_event({})])

    assert "## Servicios" in report
    assert "- **db**: 1 verificaciones; arranques por verificación 2,0 de media" in report
    assert "arranques en el rojo 3; muertes 1" in report
    assert "Servicios" not in plain


def test_the_services_of_the_runs_end_count_as_one_more_verification(tmp_path: Path) -> None:
    """The check at the run's end (0.38.0) starts what its controls need too."""
    served = _verify_event({}, services={"db": {"starts": 1, "start_ms": 1000}})
    at_end = _event(
        "lictor.run.verified.v1",
        {"controls": {}, "blocked": [], "services": {"db": {"starts": 3, "start_ms": 1000}}},
    )

    report = _report(tmp_path, [served, at_end])
    without = _report(tmp_path, [served, _event("lictor.run.verified.v1", {"controls": {}})])

    assert "- **db**: 2 verificaciones; arranques por verificación 2,0 de media" in report
    assert "- **db**: 1 verificaciones" in without


@pytest.mark.parametrize("closing", ["sealed", "rejected", "checked"])
def test_the_red_counts_what_the_event_that_closes_it_tells(tmp_path: Path, closing: str) -> None:
    """F1a (0.38.3): the measures carry the red and its impostors, the closing event the rest;
    with a red check that says how long it took, or without."""
    measured = _event(
        "lictor.driver.measured.v1", {"attempt": 1, "services": {"db": {"starts": 3}}}
    )
    data = {"attempt": 1, "services": {"db": {"starts": 1}}}

    for timing in ({}, {"duration_ms": 1000, "phases": {}}):
        closed = _event(f"lictor.driver.{closing}.v1", {**data, **timing})
        assert "arranques en el rojo 4" in _report(tmp_path, [measured, closed])


def test_the_services_of_the_start_count_as_one_more_verification(tmp_path: Path) -> None:
    """F1b (0.38.3): the controls on HEAD and the probe start services too."""
    started = _event("lictor.run.started.v1", {"services": {"db": {"starts": 3}}})
    served = _verify_event({}, services={"db": {"starts": 1}})

    report = _report(tmp_path, [started, served])
    without = _report(tmp_path, [_event("lictor.run.started.v1", {}), served])

    assert "- **db**: 2 verificaciones; arranques por verificación 2,0 de media" in report
    assert "- **db**: 1 verificaciones" in without


def test_report_tells_what_commands_left_for_the_next_one(tmp_path: Path) -> None:
    """0.38.2: what the commit lacks, with who left it, in one line; a ⚠ for each command that
    changed versioned files (C5 of P7-C)."""
    events = [
        _verify_event(
            {
                "lint": _executed(left_behind=[".ruff_cache/"]),
                "gen": _executed(left_behind=[".ruff_cache/", "out/"], restored=["api.py"]),
            }
        ),
        _verify_event({"lint": _executed(left_behind=[".ruff_cache/"])}, attempt=2),
    ]

    section = _report(tmp_path, events).split("## Entre órdenes")[1].split("\n## ")[0]

    assert section.strip().splitlines() == [
        "- Entre órdenes se quitó: `.ruff_cache/` (lint, gen), `out/` (gen)",
        "- ⚠ La orden gen cambió ficheros versionados (api.py): la siguiente no los ve. Si otro "
        "control comprobaba ese cambio, únelos en una orden.",
    ]


def test_report_has_no_between_commands_section_when_nothing_was_left(tmp_path: Path) -> None:
    report = _report(tmp_path, [_verify_event({"lint": _executed()})])

    assert "## Entre órdenes" not in report


# --- 0.38.2 (P7-B): greens asserted without a terminal, apart --------------------------------

_UNATTENDED_START = "abcdef1234567890"


def test_a_green_asserted_without_a_terminal_is_told_apart_everywhere(tmp_path: Path) -> None:
    """O1 and mutant 4: the scenarios' table, its own list (from this run and from the trailers
    of an earlier one) and the summary; never among those answered at a terminal."""

    def green(sid: str, via: str) -> dict[str, object]:
        marks = {"commit": sid[-1] * 40, "by_lictor": True, "run": "r-0"}
        return {
            "id": sid,
            "name": sid,
            "green": {**marks, "asserted_by": "Bea <b@x>", "asserted_via": via},
        }

    scenarios = [
        {"id": "A-001", "name": "A-001"},
        {"id": "A-002", "name": "A-002"},
        green("B-003", "unattended"),
        green("B-004", "terminal"),
    ]
    asserted = {"commit": "a" * 40, "by": "Ana <ana@x>", "interface": "sin impostor"}
    events = [
        _event("lictor.spec.loaded.v1", {"scenarios": scenarios}),
        _event("lictor.scenario.asserted.v1", {**asserted, "via": "unattended"}, "A-001"),
        _event("lictor.scenario.asserted.v1", {**asserted, "via": "terminal"}, "A-002"),
    ]

    report = _report(tmp_path, events)

    assert "| A-001 | A-001 | verde (afirmado sin terminal) |" in report
    assert "| A-002 | A-002 | verde (afirmado) |" in report
    by_hand = _section(report, "Verdes registrados a mano")
    apart = _section(report, "Afirmados sin terminal (lo permite `lictor.json`)")
    assert "A-002" in by_hand
    assert "B-004" in by_hand
    assert "A-001" not in by_hand
    assert "B-003" not in by_hand
    assert (
        "- **A-001**: afirmado sin terminal, con la identidad Ana <ana@x> en esta ejecución en "
        f"`{'a' * 12}`; Lictor no lo ha probado: sin impostor"
    ) in apart
    assert (
        "- **B-003**: afirmado sin terminal, con la identidad Bea <b@x> en un run en "
        f"`{'3' * 12}`; Lictor no lo ha probado"
    ) in apart
    assert "terminal," not in apart.replace("sin terminal,", "")
    assert UNATTENDED_NOTE in apart
    assert (
        "- **Afirmados sin terminal**: 2 (1 en esta ejecución): nadie respondió a la pregunta"
    ) in report


def test_without_greens_asserted_without_a_terminal_the_report_is_the_one_before(
    tmp_path: Path,
) -> None:
    events = _asserted_run({"asserted": ["A-001"], "declined": ["A-002"]}, "A-001")

    report = _report(tmp_path, events)

    assert "sin terminal" not in report
    assert "## Afirmados" not in report


def test_a_start_that_allows_it_is_told_beside_the_level_of_proof(tmp_path: Path) -> None:
    """O6: said whether or not any green was asserted so; a start without it says nothing."""
    proof = {"level": "basico", "gaps": [{"code": "sin_controles"}]}
    allowing = {"proof": proof, "assertion": {"unattended": True, "commit": _UNATTENDED_START}}

    report = _report(tmp_path, [_event("lictor.run.started.v1", allowing)])
    plain = _report(tmp_path, [_event("lictor.run.started.v1", {"proof": proof})])

    _, told = report.split("- **Nivel de prueba**: ")[1].splitlines()[:2]
    assert told == f"- {unattended_line(_UNATTENDED_START)}"
    assert "sin terminal" not in plain
    assert report.replace(f"{told}\n", "") == plain


def test_the_report_says_what_the_greens_with_a_service_from_outside_are_worth(
    tmp_path: Path,
) -> None:
    """0.39.0 (ADR-0031): one line in the summary, over greens and assertions; none without."""
    loaded = _event("lictor.spec.loaded.v1", {"scenarios": [{"id": "A-001", "name": "A-001"}]})
    greens = [
        _event("lictor.scenario.green.v1", {"commit": "c", "external": ["app"]}, "A-001"),
        _event("lictor.scenario.green.v1", {"commit": "c"}, "A-002"),
    ]
    asserted = _event(
        "lictor.scenario.asserted.v1", {"commit": "c", "external": ["app", "cola"]}, "A-003"
    )

    report = _report(tmp_path, [loaded, *greens, asserted])

    assert (
        "- **Servicios de fuera**: 1 verde y 1 afirmación se verificaron con servicios de fuera "
        "(app, cola): Lictor comprobó que respondían, no qué ejecutan."
    ) in report
    assert "Servicios de fuera" not in _report(tmp_path, [loaded, greens[1]])


def _decided(attempt: int, signal: str, raw: str, what: str = "") -> Event:
    data = {"role": "implement", "attempt": attempt, "signal": signal, "raw": raw}
    decisions = {"decisions": [{"what": what, "where": "src/iva.py"}]} if what else {}
    return _event("lictor.agent.finished.v1", {**data, **decisions}, "IVA-001")


def test_the_report_tells_the_decisions_of_the_green_attempt_alone(tmp_path: Path) -> None:
    """0.39.0: the last call before the green, also one that declared a conflict."""
    report = _report(
        tmp_path,
        [
            _decided(1, "ok", "001", "la rechazada"),
            _decided(1, "rate_limited", "002", "la cortada"),
            _decided(2, "spec_conflict", "003", "la buena"),
            _event("lictor.scenario.green.v1", {"attempt": 2, "commit": "c1"}, "IVA-001"),
        ],
    )

    section = report.split("## Decisiones del agente donde la especificación calla\n")[1]
    assert section.split("\n## ")[0].strip().splitlines()[2:] == [
        "- **IVA-001**:",
        "  - la buena (`src/iva.py`)",
    ]
    assert "rechazada" not in report
    assert "cortada" not in report


def test_without_decisions_the_report_has_no_section_for_them(tmp_path: Path) -> None:
    green = _event("lictor.scenario.green.v1", {"attempt": 1, "commit": "c1"}, "IVA-001")

    assert "Decisiones del agente" not in _report(tmp_path, [_decided(1, "ok", "001"), green])


def test_report_counts_the_asserted_whose_test_calls_no_code(tmp_path: Path) -> None:
    """0.39.0, O9: what stops being proved is told in the summary, each scenario once."""
    kinds = {
        "INS-003": "interface_final:fuera_del_proceso",
        "INS-005": "interface_final:pasa_con_otro_valor",
        "INS-007": "interface_final:fuera_del_proceso",
        "INS-001": "respecified",
    }

    def asserted(*sids: str) -> str:
        events = [
            _event("lictor.scenario.asserted.v1", {"commit": "c", "kind": kinds[sid]}, sid)
            for sid in sids
        ]
        return _report(tmp_path, events)

    line = "- **Afirmados sin que su test llame al código desde sus pasos**: "
    assert (
        f"{line}3 (INS-003, INS-005, INS-007); de ellos, con un test que sigue pasando "
        "con otros valores: 1\n"
    ) in asserted("INS-003", "INS-005", "INS-007", "INS-001", "INS-003")
    assert line not in asserted("INS-001")


def _entries_run(**started: object) -> list[Event]:
    """A driver without stubs whose only test went in by the CLI, and its green."""
    step = {"index": 0, "kind": "when", "line": 5, "entries": ["cli"], "finding": "entra"}
    entry = {"IVA-001": {"entered": ["cli"], "steps": [{**step, "entered": ["cli"]}]}}
    accepted = {"IVA-001": {"verdict": "accepted", "kind": "red"}}
    sealed = {"attempt": 1, "stub_impostors": 0, "scenarios": accepted}
    points = {"entered": {}, "below": [], "unobserved": [], "outside": []} if started else {}
    scenarios = [{"id": "IVA-001", "name": "n", "file": "f"}]
    return [
        _event("lictor.run.started.v1", started),
        _event("lictor.spec.loaded.v1", {"scenarios": scenarios}),
        _event("lictor.driver.measured.v1", {"attempt": 1, "entry": entry if started else None}),
        _event("lictor.driver.sealed.v1", {**sealed, **points}),
        _event("lictor.scenario.green.v1", {"attempt": 1, "commit": "c1"}, "IVA-001"),
    ]


def test_an_asserted_green_that_names_a_point_outside_is_only_in_the_assertions(
    tmp_path: Path,
) -> None:
    """0.39.0 (P4b): three scenarios name the same point outside. The two a person asserted are
    told by what a person asserted, with their point; the one with a plain green, by its step."""
    outside = "interface_final:fuera_del_proceso"
    other_value = "interface_final:pasa_con_otro_valor"
    kinds = {"INS-003": outside, "INS-005": other_value, "INS-007": "red"}
    step = {"index": 0, "kind": "when", "line": 5, "entries": ["instalacion"], "finding": "fuera"}
    entry = {
        sid: {"entered": [], "steps": [{**step, "entered": [], "outside": ["instalacion"]}]}
        for sid in kinds
    }
    accepted = {
        sid: {"verdict": "accepted" if kind == "red" else "to_assert", "kind": kind}
        for sid, kind in kinds.items()
    }
    points = {"entered": {}, "below": [], "unobserved": [], "outside": list(kinds)}
    events = [
        _event("lictor.run.started.v1", {"entry_points": {"points": [], "below": []}}),
        _event(
            "lictor.spec.loaded.v1",
            {"scenarios": [{"id": sid, "name": "n", "file": "f"} for sid in kinds]},
        ),
        _event("lictor.driver.measured.v1", {"attempt": 1, "entry": entry}),
        _event(
            "lictor.driver.sealed.v1",
            {"attempt": 1, "stub_impostors": 0, "scenarios": accepted, **points},
        ),
        _event("lictor.scenario.green.v1", {"attempt": 1, "commit": "c1"}, "INS-007"),
        *(
            _event(
                "lictor.scenario.asserted.v1",
                {
                    "commit": "c2",
                    "kind": kinds[sid],
                    "by": "Ana",
                    "via": "terminal",
                    "interface": "no llama al código",
                    "entry_point": ["instalacion"],
                },
                sid,
            )
            for sid in ("INS-003", "INS-005")
        ),
    ]

    report = _report(tmp_path, events)

    asserted = "Afirmados sin que su test llame al código desde sus pasos"
    assert (
        f"- **{asserted}**: 2 (INS-003, INS-005); de ellos, con un test que sigue pasando con "
        "otros valores: 1\n"
    ) in report
    unproved = _section(report, "Verdes que no prueban la interfaz que nombran")
    assert "**INS-007**" in unproved
    assert "INS-003" not in unproved
    assert "INS-005" not in unproved
    lines = [line for line in report.splitlines() if line.startswith("- **INS-00")]
    told = [line for line in lines if "; afirmado por `instalacion`; Lictor no lo ha" in line]
    assert [line[:13] for line in told] == ["- **INS-003**", "- **INS-005**"]


def test_the_report_tells_where_each_scenario_goes_in(tmp_path: Path) -> None:
    report = _report(tmp_path, _entries_run(entry_points={"points": [], "below": []}))

    assert "- **IVA-001**: solo con el código que había; entra por `cli`\n" in report
    assert "- En «Tests que prueba un solo valor»: 1 (IVA-001)\n" in report
    assert "| IVA-001 | Cuando, línea 5 | `cli` | entra | `cli` | en el rojo |" in report
    assert "## Verdes que no prueban la interfaz que nombran\n- *Ninguno" in report
    assert "## Base de pruebas\n- *Sin medir" in report


def test_a_project_without_entry_points_only_hears_of_the_unmoved_greens(tmp_path: Path) -> None:
    report = _report(tmp_path, _entries_run())

    assert "- **IVA-001**: solo con el código que había\n" in report
    assert "## Verdes que ninguna constante movió\n" in report
    for title in ("Por dónde entra", "Verdes que no prueban", "Base de pruebas"):
        assert f"## {title}" not in report
