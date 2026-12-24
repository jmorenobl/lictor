"""The entry points at the run's end, in the graph (0.39.0, ADR-0029): what the red didn't reach is
observed once, before the controls of the run's end, and never changes the run's exit."""

from dataclasses import replace
from pathlib import Path
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from langchain_core.runnables import RunnableConfig

from lictor.adapters.agents.fake import FakeExecutor
from lictor.application.entry_check import EntryCheck, HeadAcceptance
from lictor.application.interface_check import AcceptanceSetup
from lictor.application.ports import AuditSink, EventLog
from lictor.application.usecases.observe_entries import ObserveEntries
from lictor.domain.entry_points import EntryPoint, EntryTarget, ScenarioStep
from lictor.domain.entry_texts import RUN_ENTRIES
from lictor.domain.errors import ExitCode
from lictor.domain.external_service import ExternalServiceDownError
from lictor.domain.interface_proof import InterfaceImpostor
from lictor.domain.model import Event, JournalDamage, TestCaseResult
from lictor.domain.services import ServiceDown
from lictor.orchestration.graph import DURABILITY, GraphContext, create_graph, get_sqlite_saver
from tests.integration.test_graph import (
    DRIVER_TEST_CODE,
    _fresh_state,
    _setup_test_environment,
)
from tests.integration.test_graph_run_stage import (
    EndRunner,
    _events,
    _git,
    _good,
    _run,
    _with_run_stage,
)

CLI = EntryPoint("cli", "cli", EntryTarget("app.main", "main"), (), ("con la CLI",), "")
FACE = InterfaceImpostor("V", "control", ("mas",), "G", entries=True)
STEPS = {sid: (ScenarioStep(0, "when", 4, "entra con la CLI"),) for sid in ("IVA-001", "IVA-002")}


def _observing(
    tmp_path: Path,
    untold: dict[str, list[int]],
    *,
    entered: str = "0:when:cli",
    changed: str | None = None,
    good: tuple[GraphContext, EndRunner] | None = None,
) -> tuple[GraphContext, EndRunner, MagicMock]:
    """A good run whose red leaves `untold`, and whose observation sees `entered` in each test."""
    context, runner = good or _good(tmp_path)
    interface = MagicMock(service_uses=[], crowded=[])
    interface.environment.ensure.return_value = changed

    def ran(_proving: Any, _where: Path, _told: Any, ids: tuple[str, ...]) -> Any:
        properties = {
            "lictor.interface.entered": entered,
            "lictor.interface.last_step": "0",
            "lictor.interface.entries": "cli:envuelta",
        }
        return {sid: TestCaseResult("t", properties=properties) for sid in ids}

    interface.observing_run.side_effect = ran
    head = HeadAcceptance(AcceptanceSetup(tmp_path, "", "suite {out}", 600, (1,), {}), FACE)
    check = EntryCheck(interface, STEPS, (CLI,), head)
    red = MagicMock(wraps=context.check_red)
    real = context.check_red.execute
    red.execute.side_effect = lambda request: replace(real(request), entries_untold=untold)
    audit = AuditSink(context.event_log, context.clock)
    observing = replace(
        context,
        check_red=red,
        entry_points=(CLI,),
        observe_entries=ObserveEntries(lambda: check, audit, tmp_path),
    )
    return observing, runner, interface


def test_a_run_whose_red_reached_every_step_observes_nothing_more(tmp_path: Path) -> None:
    context, runner, interface = _observing(tmp_path, {})

    final = _run(context, "20261224-100000-0001")

    assert final["exit_code"] == 0, final["exit_reason"]
    assert interface.mock_calls == []
    assert _events(tmp_path, RUN_ENTRIES) == []
    assert "entries_observed" not in final
    assert len(runner.end_calls) == 1


def test_what_the_red_didn_t_reach_is_observed_once_over_the_last_head(tmp_path: Path) -> None:
    context, runner, interface = _observing(tmp_path, {"IVA-002": [0]})

    final = _run(context, "20261224-100000-0002")

    assert final["exit_code"] == 0, final["exit_reason"]
    [observed] = _events(tmp_path, RUN_ENTRIES)
    assert observed["head"] == _git(tmp_path, "rev-parse", "HEAD") == final["entries_observed"]
    assert list(observed["scenarios"]) == ["IVA-002"], "only what waited for it"
    assert (observed["below"], observed["still_unobserved"]) == ([], [])
    interface.observing_run.assert_called_once()
    assert len(runner.end_calls) == 1, "the controls of the run's end run after it"


def test_a_step_beneath_its_point_at_the_end_warns_and_changes_no_exit(tmp_path: Path) -> None:
    context, _, _ = _observing(tmp_path, {"IVA-001": [0]}, entered="")

    final = _run(context, "20261224-100000-0003")

    assert final["exit_code"] == 0
    assert final["status"] == {"IVA-001": "green", "IVA-002": "green"}
    assert _events(tmp_path, RUN_ENTRIES)[0]["below"] == ["IVA-001"]


def test_an_environment_that_changed_before_it_ends_the_run_with_40(tmp_path: Path) -> None:
    context, runner, interface = _observing(tmp_path, {"IVA-001": [0]}, changed="cambió")

    final = _run(context, "20261224-100000-0004")

    assert final["exit_code"] == int(ExitCode.ENVIRONMENT_UNAVAILABLE)
    assert "cambió" in final["exit_reason"]
    assert _events(tmp_path, RUN_ENTRIES) == []
    interface.observing_run.assert_not_called()
    assert runner.end_calls == []


def test_a_silent_service_from_outside_stops_neither_the_run_nor_its_last_controls(
    tmp_path: Path,
) -> None:
    """It only informs: a green's test that takes it down each time would never let it end."""
    context, runner, interface = _observing(tmp_path, {"IVA-001": [0]})
    down = ServiceDown("app", "el servicio 'app' no responde", external=True)
    interface.observing_run.side_effect = ExternalServiceDownError([down])

    final = _run(context, "20261224-100000-0007")

    assert final["exit_code"] == 0, final["exit_reason"]
    assert final["entries_observed"] == _git(tmp_path, "rev-parse", "HEAD")
    [observed] = _events(tmp_path, RUN_ENTRIES)
    assert observed["problem"] == "el servicio 'app' no responde"
    assert observed["still_unobserved"] == ["IVA-001"]
    assert len(runner.end_calls) == 1


def test_a_quarantined_scenario_with_a_step_untold_is_not_observed(tmp_path: Path) -> None:
    """Only the greens: its code was never finished, so its test would say nothing of it."""
    executor = FakeExecutor(
        mode="good",
        scenario_modes={"IVA-002": "fail"},
        files_to_write={
            "driver": {"tests/acceptance/test_iva.py": DRIVER_TEST_CODE},
            "IVA-001": {"src/iva.py": "# IVA-001: OK\n"},
            "fail": {"src/iva.py": "# IVA-001: OK\n# sin terminar\n"},
        },
    )
    runner = EndRunner(tmp_path)
    good = _with_run_stage(_setup_test_environment(tmp_path, executor), runner), runner
    context, _, interface = _observing(tmp_path, {"IVA-001": [0], "IVA-002": [0]}, good=good)

    final = _run(context, "20261224-100000-0006")

    assert final["exit_code"] == int(ExitCode.QUARANTINED)
    assert interface.observing_run.call_args.args[3] == ("IVA-001",)
    assert _events(tmp_path, RUN_ENTRIES)[0]["awaited"] == {"IVA-001": [0]}


class _KilledError(Exception):
    """A kill after the event, before its checkpoint."""


class _KillingLog:
    """The journal, killing the run once right after it records the observation."""

    def __init__(self, inner: EventLog) -> None:
        self.inner, self.armed = inner, True

    def append(self, event: Event) -> None:
        self.inner.append(event)
        if event.type == RUN_ENTRIES and self.armed:
            self.armed = False
            raise _KilledError

    def events(self, run_id: str | None = None) -> list[Event]:
        return self.inner.events(run_id)

    def damage(self) -> JournalDamage:
        return self.inner.damage()


def test_a_kill_after_its_event_never_observes_the_same_head_twice(tmp_path: Path) -> None:
    context, runner, interface = _observing(tmp_path, {"IVA-001": [0]})
    observe = context.observe_entries
    assert observe is not None
    observe.audit = AuditSink(cast(EventLog, _KillingLog(context.event_log)), context.clock)
    graph = create_graph(context, get_sqlite_saver(tmp_path / ".lictor" / "c.sqlite"))
    run_id = "20261224-100000-0005"
    config = cast(RunnableConfig, {"configurable": {"thread_id": run_id}})

    with pytest.raises(_KilledError):
        graph.invoke(_fresh_state(run_id), config=config, durability=DURABILITY)
    assert graph.get_state(config).next == ("verify_run",)
    final = graph.invoke(None, config=config, durability=DURABILITY)

    assert final["exit_code"] == 0
    assert len(_events(tmp_path, RUN_ENTRIES)) == 1
    interface.observing_run.assert_called_once()
    assert len(runner.end_calls) == 1
