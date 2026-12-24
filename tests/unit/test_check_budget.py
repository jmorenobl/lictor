"""The suite's budget in `lictor check` and in a run's verification (0.38.0).

A run never fails by time; `check` with the work closed runs again what went above its budget and
fails it only when both runs were above. With work open it only says it would fail.
"""

from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from lictor.adapters.runner.fake import FakeRunner
from lictor.application.control_reports import ControlEvidence, Judging, Readings, run_control
from lictor.application.usecases.check_project import (
    CheckAcceptanceSpec,
    CheckProject,
    CheckProjectRequest,
    CheckProjectResult,
)
from lictor.domain.controls import CommandControl, RunStep, verification_steps
from lictor.domain.durations import OverBudget
from lictor.domain.model import CommandOutput
from lictor.domain.person_tests import WaitRules
from lictor.domain.results import Executed, Judged
from lictor.domain.verdicts import Failed, Passed, budget_reason
from tests.clones import NO_EXPORT, a_clone
from tests.readers import all_readers

_S = 1000
_JUNIT = (
    '<testsuites><testsuite name="s"><testcase name="test_1" time="1.5"/></testsuite></testsuites>'
)
_OPEN = WaitRules.of(["A"], ["A", "B"])
_CLOSED = WaitRules.of(["A", "B"], ["A", "B"])


class _TimedRunner(FakeRunner):
    """Answers each call with the next duration, and leaves a JUnit report at `{out}`."""

    def __init__(self, *durations_s: int, returncode: int = 0) -> None:
        super().__init__()
        self._durations = list(durations_s)
        self._returncode = returncode

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None = None,
        env: Mapping[str, str] | None = None,
        stdin: str | None = None,
    ) -> CommandOutput:
        super().run(cmd, cwd, timeout_s, env, stdin)
        if cmd and cmd[-1].endswith(".xml"):
            Path(cmd[-1]).write_text(_JUNIT, encoding="utf-8")
        took = self._durations.pop(0) * _S
        return CommandOutput(returncode=self._returncode, stdout="", stderr="", duration_ms=took)


def _lint(budget_s: int | None = 30) -> CommandControl:
    return CommandControl(id="lint", level="L1", run="lint", report="exit-code", budget_s=budget_s)


def _check(tmp_path: Path, runner: FakeRunner, **changes: Any) -> CheckProjectResult:
    """`check` with the work closed and `lint`, but what `changes` says."""
    req = CheckProjectRequest(
        project_root=tmp_path,
        controls=[_lint()],
        installed_plugins=(),
        closed_work=True,
        clone=a_clone(tmp_path),
    )
    return CheckProject(runner=runner, readers=all_readers(), vcs=NO_EXPORT).execute(
        replace(req, **changes)
    )


def test_a_control_above_its_budget_twice_with_the_work_closed_fails_with_both_times(
    tmp_path: Path,
) -> None:
    runner = _TimedRunner(41, 39)

    result = _check(tmp_path, runner)

    assert len(runner.calls) == 2
    assert result.ok is False
    assert result.failed_at == "lint"
    assert result.blocked[0].reason == budget_reason(41 * _S, 39 * _S, 30)
    assert result.over_budget == (OverBudget("lint", 30, 41 * _S, 39 * _S, failed=True),)
    second = tmp_path / ".lictor" / "check" / "lint.second.log"
    assert second.read_text(encoding="utf-8").startswith("Comando: lint")


def test_above_it_once_is_noise_and_passes(tmp_path: Path) -> None:
    runner = _TimedRunner(41, 28)

    result = _check(tmp_path, runner, waits=_CLOSED)

    assert result.ok is True
    assert result.over_budget == (OverBudget("lint", 30, 41 * _S, 28 * _S),)


def test_with_work_open_it_runs_once_and_says_it_would_fail(tmp_path: Path) -> None:
    runner = _TimedRunner(41)

    result = _check(tmp_path, runner, waits=_OPEN)

    assert len(runner.calls) == 1
    assert result.ok is True
    [over] = result.over_budget
    assert over == OverBudget("lint", 30, 41 * _S)
    assert over.line() is not None
    assert "con el trabajo cerrado fallaría" in (over.line() or "")


def test_without_the_closed_work_nothing_is_run_again_or_told(tmp_path: Path) -> None:
    """HEAD before a run and the driver's commit share `CheckProject` with the work open."""
    runner = _TimedRunner(41)

    result = _check(tmp_path, runner, closed_work=False)

    assert len(runner.calls) == 1
    assert result.ok is True
    assert result.over_budget == ()


def test_within_its_budget_it_runs_once(tmp_path: Path) -> None:
    runner = _TimedRunner(29)

    result = _check(tmp_path, runner)

    assert len(runner.calls) == 1
    assert result.over_budget == ()


def test_without_a_budget_nothing_changes(tmp_path: Path) -> None:
    runner = _TimedRunner(999)

    result = _check(tmp_path, runner, controls=[_lint(None)])

    assert len(runner.calls) == 1
    assert result.ok is True
    assert result.over_budget == ()


def test_a_control_that_fails_says_its_own_reason_and_isnt_run_again(tmp_path: Path) -> None:
    runner = _TimedRunner(41, returncode=1)

    result = _check(tmp_path, runner)

    assert len(runner.calls) == 1
    assert result.ok is False
    assert "presupuesto" not in result.blocked[0].reason
    assert result.over_budget == ()


def test_a_control_that_fails_with_work_open_isnt_told_above_its_budget(tmp_path: Path) -> None:
    result = _check(tmp_path, _TimedRunner(41, returncode=1), waits=_OPEN)

    assert result.ok is False
    assert result.over_budget == ()


def test_the_second_run_leaves_its_report_apart_and_is_never_read(tmp_path: Path) -> None:
    control = CommandControl(id="unit", level="L2", run="unit {out}", report="junit", budget_s=30)
    runner = _TimedRunner(41, 39)

    result = _check(tmp_path, runner, controls=[control])

    first, second = (str(call["cmd"]) for call in runner.calls)
    assert "unit.xml" in first
    assert "unit.second.xml" in second
    assert result.failed_at == "unit"


def test_the_acceptance_above_its_budget_twice_fails_check(tmp_path: Path) -> None:
    runner = _TimedRunner(61, 62)
    acceptance = CheckAcceptanceSpec(run="acc {out}", budget_s=60)

    result = _check(tmp_path, runner, controls=[], acceptance=acceptance)

    assert len(runner.calls) == 2
    assert result.ok is False
    assert result.failed_at == "acceptance"
    assert result.blocked[0].reason == budget_reason(61 * _S, 62 * _S, 60)
    assert (tmp_path / ".lictor" / "check" / "acceptance.second.log").is_file()
    assert "acceptance.second.xml" in str(runner.calls[1]["cmd"])


def test_the_acceptance_above_once_passes_and_with_work_open_runs_once(tmp_path: Path) -> None:
    acceptance = CheckAcceptanceSpec(run="acc {out}", budget_s=60)

    once = _check(tmp_path, _TimedRunner(61, 59), controls=[], acceptance=acceptance)
    runner = _TimedRunner(61)
    opened = _check(tmp_path, runner, controls=[], acceptance=acceptance, waits=_OPEN)

    assert once.ok is True
    assert once.over_budget == (OverBudget("acceptance", 60, 61 * _S, 59 * _S),)
    assert opened.ok is True
    assert len(runner.calls) == 1
    assert opened.over_budget == (OverBudget("acceptance", 60, 61 * _S),)


def test_in_a_run_a_control_above_its_budget_passes_and_runs_once(tmp_path: Path) -> None:
    """An attempt's verification judges with the work open: time never decides there."""
    control = _lint()
    [step] = verification_steps([control], [control], ())
    assert isinstance(step, RunStep)
    runner = _TimedRunner(999)

    def execute(command: Sequence[str], timeout_s: int) -> tuple[CommandOutput, tuple[str, ...]]:
        return runner.run(command, tmp_path, timeout_s), ()

    def evidence(cid: str) -> ControlEvidence:
        return ControlEvidence(tmp_path / f"{cid}.xml", tmp_path / f"{cid}.log", tmp_path)

    done = run_control(step, Judging(all_readers()), evidence, execute, Readings())

    assert len(runner.calls) == 1
    assert done.over_budget is None
    outcome = done.entry.outcome
    assert isinstance(outcome, Executed)
    assert isinstance(outcome.judgement, Judged)
    assert outcome.judgement.verdict == Passed()


def test_a_second_run_that_changed_the_state_fails_the_control(tmp_path: Path) -> None:
    control = _lint()
    [step] = verification_steps([control], [control], ())
    assert isinstance(step, RunStep)
    runner = _TimedRunner(41, 20)
    changes = iter([(), ("src/x.py",)])

    def execute(command: Sequence[str], timeout_s: int) -> tuple[CommandOutput, tuple[str, ...]]:
        return runner.run(command, tmp_path, timeout_s), next(changes)

    def evidence(cid: str) -> ControlEvidence:
        return ControlEvidence(tmp_path / f"{cid}.xml", tmp_path / f"{cid}.log", tmp_path)

    done = run_control(
        step, Judging(all_readers(), closed_work=True), evidence, execute, Readings()
    )

    outcome = done.entry.outcome
    assert isinstance(outcome, Executed)
    assert isinstance(outcome.judgement, Judged)
    assert isinstance(outcome.judgement.verdict, Failed)
    assert "src/x.py" in outcome.judgement.verdict.reason


class _LeavingTimedRunner(_TimedRunner):
    """Its first run leaves a cache in the clone; each run notes whether it found one."""

    def __init__(self, *durations_s: int) -> None:
        super().__init__(*durations_s)
        self.found: list[bool] = []

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None = None,
        env: Mapping[str, str] | None = None,
        stdin: str | None = None,
    ) -> CommandOutput:
        cache = Path(cwd) / ".cache"
        self.found.append(cache.exists())
        cache.mkdir(exist_ok=True)
        return super().run(cmd, cwd, timeout_s, env, stdin)


def test_the_second_run_by_the_budget_starts_from_the_commit_too(tmp_path: Path) -> None:
    """Both runs compared with the budget start from the same tree (0.38.2): the second doesn't
    get the caches the first left."""
    runner = _LeavingTimedRunner(41, 39)

    result = _check(tmp_path, runner)

    assert runner.found == [False, False]
    lint = result.controls[0].outcome
    assert isinstance(lint, Executed)
    assert lint.ran.left.left_behind == (".cache/",)


def test_the_acceptances_second_run_by_the_budget_starts_from_the_commit_too(
    tmp_path: Path,
) -> None:
    """In `check` too, not only in an attempt (A3 of the P7-C review)."""
    runner = _LeavingTimedRunner(61, 59)
    acceptance = CheckAcceptanceSpec(run="acc {out}", budget_s=60)

    result = _check(tmp_path, runner, controls=[], acceptance=acceptance)

    assert len(runner.calls) == 2
    assert runner.found == [False, False]
    assert result.acceptance is not None
    assert result.acceptance.ran.left.left_behind == (".cache/",)
