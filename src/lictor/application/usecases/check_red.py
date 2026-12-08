"""CheckRed use case for verifying acceptance test driver against red rule."""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal

from lictor.application.api_baseline import ApiBaseline, api_control
from lictor.application.events import new_event
from lictor.application.ports import AuditSink, ReportReader, ReportReaders, SpecSource, Vcs
from lictor.application.run_files import (
    DRIVER_OWNER,
    attempt_prefix,
    describe_crash,
    fill_report_paths,
    format_output,
    new_step_dir,
    relative_to_project,
    save_output,
    step_evidence,
    verification_tree,
    write_text,
)
from lictor.application.spec_history import SpecHistory
from lictor.application.usecases.check_project import CheckProject, CheckProjectRequest
from lictor.application.usecases.verify_attempt import (
    IntegritySnapshot,
    describe_tampering,
    isolated_run_in,
)
from lictor.application.verification_env import EnvironmentRunner, VerificationEnvironment
from lictor.domain.api import created_names
from lictor.domain.basic_stub_proof import (
    BASIC_LIMITS_NOTE,
    UNCHECKED_BY_INTERFACE,
    UNCHECKED_WITHOUT_STUB,
    UNMARKED,
    UNMARKED_WITH_CODE,
    BasicOutcome,
    VariantFact,
    ambiguous_variant_reason,
    basic_proof,
    basic_reason,
    basic_verdict,
    carries_mark,
    unjudged_reason,
    variant_fact,
)
from lictor.domain.controls import Control
from lictor.domain.declared_conflict import (
    DeclaredConflict,
    conflict_record,
    rejection_note,
    uncounted_note,
)
from lictor.domain.declared_stubs import (
    VARIANTS,
    DeclaredStub,
    declared_stubs,
    declared_variant,
    form_problem_text,
    single_variant,
)
from lictor.domain.driver_measures import (
    DeclaredMeasure,
    DriverMeasures,
    interface_measures,
    measures_record,
    red_check_phase,
    red_check_timing,
    red_measures,
    stub_measures,
    variant_word,
)
from lictor.domain.driver_rejections import DriverRejection, driver_exhausted_reason
from lictor.domain.errors import AmbiguousMappingError, DriverError, DriverExhaustedError
from lictor.domain.gherkin_proof import GherkinFacts, gherkin_facts, static_facts, to_change
from lictor.domain.given_effect import GivenFacts, given_facts, given_targets
from lictor.domain.head_controls import (
    driver_control_problem,
    driver_controls,
)
from lictor.domain.interface_proof import (
    ALTERED_STEPS,
    InterfaceImpostor,
    InterfaceProof,
    interface_proofs,
    person_notes,
    unproved_reason,
    unreadable,
    weighed_proof,
    weighs_the_gherkin,
    without_impostor_reason,
)
from lictor.domain.model import Candidate, CommandOutput, ScenarioId, TestCaseResult
from lictor.domain.reports import JUnitReport
from lictor.domain.results import verification_duration
from lictor.domain.rewritten import DRIVER_COMMIT_MESSAGE
from lictor.domain.rules import (
    ACCEPTANCE_ENV,
    NOT_IMPLEMENTED,
    RETIRED_TRAILER,
    Impostors,
    MapLink,
    RedOracle,
    RedVerdict,
    StubConstant,
    condense_error,
    describe_suppressions,
    impostor_problem,
    impostor_source,
    judge_red,
    map_test_cases_to_scenarios,
    mapping_failure_reason,
    present_scenarios,
    registration_subject,
    render_full_error,
    stub_lines,
    suppression_matches,
    unmapped_cases,
)
from lictor.domain.stub_proof import (
    STUB_LIMITS_NOTE,
    StubProof,
    apart_from_the_suite,
    stub_proof,
    stub_reason,
    stub_verdict,
)
from lictor.domain.value_runs import ValueGroup, value_groups
from lictor.domain.verdicts import Crashed, Execution, report_cases, trust

_REGISTER_HINT = (
    "Corrige el test para que compruebe el resultado. Solo si el código ya cumplía el escenario "
    "antes de esta ejecución, regístralo tú y relanza: `lictor register {ids}`. Al adoptar Lictor "
    "en un proyecto con código, hazlo antes de la primera ejecución."
)

# What no retry of the driver can change: the impostor can't alter what the interface returns, or
# a run of it told nothing. Neither says the test is wrong, so this doesn't either.
_UNDECIDED_HINT = (
    "Otro intento del driver no lo cambiaría. Si el código ya cumplía estos escenarios, "
    "regístralos tú y relanza: `lictor register {ids}`. Si no, revisa antes su test: nada ha "
    "probado que compruebe el resultado."
)

# The same, when some test only proved it reads its scenario's value, or the code raised for a value
# the impostor altered: such a test may compare the value with what a Given stored, so nothing
# invites to register it before reading it (ADR-0016).
_READ_THEM_HINT = (
    "Lee antes esos tests: nada ha probado que comparen lo que devuelve el código con el valor "
    "del escenario."
)
_NO_RETRY = "Otro intento del driver no lo cambiaría."

PROOF_TRAILER = "Lictor-Proof"
INTERFACE_PROOF = "interfaz"  # the trailer's value: the impostor of the interface proved it

_OWN_GATES = ("L0-estado", "L0-supresiones")  # rejections the agent reads by their gate

RejectionKind = Literal[
    "L0-estado",
    "L0-supresiones",
    "L0-entorno",
    "suite_caida",
    "mapeo",
    "sin_escenario",
    "regla_del_rojo",
    "paso_sin_definir",
    "impostor",
    "sin_prueba",
    "especificacion_cambiada",
    "control",
]


@dataclass(frozen=True)
class CheckRedRequest:
    """Request payload for CheckRed use case."""

    project_root: Path
    run_id: str
    acceptance_run: str
    driver_fresh: bool
    driver_attempts: int
    max_driver_attempts: int
    driver_paths: Sequence[str]
    all_scenario_ids: Sequence[ScenarioId | str]
    acceptance_timeout_s: int = 600
    error_max_chars: int = 4000
    acceptance_failure_exit_codes: Sequence[int] = (1,)
    tree: str | None = None
    scenario_hashes: Mapping[str, str] = field(default_factory=dict)
    scenario_files: Mapping[str, str] = field(default_factory=dict)  # relative to the project
    oracle: RedOracle = field(default_factory=RedOracle)
    link: MapLink = "name"
    impostors: Impostors | None = None
    declared_impostors: bool = False  # the driver's own constants, judged without a plugin
    interface_impostor: InterfaceImpostor | None = None
    # The variable that tells the profile's plugins the scenarios a run judges (None: run them all).
    targets_variable: str | None = None
    suppressions: Sequence[str] = ()
    banned_patterns: Sequence[str] = ()
    # The `attempt` controls: the blocking ones the driver's commit passes before the seal (G3).
    controls: Sequence[Control] = ()
    # Green in git, no longer specified: the fresh driver's commit records them (S23).
    retired_ids: Sequence[str] = ()
    # What rejected this driver's earlier attempts, told with the last once they run out (S36).
    earlier_rejections: Sequence[DriverRejection] = ()
    # What the fresh driver's call declared, judged: told with its seal or its rejection (N1).
    conflict: DeclaredConflict | None = None


@dataclass(frozen=True)
class _Rejection:
    """Why the driver can't be sealed: what the agent reads and what stays in `runs/`."""

    kind: RejectionKind
    reason: str
    cases: Sequence[TestCaseResult] = ()
    all_cases: Sequence[TestCaseResult] | None = None
    output: str = ""
    # The blocking controls the driver's commit didn't pass, for the person once attempts run out.
    controls: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Registration:
    """What the red check turns green without the agent."""

    reopened: tuple[str, ...] = ()
    collateral: tuple[str, ...] = ()
    new_pending: tuple[str, ...] = ()  # nothing has proved their tests yet
    pending_kinds: Mapping[str, str] = field(default_factory=dict)  # how each pending one failed
    pending_names: Mapping[str, str] = field(default_factory=dict)  # the test of each, to name it
    # Whether each one's red carried the stub's mark: it reached a stub (ADR-0021).
    pending_marked: Mapping[str, bool] = field(default_factory=dict)
    # New, passing with a fresh driver: the impostor of the interface may prove them (ADR-0011).
    unproven: Mapping[str, TestCaseResult] = field(default_factory=dict)
    already_met: tuple[str, ...] = ()  # those it proved: the code already met them
    red_cases: tuple[TestCaseResult, ...] = ()  # every case of the red, for the full error
    red_output: str = ""
    stub_impostors: int | None = None  # stubs the impostors replaced; None if they didn't run
    # Accepted without a proof: the interface found nothing it could alter (ADR-0012), or the
    # driver's constants couldn't say whether a test reached a stub (ADR-0021).
    stub_unchecked: tuple[str, ...] = ()
    unchecked_why: str = ""  # "interfaz", "sin_stub" or "sin_marca": the person reads why
    measures: DriverMeasures | None = None  # what the stricter rules would say; a fresh driver's

    @property
    def subject(self) -> str:
        if self.already_met and not (self.reopened or self.collateral):
            return "ya se cumplía"
        if not self.reopened:
            return "verde colateral"
        if not self.collateral:
            return "volver a registrar sin agente"
        return "registrar sin agente"


@dataclass(frozen=True)
class _InterfaceRuns:
    """What the impostor of the interface proved, and what each of its runs reported."""

    proofs: dict[str, InterfaceProof]
    control: Mapping[str, TestCaseResult]  # empty when the run told nothing
    modes: Mapping[str, Mapping[str, TestCaseResult]]
    gherkin: Mapping[str, GherkinFacts] = field(default_factory=dict)  # ADR-0016
    unweighed: Mapping[str, InterfaceProof] = field(default_factory=dict)  # the interface's alone


@dataclass(frozen=True)
class _Proving:
    """One proof by the impostors: what is judged, over which candidate, and where its evidence
    goes (`interfaz-<modo>`, `gherkin-<modo>-<n>`; `stubs-` before them over the stubs)."""

    request: CheckRedRequest
    step_dir: Path
    rev: str
    impostor: InterfaceImpostor
    judged: "_ToProve"

    def evidence(self, impostor: str, run: str) -> Path:
        prefix = impostor if self.judged.stubs_at is None else f"stubs-{impostor}"
        return self.step_dir / f"{prefix}-{run}"


@dataclass(frozen=True)
class _Told:
    """What one run of the impostors is told: the interface's mode, whether it traces the
    driver's calls, and what the impostor of the Gherkin does (None: it isn't told)."""

    mode: str
    trace: bool = False
    gherkin: Mapping[str, object] | None = None
    targets: Sequence[str] | None = None  # the tests it runs alone (None: the whole acceptance)


@dataclass(frozen=True)
class _Changes:
    """What the runs of one value change: in which modes, and whether it is a Given's (S55)."""

    modes: tuple[str, ...]
    given: bool = False

    def told(self, mode: str, number: int) -> dict[str, object]:
        if self.given:
            return {"mode": mode, "given": True, "given_target": number}
        return {"mode": mode, "target": number}


@dataclass
class _ValueRuns:
    """What the runs of the values reported: each number's second control, and each change, by
    mode and number."""

    again: dict[int, Mapping[str, TestCaseResult]] = field(default_factory=dict)
    changed: dict[tuple[str, int], Mapping[str, TestCaseResult]] = field(default_factory=dict)


@dataclass(frozen=True)
class _Ran:
    """Where one run of the impostors left its report, and how it ended."""

    run_dir: Path
    output: CommandOutput
    mode: str


@dataclass(frozen=True)
class _ToProve:
    """What the impostor of the interface judges: these tests, over the stubs at a constant or,
    without one, over the code as it is."""

    scenario_ids: Sequence[str]
    stubs_at: StubConstant | None = None
    # Wrap the stubs too, as any function: only to trace what reaches them, never to alter (S55).
    wrap_stubs: bool = False

    def told(self, stubs: Mapping[str, list[int]]) -> list[tuple[str, list[int]]]:
        """The stubs' lines the impostor of the interface leaves unwrapped."""
        return [] if self.wrap_stubs else list(stubs.items())


@dataclass
class _DeclaredRuns:
    """What each variant of the driver's own constants reported (None: it told nothing), and why
    the ones that told nothing didn't, with their output (ADR-0021)."""

    reported: list[Mapping[str, TestCaseResult] | None] = field(default_factory=list)
    unjudged: list[str] = field(default_factory=list)
    outputs: list[str] = field(default_factory=list)

    def facts(self, sid: str) -> list[VariantFact | None]:
        """What each variant said of one scenario's test."""
        return [None if run is None else variant_fact(run.get(sid)) for run in self.reported]


def _test_lines(
    registration: _Registration,
    outcomes: Mapping[str, BasicOutcome],
    ran: _DeclaredRuns,
    writable: Sequence[str],
) -> list[str]:
    """A line per rejected test: none may let the driver be sealed silently. With no variant that
    ran, what failed is the variants, said apart, not each test (V1 of Fable's second look)."""
    ran_some = any(run is not None for run in ran.reported)
    return [
        basic_reason(sid, registration.pending_names.get(sid, sid), outcome, writable)
        for sid, outcome in outcomes.items()
        if outcome in ("sobrevive", "sigue_sin_implementar")
        or (outcome == "sin_juzgar" and ran_some)
    ]


def _with_declared(
    registration: _Registration, ran: _DeclaredRuns, outcomes: Mapping[str, BasicOutcome]
) -> _Registration:
    """The registration with what the basic rule measured and left unchecked."""
    measures = registration.measures
    if measures is not None:
        declared = {
            sid: DeclaredMeasure(tuple(variant_word(f) for f in ran.facts(sid)), outcome)
            for sid, outcome in outcomes.items()
        }
        measures = replace(measures, declared=declared)
    unchecked = tuple(
        sid for sid, outcome in outcomes.items() if basic_verdict(outcome) == "sin_comprobar"
    )
    return replace(
        registration,
        measures=measures,
        stub_unchecked=unchecked,
        unchecked_why=UNCHECKED_WITHOUT_STUB if unchecked else "",
    )


# Each run of the stubs' impostors: the constant, and what it reported of each scenario.
_StubRuns = list[tuple[str, Mapping[str, TestCaseResult]]]


@dataclass(frozen=True)
class CheckRedResult:
    """Result of CheckRed use case."""

    ok: bool
    scenario_status: dict[str, str] = field(default_factory=dict)
    last_error: str | None = None
    commit_sha: str | None = None
    failed_at: str | None = None
    # What rejected this attempt, for the cause of each one once they run out (S36).
    rejection: DriverRejection | None = None


class CheckRed:
    """Use case to verify driver against red rule, seal, and commit."""

    def __init__(
        self,
        environment: VerificationEnvironment,
        readers: ReportReaders,
        vcs: Vcs,
        history: SpecHistory,
        audit: AuditSink,
    ) -> None:
        self.environment = environment
        # The acceptance's JUnit, and every format for the controls of the driver's commit (G3).
        self.readers = readers
        self.reader: ReportReader[JUnitReport] = readers.junit
        self.vcs = vcs
        self.history = history
        self.spec_source: SpecSource = history.spec_source
        self.event_log = audit.event_log
        self.clock = audit.clock
        # Each run of the acceptance in the red check in progress, with its phase (F52).
        self._runs: list[tuple[str, int]] = []
        self._started = self.clock.now()
        self._step_name = ""

    def execute(self, request: CheckRedRequest) -> CheckRedResult:
        """Run acceptance tests, check red rule, and seal driver if fresh and valid."""
        prefix = attempt_prefix(
            request.project_root, request.run_id, DRIVER_OWNER, request.driver_attempts
        )
        step_dir = new_step_dir(prefix.with_name(f"{prefix.name}-red"))
        self._runs = []
        self._started = self.clock.now()
        self._step_name = step_dir.name

        env_problem = self.environment.ensure(request.run_id)
        if env_problem:
            return self._reject_or_raise(request, step_dir, _Rejection("L0-entorno", env_problem))

        suppressed = self._suppressed(request)
        if suppressed is not None:
            return self._reject_or_raise(request, step_dir, suppressed)

        candidate = self._create_candidate(request)
        rev = candidate.sha if candidate else "HEAD"
        with verification_tree(self.vcs, rev, request.project_root) as tree:
            result, registration = self._check_tree(request, step_dir, tree)
            if not result.ok or registration is None:
                return result

            judged = self._judge_beyond_the_red(request, step_dir, rev, tree, registration)
            if isinstance(judged, CheckRedResult):
                return judged
            registration = judged

            commit_sha: str | None = None
            if request.driver_fresh:
                commit_sha = self._seal(request, tree, candidate, step_dir, registration)
            self._advance(request, candidate, registration)
            if not request.driver_fresh:
                self._checked(request, step_dir, result)
        return replace(result, commit_sha=commit_sha)

    def _judge_beyond_the_red(
        self,
        request: CheckRedRequest,
        step_dir: Path,
        rev: str,
        tree: Path,
        registration: _Registration,
    ) -> _Registration | CheckRedResult:
        """Judge what the red alone can't: the stubs' impostors, and the interface's (ADR-0011).

        What the stricter rules would say of what they ran is recorded first, whatever follows:
        it matters most in a driver rejected for what they found.
        """
        rejection: _Rejection | None = None
        # Project code just ran, and it can reach the environment as well.
        env_problem = self.environment.ensure(request.run_id)
        if env_problem:
            rejection = _Rejection("L0-entorno", env_problem)
        if rejection is None:
            rejection, registration = self._stub_impostors(
                request, step_dir, rev, tree, registration
            )
        proofs: dict[str, InterfaceProof] | None = None
        if rejection is None:
            rejection, registration, proofs = self._interface_step(
                request, step_dir, rev, registration
            )
        if registration.measures is not None:
            self._measured(request, step_dir, registration.measures)
        rejection = self._with_controls(request, step_dir, rev, rejection)
        if rejection is not None:
            return self._reject_or_raise(request, step_dir, rejection)
        if registration.unproven:
            proved = self._prove_or_reject(request, step_dir, registration, proofs)
            if isinstance(proved, CheckRedResult):
                return proved
            registration = replace(registration, already_met=proved)
        return registration

    def _stubs_step(
        self,
        request: CheckRedRequest,
        step_dir: Path,
        rev: str,
        tree: Path,
        registration: _Registration,
    ) -> tuple[_Rejection | None, _Registration]:
        """Run the stubs' impostors over a fresh driver's new pending tests, and measure them."""
        if not (request.driver_fresh and request.impostors and registration.new_pending):
            return None, registration
        rejection, stubs, runs, apart = self._check_impostors(
            request, step_dir, rev, tree, registration
        )
        if rejection is not None or not runs or request.impostors is None:
            return rejection, replace(registration, stub_impostors=stubs)
        judged = self._judge_stubs(request, step_dir, rev, registration, runs)
        if isinstance(judged, _Rejection):
            return judged, replace(registration, stub_impostors=stubs)
        proofs, interface, unchecked = judged
        measures = registration.measures
        if measures is not None:
            found = stub_measures(
                registration.new_pending, runs, request.oracle.driver, proofs, interface
            )
            measures = replace(measures, stubs=found, apart=apart)
        registration = replace(
            registration,
            stub_impostors=stubs,
            measures=measures,
            stub_unchecked=unchecked,
            unchecked_why=UNCHECKED_BY_INTERFACE if unchecked else "",
        )
        rejection = self._stub_rejection(request, registration, proofs, interface)
        return self._with_givens(request, step_dir, rev, rejection, registration)

    def _with_givens(
        self,
        request: CheckRedRequest,
        step_dir: Path,
        rev: str,
        rejection: _Rejection | None,
        registration: _Registration,
    ) -> tuple[_Rejection | None, _Registration]:
        """Measure what each Given value reaches, once the stubs accept the driver (S55)."""
        if rejection is not None or registration.measures is None:
            return rejection, registration
        given = self._given_effects(request, step_dir, rev, registration.new_pending)
        if isinstance(given, _Rejection):
            return given, registration
        measures = replace(registration.measures, given=given)
        return None, replace(registration, measures=measures)

    def _given_effects(
        self, request: CheckRedRequest, step_dir: Path, rev: str, ids: Sequence[str]
    ) -> dict[str, GivenFacts] | _Rejection | None:
        """Change each value a Given receives, alone, over the stubs at a no-op and with the
        interface tracing every call of the driver's, the stubs' among them (S55): a second
        control tells what changes by itself. None without an impostor of the Gherkin."""
        face = request.interface_impostor
        if face is None or face.gherkin is None or request.impostors is None:
            return None
        judged = _ToProve(ids, stubs_at=request.impostors.replacements[0], wrap_stubs=True)
        proving = _Proving(request, step_dir, rev, face, judged)
        told = {"mode": face.control, "given": True}
        control = self._gherkin_run(proving, proving.evidence("dado", face.control), told, ids)
        if isinstance(control, _Rejection):
            return control
        return self._weigh_givens(proving, control)

    def _weigh_givens(
        self, proving: "_Proving", control: Mapping[str, TestCaseResult]
    ) -> dict[str, GivenFacts] | _Rejection:
        """One run per value, in the impostor's first mode (whether a call changes needs no
        second one), each over the tests with a value of its number, beside a second control."""
        targets = given_targets(control)
        groups = value_groups({sid: control[sid].given.alterable for sid in targets})
        told = {"mode": proving.impostor.control, "given": True}
        changes = _Changes((proving.impostor.modes[0],), given=True)
        ran = self._value_runs(proving, "dado", groups, told, changes)
        if isinstance(ran, _Rejection):
            return ran
        return {
            sid: given_facts(
                case,
                {n: run.get(sid) for n, run in ran.again.items()},
                {n: run.get(sid) for (_, n), run in ran.changed.items()},
            )
            for sid, case in control.items()
        }

    def _value_runs(
        self,
        proving: "_Proving",
        impostor: str,
        groups: Sequence[ValueGroup],
        control: Mapping[str, object],
        changes: "_Changes",
    ) -> "_ValueRuns | _Rejection":
        """For each group, a second control of its tests, then one run per number and mode over
        them alone: each run is compared with the control of the same tests (ADR-0016)."""
        found = _ValueRuns()
        for index, group in enumerate(groups, start=1):
            bis = f"{proving.impostor.control}-bis" + ("" if index == 1 else f"-{index}")
            again = self._gherkin_run(
                proving, proving.evidence(impostor, bis), control, group.tests
            )
            if isinstance(again, _Rejection):
                return again
            for number in group.numbers:
                found.again[number] = again
                for mode in changes.modes:
                    where = proving.evidence(impostor, f"{mode}-{number}")
                    told = changes.told(mode, number)
                    ran = self._gherkin_run(proving, where, told, group.tests)
                    if isinstance(ran, _Rejection):
                        return ran
                    found.changed[(mode, number)] = ran
        return found

    def _deleted_by_driver(self, request: CheckRedRequest) -> list[str]:
        """The paths the driver's tree removes from HEAD."""
        if request.tree is None:
            return []
        return [change.path for change in self.vcs.changes(request.tree) if change.is_deleted]

    def _stub_impostors(
        self,
        request: CheckRedRequest,
        step_dir: Path,
        rev: str,
        tree: Path,
        registration: _Registration,
    ) -> tuple[_Rejection | None, _Registration]:
        """The profile's constants judged by rule C, or the driver's by the basic rule."""
        if request.declared_impostors:
            return self._declared_step(request, step_dir, rev, tree, registration)
        return self._stubs_step(request, step_dir, rev, tree, registration)

    def _with_controls(
        self, request: CheckRedRequest, step_dir: Path, rev: str, rejection: _Rejection | None
    ) -> _Rejection | None:
        """Every reason the agent can fix, in one rejection: two attempts may be all it has (I6).

        A rejection for what it can't fix in the same retry stands alone, without the controls.
        """
        if rejection is not None and rejection.kind not in _JOINED:
            return rejection
        return _joined(rejection, self._driver_controls(request, step_dir, rev))

    def _driver_controls(
        self, request: CheckRedRequest, step_dir: Path, rev: str
    ) -> _Rejection | None:
        """Run on the driver's commit the controls that block every attempt (G3).

        Every other commit Lictor makes passed them, and a sealed driver that doesn't would fail
        each attempt with nothing the implementer can change. A minimum score doesn't apply: the
        stubs are uncovered on purpose, and the first green has to meet it.
        """
        if not request.driver_fresh:
            return None
        controls = [replace(control, min_score=None) for control in request.controls]
        blocking = driver_controls(controls)
        if not blocking:
            return None
        evidence = step_dir / "controles"
        evidence.mkdir()
        snapshot = IntegritySnapshot(
            request.project_root / ".lictor", request.project_root, self.vcs
        )
        with verification_tree(self.vcs, rev, request.project_root) as tree:
            result = CheckProject(EnvironmentRunner(self.environment), self.readers).execute(
                CheckProjectRequest(
                    project_root=request.project_root,
                    controls=controls,
                    control_ids=blocking,
                    tree=tree,
                    evidence_dir=evidence,
                    keep_going=True,
                    error_max_chars=request.error_max_chars,
                    # A `when_exists` the driver removed fails, as in an attempt: once sealed it
                    # would be skipped for good (Fable's M1 of the PR).
                    deleted=self._deleted_by_driver(request),
                    installed_plugins=self.environment.installed_plugins,
                )
            )
        snapshot.verify_and_restore()
        self._runs.append(("controls", verification_duration(result.controls, None)))
        if snapshot.changes:
            return _Rejection("L0-estado", describe_tampering(snapshot.changes))
        env_problem = self.environment.ensure(request.run_id)
        if env_problem:
            return _Rejection("L0-entorno", env_problem)
        if not result.blocked:
            return None
        lines = [driver_control_problem(f.id, f.condensed()) for f in result.blocked]
        return _Rejection(
            "control", "\n\n".join(lines), controls=tuple(f.id for f in result.blocked)
        )

    def _declared_step(
        self,
        request: CheckRedRequest,
        step_dir: Path,
        rev: str,
        tree: Path,
        registration: _Registration,
    ) -> tuple[_Rejection | None, _Registration]:
        """Run the acceptance with each of the driver's own constants, and judge each new test by
        what it did with them (ADR-0021). A driver that declared no stub is accepted unchecked."""
        if not (request.driver_fresh and registration.new_pending):
            return None, registration
        stubs, problems = self._declared_in(request, tree)
        if problems:
            return _Rejection("impostor", "\n".join(problems)), registration
        if not stubs:
            why = UNMARKED_WITH_CODE if self._wrote_code(request, rev) else UNMARKED
            unchecked = registration.new_pending
            return None, replace(
                registration, stub_impostors=0, stub_unchecked=unchecked, unchecked_why=why
            )
        variants = 1 if single_variant(stubs) else VARIANTS
        ran = self._declared_runs(request, step_dir, rev, variants)
        registration = replace(registration, stub_impostors=len(stubs))
        if isinstance(ran, _Rejection):
            return ran, registration
        outcomes = {
            sid: basic_proof(registration.pending_marked.get(sid, False), ran.facts(sid))
            for sid in registration.new_pending
        }
        registration = _with_declared(registration, ran, outcomes)
        return self._declared_rejection(request, registration, outcomes, ran), registration

    def _declared_runs(
        self, request: CheckRedRequest, step_dir: Path, rev: str, variants: int
    ) -> "_DeclaredRuns | _Rejection":
        """Run each variant; one that tells nothing is kept as None, with why and its output."""
        runs = _DeclaredRuns()
        for variant in range(variants):
            ran = self._declared_run(request, step_dir, rev, variant)
            if isinstance(ran, _Rejection):
                return ran
            mapped, problem, output = ran
            runs.reported.append(mapped)
            if problem is not None:
                runs.unjudged.append(unjudged_reason(variant, problem))
                runs.outputs.append(output)
        return runs

    def _declared_rejection(
        self,
        request: CheckRedRequest,
        registration: _Registration,
        outcomes: Mapping[str, BasicOutcome],
        ran: "_DeclaredRuns",
    ) -> _Rejection | None:
        """One rejection with every test the basic rule rejected, each with what to change."""
        lines = _test_lines(registration, outcomes, ran, request.oracle.writable)
        left_unjudged = "sin_juzgar" in outcomes.values()
        if left_unjudged:
            lines.extend(ran.unjudged)
        if not lines:
            return None
        survived = any(outcome == "sobrevive" for outcome in outcomes.values())
        if survived and request.driver_attempts >= request.max_driver_attempts:
            # Only what passes with every constant may be a right test of «there is a result».
            lines.append(BASIC_LIMITS_NOTE)
        output = "\n".join(ran.outputs) if left_unjudged else ""
        return _Rejection("impostor", "\n".join(lines), output=output)

    def _declared_in(
        self, request: CheckRedRequest, tree: Path
    ) -> tuple[list[DeclaredStub], list[str]]:
        """Every stub the code the agent may write declares, and what the driver wrote wrong.

        A line written wrong is the driver's only if it added it: one already in HEAD isn't.
        """
        added = set(self.vcs.added_lines(request.tree)) if request.tree is not None else set()
        stubs: list[DeclaredStub] = []
        problems: list[str] = []
        for path, rel in _writable_files(tree, request.oracle):
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            found, wrong = declared_stubs(text)
            stubs.extend(found)
            lines = text.splitlines()
            problems.extend(
                form_problem_text(rel, problem)
                for problem in wrong
                if lines[problem.line - 1] in added
            )
        return stubs, problems

    def _wrote_code(self, request: CheckRedRequest, rev: str) -> bool:
        """Whether the driver changed something in the code the agent may write, outside its own."""
        if rev == "HEAD":
            return False
        changed = self.vcs.changed_paths(self.vcs.get_head_sha(), rev)
        oracle = request.oracle
        return any(_inside(p, oracle.writable) and not _inside(p, oracle.driver) for p in changed)

    def _declared_run(
        self, request: CheckRedRequest, step_dir: Path, rev: str, variant: int
    ) -> tuple[Mapping[str, TestCaseResult] | None, str | None, str] | _Rejection:
        """Run the acceptance with every stub at its constant `variant`, in a clean clone.

        Return what it reported of each scenario, or None and why it doesn't count, with its
        output. A tampering, a changed environment or an ambiguous mapping rejects the driver.
        """
        run_dir = step_dir / f"impostor-{variant + 1}"
        run_dir.mkdir()
        with verification_tree(self.vcs, rev, request.project_root) as clone:
            for path, _ in _writable_files(clone, request.oracle):
                try:
                    # Each line keeps its own end: `\r\n` stays as it was written.
                    text = path.read_bytes().decode("utf-8")
                except UnicodeDecodeError:
                    continue
                changed, count = declared_variant(text, variant)
                if count:
                    path.write_bytes(changed.encode("utf-8"))
            command, output, tampered = self._run_acceptance_suite(
                request, run_dir / "acceptance.xml", clone
            )
        broken = self._after_run(request, run_dir, (command, output, tampered))
        if broken is not None:
            return broken
        raw_output = format_output(output)
        junit = self.reader.read(run_dir / "acceptance.xml")
        trusted = trust(
            junit,
            Execution.of(output, request.acceptance_timeout_s),
            request.acceptance_failure_exit_codes,
        )
        if isinstance(trusted, Crashed):
            # What the compiler said of a constant reaches the retry, as at the red.
            return None, describe_crash(trusted.reason, raw_output), raw_output
        ids = [_scenario_str(s) for s in request.all_scenario_ids]
        try:
            mapped = map_test_cases_to_scenarios(
                trusted.cases, ids, request.link, request.scenario_files
            )
        except AmbiguousMappingError as exc:
            # One variant reaching a subtest the other doesn't would seal it (G1): never let it.
            reason = ambiguous_variant_reason(variant, str(exc))
            return _Rejection("mapeo", reason, trusted.cases, output=raw_output)
        except DriverError as exc:
            present = present_scenarios(trusted.cases, ids, request.link)
            why = mapping_failure_reason(str(exc), ids, present, sealed=False, output=raw_output)
            return None, why, raw_output
        return mapped, None, raw_output

    def _judge_stubs(
        self,
        request: CheckRedRequest,
        step_dir: Path,
        rev: str,
        registration: _Registration,
        runs: _StubRuns,
    ) -> tuple[dict[str, StubProof], dict[str, InterfaceProof], tuple[str, ...]] | _Rejection:
        """Apply C to each new pending test, and send to the interface what doesn't depend on the
        stubs: over the tree with the stubs at their first constant, leaving the stubs unwrapped."""
        constants = request.impostors.replacements if request.impostors else ()
        proofs = {
            sid: stub_proof(
                {name: cases.get(sid) for name, cases in runs}, constants, request.oracle.driver
            )
            for sid in registration.new_pending
        }
        to_interface = [sid for sid, p in proofs.items() if p.outcome == "a_la_interfaz"]
        interface: dict[str, InterfaceProof] = {}
        face = request.interface_impostor
        if to_interface and face is not None:
            ran = self._prove_interface(
                request, step_dir, rev, face, _ToProve(to_interface, stubs_at=constants[0])
            )
            if isinstance(ran, _Rejection):
                return ran
            interface = ran.proofs
        unchecked = tuple(
            sid
            for sid, proof in proofs.items()
            if stub_verdict(proof, interface.get(sid)) == "sin_comprobar"
        )
        return proofs, interface, unchecked

    def _stub_rejection(
        self,
        request: CheckRedRequest,
        registration: _Registration,
        proofs: Mapping[str, StubProof],
        interface: Mapping[str, InterfaceProof],
    ) -> _Rejection | None:
        """Reject the driver for every test C rejected, each with what the agent can change."""
        rejected = [
            sid
            for sid, proof in proofs.items()
            if stub_verdict(proof, interface.get(sid)) == "rechazado"
        ]
        if not rejected:
            return None
        lines = [
            stub_reason(
                sid,
                registration.pending_names.get(sid, sid),
                proofs[sid],
                interface.get(sid),
                request.oracle.writable,
            )
            for sid in rejected
        ]
        if request.driver_attempts >= request.max_driver_attempts:
            lines.append(STUB_LIMITS_NOTE)
        return _Rejection("impostor", "\n".join(lines))

    def _interface_step(
        self,
        request: CheckRedRequest,
        step_dir: Path,
        rev: str,
        registration: _Registration,
    ) -> tuple[_Rejection | None, _Registration, dict[str, InterfaceProof] | None]:
        """Run the impostor of the interface over the new tests that pass, and measure them.

        Without one in the profile, or nothing to prove, there are no proofs.
        """
        impostor = request.interface_impostor
        if not registration.unproven or impostor is None:
            return None, registration, None
        ran = self._prove_interface(
            request, step_dir, rev, impostor, _ToProve(list(registration.unproven))
        )
        if isinstance(ran, _Rejection):
            return ran, registration, None
        measures = registration.measures
        if measures is not None:
            found = interface_measures(
                ran.proofs, ran.control, ran.modes, ran.unweighed, ran.gherkin
            )
            measures = replace(measures, interface=found)
        return None, replace(registration, measures=measures), ran.proofs

    def _measured(self, request: CheckRedRequest, step_dir: Path, measures: DriverMeasures) -> None:
        """Record what the stricter rules would say of a fresh driver; they decide nothing yet.

        It names its step without hashing it: the rejection or the seal that follows still writes
        there, and hashes it then.
        """
        self.event_log.append(
            new_event(
                self.clock,
                "lictor.driver.measured.v1",
                request.run_id,
                data={
                    "attempt": request.driver_attempts,
                    "step": relative_to_project(step_dir, request.project_root),
                    **measures_record(measures),
                    **self._timing(),
                },
            )
        )

    def _checked(self, request: CheckRedRequest, step_dir: Path, result: CheckRedResult) -> None:
        """Record a sealed driver that passed, so its evidence is in the journal like any other."""
        self.event_log.append(
            new_event(
                self.clock,
                "lictor.driver.checked.v1",
                request.run_id,
                data={
                    "attempt": request.driver_attempts,
                    "scenario_status": dict(result.scenario_status),
                    "evidence": step_evidence(step_dir, request.project_root),
                    **self._timing(),
                },
            )
        )

    def _suppressed(self, request: CheckRedRequest) -> _Rejection | None:
        """Refuse what a fresh driver adds that L0-supresiones refuses to the implementer (F12).

        The driver is sealed with the oracle, so whatever it leaves stays for every attempt: a
        `sys.path` put in front of the dependencies undoes the profile's defence for all of them.
        A sealed driver isn't judged again: it passed when it was sealed.
        """
        if not request.driver_fresh or request.tree is None:
            return None
        if not request.suppressions and not request.banned_patterns:
            return None
        found = suppression_matches(
            self.vcs.added_lines(request.tree), request.suppressions, request.banned_patterns
        )
        return _Rejection("L0-supresiones", describe_suppressions(found)) if found else None

    def _create_candidate(self, request: CheckRedRequest) -> Candidate | None:
        """Take the fresh driver from what the agent left, unless HEAD already holds it.

        That is the case after a crash that left it committed, and when the driver needed no change.
        With retired scenarios it is committed even unchanged: the person took their tests out
        with the scenarios, and this commit is what says so (Fable's I5 of the PR). Not twice: a
        resume that finds this run's driver commit at HEAD takes it (Fable's N2).
        """
        if not request.driver_fresh or request.tree is None:
            return None
        if self.vcs.get_tree("HEAD") == request.tree and (
            not request.retired_ids or self._committed_by_this_run(request)
        ):
            return None
        trailers: dict[str, str | list[str]] = {"Lictor-Run": request.run_id}
        if request.retired_ids:
            # Their tests went with this driver: from here on they are no longer pending.
            trailers[RETIRED_TRAILER] = list(request.retired_ids)
        return self.vcs.commit_tree(
            request.tree,
            message=DRIVER_COMMIT_MESSAGE,
            trailers=trailers,
            empty=bool(request.retired_ids),
        )

    def _retired_by(self, request: CheckRedRequest, commit: str) -> list[str]:
        """What this run's driver commit retired: after a resume nothing is left to retire, and
        its trailer still says it (Fable's M7 of the PR). An older driver retired nothing here."""
        if request.retired_ids:
            return list(request.retired_ids)
        if request.run_id not in self.vcs.get_trailers("Lictor-Run", commit):
            return []
        return self.vcs.get_trailers(RETIRED_TRAILER, commit)

    def _committed_by_this_run(self, request: CheckRedRequest) -> bool:
        """Whether HEAD is the driver commit this run made, its retired scenarios recorded."""
        return request.run_id in self.vcs.get_trailers("Lictor-Run", "HEAD") and set(
            request.retired_ids
        ) <= set(self.vcs.get_trailers(RETIRED_TRAILER, "HEAD"))

    def _check_tree(
        self,
        request: CheckRedRequest,
        step_dir: Path,
        tree: Path,
    ) -> tuple[CheckRedResult, _Registration | None]:
        out_file = step_dir / "acceptance.xml"
        command, output, tampered = self._run_acceptance_suite(request, out_file, tree)
        save_output(step_dir / "acceptance.log", command, output)
        if tampered:
            reason = describe_tampering(tampered)
            if not request.driver_fresh:
                self._reject(request, step_dir, _Rejection("L0-estado", reason), final=True)
                raise DriverError(f"{reason} Ocurrió durante la aceptación.")
            return self._reject(request, step_dir, _Rejection("L0-estado", reason)), None

        junit = self.reader.read(out_file)
        raw_output = format_output(output)
        execution = Execution.of(output, request.acceptance_timeout_s)
        trusted = trust(junit, execution, request.acceptance_failure_exit_codes)
        if isinstance(trusted, Crashed):
            rejection = _Rejection(
                "suite_caida",
                describe_crash(trusted.reason, raw_output),
                report_cases(junit),
                output=raw_output,
            )
            return self._reject_or_raise(request, step_dir, rejection), None
        cases = trusted.cases

        ids = [_scenario_str(sid) for sid in request.all_scenario_ids]
        try:
            mapped = map_test_cases_to_scenarios(cases, ids, request.link, request.scenario_files)
        except DriverError as exc:
            reason = mapping_failure_reason(
                str(exc),
                ids,
                present_scenarios(cases, ids, request.link),
                sealed=not request.driver_fresh,
                output=raw_output,
            )
            rejection = _Rejection("mapeo", reason, cases, output=raw_output)
            return self._reject_or_raise(request, step_dir, rejection), None

        extra = unmapped_cases(cases, mapped)
        if request.driver_fresh and extra:
            names = ", ".join(case.name for case in extra)
            reason = f"El driver tiene tests que no son de ningún escenario: {names}"
            rejection = _Rejection("sin_escenario", reason, extra, output=raw_output)
            return self._reject_or_raise(request, step_dir, rejection), None

        # Git says what was green, and for which specification: the checkpoint has no say.
        classes = self.history.classify({sid: request.scenario_hashes.get(sid, "") for sid in ids})
        verdict = judge_red(mapped, classes, request.oracle, driver_fresh=request.driver_fresh)
        if verdict.ok and verdict.respecified:
            # Only a person knows whether the specification changed in wording or in substance.
            reason = _respecified_reason(verdict.respecified)
            self._reject(
                request, step_dir, _Rejection("especificacion_cambiada", reason), final=True
            )
            raise DriverError(reason)
        judged = _verdict_rejection(request, verdict, mapped, cases, raw_output)
        if judged is not None:
            return self._reject_or_raise(request, step_dir, judged), None
        new_pending = tuple(sid for sid in verdict.pending if classes[sid] == "new")
        registration = _Registration(
            reopened=tuple(sid for sid in verdict.register if classes[sid] == "reopened"),
            collateral=tuple(sid for sid in verdict.register if classes[sid] == "new"),
            new_pending=new_pending,
            pending_kinds={sid: mapped[sid].failure_kind for sid in new_pending},
            pending_names={sid: mapped[sid].name for sid in new_pending},
            pending_marked=_marked(mapped, new_pending),
            unproven={sid: mapped[sid] for sid in verdict.unproven},
            red_cases=tuple(cases),
            red_output=raw_output,
            measures=DriverMeasures(red_measures(verdict.pending, mapped, request.oracle.driver))
            if request.driver_fresh
            else None,
        )
        scenario_status = {sid: "pending" if sid in verdict.pending else "green" for sid in ids}
        return CheckRedResult(ok=True, scenario_status=scenario_status), registration

    def _check_impostors(
        self,
        request: CheckRedRequest,
        step_dir: Path,
        rev: str,
        tree: Path,
        registration: _Registration,
    ) -> tuple[_Rejection | None, int, _StubRuns, tuple[str, ...] | None]:
        """Prove each new test uses what the interface returns: with constants, it must fail.

        Without a stub to replace there is nothing to run, and the count says so instead of
        passing it (ADR-0011, point 7). It also gives back what each run reported, and the new
        tests that ended otherwise alone than in the whole acceptance.
        """
        impostors = request.impostors
        if impostors is None:
            return None, 0, [], None
        stubs = self._impersonate(tree, request.oracle, impostors.pattern, None)
        if stubs == 0:
            return _without_stubs(registration), 0, [], None
        rejection, runs, apart = self._run_stub_impostors(
            request, step_dir, rev, impostors, registration.new_pending
        )
        return rejection, stubs, runs, apart

    def _run_stub_impostors(
        self,
        request: CheckRedRequest,
        step_dir: Path,
        rev: str,
        impostors: Impostors,
        new_pending: Sequence[str],
    ) -> tuple[_Rejection | None, _StubRuns, tuple[str, ...] | None]:
        """Run the acceptance with each constant in place of the stubs (ADR-0012).

        A run that crashed or didn't map tells nothing and counts for no test; if every one did,
        the driver is rejected. A run that kept a stub is the driver's to fix, as before. The
        first constant runs the whole acceptance, and the rest the new tests alone when a witness
        says each ends alone as in it (`_witness`); it also gives back the tests that didn't.
        """
        runs: _StubRuns = []
        problems: list[str] = []
        targets: tuple[str, ...] | None = None
        apart: tuple[str, ...] | None = None
        for index, constant in enumerate(impostors.replacements, start=1):
            ran = self._constant_run(
                request, step_dir / f"impostor-{index}", rev, (impostors, constant), targets
            )
            if isinstance(ran, _Rejection):
                return ran, runs, apart
            results, problem = ran
            if problem is not None:
                problems.append(f"con {constant.name}: {problem}")
            else:
                runs.append((constant.name, results))
            if index == 1 and problem is None:
                # A first run that told nothing has nothing to compare: the rest run whole.
                witness = self._witness(request, step_dir, rev, new_pending, results)
                if isinstance(witness, _Rejection):
                    return witness, runs, apart
                targets, apart = witness
        if not runs:
            reason = "Ninguna ejecución con los stubs sustituidos dio resultado: " + "; ".join(
                problems
            )
            return _Rejection("impostor", reason), runs, apart
        return None, runs, apart

    def _witness(
        self,
        request: CheckRedRequest,
        step_dir: Path,
        rev: str,
        new_pending: Sequence[str],
        whole: Mapping[str, TestCaseResult],
    ) -> tuple[tuple[str, ...] | None, tuple[str, ...] | None] | _Rejection:
        """Run the first constant again over the new tests alone, and compare each with the whole
        acceptance: the other constants run them alone only if none ended otherwise.

        A constant's proof has no control of its own (`stub_proof`): a test that fails alone
        only for what other tests leave would look caught. Without a variable to tell the
        plugins, or another constant to run, there is nothing to compare. It gives the tests the
        rest run alone (None: the whole acceptance) and those that ended otherwise.
        """
        impostors = request.impostors
        if impostors is None or not impostors.replacements[1:] or not new_pending:
            return None, None
        if request.targets_variable is None:
            return None, None
        ran = self._constant_run(
            request,
            step_dir / "impostor-1-solos",
            rev,
            (impostors, impostors.replacements[0]),
            tuple(new_pending),
        )
        if isinstance(ran, _Rejection):
            return ran
        alone, problem = ran
        if problem is not None:
            return None, None  # the witness told nothing: the rest run whole, nothing compared
        apart = apart_from_the_suite(whole, alone, new_pending, request.oracle.driver)
        return (None if apart else tuple(new_pending)), apart

    def _constant_run(
        self,
        request: CheckRedRequest,
        run_dir: Path,
        rev: str,
        constant: tuple[Impostors, StubConstant],
        targets: Sequence[str] | None,
    ) -> tuple[Mapping[str, TestCaseResult], str | None] | _Rejection:
        """One run with the stubs at a constant, in a clean clone: over `targets` alone, or the
        whole acceptance. It gives what it reported of them, or why it tells nothing."""
        impostors, replacement = constant
        run_dir.mkdir()
        with verification_tree(self.vcs, rev, request.project_root) as clone:
            self._impersonate(clone, request.oracle, impostors.pattern, replacement.code)
            command, output, tampered = self._run_acceptance_suite(
                request, run_dir / "acceptance.xml", clone, _targets_env(request, targets)
            )
        broken = self._after_run(request, run_dir, (command, output, tampered))
        if broken is not None:
            return broken
        ids = targets if targets is not None else request.all_scenario_ids
        results, problem, kept = self._impostor_results(request, run_dir, output, ids)
        if kept is not None:
            reason = f"No se pudo construir el impostor {replacement.name!r}: {kept}"
            return _Rejection("impostor", reason, output=format_output(output))
        return results, problem

    def _prove_or_reject(
        self,
        request: CheckRedRequest,
        step_dir: Path,
        registration: _Registration,
        proofs: dict[str, InterfaceProof] | None,
    ) -> tuple[str, ...] | CheckRedResult:
        """Register the new scenarios that pass if the impostor proved them all, or reject the
        driver for those it couldn't (ADR-0011); without an impostor, `proofs` is None.

        Nothing is registered unless every one is proved: once sealed, the next red check would
        register an unproved one as a collateral green.
        """
        unproven = registration.unproven
        failed = [sid for sid in unproven if proofs is None or not proofs[sid].proved]
        if not failed:
            return tuple(unproven)
        told = _unproved_text(request, unproven, failed, proofs)
        cases = tuple(unproven[sid] for sid in failed)
        if told.final:
            # No retry of the driver changes what the impostor can tell: a person decides.
            reason = "\n".join([*told.lines, *told.note, told.hint])
            rejection = _Rejection(
                "sin_prueba", reason, cases, registration.red_cases, registration.red_output
            )
            self._reject(request, step_dir, rejection, final=True)
            raise DriverError(reason)
        lines = list(told.lines)
        if request.driver_attempts >= request.max_driver_attempts:
            lines.extend([*told.note, told.hint])
        rejection = _Rejection(
            "sin_prueba", "\n".join(lines), cases, registration.red_cases, registration.red_output
        )
        return self._reject_or_raise(request, step_dir, rejection)

    def _prove_interface(
        self,
        request: CheckRedRequest,
        step_dir: Path,
        rev: str,
        impostor: InterfaceImpostor,
        judged: "_ToProve",
    ) -> _InterfaceRuns | _Rejection:
        """Run the acceptance once per mode of the impostor, each in a clean clone of `rev`.

        With `stubs_at`, each clone has its stubs at that constant, and the impostor is told
        their lines so that it leaves them unwrapped (ADR-0012). The control traces the driver's
        calls and, with the impostor of the Gherkin, numbers what each Then receives: what the
        interface can't prove is then weighed with the scenario's values (ADR-0016).
        """
        proving = _Proving(request, step_dir, rev, impostor, judged)
        runs = self._interface_runs(proving)
        if isinstance(runs, _Rejection):
            return runs
        control_run = runs.pop(impostor.control)
        proofs = interface_proofs(judged.scenario_ids, control_run, runs, request.oracle.driver)
        control_cases = {} if isinstance(control_run, str) else control_run
        modes = {mode: {} if isinstance(run, str) else run for mode, run in runs.items()}
        if impostor.gherkin is None or not control_cases:
            return _InterfaceRuns(proofs, control_cases, modes)
        facts = self._weigh_the_gherkin(proving, proofs, control_cases)
        if isinstance(facts, _Rejection):
            return facts
        weighed = {
            sid: weighed_proof(proof, facts.get(sid), control_cases.get(sid))
            for sid, proof in proofs.items()
        }
        return _InterfaceRuns(weighed, control_cases, modes, facts, proofs)

    def _interface_runs(
        self, proving: "_Proving"
    ) -> dict[str, Mapping[str, TestCaseResult] | str] | _Rejection:
        """The control, which traces and tells the Gherkin's impostor to count, and each mode."""
        impostor = proving.impostor
        ids = [_scenario_str(s) for s in proving.request.all_scenario_ids]
        runs: dict[str, Mapping[str, TestCaseResult] | str] = {}
        for mode in (impostor.control, *impostor.modes):
            control = mode == impostor.control
            told = _Told(mode, trace=control, gherkin={"mode": mode} if control else None)
            ran = self._impostor_run(proving, proving.evidence("interfaz", mode), told)
            if isinstance(ran, _Rejection):
                return ran
            runs[mode] = self._interface_results(proving.request, ran, ids)
        return runs

    def _weigh_the_gherkin(
        self,
        proving: "_Proving",
        proofs: Mapping[str, InterfaceProof],
        control: Mapping[str, TestCaseResult],
    ) -> dict[str, GherkinFacts] | _Rejection:
        """Change each value the Then steps of an unproved test read from the Gherkin, alone and
        once per mode, each run over the tests with a value of its number; a second control of
        the same tests tells what changes by itself.

        A test with a value its Then never reads needs no run: that is a fact of its code.
        """
        ids = proving.judged.scenario_ids
        facts = {sid: static_facts(control[sid]) for sid in ids if sid in control}
        targets = _gherkin_targets(facts, proofs, control)
        if not targets:
            return facts
        face = proving.impostor
        groups = value_groups({sid: to_change(control[sid]) for sid in targets})
        ran = self._value_runs(
            proving, "gherkin", groups, {"mode": face.control}, _Changes(face.modes)
        )
        if isinstance(ran, _Rejection):
            return ran
        for sid in targets:
            facts[sid] = gherkin_facts(
                control[sid],
                {n: run.get(sid) for n, run in ran.again.items()},
                {key: run.get(sid) for key, run in ran.changed.items()},
                face.modes,
                proving.request.oracle.driver,
            )
        return facts

    def _gherkin_run(
        self,
        proving: "_Proving",
        run_dir: Path,
        gherkin: Mapping[str, object],
        targets: Sequence[str],
    ) -> Mapping[str, TestCaseResult] | _Rejection:
        """One run of `targets` alone, with the interface in control, tracing, and the Gherkin
        told `gherkin`; a run that told nothing counts for none of them."""
        told = _Told(proving.impostor.control, trace=True, gherkin=gherkin, targets=targets)
        ran = self._impostor_run(proving, run_dir, told)
        if isinstance(ran, _Rejection):
            return ran
        results = self._interface_results(proving.request, ran, targets)
        return {} if isinstance(results, str) else results

    def _impostor_run(
        self, proving: "_Proving", run_dir: Path, told: "_Told"
    ) -> "_Ran | _Rejection":
        """Run the acceptance in a clean clone of the candidate, with the impostors told `told`."""
        request, impostor = proving.request, proving.impostor
        run_dir.mkdir()
        with verification_tree(self.vcs, proving.rev, request.project_root) as clone:
            stubs = self._stubs_at(clone, request, proving.judged.stubs_at)
            face = {
                "mode": told.mode,
                "writable": [str(clone / root.strip("/")) for root in request.oracle.writable],
                "driver": [str(clone / root.strip("/")) for root in request.oracle.driver],
                "steps": list(ALTERED_STEPS),
                "stubs": {str(clone / rel): lines for rel, lines in proving.judged.told(stubs)},
                "trace": told.trace,
                "root": str(clone),
            }
            env = {impostor.variable: json.dumps(face), **_targets_env(request, told.targets)}
            if told.gherkin is not None and impostor.gherkin is not None:
                env[impostor.gherkin] = json.dumps(told.gherkin)
            command, output, tampered = self._run_acceptance_suite(
                request, run_dir / "acceptance.xml", clone, env
            )
        broken = self._after_run(request, run_dir, (command, output, tampered))
        if broken is not None:
            return broken
        return _Ran(run_dir, output, told.mode)

    def _after_run(
        self,
        request: CheckRedRequest,
        run_dir: Path,
        ran: tuple[Sequence[str], CommandOutput, Sequence[str]],
    ) -> _Rejection | None:
        """Keep a run of the impostors' log, and say if it tampered or changed the environment.

        `ran` is what `_run_acceptance_suite` gave: the command, its output and what it changed.
        """
        command, output, tampered = ran
        save_output(run_dir / "acceptance.log", command, output)
        if tampered:
            return _Rejection("L0-estado", describe_tampering(tampered))
        env_problem = self.environment.ensure(request.run_id)
        if env_problem:
            return _Rejection("L0-entorno", env_problem)
        return None

    def _interface_results(
        self, request: CheckRedRequest, ran: "_Ran", ids: Sequence[str]
    ) -> Mapping[str, TestCaseResult] | str:
        """What one run of the impostor reported of each of `ids`, or why it told nothing."""
        junit = self.reader.read(ran.run_dir / "acceptance.xml")
        execution = Execution.of(ran.output, request.acceptance_timeout_s)
        trusted = trust(junit, execution, request.acceptance_failure_exit_codes)
        mode = ran.mode
        if isinstance(trusted, Crashed):
            return f"la aceptación con el modo {mode} del impostor no dejó un informe válido: " + (
                trusted.reason
            )
        try:
            return map_test_cases_to_scenarios(
                trusted.cases, list(ids), request.link, request.scenario_files
            )
        except DriverError as exc:
            return f"la aceptación con el modo {mode} del impostor no se pudo emparejar: {exc}"

    def _impersonate(
        self, clone: Path, oracle: RedOracle, pattern: str, replacement: str | None
    ) -> int:
        """Replace the stubs in the code the agent may write, never in the driver.

        Return how many lines matched; with no replacement, only count them.
        """
        total = 0
        for path, _ in _writable_files(clone, oracle):
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            changed, count = impostor_source(text, pattern, replacement or "")
            total += count
            if count and replacement is not None:
                path.write_text(changed, encoding="utf-8")
        return total

    def _stubs_at(
        self, clone: Path, request: CheckRedRequest, constant: StubConstant | None
    ) -> dict[str, list[int]]:
        """Put the stubs at `constant`, and say which lines they are, by path in the project."""
        if constant is None or request.impostors is None:
            return {}
        pattern = request.impostors.pattern
        found: dict[str, list[int]] = {}
        for path, rel in _writable_files(clone, request.oracle):
            try:
                lines = stub_lines(path.read_text(encoding="utf-8"), pattern)
            except UnicodeDecodeError:
                continue
            if lines:
                found[rel] = lines
        self._impersonate(clone, request.oracle, pattern, constant.code)
        return found

    def _impostor_results(
        self,
        request: CheckRedRequest,
        run_dir: Path,
        output: CommandOutput,
        ids: Sequence[ScenarioId | str],
    ) -> tuple[Mapping[str, TestCaseResult], str | None, str | None]:
        """What one run of a constant reported of `ids`, why it tells nothing, and a stub it
        kept."""
        junit = self.reader.read(run_dir / "acceptance.xml")
        cases = report_cases(junit)
        execution = Execution.of(output, request.acceptance_timeout_s)
        trusted = trust(junit, execution, request.acceptance_failure_exit_codes)
        crash = trusted.reason if isinstance(trusted, Crashed) else None
        if crash is not None:
            return {}, crash, None
        kept = impostor_problem(None, None, cases)
        try:
            mapped = map_test_cases_to_scenarios(
                cases, [_scenario_str(s) for s in ids], request.link, request.scenario_files
            )
        except DriverError as exc:
            return {}, str(exc), kept
        return mapped, None, kept

    def _run_acceptance_suite(
        self,
        request: CheckRedRequest,
        out_file: Path,
        tree: Path,
        extra_env: Mapping[str, str] | None = None,
    ) -> tuple[list[str], CommandOutput, list[str]]:
        cmd_args = fill_report_paths([(request.acceptance_run, out_file)])

        lictor_dir = request.project_root / ".lictor"
        snapshot = IntegritySnapshot(lictor_dir, request.project_root, self.vcs)
        env = {**ACCEPTANCE_ENV, **(extra_env or {})}
        output = self.environment.run(cmd_args, tree, request.acceptance_timeout_s, env)
        snapshot.verify_and_restore()
        phase = red_check_phase(out_file.parent.name, self._step_name)
        self._runs.append((phase, output.duration_ms))
        return cmd_args, output, snapshot.changes

    def _timing(self) -> dict[str, object]:
        """How long the red check has taken so far, and each of its phases."""
        elapsed = self.clock.now() - self._started
        return red_check_timing(self._runs, int(elapsed.total_seconds() * 1000))

    def _reject_or_raise(
        self,
        request: CheckRedRequest,
        step_dir: Path,
        rejection: _Rejection,
    ) -> CheckRedResult:
        """Give a fresh driver another try, or stop: nobody can fix a sealed or exhausted one."""
        exhausted = request.driver_attempts >= request.max_driver_attempts
        final = not request.driver_fresh or exhausted
        result = self._reject(request, step_dir, rejection, final=final)
        if not request.driver_fresh:
            raise DriverError(f"El driver sellado no es válido.\n{result.last_error}")
        if exhausted:
            current = DriverRejection(
                request.driver_attempts,
                rejection.kind,
                rejection.controls,
                rejection_note(request.conflict),
            )
            raise DriverExhaustedError(
                driver_exhausted_reason(
                    request.driver_attempts,
                    (*request.earlier_rejections, current),
                    result.last_error or rejection.reason,
                ),
                rejection.kind,
            )
        return result

    def _reject(
        self,
        request: CheckRedRequest,
        step_dir: Path,
        rejection: _Rejection,
        *,
        final: bool = False,
    ) -> CheckRedResult:
        """Leave the reason for the next attempt, in the journal and in full in `runs/`."""
        all_cases = rejection.cases if rejection.all_cases is None else rejection.all_cases
        error_path = step_dir / "error.txt"
        write_text(
            error_path,
            render_full_error("red_check", rejection.reason, all_cases, rejection.output),
        )
        condensed = condense_error(
            failed_at=rejection.kind if rejection.kind in _OWN_GATES else "red_check",
            raw_error=rejection.reason,
            test_cases=rejection.cases,
            max_chars=request.error_max_chars,
        )
        # Only for an attempt that follows: the person reads the declaration in the reason.
        uncounted = None if final else uncounted_note(request.conflict)
        if uncounted is not None:
            condensed = f"{condensed}\n\n{uncounted}"
        self.event_log.append(
            new_event(
                self.clock,
                "lictor.driver.rejected.v1",
                request.run_id,
                data={
                    "attempt": request.driver_attempts,
                    "reason": rejection.kind,
                    "final": final,
                    "error": condensed,
                    "error_path": relative_to_project(error_path, request.project_root),
                    **self._timing(),
                    "evidence": step_evidence(step_dir, request.project_root),
                },
            )
        )
        return CheckRedResult(
            ok=False,
            last_error=condensed,
            failed_at=rejection.kind,
            rejection=DriverRejection(
                request.driver_attempts,
                rejection.kind,
                rejection.controls,
                rejection_note(request.conflict),
            ),
        )

    def _advance(
        self, request: CheckRedRequest, candidate: Candidate | None, registration: _Registration
    ) -> None:
        """Move the branch once: to the driver, and to what registers on top of it.

        A sealed driver was proved when it was sealed, so a new scenario its test now passes is a
        collateral green. Either way the commit changes no file and the next red check, on a resume
        too, tests it as a green.
        """
        target = candidate
        names = (*registration.reopened, *registration.collateral, *registration.already_met)
        if names:
            head = self.vcs.get_head_sha()
            base = candidate or Candidate(head, self.vcs.get_tree("HEAD"), head)
            trailers: dict[str, str | list[str]] = {"Scenario": list(names)}
            if registration.collateral or registration.already_met:
                trailers["Lictor-Collateral"] = base.sha
            if registration.already_met:
                trailers[PROOF_TRAILER] = INTERFACE_PROOF
            trailers["Lictor-Run"] = request.run_id
            registered = self.vcs.commit_tree(
                base.tree,
                message=registration_subject(names, registration.subject),
                trailers=trailers,
                parent=base.sha,
                empty=True,
            )
            target = Candidate(registered.sha, registered.tree, base.parent)
            for sid in registration.reopened:
                self._event(request, "lictor.scenario.reregistered.v1", sid, registered.sha)
            for sid in registration.collateral:
                self._event(
                    request, "lictor.scenario.green.v1", sid, registered.sha, collateral=True
                )
            for sid in registration.already_met:
                self._event(
                    request,
                    "lictor.scenario.green.v1",
                    sid,
                    registered.sha,
                    collateral=True,
                    proof="interface",
                )
        if target is not None:
            self.vcs.advance_head(target.sha, expected=target.parent)

    def _event(
        self, request: CheckRedRequest, kind: str, sid: str, commit: str, **data: object
    ) -> None:
        self.event_log.append(
            new_event(
                self.clock,
                kind,
                request.run_id,
                scenario_id=sid,
                data={"commit": commit, **data},
            )
        )

    def _seal(
        self,
        request: CheckRedRequest,
        tree: Path,
        candidate: Candidate | None,
        step_dir: Path,
        registration: _Registration,
    ) -> str:
        """Seal what was verified, not what the working tree holds now.

        The event says how many stubs the impostors replaced (none ran when it is 0) and which
        new scenarios the impostor of the interface proved the code already met.
        """
        seal_data = self.spec_source.write_seal(
            project_root=request.project_root,
            run_id=request.run_id,
            driver_paths=request.driver_paths,
            source_root=tree,
        )
        commit_sha = candidate.sha if candidate is not None else self.vcs.get_head_sha()

        event = new_event(
            self.clock,
            "lictor.driver.sealed.v1",
            request.run_id,
            data={
                "commit": commit_sha,
                "files": seal_data.get("files", {}),
                "stub_impostors": registration.stub_impostors,
                "stub_unchecked": list(registration.stub_unchecked),
                "unchecked_why": registration.unchecked_why,
                "retired": self._retired_by(request, commit_sha),
                "driver_exempt": [
                    c.id for c in request.controls if c.mode == "block" and not c.checks_driver
                ],
                "already_met": list(registration.already_met),
                "public_names": self._created_names(request, commit_sha, step_dir),
                **(
                    {"conflict": conflict_record(request.conflict)}
                    if request.conflict is not None and request.driver_fresh
                    else {}
                ),
                "evidence": step_evidence(step_dir, request.project_root),
                **self._timing(),
            },
        )
        self.event_log.append(event)
        return commit_sha

    def _created_names(
        self, request: CheckRedRequest, commit: str, step_dir: Path
    ) -> list[str] | None:
        """The public names the sealed driver created (S64), measured by the API control in a
        clean clone of its commit and of its parent; None without that control."""
        control = api_control(request.controls)
        if control is None:
            return None
        api = ApiBaseline(
            control.run, control.timeout_s, self.readers.api, files=("api.json", "api.log")
        )
        run_in = isolated_run_in(self.environment, self.vcs, request.project_root)
        parent, driver = (
            api.base(sha, self.vcs, request.project_root, run_in, step_dir / "api" / side).found
            for side, sha in (("padre", self.vcs.parent_of(commit)), ("driver", commit))
        )
        return created_names(parent, driver)


def _verdict_rejection(
    request: CheckRedRequest,
    verdict: RedVerdict,
    mapped: Mapping[str, TestCaseResult],
    all_cases: Sequence[TestCaseResult],
    output: str,
) -> _Rejection | None:
    """Say why the verdict rejects a driver its agent may still fix."""
    if not verdict.ok:
        reason = "\n".join(verdict.problems)
        # A step with no definition hides what the impostors would judge: it goes first.
        kind: RejectionKind = "paso_sin_definir" if verdict.undefined else "regla_del_rojo"
        return _Rejection(kind, reason, verdict.cases, all_cases, output)
    return None


def _without_stubs(registration: _Registration) -> _Rejection | None:
    """With no stub to replace, the impostors can't run: say so of a test that fails by one."""
    kept = [
        sid
        for sid in registration.new_pending
        if registration.pending_kinds.get(sid) == NOT_IMPLEMENTED
    ]
    if not kept:
        return None
    return _Rejection(
        "impostor",
        f"Los tests de {', '.join(kept)} fallan por NotImplementedError, pero no hay ningún stub "
        "que sustituir: escribe cada `raise NotImplementedError` en una sola línea",
    )


def _respecified_reason(scenarios: Sequence[str]) -> str:
    names = ", ".join(scenarios)
    ids = " ".join(scenarios)
    return (
        f"La especificación de {names} cambió y su test pasa con un driver nuevo: nada distingue "
        "una implementación que ya cumple la nueva de un test que no detecta el cambio. Si la "
        f"implementación ya la cumple, regístralos tú y relanza: `lictor register {ids}`. "
        "Si no, su test no detecta el cambio: corrígelo."
    )


@dataclass(frozen=True)
class _UnprovedText:
    """What a rejection for unproved tests says: to the agent (`lines`), and to the person once
    no retry is left (`note`, why the impostor couldn't judge some, and `hint`, what to do)."""

    lines: tuple[str, ...]
    note: tuple[str, ...]
    hint: str
    final: bool  # no retry of the driver changes what the impostor can tell


def _unproved_text(
    request: CheckRedRequest,
    unproven: Mapping[str, TestCaseResult],
    failed: Sequence[str],
    proofs: Mapping[str, InterfaceProof] | None,
) -> _UnprovedText:
    ids = " ".join(failed)
    if proofs is None:
        lines = tuple(without_impostor_reason(sid, unproven[sid].name) for sid in failed)
        return _UnprovedText(lines, (), _REGISTER_HINT.format(ids=ids), final=False)
    judged = {sid: proofs[sid] for sid in failed}
    lines = tuple(
        unproved_reason(sid, unproven[sid].name, proof, request.oracle.writable)
        for sid, proof in judged.items()
    )
    final = not any(proof.fixable for proof in judged.values())
    hint = _person_hint(judged, ids, final=final)
    return _UnprovedText(lines, tuple(person_notes(judged)), hint, final)


def _person_hint(judged: Mapping[str, InterfaceProof], ids: str, *, final: bool) -> str:
    """What the person reads last: to register what the code already met, unless some test only
    proved it reads its scenario's value, which a test comparing it with a Given's looks like."""
    if unreadable(judged):
        return f"{_NO_RETRY} {_READ_THEM_HINT}" if final else _READ_THEM_HINT
    return (_UNDECIDED_HINT if final else _REGISTER_HINT).format(ids=ids)


def _targets_env(request: CheckRedRequest, targets: Sequence[str] | None) -> dict[str, str]:
    """The variable that tells the profile's plugins which scenarios a run judges alone."""
    if targets is None or request.targets_variable is None:
        return {}
    return {request.targets_variable: json.dumps(list(targets))}


def _gherkin_targets(
    facts: Mapping[str, GherkinFacts],
    proofs: Mapping[str, InterfaceProof],
    control: Mapping[str, TestCaseResult],
) -> list[str]:
    """The tests the scenario's values can still decide: unproved, every value read in their code,
    and some value the impostor of the Gherkin can change."""
    return [
        sid
        for sid, fact in facts.items()
        if weighs_the_gherkin(proofs[sid]) and not fact.unread and to_change(control[sid])
    ]


def _scenario_str(sid: ScenarioId | str) -> str:
    return str(sid.value if isinstance(sid, ScenarioId) else sid)


def _writable_files(tree: Path, oracle: RedOracle) -> list[tuple[Path, str]]:
    """The files the agent may write, outside the driver, with their path in the project."""
    found: list[tuple[Path, str]] = []
    for root in oracle.writable:
        for path in sorted((tree / root).rglob("*")):
            rel = path.relative_to(tree).as_posix()
            if path.is_file() and not path.is_symlink() and not _inside(rel, oracle.driver):
                found.append((path, rel))
    return found


def _inside(path: str, roots: Sequence[str]) -> bool:
    return any(path == r.strip("/") or path.startswith(f"{r.strip('/')}/") for r in roots)


# The rejections the controls' failures join: what the agent can fix in the same retry (I6).
_JOINED: tuple[RejectionKind, ...] = ("impostor",)


def _joined(first: _Rejection | None, second: _Rejection | None) -> _Rejection | None:
    """One rejection with both reasons; a tampering or a changed environment stands alone."""
    if first is None or second is None:
        return first or second
    if second.kind not in ("control",):
        return second
    controls = (*first.controls, *(c for c in second.controls if c not in first.controls))
    return replace(first, reason=f"{first.reason}\n\n{second.reason}", controls=controls)


def _marked(mapped: Mapping[str, TestCaseResult], pending: Sequence[str]) -> dict[str, bool]:
    """Whether each pending test's red carried the stub's mark: it reached a stub (ADR-0021)."""
    return {sid: carries_mark(mapped[sid]) for sid in pending}
