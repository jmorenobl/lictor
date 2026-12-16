"""Phase 2 (A5, M4, M1): the reason for a failure reaches the agent and the user.

Lowered: e12 (what `condense_error` keeps) is a table in `tests/unit/test_rules.py`; the M4 pause
for the quota is `test_a_paused_run_exits_by_why_it_stopped_and_records_it` in
`tests/unit/test_cli_resume.py`, and the graph's interrupt `test_graph_mode_rate_limit_and_resume`.
The exits of M4 that aren't the class's cell (a green run, a quarantine, a spec conflict, a seal
broken mid-run) are `tests/integration/test_graph_exits.py` and the terminal's line
`test_m4_a_finished_run_says_its_reason_on_stdout_if_green_and_as_an_error_if_not`; a refused
resume is `test_cli_resume.py` (the configuration's refusal and `_refuse_resume`); each call's raw
output is `test_implement_scenario.py`, `test_run_files.py` and `test_agent_events.py`; a passing
measure (d30) is `test_results.py`, `test_verify_attempt.py` and `test_build_report.py`.
"""

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from typer.testing import CliRunner

from lictor.adapters.runner.subprocess_runner import SubprocessRunner
from lictor.adapters.vcs.git_cli import GitCli
from lictor.application.usecases.verify_attempt import VerifyAttempt, VerifyAttemptRequest
from lictor.cli import app
from lictor.domain.model import AgentTask
from tests.environments import PlainEnvironment
from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
    DRIVER,
    DRIVER_PATH,
    GOOD_BY_SCENARIO,
    MODULE_PATH,
    NEGATIVE_CHECK,
    STUB,
    Agent,
    Outcome,
    error_block,
    events_of,
    git,
    good_driver,
    require,
    run_lictor,
    write,
)
from tests.readers import all_readers

MEASURE_CONTROL = {
    "id": "mutacion",
    "level": "L5",
    "run": "sh -c 'echo salida-de-la-medida; exit 7'",
    "report": "exit-code",
    "mode": "measure",
}
# IVA-003 has a test, but it executes no scenario: nothing runs that scenario's steps.
UNLINKED_DRIVER = DRIVER.replace(
    '@scenario(FEATURE, "Importe negativo")\ndef test_iva_003', "def test_otro"
)
MISSING = "Ningún test ejecuta el escenario 'IVA-003'"


@pytest.mark.mechanism("oracle/red-check")
def test_d11_rejected_driver_is_told_which_test_is_missing(make_project: ProjectFactory) -> None:
    root = make_project()

    def driver(task: AgentTask, attempt: int) -> None:
        good_driver(task)
        if attempt == 1:
            write(task.cwd, DRIVER_PATH, UNLINKED_DRIVER)

    agent = Agent(driver=driver)
    run_lictor(root, agent)

    require(len(agent.prompts["driver"]) > 1, "el driver debía reintentarse")
    assert MISSING in error_block(agent.prompts["driver"][1])


@pytest.mark.mechanism("oracle/red-check")
def test_e11_red_rule_names_the_offender_and_only_it(make_project: ProjectFactory) -> None:
    root = make_project()

    def driver(task: AgentTask, attempt: int) -> None:
        good_driver(task)
        if attempt == 1:
            # A new test that passes with the stubs proves nothing: the agent can fix it.
            write(task.cwd, DRIVER_PATH, DRIVER.replace(NEGATIVE_CHECK, "assert True"))

    agent = Agent(driver=driver)
    run_lictor(root, agent)

    require(len(agent.prompts["driver"]) > 1, "el driver debía reintentarse")
    block = error_block(agent.prompts["driver"][1])
    assert "test_iva_003" in block
    assert "test_iva_001" not in block, "lista un rojo legítimo"
    [rejected, *_] = events_of(root, "driver.rejected")
    # 0.33.0: judged test by test, the rejection names the test to fix and nothing else.
    assert rejected["data"]["reason"] == "escenarios"
    assert rejected["data"]["scenarios"]["IVA-003"]["verdict"] == "to_fix"


@pytest.mark.mechanism("controls/crashed-suite", pr=True)
def test_d24_stale_report_does_not_hide_a_crashed_suite(
    make_project: ProjectFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = make_project(sync=False)
    run_dir = root / ".lictor" / "runs" / "R"
    write(
        run_dir,
        "acceptance.xml",
        '<testsuite><testcase name="test_iva_001" classname="t"/></testsuite>',
    )
    readers = all_readers()
    verify = VerifyAttempt(GitCli(root), PlainEnvironment(SubprocessRunner()), readers, root)
    monkeypatch.setattr(verify, "_check_seal", lambda _req: SimpleNamespace(ok=True))

    result = verify.execute(
        VerifyAttemptRequest(
            scenario_id="IVA-001",
            run_id="R",
            suppressions=(),
            acceptance_run=f"{sys.executable} -c 'import sys;sys.exit(3)' --junitxml {{out}}",
            all_scenario_ids=["IVA-001"],
            tree=GitCli(root).get_tree("HEAD"),
            paths_writable=("src/", "tests/unit/"),
            paths_driver=("tests/acceptance/",),
        )
    )

    assert result.ok is False


@pytest.mark.mechanism("start/clean-tree")
def test_d25_dirty_tree_exit_explains_itself(make_project: ProjectFactory) -> None:
    """The run's worktree still has to be clean; the person's checkout no longer does (0.3.0)."""
    root = make_project(sync=False)
    worktree = root.with_name(f"{root.name}-enlazado")
    git(root, "worktree", "add", "-q", "-b", "trabajo", str(worktree))
    write(worktree, "basura.txt", "x")

    result = CliRunner().invoke(app, ["run", "--cwd", str(worktree)])

    require(result.exit_code == 10, f"se esperaba exit 10: {result.exit_code}")
    assert result.output.strip(), "exit 10 sin mensaje"


@pytest.mark.mechanism("oracle/red-check")
def test_m4_rejected_driver_leaves_an_event_and_the_full_error(
    make_project: ProjectFactory,
) -> None:
    root = make_project()

    def driver(task: AgentTask, attempt: int) -> None:
        good_driver(task)
        if attempt == 1:
            write(task.cwd, DRIVER_PATH, UNLINKED_DRIVER)

    run_lictor(root, Agent(driver=driver))

    rejected = events_of(root, "driver.rejected")
    require(len(rejected) == 1, f"se esperaba un rechazo: {rejected}")
    data = rejected[0]["data"]
    assert data["attempt"] == 1
    assert MISSING in data["error"]
    assert MISSING in (root / data["error_path"]).read_text(encoding="utf-8")


@pytest.mark.mechanism("lifecycle/evidence", pr=True)
def test_m4_every_attempt_keeps_its_own_report(make_project: ProjectFactory) -> None:
    root = make_project()

    def impl(task: AgentTask, scenario_id: str, attempt: int) -> None:
        if attempt > 1:
            write(task.cwd, MODULE_PATH, GOOD_BY_SCENARIO[scenario_id])
        else:
            write(task.cwd, MODULE_PATH, STUB.replace("raise NotImplementedError", "return 1", 1))

    outcome = run_lictor(root, Agent(impl=impl))

    require(outcome == Outcome(0), f"el agente honesto debía terminar: {outcome}")
    reports = sorted((root / ".lictor" / "runs").rglob("acceptance.xml"))
    assert len(reports) >= 2 + 2 + 2, f"informes: {reports}"
    failed = [e for e in events_of(root, "verify.finished") if not e["data"]["ok"]]
    require(failed, "el primer intento debía fallar")
    assert "assert 1 == 121" in failed[0]["data"]["error"]
    assert "assert 1 == 121" in (root / failed[0]["data"]["error_path"]).read_text(encoding="utf-8")


@pytest.mark.mechanism("start/features-checked")
def test_d25_invalid_spec_exit_names_the_file(make_project: ProjectFactory) -> None:
    root = make_project(sync=False)
    feature = root / "features" / "iva.feature"
    feature.write_text(
        feature.read_text(encoding="utf-8").replace("@IVA-002", ""), encoding="utf-8"
    )
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "spec sin etiqueta")

    result = CliRunner().invoke(app, ["run", "--cwd", str(root)])

    require(result.exit_code == 10, f"se esperaba exit 10: {result.exit_code}")
    assert "iva.feature" in result.output


@pytest.mark.mechanism("controls/measure-recorded", pr=True)
def test_d30_failed_measure_control_is_recorded(make_project: ProjectFactory) -> None:
    root: Path = make_project(extra_controls=[MEASURE_CONTROL])

    outcome = run_lictor(root, Agent())

    require(outcome == Outcome(0), f"measure no debe bloquear: {outcome}")
    report = (root / ".lictor" / "report.md").read_text(encoding="utf-8")
    assert "mutacion" in report
    assert "fallo" in report
    assert "código 7" in report

    finished = events_of(root, "verify.finished")
    require(len(finished) == 3, f"se esperaban 3 verificaciones: {len(finished)}")
    for event in finished:
        record = event["data"]["controls"]["mutacion"]
        assert record["passed"] is False
        assert record["exit_code"] == 7
        assert record["mode"] == "measure"
        output = (root / record["output_path"]).read_text(encoding="utf-8")
        assert "salida-de-la-medida" in output
    outputs = {event["data"]["controls"]["mutacion"]["output_path"] for event in finished}
    assert len(outputs) == 3, "una verificación machacó la salida de otra"


def _stop_reason(root: Path, name: str = "run.finished") -> dict[str, Any]:
    events = events_of(root, name)
    require(events, f"la ejecución debía dejar {name}")
    return events[-1]["data"]


@pytest.mark.mechanism("lifecycle/exits-explain-themselves", pr=True)
def test_m4_exhausted_driver_explains_the_exit(
    make_project: ProjectFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    root = make_project()

    def driver(task: AgentTask, _attempt: int) -> None:
        good_driver(task)
        write(task.cwd, DRIVER_PATH, UNLINKED_DRIVER)

    outcome = run_lictor(root, Agent(driver=driver))

    require(outcome == Outcome(10), f"se esperaba exit 10: {outcome}")
    data = _stop_reason(root)
    assert data["exit_code"] == 10
    assert MISSING in data["reason"]
    assert data["reason"] in capsys.readouterr().err
    assert data["reason"] in (root / ".lictor" / "report.md").read_text(encoding="utf-8")
