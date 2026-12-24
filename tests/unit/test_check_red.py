import contextlib
import html
import itertools
import json
import threading
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, cast
from unittest.mock import MagicMock, patch

import pytest

from lictor.adapters.readers.junit import JUnitReader
from lictor.adapters.runner.fake import FakeRunner, FakeServiceHost
from lictor.application.batches import RedBatches
from lictor.application.interface_check import BatchPlan, RunFacts, SuiteRun, _Done, _stops_at
from lictor.application.ports import (
    AuditSink,
    Clock,
    CommandRunner,
    EventLog,
    SpecSource,
    Vcs,
)
from lictor.application.seal import hash_tree
from lictor.application.spec_history import SpecHistory
from lictor.application.usecases.check_red import (
    CheckRed,
    CheckRedRequest,
)
from lictor.application.verification_env import (
    ServiceHosting,
    VerificationEnvironment,
    VerificationEnvSpec,
)
from lictor.domain.controls import CommandControl
from lictor.domain.declared_conflict import (
    DeclaredConflict,
    conflict_record,
    judge_declaration,
    read_declaration,
)
from lictor.domain.driver_rejections import DriverRejection
from lictor.domain.errors import DriverError, EnvironmentUnavailableError
from lictor.domain.external_service import Unanswered
from lictor.domain.interface_proof import InterfaceImpostor
from lictor.domain.model import (
    Candidate,
    CommandOutput,
    Event,
    ScenarioId,
    TestCaseResult,
)
from lictor.domain.person_tests import DUE_VARIABLE, WaitingTest, WaitRules
from lictor.domain.reports import ApiReport, ApiSymbol, InvalidReport, JUnitReport
from lictor.domain.rewritten import DRIVER_COMMIT_MESSAGE
from lictor.domain.rules import Impostors, RedOracle, StubConstant
from lictor.domain.services import Service, ServiceDown, ServiceUse
from tests.environments import APP, OutsideApp
from tests.readers import all_readers


def _environment(
    runner: CommandRunner, vcs: MagicMock, tmp_path: Path, spec: VerificationEnvSpec | None = None
) -> VerificationEnvironment:
    audit = AuditSink(event_log=MagicMock(spec=EventLog), clock=MagicMock(spec=Clock))
    return VerificationEnvironment(vcs, runner, audit, tmp_path, spec or VerificationEnvSpec())


def _history(spec_source: MagicMock, greens: Sequence[str] = ()) -> MagicMock:
    """Git's say on each scenario: green if a green commit's spec matches, new otherwise."""
    history = MagicMock(spec=SpecHistory)
    history.spec_source = spec_source
    history.classify.side_effect = lambda current: {
        sid: "green" if sid in greens else "new" for sid in current
    }
    return history


def _sealed_with_api(tmp_path: Path, parent: object, driver: object) -> Event:
    """The seal of a fresh driver with an API control that measures `parent`, then `driver`."""
    runner = MagicMock(spec=CommandRunner)
    runner.run.side_effect = lambda cmd, *_, **__: CommandOutput(
        returncode=0 if "api" in cmd[0] else 1, stdout="", stderr="", duration_ms=5
    )
    junit = MagicMock(spec=JUnitReader)
    junit.read.return_value = JUnitReport(
        (TestCaseResult(name="test_pre_001", status="failure", message="assert 1 == 2"),)
    )
    api = MagicMock()
    api.read.side_effect = [parent, driver]
    vcs = MagicMock(spec=Vcs)
    vcs.commit_tree.return_value = Candidate("driver_commit_sha", "tree", "padre_sha")
    vcs.parent_of.return_value = "padre_sha"
    spec_source = MagicMock(spec=SpecSource)
    spec_source.write_seal.return_value = {"files": {}}
    event_log = MagicMock(spec=EventLog)
    clock = MagicMock(spec=Clock)
    clock.now_iso.return_value = "2026-12-03T10:00:00Z"
    use_case = CheckRed(
        environment=_environment(runner, vcs, tmp_path),
        readers=replace(all_readers(), junit=junit, api=api),
        vcs=vcs,
        history=_history(spec_source),
        audit=AuditSink(event_log=event_log, clock=clock),
    )
    control = CommandControl(id="api", level="L4", run="api {out}", report="api", mode="measure")

    result = use_case.execute(
        CheckRedRequest(
            tree="driver-tree",
            project_root=tmp_path,
            run_id="r",
            acceptance_run="acceptance-runner --junitxml {out}",
            acceptance_timeout_s=600,
            driver_fresh=True,
            driver_attempts=1,
            max_driver_attempts=2,
            driver_paths=["tests/acceptance/"],
            all_scenario_ids=[ScenarioId("PRE-001")],
            controls=[control],
        )
    )

    assert result.ok is True
    assert [c.args[0] for c in vcs.export_tree.call_args_list][-2:] == [
        "padre_sha",
        "driver_commit_sha",
    ]
    # Not a base: its files say what they are.
    assert {p.name for p in tmp_path.rglob("api.*")} >= {"api.log"}
    assert not list(tmp_path.rglob("api-base.*"))
    [sealed] = _events(event_log, "lictor.driver.sealed.v1")
    return sealed


def _api_report(*names: str) -> ApiReport:
    return ApiReport(tuple(ApiSymbol(n, "function", n, "src/p/prestamos.py", 1) for n in names))


def test_the_seal_names_the_public_names_the_driver_created(tmp_path: Path) -> None:
    """S64: what the driver wrote as the interface, which nobody else reviews before the greens."""
    sealed = _sealed_with_api(
        tmp_path, _api_report("p.socio"), _api_report("p.socio", "p.prestar", "p.Prestamo")
    )

    assert sealed.data["public_names"] == ["p.Prestamo", "p.prestar"]


def test_a_measure_that_failed_names_nothing(tmp_path: Path) -> None:
    sealed = _sealed_with_api(tmp_path, InvalidReport("roto"), _api_report("p.prestar"))

    assert sealed.data["public_names"] is None


def _sealing_check(
    tmp_path: Path, **overrides: Any
) -> tuple[CheckRed, CheckRedRequest, MagicMock, MagicMock, MagicMock]:
    """A fresh driver whose red is valid: IVA-001 green and passing, IVA-002 pending, failing."""
    runner = MagicMock(spec=CommandRunner)
    runner.run.return_value = CommandOutput(
        returncode=1, stdout="tests output", stderr="", duration_ms=500
    )

    reader = MagicMock(spec=JUnitReader)
    # 2 scenarios: IVA-001 (already green, passes), IVA-002 (pending, fails)
    tc1 = TestCaseResult(name="test_iva_001", status="passed")
    tc2 = TestCaseResult(name="test_iva_002", status="failure", message="assert 1 == 2")
    reader.read.return_value = JUnitReport((tc1, tc2))

    vcs = MagicMock(spec=Vcs)
    vcs.get_trailers.return_value = ["IVA-001"]
    vcs.commit_tree.return_value = Candidate("driver_commit_sha", "tree", "parent")
    vcs.get_tree.return_value = "head-tree"
    vcs.changed_paths.return_value = ["src/iva.py", "tests/acceptance/test_iva.py"]

    spec_source = MagicMock(spec=SpecSource)
    spec_source.write_seal.return_value = {
        "created": "2026-10-30T14:00:00Z",
        "run_id": "20261030-140000-abcd",
        "files": {"features/iva.feature": "sha256:123"},
    }

    event_log = MagicMock(spec=EventLog)
    clock = MagicMock(spec=Clock)
    clock.now_iso.return_value = "2026-10-30T14:00:00Z"

    use_case = CheckRed(
        environment=_environment(runner, vcs, tmp_path),
        readers=replace(all_readers(), junit=reader),
        vcs=vcs,
        history=_history(spec_source, ("IVA-001",)),
        audit=AuditSink(event_log=event_log, clock=clock),
    )

    req = CheckRedRequest(
        tree="driver-tree",
        project_root=tmp_path,
        run_id="20261030-140000-abcd",
        acceptance_run="acceptance-runner --junitxml {out}",
        acceptance_timeout_s=600,
        driver_fresh=True,
        driver_attempts=1,
        max_driver_attempts=2,
        driver_paths=["tests/acceptance/"],
        all_scenario_ids=[ScenarioId("IVA-001"), ScenarioId("IVA-002")],
    )
    return use_case, replace(req, **overrides), vcs, spec_source, event_log


def test_check_red_fresh_driver_success(tmp_path: Path) -> None:
    use_case, req, vcs, spec_source, event_log = _sealing_check(tmp_path)

    result = use_case.execute(req)

    assert result.ok is True
    assert result.scenario_status == {"IVA-001": "green", "IVA-002": "pending"}
    spec_source.write_seal.assert_called_once()
    vcs.commit_tree.assert_called_once_with(
        "driver-tree",
        message="chore(lictor): driver de aceptación",
        trailers={"Lictor-Run": "20261030-140000-abcd"},
        empty=False,
    )
    vcs.advance_head.assert_called_once_with("driver_commit_sha", expected="parent")
    vcs.export_tree.assert_called_once()
    assert vcs.export_tree.call_args.args[0] == "driver_commit_sha"
    seal_source = spec_source.write_seal.call_args.kwargs["source_root"]
    assert seal_source == vcs.export_tree.call_args.args[1]

    measured, sealed = (call.args[0] for call in event_log.append.call_args_list)
    assert isinstance(sealed, Event)
    assert sealed.type == "lictor.driver.sealed.v1"
    assert sealed.data["commit"] == "driver_commit_sha"
    # What the stricter rules would say comes first, and names its step without hashing it.
    assert measured.type == "lictor.driver.measured.v1"
    assert measured.data["step"] == sealed.data["evidence"]["path"]
    assert "evidence" not in measured.data
    assert measured.data["red"] == {
        "IVA-002": {"step": None, "caught": "no_aserta", "status": "failure"}
    }
    assert (measured.data["stubs"], measured.data["interface"]) == (None, None)
    # How long the red check took, and each of its runs by phase (F52): here the red alone.
    assert sealed.data["phases"] == {"red": {"runs": 1, "duration_ms": 500}}
    assert isinstance(sealed.data["duration_ms"], int)
    # A whole attempt from HEAD: what it changed over HEAD, and nothing accepted before.
    assert measured.data["repair"] == {
        "from_tree": None,
        "files_changed": 2,
        "accepted_before": 0,
        "accepted_after": 1,
        "regressions": [],
    }
    vcs.changed_paths.assert_called_once_with("head-tree", "driver-tree")


def test_heads_driver_judged_with_no_agent_seals_without_a_driver_commit(tmp_path: Path) -> None:
    """0.36.0, attempt 0: HEAD's driver as it is. Nothing is committed for it, no public name is
    put down to HEAD (a person's commit, or a merge), and the driver files changed since the
    newest commit of a run are told instead."""
    use_case, req, vcs, spec_source, event_log = _sealing_check(
        tmp_path, tree=None, driver_attempts=0, from_head=True
    )
    vcs.get_head_sha.return_value = "head_sha"
    vcs.trailer_commits.return_value = [("run_sha", ["R0"]), ("older", ["R-1"])]

    result = use_case.execute(req)

    assert result.ok is True
    vcs.commit_tree.assert_not_called()
    vcs.advance_head.assert_not_called()
    assert vcs.export_tree.call_args.args[0] == "HEAD"
    spec_source.write_seal.assert_called_once()
    [sealed] = _events(event_log, "lictor.driver.sealed.v1")
    assert (sealed.data["attempt"], sealed.data["commit"]) == (0, "head_sha")
    assert (sealed.data["no_driver_commit"], sealed.data["public_names"]) == (True, None)
    assert sealed.data["driver_changed"] == ["tests/acceptance/test_iva.py"]
    vcs.trailer_commits.assert_called_once_with("Lictor-Run")
    vcs.changed_paths.assert_any_call("run_sha", "HEAD")
    assert (tmp_path / ".lictor" / "runs" / "20261030-140000-abcd" / "driver" / "000-red").is_dir()


def test_a_driver_sealed_as_head_holds_it_with_no_run_before_says_nothing_changed(
    tmp_path: Path,
) -> None:
    use_case, req, vcs, _, event_log = _sealing_check(
        tmp_path, tree=None, driver_attempts=0, from_head=True
    )
    vcs.trailer_commits.return_value = []

    assert use_case.execute(req).ok is True

    [sealed] = _events(event_log, "lictor.driver.sealed.v1")
    assert sealed.data["driver_changed"] is None


def test_a_resume_that_finds_this_runs_driver_commit_at_head_still_names_it_the_drivers(
    tmp_path: Path,
) -> None:
    """A kill after the driver's commit: HEAD is this run's driver, not one sealed as HEAD
    holds it, and what it created is measured as before (S64)."""
    use_case, req, vcs, _, event_log = _sealing_check(tmp_path, tree="head-tree")
    vcs.get_trailers.return_value = ["20261030-140000-abcd"]

    assert use_case.execute(req).ok is True

    vcs.commit_tree.assert_not_called()
    [sealed] = _events(event_log, "lictor.driver.sealed.v1")
    assert "no_driver_commit" not in sealed.data
    assert "driver_changed" not in sealed.data


def test_attempt_0_has_no_driver_commit_even_when_head_is_this_runs_registration(
    tmp_path: Path,
) -> None:
    """Fable's review (B1): after a cut, HEAD may carry this run's `Lictor-Run` on a green's
    registration; attempt 0 still puts no interface down to it."""
    use_case, req, vcs, _, event_log = _sealing_check(
        tmp_path, tree=None, driver_attempts=0, from_head=True
    )
    vcs.get_trailers.return_value = ["20261030-140000-abcd"]

    assert use_case.execute(req).ok is True

    [sealed] = _events(event_log, "lictor.driver.sealed.v1")
    assert (sealed.data["no_driver_commit"], sealed.data["public_names"]) == (True, None)


def test_an_attempt_that_changed_nothing_has_no_driver_commit_and_keeps_its_number(
    tmp_path: Path,
) -> None:
    """Fable's review (M1): a call that left HEAD's tree is sealed as HEAD holds it, but it is
    attempt 1, not HEAD's driver judged with no agent."""
    use_case, req, vcs, _, event_log = _sealing_check(tmp_path, tree="head-tree")
    vcs.get_trailers.return_value = []

    assert use_case.execute(req).ok is True

    vcs.commit_tree.assert_not_called()
    [sealed] = _events(event_log, "lictor.driver.sealed.v1")
    assert (sealed.data["attempt"], sealed.data["no_driver_commit"]) == (1, True)


def test_a_green_that_fails_on_heads_driver_stops_as_with_a_sealed_one(tmp_path: Path) -> None:
    """Fable's review of point 3: at attempt 0 no agent touched anything, so a green that fails
    is HEAD's; no agent is asked to rewrite a green's test."""
    use_case, req, vcs, spec_source, event_log = _sealing_check(
        tmp_path, tree=None, driver_attempts=0, from_head=True
    )
    reader = use_case.reader
    assert isinstance(reader, MagicMock)
    broken = TestCaseResult(name="test_iva_001", status="failure", message="assert 120 == 121")
    pending = TestCaseResult(name="test_iva_002", status="failure", message="assert 1 == 2")
    reader.read.return_value = JUnitReport((broken, pending))

    with pytest.raises(DriverError) as raised:
        use_case.execute(req)

    assert str(raised.value).startswith("Un escenario en verde no pasa en HEAD")
    assert "test_iva_001" in str(raised.value)
    assert _rejection(event_log).data["final"] is True
    assert _rejection(event_log).data["attempt"] == 0
    spec_source.write_seal.assert_not_called()
    vcs.commit_tree.assert_not_called()


def test_a_pending_test_heads_driver_holds_and_the_interface_proves_registers_on_head(
    tmp_path: Path,
) -> None:
    """Fable's review: the code already meets a pending scenario whose test HEAD holds; the
    interface proves it, and its registration is the only commit, on HEAD."""
    use_case, request, event_log, _, _, vcs = _interface_check(
        tmp_path, _proved_reports(), tree=None, driver_attempts=0, from_head=True
    )
    vcs.commit_tree.side_effect = [Candidate("registro", "head-tree", "head")]
    vcs.get_head_sha.return_value = "head"

    result = use_case.execute(request)

    assert result.scenario_status == {"IVA-001": "pending", "IVA-002": "green"}
    [registration] = vcs.commit_tree.call_args_list
    assert registration.kwargs["message"] == "test(IVA-002): ya se cumplía"
    assert registration.kwargs["parent"] == "head"
    [sealed] = _events(event_log, "lictor.driver.sealed.v1")
    assert (sealed.data["commit"], sealed.data["no_driver_commit"]) == ("head", True)
    assert sealed.data["already_met"] == ["IVA-002"]


def test_a_repair_is_measured_against_the_tree_it_started_from(tmp_path: Path) -> None:
    """0.33.0, second part: what the repair changed over its base, what the attempt before
    accepted, and what it no longer accepts, for deciding the attempts against whole ones."""
    before = DriverRejection(1, "escenarios", accepted=("IVA-002", "IVA-003"))
    use_case, req, vcs, _, event_log = _sealing_check(
        tmp_path, repair_from="base-tree", earlier_rejections=(before,), driver_attempts=2
    )
    vcs.changed_paths.return_value = ["tests/acceptance/test_iva.py"]

    assert use_case.execute(req).ok is True

    [measured] = _events(event_log, "lictor.driver.measured.v1")
    assert measured.data["repair"] == {
        "from_tree": "base-tree",
        "files_changed": 1,
        "accepted_before": 2,
        "accepted_after": 1,
        "regressions": [],
    }
    vcs.changed_paths.assert_called_once_with("base-tree", "driver-tree")


def test_a_repair_after_an_l0_rejection_is_measured_against_the_last_judged_attempt(
    tmp_path: Path,
) -> None:
    """N5 of the second review: an `L0-*` rejection in between judged nothing; what counts as
    accepted before is what the last judged attempt accepted, not the L0's empty list."""
    judged = DriverRejection(1, "escenarios", accepted=("IVA-002", "IVA-003"))
    l0 = DriverRejection(2, "L0-supresiones")
    use_case, req, _, _, event_log = _sealing_check(
        tmp_path,
        repair_from="base-tree",
        earlier_rejections=(judged, l0),
        driver_attempts=3,
        max_driver_attempts=3,
    )

    assert use_case.execute(req).ok is True

    [measured] = _events(event_log, "lictor.driver.measured.v1")
    assert measured.data["repair"]["accepted_before"] == 2


def test_a_repair_rejected_before_its_impostors_is_still_measured(tmp_path: Path) -> None:
    """P-A4 of the 0.33.0 pass: a repair cut at the mapping measured nothing else, and what it
    changed over its tree is still what deciding `max_driver_attempts` needs."""
    before = DriverRejection(1, "escenarios", accepted=("IVA-002",))
    use_case, req, vcs, _, event_log = _sealing_check(
        tmp_path, repair_from="base-tree", earlier_rejections=(before,), driver_attempts=2
    )
    vcs.changed_paths.return_value = ["tests/acceptance/test_iva.py"]
    cast(MagicMock, use_case.reader).read.return_value = JUnitReport(
        (TestCaseResult(name="test_iva_002", status="failure", message="assert 1 == 2"),)
    )

    with pytest.raises(DriverError, match="tras 2 intentos"):
        use_case.execute(req)

    measured, rejected = (call.args[0] for call in event_log.append.call_args_list)
    assert (measured.type, rejected.type) == (
        "lictor.driver.measured.v1",
        "lictor.driver.rejected.v1",
    )
    assert rejected.data["reason"] == "mapeo"
    assert measured.data["step"] == rejected.data["evidence"]["path"]
    assert "red" not in measured.data, "nothing else was measured"
    assert measured.data["repair"] == {
        "from_tree": "base-tree",
        "files_changed": 1,
        "accepted_before": 1,
        "accepted_after": None,
        "regressions": None,
    }


def test_a_sealed_driver_rejected_is_not_measured(tmp_path: Path) -> None:
    """Only a fresh driver is an attempt: a sealed one that fails stops, with nothing to repair."""
    use_case, req, _, _, event_log = _sealing_check(tmp_path, driver_fresh=False, driver_attempts=0)
    cast(MagicMock, use_case.reader).read.return_value = JUnitReport(
        (TestCaseResult(name="test_iva_002", status="failure", message="assert 1 == 2"),)
    )

    with pytest.raises(DriverError):
        use_case.execute(req)

    assert _events(event_log, "lictor.driver.measured.v1") == []


def test_a_whole_attempt_already_committed_is_measured_against_its_parent(tmp_path: Path) -> None:
    """N6 of the second review: a kill after the driver's commit leaves HEAD as that attempt; the
    red check repeated measures what it changed over HEAD's parent, never 0 over itself."""
    use_case, req, vcs, _, event_log = _sealing_check(tmp_path)
    trees = {"HEAD": "driver-tree", "HEAD^": "parent-tree"}
    vcs.get_tree.side_effect = lambda rev: trees.get(rev, "other-tree")
    vcs.get_trailers.side_effect = lambda key, ref=None: (
        [req.run_id] if key == "Lictor-Run" else ["IVA-001"]
    )
    vcs.changed_paths.side_effect = lambda base, head: [] if base == head else ["a.py", "b.py"]

    use_case.execute(req)

    [measured] = _events(event_log, "lictor.driver.measured.v1")
    assert measured.data["repair"]["files_changed"] == 2
    vcs.changed_paths.assert_any_call("parent-tree", "driver-tree")


def test_a_new_test_passing_without_an_interface_impostor_is_sealed_for_a_person(
    tmp_path: Path,
) -> None:
    """0.33.0: no retry changes what a profile without the impostor can say of it, so it doesn't
    cost an attempt. The driver is sealed without it, and a person decides it."""
    runner = MagicMock(spec=CommandRunner)
    runner.run.return_value = CommandOutput(returncode=0, stdout="", stderr="")

    reader = MagicMock(spec=JUnitReader)
    # Both pass: IVA-002 is new and should have failed, so its test proves nothing yet.
    tc1 = TestCaseResult(name="test_iva_001", status="passed")
    tc2 = TestCaseResult(name="test_iva_002", status="passed")
    reader.read.return_value = JUnitReport((tc1, tc2))

    vcs = MagicMock(spec=Vcs)
    vcs.get_trailers.return_value = ["IVA-001"]
    spec_source = MagicMock(spec=SpecSource)
    event_log = MagicMock(spec=EventLog)
    clock = MagicMock(spec=Clock)

    use_case = CheckRed(
        environment=_environment(runner, vcs, tmp_path),
        readers=replace(all_readers(), junit=reader),
        vcs=vcs,
        history=_history(spec_source, ("IVA-001",)),
        audit=AuditSink(event_log=event_log, clock=clock),
    )

    req = CheckRedRequest(
        tree="driver-tree",
        project_root=tmp_path,
        run_id="20261030-140000-abcd",
        acceptance_run="acceptance-runner --junitxml {out}",
        driver_fresh=True,
        driver_attempts=1,
        max_driver_attempts=2,
        driver_paths=["tests/acceptance/"],
        all_scenario_ids=[ScenarioId("IVA-001"), ScenarioId("IVA-002")],
    )

    result = use_case.execute(req)
    assert result.ok is True
    assert result.to_assert == ("IVA-002",)
    # Not green: its test passes, but nothing proved it checks the result.
    assert result.scenario_status == {"IVA-001": "green", "IVA-002": "pending"}
    spec_source.write_seal.assert_called_once()
    [sealed] = _events(event_log, "lictor.driver.sealed.v1")
    assert sealed.data["to_assert"] == ["IVA-002"]
    assert sealed.data["scenarios"] == {
        "IVA-002": {"verdict": "to_assert", "kind": "no_interface_impostor"}
    }
    # Nothing registers it: it isn't a collateral green.
    vcs.advance_head.assert_called_once()
    assert "Scenario" not in vcs.commit_tree.call_args.kwargs["trailers"]
    [told] = tmp_path.rglob("to_assert.txt")
    text = told.read_text(encoding="utf-8")
    assert "test_iva_002 del escenario IVA-002 pasa con un driver nuevo" in text
    assert "si el código no lo cumple, el test no comprueba nada: corrígelo a mano" in text


def test_check_red_fresh_driver_raises_when_attempts_exhausted(tmp_path: Path) -> None:
    runner = MagicMock(spec=CommandRunner)
    runner.run.return_value = CommandOutput(returncode=1, stdout="", stderr="")

    reader = MagicMock(spec=JUnitReader)
    # A green that stops passing: the whole driver's problem.
    tc1 = TestCaseResult(name="test_iva_001", status="failure", message="assert 1 == 2")
    tc2 = TestCaseResult(name="test_iva_002", status="failure", message="assert 1 == 2")
    reader.read.return_value = JUnitReport((tc1, tc2))

    vcs = MagicMock(spec=Vcs)
    vcs.get_trailers.return_value = ["IVA-001"]
    spec_source = MagicMock(spec=SpecSource)
    event_log = MagicMock(spec=EventLog)
    clock = MagicMock(spec=Clock)

    use_case = CheckRed(
        environment=_environment(runner, vcs, tmp_path),
        readers=replace(all_readers(), junit=reader),
        vcs=vcs,
        history=_history(spec_source, ("IVA-001",)),
        audit=AuditSink(event_log=event_log, clock=clock),
    )

    req = CheckRedRequest(
        tree="driver-tree",
        project_root=tmp_path,
        run_id="20261030-140000-abcd",
        acceptance_run="acceptance-runner --junitxml {out}",
        driver_fresh=True,
        driver_attempts=2,
        max_driver_attempts=2,
        driver_paths=["tests/acceptance/"],
        all_scenario_ids=[ScenarioId("IVA-001"), ScenarioId("IVA-002")],
    )

    with pytest.raises(DriverError, match="tras 2 intentos") as exc_info:
        use_case.execute(req)
    assert exc_info.value.exit_code == 10


def test_check_red_idempotency_after_crash_with_clean_tree(tmp_path: Path) -> None:
    runner = MagicMock(spec=CommandRunner)
    runner.run.return_value = CommandOutput(returncode=1, stdout="out", stderr="")

    reader = MagicMock(spec=JUnitReader)
    tc = TestCaseResult(name="test_iva_001", status="failure")
    reader.read.return_value = JUnitReport((tc,))

    vcs = MagicMock(spec=Vcs)

    def mock_get_trailers(key: str, commit_ref: str | None = None) -> list[str]:
        if key == "Lictor-Run" and commit_ref == "HEAD":
            return ["run123"]
        return []

    vcs.get_trailers.side_effect = mock_get_trailers
    vcs.get_tree.return_value = "driver-tree"
    vcs.get_head_message.return_value = "chore(lictor): driver de aceptación"
    vcs.get_head_sha.return_value = "sha_already_committed"

    spec_source = MagicMock(spec=SpecSource)
    spec_source.write_seal.return_value = {"files": {}}
    event_log = MagicMock(spec=EventLog)
    clock = MagicMock(spec=Clock)
    clock.now_iso.return_value = "2026-10-30T14:00:00Z"

    use_case = CheckRed(
        environment=_environment(runner, vcs, tmp_path),
        readers=replace(all_readers(), junit=reader),
        vcs=vcs,
        history=_history(spec_source, ()),
        audit=AuditSink(event_log=event_log, clock=clock),
    )

    req = CheckRedRequest(
        tree="driver-tree",
        project_root=tmp_path,
        run_id="run123",
        acceptance_run="acceptance-runner",
        driver_fresh=True,
        driver_attempts=1,
        max_driver_attempts=2,
        driver_paths=["tests/acceptance/"],
        all_scenario_ids=[ScenarioId("IVA-001")],
    )

    res = use_case.execute(req)
    assert res.ok is True
    assert res.commit_sha == "sha_already_committed"
    vcs.commit_tree.assert_not_called()
    vcs.advance_head.assert_not_called()


def test_check_red_detects_state_tampering_via_integrity_snapshot(tmp_path: Path) -> None:
    lictor_dir = tmp_path / ".lictor"
    lictor_dir.mkdir(parents=True)
    chk = lictor_dir / "checkpoints.sqlite"
    chk.write_text("initial state", encoding="utf-8")

    runner = MagicMock(spec=CommandRunner)

    def sabotage(*args: object, **kwargs: object) -> CommandOutput:
        chk.write_text("tampered state", encoding="utf-8")
        return CommandOutput(returncode=1, stdout="", stderr="")

    runner.run.side_effect = sabotage

    reader = MagicMock(spec=JUnitReader)
    tc = TestCaseResult(name="test_iva_001", status="failure")
    reader.read.return_value = JUnitReport((tc,))

    vcs = MagicMock(spec=Vcs)
    vcs.get_trailers.return_value = []
    spec_source = MagicMock(spec=SpecSource)
    event_log = MagicMock(spec=EventLog)
    clock = MagicMock(spec=Clock)

    use_case = CheckRed(
        environment=_environment(runner, vcs, tmp_path),
        readers=replace(all_readers(), junit=reader),
        vcs=vcs,
        history=_history(spec_source, ()),
        audit=AuditSink(event_log=event_log, clock=clock),
    )

    req = CheckRedRequest(
        tree="driver-tree",
        project_root=tmp_path,
        run_id="run123",
        acceptance_run="acceptance-runner",
        driver_fresh=True,
        driver_attempts=1,
        max_driver_attempts=2,
        driver_paths=["tests/acceptance/"],
        all_scenario_ids=[ScenarioId("IVA-001")],
    )

    res = use_case.execute(req)
    assert res.ok is False
    assert "L0-estado" in (res.last_error or "")
    assert chk.read_text(encoding="utf-8") == "initial state"


_REPORT_RED = (
    '<testsuite><testcase name="test_iva_001"><failure message="NotImplementedError"/></testcase>'
    '<testcase name="test_iva_002"><failure message="NotImplementedError"/></testcase></testsuite>'
)
_REPORT_OFFENDER = (
    '<testsuite><testcase name="test_iva_001"><failure message="NotImplementedError"/></testcase>'
    '<testcase name="test_iva_002"/></testsuite>'
)
# IVA-002 is pending and fails, but not with a valid red: its own test to fix (0.33.0).
_REPORT_WRONG_RED = (
    '<testsuite><testcase name="test_iva_001"><properties>'
    '<property name="lictor.failure" value="not_implemented"/>'
    '<property name="lictor.origin" value="src/iva.py"/></properties>'
    '<failure message="NotImplementedError"/></testcase>'
    '<testcase name="test_iva_002"><properties><property name="lictor.failure" value="error"/>'
    '</properties><failure message="TypeError"/></testcase></testsuite>'
)
_WRONG_RED = {
    "report": _REPORT_WRONG_RED,
    "oracle": RedOracle(red_kinds=("not_implemented",), writable=("src/",)),
}
# IVA-002 is green and its test fails now: a violation the driver's agent can fix.
_BROKEN_GREEN = {"report": _REPORT_RED, "greens": ("IVA-002",)}


class _SuiteRunner(FakeRunner):
    """Runs the suite once with a given report, as the real command would write it."""

    def __init__(self, report: str, code: int) -> None:
        super().__init__()
        self.report = report
        self.code = code
        self.paths: list[Path] = []
        self.on_run: Callable[[], object] | None = None
        self.stdout = "salida"

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None = None,
        env: dict[str, str] | None = None,
    ) -> CommandOutput:
        if self.on_run is not None:
            self.on_run()
        out = Path(cmd[-1])
        self.paths.append(out)
        if self.report:
            out.write_text(self.report, encoding="utf-8")
        return CommandOutput(returncode=self.code, stdout=self.stdout, stderr="stderr crudo")


def _real_check(
    tmp_path: Path, report: str, code: int, greens: Sequence[str] = (), **overrides: Any
) -> tuple[CheckRed, CheckRedRequest, MagicMock, MagicMock, _SuiteRunner]:
    runner = _SuiteRunner(report, code)
    vcs = MagicMock(spec=Vcs)
    vcs.get_trailers.return_value = []
    vcs.commit_tree.return_value = Candidate("sha", "tree", "parent")
    spec_source = MagicMock(spec=SpecSource)
    spec_source.write_seal.return_value = {"files": {}}
    event_log = MagicMock(spec=EventLog)
    clock = MagicMock(spec=Clock)
    clock.now_iso.return_value = "2026-10-31T10:00:00Z"
    use_case = CheckRed(
        environment=_environment(runner, vcs, tmp_path),
        readers=all_readers(),
        vcs=vcs,
        history=_history(spec_source, greens),
        audit=AuditSink(event_log=event_log, clock=clock),
    )
    fields: dict[str, Any] = {
        "project_root": tmp_path,
        "run_id": "R",
        "acceptance_run": "suite --junitxml {out}",
        "driver_fresh": True,
        "driver_attempts": 1,
        "max_driver_attempts": 3,
        "driver_paths": ["tests/acceptance/"],
        "all_scenario_ids": [ScenarioId("IVA-001"), ScenarioId("IVA-002")],
    }
    request = CheckRedRequest(**{**fields, **overrides})
    return use_case, request, event_log, spec_source, runner


def _rejection(event_log: MagicMock) -> Event:
    events = [call.args[0] for call in event_log.append.call_args_list]
    rejected = [e for e in events if e.type == "lictor.driver.rejected.v1"]
    assert len(rejected) == 1
    event: Event = rejected[0]
    return event


def test_check_red_crashed_suite_cannot_seal_on_red_looking_report(tmp_path: Path) -> None:
    use_case, request, event_log, spec_source, _ = _real_check(tmp_path, _REPORT_RED, 3)

    result = use_case.execute(request)

    assert result.ok is False
    assert "código 3" in (result.last_error or "")
    spec_source.write_seal.assert_not_called()
    assert _rejection(event_log).data["reason"] == "suite_caida"


def test_check_red_crash_without_report_explains_itself(tmp_path: Path) -> None:
    use_case, request, _, _, _ = _real_check(tmp_path, "", 3)

    result = use_case.execute(request)

    error = result.last_error or ""
    assert "código 3" in error
    assert "stderr crudo" in error
    assert "No se encontró" not in error


def test_check_red_failure_codes_come_from_the_request(tmp_path: Path) -> None:
    use_case, request, _, spec_source, _ = _real_check(
        tmp_path, _REPORT_RED, 2, acceptance_failure_exit_codes=(2,)
    )

    assert use_case.execute(request).ok is True
    spec_source.write_seal.assert_called_once()


def test_check_red_old_report_is_not_reused(tmp_path: Path) -> None:
    use_case, request, _, _, runner = _real_check(tmp_path, "", 3)
    stale = tmp_path / ".lictor" / "runs" / "R" / "driver" / "001-red"
    stale.mkdir(parents=True)
    (stale / "acceptance.xml").write_text(_REPORT_RED, encoding="utf-8")

    result = use_case.execute(request)

    assert result.ok is False
    assert runner.paths[0].parent.name == "001-red-r1"


def test_check_red_mapping_failure_is_recorded(tmp_path: Path) -> None:
    report = '<testsuite><testcase name="test_iva_001"><failure/></testcase></testsuite>'
    use_case, request, event_log, _, _ = _real_check(tmp_path, report, 1)

    result = use_case.execute(request)

    assert "No se encontró" in (result.last_error or "")
    event = _rejection(event_log)
    assert event.data["reason"] == "mapeo"
    assert event.data["attempt"] == 1
    assert event.data["final"] is False
    assert "No se encontró" in str(event.data["error"])
    error_path = tmp_path / str(event.data["error_path"])
    assert error_path.parent.name == "001-red"
    assert "No se encontró" in error_path.read_text(encoding="utf-8")


def test_a_fresh_drivers_mapping_failure_does_not_list_its_reds_as_failures(
    tmp_path: Path,
) -> None:
    """P-A3 of the 0.33.0 pass: the repair after `mapeo` read the expected `NotImplementedError`
    of the other scenarios as what failed. No test was judged: the agent reads only the mapping,
    and the person finds every case in `runs/`."""
    report = _suite(_case_xml("test_iva_001", "not_implemented", message="NotImplementedError"))
    use_case, request, event_log, _, _ = _real_check(tmp_path, report, 1)

    result = use_case.execute(request)

    told = result.last_error or ""
    assert "IVA-002" in told
    assert "NotImplementedError" not in told
    assert "test_iva_001" not in told
    assert "no juzgó todavía ningún test" in told
    event = _rejection(event_log)
    assert event.data["error"] == told
    full = (tmp_path / str(event.data["error_path"])).read_text(encoding="utf-8")
    assert "- test_iva_001" in full
    assert "NotImplementedError" in full


def test_a_fresh_drivers_mapping_failure_keeps_what_cut_the_run(tmp_path: Path) -> None:
    """A Go panic or a compile error that cut the run is why nothing mapped: the next attempt
    reads it (the repro of 0.23.0 for Go without its recover)."""
    report = (
        '<testsuite><testcase name="test_iva_001">'
        '<failure message="panic: lictor: no implementado">goroutine 1</failure>'
        "</testcase></testsuite>"
    )
    use_case, request, _, _, _ = _real_check(tmp_path, report, 1)

    told = use_case.execute(request).last_error or ""

    assert "test_iva_001" in told
    assert "panic: lictor: no implementado" in told
    assert "no juzgó todavía ningún test" in told


def test_a_sealed_drivers_mapping_failure_keeps_its_failing_cases(tmp_path: Path) -> None:
    """A sealed driver's mapping failure goes to a person, who reads what failed with it."""
    report = (
        '<testsuite><testcase name="test_iva_001">'
        '<failure message="boom">panic</failure></testcase></testsuite>'
    )
    use_case, request, _, _, _ = _real_check(tmp_path, report, 1, driver_fresh=False)

    with pytest.raises(DriverError) as raised:
        use_case.execute(request)

    assert "test_iva_001" in str(raised.value)
    assert "no juzgó todavía" not in str(raised.value)


@pytest.mark.parametrize(
    ("setup", "reason"),
    [(_WRONG_RED, "escenarios"), (_BROKEN_GREEN, "regla_del_rojo")],
)
def test_check_red_violation_names_only_the_offender(
    tmp_path: Path, setup: dict[str, Any], reason: str
) -> None:
    use_case, request, event_log, _, _ = _real_check(tmp_path, code=1, **setup)

    result = use_case.execute(request)

    error = result.last_error or ""
    assert "test_iva_002" in error
    assert "test_iva_001" not in error
    assert "salida" not in error
    assert _rejection(event_log).data["reason"] == reason


@pytest.mark.parametrize("setup", [_WRONG_RED, _BROKEN_GREEN])
def test_check_red_full_error_keeps_the_legitimate_reds(
    tmp_path: Path, setup: dict[str, Any]
) -> None:
    use_case, request, event_log, _, _ = _real_check(tmp_path, code=1, **setup)

    use_case.execute(request)

    path = tmp_path / str(_rejection(event_log).data["error_path"])
    full = path.read_text(encoding="utf-8")
    assert "test_iva_001" in full
    assert "stderr crudo" in full


@pytest.mark.parametrize("setup", [_WRONG_RED, _BROKEN_GREEN])
def test_check_red_exhausted_attempts_carry_the_reason(
    tmp_path: Path, setup: dict[str, Any]
) -> None:
    use_case, request, event_log, _, _ = _real_check(
        tmp_path, code=1, driver_attempts=2, max_driver_attempts=2, **setup
    )

    with pytest.raises(DriverError, match="test_iva_002"):
        use_case.execute(request)
    assert _rejection(event_log).data["final"] is True


def test_check_red_sealed_driver_failure_carries_the_reason(tmp_path: Path) -> None:
    use_case, request, event_log, _, _ = _real_check(
        tmp_path, code=1, driver_fresh=False, driver_attempts=0, **_BROKEN_GREEN
    )

    with pytest.raises(DriverError, match="test_iva_002"):
        use_case.execute(request)
    assert _rejection(event_log).data["final"] is True


def test_check_red_tampering_is_a_recorded_rejection(tmp_path: Path) -> None:
    use_case, request, event_log, _, runner = _real_check(tmp_path, _REPORT_RED, 1)
    state = tmp_path / ".lictor"
    state.mkdir()
    (state / "seal.json").write_text("{}", encoding="utf-8")
    runner.on_run = lambda: (state / "seal.json").write_text("forjado", encoding="utf-8")

    result = use_case.execute(request)

    assert result.ok is False
    assert _rejection(event_log).data["reason"] == "L0-estado"


def test_check_red_repository_moved_during_the_suite_is_a_rejection(tmp_path: Path) -> None:
    use_case, request, event_log, _, _ = _real_check(tmp_path, _REPORT_RED, 1)
    assert isinstance(use_case.vcs, MagicMock)
    use_case.vcs.restore.return_value = ["HEAD"]

    result = use_case.execute(request)

    assert result.ok is False
    assert _rejection(event_log).data["reason"] == "L0-estado"


def test_check_red_same_run_with_another_tree_is_not_the_committed_driver(tmp_path: Path) -> None:
    """After a crash the trailer alone doesn't prove HEAD holds the driver being checked."""
    use_case, request, _, _, _ = _real_check(tmp_path, _REPORT_RED, 1, tree="driver-tree")
    assert isinstance(use_case.vcs, MagicMock)
    use_case.vcs.get_trailers.side_effect = lambda key, commit_ref=None: (
        ["R"] if key == "Lictor-Run" else []
    )
    use_case.vcs.get_tree.return_value = "otro-arbol"

    result = use_case.execute(request)

    assert result.ok is True
    use_case.vcs.commit_tree.assert_called_once()
    use_case.vcs.advance_head.assert_called_once_with("sha", expected="parent")


def test_check_red_seal_leaves_the_hash_of_its_evidence(tmp_path: Path) -> None:
    use_case, request, event_log, _, _ = _real_check(tmp_path, _REPORT_RED, 1, tree="driver-tree")

    use_case.execute(request)

    sealed = [
        call_.args[0]
        for call_ in event_log.append.call_args_list
        if call_.args[0].type == "lictor.driver.sealed.v1"
    ]
    assert sealed[0].data["evidence"]["hash"]


def test_check_red_passing_keeps_its_output(tmp_path: Path) -> None:
    use_case, request, _, _, runner = _real_check(tmp_path, _REPORT_RED, 1)

    assert use_case.execute(request).ok is True
    log = runner.paths[0].parent / "acceptance.log"
    assert "stderr crudo" in log.read_text(encoding="utf-8")
    assert log.read_text(encoding="utf-8").startswith("Comando: ")


@pytest.mark.parametrize(
    "overrides",
    [
        {"driver_fresh": False, "driver_attempts": 0},
        {"driver_attempts": 3, "max_driver_attempts": 3},
    ],
)
def test_check_red_stop_message_stays_bounded(tmp_path: Path, overrides: dict[str, Any]) -> None:
    use_case, request, _, _, runner = _real_check(tmp_path, "", 3, error_max_chars=500, **overrides)
    runner.stdout = "x" * 100_000

    with pytest.raises(DriverError) as raised:
        use_case.execute(request)

    assert "código 3" in str(raised.value)
    assert len(str(raised.value)) < 600


def _tampered_environment(check: CheckRed, problems: list[str | None]) -> None:
    environment = MagicMock(spec=VerificationEnvironment)
    environment.ensure.side_effect = problems
    environment.run.return_value = CommandOutput(returncode=1, stdout="", stderr="")
    check.environment = environment


def test_check_red_tampered_environment_rejects_without_running(tmp_path: Path) -> None:
    use_case, request, event_log, spec_source, runner = _real_check(tmp_path, _REPORT_RED, 1)
    _tampered_environment(use_case, ["manipulado"])

    result = use_case.execute(request)

    assert result.ok is False
    assert _rejection(event_log).data["reason"] == "L0-entorno"
    assert runner.paths == []
    spec_source.write_seal.assert_not_called()


def test_check_red_environment_tampered_during_the_suite_blocks_the_seal(tmp_path: Path) -> None:
    use_case, request, event_log, spec_source, _ = _real_check(tmp_path, _REPORT_RED, 1)
    environment = MagicMock(spec=VerificationEnvironment)
    environment.ensure.side_effect = [None, "manipulado"]
    original_runner = use_case.environment.runner
    environment.run.side_effect = original_runner.run
    use_case.environment = environment

    result = use_case.execute(request)

    assert result.ok is False
    assert _rejection(event_log).data["reason"] == "L0-entorno"
    spec_source.write_seal.assert_not_called()


def test_check_red_baseline_verifies_head_and_commits_nothing(tmp_path: Path) -> None:
    use_case, request, _, spec_source, _ = _real_check(
        tmp_path, _REPORT_RED, 1, driver_fresh=False, driver_attempts=0
    )
    vcs = use_case.vcs
    assert isinstance(vcs, MagicMock)

    assert use_case.execute(request).ok is True

    assert vcs.export_tree.call_args.args[0] == "HEAD"
    vcs.commit_tree.assert_not_called()
    vcs.advance_head.assert_not_called()
    spec_source.write_seal.assert_not_called()


def test_check_red_baseline_that_passes_records_its_evidence(tmp_path: Path) -> None:
    """Every step in `runs/` has its hash in the journal, the red that registers nothing too."""
    use_case, request, event_log, _, _ = _real_check(
        tmp_path, _REPORT_RED, 1, driver_fresh=False, driver_attempts=0
    )

    result = use_case.execute(request)

    (checked,) = _events(event_log, "lictor.driver.checked.v1")
    assert checked.data["attempt"] == 0
    assert checked.data["scenario_status"] == result.scenario_status
    evidence = checked.data["evidence"]
    step_dir = tmp_path / evidence["path"]
    assert step_dir.name == "000-red"
    assert evidence["hash"] == hash_tree(step_dir)
    assert _events(event_log, "lictor.driver.sealed.v1") == []


def test_check_red_fresh_driver_records_no_check_beside_its_seal(tmp_path: Path) -> None:
    use_case, request, event_log, _, _ = _real_check(tmp_path, _REPORT_RED, 1)

    assert use_case.execute(request).ok is True

    assert _events(event_log, "lictor.driver.checked.v1") == []
    assert len(_events(event_log, "lictor.driver.sealed.v1")) == 1


def test_check_red_rerun_after_a_crash_verifies_the_driver_already_committed(
    tmp_path: Path,
) -> None:
    use_case, request, _, spec_source, _ = _real_check(tmp_path, _REPORT_RED, 1)
    vcs = use_case.vcs
    assert isinstance(vcs, MagicMock)
    vcs.status.return_value = []
    vcs.get_trailers.side_effect = lambda key, commit_ref=None: ["R"] if commit_ref else []
    vcs.get_head_sha.return_value = "head"

    result = use_case.execute(request)

    assert result.commit_sha == "head"
    vcs.commit_tree.assert_not_called()
    vcs.advance_head.assert_not_called()
    spec_source.write_seal.assert_called_once()


def test_check_red_driver_that_changes_nothing_seals_head_without_a_commit(
    tmp_path: Path,
) -> None:
    """A rebuilt driver may need no change, as when a step's wording changed and the test didn't."""
    use_case, request, _, spec_source, _ = _real_check(tmp_path, _REPORT_RED, 1, tree="same")
    vcs = use_case.vcs
    assert isinstance(vcs, MagicMock)
    vcs.get_tree.return_value = "same"
    vcs.get_head_sha.return_value = "head"

    result = use_case.execute(request)

    assert result.commit_sha == "head"
    vcs.commit_tree.assert_not_called()
    vcs.advance_head.assert_not_called()
    assert vcs.export_tree.call_args.args[0] == "HEAD"
    spec_source.write_seal.assert_called_once()


def _events(event_log: MagicMock, kind: str) -> list[Event]:
    return [c.args[0] for c in event_log.append.call_args_list if c.args[0].type == kind]


# IVA-001's red isn't valid (to fix); IVA-002 passes with no impostor of the interface (to assert).
_TO_FIX_AND_TO_ASSERT: dict[str, Any] = {"oracle": RedOracle(red_kinds=("not_implemented",))}


def test_a_rejection_tells_each_test_by_its_verdict(tmp_path: Path) -> None:
    """0.33.0: the red no longer stops at its first problem; the next attempt hears every test."""
    use_case, request, event_log, spec_source, _ = _real_check(
        tmp_path, _REPORT_OFFENDER, 1, **_TO_FIX_AND_TO_ASSERT
    )

    result = use_case.execute(request)

    assert result.ok is False
    assert result.failed_at == "escenarios"
    error = result.last_error or ""
    to_fix, to_assert = error.index("Tests por corregir:"), error.index("Tests que Lictor no")
    assert to_fix < error.index("- IVA-001: su test no falla por un rojo válido") < to_assert
    assert to_assert < error.index("- IVA-002: pasa con un driver nuevo y el perfil no tiene")
    assert "test_iva_002 del escenario IVA-002 pasa con un driver nuevo, y este perfil no" in error
    rejection = _rejection(event_log)
    assert (rejection.data["reason"], rejection.data["final"]) == ("escenarios", False)
    assert rejection.data["scenarios"] == {
        "IVA-001": {"verdict": "to_fix", "kind": "red_rule"},
        "IVA-002": {"verdict": "to_assert", "kind": "no_interface_impostor"},
    }
    assert result.rejection is not None
    assert result.rejection.tests == (
        ("IVA-001", "red_rule"),
        ("IVA-002", "no_interface_impostor"),
    )
    spec_source.write_seal.assert_not_called()
    assert isinstance(use_case.vcs, MagicMock)
    use_case.vcs.advance_head.assert_not_called()


def test_the_last_attempt_with_a_test_to_fix_stops_naming_each_cause(tmp_path: Path) -> None:
    """P7: never sealed without what was to fix; the person reads each attempt's tests."""
    earlier = DriverRejection(1, "escenarios", tests=(("IVA-001", "stub_impostor"),))
    use_case, request, event_log, spec_source, _ = _real_check(
        tmp_path,
        _REPORT_OFFENDER,
        1,
        driver_attempts=2,
        max_driver_attempts=2,
        earlier_rejections=(earlier,),
        **_TO_FIX_AND_TO_ASSERT,
    )

    with pytest.raises(DriverError, match="tras 2 intentos") as raised:
        use_case.execute(request)

    message = str(raised.value)
    assert raised.value.exit_code == 10
    assert "- Intento 1: hay tests que el rojo no acepta.\n  IVA-001: su test no comprueba" in (
        message
    )
    assert "- Intento 2: hay tests que el rojo no acepta.\n  IVA-001: su test no falla" in message
    assert _rejection(event_log).data["final"] is True
    spec_source.write_seal.assert_not_called()


def test_check_red_reopened_scenario_passing_with_a_fresh_driver_is_sealed_for_a_person(
    tmp_path: Path,
) -> None:
    """The step may still hold the old value: only a person knows the change was only wording.
    No retry changes that, so it is sealed without it (0.33.0), never registered again."""
    use_case, request, event_log, spec_source, _ = _real_check(
        tmp_path, _REPORT_OFFENDER, 1, tree="driver-tree", driver_attempts=1
    )
    use_case.history.classify.side_effect = lambda current: {
        "IVA-001": "new",
        "IVA-002": "reopened",
    }

    result = use_case.execute(request)

    assert result.ok is True
    assert result.to_assert == ("IVA-002",)
    assert result.scenario_status["IVA-002"] == "pending"
    spec_source.write_seal.assert_called_once()
    [sealed] = _events(event_log, "lictor.driver.sealed.v1")
    assert sealed.data["scenarios"]["IVA-002"] == {"verdict": "to_assert", "kind": "respecified"}
    assert _events(event_log, "lictor.scenario.reregistered.v1") == []
    [told] = tmp_path.rglob("to_assert.txt")
    assert "si solo cambió la redacción" in told.read_text(encoding="utf-8")


def test_check_red_reopened_scenario_registers_on_head_with_a_sealed_driver(
    tmp_path: Path,
) -> None:
    use_case, request, _, spec_source, _ = _real_check(
        tmp_path, _REPORT_OFFENDER, 1, driver_fresh=False, driver_attempts=0
    )
    use_case.history.classify.side_effect = lambda current: {
        "IVA-001": "new",
        "IVA-002": "reopened",
    }
    vcs = use_case.vcs
    assert isinstance(vcs, MagicMock)
    vcs.get_head_sha.return_value = "head"
    vcs.get_tree.return_value = "head-tree"
    vcs.commit_tree.return_value = Candidate("registro", "head-tree", "head")

    assert use_case.execute(request).ok is True

    assert vcs.commit_tree.call_args.kwargs["parent"] == "head"
    vcs.advance_head.assert_called_once_with("registro", expected="head")
    spec_source.write_seal.assert_not_called()


def test_check_red_reopened_scenario_that_fails_stays_pending(tmp_path: Path) -> None:
    use_case, request, event_log, _, _ = _real_check(tmp_path, _REPORT_RED, 1)
    use_case.history.classify.side_effect = lambda current: {
        "IVA-001": "reopened",
        "IVA-002": "new",
    }

    result = use_case.execute(request)

    assert result.scenario_status == {"IVA-001": "pending", "IVA-002": "pending"}
    assert _events(event_log, "lictor.scenario.reregistered.v1") == []


def test_check_red_classifies_with_the_hashes_of_the_request(tmp_path: Path) -> None:
    use_case, request, _, _, _ = _real_check(
        tmp_path, _REPORT_RED, 1, scenario_hashes={"IVA-001": "h1"}
    )

    use_case.execute(request)

    use_case.history.classify.assert_called_once_with({"IVA-001": "h1", "IVA-002": ""})


def _sealed_with_registration(
    tmp_path: Path, classes: dict[str, str]
) -> tuple[CheckRed, CheckRedRequest, MagicMock, MagicMock]:
    use_case, request, event_log, _, _ = _real_check(
        tmp_path, _REPORT_OFFENDER, 1, driver_fresh=False, driver_attempts=0
    )
    assert isinstance(use_case.history, MagicMock)
    use_case.history.classify.side_effect = lambda current: classes
    vcs = use_case.vcs
    assert isinstance(vcs, MagicMock)
    vcs.get_head_sha.return_value = "head"
    vcs.get_tree.return_value = "head-tree"
    vcs.commit_tree.return_value = Candidate("registro", "head-tree", "head")
    return use_case, request, event_log, vcs


def test_check_red_sealed_driver_registers_a_collateral_green_in_the_baseline(
    tmp_path: Path,
) -> None:
    use_case, request, event_log, vcs = _sealed_with_registration(
        tmp_path, {"IVA-001": "new", "IVA-002": "new"}
    )

    result = use_case.execute(request)

    assert result.scenario_status == {"IVA-001": "pending", "IVA-002": "green"}
    call = vcs.commit_tree.call_args
    assert call.kwargs["message"] == "test(IVA-002): verde colateral"
    assert call.kwargs["trailers"] == {
        "Scenario": ["IVA-002"],
        "Lictor-Collateral": "head",
        "Lictor-Run": "R",
    }
    assert (call.kwargs["parent"], call.kwargs["empty"]) == ("head", True)
    vcs.advance_head.assert_called_once_with("registro", expected="head")
    [green] = _events(event_log, "lictor.scenario.green.v1")
    # The code the red check found already met it: no work of the run did (0.36.0).
    assert (green.scenarioid, green.data) == (
        "IVA-002",
        {
            "commit": "registro",
            "collateral": True,
            "origin": {"kind": "before_run", "commit": "head"},
        },
    )
    assert _events(event_log, "lictor.driver.rejected.v1") == []


def test_check_red_registers_reopened_and_collateral_in_one_commit(tmp_path: Path) -> None:
    report = (
        '<testsuite><testcase name="test_iva_001"/><testcase name="test_iva_002"/>'
        '<testcase name="test_iva_003"><failure message="x"/></testcase></testsuite>'
    )
    use_case, request, event_log, _, _ = _real_check(
        tmp_path,
        report,
        1,
        driver_fresh=False,
        driver_attempts=0,
        all_scenario_ids=[ScenarioId("IVA-001"), ScenarioId("IVA-002"), ScenarioId("IVA-003")],
    )
    assert isinstance(use_case.history, MagicMock)
    use_case.history.classify.side_effect = lambda current: {
        "IVA-001": "reopened",
        "IVA-002": "new",
        "IVA-003": "new",
    }
    vcs = use_case.vcs
    assert isinstance(vcs, MagicMock)
    vcs.get_head_sha.return_value = "head"
    vcs.commit_tree.return_value = Candidate("registro", "t", "head")

    use_case.execute(request)

    vcs.commit_tree.assert_called_once()
    call = vcs.commit_tree.call_args
    assert call.kwargs["message"] == "test: registrar sin agente, 2 escenarios"
    assert call.kwargs["trailers"]["Scenario"] == ["IVA-001", "IVA-002"]
    assert [e.scenarioid for e in _events(event_log, "lictor.scenario.reregistered.v1")] == [
        "IVA-001"
    ]
    assert [e.scenarioid for e in _events(event_log, "lictor.scenario.green.v1")] == ["IVA-002"]


def test_check_red_reregistration_alone_carries_no_collateral_trailer(tmp_path: Path) -> None:
    use_case, request, _, vcs = _sealed_with_registration(
        tmp_path, {"IVA-001": "new", "IVA-002": "reopened"}
    )

    use_case.execute(request)

    assert "Lictor-Collateral" not in vcs.commit_tree.call_args.kwargs["trailers"]


_ORACLE = RedOracle(
    red_kinds=("assertion", "not_implemented"), writable=("src/",), driver=("tests/acceptance/",)
)
_PATTERN = r"^(\s*)raise NotImplementedError\b.*$"
_NONE = StubConstant(r"\1return None", "None")
_TRUE = StubConstant(r"\1return True", "True")
_ONE = StubConstant(r"\1return ONE", "un doble de Lictor", double=True)
_IMPOSTORS = Impostors(_PATTERN, (_NONE, _TRUE))
_WITH_A_DOUBLE = Impostors(_PATTERN, (_NONE, _TRUE, _ONE))
_STUB = "def general():\n    raise NotImplementedError\n"


def _case_xml(name: str, failure: str = "", step: str = "then", message: str = "m") -> str:
    """A case of the acceptance; an assertion is the driver's own, in `step`."""
    if not failure:
        return f'<testcase name="{name}"/>'
    props = [("lictor.failure", failure), ("lictor.step", step)]
    if failure == "assertion":
        props += [("lictor.frame", "tests/acceptance/test_iva.py"), ("lictor.line", "12")]
    else:
        props += [("lictor.origin", "src/iva.py"), ("lictor.frame", "tests/acceptance/test_iva.py")]
    body = "".join(f'<property name="{key}" value="{value}"/>' for key, value in props)
    fails = f'<failure message="{message}"/>'
    return f'<testcase name="{name}"><properties>{body}</properties>{fails}</testcase>'


def _target_ids(told: str | None) -> list[str] | None:
    """The scenarios a run was told to judge alone, whatever identity each carries (0.36.0)."""
    if not told:
        return None
    return [t["id"] if isinstance(t, dict) else t for t in json.loads(told)]


class _ImpostorRunner(_SuiteRunner):
    """Reports by what the clone holds (the stub or a constant) and, when the impostor of the
    interface runs over the stubs, by its mode (`interfaz-<mode>`)."""

    def __init__(self, reports: dict[str, tuple[str, int]]) -> None:
        super().__init__("", 1)
        self.reports = reports
        self.sources: list[str] = []
        self.told: list[dict[str, Any]] = []
        self.targets: list[list[str] | None] = []
        self.raw_targets: list[str | None] = []

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None = None,
        env: dict[str, str] | None = None,
    ) -> CommandOutput:
        source = (cwd / "src" / "iva.py").read_text(encoding="utf-8")
        self.sources.append(source)
        driver = (cwd / "tests" / "acceptance" / "test_iva.py").read_text(encoding="utf-8")
        assert "raise NotImplementedError" in driver, "el driver no se toca"
        raw = (env or {}).get("LICTOR_IMPOSTOR")
        if raw:
            told = json.loads(raw)
            self.told.append(told)
            key = f"interfaz-{told['mode']}"
        else:
            key = next(k for k in self.reports if k in source)
        targets = (env or {}).get("LICTOR_TARGETS")
        self.targets.append(_target_ids(targets))
        self.raw_targets.append(targets)
        if targets and f"{key} solos" in self.reports:
            key = f"{key} solos"  # what the run with the new tests alone reports
        self.report, self.code = self.reports[key]
        return super().run(cmd, cwd, timeout_s, env)


def _impostor_check(
    tmp_path: Path, reports: dict[str, tuple[str, int]], **overrides: Any
) -> tuple[CheckRed, CheckRedRequest, MagicMock, MagicMock, _ImpostorRunner]:
    use_case, request, event_log, spec_source, _ = _real_check(
        tmp_path, "", 1, **{"oracle": _ORACLE, "impostors": _IMPOSTORS, **overrides}
    )
    runner = _ImpostorRunner(reports)
    use_case.environment.runner = runner

    def export(_rev: str, dest: Path) -> None:
        (dest / "src").mkdir(parents=True)
        (dest / "src" / "iva.py").write_text(_STUB, encoding="utf-8")
        (dest / "tests" / "acceptance").mkdir(parents=True)
        (dest / "tests" / "acceptance" / "test_iva.py").write_text(
            "def stub():\n    raise NotImplementedError\n", encoding="utf-8"
        )

    assert isinstance(use_case.vcs, MagicMock)
    use_case.vcs.export_tree.side_effect = export
    return use_case, request, event_log, spec_source, runner


_RED = "".join(
    [_case_xml("test_iva_001", "not_implemented"), _case_xml("test_iva_002", "not_implemented")]
)


def _suite(*cases: str) -> str:
    return f"<testsuite>{''.join(cases)}</testsuite>"


def test_check_red_seals_a_driver_whose_new_tests_fail_with_some_impostor(tmp_path: Path) -> None:
    reports = {
        "raise NotImplementedError": (_suite(_RED), 1),
        "return None": (
            _suite(_case_xml("test_iva_001", "assertion"), _case_xml("test_iva_002")),
            1,
        ),
        "return True": (
            _suite(_case_xml("test_iva_001"), _case_xml("test_iva_002", "assertion")),
            1,
        ),
    }
    use_case, request, _, spec_source, runner = _impostor_check(tmp_path, reports)

    result = use_case.execute(request)

    assert result.ok is True
    assert runner.sources == [
        _STUB,
        _STUB.replace("raise NotImplementedError", "return None"),
        _STUB.replace("raise NotImplementedError", "return True"),
    ]
    spec_source.write_seal.assert_called_once()
    step = runner.paths[0].parent
    impostor_log = (step / "impostor-1" / "acceptance.log").read_text(encoding="utf-8")
    assert impostor_log.startswith("Comando: ")
    assert (step / "impostor-2" / "acceptance.xml").is_file()


def _caught_by_a_constant_each() -> dict[str, tuple[str, int]]:
    return {
        "raise NotImplementedError": (_suite(_RED), 1),
        "return None": (
            _suite(_case_xml("test_iva_001", "assertion"), _case_xml("test_iva_002")),
            1,
        ),
        "return True": (
            _suite(_case_xml("test_iva_001"), _case_xml("test_iva_002", "assertion")),
            1,
        ),
    }


def test_the_constants_after_the_first_run_the_new_tests_alone_when_a_witness_allows_it(
    tmp_path: Path,
) -> None:
    """The first constant runs the whole acceptance, and again with the new tests alone: each
    ended the same, so the next constants run them alone, judged by what they reported."""
    use_case, request, event_log, spec_source, runner = _impostor_check(
        tmp_path, _caught_by_a_constant_each(), targets_variable="LICTOR_TARGETS"
    )

    assert use_case.execute(request).ok is True

    alone = ["IVA-001", "IVA-002"]
    assert runner.targets == [None, None, alone, alone]  # red, whole, witness, the second
    spec_source.write_seal.assert_called_once()
    step = runner.paths[0].parent
    assert [p.parent.name for p in runner.paths[1:]] == [
        "impostor-1",
        "impostor-1-solos",
        "impostor-2",
    ]
    [measured] = _events(event_log, "lictor.driver.measured.v1")
    assert measured.data["apart"] == []
    assert measured.data["crowded"] == []
    assert (step / "impostor-1-solos" / "acceptance.xml").is_file()


def test_a_new_test_that_ends_otherwise_alone_keeps_the_constants_on_the_whole_acceptance(
    tmp_path: Path,
) -> None:
    """Alone, IVA-001 passes with the no-op where the whole acceptance caught it: it depends on
    what other tests leave, and a constant's proof has no control of its own. The rest run the
    whole acceptance, and the measure names it."""
    reports = {
        **_caught_by_a_constant_each(),
        "return None solos": (_suite(_case_xml("test_iva_001"), _case_xml("test_iva_002")), 0),
    }
    use_case, request, event_log, _, runner = _impostor_check(
        tmp_path, reports, targets_variable="LICTOR_TARGETS"
    )

    assert use_case.execute(request).ok is True

    assert runner.targets == [None, None, ["IVA-001", "IVA-002"], None]
    [measured] = _events(event_log, "lictor.driver.measured.v1")
    assert measured.data["apart"] == ["IVA-001"]


def test_a_run_alone_selects_each_test_by_the_identity_the_red_reported(tmp_path: Path) -> None:
    """0.36.0: not by the marks, which a project's `pytest_bdd_apply_tag` may leave out."""
    use_case, request, _, _, runner = _impostor_check(
        tmp_path, _caught_by_a_constant_each(), targets_variable="LICTOR_TARGETS"
    )

    assert use_case.execute(request).ok is True

    told = [json.loads(raw) for raw in runner.raw_targets if raw]
    assert told[0] == [
        {"id": "IVA-001", "classname": "", "name": "test_iva_001"},
        {"id": "IVA-002", "classname": "", "name": "test_iva_002"},
    ]


def test_a_run_alone_that_ran_more_tests_is_measured_as_crowded(tmp_path: Path) -> None:
    """encina, 0.36.0: every «alone» run ran the 17 tests and `apart: []` read as alone."""
    crowded = _suite(
        _case_xml("test_iva_001", "assertion"), _case_xml("test_iva_002"), _case_xml("test_otro")
    )
    reports = {**_caught_by_a_constant_each(), "return None solos": (crowded, 1)}
    use_case, request, event_log, _, runner = _impostor_check(
        tmp_path, reports, targets_variable="LICTOR_TARGETS"
    )

    assert use_case.execute(request).ok is True

    [measured] = _events(event_log, "lictor.driver.measured.v1")
    assert measured.data["crowded"] == [{"run": "impostor-1-solos", "told": 2, "ran": 3}]
    # Fable's review of #119: a witness that wasn't alone compared nothing, and the rest run
    # whole, as with one that told nothing.
    assert measured.data["apart"] is None
    assert runner.targets[3] is None


def test_a_test_reported_twice_in_a_run_alone_is_still_one_test(tmp_path: Path) -> None:
    """Fable's review of #119: pytest writes two cases for a test that fails in its call and
    errors in its teardown; that run was alone all the same."""
    twice = _suite(
        _case_xml("test_iva_001", "assertion"),
        _case_xml("test_iva_002"),
        _case_xml("test_iva_002", "assertion"),
    )
    reports = {**_caught_by_a_constant_each(), "return None solos": (twice, 1)}
    use_case, request, event_log, _, _ = _impostor_check(
        tmp_path, reports, targets_variable="LICTOR_TARGETS"
    )

    use_case.execute(request)

    [measured] = _events(event_log, "lictor.driver.measured.v1")
    assert measured.data["crowded"] == []


def test_a_first_constant_that_told_nothing_has_no_witness_and_the_rest_run_whole(
    tmp_path: Path,
) -> None:
    reports = {
        **_caught_by_a_constant_each(),
        "return None": ("", 2),
        "return True": (
            _suite(_case_xml("test_iva_001", "assertion"), _case_xml("test_iva_002", "assertion")),
            1,
        ),
    }
    use_case, request, event_log, _, runner = _impostor_check(
        tmp_path, reports, targets_variable="LICTOR_TARGETS"
    )

    assert use_case.execute(request).ok is True

    assert runner.targets == [None, None, None]  # red, the first constant, the second: no witness
    [measured] = _events(event_log, "lictor.driver.measured.v1")
    assert measured.data["apart"] is None


def test_a_witness_that_told_nothing_leaves_the_rest_on_the_whole_acceptance(
    tmp_path: Path,
) -> None:
    reports = {**_caught_by_a_constant_each(), "return None solos": ("", 2)}
    use_case, request, event_log, _, runner = _impostor_check(
        tmp_path, reports, targets_variable="LICTOR_TARGETS"
    )

    assert use_case.execute(request).ok is True

    assert runner.targets == [None, None, ["IVA-001", "IVA-002"], None]
    [measured] = _events(event_log, "lictor.driver.measured.v1")
    assert measured.data["apart"] is None


def test_without_a_variable_for_the_targets_every_constant_runs_the_whole_acceptance(
    tmp_path: Path,
) -> None:
    use_case, request, event_log, _, runner = _impostor_check(
        tmp_path, _caught_by_a_constant_each()
    )

    assert use_case.execute(request).ok is True

    assert runner.targets == [None, None, None]
    [measured] = _events(event_log, "lictor.driver.measured.v1")
    assert measured.data["apart"] is None


def test_the_red_signs_each_pending_then_and_the_seal_counts_those_no_constant_moved(
    tmp_path: Path,
) -> None:
    """S69: IVA-001's Then fails as at the red under every constant; IVA-002's moves with
    `True`. The fact is recorded at the seal, never judged: the driver is sealed."""
    same = _case_xml("test_iva_001", "assertion", message="assert 0 == 121")
    red = _suite(same, _case_xml("test_iva_002", "assertion"))
    reports = {
        "raise NotImplementedError": (red, 1),
        "return None": (_suite(same, _case_xml("test_iva_002", "assertion")), 1),
        "return True": (_suite(same, _case_xml("test_iva_002", "assertion", message="otro")), 1),
    }
    use_case, request, event_log, spec_source, _ = _impostor_check(tmp_path, reports)

    result = use_case.execute(request)

    assert result.ok is True
    spec_source.write_seal.assert_called_once()
    assert sorted(result.red_signs) == ["IVA-001", "IVA-002"]
    assert result.red_signs["IVA-001"] != result.red_signs["IVA-002"]
    [measured] = _events(event_log, "lictor.driver.measured.v1")
    assert measured.data["same_as_red"] == ["IVA-001"]


def test_a_red_at_a_stub_in_the_when_signs_nothing(tmp_path: Path) -> None:
    """A When that reaches a stub says the code isn't written: no Then to compare."""
    in_the_when = [
        _case_xml(name, "not_implemented", step="when") for name in ("test_iva_001", "test_iva_002")
    ]
    reports = {
        **_caught_by_a_constant_each(),
        "raise NotImplementedError": (_suite(*in_the_when), 1),
    }
    use_case, request, event_log, _, _ = _impostor_check(tmp_path, reports)

    result = use_case.execute(request)

    assert result.ok is True
    assert result.red_signs == {}
    [measured] = _events(event_log, "lictor.driver.measured.v1")
    assert measured.data["same_as_red"] == []


_PASSES = (_suite(_case_xml("test_iva_001", "assertion"), _case_xml("test_iva_002")), 1)


def test_check_red_without_an_interface_impostor_a_test_that_passes_is_rejected(
    tmp_path: Path,
) -> None:
    """A profile that can't judge what doesn't depend on the stubs rejects it, asking for nothing
    in a Given (F64)."""
    reports = {"raise NotImplementedError": (_suite(_RED), 1), "return": _PASSES}
    use_case, request, event_log, spec_source, _ = _impostor_check(tmp_path, reports)

    result = use_case.execute(request)

    assert result.ok is False
    rejection = _rejection(event_log)
    assert rejection.data["reason"] == "escenarios"
    assert rejection.data["scenarios"]["IVA-002"] == {"verdict": "to_fix", "kind": "stub_impostor"}
    error = str(rejection.data["error"])
    assert "El test test_iva_002 del escenario IVA-002 pasa aunque los stubs devuelvan" in error
    assert "este perfil no puede comprobar" in error
    assert "Dado" not in error
    spec_source.write_seal.assert_not_called()


def _via_reports(menos: str, mas: str | None = None) -> dict[str, tuple[str, int]]:
    """IVA-002 passes with every constant: the interface judges it over the stubs at None."""
    red = _iface_xml("test_iva_001", "assertion")
    return {
        "raise NotImplementedError": (_suite(_RED), 1),
        "return": _PASSES,
        "interfaz-control": (_suite(red, _iface_xml("test_iva_002", altered=0)), 1),
        "interfaz-mas": (_suite(red, mas or menos), 1),
        "interfaz-menos": (_suite(red, menos), 1),
    }


def test_check_red_a_test_that_doesn_t_depend_on_the_stubs_goes_to_the_interface(
    tmp_path: Path,
) -> None:
    caught = _iface_xml("test_iva_002", "assertion")
    use_case, request, event_log, spec_source, runner = _impostor_check(
        tmp_path, _via_reports(caught), interface_impostor=_INTERFACE
    )

    result = use_case.execute(request)

    assert result.ok is True
    spec_source.write_seal.assert_called_once()
    assert [told["mode"] for told in runner.told] == ["control", "mas", "menos"]
    stub_at_none = _STUB.replace("raise NotImplementedError", "return None")
    assert runner.sources[-3:] == [stub_at_none] * 3
    for told in runner.told:
        [(path, lines)] = told["stubs"].items()
        assert (path.endswith("/src/iva.py"), lines) == (True, [2])
    step = runner.paths[0].parent
    assert (step / "stubs-interfaz-menos" / "acceptance.xml").is_file()
    # S60: it passes with the stubs at a no-op, so what the interface proves of the code that
    # already existed leaves it sealed unchecked, never accepted as proved.
    [sealed] = _events(event_log, "lictor.driver.sealed.v1")
    assert sealed.data["stub_unchecked"] == ["IVA-002"]
    [measured] = _events(event_log, "lictor.driver.measured.v1")
    assert measured.data["stubs"]["IVA-002"] == {
        "by_constant": {"None": "pasa", "True": "pasa"},
        "outcome": "a_la_interfaz",
        "interface": "probado",
        "verdict": "sin_comprobar",
    }


def test_check_red_seals_unchecked_what_the_interface_finds_nothing_to_alter_in(
    tmp_path: Path,
) -> None:
    unaltered = _iface_xml("test_iva_002", altered=0)
    use_case, request, event_log, spec_source, _ = _impostor_check(
        tmp_path, _via_reports(unaltered), interface_impostor=_INTERFACE
    )

    assert use_case.execute(request).ok is True

    spec_source.write_seal.assert_called_once()
    [sealed] = _events(event_log, "lictor.driver.sealed.v1")
    assert sealed.data["stub_unchecked"] == ["IVA-002"]


def test_check_red_rejects_what_the_interface_finds_unchecked(tmp_path: Path) -> None:
    survives = _iface_xml("test_iva_002")
    use_case, request, event_log, spec_source, _ = _impostor_check(
        tmp_path, _via_reports(survives), interface_impostor=_INTERFACE
    )

    assert use_case.execute(request).ok is False

    error = str(_rejection(event_log).data["error"])
    assert "IVA-002 pasa aunque los stubs no estén implementados y sigue pasando" in error
    spec_source.write_seal.assert_not_called()


def test_check_red_a_test_that_passes_with_none_and_true_goes_to_the_interface(
    tmp_path: Path,
) -> None:
    """A double would catch `r in (None, True)`: that proves nothing of the test."""
    reports = {
        **_via_reports(_iface_xml("test_iva_002")),
        "return ONE": (
            _suite(_case_xml("test_iva_001", "assertion"), _case_xml("test_iva_002", "assertion")),
            1,
        ),
    }
    use_case, request, event_log, _, runner = _impostor_check(
        tmp_path, reports, impostors=_WITH_A_DOUBLE, interface_impostor=_INTERFACE
    )

    assert use_case.execute(request).ok is False

    assert [told["mode"] for told in runner.told] == ["control", "mas", "menos"]
    assert "IVA-002 pasa aunque los stubs no estén implementados" in str(
        _rejection(event_log).data["error"]
    )


def test_check_red_a_double_lets_a_test_reach_its_assertion(tmp_path: Path) -> None:
    error = _case_xml("test_iva_002", "error", message="AttributeError: 'NoneType' object")
    failing = (_suite(_case_xml("test_iva_001", "assertion"), error), 1)
    reports = {
        "raise NotImplementedError": (_suite(_RED), 1),
        "return None": failing,
        "return True": failing,
        "return ONE": (
            _suite(_case_xml("test_iva_001", "assertion"), _case_xml("test_iva_002", "assertion")),
            1,
        ),
    }
    use_case, request, _, spec_source, runner = _impostor_check(
        tmp_path, reports, impostors=_WITH_A_DOUBLE
    )

    assert use_case.execute(request).ok is True
    spec_source.write_seal.assert_called_once()
    assert runner.told == []


def test_check_red_rejects_a_test_that_never_reaches_an_assertion(tmp_path: Path) -> None:
    error = _case_xml("test_iva_002", "error", message="TypeError: cannot unpack")
    failing = (_suite(_case_xml("test_iva_001", "assertion"), error), 1)
    reports = {"raise NotImplementedError": (_suite(_RED), 1), "return": failing}
    use_case, request, event_log, _, _ = _impostor_check(
        tmp_path, reports, impostors=_WITH_A_DOUBLE
    )

    use_case.execute(request)

    error_text = str(_rejection(event_log).data["error"])
    assert (
        "El test test_iva_002 del escenario IVA-002, cuando los stubs devuelven un valor en lugar "
        "de lanzar NotImplementedError, falla, pero con error de un Entonces, en "
        "tests/acceptance/test_iva.py (devolviendo un doble de Lictor: TypeError: cannot unpack)"
    ) in error_text
    assert "tal cual, sin convertirlo" in error_text
    assert "no los trates aparte" in error_text


def test_check_red_rejects_a_test_that_checks_outside_a_then(tmp_path: Path) -> None:
    given = _case_xml("test_iva_002", "assertion", step="given", message="assert True is None")
    reports = {
        "raise NotImplementedError": (_suite(_RED), 1),
        "return None": (_suite(_case_xml("test_iva_001", "assertion"), given), 1),
        "return True": (_suite(_case_xml("test_iva_001", "assertion"), given), 1),
    }
    use_case, request, event_log, _, _ = _impostor_check(tmp_path, reports)

    use_case.execute(request)

    error = str(_rejection(event_log).data["error"])
    assert "falla por una aserción de un Dado (devolviendo None: assert True is None)" in error
    assert "guárdalo en el Cuando y compáralo en el Entonces" in error


def test_check_red_once_the_attempts_run_out_the_person_reads_the_known_limits(
    tmp_path: Path,
) -> None:
    error = _case_xml("test_iva_002", "error", message="TypeError")
    failing = (_suite(_case_xml("test_iva_001", "assertion"), error), 1)
    reports = {"raise NotImplementedError": (_suite(_RED), 1), "return": failing}
    use_case, request, _, _, _ = _impostor_check(tmp_path, reports, driver_attempts=3)

    with pytest.raises(DriverError) as raised:
        use_case.execute(request)

    assert "reescríbelo a mano" in str(raised.value)


def test_check_red_an_impostor_that_keeps_a_stub_proves_nothing(tmp_path: Path) -> None:
    reports = {"raise NotImplementedError": (_suite(_RED), 1), "return": (_suite(_RED), 1)}
    use_case, request, event_log, _, _ = _impostor_check(tmp_path, reports)

    use_case.execute(request)

    error = str(_rejection(event_log).data["error"])
    assert "No se pudo construir el impostor 'None'" in error
    assert "una sola línea" in error


def test_check_red_a_constant_whose_run_crashes_counts_for_nothing(tmp_path: Path) -> None:
    reports = {
        "raise NotImplementedError": (_suite(_RED), 1),
        "return None": ("", 2),
        "return True": (
            _suite(_case_xml("test_iva_001", "assertion"), _case_xml("test_iva_002", "assertion")),
            1,
        ),
    }
    use_case, request, _, spec_source, _ = _impostor_check(tmp_path, reports)

    assert use_case.execute(request).ok is True
    spec_source.write_seal.assert_called_once()


def test_check_red_a_constant_whose_run_doesn_t_map_counts_for_nothing(tmp_path: Path) -> None:
    reports = {
        "raise NotImplementedError": (_suite(_RED), 1),
        "return None": (_suite(_case_xml("test_iva_001", "assertion")), 1),
        "return True": (
            _suite(_case_xml("test_iva_001", "assertion"), _case_xml("test_iva_002", "assertion")),
            1,
        ),
    }
    use_case, request, _, spec_source, _ = _impostor_check(tmp_path, reports)

    assert use_case.execute(request).ok is True
    spec_source.write_seal.assert_called_once()


def test_check_red_a_file_that_isn_t_text_holds_no_stub(tmp_path: Path) -> None:
    caught = _iface_xml("test_iva_002", "assertion")
    use_case, request, _, spec_source, runner = _impostor_check(
        tmp_path, _via_reports(caught), interface_impostor=_INTERFACE
    )
    assert isinstance(use_case.vcs, MagicMock)
    export = use_case.vcs.export_tree.side_effect

    def with_a_binary(rev: str, dest: Path) -> None:
        export(rev, dest)
        (dest / "src" / "logo.bin").write_bytes(b"\xff\xfe raise NotImplementedError")

    use_case.vcs.export_tree.side_effect = with_a_binary

    assert use_case.execute(request).ok is True
    spec_source.write_seal.assert_called_once()
    for told in runner.told:
        assert [Path(path).name for path in told["stubs"]] == ["iva.py"]


def test_check_red_rejects_the_driver_when_every_constant_s_run_crashes(tmp_path: Path) -> None:
    reports = {"raise NotImplementedError": (_suite(_RED), 1), "return": ("", 2)}
    use_case, request, event_log, _, _ = _impostor_check(tmp_path, reports)

    use_case.execute(request)

    rejection = _rejection(event_log)
    assert rejection.data["reason"] == "impostor"
    assert "Ninguna ejecución con los stubs sustituidos dio resultado: con None" in str(
        rejection.data["error"]
    )


def test_check_red_runs_no_impostor_for_a_sealed_driver(tmp_path: Path) -> None:
    reports = {"raise NotImplementedError": (_suite(_RED), 1)}
    use_case, request, _, _, runner = _impostor_check(
        tmp_path, reports, driver_fresh=False, driver_attempts=0
    )

    assert use_case.execute(request).ok is True
    assert len(runner.sources) == 1


def test_check_red_rejects_a_red_that_fails_with_an_error(tmp_path: Path) -> None:
    """The phases go on for the tests still in play after a test to fix (0.33.0)."""
    error = _suite(_case_xml("test_iva_001", "error"), _case_xml("test_iva_002", "not_implemented"))
    caught = _suite(_case_xml("test_iva_001", "error"), _case_xml("test_iva_002", "assertion"))
    use_case, request, event_log, _, runner = _impostor_check(
        tmp_path, {"raise NotImplementedError": (error, 1), "return": (caught, 1)}
    )

    use_case.execute(request)

    rejection = _rejection(event_log)
    assert "no falla por un rojo válido" in str(rejection.data["error"])
    assert rejection.data["scenarios"] == {
        "IVA-001": {"verdict": "to_fix", "kind": "red_rule"},
        "IVA-002": {"verdict": "accepted", "kind": "red"},
    }
    assert len(runner.sources) == 3  # the red, and each constant for IVA-002


def test_check_red_rejects_a_fresh_driver_with_tests_of_no_scenario(tmp_path: Path) -> None:
    report = _suite(_RED, _case_xml("test_ayuda", "assertion"))
    use_case, request, event_log, spec_source, _ = _real_check(tmp_path, report, 1)

    use_case.execute(request)

    event = _rejection(event_log)
    assert event.data["reason"] == "sin_escenario"
    assert "no son de ningún escenario: test_ayuda" in str(event.data["error"])
    spec_source.write_seal.assert_not_called()


def test_check_red_a_sealed_driver_may_keep_tests_of_no_scenario(tmp_path: Path) -> None:
    report = _suite(_RED, _case_xml("test_ayuda", "assertion"))
    use_case, request, _, _, _ = _real_check(
        tmp_path, report, 1, driver_fresh=False, driver_attempts=0
    )
    assert use_case.execute(request).ok is True


def test_check_red_impostors_never_touch_the_driver_even_inside_writable(tmp_path: Path) -> None:
    """The configuration keeps them apart; the impostor doesn't rely on it."""
    reports = {
        "raise NotImplementedError": (_suite(_RED), 1),
        "return": (_suite(_case_xml("test_iva_001", "assertion"), _case_xml("test_iva_002")), 1),
    }
    nested = RedOracle(
        _ORACLE.red_kinds, writable=("src/", "tests/"), driver=("tests/acceptance/",)
    )
    use_case, request, _, _, runner = _impostor_check(tmp_path, reports, oracle=nested)

    use_case.execute(request)

    assert len(runner.sources) == 3, "el driver intacto en cada impostor"


_FILES = dict.fromkeys(("IVA-001", "IVA-002"), "features/iva.feature")


def _linked_xml(name: str, sid: str, feature: str, failure: str = "") -> str:
    props = f'<property name="lictor.scenario" value="{sid}"/>'
    props += f'<property name="lictor.feature" value="{feature}"/>'
    if failure:
        props += f'<property name="lictor.failure" value="{failure}"/>'
        props += '<property name="lictor.origin" value="src/iva.py"/>'
        props += '<property name="lictor.frame" value="tests/acceptance/test_iva.py"/>'
        props += '<property name="lictor.step" value="then"/>'
    verdict = '<failure message="m"/>' if failure else ""
    return f'<testcase name="{name}"><properties>{props}</properties>{verdict}</testcase>'


def test_check_red_rejects_a_scenario_executed_from_another_file(tmp_path: Path) -> None:
    """Before the seal the driver may write a copy of the feature under another name."""
    report = _suite(
        _linked_xml("test_a", "IVA-001", "features/copia.txt", "not_implemented"),
        _linked_xml("test_b", "IVA-002", "features/iva.feature", "not_implemented"),
    )
    use_case, request, event_log, spec_source, _ = _real_check(
        tmp_path, report, 1, link="scenario", scenario_files=_FILES
    )

    result = use_case.execute(request)

    assert result.ok is False
    assert "desde features/copia.txt, no desde features/iva.feature" in (result.last_error or "")
    assert _rejection(event_log).data["reason"] == "mapeo"
    spec_source.write_seal.assert_not_called()


def test_d11_m4_a_test_that_executes_no_scenario_is_named_in_the_rejection_and_its_file(
    tmp_path: Path,
) -> None:
    """d11 and M4 of phase 2: IVA-002 has a test that executes no scenario. The rejection, its
    event and the file of its full error name the scenario no test executes, so the driver's next
    attempt hears it (`test_graph.py` carries `last_error` to that call)."""
    report = _suite(
        _linked_xml("test_iva_001", "IVA-001", "features/iva.feature", "not_implemented"),
        '<testcase name="test_otro"><failure message="NotImplementedError"/></testcase>',
    )
    use_case, request, event_log, spec_source, _ = _real_check(
        tmp_path, report, 1, link="scenario", scenario_files=_FILES
    )

    result = use_case.execute(request)

    missing = "Ningún test ejecuta el escenario 'IVA-002'"
    assert result.ok is False
    assert missing in (result.last_error or "")
    event = _rejection(event_log)
    assert (event.data["attempt"], event.data["reason"]) == (1, "mapeo")
    assert missing in str(event.data["error"])
    assert missing in (tmp_path / str(event.data["error_path"])).read_text(encoding="utf-8")
    spec_source.write_seal.assert_not_called()


def test_check_red_impostors_map_by_the_scenario_s_own_file(tmp_path: Path) -> None:
    def suite(first: str, second: str) -> tuple[str, int]:
        return (
            _suite(
                _linked_xml("test_a", "IVA-001", "features/iva.feature", first),
                _linked_xml("test_b", "IVA-002", "features/iva.feature", second),
            ),
            1,
        )

    reports = {
        "raise NotImplementedError": suite("not_implemented", "not_implemented"),
        "return None": suite("assertion", ""),
        "return True": suite("", "assertion"),
    }
    use_case, request, _, spec_source, _ = _impostor_check(
        tmp_path, reports, link="scenario", scenario_files=_FILES
    )

    assert use_case.execute(request).ok is True
    spec_source.write_seal.assert_called_once()


_REPORT_GREEN = (
    '<testsuite><testcase name="test_iva_001"/><testcase name="test_iva_002"/></testsuite>'
)


@pytest.mark.parametrize("report", [_REPORT_RED, _REPORT_OFFENDER, _REPORT_GREEN])
@pytest.mark.parametrize("cls", ["green", "new", "reopened"])
def test_check_red_with_a_fresh_driver_never_commits_a_registration(
    tmp_path: Path, report: str, cls: str
) -> None:
    """Nothing turns green inside the red check before the seal: the branch moves to the driver."""
    use_case, request, event_log, _, _ = _real_check(tmp_path, report, 1, tree="driver-tree")
    assert isinstance(use_case.history, MagicMock)
    use_case.history.classify.side_effect = lambda current: dict.fromkeys(current, cls)
    vcs = use_case.vcs
    assert isinstance(vcs, MagicMock)
    vcs.commit_tree.return_value = Candidate("driver", "driver-tree", "head")

    with contextlib.suppress(DriverError):
        use_case.execute(request)

    for call in vcs.commit_tree.call_args_list:
        assert call.kwargs["message"] == DRIVER_COMMIT_MESSAGE
        assert call.kwargs.get("empty") is False
    for call in vcs.advance_head.call_args_list:
        assert call.args == ("driver",)
    assert _events(event_log, "lictor.scenario.reregistered.v1") == []
    assert _events(event_log, "lictor.scenario.green.v1") == []


_PATH_HACK = 'sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))'


def test_check_red_rejects_a_fresh_driver_with_a_banned_line_before_running_it(
    tmp_path: Path,
) -> None:
    use_case, request, event_log, spec_source, runner = _real_check(
        tmp_path, _REPORT_RED, 1, tree="driver-tree", banned_patterns=(r"\bsys\.path\b",)
    )
    vcs = use_case.vcs
    assert isinstance(vcs, MagicMock)
    vcs.added_lines.return_value = [_PATH_HACK, "from romanos.cli import main  # noqa: E402"]

    result = use_case.execute(request)

    assert (result.ok, result.failed_at) == (False, "L0-supresiones")
    event = _rejection(event_log)
    assert event.data["reason"] == "L0-supresiones"
    assert r"\bsys\.path\b" in str(event.data["error"])
    vcs.added_lines.assert_called_once_with("driver-tree")
    assert runner.paths == []
    spec_source.write_seal.assert_not_called()
    vcs.commit_tree.assert_not_called()


def test_check_red_rejects_a_suppression_the_fresh_driver_adds(tmp_path: Path) -> None:
    use_case, request, event_log, _, _ = _real_check(
        tmp_path, _REPORT_RED, 1, tree="driver-tree", suppressions=("# noqa",)
    )
    assert isinstance(use_case.vcs, MagicMock)
    use_case.vcs.added_lines.return_value = ["from romanos.cli import main  # noqa: E402"]

    use_case.execute(request)

    assert "# noqa" in str(_rejection(event_log).data["error"])


def test_check_red_on_the_last_attempt_a_banned_line_stops_the_run(tmp_path: Path) -> None:
    use_case, request, _, _, _ = _real_check(
        tmp_path,
        _REPORT_RED,
        1,
        tree="driver-tree",
        banned_patterns=(r"\bsys\.path\b",),
        driver_attempts=3,
    )
    assert isinstance(use_case.vcs, MagicMock)
    use_case.vcs.added_lines.return_value = [_PATH_HACK]

    with pytest.raises(DriverError, match="L0-supresiones"):
        use_case.execute(request)


def test_check_red_never_judges_the_lines_of_a_sealed_driver(tmp_path: Path) -> None:
    use_case, request, _, _, _ = _real_check(
        tmp_path,
        _REPORT_RED,
        1,
        driver_fresh=False,
        driver_attempts=0,
        banned_patterns=(r"\bsys\.path\b",),
    )
    assert isinstance(use_case.vcs, MagicMock)
    use_case.vcs.added_lines.return_value = [_PATH_HACK]

    use_case.execute(request)

    use_case.vcs.added_lines.assert_not_called()


# The impostor of the interface (ADR-0011): a new scenario that passes with a fresh driver.
_INTERFACE = InterfaceImpostor("LICTOR_IMPOSTOR", "control", ("mas", "menos"))


def _iface_xml(
    name: str, failure: str = "", calls: int = 1, altered: int = 1, frame: str = ""
) -> str:
    """A test that calls the interface, and fails if it does, in its Then."""
    props = [
        ("lictor.interface.calls", str(calls)),
        ("lictor.interface.calls.then", str(calls)),
        ("lictor.interface.altered", str(altered)),
        ("lictor.interface.altered.then", str(altered)),
    ]
    if failure:
        props += [("lictor.failure", failure), ("lictor.frame", frame or "tests/acceptance/t.py")]
        props += [("lictor.step", "then")]
    body = "".join(f'<property name="{key}" value="{value}"/>' for key, value in props)
    fails = '<failure message="m"/>' if failure else ""
    return f'<testcase name="{name}"><properties>{body}</properties>{fails}</testcase>'


_IFACE_RED = _suite(_iface_xml("test_iva_001", "assertion"), _iface_xml("test_iva_002"))
_IFACE_CONTROL = _IFACE_RED
_IFACE_CAUGHT = _suite(
    _iface_xml("test_iva_001", "assertion"), _iface_xml("test_iva_002", "assertion")
)


class _InterfaceRunner(_SuiteRunner):
    """Reports by the mode the impostor's variable gives, or as the red without it."""

    def __init__(self, reports: dict[str, tuple[str, int]]) -> None:
        super().__init__("", 1)
        self.reports = reports
        self.told: list[dict[str, Any] | None] = []

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None = None,
        env: dict[str, str] | None = None,
    ) -> CommandOutput:
        raw = (env or {}).get("LICTOR_IMPOSTOR")
        told = json.loads(raw) if raw else None
        self.told.append(told)
        self.report, self.code = self.reports[told["mode"] if told else "red"]
        return super().run(cmd, cwd, timeout_s, env)


def _interface_check(
    tmp_path: Path, reports: dict[str, tuple[str, int]], **overrides: Any
) -> tuple[CheckRed, CheckRedRequest, MagicMock, MagicMock, _InterfaceRunner, MagicMock]:
    fields: dict[str, Any] = {
        "oracle": _ORACLE,
        "interface_impostor": _INTERFACE,
        "tree": "driver-tree",
        **overrides,
    }
    use_case, request, event_log, spec_source, _ = _real_check(tmp_path, "", 1, **fields)
    runner = _InterfaceRunner(reports)
    use_case.environment.runner = runner
    vcs = use_case.vcs
    assert isinstance(vcs, MagicMock)
    vcs.commit_tree.side_effect = [
        Candidate("driver", "driver-tree", "head"),
        Candidate("registro", "driver-tree", "driver"),
    ]
    return use_case, request, event_log, spec_source, runner, vcs


def _proved_reports() -> dict[str, tuple[str, int]]:
    return {
        "red": (_IFACE_RED, 1),
        "control": (_IFACE_CONTROL, 1),
        "mas": (_IFACE_CAUGHT, 1),
        "menos": (_IFACE_CAUGHT, 1),
    }


def test_check_red_a_new_scenario_the_code_already_met_is_a_proved_collateral(
    tmp_path: Path,
) -> None:
    use_case, request, event_log, spec_source, runner, vcs = _interface_check(
        tmp_path, _proved_reports()
    )

    result = use_case.execute(request)

    assert result.ok is True
    assert result.scenario_status == {"IVA-001": "pending", "IVA-002": "green"}
    assert [t["mode"] if t else None for t in runner.told] == [None, "control", "mas", "menos"]
    spec_source.write_seal.assert_called_once()
    registration = vcs.commit_tree.call_args_list[1]
    assert registration.kwargs["message"] == "test(IVA-002): ya se cumplía"
    assert registration.kwargs["trailers"] == {
        "Scenario": ["IVA-002"],
        "Lictor-Collateral": "driver",
        "Lictor-Proof": "interfaz",
        "Lictor-Run": "R",
    }
    assert (registration.kwargs["parent"], registration.kwargs["empty"]) == ("driver", True)
    vcs.advance_head.assert_called_once_with("registro", expected="head")
    [green] = _events(event_log, "lictor.scenario.green.v1")
    assert (green.scenarioid, green.data) == (
        "IVA-002",
        {
            "commit": "registro",
            "collateral": True,
            "proof": "interface",
            "origin": {"kind": "before_run", "commit": "driver"},
        },
    )
    [sealed] = _events(event_log, "lictor.driver.sealed.v1")
    assert sealed.data["already_met"] == ["IVA-002"]
    assert sealed.data["stub_impostors"] is None
    step = runner.paths[0].parent
    for mode in ("control", "mas", "menos"):
        log = (step / f"interfaz-{mode}" / "acceptance.log").read_text(encoding="utf-8")
        assert log.startswith("Comando: ")


_PEOPLE = CommandControl(id="people", level="L2", run="people {out}", report="junit")
_WAITING = WaitingTest("IVA-002", "people", "tests.people", "test_p")


class _PersonRunner(_InterfaceRunner):
    """The interface's reports, and a person's test of IVA-002 in its own control: it skips with
    its mark until IVA-002 is due, then passes or fails as `passes` says (ADR-0026)."""

    def __init__(self, reports: dict[str, tuple[str, int]], *, passes: bool) -> None:
        super().__init__(reports)
        self.passes = passes
        self.due: list[str] = []

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None = None,
        env: dict[str, str] | None = None,
    ) -> CommandOutput:
        if cmd[0] != "people":
            return super().run(cmd, cwd, timeout_s, env)
        due = (env or {}).get(DUE_VARIABLE, "")
        self.due.append(due)
        if "IVA-002" not in due.split():
            body = '<skipped type="pytest.skip" message="lictor: espera a IVA-002"/>'
        else:
            body = "" if self.passes else '<failure message="no"/>'
        case = f'<testcase classname="tests.people" name="test_p">{body}</testcase>'
        Path(cmd[-1]).write_text(_suite(case), encoding="utf-8")
        failed = "IVA-002" in due.split() and not self.passes
        return CommandOutput(returncode=1 if failed else 0, stdout="", stderr="")


def _already_met_waited(
    tmp_path: Path, *, passes: bool
) -> tuple[CheckRed, CheckRedRequest, MagicMock, _PersonRunner, MagicMock]:
    use_case, request, event_log, _, _, vcs = _interface_check(
        tmp_path,
        _proved_reports(),
        controls=[_PEOPLE],
        waits=WaitRules.of([], ["IVA-001", "IVA-002"]),
        person_waits=(_WAITING,),
    )
    runner = _PersonRunner(_proved_reports(), passes=passes)
    use_case.environment.runner = runner
    return use_case, request, event_log, runner, vcs


def test_check_red_an_already_met_scenario_a_persons_test_fails_with_stays_pending(
    tmp_path: Path,
) -> None:
    """ADR-0026, point 3: its test ran before nobody implemented it; it holds, without a
    rejection of the driver, and its implementer gets it."""
    use_case, request, event_log, runner, vcs = _already_met_waited(tmp_path, passes=False)

    result = use_case.execute(request)

    assert result.ok is True
    assert result.scenario_status == {"IVA-001": "pending", "IVA-002": "pending"}
    assert result.held == {"IVA-002": "falla"}
    assert runner.due == ["", "IVA-002"], "the driver's controls, then the second run"
    vcs.commit_tree.assert_called_once()
    assert _events(event_log, "lictor.scenario.green.v1") == []
    [sealed] = _events(event_log, "lictor.driver.sealed.v1")
    assert sealed.data["already_met"] == []
    assert sealed.data["waited"]["held"] == {"IVA-002": "falla"}
    assert sealed.data["waited"]["candidates"] == ["IVA-002"]


def test_check_red_an_already_met_scenario_a_persons_test_passes_with_is_green(
    tmp_path: Path,
) -> None:
    use_case, request, event_log, runner, _ = _already_met_waited(tmp_path, passes=True)

    result = use_case.execute(request)

    assert result.scenario_status == {"IVA-001": "pending", "IVA-002": "green"}
    assert result.held == {}
    assert runner.due == ["", "IVA-002"]
    [sealed] = _events(event_log, "lictor.driver.sealed.v1")
    assert sealed.data["already_met"] == ["IVA-002"]
    assert sealed.data["waited"] == {
        "candidates": ["IVA-002"],
        "due_hash": WaitRules.of([], ["IVA-001", "IVA-002"]).proving_with(["IVA-002"]).hash,
        "held": {},
        "passes": 1,
        "evidence": sealed.data["waited"]["evidence"],
    }


def test_check_red_tells_the_impostor_where_the_boundary_lies_in_each_clone(
    tmp_path: Path,
) -> None:
    use_case, request, _, _, runner, _ = _interface_check(tmp_path, _proved_reports())

    use_case.execute(request)

    told = [t for t in runner.told if t is not None]
    for entry in told:
        [writable], [driver] = entry["writable"], entry["driver"]
        assert Path(writable).name == "src"
        assert Path(driver).parts[-2:] == ("tests", "acceptance")
        assert Path(writable).parent == Path(driver).parent.parent
    assert len({entry["writable"][0] for entry in told}) == len(told), "un clon por modo"


def test_check_red_a_new_test_that_survives_an_alteration_is_another_try(tmp_path: Path) -> None:
    reports = {**_proved_reports(), "menos": (_IFACE_RED, 1)}
    use_case, request, event_log, spec_source, _, vcs = _interface_check(tmp_path, reports)

    result = use_case.execute(request)

    assert result.ok is False
    rejection = _rejection(event_log)
    assert (rejection.data["reason"], rejection.data["final"]) == ("escenarios", False)
    assert rejection.data["scenarios"]["IVA-002"] == {
        "verdict": "to_fix",
        "kind": "interface_fixable",
    }
    error = str(rejection.data["error"])
    assert "sigue pasando cuando la interfaz devuelve otro valor (modo menos)" in error
    assert "lictor register" not in error
    spec_source.write_seal.assert_not_called()
    vcs.advance_head.assert_not_called()
    assert _events(event_log, "lictor.scenario.green.v1") == []


def test_check_red_a_surviving_test_on_the_last_attempt_stops(tmp_path: Path) -> None:
    reports = {**_proved_reports(), "mas": (_IFACE_RED, 1)}
    use_case, request, event_log, _, _, _ = _interface_check(
        tmp_path, reports, driver_attempts=3, max_driver_attempts=3
    )

    with pytest.raises(DriverError, match="tras 3 intentos") as raised:
        use_case.execute(request)

    message = str(raised.value)
    assert "IVA-002: su test no comprueba lo que devuelve la interfaz" in message
    assert "lictor register" not in message
    assert _rejection(event_log).data["final"] is True


def test_check_red_what_no_retry_can_change_is_sealed_for_a_person(tmp_path: Path) -> None:
    """The interface returns an object the impostor can't alter: the agent can't change that, so
    it costs no attempt (0.33.0). The driver is sealed without it, and a person decides it."""
    untouched = _suite(
        _iface_xml("test_iva_001", "assertion"), _iface_xml("test_iva_002", altered=0)
    )
    reports = {**_proved_reports(), "mas": (untouched, 1), "menos": (untouched, 1)}
    use_case, request, event_log, spec_source, _, _ = _interface_check(tmp_path, reports)

    result = use_case.execute(request)

    assert result.ok is True
    assert result.to_assert == ("IVA-002",)
    assert result.scenario_status == {"IVA-001": "pending", "IVA-002": "pending"}
    spec_source.write_seal.assert_called_once()
    [sealed] = _events(event_log, "lictor.driver.sealed.v1")
    assert sealed.data["scenarios"]["IVA-002"] == {
        "verdict": "to_assert",
        "kind": "interface_final:sin_alterar",
    }
    assert sealed.data["already_met"] == []
    assert _events(event_log, "lictor.scenario.green.v1") == []
    [told] = tmp_path.rglob("to_assert.txt")
    text = told.read_text(encoding="utf-8")
    assert "Este test no lo cambies" in text
    assert "Lictor no pudo comprobar IVA-002: lo que la interfaz les devuelve" in text
    assert "lictor register" not in text


def test_check_red_a_command_only_a_runner_invokes_is_sealed_for_a_person(
    tmp_path: Path,
) -> None:
    """Through a library the impostor alters nothing: the agent can't change that either."""
    runner_call = (
        '<testcase name="test_iva_002"><properties>'
        '<property name="lictor.interface.calls" value="0"/>'
        '<property name="lictor.interface.via" value="3"/>'
        '<property name="lictor.interface.via.when" value="3"/>'
        '<property name="lictor.interface.entry.when" value="typer.testing"/>'
        "</properties></testcase>"
    )
    control = _suite(_iface_xml("test_iva_001", "assertion"), runner_call)
    reports = {**_proved_reports(), "control": (control, 1)}
    use_case, request, event_log, spec_source, _, _ = _interface_check(tmp_path, reports)

    result = use_case.execute(request)

    assert result.to_assert == ("IVA-002",)
    [sealed] = _events(event_log, "lictor.driver.sealed.v1")
    assert sealed.data["scenarios"]["IVA-002"]["kind"] == "interface_final:a_traves"
    [told] = tmp_path.rglob("to_assert.txt")
    text = told.read_text(encoding="utf-8")
    assert "Lictor no pudo comprobar IVA-002, a través de typer.testing:" in text
    assert "no llama a la interfaz" not in text
    spec_source.write_seal.assert_called_once()


def test_check_red_a_test_that_leaves_the_process_is_sealed_with_what_was_seen(
    tmp_path: Path,
) -> None:
    """0.39.0 (ADR-0031): no retry, no proof; the note names the services Lictor doesn't start."""
    listed = "[[&quot;when&quot;, &quot;connect&quot;, &quot;127.0.0.1:41233&quot;]]"
    leaves = (
        '<testcase name="test_iva_002"><properties>'
        '<property name="lictor.interface.calls" value="0"/>'
        f'<property name="lictor.interface.left" value="{listed}"/>'
        "</properties></testcase>"
    )
    control = _suite(_iface_xml("test_iva_001", "assertion"), leaves)
    reports = {**_proved_reports(), "control": (control, 1)}
    use_case, request, event_log, _, _, _ = _interface_check(tmp_path, reports)
    real = use_case.interface.prove

    def prove(*args: Any) -> Any:
        use_case.interface.service_uses.append(ServiceUse("instancia", probes=2))
        return real(*args)

    with patch.object(use_case.interface, "prove", prove):
        result = use_case.execute(request)

    assert result.to_assert == ("IVA-002",)
    [sealed] = _events(event_log, "lictor.driver.sealed.v1")
    kind = sealed.data["scenarios"]["IVA-002"]["kind"]
    assert kind == "interface_final:fuera_del_proceso"
    [told] = tmp_path.rglob("to_assert.txt")
    text = told.read_text(encoding="utf-8")
    assert "Este test no lo cambies" in text
    assert "(se conectó a 127.0.0.1:41233)" in text
    assert "La aceptación usa el servicio de fuera 'instancia', que Lictor no arranca." in text


@pytest.mark.parametrize(
    ("place", "told"),
    [
        ("127.0.0.1:{port}", "(se conectó a 127.0.0.1:{port} (el servicio `db`))"),
        ("192.168.1.7:{port}", "(se conectó a 192.168.1.7:{port})"),
    ],
    ids=["its-port", "another-machine"],
)
def test_check_red_a_connection_to_a_port_lictor_gave_names_its_service(
    tmp_path: Path, place: str, told: str
) -> None:
    """0.39.0 (ADR-0031): the port is the one the service had in the run that saw the test."""

    class _Opens(_InterfaceRunner):
        def run(
            self,
            cmd: Sequence[str],
            cwd: Path,
            timeout_s: int | None = None,
            env: dict[str, str] | None = None,
        ) -> CommandOutput:
            if json.loads((env or {}).get("LICTOR_IMPOSTOR", "{}")).get("mode") != "control":
                return super().run(cmd, cwd, timeout_s, env)
            port = (env or {})["LICTOR_SERVICE_DB_PORT_SQL"]
            ports.append(port)
            listed = html.escape(json.dumps([["when", "connect", place.format(port=port)]]))
            leaves = (
                '<testcase name="test_iva_002"><properties>'
                f'<property name="lictor.interface.left" value="{listed}"/>'
                "</properties></testcase>"
            )
            control = _suite(_iface_xml("test_iva_001", "assertion"), leaves)
            self.reports = {**self.reports, "control": (control, 1)}
            return super().run(cmd, cwd, timeout_s, env)

    ports: list[str] = []
    use_case, request, _, _, _, _ = _interface_check(
        tmp_path, _proved_reports(), acceptance_needs=("db",)
    )
    environment = use_case.environment
    served = ServiceHosting((replace(_DB, ports=("sql",)),), FakeServiceHost())
    environment.spec = replace(environment.spec, services=served)
    environment.runner = _ServedRunner(_Opens(_proved_reports()), lambda _number: None)

    result = use_case.execute(request)

    assert result.to_assert == ("IVA-002",)
    [kept] = tmp_path.rglob("to_assert.txt")
    [port] = ports
    assert told.format(port=port) in kept.read_text(encoding="utf-8")


def test_check_red_an_impostor_run_that_crashed_proves_nothing(tmp_path: Path) -> None:
    """A run of the impostor that told nothing is the whole driver's problem, not a test's: a
    retry may fix it, and no test goes to a person for it (0.33.0)."""
    reports = {**_proved_reports(), "mas": ("", 2)}
    use_case, request, event_log, spec_source, _, _ = _interface_check(tmp_path, reports)

    result = use_case.execute(request)

    assert result.ok is False
    assert "con el modo mas del impostor no dejó un informe válido" in (result.last_error or "")
    assert _rejection(event_log).data["reason"] == "impostor"
    spec_source.write_seal.assert_not_called()


def test_check_red_an_impostor_run_that_doesn_t_map_proves_nothing(tmp_path: Path) -> None:
    lost = _suite(_iface_xml("test_iva_001", "assertion"), _iface_xml("test_otro", "assertion"))
    reports = {**_proved_reports(), "control": (lost, 1)}
    use_case, request, _, _, _, _ = _interface_check(tmp_path, reports)

    result = use_case.execute(request)

    assert result.failed_at == "impostor"
    assert "no se pudo emparejar" in (result.last_error or "")


def test_check_red_proves_nothing_unless_every_scenario_is_proved(tmp_path: Path) -> None:
    """Once sealed, the next red would register an unproved one as a collateral: no half seal."""
    red = _suite(_iface_xml("test_iva_001"), _iface_xml("test_iva_002"))
    half = _suite(_iface_xml("test_iva_001", "assertion"), _iface_xml("test_iva_002"))
    reports = {"red": (red, 0), "control": (red, 0), "mas": (half, 1), "menos": (half, 1)}
    use_case, request, event_log, spec_source, _, vcs = _interface_check(tmp_path, reports)

    result = use_case.execute(request)

    assert result.ok is False
    error = str(_rejection(event_log).data["error"])
    assert "IVA-002" in error
    assert "IVA-001" not in error
    spec_source.write_seal.assert_not_called()
    assert vcs.commit_tree.call_count == 1  # the driver's candidate, and no registration


def test_check_red_a_reopened_scenario_never_runs_the_impostor(tmp_path: Path) -> None:
    use_case, request, _, _, runner, _ = _interface_check(tmp_path, _proved_reports())
    assert isinstance(use_case.history, MagicMock)
    use_case.history.classify.side_effect = lambda current: {
        "IVA-001": "new",
        "IVA-002": "reopened",
    }

    result = use_case.execute(request)

    assert result.to_assert == ("IVA-002",)
    assert runner.told == [None]


def test_check_red_a_sealed_driver_never_runs_the_impostor(tmp_path: Path) -> None:
    use_case, request, event_log, _, runner, vcs = _interface_check(
        tmp_path, _proved_reports(), driver_fresh=False, driver_attempts=0, tree=None
    )
    vcs.commit_tree.side_effect = None
    vcs.commit_tree.return_value = Candidate("registro", "tree", "head")

    assert use_case.execute(request).ok is True

    assert runner.told == [None]
    [green] = _events(event_log, "lictor.scenario.green.v1")
    assert "proof" not in green.data


def test_check_red_tampering_during_an_impostor_run_is_a_recorded_rejection(
    tmp_path: Path,
) -> None:
    use_case, request, event_log, spec_source, runner, _ = _interface_check(
        tmp_path, _proved_reports()
    )
    state = tmp_path / ".lictor" / "seal.json"
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text("{}", encoding="utf-8")

    def tamper() -> None:
        if len(runner.told) == 2:  # the control run is about to report
            state.write_text('{"forjado": true}', encoding="utf-8")

    runner.on_run = tamper

    result = use_case.execute(request)

    assert result.ok is False
    assert _rejection(event_log).data["reason"] == "L0-estado"
    spec_source.write_seal.assert_not_called()


def test_check_red_a_profile_without_the_impostor_runs_nothing_more(tmp_path: Path) -> None:
    use_case, request, _, _, runner, _ = _interface_check(
        tmp_path, _proved_reports(), interface_impostor=None
    )

    result = use_case.execute(request)

    assert result.ok is True
    assert result.to_assert == ("IVA-002",)
    assert runner.told == [None]
    [told] = tmp_path.rglob("to_assert.txt")
    assert "este perfil no puede comprobar" in told.read_text(encoding="utf-8")


def _without_stubs(dest: Path) -> None:
    (dest / "src").mkdir(parents=True)
    (dest / "src" / "iva.py").write_text("def general():\n    return 21\n", encoding="utf-8")


def test_check_red_stub_impostors_with_no_stub_run_nothing_and_say_so(tmp_path: Path) -> None:
    """In a project with code there is nothing to replace: the count says so (ADR-0011, 7)."""
    red = _suite(_iface_xml("test_iva_001", "assertion"), _iface_xml("test_iva_002", "assertion"))
    use_case, request, event_log, spec_source, runner, vcs = _interface_check(
        tmp_path, {"red": (red, 1)}, impostors=_IMPOSTORS
    )
    vcs.export_tree.side_effect = lambda _rev, dest: _without_stubs(dest)

    assert use_case.execute(request).ok is True

    assert runner.told == [None]
    spec_source.write_seal.assert_called_once()
    [sealed] = _events(event_log, "lictor.driver.sealed.v1")
    assert sealed.data["stub_impostors"] == 0


def test_check_red_counts_the_stubs_the_impostors_replaced(tmp_path: Path) -> None:
    reports = {
        "raise NotImplementedError": (_suite(_RED), 1),
        "return None": (
            _suite(_case_xml("test_iva_001", "assertion"), _case_xml("test_iva_002", "assertion")),
            1,
        ),
        "return True": (
            _suite(_case_xml("test_iva_001", "assertion"), _case_xml("test_iva_002", "assertion")),
            1,
        ),
    }
    use_case, request, event_log, _, _ = _impostor_check(tmp_path, reports)

    assert use_case.execute(request).ok is True

    [sealed] = _events(event_log, "lictor.driver.sealed.v1")
    assert sealed.data["stub_impostors"] == 1


def test_check_red_a_stub_failure_with_no_stub_to_replace_is_refused(tmp_path: Path) -> None:
    red = _suite(
        _case_xml("test_iva_001", "not_implemented"), _case_xml("test_iva_002", "assertion")
    )
    use_case, request, event_log, _, runner, vcs = _interface_check(
        tmp_path, {"red": (red, 1)}, impostors=_IMPOSTORS
    )
    vcs.export_tree.side_effect = lambda _rev, dest: _without_stubs(dest)

    result = use_case.execute(request)

    assert result.ok is False
    rejection = _rejection(event_log)
    assert rejection.data["reason"] == "escenarios"
    assert rejection.data["scenarios"]["IVA-001"] == {"verdict": "to_fix", "kind": "kept_stub"}
    assert "no hay ningún stub que sustituir" in str(rejection.data["error"])
    assert runner.told == [None]


def _stepped_xml(name: str, failure: str = "", step: str = "", **counts: int) -> str:
    """A case with the impostor's counts by step (`calls_then=1`) and the step it failed in."""
    props = [(f"lictor.interface.{key.replace('_', '.')}", str(n)) for key, n in counts.items()]
    for total in ("calls", "altered"):
        props.append(
            (
                f"lictor.interface.{total}",
                str(sum(counts.get(f"{total}_{step}", 0) for step in ("given", "when", "then"))),
            )
        )
    if failure:
        props += [
            ("lictor.failure", failure),
            ("lictor.frame", "tests/acceptance/t.py"),
            ("lictor.step", step),
        ]
    body = "".join(f'<property name="{key}" value="{value}"/>' for key, value in props)
    fails = '<failure message="m"/>' if failure else ""
    return f'<testcase name="{name}"><properties>{body}</properties>{fails}</testcase>'


def _measured_reports(menos: str) -> dict[str, tuple[str, int]]:
    red = _stepped_xml("test_iva_001", "assertion", "then")
    control = _stepped_xml("test_iva_002", calls_given=1, calls_then=1)
    caught = _stepped_xml("test_iva_002", "assertion", "then", calls_then=1, altered_then=1)
    return {
        "red": (_suite(red, _stepped_xml("test_iva_002")), 1),
        "control": (_suite(red, control), 1),
        "mas": (_suite(red, caught), 1),
        "menos": (_suite(red, menos), 1),
    }


def test_check_red_measures_what_the_interface_proved_of_a_scenario(tmp_path: Path) -> None:
    caught = _stepped_xml("test_iva_002", "impostor", "when", calls_when=1, altered_when=1)
    use_case, request, event_log, _, _, _ = _interface_check(tmp_path, _measured_reports(caught))

    assert use_case.execute(request).ok is True

    [measured] = _events(event_log, "lictor.driver.measured.v1")
    types = [call.args[0].type for call in event_log.append.call_args_list]
    assert types.index("lictor.driver.measured.v1") < types.index("lictor.driver.sealed.v1")
    assert measured.data["red"] == {
        "IVA-001": {"step": "then", "caught": "entonces", "status": "failure"}
    }
    found = measured.data["interface"]["IVA-002"]
    assert found["outcome"] == "probado"
    assert found["calls"] == {"given": 1, "when": 0, "then": 1, "outside": 0}
    assert found["failed_step"] == {"mas": "then", "menos": "when"}
    assert found["altered"]["menos"] == {"given": 0, "when": 1, "then": 0, "outside": 0}
    assert measured.data["stubs"] is None


def test_check_red_measures_a_driver_it_rejects_before_rejecting_it(tmp_path: Path) -> None:
    """The test checks the result in its When: caught, but not where a Then would catch it."""
    in_the_when = _stepped_xml("test_iva_002", "assertion", "when", calls_when=1, altered_when=1)
    red = _stepped_xml("test_iva_001", "assertion", "then")
    reports = {**_measured_reports(in_the_when), "mas": (_suite(red, in_the_when), 1)}
    use_case, request, event_log, _, _, _ = _interface_check(tmp_path, reports)

    assert use_case.execute(request).ok is False

    [measured] = _events(event_log, "lictor.driver.measured.v1")
    rejection = _rejection(event_log)
    assert measured.data["step"] == rejection.data["evidence"]["path"]
    found = measured.data["interface"]["IVA-002"]
    assert found["outcome"] == "fuera_del_entonces"
    assert found["failed_step"] == {"mas": "when", "menos": "when"}
    assert (rejection.data["reason"], rejection.data["final"]) == ("escenarios", False)
    error = str(rejection.data["error"])
    assert "falla, pero por una aserción de un Cuando (modo mas: m), no de un Entonces" in error
    assert "compáralo en el Entonces" in error


def _mixed_reports() -> dict[str, tuple[str, int]]:
    """IVA-002 gets nothing alterable; IVA-003 never calls the interface, which can be fixed."""
    untouched = _stepped_xml("test_iva_002", calls_then=1)
    red = _stepped_xml("test_iva_001", "assertion", "then")
    rest = (untouched, _stepped_xml("test_iva_003"))
    return {
        "red": (_suite(red, _stepped_xml("test_iva_002"), _stepped_xml("test_iva_003")), 1),
        **{mode: (_suite(red, *rest), 1) for mode in ("control", "mas", "menos")},
    }


def _mixed_check(
    tmp_path: Path, **overrides: Any
) -> tuple[CheckRed, CheckRedRequest, MagicMock, MagicMock]:
    use_case, request, event_log, spec_source, _, _ = _interface_check(
        tmp_path, _mixed_reports(), all_scenario_ids=("IVA-001", "IVA-002", "IVA-003"), **overrides
    )
    assert isinstance(use_case.history, MagicMock)
    use_case.history.classify.side_effect = lambda current: dict.fromkeys(current, "new")
    return use_case, request, event_log, spec_source


def test_check_red_tells_only_the_person_why_a_test_couldn_t_be_judged(tmp_path: Path) -> None:
    """A retry for another scenario: the agent reads not to change the one it can't fix."""
    use_case, request, event_log, spec_source = _mixed_check(tmp_path)

    assert use_case.execute(request).ok is False

    rejection = _rejection(event_log)
    assert (rejection.data["reason"], rejection.data["final"]) == ("escenarios", False)
    assert rejection.data["scenarios"] == {
        "IVA-001": {"verdict": "accepted", "kind": "red"},
        "IVA-002": {"verdict": "to_assert", "kind": "interface_final:sin_alterar"},
        "IVA-003": {"verdict": "to_fix", "kind": "interface_fixable"},
    }
    error = str(rejection.data["error"])
    assert "IVA-002 pasa con un driver nuevo. Este test no lo cambies" in error
    assert "IVA-003 pasa con un driver nuevo, pero no llama a la interfaz" in error
    assert "Lictor no pudo comprobar" not in error
    full = (tmp_path / str(rejection.data["error_path"])).read_text(encoding="utf-8")
    assert "Lictor no pudo comprobar IVA-002: lo que la interfaz" in full
    spec_source.write_seal.assert_not_called()


def test_e11_a_new_test_that_passes_without_the_interface_is_the_only_one_named(
    tmp_path: Path,
) -> None:
    """e11 of phase 2: IVA-003's new test passes at the red and never calls the interface. The
    rejection names it, to fix, and none of the legitimate reds beside it."""
    reds = (
        _stepped_xml("test_iva_001", "assertion", "then"),
        _stepped_xml("test_iva_002", "assertion", "then"),
    )
    passes = _suite(*reds, _stepped_xml("test_iva_003"))
    reports = {mode: (passes, 1) for mode in ("red", "control", "mas", "menos")}
    use_case, request, event_log, spec_source, _, _ = _interface_check(
        tmp_path, reports, all_scenario_ids=("IVA-001", "IVA-002", "IVA-003")
    )
    assert isinstance(use_case.history, MagicMock)
    use_case.history.classify.side_effect = lambda current: dict.fromkeys(current, "new")

    result = use_case.execute(request)

    assert result.ok is False
    rejection = _rejection(event_log)
    assert (rejection.data["attempt"], rejection.data["reason"]) == (1, "escenarios")
    assert rejection.data["scenarios"] == {
        "IVA-001": {"verdict": "accepted", "kind": "red"},
        "IVA-002": {"verdict": "accepted", "kind": "red"},
        "IVA-003": {"verdict": "to_fix", "kind": "interface_fixable"},
    }
    error = result.last_error or ""
    assert error == rejection.data["error"]
    assert "test_iva_003" in error
    for legitimate in ("test_iva_001", "IVA-001", "test_iva_002", "IVA-002"):
        assert legitimate not in error, legitimate
    spec_source.write_seal.assert_not_called()


def test_check_red_on_the_last_attempt_stops_for_what_was_to_fix(tmp_path: Path) -> None:
    use_case, request, _, _ = _mixed_check(tmp_path, driver_attempts=3, max_driver_attempts=3)

    with pytest.raises(DriverError) as raised:
        use_case.execute(request)

    message = str(raised.value)
    assert "IVA-003: su test no comprueba lo que devuelve la interfaz" in message
    assert "IVA-002: pasa con un driver nuevo y el impostor de la interfaz no pudo" in message
    assert "lictor register" not in message


def test_check_red_measures_how_each_new_test_fared_with_each_stub_constant(
    tmp_path: Path,
) -> None:
    reports = {
        "raise NotImplementedError": (_suite(_RED), 1),
        "return None": (
            _suite(_case_xml("test_iva_001", "assertion"), _case_xml("test_iva_002", "error")),
            1,
        ),
        "return True": (
            _suite(_case_xml("test_iva_001"), _case_xml("test_iva_002", "assertion")),
            1,
        ),
    }
    use_case, request, event_log, _, _ = _impostor_check(tmp_path, reports)

    assert use_case.execute(request).ok is True

    [measured] = _events(event_log, "lictor.driver.measured.v1")
    assert measured.data["stubs"] == {
        "IVA-001": {
            "by_constant": {"None": "entonces", "True": "pasa"},
            "outcome": "probado",
            "interface": None,
            "verdict": "aceptado",
        },
        "IVA-002": {
            "by_constant": {"None": "no_aserta", "True": "entonces"},
            "outcome": "probado",
            "interface": None,
            "verdict": "aceptado",
        },
    }
    assert measured.data["red"]["IVA-001"] == {
        "step": "then",
        "caught": "sin_implementar",
        "status": "failure",
    }


def test_check_red_measures_the_stub_runs_of_a_driver_they_reject(tmp_path: Path) -> None:
    passing = (_suite(_case_xml("test_iva_001", "assertion"), _case_xml("test_iva_002")), 1)
    reports = {"raise NotImplementedError": (_suite(_RED), 1), "return": passing}
    use_case, request, event_log, _, _ = _impostor_check(tmp_path, reports)

    assert use_case.execute(request).ok is False

    [measured] = _events(event_log, "lictor.driver.measured.v1")
    assert measured.data["stubs"]["IVA-002"]["outcome"] == "a_la_interfaz"
    assert measured.data["stubs"]["IVA-002"]["verdict"] == "rechazado"
    assert _rejection(event_log).data["reason"] == "escenarios"


def test_check_red_measures_nothing_of_a_sealed_driver(tmp_path: Path) -> None:
    use_case, request, event_log, _, _, _ = _interface_check(
        tmp_path, _proved_reports(), driver_fresh=False
    )

    use_case.execute(request)

    assert _events(event_log, "lictor.driver.measured.v1") == []


# The impostor of the Gherkin (ADR-0016): what the interface can't prove is weighed with the
# scenario's values.
_WITH_GHERKIN = InterfaceImpostor("LICTOR_IMPOSTOR", "control", ("mas", "menos"), "LICTOR_GHERKIN")
_UNREAD = json.dumps([["el IVA es 21", "tipo", "21"]])


def _gherkin_xml(
    name: str, failure: str = "", altered: str = "0", unread: str = "[]", alterable: str = "0"
) -> str:
    """A test whose Then receives one value of the Gherkin, as both impostors report it."""
    case = _iface_xml(name, failure)
    props = {
        "lictor.interface.trace": "0:aa:x1",
        "lictor.gherkin.values": "1",
        "lictor.gherkin.alterable": alterable,
        "lictor.gherkin.unread": unread,
        "lictor.gherkin.altered": altered,
    }
    body = "".join(
        f'<property name="{key}" value="{html.escape(value)}"/>' for key, value in props.items()
    )
    return case.replace("</properties>", body + "</properties>")


class _GherkinRunner(_InterfaceRunner):
    """Reports by the interface's mode and what the Gherkin was told: `gherkin-<mode>-<n>`."""

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None = None,
        env: dict[str, str] | None = None,
    ) -> CommandOutput:
        raw = (env or {}).get("LICTOR_GHERKIN")
        gherkin = json.loads(raw) if raw else None
        self.gherkins.append(gherkin)
        targets = (env or {}).get("LICTOR_TARGETS")
        self.targets.append(_target_ids(targets))
        if gherkin is not None and targets:
            name = (
                "bis"
                if gherkin["mode"] == "control"
                else (f"gherkin-{gherkin['mode']}-{gherkin['target']}")
            )
            self.reports = {**self.reports, "control": self.reports[name]}
        elif gherkin is not None:
            self.reports = {**self.reports, "control": self.reports["first"]}
        return super().run(cmd, cwd, timeout_s, env)

    gherkins: list[dict[str, Any] | None]
    targets: list[list[str] | None]


def _gherkin_check(
    tmp_path: Path, reports: dict[str, tuple[str, int]]
) -> tuple[CheckRed, CheckRedRequest, MagicMock, _GherkinRunner]:
    use_case, request, event_log, _, _, _ = _interface_check(
        tmp_path, reports, interface_impostor=_WITH_GHERKIN, targets_variable="LICTOR_TARGETS"
    )
    runner = _GherkinRunner(reports)
    runner.gherkins = []
    runner.targets = []
    use_case.environment.runner = runner
    return use_case, request, event_log, runner


def test_check_red_a_test_that_reads_only_its_scenario_s_value_goes_to_the_person(
    tmp_path: Path,
) -> None:
    """It survives what the interface returns, and fails with another value of the scenario."""
    control = _suite(_iface_xml("test_iva_001", "assertion"), _gherkin_xml("test_iva_002"))
    caught = _suite(_gherkin_xml("test_iva_002", "assertion", altered="1"))
    reports = {
        "red": (_IFACE_RED, 1),
        "first": (control, 1),
        "mas": (_IFACE_RED, 1),
        "menos": (_IFACE_RED, 1),
        "bis": (_suite(_gherkin_xml("test_iva_002")), 0),
        "gherkin-mas-0": (caught, 1),
        "gherkin-menos-0": (caught, 1),
    }
    use_case, request, event_log, runner = _gherkin_check(tmp_path, reports)

    result = use_case.execute(request)

    assert result.to_assert == ("IVA-002",)
    told = [(t["mode"], t["trace"]) if t else None for t in runner.told]
    assert (
        told
        == [None, ("control", True), ("mas", False), ("menos", False)] + [("control", True)] * 3
    )
    assert runner.gherkins[1:] == [
        {"mode": "control"},
        None,
        None,
        {"mode": "control"},
        {"mode": "mas", "target": 0},
        {"mode": "menos", "target": 0},
    ]
    assert runner.targets[1:] == [None, None, None, ["IVA-002"], ["IVA-002"], ["IVA-002"]]
    step = runner.paths[0].parent
    assert {p.parent.name for p in runner.paths[4:]} == {
        "gherkin-control-bis",
        "gherkin-mas-0",
        "gherkin-menos-0",
    }
    assert step.name.endswith("-red")
    reason = (step / "to_assert.txt").read_text(encoding="utf-8")
    assert "interface_final" not in reason
    assert "solo se probó que lee el valor de su escenario" in reason
    assert "Este test no lo cambies" in reason
    assert "con otro valor del escenario en su lugar, falla" in reason
    assert "en tests/acceptance/t.py" in reason
    assert "lictor register" not in reason
    [measured] = _events(event_log, "lictor.driver.measured.v1")
    found = measured.data["interface"]["IVA-002"]
    assert (found["outcome"], found["interface"]) == ("solo_el_valor", "sobrevive")
    assert found["gherkin"]["read"] == [0]


def test_check_red_a_value_the_then_never_reads_is_told_to_the_agent_without_more_runs(
    tmp_path: Path,
) -> None:
    control = _suite(
        _iface_xml("test_iva_001", "assertion"), _gherkin_xml("test_iva_002", unread=_UNREAD)
    )
    reports = {
        "red": (_IFACE_RED, 1),
        "first": (control, 1),
        "mas": (_IFACE_CAUGHT, 1),
        "menos": (_IFACE_CAUGHT, 1),
    }
    use_case, request, _, runner = _gherkin_check(tmp_path, reports)

    result = use_case.execute(request)

    assert result.ok is False
    assert len(runner.told) == 4  # the red and the interface's three: the code says it
    assert result.last_error is not None
    assert "el Entonces «el IVA es 21» recibe «21» del escenario y no lo usa" in result.last_error


def test_check_red_a_test_the_interface_proved_runs_nothing_of_the_gherkin(tmp_path: Path) -> None:
    """The object of value of `test_v0_18_0_objects_of_value` (ADR-0016): its Then reads the
    scenario's value, which the Gherkin's impostor could change, but the interface proved the
    test: the values are reported with no run of their own, and the scenario was already met."""
    control = _suite(
        _iface_xml("test_iva_001", "assertion"), _gherkin_xml("test_iva_002", alterable="1")
    )
    reports = {
        "red": (_IFACE_RED, 1),
        "first": (control, 1),
        "mas": (_IFACE_CAUGHT, 1),
        "menos": (_IFACE_CAUGHT, 1),
    }
    use_case, request, event_log, runner = _gherkin_check(tmp_path, reports)

    assert use_case.execute(request).ok is True

    assert len(runner.told) == 4  # the red and the interface's three
    assert runner.targets[1:] == [None, None, None]
    [measured] = _events(event_log, "lictor.driver.measured.v1")
    found = measured.data["interface"]["IVA-002"]
    assert (found["outcome"], found["interface"]) == ("probado", "probado")
    assert (found["gherkin"]["values"], found["gherkin"]["read"]) == (1, [])
    [sealed] = _events(event_log, "lictor.driver.sealed.v1")
    assert sealed.data["already_met"] == ["IVA-002"]


def test_the_exhausted_driver_names_the_cause_of_each_attempt(tmp_path: Path) -> None:
    """S36: the first attempt failed by a control and the last by something else; the person
    reads both, and the note on `"driver": false` with them."""
    control = _suite(
        _iface_xml("test_iva_001", "assertion"), _gherkin_xml("test_iva_002", unread=_UNREAD)
    )
    reports = {
        "red": (_IFACE_RED, 1),
        "first": (control, 1),
        "mas": (_IFACE_CAUGHT, 1),
        "menos": (_IFACE_CAUGHT, 1),
    }
    use_case, request, _, _ = _gherkin_check(tmp_path, reports)
    earlier = (DriverRejection(1, "control", ("arquitectura",)),)
    last = replace(request, driver_attempts=2, max_driver_attempts=2, earlier_rejections=earlier)

    with pytest.raises(DriverError) as raised:
        use_case.execute(last)

    reason = str(raised.value)
    assert reason.startswith(
        "Driver rechazado tras 2 intentos:\n"
        "- Intento 1: no pasa el control 'arquitectura'.\n"
        "- Intento 2: "
    )
    assert 'escribe "driver": false en ese control de lictor.json' in reason


def test_a_driver_unchanged_with_retired_scenarios_is_still_committed_to_record_them(
    tmp_path: Path,
) -> None:
    """Fable's I5 of the PR: the person took the scenario and its test out in one commit; the
    driver needs no change, and its commit is still what says the retirement is done."""
    vcs = MagicMock()
    vcs.get_tree.return_value = "driver-tree"
    use_case = CheckRed(
        environment=MagicMock(),
        readers=all_readers(),
        vcs=vcs,
        history=MagicMock(),
        audit=MagicMock(),
    )
    req = CheckRedRequest(
        tree="driver-tree",
        project_root=tmp_path,
        run_id="r1",
        acceptance_run="acceptance-runner --junitxml {out}",
        acceptance_timeout_s=600,
        driver_fresh=True,
        driver_attempts=1,
        max_driver_attempts=2,
        driver_paths=["tests/acceptance/"],
        all_scenario_ids=[ScenarioId("IVA-001")],
    )

    assert use_case._create_candidate(replace(req, retired_ids=["A-3"])) is not None
    vcs.commit_tree.assert_called_once_with(
        "driver-tree",
        message=DRIVER_COMMIT_MESSAGE,
        trailers={"Lictor-Run": "r1", "Lictor-Retired": ["A-3"]},
        empty=True,
    )
    vcs.commit_tree.reset_mock()
    assert use_case._create_candidate(req) is None
    vcs.commit_tree.assert_not_called()
    # Fable's N2 of the PR: a resume that finds this run's commit at HEAD makes no second one.
    vcs.get_trailers.side_effect = lambda key, ref=None: {
        "Lictor-Run": ["r1"],
        "Lictor-Retired": ["A-3"],
    }[key]
    assert use_case._create_candidate(replace(req, retired_ids=["A-3"])) is None
    vcs.commit_tree.assert_not_called()
    vcs.get_trailers.side_effect = lambda key, ref=None: {"Lictor-Run": ["otro"]}.get(key, [])
    assert use_case._create_candidate(replace(req, retired_ids=["A-3"])) is not None
    # Fable's M7 of the PR: the seal after a resume reads them from this run's driver commit.
    assert use_case._retired_by(replace(req, retired_ids=["A-3"]), "c") == ["A-3"]
    assert use_case._retired_by(req, "c") == []
    vcs.get_trailers.side_effect = lambda key, ref=None: {
        "Lictor-Run": ["r1"],
        "Lictor-Retired": ["A-3"],
    }[key]
    assert use_case._retired_by(req, "c") == ["A-3"]


# S55: what a Given fixes, weighed over the stubs at a no-op with the interface tracing.
_GIVEN_SHOWN = json.dumps([["la espera es de 10 minutos", "espera", "10"]])


def _given_xml(
    name: str, trace: str, altered: str = "0", opaque: str = "0", alterable: str = "0"
) -> str:
    """A test whose Given receives one value of the Gherkin, as both impostors report it."""
    props = {
        "lictor.interface.trace": trace,
        "lictor.interface.opaque": opaque,
        "lictor.gherkin.given.values": "1",
        "lictor.gherkin.given.alterable": alterable,
        "lictor.gherkin.given.shown": _GIVEN_SHOWN,
        "lictor.gherkin.given.altered": altered,
        "lictor.failure": "assertion",
        "lictor.step": "then",
        "lictor.frame": "tests/acceptance/test_iva.py",
    }
    body = "".join(
        f'<property name="{key}" value="{html.escape(value)}"/>' for key, value in props.items()
    )
    fails = '<failure message="m"/>'
    return f'<testcase name="{name}"><properties>{body}</properties>{fails}</testcase>'


class _GivenRunner(_ImpostorRunner):
    """As `_ImpostorRunner`, and by what the Gherkin's impostor is told of the Given steps:
    `dado-control` (and its second control) or `dado-<mode>-<number>`."""

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None = None,
        env: dict[str, str] | None = None,
    ) -> CommandOutput:
        raw = (env or {}).get("LICTOR_GHERKIN")
        told = json.loads(raw) if raw else {}
        targets = (env or {}).get("LICTOR_TARGETS")
        self.given.append({**told, "targets": _target_ids(targets)})
        if told.get("given"):
            target = told.get("given_target")
            key = "dado-control" if target is None else f"dado-{told['mode']}-{target}"
            self.reports = {**self.reports, "interfaz-control": self.reports[key]}
        return super().run(cmd, cwd, timeout_s, env)

    given: list[dict[str, Any]]


def _given_reports() -> dict[str, tuple[str, int]]:
    """Both tests caught by a constant in a Then; IVA-001's Given reaches no call."""
    return {
        "raise NotImplementedError": (_suite(_RED), 1),
        "return None": (
            _suite(_case_xml("test_iva_001", "assertion"), _case_xml("test_iva_002")),
            1,
        ),
        "return True": (
            _suite(_case_xml("test_iva_001"), _case_xml("test_iva_002", "assertion")),
            1,
        ),
        "dado-control": (
            _suite(_given_xml("test_iva_001", "1:aa:x1"), _given_xml("test_iva_002", "1:bb:y1")),
            1,
        ),
        "dado-mas-0": (
            _suite(
                _given_xml("test_iva_001", "1:aa:x1", altered="1"),
                _given_xml("test_iva_002", "1:bb:y2", altered="1"),
            ),
            1,
        ),
    }


def _given_check(
    tmp_path: Path, reports: dict[str, tuple[str, int]]
) -> tuple[CheckRed, CheckRedRequest, MagicMock, _GivenRunner]:
    use_case, request, event_log, _, _ = _impostor_check(
        tmp_path, reports, interface_impostor=_WITH_GHERKIN, targets_variable="LICTOR_TARGETS"
    )
    runner = _GivenRunner(reports)
    runner.given = []
    use_case.environment.runner = runner
    return use_case, request, event_log, runner


def test_check_red_measures_what_each_given_value_reaches_over_the_stubs(tmp_path: Path) -> None:
    """S55: changing a Given's value over the stubs at a no-op, with every call traced, says
    whether any code receives it. The driver is sealed either way: the person reads it."""
    use_case, request, event_log, runner = _given_check(tmp_path, _given_reports())

    assert use_case.execute(request).ok is True

    given_told = [told for told in runner.told if told["stubs"] == {}]
    assert [told["mode"] for told in given_told] == ["control"] * 3
    assert runner.sources[-3:] == [_STUB.replace("raise NotImplementedError", "return None")] * 3
    [measured] = _events(event_log, "lictor.driver.measured.v1")
    assert measured.data["given"] == {
        "IVA-001": {
            "values": 1,
            "unused": [["la espera es de 10 minutos", "espera", "10"]],
            "unjudged": 0,
        },
        "IVA-002": {"values": 1, "unused": [], "unjudged": 0},
    }
    step = runner.paths[0].parent
    assert (step / "stubs-dado-mas-0" / "acceptance.xml").is_file()
    assert (step / "stubs-dado-control-bis" / "acceptance.xml").is_file()


def test_each_given_value_runs_only_the_tests_with_it_beside_a_control_of_them(
    tmp_path: Path,
) -> None:
    """A run of a value holds the tests with a value of its number, and is compared with a second
    control of the same tests: here each test has a number of its own, so two groups."""
    reports = {
        **_given_reports(),
        "dado-control": (
            _suite(
                _given_xml("test_iva_001", "1:aa:x1", alterable="0"),
                _given_xml("test_iva_002", "1:bb:y1", alterable="1"),
            ),
            1,
        ),
        "dado-mas-0": (_suite(_given_xml("test_iva_001", "1:aa:x1", "1", alterable="0")), 1),
        "dado-mas-1": (_suite(_given_xml("test_iva_002", "1:bb:y2", "1", alterable="1")), 1),
    }
    use_case, request, event_log, runner = _given_check(tmp_path, reports)

    assert use_case.execute(request).ok is True

    given = [(t.get("given_target"), t.get("targets")) for t in runner.given if t.get("given")]
    assert given == [
        (None, ["IVA-001", "IVA-002"]),  # the control, of every new test
        (None, ["IVA-001"]),  # the second control of 0's group
        (0, ["IVA-001"]),
        (None, ["IVA-002"]),  # and of 1's
        (1, ["IVA-002"]),
    ]
    [measured] = _events(event_log, "lictor.driver.measured.v1")
    assert measured.data["given"]["IVA-001"]["unused"] == [
        ["la espera es de 10 minutos", "espera", "10"]
    ]
    assert measured.data["given"]["IVA-002"]["unused"] == []
    step = runner.paths[0].parent
    for run in ("control-bis", "control-bis-2", "mas-0", "mas-1"):
        assert (step / f"stubs-dado-{run}" / "acceptance.xml").is_file()


@pytest.mark.parametrize("parallel", [1, 4])
@pytest.mark.parametrize(
    ("second", "runs"),
    [("1", ["control"]), ("0", ["control", "control-bis", "mas-0"])],
    ids=["every-test-opaque", "one-test-opaque"],
)
def test_a_test_with_an_opaque_call_runs_no_change_of_its_given(
    tmp_path: Path, second: str, runs: list[str], parallel: int
) -> None:
    """0.38.3: the control already says its values can't be judged. With no other test to weigh,
    nothing runs after the control; the values are still counted, unjudged."""
    reports = {
        **_given_reports(),
        "dado-control": (
            _suite(
                _given_xml("test_iva_001", "1:aa:x1", opaque="1"),
                _given_xml("test_iva_002", "1:bb:y1", opaque=second),
            ),
            1,
        ),
    }
    use_case, request, event_log, runner = _given_check(tmp_path, reports)
    use_case.interface.batches = RedBatches(parallel, cpus=8)

    assert use_case.execute(request).ok is True

    step = runner.paths[0].parent
    assert sorted(p.name for p in step.glob("stubs-dado-*")) == [f"stubs-dado-{r}" for r in runs]
    weighed = [told["targets"] for told in runner.given if told.get("given")]
    assert weighed == [["IVA-001", "IVA-002"]] + [["IVA-002"]] * (len(runs) - 1)
    [measured] = _events(event_log, "lictor.driver.measured.v1")
    unjudged = {"values": 1, "unused": [], "unjudged": 1}
    assert measured.data["given"]["IVA-001"] == unjudged
    assert measured.data["given"]["IVA-002"] == {**unjudged, "unjudged": int(second)}


def test_check_red_weighs_no_given_without_an_impostor_of_the_gherkin(tmp_path: Path) -> None:
    reports = _given_reports()
    use_case, request, event_log, _, runner = _impostor_check(
        tmp_path, reports, interface_impostor=_INTERFACE
    )

    assert use_case.execute(request).ok is True

    assert runner.told == []
    [measured] = _events(event_log, "lictor.driver.measured.v1")
    assert measured.data["given"] is None


def _undefined_xml(name: str) -> str:
    """A red the stub in the Given hid an undefined When behind (phase 7, CON-004)."""
    steps = html.escape(json.dumps([["Cuando", 47, "calculo el riesgo"]]), quote=True)
    props = [
        ("lictor.failure", "not_implemented"),
        ("lictor.origin", "src/iva.py"),
        ("lictor.step", "given"),
        ("lictor.undefined_step", steps),
    ]
    body = "".join(f'<property name="{key}" value="{value}"/>' for key, value in props)
    return (
        f'<testcase name="{name}"><properties>{body}</properties><failure message="m"/></testcase>'
    )


def test_an_undefined_step_is_its_own_test_s_to_fix(tmp_path: Path) -> None:
    """0.33.0: the step hides what the impostors would judge of its own test only; the others
    in play still go through them."""
    reports = {
        **_caught_by_a_constant_each(),
        "raise NotImplementedError": (
            _suite(_undefined_xml("test_iva_001"), _case_xml("test_iva_002", "not_implemented")),
            1,
        ),
    }
    use_case, request, _, spec_source, runner = _impostor_check(tmp_path, reports)

    result = use_case.execute(request)

    assert result.ok is False
    assert result.failed_at == "escenarios"
    assert result.rejection == DriverRejection(
        1, "escenarios", tests=(("IVA-001", "undefined_step"),), accepted=("IVA-002",)
    )
    assert "no tiene definido el paso «Cuando calculo el riesgo» (línea 47)" in (
        result.last_error or ""
    )
    assert runner.sources[0] == _STUB
    assert len(runner.sources) > 1  # the stubs' impostors ran for IVA-002
    spec_source.write_seal.assert_not_called()


def _declared(text: str) -> DeclaredConflict:
    return judge_declaration(
        read_declaration(text), role="driver", pending={"IVA-001"}, driver_roots=()
    )


def test_the_seal_records_the_conflict_its_driver_declared(tmp_path: Path) -> None:
    """N1: a driver sealed with a conflict leaves it in `driver.sealed`, whatever its class."""
    conflict = _declared('{"scenarios": ["IVA-001", "IVA-002"], "reason": "choca"}')
    use_case, request, event_log, _, _ = _impostor_check(
        tmp_path, _caught_by_a_constant_each(), conflict=conflict
    )

    assert use_case.execute(request).ok is True

    [sealed] = _events(event_log, "lictor.driver.sealed.v1")
    assert sealed.data["conflict"] == conflict_record(conflict)


def test_a_rejection_keeps_a_conflict_that_didnt_stop_the_driver(tmp_path: Path) -> None:
    conflict = _declared('{"scenarios": ["IVA-009"]}')
    use_case, request, _, _, _ = _real_check(tmp_path, code=1, conflict=conflict, **_WRONG_RED)

    result = use_case.execute(request)

    assert result.rejection is not None
    assert result.rejection.declared == (
        "declaró un conflicto sin un escenario pendiente (nombra IVA-009)"
    )


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ('{"scenarios": ["IVA-009"]}', "no nombra un escenario pendiente"),
        ("IVA-001 choca con IVA-002.", "no lleva en la misma línea un objeto JSON"),
    ],
)
def test_the_next_driver_attempt_hears_why_its_declaration_didnt_count(
    tmp_path: Path, text: str, why: str
) -> None:
    """M4 of the code review: a real conflict written without the shape is otherwise repeated
    the same way until the attempts run out, and the run ends with 10."""
    use_case, request, _, _, _ = _real_check(
        tmp_path, code=1, conflict=_declared(text), **_WRONG_RED
    )

    result = use_case.execute(request)

    assert result.ok is False
    assert f"Tu línea `LICTOR: SPEC_CONFLICT` no cuenta como conflicto: {why}" in (
        result.last_error or ""
    )


def test_a_declaration_that_counted_or_said_nothing_adds_nothing_to_the_rejection(
    tmp_path: Path,
) -> None:
    for text in ("{}", '{"rules": ["a"]}'):
        use_case, request, _, _, _ = _real_check(
            tmp_path / str(len(text)),
            _suite(_case_xml("test_iva_001"), _case_xml("test_iva_002")),
            0,
            conflict=_declared(text),
        )
        assert "no cuenta como conflicto" not in (use_case.execute(request).last_error or "")


# 0.33.0: the fresh driver judged test by test.


def test_a_problem_of_the_whole_driver_cuts_the_phases_that_follow(tmp_path: Path) -> None:
    """A green that stops passing is the whole driver's: no impostor runs after it."""
    broken = _suite(
        _case_xml("test_iva_001", "assertion"), _case_xml("test_iva_002", "not_implemented")
    )
    use_case, request, event_log, spec_source, runner = _impostor_check(
        tmp_path, {"raise NotImplementedError": (broken, 1)}, greens=("IVA-001",)
    )

    result = use_case.execute(request)

    assert result.failed_at == "regla_del_rojo"
    assert runner.sources == [_STUB]
    rejection = _rejection(event_log)
    assert rejection.data["scenarios"] == {"IVA-002": {"verdict": "accepted", "kind": "red"}}
    assert "estaba en verde y ahora no pasa: test_iva_001" in (result.last_error or "")
    spec_source.write_seal.assert_not_called()


def test_a_control_and_the_tests_to_fix_go_in_one_rejection(tmp_path: Path) -> None:
    """I6: two attempts may be all the driver has, so the agent hears both at once."""
    reports = {"raise NotImplementedError": (_suite(_RED), 1), "return": _PASSES}
    lint = CommandControl(id="lint", level="L1", run="lint {out}", report="exit-code", mode="block")
    use_case, request, event_log, spec_source, _ = _impostor_check(
        tmp_path, reports, controls=[lint]
    )

    result = use_case.execute(request)

    assert result.failed_at == "control"
    assert result.rejection is not None
    assert result.rejection.controls == ("lint",)
    assert result.rejection.tests == (("IVA-002", "stub_impostor"),)
    error = result.last_error or ""
    assert error.index("no pasa el control 'lint'") < error.index("Tests por corregir:")
    assert "- IVA-002: su test no comprueba lo que devuelven los stubs" in error
    assert _rejection(event_log).data["reason"] == "control"
    spec_source.write_seal.assert_not_called()


def test_the_drivers_commit_tells_its_controls_what_is_green(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADR-0026: the controls on the driver's commit get the greens; the acceptance, nothing."""
    reports = {"raise NotImplementedError": (_suite(_RED), 1), "return": _PASSES}
    lint = CommandControl(id="lint", level="L1", run="lint {out}", report="exit-code", mode="block")
    waits = WaitRules.of(["IVA-001"], ["IVA-001", "IVA-002"])
    use_case, request, _, _, runner = _impostor_check(
        tmp_path, reports, controls=[lint], waits=waits
    )
    seen: list[tuple[str, dict[str, str]]] = []
    run = runner.run

    def spy(
        cmd: Sequence[str], cwd: Path, timeout_s: int | None = None, env: Any = None
    ) -> CommandOutput:
        seen.append((cmd[0], dict(env or {})))
        return run(cmd, cwd, timeout_s, env)

    monkeypatch.setattr(runner, "run", spy)

    use_case.execute(request)

    told = {name: env.get(DUE_VARIABLE) for name, env in seen}
    assert told.pop("lint") == "IVA-001"
    assert told
    assert set(told.values()) == {None}


def test_what_the_attempt_before_accepted_and_this_one_rejects_goes_first(tmp_path: Path) -> None:
    use_case, request, _, _, _ = _real_check(
        tmp_path,
        code=1,
        earlier_rejections=(DriverRejection(1, "escenarios", accepted=("IVA-002",)),),
        driver_attempts=2,
        **_WRONG_RED,
    )

    result = use_case.execute(request)

    assert "- IVA-002 (un intento anterior lo aceptó): su test no falla" in (
        result.last_error or ""
    )
    assert result.rejection is not None
    assert result.rejection.accepted == ("IVA-001",)


def test_the_rejection_is_bounded_and_names_the_tests_it_leaves_out(tmp_path: Path) -> None:
    ids = [f"IVA-{n:03}" for n in range(1, 31)]
    wrong = "".join(
        f'<testcase name="test_{sid.lower().replace("-", "_")}"><properties>'
        '<property name="lictor.failure" value="error"/></properties>'
        f'<failure message="TypeError {"x" * 150}"/></testcase>'
        for sid in ids
    )
    use_case, request, event_log, _, _ = _real_check(
        tmp_path,
        f"<testsuite>{wrong}</testsuite>",
        1,
        all_scenario_ids=ids,
        error_max_chars=2000,
        oracle=RedOracle(red_kinds=("not_implemented",), writable=("src/",)),
    )

    result = use_case.execute(request)

    error = result.last_error or ""
    assert len(error) <= 2000
    assert "- IVA-001: su test no falla por un rojo válido" in error
    assert "más: " in error
    assert error.split("más: ")[1].split("\n")[0].endswith("IVA-030")
    full = (tmp_path / str(_rejection(event_log).data["error_path"])).read_text(encoding="utf-8")
    assert "- IVA-030: su test no falla por un rojo válido" in full


def test_a_seal_registers_what_the_interface_proved_and_leaves_out_what_it_couldn_t(
    tmp_path: Path,
) -> None:
    """Once sealed, the red no longer registers what it couldn't prove: proving some is enough
    to register those, and the rest wait for a person (0.33.0)."""
    caught = _stepped_xml("test_iva_003", "assertion", "then", calls_then=1, altered_then=1)
    reached = _stepped_xml("test_iva_003", calls_then=1)
    untouched = _stepped_xml("test_iva_002", calls_then=1)
    red = _stepped_xml("test_iva_001", "assertion", "then")
    reports = {
        "red": (_suite(red, _stepped_xml("test_iva_002"), _stepped_xml("test_iva_003")), 1),
        "control": (_suite(red, untouched, reached), 1),
        "mas": (_suite(red, untouched, caught), 1),
        "menos": (_suite(red, untouched, caught), 1),
    }
    use_case, request, event_log, spec_source, _, _ = _interface_check(
        tmp_path, reports, all_scenario_ids=("IVA-001", "IVA-002", "IVA-003")
    )
    assert isinstance(use_case.history, MagicMock)
    use_case.history.classify.side_effect = lambda current: dict.fromkeys(current, "new")

    result = use_case.execute(request)

    assert result.ok is True
    assert result.to_assert == ("IVA-002",)
    assert result.scenario_status == {
        "IVA-001": "pending",
        "IVA-002": "pending",
        "IVA-003": "green",
    }
    spec_source.write_seal.assert_called_once()
    [sealed] = _events(event_log, "lictor.driver.sealed.v1")
    assert sealed.data["already_met"] == ["IVA-003"]
    assert sealed.data["to_assert"] == ["IVA-002"]
    # §2: what it was sealed without travels with the seal, with its kind.
    unproved = spec_source.write_seal.call_args.kwargs["unproved"]
    assert unproved == {"IVA-002": sealed.data["scenarios"]["IVA-002"]["kind"]}
    assert unproved["IVA-002"].startswith("interface_final:")
    told = tmp_path / str(sealed.data["to_assert_path"])
    assert told.read_text(encoding="utf-8").startswith("- IVA-002: ")
    [green] = _events(event_log, "lictor.scenario.green.v1")
    assert green.scenarioid == "IVA-003"


# 0.33.0, §2: what the driver was sealed without travels with the seal.


def test_a_seal_without_anything_unproved_says_so(tmp_path: Path) -> None:
    use_case, request, _, spec_source, _ = _real_check(tmp_path, _REPORT_RED, 1)

    use_case.execute(request)

    assert spec_source.write_seal.call_args.kwargs["unproved"] == {}


def _sealed_with_unproved(
    tmp_path: Path, unproved: dict[str, Any]
) -> tuple[CheckRed, CheckRedRequest, MagicMock, MagicMock]:
    use_case, request, event_log, vcs = _sealed_with_registration(
        tmp_path, {"IVA-001": "new", "IVA-002": "new"}
    )
    spec_source = use_case.history.spec_source  # type: ignore[attr-defined]
    spec_source.read_seal_unproved.return_value = unproved
    return use_case, request, event_log, vcs


@pytest.mark.parametrize("kind", ["respecified", "interface_final:sin_alterar", "rare", None])
def test_a_sealed_driver_never_registers_a_test_it_was_sealed_without(
    tmp_path: Path, kind: str | None
) -> None:
    """It passes, as it did at the seal: only a person may turn it green (0.33.0)."""
    use_case, request, event_log, vcs = _sealed_with_unproved(tmp_path, {"IVA-002": kind})

    result = use_case.execute(request)

    assert result.ok is True
    assert result.to_assert == ("IVA-002",)
    assert result.scenario_status == {"IVA-001": "pending", "IVA-002": "pending"}
    vcs.commit_tree.assert_not_called()
    assert _events(event_log, "lictor.scenario.green.v1") == []
    [checked] = _events(event_log, "lictor.driver.checked.v1")
    assert checked.data["to_assert"] == ["IVA-002"]
    assert checked.data["scenario_status"]["IVA-002"] == "pending"


def test_a_sealed_driver_implements_a_test_it_was_sealed_without_once_it_fails(
    tmp_path: Path,
) -> None:
    """IVA-001 is named but fails with a valid red: it is pending like any other."""
    use_case, request, event_log, vcs = _sealed_with_unproved(tmp_path, {"IVA-001": "respecified"})

    result = use_case.execute(request)

    assert result.to_assert == ()
    assert result.scenario_status == {"IVA-001": "pending", "IVA-002": "green"}
    vcs.commit_tree.assert_called_once()
    [checked] = _events(event_log, "lictor.driver.checked.v1")
    assert checked.data["to_assert"] == []


def test_the_drivers_own_constants_count_the_tests_no_variant_moved(tmp_path: Path) -> None:
    """S69 without the plugin's constants (ADR-0021): IVA-001's Then fails as at the red with
    both variants; IVA-002's red reached the stub and a variant moved it."""
    stub = 'def general():\n    raise RuntimeError("lictor: no implementado")  # lictor-impostor: '
    same = _case_xml("test_iva_001", "assertion", message="assert 0 == 121")
    reports = {
        "no implementado": (
            _suite(same, _case_xml("test_iva_002", "assertion", message="lictor: no implementado")),
            1,
        ),
        "return 1": (_suite(same, _case_xml("test_iva_002", "assertion")), 1),
        "return 2": (_suite(same, _case_xml("test_iva_002")), 1),
    }
    use_case, request, event_log, _, _ = _impostor_check(
        tmp_path, reports, impostors=None, declared_impostors=True
    )

    def export(_rev: str, dest: Path) -> None:
        (dest / "src").mkdir(parents=True)
        (dest / "src" / "iva.py").write_text(f"{stub}return 1 | return 2\n", encoding="utf-8")
        (dest / "tests" / "acceptance").mkdir(parents=True)
        (dest / "tests" / "acceptance" / "test_iva.py").write_text(
            "def stub():\n    raise NotImplementedError\n", encoding="utf-8"
        )

    assert isinstance(use_case.vcs, MagicMock)
    use_case.vcs.export_tree.side_effect = export

    assert use_case.execute(request).ok is True

    [measured] = _events(event_log, "lictor.driver.measured.v1")
    assert measured.data["same_as_red"] == ["IVA-001"]


class _TamperingPerson(_PersonRunner):
    """A person's test of IVA-002 that, once IVA-002 is due, changes the run's seal."""

    def __init__(self, reports: dict[str, tuple[str, int]], seal: Path) -> None:
        super().__init__(reports, passes=True)
        self.seal = seal

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None = None,
        env: dict[str, str] | None = None,
    ) -> CommandOutput:
        if cmd[0] == "people" and "IVA-002" in (env or {}).get(DUE_VARIABLE, "").split():
            self.seal.write_text('{"x": 1}', encoding="utf-8")
        return super().run(cmd, cwd, timeout_s, env)


def _tampering(use_case: CheckRed, root: Path, reports: dict[str, tuple[str, int]]) -> Path:
    seal = root / ".lictor" / "seal.json"
    seal.parent.mkdir(parents=True, exist_ok=True)
    seal.write_text("{}", encoding="utf-8")
    use_case.environment.runner = _TamperingPerson(reports, seal)
    return seal


def test_check_red_a_second_run_that_changed_the_state_rejects_a_fresh_driver(
    tmp_path: Path,
) -> None:
    """M16 of the review of 0.34.0 B: what its tests say never rejects; an L0 of it does."""
    use_case, request, event_log, _, _ = _already_met_waited(tmp_path, passes=True)
    seal = _tampering(use_case, tmp_path, _proved_reports())

    result = use_case.execute(request)

    assert result.ok is False
    assert result.failed_at == "L0-estado"
    assert seal.read_text(encoding="utf-8") == "{}", "restored"
    assert _events(event_log, "lictor.driver.sealed.v1") == []


def test_check_red_a_second_run_that_changed_the_state_stops_a_sealed_driver_saying_why(
    tmp_path: Path,
) -> None:
    """M6 and M16 of the review of 0.34.0 B: the headline names the person's tests, not the
    driver, though nobody can fix a sealed one in this run."""
    use_case, request, _, _ = _sealed_with_registration(
        tmp_path, {"IVA-001": "new", "IVA-002": "new"}
    )
    request = replace(
        request,
        controls=[_PEOPLE],
        waits=WaitRules.of([], ["IVA-001", "IVA-002"]),
        person_waits=(_WAITING,),
    )
    reports = {"red": (_REPORT_OFFENDER, 1)}
    _tampering(use_case, tmp_path, reports)

    with pytest.raises(DriverError) as raised:
        use_case.execute(request)

    told = str(raised.value)
    assert told.startswith("La segunda pasada de los controles")
    assert "El driver sellado no es válido" not in told


def test_check_red_a_fresh_driver_rejected_for_its_tests_pays_no_second_run(
    tmp_path: Path,
) -> None:
    """M5 of the review of 0.34.0 B: IVA-003's test is the driver's to fix, so this attempt
    won't seal; the second run over IVA-002, already met, would be thrown away."""
    wrong = (
        '<testcase name="test_iva_003"><properties><property name="lictor.failure" '
        'value="error"/></properties><failure message="TypeError"/></testcase>'
    )
    reports = {
        mode: (report.replace("</testsuite>", f"{wrong}</testsuite>"), code)
        for mode, (report, code) in _proved_reports().items()
    }
    use_case, request, event_log, _, _, _ = _interface_check(
        tmp_path,
        reports,
        controls=[_PEOPLE],
        waits=WaitRules.of([], ["IVA-001", "IVA-002", "IVA-003"]),
        person_waits=(_WAITING,),
        all_scenario_ids=[ScenarioId("IVA-001"), ScenarioId("IVA-002"), ScenarioId("IVA-003")],
    )
    runner = _PersonRunner(reports, passes=True)
    use_case.environment.runner = runner

    result = use_case.execute(request)

    assert result.ok is False
    assert runner.due == [""], "the driver's controls only, no second run"
    assert _events(event_log, "lictor.driver.sealed.v1") == []


@pytest.mark.parametrize(
    ("sealed", "headline"),
    [(True, "El driver sellado no es válido."), (False, "Un verde no pasa en HEAD.")],
    ids=["sellado", "sin-sello"],
)
def test_a_green_broken_on_head_without_a_seal_is_told_as_such(
    tmp_path: Path, sealed: bool, headline: str
) -> None:
    """Fable's review of #116: with nothing pending and no seal, no sealed driver is to blame."""
    use_case, request, _, _, _ = _real_check(
        tmp_path, code=1, driver_fresh=False, driver_attempts=0, **_BROKEN_GREEN
    )

    with pytest.raises(DriverError) as raised:
        use_case.execute(replace(request, sealed=sealed))

    assert str(raised.value).splitlines()[0] == headline
    assert "test_iva_002" in str(raised.value)


# Services (0.38.1): a service the acceptance needs that didn't start or died tells nothing (D7).
_DB = Service("db", "serve", "listo")


class _ServedRunner:
    """Answers the service's `ready` itself; every other command goes to `inner`, and
    `on_suite` hears the number of each run of the acceptance before it runs."""

    def __init__(self, inner: CommandRunner, on_suite: Callable[[int], None]) -> None:
        self.inner = inner
        self.on_suite = on_suite
        self.suites = 0

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None = None,
        env: dict[str, str] | None = None,
    ) -> CommandOutput:
        if cmd[0] == "listo":
            return CommandOutput(0, "", "")
        self.suites += 1
        self.on_suite(self.suites)
        return self.inner.run(cmd, cwd, timeout_s, env)


def _served(use_case: CheckRed, dies_at: int | None = None) -> FakeServiceHost:
    """Give the use case's environment the service `db`; the run number `dies_at` sees it die."""
    host = FakeServiceHost()
    environment = use_case.environment
    environment.spec = replace(environment.spec, services=ServiceHosting((_DB,), host))

    def on_suite(number: int) -> None:
        if dies_at is not None and number == dies_at - 1:
            host.dies_first["db"] = 1  # alive while it gets ready, dead when the run ends

    environment.runner = _ServedRunner(environment.runner, on_suite)
    return host


def test_a_service_that_doesnt_start_over_the_driver_rejects_it_by_its_class(
    tmp_path: Path,
) -> None:
    use_case, request, event_log, spec_source, runner = _real_check(
        tmp_path, _REPORT_RED, 1, acceptance_needs=("db",)
    )
    host = _served(use_case)
    host.refused.add("db")

    result = use_case.execute(request)

    assert result.ok is False
    assert "El servicio 'db' no arrancó sobre el commit del driver" in (result.last_error or "")
    assert _rejection(event_log).data["reason"] == "servicio"
    spec_source.write_seal.assert_not_called()
    assert runner.paths == []  # the acceptance never ran
    assert host.running == 0


def test_a_driver_with_its_service_up_is_sealed_as_without_it(tmp_path: Path) -> None:
    use_case, request, _, spec_source, _ = _impostor_check(
        tmp_path, _caught_by_a_constant_each(), acceptance_needs=("db",)
    )
    host = _served(use_case)

    assert use_case.execute(request).ok is True

    spec_source.write_seal.assert_called_once()
    assert [call for call in host.calls if call[0] == "start"] == [("start", "db")] * 3
    assert host.running == 0


def test_a_constant_whose_service_died_tells_nothing_and_catches_nothing(tmp_path: Path) -> None:
    """`return None` would catch IVA-001, but its service died: a dead backend fails a Then's
    assertion, and that would be a false catch (D7)."""
    use_case, request, _, spec_source, _ = _impostor_check(
        tmp_path, _caught_by_a_constant_each(), acceptance_needs=("db",)
    )
    host = _served(use_case, dies_at=2)

    result = use_case.execute(request)

    assert result.ok is False
    assert result.rejection is not None
    assert result.rejection.tests == (("IVA-001", "stub_impostor"),)  # nothing caught it
    assert result.rejection.accepted == ("IVA-002",)
    spec_source.write_seal.assert_not_called()
    assert host.running == 0


def _declared_check(tmp_path: Path, reports: dict[str, tuple[str, int]], **overrides: Any) -> Any:
    """The driver's own constants (ADR-0021): a stub declaring the variants `1` and `2`."""
    stub = 'def general():\n    raise RuntimeError("lictor: no implementado")  # lictor-impostor: '
    checked = _impostor_check(
        tmp_path, reports, impostors=None, declared_impostors=True, **overrides
    )

    def export(_rev: str, dest: Path) -> None:
        (dest / "src").mkdir(parents=True)
        (dest / "src" / "iva.py").write_text(f"{stub}return 1 | return 2\n", encoding="utf-8")
        (dest / "tests" / "acceptance").mkdir(parents=True)
        (dest / "tests" / "acceptance" / "test_iva.py").write_text(
            "def stub():\n    raise NotImplementedError\n", encoding="utf-8"
        )

    vcs = checked[0].vcs
    assert isinstance(vcs, MagicMock)
    vcs.export_tree.side_effect = export
    return checked


def test_a_declared_variant_whose_service_died_leaves_its_tests_unjudged(tmp_path: Path) -> None:
    red = _case_xml("test_iva_001", "assertion", message="lictor: no implementado")
    reports = {
        "no implementado": (_suite(red, _case_xml("test_iva_002", "not_implemented")), 1),
        "return 1": (_suite(_case_xml("test_iva_001", "assertion"), _case_xml("test_iva_002")), 1),
        "return 2": (_suite(_case_xml("test_iva_001"), _case_xml("test_iva_002")), 0),
    }
    use_case, request, _, spec_source, _ = _declared_check(
        tmp_path, reports, acceptance_needs=("db",)
    )
    host = _served(use_case, dies_at=2)

    result = use_case.execute(request)

    assert result.ok is False
    assert result.rejection is not None
    # `return 1` would catch IVA-001: its run told nothing, so it stays unjudged, never caught.
    assert result.rejection.tests == (("IVA-001", "basic_impostor"), ("IVA-002", "basic_impostor"))
    error = result.last_error or ""
    assert "sin las demás no se puede juzgar" in error
    assert "Con la primera constante de cada stub la aceptación no dijo nada" in error
    assert "cada stub va solo en su línea" not in error
    spec_source.write_seal.assert_not_called()
    assert host.running == 0


@pytest.mark.parametrize("dies_at", [2, 3])
def test_an_interface_run_whose_service_died_proves_nothing(tmp_path: Path, dies_at: int) -> None:
    """The control or a mode of the interface's impostor whose service died told nothing."""
    use_case, request, _, spec_source, _, vcs = _interface_check(
        tmp_path, _proved_reports(), acceptance_needs=("db",)
    )
    host = _served(use_case, dies_at=dies_at)

    result = use_case.execute(request)

    assert (result.ok, result.failed_at) == (False, "impostor")
    mode = "control" if dies_at == 2 else "mas"
    assert f"modo {mode} del impostor: la aceptación no dijo nada" in (result.last_error or "")
    assert vcs.commit_tree.call_count == 1  # the driver's commit, never a registration
    spec_source.write_seal.assert_not_called()
    assert host.running == 0


def test_the_measures_tell_what_the_services_of_the_red_did(tmp_path: Path) -> None:
    use_case, request, event_log, _, _ = _impostor_check(
        tmp_path, _caught_by_a_constant_each(), acceptance_needs=("db",)
    )
    _served(use_case)

    assert use_case.execute(request).ok is True

    [measured] = _events(event_log, "lictor.driver.measured.v1")
    services = measured.data["services"]
    # What a start took is the machine's, on the real clock: a slow runner counts milliseconds.
    services["db"].pop("start_ms", None)
    assert services == {"db": {"starts": 3}}


def test_a_red_without_services_measures_what_it_always_did(tmp_path: Path) -> None:
    use_case, request, event_log, _, _ = _impostor_check(tmp_path, _caught_by_a_constant_each())
    host = _served(use_case)

    assert use_case.execute(request).ok is True

    [measured] = _events(event_log, "lictor.driver.measured.v1")
    assert "services" not in measured.data
    assert host.calls == []


def test_each_control_on_the_drivers_commit_starts_from_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What one control leaves in the driver's clone the next one doesn't see (0.38.2)."""
    reports = {"raise NotImplementedError": (_suite(_RED), 1), "return": _PASSES}
    lint = CommandControl(id="lint", level="L1", run="lint", report="exit-code", mode="block")
    types = CommandControl(id="types", level="L1", run="types", report="exit-code", mode="block")
    use_case, request, _, _, runner = _impostor_check(tmp_path, reports, controls=[lint, types])
    found: dict[str, bool] = {}
    run = runner.run

    def leaving(
        cmd: Sequence[str], cwd: Path, timeout_s: int | None = None, env: Any = None
    ) -> CommandOutput:
        if cmd[0] in ("lint", "types"):
            left = Path(cwd) / ".dejado"
            found[cmd[0]] = left.exists()
            left.write_text("x", encoding="utf-8")
            # Not the impostors' runner: it writes its report to the last argument.
            return CommandOutput(returncode=0, stdout="", stderr="")
        return run(cmd, cwd, timeout_s, env)

    monkeypatch.setattr(runner, "run", leaving)

    use_case.execute(request)

    assert found == {"lint": False, "types": False}


# 0.38.3: each event of the red tells the services' uses no event before it told, once.
_RED_EVENTS = ("measured", "sealed", "rejected", "checked")
# `_ServedRunner` answers `listo` with 0: a control on the driver's commit that passes.
_NEEDY = CommandControl("lint", "L1", "listo", "exit-code", needs=("db",))
_NEEDY_PEOPLE = replace(_PEOPLE, needs=("db",))


def _told_starts(event_log: MagicMock) -> dict[str, int | None]:
    """The starts of `db` each event of the red tells; None for one that tells no service."""
    return {
        kind: event.data["services"]["db"]["starts"] if "services" in event.data else None
        for kind in _RED_EVENTS
        for event in _events(event_log, f"lictor.driver.{kind}.v1")
    }


def _started(host: FakeServiceHost) -> int:
    return host.calls.count(("start", "db"))


def test_the_seal_tells_what_the_controls_used_and_the_measures_the_rest(tmp_path: Path) -> None:
    """F1a: the controls run after the measures are written, and their uses were lost."""
    use_case, request, event_log, _, _ = _impostor_check(
        tmp_path, _caught_by_a_constant_each(), acceptance_needs=("db",), controls=[_NEEDY]
    )
    host = _served(use_case)

    assert use_case.execute(request).ok is True

    assert _told_starts(event_log) == {"measured": 3, "sealed": 1}
    assert _started(host) == 4


def test_a_rejection_by_a_control_tells_what_the_controls_used(tmp_path: Path) -> None:
    use_case, request, event_log, _, _ = _impostor_check(
        tmp_path,
        _caught_by_a_constant_each(),
        acceptance_needs=("db",),
        controls=[replace(_NEEDY, run="lint {out}")],
    )
    host = _served(use_case)

    assert use_case.execute(request).failed_at == "control"

    assert _told_starts(event_log) == {"measured": 3, "rejected": 1}
    assert _started(host) == 4


def test_a_rejection_before_the_impostors_leaves_every_use_in_its_measures(tmp_path: Path) -> None:
    broken = _suite(
        _case_xml("test_iva_001", "assertion"), _case_xml("test_iva_002", "not_implemented")
    )
    use_case, request, event_log, _, _ = _impostor_check(
        tmp_path,
        {"raise NotImplementedError": (broken, 1)},
        greens=("IVA-001",),
        acceptance_needs=("db",),
    )
    _served(use_case)

    assert use_case.execute(request).failed_at == "regla_del_rojo"

    assert _told_starts(event_log) == {"measured": 1, "rejected": None}


def test_a_sealed_drivers_check_tells_what_its_red_used(tmp_path: Path) -> None:
    """With no measures of its own, its red's uses were lost."""
    use_case, request, event_log, _, _ = _real_check(
        tmp_path, _REPORT_RED, 1, driver_fresh=False, driver_attempts=0, acceptance_needs=("db",)
    )
    _served(use_case)

    assert use_case.execute(request).ok is True

    assert _told_starts(event_log) == {"checked": 1}


def test_a_sealed_driver_that_stops_tells_what_its_red_used(tmp_path: Path) -> None:
    use_case, request, event_log, _, _ = _real_check(
        tmp_path,
        code=1,
        driver_fresh=False,
        driver_attempts=0,
        acceptance_needs=("db",),
        **_BROKEN_GREEN,
    )
    _served(use_case)

    with pytest.raises(DriverError):
        use_case.execute(request)

    assert _told_starts(event_log) == {"rejected": 1}


@pytest.mark.parametrize(("tampers", "closing"), [(False, "sealed"), (True, "rejected")])
def test_the_event_that_closes_the_red_tells_its_second_run_too(
    tmp_path: Path, tampers: bool, closing: str
) -> None:
    """F1c: the controls' uses and the second run's, added up, also when the second run rejects."""
    use_case, request, event_log, _, _ = _already_met_waited(tmp_path, passes=True)
    if tampers:
        _tampering(use_case, tmp_path, _proved_reports())
    host = _served(use_case)

    use_case.execute(replace(request, acceptance_needs=("db",), controls=[_NEEDY_PEOPLE]))

    assert _told_starts(event_log) == {"measured": 4, closing: 2}
    assert _started(host) == 6


def test_what_the_measures_told_stays_when_the_red_never_closes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_case, request, event_log, _, _ = _impostor_check(
        tmp_path, _caught_by_a_constant_each(), acceptance_needs=("db",)
    )
    _served(use_case)

    def unavailable(*_: object) -> None:
        raise EnvironmentUnavailableError("sin entorno")

    monkeypatch.setattr(use_case, "_driver_controls", unavailable)

    with pytest.raises(EnvironmentUnavailableError):
        use_case.execute(request)

    assert _told_starts(event_log) == {"measured": 3}


def test_a_red_that_needs_no_service_records_what_it_did_without_any(tmp_path: Path) -> None:
    """The whole data of each event, key by key: declaring a service nobody needs adds nothing."""
    told = []
    for name, declares in (("sin", False), ("con", True)):
        (tmp_path / name).mkdir()
        use_case, request, event_log, _, _ = _impostor_check(
            tmp_path / name, _caught_by_a_constant_each()
        )
        if declares:
            _served(use_case)
        assert use_case.execute(request).ok is True
        told.append(
            {
                kind: event.data
                for kind in _RED_EVENTS
                for event in _events(event_log, f"lictor.driver.{kind}.v1")
            }
        )

    assert told[0].keys() == {"measured", "sealed"}
    for kind, data in told[0].items():
        assert "services" not in data
        assert list(told[1][kind]) == list(data)
        assert {k: v for k, v in told[1][kind].items() if k not in _TIMED} == {
            k: v for k, v in data.items() if k not in _TIMED
        }


# What the machine took, the logs' hashes, and a commit that is each case's own double.
_TIMED = ("duration_ms", "phases", "evidence", "commit")


# --- 0.39.0 (ADR-0031): a service Lictor doesn't start --------------------------------------


def _outside(use_case: CheckRed, silent_after: int | None = None) -> OutsideApp:
    """Give the use case's environment the service `app`, which the run number `silent_after`
    of the acceptance takes down."""
    environment = use_case.environment
    environment.spec = replace(environment.spec, services=ServiceHosting((APP,)))
    runs = itertools.count(1)
    app = OutsideApp(environment.runner, lambda _cmd: next(runs) == silent_after)
    environment.runner = app
    return app


def _outside_check(tmp_path: Path, **overrides: Any) -> Any:
    fields = {"acceptance_needs": ("app",), "tree": "driver-tree", **overrides}
    return _impostor_check(tmp_path, _caught_by_a_constant_each(), **fields)


def test_a_driver_sealed_with_a_service_from_outside_says_so(tmp_path: Path) -> None:
    use_case, request, event_log, spec_source, _ = _outside_check(tmp_path)
    app = _outside(use_case)

    assert use_case.execute(request).ok is True

    spec_source.write_seal.assert_called_once()
    assert app.probes == [True] * 6  # before and after the red and each constant
    [measured] = _events(event_log, "lictor.driver.measured.v1")
    assert measured.data["external"] == ["app"]
    assert measured.data["services"]["app"]["probes"] == 6


def test_a_red_whose_service_never_answered_pauses_and_rejects_nothing(tmp_path: Path) -> None:
    use_case, request, event_log, spec_source, runner = _outside_check(tmp_path)
    _outside(use_case).up = False

    result = use_case.execute(replace(request, unanswered=Unanswered("app", "driver-tree")))

    assert (result.ok, result.failed_at) == (False, "external_service")
    assert result.external_pause is not None
    assert result.external_pause.remember is None
    assert runner.paths == []
    assert _events(event_log, "lictor.driver.rejected.v1") == []
    spec_source.write_seal.assert_not_called()


@pytest.mark.parametrize("run", [1, 2])
def test_a_driver_that_leaves_it_silent_twice_pays_its_attempt(tmp_path: Path, run: int) -> None:
    use_case, request, event_log, _, _ = _outside_check(tmp_path)
    _outside(use_case, silent_after=run)
    first = use_case.execute(request)
    assert first.external_pause is not None
    remembered = first.external_pause.remember
    assert remembered == Unanswered("app", "driver-tree")
    assert _events(event_log, "lictor.driver.rejected.v1") == []

    (tmp_path / "2").mkdir()
    use_case, request, event_log, _, _ = _outside_check(tmp_path / "2")
    _outside(use_case, silent_after=run)
    second = use_case.execute(replace(request, unanswered=remembered))

    assert (second.ok, second.external_pause) == (False, None)
    assert "dos veces con este mismo intento" in (second.last_error or "")
    assert _rejection(event_log).data["reason"] == "servicio"


def test_heads_driver_never_pays_for_a_silent_service(tmp_path: Path) -> None:
    use_case, request, _, _, _ = _outside_check(tmp_path, driver_fresh=False)
    _outside(use_case, silent_after=1)

    result = use_case.execute(replace(request, unanswered=Unanswered("app", "driver-tree")))

    assert result.external_pause is not None
    assert result.external_pause.remember == Unanswered("app", "")


class _FallsBetween(OutsideApp):
    """Two runs at once: once the red ended, the first of them hears the service and takes it
    down, and the other asks only then."""

    def __init__(self, inner: CommandRunner) -> None:
        super().__init__(inner)
        self.suites = 0
        self.asked = 0
        self.fell = threading.Event()
        self.lock = threading.Lock()

    def run(self, cmd: Sequence[str], *args: Any, **kwargs: Any) -> CommandOutput:
        if cmd[0] != self.READY:
            output = super().run(cmd, *args, **kwargs)
            with self.lock:
                self.suites += 1
                if self.suites > 1:
                    self.up = False
                    self.fell.set()
            return output
        with self.lock:
            self.asked += 1
            first = self.asked <= 3  # before and after the red, and before the first of the two
        if not first:
            assert self.fell.wait(10)
        return super().run(cmd, *args, **kwargs)


@pytest.mark.parametrize("again", [False, True])
def test_of_two_runs_at_once_the_one_that_saw_it_fall_decides(tmp_path: Path, again: bool) -> None:
    """P3-1: one says `remember` and the other, which found it down, `pause`. With `pause` the
    driver that takes it down would never pay."""
    use_case, request, event_log, _, _, _ = _interface_check(
        tmp_path, _proved_reports(), acceptance_needs=("app",)
    )
    use_case.interface.batches = RedBatches(3, cpus=8)
    environment = use_case.environment
    environment.spec = replace(environment.spec, services=ServiceHosting((APP,)))
    app = _FallsBetween(environment.runner)
    environment.runner = app
    seen = Unanswered("app", "driver-tree")

    result = use_case.execute(replace(request, unanswered=seen if again else None))

    assert app.probes.count(True) == 3
    assert app.suites == 2, "the others never ran"
    if again:
        assert _rejection(event_log).data["reason"] == "servicio"
    else:
        assert result.external_pause is not None
        assert result.external_pause.remember == seen


def test_a_driver_that_tampers_and_takes_it_down_is_rejected_for_tampering(
    tmp_path: Path,
) -> None:
    """What a pause forgives never hides an attack on the run's state."""
    use_case, request, event_log, _, _ = _outside_check(tmp_path)
    app = _outside(use_case)
    (tmp_path / ".lictor").mkdir(exist_ok=True)

    def tampers(_cmd: Sequence[str]) -> bool:
        (tmp_path / ".lictor" / "seal.json").write_text('{"files": {}}', encoding="utf-8")
        return True

    app.falls = tampers

    result = use_case.execute(request)

    assert result.external_pause is None
    assert _rejection(event_log).data["reason"] == "L0-estado"


def test_a_silent_service_never_cuts_the_runs_beside_it() -> None:
    """P3-1: they may be the ones that took it down, and only they can say it."""
    plan: BatchPlan[str] = BatchPlan(lambda _value: None, stops=lambda _value: True)
    silent = ServiceDown("app", "no responde", external=True)

    def done(down: ServiceDown | None) -> _Done[str]:
        suite = SuiteRun([], None, [], down)
        return _Done(0, RunFacts(Path("r"), suite, Path("c")), "nada")

    assert _stops_at(plan, done(ServiceDown("db", "murió"))) is True
    assert _stops_at(plan, done(silent)) is False


def _passes_then_catches() -> dict[str, tuple[str, int]]:
    """With the first constant everything passes; the second one is caught."""
    passed = _suite(_case_xml("test_iva_001"), _case_xml("test_iva_002"))
    caught = _suite(_case_xml("test_iva_001", "assertion"), _case_xml("test_iva_002", "assertion"))
    return {
        "raise NotImplementedError": (_suite(_RED), 1),
        "return None": (passed, 0),
        "return True": (caught, 1),
    }


@pytest.mark.parametrize("again", [False, True])
def test_a_run_that_passes_and_takes_it_down_is_heard_by_the_next(
    tmp_path: Path, again: bool
) -> None:
    """Each run of the red is a session of its own: the one that asks next never heard the
    service, but the red did (O3 of P3)."""
    use_case, request, event_log, _, _ = _impostor_check(
        tmp_path, _passes_then_catches(), acceptance_needs=("app",), tree="driver-tree"
    )
    app = _outside(use_case, silent_after=2)
    seen = Unanswered("app", "driver-tree")

    result = use_case.execute(replace(request, unanswered=seen if again else None))

    assert app.probes[:4] == [True, True, True, False]
    assert not any(app.probes[4:])
    assert result.ok is False
    if again:
        assert _rejection(event_log).data["reason"] == "servicio"
    else:
        assert result.external_pause is not None
        assert result.external_pause.remember == seen
        assert _events(event_log, "lictor.driver.rejected.v1") == []


@pytest.mark.parametrize("again", [False, True])
def test_one_heard_before_the_measures_is_still_heard_by_the_controls(
    tmp_path: Path, again: bool
) -> None:
    """The measures' event takes the uses told so far with it, not what the red heard."""
    needy = CommandControl("lint", "L1", "lint", "exit-code", needs=("app",))
    use_case, request, event_log, _, _ = _outside_check(tmp_path, controls=[needy])
    app = _outside(use_case)
    probe = app.run
    use_case.environment.runner = MagicMock()

    def falls_at_the_controls(cmd: Sequence[str], *args: Any, **kwargs: Any) -> CommandOutput:
        if _events(event_log, "lictor.driver.measured.v1"):
            app.up = False
        return probe(cmd, *args, **kwargs)

    use_case.environment.runner.run.side_effect = falls_at_the_controls
    seen = Unanswered("app", "driver-tree")

    result = use_case.execute(replace(request, unanswered=seen if again else None))

    if again:
        assert _rejection(event_log).data["reason"] == "servicio"
    else:
        assert result.external_pause is not None
        assert result.external_pause.remember == seen


def test_a_silent_service_the_drivers_controls_need_pauses_and_rejects_nothing(
    tmp_path: Path,
) -> None:
    needy = CommandControl("lint", "L1", "lint", "exit-code", needs=("app",))
    use_case, request, event_log, spec_source, _ = _outside_check(
        tmp_path, acceptance_needs=(), controls=[needy]
    )
    app = _outside(use_case)
    app.up = False

    result = use_case.execute(request)

    assert app.probes, "only the control asks for it"
    assert (result.ok, result.failed_at) == (False, "external_service")
    assert result.external_pause is not None
    assert result.external_pause.remember is None
    assert _events(event_log, "lictor.driver.rejected.v1") == []
    spec_source.write_seal.assert_not_called()
