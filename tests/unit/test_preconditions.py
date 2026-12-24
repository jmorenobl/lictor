"""Unit tests for the checks every command makes before spending anything."""

import contextlib
import dataclasses
import subprocess
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal, cast
from unittest.mock import MagicMock

import pytest

from lictor.adapters.agents.claude_cli import HARNESS_ROOTS
from lictor.adapters.agents.claude_project import LOCAL_PATTERNS, project_harness
from lictor.adapters.agents.fake import FakeExecutor
from lictor.adapters.runner.fake import FakeRunner
from lictor.adapters.spec.gherkin_source import GherkinSource
from lictor.adapters.vcs.git_cli import GitCli
from lictor.application.api_baseline import ApiBaseline
from lictor.application.batches import RedBatches
from lictor.application.harness import HarnessClosure, LocalHarness
from lictor.application.ports import Executor, ReportReaders, SpecSource, Vcs
from lictor.application.service_session import NO_OPENER
from lictor.application.skill import install_skill_stubs
from lictor.application.start_foundations import (
    FoundationCheck,
    Foundations,
    HeadGround,
    StartFoundations,
)
from lictor.application.start_survey import StartSurvey
from lictor.application.usecases import preconditions
from lictor.application.usecases.preconditions import (
    PARALLEL_CHECK,
    CheckPreconditions,
    PreconditionCheck,
    PreconditionsReport,
    PreconditionsRequest,
)
from lictor.application.verification_env import VerificationEnvironment, VerificationEnvSpec
from lictor.cli import _echo_checks
from lictor.domain.api import ApiBase
from lictor.domain.assertion import UNATTENDED_CHECK, unattended_check
from lictor.domain.blind_spots import StartRules
from lictor.domain.controls import ACCEPTANCE_ID, CommandControl, ControlMode, ReaderControl
from lictor.domain.errors import EnvironmentUnavailableError, InternalLictorError, SpecError
from lictor.domain.generated import Generated
from lictor.domain.harness_paths import HARNESS_PATHS_CHECK, in_reach_warning, uncommitted_warning
from lictor.domain.hints import ScopedHint, guidance_texts
from lictor.domain.model import (
    CommandOutput,
    HarnessDeclaration,
    Health,
    PreconditionProblem,
    Scenario,
    ScenarioId,
    TestCaseResult,
    TreeEntry,
    TurnLimits,
)
from lictor.domain.project_harness import HARNESS_CHECK, PROMPT_UNCOUNTED
from lictor.domain.prompt_budget import PROMPT_CHECK, PromptBudget, PromptMeasure
from lictor.domain.proof_level import ProofDefences
from lictor.domain.refactor_scope import CodePaths
from lictor.domain.reports import ApiReport, ApiSymbol, JUnitReport, ReportFormat
from lictor.domain.rules import NO_COMMITS, precondition_exit_code
from lictor.domain.services import Consumer, Declared, Service, ServiceUse
from lictor.domain.start_context import (
    NO_MEASURE_YET,
    REMEDY_TITLE,
    START_CONTEXT_CHECK,
    StartCall,
    StartContext,
)
from lictor.domain.survey import (
    LaunchedProgram,
    ProjectMetadata,
    SurveyedCommand,
    SurveyedTests,
    SurveyReport,
    declared_reach,
)
from tests.environments import APP, PlainEnvironment
from tests.readers import all_readers

HEALTHY = Health(ok=True, cli_version="2.1.0", auth_status="subscription")
NAMES = [
    "Repositorio con commits",
    "Árbol git limpio",
    "Identidad git",
    "Ejecutor",
    "Directorio temporal",
    "Comandos de verificación",
    "Entorno de verificación",
]
RUN = PreconditionsRequest(run_id="r1")


@pytest.fixture
def bin_dir(tmp_path: Path) -> Path:
    path = tmp_path / "bin"
    path.mkdir()
    tool = path / "herramienta"
    tool.write_text("#!/bin/sh\n", encoding="utf-8")
    tool.chmod(0o755)
    return path


class _Parts:
    """The doubles of one case, so each test reaches the one it needs."""

    def __init__(
        self,
        tmp_path: Path,
        bin_dir: Path,
        commands: dict[str, str],
        check_stage_commands: dict[str, str] | None = None,
        check_stage_ids: list[str] | None = None,
    ) -> None:
        self.vcs = MagicMock(spec=Vcs)
        self.vcs.has_commits.return_value = True
        self.vcs.status.return_value = []
        self.vcs.committer_identity.return_value = "Ana <ana@example.com>"
        self.vcs.is_executable.return_value = False
        self.executor = MagicMock(spec=Executor)
        self.executor.health.return_value = HEALTHY
        self.environment = MagicMock(spec=VerificationEnvironment)
        self.environment.services.side_effect = NO_OPENER.services
        self.environment.missing_service_env.return_value = {}
        self.environment.search_path.return_value = str(bin_dir)
        self.environment.spec = VerificationEnvSpec()
        self.use_case = CheckPreconditions(
            self.vcs,
            self.executor,
            self.environment,
            tmp_path,
            commands,
            check_stage_ids=(
                check_stage_ids if check_stage_ids is not None else list(check_stage_commands or {})
            ),
            check_stage_commands=check_stage_commands or {},
        )

    def check(self, request: PreconditionsRequest = RUN) -> list[PreconditionProblem]:
        return self.use_case.execute(request).problems


def _parts(tmp_path: Path, bin_dir: Path, commands: dict[str, str] | None = None) -> _Parts:
    return _Parts(tmp_path, bin_dir, commands or {"del control 'a'": "herramienta --x"})


def test_everything_in_order_and_the_runs_environment_is_built(
    tmp_path: Path, bin_dir: Path
) -> None:
    parts = _parts(tmp_path, bin_dir)

    report = parts.use_case.execute(RUN)

    assert [check.name for check in report.checks] == NAMES
    assert report.problems == []
    assert report.cli_version == "2.1.0"
    parts.environment.ensure.assert_called_once_with("r1")


def test_a_dirty_tree_is_the_repositorys_problem_and_nothing_is_built(
    tmp_path: Path, bin_dir: Path
) -> None:
    parts = _parts(tmp_path, bin_dir)
    parts.vcs.status.return_value = ["src/a.py"]

    report = parts.use_case.execute(RUN)

    assert [p.kind for p in report.problems] == ["repository"]
    assert "src/a.py" in report.problems[0].message
    assert report.checks[-1].skipped == "no se construye: antes hay que resolver lo anterior"
    parts.environment.ensure.assert_not_called()


def test_in_the_persons_checkout_a_dirty_tree_is_only_a_warning(
    tmp_path: Path, bin_dir: Path
) -> None:
    """`run` from there starts from the last commit, in a worktree of its own (ADR-0005)."""
    parts = _parts(tmp_path, bin_dir)
    parts.vcs.status.return_value = ["src/a.py"]

    report = parts.use_case.execute(
        PreconditionsRequest(run_id="r1", uncommitted_warns=True, environment="none")
    )

    assert report.problems == []
    tree = report.checks[1]
    assert tree.name == NAMES[1]
    assert len(tree.warnings) == 1
    assert "src/a.py" in tree.warnings[0]
    assert "no entra" in tree.warnings[0]


def test_a_resume_doesnt_look_at_the_tree(tmp_path: Path, bin_dir: Path) -> None:
    parts = _parts(tmp_path, bin_dir)
    parts.vcs.status.return_value = ["src/a.py"]

    report = parts.use_case.execute(
        PreconditionsRequest(run_id="r1", clean_tree=False, environment="none", skip_reason="x")
    )

    assert report.problems == []
    assert [check.name for check in report.checks] == [NAMES[0], *NAMES[2:]]
    parts.vcs.status.assert_not_called()


def test_no_identity_is_the_machines_problem_with_gits_reason(
    tmp_path: Path, bin_dir: Path
) -> None:
    parts = _parts(tmp_path, bin_dir)
    parts.vcs.committer_identity.side_effect = EnvironmentUnavailableError("git dice que no")

    assert parts.check() == [PreconditionProblem("environment", "git dice que no")]


def test_an_executor_that_isnt_ready_says_why(tmp_path: Path, bin_dir: Path) -> None:
    parts = _parts(tmp_path, bin_dir)
    parts.executor.health.return_value = Health(
        ok=False, cli_version="", auth_status="none", message="sin sesión"
    )

    report = parts.use_case.execute(RUN)

    assert report.problems == [
        PreconditionProblem("environment", "el ejecutor no está disponible: sin sesión")
    ]
    assert report.cli_version is None


def test_without_a_message_the_executor_gives_its_auth_status(
    tmp_path: Path, bin_dir: Path
) -> None:
    parts = _parts(tmp_path, bin_dir)
    parts.executor.health.return_value = Health(ok=False, cli_version="", auth_status="none")

    assert parts.check()[0].message == "el ejecutor no está disponible: none"


def test_without_a_configuration_a_run_still_keeps_the_prompts_measure(
    tmp_path: Path, bin_dir: Path
) -> None:
    """The measure doesn't need the environment: the report without one carries it too."""
    parts = _parts(tmp_path, bin_dir)
    parts.use_case.environment = None
    parts.use_case.driver_prompt = lambda: "x" * 30
    parts.use_case.prompt_budget = PromptBudget(200_000, "opus")

    report = parts.use_case.execute(RUN)

    assert report.prompt_measure == PromptMeasure(30, 10, 200_000)


@pytest.mark.parametrize(
    ("size", "warned"), [(143_291, False), (300_001, True)], ids=["cabe", "pasa-de-la-mitad"]
)
def test_the_drivers_prompt_is_measured_against_the_context_and_only_warns(
    tmp_path: Path, bin_dir: Path, size: int, warned: bool
) -> None:
    """0.25.0 learned the prompt's size from E2BIG, on the first call of a milestone."""
    parts = _parts(tmp_path, bin_dir)
    parts.use_case.driver_prompt = lambda: "x" * size
    parts.use_case.prompt_budget = PromptBudget(200_000, "opus")

    report = parts.use_case.execute(RUN)

    [check] = [c for c in report.checks if c.name == PROMPT_CHECK]
    assert report.problems == []
    assert bool(check.warnings) is warned
    assert report.prompt_warnings == check.warnings
    assert report.prompt_measure == PromptMeasure(size, -(-size // 3), 200_000)
    assert (check.detail is None) is warned
    if not warned:
        assert check.detail is not None
        assert check.detail.startswith(f"en el peor caso, {size} bytes")


def test_scenarios_that_dont_load_leave_the_prompt_unmeasured(
    tmp_path: Path, bin_dir: Path
) -> None:
    def broken() -> str:
        raise SpecError("features/a.feature: no se puede leer")

    parts = _parts(tmp_path, bin_dir)
    parts.use_case.driver_prompt = broken
    parts.use_case.prompt_budget = PromptBudget(200_000, "opus")

    report = parts.use_case.execute(RUN)

    [check] = [c for c in report.checks if c.name == PROMPT_CHECK]
    assert check.skipped == "no comprobado: los escenarios no cargan"
    assert report.prompt_measure is None


def test_without_a_commit_the_prompt_is_unmeasured_and_head_is_never_read(
    tmp_path: Path, bin_dir: Path
) -> None:
    """The measure reads the harness's paths from HEAD (0.37.0): a repository with no commit
    has none, and «Repositorio con commits» already stops the run."""

    def reads_head() -> str:
        raise AssertionError("the driver's prompt was built without a HEAD")

    parts = _parts(tmp_path, bin_dir)
    parts.vcs.has_commits.return_value = False
    parts.use_case.driver_prompt = reads_head
    parts.use_case.prompt_budget = PromptBudget(200_000, "opus")

    report = parts.use_case.execute(RUN)

    [check] = [c for c in report.checks if c.name == PROMPT_CHECK]
    assert check.skipped == "no comprobado: el repositorio no tiene commits"
    assert report.problems == [PreconditionProblem("repository", NO_COMMITS)]
    assert report.prompt_measure is None


def test_a_temporary_directory_that_isnt_private_stops_the_build(
    tmp_path: Path, bin_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(_root: Path) -> None:
        raise EnvironmentUnavailableError("de otro usuario")

    monkeypatch.setattr(preconditions, "prepare_scratch", refuse)
    parts = _parts(tmp_path, bin_dir)

    report = parts.use_case.execute(
        PreconditionsRequest(run_id="r1", environment="throwaway", log_dir=tmp_path)
    )

    assert report.problems == [PreconditionProblem("environment", "de otro usuario")]
    assert report.checks[-1].skipped == "no se puede construir sin directorio temporal"
    parts.environment.throwaway.assert_not_called()


def test_a_program_is_looked_up_on_the_path_the_commands_get(tmp_path: Path, bin_dir: Path) -> None:
    parts = _parts(
        tmp_path,
        bin_dir,
        {"del control 'a'": "herramienta", "del control 'b'": "otra-que-no-esta"},
    )

    problems = parts.check()

    assert len(problems) == 1
    assert "'otra-que-no-esta'" in problems[0].message


def _with_check_stage(tmp_path: Path, bin_dir: Path) -> _Parts:
    """A run that verifies with `herramienta` and leaves `mutation` and `audit` to `check`."""
    return _Parts(
        tmp_path,
        bin_dir,
        {"del control 'a'": "herramienta"},
        check_stage_commands={"mutation": "no-instalado run", "audit": "herramienta audit"},
    )


def test_a_run_doesnt_look_for_the_programs_of_the_check_controls(
    tmp_path: Path, bin_dir: Path
) -> None:
    parts = _with_check_stage(tmp_path, bin_dir)

    report = parts.use_case.execute(RUN)

    assert report.problems == []
    assert [check.name for check in report.checks] == NAMES


def test_a_resume_doesnt_look_for_the_programs_of_the_check_controls(
    tmp_path: Path, bin_dir: Path
) -> None:
    parts = _with_check_stage(tmp_path, bin_dir)

    resume = PreconditionsRequest(run_id="r1", clean_tree=False, environment="none")

    assert parts.check(resume) == []


def test_doctor_looks_for_every_program_and_tells_the_check_controls(
    tmp_path: Path, bin_dir: Path
) -> None:
    parts = _with_check_stage(tmp_path, bin_dir)

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", check_stage=True))

    # A run would start without it: only `lictor check` fails, so it warns and stops nothing.
    assert report.problems == []
    commands = next(c for c in report.checks if c.name == "Comandos de verificación")
    assert commands.warnings == (
        "No se encuentra 'no-instalado', con el que empieza el comando del control "
        "'mutation' ('no-instalado run'). Instálalo o corrige el comando en lictor.json. "
        "Un run no lo necesita: solo lo ejecuta `lictor check`.",
    )
    # 0.38.2: `"stage": "check"` is written in lictor.json, so the moment is told with ✓.
    moment = next(c for c in report.checks if c.name == "Momento de los controles")
    assert moment.problems == ()
    assert moment.warnings == ()
    assert moment.detail == (
        "mutation y audit solo corren en `lictor check`, como dice tu lictor.json "
        '(`"stage": "check"`): un run no los ejecuta, y protegen lo que integras si tu CI '
        'ejecuta `lictor check`. Con `"stage": "run"` correrían una vez al final del run.'
    )


def test_doctor_tells_a_reader_only_in_check_and_looks_for_no_program_of_it(
    tmp_path: Path, bin_dir: Path
) -> None:
    """ADR-0008: a reader runs nothing, but a run still leaves it to `lictor check`."""
    parts = _Parts(
        tmp_path, bin_dir, {"del control 'a'": "herramienta"}, check_stage_ids=["coverage"]
    )

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", check_stage=True))

    assert report.problems == []
    moment = next(c for c in report.checks if c.name == "Momento de los controles")
    assert moment.warnings == ()
    assert moment.detail is not None
    assert moment.detail.startswith("coverage solo corre en `lictor check`, como dice tu")
    commands = next(c for c in report.checks if c.name == "Comandos de verificación")
    assert commands.warnings == ()


@pytest.mark.parametrize(
    ("profile_ids", "told"),
    [
        (
            ["suite"],
            "suite solo corre en `lictor check`, como lo declara el perfil: un run no lo "
            "ejecuta, y protege lo que integras si tu CI ejecuta `lictor check`.",
        ),
        (
            [],
            "suite solo corre en `lictor check`, como dice tu lictor.json "
            '(`"stage": "check"`): un run no lo ejecuta, y protege lo que integras si tu CI '
            'ejecuta `lictor check`. Con `"stage": "run"` correría una vez al final del run.',
        ),
    ],
)
def test_doctor_tells_whose_each_check_control_is_without_a_warning(
    tmp_path: Path, bin_dir: Path, profile_ids: list[str], told: str
) -> None:
    """The profile decided `suite`'s moment, or lictor.json did: ✓ with what it means."""
    parts = _Parts(
        tmp_path,
        bin_dir,
        {"del control 'a'": "herramienta"},
        check_stage_ids=["suite"],
    )
    parts.use_case.profile_check_ids = profile_ids

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", check_stage=True))

    moment = next(c for c in report.checks if c.name == "Momento de los controles")
    assert moment.detail == told
    assert moment.warnings == ()


def test_doctor_doesnt_offer_run_to_a_check_control_that_cant_run_at_the_end(
    tmp_path: Path, bin_dir: Path
) -> None:
    """The API control is judged against every attempt: `"stage": "run"` would be refused."""
    parts = _Parts(tmp_path, bin_dir, {"del control 'a'": "herramienta"}, check_stage_ids=["api"])
    parts.use_case.run_refused_ids = ["api"]

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", check_stage=True))

    moment = next(c for c in report.checks if c.name == "Momento de los controles")
    assert moment.detail is not None
    assert moment.detail.endswith("si tu CI ejecuta `lictor check`.")


def test_doctor_still_fails_on_an_empty_command_of_a_check_control(
    tmp_path: Path, bin_dir: Path
) -> None:
    parts = _Parts(
        tmp_path, bin_dir, {"del control 'a'": "herramienta"}, check_stage_commands={"audit": " "}
    )

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", check_stage=True))

    assert [p.message for p in report.problems] == ["El comando del control 'audit' está vacío"]


def test_doctor_says_nothing_of_the_stage_when_every_control_runs_in_each_attempt(
    tmp_path: Path, bin_dir: Path
) -> None:
    parts = _parts(tmp_path, bin_dir)

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", check_stage=True))

    assert [check.name for check in report.checks] == NAMES


def test_a_relative_program_must_be_committed_and_executable(tmp_path: Path, bin_dir: Path) -> None:
    parts = _parts(tmp_path, bin_dir, {"del control 'a'": "./scripts/../scripts/run.sh"})
    parts.vcs.is_executable.return_value = True

    assert parts.check() == []
    parts.vcs.is_executable.assert_called_once_with("HEAD", "scripts/run.sh")


def test_an_absolute_program_is_looked_up_on_disk(tmp_path: Path, bin_dir: Path) -> None:
    plain = bin_dir / "sin-permiso"
    plain.write_text("x", encoding="utf-8")
    commands = {
        "del control 'a'": str(bin_dir / "herramienta"),
        "del control 'b'": str(plain),
        "del control 'c'": str(bin_dir),
    }
    parts = _parts(tmp_path, bin_dir, commands)

    problems = parts.check()

    assert [str(plain) in p.message or str(bin_dir) in p.message for p in problems] == [True, True]
    parts.vcs.is_executable.assert_not_called()


def test_doctor_builds_a_throwaway_even_after_other_problems(tmp_path: Path, bin_dir: Path) -> None:
    parts = _parts(tmp_path, bin_dir)
    parts.vcs.status.return_value = ["sucio.py"]
    built = MagicMock(spec=VerificationEnvironment)

    @contextlib.contextmanager
    def throwaway(rev: str, log_dir: Path) -> Iterator[MagicMock]:
        assert (rev, log_dir) == ("HEAD", tmp_path / "doctor")
        yield built

    parts.use_case.aside = MagicMock(spec=VerificationEnvironment)
    parts.use_case.aside.throwaway.side_effect = throwaway

    report = parts.use_case.execute(
        PreconditionsRequest(run_id="d1", environment="throwaway", log_dir=tmp_path / "doctor")
    )

    assert report.checks[-1].problems == ()
    assert report.checks[-1].skipped is None
    built.ensure.assert_called_once_with("d1")
    parts.environment.ensure.assert_not_called()
    parts.environment.throwaway.assert_not_called()


def test_a_throwaway_needs_somewhere_for_its_log(tmp_path: Path, bin_dir: Path) -> None:
    parts = _parts(tmp_path, bin_dir)

    with pytest.raises(InternalLictorError):
        parts.use_case.execute(PreconditionsRequest(run_id="d1", environment="throwaway"))


def test_without_an_environment_check_it_says_why(tmp_path: Path, bin_dir: Path) -> None:
    parts = _parts(tmp_path, bin_dir)

    report = parts.use_case.execute(
        PreconditionsRequest(run_id="d1", environment="none", skip_reason="ocupado")
    )

    assert report.checks[-1].skipped == "ocupado"
    parts.environment.ensure.assert_not_called()


def test_a_prepare_that_fails_is_the_machines_problem(tmp_path: Path, bin_dir: Path) -> None:
    parts = _parts(tmp_path, bin_dir)
    parts.environment.ensure.side_effect = EnvironmentUnavailableError("sin red")

    report = parts.use_case.execute(RUN)

    assert report.checks[-1].problems == (PreconditionProblem("environment", "sin red"),)


@pytest.mark.parametrize("environment", ["run", "throwaway"])
def test_no_commit_is_the_projects_problem_and_nothing_reads_head(
    tmp_path: Path, bin_dir: Path, environment: Literal["run", "throwaway"]
) -> None:
    parts = _parts(tmp_path, bin_dir, {"del control 'a'": "scripts/check.sh --x"})
    parts.vcs.has_commits.return_value = False
    request = PreconditionsRequest(run_id="r1", environment=environment, log_dir=tmp_path / "log")

    report = parts.use_case.execute(request)

    assert report.checks[0].problems == (PreconditionProblem("repository", NO_COMMITS),)
    # A relative program can't be judged without a HEAD; the missing commit already says why.
    assert report.problems == [PreconditionProblem("repository", NO_COMMITS)]
    assert report.checks[-1].skipped == "no se construye: no hay ningún commit"
    parts.vcs.is_executable.assert_not_called()
    parts.environment.ensure.assert_not_called()
    parts.environment.throwaway.assert_not_called()


def test_outside_a_git_repository_doctor_says_so_and_checks_the_rest(
    tmp_path: Path, bin_dir: Path
) -> None:
    """S56: a copy made with `git archive` gave «Error interno» with git's command."""
    parts = _parts(tmp_path, bin_dir)
    parts.vcs.is_repository.return_value = False
    parts.vcs.has_commits.return_value = False
    parts.vcs.status.side_effect = AssertionError("git status outside a repository")

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", skill=True))

    first = report.checks[0]
    assert first.name == "Repositorio git"
    assert first.problems == (
        PreconditionProblem(
            "repository",
            f"{tmp_path} no es un repositorio git: Lictor trabaja sobre su historial. Ejecuta "
            "doctor en un clon, o crea el repositorio con su primer commit.",
        ),
    )
    assert "Árbol git limpio" not in [check.name for check in report.checks]


def test_a_skill_stub_of_another_version_is_a_warning_only_doctor_asks_for(
    tmp_path: Path, bin_dir: Path
) -> None:
    parts = _parts(tmp_path, bin_dir)
    stub, _ = install_skill_stubs(tmp_path)
    stub.write_text("---\nname: lictor\n---\nviejo\n", encoding="utf-8")

    assert "Skill de Lictor" not in [check.name for check in parts.use_case.execute(RUN).checks]
    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", skill=True))

    skill = next(check for check in report.checks if check.name == "Skill de Lictor")
    assert skill.problems == ()
    assert "ejecuta `lictor skill`" in skill.warnings[0]
    assert report.problems == []


def test_doctor_warns_of_controls_and_guidance_that_clash_with_the_driver(
    tmp_path: Path, bin_dir: Path
) -> None:
    """S39 and S51: what a run would only find spending attempts, told before any call."""
    parts = _parts(tmp_path, bin_dir)
    parts.use_case = replace(
        parts.use_case,
        stub_checked_controls=("arquitectura",),
        guidance={"hints": "Usa pytest.mark.skipif en ese test."},
        banned_patterns=(r"pytest\.mark\.(skip|skipif|xfail)\b",),
    )

    assert "Controles sobre el commit del driver" not in [
        c.name for c in parts.use_case.execute(RUN).checks
    ]
    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", config_advice=True))

    named = {check.name: check for check in report.checks}
    assert (
        named["Controles sobre el commit del driver"]
        .warnings[0]
        .startswith("'arquitectura' bloquea cada intento")
    )
    assert named["Indicaciones"].warnings[0].startswith("hints pide algo que el perfil prohíbe")
    assert report.problems == []


@pytest.mark.parametrize(
    ("written", "warned", "ticked"),
    [
        (frozenset(), True, False),
        (frozenset({"arquitectura"}), False, True),
        (frozenset({"arquitectura", "dominio"}), False, True),
        (frozenset({"dominio"}), True, True),
    ],
)
def test_doctor_tells_a_written_driver_with_a_tick_and_warns_of_the_default(
    tmp_path: Path, bin_dir: Path, written: frozenset[str], warned: bool, ticked: bool
) -> None:
    """0.38.2: `"driver"` written in lictor.json is the person's decision; the default is not."""
    parts = _parts(tmp_path, bin_dir)
    parts.use_case = replace(
        parts.use_case, stub_checked_controls=("arquitectura",), driver_written=written
    )
    if "dominio" in written:
        parts.use_case = replace(parts.use_case, stub_checked_controls=("arquitectura", "dominio"))

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", config_advice=True))

    check = next(c for c in report.checks if c.name == "Controles sobre el commit del driver")
    assert bool(check.warnings) is warned
    assert (check.detail is not None) is ticked
    if warned:
        assert check.warnings[0].startswith("'arquitectura' bloquea cada intento")
        assert 'Si es lo que quieres, escribe "driver": true en él.' in check.warnings[0]
    if ticked:
        assert check.detail is not None
        assert 'como dice tu lictor.json ("driver": true)' in check.detail
    assert report.problems == []


def test_doctor_says_nothing_when_controls_and_guidance_agree(
    tmp_path: Path, bin_dir: Path
) -> None:
    report = _parts(tmp_path, bin_dir).use_case.execute(
        PreconditionsRequest(run_id="r1", config_advice=True)
    )

    names = [check.name for check in report.checks]
    assert "Controles sobre el commit del driver" not in names
    assert "Indicaciones" not in names


def test_doctor_tells_the_size_of_each_hint_and_each_scope_that_holds_no_feature(
    tmp_path: Path, bin_dir: Path
) -> None:
    """0.34.0: a retired milestone or a misspelt path reaches nobody, and only `doctor` says so."""
    parts = _parts(tmp_path, bin_dir)
    (tmp_path / "features" / "fase2").mkdir(parents=True)
    (tmp_path / "features" / "fase2" / "alta.feature").write_text("Feature: A\n", encoding="utf-8")
    scoped = (ScopedHint(("features/fase2", "features/fase9"), "Fase 2."),)
    parts.use_case = replace(
        parts.use_case,
        hints="Común.",
        scoped_hints=scoped,
        guidance=guidance_texts("Común.", scoped),
    )

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", config_advice=True))

    guidance = next(check for check in report.checks if check.name == "Indicaciones")
    assert guidance.detail == (
        "caracteres de cada texto (máximo 10000): hints, 6; "
        "scoped_hints[0] (features/fase2, features/fase9), 7"
    )
    assert len(guidance.warnings) == 1
    assert guidance.warnings[0].startswith("scoped_hints[0] nombra 'features/fase9'")
    assert guidance.problems == ()
    assert report.problems == []


def test_doctor_tells_what_a_scoped_hint_asks_that_the_profile_refuses(
    tmp_path: Path, bin_dir: Path
) -> None:
    """S51 reads the entries too, by their index."""
    parts = _parts(tmp_path, bin_dir)
    scoped = (ScopedHint(("features",), "Usa pytest.mark.skipif en ese test."),)
    parts.use_case = replace(
        parts.use_case,
        scoped_hints=scoped,
        guidance=guidance_texts("", scoped),
        banned_patterns=(r"pytest\.mark\.(skip|skipif|xfail)\b",),
    )

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", config_advice=True))

    guidance = next(check for check in report.checks if check.name == "Indicaciones")
    assert guidance.warnings[0].startswith("scoped_hints[0] pide algo que el perfil prohíbe")


def test_doctor_tells_each_roles_turn_limit_and_never_warns(tmp_path: Path, bin_dir: Path) -> None:
    parts = _parts(tmp_path, bin_dir)
    parts.use_case = replace(parts.use_case, turn_limits=TurnLimits(implement=60))

    assert "Turnos por llamada" not in [c.name for c in parts.use_case.execute(RUN).checks]
    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", config_advice=True))

    [turns] = [check for check in report.checks if check.name == "Turnos por llamada"]
    assert (turns.detail, turns.warnings) == ("driver 100 · implementación 60 · refactor 40", ())


def test_doctor_says_nothing_of_a_project_without_the_skill(tmp_path: Path, bin_dir: Path) -> None:
    report = _parts(tmp_path, bin_dir).use_case.execute(
        PreconditionsRequest(run_id="r1", skill=True)
    )

    assert "Skill de Lictor" not in [check.name for check in report.checks]


def test_without_a_config_what_needs_it_is_skipped_and_the_rest_is_checked(
    tmp_path: Path,
) -> None:
    """F30: with no executor or environment to build, `doctor` still tells everything else.

    Without a configuration there are no `check` controls to warn of (ADR-0007).
    """
    vcs = MagicMock(spec=Vcs)
    vcs.has_commits.return_value = True
    vcs.status.return_value = []
    vcs.committer_identity.return_value = "Ana <ana@example.com>"
    use_case = CheckPreconditions(vcs, None, None, tmp_path)

    report = use_case.execute(
        PreconditionsRequest(
            run_id="r1", environment="throwaway", config_problem="no carga", check_stage=True
        )
    )

    assert [(c.name, c.skipped) for c in report.checks] == [
        ("Configuración", None),
        ("Repositorio con commits", None),
        ("Árbol git limpio", None),
        ("Identidad git", None),
        ("Ejecutor", "no comprobado: la configuración no carga"),
        ("Directorio temporal", None),
        ("Comandos de verificación", "no comprobado: la configuración no carga"),
        ("Entorno de verificación", "no comprobado: la configuración no carga"),
    ]
    assert [(p.kind, p.message) for p in report.problems] == [("config", "no carga")]
    assert report.cli_version is None


SURVEYED = SurveyReport(
    code_dirs=("src",),
    modules=("pkg",),
    commands=(
        SurveyedCommand("a", True, tests=True, paths=("tests/unit",)),
        SurveyedCommand("lint", True, program=LaunchedProgram("linter", None, False)),
    ),
    tests=(SurveyedTests("tests/other/test_x.py", 2),),
)
CONTRACT = [
    *NAMES[:-1],
    "Entorno de verificación",
    preconditions.DEPENDENCIES,
    preconditions.BLIND_SPOTS,
    preconditions.HEAD_CONTROLS,
]


def _with_contract(
    tmp_path: Path, bin_dir: Path, surveyed: SurveyReport | str | None = SURVEYED
) -> _Parts:
    parts = _parts(tmp_path, bin_dir)
    parts.environment.installed_plugins = ("otro",)
    parts.use_case.needs_plugins = {"bdd.plugin": "añádelo"}
    parts.use_case.start_rules = StartRules(("src/", "tests/unit/"), ("tests/acceptance/",))
    if surveyed is not None:
        survey = MagicMock(spec=StartSurvey)
        survey.execute.return_value = surveyed
        parts.use_case.survey = survey
    return parts


def test_without_a_survey_dir_the_start_contract_isnt_checked(
    tmp_path: Path, bin_dir: Path
) -> None:
    parts = _with_contract(tmp_path, bin_dir)

    report = parts.use_case.execute(RUN)

    assert [check.name for check in report.checks] == NAMES
    assert report.blind_spots is None


def test_the_start_contract_is_checked_on_the_environment_just_built(
    tmp_path: Path, bin_dir: Path
) -> None:
    parts = _with_contract(tmp_path, bin_dir)
    request = PreconditionsRequest(run_id="r1", survey_dir=tmp_path / "start")

    report = parts.use_case.execute(request)

    assert [check.name for check in report.checks] == CONTRACT
    dependencies, spots = report.checks[-3:-1]
    assert [p.kind for p in dependencies.problems] == ["config", "config"]
    assert "bdd.plugin" in dependencies.problems[0].message
    assert "'linter'" in dependencies.problems[1].message
    assert spots.problems == ()
    assert "tests/other/test_x.py" in spots.warnings[0]
    assert report.blind_spots is not None
    assert parts.use_case.survey is not None
    survey_execute = parts.use_case.survey.execute
    assert isinstance(survey_execute, MagicMock)
    survey_execute.assert_called_once_with(
        parts.environment, parts.vcs, tmp_path, tmp_path / "start"
    )


def _declared_contract(declared: dict[str, list[str]]) -> SurveyReport:
    unread = SurveyedCommand("mutation", False, reason="python ejecuta otro programa")
    report = replace(
        SURVEYED,
        commands=(*SURVEYED.commands, unread),
        tests=(SurveyedTests("tests/unit/test_a.py", 2, ("a",)),),
    )
    return declared_reach(report, declared)


def test_what_lictor_json_declares_is_told_with_a_tick_and_nothing_else(
    tmp_path: Path, bin_dir: Path
) -> None:
    """0.38.2: said always, as the detail, so a declaration never passes for a reading."""
    parts = _with_contract(tmp_path, bin_dir, _declared_contract({"mutation": ["tests/unit"]}))

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path / "s"))

    spots = next(c for c in report.checks if c.name == preconditions.BLIND_SPOTS)
    assert (spots.problems, spots.warnings) == ((), ())
    assert spots.detail == (
        "El control 'mutation' ejecuta tests/unit según lictor.json (`executes`): Lictor no lo "
        "lee de su comando."
    )


def test_a_declaration_the_survey_contradicts_stops_the_start_with_10(
    tmp_path: Path, bin_dir: Path
) -> None:
    parts = _with_contract(tmp_path, bin_dir, _declared_contract({"a": ["tests"]}))

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path / "s"))

    spots = next(c for c in report.checks if c.name == preconditions.BLIND_SPOTS)
    assert [p.message for p in spots.problems] == [
        "El análisis del perfil lee que 'a' ejecuta tests/unit: quita `executes` de ese control "
        "en lictor.json, que solo vale para un comando que el perfil no lee."
    ]
    assert precondition_exit_code(list(spots.problems)) == 10


def test_a_contradiction_stops_and_is_shown_even_when_the_blind_spots_are_skipped(
    tmp_path: Path, bin_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Skipped or with problems, never both: doctor prints a skip and never its problems."""
    surveyed = replace(_declared_contract({"a": ["tests"]}), modules=())
    parts = _with_contract(tmp_path, bin_dir, surveyed)

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path / "s"))

    spots = next(c for c in report.checks if c.name == preconditions.BLIND_SPOTS)
    assert spots.skipped is None
    assert [p.kind for p in spots.problems] == ["config"]
    assert _echo_checks(report) == 10
    assert (
        f"✗ {preconditions.BLIND_SPOTS}: El análisis del perfil lee que 'a' ejecuta tests/unit"
        in capsys.readouterr().err
    )


def test_without_a_contradiction_the_blind_spots_are_skipped_as_before(
    tmp_path: Path, bin_dir: Path
) -> None:
    surveyed = replace(_declared_contract({}), modules=())
    parts = _with_contract(tmp_path, bin_dir, surveyed)

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path / "s"))

    spots = next(c for c in report.checks if c.name == preconditions.BLIND_SPOTS)
    assert spots.skipped == "no comprobado: no hay código del proyecto en src/"
    assert spots.problems == ()


def test_doctor_surveys_inside_the_throwaway_before_it_is_gone(
    tmp_path: Path, bin_dir: Path
) -> None:
    parts = _with_contract(tmp_path, bin_dir)
    built = MagicMock(spec=VerificationEnvironment)
    built.installed_plugins = ("bdd.plugin",)
    alive: list[bool] = []

    @contextlib.contextmanager
    def throwaway(rev: str, log_dir: Path) -> Iterator[MagicMock]:
        alive.append(True)
        yield built
        alive.append(False)

    parts.use_case.aside = MagicMock(spec=VerificationEnvironment)
    parts.use_case.aside.throwaway.side_effect = throwaway
    assert parts.use_case.survey is not None
    survey_execute = parts.use_case.survey.execute
    assert isinstance(survey_execute, MagicMock)
    survey_execute.side_effect = lambda env, *_: alive[-1] and SURVEYED

    report = parts.use_case.execute(
        PreconditionsRequest(
            run_id="d1",
            environment="throwaway",
            log_dir=tmp_path / "doctor",
            survey_dir=tmp_path / "doctor" / "survey",
        )
    )

    dependencies = report.checks[-3]
    assert [p.message for p in dependencies.problems if "bdd.plugin" in p.message] == []
    assert survey_execute.call_args.args[0] is built
    assert report.blind_spots is not None


@pytest.mark.parametrize(
    ("metadata", "detail", "warned"),
    [
        (ProjectMetadata("pkg", "1.0"), "metadata del proyecto pkg 1.0", False),
        (ProjectMetadata(problem="la versión sale de git"), None, True),
    ],
)
def test_dependencies_tell_the_projects_metadata_and_a_run_keeps_the_warning(
    tmp_path: Path, bin_dir: Path, metadata: ProjectMetadata, detail: str | None, warned: bool
) -> None:
    parts = _with_contract(tmp_path, bin_dir, dataclasses.replace(SURVEYED, metadata=(metadata,)))

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path))

    dependencies = report.checks[-3]
    assert dependencies.detail == detail
    told = [w for w in dependencies.warnings if "la versión sale de git" in w]
    assert bool(told) is warned
    assert report.dependency_warnings == dependencies.warnings


CLASHING = dataclasses.replace(SURVEYED, module_names=(("tests/acceptance", "tests/unit"),))


def test_only_doctor_warns_of_test_folders_that_share_a_module_name(
    tmp_path: Path, bin_dir: Path
) -> None:
    """F11 of the 0.34.0's review: in the profile's words, after what the controls don't see,
    without changing the exit code. A new run doesn't tell it."""
    parts = _with_contract(tmp_path, bin_dir, CLASHING)
    parts.use_case.module_names_advice = "{grupos} chocan."
    doctor = PreconditionsRequest(run_id="d1", survey_dir=tmp_path, config_advice=True)

    report = parts.use_case.execute(doctor)
    run = parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path))

    names = [check.name for check in report.checks]
    clash = report.checks[names.index(preconditions.MODULE_NAMES)]
    assert names.index(preconditions.MODULE_NAMES) == names.index(preconditions.BLIND_SPOTS) + 1
    assert clash.warnings == ("`tests/acceptance` y `tests/unit` chocan.",)
    assert clash.problems == ()
    assert [p.message for p in report.problems] == [p.message for p in run.problems]
    assert preconditions.MODULE_NAMES not in [check.name for check in run.checks]


@pytest.mark.parametrize(
    ("surveyed", "advice"),
    [(SURVEYED, "{grupos} chocan."), (CLASHING, None)],
)
def test_doctor_says_nothing_of_module_names_without_a_group_or_the_profiles_words(
    tmp_path: Path, bin_dir: Path, surveyed: SurveyReport, advice: str | None
) -> None:
    parts = _with_contract(tmp_path, bin_dir, surveyed)
    parts.use_case.module_names_advice = advice

    report = parts.use_case.execute(
        PreconditionsRequest(run_id="d1", survey_dir=tmp_path, config_advice=True)
    )

    assert preconditions.MODULE_NAMES not in [check.name for check in report.checks]


def test_a_survey_that_fails_only_warns(tmp_path: Path, bin_dir: Path) -> None:
    parts = _with_contract(tmp_path, bin_dir, "el análisis no dejó informe")

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path))

    dependencies, spots = report.checks[-3:-1]
    assert ["bdd.plugin" in p.message for p in dependencies.problems] == [True]
    assert spots.problems == ()
    assert spots.warnings == (
        "no se pudo leer lo que ve cada control: el análisis no dejó informe",
    )
    assert report.blind_spots is None


def test_a_profile_without_a_survey_checks_only_the_plugins(tmp_path: Path, bin_dir: Path) -> None:
    parts = _with_contract(tmp_path, bin_dir, None)

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path))

    dependencies, spots = report.checks[-3:-1]
    assert len(dependencies.problems) == 1
    assert spots.skipped == preconditions.NO_SURVEY


def test_a_survey_without_the_projects_code_is_unchecked(tmp_path: Path, bin_dir: Path) -> None:
    empty = SurveyReport(code_dirs=("src",), modules=(), commands=())
    parts = _with_contract(tmp_path, bin_dir, empty)

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path))

    assert report.checks[-2].skipped == "no comprobado: no hay código del proyecto en src/"


def test_without_an_environment_the_start_contract_says_why(tmp_path: Path, bin_dir: Path) -> None:
    parts = _with_contract(tmp_path, bin_dir)
    request = PreconditionsRequest(
        run_id="d1", environment="none", skip_reason="hay un run en curso", survey_dir=tmp_path
    )

    report = parts.use_case.execute(request)

    assert [c.skipped for c in report.checks[-4:]] == ["hay un run en curso"] * 4
    parts.environment.ensure.side_effect = EnvironmentUnavailableError("prepare falló")
    failed = parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path))
    assert [c.skipped for c in failed.checks[-3:]] == [
        "no comprobado: el entorno no se pudo construir"
    ] * 3


def test_without_a_configuration_the_start_contract_is_unchecked(tmp_path: Path) -> None:
    vcs = MagicMock(spec=Vcs)
    vcs.has_commits.return_value = True
    vcs.status.return_value = []
    use_case = CheckPreconditions(vcs, None, None, tmp_path)

    report = use_case.execute(PreconditionsRequest(run_id="d1", survey_dir=tmp_path))

    assert [c.skipped for c in report.checks[-3:]] == [preconditions.UNCONFIGURED] * 3


def _blocking(control_id: str, mode: str = "block") -> CommandControl:
    return CommandControl(
        id=control_id, level="L1", run=f"herramienta {control_id}", report="exit-code", mode=mode
    )


def _with_head_controls(
    tmp_path: Path, bin_dir: Path, codes: dict[str, int]
) -> tuple[_Parts, PreconditionsReport]:
    parts = _with_contract(tmp_path, bin_dir)
    parts.use_case.head_controls = [_blocking(cid) for cid in codes] + [_blocking("m", "measure")]
    parts.use_case.readers = MagicMock(spec=ReportReaders)
    parts.environment.ensure.return_value = None

    def run(cmd: Sequence[str], cwd: Path, timeout_s: int, *_: object) -> CommandOutput:
        return CommandOutput(returncode=codes.get(cmd[1], 0), stdout="", stderr="")

    parts.environment.run.side_effect = run
    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path / "s"))
    return parts, report


def test_a_blocking_control_that_fails_on_head_is_the_projects_to_fix(
    tmp_path: Path, bin_dir: Path
) -> None:
    parts, report = _with_head_controls(tmp_path, bin_dir, {"lint": 0, "format": 1, "unit": 2})

    head = report.checks[-1]
    assert head.name == preconditions.HEAD_CONTROLS
    assert [p.kind for p in head.problems] == ["config", "config"]
    assert "El control 'format' no pasa en HEAD" in head.problems[0].message
    assert "El control 'unit' no pasa en HEAD" in head.problems[1].message
    assert "en lictor.json" in head.problems[0].message
    ran = [call.args[0][1] for call in parts.environment.run.call_args_list]
    assert "m" not in ran, "a control that only measures blocks nothing"
    assert (tmp_path / "s" / "controles").is_dir()


def test_controls_that_pass_on_head_leave_nothing_to_fix(tmp_path: Path, bin_dir: Path) -> None:
    _, report = _with_head_controls(tmp_path, bin_dir, {"lint": 0})

    assert report.checks[-1].problems == ()
    assert report.checks[-1].skipped is None


def _specified(parts: _Parts, *ids: str, fails: bool = False) -> None:
    """HEAD's scenarios, none of them green in git."""
    source = MagicMock(spec=SpecSource)
    if fails:
        source.load.side_effect = SpecError("roto")
    source.load.return_value = [Scenario(ScenarioId(sid), sid, "f.feature", 1, "h") for sid in ids]
    parts.use_case.spec_source = source
    parts.vcs.trailer_commits.return_value = []

    def export(_rev: str, dest: Path) -> None:
        (dest / "features").mkdir(parents=True)
        (dest / "features" / "f.feature").write_text("", encoding="utf-8")

    parts.vcs.export_tree.side_effect = export


def _head_with_specification(
    tmp_path: Path, bin_dir: Path, *ids: str, fails: bool = False
) -> tuple[_Parts, PreconditionsReport]:
    parts = _with_contract(tmp_path, bin_dir)
    _specified(parts, *ids, fails=fails)
    parts.use_case.head_controls = [_blocking("lint")]
    parts.use_case.readers = MagicMock(spec=ReportReaders)
    parts.environment.ensure.return_value = None
    parts.environment.run.return_value = CommandOutput(returncode=0, stdout="", stderr="")
    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path / "s"))
    return parts, report


def test_the_controls_on_head_are_told_what_is_green_there(tmp_path: Path, bin_dir: Path) -> None:
    """ADR-0026: nothing is green yet, so the variable is there and empty."""
    parts, report = _head_with_specification(tmp_path, bin_dir, "A-1")

    assert report.checks[-1].problems == ()
    assert parts.environment.run.call_args.args[3] == {"LICTOR_DUE": ""}


def test_a_project_without_scenarios_has_nothing_due_and_still_runs_head(
    tmp_path: Path, bin_dir: Path
) -> None:
    parts = _with_contract(tmp_path, bin_dir)
    _specified(parts, fails=True)
    parts.vcs.export_tree.side_effect = None
    parts.use_case.head_controls = [_blocking("lint")]
    parts.use_case.readers = MagicMock(spec=ReportReaders)
    parts.environment.ensure.return_value = None
    parts.environment.run.return_value = CommandOutput(returncode=0, stdout="", stderr="")

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path / "s"))

    assert report.checks[-1].skipped is None
    assert parts.environment.run.call_args.args[3] == {"LICTOR_DUE": ""}


def test_scenarios_that_dont_load_leave_head_unchecked(tmp_path: Path, bin_dir: Path) -> None:
    parts, report = _head_with_specification(tmp_path, bin_dir, fails=True)

    assert report.checks[-1].skipped == preconditions.SCENARIOS_UNLOADED
    parts.environment.run.assert_not_called()


def test_more_scenarios_than_one_variable_holds_stop_before_spending(
    tmp_path: Path, bin_dir: Path
) -> None:
    many = [f"A-{n:07d}" for n in range(14000)]

    parts, report = _head_with_specification(tmp_path, bin_dir, *many)

    assert [p.kind for p in report.checks[-1].problems] == ["config"]
    assert "LICTOR_DUE" in report.checks[-1].problems[0].message
    parts.environment.run.assert_not_called()


def test_without_blocking_controls_nothing_runs_on_head(tmp_path: Path, bin_dir: Path) -> None:
    _, report = _with_head_controls(tmp_path, bin_dir, {})

    assert report.checks[-1].skipped == "ningún control bloquea"


def test_a_control_whose_program_cant_start_isnt_run_on_head(tmp_path: Path, bin_dir: Path) -> None:
    # «Comandos de verificación» already says it, as the machine's: running it would fail again
    # and make it the project's, turning a 40 into a 10.
    parts = _with_contract(tmp_path, bin_dir)
    missing = CommandControl(id="falta", level="L1", run="no-existe-xyz", report="exit-code")
    reader = ReaderControl(id="cobertura", level="L4", reads="falta", adds="--cov", mode="block")
    parts.use_case.head_controls = [_blocking("lint"), missing, reader]
    parts.use_case.readers = MagicMock(spec=ReportReaders)
    parts.environment.ensure.return_value = None
    parts.environment.run.return_value = CommandOutput(returncode=0, stdout="", stderr="")

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path / "s"))

    head = report.checks[-1]
    assert head.problems == ()
    assert head.warnings == (
        "No se ejecutan en HEAD 'falta', 'cobertura': su programa no arranca, como dice "
        "«Comandos de verificación».",
    )
    assert [call.args[0] for call in parts.environment.run.call_args_list] == [
        ["herramienta", "lint"]
    ]


def test_with_no_blocking_control_able_to_start_head_is_unchecked(
    tmp_path: Path, bin_dir: Path
) -> None:
    parts = _with_contract(tmp_path, bin_dir)
    missing = CommandControl(id="falta", level="L1", run="no-existe-xyz", report="exit-code")
    parts.use_case.head_controls = [missing]
    parts.use_case.readers = MagicMock(spec=ReportReaders)
    parts.environment.ensure.return_value = None

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path / "s"))

    assert report.checks[-1].skipped == preconditions.NONE_STARTS
    parts.environment.run.assert_not_called()


def test_a_control_that_changes_the_environment_on_head_is_the_machines(
    tmp_path: Path, bin_dir: Path
) -> None:
    parts = _with_contract(tmp_path, bin_dir)
    parts.use_case.head_controls = [_blocking("lint")]
    parts.use_case.readers = MagicMock(spec=ReportReaders)
    parts.environment.run.return_value = CommandOutput(returncode=0, stdout="", stderr="")
    parts.environment.ensure.side_effect = [None, "el entorno cambió"]

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path / "s"))

    assert report.checks[-1].problems == (PreconditionProblem("environment", "el entorno cambió"),)


_HEAD = "h" * 40
_FORK = "f" * 40


def _symbols(*names: str) -> ApiReport:
    return ApiReport(tuple(ApiSymbol(n, "function", n, "src/p.py", 1) for n in names))


@dataclass(frozen=True)
class _Apis:
    """What HEAD measures, what where it left the base measures, and that commit."""

    base: ApiReport | str
    head: ApiReport | str
    fork: str | None = _FORK


_HEAD_LOST_G = _Apis(base=_symbols("p.f", "p.g"), head=_symbols("p.f"))


def _against_base(
    tmp_path: Path, bin_dir: Path, apis: _Apis = _HEAD_LOST_G, mode: ControlMode = "block"
) -> PreconditionsReport:
    """`api.base` set, with an API control in `mode`."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    parts = _with_contract(tmp_path, bin_dir)
    parts.use_case.head_controls = [
        CommandControl(id="api", level="L1", run="herramienta api", report="api", mode=mode)
    ]
    parts.use_case.readers = MagicMock(spec=ReportReaders)
    parts.environment.ensure.return_value = None
    parts.environment.run.return_value = CommandOutput(returncode=0, stdout="", stderr="")
    parts.vcs.get_head_sha.return_value = _HEAD
    parts.vcs.resolve_commit.return_value = "r" * 40
    parts.vcs.merge_base.return_value = apis.fork
    api = MagicMock(spec=ApiBaseline)
    api.ref = "origin/main"
    measures = {_FORK: apis.base, _HEAD: apis.head}
    api.base.side_effect = lambda sha, *_: ApiBase(sha, measures[sha])
    parts.use_case.api = api
    return parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path / "s"))


def test_with_api_base_head_is_compared_where_it_left_it(tmp_path: Path, bin_dir: Path) -> None:
    report = _against_base(tmp_path, bin_dir, replace(_HEAD_LOST_G, head=_symbols("p.f", "p.g")))

    assert report.checks[-1].name == preconditions.API_BASE
    assert report.checks[-1].problems == ()
    assert report.api_start is not None
    assert report.api_start.base == _FORK
    assert report.api_start.broken == ()


def test_a_break_head_already_has_fails_every_attempt_when_api_blocks(
    tmp_path: Path, bin_dir: Path
) -> None:
    report = _against_base(tmp_path, bin_dir)

    (problem,) = report.checks[-1].problems
    assert problem.kind == "config"
    assert "HEAD ya rompe 1 nombre de la API pública respecto a «origin/main»" in problem.message
    assert "- `p.g`" in problem.message
    assert "api.accepted" in problem.message


def test_a_break_head_already_has_only_warns_when_api_measures(
    tmp_path: Path, bin_dir: Path
) -> None:
    report = _against_base(tmp_path, bin_dir, mode="measure")

    assert report.checks[-1].problems == ()
    assert "El run solo avisará de lo que rompa de nuevo." in report.checks[-1].warnings[0]
    assert report.api_start is not None
    assert [b.name for b in report.api_start.broken] == ["p.g"]


def test_a_base_with_no_common_ancestor_is_the_projects_to_fix(
    tmp_path: Path, bin_dir: Path
) -> None:
    report = _against_base(tmp_path, bin_dir, replace(_HEAD_LOST_G, fork=None))

    (problem,) = report.checks[-1].problems
    assert problem.kind == "config"
    assert "git fetch --deepen" in problem.message
    assert report.api_start is None


def test_a_base_that_cant_be_measured_blocks_only_where_api_blocks(
    tmp_path: Path, bin_dir: Path
) -> None:
    unmeasured = replace(_HEAD_LOST_G, base="la medida no dejó informe")
    blocking = _against_base(tmp_path / "b", bin_dir, unmeasured)
    measuring = _against_base(tmp_path / "m", bin_dir, unmeasured, mode="measure")

    assert "la medida no dejó informe" in blocking.checks[-1].problems[0].message
    assert measuring.checks[-1].problems == ()
    assert "la medida no dejó informe" in measuring.checks[-1].warnings[0]


_BARE = ProofDefences(
    link="name",
    red_kinds=False,
    stub_rule_c=False,
    declared_stubs=False,
    interface_impostor=False,
    gherkin=False,
    env_hashed=False,
    suppressions=False,
    blocking_controls=False,
    survey=False,
    plugin_controls=(("cov", "cov.plugin"),),
)


def _by_name(report: PreconditionsReport) -> dict[str, PreconditionCheck]:
    return {check.name: check for check in report.checks}


def test_the_level_of_proof_is_told_last_as_facts_that_stop_nothing(
    tmp_path: Path, bin_dir: Path
) -> None:
    parts = _with_contract(tmp_path, bin_dir, None)
    parts.use_case.needs_plugins = {}
    parts.use_case.proof = _BARE
    parts.use_case.env_prepared = False

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path))

    checks = _by_name(report)
    level = checks[preconditions.PROOF_LEVEL]
    assert report.checks[-1] is level
    assert level.detail is None
    assert level.problems == ()
    assert level.warnings[0] == "básico"
    assert level.warnings[1].startswith("No se comprueba que el test compare nada")
    assert "cov no corre: falta cov.plugin" in level.warnings
    assert report.proof is not None
    assert report.proof.level == "basico"
    assert checks["Entorno de verificación"].detail == preconditions.UNPREPARED
    assert checks[preconditions.DEPENDENCIES].skipped == preconditions.NO_NEEDS
    assert report.blind_spots is not None
    assert report.blind_spots.skipped == preconditions.NO_SURVEY


def test_without_the_environment_the_controls_of_a_plugin_are_unchecked(
    tmp_path: Path, bin_dir: Path
) -> None:
    parts = _with_contract(tmp_path, bin_dir)
    parts.use_case.proof = _BARE
    parts.environment.ensure.side_effect = EnvironmentUnavailableError("prepare falló")

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path))

    level = _by_name(report)[preconditions.PROOF_LEVEL]
    assert any(w.startswith("No se comprobó qué controles se saltan") for w in level.warnings)
    assert not any("cov no corre" in w for w in level.warnings)


def test_a_run_without_a_survey_dir_says_no_level(tmp_path: Path, bin_dir: Path) -> None:
    parts = _with_contract(tmp_path, bin_dir)
    parts.use_case.proof = _BARE

    report = parts.use_case.execute(RUN)

    assert report.proof is None
    assert preconditions.PROOF_LEVEL not in _by_name(report)


def test_what_every_attempt_runs_is_granted_and_an_opt_out_is_not_warned_of(
    tmp_path: Path, bin_dir: Path
) -> None:
    """S17: the acceptance and each blocking control are granted to the agent by an exact rule;
    a control with `"agent": false` is the person's decision, and `doctor` doesn't warn of it
    (Fable's N3 of the PR). A command with a wildcard isn't granted, and is told why."""
    parts = _with_contract(tmp_path, bin_dir)
    parts.use_case.proof = _BARE
    parts.use_case.acceptance_run = "gotestsum --junitfile {out} -- ./acceptance/..."
    parts.use_case.agent_tools = ["Bash(go test:*)"]

    granted = parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path))

    assert preconditions.AGENT_COMMANDS not in _by_name(granted)
    parts.use_case.head_controls = [
        CommandControl(
            id="lint", level="L1", run="golangci-lint run", report="exit-code", grants_agent=False
        ),
        CommandControl(id="glob", level="L1", run="vet ./*", report="exit-code"),
    ]
    left_out = parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path))
    told = _by_name(left_out)[preconditions.AGENT_COMMANDS]
    assert told.problems == ()
    assert told.warnings == (
        "el agente no tiene orden para comprobar el control glob (`vet ./*`): lleva `*`, `?` o "
        "`[`, que en una regla son comodines, así que no se le concede tal cual. Dale un "
        'agent_run sin ellos, o "agent": false si no debe comprobarlo.',
    )


def test_the_whole_acceptance_turned_off_without_an_order_is_told_in_the_agents_commands(
    tmp_path: Path, bin_dir: Path
) -> None:
    """0.38.0: without an order for the scenario `agent_whole` false does nothing, and `doctor`
    says so; with one, nothing is told."""
    parts = _with_contract(tmp_path, bin_dir)
    parts.use_case.proof = _BARE
    parts.use_case.acceptance_run = "gotestsum --junitfile {out} -- ./acceptance/..."
    parts.use_case.agent_tools = ["Bash(gotestsum:*)"]
    parts.use_case.agent_whole = False

    blind = parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path))
    parts.use_case.acceptance_select = "-run {scenario_name}"
    narrowed = parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path))

    [told] = _by_name(blind)[preconditions.AGENT_COMMANDS].warnings
    assert told.startswith("acceptance.agent_whole es false, pero el agente no tiene orden")
    assert preconditions.AGENT_COMMANDS not in _by_name(narrowed)


def test_a_proved_level_with_nothing_missing_passes_saying_it(
    tmp_path: Path, bin_dir: Path
) -> None:
    parts = _with_contract(tmp_path, bin_dir)
    parts.use_case.proof = dataclasses.replace(
        _BARE,
        link="scenario",
        red_kinds=True,
        stub_rule_c=True,
        declared_stubs=False,
        interface_impostor=True,
        gherkin=True,
        env_hashed=True,
        suppressions=True,
        blocking_controls=True,
        survey=True,
        plugin_controls=(),
    )

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path))

    level = _by_name(report)[preconditions.PROOF_LEVEL]
    assert level.detail == "resultado probado"
    assert level.warnings == ()


def test_an_exclusion_that_leaves_no_code_of_head_is_the_projects(
    tmp_path: Path, bin_dir: Path
) -> None:
    parts = _parts(tmp_path, bin_dir)
    parts.vcs.tree_entries.return_value = [TreeEntry("iva/iva.go", "100644")]
    parts.use_case.code_paths = CodePaths(("iva/",), ("*.go",))

    report = parts.use_case.execute(RUN)

    [problem] = [p for p in report.problems if p.kind == "config"]
    assert problem.message.startswith("code_exclude (*.go) excluye todos los ficheros")
    parts.use_case.code_paths = CodePaths(("iva/",), ("*_test.go",))
    assert [c.name for c in parts.use_case.execute(RUN).checks].count("Rutas de código") == 1
    parts.use_case.code_paths = CodePaths(("iva/",))
    assert "Rutas de código" not in [c.name for c in parts.use_case.execute(RUN).checks]


def test_without_code_in_head_the_exclusion_is_left_to_the_first_refactor(
    tmp_path: Path, bin_dir: Path
) -> None:
    parts = _parts(tmp_path, bin_dir)
    parts.vcs.tree_entries.return_value = [TreeEntry("features/nif.feature", "100644")]
    parts.use_case.code_paths = CodePaths(("iva/",), ("*.go",))

    report = parts.use_case.execute(RUN)

    [check] = [c for c in report.checks if c.name == "Rutas de código"]
    assert check.skipped == preconditions.NO_CODE_YET
    assert report.problems == []


def test_doctor_warns_of_an_installed_plugin_that_changes_the_order_of_the_tests(
    tmp_path: Path, bin_dir: Path
) -> None:
    """S11: `pytest-randomly` shuffled every command of the verification just by being there."""
    parts = _with_contract(tmp_path, bin_dir)
    parts.environment.installed_plugins = ("bdd.plugin", "pytest_randomly")
    parts.use_case.plugins_noted = {"pytest_randomly": "baraja el orden"}

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path))

    told = _by_name(report)[preconditions.DEPENDENCIES]
    assert any(w.startswith("El plugin pytest_randomly está instalado") for w in told.warnings)


def test_doctor_tells_what_the_generated_paths_mean_for_the_controls(
    tmp_path: Path, bin_dir: Path
) -> None:
    """S45: the controls still read what a generator writes; adapting them is the person's."""
    parts = _parts(tmp_path, bin_dir)
    parts.use_case = replace(
        parts.use_case,
        generated=Generated(("src/*/migrations",), ("python manage.py makemigrations",)),
    )

    assert "Rutas generadas" not in [c.name for c in parts.use_case.execute(RUN).checks]
    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", config_advice=True))

    [generated] = [check for check in report.checks if check.name == "Rutas generadas"]
    assert generated.detail is not None
    assert generated.detail.startswith(
        "src/*/migrations, con `python manage.py makemigrations`: el agente solo añade"
    )
    assert "exclúyelos en la configuración de esas herramientas" in generated.detail
    assert generated.warnings == ()
    assert report.problems == []


# The person's harness in HEAD (0.37.0)

_HEAD_SETTINGS = '{"permissions": {"allow": ["Bash(make:*)", "Bash(npm:*)", "Read"]}}'


def _with_head(parts: _Parts, files: dict[str, str]) -> None:
    """HEAD holds `files`, and the harness is read in Claude Code's own files."""
    parts.vcs.tree_entries.return_value = [TreeEntry(path, "100644") for path in files]
    parts.vcs.read_file.side_effect = lambda _rev, path: files[path]
    parts.use_case.project_harness = project_harness


def test_doctor_tells_the_harness_and_warns_of_the_allow_rules_a_run_ignores(
    tmp_path: Path, bin_dir: Path
) -> None:
    """D6: the CLI ignores a project's `allow` rules in the copy, which it never trusted."""
    parts = _parts(tmp_path, bin_dir)
    _with_head(parts, {"CLAUDE.md": "Reglas.\n", ".claude/settings.json": _HEAD_SETTINGS})

    report = parts.use_case.execute(RUN)

    harness = _by_name(report)[HARNESS_CHECK]
    assert harness.detail is not None
    assert "instrucciones del proyecto en HEAD: CLAUDE.md (8 bytes)" in harness.detail
    assert "`doctor` no los ve" in harness.detail
    assert harness.warnings == (
        "`.claude/settings.json` permite 3 reglas que no se aplican en un run: la CLI ignora los "
        "`allow` de un proyecto en una carpeta que no ha aprobado, y el agente trabaja en una "
        "copia nueva cada vez. Las que quieras para el agente, ponlas en tus ajustes de usuario "
        "(`~/.claude/settings.json`).",
    )
    assert report.ignored_allow == {".claude/settings.json": 3}
    assert report.problems == []


def test_settings_without_allow_rules_warn_of_nothing(tmp_path: Path, bin_dir: Path) -> None:
    parts = _parts(tmp_path, bin_dir)
    _with_head(parts, {".claude/settings.json": '{"permissions": {"allow": []}}'})

    report = parts.use_case.execute(RUN)

    assert _by_name(report)[HARNESS_CHECK].warnings == ()
    assert report.ignored_allow == {}


def test_settings_that_dont_parse_get_only_their_warning(tmp_path: Path, bin_dir: Path) -> None:
    parts = _parts(tmp_path, bin_dir)
    _with_head(parts, {".claude/settings.json": '{"permissions": {"allow": ["Read"]'})

    report = parts.use_case.execute(RUN)

    [warning] = _by_name(report)[HARNESS_CHECK].warnings
    assert warning.startswith("`.claude/settings.json` no es JSON válido")
    assert report.ignored_allow == {}


def test_doctor_warns_of_project_instructions_that_ask_what_l0_refuses(
    tmp_path: Path, bin_dir: Path
) -> None:
    """S51 over the project's instructions, which `conventions` used to carry."""
    parts = _parts(tmp_path, bin_dir)
    parts.use_case.suppressions = ("# noqa",)
    _with_head(parts, {"CLAUDE.md": "Silencia ruff con # noqa donde moleste.\n"})

    [warning] = _by_name(parts.use_case.execute(RUN))[HARNESS_CHECK].warnings

    assert warning.startswith("CLAUDE.md nombra algo que el perfil prohíbe")
    assert "`# noqa`" in warning
    assert "Si lo nombra para prohibirlo, ignora este aviso" in warning


def test_the_drivers_prompt_counts_the_project_instructions(tmp_path: Path, bin_dir: Path) -> None:
    parts = _parts(tmp_path, bin_dir)
    parts.use_case.driver_prompt = lambda: "x" * 100
    parts.use_case.prompt_budget = PromptBudget(200_000, "opus")
    _with_head(parts, {"CLAUDE.md": "y" * 50})

    [check] = [c for c in parts.use_case.execute(RUN).checks if c.name == PROMPT_CHECK]

    assert check.detail is not None
    assert check.detail.startswith("en el peor caso, 150 bytes")
    assert "con 50 bytes de instrucciones del proyecto" in check.detail
    assert check.detail.endswith(PROMPT_UNCOUNTED)


def test_a_big_prompt_warns_with_what_it_cant_count(tmp_path: Path, bin_dir: Path) -> None:
    parts = _parts(tmp_path, bin_dir)
    parts.use_case.driver_prompt = lambda: "x" * 300_001
    parts.use_case.prompt_budget = PromptBudget(200_000, "opus")

    [check] = [c for c in parts.use_case.execute(RUN).checks if c.name == PROMPT_CHECK]

    assert check.warnings[0].endswith(PROMPT_UNCOUNTED)


def test_without_commits_nothing_of_the_harness_is_read(tmp_path: Path, bin_dir: Path) -> None:
    parts = _parts(tmp_path, bin_dir)
    parts.vcs.has_commits.return_value = False
    _with_head(parts, {"CLAUDE.md": "x"})

    report = parts.use_case.execute(RUN)

    assert HARNESS_CHECK not in _by_name(report)
    parts.vcs.read_file.assert_not_called()


# What the last run's calls started with (0.39.0, D2)

_ADVICE = PreconditionsRequest(run_id="r1", config_advice=True)


def test_doctor_tells_the_last_measure_with_the_backends_remedies(
    tmp_path: Path, bin_dir: Path
) -> None:
    parts = _parts(tmp_path, bin_dir)
    harness = HarnessDeclaration(skills=("demo",))
    measured = StartContext("r0", (StartCall(39_000, 9_000),), harness=harness)
    parts.use_case.last_start = lambda: measured
    parts.executor.harness_remedies.return_value = ("quita la skill",)

    report = parts.use_case.execute(_ADVICE)

    check = _by_name(report)[START_CONTEXT_CHECK]
    assert check.detail is not None
    assert check.detail.startswith("en el run `r0`, 1 llamada medida: empezó con")
    assert check.detail.endswith(f"\n  {REMEDY_TITLE}\n  - quita la skill")
    assert (check.warnings, check.problems) == ((), ())
    assert report.start_context is measured
    parts.executor.harness_remedies.assert_called_once_with(harness)


def test_doctor_says_when_no_run_left_a_measure_and_a_run_doesnt_look(
    tmp_path: Path, bin_dir: Path
) -> None:
    parts = _parts(tmp_path, bin_dir)
    looked: list[int] = []
    parts.use_case.last_start = lambda: looked.append(1)

    report = parts.use_case.execute(_ADVICE)

    assert _by_name(report)[START_CONTEXT_CHECK].detail == NO_MEASURE_YET
    assert report.start_context is None
    parts.executor.harness_remedies.assert_not_called()
    assert START_CONTEXT_CHECK not in _by_name(parts.use_case.execute(RUN))
    assert looked == [1]


def test_a_measure_without_a_declaration_gives_no_remedy(tmp_path: Path, bin_dir: Path) -> None:
    parts = _parts(tmp_path, bin_dir)
    parts.use_case.last_start = lambda: StartContext("r0", (StartCall(39_000, 9_000),))

    detail = _by_name(parts.use_case.execute(_ADVICE))[START_CONTEXT_CHECK].detail

    assert detail is not None
    assert REMEDY_TITLE not in detail
    parts.executor.harness_remedies.assert_not_called()


# The harness's paths, which only a person changes, and the local files (0.37.0, P3)


def _with_closure(parts: _Parts, files: dict[str, str], local: dict[str, str]) -> Path:
    """HEAD holds `files`, the checkout ignores `local`, and the closure reads both."""
    _with_head(parts, files)
    parts.vcs.read_bytes.side_effect = lambda _rev, path: files[path].encode("utf-8")
    checkout = parts.use_case.project_root
    for path, text in local.items():
        (checkout / path).parent.mkdir(parents=True, exist_ok=True)
        (checkout / path).write_text(text, encoding="utf-8")
    parts.vcs.ignored_files.return_value = list(local)
    local_harness = LocalHarness(parts.vcs, LOCAL_PATTERNS, HARNESS_ROOTS, (checkout,))
    parts.use_case.harness_closure = HarnessClosure(parts.vcs, FakeExecutor(), local_harness)
    return checkout


def test_doctor_tells_the_harness_paths_and_the_local_files(tmp_path: Path, bin_dir: Path) -> None:
    parts = _parts(tmp_path, bin_dir)
    _with_closure(
        parts,
        {"CLAUDE.md": "@docs/reglas.md", "docs/reglas.md": "r"},
        {".claude/settings.local.json": "{}"},
    )

    report = parts.use_case.execute(RUN)

    check = _by_name(report)[HARNESS_PATHS_CHECK]
    assert check.detail == (
        "solo una persona las cambia: raíces CLAUDE.md; 1 ruta que nombran; ficheros locales que "
        "llegan a la copia: .claude/settings.local.json"
    )
    assert check.warnings == check.problems == ()
    assert report.harness_paths is not None
    assert report.harness_paths.named == ("docs/reglas.md",)
    assert [path for path, _ in report.harness_paths.local] == [".claude/settings.local.json"]
    assert parts.use_case.harness_closure is not None
    assert parts.use_case.harness_closure.named() == ("docs/reglas.md",)


def test_doctor_warns_of_a_named_path_the_agent_writes(tmp_path: Path, bin_dir: Path) -> None:
    """§3.3: an import of the code is protected inside what the agent writes, and said."""
    parts = _parts(tmp_path, bin_dir)
    parts.use_case.paths_writable = ("src/",)
    _with_closure(parts, {"CLAUDE.md": "@src/README.md y @docs/r.md", "src/README.md": "x"}, {})

    check = _by_name(parts.use_case.execute(RUN))[HARNESS_PATHS_CHECK]

    assert check.warnings == (in_reach_warning("src/README.md"),)
    assert check.problems == ()


def test_an_exemption_of_the_driver_over_a_named_path_stops_the_run(
    tmp_path: Path, bin_dir: Path
) -> None:
    parts = _parts(tmp_path, bin_dir)
    parts.use_case.driver_exempt_paths = ("conftest.py",)
    _with_closure(parts, {"AGENTS.md": "@tests/conftest.py"}, {})

    report = parts.use_case.execute(RUN)

    [problem] = report.problems
    assert problem.kind == "config"
    assert problem.message.startswith("El arnés del agente nombra tests/conftest.py")


def test_an_uncommitted_harness_file_is_warned_of(tmp_path: Path, bin_dir: Path) -> None:
    parts = _parts(tmp_path, bin_dir)
    _with_closure(parts, {"CLAUDE.md": "c"}, {})
    parts.vcs.status.return_value = [".claude/skills/nueva/SKILL.md", "src/a.py"]

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", uncommitted_warns=True))

    assert _by_name(report)[HARNESS_PATHS_CHECK].warnings == (
        uncommitted_warning([".claude/skills/nueva/SKILL.md"]),
    )


def test_the_local_settings_warn_of_their_allow_rules(tmp_path: Path, bin_dir: Path) -> None:
    """D6 over the local file that reaches the copy: its `allow` rules don't apply either."""
    parts = _parts(tmp_path, bin_dir)
    _with_closure(parts, {"CLAUDE.md": "c"}, {".claude/settings.local.json": _HEAD_SETTINGS})

    report = parts.use_case.execute(RUN)

    [warning] = _by_name(report)[HARNESS_CHECK].warnings
    assert warning.startswith("`.claude/settings.local.json` permite 3 reglas que no se aplican")
    assert report.ignored_allow == {".claude/settings.local.json": 3}


# The controls of the run's end (0.38.0, amendment of ADR-0007).


def _head(report: PreconditionsReport) -> PreconditionCheck:
    [head] = [c for c in report.checks if c.name == preconditions.HEAD_CONTROLS]
    return head


def _run_control(control_id: str, report: str = "exit-code") -> CommandControl:
    run = f"herramienta {control_id} {{out}}" if report == "junit" else f"herramienta {control_id}"
    return CommandControl(control_id, "L2", run, cast(ReportFormat, report), stage="run")


def test_head_runs_the_blocking_controls_of_every_attempt_and_of_the_runs_end(
    tmp_path: Path, bin_dir: Path
) -> None:
    parts = _with_contract(tmp_path, bin_dir)
    parts.use_case.head_controls = [_blocking("lint")]
    parts.use_case.run_controls = [_run_control("unit")]
    parts.use_case.readers = MagicMock(spec=ReportReaders)
    parts.environment.ensure.return_value = None

    def run(cmd: Sequence[str], cwd: Path, timeout_s: int, *_: object) -> CommandOutput:
        return CommandOutput(returncode=1 if cmd[1] == "unit" else 0, stdout="", stderr="")

    parts.environment.run.side_effect = run
    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path / "s"))

    ran = [call.args[0][1] for call in parts.environment.run.call_args_list]
    assert ran == ["lint", "unit"]
    [problem] = _head(report).problems
    assert "El control 'unit' no pasa en HEAD" in problem.message


def test_a_run_control_where_a_persons_test_waits_stops_the_run_with_10(
    tmp_path: Path, bin_dir: Path
) -> None:
    """Invariant 4: that test is part of its scenario's green, which only an attempt gives."""
    parts = _with_contract(tmp_path, bin_dir)
    _specified(parts, "A-1", "A-2")
    parts.use_case.run_controls = [_run_control("unit", "junit")]
    parts.use_case.readers = all_readers()
    parts.environment.ensure.return_value = None
    waiting = (
        '<testsuites><testsuite><testcase name="t" classname="tests.test_a">'
        '<skipped type="pytest.skip" message="lictor: espera a A-2"/></testcase>'
        "</testsuite></testsuites>"
    )

    def run(cmd: Sequence[str], cwd: Path, timeout_s: int, *_: object) -> CommandOutput:
        Path(cmd[2]).write_text(waiting, encoding="utf-8")
        return CommandOutput(returncode=0, stdout="", stderr="")

    parts.environment.run.side_effect = run
    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path / "s"))

    assert [p.message for p in _head(report).problems] == [
        "El control unit tiene tests que esperan a A-2: déjalo en `attempt`, o pon esos tests "
        "en un control de `attempt`."
    ]
    assert precondition_exit_code(report.problems) == 10


def test_doctor_tells_the_runs_end_controls_with_a_tick_never_a_warning(
    tmp_path: Path, bin_dir: Path
) -> None:
    parts = _parts(tmp_path, bin_dir)
    parts.use_case.run_controls = [_run_control("unit")]

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", check_stage=True))

    moment = next(c for c in report.checks if c.name == "Momento de los controles")
    assert moment.warnings == ()
    assert moment.detail is not None
    assert moment.detail.startswith("unit corre una vez al final del run")


# The suite's budget and the measured pyramid on HEAD (0.38.0): facts, never a problem.


def _head_timed(
    tmp_path: Path, bin_dir: Path, controls: list[CommandControl], duration_ms: int
) -> PreconditionsReport:
    parts = _with_contract(tmp_path, bin_dir)
    parts.use_case.head_controls = controls
    readers = MagicMock(spec=ReportReaders)
    readers.junit = MagicMock()
    readers.junit.read.return_value = JUnitReport(
        (TestCaseResult("test_a", seconds=1.5), TestCaseResult("test_b"))
    )
    parts.use_case.readers = readers
    parts.environment.ensure.return_value = None
    parts.environment.run.return_value = CommandOutput(
        returncode=0, stdout="", stderr="", duration_ms=duration_ms
    )
    return parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path / "s"))


def test_doctor_tells_a_control_above_its_budget_on_head_and_stops_nothing(
    tmp_path: Path, bin_dir: Path
) -> None:
    lint = replace(_blocking("lint"), budget_s=30)

    report = _head_timed(tmp_path, bin_dir, [lint], 41_000)

    [budget] = [c for c in report.checks if c.name == preconditions.SUITE_BUDGET]
    assert budget.problems == ()
    assert budget.warnings == (
        "lint tardó 41 s, por encima de su presupuesto de la suite de 30 s: un run no falla "
        "por ello; `lictor check`, con el trabajo cerrado, sí",
    )
    [head] = [c for c in report.checks if c.name == preconditions.HEAD_CONTROLS]
    assert head.problems == ()


def test_doctor_says_a_control_within_its_budget_with_its_figure(
    tmp_path: Path, bin_dir: Path
) -> None:
    lint = replace(_blocking("lint"), budget_s=30)

    report = _head_timed(tmp_path, bin_dir, [lint], 4_000)

    [budget] = [c for c in report.checks if c.name == preconditions.SUITE_BUDGET]
    assert budget.detail == "lint 4 s de 30 s"
    assert budget.warnings == ()


def test_without_budgets_or_tests_doctor_adds_nothing(tmp_path: Path, bin_dir: Path) -> None:
    report = _head_timed(tmp_path, bin_dir, [_blocking("lint")], 41_000)

    names = [c.name for c in report.checks]
    assert preconditions.SUITE_BUDGET not in names
    assert preconditions.PYRAMID not in names
    assert names[-1] == preconditions.HEAD_CONTROLS


def test_doctor_tells_the_layers_of_heads_junit_controls(tmp_path: Path, bin_dir: Path) -> None:
    unit = CommandControl(id="unit", level="L2", run="herramienta unit {out}", report="junit")

    report = _head_timed(tmp_path, bin_dir, [unit], 1_000)

    [pyramid] = [c for c in report.checks if c.name == preconditions.PYRAMID]
    assert pyramid.detail == "unit 2 tests en 1,5 s"


# F07 of 0.2.0: `doctor` checks the features with the rule `load_spec` uses, every problem at once.
# Real features and a real repository: the repro cases of `test_v0_2_0_doctor_features.py` but the
# run's refusal came down here.
_IVA = (
    "# language: es\nCaracterística: IVA\n\n  @IVA-001\n  Escenario: General\n"
    "    Dado una factura con importe 100\n    Entonces el total es 121\n"
)
_BROKEN = (
    "# language: es\nCaracterística: IVA\n\n"
    "  @IVA-001\n  Escenario: General\n    Dado un importe\n    Entonces 121\n\n"
    "  @IVA-001\n  Escenario: Repetido\n    Dado un importe\n    Entonces 121\n\n"
    "  Escenario: Sin ID\n    Dado un importe\n    Entonces 121\n\n"
    "  @IVA-004\n  Esquema del escenario: Varios\n    Dado un importe <i>\n    Entonces <t>\n\n"
    "    Ejemplos:\n      | i | t |\n      | 1 | 2 |\n"
)
_DRAFT = "# language: es\n# pendiente\n"
_NO_SCENARIOS = "# language: es\nCaracterística: Pendiente\n"


def _doctor_features(
    tmp_path: Path, bin_dir: Path, features: dict[str, str]
) -> dict[str, PreconditionCheck]:
    root = tmp_path / "proyecto"
    for name, text in features.items():
        (root / "features").mkdir(parents=True, exist_ok=True)
        (root / "features" / name).write_text(text, encoding="utf-8")
    for args in (
        ["init", "-q", "-b", "main"],
        ["config", "user.name", "Ana"],
        ["config", "user.email", "ana@example.com"],
        ["add", "-A"],
        ["commit", "-q", "--allow-empty", "-m", "features"],
    ):
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)
    parts = _parts(root, bin_dir)
    parts.use_case.vcs = GitCli(root)
    parts.use_case.spec_source = GherkinSource()
    request = PreconditionsRequest(run_id="r1", environment="none", features=True)
    return {check.name: check for check in parts.use_case.execute(request).checks}


def _read(texts: Sequence[str], expected: Sequence[str]) -> bool:
    """Each text says what was expected, followed by its fix (`test_spec_rules.py` has them
    whole)."""
    return len(texts) == len(expected) and all(map(str.startswith, texts, expected))


def test_f07_doctor_lists_every_problem_of_the_features(tmp_path: Path, bin_dir: Path) -> None:
    checks = _doctor_features(tmp_path, bin_dir, {"iva.feature": _BROKEN, "vacio.feature": _DRAFT})

    found = checks["Escenarios"]
    assert {p.kind for p in found.problems} == {"config"}
    assert _read(
        [p.message for p in found.problems],
        [
            "features/iva.feature:10: el escenario «Repetido» usa el ID @IVA-001, que ya tiene "
            "features/iva.feature:5",
            "features/iva.feature:14: el escenario «Sin ID» no tiene ID",
            "features/iva.feature:19: el escenario «Varios» es un Esquema del escenario "
            "(Scenario Outline), que Lictor no admite",
        ],
    )
    assert _read(found.warnings, ["features/vacio.feature: está vacío"])


def test_f07_empty_features_are_warnings_and_stop_nothing(tmp_path: Path, bin_dir: Path) -> None:
    """A draft left in `features/` demands nothing: `doctor` tells, and `load_spec` skips it
    (`test_load_skips_an_empty_feature_file`)."""
    drafts = {"iva.feature": _IVA, "borrador.feature": _DRAFT, "pendiente.feature": _NO_SCENARIOS}

    found = _doctor_features(tmp_path, bin_dir, drafts)["Escenarios"]

    assert found.problems == ()
    assert _read(
        found.warnings,
        [
            "features/borrador.feature: está vacío",
            "features/pendiente.feature:2: la característica «Pendiente» no tiene escenarios",
        ],
    )


def test_f07_only_empty_features_stop_the_run(tmp_path: Path, bin_dir: Path) -> None:
    found = _doctor_features(tmp_path, bin_dir, {"borrador.feature": _DRAFT})["Escenarios"]

    assert _read([p.message for p in found.problems], ["features/: no hay ningún escenario"])
    assert _read(found.warnings, ["features/borrador.feature: está vacío"])


def test_f07_valid_features_pass_and_tell_the_order_of_the_pending(
    tmp_path: Path, bin_dir: Path
) -> None:
    checks = _doctor_features(tmp_path, bin_dir, {"iva.feature": _IVA})

    assert (checks["Escenarios"].problems, checks["Escenarios"].warnings) == ((), ())
    assert checks[preconditions.SCENARIO_ORDER].detail is not None


# Services (0.38.1): their programs, what would collide or leak, and their start on HEAD (D6).
_DB = Service("db", "herramienta serve {port.p}", "herramienta ready", ports=("p",))


def _with_services(
    tmp_path: Path,
    bin_dir: Path,
    *,
    acceptance: tuple[str, ...] = ("db",),
    declared: Service = _DB,
) -> tuple[_Parts, PlainEnvironment]:
    parts = _with_contract(tmp_path, bin_dir)
    plain = PlainEnvironment(FakeRunner(), services=(declared,))
    parts.environment.services.side_effect = plain.services
    parts.environment.ensure.return_value = None
    parts.use_case.services = (declared,)
    parts.use_case.service_consumers = (Consumer(ACCEPTANCE_ID, acceptance),)
    return parts, plain


def test_without_services_doctor_has_no_check_of_them(tmp_path: Path, bin_dir: Path) -> None:
    parts = _with_contract(tmp_path, bin_dir)

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path / "s"))

    assert preconditions.SERVICES not in [check.name for check in report.checks]
    parts.environment.services.assert_not_called()
    assert report.services == ()


def test_a_service_whose_program_is_missing_cant_start(tmp_path: Path, bin_dir: Path) -> None:
    parts, _ = _with_services(tmp_path, bin_dir, declared=replace(_DB, start="ausente serve"))

    report = parts.use_case.execute(RUN)

    [services] = [check for check in report.checks if check.name == preconditions.SERVICES]
    [problem] = services.problems
    assert problem.kind == "environment"
    assert "'ausente'" in problem.message
    assert "start del servicio 'db'" in problem.message


def test_doctor_warns_of_a_service_without_ports(tmp_path: Path, bin_dir: Path) -> None:
    parts, _ = _with_services(
        tmp_path, bin_dir, declared=replace(_DB, start="herramienta serve", ports=())
    )

    report = parts.use_case.execute(RUN)

    [services] = [check for check in report.checks if check.name == preconditions.SERVICES]
    assert services.problems == ()
    assert "dos runs a la vez chocarían" in services.warnings[0]


def test_a_service_only_the_acceptance_needs_starts_once_on_head(
    tmp_path: Path, bin_dir: Path
) -> None:
    parts, plain = _with_services(tmp_path, bin_dir)

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path / "s"))

    names = [check.name for check in report.checks]
    assert names.count(preconditions.SERVICES) == 1
    assert _by_name(report)[preconditions.SERVICES].problems == ()
    assert plain.host.calls == [("start", "db"), ("alive", "db"), ("alive", "db"), ("stop", "db")]
    assert plain.host.running == 0
    assert (tmp_path / "s" / "servicios").is_dir()
    assert report.services == (ServiceUse("db", starts=1),)


def test_a_service_that_doesnt_start_on_head_stops_the_run_before_any_call(
    tmp_path: Path, bin_dir: Path
) -> None:
    parts, plain = _with_services(tmp_path, bin_dir)
    plain.host.refused.add("db")

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path / "s"))

    [services] = [check for check in report.checks if check.name == preconditions.SERVICES]
    [problem] = services.problems
    assert problem.kind == "config"
    assert "El servicio 'db' no arrancó" in problem.message
    assert "no lo declares todavía en needs" in problem.message
    assert precondition_exit_code(report.problems) == 10
    assert plain.host.running == 0


def test_a_service_the_controls_on_head_started_isnt_started_again(
    tmp_path: Path, bin_dir: Path
) -> None:
    parts, plain = _with_services(tmp_path, bin_dir, acceptance=())
    lint = replace(_blocking("lint"), needs=("db",))
    parts.use_case.head_controls = [lint]
    parts.use_case.service_consumers = (Consumer("lint", ("db",)),)
    parts.use_case.readers = MagicMock(spec=ReportReaders)
    parts.environment.run.return_value = CommandOutput(returncode=0, stdout="", stderr="")

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path / "s"))

    checks = _by_name(report)
    assert checks[preconditions.HEAD_CONTROLS].problems == ()
    assert checks[preconditions.SERVICES].problems == ()
    assert [call for call in plain.host.calls if call[0] == "start"] == [("start", "db")]
    assert not (tmp_path / "s" / "servicios").exists()
    assert report.services == (ServiceUse("db", starts=1),)


def test_the_start_tells_what_its_controls_and_its_probe_used(
    tmp_path: Path, bin_dir: Path
) -> None:
    """F1b (0.38.3): both open a session on HEAD, and each service's stop counts in its own."""
    parts, plain = _with_services(tmp_path, bin_dir)
    cola = replace(_DB, id="cola")
    plain.declared = parts.use_case.services = (_DB, cola)
    parts.use_case.head_controls = [replace(_blocking("lint"), needs=("db",))]
    parts.use_case.service_consumers = (
        Consumer("lint", ("db",)),
        Consumer(ACCEPTANCE_ID, ("db", "cola")),
    )
    parts.use_case.readers = MagicMock(spec=ReportReaders)
    parts.environment.run.return_value = CommandOutput(returncode=0, stdout="", stderr="")
    plain.host.forced.add("cola")

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path / "s"))

    assert report.services == (
        ServiceUse("db", starts=1),
        ServiceUse("cola", starts=1, forced_stops=1),
    )


# 0.38.2: `doctor` tells what `acceptance.parallel` gives on this machine.


def _parallel(monkeypatch: pytest.MonkeyPatch, **lengths: object) -> None:
    monkeypatch.setattr(preconditions, "own_tmp_root", lambda _root: lengths.get("root"))
    monkeypatch.setattr(
        preconditions, "own_tmp_lengths", lambda _root: lengths.get("lengths", (20, 20))
    )


def test_without_parallel_doctor_says_nothing_of_it(tmp_path: Path, bin_dir: Path) -> None:
    parts = _parts(tmp_path, bin_dir)
    parts.use_case = replace(parts.use_case, red_batches=RedBatches(1, 8))

    assert [check.name for check in parts.use_case.execute(RUN).checks] == NAMES


def test_doctor_tells_the_runs_at_once_the_cpus_and_the_services_alive(
    tmp_path: Path, bin_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    parts = _parts(tmp_path, bin_dir)
    parts.use_case = replace(
        parts.use_case,
        red_batches=RedBatches(8, 2),
        service_consumers=(Consumer("lint"), Consumer(ACCEPTANCE_ID, ("db", "api"))),
    )
    _parallel(monkeypatch, root=Path("/corto/lictor-x"))

    report = parts.use_case.execute(RUN)

    [check] = [c for c in report.checks if c.name == PARALLEL_CHECK]
    assert check.detail == (
        "acceptance.parallel 8: afirmas que los tests de aceptación no comparten nada fuera de su "
        "clon y su TMPDIR; hasta 2 ejecuciones de los impostores a la vez (2 CPU para este "
        "proceso); hasta 4 servicios vivos a la vez; el TMPDIR de cada una mide 20 caracteres (el "
        "de Lictor, 20), bajo /corto/lictor-x"
    )
    assert check.warnings == ()  # a short own TMPDIR: nothing to clear
    assert report.problems == []


def test_doctor_warns_of_an_own_tmpdir_past_half_a_sockets_path(
    tmp_path: Path, bin_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    parts = _parts(tmp_path, bin_dir)
    parts.use_case = replace(parts.use_case, red_batches=RedBatches(2, 8))
    _parallel(monkeypatch, lengths=(80, 49))

    [check] = [c for c in parts.use_case.execute(RUN).checks if c.name == PARALLEL_CHECK]

    assert check.detail is not None
    assert check.detail.endswith("mide 80 caracteres (el de Lictor, 49)")
    [warning] = check.warnings
    assert "mide 80 caracteres: deja menos de la mitad de los 104" in warning
    assert warning.endswith("deja acceptance.parallel en 1.")


def test_each_control_on_head_starts_from_head(tmp_path: Path, bin_dir: Path) -> None:
    """What one control leaves in HEAD's clone the next one doesn't see (0.38.2)."""
    parts = _with_contract(tmp_path, bin_dir)
    parts.use_case.head_controls = [_blocking("lint"), _blocking("types")]
    parts.use_case.readers = MagicMock(spec=ReportReaders)
    parts.environment.ensure.return_value = None
    parts.vcs.export_tree.side_effect = lambda _rev, dest: dest.mkdir(parents=True)
    found: list[bool] = []

    def run(cmd: Sequence[str], cwd: Path, timeout_s: int, *_: object) -> CommandOutput:
        left = Path(cwd) / ".dejado"
        found.append(left.exists())
        left.write_text("x", encoding="utf-8")
        return CommandOutput(returncode=0, stdout="", stderr="")

    parts.environment.run.side_effect = run
    parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path / "s"))

    assert found == [False, False]


@pytest.mark.parametrize(
    ("at_head", "in_tree", "told"),
    [
        (True, False, "detail"),
        (True, True, "detail"),
        (False, True, "warning"),
        (False, False, None),
    ],
)
def test_doctor_tells_an_assertion_without_a_terminal_only_when_one_says_so(
    tmp_path: Path, bin_dir: Path, at_head: bool, in_tree: bool, told: str | None
) -> None:
    """0.38.2: ✓ when HEAD's `lictor.json` allows it, ⚠ when only the tree's says so, and no
    line at all without the key, as in 0.38.1. Only HEAD's commit is asked."""
    parts = _parts(tmp_path, bin_dir)
    parts.vcs.resolve_commit.return_value = "h" * 40
    asked: list[str] = []

    def allows(rev: str) -> bool:
        asked.append(rev)
        return at_head

    parts.use_case = replace(parts.use_case, unattended_at=allows, unattended_in_tree=in_tree)

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", config_advice=True))

    named = {check.name: check for check in report.checks}
    assert asked == ["h" * 40]
    assert report.problems == []
    if told is None:
        assert UNATTENDED_CHECK not in named
        return
    check = named[UNATTENDED_CHECK]
    expected = unattended_check(at_head=at_head, in_tree=in_tree)
    assert (check.detail, check.warnings) == (
        (expected, ()) if told == "detail" else (None, (expected,))
    )
    assert "--yes" not in str(expected)


def test_doctor_without_commits_reads_no_delegation(tmp_path: Path, bin_dir: Path) -> None:
    parts = _parts(tmp_path, bin_dir)
    parts.vcs.resolve_commit.return_value = None
    parts.use_case = replace(parts.use_case, unattended_at=lambda _rev: True)

    report = parts.use_case.execute(PreconditionsRequest(run_id="r1", config_advice=True))

    assert UNATTENDED_CHECK not in [check.name for check in report.checks]


INHERITED = "Variables heredadas"


@pytest.mark.parametrize(
    "asked",
    [VerificationEnvSpec(asked_inherit=("A",)), VerificationEnvSpec(asked_prepare_inherit=("A",))],
    ids=["inherit", "prepare_inherit"],
)
def test_what_the_person_asks_to_inherit_and_is_there_passes(
    tmp_path: Path, bin_dir: Path, asked: VerificationEnvSpec
) -> None:
    parts = _parts(tmp_path, bin_dir)
    parts.environment.spec = asked
    parts.environment.missing_inherit.return_value = {}

    report = parts.use_case.execute(RUN)

    names = [check.name for check in report.checks]
    assert names.index(INHERITED) == names.index("Entorno de verificación") - 1
    [found] = [check for check in report.checks if check.name == INHERITED]
    assert found == PreconditionCheck(INHERITED)
    assert report.inherit_warnings == ()


def test_a_variable_nobody_exported_is_a_warning_and_never_a_problem(
    tmp_path: Path, bin_dir: Path
) -> None:
    """E4 of encina: told too when the environment isn't built, with the same exit code."""
    parts = _parts(tmp_path, bin_dir)
    parts.environment.spec = VerificationEnvSpec(asked_inherit=("A", "B"))
    parts.environment.missing_inherit.return_value = {"verification.inherit": ("A", "B")}

    report = parts.use_case.execute(
        PreconditionsRequest(run_id="r1", environment="none", skip_reason="x")
    )

    assert report.problems == []
    assert report.checks[-1].skipped is not None
    assert report.inherit_warnings == (
        "Falta en el entorno lo que lictor.json pide heredar (`verification.inherit`): A, B. "
        "Los comandos de verificación correrán sin ello: expórtalo antes de lanzar, o quítalo de "
        "lictor.json.",
    )


def test_what_only_the_profile_inherits_has_no_check(tmp_path: Path, bin_dir: Path) -> None:
    parts = _parts(tmp_path, bin_dir)
    parts.environment.spec = VerificationEnvSpec(inherit=("A",), prepare_inherit=("B",))

    report = parts.use_case.execute(RUN)

    assert INHERITED not in [check.name for check in report.checks]
    parts.environment.missing_inherit.assert_not_called()


# --- 0.39.0 (ADR-0031): a service Lictor doesn't start --------------------------------------


def _outside(
    tmp_path: Path, bin_dir: Path, *declared: Declared, needs: tuple[str, ...] = ("app",)
) -> tuple[_Parts, PlainEnvironment, "_ReadyTool"]:
    parts, plain = _with_services(tmp_path, bin_dir, acceptance=needs)
    plain.runner = tool = _ReadyTool()
    plain.declared = parts.use_case.services = declared or (_APP,)
    return parts, plain, tool


_APP = replace(APP, ready="herramienta ready", env=("APP_URL",))
_OTHER = replace(_APP, id="cola", env=())


class _ReadyTool(FakeRunner):
    """`herramienta ready` answers while `up`; everything else passes."""

    up = True

    def run(self, cmd: Sequence[str], *args: Any, **kwargs: Any) -> CommandOutput:
        super().run(cmd, *args, **kwargs)
        return CommandOutput(1 if list(cmd)[1:] == ["ready"] and not self.up else 0, "", "")


def _doctor(parts: _Parts, tmp_path: Path) -> PreconditionsReport:
    return parts.use_case.execute(PreconditionsRequest(run_id="r1", survey_dir=tmp_path / "s"))


def _services_problems(report: PreconditionsReport) -> list[tuple[str, str]]:
    return [
        (p.kind, p.message)
        for check in report.checks
        if check.name == preconditions.SERVICES
        for p in check.problems
    ]


def test_doctor_only_asks_a_service_from_outside(tmp_path: Path, bin_dir: Path) -> None:
    parts, plain, tool = _outside(tmp_path, bin_dir)

    report = _doctor(parts, tmp_path)

    assert _services_problems(report) == []
    assert plain.host.calls == []
    assert [call["cmd"] for call in tool.calls] == [["herramienta", "ready"]]
    assert report.services == (ServiceUse("app", probes=1),)
    assert "comprueba que responde, no qué ejecuta" in "".join(
        _by_name(report)[preconditions.SERVICES].warnings
    )


def test_doctor_tells_all_that_dont_answer_and_starts_nothing(
    tmp_path: Path, bin_dir: Path
) -> None:
    parts, plain, tool = _outside(tmp_path, bin_dir, _DB, _APP, _OTHER, needs=("db", "app", "cola"))
    tool.up = False

    report = _doctor(parts, tmp_path)

    problems = _services_problems(report)
    assert [kind for kind, _ in problems] == ["environment", "environment"]
    assert problems[0][1].startswith("El servicio de fuera 'app' no responde")
    assert problems[1][1].startswith("El servicio de fuera 'cola' no responde")
    assert plain.host.calls == []


def test_a_variable_nobody_exported_is_told_once_and_nothing_is_asked(
    tmp_path: Path, bin_dir: Path
) -> None:
    parts, _, tool = _outside(tmp_path, bin_dir)
    parts.environment.missing_service_env.return_value = {"app": ("APP_URL",)}
    parts.environment.missing_inherit.return_value = {"verification.inherit": ("APP_URL", "OTRA")}
    parts.environment.spec = VerificationEnvSpec(asked_inherit=("APP_URL", "OTRA"))

    report = _doctor(parts, tmp_path)

    [(kind, message)] = _services_problems(report)
    assert kind == "environment"
    assert "`APP_URL`" in message
    assert tool.calls == []
    told = "".join(w for check in report.checks for w in check.warnings if "OTRA" in w)
    assert told
    assert "APP_URL" not in told


def test_a_service_nobody_needs_is_neither_asked_nor_missed(tmp_path: Path, bin_dir: Path) -> None:
    parts, _, tool = _outside(tmp_path, bin_dir, needs=())
    parts.environment.missing_service_env.return_value = {"app": ("APP_URL",)}

    report = _doctor(parts, tmp_path)

    assert _services_problems(report) == []
    assert tool.calls == []


@pytest.mark.parametrize("up", [True, False])
def test_a_control_on_head_without_its_service_is_not_the_projects(
    tmp_path: Path, bin_dir: Path, up: bool
) -> None:
    """The control says it couldn't be judged, and the probe says the service doesn't answer;
    one that answered the control isn't asked again."""
    parts, _, tool = _outside(tmp_path, bin_dir)
    tool.up = up
    parts.use_case.head_controls = [replace(_blocking("lint"), needs=("app",)), _blocking("roto")]
    parts.use_case.service_consumers = (Consumer("lint", ("app",)),)
    parts.use_case.readers = MagicMock(spec=ReportReaders)
    parts.environment.run.side_effect = lambda cmd, *_: CommandOutput(int(cmd[1] == "roto"), "", "")

    report = _doctor(parts, tmp_path)

    head = _by_name(report)[preconditions.HEAD_CONTROLS].problems
    asked = (tmp_path / "s" / "servicios").exists()
    if up:
        assert [p.kind for p in head] == ["config"]
        assert not asked
    else:
        assert [p.kind for p in head] == ["config", "environment"]
        assert "'lint' no se pudo juzgar en HEAD" in head[1].message
        assert asked
        assert [kind for kind, _ in _services_problems(report)] == ["environment"]


# --- 0.39.0 (ADR-0030): what the scenarios stand on ------------------------------------------


def _founded(
    tmp_path: Path, bin_dir: Path, codes: dict[str, int], **request: Any
) -> tuple[PreconditionsReport, HeadGround | None]:
    """A start with entry points and a base, and what their checks were asked."""
    parts, _ = _with_head_controls(tmp_path, bin_dir, codes)
    parts.use_case.needs_plugins = {}
    parts.use_case.survey = None
    founded = MagicMock(spec=StartFoundations)
    founded.names = ("Puntos de entrada", "Base de pruebas")
    problem = PreconditionProblem("config", "nadie entra")
    check = FoundationCheck("Puntos de entrada", (problem,), ("ojo",), "3", None)
    founded.execute.return_value = Foundations((check,), {"entry_points": {"points": []}})
    parts.use_case.foundations = founded
    asked = PreconditionsRequest(**{"run_id": "r1", "survey_dir": tmp_path / "s", **request})
    report = parts.use_case.execute(asked)
    calls = founded.execute.call_args_list
    return report, calls[0].args[0] if calls else None


def test_the_foundations_are_checked_after_the_controls_on_head(
    tmp_path: Path, bin_dir: Path
) -> None:
    report, ground = _founded(tmp_path, bin_dir, {"lint": 0})

    names = [check.name for check in report.checks]
    assert names.index("Puntos de entrada") == names.index(preconditions.HEAD_CONTROLS) + 1
    assert _by_name(report)["Puntos de entrada"] == PreconditionCheck(
        "Puntos de entrada",
        (PreconditionProblem("config", "nadie entra"),),
        warnings=("ojo",),
        detail="3",
    )
    assert report.foundations == {"entry_points": {"points": []}}
    assert ground is not None
    assert (ground.env_id, ground.survey_dir, ground.stop, ground.fresh) == (
        "r1",
        tmp_path / "s",
        None,
        False,
    )
    assert ground.result is not None
    assert [entry.control.id for entry in ground.result.controls] == ["lint"]


def test_a_run_that_is_going_to_stop_is_told_to_observe_nothing(
    tmp_path: Path, bin_dir: Path
) -> None:
    _, stopped = _founded(tmp_path, bin_dir, {"lint": 1})
    assert stopped is not None
    assert stopped.stop == "no comprobado: antes hay que resolver lo anterior"


def test_doctor_still_checks_them_when_the_project_s_own_controls_fail(
    tmp_path: Path, bin_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def built(self: CheckPreconditions, env: Any, req: Any, *_: Any, **__: Any) -> Any:
        return self._built(env, req)

    monkeypatch.setattr(CheckPreconditions, "_environment", built)

    _, ground = _founded(tmp_path, bin_dir, {"lint": 1}, environment="kept", fresh=True)

    assert ground is not None
    assert (ground.stop, ground.fresh) == (None, True)


def test_doctor_checks_none_of_them_when_what_failed_is_the_machine_s(
    tmp_path: Path, bin_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A service that doesn't answer says nothing of the points nor of the base."""
    silent = PreconditionProblem("environment", "no responde")
    probed = PreconditionCheck(preconditions.SERVICES, (silent,))
    monkeypatch.setattr(CheckPreconditions, "_probe_services", lambda *_: (probed, ()))
    monkeypatch.setattr(
        CheckPreconditions, "_environment", lambda self, env, req, *_, **__: self._built(env, req)
    )

    _, ground = _founded(tmp_path, bin_dir, {"lint": 0}, environment="kept")

    assert ground is not None
    assert ground.stop == "no comprobado: antes hay que resolver lo anterior"


def test_the_foundations_are_told_unchecked_when_nothing_is_built(
    tmp_path: Path, bin_dir: Path
) -> None:
    report, ground = _founded(
        tmp_path, bin_dir, {"lint": 0}, environment="none", skip_reason="no comprobado: x"
    )

    assert ground is None
    checks = _by_name(report)
    assert checks["Puntos de entrada"].skipped == "no comprobado: x"
    assert checks["Base de pruebas"].skipped == "no comprobado: x"
    assert report.foundations == {}
