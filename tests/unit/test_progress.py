"""Unit tests for what a run tells while it works, folded from its journal (F10, F11)."""

from dataclasses import replace
from typing import Any

import pytest

from lictor import cli
from lictor.domain.assertion import unattended_line
from lictor.domain.declared_conflict import conflict_record, judge_declaration
from lictor.domain.driver_measures import Crowded, DriverMeasures, measures_record
from lictor.domain.line_span import LineSpan
from lictor.domain.model import ConflictDeclaration, Event
from lictor.domain.progress import (
    RunProgress,
    StatusView,
    api_start_record,
    calls_by_role,
    calls_text,
    cost_text,
    describe_status,
    duration_text,
    fix_line,
    id_ranges,
    node_text,
    pending_detail,
    person_tests_of,
    red_interference_text,
    red_timing_text,
    released_how,
    status_text,
    to_assert_line,
)
from lictor.domain.results import VERIFY_FINISHED
from lictor.domain.rewritten import Rewritten, unreadable
from lictor.domain.run_standing import Awaiting, ResumeRefusal, Resumption


def _verified(
    scenario: str, attempt: int, *, ok: bool, failed_at: str | None = None, duration_ms: int = 0
) -> Event:
    """A `verify.finished.v2` whose one control took `duration_ms`."""
    control = {
        "outcome": "executed",
        "mode": "block",
        "exit_code": 0,
        "duration_ms": duration_ms,
        "timed_out": False,
        "output_path": "r/lint.log",
        "judgement": "judged",
        "passed": True,
        "reason": None,
        "score": None,
        "cases": {},
    }
    data = {"attempt": attempt, "ok": ok, "failed_at": failed_at, "controls": {"lint": control}}
    return replace(_event("verify.finished", scenario, **data), type=VERIFY_FINISHED)


def _event(kind: str, scenario: str | None = None, **data: Any) -> Event:
    return Event(
        id="x",
        type=f"lictor.{kind}.v1",
        source="lictor/0.2.0",
        time="2026-11-06T10:00:00Z",
        runid="R1",
        scenarioid=scenario,
        data=data,
    )


def _spec(*ids: str, green: tuple[str, ...] = ()) -> Event:
    scenarios = [
        {"id": sid, **({"green": {"commit": "c" * 40}} if sid in green else {})} for sid in ids
    ]
    return _event("spec.loaded", scenario_count=len(ids), scenarios=scenarios)


def _finished(owner: str | None, cost: float, ms: int, signal: str = "ok") -> Event:
    role = "implement" if owner else "driver"
    return _event(
        "agent.finished", owner, role=role, attempt=1, signal=signal, cost_usd=cost, duration_ms=ms
    )


def _lines(progress: RunProgress, *events: Event) -> list[str]:
    return [line for event in events for line in progress.observe(event)]


@pytest.mark.parametrize(
    ("usd", "text"), [(0.0, "0,00 $"), (0.12, "0,12 $"), (0.125, "0,12 $"), (3.456, "3,46 $")]
)
def test_cost_is_written_the_spanish_way(usd: float, text: str) -> None:
    assert cost_text(usd) == text


def test_cost_can_keep_more_decimals() -> None:
    assert cost_text(0.0434, decimals=4) == "0,0434 $"


@pytest.mark.parametrize(
    ("ms", "text"),
    [
        (0, "0 s"),
        (400, "0 s"),
        (59_400, "59 s"),
        (59_600, "1 min"),
        (125_000, "2 min 5 s"),
        (3_600_000, "1 h"),
        (3_660_000, "1 h 1 min"),
    ],
)
def test_duration_reads_as_a_person_says_it(ms: int, text: str) -> None:
    assert duration_text(ms) == text


@pytest.mark.parametrize(
    ("count", "text"), [(0, "0 llamadas"), (1, "1 llamada"), (2, "2 llamadas")]
)
def test_calls_agree_in_number(count: int, text: str) -> None:
    assert calls_text(count) == text


@pytest.mark.parametrize(
    ("status", "text"),
    [("green", "verde"), ("pending", "pendiente"), ("quarantined", "en cuarentena"), ("x", "x")],
)
def test_statuses_are_in_spanish(status: str, text: str) -> None:
    assert status_text(status) == text


def test_nodes_are_named_by_what_they_do() -> None:
    assert node_text("implement") == "implementar"
    assert node_text("build_driver") == "escribir el driver"
    assert node_text("assert_scenarios") == "probar lo que queda por afirmar"
    assert node_text("commit_assertions") == "registrar la afirmación"
    assert node_text("desconocido") == "desconocido"


def test_the_spec_says_how_many_scenarios_and_how_many_are_green() -> None:
    progress = RunProgress()

    assert progress.observe(_spec("A-001", "A-002", "A-003", green=("A-002",))) == [
        "Escenarios: 3 (1 en verde, 2 pendientes)."
    ]
    assert progress.previous == ["A-002"]


def test_a_call_starting_says_who_and_which_attempt_of_how_many() -> None:
    progress = RunProgress()

    driver = _event("agent.started", role="driver", attempt=1, max_attempts=2)
    implement = _event("agent.started", "A-001", role="implement", attempt=2, max_attempts=3)

    assert _lines(progress, driver, implement) == [
        "driver: escribiendo el driver, intento 1 de 2…",
        "A-001: implementando, intento 2 de 3…",
    ]


def test_a_repair_says_which_attempt_it_repairs_and_what_rejected_it() -> None:
    """0.39.0: only an attempt that starts from the one before says so."""
    progress = RunProgress()
    rejected = _verified("A-001", 1, ok=False, failed_at="L0-supresiones")
    rejected = replace(rejected, data={**rejected.data, "role": "implement"})
    call = {"role": "implement", "max_attempts": 3}

    assert _lines(
        progress,
        rejected,
        _event("agent.started", "A-001", attempt=2, repairs=1, **call),
        _event("agent.started", "A-001", attempt=3, repairs=None, **call),
    )[1:] == [
        "A-001: implementando, intento 2 de 3; repara el intento 1, rechazado en L0-supresiones…",
        "A-001: implementando, intento 3 de 3…",
    ]


def test_a_call_without_a_known_limit_gives_only_its_attempt() -> None:
    event = _event("agent.started", "A-001", role="implement", attempt=1, max_attempts=0)

    assert RunProgress().observe(event) == ["A-001: implementando, intento 1…"]


def test_a_sealed_driver_says_its_calls_and_cost() -> None:
    progress = RunProgress()

    lines = _lines(
        progress, _finished(None, 0.03, 1000), _finished(None, 0.04, 1000), _event("driver.sealed")
    )

    assert lines == ["driver: sellado (2 llamadas, 0,07 $)."]


def test_a_call_that_never_started_is_no_call_of_the_agent() -> None:
    """S41: as the report counts it, so the terminal and the report add up the same."""
    progress = RunProgress()
    never = _event("agent.finished", None, role="driver", attempt=0, status="not_started")

    lines = _lines(progress, never, _finished(None, 0.03, 1000), _event("driver.sealed"))

    assert lines == ["driver: sellado (1 llamada, 0,03 $)."]


def test_the_progress_adds_each_finished_call_by_role_and_model() -> None:
    progress = RunProgress()
    _lines(
        progress,
        _event("agent.finished", None, role="driver", model="m-d-1", turns=4, cost_usd=0.5),
        _event("agent.finished", "A", role="implement", model="m-i-1", effort="low", turns=2),
    )

    assert progress.by_model.record() == [
        {
            "role": "driver",
            "model": "m-d-1",
            "effort": None,
            "calls": 1,
            "turns": 4,
            "cost_usd": 0.5,
        },
        {
            "role": "implement",
            "model": "m-i-1",
            "effort": "low",
            "calls": 1,
            "turns": 2,
            "cost_usd": 0.0,
        },
    ]


_TIMED = {
    "duration_ms": 75_000,
    "phases": {
        "red": {"runs": 1, "duration_ms": 9_000},
        "interface": {"runs": 2, "duration_ms": 16_000},
    },
}


def test_a_sealed_driver_says_how_long_its_red_took_and_where() -> None:
    lines = _lines(RunProgress(), _finished(None, 0.03, 1000), _event("driver.sealed", **_TIMED))

    assert lines == [
        "driver: sellado (1 llamada, 0,03 $, rojo en 1 min 15 s: aceptación 9 s; "
        "interfaz 16 s en 2 ejecuciones)."
    ]


def test_a_rejected_driver_says_how_long_its_red_took() -> None:
    event = _event("driver.rejected", attempt=1, reason="sobrevive", **_TIMED)

    assert RunProgress().observe(event) == [
        "driver: el intento 1 se rechazó (sobrevive; rojo en 1 min 15 s: aceptación 9 s; "
        "interfaz 16 s en 2 ejecuciones)."
    ]


def test_the_terminal_warns_of_runs_told_to_be_alone_that_ran_more() -> None:
    """0.36.0: what the report says, also as it happens, of the red check and the probe."""
    crowded = DriverMeasures(red={}, crowded=(Crowded("impostor-1-solos", 1, 17),))
    measured = _event("driver.measured", attempt=1, **measures_record(crowded))
    alone = _event("driver.measured", attempt=1, **measures_record(DriverMeasures(red={})))
    probe = _event("assertion.crowded", crowded=[{"run": "interfaz-mas", "told": 1, "ran": 3}])

    assert RunProgress().observe(measured) == [
        "⚠ driver: Ejecuciones que debían juzgar solos los tests nuevos y corrieron más: "
        "`impostor-1-solos` corrió 17 tests de 1."
    ]
    assert RunProgress().observe(alone) == []
    assert RunProgress().observe(_event("driver.measured", attempt=1)) == []
    assert RunProgress().observe(probe) == [
        "⚠ prueba del final: Ejecuciones que debían juzgar solos los tests nuevos y corrieron "
        "más: `interfaz-mas` corrió 3 tests de 1."
    ]
    assert RunProgress().observe(_event("assertion.crowded", crowded="x")) == []


def test_heads_driver_judged_first_is_told_and_its_seal_and_rejection_say_so() -> None:
    """0.36.0, attempt 0: the terminal says no agent was called before the red check."""
    one = _event("driver.planned", head_first=True, pending=["IVA-003"], named=["IVA-003"])
    two = _event("driver.planned", head_first=True, pending=["A", "B"], named=["A", "B"])

    assert RunProgress().observe(one) == [
        "driver: se juzga el de HEAD antes de llamar a ningún agente; sus ficheros nombran el "
        "escenario pendiente."
    ]
    assert RunProgress().observe(two) == [
        "driver: se juzga el de HEAD antes de llamar a ningún agente; sus ficheros nombran los "
        "2 escenarios pendientes."
    ]
    assert RunProgress().observe(_event("driver.planned", head_first=False, pending=["A"])) == []
    assert RunProgress().observe(_event("driver.rejected", attempt=0, reason="mapeo")) == [
        "driver: el driver de HEAD (sin agente) se rechazó (mapeo)."
    ]
    assert RunProgress().observe(_event("driver.sealed", attempt=0)) == [
        "driver: el de HEAD, sellado (0 llamadas, 0,00 $)."
    ]


def test_a_green_says_its_attempt_time_and_cost() -> None:
    progress = RunProgress()

    lines = _lines(
        progress,
        _finished("A-001", 0.05, 60_000),
        _verified("A-001", 1, ok=True, duration_ms=5000),
        _finished("A-001", 0.07, 55_000),
        _verified("A-001", 2, ok=True, duration_ms=5000),
        _event("scenario.green", "A-001", attempt=2),
    )

    assert lines == ["A-001: verde, intento 2, 2 min 5 s, 0,12 $."]
    assert progress.implemented == ["A-001"]


def test_a_failed_verification_says_where() -> None:
    progress = RunProgress()

    lines = _lines(
        progress,
        _verified("A-001", 1, ok=False, failed_at="L1-lint"),
        _verified("A-001", 2, ok=False),
    )

    assert lines == ["A-001: el intento 1 falló en L1-lint.", "A-001: el intento 2 falló."]


def test_a_service_that_died_or_was_stopped_by_force_is_told_at_once() -> None:
    """0.38.1: the verification's result stands; the person hears what its services did."""
    verified = _verified("A-001", 1, ok=False, failed_at="L1-lint")
    services = {"db": {"starts": 1, "died": 1}, "api": {"starts": 1, "forced_stops": 1}}
    troubled = replace(verified, data={**verified.data, "services": services})
    calm = replace(verified, data={**verified.data, "services": {"db": {"starts": 2}}})

    assert _lines(RunProgress(), troubled) == [
        "⚠ El servicio 'db': muertes 1",
        "⚠ El servicio 'api': paradas forzadas 1",
        "A-001: el intento 1 falló en L1-lint.",
    ]
    assert _lines(RunProgress(), calm) == ["A-001: el intento 1 falló en L1-lint."]


def test_a_service_forced_at_the_runs_end_is_told_before_its_controls() -> None:
    """The check at the run's end starts services too (0.38.0 with 0.38.1)."""
    verified = _event(
        "run.verified", controls={}, services={"db": {"starts": 1, "forced_stops": 1}}
    )

    assert _lines(RunProgress(), verified) == ["⚠ El servicio 'db': paradas forzadas 1"]
    assert _lines(RunProgress(), _event("run.verified", controls={})) == []


def test_a_service_in_trouble_at_the_start_is_told_with_it() -> None:
    """F1b (0.38.3): the controls on HEAD and the probe start services too; a stop that left
    processes alive is a measure, for the report alone."""
    services = {
        "db": {"starts": 1, "forced_stops": 1},
        "api": {"starts": 1, "survivor_stops": 1},
        "cola": {"starts": 1, "died": 2},
    }

    before = _lines(RunProgress(), _event("run.started"))

    assert _lines(RunProgress(), _event("run.started", services=services)) == [
        *before,
        "⚠ El servicio 'db': paradas forzadas 1",
        "⚠ El servicio 'cola': muertes 2",
    ]


def test_collateral_greens_go_on_one_line_once_they_end() -> None:
    progress = RunProgress()

    held = _lines(
        progress,
        _event("scenario.green", "A-002", collateral=True),
        _event("scenario.green", "A-003", collateral=True),
    )
    released = progress.observe(_event("agent.started", "A-004", attempt=1, max_attempts=3))

    assert held == []
    assert released == [
        "A-002, A-003: verdes colaterales, sin llamar al agente.",
        "A-004: implementando, intento 1 de 3…",
    ]
    assert progress.collateral == ["A-002", "A-003"]


def _by(kind: str, commit: str, scenario: str) -> dict[str, str]:
    return {"kind": kind, "commit": commit, "scenario": scenario}


def test_each_collateral_names_the_commit_that_turned_it_green_and_its_scenario() -> None:
    """0.36.0: a line per commit, so the person reads whose work each collateral was."""
    progress = RunProgress()

    held = _lines(
        progress,
        _event(
            "scenario.green",
            "A-003",
            collateral=True,
            origin=_by("implementation", "db4787d0", "A-002"),
        ),
        _event(
            "scenario.green",
            "A-004",
            collateral=True,
            origin=_by("implementation", "db4787d0", "A-002"),
        ),
        _event(
            "scenario.green", "A-005", collateral=True, origin=_by("refactor", "fe12abc9", "A-002")
        ),
    )

    assert held == []
    assert progress.flush() == [
        "A-003, A-004: verdes colaterales por db4787d, de A-002, sin llamar al agente.",
        "A-005: verde colateral por fe12abc, del refactor de A-002, sin llamar al agente.",
    ]
    assert progress.collateral == ["A-003", "A-004", "A-005"]
    assert progress.origins["A-005"].kind == "refactor"


def test_a_green_the_code_met_before_the_run_is_no_collateral() -> None:
    """0.36.0: a sealed driver's test passing at the red check is a weak scenario, not a
    sibling's work: it counts with those already met."""
    progress = RunProgress()
    before = {"kind": "before_run", "commit": "aaaaaaa1"}

    _lines(
        progress,
        _event("scenario.green", "A-002", collateral=True, origin=before),
        _event("scenario.green", "A-003", collateral=True, origin=before),
        _event("scenario.green", "A-004", collateral=True, proof="interface", origin=before),
    )

    assert progress.flush() == [
        "A-002, A-003: ya se cumplían antes del run: sus tests, del driver sellado, ya pasaban, "
        "sin llamar al agente.",
        "A-004: ya se cumplía; su test comprueba el resultado, sin llamar al agente.",
    ]
    assert (progress.collateral, progress.already_met) == ([], ["A-002", "A-003", "A-004"])


def test_a_single_green_the_code_met_before_the_run_is_singular() -> None:
    progress = RunProgress()
    progress.observe(
        _event(
            "scenario.green",
            "A-002",
            collateral=True,
            origin={"kind": "before_run", "commit": "aaaaaaa1"},
        )
    )

    assert progress.flush() == [
        "A-002: ya se cumplía antes del run: su test, del driver sellado, ya pasaba, sin llamar "
        "al agente."
    ]
    assert progress.already_met_sealed == ["A-002"]


def test_status_tells_a_green_the_code_met_before_the_run_from_one_the_interface_proved() -> None:
    """0.36.0: both are «ya se cumplía»; only the interface's was proved by an impostor."""
    before = {"kind": "before_run", "commit": "aaaaaaa1"}
    progress = _folded(
        _spec("A-001", "A-002"),
        _event("scenario.green", "A-001", collateral=True, origin=before),
        _event("scenario.green", "A-002", collateral=True, proof="interface", origin=before),
    )
    status = {"A-001": "green", "A-002": "green"}
    view = StatusView(
        run_id="R1",
        next_nodes=[],
        values={"status": status},
        progress=progress,
        by_hand=frozenset(),
        max_attempts=3,
        max_driver_attempts=2,
    )

    lines = describe_status(view)
    payload = cli._status_payload(view, cli._People())

    assert lines[lines.index("Escenarios:") + 1 :] == [
        "  - A-001: verde (ya se cumplía antes del run)",
        "  - A-002: verde (ya se cumplía)",
    ]
    assert payload["greens"]["already_met"] == ["A-001", "A-002"]
    assert payload["greens"]["already_met_sealed"] == ["A-001"]
    assert payload["greens"]["origins"]["A-001"] == {"kind": "before_run", "commit": "aaaaaaa1"}


def test_a_single_collateral_green_is_singular_and_flush_releases_it() -> None:
    progress = RunProgress()
    progress.observe(_event("scenario.green", "A-002", collateral=True))

    assert progress.flush() == ["A-002: verde colateral, sin llamar al agente."]
    assert progress.flush() == []


def test_a_failed_call_that_keeps_the_attempt_says_so() -> None:
    progress = RunProgress()

    assert progress.observe(_finished("A-001", 0.0, 10, signal="error")) == [
        "A-001: la llamada al agente falló; se repite sin gastar el intento."
    ]
    assert progress.observe(_finished(None, 0.0, 10, signal="rate_limited")) == []


def _declared(owner: str | None, declaration: ConflictDeclaration, pending: set[str]) -> Event:
    role = "implement" if owner else "driver"
    conflict = judge_declaration(declaration, role=role, pending=pending, driver_roots=())
    event = _finished(owner, 0.0, 10, signal="spec_conflict" if conflict.stops else "ok")
    return replace(event, data={**event.data, "conflict": conflict_record(conflict)})


def test_a_declared_conflict_says_the_attempt_is_still_verified() -> None:
    progress = RunProgress()
    declared = ConflictDeclaration("{}", True, scenarios=("A-002",), reason="choca")

    assert progress.observe(_declared("A-001", declared, {"A-001"})) == [
        "A-001: el agente declara un conflicto en A-001 (con A-002); su intento se verifica "
        "igualmente y, si pasa, queda en verde."
    ]


def test_the_driver_tells_which_conflicts_stop_it() -> None:
    progress = RunProgress()
    stops = ConflictDeclaration("{}", True, scenarios=("RIT-003", "CON-006"))
    no_id = ConflictDeclaration("{}", True, scenarios=("CON-006",))
    empty = ConflictDeclaration("{}", True)

    assert _lines(
        progress,
        _declared(None, stops, {"RIT-003"}),
        _declared(None, no_id, {"RIT-003"}),
        _declared(None, empty, {"RIT-003"}),
    ) == [
        "driver: declara un conflicto en RIT-003 (con CON-006); su intento se comprueba "
        "igualmente.",
        "driver: declara un conflicto sin un escenario pendiente (nombra CON-006), que no para la "
        "ejecución; su intento se comprueba como cualquier otro.",
    ]


def test_a_driver_sealed_with_a_conflict_warns_of_it() -> None:
    progress = RunProgress()
    conflict = judge_declaration(
        ConflictDeclaration("{}", True, scenarios=("RIT-003", "CON-006")),
        role="driver",
        pending={"RIT-003"},
        driver_roots=(),
    )

    lines = progress.observe(_event("driver.sealed", conflict=conflict_record(conflict)))

    assert lines[-1] == "⚠ driver: sellado con un conflicto declarado en RIT-003 (con CON-006)."


def test_the_driver_steps_that_need_no_agent_are_told() -> None:
    progress = RunProgress()

    lines = _lines(
        progress,
        _event("driver.rejected", attempt=1, reason="sin_prueba"),
        _event("driver.checked"),
        _event("scenario.reopened", "A-001"),
        _event("scenario.reregistered", "A-001"),
    )

    assert lines == [
        "driver: el intento 1 se rechazó (sin_prueba).",
        "driver: el driver sellado sigue siendo válido.",
        "A-001: reabierto, su especificación cambió desde su verde.",
        "A-001: sigue pasando con la especificación nueva; registrado sin agente.",
    ]
    assert progress.reregistered == ["A-001"]


def test_a_quarantine_says_why_and_what_it_cost() -> None:
    progress = RunProgress()

    lines = _lines(
        progress,
        _finished("A-001", 0.1, 10),
        _event("scenario.quarantined", "A-001", reason="intentos agotados"),
    )

    assert lines == ["A-001: en cuarentena (intentos agotados), 1 llamada, 0,10 $."]
    assert progress.quarantined == ["A-001"]


def test_the_run_ends_with_how_many_decisions_stand() -> None:
    """0.39.0: those of the attempt that ended green, never the rejected one's."""
    called = {"role": "implement", "signal": "ok", "status": "ok"}

    lines = _lines(
        RunProgress(),
        _spec("A-001"),
        _event("agent.finished", "A-001", **called, attempt=1, decisions=[{"what": "no"}]),
        _event("agent.finished", "A-001", **called, attempt=2, decisions=[{"what": "sí"}]),
        _event("scenario.green", "A-001", attempt=2),
        _event("run.finished", exit_code=0),
    )

    assert lines[-1] == (
        "El agente declaró 1 decisión donde la especificación calla; detalle en report.md."
    )
    assert lines[-2].startswith("Total: ")


def test_a_quarantine_a_later_green_makes_pass_leaves_it_once_on_a_line_of_its_own() -> None:
    """S70: counted green, no longer quarantined, and not held with the plain collaterals."""
    progress = RunProgress()

    lines = _lines(
        progress,
        _spec("A-001", "A-002", "A-003"),
        _event("scenario.quarantined", "A-001", reason="intentos agotados"),
        _event("scenario.green", "A-002", attempt=1),
        _event(
            "scenario.green",
            "A-001",
            collateral=True,
            quarantined="intentos agotados",
            origin={"kind": "implementation", "commit": "db4787d1", "scenario": "A-002"},
        ),
        _event("run.finished", exit_code=0),
    )

    assert lines[-2:] == [
        "A-001: sale de cuarentena (intentos agotados): en verde por db4787d, de A-002.",
        "Total: 0 llamadas, 0,00 $; 2 en verde, 0 en cuarentena, 1 pendiente.",
    ]
    assert progress.quarantined == []
    assert progress.collateral == ["A-001"]


def test_the_runs_end_tells_what_its_calls_started_with_over_their_prompts() -> None:
    """0.39.0, D2: the least of every role's calls, before the total; nothing without a measure."""
    calls = [
        _event("agent.finished", "A-001", role="implement", context_at_start=n, prompt=prompt)
        for n, prompt in ((40_000, {"bytes": 9_000}), (31_000, {"bytes": 3_000}), (5, None))
    ]

    lines = _lines(RunProgress(), _spec("A-001"), *calls, _event("run.finished", exit_code=0))

    assert lines[-2] == (
        "Contexto de partida: al menos 30.000 tokens por llamada fuera del prompt de Lictor, "
        "2 llamadas medidas."
    )
    assert lines[-1].startswith("Total: 3 llamadas")
    unmeasured = _lines(
        RunProgress(), _spec("A-001"), calls[2], _event("run.finished", exit_code=0)
    )
    assert not [line for line in unmeasured if line.startswith("Contexto de partida")]


def test_a_quarantine_a_refactor_makes_pass_says_so() -> None:
    progress = RunProgress()
    progress.observe(_event("scenario.quarantined", "A-001", reason="spec_conflict"))

    lines = progress.observe(
        _event(
            "scenario.green",
            "A-001",
            collateral=True,
            quarantined="spec_conflict",
            origin={"kind": "refactor", "commit": "1a2b3c4d", "scenario": "A-002"},
        )
    )

    assert lines == [
        "A-001: sale de cuarentena (spec_conflict): en verde por 1a2b3c4, del refactor de A-002."
    ]


def test_lictors_fix_of_an_attempt_is_told_with_its_verification() -> None:
    """S71: what ran and what it changed; a fixed attempt that still fails says both."""
    fixed = {
        "controls": ["format"],
        "commands": ["fmt"],
        "files": ["src/a.py"],
        "discarded": None,
    }
    ok = replace(_verified("A-001", 1, ok=True), data={"attempt": 1, "ok": True, "fixed": fixed})
    failed = _verified("A-001", 2, ok=False, failed_at="unit")
    failed = replace(failed, data={**failed.data, "fixed": {**fixed, "files": ["a", "b"]}})

    assert RunProgress().observe(ok) == [
        "A-001: intento 1: Lictor aplicó `fmt` (format, 1 fichero) y verificó de nuevo."
    ]
    assert RunProgress().observe(failed) == [
        "A-001: intento 2: Lictor aplicó `fmt` (format, 2 ficheros) y verificó de nuevo.",
        "A-001: el intento 2 falló en unit.",
    ]


def test_a_discarded_fix_says_why() -> None:
    fixed = {"controls": ["format"], "commands": ["fmt"], "discarded": "no cambió nada"}
    event = _verified("A-001", 1, ok=False, failed_at="format")
    event = replace(event, data={**event.data, "fixed": fixed})

    assert RunProgress().observe(event) == [
        "A-001: intento 1: Lictor no aplicó el arreglo de format (no cambió nada).",
        "A-001: el intento 1 falló en format.",
    ]


def test_lictors_fix_of_the_consolidation_names_it() -> None:
    fixed = {"controls": ["format"], "commands": ["fmt"], "files": ["src/a.py"], "discarded": None}
    event = replace(
        _verified("A-001", 1, ok=True),
        scenarioid=None,
        data={"attempt": 1, "ok": True, "fixed": fixed, "phase": "consolidation"},
    )

    assert fix_line(event) == [
        "consolidación: intento 1: Lictor aplicó `fmt` (format, 1 fichero) y verificó de nuevo."
    ]


def test_the_end_gives_the_totals() -> None:
    progress = RunProgress()

    lines = _lines(
        progress,
        _spec("A-001", "A-002", "A-003", "A-004", green=("A-001",)),
        _finished(None, 0.05, 10),
        _finished("A-002", 0.1, 10),
        _event("scenario.green", "A-002", attempt=1),
        _event("scenario.green", "A-003", collateral=True),
        _event("run.finished", exit_code=0),
    )

    assert lines[-2:] == [
        "A-003: verde colateral, sin llamar al agente.",
        "Total: 2 llamadas, 0,15 $; 3 en verde, 0 en cuarentena, 1 pendiente.",
    ]
    assert (progress.calls, round(progress.cost_usd, 2)) == (2, 0.15)


def test_a_run_that_never_loaded_its_spec_gives_no_totals() -> None:
    assert RunProgress().observe(_event("run.finished", exit_code=40)) == []


def test_the_start_and_a_resume_are_told() -> None:
    progress = RunProgress()

    lines = _lines(
        progress, _event("run.started"), _event("run.resumed", resume_node="build_driver")
    )

    assert lines == [
        "Entorno de verificación listo.",
        "Reanudando la ejecución: escribir el driver.",
    ]


def test_events_it_does_not_know_say_nothing() -> None:
    assert RunProgress().observe(_event("agent.denied", "A-001")) == []


def test_spend_is_kept_per_owner() -> None:
    progress = RunProgress()
    _lines(progress, _finished(None, 0.05, 10), _finished("A-001", 0.1, 20))

    assert progress.spend("driver").calls == 1
    assert progress.spend("A-001").agent_ms == 20
    assert progress.spend("nadie").calls == 0


def _status(
    next_nodes: list[str],
    values: dict[str, Any],
    progress: RunProgress | None = None,
    by_hand: frozenset[str] = frozenset(),
) -> list[str]:
    return describe_status(
        StatusView(
            run_id="R1",
            next_nodes=next_nodes,
            values=values,
            progress=progress or RunProgress(),
            by_hand=by_hand,
            max_attempts=3,
            max_driver_attempts=2,
        )
    )


def _folded(*events: Event) -> RunProgress:
    progress = RunProgress()
    _lines(progress, *events)
    return progress


def test_status_of_a_run_in_progress_names_the_scenario_and_its_attempt() -> None:
    progress = _folded(
        _spec("A-001", "A-002", "A-003", "A-004"),
        _finished(None, 0.07, 10),
        _finished("A-001", 0.05, 10),
        _event("scenario.green", "A-001", attempt=1),
        _event(
            "scenario.green",
            "A-002",
            collateral=True,
            origin={"kind": "implementation", "commit": "db4787d0", "scenario": "A-001"},
        ),
        _finished("A-003", 0.01, 10),
    )
    values = {
        "current": "A-003",
        "attempt": 1,
        "status": {"A-001": "green", "A-002": "green", "A-003": "pending", "A-004": "pending"},
    }

    lines = _status(["implement"], values, progress)

    assert lines == [
        "Ejecución: R1",
        "Estado: sin terminar; siguiente paso: implementar.",
        "Escenario en curso: A-003, intento 2 de 3.",
        "Verdes: 2 de 4 (1 implementado, 1 colateral). En cuarentena: 0. Pendientes: 2.",
        "Agente: 3 llamadas, 0,13 $ (driver: 1 llamada, 0,07 $).",
        "Escenarios:",
        "  - A-001: verde (implementado)",
        "  - A-002: verde (colateral por db4787d, de A-001)",
        "  - A-003: pendiente (en curso)",
        "  - A-004: pendiente",
    ]


def test_status_groups_the_pending_scenarios_on_one_line() -> None:
    """F38: 27 pending scenarios were listed one by one under a summary that already counts them."""
    ids = [f"DNI-{n:03d}" for n in range(1, 28)]
    status = {sid: "pending" for sid in ids} | {"DNI-001": "green", "DNI-011": "quarantined"}
    progress = _folded(_spec(*ids), _event("scenario.green", "DNI-001", attempt=1))

    lines = _status(["implement"], {"current": "DNI-002", "attempt": 0, "status": status}, progress)

    assert lines[lines.index("Escenarios:") + 1 :] == [
        "  - DNI-001: verde (implementado)",
        "  - DNI-002: pendiente (en curso)",
        "  - DNI-011: en cuarentena",
        "  - DNI-003 a DNI-010, DNI-012 a DNI-027: pendientes",
    ]


def test_status_groups_the_greens_from_before_as_it_groups_the_pending() -> None:
    """F42: after F38, the 27 greens of an earlier run were still listed one by one."""
    ids = [f"DNI-{n:03d}" for n in range(1, 30)]
    status = dict.fromkeys(ids, "green")
    progress = _folded(
        _spec(*ids, green=tuple(ids[:27])),
        _event("scenario.green", "DNI-028", attempt=1),
        _event("scenario.green", "DNI-029", collateral=True),
    )

    lines = _status([], {"status": status}, progress, by_hand=frozenset({"DNI-005"}))

    assert lines[lines.index("Escenarios:") + 1 :] == [
        "  - DNI-005: verde (registrado a mano)",
        "  - DNI-028: verde (implementado)",
        "  - DNI-029: verde (colateral)",
        "  - DNI-001 a DNI-004, DNI-006 a DNI-027: verdes (de antes)",
    ]


@pytest.mark.parametrize(
    ("ids", "expected"),
    [
        (["A-001"], "A-001"),
        (["A-001", "A-002"], "A-001, A-002"),
        (["A-001", "A-002", "A-003"], "A-001 a A-003"),
        (["A-001", "A-003", "A-004", "A-005", "B-006"], "A-001, A-003 a A-005, B-006"),
        (["A-009", "A-010", "A-011"], "A-009 a A-011"),
        (["A-1", "A-2", "A-03"], "A-1, A-2, A-03"),
        (["X", "Y", "Z"], "X, Y, Z"),
        (["A-001", "A-002", "A-005", "A-006", "A-007", "A-003", "A-004"], "A-001 a A-007"),
        (["B-002", "A-009", "B-001"], "A-009, B-001, B-002"),
        (["A-001", "A", "A-002", "A-003"], "A, A-001 a A-003"),
    ],
)
def test_consecutive_ids_are_written_as_a_range(ids: list[str], expected: str) -> None:
    assert id_ranges(ids) == expected


def test_status_counts_the_attempt_being_verified_as_it_is() -> None:
    lines = _status(["verify"], {"current": "A-001", "attempt": 2, "status": {"A-001": "pending"}})

    assert "Escenario en curso: A-001, intento 2 de 3." in lines


def test_status_while_the_driver_is_written_gives_its_attempt() -> None:
    lines = _status(["build_driver"], {"driver_attempts": 1, "status": {"A-001": "pending"}})

    assert "Driver: intento 2 de 2." in lines
    assert not any(line.startswith("Escenario en curso") for line in lines)


def test_status_tells_whether_an_unfinished_run_can_go_on_and_the_command() -> None:
    def lines(verdict: Resumption) -> list[str]:
        return describe_status(
            StatusView(
                run_id="R1",
                next_nodes=["pause"],
                values={"status": {}},
                progress=RunProgress(),
                by_hand=frozenset(),
                max_attempts=3,
                max_driver_attempts=2,
                resumption=verdict,
                name="uno",
            )
        )

    refused = lines(Resumption("goes_on", ResumeRefusal("cambió", "undo_or_start_over")))

    assert lines(Resumption("goes_on"))[1:3] == [
        "Estado: sin terminar, se puede reanudar; siguiente paso: pausa.",
        "Para seguir: sigue con `lictor run --branch uno`.",
    ]
    assert refused[1:3] == [
        "Estado: sin terminar, no se puede reanudar: cambió; siguiente paso: pausa.",
        "Para seguir: si fuiste tú, deshazlo y relanza, o empieza de nuevo con "
        "`lictor run --new --branch uno`.",
    ]


def test_status_of_a_red_check_gives_the_driver_attempt_being_checked() -> None:
    lines = _status(["red_check"], {"driver_attempts": 1, "status": {}})

    assert "Driver: intento 1 de 2." in lines


def test_status_of_attempt_0_names_heads_driver_not_an_agents_attempt() -> None:
    """Fable's review (B2): attempt 0 is outside the agent's attempts."""
    head = {"driver_attempts": 0, "head_first": True, "status": {}}

    assert "Driver: el driver de HEAD (sin agente), antes de los 2 intentos del agente." in (
        _status(["red_check"], head)
    )
    assert "Driver: intento 1 de 2." in _status(["build_driver"], head)
    assert "Driver: intento 1 de 2." in _status(["red_check"], {**head, "driver_attempts": 1})


def test_status_of_a_paused_run_names_where_it_resumes() -> None:
    values = {"current": "A-001", "attempt": 0, "resume_to": "implement", "status": {}}

    lines = _status(["pause"], values)

    assert "Estado: sin terminar; siguiente paso: pausa." in lines
    assert "Escenario en curso: A-001, intento 1 de 3." in lines


def test_status_of_a_finished_run_gives_its_code_and_reason_in_spanish() -> None:
    values = {
        "exit_code": 30,
        "exit_reason": "A-002 en cuarentena",
        "current": "A-002",
        "status": {"A-001": "green", "A-002": "quarantined"},
    }
    progress = _folded(_spec("A-001", "A-002", green=("A-001",)))

    lines = _status([], values, progress, by_hand=frozenset({"A-001"}))

    assert lines[1:3] == ["Estado: terminada con código 30.", "Motivo: A-002 en cuarentena"]
    assert "Verdes: 1 de 2 (1 de antes). En cuarentena: 1. Pendientes: 0." in lines
    assert "Agente: 0 llamadas, 0,00 $." in lines
    assert "  - A-001: verde (registrado a mano)" in lines
    assert "  - A-002: en cuarentena" in lines
    assert not any(line.startswith("Escenario en curso") for line in lines)
    assert not any("None" in line for line in lines)


def test_status_of_a_run_with_nothing_yet() -> None:
    lines = _status([], {})

    assert lines == [
        "Ejecución: R1",
        "Estado: sin empezar.",
        "Verdes: 0 de 0. En cuarentena: 0. Pendientes: 0.",
        "Agente: 0 llamadas, 0,00 $.",
    ]


def test_status_tells_greens_registered_again() -> None:
    progress = _folded(_spec("A-001", green=("A-001",)), _event("scenario.reregistered", "A-001"))

    lines = _status([], {"exit_code": 0, "status": {"A-001": "green"}}, progress)

    assert "Verdes: 1 de 1 (1 registrado de nuevo). En cuarentena: 0. Pendientes: 0." in lines
    assert "  - A-001: verde (registrado de nuevo)" in lines


# The refactor after each implemented green (ADR-0010): its own lines, and its spend apart.


def _refactor_call(owner: str, cost: float, ms: int, signal: str = "ok") -> Event:
    return _event(
        "agent.finished",
        owner,
        role="refactor",
        attempt=1,
        signal=signal,
        cost_usd=cost,
        duration_ms=ms,
    )


def _refactored(owner: str, outcome: str, failed_at: str | None = None) -> Event:
    return replace(
        _event("scenario.refactored", owner, outcome=outcome, attempt=1, failed_at=failed_at),
        type="lictor.scenario.refactored.v1",
    )


def test_a_refactor_says_it_starts_without_an_attempt_count() -> None:
    started = _event("agent.started", "A-001", role="refactor", attempt=1, max_attempts=1)

    assert RunProgress().observe(started) == [
        "A-001: refactorizando sin cambiar el comportamiento…"
    ]


def test_a_refactor_costs_apart_from_its_green_and_counts_in_the_total() -> None:
    progress = RunProgress()
    lines = _lines(
        progress,
        _finished("A-001", 0.10, 1000),
        _event("scenario.green", "A-001", attempt=1),
        _refactor_call("A-001", 0.05, 2000),
        _refactored("A-001", "applied"),
    )

    assert lines == [
        "A-001: verde, intento 1, 1 s, 0,10 $.",
        "A-001: refactor aplicado, 2 s, 0,05 $.",
    ]
    assert progress.spend("A-001").calls == 1
    assert (progress.calls, round(progress.cost_usd, 2)) == (2, 0.15)
    assert progress.refactor_spend().calls == 1
    assert progress.refactors == {"A-001": "applied"}


@pytest.mark.parametrize(
    ("outcome", "failed_at", "line"),
    [
        ("unchanged", None, "A-001: refactor sin cambios, nada que mejorar, 0 s, 0,00 $."),
        (
            "discarded",
            "acceptance",
            "A-001: refactor descartado (falló en acceptance); el verde se queda, 0 s, 0,00 $.",
        ),
        ("discarded", None, "A-001: refactor descartado (falló); el verde se queda, 0 s, 0,00 $."),
    ],
)
def test_each_way_a_refactor_ends_has_its_line(
    outcome: str, failed_at: str | None, line: str
) -> None:
    assert RunProgress().observe(_refactored("A-001", outcome, failed_at)) == [line]


def test_a_skipped_refactor_says_why_and_what_was_outside() -> None:
    """Amendment of 0.31.0 of ADR-0010: nothing asked, no call."""
    nothing = replace(
        _refactored("A-001", "skipped"),
        data={"outcome": "skipped", "skipped": "no_findings", "outside": {"functions": 2}},
    )
    bare = replace(nothing, data={"outcome": "skipped", "skipped": "no_findings"})
    unmeasured = replace(nothing, data={"outcome": "skipped", "skipped": "no_measures"})
    progress = RunProgress()

    assert progress.observe(nothing) == [
        "A-001: refactor omitido, nada que pedir en lo que cambió (fuera: 2 funciones, 0 clones)."
    ]
    assert progress.refactors == {"A-001": "skipped"}
    assert RunProgress().observe(bare) == [
        "A-001: refactor omitido, nada que pedir en lo que cambió."
    ]
    assert RunProgress().observe(unmeasured) == [
        "A-001: refactor omitido, ningún control mide el código."
    ]


def test_an_applied_refactor_warns_when_it_rewrote_code_from_before_the_base() -> None:
    """S88: only what was there before the run's base, the driver's included, warns."""
    base = "b" * 40
    rewritten = {
        "base": base,
        "ref": "main",
        "prior": {},
        "prior_driver": {"tests/d.py": [[1, 2]]},
        "driver": {},
        "work": {"src/a.py": [[3, 3]]},
    }
    applied = _refactored("A-001", "applied")
    warned = replace(applied, data={**applied.data, "rewritten": rewritten})
    work_only = replace(
        applied, data={**applied.data, "rewritten": {**rewritten, "prior_driver": {}}}
    )

    assert RunProgress().observe(warned) == [
        "A-001: refactor aplicado, 0 s, 0,00 $.",
        f"⚠ A-001: el refactor reescribió código integrado en `main` (base `{base[:12]}`).",
    ]
    assert RunProgress().observe(work_only) == ["A-001: refactor aplicado, 0 s, 0,00 $."]


def test_a_failed_refactor_verification_is_told_once_by_its_outcome() -> None:
    verified = _verified("A-001", 1, ok=False, failed_at="acceptance", duration_ms=500)
    progress = RunProgress()

    assert progress.observe(replace(verified, data={**verified.data, "role": "refactor"})) == []
    assert progress.refactor_spend().verify_ms == 500
    assert progress.spend("A-001").verify_ms == 0


def test_a_failed_refactor_call_is_repeated_without_talk_of_attempts() -> None:
    assert RunProgress().observe(_refactor_call("A-001", 0.0, 0, signal="error")) == [
        "A-001: la llamada al agente falló; se repite."
    ]


def test_status_says_a_refactor_is_in_progress_and_spends_apart() -> None:
    progress = _folded(
        _spec("A-001", "A-002"),
        _finished("A-001", 0.10, 1000),
        _event("scenario.green", "A-001", attempt=1),
        _refactor_call("A-001", 0.05, 2000),
    )
    values = {"current": "A-001", "attempt": 1, "status": {"A-001": "green", "A-002": "pending"}}

    lines = _status(["verify_refactor"], values, progress)

    assert "Estado: sin terminar; siguiente paso: verificar el refactor." in lines
    assert "Escenario en curso: A-001, ya en verde; su refactor, sin reintento." in lines
    assert "  - A-001: verde (implementado, refactor en curso)" in lines
    assert "Agente: 2 llamadas, 0,15 $ (refactor: 1 llamada, 0,05 $)." in lines


def test_status_tells_a_refactor_paused_by_the_backend() -> None:
    values = {"current": "A-001", "resume_to": "refactor", "status": {"A-001": "green"}}

    lines = _status(["pause"], values)

    assert "Escenario en curso: A-001, ya en verde; su refactor, sin reintento." in lines


def test_every_refactor_adds_to_the_refactor_spend() -> None:
    verified = _verified("A-002", 1, ok=True, duration_ms=1000)
    first = _verified("A-001", 1, ok=True, duration_ms=500)
    progress = _folded(
        _refactor_call("A-001", 0.05, 2000),
        replace(first, data={**first.data, "role": "refactor"}),
        _refactor_call("A-002", 0.10, 3000),
        replace(verified, data={**verified.data, "role": "refactor"}),
    )

    total = progress.refactor_spend()
    assert (total.calls, round(total.cost_usd, 2), total.agent_ms, total.verify_ms) == (
        2,
        0.15,
        5000,
        1500,
    )
    assert progress.observe(_refactored("A-002", "applied")) == [
        "A-002: refactor aplicado, 4 s, 0,10 $."
    ]


def test_a_refactor_without_outcome_is_kept_as_it_came() -> None:
    progress = RunProgress()
    event = _refactored("A-001", "applied")
    progress.observe(replace(event, data={}))

    assert progress.refactors == {"A-001": ""}


def test_only_the_current_green_says_its_refactor_is_in_progress() -> None:
    values = {
        "current": "A-001",
        "resume_to": "refactor",
        "status": {"A-001": "green", "A-002": "green"},
    }

    lines = _status(["pause"], values, by_hand=frozenset({"A-002"}))

    assert "  - A-001: verde (refactor en curso)" in lines
    assert "  - A-002: verde (registrado a mano)" in lines


def test_status_splits_the_driver_and_the_refactor_spend() -> None:
    progress = _folded(_finished(None, 0.01, 1000), _refactor_call("A-001", 0.02, 1000))

    lines = _status([], {"status": {}}, progress)

    assert (
        "Agente: 2 llamadas, 0,03 $ (driver: 1 llamada, 0,01 $; refactor: 1 llamada, 0,02 $)."
        in (lines)
    )


def test_one_green_from_before_and_two_waiting_read_in_the_specs_order() -> None:
    progress = _folded(_spec("A-003", "A-001", "A-002", green=("A-003",)))
    status = {"A-001": "pending", "A-002": "pending", "A-003": "green"}

    lines = _status(["implement"], {"current": None, "status": status}, progress)

    assert lines[-2:] == ["  - A-003: verde (de antes)", "  - A-001, A-002: pendientes"]


def test_the_scenarios_go_in_the_specs_order_not_the_checkpoints() -> None:
    progress = _folded(_spec("A-001", "A-002"))
    status = {"A-002": "green", "A-001": "green"}

    lines = _status([], {"status": status}, progress, by_hand=frozenset({"A-001", "A-002"}))

    assert lines[-2:] == [
        "  - A-001: verde (registrado a mano)",
        "  - A-002: verde (registrado a mano)",
    ]


def test_greens_the_code_already_met_go_on_a_line_of_their_own() -> None:
    """ADR-0011: proved by the impostor of the interface, not by a test that failed once."""
    progress = RunProgress()

    held = _lines(
        progress,
        _event("scenario.green", "A-002", collateral=True),
        _event("scenario.green", "A-003", collateral=True, proof="interface"),
        _event("scenario.green", "A-004", collateral=True, proof="interface"),
    )

    assert held == []
    assert progress.flush() == [
        "A-002: verde colateral, sin llamar al agente.",
        "A-003, A-004: ya se cumplían; sus tests comprueban el resultado, sin llamar al agente.",
    ]
    assert (progress.collateral, progress.already_met) == (["A-002"], ["A-003", "A-004"])


def test_a_single_green_already_met_is_singular() -> None:
    progress = RunProgress()
    progress.observe(_event("scenario.green", "A-002", collateral=True, proof="interface"))

    assert progress.flush() == [
        "A-002: ya se cumplía; su test comprueba el resultado, sin llamar al agente."
    ]
    assert progress.greens == []  # greens follow the spec's ids, and none was loaded


def test_status_tells_a_green_already_met_apart() -> None:
    progress = _folded(
        _spec("A-001", "A-002"),
        _event("scenario.green", "A-001", collateral=True, proof="interface"),
    )
    values = {"status": {"A-001": "green", "A-002": "pending"}, "exit_code": 0}

    lines = _status([], values, progress)

    assert "Verdes: 1 de 2 (1 ya se cumplía). En cuarentena: 0. Pendientes: 1." in lines
    assert "  - A-001: verde (ya se cumplía)" in lines
    assert progress.greens == ["A-001"]


def test_the_start_tells_what_the_controls_dont_see() -> None:
    spots = {"skipped": None, "spots": [], "lines": ["Tests sin control.", "Aceptados: 2."]}

    lines = _lines(RunProgress(), _event("run.started", blind_spots=spots))

    assert lines == [
        "Entorno de verificación listo.",
        "⚠ Lo que los controles no ven: Tests sin control.",
        "⚠ Lo que los controles no ven: Aceptados: 2.",
    ]


def test_the_start_tells_what_the_verification_lacks_of_its_dependencies() -> None:
    lines = _lines(
        RunProgress(), _event("run.started", dependencies=["Sin metadata.", 3], blind_spots=None)
    )

    assert lines == [
        "Entorno de verificación listo.",
        "⚠ Dependencias de la verificación: Sin metadata.",
    ]
    assert _lines(RunProgress(), _event("run.started", dependencies="no")) == [
        "Entorno de verificación listo."
    ]


def test_the_start_warns_of_a_drivers_prompt_near_the_context() -> None:
    lines = _lines(RunProgress(), _event("run.started", driver_prompt=["Ocupa mucho.", None]))

    assert lines == ["Entorno de verificación listo.", "⚠ Prompt del driver: Ocupa mucho."]
    assert _lines(RunProgress(), _event("run.started", driver_prompt="no")) == [
        "Entorno de verificación listo."
    ]


_BASIC = {"level": "basico", "gaps": [{"code": "entorno_sin_hash"}, {"code": "sin_controles"}]}


def test_the_start_warns_of_the_level_and_each_gap_and_says_no_environment_is_ready() -> None:
    lines = _lines(RunProgress(), _event("run.started", proof=_BASIC))

    assert lines[0] == "⚠ Nivel de prueba: básico. No se comprueba:"
    assert lines[1].startswith("  - No se comprueba que el test compare nada")
    assert lines[2].startswith("  - El entorno de verificación no se construye ni se vigila")
    assert lines[3].startswith("  - Un verde solo pasó la aceptación")
    assert "Entorno de verificación listo." not in lines


def test_a_proved_level_with_nothing_missing_is_not_warned_of() -> None:
    lines = _lines(
        RunProgress(), _event("run.started", proof={"level": "resultado_probado", "gaps": []})
    )

    assert lines == ["Entorno de verificación listo."]


def test_status_says_the_level_and_its_gaps() -> None:
    progress = _folded(_event("run.started", proof=_BASIC))

    assert progress.proof is not None
    assert "Nivel de prueba: básico (2 huecos; ver report.md)" in _status([], {}, progress)
    assert not any("Nivel de prueba" in line for line in _status([], {}))


def test_a_driver_sealed_with_tests_its_constants_couldnt_check_warns_of_them() -> None:
    """ADR-0021: the level is of the defences; what a seal left unchecked is said there."""
    progress = RunProgress()
    sealed = _event(
        "driver.sealed", stub_unchecked=["A-1", "A-2"], unchecked_why="sin_marca_con_codigo"
    )

    lines = _lines(progress, _finished(None, 0.03, 1000), sealed)

    assert lines == [
        "driver: sellado (1 llamada, 0,03 $).",
        "⚠ 2 tests aceptados sin comprobar: el driver no declaró ningún stub; escribió código "
        "sin la marca «lictor: no implementado»",
    ]
    assert progress.unchecked == 2


def test_tests_the_interface_left_unchecked_are_no_warning_of_the_seal() -> None:
    progress = RunProgress()
    sealed = _event("driver.sealed", stub_unchecked=["A-1"], unchecked_why="interfaz")

    assert _lines(progress, sealed) == ["driver: sellado (0 llamadas, 0,00 $)."]
    assert progress.unchecked == 0


def test_status_counts_the_tests_the_seal_left_unchecked() -> None:
    sealed = _event("driver.sealed", stub_unchecked=["A-1", "A-2"], unchecked_why="sin_stub")
    progress = _folded(_event("run.started", proof=_BASIC), sealed)

    status = _status([], {}, progress)

    level = status.index("Nivel de prueba: básico (2 huecos; ver report.md)")
    assert status[level + 1] == "2 tests del driver aceptados sin comprobar (ver report.md)"
    started = _folded(_event("run.started", proof=_BASIC))
    assert not any("sin comprobar" in line for line in _status([], {}, started))


def test_the_seal_names_the_tests_its_rule_couldnt_check() -> None:
    sealed = _event("driver.sealed", stub_unchecked=["A-1"], unchecked_why="sin_stub")

    assert _lines(RunProgress(), sealed)[1] == (
        "⚠ 1 tests aceptados sin comprobar (A-1): fallan con todas las constantes de sus stubs, y "
        "su rojo no llevaba «lictor: no implementado»"
    )


@pytest.mark.parametrize(
    ("driver", "implement", "refactor", "text"),
    [
        (1, 7, 7, " (driver: 1, implementación: 7, refactor: 7)"),
        (1, 0, 0, " (driver: 1)"),
        (0, 2, 0, " (implementación: 2)"),
        (0, 0, 0, ""),
    ],
)
def test_the_calls_are_split_by_every_role_that_had_any(
    driver: int, implement: int, refactor: int, text: str
) -> None:
    """S24: «15 (driver: 1, refactor: 7)» left the implementer's 7 out of the split."""
    assert calls_by_role(driver=driver, implement=implement, refactor=refactor) == text


def test_a_finished_run_without_a_reason_tells_none() -> None:
    lines = _status([], {"exit_code": 0, "exit_reason": "", "status": {}})

    assert "Estado: terminada con código 0." in lines
    assert not any(line.startswith("Motivo:") for line in lines)


_PAUSED_ON = conflict_record(
    judge_declaration(
        ConflictDeclaration("x", True, scenarios=("RIT-003", "CON-006")),
        role="driver",
        pending={"RIT-003"},
        driver_roots=(),
    )
)


def test_the_terminal_tells_the_conflicts_pause_and_the_decision() -> None:
    """0.32.0: the pause on its own line, and the decision when the resume applies it."""
    progress = RunProgress()

    lines = _lines(
        progress,
        _event("run.stopped", exit_code=50, reason="cuota"),
        _event("run.stopped", exit_code=11, pause="sealed_conflict", conflict=_PAUSED_ON),
        _event("conflict.decided", decision="hold", held=["RIT-003"]),
    )

    assert lines == [
        "⏸ driver: sellado con un conflicto en RIT-003 (con CON-006); se detiene antes de "
        "implementar: decide al reanudar.",
        "Conflicto del driver: la persona retuvo RIT-003; no se implementan ni pasan a verde "
        "como colaterales.",
    ]
    assert progress.held == ["RIT-003"]
    assert _lines(progress, _event("conflict.decided", decision="x")) == []


def test_the_total_counts_held_scenarios_apart() -> None:
    progress = RunProgress()

    lines = _lines(
        progress,
        _spec("A-001", "A-002", "A-003"),
        _event("conflict.decided", decision="hold", held=["A-003"]),
        _event("run.finished", exit_code=11),
    )

    assert lines[-1].endswith("0 en verde, 0 en cuarentena, 1 retenido, 2 pendientes.")


def test_a_green_warns_of_what_it_rewrote_before_the_base_and_of_the_conflicts_owner() -> None:
    """The same rule as the refactor (P4): a warning for code before the base, whoever wrote
    it; the conflict's scenario is said apart."""
    rewritten = Rewritten(
        prior={"services.py": (LineSpan(840, 840),)}, base="2" * 40, owners=("CON-006",)
    ).record()

    lines = _lines(
        RunProgress(),
        _event(
            "scenario.green",
            "RIT-003",
            attempt=1,
            rewritten=rewritten,
            conflict_owners=["CON-006"],
        ),
    )

    assert lines[1:] == [
        "⚠ RIT-003 reescribió código anterior a este run (base `222222222222`), de CON-006: "
        "`services.py` 840.",
        "⚠ RIT-003: CON-006 es el escenario con el que el driver declaró el conflicto.",
    ]


@pytest.mark.parametrize(
    ("owners", "told"),
    [
        ((), "de 1 commit sin escenario"),
        (("ORG-002",), "de ORG-002 y de 1 commit sin escenario"),
    ],
)
def test_a_green_counts_the_commits_without_a_scenario_it_rewrote(
    owners: tuple[str, ...], told: str
) -> None:
    rewritten = Rewritten(
        prior={"a.py": (LineSpan(4, 4),)},
        base="2" * 40,
        owners=owners,
        unowned=(("7" * 40, "fix: a mano"),),
    ).record()

    lines = _lines(RunProgress(), _event("scenario.green", "A-001", attempt=1, rewritten=rewritten))

    assert lines[1:] == [
        f"⚠ A-001 reescribió código anterior a este run (base `222222222222`), {told}: `a.py` 4."
    ]


def test_a_green_or_a_refactor_whose_rewritten_code_couldnt_be_read_says_so() -> None:
    """M3 of the code review of 0.32.0: the step stands, and the terminal says what's missing."""
    unread = unreadable("b" * 40, None, RuntimeError("sin git")).record()
    applied = _refactored("A-001", "applied")

    green = _lines(RunProgress(), _event("scenario.green", "A-001", attempt=1, rewritten=unread))
    refactor = RunProgress().observe(replace(applied, data={**applied.data, "rewritten": unread}))

    assert green[1:] == [
        "⚠ A-001: no se pudo saber qué código anterior reescribió su implementación "
        "(RuntimeError: sin git)."
    ]
    assert refactor[1:] == [
        "⚠ A-001: no se pudo saber qué código anterior reescribió el refactor "
        "(RuntimeError: sin git)."
    ]


def test_a_green_that_rewrote_only_this_runs_code_warns_of_nothing() -> None:
    rewritten = Rewritten(work={"a.py": (LineSpan(1, 1),)}, base="b").record()

    lines = _lines(RunProgress(), _event("scenario.green", "A-001", attempt=1, rewritten=rewritten))

    assert len(lines) == 1


def test_status_of_a_run_waiting_for_a_decision() -> None:
    lines = describe_status(
        StatusView(
            run_id="R1",
            next_nodes=["pause"],
            values={
                "status": {"RIT-003": "pending", "SUS-003": "pending", "A": "green"},
                "agent_signal": "sealed_conflict",
                "sealed_conflict": _PAUSED_ON,
            },
            progress=RunProgress(),
            by_hand=frozenset(),
            max_attempts=3,
            max_driver_attempts=2,
            resumption=Resumption("goes_on", awaiting="conflict"),
            name="f10",
        )
    )

    assert lines[1] == (
        "Estado: pausada, espera tu decisión sobre el conflicto del driver; siguiente paso: pausa."
    )
    assert lines[2].startswith(
        "Pausada por un conflicto del driver en RIT-003 (con CON-006): decide una persona, nunca "
        "el agente que orquesta."
    )
    assert "`lictor run --new --branch f10 --replace`" in lines[2]
    assert lines[3] == (
        "Para seguir: decide con `lictor run --branch f10 --conflict dismiss` o con "
        "`lictor run --branch f10 --conflict hold --hold <ID>`."
    )


def test_status_counts_and_names_the_held_scenarios() -> None:
    lines = _status(
        [], {"status": {"A": "green", "B": "pending", "C": "pending"}, "excluded": {"B": "held"}}
    )

    assert "Verdes: 1 de 3. En cuarentena: 0. Retenidos: 1. Pendientes: 1." in lines
    assert "  - B: pendiente (retenido por la persona)" in lines


def test_status_counts_and_names_what_is_left_to_assert() -> None:
    """A test that passes unproved stays pending until a person asserts it (ADR-0025): counted
    among the pending, and told which (P-A5 of the 0.33.0 pass)."""
    status = {"A": "green", "B": "pending", "C": "pending", "D": "pending"}
    lines = _status([], {"status": status, "excluded": {"B": "held", "C": "to_assert"}})

    assert "Verdes: 1 de 4. En cuarentena: 0. Retenidos: 1. Pendientes: 2 (1 sin probar)." in lines
    assert "  - C: pendiente (sin probar: lo decide una persona)" in lines


_PROBED = {
    "head": "h1",
    "ids": {"B": {"test": "test_b", "outcome": "unproved", "kind": "respecified"}},
}


def test_the_assertion_at_the_end_is_told_as_it_goes() -> None:
    """0.33.0: the pause, the person's decision and the green it asserted."""
    progress = RunProgress()

    paused = _lines(
        progress, _event("run.stopped", exit_code=11, pause="awaiting_assertion", waiting=["B"])
    )
    decided = _lines(
        progress,
        _event("assertion.decided", asserted=["B"], declined=["C"], by="Ana", via="terminal"),
    )
    asserted = _lines(
        progress, _event("scenario.asserted", "B", by="Ana", via="terminal", commit="c")
    )

    assert paused == ["⏸ al final: espera que una persona afirme B."]
    assert decided == [
        "Afirmación: afirmado en un terminal, con la identidad Ana: B; quedan sin afirmar C."
    ]
    assert asserted == [
        "B: verde, afirmado en un terminal, con la identidad Ana; Lictor no lo ha probado."
    ]
    assert progress.asserted == ["B"]


def test_a_sealed_driver_that_still_holds_names_what_is_left_to_assert() -> None:
    lines = _lines(RunProgress(), _event("driver.checked", to_assert=["B"]))

    assert lines[0] == "driver: el driver sellado sigue siendo válido."
    assert len(lines) == 2
    assert "B" in lines[1]


def test_status_of_a_run_waiting_for_an_assertion() -> None:
    lines = describe_status(
        StatusView(
            run_id="R1",
            next_nodes=["pause"],
            values={
                "status": {"A": "green", "B": "pending"},
                "agent_signal": "awaiting_assertion",
                "assertion_probe": _PROBED,
            },
            progress=RunProgress(),
            by_hand=frozenset(),
            max_attempts=3,
            max_driver_attempts=2,
            resumption=Resumption("goes_on", awaiting="assertion"),
            name="f10",
        )
    )

    assert any(
        line.startswith("Pausada al final: Lictor no pudo probar B, y lo afirma una persona")
        for line in lines
    )
    assert any("`lictor run --branch f10 --assert <ID>`" in line for line in lines)
    assert any("`lictor run --branch f10 --no-assert`" in line for line in lines)


def test_the_persons_tests_that_wait_come_from_the_state() -> None:
    """ADR-0026: by class name, those whose scenario isn't green yet, with what held them."""
    waits = {
        "B": [{"control": "people", "classname": "tests.b", "name": "test_b"}],
        "A": [{"control": "people", "classname": "tests.a", "name": "test_a"}],
    }

    def view(values: dict[str, Any]) -> StatusView:
        return StatusView(
            run_id="R1",
            next_nodes=[],
            values=values,
            progress=RunProgress(),
            by_hand=frozenset(),
            max_attempts=3,
            max_driver_attempts=2,
        )

    found = person_tests_of(
        view({"person_waits": waits, "person_held": {"B": "falla"}}), {"A": "green"}
    )

    assert found == [{"classname": "tests.b", "control": "people", "waits": "B", "held": "falla"}]
    held_badly = view({"person_waits": waits, "person_held": ["B"]})
    assert person_tests_of(held_badly, {})[1]["held"] is None
    assert person_tests_of(view({}), {}) == []


def test_status_tells_an_asserted_green_apart() -> None:
    lines = describe_status(
        StatusView(
            run_id="R1",
            next_nodes=[],
            values={"status": {"A": "green", "B": "green"}, "exit_code": 0},
            progress=RunProgress(previous=["A", "B"]),
            by_hand=frozenset({"A"}),
            asserted=frozenset({"B"}),
            max_attempts=3,
            max_driver_attempts=2,
        )
    )

    assert "  - A: verde (registrado a mano)" in lines
    assert "  - B: verde (afirmado)" in lines


def test_the_tests_a_driver_was_sealed_without_are_warned_of() -> None:
    progress = RunProgress()

    lines = _lines(progress, _event("driver.sealed", to_assert=["B", "C"]))

    assert lines[1] == (
        "⚠ B, C: sus tests pasan y Lictor no pudo probar que comprueben el resultado; quedan "
        "fuera del sello y los decide una persona."
    )
    assert progress.to_assert == ["B", "C"]
    assert to_assert_line(["B"]) == (
        "B: su test pasa y Lictor no pudo probar que compruebe el resultado; queda fuera del "
        "sello y lo decide una persona."
    )


def test_an_assertion_without_who_nor_how_names_no_one() -> None:
    """0.38.1: Lictor says how the answer arrived, never that a person gave it."""
    lines = _lines(RunProgress(), _event("scenario.asserted", "B", commit="c"))

    assert lines == ["B: verde, afirmado sin identidad; Lictor no lo ha probado."]


def _paused_view(values: dict[str, Any], awaiting: Awaiting, name: str | None) -> StatusView:
    return StatusView(
        run_id="R1",
        next_nodes=["pause"],
        values={"status": {"A": "green", "B": "pending", "C": "pending"}, **values},
        progress=RunProgress(),
        by_hand=frozenset(),
        max_attempts=3,
        max_driver_attempts=2,
        resumption=Resumption("goes_on", awaiting=awaiting),
        name=name,
    )


def test_status_names_every_test_waiting_for_an_assertion() -> None:
    probe = {
        "head": "h1",
        "ids": {
            "B": {"test": "test_b", "outcome": "unproved", "kind": "respecified"},
            "C": {"test": "test_c", "outcome": "unproved", "kind": "respecified"},
        },
    }
    values = {"agent_signal": "awaiting_assertion", "assertion_probe": probe}

    lines = describe_status(_paused_view(values, "assertion", "f10"))

    assert (
        "Pausada al final: Lictor no pudo probar B, C, y lo afirma una persona en su terminal, "
        "nunca el agente que orquesta."
    ) in lines


def test_status_of_a_conflict_pause_it_cant_read_still_says_how_to_start_over() -> None:
    lines = describe_status(_paused_view({"agent_signal": "sealed_conflict"}, "conflict", None))

    assert (
        "Pausada por un conflicto del driver: decide una persona, nunca el agente que orquesta. "
        "Para corregir los .feature, confírmalos en tu checkout y empieza de nuevo con "
        "`lictor run --new --branch <nombre> --replace`."
    ) in lines


def test_the_end_counts_what_the_person_did_not_assert_as_pending() -> None:
    """P-A5 of the 0.33.0 pass: the total said «1 sin probar, 0 pendientes» while the exit said
    the scenario «queda pendiente». It stays pending (ADR-0025), and the total says which."""
    progress = RunProgress()

    lines = _lines(
        progress,
        _spec("A", "B", "C", "D"),
        _event("driver.sealed", to_assert=["B", "C"]),
        _event("scenario.green", "A", attempt=1),
        _event("assertion.decided", asserted=["B"], declined=["C"], by="Ana"),
        _event("scenario.asserted", "B", by="Ana", commit="c"),
        _event("run.finished", exit_code=10),
    )

    assert lines[-1].endswith("2 en verde, 0 en cuarentena, 2 pendientes (1 sin afirmar).")
    assert progress.declined == ["C"]


def test_the_end_counts_what_waits_for_the_person_as_pending() -> None:
    lines = _lines(
        RunProgress(),
        _spec("A", "B"),
        _event("driver.sealed", to_assert=["B"]),
        _event("scenario.green", "A", attempt=1),
        _event("run.finished", exit_code=11),
    )

    assert lines[-1].endswith("1 en verde, 0 en cuarentena, 1 pendiente (1 sin probar).")


def test_status_tells_what_the_person_did_not_assert() -> None:
    progress = _folded(_event("assertion.decided", asserted=[], declined=["B"], by="Ana"))
    values = {"status": {"A": "green", "B": "pending"}, "excluded": {"B": "to_assert"}}

    lines = _status([], values, progress)

    assert "Verdes: 1 de 2. En cuarentena: 0. Pendientes: 1 (1 sin afirmar)." in lines


def test_an_idle_attempt_is_told_as_one_not_as_a_failure() -> None:
    """0.36.0: it changed nothing and declared nothing; the quarantine says the rest."""
    event = _verified("A-001", 1, ok=False, failed_at="L0-sin-cambios")
    idle = replace(event, data={**event.data, "idle": 1})

    assert RunProgress().observe(idle) == [
        "A-001: el intento 1 terminó sin cambios y sin declarar un conflicto."
    ]
    assert RunProgress().observe(event) == ["A-001: el intento 1 falló en L0-sin-cambios."]


# The consolidation at the end of the run (0.36.0).


def _consolidation_call(kind: str, **data: Any) -> Event:
    return _event(kind, None, role="refactor", phase="consolidation", attempt=1, **data)


def _finding(path: str) -> dict[str, object]:
    return {"kind": "empty", "path": path, "subject": path, "key": path}


def test_the_consolidations_calls_are_its_own_and_count_as_the_refactors() -> None:
    progress = RunProgress()

    started = progress.observe(_consolidation_call("agent.started"))
    progress.observe(_consolidation_call("agent.finished", cost_usd=0.2, duration_ms=1000))
    applied = progress.observe(
        _event(
            "run.consolidated",
            attempt=1,
            outcome="applied",
            asked=[_finding("a.py"), _finding("b.py")],
            open=[_finding("b.py"), _finding("c.py")],
            rewritten=None,
        )
    )
    stopped = progress.observe(
        _event("run.consolidated", attempt=1, outcome="stopped", stopped="nothing")
    )

    assert started == ["consolidación: consolidando el diseño del trabajo, intento 1…"]
    assert applied == [
        "consolidación: intento 1 aplicado, cerró 1 de 2; 2 quedan abiertos; llevaba 1 s, 0,20 $."
    ]
    assert stopped == ["consolidación: terminada, nada del trabajo sigue abierto."]
    assert progress.refactor_spend().calls == 1
    assert "driver" not in progress._spend


def test_a_discarded_attempt_says_where_it_failed() -> None:
    lines = RunProgress().observe(
        _event("run.consolidated", attempt=2, outcome="discarded", failed_at="L0-alcance")
    )

    assert lines == [
        "consolidación: intento 2 descartado (falló en L0-alcance); llevaba 0 s, 0,00 $."
    ]


def test_status_says_the_run_is_consolidating() -> None:
    lines = _status(["consolidate"], {"consolidation_attempt": 1})

    assert "Consolidando el diseño del trabajo: 1 intento hecho." in lines
    assert any("consolidar el diseño del trabajo" in line for line in lines)


def test_the_terminal_names_the_harness_and_warns_of_what_it_refused_once() -> None:
    """0.37.0: the harness is the person's; the run records it and tells it, and goes on."""
    progress = RunProgress()
    harness = {"skills": ["demo"], "agents": [], "plugins": [], "mcp_servers": []}
    refused = [{"kind": "denied", "asked": "uv run ruff check", "denied": "uv run ruff check"}]

    first = progress.observe(
        _event(
            "agent.finished",
            role="driver",
            attempt=1,
            signal="ok",
            harness=harness,
            harness_refusals=refused,
        )
    )
    again = progress.observe(
        _event(
            "agent.finished",
            "IVA-001",
            role="implement",
            attempt=1,
            signal="ok",
            harness_refusals=refused,
        )
    )

    assert first[0] == (
        "Arnés del agente: 1 skill, 0 subagentes, 0 plugins, 0 servidores MCP; memoria apagada."
    )
    assert first[1].startswith("⚠ driver: tu arnés denegó `uv run ruff check`")
    assert again == []


def _budgeted(scenario: str, attempt: int, duration_ms: int, *, ok: bool = True) -> Event:
    """A verification whose `lint` ran with a suite budget of 30 s (0.38.0)."""
    event = _verified(
        scenario, attempt, ok=ok, failed_at=None if ok else "acceptance", duration_ms=duration_ms
    )
    controls = {"lint": {**event.data["controls"]["lint"], "budget_s": 30}}
    return replace(event, data={**event.data, "controls": controls})


def test_the_terminal_warns_once_per_control_above_its_suite_budget() -> None:
    progress = RunProgress()
    progress.observe(_spec("A-1", "A-2"))

    first = _lines(progress, _budgeted("A-1", 1, 41_000, ok=False))
    again = _lines(progress, _budgeted("A-1", 2, 45_000))
    within = _lines(RunProgress(), _budgeted("A-2", 1, 29_000))

    assert first == [
        "⚠ lint pasó de su presupuesto de la suite: 41 s de 30 s. El run sigue; con el trabajo "
        "cerrado, lictor check fallaría.",
        "A-1: el intento 1 falló en acceptance.",
    ]
    assert not any("presupuesto" in line for line in again)
    assert within == []


def _run_end(reasons: dict[str, str] | None = None, **took_ms: int) -> Event:
    """A `run.verified` whose controls passed, each with a suite budget of 30 s (0.38.0)."""
    lint = _verified("A-1", 1, ok=True).data["controls"]["lint"]
    controls = {cid: {**lint, "duration_ms": ms, "budget_s": 30} for cid, ms in took_ms.items()}
    return _event("run.verified", controls=controls, reasons=reasons or {})


def test_the_terminal_tells_each_control_of_the_runs_end() -> None:
    lines = _lines(RunProgress(), _run_end({"unit": "2 tests fallan"}, unit=20_000, docs=3_000))

    assert lines == ["✗ Final del run: unit, 2 tests fallan.", "✓ Final del run: docs, 3 s."]


def test_the_terminal_warns_of_a_control_of_the_runs_end_above_its_suite_budget() -> None:
    """Its one execution of the run is the first: it warns there, and the run goes on."""
    progress = RunProgress()
    progress.observe(_spec("A-1"))
    progress.observe(_budgeted("A-1", 1, 41_000))

    lines = _lines(progress, _run_end(lint=45_000, unit=31_000, docs=30_000))

    assert lines == [
        "⚠ unit pasó de su presupuesto de la suite: 31 s de 30 s. El run sigue; con el trabajo "
        "cerrado, lictor check fallaría.",
        "✓ Final del run: lint, 45 s.",
        "✓ Final del run: unit, 31 s.",
        "✓ Final del run: docs, 30 s.",
    ]


def test_a_runs_end_without_reasons_or_controls_tells_what_it_can() -> None:
    event = _run_end(unit=1_000)
    odd = replace(event, data={**event.data, "reasons": ["unit"]})

    assert _lines(RunProgress(), odd) == ["✓ Final del run: unit, 1 s."]
    assert _lines(RunProgress(), _event("run.verified")) == []


def test_a_control_of_the_runs_end_skipped_or_failing_in_measure_is_no_plain_pass() -> None:
    """A skipped one checked nothing: the terminal says so, as the report does."""
    lint = _verified("A-1", 1, ok=True).data["controls"]["lint"]
    controls = {
        "coverage": {"outcome": "skipped", "mode": "block", "reason": "Falta el plugin x"},
        "docs": {"outcome": "not_executed", "mode": "measure", "reason": "no arrancó"},
        "mutation": {**lint, "mode": "measure", "passed": False, "duration_ms": 2_000},
    }

    lines = _lines(RunProgress(), _event("run.verified", controls=controls, reasons={}))

    assert lines == [
        "⚠ Final del run: coverage, omitido. Falta el plugin x.",
        "⚠ Final del run: docs, falla en medición.",
        "⚠ Final del run: mutation, falla en medición, 2 s.",
    ]


def test_without_a_budget_the_terminal_says_what_it_said() -> None:
    progress = RunProgress()
    assert _lines(progress, _verified("A-1", 1, ok=True, duration_ms=10**9)) == []


# 0.38.2: a phase whose runs went side by side says how many at once, and an interference warns.
_BATCHED = {
    "duration_ms": 75_000,
    "phases": {
        "red": {"runs": 1, "duration_ms": 9_000},
        "interface": {"runs": 3, "duration_ms": 30_000, "workers": 3, "repeated": 1},
    },
}


def test_a_phase_side_by_side_says_how_many_went_at_once() -> None:
    lines = _lines(RunProgress(), _finished(None, 0.03, 1000), _event("driver.sealed", **_BATCHED))

    assert lines == [
        "driver: sellado (1 llamada, 0,03 $, rojo en 1 min 15 s: aceptación 9 s; "
        "interfaz 30 s en 3 ejecuciones, 3 a la vez, 1 repetidas solas)."
    ]


def test_an_interference_warns_and_names_the_service_that_didnt_start() -> None:
    phases = {"interface": {"runs": 3, "duration_ms": 30_000, "workers": 3, "interfered": True}}
    phases["interface"]["service_down"] = "db"
    event = _event("driver.rejected", attempt=1, reason="sobrevive", duration_ms=1, phases=phases)

    lines = RunProgress().observe(event)

    assert lines[1] == (
        "⚠ las ejecuciones de los impostores a la vez se pisaron (interfaz); el servicio 'db' no "
        "arrancó en una de ellas: se repitieron una a una, y el resto de la invocación va en serie."
    )


def test_without_an_interference_nothing_warns() -> None:
    assert red_interference_text(_BATCHED) is None
    assert red_interference_text({"duration_ms": 1}) is None


@pytest.mark.parametrize(
    ("entry", "told"),
    [
        ({"workers": 2}, "interfaz 1 s en 3 ejecuciones, 2 a la vez"),
        ({"workers": 2, "repeated": 0}, "interfaz 1 s en 3 ejecuciones, 2 a la vez"),
        ({"workers": 1, "repeated": 1}, "interfaz 1 s en 3 ejecuciones"),
    ],
    ids=["two-at-once", "none-repeated", "one-at-a-time"],
)
def test_a_phase_says_at_once_only_above_one(entry: dict[str, int], told: str) -> None:
    data = {
        "duration_ms": 1_000,
        "phases": {"interface": {"runs": 3, "duration_ms": 1_000, **entry}},
    }

    assert red_timing_text(data) == f"rojo en 1 s: {told}"


def test_an_interference_in_two_phases_names_both_and_each_service() -> None:
    hit = {"runs": 2, "duration_ms": 1, "workers": 2, "interfered": True}
    phases = {
        "stubs": {**hit, "service_down": "db"},
        "interface": {**hit, "service_down": "api"},
    }

    assert red_interference_text({"phases": phases}) == (
        "las ejecuciones de los impostores a la vez se pisaron (stubs, interfaz); el servicio "
        "'db' no arrancó en una de ellas; el servicio 'api' no arrancó en una de ellas: se "
        "repitieron una a una, y el resto de la invocación va en serie"
    )


def test_the_probe_at_the_end_warns_of_an_interference_and_nothing_else() -> None:
    hit = {"runs": 3, "duration_ms": 1, "workers": 3, "interfered": True}
    calm = {"runs": 3, "duration_ms": 1, "workers": 3, "interfered": False}

    assert RunProgress().observe(_event("assertion.batches", phases={"interface": hit})) == [
        "⚠ prueba del final: las ejecuciones de los impostores a la vez se pisaron (interfaz): "
        "se repitieron una a una, y el resto de la invocación va en serie."
    ]
    assert RunProgress().observe(_event("assertion.batches", phases={"interface": calm})) == []


# --- 0.38.2 (P7-B): an assertion without a terminal, told apart ------------------------------


def test_a_green_asserted_without_a_terminal_is_told_and_counted_apart() -> None:
    """O1 and mutant 4: the terminal's line, the kind `status` counts and its label."""
    progress = _folded(_spec("A", "B", "C"))

    lines = _lines(
        progress,
        _event("scenario.asserted", "B", by="Ana", via="unattended", commit="c"),
        _event("scenario.asserted", "C", by="Ana", via="terminal", commit="d"),
    )

    assert (
        lines[0]
        == "B: verde, afirmado sin terminal, con la identidad Ana; Lictor no lo ha probado."
    )
    assert progress.asserted == ["B", "C"]
    assert progress.unattended == ["B"]
    view = StatusView(
        run_id="R1",
        next_nodes=[],
        values={"status": {"A": "pending", "B": "green", "C": "green"}, "exit_code": 0},
        progress=progress,
        by_hand=frozenset(),
        asserted=frozenset({"B", "C"}),
        unattended=frozenset({"B"}),
        max_attempts=3,
        max_driver_attempts=2,
    )
    told = describe_status(view)
    assert (
        "Verdes: 2 de 3 (1 afirmado, 1 afirmado sin terminal). En cuarentena: 0. Pendientes: 1."
        in told
    )
    assert "  - B: verde (afirmado sin terminal)" in told
    assert "  - C: verde (afirmado)" in told


def test_a_start_that_allows_it_is_told_at_the_start_and_by_status() -> None:
    """O6: one line at the run's start; the paused run's line says the way it allows."""
    progress = RunProgress()

    started = _lines(
        progress, _event("run.started", assertion={"unattended": True, "commit": "abcdef1234567"})
    )
    plain = _lines(RunProgress(), _event("run.started"))

    assert unattended_line("abcdef1234567") in started
    assert [line for line in started if line not in plain] == [unattended_line("abcdef1234567")]
    view = StatusView(
        run_id="R1",
        next_nodes=["pause"],
        values={
            "status": {"A": "green", "B": "pending"},
            "agent_signal": "awaiting_assertion",
            "assertion_probe": _PROBED,
        },
        progress=progress,
        by_hand=frozenset(),
        max_attempts=3,
        max_driver_attempts=2,
        resumption=Resumption("goes_on", awaiting="assertion"),
        name="f10",
    )
    assert (
        "Pausada al final: Lictor no pudo probar B, y lo afirma una persona en su terminal o, como "
        "permite `lictor.json` de `abcdef123456`, se afirma sin terminal."
    ) in describe_status(view)


# Margin for the mutation of `progress` (0.38.2): what each line says at its edges.


def test_a_red_check_skips_a_phase_it_cant_read_and_tells_the_next() -> None:
    phases = {"red": {"runs": 1}, "stubs": {"runs": 2, "duration_ms": 2000}}

    assert red_timing_text({"duration_ms": 3000, "phases": phases}) == (
        "rojo en 3 s: stubs 2 s en 2 ejecuciones"
    )
    assert red_timing_text({"duration_ms": 1000}) == "rojo en 1 s"
    assert red_timing_text({"duration_ms": 1000, "phases": {"red": {"duration_ms": 5}}}) == (
        "rojo en 1 s"
    )


def test_the_pending_detail_names_both_kinds_of_waiting() -> None:
    assert pending_detail(["A", "B"], ["B"]) == " (1 sin probar, 1 sin afirmar)"


def test_a_release_without_its_origin_names_a_later_green() -> None:
    assert released_how({}) == "pasa con el código de un verde posterior"


def test_lictors_fix_names_every_control_and_command() -> None:
    fixed = {
        "controls": ["format", "lint"],
        "commands": ["fmt", "fix"],
        "files": ["a.py"],
        "discarded": None,
    }
    event = replace(_verified("A-001", 1, ok=True), data={"attempt": 1, "ok": True, "fixed": fixed})

    assert fix_line(event) == [
        "A-001: intento 1: Lictor aplicó `fmt` y `fix` (format, lint, 1 fichero) y verificó "
        "de nuevo."
    ]


def test_a_green_names_every_owner_of_the_conflict_it_rewrote() -> None:
    rewritten = Rewritten(
        prior={"services.py": (LineSpan(840, 840),)}, base="2" * 40, owners=("CON-006",)
    ).record()

    lines = _lines(
        RunProgress(),
        _event(
            "scenario.green",
            "RIT-003",
            attempt=1,
            rewritten=rewritten,
            conflict_owners=["CON-006", "CON-007"],
        ),
    )

    assert lines[-1] == (
        "⚠ RIT-003: CON-006, CON-007 son los escenarios con los que el driver declaró el conflicto."
    )


def test_a_green_that_isnt_collateral_tells_the_collaterals_held_before_it() -> None:
    progress = RunProgress()

    held = progress.observe(_event("scenario.green", "A-003", collateral=True))
    lines = progress.observe(_event("scenario.green", "A-002", attempt=1))

    assert held == []
    assert lines[0] == "A-003: verde colateral, sin llamar al agente."


def test_a_resume_without_its_node_names_none() -> None:
    assert RunProgress().observe(_event("run.resumed")) == ["Reanudando la ejecución: ."]


def test_a_spec_without_scenarios_or_ids_still_counts() -> None:
    empty = RunProgress()
    unnamed = RunProgress()

    assert empty.observe(_event("spec.loaded", scenario_count=0)) == [
        "Escenarios: 0 (0 en verde, 0 pendientes)."
    ]
    unnamed.observe(_event("spec.loaded", scenarios=[{"green": {"commit": "c"}}, {}]))
    assert (unnamed.scenario_ids, unnamed.previous) == (["", ""], [""])


def test_a_level_without_the_environments_gap_has_its_environment_ready() -> None:
    proof = {"level": "basico", "gaps": [{"code": "sin_controles"}]}

    lines = _lines(RunProgress(), _event("run.started", proof=proof))

    assert lines[0] == "Entorno de verificación listo."


def _accepted(duration_ms: int, budget_s: int | None) -> dict[str, object]:
    return {
        "judgement": "reported",
        "exit_code": 0,
        "duration_ms": duration_ms,
        "timed_out": False,
        "output_path": "r/acceptance.xml",
        "budget_s": budget_s,
        "cases": {"passed": 1},
    }


def test_the_acceptance_counts_in_the_verification_and_warns_above_its_budget() -> None:
    progress = RunProgress()
    event = _verified("A-001", 1, ok=True, duration_ms=1000)
    event = replace(event, data={**event.data, "acceptance": _accepted(41_000, 30)})

    lines = progress.observe(event)

    assert lines[0] == (
        "⚠ acceptance pasó de su presupuesto de la suite: 41 s de 30 s. El run sigue; con el "
        "trabajo cerrado, lictor check fallaría."
    )
    assert progress.spend("A-001").verify_ms == 42_000


def test_the_consolidations_time_adds_its_verifications() -> None:
    progress = RunProgress()
    progress.observe(_consolidation_call("agent.finished", cost_usd=0.0, duration_ms=1000))
    verified = replace(
        _verified("A-001", 1, ok=False, failed_at="unit", duration_ms=2000),
        scenarioid=None,
    )
    progress.observe(
        replace(verified, data={**verified.data, "role": "refactor", "phase": "consolidation"})
    )

    lines = progress.observe(_event("run.consolidated", attempt=1, outcome="discarded"))

    assert lines == ["consolidación: intento 1 descartado; llevaba 3 s, 0,00 $."]


def test_an_applied_consolidation_warns_of_what_it_rewrote_before_the_base() -> None:
    rewritten = Rewritten(prior={"a.py": (LineSpan(1, 2),)}, base="2" * 40).record()

    lines = RunProgress().observe(
        _event("run.consolidated", attempt=1, outcome="applied", asked=[], rewritten=rewritten)
    )

    assert lines[1:] == [
        "⚠ consolidación: el refactor reescribió código anterior a este run (base `222222222222`)."
    ]


def test_the_total_counts_the_quarantined_and_more_than_one_held() -> None:
    lines = _lines(
        RunProgress(),
        _spec("A-001", "A-002", "A-003", "A-004"),
        _event("scenario.quarantined", "A-001", reason="spec_conflict"),
        _event("conflict.decided", decision="hold", held=["A-003", "A-004"]),
        _event("run.finished", exit_code=11),
    )

    assert lines[-1].endswith("0 en verde, 1 en cuarentena, 2 retenidos, 1 pendiente.")


def test_status_counts_asserted_and_several_implemented_greens() -> None:
    progress = RunProgress(implemented=["A", "B"], asserted=["C"])

    lines = _status([], {"status": {"A": "green", "B": "green", "C": "green"}}, progress)

    assert "Verdes: 3 de 3 (2 implementados, 1 afirmado). En cuarentena: 0. Pendientes: 0." in (
        lines
    )


def test_status_reads_a_malformed_exclusion_or_resume_as_none() -> None:
    lines = _status(
        ["pause"],
        {"excluded": ["A"], "resume_to": ["implement"], "current": "A", "status": {"A": "pending"}},
    )

    assert not any(line.startswith("Escenario en curso") for line in lines)
    assert "  - A: pendiente (en curso)" in lines


def test_status_after_a_verification_counts_its_first_attempt() -> None:
    lines = _status(["verify"], {"current": "A", "attempt": 0, "status": {"A": "pending"}})

    assert "Escenario en curso: A, intento 1 de 3." in lines


@pytest.mark.parametrize(("done", "text"), [(None, "0 intentos hechos"), (2, "2 intentos hechos")])
def test_status_says_how_many_consolidation_attempts_it_made(done: int | None, text: str) -> None:
    lines = _status(["consolidate"], {"consolidation_attempt": done})

    assert f"Consolidando el diseño del trabajo: {text}." in lines


def test_an_id_without_a_number_goes_before_its_numbered_siblings() -> None:
    assert id_ranges(["A0", "A"]) == "A, A0"


def test_status_puts_two_greens_from_before_on_one_line() -> None:
    progress = RunProgress(scenario_ids=["A-001", "A-005"], previous=["A-001", "A-005"])

    lines = _status([], {"status": {"A-001": "green", "A-005": "green"}}, progress)

    assert lines[-1] == "  - A-001, A-005: verdes (de antes)"


def test_status_says_which_persons_tests_wait() -> None:
    waits = {"B": [{"control": "people", "classname": "tests.b", "name": "test_b"}]}

    lines = _status([], {"person_waits": waits, "status": {"A": "green", "B": "pending"}})

    assert "Tests de la persona: 1 módulo esperan a B" in lines


def test_the_api_at_the_start_keeps_its_base_and_what_it_broke_in_order() -> None:
    assert api_start_record("abc", ["b", "a"]) == {"base": "abc", "broken": ["a", "b"]}


@pytest.mark.parametrize(
    ("stopped", "attempt", "said"),
    [
        ("nothing", 0, []),
        ("no_measures", 0, []),
        ("unmeasured", 0, []),
        ("budget", 0, ["consolidación: terminada, detenida por presupuesto."]),
        ("spent", 2, ["consolidación: terminada, intentos agotados."]),
    ],
)
def test_a_stop_the_run_never_needed_is_recorded_but_not_told(
    stopped: str, attempt: int, said: list[str]
) -> None:
    """0.38.2, H8 of P7: the journal keeps every stop; the terminal keeps quiet about a
    consolidation that never had anything to do, as before."""
    event = _event("run.consolidated", attempt=attempt, outcome="stopped", stopped=stopped)

    assert RunProgress().observe(event) == said


def test_the_start_tells_what_it_was_asked_to_inherit_and_is_missing() -> None:
    lines = _lines(RunProgress(), _event("run.started", inherit=["Falta A.", 3, "Falta B."]))

    assert lines == [
        "Entorno de verificación listo.",
        "⚠ Variables heredadas: Falta A.",
        "⚠ Variables heredadas: Falta B.",
    ]


def test_the_terminal_tells_a_pause_for_a_service_from_outside() -> None:
    lines = _lines(
        RunProgress(), _event("run.stopped", exit_code=40, pause="external_service", service="app")
    )

    assert lines == ["⏸ el servicio de fuera 'app' no responde"]


def test_the_seal_and_the_run_s_end_tell_of_the_entry_points() -> None:
    sealed = {"entered": {"A": ["cli"]}, "below": [], "unobserved": ["B"], "outside": []}
    step = {"index": 1, "line": 20, "entries": ["cli"], "outside": [], "finding": "por_debajo"}
    end = {"scenarios": {"B": {"steps": [step]}}, "awaited": {"B": [1]}, "problem": None}

    lines = RunProgress().observe(_event("driver.sealed", attempt=1, **sealed))
    assert "Puntos de entrada: 1 entra, 1 por observar al final." in lines
    assert RunProgress().observe(_event("run.entries", **end)) == [
        "⚠ B no entra por `cli` en el paso de la línea 20."
    ]


def test_the_time_of_a_red_names_the_phase_that_observed_the_entry_points() -> None:
    phases = {"red": {"runs": 1, "duration_ms": 1000}, "entry": {"runs": 1, "duration_ms": 2000}}

    text = red_timing_text({"duration_ms": 3000, "phases": phases})

    assert text is not None
    assert "puntos de entrada" in text


def test_the_seal_counts_the_tests_no_constant_moved_and_status_reads_the_entries() -> None:
    accepted = {"verdict": "accepted", "kind": "red"}
    progress = RunProgress()
    step = {"index": 0, "line": 5, "entries": ["cli"], "outside": [], "finding": "entra"}
    entry = {"A": {"entered": ["cli"], "steps": [step]}}
    sealed = {"stub_impostors": 2, "scenarios": {"A": accepted, "B": accepted}}
    told = {"entered": {"A": ["cli"]}, "below": [], "unobserved": [], "outside": []}

    assert progress.entries.outcomes() is None
    progress.observe(_event("driver.measured", attempt=1, same_as_red=["A"], entry=entry))
    lines = progress.observe(_event("driver.sealed", attempt=1, **sealed, **told))

    assert lines[1:] == [
        "1 test aceptado sin que ninguna constante lo moviera.",
        "Puntos de entrada: 1 entra.",
    ]
    assert progress.entries.outcomes() == {"A": "entra"}
