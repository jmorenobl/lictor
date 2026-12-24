"""What has to hold before a command spends anything: the same checks for `run` and `doctor`.

Each check says what it found, so `doctor` can show them all, and the domain decides the exit
code from the kind of each problem: the project's (10) or the machine's (40).
"""

import os
import posixpath
import shutil
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from itertools import chain
from pathlib import Path
from typing import Literal

from lictor.application.api_baseline import ApiBaseline, resolve_base
from lictor.application.batches import RedBatches
from lictor.application.clean_turns import ExportedClone
from lictor.application.harness import HarnessClosure, LocalHarnessFiles
from lictor.application.head_run import HeadPlace, run_on_head
from lictor.application.integrity import IntegritySnapshot
from lictor.application.ports import Executor, ReportReaders, ServiceGate, SpecSource, Vcs
from lictor.application.run_files import (
    own_tmp_lengths,
    own_tmp_root,
    prepare_scratch,
    relative_to_project,
    verification_tree,
)
from lictor.application.skill import skill_stub_warnings
from lictor.application.spec_history import (
    SpecHistory,
    history_waits,
    specified,
    tree_scenarios,
)
from lictor.application.start_foundations import (
    SCENARIOS_UNLOADED,
    HeadGround,
    StartFoundations,
)
from lictor.application.start_survey import StartSurvey
from lictor.application.usecases.check_project import CheckProjectRequest, CheckProjectResult
from lictor.application.verification_env import VerificationEnvironment
from lictor.domain.api import UnresolvedBase, compare_api
from lictor.domain.assertion import UNATTENDED_CHECK, unattended_check
from lictor.domain.blind_spots import (
    BlindSpots,
    StartRules,
    blind_spots,
    configuration_problems,
    contradiction_problems,
    metadata_facts,
    missing_plugins,
    noted_plugins,
    program_problems,
)
from lictor.domain.controls import (
    ACCEPTANCE_ID,
    CommandControl,
    Control,
    command_controls,
    granted_tools,
    unrunnable_by_agent,
    whole_without_check,
)
from lictor.domain.durations import head_budget_lines
from lictor.domain.errors import EnvironmentUnavailableError, InternalLictorError, SpecError
from lictor.domain.generated import NO_GENERATED, Generated
from lictor.domain.harness_paths import (
    HARNESS_PATHS_CHECK,
    HarnessPaths,
    exempt_named_message,
    harness_paths_detail,
    in_reach_warning,
    named_in_reach,
    uncommitted_warning,
)
from lictor.domain.head_controls import (
    blocking_on_head,
    head_api_broken,
    head_control_problem,
    head_not_started,
    head_tampered,
    not_measured_yet,
    stub_tolerance,
)
from lictor.domain.hints import FEATURES_ROOT, ScopedHint, hints_detail, unmatched_paths
from lictor.domain.model import CommandOutput, PreconditionProblem, TurnLimits
from lictor.domain.person_tests import WaitingTest, WaitRules, due_size_problem
from lictor.domain.project_harness import (
    HARNESS_CHECK,
    ProjectHarness,
    harness_detail,
    harness_warnings,
    ignored_allow_record,
    with_instructions,
)
from lictor.domain.prompt_budget import (
    PROMPT_CHECK,
    PromptBudget,
    PromptMeasure,
    prompt_detail,
    prompt_measure,
    prompt_warning,
)
from lictor.domain.proof_level import (
    ProofDefences,
    ProofLevel,
    level_name,
    proof_level,
    warning_lines,
)
from lictor.domain.pyramid import doctor_detail, pyramid_of
from lictor.domain.red_batches import parallel_detail, tmpdir_warning
from lictor.domain.refactor_scope import NO_CODE, CodePaths, excluded_everything
from lictor.domain.reports import ApiComparison, ApiReport, InvalidReport, JUnitReport
from lictor.domain.results import Executed, Judged
from lictor.domain.rules import (
    CHECK_STAGE_ONLY,
    NO_COMMITS,
    control_label,
    forbidden_paths,
    guidance_conflicts,
    missing_executables,
    missing_inherit_warnings,
    path_within,
    project_unstarted,
    retired_text,
)
from lictor.domain.run_branches import uncommitted_left_out
from lictor.domain.run_stage import run_stage_waits_problem
from lictor.domain.services import (
    PROBE_ID,
    Consumer,
    Declared,
    ServiceDown,
    ServiceUse,
    external,
    head_service_failed,
    merge_uses,
    missing_env,
    needed_ids,
    raise_it,
    service_programs,
    service_warnings,
    unjudged_on_head,
    unprobed,
)
from lictor.domain.sources import SOURCES_CHECK, SourcesFacts, sources_check
from lictor.domain.spec_rules import pending_order
from lictor.domain.stages import (
    moment_detail,
)
from lictor.domain.start_context import START_CONTEXT_CHECK, StartContext, start_context_detail
from lictor.domain.survey import SurveyReport, module_names_warning
from lictor.domain.turns import TURN_LIMITS_CHECK, limits_detail
from lictor.domain.verdicts import report_cases
from lictor.domain.waited_proof import all_waits, waits_found

# What `doctor` says of an environment it kept from a `doctor` before (G5).
KEPT = (
    "reutilizado de un doctor anterior, en .lictor/doctor-env/ (lictor doctor --fresh lo rehace; "
    "un run construye el suyo)"
)

# A file of HEAD by its path, or None if HEAD doesn't hold it.
type HeadReader = Callable[[str], str | None]
EnvironmentCheck = Literal["run", "throwaway", "kept", "none"]
UNCONFIGURED = "no comprobado: la configuración no carga"
DEPENDENCIES = "Dependencias de la verificación"
INHERITED = "Variables heredadas"
BLIND_SPOTS = "Lo que los controles no ven"
CI_TESTS = "Tests de la CI"
SCENARIO_ORDER = "Orden de los escenarios"
HEAD_CONTROLS = "Los controles pasan en HEAD"
SUITE_BUDGET = "Presupuesto de la suite en HEAD"
PYRAMID = "Pirámide de tests en HEAD"
API_BASE = "La API frente a su base"
NONE_STARTS = (
    "no comprobado: no arranca ningún control que bloquea, como dice «Comandos de verificación»"
)
NO_SURVEY = "no comprobado: el perfil no declara cómo leerlo"
NO_NEEDS = "no comprobado: el perfil no declara qué necesita"
UNPREPARED = "sin prepare: no se construye ni se vigila"
PROOF_LEVEL = "Nivel de prueba"
CODE_PATHS = "Rutas de código"
GENERATED_PATHS = "Rutas generadas"
STUB_CHECKED = "Controles sobre el commit del driver"
GUIDANCE = "Indicaciones"
MODULE_NAMES = "Nombres de módulo de los tests"
NO_CODE_YET = (
    "no comprobado: aún no hay código en code_paths; lo juzga L0-alcance en el primer refactor"
)
AGENT_COMMANDS = "Órdenes del agente"
NO_COMMITS_SKIP = "no comprobado: el repositorio no tiene commits"
SERVICES = "Servicios"
PARALLEL_CHECK = "Impostores a la vez"


@dataclass(frozen=True)
class PreconditionCheck:
    """One check, with what it found; `skipped` says why it wasn't made.

    `warnings` are worth telling but stop nothing: they don't count for the exit code.
    """

    name: str
    problems: tuple[PreconditionProblem, ...] = ()
    skipped: str | None = None
    warnings: tuple[str, ...] = ()
    # What a check that passed has to tell: `✓ <name>: <detail>`.
    detail: str | None = None
    # The controls on HEAD: the cases of their blocking JUnit ones that wait for a scenario
    # (ADR-0026), which a new run keeps in its state.
    waiting: tuple[WaitingTest, ...] = ()
    # «Contexto de partida»: what the last run measured, which its text comes from (0.39.0).
    start_context: StartContext | None = None


@dataclass(frozen=True)
class PreconditionsRequest:
    """What to check.

    `environment` decides how `verification.prepare` is proven: by building the run's own
    environment, by building one that is thrown away, or not at all, with `skip_reason`.
    """

    run_id: str
    clean_tree: bool = True
    # In the person's checkout what isn't committed only stays out of the run (ADR-0005).
    uncommitted_warns: bool = False
    environment: EnvironmentCheck = "run"
    log_dir: Path | None = None
    skip_reason: str = ""
    features: bool = False
    skill: bool = False
    # Why the configuration didn't load, for `doctor` to tell it beside everything else (F30).
    config_problem: str | None = None
    # `doctor` answers for `lictor check` too: it also looks for the `check` controls' programs,
    # and warns that a run doesn't run them. A run and a resume only need the `attempt` ones.
    check_stage: bool = False
    # Where the survey of the start contract leaves its evidence (ADR-0015); without it, what
    # the project needs and what its controls don't see aren't checked.
    survey_dir: Path | None = None
    # With `kept`, where `doctor`'s environment stays between runs of it, and the key it is
    # rebuilt for when it changes: the configuration's and HEAD's tree (G5).
    kept_dir: Path | None = None
    env_key: str = ""
    # `doctor` tells what in the configuration would cost driver attempts (S39, S51).
    config_advice: bool = False
    # `doctor --fresh`: what was observed of this commit before isn't read (0.39.0).
    fresh: bool = False


@dataclass(frozen=True)
class PreconditionsReport:
    """Every check made, in order, and the version of the agent's CLI if it answered."""

    checks: tuple[PreconditionCheck, ...] = ()
    cli_version: str | None = None
    blind_spots: BlindSpots | None = None
    # HEAD against `api.base` at the start (H4 of 0.20.0): what was already broken, so a run only
    # warns of what it breaks.
    api_start: ApiComparison | None = None
    # What a green of the run can be trusted for (ADR-0020), with the plugins the environment
    # loads when it was built.
    proof: ProofLevel | None = None
    # The `allow` rules of HEAD's settings a run doesn't apply, by file (D6, 0.37.0).
    ignored_allow: Mapping[str, int] = field(default_factory=dict)
    # The harness's paths, from HEAD and the local files, which only a person changes (P3).
    harness_paths: HarnessPaths | None = None
    # What the driver's prompt measured at its worst, which `run.started` keeps (0.38.2).
    prompt_measure: PromptMeasure | None = None
    # The size of the project's instructions the harness loads, which `run.started` keeps
    # (0.39.0); None: nothing read the harness.
    instruction_bytes: int | None = None
    # What the services did on HEAD, with its controls and in their probe (0.38.3).
    services: tuple[ServiceUse, ...] = ()
    # What `run.started` keeps of the entry points and the test base (0.39.0); empty without them.
    foundations: Mapping[str, object] = field(default_factory=dict)

    @property
    def problems(self) -> list[PreconditionProblem]:
        return [problem for check in self.checks for problem in check.problems]

    @property
    def dependency_warnings(self) -> tuple[str, ...]:
        """What «Dependencias de la verificación» warned of, which a new run tells too."""
        return tuple(w for c in self.checks if c.name == DEPENDENCIES for w in c.warnings)

    @property
    def inherit_warnings(self) -> tuple[str, ...]:
        """What «Variables heredadas» warned of, which a new run tells too (0.38.3)."""
        return tuple(w for c in self.checks if c.name == INHERITED for w in c.warnings)

    @property
    def person_waits(self) -> tuple[WaitingTest, ...]:
        """The person's tests that wait for a scenario on HEAD, as its controls found them."""
        return tuple(test for check in self.checks for test in check.waiting)

    @property
    def start_context(self) -> StartContext | None:
        """What the last run measured of its calls' start, as data; None is «sin medir»."""
        return next((c.start_context for c in self.checks if c.start_context is not None), None)

    @property
    def prompt_warnings(self) -> tuple[str, ...]:
        """What «Prompt del driver» warned of, which a new run tells before its first call."""
        return tuple(w for c in self.checks if c.name == PROMPT_CHECK for w in c.warnings)


def _ignored_allow(harness: ProjectHarness | None) -> dict[str, int]:
    return ignored_allow_record(harness) if harness is not None else {}


# What checking on the environment just built gives: its checks, the blind spots, HEAD's API
# against its base, the level of proof, what the services did, and what the scenarios stand on.
type _Contract = tuple[
    list[PreconditionCheck],
    BlindSpots | None,
    ApiComparison | None,
    ProofLevel | None,
    tuple[ServiceUse, ...],
    Mapping[str, object],
]


@dataclass(frozen=True)
class _HeadChecked:
    """The controls on HEAD: their checks, and what they gave and what was due, if any ran."""

    checks: list[PreconditionCheck]
    result: CheckProjectResult | None = None
    waits: WaitRules | None = None

    @property
    def uses(self) -> tuple[ServiceUse, ...]:
        return self.result.services if self.result is not None else ()


@dataclass
class CheckPreconditions:
    """Check the repository, git, the agent, the temporary directory and the commands.

    `commands` maps a label that completes "el comando …" to each command a run verifies with;
    `check_stage_ids` are the controls only `lictor check` runs (ADR-0007), which `doctor` tells
    with ✓; `check_stage_commands` maps those that run a command of their own to it, whose
    program it looks for: a reader runs nothing (ADR-0008).
    `aside` is the environment a throwaway is made from, so that its events stay out of the runs'
    journal; without it, the run's own is used. `spec_source` checks the features when asked.
    Without a configuration there is neither an executor nor an environment to build: what needs
    them is skipped, and the rest is checked all the same (F30).
    """

    vcs: Vcs
    executor: Executor | None
    environment: VerificationEnvironment | None
    project_root: Path
    commands: Mapping[str, str] = field(default_factory=dict)
    check_stage_ids: Sequence[str] = ()
    check_stage_commands: Mapping[str, str] = field(default_factory=dict)
    # The ids the profile itself declares in `check`; the rest `lictor.json` writes (0.38.2).
    profile_check_ids: Sequence[str] = ()
    # The `check` controls that can't run at the run's end: doctor doesn't offer them `run`.
    run_refused_ids: Sequence[str] = ()
    aside: VerificationEnvironment | None = None
    spec_source: SpecSource | None = None
    # The start contract (ADR-0015): what the acceptance needs, and how to read what is seen.
    needs_plugins: Mapping[str, str] = field(default_factory=dict)
    plugins_noted: Mapping[str, str] = field(default_factory=dict)
    survey: StartSurvey | None = None
    start_rules: StartRules | None = None
    # What `doctor` says, in the profile's words, of test folders that share a module name (F11).
    module_names_advice: str | None = None
    # The controls a run verifies with, and how to read them: those that block must pass on HEAD
    # before any agent works, or the first attempt pays for what it can't fix.
    head_controls: Sequence[Control] = ()
    # The controls of the run's end (0.38.0): they block on HEAD too, but nothing of the agent's
    # (its grants, what it can't run) is computed from them.
    run_controls: Sequence[Control] = ()
    readers: ReportReaders | None = None
    # How the base of the public API is measured, and `api.base` (H4 of 0.20.0).
    api: ApiBaseline | None = None
    # Where the code is, with what the project excludes from it (ADR-0010, amendment of 0.23.0).
    code_paths: CodePaths = NO_CODE
    # The level of proof the defences give (ADR-0020), whether the profile or the project builds
    # the environment, and what the agent may run, to warn of what it couldn't check (D10).
    proof: ProofDefences | None = None
    env_prepared: bool = True
    acceptance_run: str = ""
    acceptance_select: str | None = None  # what narrows it in the agent's loop, if anything
    agent_whole: bool = True  # whether the implementer runs the whole acceptance (0.38.0)
    agent_tools: Sequence[str] = ()
    # The driver's prompt at its worst, and what bounds it: measured before any call (0.26.0).
    driver_prompt: Callable[[], str] | None = None
    prompt_budget: PromptBudget | None = None
    # The person's blocking controls the driver's commit passes, which meet its stubs (S39).
    stub_checked_controls: Sequence[str] = ()
    # The controls whose `driver` lictor.json writes: their decision, told with ✓ (0.38.2).
    driver_written: Collection[str] = ()
    # What the agent is told (`hints`, `scoped_hints`) and what it may not write (S51).
    guidance: Mapping[str, str] = field(default_factory=dict)
    # The hints themselves: `doctor` tells each text's size, and each scope that holds no feature.
    hints: str = ""
    scoped_hints: Sequence[ScopedHint] = ()
    suppressions: Sequence[str] = ()
    banned_patterns: Sequence[str] = ()
    generated: Generated = NO_GENERATED  # the paths a generator writes (ADR-0024)
    sources: SourcesFacts | None = None  # the code roots of a workspace (ADR-0027)
    turn_limits: TurnLimits = field(default_factory=TurnLimits)  # each role's, told by `doctor`
    # Whether a commit's `lictor.json` allows an assertion without a terminal, and whether the
    # tree's says so (0.38.2): `doctor` tells it only when either does.
    unattended_at: Callable[[str], bool] | None = None
    unattended_in_tree: bool = False
    # What HEAD holds of the person's harness, read by the backend's adapter from a reader of
    # HEAD's files (0.37.0). None: the backend has nothing to say of it.
    project_harness: Callable[[HeadReader], ProjectHarness] | None = None
    # The harness's paths and the person's local files of it (0.37.0, P3), with what an agent
    # writes: a path the harness names there is protected, and the driver's exemption can't
    # reach one.
    harness_closure: HarnessClosure | None = None
    paths_writable: Sequence[str] = ()
    paths_driver: Sequence[str] = ()
    driver_exempt_paths: Sequence[str] = ()
    # The services declared and every command that may need one, at any stage (0.38.1), with
    # whether the interface's impostor proves: it can't reach a service (D8).
    services: Sequence[Declared] = ()
    service_consumers: Sequence[Consumer] = ()
    interface_impostor: bool = False
    # How many of the red's impostors' runs go at once (0.38.2): `doctor` tells it above 1.
    red_batches: RedBatches | None = None
    # What the last run with a measure says its calls started with (0.39.0), for `doctor`.
    last_start: Callable[[], StartContext | None] | None = None
    # The entry points and the test base (0.39.0, ADR-0030); None when neither is declared.
    foundations: StartFoundations | None = None

    def execute(self, req: PreconditionsRequest) -> PreconditionsReport:
        repository = self.vcs.is_repository()
        has_commits = repository and self.vcs.has_commits()
        checks = self._project_checks(req, has_commits, repository=repository)
        harness, paths = self._harness_checks(req, checks) if has_commits else (None, None)
        checks.append(self._identity())
        executor, cli_version = self._executor()
        checks.append(executor)
        instructions = harness.instruction_bytes if harness is not None else None
        prompt, measure = self._driver_prompt(instructions or 0, has_commits=has_commits)
        if prompt is not None:
            checks.append(prompt)
        scratch = self._scratch()
        checks.append(scratch)
        if (parallel := self._parallel()) is not None:
            checks.append(parallel)
        environment = self.environment
        if environment is None:
            checks.append(PreconditionCheck("Comandos de verificación", skipped=UNCONFIGURED))
            checks.append(PreconditionCheck("Entorno de verificación", skipped=UNCONFIGURED))
            checks.extend(self._unchecked(req, UNCONFIGURED))
            return PreconditionsReport(
                tuple(checks),
                cli_version,
                ignored_allow=_ignored_allow(harness),
                harness_paths=paths,
                prompt_measure=measure,
                instruction_bytes=instructions,
            )
        checks.append(
            self._commands(req, lambda program: self._found(environment, program, has_commits))
        )
        if self.services:
            checks.append(self._services(environment, has_commits=has_commits))
        checks.extend(_inherited(environment, self._unreachable(environment)))
        built, spots, api_start, proof, uses, founded = self._environment(
            environment, req, checks, scratch_ok=not scratch.problems, has_commits=has_commits
        )
        checks.extend(built)
        return PreconditionsReport(
            _one_services_check(checks),
            cli_version,
            spots,
            api_start,
            proof,
            _ignored_allow(harness),
            paths,
            measure,
            instructions,
            services=uses,
            foundations=founded,
        )

    def _harness_checks(
        self, req: PreconditionsRequest, checks: list[PreconditionCheck]
    ) -> tuple[ProjectHarness | None, HarnessPaths | None]:
        """What HEAD and the local files hold of the agent's harness, and its paths, each told
        by a check of its own (0.37.0)."""
        local = self.harness_closure.local_files() if self.harness_closure is not None else None
        paths = self._harness_paths(local) if local is not None else None
        if paths is not None:
            checks.append(self._harness_paths_check(paths, req))
        harness = self._head_harness(local)
        if harness is not None:
            checks.append(self._harness(harness))
        return harness, paths

    def _head_harness(self, local: LocalHarnessFiles | None) -> ProjectHarness | None:
        """What HEAD holds of the harness, read without checking anything out, with the local
        files that reach the copy over it: their settings and instructions count (D6, P3)."""
        if self.project_harness is None:
            return None
        if self.harness_closure is not None and local is not None:
            _, read = self.harness_closure.reader(local)
            return self.project_harness(read)
        held = {entry.path for entry in self.vcs.tree_entries("HEAD")}

        def read_head(path: str) -> str | None:
            return self.vcs.read_file("HEAD", path) if path in held else None

        return self.project_harness(read_head)

    def _harness_paths(self, local: LocalHarnessFiles) -> HarnessPaths | None:
        """The harness's paths from HEAD and the local files now, kept for the run (P3)."""
        return self.harness_closure.refresh(local) if self.harness_closure is not None else None

    def _harness_paths_check(
        self, paths: HarnessPaths, req: PreconditionsRequest
    ) -> PreconditionCheck:
        """«Rutas del arnés»: what only a person changes, what of it lies where an agent writes,
        what stays out of the run uncommitted, and what the driver's exemption would reach."""
        in_reach = named_in_reach(paths.named, self.paths_writable, self.paths_driver)
        warnings = [in_reach_warning(path) for path in in_reach]
        if req.clean_tree and (left := self._uncommitted_harness(paths)):
            warnings.append(uncommitted_warning(left))
        exempt = exempt_named_message(self.driver_exempt_paths, paths.named)
        problems = (PreconditionProblem("config", exempt),) if exempt is not None else ()
        return PreconditionCheck(
            HARNESS_PATHS_CHECK,
            problems,
            warnings=tuple(warnings),
            detail=harness_paths_detail(paths),
        )

    def _uncommitted_harness(self, paths: HarnessPaths) -> list[str]:
        """The files of the harness the checkout changed and git doesn't ignore: out of a run."""
        changed = self.vcs.status()
        under = set(forbidden_paths(changed, paths.roots))
        return [path for path in changed if path in under or path_within(path, paths.named)]

    def _harness(self, harness: ProjectHarness) -> PreconditionCheck:
        """What runs with the agent, and what of it HEAD gets wrong or the run won't apply; and
        what the project's instructions ask that `L0-supresiones` refuses (S51)."""
        clashes = guidance_conflicts(
            harness.instruction_texts,
            self.suppressions,
            self.banned_patterns,
            instructions=True,
        )
        return PreconditionCheck(
            HARNESS_CHECK,
            warnings=(*harness_warnings(harness), *clashes),
            detail=harness_detail(harness),
        )

    def _project_checks(
        self, req: PreconditionsRequest, has_commits: bool, *, repository: bool = True
    ) -> list[PreconditionCheck]:
        """What is the project's own, before the machine: configuration, repository, rules.

        Outside a repository nothing of git can be asked; the rest is still checked (S56).
        """
        checks: list[PreconditionCheck] = []
        if req.config_problem is not None:
            problem = PreconditionProblem("config", req.config_problem)
            checks.append(PreconditionCheck("Configuración", (problem,)))
        checks.append(self._commits(has_commits) if repository else self._no_repository())
        if has_commits and self.code_paths.exclude:
            checks.append(self._code_left())
        if req.clean_tree and repository:
            checks.append(self._clean_tree(warn=req.uncommitted_warns))
        if req.features:
            checks.extend(self._features())
        return [*checks, *self._advice(req)]

    def _advice(self, req: PreconditionsRequest) -> list[PreconditionCheck]:
        """What `doctor` warns of and never stops for: the skill, the `check` stage, the
        configuration."""
        checks: list[PreconditionCheck] = []
        if req.skill and (warnings := skill_stub_warnings(self.project_root)):
            checks.append(PreconditionCheck("Skill de Lictor", warnings=warnings))
        if req.check_stage and (self.check_stage_ids or self.run_controls):
            checks.append(self._check_stage())
        if req.config_advice:
            checks.extend(self._clashes())
            checks.append(
                PreconditionCheck(TURN_LIMITS_CHECK, detail=limits_detail(self.turn_limits))
            )
            checks.extend(self._unattended())
            checks.extend(self._start_context())
        return checks

    def _start_context(self) -> list[PreconditionCheck]:
        """What the last run's calls started with, and what the person can leave out of it: told,
        never warned of, since how much is too much is theirs to say (ADR-0028, 0.39.0)."""
        if self.last_start is None:
            return []
        found = self.last_start()
        harness = found.harness if found is not None else None
        remedies = (
            self.executor.harness_remedies(harness)
            if self.executor is not None and harness is not None
            else ()
        )
        detail = start_context_detail(found, remedies)
        return [PreconditionCheck(START_CONTEXT_CHECK, detail=detail, start_context=found)]

    def _unattended(self) -> list[PreconditionCheck]:
        """Whether HEAD's `lictor.json` allows an assertion without a terminal (0.38.2): ✓ when
        it does, ⚠ when only the tree's says so; nothing when neither does."""
        head = self.vcs.resolve_commit("HEAD")
        at_head = head is not None and self.unattended_at is not None and self.unattended_at(head)
        told = unattended_check(at_head=at_head, in_tree=self.unattended_in_tree)
        if told is None:
            return []
        if at_head:
            return [PreconditionCheck(UNATTENDED_CHECK, detail=told)]
        return [PreconditionCheck(UNATTENDED_CHECK, warnings=(told,))]

    def _clashes(self) -> list[PreconditionCheck]:
        """What in the configuration a run would only find spending driver attempts: a check
        each, and only when it has something to say."""
        checks: list[PreconditionCheck] = []
        if self.stub_checked_controls:
            warnings, detail = stub_tolerance(self.stub_checked_controls, self.driver_written)
            checks.append(PreconditionCheck(STUB_CHECKED, warnings=warnings, detail=detail))
        clashes = guidance_conflicts(self.guidance, self.suppressions, self.banned_patterns)
        if (guidance := self._guidance(clashes)) is not None:
            checks.append(guidance)
        return [*checks, *self._generated_paths(), *self._code_roots()]

    def _guidance(self, clashes: Sequence[str]) -> PreconditionCheck | None:
        """The size of each text of the hints, the scopes that reach no feature file, and what
        the guidance asks that the profile refuses; nothing without hints or clashes."""
        if not (self.hints or self.scoped_hints or clashes):
            return None
        unmatched = unmatched_paths(self.scoped_hints, self._feature_files())
        return PreconditionCheck(
            GUIDANCE,
            warnings=(*clashes, *unmatched),
            detail=hints_detail(self.hints, self.scoped_hints),
        )

    def _feature_files(self) -> list[str]:
        """The feature files of the checkout, relative to its root."""
        features = self.project_root / FEATURES_ROOT
        if not features.is_dir():
            return []
        return [p.relative_to(self.project_root).as_posix() for p in features.rglob("*.feature")]

    def _code_roots(self) -> list[PreconditionCheck]:
        """The roots a workspace resolved, and what would make them lie (ADR-0027, point 8).

        A project without a workspace has one root, `src`, and nothing to tell.
        """
        if self.sources is None or self.sources.sources.workspace is None:
            return []
        detail, warnings, problems = sources_check(self.sources)
        return [
            PreconditionCheck(
                SOURCES_CHECK,
                tuple(PreconditionProblem("config", message) for message in problems),
                warnings=warnings,
                detail=detail,
            )
        ]

    def _generated_paths(self) -> list[PreconditionCheck]:
        """What the controls make of the paths a generator writes (S45), when there are any."""
        if not self.generated.paths:
            return []
        return [PreconditionCheck(GENERATED_PATHS, detail=self.generated.doctor_detail)]

    def _driver_prompt(
        self, instructions: int = 0, *, has_commits: bool = True
    ) -> tuple[PreconditionCheck | None, PromptMeasure | None]:
        """How big the driver's prompt gets, against the model's context: a warning, never a
        stop; and the measure, which a new run keeps (0.38.2).

        It counts the project's instructions in HEAD, which the backend puts in the context too,
        and says what it can't count (0.37.0). Scenarios that don't load are told by
        «Escenarios»; without them there is nothing to measure. Without a commit there is no HEAD
        to read the harness's paths from, and «Repositorio con commits» already stops the run.
        """
        if self.driver_prompt is None or self.prompt_budget is None:
            return None, None
        if not has_commits:
            return PreconditionCheck(PROMPT_CHECK, skipped=NO_COMMITS_SKIP), None
        try:
            size = len(self.driver_prompt().encode("utf-8")) + instructions
        except SpecError:
            skipped = "no comprobado: los escenarios no cargan"
            return PreconditionCheck(PROMPT_CHECK, skipped=skipped), None
        measure = prompt_measure(size, self.prompt_budget)
        warning = prompt_warning(size, self.prompt_budget)
        if warning is not None:
            warned = (with_instructions(warning, instructions),)
            return PreconditionCheck(PROMPT_CHECK, warnings=warned), measure
        detail = with_instructions(prompt_detail(size, self.prompt_budget), instructions)
        return PreconditionCheck(PROMPT_CHECK, detail=detail), measure

    def _code_left(self) -> PreconditionCheck:
        """Whether `code_exclude` leaves any code of HEAD for `L0-alcance` to guard."""
        files = [entry.path for entry in self.vcs.tree_entries("HEAD")]
        if not any(path_within(path, self.code_paths.paths) for path in files):
            return PreconditionCheck(CODE_PATHS, skipped=NO_CODE_YET)
        problem = excluded_everything(files, self.code_paths)
        if problem is None:
            return PreconditionCheck(CODE_PATHS)
        return PreconditionCheck(CODE_PATHS, (PreconditionProblem("config", problem),))

    @staticmethod
    def _commits(has_commits: bool) -> PreconditionCheck:
        """Everything Lictor verifies is a commit, and its first one builds on HEAD."""
        if has_commits:
            return PreconditionCheck("Repositorio con commits")
        return PreconditionCheck(
            "Repositorio con commits", (PreconditionProblem("repository", NO_COMMITS),)
        )

    def _no_repository(self) -> PreconditionCheck:
        problem = PreconditionProblem(
            "repository",
            f"{self.project_root} no es un repositorio git: Lictor trabaja sobre su historial. "
            "Ejecuta doctor en un clon, o crea el repositorio con su primer commit.",
        )
        return PreconditionCheck("Repositorio git", (problem,))

    def _clean_tree(self, *, warn: bool) -> PreconditionCheck:
        changed = self.vcs.status()
        if not changed:
            return PreconditionCheck("Árbol git limpio")
        if warn:
            return PreconditionCheck("Árbol git limpio", warnings=(uncommitted_left_out(changed),))
        message = (
            f"El árbol de trabajo tiene cambios sin confirmar: {', '.join(changed)}. "
            "Confírmalos o descártalos antes de ejecutar."
        )
        return PreconditionCheck("Árbol git limpio", (PreconditionProblem("repository", message),))

    def _features(self) -> list[PreconditionCheck]:
        """What `load_spec` would refuse, all of it, and what it would skip: the same rule."""
        if self.spec_source is None:
            raise InternalLictorError("Comprobar los escenarios necesita un SpecSource")
        problems = self.spec_source.problems(self.project_root / "features")
        blocking = tuple(PreconditionProblem("config", str(p)) for p in problems if p.blocking)
        warnings = tuple(str(p) for p in problems if not p.blocking)
        if blocking or not self.vcs.has_commits():
            return [PreconditionCheck("Escenarios", blocking, warnings=warnings)]
        retired, order = self._against_history(self.spec_source)
        checks = [PreconditionCheck("Escenarios", (), warnings=(*warnings, *retired))]
        return [*checks, PreconditionCheck(SCENARIO_ORDER, detail=order)] if order else checks

    def _against_history(self, source: SpecSource) -> tuple[tuple[str, ...], str | None]:
        """What git says of the scenarios: the green ones retired from `features/`, and in which
        order a run takes the files with pending ones (S47)."""
        scenarios = source.load(self.project_root / "features")
        history = SpecHistory(self.vcs, source)
        retired = history.retired({s.id.value for s in scenarios})
        classes = history.classify({s.id.value: s.spec_hash for s in scenarios})
        pending = [s.file for s in scenarios if classes.get(s.id.value) != "green"]
        told = (retired_text(retired),) if retired else ()
        return told, pending_order(list(dict.fromkeys(pending)))

    def _check_stage(self) -> PreconditionCheck:
        """Tell, with ✓, when each control that doesn't run in every attempt runs.

        A `check` control is the profile's or written `"stage": "check"` in `lictor.json`: either
        way someone decided it, so it is no warning (0.38.2). What the person can act on is told
        at the end of each run that leaves them to `lictor check`.
        """
        run_ids = [control.id for control in self.run_controls]
        detail = moment_detail(
            self.check_stage_ids, set(self.profile_check_ids), run_ids, set(self.run_refused_ids)
        )
        return PreconditionCheck("Momento de los controles", detail=detail)

    def _commands(
        self, req: PreconditionsRequest, found: Callable[[str], bool]
    ) -> PreconditionCheck:
        """Whether the program of each command a run verifies with can be found.

        `doctor` also looks for the `check` controls' (ADR-0007), but a missing one is a warning:
        a run starts without it, and only `lictor check` would fail. An empty command is still the
        project's mistake, whichever stage it belongs to.
        """
        problems = missing_executables(self.commands, found)
        if not req.check_stage:
            return PreconditionCheck("Comandos de verificación", tuple(problems))
        later = missing_executables(
            {control_label(cid): run for cid, run in self.check_stage_commands.items()}, found
        )
        problems += [p for p in later if p.kind == "config"]
        return PreconditionCheck(
            "Comandos de verificación",
            tuple(problems),
            warnings=tuple(f"{p.message} {CHECK_STAGE_ONLY}" for p in later if p.kind != "config"),
        )

    def _services(
        self, environment: VerificationEnvironment, *, has_commits: bool
    ) -> PreconditionCheck:
        """Whether each service's orders can start, and what would collide, leak or cost; that
        they start on HEAD is checked with the controls there (D6)."""
        problems = missing_executables(
            service_programs(self.services),
            lambda program: self._found(environment, program, has_commits),
        )
        problems += [
            PreconditionProblem("environment", missing_env(name, names))
            for name, names in self._unreachable(environment).items()
        ]
        warnings = service_warnings(
            self.services,
            self.service_consumers,
            interface_impostor=self.interface_impostor,
            parallel=self.red_batches.parallel if self.red_batches is not None else 1,
        )
        return PreconditionCheck(SERVICES, tuple(problems), warnings=tuple(warnings))

    def _unreachable(self, environment: VerificationEnvironment) -> dict[str, tuple[str, ...]]:
        """The services Lictor doesn't start that some command needs and nobody said how to
        reach: the variables each one names that aren't exported (0.39.0)."""
        needed = needed_ids(self.service_consumers, external(self.services))
        missing = environment.missing_service_env() if needed else {}
        return {name: names for name, names in missing.items() if name in needed}

    def _probe_services(
        self, environment: VerificationEnvironment, survey_dir: Path, uses: Sequence[ServiceUse]
    ) -> tuple[PreconditionCheck | None, tuple[ServiceUse, ...]]:
        """Start and stop once on HEAD each service some command needs that the controls there
        neither started nor saw fail (D6): one that doesn't start makes the first red impossible.
        With the check, what the services did in it (0.38.3). One Lictor doesn't start is only
        asked, each apart so all that don't answer are told (0.39.0), and again if it failed to
        answer a control there; while one doesn't, nothing starts.
        """
        left = self._unprobed(environment, uses)
        if not left:
            return None, ()
        evidence = survey_dir / PROBE_ID
        shutil.rmtree(evidence, ignore_errors=True)
        evidence.mkdir(parents=True)
        snapshot = IntegritySnapshot(self.project_root / ".lictor", self.project_root, self.vcs)
        plan = self._probe_plan(left)
        with (
            verification_tree(self.vcs, "HEAD", self.project_root) as tree,
            environment.services(tree, plan, evidence) as session,
        ):
            silent = _probe(session, plan)
        snapshot.verify_and_restore()
        problems = [
            PreconditionProblem("config", head_service_failed(use.broken))
            for use in session.uses
            if use.broken is not None
        ]
        problems += [
            PreconditionProblem("environment", _capital(raise_it(down.reason))) for down in silent
        ]
        if snapshot.changes:
            problems.append(PreconditionProblem("config", head_tampered(snapshot.changes)))
        return PreconditionCheck(SERVICES, tuple(problems)), session.uses

    def _probe_plan(self, left: Sequence[str]) -> list[Consumer]:
        """Each service Lictor doesn't start apart, then all it does: `_probe` goes through it."""
        asked = [service.id for service in external(self.services) if service.id in left]
        starting = tuple(name for name in left if name not in asked)
        return [
            *(Consumer(f"{PROBE_ID}-{name}", (name,)) for name in asked),
            Consumer(PROBE_ID, starting),
        ]

    def _unprobed(
        self, environment: VerificationEnvironment, uses: Sequence[ServiceUse]
    ) -> tuple[str, ...]:
        """What is left to probe: neither what HEAD's controls told of, nor what can't answer
        because nobody said how to reach it, which its own problem tells."""
        told = [use.id for use in uses if _probed_already(use)]
        wanted = needed_ids(self.service_consumers, self.services)
        return unprobed([*told, *self._unreachable(environment)], wanted)

    def _identity(self) -> PreconditionCheck:
        try:
            self.vcs.committer_identity()
        except EnvironmentUnavailableError as err:
            return PreconditionCheck(
                "Identidad git", (PreconditionProblem("environment", str(err)),)
            )
        return PreconditionCheck("Identidad git")

    def _executor(self) -> tuple[PreconditionCheck, str | None]:
        if self.executor is None:
            return PreconditionCheck("Ejecutor", skipped=UNCONFIGURED), None
        health = self.executor.health()
        if health.ok:
            return PreconditionCheck("Ejecutor"), health.cli_version
        message = f"el ejecutor no está disponible: {health.message or health.auth_status}"
        return PreconditionCheck("Ejecutor", (PreconditionProblem("environment", message),)), None

    def _parallel(self) -> PreconditionCheck | None:
        """What `acceptance.parallel` gives on this machine, when it is above 1 (0.38.2)."""
        batches = self.red_batches
        if batches is None or batches.parallel <= 1:
            return None
        needs = {
            need
            for consumer in self.service_consumers
            if consumer.id == ACCEPTANCE_ID
            for need in consumer.needs
        } - {service.id for service in external(self.services)}
        lengths = own_tmp_lengths(self.project_root)
        detail = parallel_detail(batches.parallel, batches.cpus, len(needs), lengths)
        if (root := own_tmp_root(self.project_root)) is not None:
            detail += f", bajo {root}"
        warning = tmpdir_warning(lengths[0])
        return PreconditionCheck(
            PARALLEL_CHECK, detail=detail, warnings=() if warning is None else (warning,)
        )

    def _scratch(self) -> PreconditionCheck:
        try:
            prepare_scratch(self.project_root)
        except EnvironmentUnavailableError as err:
            return PreconditionCheck(
                "Directorio temporal", (PreconditionProblem("environment", str(err)),)
            )
        return PreconditionCheck("Directorio temporal")

    def _found(self, environment: VerificationEnvironment, program: str, has_commits: bool) -> bool:
        """Resolve a program as the clone will: on the commands' PATH, or committed in HEAD.

        Without a HEAD a relative program can't be judged, and isn't: the missing commit already
        stops the command, and calling it missing would send the person to fix the machine.
        """
        if "/" not in program:
            return shutil.which(program, path=environment.search_path()) is not None
        if os.path.isabs(program):
            return os.path.isfile(program) and os.access(program, os.X_OK)
        return not has_commits or self.vcs.is_executable("HEAD", posixpath.normpath(program))

    def _environment(
        self,
        environment: VerificationEnvironment,
        req: PreconditionsRequest,
        earlier: list[PreconditionCheck],
        *,
        scratch_ok: bool,
        has_commits: bool,
    ) -> _Contract:
        """Build the environment and, with it still there, check the start contract on it."""
        name = "Entorno de verificación"
        skipped = self._why_not_built(req, earlier, scratch_ok=scratch_ok, has_commits=has_commits)
        if skipped is not None:
            checks, proof = self._level(req, None)
            return (
                [PreconditionCheck(name, skipped=skipped), *self._unchecked(req, skipped), *checks],
                None,
                None,
                proof,
                (),
                {},
            )
        try:
            if req.environment == "run":
                environment.ensure(req.run_id)
                return self._built(environment, req)
            if req.log_dir is None:
                raise InternalLictorError("Un entorno desechable necesita dónde dejar su log")
            source = self.aside or environment
            if req.environment == "kept" and req.kept_dir is not None:
                kept = source.kept(req.kept_dir, "HEAD", req.log_dir)
                kept.ensure(_env_id(req))
                return self._built(kept, req)
            with source.throwaway("HEAD", req.log_dir) as env:
                env.ensure(req.run_id)
                return self._built(env, req)
        except EnvironmentUnavailableError as err:
            failed = PreconditionCheck(name, (PreconditionProblem("environment", str(err)),))
            unchecked = self._unchecked(req, "no comprobado: el entorno no se pudo construir")
            checks, proof = self._level(req, None)
            return [failed, *unchecked, *checks], None, None, proof, (), {}

    @staticmethod
    def _why_not_built(
        req: PreconditionsRequest,
        earlier: list[PreconditionCheck],
        *,
        scratch_ok: bool,
        has_commits: bool,
    ) -> str | None:
        """Why the environment isn't built, or None when it is to be."""
        if req.environment == "none":
            return req.skip_reason
        if not has_commits:
            return "no se construye: no hay ningún commit"
        if not scratch_ok:
            return "no se puede construir sin directorio temporal"
        # A run that is going to stop anyway doesn't download anything.
        if req.environment == "run" and any(check.problems for check in earlier):
            return "no se construye: antes hay que resolver lo anterior"
        return None

    def _unchecked(self, req: PreconditionsRequest, reason: str) -> list[PreconditionCheck]:
        if req.survey_dir is None:
            return []
        return [
            PreconditionCheck(DEPENDENCIES, skipped=reason),
            PreconditionCheck(BLIND_SPOTS, skipped=reason),
            PreconditionCheck(HEAD_CONTROLS, skipped=reason),
            *(PreconditionCheck(name, skipped=reason) for name in self._founded),
            *([PreconditionCheck(API_BASE, skipped=reason)] if self._compares_api() else []),
        ]

    @property
    def _founded(self) -> tuple[str, ...]:
        return self.foundations.names if self.foundations is not None else ()

    def _found_on_head(
        self,
        environment: VerificationEnvironment,
        req: PreconditionsRequest,
        head: _HeadChecked,
        earlier: Sequence[PreconditionCheck],
    ) -> tuple[list[PreconditionCheck], Mapping[str, object]]:
        """The entry points and the test base, once the controls and the services were seen on
        HEAD (ADR-0030). A run that is going to stop anyway runs none of it, and neither does
        `doctor` when what failed is the machine's: a service that doesn't answer says nothing."""
        if self.foundations is None or self.readers is None or req.survey_dir is None:
            return [], {}
        stopping = [
            problem
            for check in earlier
            for problem in check.problems
            if req.environment == "run" or problem.kind == "environment"
        ]
        found = self.foundations.execute(
            HeadGround(
                HeadPlace(environment, self.vcs, self.readers, self.project_root),
                _env_id(req),
                req.survey_dir,
                head.result,
                head.waits,
                stop="no comprobado: antes hay que resolver lo anterior" if stopping else None,
                fresh=req.fresh,
            )
        )
        checks = [
            PreconditionCheck(c.name, c.problems, c.skipped, c.warnings, c.detail)
            for c in found.checks
        ]
        return checks, found.record

    def _compares_api(self) -> bool:
        """Whether there is an API control and an `api.base` to compare HEAD with."""
        return self.api is not None and self.api.ref is not None

    def _built(self, environment: VerificationEnvironment, req: PreconditionsRequest) -> _Contract:
        """The start contract on the environment just built, its controls on HEAD, and HEAD's API
        against its base; with what the services of those controls and of their probe did."""
        checks, spots = self._start_contract(environment, req)
        if req.survey_dir is None:
            return checks, spots, None, None, (), {}
        head = self._head_controls(environment, req, req.survey_dir)
        checks.extend(head.checks)
        probed, probe_uses = self._probe_services(environment, req.survey_dir, head.uses)
        if probed is not None:
            checks.append(probed)
        founded, record = self._found_on_head(environment, req, head, checks)
        checks.extend(founded)
        api_start = None
        if self.api is not None and self.api.ref is not None:
            api_check, api_start = self._api_against_base(
                environment, req.survey_dir, self.api, self.api.ref
            )
            checks.append(api_check)
        level, proof = self._level(req, environment.installed_plugins)
        uses = merge_uses(head.uses, probe_uses)
        return [*checks, *level], spots, api_start, proof, uses, record

    def _level(
        self, req: PreconditionsRequest, installed: Sequence[str] | None
    ) -> tuple[list[PreconditionCheck], ProofLevel | None]:
        """What a green of this run can be trusted for, and what the agent can't check (D10).

        Facts, never an error (D3): the level is told in every report too. Without the
        environment the controls that need a plugin can't be judged, and that is said.
        """
        if req.survey_dir is None or self.proof is None:
            return [], None
        proof = proof_level(self.proof, installed)
        warned = warning_lines(proof)
        name = level_name(proof.level)
        level = (
            PreconditionCheck(PROOF_LEVEL, warnings=(name, *warned))
            if warned
            else PreconditionCheck(PROOF_LEVEL, detail=name)
        )
        checks = [level]
        found = installed or ()
        # What every attempt grants the agent by itself counts as runnable (S17 of 0.25.0).
        tools = granted_tools(self.head_controls, self.acceptance_run, self.agent_tools, found)
        unrunnable = unrunnable_by_agent(
            self.head_controls, self.acceptance_run, tools, found, self.acceptance_select
        ) + whole_without_check(
            self.acceptance_run, self.acceptance_select, tools, self.agent_whole
        )
        if unrunnable:
            checks.append(PreconditionCheck(AGENT_COMMANDS, warnings=unrunnable))
        return checks, proof

    def _api_against_base(
        self,
        environment: VerificationEnvironment,
        survey_dir: Path,
        api: ApiBaseline,
        ref: str,
    ) -> tuple[PreconditionCheck, ApiComparison | None]:
        """HEAD's public API against where it left `api.base` (H4 of 0.20.0).

        A break of HEAD that the person hasn't accepted fails every attempt when the control
        blocks, whatever the agent does; when it measures, the run only warns of new ones.
        """
        head = self.vcs.get_head_sha()
        found = resolve_base(self.vcs, head, ref)
        if isinstance(found, UnresolvedBase):
            unresolved = PreconditionProblem("config", found.message)
            return PreconditionCheck(API_BASE, (unresolved,)), None
        evidence = survey_dir / "api"

        def run_in(
            command: Sequence[str], tree: Path, timeout_s: int
        ) -> tuple[CommandOutput, tuple[str, ...]]:
            snapshot = IntegritySnapshot(self.project_root / ".lictor", self.project_root, self.vcs)
            output = environment.run(command, tree, timeout_s)
            snapshot.verify_and_restore()
            return output, tuple(snapshot.changes)

        base = api.base(found, self.vcs, self.project_root, run_in, evidence / "base")
        measured = api.base(head, self.vcs, self.project_root, run_in, evidence / "head").found
        report = measured if isinstance(measured, ApiReport) else InvalidReport(measured)
        compared = compare_api(report, base)
        blocks = any(c.report == "api" and c.mode == "block" for c in self.head_controls)
        if not isinstance(compared, ApiComparison):
            return _api_check(f"no se pudo medir la API de HEAD: {measured}", blocks=blocks), None
        if compared.problem is not None:
            return _api_check(compared.problem, blocks=blocks), compared
        if compared.broken:
            message = head_api_broken(compared, ref, blocks=blocks)
            return _api_check(message, blocks=blocks), compared
        return PreconditionCheck(API_BASE), compared

    def _blocking_on_head(
        self, environment: VerificationEnvironment
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """The blocking controls to run on HEAD, and those left out because they can't start.

        With `api.base`, HEAD's API against its base is its own check, measured once there.
        """
        cannot_start = {
            control.id
            for control in command_controls(self._on_head)
            if missing_executables(
                {control.id: control.run},
                lambda program: self._found(environment, program, has_commits=True),
            )
        }
        blocking, left_out = blocking_on_head(self._on_head, cannot_start)
        if self._compares_api():
            blocking = tuple(cid for cid in blocking if not _is_api(cid, self.head_controls))
        return blocking, left_out

    @property
    def _on_head(self) -> tuple[Control, ...]:
        """What runs on HEAD before a run: the controls of every attempt and of its end."""
        return (*self.head_controls, *self.run_controls)

    def _head_controls(
        self, environment: VerificationEnvironment, req: PreconditionsRequest, survey_dir: Path
    ) -> _HeadChecked:
        """Run on a clean clone of HEAD the controls that block, as the first attempt would, and
        tell what the services they needed did (0.38.1).

        What fails there is the project's before any agent touches it: a path its tests need, a
        warning made an error, its own metadata missing, an unformatted base. Project code runs,
        so the state is guarded as in an attempt, and the environment is checked afterwards. The
        `run` controls that block run there too (0.38.0): a new run starts from a HEAD they pass.
        """
        blocking, left_out = self._blocking_on_head(environment)
        notes = (head_not_started(left_out),) if left_out else ()
        if not blocking or self.readers is None:
            skipped = NONE_STARTS if notes else "ningún control bloquea"
            return _HeadChecked([PreconditionCheck(HEAD_CONTROLS, skipped=skipped)])
        evidence = survey_dir / "controles"
        shutil.rmtree(evidence, ignore_errors=True)
        evidence.mkdir(parents=True)
        stopped: list[PreconditionCheck] = []
        due: list[WaitRules | None] = []

        def request(clone: ExportedClone) -> CheckProjectRequest | None:
            tree = clone.tree
            waits = self._head_waits(tree)
            if isinstance(waits, PreconditionCheck):
                stopped.append(waits)
                return None
            due.append(waits)
            return CheckProjectRequest(
                project_root=self.project_root,
                controls=self._on_head,
                control_ids=blocking,
                clone=clone,
                evidence_dir=evidence,
                keep_going=True,
                installed_plugins=environment.installed_plugins,
                unstarted=project_unstarted(
                    specified=specified(tree),
                    any_green=bool(self.vcs.trailer_commits("Scenario")),
                    shallow=self.vcs.is_shallow(),
                ),
                waits=waits,
            )

        place = HeadPlace(environment, self.vcs, self.readers, self.project_root)
        ran = run_on_head(place, _env_id(req), request)
        if ran is None:
            return _HeadChecked(stopped)
        result = ran.result
        problems = _head_problems(result, relative_to_project(evidence, self.project_root))
        problems += self._run_stage_waits(result)
        if result.not_measured:
            notes = (*notes, not_measured_yet(result.not_measured))
        if ran.tampered:
            problems.append(PreconditionProblem("config", head_tampered(ran.tampered)))
        if ran.environment:
            problems.append(PreconditionProblem("environment", ran.environment))
        waiting = all_waits(result.controls)
        head = PreconditionCheck(HEAD_CONTROLS, tuple(problems), warnings=notes, waiting=waiting)
        return _HeadChecked([head, *_suite_checks(result)], result, due[0])

    def _run_stage_waits(self, result: CheckProjectResult) -> list[PreconditionProblem]:
        """A `run` control can't hold a person's test that waits for a scenario: that test is
        part of the scenario's green, which only an attempt gives (0.38.0)."""
        run_ids = {control.id for control in self.run_controls}
        return [
            PreconditionProblem(
                "config", run_stage_waits_problem(cid, [test.scenario for test in tests])
            )
            for cid, tests in waits_found(result.controls).items()
            if cid in run_ids and tests
        ]

    def _head_waits(self, tree: Path) -> WaitRules | PreconditionCheck | None:
        """What is due on HEAD (ADR-0026): its greens in git, as `load_spec` classifies them;
        None without a `SpecSource`. Scenarios that don't load leave the controls unchecked:
        `load_spec` stops the run with why. More IDs than one variable holds stop it here."""
        if self.spec_source is None:
            return None
        try:
            scenarios = tree_scenarios(self.spec_source, tree)
        except SpecError:
            return PreconditionCheck(HEAD_CONTROLS, skipped=SCENARIOS_UNLOADED)
        too_large = due_size_problem(scenario.id.value for scenario in scenarios)
        if too_large is not None:
            return PreconditionCheck(HEAD_CONTROLS, (PreconditionProblem("config", too_large),))
        # The same greens `load_spec` reads, the run's attempts after it too, whatever the depth.
        return history_waits(SpecHistory(self.vcs, self.spec_source), scenarios)

    def _start_contract(
        self, environment: VerificationEnvironment, req: PreconditionsRequest
    ) -> tuple[list[PreconditionCheck], BlindSpots | None]:
        """The environment's check, and what the project needs and its controls don't see."""
        detail = None if self.env_prepared else UNPREPARED
        if environment.reused is True:
            detail = KEPT if detail is None else f"{detail}; {KEPT}"
        checks = [PreconditionCheck("Entorno de verificación", detail=detail)]
        if req.survey_dir is None:
            return checks, None
        plugins = missing_plugins(self.needs_plugins, environment.installed_plugins)
        if self.survey is None or self.start_rules is None:
            dependencies = (
                PreconditionCheck(DEPENDENCIES, tuple(plugins))
                if self.needs_plugins
                else PreconditionCheck(DEPENDENCIES, skipped=NO_NEEDS)
            )
            # Kept, so the report says why nothing was looked at, as `doctor` does (ADR-0020).
            unread = BlindSpots(skipped=NO_SURVEY)
            return [
                *checks,
                dependencies,
                PreconditionCheck(BLIND_SPOTS, skipped=NO_SURVEY),
            ], unread
        surveyed = self.survey.execute(environment, self.vcs, self.project_root, req.survey_dir)
        if isinstance(surveyed, str):
            reason = f"no se pudo leer lo que ve cada control: {surveyed}"
            dependencies = PreconditionCheck(DEPENDENCIES, tuple(plugins), warnings=(reason,))
            return [*checks, dependencies, PreconditionCheck(BLIND_SPOTS, warnings=(reason,))], None
        programs, later = program_problems(surveyed, self.start_rules.check_only)
        programs += configuration_problems(surveyed)
        detail, metadata = metadata_facts(surveyed.metadata)
        noted = noted_plugins(self.plugins_noted, environment.installed_plugins)
        dependencies = PreconditionCheck(
            DEPENDENCIES,
            (*plugins, *programs),
            warnings=(*later, *metadata, *noted),
            detail=detail,
        )
        spots = blind_spots(surveyed, self.start_rules)
        names = self._module_names(surveyed, req)
        contradicted = tuple(contradiction_problems(surveyed))
        if spots.skipped is not None:
            unseen = _unseen_check(spots.skipped, contradicted)
            return [*checks, dependencies, unseen, *names], spots
        return [*checks, dependencies, *_seen_checks(spots, contradicted), *names], spots

    def _module_names(
        self, surveyed: SurveyReport, req: PreconditionsRequest
    ) -> list[PreconditionCheck]:
        """For `doctor` only, a warning: test folders whose files the project's own run of its
        tests would import with one name (F11 of the 0.34.0's review). A run doesn't tell it:
        `verification.plugins` fails the clash a run makes."""
        if not req.config_advice or self.module_names_advice is None:
            return []
        warning = module_names_warning(surveyed, self.module_names_advice)
        return [] if warning is None else [PreconditionCheck(MODULE_NAMES, warnings=(warning,))]


def _head_problems(result: CheckProjectResult, shown: str) -> list[PreconditionProblem]:
    """What each blocking control says of HEAD: the project's to fix, or the machine's when a
    service Lictor doesn't start kept it from being judged (0.39.0)."""
    failed = [
        PreconditionProblem(
            "config", head_control_problem(failure.id, failure.condensed(), f"{shown}/")
        )
        for failure in result.blocked
        if failure.id not in result.external
    ]
    unjudged = [
        PreconditionProblem("environment", unjudged_on_head(control_id, down))
        for control_id, down in result.external.items()
    ]
    return failed + unjudged


def _probe(session: ServiceGate, plan: Sequence[Consumer]) -> list[ServiceDown]:
    """Go through the plan of the probe: the services Lictor doesn't start that don't answer.
    While one doesn't, the last of the plan, what Lictor starts, doesn't start either."""
    asked = [session.before(consumer.id) for consumer in plan[:-1]]
    silent = [down for down in asked if isinstance(down, ServiceDown)]
    if not silent and not isinstance(session.before(PROBE_ID), ServiceDown):
        session.after(PROBE_ID)
    return silent


def _probed_already(use: ServiceUse) -> bool:
    """Whether the controls on HEAD already say of a service what its probe would: it started or
    failed to; or, not started by Lictor, it answered every time."""
    if use.probes:
        return not use.unanswered
    return bool(use.starts or use.broken)


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


def _inherited(
    environment: VerificationEnvironment, unreachable: Mapping[str, Sequence[str]]
) -> list[PreconditionCheck]:
    """Whether what `lictor.json` asks to inherit is exported (0.38.3): a warning, never a
    problem, since a variable may be optional; no check when the person asked for nothing. What
    leaves a service Lictor doesn't start `unreachable` is already a problem, and isn't told
    twice."""
    spec = environment.spec
    if not (spec.asked_inherit or spec.asked_prepare_inherit):
        return []
    told = {name for names in unreachable.values() for name in names}
    missing = {
        key: left
        for key, names in environment.missing_inherit().items()
        if (left := tuple(name for name in names if name not in told))
    }
    warnings = missing_inherit_warnings(missing)
    return [PreconditionCheck(INHERITED, warnings=warnings)]


def _unseen_check(skipped: str, contradicted: Sequence[PreconditionProblem]) -> PreconditionCheck:
    """Blind spots not looked at: skipped or with problems, never both, since `doctor` prints a
    skip and never its problems; a contradicted `executes` is what it has to show (0.38.2)."""
    if contradicted:
        return PreconditionCheck(BLIND_SPOTS, tuple(contradicted))
    return PreconditionCheck(BLIND_SPOTS, skipped=skipped)


def _seen_checks(
    spots: BlindSpots, contradicted: Sequence[PreconditionProblem] = ()
) -> list[PreconditionCheck]:
    """What the controls don't see, and apart, what only the CI runs (S58).

    What `lictor.json` declares a command executes is the detail, with ✓ when nothing else is
    told (0.38.2); a declaration the survey contradicts is the project's to fix.
    """
    seen = [
        PreconditionCheck(
            BLIND_SPOTS,
            tuple(contradicted),
            warnings=spots.lines,
            detail=" ".join(spots.declared) or None,
        )
    ]
    if spots.in_ci is not None:
        seen.append(PreconditionCheck(CI_TESTS, detail=spots.in_ci.detail))
    return seen


def _one_services_check(checks: Sequence[PreconditionCheck]) -> tuple[PreconditionCheck, ...]:
    """The checks with «Servicios» once, where it first is: its start on HEAD (D6) joins it."""
    found = [check for check in checks if check.name == SERVICES]
    if not found:
        return tuple(checks)
    joined = replace(
        found[0],
        problems=tuple(chain.from_iterable(check.problems for check in found)),
        warnings=tuple(chain.from_iterable(check.warnings for check in found)),
    )
    first = checks.index(found[0])
    others = [check for check in checks if check.name != SERVICES]
    return (*others[:first], joined, *others[first:])


def _env_id(req: PreconditionsRequest) -> str:
    """What the environment is ensured for: `doctor`'s kept one by its key, every time in the same
    `doctor` (Fable's B2 of the 0.24.0's PR: two ids rebuilt it twice per `doctor`)."""
    return req.env_key if req.environment == "kept" and req.env_key else req.run_id


def _api_check(message: str, *, blocks: bool) -> PreconditionCheck:
    """What every attempt would pay is the project's to fix; what only measures is a warning."""
    if blocks:
        return PreconditionCheck(API_BASE, (PreconditionProblem("config", message),))
    return PreconditionCheck(API_BASE, warnings=(message,))


def _is_api(control_id: str, controls: Sequence[Control]) -> bool:
    return any(c.id == control_id and c.report == "api" for c in controls)


def _suite_checks(result: CheckProjectResult) -> list[PreconditionCheck]:
    """What HEAD's controls took against their budgets, and its layers of tests (0.38.0): facts,
    ✓ or ⚠, never a problem. Neither shows when nothing has a budget, or no test ran."""
    executed = [
        (entry.control, entry.outcome)
        for entry in result.controls
        if isinstance(entry.control, CommandControl) and isinstance(entry.outcome, Executed)
    ]
    return [*_budget_check(executed), *_pyramid_check(executed)]


type _Ran = list[tuple[CommandControl, Executed]]


def _budget_check(executed: _Ran) -> list[PreconditionCheck]:
    runs = [
        (control.id, outcome.ran.execution.duration_ms, control.budget_s)
        for control, outcome in executed
        if control.budget_s is not None
    ]
    if not runs:
        return []
    within, over = head_budget_lines(runs)
    if over:
        return [PreconditionCheck(SUITE_BUDGET, warnings=tuple(over))]
    return [PreconditionCheck(SUITE_BUDGET, detail=" · ".join(within))]


def _pyramid_check(executed: _Ran) -> list[PreconditionCheck]:
    reports = {
        control.id: report_cases(outcome.judgement.report)
        for control, outcome in executed
        if isinstance(outcome.judgement, Judged)
        and isinstance(outcome.judgement.report, JUnitReport)
    }
    pyramid = pyramid_of({cid: cases for cid, cases in reports.items() if cases}, {})
    return [] if pyramid is None else [PreconditionCheck(PYRAMID, detail=doctor_detail(pyramid))]
