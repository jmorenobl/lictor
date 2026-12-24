"""The check at the run's end (0.38.0): `VerifyRun` over a clean clone of HEAD."""

from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, cast
from unittest.mock import MagicMock

import pytest

from lictor.adapters.runner.fake import FakeRunner
from lictor.application.head_run import HeadPlace
from lictor.application.ports import Vcs
from lictor.application.service_session import NoOpener
from lictor.application.usecases import verify_run as module
from lictor.application.usecases.verify_run import VerifyRun, VerifyRunRequest
from lictor.application.verification_env import VerificationEnvironment
from lictor.domain.controls import CommandControl, Control, ReaderControl
from lictor.domain.errors import EnvironmentUnavailableError
from lictor.domain.model import CommandOutput
from lictor.domain.person_tests import WaitRules
from lictor.domain.results import Executed
from lictor.domain.run_stage import ENVIRONMENT_REASON, TAMPERED_REASON
from lictor.domain.services import Service
from tests.environments import APP, OutsideApp, PlainEnvironment
from tests.readers import all_readers

WAITS = WaitRules.of(("A-1", "A-2"), ["A-1", "A-2", "A-3"], [])
UNIT = CommandControl("unit", "L2", "unit-runner {out}", "junit", stage="run")
LINT = CommandControl("lint", "L1", "lint-runner", "exit-code", stage="run")
TYPES = CommandControl("types", "L1", "types-runner", "exit-code", stage="run", mode="measure")
ATTEMPT_UNIT = CommandControl("unit", "L2", "unit-runner {out}", "junit")
COVERAGE = ReaderControl("cov", "L2", reads="unit", adds="--cov {out}", stage="run")
SUITE = CommandControl("suite", "L5", "suite-runner", "exit-code", stage="check")
PASSING = '<testsuites><testsuite><testcase name="t" classname="c"/></testsuite></testsuites>'
WAITING = (
    '<testsuites><testsuite><testcase name="t" classname="c">'
    '<skipped type="pytest.skip" message="lictor: espera a A-3"/></testcase>'
    "</testsuite></testsuites>"
)


class _Environment(NoOpener):
    """A verification environment whose commands a script answers, and that opens no service."""

    def __init__(self, codes: Mapping[str, int], junit: str = PASSING) -> None:
        self.codes, self.junit = codes, junit
        self.ran: list[list[str]] = []
        self.envs: list[Mapping[str, str] | None] = []
        self.ensured: list[object] = [None, None]
        self.installed_plugins: tuple[str, ...] = ()

    def ensure(self, run_id: str) -> str | None:
        found = self.ensured.pop(0) if self.ensured else None
        if isinstance(found, Exception):
            raise found
        return cast(str | None, found)

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None,
        extra_env: Mapping[str, str] | None = None,
    ) -> CommandOutput:
        self.ran.append(list(cmd))
        self.envs.append(extra_env)
        for arg in cmd:
            if arg.endswith(".xml"):
                Path(arg).write_text(self.junit, encoding="utf-8")
        tool = cmd[0].removesuffix("-runner")
        return CommandOutput(returncode=self.codes.get(tool, 0), stdout="", stderr="fallo")


_HEAD_SHA = "c0ffee" * 6 + "abcd"


def _verify(
    tmp_path: Path,
    controls: Sequence[Control],
    environment: _Environment,
    restored: Sequence[str] = (),
) -> tuple[module.VerifyRunResult, MagicMock]:
    vcs = MagicMock(spec=Vcs)
    vcs.resolve_commit.return_value = _HEAD_SHA
    vcs.export_tree.side_effect = lambda _rev, dest: dest.mkdir(parents=True)
    vcs.restore.return_value = list(restored)
    env = cast(VerificationEnvironment, environment)
    use_case = VerifyRun(HeadPlace(env, vcs, all_readers(), tmp_path), controls)
    return use_case.execute(VerifyRunRequest("r1", WAITS)), vcs


def test_controls_that_pass_block_nothing_and_leave_their_reports(tmp_path: Path) -> None:
    environment = _Environment({})

    res, vcs = _verify(tmp_path, [UNIT, LINT], environment)

    assert res.unavailable is None
    assert res.verdict.blocked == ()
    assert [e.control.id for e in res.entries] == ["unit", "lint"]
    assert res.step == tmp_path / ".lictor" / "runs" / "r1" / "run-stage"
    assert (res.step / "unit.xml").is_file(), "the name `CheckProject` gives its report"
    vcs.export_tree.assert_called_once()
    # HEAD is resolved once, and its commit exported (A1 of the P7-C review).
    vcs.resolve_commit.assert_called_once_with("HEAD")
    assert vcs.export_tree.call_args.args[0] == _HEAD_SHA


def test_every_control_runs_after_one_fails(tmp_path: Path) -> None:
    environment = _Environment({"unit": 1})

    res, _ = _verify(tmp_path, [UNIT, LINT], environment)

    assert [cmd[0] for cmd in environment.ran] == ["unit-runner", "lint-runner"]
    assert res.verdict.blocked == ("unit",)


def test_a_measuring_control_that_fails_blocks_nothing(tmp_path: Path) -> None:
    res, _ = _verify(tmp_path, [TYPES], _Environment({"types": 1}))

    assert res.verdict.blocked == ()


def test_every_green_is_due_and_the_work_is_still_open(tmp_path: Path) -> None:
    """As a refactor's verification; `closed_work` stays False, so no budget nor `max_skipped`
    of `lictor check` judges it: a run never fails for time."""
    environment = _Environment({})
    seen: list[Any] = []
    real = module.run_on_head

    def spy(place: HeadPlace, env_id: str, request: Any) -> Any:
        return real(place, env_id, lambda tree: seen.append(request(tree)) or seen[-1])

    module.run_on_head = spy
    try:
        _verify(tmp_path, [LINT], environment)
    finally:
        module.run_on_head = real

    [req] = seen
    assert req.closed_work is False
    assert req.keep_going is True
    assert req.acceptance is None
    assert environment.envs == [{"LICTOR_DUE": "A-1 A-2"}]


def test_a_state_changed_while_they_ran_blocks_every_control_that_ran(tmp_path: Path) -> None:
    res, _ = _verify(tmp_path, [UNIT, TYPES], _Environment({}), restored=["refs/heads/x"])

    assert res.verdict.blocked == ("unit", "types")
    assert res.verdict.reasons["types"] == TAMPERED_REASON


def test_an_environment_left_changed_blocks_every_control_that_ran(tmp_path: Path) -> None:
    environment = _Environment({})
    environment.ensured = [None, "cambió"]

    res, _ = _verify(tmp_path, [UNIT, LINT], environment)

    assert res.verdict.blocked == ("unit", "lint")
    assert res.verdict.reasons["lint"] == f"{ENVIRONMENT_REASON}: cambió"


def test_an_environment_changed_before_runs_nothing_and_blames_none(tmp_path: Path) -> None:
    environment = _Environment({})
    environment.ensured = ["cambió antes"]

    res, vcs = _verify(tmp_path, [UNIT], environment)

    assert res.unavailable == "cambió antes"
    assert environment.ran == []
    vcs.export_tree.assert_not_called()


def test_an_environment_that_cant_be_built_raises(tmp_path: Path) -> None:
    environment = _Environment({})
    environment.ensured = [EnvironmentUnavailableError("sin red")]

    with pytest.raises(EnvironmentUnavailableError):
        _verify(tmp_path, [UNIT], environment)


def test_a_run_control_where_a_test_waits_blocks_even_when_it_isnt_due(tmp_path: Path) -> None:
    """A-3 isn't due (in quarantine, say): its test skips and the control passes, but a test
    that waits is part of a green and can't be held by a control of the run's end."""
    res, _ = _verify(tmp_path, [UNIT], _Environment({}, junit=WAITING))

    assert res.verdict.blocked == ("unit",)
    assert "esperan a A-3" in res.verdict.reasons["unit"]


def test_a_run_reader_runs_its_attempt_control_with_its_arguments(tmp_path: Path) -> None:
    environment = _Environment({})

    res, _ = _verify(tmp_path, [ATTEMPT_UNIT, COVERAGE], environment)

    [command] = environment.ran
    assert command[:2] == ["unit-runner", str(res.step / "unit.xml")]
    assert "--cov" in command


def test_a_check_control_never_runs_at_the_runs_end(tmp_path: Path) -> None:
    environment = _Environment({})

    res, _ = _verify(tmp_path, [LINT, SUITE], environment)

    assert [cmd[0] for cmd in environment.ran] == ["lint-runner"]
    assert [e.control.id for e in res.entries] == ["lint"]


def test_a_second_execution_files_its_evidence_apart(tmp_path: Path) -> None:
    first, _ = _verify(tmp_path, [LINT], _Environment({}))
    second, _ = _verify(tmp_path, [LINT], _Environment({}))

    assert first.step != second.step
    assert second.step is not None
    assert second.step.name == "run-stage-r1"


# Services (0.38.1): a control of the run's end starts what it needs, inside HEAD's snapshot.
_DB = Service("db", "serve {port.p}", "listo", ports=("p",))
E2E = CommandControl("e2e", "L2", "e2e-runner", "exit-code", stage="run", needs=("db",))


def _served(tmp_path: Path) -> tuple[VerifyRun, PlainEnvironment, FakeRunner]:
    runner = FakeRunner()
    environment = PlainEnvironment(runner, services=(_DB,))
    vcs = MagicMock(spec=Vcs)
    vcs.export_tree.side_effect = lambda _rev, dest: dest.mkdir(parents=True)
    vcs.restore.return_value = []
    place = HeadPlace(cast(VerificationEnvironment, environment), vcs, all_readers(), tmp_path)
    return VerifyRun(place, [E2E]), environment, runner


def test_a_run_control_that_needs_a_service_gets_it_and_the_result_tells_what_it_did(
    tmp_path: Path,
) -> None:
    use_case, environment, runner = _served(tmp_path)

    res = use_case.execute(VerifyRunRequest("r1", WAITS))

    assert res.verdict.blocked == ()
    [command] = [call for call in runner.calls if call["cmd"] == ["e2e-runner"]]
    assert command["env"]["LICTOR_SERVICE_DB_PORT_P"] == "40000"
    assert [(use.id, use.starts) for use in res.services] == [("db", 1)]
    assert environment.host.running == 0


def test_a_run_control_whose_service_does_not_start_blocks_without_running(
    tmp_path: Path,
) -> None:
    use_case, environment, runner = _served(tmp_path)
    environment.host.refused.add("db")

    res = use_case.execute(VerifyRunRequest("r1", WAITS))

    assert res.verdict.blocked == ("e2e",)
    assert "db" in res.verdict.reasons["e2e"]
    assert [call for call in runner.calls if call["cmd"] == ["e2e-runner"]] == []
    assert [use.broken is not None for use in res.services] == [True]


class _LeavingEnvironment(_Environment):
    """Each command notes whether it found what the one before it left in the clone."""

    def __init__(self) -> None:
        super().__init__({})
        self.found: list[bool] = []

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None,
        extra_env: Mapping[str, str] | None = None,
    ) -> CommandOutput:
        left = Path(cwd) / ".dejado"
        self.found.append(left.exists())
        left.write_text("x", encoding="utf-8")
        return super().run(cmd, cwd, timeout_s, extra_env)


def test_each_command_at_the_runs_end_starts_from_head(tmp_path: Path) -> None:
    environment = _LeavingEnvironment()

    res, _ = _verify(tmp_path, [UNIT, LINT], environment)

    assert environment.found == [False, False]
    unit = res.entries[0].outcome
    assert isinstance(unit, Executed)
    assert unit.ran.left.left_behind == (".dejado",)


def _outside(tmp_path: Path, *controls: CommandControl) -> tuple[VerifyRun, FakeRunner]:
    use_case, environment, runner = _served(tmp_path)
    app = OutsideApp(runner)
    app.up = False
    environment.runner = app
    environment.declared = (APP,)
    use_case.controls = list(controls)
    return use_case, runner


def test_a_silent_service_from_outside_blames_no_run_control(tmp_path: Path) -> None:
    """0.39.0: with nothing else to blame the run ends with 40, as for the environment."""
    use_case, runner = _outside(tmp_path, replace(E2E, needs=("app",)))

    res = use_case.execute(VerifyRunRequest("r1", WAITS))

    assert res.unavailable is not None
    assert res.unavailable.startswith("No se pudo juzgar e2e: el servicio de fuera 'app' no")
    assert not res.unavailable.endswith(".")
    assert "\n" not in res.unavailable
    assert [use.id for use in res.services] == ["app"]
    assert runner.calls == []


def test_a_run_control_that_fails_by_itself_still_blocks(tmp_path: Path) -> None:
    alone = replace(E2E, id="humo", run="humo-runner", needs=())
    use_case, runner = _outside(tmp_path, alone, replace(E2E, needs=("app",)))
    runner.set_response("humo-runner", CommandOutput(returncode=1, stdout="mal", stderr=""))

    res = use_case.execute(VerifyRunRequest("r1", WAITS))

    assert res.unavailable is None
    assert "humo" in res.verdict.blocked
