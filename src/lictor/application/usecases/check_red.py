"""CheckRed use case for verifying acceptance test driver against red rule."""

import functools
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Final, Literal, get_args

from lictor.application.api_baseline import ApiBaseline, api_control
from lictor.application.batches import RedBatches
from lictor.application.clean_turns import verification_clone
from lictor.application.entry_check import EntryCheck, Observation, observes
from lictor.application.events import new_event
from lictor.application.integrity import IntegritySnapshot, describe_tampering
from lictor.application.interface_check import (
    AcceptanceSetup,
    BatchItem,
    BatchPlan,
    Changes,
    InterfaceCheck,
    InterfaceRuns,
    Proving,
    RunBroken,
    RunFacts,
    SuiteRun,
    ToProve,
    inside,
    scenario_str,
    targets_env,
    writable_files,
)
from lictor.application.ports import AuditSink, ReportReader, ReportReaders, SpecSource, Vcs
from lictor.application.run_files import (
    DRIVER_OWNER,
    attempt_prefix,
    clone_roots,
    describe_crash,
    format_output,
    new_step_dir,
    relative_to_project,
    save_output,
    scratch_roots,
    step_evidence,
    verification_tree,
    write_text,
)
from lictor.application.spec_history import SpecHistory
from lictor.application.usecases.check_project import CheckProject, CheckProjectRequest
from lictor.application.usecases.verify_attempt import isolated_run_in
from lictor.application.verification_env import EnvironmentRunner, VerificationEnvironment
from lictor.application.waited_run import WaitedRun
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
    service_unjudged_reason,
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
from lictor.domain.driver_head import HEAD_GREENS_BROKEN
from lictor.domain.driver_measures import (
    ENTRY_RUN,
    DeclaredMeasure,
    DriverMeasures,
    interface_measures,
    last_red_ms,
    measures_record,
    red_check_phase,
    red_check_timing,
    red_measures,
    stub_measures,
    variant_word,
)
from lictor.domain.driver_rejections import (
    DriverRejection,
    accepted_before,
    driver_exhausted_reason,
)
from lictor.domain.driver_repair import repair_measure
from lictor.domain.driver_verdict import (
    BASIC_IMPOSTOR,
    ENTRY_POINT,
    INTERFACE_FIXABLE,
    KEPT_STUB,
    NO_INTERFACE_IMPOSTOR,
    PROVED,
    RED,
    RED_RULE,
    RESPECIFIED,
    STUB_IMPOSTOR,
    STUB_UNCHECKED,
    UNDEFINED_STEP,
    DriverJudgement,
    WholeProblem,
    interface_final,
    judged,
    judgement_text,
    next_step,
    sealed_unproved_kind,
    to_assert_text,
    verdict_of,
)
from lictor.domain.entry_points import EntryOutcome, EntryPoint, entries_record
from lictor.domain.entry_texts import entry_text
from lictor.domain.errors import AmbiguousMappingError, DriverError, DriverExhaustedError
from lictor.domain.external_service import (
    EXTERNAL_SERVICE,
    ExternalPause,
    ExternalServiceDownError,
    Unanswered,
    answering,
    settle,
)
from lictor.domain.failure_sign import failure_sign, same_under_every_constant
from lictor.domain.given_effect import GivenFacts, given_facts, given_targets
from lictor.domain.green_origin import met_before_run
from lictor.domain.head_controls import (
    driver_control_problem,
    driver_controls,
)
from lictor.domain.interface_proof import (
    InterfaceImpostor,
    InterfaceProof,
    naming,
    person_notes,
    unproved_reason,
    without_impostor_reason,
)
from lictor.domain.model import Candidate, CommandOutput, ScenarioId, TestCaseResult
from lictor.domain.person_tests import WaitedProof, WaitingTest, WaitRules
from lictor.domain.red_batches import Endings, with_control
from lictor.domain.reports import JUnitReport
from lictor.domain.results import verification_duration
from lictor.domain.rewritten import DRIVER_COMMIT_MESSAGE
from lictor.domain.rules import (
    MAPPING_UNJUDGED_NOTE,
    NOT_IMPLEMENTED,
    RETIRED_TRAILER,
    Impostors,
    MapLink,
    RedOracle,
    RedVerdict,
    ScenarioClass,
    StubConstant,
    condense_error,
    describe_suppressions,
    impostor_problem,
    judge_red,
    map_test_cases_to_scenarios,
    mapping_failure_reason,
    path_within,
    present_scenarios,
    reason_room,
    registration_subject,
    render_full_error,
    suppression_matches,
    unmapped_cases,
)
from lictor.domain.services import (
    ServiceDown,
    ServiceUse,
    external_ids,
    merge_uses,
    service_down_on_driver,
    service_uses_record,
)
from lictor.domain.stub_proof import (
    STUB_LIMITS_NOTE,
    StubProof,
    apart_from_the_suite,
    caught,
    stub_proof,
    stub_reason,
    stub_verdict,
)
from lictor.domain.value_runs import value_groups
from lictor.domain.verdicts import Crashed, Execution, report_cases, trust
from lictor.domain.waited_proof import WaitedRequest

PROOF_TRAILER = "Lictor-Proof"
INTERFACE_PROOF = "interfaz"  # the trailer's value: the impostor of the interface proved it

# The first constant's run over the new tests alone, which the others compare with (0.29.0).
_WITNESS_RUN = "impostor-1-solos"
# The first constant again, the control of a batch of the rest (0.38.2, D1): never counted.
_BATCH_CONTROL = "impostor-1-lote"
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
    "control",
    "escenarios",  # no problem of the whole driver: some tests keep it from the seal (0.33.0)
    "servicio",  # a service the acceptance needs didn't start or died: the red told nothing (D7)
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
    # The tree the call repaired (0.33.0); None if it started from HEAD. Only measured.
    repair_from: str | None = None
    # HEAD's fresh driver judged as it is, with no agent call before it (attempt 0, 0.36.0): a
    # green that fails is HEAD's, and stops the run as with a sealed driver.
    from_head: bool = False
    # What is due when the driver's commit passes its controls: the greens (ADR-0026).
    waits: WaitRules | None = None
    # The person's tests that wait, as the controls on HEAD found them before the run (ADR-0026):
    # what registers without an agent and one of them waits for runs them again first.
    person_waits: Sequence[WaitingTest] = ()
    # A driver run as sealed has its seal; with nothing pending it is HEAD's, maybe with none
    # (0.36.0), and its stop says so.
    sealed: bool = True
    # The services the acceptance needs (0.38.1).
    acceptance_needs: Sequence[str] = ()
    # What the last pause for a service Lictor doesn't start left, if it was over this driver.
    unanswered: Unanswered | None = None
    # The project's entry points: a fresh driver's steps enter through the one they name
    # (0.39.0, ADR-0029).
    entry_points: Sequence[EntryPoint] = ()

    @property
    def setup(self) -> AcceptanceSetup:
        """How the acceptance runs and is read, as every run of the red check shares it."""
        return AcceptanceSetup(
            project_root=self.project_root,
            run_id=self.run_id,
            acceptance_run=self.acceptance_run,
            acceptance_timeout_s=self.acceptance_timeout_s,
            acceptance_failure_exit_codes=self.acceptance_failure_exit_codes,
            scenario_files=self.scenario_files,
            oracle=self.oracle,
            link=self.link,
            impostors=self.impostors,
            targets_variable=self.targets_variable,
            acceptance_needs=self.acceptance_needs,
        )

    @property
    def candidate_tree(self) -> str:
        """The tree of the driver an agent wrote, "" when HEAD's is judged: nobody pays then."""
        return self.tree or "" if self.driver_fresh and not self.from_head else ""

    @property
    def scenario_ids(self) -> list[str]:
        """Every scenario of the specification, by its ID."""
        return [scenario_str(sid) for sid in self.all_scenario_ids]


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
    # The reason unbounded, for `runs/`, when `reason` was already bounded for the next prompt.
    full: str | None = None
    # It came from the second run of a person's tests (ADR-0026), not from the driver's own.
    second_run: bool = False


def _sealed_headline(rejection: _Rejection, *, sealed: bool = True) -> str:
    """What stops a sealed driver's red check: the driver, or a person's test run again with
    the candidates due, which changed what no command may (M6 of the review of 0.34.0 B). With
    nothing pending and no seal, HEAD's driver: a green that fails there, or the driver itself."""
    if not rejection.second_run and not sealed:
        # Nothing pending, so no new test: what breaks the red's rule is a green.
        if rejection.kind in ("regla_del_rojo", "escenarios"):
            return "Un verde no pasa en HEAD."
        return "El driver de HEAD no es válido."
    if not rejection.second_run:
        return "El driver sellado no es válido."
    return (
        "La segunda pasada de los controles, que vuelve a correr los tests de la persona antes "
        "de dar un verde sin su implementador, cambió lo que ninguna orden puede cambiar; no es "
        "el driver: mira esos tests."
    )


def _mapping_rejection(
    request: CheckRedRequest, reason: str, cases: Sequence[TestCaseResult], output: str
) -> _Rejection:
    """The red check's `mapeo`. No test of a fresh driver was judged yet: a stub's
    `not_implemented` is the red it should have, and listing it as what failed pushes the repair
    to undo it (P-A3 of the 0.33.0 pass), so it goes only to `runs/`. Any other failure stays:
    a panic or a compile error that cut the run is often why nothing mapped. A sealed driver's
    goes to a person, who reads them all."""
    if not request.driver_fresh:
        return _Rejection("mapeo", reason, cases, output=output)
    told = tuple(case for case in cases if case.failure_kind != NOT_IMPLEMENTED)
    return _Rejection(
        "mapeo", f"{reason}\n\n{MAPPING_UNJUDGED_NOTE}", told, all_cases=cases, output=output
    )


@dataclass
class _Judging:
    """What the red check found of each test of a fresh driver, phase after phase (0.33.0).

    Only kinds and facts: the texts the agent and the person read are rebuilt from them. Each
    phase adds what it found; `judged` keeps the worst of each test.
    """

    kinds: list[tuple[str, str]] = field(default_factory=list)
    # Each test's problems, with their facts: every one the agent can fix goes in one rejection.
    causes: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    cases: list[TestCaseResult] = field(default_factory=list)  # what the red rule showed failing
    notes: list[str] = field(default_factory=list)  # told after the tests, for the next attempt
    outputs: list[str] = field(default_factory=list)  # of the runs that told nothing, for `runs/`
    person: list[str] = field(default_factory=list)  # why the interface couldn't judge some

    def add(
        self, sid: str, kind: str, detail: str = "", case: TestCaseResult | None = None
    ) -> None:
        self.kinds.append((sid, kind))
        found = self.causes.setdefault(sid, [])
        if verdict_of(kind) in ("to_fix", "to_assert") and (kind, detail) not in found:
            found.append((kind, detail))
        if case is not None:
            self.cases.append(case)

    def overrule(self, sid: str, kind: str, detail: str) -> None:
        """A problem the agent can fix in a test a person was to decide: it takes the place of
        that decision, since nobody is asked about a test that is to be written again."""
        self.kinds = [(s, k) for s, k in self.kinds if s != sid or verdict_of(k) != "to_assert"]
        self.causes[sid] = [c for c in self.causes.get(sid, []) if verdict_of(c[0]) == "to_fix"]
        self.add(sid, kind, detail)

    def to_fix(self, sid: str) -> bool:
        """Whether something found of it so far is the agent's to fix."""
        return any(s == sid and verdict_of(kind) == "to_fix" for s, kind in self.kinds)

    def judgement(self, whole: "_Rejection | None" = None) -> DriverJudgement:
        problems = [WholeProblem(whole.kind, whole.reason)] if whole is not None else []
        return judged(self.kinds, problems)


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
    red_signs: Mapping[str, str] = field(default_factory=dict)  # by pending test (S69)
    stub_impostors: int | None = None  # stubs the impostors replaced; None if they didn't run
    # Accepted without a proof: the interface found nothing it could alter (ADR-0012), or the
    # driver's constants couldn't say whether a test reached a stub (ADR-0021).
    stub_unchecked: tuple[str, ...] = ()
    unchecked_why: str = ""  # "interfaz", "sin_stub" or "sin_marca": the person reads why
    measures: DriverMeasures | None = None  # what the stricter rules would say; a fresh driver's
    # The second run of the blocking controls before registering (ADR-0026): what it held stays
    # pending, out of the names above.
    waited: WaitedProof | None = None
    # The reopened scenarios whose tests nothing registers yet: pending, or passing with a fresh
    # driver. Their entry points are observed as a new one's (ADR-0029).
    reentered: tuple[str, ...] = ()
    # What each test in play showed of the entry points; None with nothing to observe.
    entries: Mapping[str, EntryOutcome] | None = None
    # Whether anything can observe them: what isn't observed waits for the run's end only then.
    entries_awaited: bool = True
    # The cases of that observation, which is the Given values' control too.
    entry_control: Mapping[str, TestCaseResult] | None = None
    # What each phase said of each test, shared by every copy `replace` makes.
    judging: _Judging = field(default_factory=_Judging)

    @property
    def subject(self) -> str:
        if self.already_met and not (self.reopened or self.collateral):
            return "ya se cumplía"
        if not self.reopened:
            return "verde colateral"
        if not self.collateral:
            return "volver a registrar sin agente"
        return "registrar sin agente"


@dataclass
class _DeclaredRuns:
    """What each variant of the driver's own constants reported (None: it told nothing), and why
    the ones that told nothing didn't, with their output (ADR-0021)."""

    reported: list[Mapping[str, TestCaseResult] | None] = field(default_factory=list)
    unjudged: list[str] = field(default_factory=list)
    outputs: list[str] = field(default_factory=list)
    # The signature of each failed test in each variant that reported (S69).
    signs: list[Mapping[str, str]] = field(default_factory=list)

    def facts(self, sid: str) -> list[VariantFact | None]:
        """What each variant said of one scenario's test."""
        return [None if run is None else variant_fact(run.get(sid)) for run in self.reported]


def _test_lines(
    registration: _Registration,
    outcomes: Mapping[str, BasicOutcome],
    ran: _DeclaredRuns,
    writable: Sequence[str],
) -> dict[str, str]:
    """A line per rejected test: none may let the driver be sealed silently. With no variant that
    ran, what failed is the variants, said apart, not each test (V1 of Fable's second look)."""
    ran_some = any(run is not None for run in ran.reported)
    return {
        sid: basic_reason(sid, registration.pending_names.get(sid, sid), outcome, writable)
        for sid, outcome in outcomes.items()
        if outcome in ("sobrevive", "sigue_sin_implementar")
        or (outcome == "sin_juzgar" and ran_some)
    }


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
        same = same_under_every_constant(_new_red_signs(registration), ran.signs)
        measures = replace(measures, declared=declared, same_as_red=same)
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


def _new_red_signs(registration: _Registration) -> dict[str, str]:
    """The red's signature of each new pending test, which the constants ran over."""
    new = set(registration.new_pending)
    return {sid: sign for sid, sign in registration.red_signs.items() if sid in new}


def _cases_of(
    mapped: Mapping[str, TestCaseResult], ids: Sequence[str]
) -> dict[str, TestCaseResult]:
    """The cases of `ids` the report has."""
    return {sid: mapped[sid] for sid in ids if sid in mapped}


def _set_declared_variant(clone: Path, oracle: RedOracle, variant: int) -> None:
    """Every declared stub of the code the agent may write, in `clone`, at its constant
    `variant`."""
    for path, _ in writable_files(clone, oracle):
        try:
            # Each line keeps its own end: `\r\n` stays as it was written.
            text = path.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            continue
        changed, count = declared_variant(text, variant)
        if count:
            path.write_bytes(changed.encode("utf-8"))


def _signs(
    results: Mapping[str, TestCaseResult],
    tree: Path,
    project_root: Path,
    moved: Sequence[tuple[str, str]] = (),
) -> dict[str, str]:
    """The signature of each test that failed in a run over the clean clone `tree` (S69), its own
    `TMPDIR`, if any, given back as the root a run in serial sees (D6)."""
    roots, scratch = clone_roots(tree), scratch_roots(project_root)
    return {
        sid: sign
        for sid, case in results.items()
        if (sign := failure_sign(case, roots, scratch, moved))
    }


# One run with the stubs at a constant: what it reported, why it told nothing, and each failed
# test's signature; or the rejection of a stub it kept, which stops the phase.
_ConstantRun = tuple[Mapping[str, TestCaseResult], str | None, dict[str, str]]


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
    # Passing tests no retry can prove (0.33.0): sealed without them, for a person to decide.
    to_assert: tuple[str, ...] = ()
    # The signature of each pending test's failure at the red (S69), where it has one.
    red_signs: dict[str, str] = field(default_factory=dict)
    # What the second run held of what would register without an agent, and why (ADR-0026).
    held: dict[str, str] = field(default_factory=dict)
    # How long the red's own whole run of the acceptance took, once sealed (0.38.0).
    red_ms: int | None = None
    # The pause for a service Lictor doesn't start that didn't answer (0.39.0): nothing of the
    # driver was judged, and no attempt of it is spent.
    external_pause: ExternalPause | None = None
    # The steps that name an entry point and weren't observed, by scenario and index: the end of
    # the run observes those of its greens (0.39.0).
    entries_untold: dict[str, list[int]] = field(default_factory=dict)


class CheckRed:
    """Use case to verify driver against red rule, seal, and commit."""

    def __init__(
        self,
        environment: VerificationEnvironment,
        readers: ReportReaders,
        vcs: Vcs,
        history: SpecHistory,
        audit: AuditSink,
        *,
        batches: RedBatches | None = None,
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
        # Whether this red check already recorded its measures (P-A4 of the 0.33.0 pass).
        self._measures_recorded = False
        # The signature of each failed test in each run with the stubs at a constant (S69).
        self._constant_signs: list[Mapping[str, str]] = []
        self._control_uses: tuple[ServiceUse, ...] = ()
        # The services Lictor doesn't start that this red check told of already (0.39.0).
        self._external: tuple[str, ...] = ()
        self._heard: tuple[str, ...] = ()  # those of them that answered some probe
        # How many of the impostors' runs go at once (0.38.2): the probe at the end shares it.
        self.interface = InterfaceCheck(
            environment, vcs, self.reader, on_run=self._ran, batches=batches
        )
        # Each scenario's test as this red check's red run reported it: what a run of some tests
        # alone selects them by (0.36.0).
        self._identities: dict[str, tuple[str, str]] = {}

    def _setup(self, request: CheckRedRequest) -> AcceptanceSetup:
        """How the acceptance runs, with the identity of each test the red run reported."""
        return replace(request.setup, identities=dict(self._identities))

    def execute(self, request: CheckRedRequest) -> CheckRedResult:
        """Run acceptance tests, check red rule, and seal driver if fresh and valid."""
        prefix = attempt_prefix(
            request.project_root, request.run_id, DRIVER_OWNER, request.driver_attempts
        )
        step_dir = new_step_dir(prefix.with_name(f"{prefix.name}-red"))
        self._runs = []
        self._started = self.clock.now()
        self._step_name = step_dir.name
        self._measures_recorded = False
        self._constant_signs = []
        self._identities = {}
        self.interface.crowded = []
        self.interface.service_uses = []
        self.interface.batch_facts = []
        self._control_uses = ()
        self._external = ()
        self._heard = ()
        try:
            return self._judge(request, step_dir)
        except ExternalServiceDownError as silent:
            return self._unanswered(request, step_dir, silent.downs)

    def _unanswered(
        self, request: CheckRedRequest, step_dir: Path, downs: Sequence[ServiceDown]
    ) -> CheckRedResult:
        """A service Lictor doesn't start didn't answer: a pause, or a driver attempt if the same
        driver already left it silent once (ADR-0031)."""
        used = merge_uses(self.interface.service_uses, self._control_uses)
        heard = (*self._heard, *answering(used))
        settled = settle(downs, request.candidate_tree, request.unanswered, heard)
        if isinstance(settled, ExternalPause):
            return CheckRedResult(ok=False, failed_at=EXTERNAL_SERVICE, external_pause=settled)
        return self._reject_or_raise(request, step_dir, _Rejection("servicio", settled))

    def _judge(self, request: CheckRedRequest, step_dir: Path) -> CheckRedResult:
        """The red check itself, over the driver's commit."""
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

            judged = self._before_the_seal(request, step_dir, rev, tree, registration)
            if isinstance(judged, CheckRedResult):
                return judged
            registration, judgement = judged
            commit_sha = (
                self._seal(request, tree, candidate, step_dir, registration)
                if request.driver_fresh
                else None
            )
            self._advance(request, candidate, registration)
            held = _held(registration)
            status = _without_to_assert(result.scenario_status, [*judgement.to_assert, *held])
            if not request.driver_fresh:
                checked = replace(result, scenario_status=status)
                self._checked(request, step_dir, checked, judgement.to_assert, registration)
        return replace(
            result,
            scenario_status=status,
            commit_sha=commit_sha,
            to_assert=judgement.to_assert,
            held=held,
            red_ms=last_red_ms(self._runs),
            entries_untold=_untold(registration),
        )

    def _before_the_seal(
        self,
        request: CheckRedRequest,
        step_dir: Path,
        rev: str,
        tree: Path,
        registration: _Registration,
    ) -> tuple[_Registration, DriverJudgement] | CheckRedResult:
        """Judge the driver beyond its red, then run again what a person's test waits for: only
        for a driver that will seal, since one rejected for its tests throws it away (M5)."""
        judged = self._judge_beyond_the_red(request, step_dir, rev, tree, registration)
        if isinstance(judged, CheckRedResult):
            return judged
        judgement = judged.judging.judgement()
        if _rejected_by_its_tests(request, judgement):
            return self._reject_judged(request, step_dir, judged, None)
        stopped, registration = self._waited(request, step_dir, rev, judged)
        if stopped is not None:
            return self._reject_judged(request, step_dir, registration, stopped)
        return registration, judgement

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
            rejection, registration = self._entries(request, step_dir, rev, registration)
        if rejection is None:
            rejection, registration = self._stub_impostors(
                request, step_dir, rev, tree, registration
            )
        if rejection is None:
            rejection, registration = self._interface_step(request, step_dir, rev, registration)
        for sid in registration.stub_unchecked:
            registration.judging.add(sid, STUB_UNCHECKED)
        if registration.measures is not None:
            self._measured(request, step_dir, registration.measures, registration.judging)
        if rejection is None:
            # Every reason the agent can fix, in one rejection: two attempts may be all it has.
            rejection = self._driver_controls(request, step_dir, rev)
        if rejection is not None:
            return self._reject_judged(request, step_dir, registration, rejection)
        return registration

    def _entries(
        self, request: CheckRedRequest, step_dir: Path, rev: str, registration: _Registration
    ) -> tuple[_Rejection | None, _Registration]:
        """Observe the entry points a fresh driver's tests go in through, and reject the ones
        that go in beneath the one their step names (ADR-0029).

        Before the stubs' impostors, so all the agent can fix goes in one rejection; its run is
        the Given values' control too. A sealed driver isn't judged again: what its pending
        tests name is left for the run's end to observe. Collaterals inherit. With no point in
        process, or a profile that can't observe, nothing runs, and which tests name a point
        outside is said all the same: the declaration alone tells it.
        """
        if not request.entry_points:
            return None, registration
        face = request.interface_impostor
        ids = (*registration.new_pending, *registration.unproven, *registration.reentered)
        steps = self.spec_source.steps(request.project_root / "features")
        check = EntryCheck(self.interface, steps, request.entry_points)
        if face is None or not observes(face, request.entry_points):
            blind = replace(registration, entries_awaited=False)
            return None, _with_entries(blind, check.judged(Observation(), ids), None)
        if not (request.driver_fresh and ids):
            return None, replace(registration, entries=check.judged(Observation(), ids))
        first = request.impostors.replacements[0] if request.impostors else None
        judged = ToProve(ids, stubs_at=first, wrap_stubs=True)
        proving = Proving(self._setup(request), request.scenario_ids, step_dir, rev, face, judged)
        ran = check.observe(proving, step_dir / ENTRY_RUN, ids)
        if isinstance(ran, RunBroken):
            return _broken(ran), registration
        if ran.untold:
            reason = f"La observación de los puntos de entrada no dio resultado: {ran.untold}"
            return _Rejection("impostor", reason), registration
        _judge_entries(registration.judging, ran.outcomes, request.entry_points)
        return None, _with_entries(registration, ran.outcomes, ran.control)

    def _waited(
        self, request: CheckRedRequest, step_dir: Path, rev: str, registration: _Registration
    ) -> tuple[_Rejection | None, _Registration]:
        """Run the blocking controls again for what registers without an agent and a person's
        test waits for (ADR-0026, point 3): those with `"driver": false` too, and with a sealed
        driver as well. What it holds stays pending; what its tests say never rejects the
        driver, so a failure the stubs cause only holds. A change of the state or of the
        environment rejects, as under any project command."""
        names = (*registration.reopened, *registration.collateral, *registration.already_met)
        if request.waits is None or not names:
            return None, registration
        outcome = WaitedRun(self.environment, self.readers, self.vcs, request.project_root).prove(
            WaitedRequest(
                run_id=request.run_id,
                rev=rev,
                candidates=names,
                controls=request.controls,
                rules=request.waits,
                evidence_dir=step_dir / "waited",
                waits=request.person_waits,
            )
        )
        # Before anything it says: a pass that rejects used its services too (0.38.3).
        self._control_uses = merge_uses(self._control_uses, outcome.services)
        if outcome.downs:
            raise ExternalServiceDownError(outcome.downs)
        if outcome.failed_at == "L0-estado":
            return _Rejection("L0-estado", outcome.reason, second_run=True), registration
        if outcome.failed_at is not None:
            return _Rejection("L0-entorno", outcome.reason, second_run=True), registration
        proof = outcome.proof
        if not proof.passes:
            return None, registration
        return None, replace(
            registration,
            reopened=_kept(registration.reopened, proof),
            collateral=_kept(registration.collateral, proof),
            already_met=_kept(registration.already_met, proof),
            waited=proof,
        )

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
            same = same_under_every_constant(_new_red_signs(registration), self._constant_signs)
            measures = replace(measures, stubs=found, apart=apart, same_as_red=same)
        registration = replace(
            registration,
            stub_impostors=stubs,
            measures=measures,
            stub_unchecked=unchecked,
            unchecked_why=UNCHECKED_BY_INTERFACE if unchecked else "",
        )
        rejected = self._stub_rejection(request, registration, proofs, interface)
        return self._with_givens(request, step_dir, rev, rejected, registration)

    def _with_givens(
        self,
        request: CheckRedRequest,
        step_dir: Path,
        rev: str,
        stub_rejected: bool,
        registration: _Registration,
    ) -> tuple[_Rejection | None, _Registration]:
        """Measure what each Given value reaches, once the stubs accept every test (S55)."""
        if stub_rejected or registration.measures is None:
            return None, registration
        given = self._given_effects(request, step_dir, rev, registration)
        if isinstance(given, _Rejection):
            return given, registration
        measures = replace(registration.measures, given=given)
        return None, replace(registration, measures=measures)

    def _given_effects(
        self, request: CheckRedRequest, step_dir: Path, rev: str, registration: _Registration
    ) -> dict[str, GivenFacts] | _Rejection | None:
        """Change each value a Given receives, alone, over the stubs at a no-op and with the
        interface tracing every call of the driver's, the stubs' among them (S55): a second
        control tells what changes by itself. The first is the run that observed the entry
        points, if one did. None without an impostor of the Gherkin."""
        face = request.interface_impostor
        if face is None or face.gherkin is None or request.impostors is None:
            return None
        ids = registration.new_pending
        judged = ToProve(ids, stubs_at=request.impostors.replacements[0], wrap_stubs=True)
        proving = Proving(self._setup(request), request.scenario_ids, step_dir, rev, face, judged)
        if registration.entry_control is not None:
            return self._weigh_givens(proving, _cases_of(registration.entry_control, ids))
        told = {"mode": face.control, "given": True}
        control = self.interface.gherkin_run(
            proving, proving.evidence("dado", face.control), told, ids
        )
        if isinstance(control, RunBroken):
            return _broken(control)
        return self._weigh_givens(proving, control)

    def _weigh_givens(
        self, proving: Proving, control: Mapping[str, TestCaseResult]
    ) -> dict[str, GivenFacts] | _Rejection:
        """One run per value, in the impostor's first mode (whether a call changes needs no
        second one), each over the tests with a value of its number, beside a second control."""
        targets = given_targets(control)
        groups = value_groups({sid: control[sid].given.alterable for sid in targets})
        told = {"mode": proving.impostor.control, "given": True}
        changes = Changes((proving.impostor.modes[0],), given=True, before=control)
        ran = self.interface.value_runs(proving, "dado", groups, told, changes)
        if isinstance(ran, RunBroken):
            return _broken(ran)
        return {
            sid: given_facts(
                case,
                {n: run.get(sid) for n, run in ran.again.items()},
                {n: run.get(sid) for (_, n), run in ran.changed.items()},
            )
            for sid, case in control.items()
        }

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
        with verification_clone(self.vcs, rev, request.project_root) as clone:
            result = CheckProject(
                EnvironmentRunner(self.environment), self.readers, self.environment, vcs=self.vcs
            ).execute(
                CheckProjectRequest(
                    project_root=request.project_root,
                    controls=controls,
                    control_ids=blocking,
                    clone=clone,
                    evidence_dir=evidence,
                    keep_going=True,
                    error_max_chars=request.error_max_chars,
                    # A `when_exists` the driver removed fails, as in an attempt: once sealed it
                    # would be skipped for good (Fable's M1 of the PR).
                    deleted=self._deleted_by_driver(request),
                    installed_plugins=self.environment.installed_plugins,
                    waits=request.waits,
                )
            )
        snapshot.verify_and_restore()
        self._control_uses = merge_uses(self._control_uses, result.services)
        self._runs.append(("controls", verification_duration(result.controls, None)))
        if snapshot.changes:
            return _Rejection("L0-estado", describe_tampering(snapshot.changes))
        env_problem = self.environment.ensure(request.run_id)
        if env_problem:
            return _Rejection("L0-entorno", env_problem)
        if result.external:
            raise ExternalServiceDownError(tuple(result.external.values()))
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
            mapped, problem, output, signs = ran
            runs.reported.append(mapped)
            if mapped is not None:
                runs.signs.append(signs)
            if problem is not None:
                runs.unjudged.append(problem)
                runs.outputs.append(output)
        return runs

    def _declared_rejection(
        self,
        request: CheckRedRequest,
        registration: _Registration,
        outcomes: Mapping[str, BasicOutcome],
        ran: "_DeclaredRuns",
    ) -> _Rejection | None:
        """Each test the basic rule rejected, with what to change; the driver whole only when no
        variant ran, since then what failed is the variants, not any test (V1)."""
        judging = registration.judging
        lines = _test_lines(registration, outcomes, ran, request.oracle.writable)
        for sid, line in lines.items():
            judging.add(sid, BASIC_IMPOSTOR, line)
        left_unjudged = "sin_juzgar" in outcomes.values()
        if left_unjudged and not lines:
            return _Rejection("impostor", "\n".join(ran.unjudged), output="\n".join(ran.outputs))
        if left_unjudged:
            judging.notes.extend(ran.unjudged)
            judging.outputs.extend(ran.outputs)
        survived = any(outcome == "sobrevive" for outcome in outcomes.values())
        if survived and request.driver_attempts >= request.max_driver_attempts:
            # Only what passes with every constant may be a right test of «there is a result».
            judging.notes.append(BASIC_LIMITS_NOTE)
        return None

    def _declared_in(
        self, request: CheckRedRequest, tree: Path
    ) -> tuple[list[DeclaredStub], list[str]]:
        """Every stub the code the agent may write declares, and what the driver wrote wrong.

        A line written wrong is the driver's only if it added it: one already in HEAD isn't.
        """
        added = set(self.vcs.added_lines(request.tree)) if request.tree is not None else set()
        stubs: list[DeclaredStub] = []
        problems: list[str] = []
        for path, rel in writable_files(tree, request.oracle):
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
        return any(inside(p, oracle.writable) and not inside(p, oracle.driver) for p in changed)

    def _declared_run(
        self, request: CheckRedRequest, step_dir: Path, rev: str, variant: int
    ) -> tuple[Mapping[str, TestCaseResult] | None, str | None, str, dict[str, str]] | _Rejection:
        """Run the acceptance with every stub at its constant `variant`, in a clean clone.

        Return what it reported of each scenario, or None and why it doesn't count, with its
        output and the signature of each failed test (S69). A tampering, a changed environment or
        an ambiguous mapping rejects the driver.
        """
        run_dir = step_dir / f"impostor-{variant + 1}"

        def prepare(clone: Path) -> Mapping[str, str]:
            _set_declared_variant(clone, request.oracle, variant)
            return {}

        # Never side by side: a variant has no control to read a batch against (D1).
        item = BatchItem(run_dir, prepare, functools.partial(self._declared_read, request, variant))
        ran = self.interface.run_alone(self._setup(request), rev, item)
        return _broken(ran) if isinstance(ran, RunBroken) else ran[0]

    def _declared_read(
        self, request: CheckRedRequest, variant: int, facts: RunFacts
    ) -> tuple[Mapping[str, TestCaseResult] | None, str | None, str, dict[str, str]] | _Rejection:
        """What one variant's run reported, as `_declared_run` gives it."""
        run_dir, ran, clone = facts.run_dir, facts.suite, facts.clone
        output = ran.told
        if output is None:
            # Not the stubs' form: a service the run needed wasn't there (D7).
            return None, service_unjudged_reason(variant, ran.untold or ""), "", {}
        raw_output = format_output(output)
        junit = self.reader.read(run_dir / "acceptance.xml")
        trusted = trust(
            junit,
            Execution.of(output, request.acceptance_timeout_s),
            request.acceptance_failure_exit_codes,
        )
        if isinstance(trusted, Crashed):
            # What the compiler said of a constant reaches the retry, as at the red.
            why = describe_crash(trusted.reason, raw_output)
            return None, unjudged_reason(variant, why), raw_output, {}
        ids = request.scenario_ids
        try:
            mapped = map_test_cases_to_scenarios(
                trusted.cases, ids, request.link, request.scenario_files
            )
        except AmbiguousMappingError as exc:
            # One variant reaching a subtest the other doesn't would seal it (G1): never let it.
            reason = ambiguous_variant_reason(variant, str(exc))
            # What failed under a constant is the impostor's work, not the problem (P-A3).
            return _Rejection("mapeo", reason, all_cases=trusted.cases, output=raw_output)
        except DriverError as exc:
            present = present_scenarios(trusted.cases, ids, request.link)
            why = mapping_failure_reason(str(exc), ids, present, sealed=False, output=raw_output)
            return None, unjudged_reason(variant, why), raw_output, {}
        return mapped, None, raw_output, _signs(mapped, clone, request.project_root, facts.moved)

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
                request, step_dir, rev, face, ToProve(to_interface, stubs_at=constants[0])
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
    ) -> bool:
        """Judge each test C rejected, with what the agent can change; whether there was any."""
        rejected = [
            sid
            for sid, proof in proofs.items()
            if stub_verdict(proof, interface.get(sid)) == "rechazado"
        ]
        for sid in rejected:
            reason = stub_reason(
                sid,
                registration.pending_names.get(sid, sid),
                proofs[sid],
                interface.get(sid),
                request.oracle.writable,
            )
            registration.judging.add(sid, STUB_IMPOSTOR, reason)
        if rejected and request.driver_attempts >= request.max_driver_attempts:
            registration.judging.notes.append(STUB_LIMITS_NOTE)
        return bool(rejected)

    def _interface_step(
        self,
        request: CheckRedRequest,
        step_dir: Path,
        rev: str,
        registration: _Registration,
    ) -> tuple[_Rejection | None, _Registration]:
        """Judge each new test that passes with the impostor of the interface, and measure them.

        What it proves the code already met; what it can't prove for good, or without one in the
        profile, no retry changes: a person decides it (`to_assert`). Only what writing the test
        again can prove is the agent's to fix.
        """
        unproven, judging = registration.unproven, registration.judging
        if not unproven:
            return None, registration
        impostor = request.interface_impostor
        if impostor is None:
            for sid, case in unproven.items():
                judging.add(sid, NO_INTERFACE_IMPOSTOR, without_impostor_reason(sid, case.name))
            return None, registration
        ran = self._prove_interface(request, step_dir, rev, impostor, ToProve(list(unproven)))
        if isinstance(ran, _Rejection):
            return ran, registration
        proofs = naming(ran.proofs, registration.entries or {}, request.entry_points)
        measures = registration.measures
        if measures is not None:
            found = interface_measures(
                ran.proofs, ran.control, ran.modes, ran.unweighed, ran.gherkin
            )
            measures = replace(measures, interface=found)
        external = external_ids(self.interface.service_uses)
        proved = _judge_proofs(judging, unproven, proofs, request.oracle.writable, external)
        return None, replace(registration, measures=measures, already_met=proved)

    def _measured(
        self, request: CheckRedRequest, step_dir: Path, measures: DriverMeasures, judging: _Judging
    ) -> None:
        """Record what the stricter rules would say of a fresh driver; they decide nothing yet.

        It names its step without hashing it: the rejection or the seal that follows still writes
        there, and hashes it then. It measures the attempt as a repair too (0.33.0): a blocking
        control that may still reject it judges the whole driver, never one test.
        """
        crowded = replace(measures, crowded=tuple(self.interface.crowded))
        self._record_measures(request, step_dir, measures_record(crowded), judging.judgement())

    def _record_measures(
        self,
        request: CheckRedRequest,
        step_dir: Path,
        measures: Mapping[str, object],
        judgement: DriverJudgement | None,
    ) -> None:
        """Append this red check's one `lictor.driver.measured.v1`."""
        self._measures_recorded = True
        self.event_log.append(
            new_event(
                self.clock,
                "lictor.driver.measured.v1",
                request.run_id,
                data={
                    "attempt": request.driver_attempts,
                    "step": relative_to_project(step_dir, request.project_root),
                    **measures,
                    "repair": self._repair(request, judgement),
                    **self._timing(),
                    **self._services(),
                    **self._external_record(),
                },
            )
        )

    def _external_record(self) -> dict[str, object]:
        """The services Lictor doesn't start this red check used so far (ADR-0031), whether an
        event told their uses already or not; nothing without one."""
        told = external_ids((*self.interface.service_uses, *self._control_uses))
        ids = list(dict.fromkeys((*self._external, *told)))
        return {"external": ids} if ids else {}

    def _services(self) -> dict[str, object]:
        """What the services of this red check did since its last event that told it, and forget
        it (0.38.3): the measures go before the controls and the second run, whose uses go with
        the event that closes the red, and no two events count one use twice. Nothing without a
        service, so a red with none records what it always did."""
        uses = merge_uses(self.interface.service_uses, self._control_uses)
        self._external = (*self._external, *external_ids(uses))
        self._heard = (*self._heard, *answering(uses))
        self.interface.service_uses = []
        self._control_uses = ()
        return {"services": service_uses_record(uses)} if uses else {}

    def _measure_cut_attempt(
        self, request: CheckRedRequest, step_dir: Path, judgement: DriverJudgement | None
    ) -> None:
        """Measure as a repair a fresh driver cut before its impostors measured anything else,
        before its rejection as any other attempt (P-A4 of the 0.33.0 pass): without it a repair
        rejected for `mapeo` would leave no trace of what it changed."""
        if request.driver_fresh and not self._measures_recorded:
            self._record_measures(request, step_dir, {}, judgement)

    def _repair(
        self, request: CheckRedRequest, judgement: DriverJudgement | None
    ) -> dict[str, object]:
        """What the attempt changed over what it started from, and what the last judged attempt
        accepted (an L0 rejection in between judged nothing, N5)."""
        before = accepted_before(request.earlier_rejections)
        changed = None
        if request.tree is not None:
            base = request.repair_from or self._whole_attempts_base(request)
            changed = len(self.vcs.changed_paths(base, request.tree))
        return repair_measure(request.repair_from, changed, before, judgement)

    def _whole_attempts_base(self, request: CheckRedRequest) -> str:
        """The tree a whole attempt started from: HEAD's, or its parent's when HEAD is already
        this attempt's driver commit, which a kill after it leaves (N6)."""
        if self.vcs.get_tree("HEAD") == request.tree and self._committed_by_this_run(request):
            return self.vcs.get_tree("HEAD^")
        return self.vcs.get_tree("HEAD")

    def _checked(
        self,
        request: CheckRedRequest,
        step_dir: Path,
        result: CheckRedResult,
        to_assert: Sequence[str],
        registration: _Registration,
    ) -> None:
        """Record a sealed driver that passed, so its evidence is in the journal like any other,
        with the tests it was sealed without that pass, which a person decides (0.33.0)."""
        waited = registration.waited
        self.event_log.append(
            new_event(
                self.clock,
                "lictor.driver.checked.v1",
                request.run_id,
                data={
                    "attempt": request.driver_attempts,
                    "scenario_status": dict(result.scenario_status),
                    "to_assert": list(to_assert),
                    "waited": waited.record() if waited else None,
                    **_entries_told(registration),
                    "evidence": step_evidence(step_dir, request.project_root),
                    **self._timing(),
                    **self._services(),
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
        ran = self.interface.run_suite(self._setup(request), out_file, tree)
        output = self._trusted_output(request, step_dir, ran)
        if isinstance(output, CheckRedResult):
            return output, None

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

        ids = request.scenario_ids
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
            rejection = _mapping_rejection(request, reason, cases, raw_output)
            return self._reject_or_raise(request, step_dir, rejection), None

        self._identities = {sid: (case.classname, case.name) for sid, case in mapped.items()}
        extra = unmapped_cases(cases, mapped)
        if request.driver_fresh and extra:
            names = ", ".join(case.name for case in extra)
            reason = f"El driver tiene tests que no son de ningún escenario: {names}"
            rejection = _Rejection("sin_escenario", reason, extra, output=raw_output)
            return self._reject_or_raise(request, step_dir, rejection), None

        # Git says what was green, and for which specification: the checkpoint has no say.
        classes = self.history.classify({sid: request.scenario_hashes.get(sid, "") for sid in ids})
        verdict, judging, whole = self._judge_red(request, mapped, classes)
        if whole is not None and request.from_head:
            whole = replace(whole, all_cases=cases, output=raw_output)
            stopped = self._reject(request, step_dir, whole, final=True)
            raise DriverError(f"{HEAD_GREENS_BROKEN}\n{stopped.last_error}")
        if whole is not None:
            whole = replace(whole, all_cases=cases, output=raw_output)
            rejected = _Registration(red_cases=tuple(cases), red_output=raw_output, judging=judging)
            return self._reject_judged(request, step_dir, rejected, whole), None
        new_pending = tuple(sid for sid in verdict.pending if classes[sid] == "new")
        red_signs = _signs(_cases_of(mapped, verdict.pending), tree, request.project_root)
        registration = _Registration(
            reopened=tuple(sid for sid in verdict.register if classes[sid] == "reopened"),
            collateral=tuple(sid for sid in verdict.register if classes[sid] == "new"),
            new_pending=new_pending,
            pending_kinds={sid: mapped[sid].failure_kind for sid in new_pending},
            pending_names={sid: mapped[sid].name for sid in new_pending},
            pending_marked=_marked(mapped, new_pending),
            unproven={sid: mapped[sid] for sid in verdict.unproven},
            reentered=_reentered(verdict, classes),
            red_cases=tuple(cases),
            red_output=raw_output,
            red_signs=red_signs,
            measures=DriverMeasures(red_measures(verdict.pending, mapped, request.oracle.driver))
            if request.driver_fresh
            else None,
            judging=judging,
        )
        scenario_status = {sid: "pending" if sid in verdict.pending else "green" for sid in ids}
        result = CheckRedResult(ok=True, scenario_status=scenario_status, red_signs=red_signs)
        return result, registration

    def _judge_red(
        self,
        request: CheckRedRequest,
        mapped: Mapping[str, TestCaseResult],
        classes: Mapping[str, ScenarioClass],
    ) -> tuple[RedVerdict, _Judging, _Rejection | None]:
        """Judge the red by class: a fresh driver test by test, a sealed one as a whole, with
        the tests its seal names as unproved (0.33.0)."""
        judging = _Judging()
        if request.driver_fresh:
            verdict = judge_red(mapped, classes, request.oracle, driver_fresh=True)
            return verdict, judging, _red_by_test(judging, verdict, mapped, classes)
        unproved = self.spec_source.read_seal_unproved(request.project_root)
        verdict = judge_red(mapped, classes, request.oracle, driver_fresh=False, unproved=unproved)
        # Those it was sealed without still pass: a person decides them, never this check.
        for sid in verdict.to_assert:
            judging.add(sid, sealed_unproved_kind(unproved.get(sid)))
        return verdict, judging, _verdict_rejection(verdict)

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
        stubs = self.interface.impersonate(tree, request.oracle, impostors.pattern, None)
        if stubs == 0:
            _without_stubs(registration)
            return None, 0, [], None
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
        The rest may run side by side (0.38.2), with the first constant again as their control.
        """
        runs: _StubRuns = []
        problems: list[str] = []
        first = impostors.replacements[0]
        ran = self._constant_run(request, step_dir / "impostor-1", rev, (impostors, first), None)
        if isinstance(ran, _Rejection):
            return ran, runs, None
        self._take_constant(first, ran, runs, problems)
        witness = self._first_reference(request, step_dir, rev, new_pending, ran)
        if isinstance(witness, _Rejection):
            return witness, runs, None
        targets, apart, reference = witness
        rest = self._rest_of_the_constants(
            request, step_dir, rev, (impostors, targets), (new_pending, reference)
        )
        if isinstance(rest, _Rejection):
            return rest, runs, apart
        for constant, result in zip(impostors.replacements[1:], rest, strict=False):
            if isinstance(result, _Rejection):
                return result, runs, apart
            self._take_constant(constant, result, runs, problems)
        if not runs:
            reason = "Ninguna ejecución con los stubs sustituidos dio resultado: " + "; ".join(
                problems
            )
            return _Rejection("impostor", reason), runs, apart
        return None, runs, apart

    def _take_constant(
        self, constant: StubConstant, ran: _ConstantRun, runs: _StubRuns, problems: list[str]
    ) -> None:
        """Note what one constant's run said, in the order serial runs them (main thread)."""
        results, problem, signs = ran
        if problem is not None:
            problems.append(f"con {constant.name}: {problem}")
        else:
            runs.append((constant.name, results))
            self._constant_signs.append(signs)

    def _first_reference(
        self,
        request: CheckRedRequest,
        step_dir: Path,
        rev: str,
        new_pending: Sequence[str],
        first: _ConstantRun,
    ) -> tuple[tuple[str, ...] | None, tuple[str, ...] | None, Endings | None] | _Rejection:
        """The witness, after a first constant that told something, and what the control of a
        batch of the rest is to end as: the witness alone over the tests the rest run alone, or
        the first constant whole (D1). None when nothing ran alone to compare with."""
        results, problem, _ = first
        if problem is not None:
            # A first run that told nothing has nothing to compare: the rest run whole.
            return None, None, None
        witness = self._witness(request, step_dir, rev, new_pending, results)
        if isinstance(witness, _Rejection):
            return witness
        targets, apart, alone = witness
        reference = alone if targets is not None else results
        driver = request.oracle.driver
        return targets, apart, {sid: caught(reference.get(sid), driver) for sid in new_pending}

    def _rest_of_the_constants(
        self,
        request: CheckRedRequest,
        step_dir: Path,
        rev: str,
        constants: tuple[Impostors, tuple[str, ...] | None],
        judged: tuple[Sequence[str], Endings | None],
    ) -> list[_ConstantRun | _Rejection] | _Rejection:
        """The constants after the first, over `targets` alone or the whole acceptance: one after
        another, or side by side behind the first constant again (`impostor-1-lote`), which ends
        as `reference` or the runs stepped on each other (D1, C4)."""
        (impostors, targets), (new_pending, reference) = constants, judged
        items = [
            self._constant_item(
                request, step_dir / f"impostor-{index}", (impostors, constant), targets
            )
            for index, constant in enumerate(impostors.replacements[1:], start=2)
        ]
        expected: dict[int, Endings] = {}
        if items and reference is not None:
            first = (impostors, impostors.replacements[0])
            control = self._constant_item(request, step_dir / _BATCH_CONTROL, first, targets)
            items, expected = list(with_control(control, items)), {0: reference}
        plan: BatchPlan[_ConstantRun | _Rejection] = BatchPlan(
            endings=functools.partial(_constant_endings, new_pending, request.oracle.driver),
            stops=_kept_a_stub,
            expected=expected,
            added=bool(expected),
        )
        ran = self.interface.batch(self._setup(request), rev, items, plan)
        return _broken(ran) if isinstance(ran, RunBroken) else ran

    def _witness(
        self,
        request: CheckRedRequest,
        step_dir: Path,
        rev: str,
        new_pending: Sequence[str],
        whole: Mapping[str, TestCaseResult],
    ) -> (
        tuple[tuple[str, ...] | None, tuple[str, ...] | None, Mapping[str, TestCaseResult]]
        | _Rejection
    ):
        """Run the first constant again over the new tests alone, and compare each with the whole
        acceptance: the other constants run them alone only if none ended otherwise.

        A constant's proof has no control of its own (`stub_proof`): a test that fails alone
        only for what other tests leave would look caught. Without a variable to tell the
        plugins, or another constant to run, there is nothing to compare. It gives the tests the
        rest run alone (None: the whole acceptance), those that ended otherwise, and what the
        witness reported.
        """
        impostors = request.impostors
        if impostors is None or not impostors.replacements[1:] or not new_pending:
            return None, None, {}
        if request.targets_variable is None:
            return None, None, {}
        ran = self._constant_run(
            request,
            step_dir / _WITNESS_RUN,
            rev,
            (impostors, impostors.replacements[0]),
            tuple(new_pending),
        )
        if isinstance(ran, _Rejection):
            return ran
        alone, problem, _ = ran
        if problem is not None:
            return None, None, {}  # the witness told nothing: the rest run whole, nothing compared
        if any(c.run == _WITNESS_RUN for c in self.interface.crowded):
            return None, None, {}  # it wasn't alone: nothing was compared, the rest run whole
        apart = apart_from_the_suite(whole, alone, new_pending, request.oracle.driver)
        return (None if apart else tuple(new_pending)), apart, alone

    def _constant_run(
        self,
        request: CheckRedRequest,
        run_dir: Path,
        rev: str,
        constant: tuple[Impostors, StubConstant],
        targets: Sequence[str] | None,
    ) -> _ConstantRun | _Rejection:
        """One run with the stubs at a constant, in a clean clone: over `targets` alone, or the
        whole acceptance. It gives what it reported of them, or why it tells nothing, and the
        signature of each failed test (S69)."""
        item = self._constant_item(request, run_dir, constant, targets)
        ran = self.interface.run_alone(self._setup(request), rev, item)
        return _broken(ran) if isinstance(ran, RunBroken) else ran[0]

    def _constant_item(
        self,
        request: CheckRedRequest,
        run_dir: Path,
        constant: tuple[Impostors, StubConstant],
        targets: Sequence[str] | None,
    ) -> BatchItem[_ConstantRun | _Rejection]:
        impostors, replacement = constant

        def prepare(clone: Path) -> Mapping[str, str]:
            self.interface.impersonate(clone, request.oracle, impostors.pattern, replacement.code)
            return targets_env(self._setup(request), targets)

        def read(facts: RunFacts) -> _ConstantRun | _Rejection:
            output = facts.suite.told
            if output is None:
                return {}, facts.suite.untold, {}
            ids = targets if targets is not None else request.all_scenario_ids
            results, problem, kept = self._impostor_results(request, facts.run_dir, output, ids)
            if kept is not None:
                reason = f"No se pudo construir el impostor {replacement.name!r}: {kept}"
                return _Rejection("impostor", reason, output=format_output(output))
            signs = _signs(results, facts.clone, request.project_root, facts.moved)
            return results, problem, signs

        return BatchItem(run_dir, prepare, read)

    def _trusted_output(
        self, request: CheckRedRequest, step_dir: Path, ran: SuiteRun
    ) -> CommandOutput | CheckRedResult:
        """Keep the run's log, and its output; or its rejection, if it tampered or a service it
        needs wasn't there."""
        if ran.output is not None:
            save_output(step_dir / "acceptance.log", ran.command, ran.output)
        if ran.tampered:
            reason = describe_tampering(ran.tampered)
            if not request.driver_fresh:
                self._reject(request, step_dir, _Rejection("L0-estado", reason), final=True)
                raise DriverError(f"{reason} Ocurrió durante la aceptación.")
            return self._reject(request, step_dir, _Rejection("L0-estado", reason))
        told = ran.told
        if told is None:
            return self._service_down(request, step_dir, ran)
        return told

    def _service_down(
        self, request: CheckRedRequest, step_dir: Path, ran: SuiteRun
    ) -> CheckRedResult:
        """The run over the driver's commit told nothing: a service it needs wasn't there (D7).

        HEAD started it (D6), so the driver's commit broke it: it counts as a driver attempt.
        """
        down = ran.down or ServiceDown("?", "")
        reason = service_down_on_driver(down.service, down.reason)
        write_text(step_dir / "acceptance.log", f"No se ejecutó: {reason}\n")
        return self._reject_or_raise(request, step_dir, _Rejection("servicio", reason))

    def _after_run(
        self, request: CheckRedRequest, run_dir: Path, ran: SuiteRun
    ) -> _Rejection | None:
        """Keep a run of the impostors' log, and say if it tampered or changed the environment."""
        broken = self.interface.after_run(self._setup(request), run_dir, ran)
        return None if broken is None else _broken(broken)

    def _prove_interface(
        self,
        request: CheckRedRequest,
        step_dir: Path,
        rev: str,
        impostor: InterfaceImpostor,
        judged: ToProve,
    ) -> InterfaceRuns | _Rejection:
        """The impostor of the interface over `judged`, each run mapping every scenario."""
        proving = Proving(
            self._setup(request),
            request.scenario_ids,
            step_dir,
            rev,
            impostor,
            judged,
            request.entry_points,
        )
        ran = self.interface.prove(proving)
        if isinstance(ran, RunBroken):
            return _broken(ran)
        if ran.untold:
            # The impostor told nothing of every test it ran: no test's own problem (0.33.0).
            reason = "El impostor de la interfaz no dio resultado: " + "; ".join(ran.untold)
            return _Rejection("impostor", reason)
        return ran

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
                cases, [scenario_str(s) for s in ids], request.link, request.scenario_files
            )
        except DriverError as exc:
            return {}, str(exc), kept
        return mapped, None, kept

    def _ran(self, out_file: Path, duration_ms: int) -> None:
        """Count one run of the acceptance in the phase its report's directory says (F52)."""
        self._runs.append((red_check_phase(out_file.parent.name, self._step_name), duration_ms))

    def _timing(self) -> dict[str, object]:
        """How long the red check has taken so far, and each of its phases."""
        elapsed = self.clock.now() - self._started
        took = int(elapsed.total_seconds() * 1000)
        return red_check_timing(self._runs, took, self.interface.batch_facts)

    def _reject_judged(
        self,
        request: CheckRedRequest,
        step_dir: Path,
        registration: _Registration,
        whole: _Rejection | None,
    ) -> CheckRedResult:
        """Reject an attempt for what was judged of it: its problem of the whole, if any, and
        each test that keeps it from the seal (0.33.0). A sealed driver stops as before.
        """
        if not request.driver_fresh and whole is not None:
            return self._reject_or_raise(request, step_dir, whole)
        judgement = registration.judging.judgement(whole)
        rejection = _judged_rejection(request, registration, judgement, whole or _NO_WHOLE)
        return self._reject_or_raise(request, step_dir, rejection, judgement)

    def _reject_or_raise(
        self,
        request: CheckRedRequest,
        step_dir: Path,
        rejection: _Rejection,
        judgement: DriverJudgement | None = None,
    ) -> CheckRedResult:
        """Give a fresh driver another try, or stop: nobody can fix a sealed or exhausted one."""
        exhausted = request.driver_attempts >= request.max_driver_attempts
        final = not request.driver_fresh or exhausted
        result = self._reject(request, step_dir, rejection, final=final, judgement=judgement)
        if not request.driver_fresh:
            headline = _sealed_headline(rejection, sealed=request.sealed)
            raise DriverError(f"{headline}\n{result.last_error}")
        if exhausted and result.rejection is not None:
            raise DriverExhaustedError(
                driver_exhausted_reason(
                    request.driver_attempts,
                    (*request.earlier_rejections, result.rejection),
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
        judgement: DriverJudgement | None = None,
    ) -> CheckRedResult:
        """Leave the reason for the next attempt, in the journal and in full in `runs/`."""
        self._measure_cut_attempt(request, step_dir, judgement)
        all_cases = rejection.cases if rejection.all_cases is None else rejection.all_cases
        error_path = step_dir / "error.txt"
        write_text(
            error_path,
            render_full_error(
                "red_check", rejection.full or rejection.reason, all_cases, rejection.output
            ),
        )
        condensed = condense_error(
            failed_at=_gate(rejection.kind),
            raw_error=rejection.reason,
            test_cases=rejection.cases,
            max_chars=request.error_max_chars,
            bounded=rejection.full is not None,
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
                    "scenarios": judgement.record() if judgement is not None else {},
                    **self._timing(),
                    **self._services(),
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
                tests=tuple(judgement.causes().items()) if judgement is not None else (),
                accepted=judgement.accepted if judgement is not None else (),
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
            # No work of the run came before the red check: the code it found already met them.
            origin = met_before_run(base.sha).record()
            for sid in registration.collateral:
                self._event(
                    request,
                    "lictor.scenario.green.v1",
                    sid,
                    registered.sha,
                    collateral=True,
                    origin=origin,
                    **self._external_record(),
                )
            for sid in registration.already_met:
                self._event(
                    request,
                    "lictor.scenario.green.v1",
                    sid,
                    registered.sha,
                    collateral=True,
                    proof="interface",
                    origin=origin,
                    **self._external_record(),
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
        judgement = registration.judging.judgement()
        causes = judgement.causes()
        seal_data = self.spec_source.write_seal(
            project_root=request.project_root,
            run_id=request.run_id,
            driver_paths=request.driver_paths,
            source_root=tree,
            # What it was sealed without travels with it: the sealed driver never registers it.
            unproved={sid: causes[sid] for sid in judgement.to_assert},
        )
        commit_sha = candidate.sha if candidate is not None else self.vcs.get_head_sha()
        told_path = _write_to_assert(request, step_dir, registration.judging, judgement)

        event = new_event(
            self.clock,
            "lictor.driver.sealed.v1",
            request.run_id,
            data={
                "attempt": request.driver_attempts,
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
                "waited": registration.waited.record() if registration.waited else None,
                "scenarios": judgement.record(),
                "to_assert": list(judgement.to_assert),
                **told_path,
                **_entries_told(registration),
                **self._driver_origin(request, candidate, commit_sha, step_dir),
                **(
                    {"conflict": conflict_record(request.conflict)}
                    if request.conflict is not None and request.driver_fresh
                    else {}
                ),
                "evidence": step_evidence(step_dir, request.project_root),
                **self._timing(),
                **self._services(),
            },
        )
        self.event_log.append(event)
        return commit_sha

    def _driver_origin(
        self,
        request: CheckRedRequest,
        candidate: Candidate | None,
        commit: str,
        step_dir: Path,
    ) -> dict[str, object]:
        """What the seal says of where its driver comes from.

        A driver commit made the public names it measures (S64), also one of this run a resume
        finds at HEAD. Without one, HEAD's driver was sealed as it is (attempt 0, or an attempt
        that changed nothing): HEAD may be a person's commit or a merge, so no name is put down to
        the driver (`public_names` None, `no_driver_commit`), and the driver files changed since
        the newest commit of a run are told instead. Attempt 0 never has a commit of its own,
        whatever HEAD carries: after a cut HEAD may be this run's registration of a green.
        """
        if not request.from_head and (
            candidate is not None or request.run_id in self.vcs.get_trailers("Lictor-Run", commit)
        ):
            return {"public_names": self._created_names(request, commit, step_dir)}
        return {
            "public_names": None,
            "no_driver_commit": True,
            "driver_changed": self._driver_changed(request),
        }

    def _driver_changed(self, request: CheckRedRequest) -> list[str] | None:
        """The driver files changed since the newest commit of a run in HEAD's history; None
        if no run ever committed there."""
        runs = self.vcs.trailer_commits("Lictor-Run")
        if not runs:
            return None
        changed = self.vcs.changed_paths(runs[0][0], "HEAD")
        return [path for path in changed if path_within(path, request.driver_paths)]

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


def _reentered(verdict: RedVerdict, classes: Mapping[str, ScenarioClass]) -> tuple[str, ...]:
    """The reopened scenarios nothing registers yet, in the order they were judged."""
    pending = (sid for sid in verdict.pending if classes[sid] == "reopened")
    return (*pending, *verdict.respecified)


def _judge_entries(
    judging: _Judging, outcomes: Mapping[str, EntryOutcome], points: Sequence[EntryPoint]
) -> None:
    """Reject each test that goes in beneath the point its step names, whatever a person was
    to decide of it."""
    for sid, outcome in outcomes.items():
        if outcome.below:
            judging.overrule(sid, ENTRY_POINT, entry_text(outcome, points))


def _with_entries(
    registration: _Registration,
    outcomes: Mapping[str, EntryOutcome],
    control: Mapping[str, TestCaseResult] | None,
) -> _Registration:
    """The registration with what the observation of the entry points gave, measured too; no
    `control` when nothing ran."""
    measures = registration.measures
    if measures is not None:
        measures = replace(measures, entry=outcomes)
    return replace(registration, measures=measures, entries=outcomes, entry_control=control)


def _entries_told(registration: _Registration) -> dict[str, object]:
    """What the event that closes the red says of the entry points; nothing without any."""
    if registration.entries is None:
        return {}
    return entries_record(registration.entries, awaited=registration.entries_awaited)


def _untold(registration: _Registration) -> dict[str, list[int]]:
    """The steps the run's end still has to observe, by scenario."""
    entries = (registration.entries or {}) if registration.entries_awaited else {}
    return {sid: list(outcome.untold) for sid, outcome in entries.items() if outcome.untold}


def _verdict_rejection(verdict: RedVerdict) -> _Rejection | None:
    """Say why the verdict rejects a sealed driver: any problem stops it, as before."""
    if not verdict.ok:
        reason = "\n".join(verdict.problems)
        # A step with no definition hides what the impostors would judge: it goes first.
        kind: RejectionKind = "paso_sin_definir" if verdict.undefined else "regla_del_rojo"
        return _Rejection(kind, reason, verdict.cases)
    return None


def _red_by_test(
    judging: _Judging,
    verdict: RedVerdict,
    mapped: Mapping[str, TestCaseResult],
    classes: Mapping[str, ScenarioClass],
) -> _Rejection | None:
    """Judge a fresh driver's red test by test (0.33.0): a pending test's problem is its own to
    fix, a green that stops passing is the whole driver's, and a reopened test that passes is a
    person's to decide. What else the red accepts stays in play for the phases that follow."""
    greens: list[str] = []
    for sid, problem in verdict.problem_of.items():
        case = mapped.get(sid)
        if classes.get(sid) == "green" or case is None:
            greens.append(sid)
            continue
        judging.add(sid, UNDEFINED_STEP if sid in verdict.undefined else RED_RULE, problem, case)
    for sid in verdict.pending:
        judging.add(sid, RED)
    for sid in verdict.respecified:
        judging.add(sid, RESPECIFIED, _respecified_detail(sid, mapped[sid].name))
    return _broken_greens(verdict, mapped, greens) if greens else None


def _broken_greens(
    verdict: RedVerdict, mapped: Mapping[str, TestCaseResult], greens: Sequence[str]
) -> _Rejection:
    """A green that stops passing, or a test without its result: the whole driver's problem."""
    reason = "\n".join(verdict.problem_of[sid] for sid in greens)
    broken = tuple(mapped[sid] for sid in greens if sid in mapped)
    undefined = any(sid in verdict.undefined for sid in greens)
    kind: RejectionKind = "paso_sin_definir" if undefined else "regla_del_rojo"
    return _Rejection(kind, reason, broken)


def _write_to_assert(
    request: CheckRedRequest, step_dir: Path, judging: _Judging, judgement: DriverJudgement
) -> dict[str, str]:
    """What a person reads before deciding, in `to_assert.txt`: each test the driver is sealed
    without, and why Lictor couldn't prove it; the event's field that points to it."""
    if not judgement.to_assert:
        return {}
    told = to_assert_text(judgement, judging.causes)
    path = step_dir / "to_assert.txt"
    write_text(path, _joined_parts(told, "\n".join(judging.person)))
    return {"to_assert_path": relative_to_project(path, request.project_root)}


def _rejected_by_its_tests(request: CheckRedRequest, judgement: DriverJudgement) -> bool:
    """Whether a fresh driver's tests keep it from its seal: some to fix, and an attempt left
    to fix them, or none left. What is a person's never does (0.33.0)."""
    attempts = (request.driver_attempts, request.max_driver_attempts)
    return request.driver_fresh and next_step(judgement, *attempts) != "seal"


def _held(registration: _Registration) -> dict[str, str]:
    """What the second run held of what would register without an agent: pending (ADR-0026)."""
    return dict(registration.waited.held) if registration.waited is not None else {}


def _kept(names: Sequence[str], proof: WaitedProof) -> tuple[str, ...]:
    """The names the second run didn't hold."""
    return tuple(sid for sid in names if sid not in proof.held)


def _without_to_assert(status: Mapping[str, str], to_assert: Sequence[str]) -> dict[str, str]:
    """What a person still decides isn't green: its test passes, but nothing proved it."""
    return {sid: "pending" if sid in to_assert else state for sid, state in status.items()}


def _judge_proofs(
    judging: _Judging,
    unproven: Mapping[str, TestCaseResult],
    proofs: Mapping[str, InterfaceProof],
    writable: Sequence[str],
    external: Sequence[str],
) -> tuple[str, ...]:
    """Judge each new test that passes by what the impostor of the interface told of it; give
    back those it proved. A person reads which services of the acceptance are `external`."""
    for sid, case in unproven.items():
        proof = proofs[sid]
        if proof.proved:
            judging.add(sid, PROVED)
            continue
        kind = INTERFACE_FIXABLE if proof.fixable else interface_final(proof.outcome)
        judging.add(sid, kind, unproved_reason(sid, case.name, proof, writable))
    asked = [sid for sid in unproven if not judging.to_fix(sid)]  # one to rewrite asks nobody
    final = {sid: proofs[sid] for sid in asked if not proofs[sid].proved}
    judging.person.extend(person_notes(final, external))
    return tuple(sid for sid in unproven if proofs[sid].proved)


# An attempt with no problem of the whole: only its tests reject it.
_NO_WHOLE: Final = _Rejection("escenarios", "")


def _judged_rejection(
    request: CheckRedRequest,
    registration: _Registration,
    judgement: DriverJudgement,
    whole: _Rejection,
) -> _Rejection:
    """The rejection of a judged attempt: its problem of the whole first, then each test, the
    regressions of what the attempt before accepted first, bounded for the agent; whole in
    `error.txt`, with what a person reads."""
    judging = registration.judging
    kind = _rejection_kind(judgement.reason)
    cases = (*whole.cases, *judging.cases)
    before = accepted_before(request.earlier_rejections)
    notes = "\n".join(judging.notes)
    room = reason_room(_gate(kind), cases, request.error_max_chars) - len(notes) - 2
    told = judgement_text(judgement, judging.causes, before, max(room, 0))
    full = judgement_text(judgement, judging.causes, before, sys.maxsize)
    output = "\n".join(part for part in (whole.output, *judging.outputs) if part)
    return _Rejection(
        kind,
        _joined_parts(told, notes),
        cases,
        whole.all_cases if whole.all_cases is not None else (registration.red_cases or None),
        output or registration.red_output,
        whole.controls,
        full=_joined_parts(full, notes, "\n".join(judging.person)),
    )


def _joined_parts(*parts: str) -> str:
    return "\n\n".join(part for part in parts if part)


def _respecified_detail(sid: str, test_name: str) -> str:
    """What a person reads of a reopened scenario whose test passes with a fresh driver."""
    return (
        f"El test {test_name} del escenario {sid} pasa con un driver nuevo y su especificación "
        "cambió: si solo cambió la redacción, el código ya la cumple; si no, su test no detecta "
        "el cambio y hay que corregirlo."
    )


def _rejection_kind(reason: str) -> RejectionKind:
    """The kind a judgement's `reason` names: a problem of the whole, or its tests."""
    kinds: tuple[RejectionKind, ...] = get_args(RejectionKind)
    return next((kind for kind in kinds if kind == reason), "escenarios")


def _gate(kind: str) -> str:
    """Where a rejection says it failed: L0's own gates by name, the rest at the red check."""
    return kind if kind in _OWN_GATES else "red_check"


def _broken(broken: RunBroken) -> _Rejection:
    """A run that tampered or changed the environment, as the red check rejects it."""
    return _Rejection(broken.kind, broken.reason)


def _without_stubs(registration: _Registration) -> None:
    """With no stub to replace, the impostors can't run: say so of each test that fails by one."""
    for sid in registration.new_pending:
        if registration.pending_kinds.get(sid) == NOT_IMPLEMENTED:
            registration.judging.add(
                sid,
                KEPT_STUB,
                f"El test de {sid} falla por NotImplementedError, pero no hay ningún stub que "
                "sustituir: escribe cada `raise NotImplementedError` en una sola línea",
            )


def _marked(mapped: Mapping[str, TestCaseResult], pending: Sequence[str]) -> dict[str, bool]:
    """Whether each pending test's red carried the stub's mark: it reached a stub (ADR-0021)."""
    return {sid: carries_mark(mapped[sid]) for sid in pending}


def _kept_a_stub(ran: _ConstantRun | _Rejection) -> bool:
    """Whether a constant's run stops its phase: a stub it kept is the driver's to fix."""
    return isinstance(ran, _Rejection)


def _constant_endings(
    new_pending: Sequence[str], driver: Sequence[str], ran: _ConstantRun | _Rejection
) -> Endings | None:
    """How each new test ended under a constant, or None for a run that told nothing. A stub it
    kept is a fact of the code, no sign of a run stepping on another: nothing to repeat."""
    if isinstance(ran, _Rejection):
        return {}
    results, problem, _ = ran
    if problem is not None:
        return None
    return {sid: caught(results.get(sid), driver) for sid in new_pending}
