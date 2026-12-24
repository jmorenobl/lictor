import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path

import pytest

from lictor.adapters.runner.fake import FakeRunner
from lictor.adapters.runner.subprocess_runner import SubprocessRunner
from lictor.adapters.vcs.git_cli import GitCli
from lictor.application.clean_turns import ExportedClone, verification_clone
from lictor.application.usecases.check_project import (
    CheckAcceptanceSpec,
    CheckProject,
    CheckProjectRequest,
    CheckProjectResult,
)
from lictor.domain.controls import CommandControl, Control, ReaderControl
from lictor.domain.errors import ConfigError, EnvironmentUnavailableError
from lictor.domain.model import CommandOutput
from lictor.domain.person_tests import DUE_VARIABLE, PersonTests, WaitRules
from lictor.domain.reports import CoverageReport
from lictor.domain.results import Executed, Judged, Read, from_failed_run
from lictor.domain.services import Service
from lictor.domain.stages import CHECK
from tests.clones import NO_EXPORT, ExportingVcs, a_clone
from tests.environments import APP, OutsideApp, PlainEnvironment
from tests.readers import FlagRunner, Leaves, ReportingRunner, all_readers, coverage_json
from tests.results import ids, seen


def test_check_project_all_controls_and_acceptance_pass(tmp_path: Path) -> None:
    runner = ReportingRunner()
    runner.set_response("echo lint", CommandOutput(returncode=0, stdout="ok", stderr=""))
    junit_xml = '<testsuites><testsuite name="s"><testcase name="test_1"/></testsuite></testsuites>'
    runner.set_report("echo test", CommandOutput(returncode=0, stdout="", stderr=""), junit_xml)
    readers = all_readers()
    use_case = CheckProject(runner=runner, readers=readers, vcs=NO_EXPORT)

    controls = [
        CommandControl(id="lint", level="L1", run="echo lint", report="exit-code"),
    ]
    acceptance = CheckAcceptanceSpec(run="echo test {out}")

    req = CheckProjectRequest(
        project_root=tmp_path,
        controls=controls,
        acceptance=acceptance,
        installed_plugins=(),
        clone=a_clone(tmp_path),
    )
    res = use_case.execute(req)

    assert res.ok is True
    assert res.failed_at is None
    assert "lint" in ids(res)
    assert seen(res, "lint").ok is True
    assert "acceptance" in ids(res)
    assert seen(res, "acceptance").ok is True
    log = tmp_path / ".lictor" / "check" / "acceptance.log"
    assert log.read_text(encoding="utf-8").startswith("Comando: echo test ")


def test_check_project_blocking_control_fails_and_stops_early(tmp_path: Path) -> None:
    runner = FakeRunner()
    runner.set_response("echo fail", CommandOutput(returncode=1, stdout="lint error", stderr=""))
    runner.set_response("echo pass", CommandOutput(returncode=0, stdout="ok", stderr=""))
    readers = all_readers()
    use_case = CheckProject(runner=runner, readers=readers, vcs=NO_EXPORT)

    controls = [
        CommandControl(id="lint", level="L1", run="echo fail", report="exit-code", mode="block"),
        CommandControl(id="types", level="L1", run="echo pass", report="exit-code", mode="block"),
    ]

    req = CheckProjectRequest(
        project_root=tmp_path, controls=controls, installed_plugins=(), clone=a_clone(tmp_path)
    )
    res = use_case.execute(req)

    assert res.ok is False
    assert res.failed_at == "lint"
    assert "types" not in ids(res)
    assert "lint error" in (res.condensed_error or "")


def test_check_project_measure_mode_does_not_block(tmp_path: Path) -> None:
    runner = FakeRunner()
    runner.set_response(
        "echo mut", CommandOutput(returncode=1, stdout="mutant survived", stderr="")
    )
    runner.set_response("echo types", CommandOutput(returncode=0, stdout="types ok", stderr=""))
    readers = all_readers()
    use_case = CheckProject(runner=runner, readers=readers, vcs=NO_EXPORT)

    controls = [
        CommandControl(
            id="mutation", level="L5", run="echo mut", report="exit-code", mode="measure"
        ),
        CommandControl(id="types", level="L1", run="echo types", report="exit-code", mode="block"),
    ]

    req = CheckProjectRequest(
        project_root=tmp_path, controls=controls, installed_plugins=(), clone=a_clone(tmp_path)
    )
    res = use_case.execute(req)

    assert res.ok is True
    assert res.failed_at is None
    assert seen(res, "mutation").ok is False
    assert seen(res, "types").ok is True


def test_check_project_level_filter(tmp_path: Path) -> None:
    runner = FakeRunner()
    runner.set_response("echo l1", CommandOutput(returncode=0, stdout="l1 ok", stderr=""))
    readers = all_readers()
    use_case = CheckProject(runner=runner, readers=readers, vcs=NO_EXPORT)

    controls = [
        CommandControl(id="l1_ctrl", level="L1", run="echo l1", report="exit-code"),
        CommandControl(id="l4_ctrl", level="L4", run="echo l4", report="exit-code"),
    ]
    acceptance = CheckAcceptanceSpec(run="echo acc")

    req = CheckProjectRequest(
        project_root=tmp_path,
        controls=controls,
        acceptance=acceptance,
        levels=["L1"],
        installed_plugins=(),
        clone=a_clone(tmp_path),
    )
    res = use_case.execute(req)

    assert res.ok is True
    assert "l1_ctrl" in ids(res)
    assert "l4_ctrl" not in ids(res)
    assert "acceptance" not in ids(res)


_ONE_SKIPPED = (
    '<testsuites><testsuite name="s"><testcase name="test_1"/>'
    '<testcase name="test_pendiente"><skipped message="no existe todavía"/></testcase>'
    "</testsuite></testsuites>"
)


@pytest.mark.parametrize(("max_skipped", "ok"), [(None, True), (1, True), (0, False)])
def test_check_applies_the_skipped_cases_a_control_admits(
    tmp_path: Path, max_skipped: int | None, ok: bool
) -> None:
    runner = ReportingRunner()
    runner.set_report("suite", CommandOutput(returncode=0, stdout="", stderr=""), _ONE_SKIPPED)
    control = CommandControl(
        id="person", level="L2", run="suite {out}", report="junit", max_skipped=max_skipped
    )
    request = CheckProjectRequest(
        project_root=tmp_path,
        controls=[control],
        installed_plugins=(),
        closed_work=True,
        clone=a_clone(tmp_path),
    )

    result = CheckProject(runner=runner, readers=all_readers(), vcs=NO_EXPORT).execute(request)

    assert result.ok is ok
    if not ok:
        assert "test_pendiente: no existe todavía" in (result.condensed_error or "")


def test_the_skipped_cases_dont_block_work_still_open(tmp_path: Path) -> None:
    """HEAD before an attempt and the driver's commit still have skipped cases: the limit is
    `lictor check`'s only, so neither the start contract nor the red check applies it."""
    runner = ReportingRunner()
    runner.set_report("suite", CommandOutput(returncode=0, stdout="", stderr=""), _ONE_SKIPPED)
    control = CommandControl(
        id="person", level="L2", run="suite {out}", report="junit", max_skipped=0
    )
    request = CheckProjectRequest(
        project_root=tmp_path, controls=[control], installed_plugins=(), clone=a_clone(tmp_path)
    )

    assert (
        CheckProject(runner=runner, readers=all_readers(), vcs=NO_EXPORT).execute(request).ok
        is True
    )


# ADR-0026: every control command is told what is due; a case that waits is judged with it.
_WAITING = (
    '<testsuites><testsuite name="s"><testcase name="test_1"/>'
    '<testcase classname="m" name="test_espera">'
    '<skipped type="pytest.skip" message="lictor: espera a B-1: falta"/></testcase>'
    "</testsuite></testsuites>"
)


def _waiting(
    tmp_path: Path, waits: WaitRules | None, **control: object
) -> tuple[CheckProjectResult, ReportingRunner]:
    runner = ReportingRunner()
    ended = CommandOutput(returncode=0, stdout="", stderr="")
    runner.set_report("suite", ended, _WAITING)
    runner.set_report("acc", ended, '<testsuite><testcase name="a"/></testsuite>')
    junit = CommandControl(id="person", level="L2", run="suite {out}", report="junit", **control)
    request = CheckProjectRequest(
        project_root=tmp_path,
        controls=[junit],
        acceptance=CheckAcceptanceSpec(run="acc {out}"),
        installed_plugins=(),
        closed_work=True,
        waits=waits,
        clone=a_clone(tmp_path),
    )
    return CheckProject(runner=runner, readers=all_readers(), vcs=NO_EXPORT).execute(
        request
    ), runner


def test_every_control_is_told_what_is_due_and_the_acceptance_never(tmp_path: Path) -> None:
    result, runner = _waiting(tmp_path, WaitRules.of(["C-1", "A-1"], ["A-1", "B-1", "C-1"]))

    control, acceptance = runner.calls
    assert control["env"] == {DUE_VARIABLE: "A-1 C-1"}
    assert DUE_VARIABLE not in (acceptance["env"] or {})
    people = _people(result)
    assert [case.name for case in people.waiting] == ["test_espera"]


def test_without_rules_nothing_is_told_nor_judged(tmp_path: Path) -> None:
    result, runner = _waiting(tmp_path, None, max_skipped=0)

    assert runner.calls[0]["env"] is None
    assert result.ok is False  # a plain skip, as before


def test_without_the_variable_nothing_reaches_the_command(tmp_path: Path) -> None:
    result, runner = _waiting(tmp_path, WaitRules.of(None, ["B-1"]))

    assert runner.calls[0]["env"] is None
    assert result.ok is False
    assert "sin LICTOR_DUE todo test tiene que correr" in (result.condensed_error or "")


def test_a_case_that_waits_is_no_skip_for_the_closed_work(tmp_path: Path) -> None:
    result, _ = _waiting(tmp_path, WaitRules.of([], ["B-1"]), max_skipped=0)

    assert result.ok is True


def test_a_case_whose_scenario_is_due_fails_its_control(tmp_path: Path) -> None:
    result, _ = _waiting(tmp_path, WaitRules.of(["B-1"], ["B-1"]))

    assert result.ok is False
    assert result.failed_at == "person"
    assert "m::test_espera saltó cuando ya le tocaba" in (result.condensed_error or "")


def test_an_overdue_case_of_a_measure_control_doesnt_block(tmp_path: Path) -> None:
    result, _ = _waiting(tmp_path, WaitRules.of(["B-1"], ["B-1"]), mode="measure")

    assert result.ok is True
    assert [failure.id for failure in result.failures] == ["person"]


def _people(result: CheckProjectResult) -> PersonTests:
    outcome = result.controls[0].outcome
    assert isinstance(outcome, Executed)
    assert isinstance(outcome.judgement, Judged)
    assert outcome.judgement.people is not None
    return outcome.judgement.people


def _project(tmp_path: Path, stdout: str, code: int) -> tuple[CheckProject, CheckProjectRequest]:
    runner = FakeRunner()
    runner.set_response("suite", CommandOutput(returncode=code, stdout=stdout, stderr="fallo"))
    readers = all_readers()
    use_case = CheckProject(runner=runner, readers=readers, vcs=NO_EXPORT)
    control = CommandControl(id="mut", level="L5", run="suite", report="exit-code", mode="measure")
    junit = CommandControl(id="unit", level="L2", run="suite --out {out}", report="junit")
    return use_case, CheckProjectRequest(
        project_root=tmp_path,
        controls=[control, junit],
        installed_plugins=(),
        clone=a_clone(tmp_path),
    )


def test_check_project_does_not_reuse_an_old_report(tmp_path: Path) -> None:
    use_case, request = _project(tmp_path, "", 0)
    runs = tmp_path / ".lictor" / "check"
    runs.mkdir(parents=True)
    old = '<testsuite><testcase name="test_viejo"/></testsuite>'
    (runs / "unit.xml").write_text(old, encoding="utf-8")

    result = use_case.execute(request)

    assert seen(result, "unit").ok is False
    assert not (runs / "unit.xml").exists()


def test_check_project_records_the_output_of_a_measure_control(tmp_path: Path) -> None:
    use_case, request = _project(tmp_path, "salida de medida", 7)

    result = use_case.execute(request)

    measured = seen(result, "mut")
    assert (measured.ok, measured.exit_code, measured.mode) == (False, 7, "measure")
    assert measured.output_path is not None
    assert "salida de medida" in (tmp_path / measured.output_path).read_text(encoding="utf-8")


def test_check_project_skips_a_control_whose_path_the_working_tree_lacks(tmp_path: Path) -> None:
    runner = FakeRunner()
    use_case = CheckProject(runner=runner, readers=all_readers(), vcs=NO_EXPORT)
    unit = CommandControl(
        id="unit",
        level="L2",
        run="pytest tests/unit --junitxml {out}",
        report="junit",
        when_exists="tests/unit",
    )

    res = use_case.execute(
        CheckProjectRequest(
            project_root=tmp_path, controls=[unit], installed_plugins=(), clone=a_clone(tmp_path)
        )
    )

    assert res.ok is True
    assert runner.calls == []
    assert "tests/unit" in (seen(res, "unit").skipped or "")


def test_check_project_runs_a_control_whose_path_the_working_tree_has(tmp_path: Path) -> None:
    clone = a_clone(tmp_path)
    (clone.tree / "tests" / "unit").mkdir(parents=True)
    runner = FakeRunner()
    runner.set_response("lint", CommandOutput(returncode=0, stdout="", stderr=""))
    use_case = CheckProject(runner=runner, readers=all_readers(), vcs=NO_EXPORT)
    lint = CommandControl(
        id="lint", level="L1", run="lint tests/unit", report="exit-code", when_exists="tests/unit"
    )

    res = use_case.execute(
        CheckProjectRequest(
            project_root=tmp_path, controls=[lint], installed_plugins=(), clone=clone
        )
    )

    assert res.ok is True
    assert len(runner.calls) == 1
    assert seen(res, "lint").skipped is None


@pytest.mark.parametrize(
    ("installed", "runs"),
    [(("xdist.plugin",), False), (("pytest_cov.plugin",), True), ((), False)],
)
def test_check_project_skips_a_control_whose_plugin_the_environment_lacks(
    tmp_path: Path, installed: tuple[str, ...], runs: bool
) -> None:
    runner = FakeRunner()
    runner.set_response("cov", CommandOutput(returncode=0, stdout="", stderr=""))
    use_case = CheckProject(runner=runner, readers=all_readers(), vcs=NO_EXPORT)
    cov = CommandControl(
        id="coverage",
        level="L2",
        run="cov",
        mode="measure",
        when_plugin="pytest_cov.plugin",
        report="exit-code",
    )

    res = use_case.execute(
        CheckProjectRequest(
            project_root=tmp_path,
            controls=[cov],
            installed_plugins=installed,
            clone=a_clone(tmp_path),
        )
    )

    assert res.ok is True
    assert len(runner.calls) == int(runs)
    skipped = seen(res, "coverage").skipped
    assert (skipped is None) == runs
    assert runs or "pytest_cov.plugin" in (skipped or "")


OK = CommandOutput(returncode=0, stdout="", stderr="")
BAD = CommandOutput(returncode=1, stdout="mal", stderr="")
JUNIT_OK = '<testsuite><testcase name="test_1"/></testsuite>'


def _three(runner: FakeRunner) -> tuple[CheckProject, list[CommandControl], CheckAcceptanceSpec]:
    use_case = CheckProject(runner, all_readers(), vcs=NO_EXPORT)
    controls = [
        CommandControl("lint", "L1", "lint", report="exit-code"),
        CommandControl("types", "L1", "types", report="exit-code"),
        CommandControl("unit", "L2", "unit", report="exit-code"),
    ]
    return use_case, controls, CheckAcceptanceSpec("acc --junitxml {out}", "junit")


def test_keep_going_runs_everything_and_reports_the_first_failure(tmp_path: Path) -> None:
    runner = FakeRunner()
    runner.set_response("lint", BAD)
    runner.set_response("types", BAD)
    runner.set_response("unit", OK)
    runner.set_response("acc", CommandOutput(0, stdout=JUNIT_OK, stderr=""))
    use_case, controls, acceptance = _three(runner)

    res = use_case.execute(
        CheckProjectRequest(
            tmp_path,
            controls,
            acceptance,
            keep_going=True,
            installed_plugins=(),
            clone=a_clone(tmp_path),
        )
    )

    assert res.ok is False
    assert res.failed_at == "lint"
    assert ids(res) == ["lint", "types", "unit", "acceptance"]
    assert "Falló lint" in (res.condensed_error or "")


def test_without_keep_going_acceptance_doesnt_run_after_a_failure(tmp_path: Path) -> None:
    runner = FakeRunner()
    runner.set_response("lint", BAD)
    use_case, controls, acceptance = _three(runner)

    res = use_case.execute(
        CheckProjectRequest(
            tmp_path, controls, acceptance, installed_plugins=(), clone=a_clone(tmp_path)
        )
    )

    assert ids(res) == ["lint"]
    assert len(runner.calls) == 1


def test_a_failing_acceptance_is_reported_after_passing_controls(tmp_path: Path) -> None:
    runner = FakeRunner()
    for name in ("lint", "types", "unit"):
        runner.set_response(name, OK)
    failing = '<testsuite><testcase name="t"><failure message="no"/></testcase></testsuite>'
    runner.set_response("acc", CommandOutput(1, stdout=failing, stderr=""))
    use_case, controls, acceptance = _three(runner)

    res = use_case.execute(
        CheckProjectRequest(
            tmp_path, controls, acceptance, installed_plugins=(), clone=a_clone(tmp_path)
        )
    )

    assert (res.ok, res.failed_at) == (False, "acceptance")


def test_controls_are_chosen_by_id_and_level_together(tmp_path: Path) -> None:
    runner = FakeRunner()
    runner.set_response("lint", OK)
    runner.set_response("unit", OK)
    use_case, controls, acceptance = _three(runner)

    by_id = use_case.execute(
        CheckProjectRequest(
            tmp_path,
            controls,
            acceptance,
            control_ids=["unit", "lint"],
            installed_plugins=(),
            clone=a_clone(tmp_path),
        )
    )
    both = use_case.execute(
        CheckProjectRequest(
            tmp_path,
            controls,
            acceptance,
            levels=["L1"],
            control_ids=["unit", "lint"],
            installed_plugins=(),
            clone=a_clone(tmp_path),
        )
    )

    assert ids(by_id) == ["lint", "unit"]
    assert ids(both) == ["lint"]


def test_acceptance_is_chosen_by_its_id(tmp_path: Path) -> None:
    runner = FakeRunner()
    runner.set_response("acc", CommandOutput(0, stdout=JUNIT_OK, stderr=""))
    use_case, controls, acceptance = _three(runner)

    res = use_case.execute(
        CheckProjectRequest(
            tmp_path,
            controls,
            acceptance,
            control_ids=["acceptance"],
            installed_plugins=(),
            clone=a_clone(tmp_path),
        )
    )

    assert ids(res) == ["acceptance"]


def test_an_id_that_names_nothing_is_refused(tmp_path: Path) -> None:
    use_case, controls, acceptance = _three(FakeRunner())

    with pytest.raises(ConfigError, match="No hay ningún control mutacion"):
        use_case.execute(
            CheckProjectRequest(
                tmp_path,
                controls,
                acceptance,
                control_ids=["mutacion"],
                installed_plugins=(),
                clone=a_clone(tmp_path),
            )
        )


def test_commands_run_in_the_tree_and_leave_evidence_apart(tmp_path: Path) -> None:
    clone, evidence = a_clone(tmp_path), tmp_path / "proyecto" / ".lictor" / "check"
    tree = clone.tree
    runner = FakeRunner()
    runner.set_response("lint", BAD)
    use_case, controls, _ = _three(runner)

    res = use_case.execute(
        CheckProjectRequest(
            tmp_path / "proyecto",
            controls[:1],
            evidence_dir=evidence,
            installed_plugins=(),
            clone=clone,
        )
    )

    assert runner.calls[0]["cwd"] == tree
    assert (evidence / "lint.log").read_text(encoding="utf-8").startswith("Comando: ")
    assert seen(res, "lint").output_path == ".lictor/check/lint.log"


def test_a_control_whose_path_the_checked_tree_removed_fails(tmp_path: Path) -> None:
    use_case = CheckProject(FakeRunner(), all_readers(), vcs=NO_EXPORT)
    unit = CommandControl("unit", "L2", "u {out}", "junit", when_exists="tests/unit")

    res = use_case.execute(
        CheckProjectRequest(
            tmp_path,
            [unit],
            deleted=["tests/unit/test_a.py"],
            installed_plugins=(),
            clone=a_clone(tmp_path),
        )
    )

    assert res.ok is False
    assert "elimina tests/unit" in (seen(res, "unit").error or "")


class _MutationRunner(FakeRunner):
    """Writes the counts a mutation pass leaves at `{out}`."""

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None = None,
        env: Mapping[str, str] | None = None,
    ) -> CommandOutput:
        Path(cmd[-1]).write_text('{"killed": 9, "survived": 1, "total": 10}', encoding="utf-8")
        return super().run(cmd, cwd, timeout_s, env)


@pytest.mark.parametrize(("minimum", "ok"), [(95, False), (90, True), (None, True)])
def test_a_mutation_control_passes_only_from_its_minimum(
    tmp_path: Path, minimum: float | None, ok: bool
) -> None:
    use_case = CheckProject(_MutationRunner(), all_readers(), vcs=NO_EXPORT)
    control = CommandControl("mut", "L5", "mut {out}", "mutation", min_score=minimum)

    res = use_case.execute(
        CheckProjectRequest(tmp_path, [control], installed_plugins=(), clone=a_clone(tmp_path))
    )

    assert res.ok is ok
    error = seen(res, "mut").error or ""
    assert ("no llega al mínimo de 95 %" in error) is not ok


# --- ADR-0008: a reader in `lictor check` ---

_UNIT = CommandControl("unit", "L2", "pytest tests/unit --junitxml {out}", "junit")
_READER = ReaderControl(
    "coverage", "L2", "unit", "--cov-report=json:{out}", mode="measure", when_plugin="cov.p"
)
_LINT = CommandControl("lint", "L1", "lint", "exit-code")
_GREEN = '<testsuite><testcase name="test_a"/></testsuite>'
_RED = '<testsuite><testcase name="test_a"><failure message="m">t</failure></testcase></testsuite>'


def _check(
    tmp_path: Path,
    leaves: Leaves,
    controls: Sequence[Control] = (_LINT, _UNIT, _READER),
    installed: Sequence[str] = ("cov.p",),
    **fields: object,
) -> tuple[CheckProjectResult, FlagRunner]:
    runner = FlagRunner({"pytest": leaves})
    request = CheckProjectRequest(
        tmp_path,
        controls,
        installed_plugins=installed,
        evidence_dir=tmp_path / "check",
        clone=a_clone(tmp_path),
    )
    result = CheckProject(runner, all_readers(), vcs=NO_EXPORT).execute(replace(request, **fields))
    return result, runner


def _unit_command(runner: FlagRunner) -> list[str]:
    return [str(t) for t in next(c["cmd"] for c in runner.calls if c["cmd"][0] == "pytest")]


def test_check_control_coverage_also_runs_unit_and_says_why(tmp_path: Path) -> None:
    result, _ = _check(
        tmp_path, Leaves(junit=_GREEN, coverage=coverage_json(1, 2)), control_ids=["coverage"]
    )

    assert ids(result) == ["unit", "coverage"]
    (added,) = result.added
    assert added.sentence == "Se ejecuta también unit, cuya ejecución lee coverage"
    assert seen(result, "coverage").score == CoverageReport(1, 2).score


def test_check_an_added_unit_that_fails_fails_the_check(tmp_path: Path) -> None:
    result, _ = _check(
        tmp_path, Leaves(junit=_RED, returncode=1), control_ids=["coverage"], keep_going=True
    )

    assert (result.ok, result.failed_at) == (False, "unit")
    assert "unit se ejecutó como" in (result.condensed_error or "")


def test_check_a_level_that_splits_the_pair_brings_unit(tmp_path: Path) -> None:
    reader = replace(_READER, level="L4")
    result, _ = _check(
        tmp_path, Leaves(junit=_GREEN), controls=(_LINT, _UNIT, reader), levels=["L4"]
    )

    assert ids(result) == ["unit", "coverage"]


def test_check_doesnt_add_unit_for_a_reader_without_its_plugin(tmp_path: Path) -> None:
    result, runner = _check(tmp_path, Leaves(junit=_GREEN), installed=(), control_ids=["coverage"])

    assert ids(result) == ["coverage"]
    assert runner.calls == []
    assert "cov.p" in (seen(result, "coverage").skipped or "")
    assert result.added == ()


def test_check_control_unit_runs_the_same_unit_as_the_whole_check(tmp_path: Path) -> None:
    """ADR-0008, point 4: a failure reproduces the same, whatever was selected."""
    leaves = Leaves(junit=_GREEN, coverage=coverage_json(1, 2))
    alone, alone_runner = _check(tmp_path / "a", leaves, control_ids=["unit"])
    whole, whole_runner = _check(tmp_path / "b", leaves)

    def shape(runner: FlagRunner, root: Path) -> list[str]:
        return [t.replace(str(root), "<root>") for t in _unit_command(runner)]

    assert shape(alone_runner, tmp_path / "a") == shape(whole_runner, tmp_path / "b")
    # Alone, its coverage report is written and nobody reads it.
    assert ids(alone) == ["unit"]
    assert (tmp_path / "a" / "check" / "coverage.xml").is_file()
    assert seen(whole, "coverage").score == CoverageReport(1, 2).score


def test_check_keeps_going_past_a_red_unit_and_scores_it(tmp_path: Path) -> None:
    unit = replace(_UNIT, mode="block")
    result, _ = _check(
        tmp_path,
        Leaves(junit=_RED, coverage=coverage_json(1, 2), returncode=1),
        controls=(unit, _READER),
        keep_going=True,
    )

    assert (result.ok, result.failed_at) == (False, "unit")
    read = next(e.outcome for e in result.controls if e.control.id == "coverage")
    assert isinstance(read, Read)
    assert from_failed_run(read, result.controls) is True


def test_check_marks_a_unit_that_got_the_arguments_of_a_check_reader(tmp_path: Path) -> None:
    late = replace(_READER, stage=CHECK)
    result, _ = _check(tmp_path, Leaves(junit=_GREEN), controls=(_UNIT, late))

    assert result.lent == {"unit": " (con los argumentos de coverage, que solo corre en check)"}


def test_check_doesnt_mark_a_unit_whose_reader_runs_in_every_attempt(tmp_path: Path) -> None:
    result, _ = _check(tmp_path, Leaves(junit=_GREEN))

    assert result.lent == {}


def test_check_names_no_command_for_a_unit_that_couldnt_run(tmp_path: Path) -> None:
    """A unit whose path the checked tree removed ran nothing: there is no command to name."""
    unit = replace(_UNIT, when_exists="tests/unit")
    result, runner = _check(
        tmp_path, Leaves(junit=_GREEN), controls=(unit, _READER), deleted=["tests/unit/test_a.py"]
    )

    assert runner.calls == []
    assert result.failed_at == "unit"
    assert "se ejecutó como" not in (result.condensed_error or "")


def test_check_doesnt_mark_a_skipped_unit_with_the_arguments_it_never_got(tmp_path: Path) -> None:
    unit = replace(_UNIT, when_exists="tests/unit")
    late = replace(_READER, stage=CHECK)
    result, _ = _check(tmp_path, Leaves(junit=_GREEN), controls=(unit, late))

    assert seen(result, "unit").skipped is not None
    assert result.lent == {}


def test_every_control_that_fails_says_why_whatever_its_mode(tmp_path: Path) -> None:
    """H1 of 0.20.0: a measure that fails is said too, and its whole failure is kept."""
    runner = FakeRunner()
    runner.set_response("echo mut", CommandOutput(returncode=1, stdout="sobrevive m1", stderr=""))
    runner.set_response("echo fail", CommandOutput(returncode=1, stdout="lint error", stderr=""))
    controls = [
        CommandControl(
            id="mutation", level="L5", run="echo mut", report="exit-code", mode="measure"
        ),
        CommandControl(id="lint", level="L1", run="echo fail", report="exit-code", mode="block"),
    ]
    req = CheckProjectRequest(
        project_root=tmp_path,
        controls=controls,
        installed_plugins=(),
        keep_going=True,
        clone=a_clone(tmp_path),
    )

    res = CheckProject(runner=runner, readers=all_readers(), vcs=NO_EXPORT).execute(req)

    assert [(f.id, f.mode) for f in res.failures] == [("mutation", "measure"), ("lint", "block")]
    assert [f.id for f in res.blocked] == ["lint"]
    assert "sobrevive m1" in res.failures[0].condensed()
    assert not res.failures[0].condensed().startswith("Falló")
    whole = tmp_path / ".lictor" / "check" / "mutation.error.txt"
    assert whole.read_text(encoding="utf-8").startswith("Falló mutation\n")


def test_a_minimum_of_coverage_with_no_code_to_measure_doesnt_block_the_check(
    tmp_path: Path,
) -> None:
    """S18: a base just set up has nothing to measure; its minimum waits for the first green."""
    reader = replace(_READER, min_score=90.0, mode="block")

    result, _ = _check(
        tmp_path,
        Leaves(junit=_GREEN, coverage=coverage_json(0, 0)),
        controls=(_LINT, _UNIT, reader),
        control_ids=["coverage"],
        unstarted=True,
    )

    assert result.ok
    assert result.not_measured == ("coverage",)
    assert result.blocked == ()
    assert [(f.id, f.mode) for f in result.failures] == [("coverage", "measure")]


def test_a_minimum_of_coverage_that_measured_code_still_blocks(tmp_path: Path) -> None:
    reader = replace(_READER, min_score=90.0, mode="block")

    result, _ = _check(
        tmp_path,
        Leaves(junit=_GREEN, coverage=coverage_json(1, 2)),
        controls=(_LINT, _UNIT, reader),
        control_ids=["coverage"],
        unstarted=True,
    )

    assert not result.ok
    assert result.not_measured == ()
    assert [f.id for f in result.blocked] == ["coverage"]


def test_nothing_to_measure_blocks_once_a_scenario_was_green(tmp_path: Path) -> None:
    """Fable's B1 of the PR: with a green in git, a `--cov` that measures nothing is a fault."""
    reader = replace(_READER, min_score=90.0, mode="block")

    result, _ = _check(
        tmp_path,
        Leaves(junit=_GREEN, coverage=coverage_json(0, 0)),
        controls=(_LINT, _UNIT, reader),
        control_ids=["coverage"],
    )

    assert not result.ok
    assert result.not_measured == ()
    assert [f.id for f in result.blocked] == ["coverage"]


# Services (0.38.1): `check` starts what its commands need, in its own tree, with no snapshot.
_DB = Service("db", "serve {port}", "listo", ports=("port",))


def _served(runner: FakeRunner) -> PlainEnvironment:
    return PlainEnvironment(runner, services=(_DB,))


def test_a_control_that_needs_a_service_hears_its_port(tmp_path: Path) -> None:
    runner = FakeRunner()
    environment = _served(runner)
    controls = [
        CommandControl(id="lint", level="L1", run="echo lint", report="exit-code"),
        CommandControl(id="api", level="L2", run="echo api", report="exit-code", needs=("db",)),
    ]

    res = CheckProject(runner, all_readers(), environment, vcs=NO_EXPORT).execute(
        CheckProjectRequest(
            project_root=tmp_path, controls=controls, installed_plugins=(), clone=a_clone(tmp_path)
        )
    )

    assert res.ok is True
    [lint, ready, api] = runner.calls
    assert lint["env"] is None
    assert ready["cmd"] == ["listo"]
    assert api["env"] == {"LICTOR_SERVICE_DB_PORT_PORT": "40000"}
    assert [use.id for use in res.services] == ["db"]
    assert environment.host.running == 0


def test_a_service_that_doesnt_start_leaves_its_control_unrun(tmp_path: Path) -> None:
    runner = FakeRunner()
    environment = _served(runner)
    environment.host.refused.add("db")
    controls = [
        CommandControl(id="api", level="L2", run="echo api", report="exit-code", needs=("db",)),
    ]

    res = CheckProject(runner, all_readers(), environment, vcs=NO_EXPORT).execute(
        CheckProjectRequest(
            project_root=tmp_path, controls=controls, installed_plugins=(), clone=a_clone(tmp_path)
        )
    )

    assert res.ok is False
    assert res.failed_at == "api"
    assert "'db'" in (res.condensed_error or "")
    assert runner.calls == []
    assert "no arrancó" in (res.services[0].broken or "")


def test_an_acceptance_whose_service_doesnt_start_never_runs(tmp_path: Path) -> None:
    runner = FakeRunner()
    environment = _served(runner)
    environment.host.refused.add("db")

    res = CheckProject(runner, all_readers(), environment, vcs=NO_EXPORT).execute(
        CheckProjectRequest(
            project_root=tmp_path,
            controls=[],
            acceptance=CheckAcceptanceSpec(run="echo test {out}", needs=("db",)),
            installed_plugins=(),
            clone=a_clone(tmp_path),
        )
    )

    assert (res.ok, res.failed_at, res.acceptance) == (False, "acceptance", None)
    assert "'db'" in (res.condensed_error or "")
    assert runner.calls == []


def test_without_needs_check_opens_no_service(tmp_path: Path) -> None:
    runner = FakeRunner()
    environment = _served(runner)
    controls = [CommandControl(id="lint", level="L1", run="echo lint", report="exit-code")]

    res = CheckProject(runner, all_readers(), environment, vcs=NO_EXPORT).execute(
        CheckProjectRequest(
            project_root=tmp_path, controls=controls, installed_plugins=(), clone=a_clone(tmp_path)
        )
    )

    assert res.ok is True
    assert res.services == ()
    assert environment.host.calls == []


class _Leaving(FakeRunner):
    """Runs nothing; `actions` say what each command does to its clone, and `found` what each
    saw there when it started."""

    def __init__(self, actions: Mapping[str, Callable[[Path], None]]) -> None:
        super().__init__()
        self.actions = actions
        self.found: dict[str, list[str]] = {}

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None = None,
        env: Mapping[str, str] | None = None,
        stdin: str | None = None,
    ) -> CommandOutput:
        tree = Path(cwd)
        self.found.setdefault(cmd[0], []).append(
            " ".join(sorted(str(p.relative_to(tree)) for p in tree.rglob("*")))
        )
        if action := self.actions.get(cmd[0]):
            action(tree)
        return super().run(cmd, cwd, timeout_s, env, stdin)


def _committed(tmp_path: Path) -> tuple[ExportingVcs, ExportedClone]:
    """A commit with `tests/unit/test_a.py`, and a clone of it."""
    commit = tmp_path / "commit"
    (commit / "tests" / "unit").mkdir(parents=True)
    (commit / "tests" / "unit" / "test_a.py").write_text("ok\n", encoding="utf-8")
    clone = a_clone(tmp_path)
    shutil.copytree(commit, clone.tree, dirs_exist_ok=True)
    return ExportingVcs(commit), clone


def _rm_tests(tree: Path) -> None:
    shutil.rmtree(tree / "tests")


def test_a_path_a_command_removed_is_back_for_the_next_ones_when_exists(tmp_path: Path) -> None:
    """Without the restore, the second control was skipped: «No existe tests/unit»."""
    vcs, clone = _committed(tmp_path)
    runner = _Leaving({"lint": _rm_tests})
    controls = [
        CommandControl(id="lint", level="L1", run="lint", report="exit-code"),
        CommandControl(
            id="unit", level="L2", run="unit", report="exit-code", when_exists="tests/unit"
        ),
    ]

    res = CheckProject(runner, all_readers(), vcs=vcs).execute(
        CheckProjectRequest(tmp_path, controls, installed_plugins=(), clone=clone)
    )

    assert seen(res, "unit").skipped is None
    assert runner.found["unit"] == ["tests tests/unit tests/unit/test_a.py"]
    lint = res.controls[0].outcome
    assert isinstance(lint, Executed)
    assert lint.ran.left.restored == ("tests/unit/test_a.py",)


def test_the_acceptance_after_the_last_control_starts_from_the_commit(tmp_path: Path) -> None:
    """What the last control left doesn't reach the acceptance (A3 of the P7-C review)."""
    vcs, clone = _committed(tmp_path)
    runner = _Leaving({"lint": _rm_tests})
    controls = [CommandControl(id="lint", level="L1", run="lint", report="exit-code")]

    CheckProject(runner, all_readers(), vcs=vcs).execute(
        CheckProjectRequest(
            tmp_path,
            controls,
            installed_plugins=(),
            clone=clone,
            acceptance=CheckAcceptanceSpec(run="acc {out}"),
        )
    )

    assert runner.found["acc"] == ["tests tests/unit tests/unit/test_a.py"]


def test_a_restore_that_fails_stops_the_check_before_the_next_command(tmp_path: Path) -> None:
    """Never a verdict on what the clone no longer is: the check couldn't run (exit 40)."""
    clone = a_clone(tmp_path)
    (clone.tree / "f.txt").write_text("versionado\n", encoding="utf-8")
    vcs = ExportingVcs(tmp_path / "no-existe")

    def change(tree: Path) -> None:
        (tree / "f.txt").write_text("otro contenido\n", encoding="utf-8")

    runner = _Leaving({"lint": change})
    controls = [
        CommandControl(id="lint", level="L1", run="lint", report="exit-code"),
        CommandControl(id="unit", level="L2", run="unit", report="exit-code"),
    ]

    with pytest.raises(EnvironmentUnavailableError):
        CheckProject(runner, all_readers(), vcs=vcs).execute(
            CheckProjectRequest(tmp_path, controls, installed_plugins=(), clone=clone)
        )
    assert list(runner.found) == ["lint"]


def test_each_command_of_check_starts_from_the_commit(tmp_path: Path) -> None:
    """H3 of P7 with real git and real processes: `mutation` leaves `mutants/` (ignored) with a
    failing test and changes a versioned file; `suite`, pytest with no path, runs after it and
    is green; what was there before the first command stays."""
    project = tmp_path / "proyecto"
    (project / "tests").mkdir(parents=True)
    (project / "tests" / "test_ok.py").write_text("def test_ok():\n    pass\n", encoding="utf-8")
    (project / ".gitignore").write_text("mutants/\n", encoding="utf-8")
    (project / "README.md").write_text("# p\n", encoding="utf-8")
    (project / "leave.py").write_text(
        "from pathlib import Path\n"
        "Path('mutants/tests').mkdir(parents=True)\n"
        "Path('mutants/tests/test_roto.py').write_text('def test_roto():\\n    assert False\\n')\n"
        "Path('README.md').write_text('cambiado por la orden\\n')\n",
        encoding="utf-8",
    )
    (project / "probe.py").write_text(
        "from pathlib import Path\n"
        "assert Path('prep/marca').is_file()\n"
        "assert Path('README.md').read_text() == '# p\\n'\n",
        encoding="utf-8",
    )
    for args in (
        ["init", "-q", "-b", "main"],
        ["add", "."],
        ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "base"],
    ):
        subprocess.run(["git", *args], cwd=project, check=True, capture_output=True)
    vcs = GitCli(project)
    python = sys.executable
    controls = [
        CommandControl(id="mutation", level="L4", run=f"{python} leave.py", report="exit-code"),
        CommandControl(id="probe", level="L4", run=f"{python} probe.py", report="exit-code"),
        CommandControl(
            id="suite",
            level="L2",
            run=f"{python} -m pytest -q -p no:cacheprovider -p no:randomly --junitxml {{out}}",
            report="junit",
        ),
    ]

    with verification_clone(vcs, "HEAD", project) as clone:
        (clone.tree / "prep").mkdir()
        (clone.tree / "prep" / "marca").write_text("de prepare", encoding="utf-8")
        res = CheckProject(SubprocessRunner(), all_readers(), vcs=vcs).execute(
            CheckProjectRequest(
                project,
                controls,
                installed_plugins=(),
                clone=clone,
                evidence_dir=tmp_path / "evidencia",
                keep_going=True,
            )
        )

    assert res.ok is True, res.condensed_error
    mutation = res.controls[0].outcome
    assert isinstance(mutation, Executed)
    assert mutation.ran.left.left_behind == ("mutants/",)
    assert mutation.ran.left.restored == ("README.md",)


def _db_file(tree: Path) -> None:
    (tree / "db.sqlite").write_text("estado", encoding="utf-8")


def test_the_clone_comes_back_before_a_shared_service_is_reset(tmp_path: Path) -> None:
    """0.38.2: what appeared in the clone while a command ran, its service's included, goes;
    then the service's `reset` runs, on the commit's tree, and it stays up for the next one."""
    runner = _Leaving({"listo": _db_file})
    db = replace(_DB, reset="limpia")
    environment = PlainEnvironment(runner, services=(db,))
    controls = [
        CommandControl(id="api", level="L2", run="api", report="exit-code", needs=("db",)),
        CommandControl(id="e2e", level="L2", run="e2e", report="exit-code", needs=("db",)),
    ]

    res = CheckProject(runner, all_readers(), environment, vcs=NO_EXPORT).execute(
        CheckProjectRequest(tmp_path, controls, installed_plugins=(), clone=a_clone(tmp_path))
    )

    assert res.ok is True
    assert [call["cmd"][0] for call in runner.calls] == ["listo", "api", "limpia", "e2e"]
    assert runner.found["limpia"] == [""]
    assert runner.found["e2e"] == [""]
    api = res.controls[0].outcome
    assert isinstance(api, Executed)
    assert api.ran.left.left_behind == ("db.sqlite",)
    assert environment.host.running == 0


def test_the_clone_comes_back_before_the_acceptances_service_is_reset(tmp_path: Path) -> None:
    """The same order for the acceptance: the commit's tree first, then the service's `reset`."""
    runner = _Leaving({"api": _db_file})
    environment = PlainEnvironment(runner, services=(replace(_DB, reset="limpia"),))
    api = CommandControl(id="api", level="L2", run="api", report="exit-code", needs=("db",))

    CheckProject(runner, all_readers(), environment, vcs=NO_EXPORT).execute(
        CheckProjectRequest(
            tmp_path,
            [api],
            installed_plugins=(),
            clone=a_clone(tmp_path),
            acceptance=CheckAcceptanceSpec(run="acc {out}", needs=("db",)),
        )
    )

    assert [call["cmd"][0] for call in runner.calls] == ["listo", "api", "limpia", "acc"]
    assert runner.found["limpia"] == [""]


# --- 0.39.0 (ADR-0031): a service Lictor doesn't start --------------------------------------
_INT = CommandControl(id="int", level="L2", run="api-check", report="exit-code", needs=("app",))
_ALONE = CommandControl(id="lint", level="L1", run="lint", report="exit-code")


def _outside(
    tmp_path: Path, *failing: str, up: bool = True, falls: str = ""
) -> tuple[CheckProjectResult, OutsideApp]:
    runner = FakeRunner()
    for command in failing:
        runner.set_response(command, CommandOutput(returncode=1, stdout="mal", stderr=""))
    app = OutsideApp(runner, lambda cmd: cmd[0] == falls)
    app.up = up
    environment = PlainEnvironment(app, services=(APP,))
    result = CheckProject(app, all_readers(), environment, vcs=NO_EXPORT).execute(
        CheckProjectRequest(
            project_root=tmp_path,
            controls=[_ALONE, _INT],
            installed_plugins=(),
            clone=a_clone(tmp_path),
            keep_going=True,
        )
    )
    return result, app


def test_a_check_that_only_a_silent_service_fails_was_not_judged(tmp_path: Path) -> None:
    result, _ = _outside(tmp_path, up=False)

    assert (result.ok, result.unanswered) == (False, True)
    assert list(result.external) == ["int"]


def test_a_check_with_a_failure_of_its_own_is_the_projects(tmp_path: Path) -> None:
    result, _ = _outside(tmp_path, "lint", up=False)

    assert (result.ok, result.unanswered) == (False, False)
    assert list(result.external) == ["int"]


def test_a_control_that_fails_and_leaves_it_silent_was_not_judged(tmp_path: Path) -> None:
    result, _ = _outside(tmp_path, "api-check", falls="api-check")

    assert result.unanswered is True
    assert result.external["int"].answered is True


def test_a_control_that_passes_and_leaves_it_silent_passes(tmp_path: Path) -> None:
    result, app = _outside(tmp_path, falls="api-check")

    assert (result.ok, result.unanswered, dict(result.external)) == (True, False, {})
    assert app.probes[0] is True
    assert result.services[0].unanswered == 1
