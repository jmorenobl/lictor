"""The check at the run's end in the graph (0.38.0, amendment of ADR-0007): `verify_run`, its
exit 20, what every exit and pause tells of it, and its edges."""

import json
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from langchain_core.runnables import RunnableConfig

from lictor.adapters.agents.fake import FakeExecutor
from lictor.application.head_run import HeadPlace
from lictor.application.ports import AuditSink, EventLog
from lictor.application.usecases.build_report import BuildReport
from lictor.application.usecases.verify_run import VerifyRun
from lictor.application.verification_env import VerificationEnvironment, VerificationEnvSpec
from lictor.domain.controls import CommandControl
from lictor.domain.errors import EnvironmentUnavailableError, ExitCode
from lictor.domain.model import CommandOutput, Event, JournalDamage
from lictor.domain.routing import (
    END,
    route_after_scenarios,
    route_commit_consolidation,
    route_consolidate,
    route_verify_consolidation,
    route_verify_run,
)
from lictor.domain.stages import RUN_VERIFIED, ResultBranch
from lictor.orchestration.graph import (
    DURABILITY,
    GraphContext,
    GraphState,
    _GraphNodes,
    create_graph,
    get_sqlite_saver,
)
from tests.integration.test_graph import (
    DRIVER_TEST_CODE,
    GOOD_FILES,
    DynamicTestRunner,
    _consolidating,
    _fresh_state,
    _setup_test_environment,
)
from tests.readers import all_readers

END_CONTROL = CommandControl(
    id="lint", level="L2", run="true end-runner", report="exit-code", stage="run"
)
FAILED = "Falla lint, que corre al final del run: el trabajo está en su rama y ningún escenario"


class EndRunner(DynamicTestRunner):
    """The graph's runner, with the command of the run's end: it passes unless told to fail."""

    def __init__(self, repo_dir: Path, *, fails: bool = False) -> None:
        super().__init__(repo_dir)
        self.fails = fails
        self.end_calls: list[dict[str, str] | None] = []

    def run(
        self,
        cmd: Any,
        cwd: Path,
        timeout_s: int | None = None,
        env: dict[str, str] | None = None,
    ) -> CommandOutput:
        if "end-runner" in " ".join(str(c) for c in cmd):
            self.end_calls.append(env)
            code = 1 if self.fails else 0
            return CommandOutput(returncode=code, stdout="", stderr="roto", duration_ms=20)
        return super().run(cmd, cwd, timeout_s, env)


def _with_run_stage(
    context: GraphContext, runner: EndRunner, environment: Any = None
) -> GraphContext:
    """The context with a `run` control and what runs it once at the run's end."""
    env = environment or VerificationEnvironment(
        context.vcs,
        runner,
        AuditSink(context.event_log, context.clock),
        context.project_root,
        VerificationEnvSpec(),
    )
    place = HeadPlace(env, context.vcs, all_readers(), context.project_root)
    return replace(
        context,
        run_controls=(END_CONTROL,),
        verify_run=VerifyRun(place, (*context.controls, END_CONTROL)),
        build_report=BuildReport(context.event_log),
    )


def _run(context: GraphContext, run_id: str) -> dict[str, Any]:
    graph = create_graph(context, get_sqlite_saver(context.project_root / ".lictor" / "c.sqlite"))
    config = cast(RunnableConfig, {"configurable": {"thread_id": run_id}})
    return cast(
        dict[str, Any], graph.invoke(_fresh_state(run_id), config=config, durability=DURABILITY)
    )


def _events(root: Path, kind: str) -> list[dict[str, Any]]:
    lines = (root / ".lictor" / "journal.jsonl").read_text("utf-8").splitlines()
    return [json.loads(line)["data"] for line in lines if f'"{kind}"' in line]


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, capture_output=True, text=True, check=True
    ).stdout.strip()


def _good(tmp_path: Path, **modes: Any) -> tuple[GraphContext, EndRunner]:
    executor = FakeExecutor(mode="good", files_to_write=GOOD_FILES, **modes)
    context = _setup_test_environment(tmp_path, executor)
    runner = EndRunner(tmp_path, fails=False)
    return _with_run_stage(context, runner), runner


def test_a_run_without_run_controls_keeps_its_journal_and_asks_git_nothing_more(
    tmp_path: Path,
) -> None:
    """Invariant 2: without `"stage": "run"` nothing changes: no event, no key in `run.started`,
    no section, and neither the node nor the exit asks git one question more."""
    executor = FakeExecutor(mode="good", files_to_write=GOOD_FILES)
    context = replace(_setup_test_environment(tmp_path, executor), build_report=None)

    final = _run(context, "20261216-100000-0001")

    assert final["exit_code"] == 0
    assert _events(tmp_path, RUN_VERIFIED) == []
    [started] = _events(tmp_path, "lictor.run.started.v1")
    assert "run_controls" not in started
    assert "run_stage" not in final
    vcs = MagicMock()
    nodes = _GraphNodes(replace(context, vcs=vcs))
    state = cast(GraphState, {**final, "run_stage": {"tree": "t", "blocked": ["x"]}})
    assert nodes.verify_run(state) == {}
    assert nodes._run_controls_told(state).failed == ()
    assert nodes._run_stage_on_head(state) is None
    assert vcs.mock_calls == []


def test_a_run_control_that_passes_runs_once_over_the_last_head_and_exits_0(
    tmp_path: Path,
) -> None:
    context, runner = _good(tmp_path)

    final = _run(context, "20261216-100000-0002")

    assert final["exit_code"] == 0, final["exit_reason"]
    assert len(runner.end_calls) == 1
    # Every green is due there, as in a refactor's verification.
    assert (runner.end_calls[0] or {}).get("LICTOR_DUE", "").split() == ["IVA-001", "IVA-002"]
    [verified] = _events(tmp_path, RUN_VERIFIED)
    assert verified["head"] == _git(tmp_path, "rev-parse", "HEAD")
    assert verified["tree"] == _git(tmp_path, "rev-parse", "HEAD^{tree}")
    assert verified["blocked"] == []
    assert list(verified["controls"]) == ["lint"]
    [started] = _events(tmp_path, "lictor.run.started.v1")
    assert started["run_controls"] == [
        {"id": "lint", "level": "L2", "mode": "block", "min_score": None}
    ]
    assert final["run_stage"]["tree"] == verified["tree"]
    report = (tmp_path / ".lictor" / "report.md").read_text("utf-8")
    assert "## Controles del final del run" in report
    assert "- **lint**: correcto" in report
    assert "final del run" not in final["exit_reason"]


def test_a_run_control_that_fails_exits_20_and_leaves_every_green(tmp_path: Path) -> None:
    context, runner = _good(tmp_path)
    runner.fails = True

    final = _run(context, "20261216-100000-0003")

    assert final["exit_code"] == int(ExitCode.RUN_CONTROL)
    assert final["status"] == {"IVA-001": "green", "IVA-002": "green"}
    assert set(context.vcs.get_trailers("Scenario")) == {"IVA-001", "IVA-002"}
    assert _events(tmp_path, "lictor.scenario.quarantined.v1") == []
    reason = final["exit_reason"]
    assert reason.startswith("Ejecución completada: 2 escenarios en verde.")
    assert reason.endswith(f"{FAILED} se culpa. Arréglalo antes de integrar.")
    [verified] = _events(tmp_path, RUN_VERIFIED)
    assert verified["blocked"] == ["lint"]
    report = (tmp_path / ".lictor" / "report.md").read_text("utf-8")
    assert "- **lint**: falla," in report
    # `report` finishing again tells it once (D2).
    again = _GraphNodes(context).report(cast(GraphState, final))
    assert again["exit_reason"] == reason


def test_with_a_quarantine_the_run_exits_30_and_tells_the_failure(tmp_path: Path) -> None:
    executor = FakeExecutor(
        mode="good",
        scenario_modes={"IVA-002": "fail"},
        files_to_write={
            "driver": {"tests/acceptance/test_iva.py": DRIVER_TEST_CODE},
            "IVA-001": {"src/iva.py": "# IVA-001: OK\n"},
            "fail": {"src/iva.py": "# IVA-001: OK\n# sin terminar\n"},
        },
    )
    context = _with_run_stage(
        _setup_test_environment(tmp_path, executor), EndRunner(tmp_path, fails=True)
    )

    final = _run(context, "20261216-100000-0004")

    assert final["exit_code"] == int(ExitCode.QUARANTINED)
    assert FAILED in final["exit_reason"]


def test_in_a_linked_worktree_a_failure_never_invites_to_merge(tmp_path: Path) -> None:
    context, runner = _good(tmp_path)
    runner.fails = True
    branch = ResultBranch("lictor/iva", str(tmp_path), reached_end=False)

    final = _run(replace(context, result=branch), "20261216-100000-0005")

    assert final["exit_code"] == int(ExitCode.RUN_CONTROL)
    assert final["exit_reason"].endswith(
        f"El resultado está en la rama lictor/iva, en `{tmp_path}`. {FAILED} se culpa. "
        "Arréglalo en ese worktree antes de integrarlo."
    )
    assert "git merge" not in final["exit_reason"]


def test_a_run_that_doesnt_change_the_tree_doesnt_run_them(tmp_path: Path) -> None:
    context, runner = _good(tmp_path)
    assert _run(context, "20261216-100000-0006")["exit_code"] == 0

    again = _run(context, "20261216-100000-0007")

    assert again["exit_code"] == 0
    assert len(runner.end_calls) == 1
    assert len(_events(tmp_path, RUN_VERIFIED)) == 1
    report = (tmp_path / ".lictor" / "report.md").read_text("utf-8")
    assert "No hizo falta: el run no cambió el árbol" in report


class _KilledError(Exception):
    """A kill after the node's event, before its checkpoint."""


class _KillingLog:
    """The journal, killing the run once right after it records the run's end."""

    def __init__(self, inner: EventLog) -> None:
        self.inner, self.armed = inner, True

    def append(self, event: Event) -> None:
        self.inner.append(event)
        if event.type == RUN_VERIFIED and self.armed:
            self.armed = False
            raise _KilledError

    def events(self, run_id: str | None = None) -> list[Event]:
        return self.inner.events(run_id)

    def damage(self) -> JournalDamage:
        return self.inner.damage()


def test_a_kill_after_its_event_runs_it_again_and_the_report_takes_the_last(
    tmp_path: Path,
) -> None:
    """D7: the state is the source; two executions over the same tree, both timed."""
    context, runner = _good(tmp_path)
    killing = replace(context, event_log=cast(EventLog, _KillingLog(context.event_log)))
    graph = create_graph(killing, get_sqlite_saver(tmp_path / ".lictor" / "c.sqlite"))
    config = cast(RunnableConfig, {"configurable": {"thread_id": "20261216-100000-0008"}})

    with pytest.raises(_KilledError):
        graph.invoke(_fresh_state("20261216-100000-0008"), config=config, durability=DURABILITY)
    assert graph.get_state(config).next == ("verify_run",)
    final = graph.invoke(None, config=config, durability=DURABILITY)

    assert final["exit_code"] == 0
    assert len(runner.end_calls) == 2
    first, last = _events(tmp_path, RUN_VERIFIED)
    assert first["tree"] == last["tree"]
    assert first["step"] != last["step"]
    report = (tmp_path / ".lictor" / "report.md").read_text("utf-8")
    assert "Se ejecutaron 2 veces sobre el mismo árbol" in report
    assert "| lint | 2 |" in report


class _Environment:
    """The verification environment, with what `ensure` does at each call scripted."""

    def __init__(self, real: VerificationEnvironment, script: list[object]) -> None:
        self.real, self.script = real, script

    def ensure(self, run_id: str) -> str | None:
        step = self.script.pop(0) if self.script else None
        if isinstance(step, Exception):
            raise step
        return cast(str | None, step)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.real, name)


def _scripted(tmp_path: Path, script: list[object]) -> tuple[GraphContext, EndRunner]:
    executor = FakeExecutor(mode="good", files_to_write=GOOD_FILES)
    context = _setup_test_environment(tmp_path, executor)
    runner = EndRunner(tmp_path)
    real = VerificationEnvironment(
        context.vcs,
        runner,
        AuditSink(context.event_log, context.clock),
        tmp_path,
        VerificationEnvSpec(),
    )
    return _with_run_stage(context, runner, _Environment(real, script)), runner


def test_an_environment_that_cant_be_built_leaves_the_run_at_the_node(tmp_path: Path) -> None:
    """D4: not caught. The checkpoint stays at `verify_run`, and the resume runs it there."""
    context, runner = _scripted(tmp_path, [EnvironmentUnavailableError("sin red")])
    graph = create_graph(context, get_sqlite_saver(tmp_path / ".lictor" / "c.sqlite"))
    config = cast(RunnableConfig, {"configurable": {"thread_id": "20261216-100000-0009"}})

    with pytest.raises(EnvironmentUnavailableError):
        graph.invoke(_fresh_state("20261216-100000-0009"), config=config, durability=DURABILITY)
    assert graph.get_state(config).next == ("verify_run",)
    final = graph.invoke(None, config=config, durability=DURABILITY)

    assert final["exit_code"] == 0
    assert len(runner.end_calls) == 1


def test_an_environment_changed_before_anything_ran_exits_40_naming_them(tmp_path: Path) -> None:
    context, runner = _scripted(tmp_path, ["El entorno de verificación cambió: a, b"])

    final = _run(context, "20261216-100000-0010")

    assert final["exit_code"] == int(ExitCode.ENVIRONMENT_UNAVAILABLE)
    assert runner.end_calls == []
    reason = final["exit_reason"]
    assert reason.startswith("Los controles del final del run no se ejecutaron: El entorno")
    assert "Queda sin comprobar lint, que corre al final del run: ejecútalo" in reason
    assert _events(tmp_path, RUN_VERIFIED) == []
    # The report says why none ran from what the exit left unchecked, not from its code.
    [finished] = _events(tmp_path, "lictor.run.finished.v1")
    assert finished["run_unchecked"] == ["lint"]
    report = (tmp_path / ".lictor" / "report.md").read_text("utf-8")
    assert "No se ejecutaron: el run paró antes de su final." in report


def test_an_environment_left_changed_blocks_every_control_that_ran(tmp_path: Path) -> None:
    context, _ = _scripted(tmp_path, [None, "El entorno de verificación cambió: x, y"])

    final = _run(context, "20261216-100000-0011")

    assert final["exit_code"] == int(ExitCode.RUN_CONTROL)
    [verified] = _events(tmp_path, RUN_VERIFIED)
    assert verified["blocked"] == ["lint"]
    assert "quedó cambiado" in verified["reasons"]["lint"]


def test_an_exit_of_the_assertion_after_the_end_tells_the_failure(tmp_path: Path) -> None:
    context, runner = _good(tmp_path)
    runner.fails = True
    final = _run(context, "20261216-100000-0012")
    state = cast(GraphState, {**final, "exit_code": None})

    stopped = _GraphNodes(context)._finish(state, 10, "No se puede afirmar.", at="assertion")

    assert FAILED in stopped["exit_reason"]


def test_a_consolidation_stopped_at_its_verification_goes_on_to_the_end(tmp_path: Path) -> None:
    """D9: before 0.38.0 that route had no edge in `verify_consolidation`'s map."""
    executor = FakeExecutor(files_to_write=GOOD_FILES)
    context = _consolidating(tmp_path, executor)
    saver = get_sqlite_saver(tmp_path / ".lictor" / "c.sqlite")
    graph = create_graph(context, saver)
    config = cast(RunnableConfig, {"configurable": {"thread_id": "20261216-100000-0013"}})
    done = graph.invoke(_fresh_state("20261216-100000-0013"), config=config)
    assert done["exit_code"] == 0, done.get("exit_reason")

    graph.update_state(
        config,
        {
            "exit_code": None,
            "attempt_tree": "t",
            "agent_signal": None,
            "consolidation_outcome": None,
            "head_measures": None,
        },
        as_node="consolidate",
    )
    assert graph.get_state(config).next == ("verify_consolidation",)
    final = graph.invoke(None, config=config)

    assert final["consolidation_outcome"] == "unmeasured"
    assert final["exit_code"] == 0


def _states() -> list[dict[str, object]]:
    """Consolidation stopped or not, by something to assert or not, by `exit_code` set or not."""
    left = {"excluded": {"IVA-002": "to_assert"}, "status": {"IVA-002": "pending"}}
    states = []
    for outcome in (None, "applied", "discarded", "unmeasured", "spent", "nothing"):
        for asserting in ({}, left, {**left, "assertion_decision": {"asserted": []}}):
            for code in ({}, {"exit_code": 40}):
                for tree in ({}, {"attempt_tree": "t"}):
                    for verified in ({}, {"last_verify": {"ok": True}}):
                        states.append(
                            {
                                "consolidation_outcome": outcome,
                                **asserting,
                                **code,
                                **tree,
                                **verified,
                            }
                        )
    return states


def test_every_route_lands_on_an_edge_of_its_node(tmp_path: Path) -> None:
    """D9: what each routing function that ends the scenarios returns is in its node's map."""
    executor = FakeExecutor(mode="good", files_to_write=GOOD_FILES)
    for consolidate in (False, True):
        root = tmp_path / str(consolidate)
        root.mkdir()
        context = (
            _consolidating(root, executor)
            if consolidate
            else _setup_test_environment(root, executor)
        )
        builder = create_graph(context).builder
        routes = {
            "consolidate": route_consolidate,
            "verify_consolidation": route_verify_consolidation,
            "commit_consolidation": route_commit_consolidation,
            "verify_run": route_verify_run,
        }
        for node, route in routes.items():
            [branch] = builder.branches[node].values()
            ends = set(cast(dict[str, str], branch.ends))
            for state in _states():
                assert route(state) in ends, (node, state)
        [pick] = builder.branches["pick_next"].values()
        for state in _states():
            if state.get("exit_code") is None:
                target = route_after_scenarios(state, consolidate=consolidate)
                assert target in set(cast(dict[str, str], pick.ends)), state
        [end] = builder.branches["verify_run"].values()
        assert END in set(cast(dict[str, str], end.ends))


class JUnitEndRunner(EndRunner):
    """The command of the run's end writes a JUnit report of two passing tests to its `{out}`."""

    def run(
        self,
        cmd: Any,
        cwd: Path,
        timeout_s: int | None = None,
        env: dict[str, str] | None = None,
    ) -> CommandOutput:
        args = [str(c) for c in cmd]
        if "end-runner" in " ".join(args):
            Path(args[-1]).write_text(
                '<testsuites><testsuite><testcase name="test_a" classname="tests.unit.t"/>'
                '<testcase name="test_b" classname="tests.unit.t"/></testsuite></testsuites>',
                encoding="utf-8",
            )
        return super().run(cmd, cwd, timeout_s, env)


def test_the_pyramid_reads_the_runs_end_reports_through_the_one_resolver(tmp_path: Path) -> None:
    """The pyramid of `run.finished` and the survey of what no control executed read one
    resolver of the final HEAD's JUnit: a `run` control's report, from the run's end."""
    executor = FakeExecutor(mode="good", files_to_write=GOOD_FILES)
    base = _setup_test_environment(tmp_path, executor)
    runner = JUnitEndRunner(tmp_path)
    end = CommandControl(
        id="integracion", level="L2", run="true end-runner {out}", report="junit", stage="run"
    )
    context = _with_run_stage(base, runner)
    place = cast(VerifyRun, context.verify_run).place
    context = replace(
        context,
        readers=all_readers(),
        run_controls=(end,),
        verify_run=VerifyRun(place, (*base.controls, end)),
    )

    final = _run(context, "20261216-100000-0001")

    assert final["exit_code"] == 0
    [finished] = _events(tmp_path, "lictor.run.finished.v1")
    layers = {layer["control"]: layer for layer in finished["pyramid"]["layers"]}
    assert layers["integracion"]["tests"] == 2


class SlowEndRunner(EndRunner):
    """The command of the run's end takes 5 s by its clock."""

    def run(
        self,
        cmd: Any,
        cwd: Path,
        timeout_s: int | None = None,
        env: dict[str, str] | None = None,
    ) -> CommandOutput:
        output = super().run(cmd, cwd, timeout_s, env)
        if "end-runner" in " ".join(str(c) for c in cmd):
            return replace(output, duration_ms=5_000)
        return output


def test_a_run_control_above_its_suite_budget_is_told_and_never_fails_the_run(
    tmp_path: Path,
) -> None:
    """The suite's budget at the run's end: its one execution above it runs once, blocks
    nothing and ends in 0; the journal keeps the budget, and the report counts it and its time."""
    executor = FakeExecutor(mode="good", files_to_write=GOOD_FILES)
    base = _setup_test_environment(tmp_path, executor)
    runner = SlowEndRunner(tmp_path)
    end = replace(END_CONTROL, budget_s=1)
    context = _with_run_stage(base, runner)
    place = cast(VerifyRun, context.verify_run).place
    context = replace(
        context, run_controls=(end,), verify_run=VerifyRun(place, (*base.controls, end))
    )

    final = _run(context, "20261216-100000-0010")

    assert final["exit_code"] == 0, final["exit_reason"]
    assert len(runner.end_calls) == 1
    [verified] = _events(tmp_path, RUN_VERIFIED)
    assert verified["blocked"] == []
    assert verified["controls"]["lint"]["budget_s"] == 1
    report = (tmp_path / ".lictor" / "report.md").read_text("utf-8")
    assert "| lint | 1 s | 1 | 1 | 5 s |" in report
    assert "- **Por encima del presupuesto de la suite**: lint (1 de 1" in report
    assert "final del run 5 s" in report
