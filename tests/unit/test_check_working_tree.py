"""Unit tests for what `lictor check` verifies: HEAD, or the working tree as a commit."""

import contextlib
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from lictor.adapters.runner.fake import FakeRunner
from lictor.adapters.spec.gherkin_source import GherkinSource
from lictor.adapters.vcs.git_cli import GitCli
from lictor.application.api_baseline import ApiBaseline
from lictor.application.ports import AuditSink, Clock, EventLog
from lictor.application.usecases.check_project import (
    CheckAcceptanceSpec,
    CheckProject,
    CheckProjectRequest,
    CheckProjectResult,
)
from lictor.application.usecases.check_working_tree import (
    CheckWorkingTree,
    CheckWorkingTreeRequest,
    CheckWorkingTreeResult,
    _executed,
)
from lictor.application.verification_env import VerificationEnvironment, VerificationEnvSpec
from lictor.domain.api import ApiBase
from lictor.domain.controls import CommandControl
from lictor.domain.errors import EnvironmentUnavailableError, PreconditionError
from lictor.domain.model import CommandOutput
from lictor.domain.person_tests import (
    DUE_VARIABLE,
    SHALLOW_DUE,
    UNLOADED_DUE,
    PersonTests,
    waiting_lines,
)
from lictor.domain.reports import ApiReport
from lictor.domain.results import Executed, Judged
from lictor.domain.rules import NO_DRIVER_YET, SHALLOW_HISTORY
from tests import results
from tests.readers import ReportingRunner, all_readers

GIT = shutil.which("git") or "git"
LINT = CommandControl("lint", "L1", "lint src", report="exit-code")
UNIT = CommandControl("unit", "L2", "unit", when_exists="tests/unit", report="exit-code")


def _git(root: Path, *args: str) -> str:
    done = subprocess.run([GIT, *args], cwd=root, check=True, capture_output=True, text=True)
    return done.stdout.strip()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "proyecto"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.name", "Ana")
    _git(root, "config", "user.email", "ana@example.com")
    (root / ".gitignore").write_text(".lictor/\n", encoding="utf-8")
    (root / "src").mkdir()
    (root / "src" / "a.py").write_text("a = 1\n", encoding="utf-8")
    (root / "tests" / "unit").mkdir(parents=True)
    (root / "tests" / "unit" / "test_a.py").write_text("x = 1\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "inicial")
    return root


class _SeeingRunner(FakeRunner):
    """Records what the clone held when each command ran."""

    def __init__(self) -> None:
        super().__init__()
        self.seen: list[dict[str, str]] = []

    def run(
        self,
        cmd: list[str] | tuple[str, ...],
        cwd: Path,
        timeout_s: int | None = None,
        env: dict[str, str] | None = None,
    ) -> CommandOutput:
        files = sorted(p for p in cwd.rglob("*") if p.is_file() and ".git" not in p.parts)
        self.seen.append({p.relative_to(cwd).as_posix(): p.read_text() for p in files})
        return super().run(cmd, cwd, timeout_s, env)


def _use_case(project: Path, runner: FakeRunner) -> CheckWorkingTree:
    clock = MagicMock(spec=Clock)
    clock.now_iso.return_value = "2026-11-04T10:00:00Z"
    audit = AuditSink(MagicMock(spec=EventLog), clock)
    vcs = GitCli(project)
    environment = VerificationEnvironment(vcs, runner, audit, project, VerificationEnvSpec())
    readers = all_readers()
    return CheckWorkingTree(vcs, environment, readers, project)


def _request(**changes: object) -> CheckWorkingTreeRequest:
    base = CheckWorkingTreeRequest(run_id="check-1", controls=[LINT, UNIT])
    return CheckWorkingTreeRequest(**{**base.__dict__, **changes})


def test_a_clean_tree_verifies_head_in_a_clone(project: Path) -> None:
    runner = _SeeingRunner()
    stale = project / ".lictor" / "check" / "viejo.log"
    stale.parent.mkdir(parents=True)
    stale.write_text("de otro check", encoding="utf-8")

    result = _use_case(project, runner).execute(_request())

    head = _git(project, "rev-parse", "HEAD")
    assert result.subject == f"HEAD {head[:12]}"
    assert result.check.ok is True
    assert all(call["cwd"] != project for call in runner.calls)
    assert runner.seen[0]["src/a.py"] == "a = 1\n"
    assert not stale.exists()
    assert (project / ".lictor" / "check" / "lint.log").is_file()


def test_a_repository_without_commits_has_nothing_to_verify(tmp_path: Path) -> None:
    empty = tmp_path / "vacio"
    empty.mkdir()
    _git(empty, "init", "-q")
    (empty / "a.py").write_text("a = 1\n", encoding="utf-8")
    runner = FakeRunner()

    with pytest.raises(PreconditionError, match="no tiene commits: haz el primero"):
        _use_case(empty, runner).execute(_request())

    assert runner.calls == []


def test_a_clean_tree_needs_no_identity(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_COMMITTER_NAME", "")

    result = _use_case(project, FakeRunner()).execute(_request())

    assert result.check.ok is True


def test_what_isnt_committed_is_verified_as_a_commit_outside_the_branch(project: Path) -> None:
    head = _git(project, "rev-parse", "HEAD")
    (project / "src" / "a.py").write_text("a = 2\n", encoding="utf-8")
    (project / "src" / "b.py").write_text("b = 1\n", encoding="utf-8")
    (project / "ignorado.log").write_text("x", encoding="utf-8")
    (project / ".gitignore").write_text(".lictor/\n*.log\n", encoding="utf-8")
    shutil.rmtree(project / "tests")
    runner = _SeeingRunner()

    result = _use_case(project, runner).execute(_request())

    assert result.subject == f"árbol de trabajo (4 ficheros sin confirmar) sobre HEAD {head[:12]}"
    seen = runner.seen[0]
    assert (seen["src/a.py"], seen["src/b.py"]) == ("a = 2\n", "b = 1\n")
    assert "ignorado.log" not in seen
    # The unit tests were removed, so their control can't pass by being skipped.
    assert results.seen(result.check, "unit").ok is False
    assert _git(project, "rev-parse", "HEAD") == head
    assert _git(project, "status", "--short") != ""


def test_a_candidate_needs_an_identity(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (project / "src" / "a.py").write_text("a = 2\n", encoding="utf-8")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "")
    runner = FakeRunner()

    with pytest.raises(EnvironmentUnavailableError, match="identidad"):
        _use_case(project, runner).execute(_request())
    assert runner.calls == []


def test_a_given_commit_is_verified_as_it_is(project: Path) -> None:
    first = _git(project, "rev-parse", "HEAD")
    (project / "src" / "a.py").write_text("a = 3\n", encoding="utf-8")
    _git(project, "commit", "-qam", "dos")
    runner = _SeeingRunner()

    result = _use_case(project, runner).execute(_request(rev=first))

    assert result.subject == f"commit {first[:12]}"
    assert runner.seen[0]["src/a.py"] == "a = 1\n"


def test_an_environment_that_changes_under_the_commands_is_reported(project: Path) -> None:
    use_case = _use_case(project, FakeRunner())
    changed = MagicMock(spec=VerificationEnvironment)
    changed.ensure.side_effect = [None, "cambió el entorno"]
    changed.run.return_value = CommandOutput(0, "", "")

    @contextlib.contextmanager
    def throwaway(rev: str, log_dir: Path) -> Iterator[MagicMock]:
        assert rev == _git(project, "rev-parse", "HEAD")
        assert log_dir == project / ".lictor" / "check"
        yield changed

    use_case.environment = MagicMock(spec=VerificationEnvironment)
    use_case.environment.throwaway.side_effect = throwaway

    result = use_case.execute(_request(controls=[LINT]))

    assert result.tampered == "cambió el entorno"
    assert changed.ensure.call_count == 2


def _with_api(
    project: Path, runner: FakeRunner, ref: str | None
) -> tuple[CheckWorkingTree, MagicMock]:
    api = MagicMock(spec=ApiBaseline)
    api.ref = ref
    api.base.side_effect = lambda sha, *_: ApiBase(sha, ApiReport(()))
    use_case = _use_case(project, runner)
    use_case.api = api
    return use_case, api


def test_check_compares_the_api_where_head_left_api_base(project: Path) -> None:
    """H4 of 0.20.0: without `--base`, `check` compares as a run does."""
    fork = _git(project, "rev-parse", "HEAD")
    _git(project, "checkout", "-qb", "trabajo")
    (project / "src" / "b.py").write_text("b = 1\n", encoding="utf-8")
    _git(project, "add", "-A")
    _git(project, "commit", "-qm", "trabajo")
    use_case, api = _with_api(project, FakeRunner(), "main")

    use_case.execute(_request())

    assert api.base.call_args.args[0] == fork


def test_base_replaces_api_base(project: Path) -> None:
    head = _git(project, "rev-parse", "HEAD")
    use_case, api = _with_api(project, FakeRunner(), "no-existe")

    use_case.execute(_request(api_base="main"))

    assert api.base.call_args.args[0] == head


def test_a_base_that_names_nothing_stops_before_building_anything(project: Path) -> None:
    runner = FakeRunner()
    use_case, _ = _with_api(project, runner, "origin/main")

    with pytest.raises(PreconditionError, match="«origin/main», no es ningún commit"):
        use_case.execute(_request())

    assert runner.calls == []


def test_a_base_without_an_api_control_still_resolves_and_says_the_api_isnt_compared(
    project: Path,
) -> None:
    """M4 of 0.20.0: `--base` decides «Cambios que ningún control ejecutó» too."""
    unexecuted = MagicMock()
    unexecuted.execute.return_value = "sin survey"
    use_case = _use_case(project, FakeRunner())
    use_case.unexecuted = unexecuted

    result = use_case.execute(_request(api_base="main"))

    assert unexecuted.execute.call_args.args[1][0] == _git(project, "rev-parse", "HEAD")
    # Only what this check ran vouches for a file: its controls, no acceptance here.
    assert unexecuted.execute.call_args.args[4] == ("lint", "unit")
    assert result.unexecuted == "sin survey"
    assert result.api_uncompared
    with pytest.raises(PreconditionError, match="«nada», no es ningún commit"):
        use_case.execute(_request(api_base="nada"))


def test_without_a_base_nothing_says_the_api_wasnt_compared(project: Path) -> None:
    assert not _use_case(project, FakeRunner()).execute(_request()).api_uncompared


def test_check_closes_the_work_it_verifies(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[CheckProjectRequest] = []
    execute = CheckProject.execute

    def spy(self: CheckProject, request: CheckProjectRequest) -> CheckProjectResult:
        seen.append(request)
        return execute(self, request)

    monkeypatch.setattr(CheckProject, "execute", spy)

    _use_case(project, FakeRunner()).execute(_request())

    assert [request.closed_work for request in seen] == [True]


# ADR-0026: what is due in `lictor check` is what git says is green, for the verified tree.
_FEATURE = """# language: es
Característica: Préstamos
  @A-1
  Escenario: Uno
    Dado algo
    Entonces otra cosa

  @B-1
  Escenario: Dos
    Dado algo más
    Entonces nada
"""
_WAITS_FOR_B = (
    '<testsuite><testcase classname="m" name="test_ok"/>'
    '<testcase classname="m" name="test_b"><skipped type="pytest.skip" '
    'message="lictor: espera a B-1: falta el comando"/></testcase></testsuite>'
)
PERSON = CommandControl("person", "L2", "person {out}", report="junit", max_skipped=0)


def _green(project: Path, *scenarios: str) -> str:
    """Commit what there is as the green of those scenarios, as a run would."""
    _git(project, "add", "-A")
    trailers = [arg for sid in scenarios for arg in ("--trailer", f"Scenario: {sid}")]
    _git(project, "commit", "-q", "--allow-empty", "-m", "verde", *trailers)
    return _git(project, "rev-parse", "HEAD")


def _specified(project: Path) -> None:
    (project / "features").mkdir()
    (project / "features" / "prestamos.feature").write_text(_FEATURE, encoding="utf-8")


def _waiting_check(project: Path, **changes: object) -> tuple[CheckWorkingTree, ReportingRunner]:
    runner = ReportingRunner()
    runner.set_report("person", CommandOutput(0, "", ""), _WAITS_FOR_B)
    use_case = _use_case(project, runner)
    use_case.spec_source = GherkinSource()
    for name, value in changes.items():
        setattr(use_case, name, value)
    return use_case, runner


def _person_tests(result: CheckWorkingTreeResult) -> PersonTests:
    outcome = result.check.controls[0].outcome
    assert isinstance(outcome, Executed)
    assert isinstance(outcome.judgement, Judged)
    assert outcome.judgement.people is not None
    return outcome.judgement.people


def test_with_work_open_a_case_that_waits_is_told_and_fails_nothing(project: Path) -> None:
    _specified(project)
    _green(project, "A-1")
    use_case, runner = _waiting_check(project)

    result = use_case.execute(_request(controls=[PERSON]))

    assert result.check.ok is True
    env = runner.calls[0]["env"]
    assert isinstance(env, dict)
    assert env[DUE_VARIABLE] == "A-1"
    assert waiting_lines(_person_tests(result)) == ["1 esperan a B-1; B-1 no está en verde"]
    assert result.due_note is None


def test_with_work_closed_no_case_can_wait(project: Path) -> None:
    _specified(project)
    _green(project, "A-1", "B-1")
    use_case, runner = _waiting_check(project)

    result = use_case.execute(_request(controls=[PERSON]))

    env = runner.calls[0]["env"]
    assert isinstance(env, dict)
    assert env[DUE_VARIABLE] == "A-1 B-1"
    assert result.check.ok is False
    assert "m::test_b saltó cuando ya le tocaba" in (result.check.condensed_error or "")


def test_a_reopened_scenario_is_not_due(project: Path) -> None:
    _specified(project)
    _green(project, "A-1", "B-1")
    feature = project / "features" / "prestamos.feature"
    feature.write_text(_FEATURE.replace("Entonces nada", "Entonces algo"), encoding="utf-8")
    _git(project, "commit", "-qam", "reabre B-1")
    use_case, runner = _waiting_check(project)

    result = use_case.execute(_request(controls=[PERSON]))

    env = runner.calls[0]["env"]
    assert isinstance(env, dict)
    assert env[DUE_VARIABLE] == "A-1"
    assert result.check.ok is True


def test_a_shallow_clone_sets_no_variable_and_says_why(project: Path) -> None:
    _specified(project)
    _green(project, "A-1")
    use_case, runner = _waiting_check(project)
    shallow = MagicMock(wraps=use_case.vcs)
    shallow.is_shallow.return_value = True
    use_case.vcs = shallow

    result = use_case.execute(_request(controls=[PERSON]))

    assert DUE_VARIABLE not in (runner.calls[0]["env"] or {})
    assert result.due_note == SHALLOW_DUE
    assert result.check.ok is False  # every test has to run: closed, not open


def test_a_given_commit_is_due_with_its_own_greens(project: Path) -> None:
    _specified(project)
    first = _green(project, "A-1")
    _green(project, "B-1")
    use_case, runner = _waiting_check(project)

    result = use_case.execute(_request(controls=[PERSON], rev=first))

    env = runner.calls[0]["env"]
    assert isinstance(env, dict)
    assert env[DUE_VARIABLE] == "A-1"
    assert result.check.ok is True


def test_scenarios_that_dont_load_leave_the_variable_unset(project: Path) -> None:
    (project / "features").mkdir()
    (project / "features" / "roto.feature").write_text("esto no es gherkin\n", encoding="utf-8")
    _green(project)
    use_case, runner = _waiting_check(project)

    result = use_case.execute(_request(controls=[PERSON]))

    assert DUE_VARIABLE not in (runner.calls[0]["env"] or {})
    assert result.due_note == UNLOADED_DUE
    # As in a shallow clone (M3 of the review of 0.34.0 B): a skip with the mark fails.
    assert result.check.ok is False
    assert "sin LICTOR_DUE todo test tiene que correr" in (result.check.condensed_error or "")


def test_without_a_spec_source_nothing_is_due(project: Path) -> None:
    runner = ReportingRunner()
    runner.set_report("person", CommandOutput(0, "", ""), _WAITS_FOR_B)

    result = _use_case(project, runner).execute(_request(controls=[PERSON]))

    assert DUE_VARIABLE not in (runner.calls[0]["env"] or {})
    assert result.due_note is None


def test_a_project_without_scenarios_has_nothing_due_and_says_nothing(project: Path) -> None:
    use_case, runner = _waiting_check(project)

    result = use_case.execute(_request(controls=[PERSON]))

    assert runner.calls[0]["env"] == {DUE_VARIABLE: ""}
    assert result.due_note is None
    assert "que no es un escenario de features/" in (result.check.condensed_error or "")


def _executed_by_check(project: Path, runner: FakeRunner, **changes: object) -> object:
    """What `check --base` passes as run to «Cambios que ningún control ejecutó»."""
    unexecuted = MagicMock()
    unexecuted.execute.return_value = "sin survey"
    use_case = _use_case(project, runner)
    use_case.unexecuted = unexecuted
    use_case.execute(_request(api_base="main", **changes))
    return unexecuted.execute.call_args.args[4]


def test_only_the_controls_check_chose_vouch_for_a_file(project: Path) -> None:
    assert _executed_by_check(project, FakeRunner(), control_ids=["lint"]) == ("lint",)


def test_a_control_that_couldnt_run_vouches_for_nothing(project: Path) -> None:
    """`unit` is `NotExecuted`: the tree removed the path it needs."""
    shutil.rmtree(project / "tests")

    assert _executed_by_check(project, FakeRunner()) == ("lint",)


def test_what_a_failure_left_unrun_vouches_for_nothing(project: Path) -> None:
    runner = FakeRunner()
    runner.set_response("lint", CommandOutput(returncode=1, stdout="", stderr="", duration_ms=0))

    assert _executed_by_check(project, runner) == ("lint",)


def test_the_acceptance_vouches_when_check_ran_it() -> None:
    assert _executed(CheckProjectResult(ok=True, acceptance=MagicMock())) == ("acceptance",)
    assert _executed(CheckProjectResult(ok=True)) == ()


# S20: the acceptance waits while nothing has a driver, no file under `paths.driver` and no green
# in git. The repro cases of `test_v0_25_0_check_without_driver.py` other than its PR cell and the
# profile's `conftest.py` came down here.
ACCEPTANCE = CheckAcceptanceSpec(run="acc {out}")
DRIVER_DIR = "tests/acceptance"


def _acceptance_check(project: Path, **changes: object) -> tuple[CheckWorkingTreeResult, bool]:
    """Check with the acceptance chosen: the result, and whether the acceptance ran."""
    runner = FakeRunner()
    request = _request(
        controls=[LINT],
        acceptance=ACCEPTANCE,
        driver_paths=(DRIVER_DIR,),
        **changes,
    )
    result = _use_case(project, runner).execute(request)
    return result, any(call["cmd"][0] == "acc" for call in runner.calls)


def test_s20_before_a_first_run_the_acceptance_has_no_driver_yet(project: Path) -> None:
    _specified(project)
    _green(project)

    result, ran = _acceptance_check(project)

    assert (result.acceptance_pending, result.acceptance_note, ran) == (NO_DRIVER_YET, None, False)


def test_s20_once_a_scenario_was_green_a_driver_removed_runs_the_acceptance(project: Path) -> None:
    _specified(project)
    _green(project, "A-1")

    result, ran = _acceptance_check(project)

    assert (result.acceptance_pending, ran) == (None, True)


def test_s20_a_file_under_the_driver_runs_it_unless_the_profile_exempts_it(project: Path) -> None:
    """Fable's M9 of S20: a `conftest.py` the profile lets live there is no driver."""
    _specified(project)
    (project / DRIVER_DIR).mkdir(parents=True)
    (project / DRIVER_DIR / "conftest.py").write_text("\n", encoding="utf-8")
    _green(project)

    exempt, exempt_ran = _acceptance_check(project, driver_exempt_paths=("conftest.py",))
    counted, counted_ran = _acceptance_check(project)

    assert (exempt.acceptance_pending, exempt_ran) == (NO_DRIVER_YET, False)
    assert (counted.acceptance_pending, counted_ran) == (None, True)


def test_s20_without_scenarios_the_acceptance_is_the_projects_own_and_runs(project: Path) -> None:
    result, ran = _acceptance_check(project)

    assert (result.acceptance_pending, ran) == (None, True)


def test_s20_a_check_that_doesnt_choose_the_acceptance_says_nothing_of_it(project: Path) -> None:
    _specified(project)
    _green(project)

    result, ran = _acceptance_check(project, levels=["L1"])

    assert (result.acceptance_pending, result.acceptance_note, ran) == (None, None, False)


def test_s20_a_shallow_clone_runs_the_acceptance_and_says_why(
    project: Path, tmp_path: Path
) -> None:
    _specified(project)
    _green(project)
    _git(project, "commit", "-q", "--allow-empty", "-m", "otro")
    shallow = tmp_path / "superficial"
    _git(tmp_path, "clone", "-q", "--depth", "1", project.resolve().as_uri(), str(shallow))

    result, ran = _acceptance_check(shallow)

    assert (result.acceptance_pending, result.acceptance_note, ran) == (None, SHALLOW_HISTORY, True)


class _LeavingRunner(_SeeingRunner):
    """Each command leaves a cache in the clone, as a tool would."""

    def run(
        self,
        cmd: list[str] | tuple[str, ...],
        cwd: Path,
        timeout_s: int | None = None,
        env: dict[str, str] | None = None,
    ) -> CommandOutput:
        output = super().run(cmd, cwd, timeout_s, env)
        (cwd / ".cache").write_text("x", encoding="utf-8")
        return output


def test_each_command_of_check_starts_from_the_commit(project: Path) -> None:
    """H3 of P7: what `lint` left, `unit` doesn't see (0.38.2)."""
    runner = _LeavingRunner()

    result = _use_case(project, runner).execute(_request())

    assert [".cache" in seen for seen in runner.seen] == [False, False]
    lint = result.check.controls[0].outcome
    assert isinstance(lint, Executed)
    assert lint.ran.left.left_behind == (".cache",)
