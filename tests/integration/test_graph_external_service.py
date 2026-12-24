"""A service Lictor doesn't start that doesn't answer pauses the run, and who pays (ADR-0031).

What each silence means is the domain's (`unanswering` and `gravest`, `test_external_service.py`),
and what one verification does with it, `test_verify_attempt.py` and `test_check_red.py`. Here the
graph, with fakes and a real git, wires it: that the pause spends nothing, that the resume verifies
the same tree again without calling the agent, and that the second time the same candidate takes the
service down, its attempt is spent.
"""

import dataclasses
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import patch

from langgraph.types import Command

from lictor.adapters.agents.fake import FakeExecutor
from lictor.application.verification_env import ServiceHosting
from lictor.domain.model import AgentStatus, AgentTask, CommandOutput
from lictor.domain.results import VERIFY_FINISHED
from lictor.orchestration.graph import DURABILITY, GraphContext, create_graph, get_sqlite_saver
from tests.environments import APP, OutsideApp, PlainEnvironment
from tests.integration.test_graph import (
    _ASSERTER,
    DRIVER_TEST_CODE,
    GOOD_FILES,
    _consolidating,
    _journal_data,
    _left_to_assert,
    _setup_test_environment,
    _StructureRunner,
)

RUN = "20261224-150000-0001"
CONFIG: Any = {"configurable": {"thread_id": RUN}}
_TAKES_IT_DOWN = "# TIRA\n"
_CODE, _DRIVER = "src/iva.py", "tests/acceptance/test_iva.py"
Work = Callable[[AgentTask, str, int], None]


class _App(OutsideApp):
    """The service every verification of the run needs. A tree whose code or driver says `TIRA`
    takes it down; a suite with a failed case ends with 1, as a real one."""

    def run(self, cmd: Any, cwd: Path, *args: Any, **kwargs: Any) -> CommandOutput:
        output = super().run(cmd, cwd, *args, **kwargs)
        report = next((Path(arg) for arg in cmd if str(arg).endswith("acceptance.xml")), None)
        if report is None:
            return output
        if any(_says_so(cwd / path) for path in (_CODE, _DRIVER)):
            self.up = False
        failed = "<failure" in report.read_text("utf-8")
        return dataclasses.replace(output, returncode=1 if failed else 0)


def _says_so(path: Path) -> bool:
    return path.is_file() and _TAKES_IT_DOWN in path.read_text("utf-8")


def _needing(context: GraphContext, root: Path) -> tuple[GraphContext, _App]:
    """The context with the acceptance needing `app` wherever the graph runs it."""
    app = _App(_StructureRunner(root))
    red = context.check_red.environment
    red.spec = dataclasses.replace(red.spec, services=ServiceHosting((APP,)))
    red.runner = app
    context.verify_attempt.environment = PlainEnvironment(app, services=(APP,))
    probing: Any = context.assert_scenarios
    probe = getattr(probing, "real", probing)
    probe.acceptance = dataclasses.replace(probe.acceptance, acceptance_needs=("app",))
    return dataclasses.replace(context, acceptance_needs=("app",), services=(APP,)), app


def _write(task: AgentTask, path: str, text: str) -> None:
    target = task.cwd / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def _good(task: AgentTask, call: str) -> None:
    for path, text in GOOD_FILES.get(call, {}).items():
        _write(task, path, text)


class _Run:
    """A run whose agent does what `work` says at each call, after the good files of its
    scenario; `calls` counts them."""

    def __init__(self, root: Path, work: Work, wire: Any = None) -> None:
        self.root = root

        def effect(task: AgentTask, scenario: str | None, calls: int) -> AgentStatus | None:
            call = scenario or task.role
            _good(task, call)
            work(task, call if task.role != "refactor" else "refactor", calls)
            return None

        self.executor = FakeExecutor(mode="good", files_to_write={}, effect=effect)
        build = wire or _setup_test_environment
        self.context, self.app = _needing(build(root, self.executor), root)
        self.graph: Any = create_graph(
            self.context, checkpointer=get_sqlite_saver(root / ".lictor" / "c.sqlite")
        )

    def start(self) -> dict[str, Any]:
        first = {"run_id": RUN, "config_hash": "h", "driver_fresh": True, "driver_attempts": 0}
        return dict(self.graph.invoke(first, config=CONFIG, durability=DURABILITY))

    def resume(self) -> dict[str, Any]:
        self.app.up = True
        return dict(self.graph.invoke(Command(resume=True), config=CONFIG, durability=DURABILITY))

    @property
    def paused(self) -> dict[str, Any]:
        [interrupt] = self.graph.get_state(CONFIG).tasks[0].interrupts
        return dict(interrupt.value)

    @property
    def state(self) -> dict[str, Any]:
        return dict(self.graph.get_state(CONFIG).values)

    def journal(self, kind: str) -> list[dict[str, Any]]:
        return _journal_data(self.root, kind)


def test_a_service_down_before_a_verification_pauses_and_the_resume_spends_nothing(
    tmp_path: Path,
) -> None:
    def work(_task: AgentTask, call: str, _calls: int) -> None:
        if call == "IVA-001":
            run.app.up = False

    run = _Run(tmp_path, work)
    run.start()

    assert (run.paused["reason"], run.paused["service"]) == ("external_service", "app")
    assert "sin gastar el intento" in run.paused["detail"]
    assert run.state["resume_to"] == "verify"
    assert run.state.get("external_unanswered") is None
    # P1: nobody rejected the attempt, so nothing of it is left to repair.
    assert run.state.get("implement_base_tree") is None
    assert run.state.get("implement_base_head") is None
    assert run.journal("lictor.scenario.green.v1") == []

    final = run.resume()

    assert final["exit_code"] == 0, final.get("exit_reason")
    assert run.executor.calls == ["driver", "IVA-001", "IVA-002"]
    verified = run.journal(VERIFY_FINISHED)
    assert [(v["attempt"], v["ok"], v["external"]) for v in verified] == [
        (1, True, ["app"]),
        (1, True, ["app"]),
    ]
    greens = run.journal("lictor.scenario.green.v1")
    assert [green["external"] for green in greens] == [["app"], ["app"]]
    [measured] = run.journal("lictor.driver.measured.v1")
    assert measured["external"] == ["app"]


def test_an_attempt_that_takes_it_down_twice_is_spent(tmp_path: Path) -> None:
    def work(task: AgentTask, call: str, calls: int) -> None:
        if (call, calls) == ("IVA-001", 1):
            _write(task, _CODE, _TAKES_IT_DOWN)

    run = _Run(tmp_path, work)
    run.start()

    assert "El intento de IVA-001 pudo tirarlo" in run.paused["detail"]
    assert run.state["external_unanswered"]["service"] == "app"
    assert run.state["external_unanswered"]["tree"] == run.state["attempt_tree"]
    assert run.executor.calls.count("IVA-001") == 1

    run.resume()  # the same tree, again: now it fails, and the next attempt meets it still down
    assert run.executor.calls.count("IVA-001") == 2
    [spent] = run.journal(VERIFY_FINISHED)
    assert (spent["attempt"], spent["ok"], spent["failed_at"]) == (1, False, "acceptance")
    assert run.paused["reason"] == "external_service"
    assert run.state.get("external_unanswered") is None, "a new candidate never made it fall"

    final = run.resume()

    assert final["exit_code"] == 0, final.get("exit_reason")
    assert run.executor.calls.count("IVA-001") == 2
    assert run.state.get("external_unanswered") is None


def test_a_driver_that_takes_it_down_twice_spends_its_attempt(tmp_path: Path) -> None:
    def work(task: AgentTask, call: str, calls: int) -> None:
        if (call, calls) == ("driver", 1):
            _write(task, _DRIVER, DRIVER_TEST_CODE + _TAKES_IT_DOWN)

    run = _Run(tmp_path, work)
    run.start()

    assert run.state["resume_to"] == "red_check"
    assert run.state["driver_attempts"] == 1
    assert "El intento del driver pudo tirarlo" in run.paused["detail"]
    assert run.journal("lictor.driver.rejected.v1") == []

    run.resume()
    assert run.executor.calls == ["driver", "driver"]
    [rejected] = run.journal("lictor.driver.rejected.v1")
    assert (rejected["attempt"], rejected["reason"]) == (1, "servicio")

    final = run.resume()

    assert final["exit_code"] == 0, final.get("exit_reason")
    assert run.executor.calls.count("driver") == 2


def test_a_refactor_and_a_consolidation_wait_for_it_too(tmp_path: Path) -> None:
    def work(task: AgentTask, call: str, _calls: int) -> None:
        if call == "IVA-001":
            _write(task, "src/vacio.py", "")  # what the refactor leaves open, for the end
        if call == "refactor":
            if run.executor.calls[-1] == "consolidation":
                (task.cwd / "src" / "vacio.py").unlink()
            else:
                _write(task, _CODE, (task.cwd / _CODE).read_text("utf-8") + "# mejor\n")
            run.app.up = False

    run = _Run(tmp_path, work, _consolidating)
    final, paused = run.start(), []
    while final.get("exit_code") is None:
        assert run.paused["reason"] == "external_service"
        paused.append((run.state["resume_to"], len(run.executor.calls)))
        assert run.state["external_pause"]["call"]["agent_signal"] != "external_service"
        final = run.resume()

    assert final["exit_code"] == 0, final.get("exit_reason")
    assert paused == [("verify_refactor", 3), ("verify_consolidation", 5)]
    assert run.executor.calls == [
        *("driver", "IVA-001", "refactor:IVA-001", "IVA-002", "consolidation")
    ]
    [applied, _] = run.journal("lictor.run.consolidated.v1")
    assert (applied["outcome"], applied["attempt"]) == ("applied", 1)


def test_a_pause_whose_tree_git_lost_repeats_its_call_without_counting_it(tmp_path: Path) -> None:
    def work(_task: AgentTask, call: str, calls: int) -> None:
        if (call, calls) == ("IVA-001", 1):
            run.app.up = False

    run = _Run(tmp_path, work)
    run.start()
    lost, there = run.state["attempt_tree"], run.context.vcs.has_tree

    with patch.object(run.context.vcs, "has_tree", lambda tree: tree != lost and there(tree)):
        final = run.resume()

    assert final["exit_code"] == 0, final.get("exit_reason")
    assert run.executor.calls.count("IVA-001") == 2
    [first, _] = run.journal(VERIFY_FINISHED)
    assert (first["attempt"], first["ok"]) == (1, True)


def test_the_probe_at_the_end_waits_for_it_and_the_assertion_names_it(tmp_path: Path) -> None:
    _, config, context, executor = _left_to_assert(tmp_path)
    context, app = _needing(context, tmp_path)
    probing: Any = context.assert_scenarios
    probe, asked = probing.probe, []

    def falls_first(request: Any) -> Any:
        asked.append(request)
        app.up = len(asked) > 1
        return probe(request)

    with patch.object(probing, "probe", falls_first):
        graph = create_graph(
            context, checkpointer=get_sqlite_saver(tmp_path / ".lictor" / "c.sqlite")
        )
        first = {"run_id": RUN, "config_hash": "h", "driver_attempts": 0, "status": {}}
        graph.invoke(first, config=config, durability=DURABILITY)
        [interrupt] = graph.get_state(config).tasks[0].interrupts
        assert interrupt.value["reason"] == "external_service"
        assert interrupt.value["resume_to"] == "assert_scenarios"
        assert "lo que queda por afirmar se juzga de nuevo" in interrupt.value["detail"]
        calls = list(executor.calls)

        graph.invoke(Command(resume=True), config=config, durability=DURABILITY)
        [interrupt] = graph.get_state(config).tasks[0].interrupts
        assert interrupt.value["reason"] == "awaiting_assertion"
        answer = {"asserted": ["IVA-002"], "declined": [], "by": _ASSERTER, "via": "terminal"}
        final = graph.invoke(Command(resume=answer), config=config, durability=DURABILITY)

    assert final["exit_code"] == 0, final.get("exit_reason")
    assert executor.calls == calls
    [asserted] = _journal_data(tmp_path, "lictor.scenario.asserted.v1")
    assert asserted["external"] == ["app"]


def test_without_a_service_from_outside_no_event_names_any(tmp_path: Path) -> None:
    run = _Run(tmp_path, lambda _task, _call, _calls: None)
    run.graph = create_graph(
        dataclasses.replace(run.context, acceptance_needs=()),
        checkpointer=get_sqlite_saver(tmp_path / ".lictor" / "d.sqlite"),
    )

    assert run.start()["exit_code"] == 0

    assert run.app.probes == []
    for kind in (VERIFY_FINISHED, "lictor.scenario.green.v1", "lictor.driver.measured.v1"):
        told = run.journal(kind)
        assert told
        assert all("external" not in data for data in told)
