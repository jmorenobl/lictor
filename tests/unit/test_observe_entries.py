"""The observation of the entry points over HEAD, and the event of the run's end (ADR-0029)."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from lictor.application.entry_check import (
    EntryCheck,
    HeadAcceptance,
    Observation,
    Observed,
    observation,
    observes,
)
from lictor.application.interface_check import AcceptanceSetup, RunBroken
from lictor.application.ports import AuditSink, Clock, EventLog
from lictor.application.usecases.observe_entries import EntriesObserved, ObserveEntries
from lictor.domain.driver_measures import Crowded
from lictor.domain.entry_points import (
    Entered,
    EntryFacts,
    EntryPoint,
    EntryTarget,
    ScenarioStep,
)
from lictor.domain.entry_texts import RUN_ENTRIES
from lictor.domain.external_service import ExternalServiceDownError
from lictor.domain.interface_proof import InterfaceImpostor
from lictor.domain.model import Event, TestCaseResult
from lictor.domain.services import ServiceDown, ServiceUse

CLI = EntryPoint("cli", "cli", EntryTarget("app.main", "main"), (), ("con la CLI",), "")
REMOTE = EntryPoint("instalacion", "http", None, ("instancia",), ("en la instalación",), "")
FACE = InterfaceImpostor("V", "control", ("mas",), "G", entries=True)
STEPS = {
    "A": (ScenarioStep(0, "when", 4, "entra con la CLI"),),
    "B": (ScenarioStep(0, "when", 8, "entra"), ScenarioStep(1, "then", 9, "con la CLI se ve")),
    "C": (ScenarioStep(0, "when", 12, "entra en la instalación"),),
}


def _case(entered: str, last: str = "1", states: str = "cli:envuelta") -> TestCaseResult:
    names = ("entered", "last_step", "entries")
    values = zip(names, (entered, last, states), strict=True)
    return TestCaseResult("t", properties={f"lictor.interface.{k}": v for k, v in values})


def _check(ran: object, *, changed: str | None = None) -> tuple[EntryCheck, MagicMock]:
    interface = MagicMock(service_uses=[], crowded=[])
    interface.environment.ensure.return_value = changed
    interface.observing_run.return_value = ran
    setup = AcceptanceSetup(Path("/p"), "", "suite {out}", 600, (1,), {})
    return EntryCheck(interface, STEPS, (CLI, REMOTE), HeadAcceptance(setup, FACE)), interface


def test_only_a_profile_that_observes_and_a_point_in_process_are_observed() -> None:
    blind = InterfaceImpostor("V", "control", ("mas",))

    assert observes(FACE, (CLI, REMOTE))
    assert not observes(FACE, (REMOTE,))
    assert not observes(FACE, ())
    assert not observes(blind, (CLI,))
    assert not observes(None, (CLI,))


def test_what_the_cases_saw_is_kept_apart_from_what_it_means() -> None:
    seen = observation(
        {"A": _case("0:when:cli"), "B": _case("", states="cli:fija"), "C": TestCaseResult("t")}
    )

    assert seen == Observation(
        {"A": EntryFacts((Entered(0, "when", "cli"),), 1), "B": EntryFacts((), 1)},
        {"cli": "envuelta"},
    )
    check, interface = _check({})
    judged = check.judged(seen, ["A", "B", "C"])
    assert {sid: found.record()["outcome"] for sid, found in judged.items()} == {
        "A": "entra",
        "B": "por_debajo",
        "C": "fuera",
    }
    assert check.judged(Observation(), ["A"])["A"].record()["outcome"] == "sin_medir"
    assert check.naming(["C", "B", "A", "X"]) == ("B", "A")
    assert interface.mock_calls == [], "judging the same facts again runs nothing"


def test_head_is_observed_in_control_told_the_points_with_the_tests_alone() -> None:
    check, interface = _check({"A": _case("0:when:cli")})

    ran = check.observe_head("r1", Path("/e/1"), ["A"])

    assert isinstance(ran, Observed)
    assert ran.untold == ""
    assert not ran.outcomes["A"].below
    interface.environment.ensure.assert_called_once_with("r1")
    proving, where, told, ids = interface.observing_run.call_args.args
    assert (proving.rev, proving.setup.run_id, proving.entries) == ("HEAD", "r1", (CLI, REMOTE))
    assert (where, ids) == (Path("/e/1/entrada-control"), ("A",))
    assert told == {"mode": "control", "given": True}


def _observe(check: EntryCheck, root: Path) -> tuple[ObserveEntries, list[Event]]:
    told: list[Event] = []
    log = MagicMock(spec=EventLog)
    log.append.side_effect = told.append
    log.events.side_effect = lambda run_id=None: list(told)
    clock = MagicMock(spec=Clock)
    start = datetime(2026, 12, 24, tzinfo=UTC)
    clock.now.side_effect = [start, start + timedelta(milliseconds=1500)]
    clock.now_iso.return_value = start.isoformat()
    return ObserveEntries(lambda: check, AuditSink(log, clock), root), told


def test_the_event_says_what_each_step_showed_and_which_waited(tmp_path: Path) -> None:
    check, interface = _check({"A": _case(""), "B": _case("", last="0")})
    interface.crowded = [Crowded("entrada-control", 1, 2)]
    use_case, told = _observe(check, tmp_path)

    assert not use_case.told("r1", "cabeza")
    assert use_case.execute("r1", "cabeza", {"A": (0,), "B": (1,)}) == EntriesObserved(1500)

    [event] = told
    assert (event.type, event.data["head"], event.data["duration_ms"]) == (
        RUN_ENTRIES,
        "cabeza",
        1500,
    )
    assert event.data["below"] == ["A"]
    assert event.data["still_unobserved"] == ["B"]
    assert event.data["awaited"] == {"A": [0], "B": [1]}
    assert event.data["problem"] is None
    assert event.data["scenarios"]["A"]["outcome"] == "por_debajo"
    assert event.data["step"].startswith(".lictor/runs/r1/entries")
    assert event.data["crowded"]
    assert use_case.told("r1", "cabeza")
    assert not use_case.told("r1", "otra")


@pytest.mark.parametrize("ran", ["se cayó", RunBroken("L0-estado", "se cayó")])
def test_an_observation_that_told_nothing_says_why_and_blames_no_test(
    tmp_path: Path, ran: object
) -> None:
    check, _ = _check(ran)
    use_case, told = _observe(check, tmp_path)

    assert use_case.execute("r1", "cabeza", {"A": (0,)}).unavailable is None

    [event] = told
    assert (event.data["problem"], event.data["scenarios"]) == ("se cayó", {})
    assert (event.data["below"], event.data["still_unobserved"]) == ([], ["A"])


def test_an_environment_that_had_changed_runs_nothing_and_tells_nothing(tmp_path: Path) -> None:
    check, interface = _check({}, changed="cambió el entorno")
    use_case, told = _observe(check, tmp_path)

    ran = use_case.execute("r1", "cabeza", {"A": (0,)})

    assert ran.unavailable == "cambió el entorno"
    assert told == []
    interface.observing_run.assert_not_called()


def test_one_kept_untold_by_a_service_from_outside_is_a_problem_and_no_stop(
    tmp_path: Path,
) -> None:
    check, interface = _check({})
    reason = "el servicio de fuera 'app' no responde\nconnection refused"
    down = ServiceDown("app", reason, external=True)
    interface.service_uses = [ServiceUse("app", probes=1, unanswered=1)]
    interface.observing_run.side_effect = ExternalServiceDownError([down])
    use_case, told = _observe(check, tmp_path)

    assert use_case.execute("r1", "cabeza", {"A": (0,), "B": (1,)}) == EntriesObserved(1500)

    [event] = told
    assert event.data["problem"] == "el servicio de fuera 'app' no responde"
    assert (event.data["scenarios"], event.data["below"]) == ({}, [])
    assert event.data["still_unobserved"] == ["A", "B"]
    assert event.data["services"] == {"app": {"probes": 1, "unanswered": 1}}
    assert use_case.told("r1", "cabeza")
