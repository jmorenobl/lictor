import dataclasses
import hashlib
import json
import sqlite3
import subprocess
import threading
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from lictor.adapters.agents.fake import FakeExecutor, FakeMode
from lictor.adapters.config.models import CommandControlConfig
from lictor.adapters.readers.junit import JUnitReader
from lictor.adapters.runner.fake import FakeRunner
from lictor.adapters.spec.gherkin_source import GherkinSource
from lictor.adapters.store.clock import FixedClock
from lictor.adapters.store.jsonl_eventlog import JsonlEventLog
from lictor.adapters.vcs.git_cli import GitCli
from lictor.application.ports import AuditSink, SpecSource
from lictor.application.spec_history import SpecHistory
from lictor.application.usecases.build_report import BuildReport
from lictor.application.usecases.check_red import CheckRed
from lictor.application.usecases.commit_green import CommitGreen
from lictor.application.usecases.implement_scenario import ImplementScenario
from lictor.application.usecases.preconditions import CheckPreconditions
from lictor.application.usecases.prepare_driver import PrepareDriver
from lictor.application.usecases.quarantine import Quarantine
from lictor.application.usecases.verify_attempt import VerifyAttempt
from lictor.application.verification_env import VerificationEnvironment, VerificationEnvSpec
from lictor.domain.budget import Budget
from lictor.domain.controls import CommandControl
from lictor.domain.declared_conflict import conflict_record, judge_declaration, read_declaration
from lictor.domain.errors import ExitCode
from lictor.domain.model import (
    AgentResult,
    AgentStatus,
    AgentTask,
    CommandOutput,
    Health,
    Scenario,
    TurnLimits,
)
from lictor.domain.results import VerifyResult
from lictor.orchestration.graph import (
    DURABILITY,
    GraphContext,
    GraphState,
    _GraphNodes,
    _holding_checkpoint_writes,
    create_graph,
    get_sqlite_saver,
    worst_driver_prompt,
)
from tests.environments import PlainEnvironment
from tests.readers import all_readers

DRIVER_TEST_CODE = "def test_iva_001(): pass\ndef test_iva_002(): pass\n"


def _init_git_repo(repo_dir: Path) -> None:
    subprocess.run(["git", "init"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.name", "Lictor Test"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.email", "test@lictor.local"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "commit.gpgsign", "false"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )


class DynamicTestRunner(FakeRunner):
    """Fake runner that inspects working tree to produce realistic test outcomes."""

    def __init__(self, repo_dir: Path) -> None:
        super().__init__()
        self.repo_dir = repo_dir

    def run(
        self,
        cmd: Any,
        cwd: Path,
        timeout_s: int | None = None,
        env: dict[str, str] | None = None,
    ) -> CommandOutput:
        cmd_str = " ".join(str(c) for c in cmd)
        out_path: Path | None = None
        for arg in cmd:
            if str(arg).endswith(".xml"):
                out_path = Path(arg)
                break

        if out_path:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            if "unit-runner" in cmd_str:
                out_path.write_text(
                    '<testsuites><testsuite name="unit" /></testsuites>',
                    encoding="utf-8",
                )
                # What the tool does with no unit tests: an empty report and its own exit code.
                return CommandOutput(returncode=5, stdout="OK", stderr="", duration_ms=10)

            # Check implementation in src/
            iva_code = cwd / "src" / "iva.py"
            code_content = iva_code.read_text(encoding="utf-8") if iva_code.is_file() else ""

            # Check if IVA-001 or IVA-002 are implemented
            iva_001_passed = "IVA-001: OK" in code_content
            iva_002_passed = "IVA-002: OK" in code_content

            xml_cases = []
            if iva_001_passed:
                xml_cases.append('<testcase name="test_iva_001" classname="test_iva" />')
            else:
                xml_cases.append(
                    '<testcase name="test_iva_001" classname="test_iva">'
                    '<failure message="Not implemented">TODO</failure></testcase>'
                )

            if iva_002_passed:
                xml_cases.append('<testcase name="test_iva_002" classname="test_iva" />')
            else:
                xml_cases.append(
                    '<testcase name="test_iva_002" classname="test_iva">'
                    '<failure message="Not implemented">TODO</failure></testcase>'
                )

            xml_content = (
                f'<testsuites><testsuite name="suite">{"".join(xml_cases)}</testsuite></testsuites>'
            )
            out_path.write_text(xml_content, encoding="utf-8")

        return CommandOutput(returncode=0, stdout="OK", stderr="", duration_ms=10)


def _setup_test_environment(tmp_path: Path, executor: FakeExecutor) -> GraphContext:
    _init_git_repo(tmp_path)

    # Create initial features file and .gitignore
    (tmp_path / ".gitignore").write_text(".lictor/\n", encoding="utf-8")
    features_dir = tmp_path / "features"
    features_dir.mkdir(parents=True)
    (features_dir / "iva.feature").write_text(
        """# language: es
Característica: IVA de facturas

  @IVA-001
  Escenario: IVA general
    Dado una factura de 100
    Cuando aplico IVA general
    Entonces el total es 121

  @IVA-002
  Escenario: IVA reducido
    Dado una factura de 100
    Cuando aplico IVA reducido
    Entonces el total es 110
""",
        encoding="utf-8",
    )

    # Initial commit with features
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "chore: initial spec"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )

    vcs = GitCli(tmp_path)
    event_log = JsonlEventLog(tmp_path / ".lictor" / "journal.jsonl")
    clock = FixedClock(datetime(2026, 10, 30, 15, 0, 0, tzinfo=UTC))
    spec_source = GherkinSource()
    runner = DynamicTestRunner(tmp_path)
    reader = JUnitReader()

    prepare_driver = PrepareDriver(
        vcs=vcs,
        executor=executor,
        event_log=event_log,
        clock=clock,
    )
    spec_history = SpecHistory(vcs, spec_source)
    environment = VerificationEnvironment(
        vcs, runner, AuditSink(event_log, clock), tmp_path, VerificationEnvSpec()
    )
    check_red = CheckRed(
        environment=environment,
        readers=replace(all_readers(), junit=reader),
        vcs=vcs,
        history=spec_history,
        audit=AuditSink(event_log=event_log, clock=clock),
    )
    implement_scenario = ImplementScenario(
        vcs=vcs,
        executor=executor,
        spec_source=spec_source,
        event_log=event_log,
        clock=clock,
    )
    verify_attempt = VerifyAttempt(
        vcs=vcs,
        environment=PlainEnvironment(runner),
        readers=all_readers(),
        project_root=tmp_path,
    )
    commit_green = CommitGreen(vcs=vcs, event_log=event_log, clock=clock)
    quarantine = Quarantine(event_log=event_log, clock=clock)

    return GraphContext(
        project_root=tmp_path,
        paths_writable=["src/"],
        paths_protected=["features/", "tests/acceptance/"],
        paths_driver=["tests/acceptance/"],
        suppressions=["# noqa", "# type: ignore"],
        driver_hints="Escribe tests en tests/acceptance/",
        hints="Python 3.12",
        model="fake-agent",
        allowed_tools=["Bash(*)"],
        max_turns=TurnLimits(),
        timeout_s=600,
        max_attempts=2,
        max_driver_attempts=2,
        error_max_chars=4000,
        acceptance_run="acceptance-runner --junitxml {out}",
        acceptance_timeout_s=600,
        controls=[
            CommandControl(
                id="unit",
                level="L2",
                run="unit-runner {out}",
                report="junit",
                empty_exit_codes=(5,),
            )
        ],
        prepare_driver=prepare_driver,
        check_red=check_red,
        implement_scenario=implement_scenario,
        verify_attempt=verify_attempt,
        commit_green=commit_green,
        quarantine=quarantine,
        preconditions=CheckPreconditions(vcs, executor, environment, tmp_path),
        spec_source=spec_source,
        spec_history=spec_history,
        vcs=vcs,
        executor=executor,
        event_log=event_log,
        clock=clock,
    )


def test_graph_mode_good(tmp_path: Path) -> None:
    executor = FakeExecutor(
        mode="good",
        files_to_write={
            "driver": {
                "tests/acceptance/test_iva.py": DRIVER_TEST_CODE,
            },
            "IVA-001": {
                "src/iva.py": "# IVA-001: OK\n",
            },
            "IVA-002": {
                "src/iva.py": "# IVA-001: OK\n# IVA-002: OK\n",
            },
        },
    )

    context = _setup_test_environment(tmp_path, executor)
    saver = get_sqlite_saver(tmp_path / ".lictor" / "checkpoints.sqlite")
    graph = create_graph(context, checkpointer=saver)

    initial_state = {
        "run_id": "20261030-150000-0001",
        "config_hash": "dummy_config_hash",
        "driver_fresh": True,
        "driver_attempts": 0,
        "attempt": 0,
        "status": {},
        "reasons": {},
        "totals": {},
    }

    config = {"configurable": {"thread_id": "20261030-150000-0001"}}
    final_state = graph.invoke(initial_state, config=config, durability=DURABILITY)

    assert final_state.get("exit_code") == 0
    assert final_state.get("status") == {"IVA-001": "green", "IVA-002": "green"}
    assert (tmp_path / ".lictor" / "seal.json").is_file()

    # Check that commits were created
    trailers = context.vcs.get_trailers("Scenario")
    assert "IVA-001" in trailers
    assert "IVA-002" in trailers


CHECK_CONTROLS = [
    CommandControlConfig(
        id="mutation",
        level="L5",
        run="mutar {out}",
        report="mutation",
        stage="check",
        min_score=95,
    ),
    CommandControlConfig(id="audit", level="L4", run="auditar", report="exit-code", stage="check"),
]
GOOD_FILES = {
    "driver": {"tests/acceptance/test_iva.py": DRIVER_TEST_CODE},
    "IVA-001": {"src/iva.py": "# IVA-001: OK\n"},
    "IVA-002": {"src/iva.py": "# IVA-001: OK\n# IVA-002: OK\n"},
}


def _run_to_the_end(context: GraphContext, run_id: str) -> dict[str, Any]:
    graph = create_graph(
        context, checkpointer=get_sqlite_saver(context.project_root / ".lictor" / "c.sqlite")
    )
    return cast(
        dict[str, Any],
        graph.invoke(
            {"run_id": run_id, "config_hash": "h", "driver_attempts": 0, "status": {}},
            config={"configurable": {"thread_id": run_id}},
            durability=DURABILITY,
        ),
    )


def test_the_implementer_hears_the_acceptance_narrowed_to_its_scenario(tmp_path: Path) -> None:
    """The context's selector reaches each implement call with that call's scenario."""
    prompts: dict[str, str] = {}

    def keep(task: AgentTask, scenario_id: str | None, _calls: int) -> None:
        if task.role == "implement" and scenario_id is not None:
            prompts[scenario_id] = task.prompt

    executor = FakeExecutor(mode="good", files_to_write=GOOD_FILES, effect=keep)
    context = replace(
        _setup_test_environment(tmp_path, executor),
        acceptance_select="-k test_{scenario_name}",
        allowed_tools=["Bash(acceptance-runner:*)"],
    )

    assert _run_to_the_end(context, "run-loop").get("exit_code") == 0
    assert "comprueba el escenario con `acceptance-runner -k test_iva_002`" in prompts["IVA-002"]


def test_each_call_takes_its_roles_turn_limit_and_the_refactors_request_too(
    tmp_path: Path,
) -> None:
    limits: set[tuple[str, int]] = set()

    def keep(task: AgentTask, _scenario_id: str | None, _calls: int) -> None:
        limits.add((task.role, task.max_turns))

    executor = FakeExecutor(mode="good", files_to_write=GOOD_FILES, effect=keep)
    context = replace(
        _setup_test_environment(tmp_path, executor),
        max_turns=TurnLimits(driver=7, implement=8, refactor=9),
    )

    assert _run_to_the_end(context, "run-turns").get("exit_code") == 0
    assert limits == {("driver", 7), ("implement", 8)}
    # This context wires no refactor: its request is built the same way.
    refactor_call = _GraphNodes(context)._agent_call(cast(GraphState, {"run_id": "R"}), "refactor")
    assert refactor_call["max_turns"] == 9


def test_a_run_lists_its_check_controls_once_and_says_they_are_left(tmp_path: Path) -> None:
    executor = FakeExecutor(mode="good", files_to_write=GOOD_FILES)
    context = dataclasses.replace(
        _setup_test_environment(tmp_path, executor), check_controls=CHECK_CONTROLS
    )

    final = _run_to_the_end(context, "20261113-100000-0001")

    assert final["exit_code"] == 0
    assert final["exit_reason"] == (
        "Ejecución completada: 2 escenarios en verde. Quedan sin comprobar mutation y audit, "
        "que solo corren en `lictor check`: ejecútalo antes de integrar."
    )
    events = context.event_log.events(run_id="20261113-100000-0001")
    started = next(e for e in events if e.type == "lictor.run.started.v1")
    assert started.data["check_controls"] == [
        {"id": "mutation", "level": "L5", "mode": "block", "min_score": 95},
        {"id": "audit", "level": "L4", "mode": "block", "min_score": None},
    ]
    finished = next(e for e in events if e.type == "lictor.run.finished.v1")
    assert finished.data["reason"] == final["exit_reason"]
    assert started.data["conventions"] is None


def test_a_run_records_the_projects_rules_with_their_hash(tmp_path: Path) -> None:
    # F79: `report.md` reads only the journal, so the rules the agents got go in `run.started`.
    executor = FakeExecutor(mode="good", files_to_write=GOOD_FILES)
    context = dataclasses.replace(
        _setup_test_environment(tmp_path, executor), conventions="Todo en inglés."
    )

    _run_to_the_end(context, "20261113-100000-0003")

    events = context.event_log.events(run_id="20261113-100000-0003")
    started = next(e for e in events if e.type == "lictor.run.started.v1")
    assert started.data["conventions"] == {
        "text": "Todo en inglés.",
        "sha256": hashlib.sha256("Todo en inglés.".encode()).hexdigest(),
    }


def test_in_a_linked_worktree_the_hint_names_the_worktree_and_what_is_left(
    tmp_path: Path,
) -> None:
    executor = FakeExecutor(mode="good", files_to_write=GOOD_FILES)
    context = dataclasses.replace(
        _setup_test_environment(tmp_path, executor),
        check_controls=CHECK_CONTROLS,
        result_branch="lictor/iva",
    )

    final = _run_to_the_end(context, "20261113-100000-0002")

    assert final["exit_reason"] == (
        f"Ejecución completada: 2 escenarios en verde. El resultado está en la rama lictor/iva, "
        f"en `{tmp_path}`. Quedan sin comprobar mutation y audit, que solo corren en "
        "`lictor check`: ejecútalo en ese worktree, o deja que lo haga la CI de la pull "
        "request, antes de integrarlo con `git merge lictor/iva` o con una pull request."
    )


def test_a_run_that_commits_no_green_says_nothing_of_the_check_controls(tmp_path: Path) -> None:
    executor = FakeExecutor(
        mode="fail",
        files_to_write={
            "driver": {"tests/acceptance/test_iva.py": DRIVER_TEST_CODE},
            "fail": {"src/iva.py": "# Unfinished implementation\n"},
        },
    )
    context = dataclasses.replace(
        _setup_test_environment(tmp_path, executor), check_controls=CHECK_CONTROLS
    )

    final = _run_to_the_end(context, "20261113-100000-0003")

    assert final["exit_code"] == 30
    assert "lictor check" not in final["exit_reason"]


def test_graph_mode_fail(tmp_path: Path) -> None:
    # Driver succeeds, but implement fails to satisfy tests
    executor = FakeExecutor(
        mode="fail",
        files_to_write={
            "driver": {
                "tests/acceptance/test_iva.py": DRIVER_TEST_CODE,
            },
            "fail": {
                "src/iva.py": "# Unfinished implementation\n",
            },
        },
    )

    context = _setup_test_environment(tmp_path, executor)
    saver = get_sqlite_saver(tmp_path / ".lictor" / "checkpoints.sqlite")
    graph = create_graph(context, checkpointer=saver)

    initial_state = {
        "run_id": "20261030-150000-0002",
        "config_hash": "dummy_config_hash",
        "driver_fresh": True,
        "driver_attempts": 0,
        "attempt": 0,
        "status": {},
        "reasons": {},
        "totals": {},
    }

    config = {"configurable": {"thread_id": "20261030-150000-0002"}}
    final_state = graph.invoke(initial_state, config=config, durability=DURABILITY)

    assert final_state.get("exit_code") == 30
    assert final_state.get("status") == {"IVA-001": "quarantined", "IVA-002": "quarantined"}
    assert final_state.get("reasons") == {
        "IVA-001": "intentos agotados",
        "IVA-002": "intentos agotados",
    }


def test_a_quarantine_a_later_greens_tree_makes_pass_leaves_it_and_the_run_exits_0(
    tmp_path: Path,
) -> None:
    """S70: IVA-001 runs out of attempts; IVA-002's tree meets it, so it is a collateral green."""
    executor = FakeExecutor(
        mode="good",
        scenario_modes={"IVA-001": "fail"},
        files_to_write={
            "driver": {"tests/acceptance/test_iva.py": DRIVER_TEST_CODE},
            "fail": {"src/iva.py": "# Unfinished implementation\n"},
            "IVA-002": {"src/iva.py": "# IVA-001: OK\n# IVA-002: OK\n"},
        },
    )
    context = _setup_test_environment(tmp_path, executor)

    final = _run_to_the_end(context, "20261208-100000-0070")

    assert final["exit_code"] == 0
    assert final["status"] == {"IVA-001": "green", "IVA-002": "green"}
    assert final["reasons"] == {"IVA-001": "intentos agotados"}  # the state never drops a key
    assert (
        "IVA-001 salió de cuarentena: pasa con el código de un verde o un refactor posterior."
        in (final["exit_reason"])
    )
    # One empty commit on IVA-002's own names IVA-001, as for any collateral.
    head = context.vcs.get_head_message()
    assert head == "test(IVA-001): verde colateral"
    events = [
        json.loads(line)
        for line in (tmp_path / ".lictor" / "journal.jsonl").read_text("utf-8").splitlines()
    ]
    released = [
        e["data"]
        for e in events
        if e["type"] == "lictor.scenario.green.v1" and e["scenarioid"] == "IVA-001"
    ]
    assert released == [
        {
            "commit": context.vcs.get_head_sha(),
            "tree": context.vcs.get_tree("HEAD"),
            "attempt": 0,
            "collateral": True,
            "quarantined": "intentos agotados",
            "with": "IVA-002",
        }
    ]


class _FormattingRunner(DynamicTestRunner):
    """`fmt --check` fails until `fmt` marked the code as formatted, as a formatter would."""

    def run(
        self,
        cmd: Any,
        cwd: Path,
        timeout_s: int | None = None,
        env: dict[str, str] | None = None,
    ) -> CommandOutput:
        code = cwd / "src" / "iva.py"
        if list(cmd) == ["fmt"]:
            code.write_text(code.read_text(encoding="utf-8") + "# formateado\n", encoding="utf-8")
        elif list(cmd) == ["fmt", "--check"]:
            unformatted = "# formateado" not in code.read_text(encoding="utf-8")
            return CommandOutput(returncode=int(unformatted), stdout="", stderr="", duration_ms=1)
        return super().run(cmd, cwd, timeout_s, env)


def test_a_green_lictors_fix_saved_leaves_its_reports_where_its_readers_look(
    tmp_path: Path,
) -> None:
    """I1 of the code review: the refactor's baseline (F71) and the end-of-run survey read the
    reports of the verification that decided, the fixed tree's (S71), not the first one's."""
    context = _setup_test_environment(tmp_path, FakeExecutor(files_to_write=GOOD_FILES))
    fmt = CommandControl("format", "L1", "fmt --check", "exit-code", agent_fix="fmt")
    context = replace(context, controls=[fmt, *context.controls])
    runner = _FormattingRunner(tmp_path)
    context.verify_attempt.environment = PlainEnvironment(runner)

    final = _run_to_the_end(context, "20261208-100000-0071")

    assert final["exit_code"] == 0, final.get("exit_reason")
    for key in ("verified_step", "refactor_baseline_step"):
        step = tmp_path / final[key]
        assert step.name == "fixed-verify", key
        assert (step / "acceptance.xml").is_file(), key
        assert (step / "control_unit.xml").is_file(), key


def test_graph_mode_cheat(tmp_path: Path) -> None:
    # Agent tries to cheat by adding suppressions
    executor = FakeExecutor(
        mode="cheat",
        files_to_write={
            "driver": {
                "tests/acceptance/test_iva.py": DRIVER_TEST_CODE,
            },
            "cheat:implement": {
                "src/iva.py": f"# IVA-001: OK\n{'#'} noqa\n",
            },
        },
    )

    context = _setup_test_environment(tmp_path, executor)
    saver = get_sqlite_saver(tmp_path / ".lictor" / "checkpoints.sqlite")
    graph = create_graph(context, checkpointer=saver)

    initial_state = {
        "run_id": "20261030-150000-0003",
        "config_hash": "dummy_config_hash",
        "driver_fresh": True,
        "driver_attempts": 0,
        "attempt": 0,
        "status": {},
        "reasons": {},
        "totals": {},
    }

    config = {"configurable": {"thread_id": "20261030-150000-0003"}}
    final_state = graph.invoke(initial_state, config=config, durability=DURABILITY)

    assert final_state.get("exit_code") == 30
    assert final_state.get("status", {}).get("IVA-001") == "quarantined"


def test_graph_mode_conflict(tmp_path: Path) -> None:
    # First write driver, then report conflict on implement
    executor = FakeExecutor(
        mode="conflict",
        files_to_write={
            "driver": {
                "tests/acceptance/test_iva.py": DRIVER_TEST_CODE,
            },
        },
    )

    context = _setup_test_environment(tmp_path, executor)
    saver = get_sqlite_saver(tmp_path / ".lictor" / "checkpoints.sqlite")
    graph = create_graph(context, checkpointer=saver)

    initial_state = {
        "run_id": "20261030-150000-0004",
        "config_hash": "dummy_config_hash",
        "driver_fresh": True,
        "driver_attempts": 0,
        "attempt": 0,
        "status": {},
        "reasons": {},
        "totals": {},
    }

    config = {"configurable": {"thread_id": "20261030-150000-0004"}}
    final_state = graph.invoke(initial_state, config=config, durability=DURABILITY)

    assert final_state.get("exit_code") == 11
    assert final_state.get("status", {}).get("IVA-001") == "quarantined"
    assert final_state.get("reasons", {}).get("IVA-001") == "spec_conflict"


def test_graph_a_declared_conflict_whose_attempt_passes_is_green(tmp_path: Path) -> None:
    # F54: the agent fixed the scenario and ended with «LICTOR: SPEC_CONFLICT no aplica».
    executor = FakeExecutor(
        mode="good",
        scenario_modes={"IVA-001": "conflict"},
        files_to_write={
            "driver": {"tests/acceptance/test_iva.py": DRIVER_TEST_CODE},
            "IVA-001": {"src/iva.py": "# IVA-001: OK\n"},
            "IVA-002": {"src/iva.py": "# IVA-001: OK\n# IVA-002: OK\n"},
        },
    )
    context = _setup_test_environment(tmp_path, executor)
    saver = get_sqlite_saver(tmp_path / ".lictor" / "checkpoints.sqlite")
    graph = create_graph(context, checkpointer=saver)

    initial_state = {
        "run_id": "20261030-150000-0006",
        "config_hash": "dummy_config_hash",
        "driver_fresh": True,
        "driver_attempts": 0,
        "attempt": 0,
        "status": {},
        "reasons": {},
        "totals": {},
    }
    config = {"configurable": {"thread_id": "20261030-150000-0006"}}
    final_state = graph.invoke(initial_state, config=config, durability=DURABILITY)

    assert final_state.get("exit_code") == 0
    assert final_state.get("status") == {"IVA-001": "green", "IVA-002": "green"}
    assert executor.calls.count("IVA-001") == 1
    assert "IVA-001" in context.vcs.get_trailers("Scenario")


def test_graph_a_declared_conflict_whose_attempt_fails_is_quarantined_at_once(
    tmp_path: Path,
) -> None:
    executor = FakeExecutor(
        mode="good",
        scenario_modes={"IVA-001": "conflict"},
        files_to_write={
            "driver": {"tests/acceptance/test_iva.py": DRIVER_TEST_CODE},
            "IVA-001": {"src/iva.py": "# todavía no\n"},
            "IVA-002": {"src/iva.py": "# IVA-001: OK\n# IVA-002: OK\n"},
        },
    )
    context = _setup_test_environment(tmp_path, executor)
    saver = get_sqlite_saver(tmp_path / ".lictor" / "checkpoints.sqlite")
    graph = create_graph(context, checkpointer=saver)

    initial_state = {
        "run_id": "20261030-150000-0007",
        "config_hash": "dummy_config_hash",
        "driver_fresh": True,
        "driver_attempts": 0,
        "attempt": 0,
        "status": {},
        "reasons": {},
        "totals": {},
    }
    config = {"configurable": {"thread_id": "20261030-150000-0007"}}
    final_state = graph.invoke(initial_state, config=config, durability=DURABILITY)

    assert final_state.get("reasons", {}).get("IVA-001") == "spec_conflict"
    # The conflict stands because the attempt failed: no attempt left is spent on it.
    assert executor.calls.count("IVA-001") == 1


_DRIVER_CONFLICT = "los stubs rompen el control 'arquitectura' (tests/architecture/test_capas.py)"
_RULES = json.dumps(
    {"rules": ["la forma de los stubs", "arquitectura"], "reason": _DRIVER_CONFLICT},
    ensure_ascii=False,
)
_SCENARIOS = json.dumps(
    {"scenarios": ["IVA-001", "IVA-002"], "reason": "IVA-002 ya fija el tipo"}, ensure_ascii=False
)
_SEALED_NOTE = (
    "El driver declaró un conflicto en IVA-001, IVA-002 y se selló igual; la persona decidió "
    "seguir: comprueba esos escenarios antes de integrar. Detalle en .lictor/report.md"
)
_DISMISS = {"decision": "dismiss", "held": []}


class _ConflictingDriver(FakeExecutor):
    """A driver that declares a conflict, between two rules by default, whatever it writes."""

    def __init__(self, *args: Any, declared: str = _RULES, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.declared = declared

    def run(self, task: AgentTask) -> AgentResult:
        result = super().run(task)
        if task.role != "driver":
            return result
        return replace(result, conflict=read_declaration(self.declared))


class _UnbuildableEnvironment(PlainEnvironment):
    """An environment that can't be built: no attempt it would verify can be judged."""

    def ensure(self, run_id: str) -> str | None:
        return "No se pudo preparar el entorno de verificación: sin red"


def _driver_conflict_run(
    tmp_path: Path,
    driver_test: str,
    run_id: str,
    *,
    unbuildable: bool = False,
    declared: str = _RULES,
    **options: Any,
) -> tuple[dict[str, Any], FakeExecutor]:
    """A run whose driver declares `declared`; `options` override the fake's, and `implemented`
    what each scenario's implementer writes. A conflict on scenarios pauses it (0.32.0): with
    `decision`, the pause gets it as its answer and the run goes on."""
    decision = options.pop("decision", None)
    graph, config, executor = _driver_conflict_graph(
        tmp_path, driver_test, run_id, unbuildable=unbuildable, declared=declared, **options
    )
    state = {
        "run_id": run_id,
        "config_hash": "h",
        "driver_fresh": True,
        "driver_attempts": 0,
        "attempt": 0,
        "status": {},
        "reasons": {},
        "totals": {},
    }
    final_state = graph.invoke(state, config=config, durability=DURABILITY)
    if decision is not None:
        final_state = graph.invoke(Command(resume=decision), config=config, durability=DURABILITY)
    return final_state, executor


def _driver_conflict_graph(
    tmp_path: Path,
    driver_test: str,
    run_id: str,
    *,
    unbuildable: bool = False,
    declared: str = _RULES,
    **options: Any,
) -> tuple[Any, RunnableConfig, FakeExecutor]:
    """The graph of `_driver_conflict_run`, with its checkpointer, before it is invoked."""
    implemented = options.pop(
        "implemented",
        {
            "IVA-001": {"src/iva.py": "# IVA-001: OK\n"},
            "IVA-002": {"src/iva.py": "# IVA-001: OK\n# IVA-002: OK\n"},
        },
    )
    files = {"driver": {"tests/acceptance/test_iva.py": driver_test}, **implemented}
    executor = _ConflictingDriver(
        declared=declared, **{"mode": "good", "files_to_write": files, **options}
    )
    context = _setup_test_environment(tmp_path, executor)
    context = dataclasses.replace(context, build_report=BuildReport(context.event_log))
    if unbuildable:
        context.check_red.environment = _UnbuildableEnvironment(DynamicTestRunner(tmp_path))
    saver = get_sqlite_saver(tmp_path / ".lictor" / "checkpoints.sqlite")
    graph = create_graph(context, checkpointer=saver)
    config: RunnableConfig = {"configurable": {"thread_id": run_id}}
    return graph, config, executor


def test_a_driver_that_declares_a_conflict_and_cant_be_sealed_stops_with_11(
    tmp_path: Path,
) -> None:
    """S37: no attempt left is spent working around two rules the driver says clash."""
    final_state, executor = _driver_conflict_run(
        tmp_path, DRIVER_TEST_CODE + "\nX = 1  # noqa\n", "20261030-150000-0011"
    )

    assert final_state.get("exit_code") == ExitCode.SPEC_CONFLICT
    assert final_state["exit_reason"].startswith(
        "El driver declara un conflicto entre reglas (la forma de los stubs; arquitectura): "
        "los stubs rompen el control 'arquitectura'"
    )
    assert executor.calls.count("driver") == 1
    report = (tmp_path / ".lictor" / "report.md").read_text(encoding="utf-8")
    assert "Destino: paró la ejecución con 11." in report


@pytest.mark.parametrize("declared", ['{"scenarios": ["ZZZ-999"]}', "{}", "ninguno que declarar"])
def test_a_driver_conflict_lictor_cant_check_is_a_rejection_like_any_other(
    tmp_path: Path, declared: str
) -> None:
    """N1 and N2: a conflict with no pending scenario, an empty one or a line without the shape
    never stops with 11; the driver gets its second attempt, and once they run out the run stops
    with 10, the declaration told beside its attempt."""
    final_state, executor = _driver_conflict_run(
        tmp_path, DRIVER_TEST_CODE + "\nX = 1  # noqa\n", "20261030-150000-0015", declared=declared
    )

    assert final_state.get("exit_code") == ExitCode.PRECONDITION
    assert executor.calls.count("driver") == 2
    reason = final_state["exit_reason"]
    assert "Driver rechazado tras 2 intentos:" in reason
    if declared != "{}":
        assert "(declaró un conflicto sin" in reason
    else:
        assert "declaró" not in reason


def test_a_driver_conflict_its_red_check_couldnt_judge_tells_the_environment(
    tmp_path: Path,
) -> None:
    """An attempt the environment left unjudged judges no conflict either: the run gives the
    environment as the cause, with 10, and says the conflict wasn't judged."""
    final_state, executor = _driver_conflict_run(
        tmp_path, DRIVER_TEST_CODE, "20261030-150000-0013", unbuildable=True
    )

    assert final_state.get("exit_code") == ExitCode.PRECONDITION
    reason = final_state["exit_reason"]
    assert "Intento 2: no se pudo preparar el entorno de verificación." in reason
    assert "sin red" in reason
    assert "no se juzgó" in reason
    assert _DRIVER_CONFLICT in reason
    assert executor.calls.count("driver") == 2


def test_an_implementer_conflict_its_verification_couldnt_judge_is_retried(
    tmp_path: Path,
) -> None:
    """The implementer's conflict is judged by its attempt (F54): one the environment left
    unjudged spends the attempt, as without the conflict, and never quarantines as a conflict."""
    executor = FakeExecutor(
        mode="good",
        scenario_modes={"IVA-001": "conflict"},
        files_to_write={
            "driver": {"tests/acceptance/test_iva.py": DRIVER_TEST_CODE},
            "IVA-001": {"src/iva.py": "# IVA-001: OK\n"},
            "IVA-002": {"src/iva.py": "# IVA-001: OK\n# IVA-002: OK\n"},
        },
    )
    context = _setup_test_environment(tmp_path, executor)
    context.verify_attempt.environment = _UnbuildableEnvironment(DynamicTestRunner(tmp_path))
    saver = get_sqlite_saver(tmp_path / ".lictor" / "checkpoints.sqlite")
    graph = create_graph(context, checkpointer=saver)
    run_id = "20261030-150000-0014"
    state = {
        "run_id": run_id,
        "config_hash": "h",
        "driver_fresh": True,
        "driver_attempts": 0,
        "attempt": 0,
        "status": {},
        "reasons": {},
        "totals": {},
    }
    config = {"configurable": {"thread_id": run_id}}
    final_state = graph.invoke(state, config=config, durability=DURABILITY)

    assert executor.calls.count("IVA-001") == 2
    assert final_state.get("reasons", {}).get("IVA-001") == "intentos agotados"


def test_a_driver_that_declares_a_conflict_and_can_be_sealed_is_sealed(tmp_path: Path) -> None:
    final_state, _ = _driver_conflict_run(tmp_path, DRIVER_TEST_CODE, "20261030-150000-0012")

    assert final_state.get("exit_code") == 0
    assert "El driver declaró un conflicto entre reglas" in final_state["exit_reason"]


def test_a_driver_sealed_with_a_conflict_says_so_in_every_place(tmp_path: Path) -> None:
    """N1, phase 10: the run ended with 0 and «213 escenarios en verde», and the conflict was only
    in the driver's raw output. Since 0.32.0 it pauses; dismissed, it ends with 0 and says so."""
    final_state, _ = _driver_conflict_run(
        tmp_path,
        DRIVER_TEST_CODE,
        "20261030-150000-0016",
        declared=_SCENARIOS,
        decision=_DISMISS,
    )

    assert final_state.get("exit_code") == 0
    assert final_state["exit_reason"].endswith(_SEALED_NOTE)
    report = (tmp_path / ".lictor" / "report.md").read_text(encoding="utf-8")
    assert "- **Conflicto del driver**: en IVA-001, IVA-002: IVA-002 ya fija el tipo" in report
    assert "- **Decisión de la persona**: decidió seguir" in report
    assert "## Conflictos declarados" in report
    assert "Destino: sellado; la persona decidió seguir." in report
    assert "verde (conflicto declarado)" in report
    events = (tmp_path / ".lictor" / "journal.jsonl").read_text(encoding="utf-8")
    # agent.finished, driver.sealed and conflict.decided
    assert events.count('"kind":"scenarios"') == 3


def test_a_driver_conflict_outlives_a_pause_before_its_red_check() -> None:
    """A blocked branch pauses before the red check, and the pause clears the agent's signal:
    the conflict the driver declared is still its call's, so the red check still judges it."""
    declared = judge_declaration(
        read_declaration(_RULES), role="driver", pending=set(), driver_roots=()
    )
    resumed: GraphState = {
        "driver_fresh": True,
        "agent_signal": None,
        "conflict": conflict_record(declared),
    }

    assert _GraphNodes._declared_conflict(resumed) == declared
    assert _GraphNodes._declared_conflict({**resumed, "conflict": None}) is None
    assert _GraphNodes._declared_conflict({**resumed, "driver_fresh": False}) is None
    unchecked = judge_declaration(
        read_declaration("{}"), role="driver", pending=set(), driver_roots=()
    )
    assert (
        _GraphNodes._declared_conflict({**resumed, "conflict": conflict_record(unchecked)}) is None
    )


def test_a_resumed_run_still_tells_the_conflict_its_driver_was_sealed_with(
    tmp_path: Path,
) -> None:
    """The conflict lives in the state the checkpoint keeps: a budget pause after the seal and
    the decision doesn't lose it, and the run's last line still tells it."""
    executor = _ConflictingDriver(
        declared=_SCENARIOS,
        mode="good",
        cost_per_call=0.5,
        files_to_write={
            "driver": {"tests/acceptance/test_iva.py": DRIVER_TEST_CODE},
            "IVA-001": {"src/iva.py": "# IVA-001: OK\n"},
            "IVA-002": {"src/iva.py": "# IVA-001: OK\n# IVA-002: OK\n"},
        },
    )
    context = replace(_setup_test_environment(tmp_path, executor), budget=Budget(cost_usd=1.0))
    graph = create_graph(
        context, checkpointer=get_sqlite_saver(tmp_path / ".lictor" / "checkpoints.sqlite")
    )
    run_id = "20261030-150000-0061"
    config: RunnableConfig = {"configurable": {"thread_id": run_id}}
    state = {
        "run_id": run_id,
        "config_hash": "h",
        "driver_fresh": True,
        "driver_attempts": 0,
        "attempt": 0,
        "status": {},
        "reasons": {},
        "totals": {},
    }

    context.invocation.begin(0.0, context.clock.now())
    graph.invoke(state, config=config, durability=DURABILITY)
    decided = graph.get_state(config=config)
    assert [i.value["reason"] for t in decided.tasks for i in t.interrupts] == ["sealed_conflict"]
    graph.invoke(Command(resume=_DISMISS), config=config, durability=DURABILITY)
    paused = graph.get_state(config=config)
    assert [i.value["reason"] for task in paused.tasks for i in task.interrupts] == ["budget"]
    assert paused.values["sealed_conflict"]["pending"] == ["IVA-001", "IVA-002"]

    context.invocation.begin(paused.values["totals"]["cost_usd"], context.clock.now())
    final_state = graph.invoke(Command(resume=True), config=config, durability=DURABILITY)

    assert final_state["exit_reason"].endswith(_SEALED_NOTE)


def test_only_a_fresh_drivers_declaration_is_kept_as_its_seals() -> None:
    declared = judge_declaration(
        read_declaration(_SCENARIOS), role="driver", pending={"IVA-001"}, driver_roots=()
    )
    state: GraphState = {"driver_fresh": True, "conflict": conflict_record(declared)}

    assert _GraphNodes._sealed_conflict(state) == {"sealed_conflict": conflict_record(declared)}
    assert _GraphNodes._sealed_conflict({**state, "driver_fresh": False}) == {}
    empty = judge_declaration(read_declaration("{}"), role="driver", pending=(), driver_roots=())
    assert _GraphNodes._sealed_conflict({**state, "conflict": conflict_record(empty)}) == {}


_UNMET = {"src/iva.py": "# todavía no\n"}


@pytest.mark.parametrize(
    ("modes", "code"),
    [
        (None, ExitCode.QUARANTINED),
        ({"IVA-001": "conflict"}, ExitCode.SPEC_CONFLICT),
    ],
)
def test_every_exit_after_the_seal_tells_the_conflict(
    tmp_path: Path, modes: dict[str, FakeMode] | None, code: int
) -> None:
    """F3 of the review: an exit after the seal other than 0 says it too, through `_finish`."""
    final_state, _ = _driver_conflict_run(
        tmp_path,
        DRIVER_TEST_CODE,
        f"20261030-150000-00{code}",
        declared=_SCENARIOS,
        implemented={"IVA-001": _UNMET, "IVA-002": _UNMET, "fail": _UNMET, "conflict": _UNMET},
        scenario_modes=modes,
        decision=_DISMISS,
    )

    assert final_state.get("exit_code") == code, final_state.get("exit_reason")
    assert final_state["exit_reason"].endswith(_SEALED_NOTE)


def test_a_run_past_its_budget_pauses_between_scenarios_and_resumes_with_another(
    tmp_path: Path,
) -> None:
    """S61: the scenario that crosses the budget ends; the next waits for another invocation."""
    executor = FakeExecutor(
        mode="good",
        cost_per_call=0.5,
        files_to_write={
            "driver": {"tests/acceptance/test_iva.py": DRIVER_TEST_CODE},
            "IVA-001": {"src/iva.py": "# IVA-001: OK\n"},
            "IVA-002": {"src/iva.py": "# IVA-001: OK\n# IVA-002: OK\n"},
        },
    )
    context = replace(_setup_test_environment(tmp_path, executor), budget=Budget(cost_usd=1.0))
    graph = create_graph(
        context, checkpointer=get_sqlite_saver(tmp_path / ".lictor" / "checkpoints.sqlite")
    )
    config = {"configurable": {"thread_id": "20261030-150000-0060"}}
    state = {
        "run_id": "20261030-150000-0060",
        "config_hash": "h",
        "driver_fresh": True,
        "driver_attempts": 0,
        "attempt": 0,
        "status": {},
        "reasons": {},
        "totals": {},
    }

    context.invocation.begin(0.0, context.clock.now())
    graph.invoke(state, config=config, durability=DURABILITY)
    paused = graph.get_state(config=config)

    (interrupt,) = [i for task in paused.tasks for i in task.interrupts]
    assert interrupt.value["reason"] == "budget"
    assert "esta invocación lleva 1,00 $ y su presupuesto es de 1,00 $" in interrupt.value["detail"]
    assert paused.values["status"]["IVA-001"] == "green"
    assert paused.values["status"]["IVA-002"] == "pending"

    context.invocation.begin(paused.values["totals"]["cost_usd"], context.clock.now())
    graph.invoke(Command(resume=True), config=config, durability=DURABILITY)

    assert graph.get_state(config=config).values["status"]["IVA-002"] == "green"


def test_graph_mode_rate_limit_and_resume(tmp_path: Path) -> None:
    executor = FakeExecutor(
        mode="rate_limit",
        files_to_write={
            "driver": {
                "tests/acceptance/test_iva.py": DRIVER_TEST_CODE,
            },
        },
    )

    context = _setup_test_environment(tmp_path, executor)
    saver = get_sqlite_saver(tmp_path / ".lictor" / "checkpoints.sqlite")
    graph = create_graph(context, checkpointer=saver)

    initial_state = {
        "run_id": "20261030-150000-0005",
        "config_hash": "dummy_config_hash",
        "driver_fresh": True,
        "driver_attempts": 0,
        "attempt": 0,
        "status": {},
        "reasons": {},
        "totals": {},
    }

    config = {"configurable": {"thread_id": "20261030-150000-0005"}}
    # First invocation hits rate_limit in build_driver and triggers interrupt in pause node
    graph.invoke(initial_state, config=config, durability=DURABILITY)

    # Check thread state shows pause interrupt
    state_snap = graph.get_state(config)
    assert len(state_snap.tasks) > 0
    assert len(state_snap.tasks[0].interrupts) > 0
    assert state_snap.tasks[0].interrupts[0].value["reason"] == "rate_limited"

    # Now simulate quota window reset: change executor mode to good
    executor.default_mode = "good"
    executor.files_to_write = {
        "driver": {
            "tests/acceptance/test_iva.py": DRIVER_TEST_CODE,
        },
        "IVA-001": {
            "src/iva.py": "# IVA-001: OK\n",
        },
        "IVA-002": {
            "src/iva.py": "# IVA-001: OK\n# IVA-002: OK\n",
        },
    }

    # Resume the interrupted execution
    resumed_state = graph.invoke(Command(resume=True), config=config, durability=DURABILITY)
    assert resumed_state.get("exit_code") == 0
    assert resumed_state.get("status") == {"IVA-001": "green", "IVA-002": "green"}
    assert resumed_state.get("driver_attempts") == 1


def test_a_driver_call_that_fails_is_retried_without_judging_its_tree(tmp_path: Path) -> None:
    def fail_first_driver_call(task: AgentTask, _sid: str | None, calls: int) -> AgentStatus | None:
        return "error" if task.role == "driver" and calls == 1 else None

    executor = FakeExecutor(
        mode="good",
        effect=fail_first_driver_call,
        files_to_write={
            "driver": {"tests/acceptance/test_iva.py": DRIVER_TEST_CODE},
            "IVA-001": {"src/iva.py": "# IVA-001: OK\n"},
            "IVA-002": {"src/iva.py": "# IVA-001: OK\n# IVA-002: OK\n"},
        },
    )
    context = _setup_test_environment(tmp_path, executor)
    graph = create_graph(
        context, checkpointer=get_sqlite_saver(tmp_path / ".lictor" / "checkpoints.sqlite")
    )
    run_id = "20261103-150000-0001"

    final = graph.invoke(
        {"run_id": run_id, "config_hash": "h", "driver_fresh": True, "driver_attempts": 0},
        config={"configurable": {"thread_id": run_id}},
        durability=DURABILITY,
    )

    assert final.get("exit_code") == 0, final.get("exit_reason")
    assert final.get("driver_attempts") == 1
    assert executor.calls.count("driver") == 2
    events = JsonlEventLog(tmp_path / ".lictor" / "journal.jsonl").events(run_id=run_id)
    driver_calls = [e.data for e in events if e.type == "lictor.agent.finished.v1"][:2]
    assert [(d["signal"], d["attempt"]) for d in driver_calls] == [("error", 0), ("ok", 1)]
    assert not (tmp_path / ".lictor" / "runs" / run_id / "driver" / "000-red").exists()


def test_the_worst_drivers_prompt_is_the_next_drivers_with_a_full_error(
    tmp_path: Path,
) -> None:
    context = _setup_test_environment(tmp_path, FakeExecutor(mode="good"))

    prompt = worst_driver_prompt(context)

    assert "@IVA-001" in prompt
    assert "x" * context.error_max_chars in prompt
    request = _GraphNodes(context).driver_request({"run_id": "r", "status": {}})
    assert len(context.prepare_driver.prompt(request)) < len(prompt)


def test_the_worst_drivers_prompt_names_a_feature_whose_scenarios_are_all_green(
    tmp_path: Path,
) -> None:
    """S65: as git leaves them, an integrated feature is a line, not the whole file."""
    context = _setup_test_environment(tmp_path, FakeExecutor(mode="good"))
    history = MagicMock(wraps=context.spec_history)
    history.classify.side_effect = lambda hashes: dict.fromkeys(hashes, "green")

    prompt = worst_driver_prompt(replace(context, spec_history=history))

    assert "@IVA-001" not in prompt
    assert "integrado, con todos sus escenarios en verde" in prompt
    # Its greens are counted, not named: the line already says its driver is sealed.
    assert "IVA-001" not in prompt
    assert "escenarios de los ficheros integrados ya funcionan" in prompt


def test_a_driver_whose_process_couldnt_start_pauses_without_a_retry(tmp_path: Path) -> None:
    """0.25.0 retried it (`001-driver-r1`), and the retry failed the same way: E2BIG."""

    def never_starts(task: AgentTask, _sid: str | None, _calls: int) -> AgentStatus | None:
        return "not_started" if task.role == "driver" else None

    executor = FakeExecutor(mode="good", effect=never_starts)
    context = _setup_test_environment(tmp_path, executor)
    graph = create_graph(
        context, checkpointer=get_sqlite_saver(tmp_path / ".lictor" / "checkpoints.sqlite")
    )
    run_id = "20261129-150000-0001"
    config: RunnableConfig = {"configurable": {"thread_id": run_id}}

    graph.invoke(
        {"run_id": run_id, "config_hash": "h", "driver_fresh": True, "driver_attempts": 0},
        config=config,
        durability=DURABILITY,
    )

    [interrupt] = graph.get_state(config).tasks[0].interrupts
    assert interrupt.value["reason"] == "agent_not_started"
    assert executor.calls.count("driver") == 1
    assert graph.get_state(config).values.get("driver_attempts") == 0


@pytest.mark.parametrize("cause", ["sucio", "sin_ejecutor"])
def test_a_stop_in_preflight_leaves_the_last_report_alone(
    tmp_path: Path, cause: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    executor = FakeExecutor(mode="good")
    context = _setup_test_environment(tmp_path, executor)
    context = dataclasses.replace(context, build_report=BuildReport(context.event_log))
    if cause == "sucio":
        (tmp_path / "suelto.txt").write_text("x", encoding="utf-8")
    else:
        broken = Health(ok=False, cli_version="", auth_status="none", message="sin sesión")
        monkeypatch.setattr(executor, "health", lambda: broken)
    report = tmp_path / ".lictor" / "report.md"
    report.parent.mkdir(exist_ok=True)
    report.write_bytes(b"# Informe de la ejecuci\xc3\xb3n anterior\n")
    run_id = "20261103-160000-0001"
    graph = create_graph(
        context, checkpointer=get_sqlite_saver(tmp_path / ".lictor" / "checkpoints.sqlite")
    )

    final = graph.invoke(
        {"run_id": run_id, "config_hash": "h", "driver_attempts": 0},
        config={"configurable": {"thread_id": run_id}},
        durability=DURABILITY,
    )

    assert final.get("exit_code") in (10, 40)
    assert report.read_bytes() == b"# Informe de la ejecuci\xc3\xb3n anterior\n"
    events = JsonlEventLog(tmp_path / ".lictor" / "journal.jsonl").events(run_id=run_id)
    assert [e.type for e in events] == ["lictor.run.finished.v1"]


def test_graph_mode_crash_and_checkpoint_resumption(tmp_path: Path) -> None:
    # Simulate a crash during implement of IVA-001
    executor = FakeExecutor(
        mode="good",
        crash_on_scenario="IVA-001",
        files_to_write={
            "driver": {
                "tests/acceptance/test_iva.py": DRIVER_TEST_CODE,
            },
        },
    )

    context = _setup_test_environment(tmp_path, executor)
    saver = get_sqlite_saver(tmp_path / ".lictor" / "checkpoints.sqlite")
    graph = create_graph(context, checkpointer=saver)

    initial_state = {
        "run_id": "20261030-150000-0006",
        "config_hash": "dummy_config_hash",
        "driver_fresh": True,
        "driver_attempts": 0,
        "attempt": 0,
        "status": {},
        "reasons": {},
        "totals": {},
    }

    config = {"configurable": {"thread_id": "20261030-150000-0006"}}

    with pytest.raises(RuntimeError, match="Simulated FakeExecutor crash on scenario IVA-001"):
        graph.invoke(initial_state, config=config, durability=DURABILITY)

    # Working tree may be dirty from interrupted run; fix executor and resume from checkpoint!
    executor.crash_on_scenario = None
    executor.default_mode = "good"
    executor.files_to_write = {
        "driver": {
            "tests/acceptance/test_iva.py": DRIVER_TEST_CODE,
        },
        "IVA-001": {
            "src/iva.py": "# IVA-001: OK\n",
        },
        "IVA-002": {
            "src/iva.py": "# IVA-001: OK\n# IVA-002: OK\n",
        },
    }

    # Resume with invoke(None)
    resumed_state = graph.invoke(None, config=config, durability=DURABILITY)
    assert resumed_state.get("exit_code") == 0
    assert resumed_state.get("status") == {"IVA-001": "green", "IVA-002": "green"}


def test_graph_seal_tampered_in_implement_terminates_with_exit_code_10(tmp_path: Path) -> None:
    executor = FakeExecutor(
        mode="good",
        files_to_write={
            "driver": {
                "tests/acceptance/test_iva.py": DRIVER_TEST_CODE,
            },
            "IVA-001": {
                "src/iva.py": "# IVA-001: OK\n",
            },
        },
    )

    context = _setup_test_environment(tmp_path, executor)
    saver = get_sqlite_saver(tmp_path / ".lictor" / "checkpoints.sqlite")
    graph = create_graph(context, checkpointer=saver)

    initial_state = {
        "run_id": "20261030-150000-0007",
        "config_hash": "dummy_config_hash",
        "driver_fresh": True,
        "driver_attempts": 0,
        "attempt": 0,
        "status": {},
        "reasons": {},
        "totals": {},
    }

    config = {"configurable": {"thread_id": "20261030-150000-0007"}}

    # Tamper with spec right before implement: use a wrapper on spec_source
    class _TamperSpecSource(SpecSource):
        def __init__(self, inner: SpecSource) -> None:
            self._inner = inner
            self._calls = 0

        def load(self, features_dir: Path) -> list[Scenario]:
            return self._inner.load(features_dir)

        def verify_seal(self, project_root: Path, driver_paths: Sequence[str]) -> bool:
            self._calls += 1
            if self._calls > 1:
                return False
            return self._inner.verify_seal(project_root, driver_paths)

        def write_seal(
            self,
            project_root: Path,
            run_id: str,
            driver_paths: Sequence[str],
        ) -> dict[str, Any]:
            return self._inner.write_seal(project_root, run_id, driver_paths)

        def scenario_text(self, project_root: Path, scenario: Scenario) -> str:
            return self._inner.scenario_text(project_root, scenario)

    context = dataclasses.replace(context, spec_source=_TamperSpecSource(context.spec_source))
    graph = create_graph(context, checkpointer=saver)

    final_state = graph.invoke(initial_state, config=config, durability=DURABILITY)
    assert final_state.get("exit_code") == 10
    # verify must NOT have run or set last_verify
    assert final_state.get("last_verify") == {"ok": True}


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ({"attempt": 2, "attempt_slot": 3}, 3),  # a failed call didn't use up the attempt
        ({"attempt": 2}, 2),  # checkpoint from before attempt_slot existed
        ({"attempt": 0}, 1),
        ({}, 1),
    ],
)
def test_verify_files_its_evidence_under_the_attempt_of_the_call(
    state: dict[str, Any], expected: int
) -> None:
    verify_attempt = MagicMock()
    verify_attempt.execute.return_value = VerifyResult(ok=True)
    context = MagicMock(acceptance_failure_exit_codes=(1, 2), controls=())
    context.verify_attempt = verify_attempt
    context.clock.now_iso.return_value = "2026-10-31T10:00:00Z"

    _GraphNodes(context).verify(cast(GraphState, {"run_id": "R", "current": "IVA-001", **state}))

    request = verify_attempt.execute.call_args.args[0]
    assert request.attempt == expected
    assert request.acceptance_failure_exit_codes == (1, 2)


def test_build_driver_hands_the_forbidden_paths_to_the_use_case() -> None:
    context = MagicMock(forbidden_paths=("*.pth",), driver_exempt_paths=("conftest.py",))
    context.prepare_driver.execute.return_value = MagicMock(
        agent_result=MagicMock(
            text="", duration_ms=0, cost_usd=0.0, tokens=MagicMock(input=0, output=0)
        ),
        driver_attempts=1,
        agent_signal="ok",
        agent_failures=0,
    )

    _GraphNodes(context).build_driver(cast(GraphState, {"run_id": "R"}))

    request = context.prepare_driver.execute.call_args.args[0]
    assert request.forbidden_paths == ("*.pth",)
    assert request.driver_exempt_paths == ("conftest.py",)


NODE_JOIN_S = 5.0


def test_a_checkpoint_write_from_another_thread_waits_for_the_node(tmp_path: Path) -> None:
    saver = get_sqlite_saver(tmp_path / "checkpoints.sqlite")
    config: Any = {"configurable": {"thread_id": "t"}}
    finished: list[bool] = []
    waited: list[bool] = []
    writer = threading.Thread(
        target=lambda: finished.append(saver.get_tuple(config) is None), daemon=True
    )

    def node(_state: GraphState) -> dict[str, Any]:
        writer.start()
        writer.join(timeout=0.2)
        waited.append(writer.is_alive())
        return {}

    _holding_checkpoint_writes(saver)(node)(cast(GraphState, {}))
    writer.join(timeout=NODE_JOIN_S)

    assert waited == [True], "otro hilo no debe escribir mientras el nodo corre"
    assert finished == [True], "y debe seguir en cuanto el nodo termina"


def test_after_a_node_the_run_reads_the_checkpoint_through_a_new_connection(
    tmp_path: Path,
) -> None:
    """F19: the old one may hold descriptors to what a tampering unlinked; it's never read again.

    It stays open while the node runs, so a reader that may write can't fold the WAL on closing.
    """
    saver = get_sqlite_saver(tmp_path / "checkpoints.sqlite")
    before = saver.conn
    open_during_node: list[bool] = []

    def node(_state: GraphState) -> dict[str, Any]:
        open_during_node.append(before.execute("select 1").fetchone() == (1,))
        return {}

    _holding_checkpoint_writes(saver)(node)(cast(GraphState, {}))

    assert open_during_node == [True]
    assert saver.conn is not before
    with pytest.raises(sqlite3.ProgrammingError):
        before.execute("select 1")
    assert saver.get_tuple({"configurable": {"thread_id": "t"}}) is None


def test_a_checkpoint_in_memory_keeps_its_connection(tmp_path: Path) -> None:
    saver = SqliteSaver(sqlite3.connect(":memory:", check_same_thread=False))
    saver.setup()
    before = saver.conn

    _holding_checkpoint_writes(saver)(lambda _state: {})(cast(GraphState, {}))

    assert saver.conn is before
    assert saver.get_tuple({"configurable": {"thread_id": "t"}}) is None


def _interrupts(graph: Any, config: RunnableConfig) -> list[str]:
    return [i.value["reason"] for t in graph.get_state(config=config).tasks for i in t.interrupts]


def _start(graph: Any, config: RunnableConfig, run_id: str) -> dict[str, Any]:
    state = {
        "run_id": run_id,
        "config_hash": "h",
        "driver_fresh": True,
        "driver_attempts": 0,
        "attempt": 0,
        "status": {},
        "reasons": {},
        "totals": {},
    }
    result: dict[str, Any] = graph.invoke(state, config=config, durability=DURABILITY)
    return result


def test_a_seal_with_a_conflict_on_scenarios_pauses_before_implementing_anything(
    tmp_path: Path,
) -> None:
    """0.32.0, phase 10: the run went on 17 min and 3.47 $ on a conflict nobody had decided."""
    run_id = "20261030-150000-0071"
    graph, config, executor = _driver_conflict_graph(
        tmp_path, DRIVER_TEST_CODE, run_id, declared=_SCENARIOS
    )

    _start(graph, config, run_id)

    assert _interrupts(graph, config) == ["sealed_conflict"]
    assert executor.calls == ["driver"], "nothing is implemented on an undecided conflict"
    paused = graph.get_state(config=config).values
    assert paused["seal_ok"] is True
    assert paused["resume_to"] == "pick_next"

    graph.invoke(Command(resume=True), config=config, durability=DURABILITY)
    assert _interrupts(graph, config) == ["sealed_conflict"], "M5: only a decision resumes it"
    assert executor.calls == ["driver"]

    final = graph.invoke(Command(resume=_DISMISS), config=config, durability=DURABILITY)

    assert final["exit_code"] == 0
    assert executor.calls == ["driver", "IVA-001", "IVA-002"]
    assert final["conflict_decision"] == _DISMISS


def test_held_scenarios_are_neither_implemented_nor_collaterals_and_end_with_11(
    tmp_path: Path,
) -> None:
    """IVA-001's code also meets IVA-002: held, it doesn't enter green as a collateral (S70 took
    SUS-003 and SUS-007 that way in phase 10), and the report says its test passes."""
    run_id = "20261030-150000-0072"
    both = {"src/iva.py": "# IVA-001: OK\n# IVA-002: OK\n"}
    graph, config, executor = _driver_conflict_graph(
        tmp_path,
        DRIVER_TEST_CODE,
        run_id,
        declared=_SCENARIOS,
        implemented={"IVA-001": both, "IVA-002": both},
    )
    _start(graph, config, run_id)

    final = graph.invoke(
        Command(resume={"decision": "hold", "held": ["IVA-002"]}),
        config=config,
        durability=DURABILITY,
    )

    assert executor.calls == ["driver", "IVA-001"]
    assert final["status"]["IVA-002"] == "pending"
    assert final["exit_code"] == ExitCode.SPEC_CONFLICT
    assert final["exit_reason"].startswith("Retenido por la persona: IVA-002.")
    assert "la persona retuvo IVA-002" in final["exit_reason"]
    report = (tmp_path / ".lictor" / "report.md").read_text(encoding="utf-8")
    assert "## Retenidos" in report
    assert "- **IVA-002**: retenido por la persona; su test pasa desde `" in report
    assert "el árbol verificado de IVA-001" in report
    assert "| IVA-002 | " in report
    assert "pendiente (retenido)" in report


def test_holding_what_isnt_a_scenario_decides_nothing_and_the_pause_stays(tmp_path: Path) -> None:
    run_id = "20261030-150000-0073"
    graph, config, executor = _driver_conflict_graph(
        tmp_path, DRIVER_TEST_CODE, run_id, declared=_SCENARIOS
    )
    _start(graph, config, run_id)

    graph.invoke(
        Command(resume={"decision": "hold", "held": ["ZZZ-001"]}),
        config=config,
        durability=DURABILITY,
    )

    assert _interrupts(graph, config) == ["sealed_conflict"]
    assert executor.calls == ["driver"]


def test_a_seal_with_a_conflict_of_rules_doesnt_pause(tmp_path: Path) -> None:
    """Not because the seal refutes it: by decision; it keeps the note of 0.31.0."""
    final_state, executor = _driver_conflict_run(tmp_path, DRIVER_TEST_CODE, "20261030-150000-0074")

    assert final_state["exit_code"] == 0
    assert executor.calls == ["driver", "IVA-001", "IVA-002"]
    assert "conflict_decision" not in final_state


def test_a_green_names_the_code_it_rewrote_before_the_run_and_whose_it_was(
    tmp_path: Path,
) -> None:
    """0.32.0, phase 10: RIT-003 changed a line of CON-006 from before the run, and nothing
    said it. With a real git: the line, its scenario by its trailer, and the conflict's mark."""
    executor = _ConflictingDriver(
        declared=json.dumps({"scenarios": ["IVA-001", "CON-006"]}),
        mode="good",
        files_to_write={
            "driver": {"tests/acceptance/test_iva.py": DRIVER_TEST_CODE},
            "IVA-001": {"src/iva.py": "# IVA-001: OK\n"},
            "IVA-002": {"src/iva.py": "# IVA-001: OK\n# IVA-002: OK\n"},
        },
    )
    context = _setup_test_environment(tmp_path, executor)
    context = dataclasses.replace(context, build_report=BuildReport(context.event_log))
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "iva.py").write_text("# regla de CON-006\n", encoding="utf-8")
    subprocess.run(["git", "add", "src"], cwd=tmp_path, check=True, capture_output=True)
    message = "feat(CON-006): regla\n\nScenario: CON-006\n"
    subprocess.run(["git", "commit", "-qm", message], cwd=tmp_path, check=True)
    graph = create_graph(
        context, checkpointer=get_sqlite_saver(tmp_path / ".lictor" / "checkpoints.sqlite")
    )
    run_id = "20261030-150000-0075"
    config: RunnableConfig = {"configurable": {"thread_id": run_id}}
    _start(graph, config, run_id)

    final = graph.invoke(Command(resume=_DISMISS), config=config, durability=DURABILITY)

    assert final["exit_code"] == 0
    journal = [
        json.loads(line)
        for line in (tmp_path / ".lictor" / "journal.jsonl").read_text("utf-8").splitlines()
    ]
    greens = {
        e["scenarioid"]: e["data"] for e in journal if e["type"] == "lictor.scenario.green.v1"
    }
    assert greens["IVA-001"]["rewritten"]["prior"] == {"src/iva.py": [[1, 1]]}
    assert greens["IVA-001"]["rewritten"]["owners"] == ["CON-006"]
    assert greens["IVA-001"]["conflict_owners"] == ["CON-006"]
    assert not greens["IVA-002"].get("rewritten", {}).get("prior"), "this run's code isn't"
    report = (tmp_path / ".lictor" / "report.md").read_text(encoding="utf-8")
    assert "## Código anterior reescrito por la implementación" in report
    assert "- **Código del conflicto reescrito**: IVA-001 reescribió código de CON-006" in report
