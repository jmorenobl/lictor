"""Unit tests for the second run of the blocking controls (ADR-0026, point 3)."""

import shutil
import subprocess
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import pytest

from lictor.adapters.runner.fake import FakeRunner
from lictor.adapters.vcs.git_cli import GitCli
from lictor.application.waited_run import WaitedRun
from lictor.domain.controls import CommandControl
from lictor.domain.model import CommandOutput
from lictor.domain.person_tests import DUE_VARIABLE, HELD_FAILED, WaitingTest, WaitRules
from lictor.domain.services import Service, ServiceUse
from lictor.domain.waited_proof import SUITE_CRASHED, WaitedRequest
from tests.environments import APP, OutsideApp, PlainEnvironment
from tests.readers import all_readers

GIT = shutil.which("git") or "git"
PEOPLE = CommandControl(id="people", level="L2", run="people {out}", report="junit")
RULES = WaitRules.of(["A-001"], ["A-001", "A-002", "A-003"])


class _People(FakeRunner):
    """A person's test of A-002 and one of A-003: each skips with its mark until due, then
    passes or fails as `failing` says."""

    def __init__(self, failing: Sequence[str] = ()) -> None:
        super().__init__()
        self.failing = set(failing)
        self.due: list[str] = []

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None = None,
        env: dict[str, str] | None = None,
    ) -> CommandOutput:
        due = (env or {}).get(DUE_VARIABLE, "")
        self.due.append(due)
        cases = "".join(self._case(sid, due.split()) for sid in ("A-002", "A-003"))
        Path(cmd[-1]).write_text(f"<testsuite>{cases}</testsuite>", encoding="utf-8")
        failed = any(sid in due.split() for sid in self.failing)
        return CommandOutput(returncode=1 if failed else 0, stdout="", stderr="")

    def _case(self, sid: str, due: Sequence[str]) -> str:
        if sid not in due:
            body = f'<skipped type="pytest.skip" message="lictor: espera a {sid}"/>'
        elif sid in self.failing:
            body = '<failure message="no"/>'
        else:
            body = ""
        return f'<testcase classname="tests.people" name="test_{sid[-1]}">{body}</testcase>'


class _Broken(PlainEnvironment):
    def ensure(self, run_id: str) -> str | None:
        return "el entorno cambió"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    for args in (
        ["init", "-q"],
        ["config", "user.name", "T"],
        ["config", "user.email", "t@x"],
        ["config", "commit.gpgsign", "false"],
    ):
        subprocess.run([GIT, *args], cwd=tmp_path, check=True)
    (tmp_path / ".gitignore").write_text(".lictor/\n", encoding="utf-8")
    subprocess.run([GIT, "add", "."], cwd=tmp_path, check=True)
    subprocess.run([GIT, "commit", "-qm", "init"], cwd=tmp_path, check=True)
    return tmp_path


def _request(repo: Path, waits: Sequence[WaitingTest] | None) -> WaitedRequest:
    return WaitedRequest(
        run_id="R",
        rev="HEAD",
        candidates=["A-002", "A-003", "A-009"],
        controls=[PEOPLE],
        rules=RULES,
        evidence_dir=repo / ".lictor" / "step" / "waited",
        waits=waits,
    )


_WAITS = (
    WaitingTest("A-002", "people", "tests.people", "test_2"),
    WaitingTest("A-003", "people", "tests.people", "test_3"),
)


def test_a_pass_with_the_candidates_due_proves_those_a_test_waited_for(repo: Path) -> None:
    runner = _People()

    outcome = WaitedRun(PlainEnvironment(runner), all_readers(), GitCli(repo), repo).prove(
        _request(repo, _WAITS)
    )

    assert outcome.failed_at is None
    assert outcome.proof.candidates == ("A-002", "A-003"), "no test waits for A-009"
    assert outcome.proof.proved == ("A-002", "A-003")
    assert outcome.proof.passes == 1
    assert runner.due == ["A-001 A-002 A-003"]
    assert outcome.proof.evidence == ".lictor/step/waited/1"
    assert (repo / ".lictor" / "step" / "waited" / "1" / "people.xml").is_file()


def test_a_pass_that_holds_one_is_repeated_without_it(repo: Path) -> None:
    runner = _People(failing=["A-002"])

    outcome = WaitedRun(PlainEnvironment(runner), all_readers(), GitCli(repo), repo).prove(
        _request(repo, _WAITS)
    )

    assert outcome.proof.held == {"A-002": HELD_FAILED}
    assert outcome.proof.proved == ("A-003",)
    assert runner.due == ["A-001 A-002 A-003", "A-001 A-003"]
    assert outcome.proof.due_hash == RULES.proving_with(["A-003"]).hash


def test_without_the_tests_that_wait_a_pass_with_the_list_alone_finds_them(repo: Path) -> None:
    runner = _People()

    outcome = WaitedRun(PlainEnvironment(runner), all_readers(), GitCli(repo), repo).prove(
        _request(repo, None)
    )

    assert runner.due == ["A-001", "A-001 A-002 A-003"]
    assert outcome.proof.proved == ("A-002", "A-003")


def test_an_environment_that_changed_rejects_whatever_the_tests_said(repo: Path) -> None:
    runner = _People()

    outcome = WaitedRun(_Broken(runner), all_readers(), GitCli(repo), repo).prove(
        _request(repo, _WAITS)
    )

    assert (outcome.failed_at, outcome.reason) == ("L0-entorno", "el entorno cambió")
    assert outcome.proof.passes == 1


class _Tampering(_People):
    """Changes the run's state while it runs, as project code could."""

    def __init__(self, seal: Path) -> None:
        super().__init__()
        self.seal = seal

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None = None,
        env: dict[str, str] | None = None,
    ) -> CommandOutput:
        self.seal.write_text('{"x": 1}', encoding="utf-8")
        return super().run(cmd, cwd, timeout_s, env)


def test_a_state_a_command_changed_rejects_and_is_restored(repo: Path) -> None:
    seal = repo / ".lictor" / "seal.json"
    seal.parent.mkdir(parents=True)
    seal.write_text("{}", encoding="utf-8")
    runner = _Tampering(seal)

    outcome = WaitedRun(PlainEnvironment(runner), all_readers(), GitCli(repo), repo).prove(
        _request(repo, _WAITS)
    )

    assert outcome.failed_at == "L0-estado"
    assert seal.read_text(encoding="utf-8") == "{}"


class _Crashes(_People):
    """The suite dies before it writes a report, or writes only a module that didn't load."""

    def __init__(self, report: str | None) -> None:
        super().__init__(failing=["A-002"])
        self.report = report

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None = None,
        env: dict[str, str] | None = None,
    ) -> CommandOutput:
        self.due.append((env or {}).get(DUE_VARIABLE, ""))
        if self.report is not None:
            Path(cmd[-1]).write_text(self.report, encoding="utf-8")
        return CommandOutput(returncode=2, stdout="", stderr="INTERNALERROR")


_MODULE_ERROR = (
    '<testsuite><testcase classname="" name="tests.people">'
    '<error message="collection failure"/></testcase></testsuite>'
)


@pytest.mark.parametrize("report", [None, "<testsuite", _MODULE_ERROR])
def test_a_pass_that_finds_who_waits_and_cant_be_judged_proves_nothing(
    repo: Path, report: str | None
) -> None:
    """I1 of the review of 0.34.0 B: a suite that fell told no one waits, and it registered."""
    runner = _Crashes(report)

    outcome = WaitedRun(PlainEnvironment(runner), all_readers(), GitCli(repo), repo).prove(
        _request(repo, None)
    )

    assert outcome.failed_at == SUITE_CRASHED
    assert "people" in outcome.reason
    assert runner.due == ["A-001"], "no second pass over what nothing found"


def test_a_control_skipped_for_its_path_doesnt_stop_finding_who_waits(repo: Path) -> None:
    absent = replace(PEOPLE, id="absent", when_exists="tests/none")
    runner = _People()

    outcome = WaitedRun(PlainEnvironment(runner), all_readers(), GitCli(repo), repo).prove(
        replace(_request(repo, None), controls=[absent, PEOPLE])
    )

    assert outcome.failed_at is None
    assert outcome.proof.proved == ("A-002", "A-003")


class _Leaving(_People):
    """Each command notes whether it found what the one before left in the clone."""

    def __init__(self) -> None:
        super().__init__()
        self.found: list[bool] = []

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None = None,
        env: dict[str, str] | None = None,
    ) -> CommandOutput:
        left = Path(cwd) / ".dejado"
        self.found.append(left.exists())
        left.write_text("x", encoding="utf-8")
        return super().run(cmd, cwd, timeout_s, env)


def test_each_command_of_the_second_run_starts_from_the_commit(repo: Path) -> None:
    runner = _Leaving()
    waits = (*_WAITS, WaitingTest("A-003", "people2", "tests.people", "test_3"))
    request = replace(_request(repo, waits), controls=[PEOPLE, replace(PEOPLE, id="people2")])

    WaitedRun(PlainEnvironment(runner), all_readers(), GitCli(repo), repo).prove(request)

    assert runner.found[:2] == [False, False]


# 0.38.3 (F1c): what the services of every pass did, in every outcome.
_DB = Service("db", "serve", "listo")
_NEEDY = replace(PEOPLE, needs=("db",))


class _Served(PlainEnvironment):
    """An environment with `db`, whose `ready` answers at once, as the runner's tests don't."""

    problem: str | None = None

    def __init__(self, runner: FakeRunner) -> None:
        super().__init__(runner, services=(_DB,))

    def ensure(self, run_id: str) -> str | None:
        return self.problem

    def service_command(self, *args: object, **kwargs: object) -> CommandOutput:
        return CommandOutput(returncode=0, stdout="", stderr="")


@pytest.mark.parametrize(
    ("runner", "waits", "starts"),
    [
        (_People(), _WAITS, 1),
        (_People(), None, 2),
        (_People(failing=["A-002"]), _WAITS, 2),
        (_People(failing=["A-002"]), None, 3),
        (_Crashes(None), None, 1),
    ],
    ids=["una", "buscando", "repetida", "buscando-y-repetida", "suite-caida"],
)
def test_the_uses_of_every_pass_add_up(
    repo: Path, runner: FakeRunner, waits: Sequence[WaitingTest] | None, starts: int
) -> None:
    outcome = WaitedRun(_Served(runner), all_readers(), GitCli(repo), repo).prove(
        replace(_request(repo, waits), controls=[_NEEDY])
    )

    assert outcome.services == (ServiceUse("db", starts=starts),)


@pytest.mark.parametrize("waits", [_WAITS, None], ids=["probando", "buscando"])
def test_a_pass_that_rejects_tells_its_uses_too(
    repo: Path, waits: Sequence[WaitingTest] | None
) -> None:
    environment = _Served(_People())
    environment.problem = "el entorno cambió"

    outcome = WaitedRun(environment, all_readers(), GitCli(repo), repo).prove(
        replace(_request(repo, waits), controls=[_NEEDY])
    )

    assert outcome.failed_at == "L0-entorno"
    assert outcome.services == (ServiceUse("db", starts=1),)


def test_a_state_a_pass_changed_tells_its_uses_too(repo: Path) -> None:
    seal = repo / ".lictor" / "seal.json"
    seal.parent.mkdir(parents=True)
    seal.write_text("{}", encoding="utf-8")

    outcome = WaitedRun(_Served(_Tampering(seal)), all_readers(), GitCli(repo), repo).prove(
        replace(_request(repo, _WAITS), controls=[_NEEDY])
    )

    assert outcome.failed_at == "L0-estado"
    assert outcome.services == (ServiceUse("db", starts=1),)


@pytest.mark.parametrize("waits", [_WAITS, None], ids=["probando", "buscando"])
def test_a_pass_without_its_service_from_outside_proves_nothing_and_says_which(
    repo: Path, waits: Sequence[WaitingTest] | None
) -> None:
    app = OutsideApp(_People())
    app.up = False
    environment = PlainEnvironment(app, services=(APP,))

    outcome = WaitedRun(environment, all_readers(), GitCli(repo), repo).prove(
        replace(_request(repo, waits), controls=[replace(PEOPLE, needs=("app",))])
    )

    assert outcome.failed_at == "external_service"
    assert [down.service for down in outcome.downs] == ["app"]
    assert [use.id for use in outcome.services] == ["app"]
