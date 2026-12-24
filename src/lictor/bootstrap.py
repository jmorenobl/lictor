"""Composition root for Lictor runtime and dependency injection."""

import json
import os
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from lictor import __version__
from lictor.adapters.agents.claude_cli import ClaudeCLI, context_tokens
from lictor.adapters.agents.claude_project import project_harness
from lictor.adapters.agents.fake import FakeExecutor
from lictor.adapters.ci.yaml_ci import YamlCiReader
from lictor.adapters.config.loader import (
    CONFIG_AT_COMMIT,
    Defences,
    PackagedProfiles,
    ProfileConfigInitializer,
    config_fingerprint,
    declared_profile,
    domain_base,
    domain_entry_points,
    load_config,
    load_profile,
    project_root_of,
    resolve_defences,
    unattended_in,
)
from lictor.adapters.config.models import (
    CommandControlConfig,
    LictorConfig,
    RetentionConfig,
    domain_controls,
    domain_scoped_hints,
    domain_services,
)
from lictor.adapters.config.sources import source_facts
from lictor.adapters.readers.api import ApiReader
from lictor.adapters.readers.complexity import ComplexityReader
from lictor.adapters.readers.coverage import CoverageReader
from lictor.adapters.readers.duplication import DuplicationReader
from lictor.adapters.readers.junit import JUnitReader
from lictor.adapters.readers.lizard import LizardReader
from lictor.adapters.readers.mutation import MutationReader
from lictor.adapters.readers.structure import StructureReader
from lictor.adapters.readers.survey import SurveyReader
from lictor.adapters.runner.service_host import SubprocessServiceHost
from lictor.adapters.runner.subprocess_runner import SubprocessRunner
from lictor.adapters.spec.gherkin_source import GherkinSource
from lictor.adapters.store.clock import SystemClock
from lictor.adapters.store.jsonl_eventlog import JsonlEventLog
from lictor.adapters.vcs.git_cli import GitCli
from lictor.application.api_baseline import ApiBaseline, api_control
from lictor.application.base_proof import ProveBase
from lictor.application.batches import RedBatches
from lictor.application.control_reports import measuring_without
from lictor.application.entry_check import EntryCheck, HeadAcceptance, observes
from lictor.application.events import ObservedEventLog
from lictor.application.harness import HarnessClosure, LocalHarness
from lictor.application.head_run import HeadPlace
from lictor.application.interface_check import InterfaceCheck
from lictor.application.last_start import last_start_context
from lictor.application.observed_memory import OBSERVED_DIR, ObservedMemory
from lictor.application.ports import (
    AuditSink,
    Clock,
    CommandRunner,
    EventLog,
    Executor,
    ReportReaders,
    SpecSource,
    Vcs,
)
from lictor.application.run_files import CHECK_DIR, DOCTOR_DIR, aside_dir, lock_held
from lictor.application.run_index import RunEntry, read_run_index
from lictor.application.skill import (
    SKILLS,
    ProjectProfile,
    profile_part,
    render_skill,
    skill_spec,
)
from lictor.application.spec_history import SpecHistory
from lictor.application.start_foundations import StartFoundations, Watching
from lictor.application.start_survey import StartSurvey, SurveyedCommandSpec
from lictor.application.unexecuted import UnexecutedSurvey
from lictor.application.usecases.assert_scenarios import AssertionAcceptance, AssertScenarios
from lictor.application.usecases.build_report import BuildReport
from lictor.application.usecases.check_red import CheckRed
from lictor.application.usecases.check_working_tree import CheckWorkingTree
from lictor.application.usecases.commit_consolidation import CommitConsolidation
from lictor.application.usecases.commit_green import CommitGreen
from lictor.application.usecases.commit_refactor import CommitRefactor
from lictor.application.usecases.consolidate_run import ConsolidateRun
from lictor.application.usecases.implement_scenario import ImplementScenario
from lictor.application.usecases.init_project import InitProject
from lictor.application.usecases.observe_entries import ObserveEntries
from lictor.application.usecases.preconditions import CheckPreconditions
from lictor.application.usecases.prepare_driver import PrepareDriver
from lictor.application.usecases.quarantine import Quarantine
from lictor.application.usecases.refactor_scenario import RefactorScenario
from lictor.application.usecases.register_scenarios import RegisterScenarios
from lictor.application.usecases.verify_attempt import VerifyAttempt
from lictor.application.usecases.verify_run import VerifyRun
from lictor.application.verification_env import (
    ServiceHosting,
    VerificationEnvironment,
    VerificationEnvSpec,
)
from lictor.domain.assertion import allows_nothing
from lictor.domain.blind_spots import StartRules
from lictor.domain.budget import Budget
from lictor.domain.controls import (
    ACCEPTANCE_ID,
    Control,
    command_controls,
    controls_of_stage,
    run_stage_refused,
)
from lictor.domain.entry_points import ScenarioStep
from lictor.domain.errors import ConfigError, EnvironmentUnavailableError
from lictor.domain.generated import Generated
from lictor.domain.head_controls import driver_controls
from lictor.domain.hints import guidance_texts
from lictor.domain.model import Event
from lictor.domain.prompt_budget import PromptBudget
from lictor.domain.proof_level import ProofDefences
from lictor.domain.refactor_scope import CodePaths
from lictor.domain.rules import RedOracle, control_label, harness_exempt_message
from lictor.domain.run_standing import WorktreeFacts
from lictor.domain.services import consumers_of
from lictor.domain.sources import SOURCES_VARIABLE, SourcesFacts, sources_value
from lictor.domain.stages import ATTEMPT, CHECK, RUN, ResultBranch
from lictor.orchestration.graph import GraphContext, checkpoint_state, worst_driver_prompt


@dataclass(frozen=True)
class BootstrapResult:
    """Aggregated container holding configured adapters, use cases, and graph context."""

    config: LictorConfig
    config_hash: str
    # Every control, in the order the configuration declares them: the only conversion.
    controls: tuple[Control, ...]
    clock: Clock
    event_log: EventLog
    vcs: Vcs
    runner: CommandRunner
    readers: ReportReaders
    spec_source: SpecSource
    executor: Executor
    init_project: InitProject
    build_report: BuildReport
    prepare_driver: PrepareDriver
    check_red: CheckRed
    implement_scenario: ImplementScenario
    verify_attempt: VerifyAttempt
    commit_green: CommitGreen
    quarantine: Quarantine
    preconditions: CheckPreconditions
    check_working_tree: CheckWorkingTree
    register_scenarios: RegisterScenarios
    spec_history: SpecHistory
    verification: VerificationEnvSpec
    graph_context: GraphContext
    # How mature the profile is: `doctor` says it beside its name when it isn't stable.
    profile_status: str = "stable"
    # Whether the `lictor.json` of a commit allows an assertion without a terminal (0.38.2).
    unattended_at: Callable[[str], bool] = allows_nothing


def unattended_reader(vcs: Vcs) -> Callable[[str], bool]:
    """Whether the `lictor.json` of a commit allows an assertion without a terminal (0.38.2).

    Read from the commit, never from the tree; a commit without one, or a revision git can't
    read, allows nothing."""

    def allows(rev: str) -> bool:
        try:
            text = vcs.read_file(rev, CONFIG_AT_COMMIT)
        except subprocess.CalledProcessError:
            return False
        return unattended_in(text)

    return allows


def bootstrap_init(project_root: Path) -> InitProject:
    """Build InitProject use case with default profile initializer."""
    initializer = ProfileConfigInitializer()
    return InitProject(initializer=initializer)


def skill_content(
    cwd: Path, name: str | None = None, part: str | None = None, profile: str | None = None
) -> str:
    """One of Lictor's skills as the installed version tells it, with the project's profile, or
    one of its parts alone. Without a name, the first.

    The profile is the one asked for, the one `lictor.json` names, or the one `lictor init` would
    detect, from the project's root even when asked from a subdirectory; with none of them, the
    skill lists them for the person to choose.
    """
    spec = SKILLS[0] if name is None else skill_spec(name)
    catalog = PackagedProfiles()
    text = catalog.skill_text(spec.name, part)
    if profile is not None and (part is not None or spec.profile_suffix is None):
        msg = "--profile solo vale con una skill entera que tenga una parte por perfil"
        raise ConfigError(msg)
    if part is not None:
        return text
    root = project_root_of(cwd)
    declared: str | None = None
    unreadable: str | None = None
    try:
        declared = declared_profile(root)
    except ConfigError as err:
        unreadable = str(err)
    project = ProjectProfile(root=root, cwd=cwd.resolve(), declared=declared, unreadable=unreadable)
    chosen = profile_part(project, catalog, spec, requested=profile)
    return render_skill(__version__, spec, text, chosen)


def project_journal(project_root: Path) -> EventLog:
    """The project's journal, where every run writes its events."""
    return JsonlEventLog(project_root.resolve() / ".lictor" / "journal.jsonl")


def observed_journal(project_root: Path, observe: Callable[[Event], None]) -> EventLog:
    """The project's journal, telling `observe` each event once it is written."""
    return ObservedEventLog(project_journal(project_root), observe)


def checkout_repository(project_root: Path) -> GitCli:
    """The repository of a checkout, before any configuration is read: `run` starts here."""
    return GitCli(project_root.resolve())


def run_facts(main_root: Path, run: RunEntry, *, probe_lock: bool) -> WorktreeFacts:
    """What is known of a run of the checkout's index, read without the run's configuration (G8).

    The checkpoint read is the run `current_run` names, which is what a resume goes on with: a
    `lictor run` launched inside the worktree has an id of its own. `probe_lock` is False for
    `retire`, which holds the worktree's lock itself.
    """
    worktree = Path(run.worktree)
    if not worktree.is_dir():
        return WorktreeFacts(exists=False, retiring=run.retiring)
    current = worktree / ".lictor" / "current_run"
    try:
        run_id = current.read_text(encoding="utf-8").strip() or run.run_id
    except OSError:
        run_id = run.run_id
    checkpoint, problem = checkpoint_state(worktree / ".lictor" / "checkpoints.sqlite", run_id)
    return WorktreeFacts(
        exists=True,
        retiring=run.retiring,
        held=probe_lock and lock_held(worktree),
        link=checkout_repository(main_root).link_of(worktree),
        checkpoint=checkpoint,
        problem=problem,
    )


def retired_runs_kept(project_root: Path) -> int:
    """How many retired runs the checkout keeps: its `lictor.json`'s, or the default if it fails.

    `retire` reads it in the person's checkout, whose configuration may not load: losing a run's
    evidence because of a broken `lictor.json` would be worse than keeping the default number.
    """
    try:
        return load_config(project_root).retention.keep_retired
    except ConfigError:
        return RetentionConfig().keep_retired


def _source_facts(config: LictorConfig, root: Path) -> SourcesFacts | None:
    """What the disk says of the roots now, for `doctor` and a new run (ADR-0027, point 8)."""
    spec = load_profile(config.profile).sources
    if config.sources is None or spec is None:
        return None
    return source_facts(config.sources.domain(), spec, root)


def agent_env(config: LictorConfig) -> dict[str, str]:
    """Lictor's variables for every agent call of a run: the code roots (ADR-0027, point 3)."""
    if config.sources is None:
        return {}
    return {SOURCES_VARIABLE: sources_value(config.sources.domain().paths)}


def new_run_id() -> str:
    """Name a run before its worktree exists: the branch may be named after it."""
    return SystemClock().generate_run_id()


def unconfigured_preconditions(project_root: Path) -> tuple[CheckPreconditions, Clock]:
    """What `doctor` can still check when `lictor.json` doesn't load (F30).

    Without a configuration there is no executor to ask and no environment to build: the
    repository, git, the features, the skill and the temporary directory don't need either.
    """
    resolved_root = project_root.resolve()
    checks = CheckPreconditions(
        GitCli(resolved_root), None, None, resolved_root, spec_source=GherkinSource()
    )
    return checks, SystemClock()


def _start_survey(config: LictorConfig, defences: Defences) -> StartSurvey | None:
    """The profile's survey, asked about every command control of both stages and the
    acceptance (ADR-0015)."""
    if defences.survey_run is None:
        return None
    return StartSurvey(
        run=defences.survey_run,
        commands=[
            *(SurveyedCommandSpec(c.id, c.run) for c in command_controls(domain_controls(config))),
            SurveyedCommandSpec(ACCEPTANCE_ID, config.acceptance.run),
        ],
        detect=defences.detect,
        reader=SurveyReader(),
        ci=YamlCiReader(defences.ci_hooks),
        driver=tuple(config.paths.driver),
        declared={
            c.id: tuple(c.executes)
            for c in config.controls
            if isinstance(c, CommandControlConfig) and c.executes is not None
        },
    )


def proof_defences(defences: Defences, controls: Sequence[Control]) -> ProofDefences:
    """The resolved defences the level of proof is computed from (ADR-0020): one conversion.

    `controls` are the ones a run verifies, the `attempt` ones.
    """
    return ProofDefences(
        link=defences.map_link,
        red_kinds=bool(defences.red_kinds),
        stub_rule_c=defences.impostors is not None,
        declared_stubs=defences.declared_impostors,
        interface_impostor=defences.interface_impostor is not None,
        gherkin=defences.interface_impostor is not None
        and defences.interface_impostor.gherkin is not None,
        env_hashed=bool(defences.verification.prepare),
        suppressions=bool(defences.suppressions or defences.banned_patterns),
        blocking_controls=any(c.mode == "block" for c in controls),
        survey=defences.survey_run is not None,
        plugin_controls=tuple((c.id, c.when_plugin) for c in controls if c.when_plugin is not None),
    )


def _profile_check_ids(config: LictorConfig) -> tuple[str, ...]:
    """The controls the profile itself leaves to `lictor check`, as the whole suite."""
    profile = load_profile(config.profile)
    return tuple(control.id for control in profile.controls if control.stage == CHECK)


def _added_driver_controls(config: LictorConfig, controls: Sequence[Control]) -> tuple[str, ...]:
    """The blocking controls the project added that the driver's commit passes (S39): the
    profile's own are written to tolerate its stubs; a person's may not be."""
    profiles = {control.id for control in load_profile(config.profile).controls}
    return tuple(cid for cid in driver_controls(controls) if cid not in profiles)


def _start_rules(config: LictorConfig, defences: Defences) -> StartRules:
    """Who may write what, and which controls only `check` runs: `L0-rutas`'s rules."""
    return StartRules(
        writable=config.paths.writable,
        driver=config.paths.driver,
        protected=config.paths.protected,
        forbidden=defences.forbidden_paths,
        check_only=[c.id for c in controls_of_stage(domain_controls(config), CHECK)],
        accepted=config.blind_spots.accepted,
    )


def _unexecuted(
    vcs: GitCli, root: Path, config: LictorConfig, defences: Defences, readers: ReportReaders
) -> UnexecutedSurvey | None:
    """The survey of the start, and what tells a change no control executed with it (H2)."""
    survey = _start_survey(config, defences)
    if survey is None:
        return None
    rules = _start_rules(config, defences)
    return UnexecutedSurvey(vcs, root, survey, rules, readers.junit, _junit_ids(config))


def _junit_ids(config: LictorConfig) -> tuple[str, ...]:
    """The commands whose JUnit says which test files ran: the controls with one, and the
    acceptance."""
    junit = (c.id for c in command_controls(domain_controls(config)) if c.report == "junit")
    return (*junit, ACCEPTANCE_ID)


def _api_baseline(config: LictorConfig, readers: ReportReaders) -> ApiBaseline | None:
    """How the public API of a base is measured (ADR-0017): with the API control, if any."""
    api = api_control(domain_controls(config))
    if api is None:
        return None
    return ApiBaseline(
        api.run, api.timeout_s, readers.api, tuple(config.api.accepted), ref=config.api.base
    )


def _red_oracle(config: LictorConfig, defences: Defences) -> RedOracle:
    """What makes a red valid, and where each kind of path is: the profile's and the project's."""
    return RedOracle(
        red_kinds=defences.red_kinds,
        writable=config.paths.writable,
        driver=config.paths.driver,
        code=defences.code_paths,
        code_exclude=defences.code_exclude,
    )


def _assertion_acceptance(
    root: Path, config: LictorConfig, defences: Defences, controls: Sequence[Control]
) -> AssertionAcceptance:
    """The acceptance as the probe at the end runs it: the red check's own, with the controls of
    the attempt for what a person's test waits for (ADR-0026)."""
    return AssertionAcceptance(
        project_root=root,
        acceptance_run=config.acceptance.run,
        acceptance_timeout_s=config.acceptance.timeout_s,
        acceptance_failure_exit_codes=config.acceptance.failure_exit_codes,
        acceptance_needs=tuple(config.acceptance.needs),
        oracle=_red_oracle(config, defences),
        link=defences.map_link,
        interface_impostor=defences.interface_impostor,
        entry_points=domain_entry_points(config),
        targets_variable=defences.targets_variable,
        controls=tuple(controls),
    )


def _entry_check(
    interface: InterfaceCheck,
    acceptance: AssertionAcceptance,
    files: Mapping[str, str],
    steps: Mapping[str, tuple[ScenarioStep, ...]],
) -> EntryCheck:
    """What observes the entry points over HEAD, with each scenario's file and its steps."""
    face = acceptance.interface_impostor
    head = HeadAcceptance(acceptance.setup("", files), face) if face is not None else None
    return EntryCheck(interface, steps, acceptance.entry_points, head)


def _start_foundations(
    config: LictorConfig,
    acceptance: AssertionAcceptance,
    readers: ReportReaders,
    vcs: GitCli,
    clock: Clock,
) -> StartFoundations | None:
    """What checks the entry points and the test base before a run (ADR-0030); None with neither."""
    points, base = acceptance.entry_points, domain_base(config)
    if not points and base is None:
        return None
    face, profile = acceptance.interface_impostor, load_profile(config.profile)
    services = domain_services(config)

    def observer(
        environment: VerificationEnvironment,
        files: Mapping[str, str],
        steps: Mapping[str, tuple[ScenarioStep, ...]],
    ) -> EntryCheck:
        interface = InterfaceCheck(environment, vcs, readers.junit)
        return _entry_check(interface, acceptance, files, steps)

    return StartFoundations(
        points=tuple(points),
        services=services,
        acceptance_needs=acceptance.acceptance_needs,
        watching=Watching(
            driver=tuple(config.paths.driver),
            writable=tuple(config.paths.writable),
            acceptance_run=config.acceptance.run,
            lictor_version=__version__,
            profile=profile.name,
            profile_version=profile.version,
        ),
        spec_source=GherkinSource(),
        clock=clock,
        # The checkout's, so that a run remembers what `doctor` saw of the same commit.
        memory=ObservedMemory(aside_dir(vcs.main_checkout(), OBSERVED_DIR)),
        observer=observer if observes(face, points) else None,
        base_runs=(
            ProveBase(
                base,
                (*acceptance.controls, *controls_of_stage(domain_controls(config), RUN)),
                services,
                acceptance.acceptance_needs,
                face,
                tuple(config.paths.writable),
                points,
            )
            if base is not None
            else None
        ),
    )


def _observe_entries(
    interface: Callable[[], InterfaceCheck],
    spec_source: SpecSource,
    acceptance: AssertionAcceptance,
    audit: AuditSink,
) -> ObserveEntries | None:
    """What observes, at the run's end, the steps no red reached (ADR-0029); None with no entry
    point in process, or a profile that can't observe them."""
    face, points = acceptance.interface_impostor, acceptance.entry_points
    if face is None or not observes(face, points):
        return None

    def check() -> EntryCheck:
        features = acceptance.project_root / "features"
        files = {s.id.value: s.file for s in spec_source.load(features)}
        return _entry_check(interface(), acceptance, files, spec_source.steps(features))

    return ObserveEntries(check, audit, acceptance.project_root)


def _result_branch(vcs: GitCli, root: Path) -> ResultBranch | None:
    """The branch of a linked worktree, where a run leaves its result, and what its end says of it:
    the commits its checkout's HEAD doesn't reach, and whether the checkout's index of runs holds
    the worktree, so `lictor retire` can remove it (0.36.0). Nothing in a normal checkout."""
    if not vcs.is_linked_worktree():
        return None
    branch = vcs.current_branch()
    main = vcs.main_checkout()
    try:
        ahead = len(vcs.commits_since(checkout_repository(main).get_head_sha(), "HEAD"))
    except subprocess.CalledProcessError:
        ahead = 0
    try:
        runs = read_run_index(main)
    except EnvironmentUnavailableError:
        runs = []
    retirable = any(run.branch == branch and Path(run.worktree).resolve() == root for run in runs)
    return ResultBranch(branch, str(root), reached_end=False, ahead=ahead, retirable=retirable)


def _generated(config: LictorConfig) -> Generated:
    """The paths a generator writes and the generators the agent may run (ADR-0024)."""
    return Generated(tuple(config.paths.generated), tuple(config.generators))


def _configured_executor(
    config: LictorConfig, runner: SubprocessRunner, lictor_dir: Path
) -> Executor:
    """The backend `lictor.json` names: Claude's CLI, or the fake one `fake_executor.json` sets."""
    if config.backend.kind == "claude-cli":
        return ClaudeCLI(runner, auth=config.backend.auth, lictor_env=agent_env(config))
    if config.backend.kind == "fake":
        fake_config_path = lictor_dir / "fake_executor.json"
        if not fake_config_path.is_file():
            return FakeExecutor(mode="good")
        try:
            fake_data = json.loads(fake_config_path.read_text(encoding="utf-8"))
            return FakeExecutor(**fake_data)
        except (json.JSONDecodeError, OSError, TypeError) as exc:
            raise ConfigError(f"Error al leer fake_executor.json: {exc}") from exc
    raise ConfigError(f"Tipo de backend no soportado: '{config.backend.kind}'")


def process_cpus() -> int:
    """The CPUs this process may use, where the system says (`sched_getaffinity`), or the
    machine's elsewhere (macOS). A cgroup's quota isn't seen: `doctor` says the number used."""
    if hasattr(os, "sched_getaffinity"):
        return len(os.sched_getaffinity(0)) or 1
    return os.cpu_count() or 1


def with_harness_roots(defences: Defences, roots: Sequence[str]) -> Defences:
    """The profile's defences with the backend's harness roots among its `forbidden_paths`.

    The roots are the agent's backend's, not the toolchain's (0.37.0, P3): every request that
    reads `forbidden_paths` (the attempt's routes, the driver's discarded paths, the refactor's
    scope, the blind spots and the prompts) treats them as it treats the profile's. A profile
    whose `driver_exempt_paths` would let the driver plant one doesn't load.
    """
    problem = harness_exempt_message(defences.driver_exempt_paths, roots)
    if problem is not None:
        raise ConfigError(problem)
    joined = tuple(dict.fromkeys([*defences.forbidden_paths, *roots]))
    return replace(defences, forbidden_paths=joined)


def with_services(defences: Defences, config: LictorConfig) -> Defences:
    """The defences with the services the profile and the project declare, and the one host
    every verification environment starts them with (0.38.1). Without a command that needs one
    the host never starts anything."""
    hosting = ServiceHosting(domain_services(config), SubprocessServiceHost())
    return replace(defences, verification=replace(defences.verification, services=hosting))


def _verify_run(
    place: HeadPlace, attempt: Sequence[Control], at_end: Sequence[Control]
) -> VerifyRun | None:
    """What runs the controls of the run's end, with those of every attempt a `run` reader may
    read; None without any, and the run asks nothing of it (0.38.0)."""
    return VerifyRun(place, (*attempt, *at_end)) if at_end else None


def bootstrap_runtime(
    project_root: Path,
    *,
    executor: Executor | None = None,
    clock: Clock | None = None,
    event_log: EventLog | None = None,
    config: LictorConfig | None = None,
) -> BootstrapResult:
    """Assemble all adapters, use cases, and graph context from lictor.json."""
    resolved_root = project_root.resolve()
    active_config = config if config is not None else load_config(resolved_root)
    # What the run depends on is the profile's: the harness roots are the backend's constants.
    profile_defences = resolve_defences(active_config)

    active_clock = clock if clock is not None else SystemClock()
    lictor_dir = resolved_root / ".lictor"
    lictor_dir.mkdir(parents=True, exist_ok=True)
    active_event_log = event_log if event_log is not None else project_journal(resolved_root)

    vcs = GitCli(resolved_root, ignored=active_config.gitignore)
    runner = SubprocessRunner()
    readers = measuring_without(
        ReportReaders(
            junit=JUnitReader(),
            coverage=CoverageReader(),
            mutation=MutationReader(),
            complexity=ComplexityReader(),
            lizard=LizardReader(),
            duplication=DuplicationReader(),
            api=ApiReader(),
            structure=StructureReader(),
        ),
        active_config.paths.generated,
    )
    spec_source = GherkinSource()

    if executor is None:
        executor = _configured_executor(active_config, runner, lictor_dir)
    defences = with_services(
        with_harness_roots(profile_defences, executor.harness_roots()), active_config
    )
    # The person's local files of the harness, read at every call, and the harness's paths,
    # computed from HEAD when the preconditions are checked (0.37.0, P3).
    local_harness = LocalHarness(
        vcs,
        executor.harness_local(),
        executor.harness_roots(),
        (resolved_root, vcs.main_checkout()),
    )
    harness_closure = HarnessClosure(vcs, executor, local_harness)

    initializer = ProfileConfigInitializer()
    init_uc = InitProject(initializer=initializer)
    report_uc = BuildReport(
        event_log=active_event_log,
        search=vcs,
        writable=active_config.paths.writable,
        # What the suggestion of the run's end reads (0.38.0): the controls of every attempt.
        controls=controls_of_stage(domain_controls(active_config), ATTEMPT),
    )

    prepare_driver_uc = PrepareDriver(
        vcs=vcs,
        executor=executor,
        event_log=active_event_log,
        clock=active_clock,
        local=local_harness,
    )

    audit_sink = AuditSink(event_log=active_event_log, clock=active_clock)
    environment = VerificationEnvironment(
        vcs=vcs,
        runner=runner,
        audit=audit_sink,
        project_root=resolved_root,
        spec=defences.verification,
    )

    spec_history = SpecHistory(vcs, spec_source)
    # The only source of how many of the red's runs go at once (0.38.2, C1): one object for the
    # red check and the probe at the end, so an interference one sees keeps both in serial.
    red_batches = RedBatches(active_config.acceptance.parallel, process_cpus())
    check_red_uc = CheckRed(
        environment=environment,
        readers=readers,
        vcs=vcs,
        history=spec_history,
        audit=audit_sink,
        batches=red_batches,
    )

    implement_uc = ImplementScenario(
        vcs=vcs,
        executor=executor,
        spec_source=spec_source,
        event_log=active_event_log,
        clock=active_clock,
        local=local_harness,
    )

    verify_attempt_uc = VerifyAttempt(
        vcs=vcs,
        environment=environment,
        readers=readers,
        project_root=resolved_root,
        api=_api_baseline(active_config, readers),
    )

    commit_green_uc = CommitGreen(
        vcs=vcs,
        event_log=active_event_log,
        clock=active_clock,
    )

    quarantine_uc = Quarantine(
        event_log=active_event_log,
        clock=active_clock,
    )

    unexecuted = _unexecuted(vcs, resolved_root, active_config, defences, readers)
    check_audit = AuditSink(
        JsonlEventLog(aside_dir(resolved_root, CHECK_DIR) / "journal.jsonl"), active_clock
    )
    check_working_tree_uc = CheckWorkingTree(
        vcs=vcs,
        environment=VerificationEnvironment(
            vcs, runner, check_audit, resolved_root, defences.verification
        ),
        readers=readers,
        project_root=resolved_root,
        api=_api_baseline(active_config, readers),
        unexecuted=unexecuted,
        spec_source=spec_source,
    )

    # A run never runs the `check` controls (ADR-0007): it gets them apart, only to name them.
    # The `run` ones it runs once, at its end, over its HEAD (amendment of 0.38.0).
    controls = domain_controls(active_config)
    attempt_controls = controls_of_stage(controls, ATTEMPT)
    run_controls = controls_of_stage(controls, RUN)
    check_controls = controls_of_stage(controls, CHECK)
    # A reader runs nothing: only the controls with a command of their own need its program.
    commands = {
        control_label(c.id): c.run for c in command_controls((*attempt_controls, *run_controls))
    }
    commands["de la aceptación"] = active_config.acceptance.run
    doctor_audit = AuditSink(
        JsonlEventLog(aside_dir(resolved_root, DOCTOR_DIR) / "journal.jsonl"), active_clock
    )
    unattended_at = unattended_reader(vcs)
    acceptance = _assertion_acceptance(resolved_root, active_config, defences, attempt_controls)
    preconditions_uc = CheckPreconditions(
        vcs=vcs,
        executor=executor,
        environment=environment,
        project_root=resolved_root,
        commands=commands,
        check_stage_ids=[c.id for c in check_controls],
        check_stage_commands={c.id: c.run for c in command_controls(check_controls)},
        profile_check_ids=_profile_check_ids(active_config),
        run_refused_ids=run_stage_refused(check_controls),
        aside=VerificationEnvironment(
            vcs, runner, doctor_audit, resolved_root, defences.verification
        ),
        spec_source=spec_source,
        needs_plugins=defences.needs_plugins,
        plugins_noted=defences.plugins_noted,
        survey=unexecuted.survey if unexecuted is not None else None,
        start_rules=_start_rules(active_config, defences),
        module_names_advice=defences.module_names_advice,
        head_controls=attempt_controls,
        run_controls=run_controls,
        readers=readers,
        api=_api_baseline(active_config, readers),
        proof=proof_defences(defences, attempt_controls),
        env_prepared=bool(defences.verification.prepare),
        acceptance_run=active_config.acceptance.run,
        acceptance_select=active_config.acceptance.agent_select,
        agent_whole=active_config.acceptance.agent_whole,
        agent_tools=active_config.agent_tools,
        code_paths=CodePaths(tuple(defences.code_paths), tuple(defences.code_exclude)),
        # From the graph's own context, defined below: it measures the prompt a call would get.
        driver_prompt=lambda: worst_driver_prompt(graph_context),
        # The driver's prompt is measured against the driver's model, the one that reads it.
        prompt_budget=PromptBudget(
            context_tokens(active_config.backend.model.driver), active_config.backend.model.driver
        ),
        stub_checked_controls=_added_driver_controls(active_config, attempt_controls),
        driver_written=frozenset(active_config.driver_written),
        hints=active_config.hints,
        scoped_hints=domain_scoped_hints(active_config),
        guidance=guidance_texts(active_config.hints, domain_scoped_hints(active_config)),
        suppressions=defences.suppressions,
        banned_patterns=defences.banned_patterns,
        generated=_generated(active_config),
        unattended_at=unattended_at,
        unattended_in_tree=active_config.assertion.unattended,
        sources=_source_facts(active_config, resolved_root),
        turn_limits=active_config.backend.max_turns.limits(),
        # What HEAD holds of the person's harness, in Claude Code's own files (0.37.0).
        project_harness=(project_harness if active_config.backend.kind == "claude-cli" else None),
        harness_closure=harness_closure,
        paths_writable=active_config.paths.writable,
        paths_driver=active_config.paths.driver,
        driver_exempt_paths=defences.driver_exempt_paths,
        services=defences.verification.services.declared,
        service_consumers=consumers_of(controls, active_config.acceptance.needs),
        red_batches=red_batches,
        interface_impostor=defences.interface_impostor is not None,
        last_start=lambda: last_start_context(
            vcs.main_checkout(), lambda path, run_id: JsonlEventLog(path).events(run_id)
        ),
        foundations=_start_foundations(
            active_config,
            acceptance,
            readers,
            vcs,
            active_clock,
        ),
    )

    graph_context = GraphContext(
        project_root=resolved_root,
        paths_writable=active_config.paths.writable,
        paths_protected=active_config.paths.protected,
        paths_driver=active_config.paths.driver,
        suppressions=defences.suppressions,
        driver_hints=defences.driver_hints,
        hints=active_config.hints,
        scoped_hints=domain_scoped_hints(active_config),
        api_base_ref=active_config.api.base,
        unexecuted=unexecuted,
        budget=Budget(active_config.limits.budget.cost_usd, active_config.limits.budget.minutes),
        models=active_config.backend.models(),
        allowed_tools=active_config.agent_tools,
        generated=_generated(active_config),
        max_turns=active_config.backend.max_turns.limits(),
        timeout_s=active_config.backend.timeout_s,
        max_attempts=active_config.limits.max_attempts,
        max_driver_attempts=active_config.limits.max_driver_attempts,
        error_max_chars=active_config.limits.error_max_chars,
        acceptance_run=active_config.acceptance.run,
        acceptance_select=active_config.acceptance.agent_select,
        acceptance_needs=tuple(active_config.acceptance.needs),
        services=domain_services(active_config),
        agent_whole=active_config.acceptance.agent_whole,
        acceptance_timeout_s=active_config.acceptance.timeout_s,
        controls=attempt_controls,
        check_controls=check_controls,
        run_controls=run_controls,
        verify_run=_verify_run(
            HeadPlace(environment, vcs, readers, resolved_root), attempt_controls, run_controls
        ),
        environment=environment,
        prepare_driver=prepare_driver_uc,
        check_red=check_red_uc,
        implement_scenario=implement_uc,
        verify_attempt=verify_attempt_uc,
        commit_green=commit_green_uc,
        quarantine=quarantine_uc,
        preconditions=preconditions_uc,
        spec_source=spec_source,
        spec_history=spec_history,
        vcs=vcs,
        executor=executor,
        event_log=active_event_log,
        clock=active_clock,
        # The probe at the end of a run and `register` (0.33.0): the red check's acceptance, read
        # the same way, and its impostor of the interface.
        assert_scenarios=AssertScenarios(
            environment,
            vcs,
            readers,
            audit_sink,
            acceptance,
            batches=red_batches,
            spec_source=spec_source,
        ),
        entry_points=acceptance.entry_points,
        observe_entries=_observe_entries(
            lambda: InterfaceCheck(environment, vcs, readers.junit, batches=red_batches),
            spec_source,
            acceptance,
            audit_sink,
        ),
        profile_name=active_config.profile,
        result=_result_branch(vcs, resolved_root),
        build_report=report_uc,
        acceptance_failure_exit_codes=active_config.acceptance.failure_exit_codes,
        forbidden_paths=defences.forbidden_paths,
        driver_exempt_paths=defences.driver_exempt_paths,
        banned_patterns=defences.banned_patterns,
        oracle=_red_oracle(active_config, defences),
        map_link=defences.map_link,
        impostors=defences.impostors,
        declared_impostors=defences.declared_impostors,
        interface_impostor=defences.interface_impostor,
        targets_variable=defences.targets_variable,
        # The refactor after each implemented green (ADR-0010), unless the project turned it off.
        refactor_scenario=(
            RefactorScenario(
                vcs, executor, spec_source, active_event_log, active_clock, local_harness
            )
            if active_config.refactor.enabled
            else None
        ),
        commit_refactor=(
            CommitRefactor(vcs, active_event_log, active_clock)
            if active_config.refactor.enabled
            else None
        ),
        # The consolidation of the work's design at the end of the run (0.36.0), with the refactor.
        consolidate_run=(
            ConsolidateRun(
                vcs, executor, spec_source, active_event_log, active_clock, local_harness
            )
            if active_config.refactor.enabled
            else None
        ),
        commit_consolidation=(
            CommitConsolidation(vcs, active_event_log, active_clock)
            if active_config.refactor.enabled
            else None
        ),
        consolidation_attempts=active_config.refactor.consolidation.attempts,
        refactor_hints=defences.refactor_hints,
        code_paths=CodePaths(tuple(defences.code_paths), tuple(defences.code_exclude)),
        agent_files=tuple(defences.verification.files),
        harness=harness_closure,
        readers=readers,
        acceptance_budget_s=active_config.acceptance.budget_s,
        unattended_at=unattended_at,
    )

    return BootstrapResult(
        config=active_config,
        config_hash=config_fingerprint(active_config, profile_defences),
        controls=controls,
        clock=active_clock,
        event_log=active_event_log,
        vcs=vcs,
        runner=runner,
        readers=readers,
        spec_source=spec_source,
        executor=executor,
        init_project=init_uc,
        build_report=report_uc,
        prepare_driver=prepare_driver_uc,
        check_red=check_red_uc,
        implement_scenario=implement_uc,
        verify_attempt=verify_attempt_uc,
        commit_green=commit_green_uc,
        quarantine=quarantine_uc,
        preconditions=preconditions_uc,
        check_working_tree=check_working_tree_uc,
        register_scenarios=RegisterScenarios(
            vcs, spec_history, audit_sink, graph_context.assert_scenarios
        ),
        spec_history=spec_history,
        verification=defences.verification,
        graph_context=graph_context,
        profile_status=load_profile(active_config.profile).status,
        unattended_at=graph_context.unattended_at,
    )
