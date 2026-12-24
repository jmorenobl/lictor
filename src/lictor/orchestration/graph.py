"""LangGraph state graph orchestration for Lictor v0.1 execution cycle."""

import sqlite3
import subprocess
from collections.abc import Callable, Hashable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, ExitStack, closing, contextmanager, nullcontext
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal, Protocol, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import interrupt

from lictor import __version__
from lictor.application.anchor import observe_anchor
from lictor.application.api_baseline import resolve_base
from lictor.application.events import new_event
from lictor.application.harness import HarnessClosure, harness_named
from lictor.application.ports import (
    Clock,
    EventLog,
    Executor,
    ReportReaders,
    SpecSource,
    Vcs,
    VerificationCommands,
)
from lictor.application.refactor_scope import (
    FindingRules,
    declared_reasons,
    design_open,
    open_after,
    target_scope,
)
from lictor.application.run_files import relative_to_project
from lictor.application.spec_history import GreenRecord, SpecHistory
from lictor.application.unexecuted import UnexecutedSurvey
from lictor.application.usecases.agent_events import tokens_data
from lictor.application.usecases.assert_scenarios import (
    AssertionProbe,
    AssertScenarios,
    ProbeClass,
    ProbeRequest,
    Registered,
)
from lictor.application.usecases.build_report import BuildReport, BuildReportRequest
from lictor.application.usecases.check_red import CheckRed, CheckRedRequest
from lictor.application.usecases.commit_consolidation import (
    CommitConsolidation,
    CommitConsolidationRequest,
    consolidated_event,
)
from lictor.application.usecases.commit_green import CommitGreen, CommitGreenRequest
from lictor.application.usecases.commit_refactor import (
    CommitRefactor,
    CommitRefactorRequest,
    refactored_event,
)
from lictor.application.usecases.consolidate_run import ConsolidateRun, ConsolidateRunRequest
from lictor.application.usecases.implement_scenario import (
    ImplementScenario,
    ImplementScenarioRequest,
)
from lictor.application.usecases.observe_entries import ObserveEntries
from lictor.application.usecases.preconditions import (
    CheckPreconditions,
    PreconditionsReport,
    PreconditionsRequest,
)
from lictor.application.usecases.prepare_driver import (
    PrepareDriver,
    PrepareDriverRequest,
    PrepareDriverResult,
)
from lictor.application.usecases.quarantine import (
    Quarantine,
    QuarantineReason,
    QuarantineRequest,
)
from lictor.application.usecases.refactor_scenario import (
    RefactorScenario,
    RefactorScenarioRequest,
    RefactorScenarioResult,
    RefactorSkipped,
)
from lictor.application.usecases.verify_attempt import (
    VerifyAttempt,
    VerifyAttemptRequest,
    control_summaries,
)
from lictor.application.usecases.verify_run import VerifyRun, VerifyRunRequest
from lictor.domain.api import UnresolvedBase
from lictor.domain.assertion import (
    ASSERTION_DECIDED,
    AWAITING_ASSERTION,
    STOPPING,
    AssertionDecision,
    Delegation,
    allows_nothing,
    decided_record,
    delegation,
    gap_reason,
    held_at_end,
    moved_reason,
    probe_error_reason,
    stop_reason,
    terminal_only,
    unasked_note,
    waiting_tests,
)
from lictor.domain.attempt_repair import (
    IMPLEMENT_BASE,
    base_after_verify,
    implement_base,
    implement_record,
    with_status,
)
from lictor.domain.blind_spots import blind_spots_record, ci_only_rule
from lictor.domain.budget import Budget, budget_exceeded
from lictor.domain.complexity import OverLimit
from lictor.domain.conflict_pause import (
    CONFLICT_DECIDED,
    SEALED_CONFLICT,
    Decision,
    hold_problem,
    pausing_ids,
    with_decided_conflict,
)
from lictor.domain.consolidation import (
    CONSOLIDATION,
    AttemptOutcome,
    ConsolidationRecord,
    ConsolidationStop,
    RefactorTarget,
    consolidation_stop,
    green_target,
    run_consolidation,
    run_target,
    stop_line,
)
from lictor.domain.controls import (
    ACCEPTANCE_ID,
    AgentCommands,
    Control,
    agent_commands,
    code_controls,
    granted_tools,
    narrowed_acceptance,
    run_selection,
    scenario_check,
)
from lictor.domain.declared_conflict import (
    DeclaredConflict,
    conflict_from_record,
    conflict_record,
    conflict_text,
    driver_declared_text,
    rejection_note,
    state_record,
)
from lictor.domain.declared_open import reasons_by_key
from lictor.domain.driver_head import judges_head_first, may_judge_head_first, named_in
from lictor.domain.driver_rejections import (
    HEAD_ATTEMPT,
    DriverRejection,
    driver_conflict_reason,
    driver_exhausted_reason,
    rejections_from_record,
    rejections_record,
    unjudged_conflict_reason,
)
from lictor.domain.driver_repair import (
    FROM_HEAD,
    IDS_MAX_CHARS,
    RepairBase,
    base_after_call,
    base_after_red,
    base_from_record,
)
from lictor.domain.driver_verdict import RESPECIFIED
from lictor.domain.entry_points import EntryPoint
from lictor.domain.errors import (
    CandidateError,
    DriverError,
    DriverExhaustedError,
    ExitCode,
    SealTamperedError,
    SpecError,
)
from lictor.domain.excluded import (
    HELD,
    TO_ASSERT,
    ExclusionReason,
    excluded_for,
    merge_excluded,
    to_assert_left,
)
from lictor.domain.external_service import (
    EXTERNAL_SERVICE,
    ExternalPause,
    ExternalPauseError,
    Unanswered,
    pause_subject,
    repeated_call,
)
from lictor.domain.failure_sign import always_as_red
from lictor.domain.generated import NO_GENERATED, Generated
from lictor.domain.harness import HarnessRefusal, harness_digest
from lictor.domain.harness_paths import HarnessPaths
from lictor.domain.harness_record import (
    declaration_from_record,
    declaration_record,
    refusals_record,
)
from lictor.domain.hints import ScopedHint
from lictor.domain.idle import (
    IDLE_CLASS,
    NO_CHANGES,
    answer_excerpt,
    idle_note,
    idle_streak,
    is_idle,
    quarantine_class,
)
from lictor.domain.interface_proof import InterfaceImpostor
from lictor.domain.model import (
    AgentResult,
    AgentRole,
    AgentSignal,
    AgentStatus,
    Candidate,
    Effort,
    HarnessDeclaration,
    RoleModels,
    Scenario,
    ScenarioId,
    TestCaseResult,
    TurnLimits,
)
from lictor.domain.open_findings import (
    Design,
    OpenFinding,
    design_gap,
    design_line,
    design_record,
    with_reasons,
)
from lictor.domain.person_tests import (
    WaitingTest,
    WaitRules,
    attempt_due,
    due_size_problem,
    never_ran_note,
    unproved_note,
    waiting_at_end,
    waiting_modules,
    waits_for,
    waits_from_record,
    waits_record,
)
from lictor.domain.progress import api_start_record
from lictor.domain.prompt_lists import PendingScenario
from lictor.domain.proof_level import proof_record
from lictor.domain.pyramid import pyramid_of, pyramid_record
from lictor.domain.refactor import (
    Added,
    Measure,
    RefactorOutcome,
    RefactorRecord,
    measures_from_record,
    measures_record,
    oracle_measures,
    refactor_additions,
    settled_without_verifying,
)
from lictor.domain.refactor_scope import (
    NO_CODE,
    CodePaths,
    RefactorScope,
    refactor_need,
    scope_findings,
)
from lictor.domain.reports import ApiComparison
from lictor.domain.results import (
    VERIFY_FINISHED,
    VerifyResult,
    acceptance_record,
    control_record,
    judges_conflict,
    verification_duration,
    whole_acceptance_ms,
)
from lictor.domain.routing import (
    conflict_stands,
    route_after_scenarios,
    route_assert_scenarios,
    route_build_driver,
    route_commit,
    route_commit_assertions,
    route_commit_consolidation,
    route_commit_refactor,
    route_consolidate,
    route_implement,
    route_load_spec,
    route_pause,
    route_red_check,
    route_refactor,
    route_verify,
    route_verify_consolidation,
    route_verify_refactor,
    route_verify_run,
)
from lictor.domain.rules import (
    HarnessRoutes,
    Impostors,
    MapLink,
    RedOracle,
    RejectedAttempt,
    ScenarioClass,
    broken_guarded,
    collateral_candidates,
    guarded_quarantine_note,
    integrated_files,
    map_test_cases_to_scenarios,
    nothing_pending_reason,
    path_within,
    paths_only_a_person_can_change,
    pause_reason,
    person_stop_reason,
    precondition_exit_code,
    released_from_quarantine,
    run_outcome,
    same_as_red_text,
    suspicious_driver,
    with_mapping,
)
from lictor.domain.run_stage import (
    run_stage_due,
    run_stage_failed_ids,
    run_stage_pending,
    run_stage_record,
    run_stage_unavailable,
)
from lictor.domain.run_standing import Checkpoint
from lictor.domain.scratch import ScratchArea
from lictor.domain.services import Declared, ServiceUse, external_record, service_uses_record
from lictor.domain.stages import (
    NO_RUN_CONTROLS,
    RUN_VERIFIED,
    ResultBranch,
    RunControls,
    committed_greens,
    final_reason,
    with_sentence,
)
from lictor.domain.unexecuted import UNEXECUTED, UNREAD_BY_PROFILE, unexecuted_record
from lictor.domain.verdicts import report_cases


def merge_dict(a: dict[str, Any] | None, b: dict[str, Any] | None) -> dict[str, Any]:
    """Reducer to merge dictionaries."""
    res = dict(a or {})
    if b:
        res.update(b)
    return res


def reduce_totals(a: dict[str, Any] | None, b: dict[str, Any] | None) -> dict[str, Any]:
    """Reducer to accumulate execution totals field by field."""
    base = dict(a or {})
    if not b:
        return base
    tok_a = base.get("tokens") or {}
    tok_b = b.get("tokens") or {}
    base["tokens"] = {
        "input": tok_a.get("input", 0) + tok_b.get("input", 0),
        "output": tok_a.get("output", 0) + tok_b.get("output", 0),
        "cache_read": tok_a.get("cache_read", 0) + tok_b.get("cache_read", 0),
        "cache_write": tok_a.get("cache_write", 0) + tok_b.get("cache_write", 0),
    }
    base["cost_usd"] = round(float(base.get("cost_usd", 0.0)) + float(b.get("cost_usd", 0.0)), 6)
    base["agent_duration_ms"] = int(base.get("agent_duration_ms", 0)) + int(
        b.get("agent_duration_ms", 0)
    )
    base["verify_duration_ms"] = int(base.get("verify_duration_ms", 0)) + int(
        b.get("verify_duration_ms", 0)
    )
    return base


def _from_head(state: Mapping[str, Any]) -> bool:
    """Whether the red check judges HEAD's driver with no agent call before it (attempt 0): only
    a fresh driver's first red, never a sealed one's nor a later attempt's."""
    return (
        bool(state.get("head_first"))
        and bool(state.get("driver_fresh", True))
        and state.get("driver_attempts") == HEAD_ATTEMPT
    )


class GraphState(TypedDict, total=False):
    """LangGraph state for Lictor v0.1 sequential execution graph."""

    run_id: str
    config_hash: str
    scenarios: list[dict[str, Any]]
    status: Annotated[dict[str, str], merge_dict]
    reasons: Annotated[dict[str, str], merge_dict]
    driver_fresh: bool
    driver_attempts: int
    # What rejected each attempt of the fresh driver, told together once they run out (S36).
    driver_rejections: list[dict[str, Any]]
    # What the driver's next call repairs (0.33.0): the tree of the attempt the red check
    # rejected, or None and why it starts from HEAD. Kept by a call that spends no attempt.
    driver_base_tree: str | None
    driver_head_reason: str | None
    # What Lictor took out of that tree: paths the driver may not write, told to the repair.
    driver_base_discarded: list[str]
    # What Lictor took out of the driver's last call, for the red check to keep with its base.
    driver_discarded: list[str]
    # What the driver's last call started from (None: HEAD), for the red check to measure.
    driver_from: str | None
    # What the implementer's next attempt repairs (0.39.0), as the driver's: written by every
    # verification that fails, None after any gate but `KEPT_GATES`, and gone with the scenario.
    implement_base_tree: str | None
    implement_head_reason: str | None
    implement_base_discarded: list[str]
    # Whether that attempt was cut, and the tree of the HEAD it was made over.
    implement_base_cut: bool
    implement_base_head: str | None
    current: str | None
    attempt: int
    attempt_slot: int
    last_error: str | None
    last_failed_at: str | None
    # Idle attempts in a row of the current scenario (amendment of ADR-0004, 0.36.0): written by
    # `verify` from the state it read, no reducer, so repeating it after a cut writes the same.
    idle_attempts: int
    last_verify: dict[str, Any] | None
    attempt_tree: str | None
    anchor: dict[str, str]
    agent_signal: str | None
    agent_failures: int
    last_agent_status: AgentStatus | None
    agent_detail: str
    agent_status: AgentStatus | None  # of the last agent call, whatever its role
    # The person's harness as the run's last call declared it (0.37.0): its digest and its
    # record, which the next call is compared with. From the checkpoint on a resume, so a harness
    # that changed while the run was stopped shows at its first call.
    harness_sha: str | None
    harness: dict[str, Any] | None
    # The command a hook of the harness rewrote into a denied one, which paused the run.
    harness_refusal: dict[str, Any] | None
    totals: Annotated[dict[str, Any], reduce_totals]
    exit_code: int | None
    exit_reason: str
    # What the last call declared, judged (`conflict_record`): the driver's until it is sealed.
    conflict: dict[str, Any] | None
    # What the driver declared in the attempt that was sealed: every exit after it tells it (N1).
    sealed_conflict: dict[str, Any] | None
    # What the person decided on it at the pause (0.32.0, `Decision.record`).
    conflict_decision: dict[str, Any] | None
    # The pending scenarios the run leaves out (0.33.0): held by a person at that pause, or left
    # to assert by the red check. Never picked nor green as collaterals. A field of its own, not a
    # status: what rewrites `status` (the red check, `load_spec`) can't drop it (M15).
    excluded: Annotated[dict[str, ExclusionReason], merge_excluded]
    # What the probe at the end found of each test left to assert, over which HEAD (0.33.0,
    # `AssertionProbe.record`), and what the person asserted of it (`AssertionDecision.record`).
    assertion_probe: dict[str, Any] | None
    assertion_decision: dict[str, Any] | None
    seal_ok: bool
    # Why a run with nothing pending ends with 0, once HEAD passed every green (0.36.0).
    idle_reason: str | None
    # A fresh driver judged as HEAD holds it before any agent writes one: attempt 0 (0.36.0).
    head_first: bool
    resume_to: str | None
    reopened: list[str]
    retired: list[str]  # green in git, no longer in the specification (S23)
    # Green when the spec loaded: their commits aren't this run's.
    green_at_load: list[str]
    failures: list[list[str] | None]
    # S69: the hash of each pending test's failure at the last red check, and of the current
    # scenario's in each attempt ("" reached the acceptance without one; None never reached it).
    # Hashes only, never the text. `same_as_red`: the quarantines whose attempts all failed as
    # their red did, which the run's last line tells.
    red_signs: dict[str, str]
    attempt_signs: list[str | None]
    same_as_red: list[str]
    rejected_paths: list[list[str] | None]
    # Per verification of the implementer in the whole run, never per scenario (G1 of 0.23.2).
    ambiguous_scenarios: list[str | None]
    # The refactor after the current scenario's green (ADR-0010): the green's own commit, and how
    # the refactor ended once settled.
    refactor_of: str | None
    # What HEAD measured (0.36.0): the tree of the last commit of the run that a verification
    # passed, what it measured and where it left its reports. Each verification leaves its own in
    # `last_verify`, and its commit promotes them here; the refactor compares with it, its coverage
    # with the green's report there (F71), and the end of the run tells its design from it.
    head_measures: dict[str, Any] | None
    refactor_outcome: str | None
    # The reasons the refactor declared on `LICTOR: OPEN`, by id: only the person reads them.
    refactor_declared: dict[str, str]
    # The consolidation at the end of the run (0.36.0): the attempts it counted, how the last one
    # ended or why it stopped (`ConsolidationStop`), and where the last discarded one failed, for
    # the next one to hear (`failed_at`, `error`).
    consolidation_attempt: int
    consolidation_outcome: str | None
    consolidation_failure: dict[str, Any] | None
    # The run's base: where HEAD left `api.base`, or without it the commit the run started from.
    # The public API is compared with it (ADR-0017), and what a refactor rewrote is told apart by
    # it (S88). Only its SHA; its report is measured again from git, never read from `runs/`.
    api_base: str | None
    # The commit the run started from: what the run changed is told from it (H2 of 0.20.0).
    started_at: str | None
    # What the implementer and the refactor hear of the tests only the CI runs (S58).
    ci_only_rule: str
    # Where the last verification that passed left its reports: which test files each JUnit ran.
    verified_step: str | None
    # Where its second run left the reports of the controls it ran again (ADR-0026): they ran
    # more tests than the first, and what no control executed reads them first.
    waited_step: str | None
    # The person's tests that wait for a scenario (ADR-0026, `waits_record`): from the blocking
    # controls on HEAD before the run, then from each verification that passed. Read from here,
    # never from `runs/`, so a resume keeps it.
    person_waits: dict[str, list[dict[str, str]]]
    # The scenarios a second run held from turning green without their implementer, and why:
    # their quarantine says the second run couldn't prove them.
    person_held: Annotated[dict[str, str], merge_dict]
    # The check at the run's end (0.38.0, `run_stage_record`): over which HEAD and tree, what
    # blocked and why, and where its reports are. No reducer: only `verify_run` writes it, and
    # writing it again after a cut writes the same.
    run_stage: dict[str, Any] | None
    # The steps that name an entry point and the red didn't tell of, by scenario, and the HEAD
    # over which the run's end observed them (0.39.0): never twice over the same one.
    entries_untold: dict[str, list[int]]
    entries_observed: str | None
    # How long the run's last whole run of the acceptance took, in ms (0.38.0): the sealed red's
    # or the last verification's that ended. The agent's prompt tells it; nothing decides with it.
    acceptance_ms: int | None
    # A service Lictor doesn't start that didn't answer (0.39.0, ADR-0031): which one went silent
    # over which candidate's tree (`Unanswered.record`), until a verification ends without a
    # pause; and, while the run is paused for it, which one and what the last call had left.
    external_unanswered: dict[str, str] | None
    external_pause: dict[str, Any] | None


class Invocation:
    """Where this invocation of `lictor run` started: what the run had spent, and when.

    The command sets it before each invocation; the budget counts from it (S61).
    """

    def __init__(self) -> None:
        self.cost_usd = 0.0
        self.at: datetime | None = None

    def begin(self, cost_usd: float, at: datetime) -> None:
        self.cost_usd, self.at = cost_usd, at


class _WriteRules(TypedDict):
    """The fields of a `VerifyAttemptRequest` that say what an attempt may write."""

    paths_writable: Sequence[str]
    paths_protected: Sequence[str]
    paths_generated: Sequence[str]
    paths_driver: Sequence[str]
    suppressions: Sequence[str]
    forbidden_paths: Sequence[str]
    banned_patterns: Sequence[str]
    harness_roots: Sequence[str]
    harness_named: Sequence[str]


class _Verification(TypedDict):
    """The fields of a `VerifyAttemptRequest` that say what verifies an attempt: the controls,
    and the acceptance with the services it needs."""

    controls: Sequence[Control]
    acceptance_run: str
    acceptance_needs: Sequence[str]
    acceptance_timeout_s: int


class _AgentLimits(TypedDict):
    """How every agent call is made: with what model and tools, and for how long."""

    model: str
    effort: Effort | None
    allowed_tools: Sequence[str]
    max_turns: int
    timeout_s: int


class _AgentCall(_AgentLimits):
    """The fields the implementer's request and the refactor's share: how the agent is called,
    and what it may write."""

    paths_writable: Sequence[str]
    paths_protected: Sequence[str]
    generated: Generated
    ci_only: str
    paths_driver: Sequence[str]
    suppressions: Sequence[str]
    acceptance_run: str
    acceptance_select: str | None


@dataclass(frozen=True)
class GraphContext:
    """Dependency injection container for the LangGraph orchestration layer."""

    project_root: Path
    paths_writable: Sequence[str]
    paths_protected: Sequence[str]
    paths_driver: Sequence[str]
    suppressions: Sequence[str]
    driver_hints: str
    hints: str
    models: RoleModels  # each role's model and effort
    allowed_tools: Sequence[str]
    max_turns: TurnLimits
    timeout_s: int
    max_attempts: int
    max_driver_attempts: int
    error_max_chars: int
    acceptance_run: str
    acceptance_timeout_s: int
    # Only the `attempt` controls: the `check` ones never run in a run (ADR-0007).
    controls: tuple[Control, ...]
    prepare_driver: PrepareDriver
    check_red: CheckRed
    implement_scenario: ImplementScenario
    verify_attempt: VerifyAttempt
    commit_green: CommitGreen
    quarantine: Quarantine
    preconditions: CheckPreconditions
    spec_source: SpecSource
    spec_history: SpecHistory
    vcs: Vcs
    executor: Executor
    event_log: EventLog
    clock: Clock
    # What passes at the end, judged again and asserted by a person (0.33.0).
    assert_scenarios: AssertScenarios
    profile_name: str = ""
    # What narrows the acceptance to one scenario's test in the agent's loop, if anything.
    acceptance_select: str | None = None
    # The services the acceptance needs (0.38.1): each verification and red run starts them.
    acceptance_needs: Sequence[str] = ()
    # The services declared (0.39.0): the driver's prompt tells those the acceptance needs.
    services: Sequence[Declared] = ()
    # Whether the implementer checks with the whole acceptance (`acceptance.agent_whole`, 0.38.0).
    agent_whole: bool = True
    # The branch of a linked worktree, which the person integrates, as the run starts (its end
    # fills `reached_end` and `empty`); None in a normal checkout.
    result: ResultBranch | None = None
    build_report: BuildReport | None = None
    acceptance_failure_exit_codes: Sequence[int] = (1,)
    forbidden_paths: Sequence[str] = ()
    driver_exempt_paths: Sequence[str] = ()
    banned_patterns: Sequence[str] = ()
    oracle: RedOracle = field(default_factory=RedOracle)
    map_link: MapLink = "name"
    impostors: Impostors | None = None
    declared_impostors: bool = False
    interface_impostor: InterfaceImpostor | None = None
    targets_variable: str | None = None
    # The controls only `lictor check` runs: a run names them, in `run.started` and the reason.
    check_controls: tuple[Control, ...] = ()
    # Only to ask which plugins load, so the agent hears of no minimum the run skips (F55).
    environment: VerificationCommands | None = None
    # The refactor after each implemented green (ADR-0010); without its use cases there is none.
    refactor_scenario: RefactorScenario | None = None
    commit_refactor: CommitRefactor | None = None
    refactor_hints: str = ""
    code_paths: CodePaths = NO_CODE  # where the code is: a refactor stays in its own (F84)
    # The consolidation of the work's design at the end of the run (0.36.0), with the refactor on.
    consolidate_run: ConsolidateRun | None = None
    commit_consolidation: CommitConsolidation | None = None
    consolidation_attempts: int = 0
    # The profile's files, copied next to an agent call whose `agent_run` names them (ADR-0013).
    agent_files: Sequence[Path] = ()
    # The project's hints scoped to some feature files: each agent hears those of its scenarios.
    scoped_hints: tuple[ScopedHint, ...] = ()
    # Where the work will be integrated (`api.base`, H4 of 0.20.0): the API is compared with where
    # the run's start left it.
    api_base_ref: str | None = None
    # What the run changed that no control executed, told once it ends (H2 of 0.20.0).
    unexecuted: UnexecutedSurvey | None = None
    # What one invocation may spend, and where this one started (S61, ADR-0023).
    budget: Budget = field(default_factory=Budget)
    invocation: Invocation = field(default_factory=Invocation)
    generated: Generated = NO_GENERATED  # new files only, and their generators (ADR-0024)
    # The harness's paths, computed from HEAD when the run's preconditions are checked (P3).
    harness: HarnessClosure | None = None
    # The controls of the run's end, and what runs them once over its HEAD (0.38.0): never in an
    # attempt, so nothing that `controls` feeds sees them.
    run_controls: tuple[Control, ...] = ()
    verify_run: VerifyRun | None = None
    # What reads the JUnit reports of the verified step, for the measured pyramid at the end,
    # and the acceptance's suite budget, kept with each run of it (0.38.0).
    readers: ReportReaders | None = None
    acceptance_budget_s: int | None = None
    # Whether the `lictor.json` of a commit allows an assertion without a terminal (0.38.2): read
    # from the commit the run started from, never from the tree.
    unattended_at: Callable[[str], bool] = allows_nothing
    # The project's entry points, and what observes at the run's end the steps no red reached
    # (0.39.0, ADR-0029); None with none in process, or a profile that can't observe them.
    entry_points: Sequence[EntryPoint] = ()
    observe_entries: ObserveEntries | None = None

    @property
    def refactor(self) -> bool:
        """Whether every implemented green goes through a refactor."""
        return self.refactor_scenario is not None and self.commit_refactor is not None

    @property
    def consolidate(self) -> bool:
        """Whether the run consolidates its work's design before its end (0.36.0)."""
        return (
            self.refactor
            and self.consolidate_run is not None
            and self.commit_consolidation is not None
            and self.consolidation_attempts > 0
        )


def _verified_step(res: VerifyResult) -> dict[str, Any]:
    """Where a verification that passed left its reports; one that failed changes nothing.

    The verification that decided: after Lictor's fix, the one of the fixed tree (S71); and
    where its second run left the controls it ran again (ADR-0026), if it ran one.
    """
    if not res.ok:
        return {}
    waited = res.waited.evidence if res.waited is not None else None
    return {"verified_step": res.reports, "waited_step": waited}


def _waits_after(res: VerifyResult) -> dict[str, Any]:
    """What a verification that passed tells of the person's tests that wait (ADR-0026), and
    what its second run held; one that failed changes nothing."""
    update: dict[str, Any] = {}
    if res.ok and res.person_waits is not None:
        update["person_waits"] = waits_record(res.person_waits)
    if res.ok and res.waited is not None and res.waited.held:
        update["person_held"] = dict(res.waited.held)
    return update


def _acceptance_cost(res: VerifyResult) -> dict[str, Any]:
    """How long a verification's whole acceptance took, for the next prompt (0.38.0), whatever
    its verdict; one that didn't reach it, or didn't end, leaves the last measure."""
    return _took_record(whole_acceptance_ms(res.acceptance))


def _took_record(took: int | None) -> dict[str, Any]:
    """The state's measure of the whole acceptance; nothing measured leaves the last one."""
    return {} if took is None else {"acceptance_ms": took}


def _measured(res: VerifyResult) -> dict[str, Any]:
    """What a verification that passed measured, and where, for its commit to promote (0.36.0);
    one that failed leaves nothing."""
    if not res.ok:
        return {}
    return {
        "measures": measures_record(oracle_measures(res.controls)),
        "step": res.reports,
        # The services Lictor doesn't start it used: each green its commit registers says so.
        **external_record(res.services),
    }


def _raise_pause[R](result: R, pause: ExternalPause | None) -> R:
    """What a verification found, unless a service Lictor doesn't start kept it from judging:
    then the node ends there, and nothing it writes counts against the attempt (ADR-0031)."""
    if pause is not None:
        raise ExternalPauseError(pause)
    return result


# What a pause clears of the last call and a verification still reads: a pause for a service
# Lictor doesn't start keeps it, so the verification it repeats judges as the first would have.
_CALL_FIELDS = ("agent_signal", "agent_status", "agent_detail", "agent_failures")


def _external_paused(state: GraphState, node: str, pause: ExternalPause) -> dict[str, Any]:
    """The state of a pause for a service Lictor doesn't start: the same node goes again, and
    nothing of the attempt changes but which service went silent over it, if it answered."""
    told: dict[str, Any] = {
        "agent_signal": EXTERNAL_SERVICE,
        "agent_detail": pause.text(pause_subject(node, state.get("current") or "")),
        "resume_to": node,
        "external_pause": {
            "service": pause.service,
            "call": {name: state.get(name) for name in _CALL_FIELDS},
        },
    }
    if pause.remember is not None:
        told["external_unanswered"] = pause.remember.record()
    return told


def _resumes_verifying(node: str, verify: "_Node") -> "_Node":
    """A node that verifies: a service Lictor doesn't start that doesn't answer pauses it, and
    any other end forgets the last one that went silent (ADR-0031)."""

    def run(state: GraphState) -> dict[str, Any]:
        try:
            update = verify(state)
        except ExternalPauseError as silent:
            return _external_paused(state, node, silent.pause)
        return {"external_unanswered": None, **update}

    return run


def _external_used(last_verify: Mapping[str, Any]) -> tuple[str, ...]:
    """The services Lictor doesn't start that a commit's verification used (ADR-0031)."""
    return tuple(last_verify.get("external") or ())


def _refactor_verified(res: VerifyResult, baseline: Mapping[str, Measure]) -> dict[str, Any]:
    """What a refactor's verification, a green's or the consolidation's, leaves for its commit:
    the verdict, the candidate, the collaterals and the public names it added (0.36.0)."""
    return {
        "ok": res.ok,
        "failed_at": res.failed_at,
        "condensed_error": res.condensed_error,
        "candidate": asdict(res.candidate) if res.candidate else None,
        "collateral": list(res.collateral),
        "added": refactor_additions(baseline, oracle_measures(res.controls)).record(),
        **_measured(res),
    }


def _refactor_update(res: RefactorScenarioResult, resume_to: str) -> dict[str, Any]:
    """What a refactor's call, a green's or the consolidation's, leaves in the state."""
    return {
        "attempt_tree": res.tree,
        **_agent_update(
            res.agent_result, res.agent_signal, res.agent_failures, resume_to, res.blocked
        ),
        "refactor_declared": dict(res.declared),
    }


def _agent_update(
    result: AgentResult,
    signal: AgentSignal,
    failures: int,
    resume_to: str,
    blocked: HarnessRefusal | None = None,
) -> dict[str, Any]:
    """What an agent's call leaves in the state: how it ended, what it cost, where to resume."""
    return {
        "agent_signal": signal,
        "agent_failures": failures,
        "agent_detail": result.text,
        "agent_status": result.status,
        "totals": _agent_totals(result),
        "resume_to": resume_to,
        **_harness_update(result, blocked),
    }


def _harness_update(result: AgentResult, blocked: HarnessRefusal | None) -> dict[str, Any]:
    """What a call leaves of the person's harness: its declaration, the run's last from then on
    (a call that declared none keeps the one before), and the command that paused the run."""
    [refusal] = refusals_record([blocked]) if blocked is not None else [None]
    update: dict[str, Any] = {"harness_refusal": refusal}
    if result.harness is not None:
        update["harness_sha"] = harness_digest(result.harness)
        update["harness"] = declaration_record(result.harness)
    return update


def _last_harness(state: GraphState) -> HarnessDeclaration | None:
    """The run's last declaration of the harness, which the next call is compared with."""
    return declaration_from_record(state.get("harness"))


def _blocked(exc: CandidateError, resume_to: str) -> dict[str, Any]:
    """A branch that can't take a verified refactor waits for the user at a pause."""
    return {"agent_signal": "blocked", "agent_detail": str(exc), "resume_to": resume_to}


def _promoted(last_verify: Mapping[str, Any]) -> dict[str, Any]:
    """What a commit leaves as HEAD's measures: its verification's, with the tree it measured.

    In the same update as the commit, so a commit repeated after a kill writes the same.
    """
    candidate, measures = last_verify.get("candidate"), last_verify.get("measures")
    if not isinstance(candidate, Mapping) or not isinstance(measures, Mapping):
        return {"head_measures": None}
    return {
        "head_measures": {
            "tree": candidate.get("tree"),
            "measures": dict(measures),
            "step": last_verify.get("step"),
        }
    }


def _limits(state: GraphState) -> list[int]:
    """The complexity limits HEAD was measured with, for the run's last line."""
    return [
        m.findings.limit for m in _baseline(state).values() if isinstance(m.findings, OverLimit)
    ]


def _baseline_step(project_root: Path, state: GraphState) -> Path | None:
    """The directory of HEAD's verification, where its reports are."""
    step = (state.get("head_measures") or {}).get("step")
    return project_root / step if step else None


def _baseline(state: GraphState) -> dict[str, Measure]:
    """What HEAD's verification measured: the green's, for its refactor to compare with."""
    return measures_from_record((state.get("head_measures") or {}).get("measures") or {})


# Each step is on disk before the next one starts. With the default, a background thread writes the
# checkpoint while the agent runs: a kill loses it, and `IntegritySnapshot` sees it as tampering.
DURABILITY: Literal["sync"] = "sync"

# How long a command waits to close its checkpoint. Every write holds the lock for milliseconds;
# one nobody will release (an interrupt between taking it and its node) must not hang the exit.
CLOSE_WAIT_S = 5.0

_SUSPICIOUS_DRIVER = (
    "Posible driver defectuoso, no seguro: en cada intento el test de {sid} falló con un error "
    "lanzado desde el propio driver ({origin}), no desde la implementación. Revisa el driver; "
    "al cambiarlo y confirmarlo, la siguiente ejecución lo reconstruye y lo vuelve a validar."
)


class _GraphNodes:
    """Encapsulates node execution methods with access to GraphContext."""

    def __init__(self, ctx: GraphContext) -> None:
        self.ctx = ctx

    def _unexecuted(self, state: GraphState) -> None:
        """Tell what the run changed that no control executed, once its branch moved (H2)."""
        started = state.get("started_at")
        finder, environment = self.ctx.unexecuted, self.ctx.environment
        if environment is None or not started:
            return
        head = self.ctx.vcs.get_head_sha()
        if head == started:
            return
        if finder is None:
            # Said, not left out: «the run didn't move the branch» would be false (ADR-0020).
            self.ctx.event_log.append(
                new_event(
                    self.ctx.clock,
                    UNEXECUTED,
                    state["run_id"],
                    data=unexecuted_record(UNREAD_BY_PROFILE, started, head),
                )
            )
            return
        reports, at_end = self._final_reports(state)
        evidence = self.ctx.project_root / ".lictor" / "runs" / state["run_id"] / "unexecuted"
        # What this run verified with: its `attempt` controls and the acceptance, and what its end
        # ran over HEAD's tree (0.38.0), never `check`'s.
        executed = tuple(
            dict.fromkeys((*(c.id for c in self.ctx.controls), ACCEPTANCE_ID, *at_end))
        )
        found = finder.execute(environment, (started, head), evidence, reports, executed)
        self.ctx.event_log.append(
            new_event(
                self.ctx.clock,
                UNEXECUTED,
                state["run_id"],
                data=unexecuted_record(found, started, head),
            )
        )

    def _final_reports(
        self, state: GraphState
    ) -> tuple[Callable[[str], Path | None], tuple[str, ...]]:
        """Where the report of each control over the run's final HEAD is, and what the check at
        the run's end ran over HEAD's tree (0.38.0): the one place that answers it.

        The end's ran over the final tree, so its reports come first; then the second run's of
        the last verification that passed, which ran more tests (ADR-0026); then that
        verification's own. Each writer names its files its own way: `CheckProject` by the id,
        `VerifyAttempt` with `control_` before it.
        """
        root = self.ctx.project_root
        step, again = state.get("verified_step"), state.get("waited_step")
        verified = root / step if step else None
        waited = root / again if again else None
        ended = self._run_stage_on_head(state)
        at_end = root / str(ended["step"]) if ended is not None and ended.get("step") else None
        ran = run_selection((*self.ctx.controls, *self.ctx.run_controls)) if at_end else ()

        def reports(command: str) -> Path | None:
            if at_end is not None and command in ran and (at_end / f"{command}.xml").is_file():
                return at_end / f"{command}.xml"
            # A control the second run ran again ran more tests there (ADR-0026).
            if waited is not None and (waited / f"{command}.xml").is_file():
                return waited / f"{command}.xml"
            if verified is None:
                return None
            name = "acceptance.xml" if command == ACCEPTANCE_ID else f"control_{command}.xml"
            return verified / name

        return reports, ran

    def _run_stage_on_head(self, state: GraphState) -> Mapping[str, Any] | None:
        """The check at the run's end when it ran over HEAD's tree; None otherwise. Without
        `run` controls, no question to git."""
        record = state.get("run_stage")
        if not self.ctx.run_controls or not record:
            return None
        head_tree = self.ctx.vcs.get_tree(self.ctx.vcs.get_head_sha())
        return record if record.get("tree") == head_tree else None

    def _run_controls_told(self, state: GraphState) -> RunControls:
        """What an exit tells of the `run` controls: those that fail over HEAD's tree, and those
        it leaves unchecked over a tree the run changed, by the rule that runs them. Without
        `run` controls, not one question to git."""
        if not self.ctx.run_controls:
            return NO_RUN_CONTROLS
        vcs = self.ctx.vcs
        head_tree = vcs.get_tree(vcs.get_head_sha())
        record = state.get("run_stage")
        started = state.get("started_at")
        start_tree = vcs.get_tree(started) if started else None
        verified = record.get("tree") if record else None
        ids = [control.id for control in self.ctx.run_controls]
        return RunControls(
            failed=run_stage_failed_ids(record, head_tree),
            unchecked=run_stage_pending(ids, start_tree, head_tree, verified),
        )

    def _unchecked_record(self, told: RunControls) -> dict[str, Any]:
        """What `run.finished` keeps of the `run` controls this exit left unchecked over a tree
        the run changed; nothing without `run` controls, and the journal is the one before. The
        report says with it why none ran, never by the exit code."""
        return {"run_unchecked": list(told.unchecked)} if self.ctx.run_controls else {}

    def _finish(
        self,
        state: GraphState,
        code: int,
        reason: str,
        *,
        report: bool = True,
        at: Literal["early", "assertion", "end"] = "early",
    ) -> dict[str, Any]:
        """End the run leaving its reason in the journal, the report and the state.

        A run that stops before starting (`report=False`) leaves `report.md` alone: it still holds
        the last run that did something. The reason stays in the journal and on stderr.

        Every exit comes through here, so here the reason tells what the run left to
        `lictor check` (ADR-0007), and, at the end of a run in a linked worktree, how its branch
        gets in. An exit before the end names what is left to assert, never asked (M10); one of
        the assertion's own nodes (`at="assertion"`) already names it.
        """
        if at == "early" and not state.get("assertion_decision"):
            left = to_assert_left(state.get("excluded", {}), state.get("status", {}))
            reason = f"{reason} {unasked_note(left, ending=True)}" if left else reason
        # What stayed open of the design, before what waits and what is left to check.
        design = self._design(state)
        reason = self._with_design(reason, design, state, told=at != "early")
        consolidation = stop_line(state.get("consolidation_outcome"))
        reason = f"{reason} {consolidation}" if consolidation else reason
        reason = _with_waiting(reason, code, state)
        told = self._run_controls_told(state)
        reason = final_reason(
            with_decided_conflict(
                reason, state.get("sealed_conflict"), state.get("conflict_decision")
            ),
            check_ids=[control.id for control in self.ctx.check_controls],
            committed=committed_greens(state.get("status", {}), state.get("green_at_load", [])),
            run=told,
            result=(
                replace(
                    self.ctx.result,
                    reached_end=at != "early",
                    empty=bool(state.get("idle_reason")) and code == int(ExitCode.OK),
                )
                if self.ctx.result
                else None
            ),
        )
        self._unexecuted(state)
        event = new_event(
            self.ctx.clock,
            "lictor.run.finished.v1",
            state["run_id"],
            data={
                "exit_code": code,
                "reason": reason,
                # What stays open on what the work wrote; None: nothing measured it, and
                # `design_gap` says why (0.36.0).
                "design_open": design_record(design),
                "design_gap": design_gap(design),
                "totals": state.get("totals", {}),
                # What still waits, and what the probe's second run held (ADR-0026).
                "person_waits": state.get("person_waits") or {},
                "waited_at_end": held_at_end(state.get("assertion_probe")),
                # How the consolidation ended, or why it never did (0.38.2).
                "consolidation": run_consolidation(
                    state.get("consolidation_outcome"), on=self.ctx.consolidate
                ),
                # The layers of the last verification that passed, measured (0.38.0).
                **self._pyramid(state),
                **self._unchecked_record(told),
            },
        )
        self.ctx.event_log.append(event)
        if report and self.ctx.build_report is not None:
            self.ctx.build_report.execute(
                BuildReportRequest(project_root=self.ctx.project_root, run_id=state["run_id"])
            )
        return {"exit_code": code, "exit_reason": reason}

    def _pyramid(self, state: GraphState) -> dict[str, Any]:
        """The pyramid of the final HEAD's JUnit reports: every JUnit control a layer, those of
        the run's end included, and the acceptance on top, by scenario as the verification maps
        them (0.38.0). Each report is where `_final_reports` finds it, the one resolver that
        `_unexecuted` reads too. It only reads; a run with no verification that passed has none."""
        readers = self.ctx.readers
        if not state.get("verified_step") or readers is None:
            return {}
        where, _ran = self._final_reports(state)

        def cases(command: str) -> tuple[TestCaseResult, ...]:
            path = where(command)
            return tuple(report_cases(readers.junit.read(path))) if path is not None else ()

        reports: dict[str, tuple[TestCaseResult, ...]] = {}
        for control in (*self.ctx.controls, *self.ctx.run_controls):
            if control.report == "junit" and (found := cases(control.id)):
                reports[control.id] = found
        accepted = cases(ACCEPTANCE_ID)
        if accepted:
            reports[ACCEPTANCE_ID] = accepted
        try:
            mapped = map_test_cases_to_scenarios(
                accepted,
                [s["id"] for s in state.get("scenarios", [])],
                self.ctx.map_link,
                _scenario_files(state),
            )
        except DriverError:
            mapped = {}  # the end's scenarios aren't those it verified: no scenario is named
        pyramid = pyramid_of(reports, mapped)
        return {} if pyramid is None else {"pyramid": pyramid_record(pyramid)}

    def _with_design(self, reason: str, design: Design, state: GraphState, *, told: bool) -> str:
        """The reason with what stays open of the design; a run that stopped before any work,
        and moved nothing, says nothing of what it didn't measure."""
        line = design_line(
            design,
            told=told or self._moved(state),
            limits=_limits(state),
            ref=self.ctx.api_base_ref or "",
        )
        # `report` finishes again with the reason of a node that already finished: once is enough.
        return with_sentence(reason, line) if line and line not in reason else reason

    def _design(self, state: GraphState) -> Design:
        """What stays open on what the work wrote, as HEAD measured it; `unmeasured` when what
        was measured isn't HEAD's tree (no verified commit of the run, a commit by hand at a
        pause)."""
        measures = self._head_measures(state)
        base = state.get("api_base")
        if measures is None or not base:
            return "unmeasured"
        return design_open(self.ctx.vcs, base, measures, self._finding_rules())

    def _finding_rules(self) -> FindingRules:
        """What decides a change's findings beside the change, as every verification judges."""
        return FindingRules(
            self.ctx.code_paths,
            ScratchArea(
                tuple(self.ctx.paths_writable),
                (*self.ctx.paths_protected, *self._harness_named()),
                tuple(self.ctx.generated.paths),
                tuple(self.ctx.forbidden_paths),
            ),
            code_controls(self.ctx.controls),
        )

    def _head_measures(self, state: GraphState) -> dict[str, Measure] | None:
        """What HEAD measured, when the state's measures are of HEAD's tree; None otherwise."""
        measured = state.get("head_measures")
        if not measured:
            return None
        if measured.get("tree") != self.ctx.vcs.get_tree(self.ctx.vcs.get_head_sha()):
            return None
        return measures_from_record(measured.get("measures") or {})

    def _moved(self, state: GraphState) -> bool:
        """Whether the run moved its branch: then its last line tells its design."""
        started = state.get("started_at")
        return bool(started) and self.ctx.vcs.get_head_sha() != started

    def preflight(self, state: GraphState) -> dict[str, Any]:
        if state.get("exit_code") is not None:
            return {}
        # The verification environment is built here, before any agent call can be spent.
        start_dir = self.ctx.project_root / ".lictor" / "runs" / state["run_id"] / "start"
        report = self.ctx.preconditions.execute(
            PreconditionsRequest(run_id=state["run_id"], survey_dir=start_dir)
        )
        problems = report.problems
        if problems:
            reason = " ".join(problem.message for problem in problems)
            return self._finish(state, precondition_exit_code(problems), reason, report=False)
        head = self.ctx.vcs.get_head_sha()
        base = head
        if self.ctx.api_base_ref is not None:
            found = resolve_base(self.ctx.vcs, head, self.ctx.api_base_ref)
            if isinstance(found, UnresolvedBase):
                # `CheckPreconditions` says it first; a branch moved since then lands here.
                code = int(ExitCode.PRECONDITION)
                return self._finish(state, code, found.message, report=False)
            base = found

        event = new_event(
            self.ctx.clock,
            "lictor.run.started.v1",
            state["run_id"],
            data={
                "lictor_version": __version__,
                "cli_version": report.cli_version,
                "profile": self.ctx.profile_name,
                "config_hash": state.get("config_hash", ""),
                "check_controls": _control_list(self.ctx.check_controls),
                # Only with them: without `run` controls the journal is the one before (0.38.0).
                **(
                    {"run_controls": _control_list(self.ctx.run_controls)}
                    if self.ctx.run_controls
                    else {}
                ),
                "blind_spots": blind_spots_record(report.blind_spots),
                "dependencies": list(report.dependency_warnings),
                **_inherit_record(report.inherit_warnings),
                "driver_prompt": list(report.prompt_warnings),
                **_start_measures(report),
                "api_start": _api_start(report.api_start),
                "proof": proof_record(report.proof) if report.proof is not None else None,
                # The person's tests that wait on HEAD before the run (ADR-0026).
                "person_waits": waits_record(report.person_waits),
                # The `allow` rules of HEAD's settings a run doesn't apply, by file (D6).
                "ignored_allow": dict(report.ignored_allow),
                # What only a person changes of the agent's harness, and the local files (P3).
                **_harness_paths_record(report.harness_paths),
                # Only when the start's commit allows an assertion without a terminal (0.38.2):
                # without it the journal is the one before.
                **(
                    {"assertion": {"unattended": True, "commit": head}}
                    if self._unattended(head)
                    else {}
                ),
                # What the services did on HEAD, with its controls and in their probe (0.38.3):
                # nothing without one, as in a verification.
                **_services_record(report.services),
            },
        )
        self.ctx.event_log.append(event)
        return {
            "anchor": self._anchor(),
            "api_base": base,
            "started_at": head,
            "ci_only_rule": ci_only_rule(report.blind_spots),
            "person_waits": waits_record(report.person_waits),
        }

    def _unattended(self, commit: str) -> bool:
        """Whether the `lictor.json` of `commit` allows an assertion without a terminal."""
        return bool(commit) and self.ctx.unattended_at(commit)

    def _delegation(self, state: GraphState) -> Delegation:
        """Whether the commit the run started from allows an assertion without a terminal: the
        graph's own check, apart from the command line's (0.38.2)."""
        start = state.get("started_at") or ""
        return delegation(start, at_start=self._unattended(start))

    def _anchor(self) -> dict[str, str]:
        return observe_anchor(self.ctx.vcs, self.ctx.project_root)

    def load_spec(self, state: GraphState) -> dict[str, Any]:
        features_dir = self.ctx.project_root / "features"
        try:
            scenarios = self.ctx.spec_source.load(features_dir)
        except SpecError as exc:
            return {
                **self._finish(state, int(ExitCode.PRECONDITION), f"Spec inválida: {exc}"),
                "seal_ok": False,
            }
        # Every scenario may be due at once, and each control gets them in one variable.
        too_large = due_size_problem(s.id.value for s in scenarios)
        if too_large is not None:
            return {
                **self._finish(state, int(ExitCode.PRECONDITION), too_large),
                "seal_ok": False,
            }

        seal_ok = self.ctx.spec_source.verify_seal(self.ctx.project_root, self.ctx.paths_driver)
        records = self.ctx.spec_history.records()
        classes = self.ctx.spec_history.classify({s.id.value: s.spec_hash for s in scenarios})
        reopened = [sid for sid, cls in classes.items() if cls == "reopened"]
        for sid in reopened:
            self._scenario_event(state, "lictor.scenario.reopened.v1", sid, records[sid].commit)
        retired = list(self.ctx.spec_history.retired(classes.keys()))

        event = new_event(
            self.ctx.clock,
            "lictor.spec.loaded.v1",
            state["run_id"],
            data={
                "scenario_count": len(scenarios),
                "scenarios": [
                    {
                        "id": s.id.value,
                        "name": s.name,
                        "file": s.file,
                        "line": s.line,
                        **_green_of(records, classes, s.id.value),
                    }
                    for s in scenarios
                ],
                "retired": retired,
            },
        )
        self.ctx.event_log.append(event)

        loaded: dict[str, Any] = {
            "scenarios": _scenario_records(scenarios),
            "status": {
                sid: "green" if cls == "green" else "pending" for sid, cls in classes.items()
            },
            "reopened": reopened,
            "retired": retired,
            "green_at_load": [sid for sid, cls in classes.items() if cls == "green"],
            "seal_ok": seal_ok,
            "driver_fresh": not seal_ok,
        }
        # Nothing for any agent to write (aip §9.1, 0.36.0): no driver is built, and HEAD's is
        # only run, as a sealed one, so that no green is claimed without passing on HEAD.
        idle = nothing_pending_reason(classes, retired)
        if idle is not None:
            return {**loaded, "driver_fresh": False, "idle_reason": idle}
        if seal_ok:
            return loaded
        return {**loaded, **self._head_first(state, classes, retired)}

    def _head_first(
        self, state: GraphState, classes: Mapping[str, ScenarioClass], retired: Sequence[str]
    ) -> dict[str, Any]:
        """Whether a fresh driver is judged as HEAD holds it before any agent writes one
        (attempt 0, 0.36.0): what HEAD's driver files name is only a hint for that choice."""
        pending = [sid for sid, cls in classes.items() if cls != "green"]
        eligible = may_judge_head_first(classes, retired)
        named = named_in(self._driver_texts(), pending) if eligible else frozenset()
        head_first = judges_head_first(classes, retired, named)
        self.ctx.event_log.append(
            new_event(
                self.ctx.clock,
                "lictor.driver.planned.v1",
                state["run_id"],
                data={
                    "head_first": head_first,
                    "pending": pending,
                    "named": sorted(named) if eligible else None,
                },
            )
        )
        # The red check's node counts from 1 without it: attempt 0 is outside the limit.
        return {"head_first": True, "driver_attempts": HEAD_ATTEMPT} if head_first else {}

    def _driver_texts(self) -> Iterator[str]:
        """The text of each regular file under the driver's paths at HEAD, but the `.feature`
        files. A submodule or a link has no text of its own, and a file that can't be read names
        nothing: the hint never stops a run."""
        vcs = self.ctx.vcs
        for entry in vcs.tree_entries("HEAD"):
            path = entry.path
            if entry.is_file and path_within(path, self.ctx.paths_driver):
                if path.endswith(".feature"):
                    continue
                try:
                    yield vcs.read_bytes("HEAD", path).decode("utf-8", errors="replace")
                except (subprocess.CalledProcessError, OSError):
                    continue

    def _scenario_event(self, state: GraphState, kind: str, sid: str, commit: str) -> None:
        self.ctx.event_log.append(
            new_event(
                self.ctx.clock,
                kind,
                state["run_id"],
                scenario_id=sid,
                data={"commit": commit},
            )
        )

    def _agent_commands(self, check: str | None = None) -> AgentCommands:
        """What the agent runs before it ends, from the controls the run verifies (F83).

        `check` is the implementer's order for its scenario: only it may stand in for the whole
        acceptance, when the person turned that off (0.38.0).
        """
        return agent_commands(
            self.ctx.controls,
            self.ctx.acceptance_run,
            self._agent_tools(check),
            self._installed(),
            narrowed=narrowed_acceptance(self.ctx.agent_whole, check),
        )

    def _agent_tools(self, check: str | None = None) -> tuple[str, ...]:
        """The agent's tools, with an exact rule for each check every attempt runs (S17)."""
        return granted_tools(
            self.ctx.controls,
            self.ctx.acceptance_run,
            self.ctx.allowed_tools,
            self._installed(),
            narrowed=narrowed_acceptance(self.ctx.agent_whole, check),
        )

    def _scenario_check(self, scenario: Scenario) -> str | None:
        """The acceptance narrowed to the implementer's scenario, if its tools admit it."""
        return scenario_check(
            self.ctx.acceptance_run, self.ctx.acceptance_select, scenario.id, self._agent_tools()
        )

    def _installed(self) -> tuple[str, ...]:
        return self.ctx.environment.installed_plugins if self.ctx.environment else ()

    def _agent_limits(self, role: AgentRole, check: str | None = None) -> _AgentLimits:
        choice = self.ctx.models.for_role(role)
        return _AgentLimits(
            model=choice.model,
            effort=choice.effort,
            allowed_tools=self._agent_tools(check),
            max_turns=self.ctx.max_turns.for_role(role),
            timeout_s=self.ctx.timeout_s,
        )

    def _agent_call(
        self, state: GraphState, role: AgentRole, check: str | None = None
    ) -> _AgentCall:
        return _AgentCall(
            **self._agent_limits(role, check),
            paths_writable=self.ctx.paths_writable,
            paths_protected=self.ctx.paths_protected,
            generated=self.ctx.generated,
            ci_only=state.get("ci_only_rule", ""),
            paths_driver=self.ctx.paths_driver,
            suppressions=self.ctx.suppressions,
            acceptance_run=self.ctx.acceptance_run,
            acceptance_select=self.ctx.acceptance_select,
        )

    def _write_rules(self) -> "_WriteRules":
        """What an attempt may write and add, as each verification of one judges it."""
        return _WriteRules(
            paths_writable=self.ctx.paths_writable,
            paths_protected=self.ctx.paths_protected,
            paths_generated=self.ctx.generated.paths,
            paths_driver=self.ctx.paths_driver,
            suppressions=self.ctx.suppressions,
            forbidden_paths=self.ctx.forbidden_paths,
            banned_patterns=self.ctx.banned_patterns,
            harness_roots=self.ctx.executor.harness_roots(),
            harness_named=self._harness_named(),
        )

    def _verification(self) -> _Verification:
        """What verifies an attempt, a refactor's tree or the consolidation's alike."""
        return _Verification(
            controls=self.ctx.controls,
            acceptance_run=self.ctx.acceptance_run,
            acceptance_needs=tuple(self.ctx.acceptance_needs),
            acceptance_timeout_s=self.ctx.acceptance_timeout_s,
        )

    def _harness_named(self) -> Sequence[str]:
        """The exact paths the agent's harness names, which no role may write (P3)."""
        return harness_named(self.ctx.harness)

    def _harness_routes(self) -> HarnessRoutes:
        return HarnessRoutes(self.ctx.executor.harness_roots(), self._harness_named())

    def build_driver(self, state: GraphState) -> dict[str, Any]:
        # Checked before each call of the driver too, not only between scenarios (aip §9.1).
        if (over := self._over_budget(state)) is not None:
            return {"agent_signal": "budget", "agent_detail": over, "resume_to": "build_driver"}
        res = self.ctx.prepare_driver.execute(self.driver_request(state))
        return self._driver_outcome(state, res)

    def driver_request(self, state: GraphState) -> PrepareDriverRequest:
        """What the driver's call is built from; `worst_driver_prompt` builds it the same way."""
        status = state.get("status", {})
        green_ids = [sid for sid, st in status.items() if st == "green"]
        integrated = integrated_files(
            _scenario_files(state), state.get("status", {}), state.get("reopened", [])
        )
        return PrepareDriverRequest(
            last_harness=_last_harness(state),
            project_root=self.ctx.project_root,
            run_id=state["run_id"],
            **self._agent_limits("driver"),
            paths_writable=self.ctx.paths_writable,
            paths_driver=self.ctx.paths_driver,
            paths_protected=self.ctx.paths_protected,
            generated=self.ctx.generated,
            driver_hints=self.ctx.driver_hints,
            hints=self.ctx.hints,
            scoped_hints=self.ctx.scoped_hints,
            pending_files=_pending_files(state),
            interface_impostor=self.ctx.interface_impostor is not None,
            entry_points=self.ctx.entry_points,
            entries_observed=self.ctx.observe_entries is not None,
            declared_impostors=self.ctx.declared_impostors,
            green_ids=green_ids,
            reopened_ids=state.get("reopened", []),
            pending=_pending_scenarios(state),
            retired_ids=state.get("retired", []),
            integrated_files=integrated,
            acceptance_run=self.ctx.acceptance_run,
            acceptance_select=self.ctx.acceptance_select,
            services=self.ctx.services,
            acceptance_needs=self.ctx.acceptance_needs,
            integrated_green_ids=[
                sid for sid, file in _scenario_files(state).items() if file in integrated
            ],
            driver_attempts=state.get("driver_attempts", 0),
            last_error=state.get("last_error"),
            failed_at=state.get("last_failed_at"),
            base=base_from_record(state),
            rejections=rejections_from_record(state.get("driver_rejections")),
            agent_failures=state.get("agent_failures", 0),
            forbidden_paths=self.ctx.forbidden_paths,
            driver_exempt_paths=self.ctx.driver_exempt_paths,
            harness_named=self._harness_named(),
            max_driver_attempts=self.ctx.max_driver_attempts,
            # Its commit passes the blocking controls before the seal (G3): it hears the fixes
            # as the implementer does, after its checks.
            check_commands=self._agent_commands().checks,
            fixes=self._agent_commands().fixes,
            suppressions=self.ctx.suppressions,
            banned_patterns=self.ctx.banned_patterns,
            due=attempt_due(green_ids),
            # Not in `worst_driver_prompt`'s state: bounded, it stays out of that measure.
            person_tests=waiting_modules(
                _person_waits(state), [sid for sid in status if status[sid] != "green"]
            ),
        )

    def _driver_outcome(self, state: GraphState, res: PrepareDriverResult) -> dict[str, Any]:
        rejected: dict[str, Any] = {
            "driver_from": res.base.tree,
            "driver_discarded": list(res.reverted_files),
            **_lost_base(state, res.base),
        }
        if res.agent_signal == "rejected":
            rejected.update(base_after_call(res.failed_at).record())
            rejected["last_error"] = res.error
            rejected["last_failed_at"] = res.failed_at
            current = DriverRejection(
                res.driver_attempts,
                res.failed_at or "rechazado",
                declared=rejection_note(res.conflict),
            )
            rejections = (*rejections_from_record(state.get("driver_rejections")), current)
            rejected["driver_rejections"] = rejections_record(rejections)
            if res.driver_attempts >= self.ctx.max_driver_attempts:
                reason = driver_exhausted_reason(res.driver_attempts, rejections, res.error or "")
                rejected.update(self._finish(state, int(ExitCode.PRECONDITION), reason))

        return {
            **rejected,
            "attempt_tree": res.tree,
            "driver_attempts": res.driver_attempts,
            **_agent_update(
                res.agent_result,
                res.agent_signal,
                res.agent_failures,
                "build_driver",
                res.blocked,
            ),
            "conflict": state_record(res.conflict),
        }

    def red_check(self, state: GraphState) -> dict[str, Any]:
        all_sids = [ScenarioId(s["id"]) for s in state.get("scenarios", [])]
        try:
            res = self.ctx.check_red.execute(
                CheckRedRequest(
                    project_root=self.ctx.project_root,
                    run_id=state["run_id"],
                    acceptance_run=self.ctx.acceptance_run,
                    acceptance_needs=tuple(self.ctx.acceptance_needs),
                    driver_fresh=state.get("driver_fresh", True),
                    driver_attempts=state.get("driver_attempts", 1),
                    from_head=_from_head(state),
                    max_driver_attempts=self.ctx.max_driver_attempts,
                    driver_paths=self.ctx.paths_driver,
                    all_scenario_ids=all_sids,
                    acceptance_timeout_s=self.ctx.acceptance_timeout_s,
                    error_max_chars=self.ctx.error_max_chars,
                    acceptance_failure_exit_codes=self.ctx.acceptance_failure_exit_codes,
                    tree=state.get("attempt_tree"),
                    scenario_hashes={
                        s["id"]: s.get("spec_hash", "") for s in state.get("scenarios", [])
                    },
                    scenario_files=_scenario_files(state),
                    oracle=self.ctx.oracle,
                    link=self.ctx.map_link,
                    impostors=self.ctx.impostors,
                    declared_impostors=self.ctx.declared_impostors,
                    controls=self.ctx.controls,
                    retired_ids=state.get("retired", []),
                    interface_impostor=self.ctx.interface_impostor,
                    targets_variable=self.ctx.targets_variable,
                    suppressions=self.ctx.suppressions,
                    banned_patterns=self.ctx.banned_patterns,
                    earlier_rejections=rejections_from_record(state.get("driver_rejections")),
                    conflict=self._fresh_conflict(state),
                    repair_from=state.get("driver_from"),
                    waits=_waits(state),
                    person_waits=_person_waits(state),
                    sealed=bool(state.get("seal_ok")),
                    unanswered=Unanswered.of(state.get("external_unanswered")),
                    entry_points=self.ctx.entry_points,
                )
            )
            _raise_pause(res, res.external_pause)
        except DriverError as exc:
            return {**self._driver_stop(state, exc), "last_verify": {"ok": False}}
        except CandidateError as exc:
            return {"agent_signal": "blocked", "agent_detail": str(exc), "resume_to": "red_check"}

        if res.ok:
            sealed = self._sealed_conflict(state)
            return {
                **sealed,
                # Sealed without them: only a person may turn them green (0.33.0).
                "excluded": dict.fromkeys(res.to_assert, TO_ASSERT),
                "last_verify": {"ok": True},
                "status": res.scenario_status,
                "red_signs": res.red_signs,
                "person_held": res.held,
                "entries_untold": res.entries_untold,
                # The whole acceptance on the driver: the first scenario's prompt tells it.
                **_took_record(res.red_ms),
                "last_error": None,
                "last_failed_at": None,
                # Sealed: nothing is left to repair (M16).
                **FROM_HEAD.record(),
                # With nothing pending HEAD's driver ran as sealed, but no seal was written.
                "seal_ok": bool(state.get("seal_ok")) or not state.get("idle_reason"),
                "agent_signal": None,
                "anchor": self._anchor(),
                **self._conflict_pause(state, sealed, res.scenario_status),
            }
        judged = self._judged_conflict(state, res.failed_at)
        if judged is not None:
            return {
                **self._conflict_stop(state, judged, res.last_error or ""),
                "last_verify": {"ok": False},
            }
        rejections = rejections_from_record(state.get("driver_rejections"))
        head = self.ctx.vcs.get_tree("HEAD")
        base = base_after_red(
            res.failed_at,
            state.get("attempt_tree"),
            head,
            state.get("driver_discarded", []),
            judged_head=_from_head(state),
        )
        return {
            "last_verify": {"ok": False},
            "last_error": res.last_error,
            "last_failed_at": res.failed_at,
            **base.record(),
            "driver_rejections": rejections_record(
                (*rejections, *([res.rejection] if res.rejection else []))
            ),
        }

    @staticmethod
    def _fresh_conflict(state: GraphState) -> DeclaredConflict | None:
        """What a fresh driver's call declared, whatever its class; a sealed driver declares
        nothing. Read from the call's own field, which a pause before the red check (a blocked
        branch) leaves, unlike the agent's signal."""
        return (
            conflict_from_record(state.get("conflict")) if state.get("driver_fresh", True) else None
        )

    @classmethod
    def _sealed_conflict(cls, state: GraphState) -> dict[str, Any]:
        """What the state keeps of the attempt just sealed: its driver's declaration, if it is
        told (N1); nothing otherwise."""
        conflict = cls._fresh_conflict(state)
        if conflict is None or not conflict.visible:
            return {}
        return {"sealed_conflict": conflict_record(conflict)}

    @staticmethod
    def _conflict_pause(
        state: GraphState, sealed: Mapping[str, Any], found: Mapping[str, str]
    ) -> dict[str, Any]:
        """Pause right after the seal for a conflict on scenarios still not green (0.32.0).

        Before anything is implemented on it: a person decides at the pause, never the run.
        """
        status = {**state.get("status", {}), **found}
        if not pausing_ids(sealed.get("sealed_conflict"), status):
            return {}
        return {"agent_signal": SEALED_CONFLICT, "agent_detail": "", "resume_to": "pick_next"}

    @classmethod
    def _declared_conflict(cls, state: GraphState) -> DeclaredConflict | None:
        """The conflict a fresh driver declared, if it stops it: judged by its attempt, as the
        implementer's (S37). A conflict with no pending scenario, empty or without the shape
        never stops it (N1, N2)."""
        conflict = cls._fresh_conflict(state)
        return conflict if conflict is not None and conflict.stops else None

    @classmethod
    def _judged_conflict(cls, state: GraphState, failed_at: str | None) -> DeclaredConflict | None:
        """A conflict the driver declared, if its attempt failed where it judges it."""
        return cls._declared_conflict(state) if judges_conflict(failed_at) else None

    def _driver_stop(self, state: GraphState, exc: DriverError) -> dict[str, Any]:
        """A driver that can't go on: with 11 if it declared a conflict its attempt judged, or
        with 10 and the cause, the conflict said as not judged (amendment of ADR-0004)."""
        kind = exc.kind if isinstance(exc, DriverExhaustedError) else None
        judged = self._judged_conflict(state, kind)
        if judged is not None:
            return self._conflict_stop(state, judged, str(exc))
        reason = str(exc)
        declared = self._declared_conflict(state)
        if declared is not None:
            reason = unjudged_conflict_reason(declared, reason)
        return self._finish(state, int(ExitCode.PRECONDITION), reason)

    def _conflict_stop(
        self, state: GraphState, conflict: DeclaredConflict, error: str
    ) -> dict[str, Any]:
        """The driver declared a conflict and its attempt can't be sealed: the person decides,
        and no attempt left is spent working around it."""
        reason = driver_conflict_reason(conflict, error)
        return self._finish(state, int(ExitCode.SPEC_CONFLICT), reason)

    def pick_next(self, state: GraphState) -> dict[str, Any]:
        status = state.get("status", {})
        scenarios = state.get("scenarios", [])
        excluded = state.get("excluded", {})
        for s in scenarios:
            sid = s["id"]
            if (status.get(sid) == "pending" or sid not in status) and sid not in excluded:
                if (over := self._over_budget(state)) is not None:
                    return {
                        "current": None,
                        "agent_signal": "budget",
                        "agent_detail": over,
                        "resume_to": "pick_next",
                    }
                return {
                    "current": sid,
                    "attempt": 0,
                    "failures": [],
                    "attempt_signs": [],
                    "rejected_paths": [],
                    "last_error": None,
                    "last_failed_at": None,
                    "idle_attempts": 0,
                    "last_agent_status": None,
                    "refactor_of": None,
                    "refactor_outcome": None,
                    # What another scenario's attempt left is never this one's to repair.
                    **implement_record(FROM_HEAD),
                }
        return {"current": None}

    def _over_budget(self, state: GraphState) -> str | None:
        """Why this invocation stops before the next scenario, if it went past its budget."""
        started = self.ctx.invocation.at
        if started is None:
            return None
        spent = float(state.get("totals", {}).get("cost_usd", 0.0)) - self.ctx.invocation.cost_usd
        return budget_exceeded(self.ctx.budget, spent, started, self.ctx.clock.now())

    def implement(self, state: GraphState) -> dict[str, Any]:
        current_id = state.get("current")
        if not current_id:
            return {}

        if state.get("seal_ok") and not self.ctx.spec_source.verify_seal(
            self.ctx.project_root, self.ctx.paths_driver
        ):
            return self._finish(
                state,
                int(ExitCode.PRECONDITION),
                "La especificación o el driver cambiaron a mitad de ejecución.",
            )

        scenario = _scenario_of(state, current_id)
        if scenario is None:
            reason = f"El escenario {current_id} no está en la spec cargada"
            return self._finish(state, int(ExitCode.INTERNAL_ERROR), reason)
        green_ids = [sid for sid, st in state.get("status", {}).items() if st == "green"]
        check = self._scenario_check(scenario)

        try:
            res = self.ctx.implement_scenario.execute(
                ImplementScenarioRequest(
                    last_harness=_last_harness(state),
                    project_root=self.ctx.project_root,
                    run_id=state["run_id"],
                    scenario=scenario,
                    attempt=state.get("attempt", 0),
                    **self._agent_call(state, "implement", check),
                    entry_points=self.ctx.entry_points,
                    green_ids=green_ids,
                    guarded_ids=_guarded(state),
                    check_commands=self._agent_commands(check).checks,
                    fixes=self._agent_commands(check).fixes,
                    scenario_check=check,
                    acceptance_ms=state.get("acceptance_ms"),
                    agent_whole=self.ctx.agent_whole,
                    hints=self.ctx.hints,
                    scoped_hints=self.ctx.scoped_hints,
                    last_error=state.get("last_error"),
                    failed_at=state.get("last_failed_at"),
                    idle_attempts=state.get("idle_attempts", 0),
                    agent_failures=state.get("agent_failures", 0),
                    last_agent_status=state.get("last_agent_status"),
                    forbidden_paths=self.ctx.forbidden_paths,
                    max_attempts=self.ctx.max_attempts,
                    controls=self.ctx.controls,
                    installed_plugins=(
                        self.ctx.environment.installed_plugins if self.ctx.environment else ()
                    ),
                    agent_files=self.ctx.agent_files,
                    due=attempt_due(green_ids, current_id),
                    person_tests=waits_for(_person_waits(state), current_id),
                    base=implement_base(state),
                )
            )
        except SealTamperedError as exc:
            return self._finish(state, int(ExitCode.PRECONDITION), str(exc))

        rejected: dict[str, Any] = {}
        if res.agent_signal == "rejected":
            rejected = self._reject_attempt(state, res.attempt, res.failed_at, res.error)

        return {
            **_lost_base(state, res.base, IMPLEMENT_BASE),
            **rejected,
            **_harness_update(res.agent_result, res.blocked),
            "attempt_tree": res.tree,
            "attempt": res.attempt,
            "attempt_slot": res.attempt_slot,
            "agent_signal": res.agent_signal,
            "agent_failures": res.agent_failures,
            "agent_detail": res.agent_result.text,
            "agent_status": res.agent_result.status,
            "last_agent_status": res.agent_result.status,
            "conflict": state_record(res.conflict),
            "totals": _agent_totals(res.agent_result),
            "resume_to": "implement",
        }

    def _reject_attempt(
        self, state: GraphState, attempt: int, failed_at: str | None, error: str | None
    ) -> dict[str, Any]:
        """Fail an attempt that can't even be verified, leaving the same record as verify."""
        self.ctx.event_log.append(
            new_event(
                self.ctx.clock,
                VERIFY_FINISHED,
                state["run_id"],
                scenario_id=state.get("current"),
                data={
                    "role": "implement",
                    "attempt": attempt,
                    "ok": False,
                    "failed_at": failed_at,
                    "controls": {},
                    "acceptance": None,
                    "reverted_files": [],
                    "error": error,
                    "error_path": None,
                    "candidate": None,
                    "tree": None,
                },
            )
        )
        return {
            "last_verify": {"ok": False, "failed_at": failed_at, "condensed_error": error},
            "last_error": error,
            "last_failed_at": failed_at,
            "idle_attempts": 0,  # rejected before any verification: not idle
            "failures": [*state.get("failures", []), None],
            "attempt_signs": [*state.get("attempt_signs", []), None],
            "rejected_paths": [*state.get("rejected_paths", []), None],
            **implement_record(FROM_HEAD),  # tampered or unreadable: nothing to repair
        }

    def _left_to_repair(self, state: GraphState, res: VerifyResult) -> RepairBase:
        """What a verified attempt leaves for the next one (0.39.0): its tree after a gate that
        ran nothing of it, really without the paths `L0-rutas` discarded, so that only an agent
        that makes the change again insists on it."""
        tree = state.get("attempt_tree")
        # With a fix of the profile's (S71) the gates judged another tree, the fixed one, after the
        # attempt's own had run.
        if res.ok or tree is None or res.fixed is not None:
            return FROM_HEAD
        if res.reverted_files:
            tree = self.ctx.vcs.tree_without(tree, res.reverted_files)
        base = base_after_verify(
            res.failed_at,
            tree,
            self.ctx.vcs.get_tree("HEAD"),
            res.reverted_files,
            started_from=state.get("implement_base_tree"),
        )
        return with_status(base, state.get("agent_status"))

    def verify(self, state: GraphState) -> dict[str, Any]:
        current_id = state.get("current")
        if not current_id:
            return {}

        status = state.get("status", {})
        green_ids = [sid for sid, st in status.items() if st == "green"]
        all_sids = [s["id"] for s in state.get("scenarios", [])]

        verified = self.ctx.verify_attempt.execute(
            VerifyAttemptRequest(
                # The public API is compared with the commit the run started from (ADR-0017).
                api_base=state.get("api_base"),
                scenario_id=current_id,
                run_id=state["run_id"],
                role="implement",
                **self._write_rules(),
                **self._verification(),
                green_scenario_ids=green_ids,
                collateral_candidates=collateral_candidates(
                    all_sids, status, state.get("excluded", {})
                ),
                guarded_ids=_guarded(state),
                all_scenario_ids=all_sids,
                scenario_files=_scenario_files(state),
                error_max_chars=self.ctx.error_max_chars,
                attempt=state.get("attempt_slot") or max(state.get("attempt", 1), 1),
                acceptance_failure_exit_codes=self.ctx.acceptance_failure_exit_codes,
                tree=state.get("attempt_tree"),
                link=self.ctx.map_link,
                waits=_waits(state, current_id),
                person_waits=_person_waits(state),
                unanswered=Unanswered.of(state.get("external_unanswered")),
            )
        )
        res = _raise_pause(verified, verified.external_pause)

        verify_duration = verification_duration(res.controls, res.acceptance)
        idle = self._verified(state, current_id, "implement", state.get("attempt", 0), res)
        discarded = list(res.reverted_files) if res.failed_at == "L0-rutas" else None
        rejected_paths = [*state.get("rejected_paths", []), discarded]
        needed = (
            [] if res.ok else paths_only_a_person_can_change(rejected_paths, self.ctx.paths_driver)
        )
        ambiguous = with_mapping(
            state.get("ambiguous_scenarios", []), res.ambiguous, mapped=bool(res.scenario_results)
        )
        reason = person_stop_reason(
            current_id,
            needed,
            ambiguous,
            res.ambiguous,
            RejectedAttempt(self._harness_routes(), state.get("attempt_tree")),
        )
        stop = self._finish(state, int(ExitCode.PRECONDITION), reason) if reason else {}
        return {
            **stop,
            "rejected_paths": rejected_paths,
            "ambiguous_scenarios": ambiguous,
            "last_verify": {
                "ok": res.ok,
                "failed_at": res.failed_at,
                "judged": res.judged,
                "condensed_error": res.condensed_error,
                "candidate": asdict(res.candidate) if res.candidate else None,
                "collateral": list(res.collateral),
                "fixed": list(res.fixed.controls) if res.fixed and res.fixed.applied else None,
                **_guarded_broken(state, res),
                **_measured(res),
            },
            "last_error": res.condensed_error,
            "last_failed_at": res.failed_at,
            **implement_record(self._left_to_repair(state, res)),
            "idle_attempts": idle,
            "failures": [*state.get("failures", []), list(res.failure) if res.failure else None],
            "attempt_signs": [*state.get("attempt_signs", []), res.failure_sign],
            **_verified_step(res),
            **_waits_after(res),
            **_acceptance_cost(res),
            "totals": _verify_totals(verify_duration),
        }

    def commit(self, state: GraphState) -> dict[str, Any]:
        current_id = state.get("current")
        if not current_id:
            return {}

        last_verify = state.get("last_verify") or {}
        verified = last_verify.get("candidate")
        collateral = list(last_verify.get("collateral") or [])
        try:
            committed = self.ctx.commit_green.execute(
                CommitGreenRequest(
                    scenario_id=current_id,
                    run_id=state["run_id"],
                    attempt=state.get("attempt", 1),
                    candidate=Candidate(**verified) if verified else None,
                    collateral=collateral,
                    released=released_from_quarantine(
                        collateral, state.get("status", {}), state.get("reasons", {})
                    ),
                    fixed=tuple(last_verify.get("fixed") or ()),
                    external=_external_used(last_verify),
                    # What it rewrote that was there before the run's base (0.32.0).
                    base=state.get("api_base"),
                    base_ref=self.ctx.api_base_ref,
                    generated=self.ctx.generated.paths,
                    sealed_conflict=state.get("sealed_conflict"),
                )
            )
        except CandidateError as exc:
            return {"agent_signal": "blocked", "agent_detail": str(exc), "resume_to": "commit"}
        greens = dict.fromkeys([current_id, *collateral], "green")
        return {
            "status": greens,
            "agent_signal": None,
            "anchor": self._anchor(),
            "refactor_of": committed.scenario_commit,
            "refactor_outcome": None,
            "refactor_declared": {},
            **_promoted(last_verify),
        }

    def refactor(self, state: GraphState) -> dict[str, Any]:
        """Ask the agent to improve what the scenario left, in a fresh copy of HEAD (ADR-0010)."""
        current_id = state.get("current")
        refactor = self.ctx.refactor_scenario
        if not current_id or refactor is None:
            return {"refactor_outcome": "unchanged"}  # unreachable: route_commit sends none here
        scenario = _scenario_of(state, current_id)
        if scenario is None:
            reason = f"El escenario {current_id} no está en la spec cargada"
            return self._finish(state, int(ExitCode.INTERNAL_ERROR), reason)
        refactor_of = state.get("refactor_of")
        if not refactor_of:
            # `commit` always writes it: HEAD in its place is an empty commit after a collateral.
            reason = f"El refactor de {current_id} no sabe de qué verde parte"
            return self._finish(state, int(ExitCode.INTERNAL_ERROR), reason)
        try:
            res = refactor.execute(
                RefactorScenarioRequest(
                    last_harness=_last_harness(state),
                    project_root=self.ctx.project_root,
                    run_id=state["run_id"],
                    scenario=scenario,
                    attempt_slot=self._green_slot(state),
                    refactor_of=refactor_of,
                    **self._refactor_call(state),
                    entry_points=self.ctx.entry_points,
                    code_paths=self.ctx.code_paths,
                    baseline=_baseline(state),
                    harness_named=self._harness_named(),
                )
            )
        except SealTamperedError as exc:
            return self._finish(state, int(ExitCode.PRECONDITION), str(exc))

        if isinstance(res, RefactorSkipped):
            return self._skipped_refactor(state, scenario, res)
        update = _refactor_update(res, "refactor")
        update["refactor_outcome"] = self._settled_refactor(state, scenario, res)
        return update

    def _settled_refactor(
        self, state: GraphState, scenario: Scenario, res: RefactorScenarioResult
    ) -> RefactorOutcome | None:
        """How a refactor call ends before any verification, recorded; None if it is verified."""
        if res.keeps:
            return None
        settled = settled_without_verifying(res.agent_signal, res.agent_result.status, res.changed)
        if settled is not None:
            failed_at = res.failed_at or (NO_CHANGES if settled == "discarded" else None)
            self._refactored(
                state,
                RefactorRecord(
                    scenario.id.value,
                    settled,
                    self._green_slot(state),
                    failed_at=failed_at,
                    **self._left_open(state, dict(res.declared)),
                ),
            )
        return settled

    def _left_open(
        self,
        state: GraphState,
        declared: Mapping[str, str],
        result: str | None = None,
        measures: Mapping[str, Measure] | None = None,
    ) -> dict[str, Any]:
        """What a refactor left open, measured on what it left, with what it declared (0.36.0).

        Without `result` it left the green: what stays open is the green's own findings.
        """
        refactor_of = state.get("refactor_of")
        if not refactor_of:
            return {"open": None, "declared": dict(declared)}
        baseline = _baseline(state)
        rules = self._finding_rules()
        reasons = declared_reasons(self.ctx.vcs, refactor_of, baseline, rules, declared)
        found = open_after(
            self.ctx.vcs,
            (refactor_of, result or refactor_of),
            baseline if measures is None else measures,
            rules,
            reasons,
        )
        return {"open": found, "declared": dict(declared)}

    def _left_open_told(self, state: GraphState, last_verify: Mapping[str, Any]) -> dict[str, Any]:
        """What a verified refactor left open, before its commit: it only tells, so a failure
        reading it is told as unmeasured and never keeps the refactor from its commit (M3)."""
        declared = state.get("refactor_declared") or {}
        verified = last_verify.get("candidate")
        try:
            return self._left_open(
                state,
                declared,
                verified.get("sha") if isinstance(verified, Mapping) else None,
                measures_from_record(last_verify.get("measures") or {}),
            )
        except Exception as error:  # told with the refactor as unmeasured, and why (M3)
            return {
                "open": None,
                "declared": dict(declared),
                "open_error": f"{type(error).__name__}: {error}",
            }

    def _skipped_refactor(
        self, state: GraphState, scenario: Scenario, skipped: RefactorSkipped
    ) -> dict[str, Any]:
        """Nothing to ask: no call was made. A resume repeats the node and decides the same."""
        record = RefactorRecord(
            scenario.id.value,
            "skipped",
            self._green_slot(state),
            skipped=skipped.reason,
            outside=skipped.outside,
            # Nothing measures the code: not «nothing open» (0.36.0).
            open=None if skipped.reason == "no_measures" else (),
        )
        self._refactored(state, record)
        return {"attempt_tree": None, "agent_signal": None, "refactor_outcome": "skipped"}

    def _refactor_call(self, state: GraphState) -> dict[str, Any]:
        """What a green's refactor and the consolidation ask the agent with alike (0.36.0)."""
        return {
            **self._agent_call(state, "refactor"),
            "green_ids": _greens(state),
            "guarded_ids": _guarded(state),
            "check_commands": self._agent_commands().checks,
            "fixes": self._agent_commands().fixes,
            "hints": self.ctx.hints,
            "scoped_hints": self.ctx.scoped_hints,
            "refactor_hints": self.ctx.refactor_hints,
            "forbidden_paths": self.ctx.forbidden_paths,
            "controls": self.ctx.controls,
            "installed_plugins": self._installed(),
            "agent_failures": state.get("agent_failures", 0),
            "baseline_step": _baseline_step(self.ctx.project_root, state),
            "agent_files": self.ctx.agent_files,
            "due": attempt_due(_greens(state)),
            "acceptance_ms": state.get("acceptance_ms"),
        }

    def _advanced(
        self, collateral: Sequence[str], last_verify: Mapping[str, Any]
    ) -> dict[str, Any]:
        """The state after the branch took a verified refactor: its collaterals green, the anchor
        moved and HEAD's measures promoted."""
        return {
            "status": dict.fromkeys(collateral, "green"),
            "agent_signal": None,
            "anchor": self._anchor(),
            **_promoted(last_verify),
        }

    def _verify_as_refactor(
        self,
        state: GraphState,
        scenario_id: str,
        attempt: int,
        target: RefactorTarget,
        baseline: Mapping[str, Measure],
    ) -> VerifyResult:
        """Verify a refactor's tree, a green's or the consolidation's, with no scenario of its
        own: every green must stay green, and the gates judge both alike (0.36.0)."""
        status = state.get("status", {})
        all_sids = [s["id"] for s in state.get("scenarios", [])]
        verified = self.ctx.verify_attempt.execute(
            VerifyAttemptRequest(
                scenario_id=scenario_id,
                run_id=state["run_id"],
                role="refactor",
                **self._write_rules(),
                **self._verification(),
                green_scenario_ids=[sid for sid, st in status.items() if st == "green"],
                collateral_candidates=collateral_candidates(
                    all_sids, status, state.get("excluded", {})
                ),
                guarded_ids=_guarded(state),
                all_scenario_ids=all_sids,
                scenario_files=_scenario_files(state),
                error_max_chars=self.ctx.error_max_chars,
                attempt=attempt,
                acceptance_failure_exit_codes=self.ctx.acceptance_failure_exit_codes,
                tree=state.get("attempt_tree"),
                link=self.ctx.map_link,
                target=target,
                baseline=baseline,
                code_paths=self.ctx.code_paths,
                api_base=state.get("api_base"),
                waits=_waits(state),
                person_waits=_person_waits(state),
                unanswered=Unanswered.of(state.get("external_unanswered")),
            )
        )
        return _raise_pause(verified, verified.external_pause)

    def verify_refactor(self, state: GraphState) -> dict[str, Any]:
        """Verify the refactor's tree with no scenario of its own: every green must stay green."""
        current_id = state.get("current")
        if not current_id:
            return {}
        refactor_of = state.get("refactor_of")
        if not refactor_of:
            reason = f"El refactor de {current_id} no sabe de qué verde parte"
            return self._finish(state, int(ExitCode.INTERNAL_ERROR), reason)
        target = green_target(
            state["run_id"], current_id, refactor_of, self.ctx.vcs.parent_of(refactor_of)
        )
        res = self._verify_as_refactor(
            state, current_id, self._green_slot(state), target, _baseline(state)
        )
        self._verified(state, current_id, "refactor", self._green_slot(state), res)
        if not res.ok:
            record = RefactorRecord(
                current_id,
                "discarded",
                self._green_slot(state),
                failed_at=res.failed_at,
                **self._left_open(state, state.get("refactor_declared") or {}),
            )
            self._refactored(state, record)
        return {
            "last_verify": _refactor_verified(res, _baseline(state)),
            "refactor_outcome": None if res.ok else "discarded",
            **_verified_step(res),
            **_waits_after(res),
            **_acceptance_cost(res),
            "totals": _verify_totals(verification_duration(res.controls, res.acceptance)),
        }

    def commit_refactor(self, state: GraphState) -> dict[str, Any]:
        """Move the branch to the verified refactor, with the collaterals chained on top of it."""
        current_id = state.get("current")
        committer = self.ctx.commit_refactor
        if not current_id or committer is None:
            return {}
        last_verify = state.get("last_verify") or {}
        verified = last_verify.get("candidate")
        collateral = list(last_verify.get("collateral") or [])
        left = self._left_open_told(state, last_verify)
        try:
            committer.execute(
                CommitRefactorRequest(
                    scenario_id=current_id,
                    run_id=state["run_id"],
                    attempt=self._green_slot(state),
                    candidate=Candidate(**verified) if verified else None,
                    collateral=collateral,
                    released=released_from_quarantine(
                        collateral, state.get("status", {}), state.get("reasons", {})
                    ),
                    refactor_of=state.get("refactor_of"),
                    external=_external_used(last_verify),
                    added=Added.of(last_verify.get("added")),
                    base=state.get("api_base"),
                    base_ref=self.ctx.api_base_ref,
                    open=left["open"],
                    declared=left["declared"],
                    open_error=left.get("open_error"),
                )
            )
        except CandidateError as exc:
            return _blocked(exc, "commit_refactor")
        return {**self._advanced(collateral, last_verify), "refactor_outcome": "applied"}

    def consolidate(self, state: GraphState) -> dict[str, Any]:
        """Ask the refactor's agent to close what the work left open, in a fresh copy of HEAD
        (0.36.0, ADR-0010, point 3); first decide whether there is anything to ask, and whether
        attempts and budget are left."""
        consolidate = self.ctx.consolidate_run
        attempt = state.get("consolidation_attempt") or 0
        work = self._work(state, attempt + 1)
        if consolidate is None or work is None:
            return self._stop_consolidation(state, "unmeasured", attempt, None)
        scope, measures, base, _ = work
        need = refactor_need(scope, measures, code_controls(self.ctx.controls))
        stop = consolidation_stop(
            need,
            attempt=attempt,
            attempts=self.ctx.consolidation_attempts,
            over_budget=self._over_budget(state) is not None,
        )
        found = scope_findings(scope, measures)
        if stop is not None:
            return self._stop_consolidation(state, stop, attempt, tuple(f for _, f in found))
        number = attempt + 1
        try:
            res = consolidate.execute(
                ConsolidateRunRequest(
                    last_harness=_last_harness(state),
                    project_root=self.ctx.project_root,
                    run_id=state["run_id"],
                    attempt=number,
                    attempts=self.ctx.consolidation_attempts,
                    base=base,
                    base_ref=self.ctx.api_base_ref,
                    scope=scope,
                    **self._refactor_call(state),
                    feature_files=sorted({s["file"] for s in state.get("scenarios", [])}),
                    baseline=measures,
                    previous_failure=state.get("consolidation_failure"),
                )
            )
        except SealTamperedError as exc:
            return self._finish(state, int(ExitCode.PRECONDITION), str(exc))
        update = _refactor_update(res, "consolidate")
        if res.keeps:
            # The backend failed, not the work: the attempt isn't counted, and its tree, which
            # no one finished, is never verified.
            return {**update, "attempt_tree": None}
        update["consolidation_attempt"] = number
        return {**update, **self._settled_consolidation(state, res, number, found)}

    def _settled_consolidation(
        self,
        state: GraphState,
        res: RefactorScenarioResult,
        number: int,
        found: Sequence[tuple[str, OpenFinding]],
    ) -> dict[str, Any]:
        """How an attempt ends before any verification, recorded; nothing settled when its tree
        is verified. A discarded one tells the next attempt where it failed."""
        settled = settled_without_verifying(res.agent_signal, res.agent_result.status, res.changed)
        if settled is None:
            return {"consolidation_outcome": None}
        outcome: AttemptOutcome = "unchanged" if settled == "unchanged" else "discarded"
        failed_at = res.failed_at or (NO_CHANGES if settled == "discarded" else None)
        asked = tuple(finding for _, finding in found)
        reasons = reasons_by_key(res.declared, {i: f.key for i, f in found})
        self._consolidated(
            state,
            ConsolidationRecord(
                number,
                outcome,
                stopped="unchanged" if outcome == "unchanged" else None,
                failed_at=failed_at,
                asked=asked,
                open=with_reasons(asked, reasons),
                declared=dict(res.declared),
            ),
        )
        failure = {"failed_at": failed_at, "error": res.error} if outcome == "discarded" else None
        return {
            "attempt_tree": None,
            "consolidation_outcome": outcome,
            "consolidation_failure": failure,
        }

    def _work(
        self, state: GraphState, attempt: int
    ) -> tuple[RefactorScope, dict[str, Measure], str, str] | None:
        """The consolidation's scope over what the work wrote since its base, with HEAD's
        measures and the range; None when nothing measured HEAD."""
        base = state.get("api_base")
        measures = self._head_measures(state)
        if not base or measures is None:
            return None
        head = self.ctx.vcs.get_head_sha()
        target = run_target(state["run_id"], attempt, base, head)
        scope = target_scope(
            self.ctx.vcs, target, measures, self.ctx.code_paths, self._finding_rules().area
        )
        return scope, measures, base, head

    def _stop_consolidation(
        self,
        state: GraphState,
        stop: ConsolidationStop,
        attempt: int,
        left: tuple[OpenFinding, ...] | None,
    ) -> dict[str, Any]:
        """End the consolidation, always recorded with its cause (0.38.2, H8 of P7): the
        terminal and the report tell it after an attempt or by the budget (`told_stop`). The run
        goes on to its end, and never with another exit for it."""
        self._consolidated(state, ConsolidationRecord(attempt, "stopped", stopped=stop, open=left))
        return {"consolidation_outcome": stop, "attempt_tree": None, "agent_signal": None}

    def verify_consolidation(self, state: GraphState) -> dict[str, Any]:
        """Verify the consolidation's tree as a refactor, with the work as its target."""
        attempt = state.get("consolidation_attempt") or 1
        base = state.get("api_base")
        measures = self._head_measures(state)
        if not base or measures is None:
            # HEAD's measures aren't its tree's (a commit by hand at a pause): nothing to judge
            # the attempt against, so the consolidation stops; the run goes on to its end.
            return self._stop_consolidation(state, "unmeasured", attempt, None)
        head = self.ctx.vcs.get_head_sha()
        target = run_target(state["run_id"], attempt, base, head)
        res = self._verify_as_refactor(state, CONSOLIDATION, attempt, target, measures)
        self._verified(state, CONSOLIDATION, "refactor", attempt, res)
        verified = {
            "last_verify": _refactor_verified(res, measures),
            **_verified_step(res),
            **_waits_after(res),
            **_acceptance_cost(res),
            "totals": _verify_totals(verification_duration(res.controls, res.acceptance)),
        }
        if res.ok:
            return {**verified, "consolidation_outcome": None}
        asked = self._findings(state, base, head, measures)
        self._consolidated(
            state,
            ConsolidationRecord(
                attempt,
                "discarded",
                failed_at=res.failed_at,
                asked=asked,
                open=with_reasons(asked, self._reasons(state, base, head, measures)),
                declared=dict(state.get("refactor_declared") or {}),
            ),
        )
        return {
            **verified,
            "attempt_tree": None,
            "consolidation_outcome": "discarded",
            "consolidation_failure": {"failed_at": res.failed_at, "error": res.condensed_error},
        }

    def commit_consolidation(self, state: GraphState) -> dict[str, Any]:
        """Move the branch to the verified consolidation; one that closed nothing is the last.

        What it was asked and left is drawn from git and the state, never from HEAD's tree: after
        a kill that moved the branch, the commit repeats and tells the same.
        """
        committer = self.ctx.commit_consolidation
        if committer is None:
            return {}
        last_verify = state.get("last_verify") or {}
        verified = last_verify.get("candidate")
        candidate = Candidate(**verified) if isinstance(verified, Mapping) else None
        collateral = list(last_verify.get("collateral") or [])
        base = state.get("api_base")
        try:
            asked, left = self._asked_and_left(state, candidate, last_verify)
            open_error = None
        except Exception as error:  # told as unmeasured with the attempt, and why (M3)
            asked, left = (), None
            open_error = f"{type(error).__name__}: {error}"
        try:
            committed = committer.execute(
                CommitConsolidationRequest(
                    run_id=state["run_id"],
                    attempt=state.get("consolidation_attempt") or 1,
                    candidate=candidate,
                    collateral=collateral,
                    released=released_from_quarantine(
                        collateral, state.get("status", {}), state.get("reasons", {})
                    ),
                    external=_external_used(last_verify),
                    base=base,
                    base_ref=self.ctx.api_base_ref,
                    asked=asked,
                    open=left,
                    declared=dict(state.get("refactor_declared") or {}),
                    added=Added.of(last_verify.get("added")),
                    open_error=open_error,
                )
            )
        except CandidateError as exc:
            return _blocked(exc, "commit_consolidation")
        return {
            **self._advanced(collateral, last_verify),
            "consolidation_outcome": committed.stopped or "applied",
            "consolidation_failure": None,
        }

    def _asked_and_left(
        self, state: GraphState, candidate: Candidate | None, last_verify: Mapping[str, Any]
    ) -> tuple[tuple[OpenFinding, ...], tuple[OpenFinding, ...] | None]:
        """What the attempt was asked, on its parent's measures, and what stays open on its own,
        with the reasons it declared; nothing known without a base or a candidate."""
        base = state.get("api_base")
        if not base or candidate is None:
            return (), None
        before = _baseline(state)
        after = measures_from_record(last_verify.get("measures") or {})
        asked = self._findings(state, base, candidate.parent, before)
        reasons = self._reasons(state, base, candidate.parent, before)
        return asked, with_reasons(self._findings(state, base, candidate.sha, after), reasons)

    def _findings(
        self, state: GraphState, base: str, head: str, measures: Mapping[str, Measure]
    ) -> tuple[OpenFinding, ...]:
        """The findings on what the work wrote in `base..head`, as these measures found them."""
        target = run_target(state["run_id"], 0, base, head)
        scope = target_scope(
            self.ctx.vcs, target, measures, self.ctx.code_paths, self._finding_rules().area
        )
        return tuple(finding for _, finding in scope_findings(scope, measures))

    def _reasons(
        self, state: GraphState, base: str, head: str, measures: Mapping[str, Measure]
    ) -> dict[str, str]:
        """The reasons the attempt declared, by the key of the finding each id named: the ids
        are drawn again from what it was asked, which git and the state keep."""
        declared = state.get("refactor_declared") or {}
        if not declared:
            return {}
        target = run_target(state["run_id"], 0, base, head)
        scope = target_scope(
            self.ctx.vcs, target, measures, self.ctx.code_paths, self._finding_rules().area
        )
        return reasons_by_key(declared, {i: f.key for i, f in scope_findings(scope, measures)})

    def _consolidated(self, state: GraphState, record: ConsolidationRecord) -> None:
        self.ctx.event_log.append(consolidated_event(self.ctx.clock, state["run_id"], record))

    def _verified(
        self, state: GraphState, sid: str, role: str, attempt: int, res: VerifyResult
    ) -> int:
        """Record how a verification ended, an attempt's, a refactor's or the consolidation's,
        and whether an attempt was idle, with the idle attempts in a row it makes (0.36.0), which
        it returns: 0 for anything but an implement attempt."""
        idle = (
            idle_streak(state.get("idle_attempts", 0), state.get("agent_signal"), res.failed_at)
            if role == "implement"
            else 0
        )
        self.ctx.event_log.append(
            new_event(
                self.ctx.clock,
                VERIFY_FINISHED,
                state["run_id"],
                scenario_id=None if sid == CONSOLIDATION else sid,
                data={
                    "role": role,
                    "attempt": attempt,
                    "ok": res.ok,
                    "failed_at": res.failed_at,
                    "controls": control_summaries(res),
                    "acceptance": acceptance_record(res.acceptance, self.ctx.acceptance_budget_s),
                    "reverted_files": list(res.reverted_files),
                    "error": res.condensed_error,
                    "error_path": res.error_path,
                    "evidence": res.evidence,
                    "candidate": res.candidate.sha if res.candidate else None,
                    "tree": res.candidate.tree if res.candidate else None,
                    "collateral": list(res.collateral),
                    "fixed": res.fixed.record() if res.fixed else None,
                    # What its services did (0.38.1): nothing without one, as before.
                    **({"services": service_uses_record(res.services)} if res.services else {}),
                    **external_record(res.services),
                    # The consolidation's has no scenario: its phase says whose it is (0.36.0).
                    **({"phase": CONSOLIDATION} if sid == CONSOLIDATION else {}),
                    **_held_passed(state, res),
                    # The second run before its collaterals turned green (ADR-0026).
                    **({"waited": res.waited.record()} if res.waited else {}),
                    **({"idle": idle} if idle else {}),
                },
            )
        )
        return idle

    def _green_slot(self, state: GraphState) -> int:
        """The attempt that turned the current scenario green; its refactor is filed with it."""
        return state.get("attempt_slot") or max(state.get("attempt", 1), 1)

    def _refactored(self, state: GraphState, record: RefactorRecord) -> None:
        self.ctx.event_log.append(refactored_event(self.ctx.clock, state["run_id"], record))

    def quarantine(self, state: GraphState) -> dict[str, Any]:
        current_id = state.get("current")
        if not current_id:
            return {}

        same = _never_moved(state, current_id)
        conflict = conflict_stands(state)
        idle = _last_idle(state)
        reason, details = _quarantine_reason(
            state, current_id, conflict, idle, self.ctx.paths_driver
        )
        details, told = _told_same_as_red(state, current_id, same, conflict, details)
        details = _told_waiting(state, current_id, details)
        broken = (state.get("last_verify") or {}).get("guarded_broken") or []
        if broken:
            # What to look at first: an assertion a person still owes (M6 of the third review).
            details = f"{guarded_quarantine_note(broken)}\n{details}"

        self.ctx.quarantine.execute(
            QuarantineRequest(
                scenario_id=current_id,
                run_id=state["run_id"],
                reason=reason,
                details=details,
                same_as_red=same,
                # The last attempt was idle: the person reads what the agent answered (0.36.0).
                idle_attempts=idle,
                answer=_idle_answer(state, idle, self.ctx.error_max_chars),
            )
        )
        return {
            "status": {current_id: "quarantined"},
            "reasons": {current_id: reason},
            **told,
        }

    def pause(self, state: GraphState) -> dict[str, Any]:
        refusal = state.get("harness_refusal")
        reason = pause_reason(
            state.get("agent_signal"), state.get("agent_status"), harness_blocked=bool(refusal)
        )
        answer = interrupt(
            {
                "reason": reason,
                "resume_to": state.get("resume_to"),
                "detail": state.get("agent_detail", ""),
                "refusal": refusal,
                "service": (state.get("external_pause") or {}).get("service"),
            }
        )
        if reason == EXTERNAL_SERVICE:
            return self._resumed_verification(state)
        cleared = {
            "agent_failures": 0,
            "agent_signal": None,
            "agent_status": None,
            "harness_refusal": None,
        }
        if reason not in (SEALED_CONFLICT, AWAITING_ASSERTION):
            return cleared
        if reason == AWAITING_ASSERTION:
            decided = self.decided_assertion(state, answer)
        else:
            decided = self.decided(state, answer)
        # Anything but a valid decision leaves the signal: `route_pause` pauses again (M5).
        return {**cleared, **decided} if decided is not None else {}

    def _resumed_verification(self, state: GraphState) -> dict[str, Any]:
        """What the last call had left, back for the verification that goes again; or its call
        again, uncounted, if git no longer has the tree it left (ADR-0031)."""
        call = (state.get("external_pause") or {}).get("call") or {}
        tree = state.get("attempt_tree")
        lost = bool(tree) and not self.ctx.vcs.has_tree(str(tree))
        repeated = repeated_call(str(state.get("resume_to")), state) if lost else {}
        return {**call, **repeated, "external_pause": None}

    def decided(self, state: GraphState, answer: object) -> dict[str, Any] | None:
        """Apply the person's decision on the sealed conflict, which `Command(resume=…)` brings.

        The command line checks it first, with the same rules (M8); here anything else, as
        `Command(resume=True)`, decides nothing and the run pauses again (M5), never an error that
        would leave the answer pending for good. A kill before the checkpoint leaves the
        interrupt pending: the same decision is applied again, and the report takes the last
        `conflict.decided`.
        """
        decision = Decision.of(answer)
        if decision is None:
            return None
        if decision.kind == "hold":
            scenario_ids = [s["id"] for s in state.get("scenarios", [])]
            if hold_problem(decision.held, state.get("status", {}), scenario_ids) is not None:
                return None
        self.ctx.event_log.append(
            new_event(
                self.ctx.clock,
                CONFLICT_DECIDED,
                state["run_id"],
                data={**decision.record(), "conflict": state.get("sealed_conflict")},
            )
        )
        return {
            "conflict_decision": decision.record(),
            "excluded": dict.fromkeys(decision.held, HELD),
        }

    def assert_scenarios(self, state: GraphState) -> dict[str, Any]:
        """Judge again, over HEAD, every test left to assert, and ask a person what isn't proved.

        What the interface proves is registered at once, the anchor with it. A test that fails,
        has none, can't be told apart or doesn't check the result can't be asked about: 10. So
        can't a probe that judged nothing. A repeated pass, after a kill that left the proved
        commit (F1), judges those too, and they must still be proved: it never commits them again.
        """
        ids = to_assert_left(state.get("excluded", {}), state.get("status", {}))
        probe = self.ctx.assert_scenarios.probe(
            ProbeRequest(
                run_id=state["run_id"],
                classes={sid: _probe_class(state, sid) for sid in ids},
                scenario_ids=[s["id"] for s in state.get("scenarios", [])],
                scenario_files=_scenario_files(state),
                waits=_waits(state),
                person_waits=_person_waits(state),
            )
        )
        if probe.error is not None:
            _raise_pause(probe, probe.error.external)
            code = (
                ExitCode.ENVIRONMENT_UNAVAILABLE
                if probe.error.environment
                else ExitCode.PRECONDITION
            )
            return self._finish(
                state, int(code), probe_error_reason(ids, probe.error.cause), at="assertion"
            )
        gap = self._registered_in_gap(state, ids)
        unproved_gap = [sid for sid in gap if probe.tests[sid].outcome != "proved"]
        if unproved_gap:
            return self._finish(
                state, int(ExitCode.PRECONDITION), gap_reason(unproved_gap), at="assertion"
            )
        try:
            proved = self._commit_proved(state, probe, gap)
        except CandidateError as exc:
            return {
                "agent_signal": "blocked",
                "agent_detail": str(exc),
                "resume_to": "assert_scenarios",
            }
        return {**proved, **self._after_probe(state, probe, proved)}

    def _registered_in_gap(self, state: GraphState, ids: Sequence[str]) -> list[str]:
        """What a killed pass registered as proved: HEAD's own commit, after the anchor (F1)."""
        return list(self._registered_at_head(state, ids))

    def _registered_at_head(self, state: GraphState, ids: Sequence[str]) -> dict[str, GreenRecord]:
        """What this run registered with HEAD's own commit, after the anchor: a pass a kill cut
        after its commit (F1, M2).

        Only a commit with this run's `Lictor-Run` counts: the last green of a reopened scenario,
        registered before this run, even by a person, is what the run has to decide again (I1).
        """
        head = self.ctx.vcs.get_head_sha()
        if head == state.get("anchor", {}).get("head"):
            return {}
        records = self.ctx.spec_history.records()
        return {
            sid: records[sid]
            for sid in ids
            if sid in records
            and records[sid].commit == head
            and records[sid].run == state["run_id"]
        }

    def _commit_proved(
        self, state: GraphState, probe: AssertionProbe, gap: Sequence[str]
    ) -> dict[str, Any]:
        """Register what the interface proved now; what a killed pass registered stays as is,
        and the journal hears of it if the kill fell before it did (N1)."""
        proved = [test.sid for test in probe.having("proved")]
        new = [sid for sid in proved if sid not in gap]
        if gap:
            head = self.ctx.vcs.get_head_sha()
            registered = Registered(head, state["run_id"], "pause")
            self.ctx.assert_scenarios.announce_proved(registered, gap, probe)
        if new:
            self.ctx.assert_scenarios.commit_proved(probe, new, state["run_id"], "pause")
        if not proved:
            return {}
        return {"status": dict.fromkeys(proved, "green"), "anchor": self._anchor()}

    def _after_probe(
        self, state: GraphState, probe: AssertionProbe, proved: Mapping[str, Any]
    ) -> dict[str, Any]:
        """Stop with 10 on what can't be asked, pause on what a person asserts, or go on."""
        stopping = probe.having(*STOPPING)
        # What the second run held, and why, as each verification's: `status` tells it (M11).
        held = {"person_held": dict(probe.waited.held)} if probe.waited else {}
        if stopping:
            greens = {**state.get("status", {}), **proved.get("status", {})}
            ended = GraphState(**{**state, "status": greens, "assertion_probe": probe.record()})
            unasked = [test.sid for test in probe.having("unproved")]
            stop = stop_reason(stopping, unasked)
            return {**held, **self._finish(ended, int(ExitCode.PRECONDITION), stop, at="assertion")}
        record = {"assertion_probe": probe.record(), "agent_signal": None, **held}
        if not probe.having("unproved"):
            return record
        return {
            **record,
            "agent_signal": AWAITING_ASSERTION,
            "agent_detail": "",
            "resume_to": "commit_assertions",
        }

    def decided_assertion(self, state: GraphState, answer: object) -> dict[str, Any] | None:
        """Apply what the person asserted at the pause, which `Command(resume=…)` brings.

        As the conflict's (M5): anything but a valid decision over what waits decides nothing,
        and the run pauses again. `assertion.decided` goes to the journal before anything else:
        a kill before the checkpoint leaves the interrupt pending, and the command line applies
        the same decision again, read from there.
        """
        probe = state.get("assertion_probe") or {}
        waiting = waiting_tests(probe)
        given = AssertionDecision.of(answer)
        vias = self._delegation(state).vias()
        decision = given.against(waiting, vias) if given is not None else None
        if decision is None:
            return None
        self.ctx.event_log.append(
            new_event(
                self.ctx.clock,
                ASSERTION_DECIDED,
                state["run_id"],
                data=decided_record(
                    decision, str(probe.get("head", "")), [test.sid for test in waiting]
                ),
            )
        )
        return {"assertion_decision": decision.record()}

    def commit_assertions(self, state: GraphState) -> dict[str, Any]:
        """Register what the person asserted, over the tree the probe judged.

        Already registered by this run, in a pass a kill cut after its commit, it only tells the
        journal, if the kill fell before (M2, N1); an older registration of a reopened scenario
        is not this assertion (I1). A HEAD whose tree isn't the probe's would register what
        nobody judged: 10.
        """
        decision = AssertionDecision.of(state.get("assertion_decision"))
        raw = state.get("assertion_probe") or {}
        waiting = waiting_tests(raw)
        vias, held = self._delegation(state).vias(), terminal_only(waiting)
        asserter = decision.asserter(vias, held) if decision is not None else None
        if decision is None or asserter is None:
            return {}
        asserted = list(decision.asserted)
        greens = {"status": dict.fromkeys(asserted, "green"), "agent_signal": None}
        probe = AssertionProbe.of(raw, {test.sid: test for test in waiting})
        run_id = state["run_id"]
        if self._asserted_at_head(state, asserted):
            registered = Registered(self.ctx.vcs.get_head_sha(), run_id, "pause")
            self.ctx.assert_scenarios.announce_asserted(registered, probe, asserted, asserter)
            return {**greens, "anchor": self._anchor()}
        vcs = self.ctx.vcs
        if vcs.get_tree("HEAD") != vcs.get_tree(probe.rev):
            return self._finish(
                state, int(ExitCode.PRECONDITION), moved_reason(asserted, probe.rev), at="assertion"
            )
        try:
            self.ctx.assert_scenarios.commit_asserted(probe, asserted, asserter, run_id, "pause")
        except CandidateError as exc:
            return {
                "agent_signal": "blocked",
                "agent_detail": str(exc),
                "resume_to": "commit_assertions",
            }
        return {**greens, "anchor": self._anchor()}

    def _asserted_at_head(self, state: GraphState, asserted: Sequence[str]) -> bool:
        """Whether HEAD is this run's own commit asserting each one: a kill cut the pass after
        it (M2, N1)."""
        already = self._registered_at_head(state, asserted)
        return all(sid in already and already[sid].asserted_by for sid in asserted)

    def verify_run(self, state: GraphState) -> dict[str, Any]:
        """Observe what the red couldn't tell of the entry points, then run the controls of the
        run's end: each once over the run's HEAD."""
        observed = self._observe_entries(state)
        if observed.get("exit_code") is not None:
            return observed
        checked = self._run_stage(state)
        totals = reduce_totals(observed.get("totals"), checked.get("totals"))
        return {**observed, **checked, **({"totals": totals} if totals else {})}

    def _observe_entries(self, state: GraphState) -> dict[str, Any]:
        """Observe the run's greens whose red left a step untold (0.39.0, ADR-0029); nothing,
        not even an event, without any. It only informs. An environment that changed before
        anything ran ends the run with 40, as for the controls."""
        observe, untold = self.ctx.observe_entries, state.get("entries_untold") or {}
        status = state.get("status", {})
        awaited = {sid: steps for sid, steps in untold.items() if status.get(sid) == "green"}
        if observe is None or not awaited:
            return {}
        run_id, head = state["run_id"], self.ctx.vcs.get_head_sha()
        if state.get("entries_observed") == head or observe.told(run_id, head):
            return {"entries_observed": head}
        ran = observe.execute(run_id, head, awaited)
        if ran.unavailable is not None:
            code = int(ExitCode.ENVIRONMENT_UNAVAILABLE)
            return self._finish(state, code, run_stage_unavailable(ran.unavailable))
        return {"entries_observed": head, "totals": _verify_totals(ran.duration_ms)}

    def _run_stage(self, state: GraphState) -> dict[str, Any]:
        """Run the controls of the run's end once over its HEAD (0.38.0, ADR-0007).

        Only when the run changed the tree the start contract judged and that tree isn't verified
        yet: an empty commit changes nothing a control runs. It commits, retires and marks
        nothing; a failure blames no scenario and ends the run with 20 at `report`. An
        environment that changed before anything ran ends it with 40; one that can't be built
        raises, and a resume runs this node again.
        """
        verify = self.ctx.verify_run
        if not self.ctx.run_controls or verify is None:
            return {}
        vcs = self.ctx.vcs
        head = vcs.get_head_sha()
        tree = vcs.get_tree(head)
        started = state.get("started_at")
        start_tree = vcs.get_tree(started) if started else None
        done = (state.get("run_stage") or {}).get("tree")
        ids = [control.id for control in self.ctx.run_controls]
        if not run_stage_due(ids, start_tree, tree, done):
            return {}
        res = verify.execute(VerifyRunRequest(state["run_id"], _waits(state)))
        if res.unavailable is not None:
            code = int(ExitCode.ENVIRONMENT_UNAVAILABLE)
            return self._finish(state, code, run_stage_unavailable(res.unavailable))
        step = relative_to_project(res.step, self.ctx.project_root) if res.step else ""
        record = run_stage_record(head, tree, res.verdict, step)
        self.ctx.event_log.append(
            new_event(
                self.ctx.clock,
                RUN_VERIFIED,
                state["run_id"],
                data={
                    **record,
                    "controls": {e.control.id: control_record(e) for e in res.entries},
                    "duration_ms": res.duration_ms,
                    **({"services": service_uses_record(res.services)} if res.services else {}),
                },
            )
        )
        return {"run_stage": record, "totals": _verify_totals(res.duration_ms)}

    def report(self, state: GraphState) -> dict[str, Any]:
        exit_val = state.get("exit_code")
        if exit_val is not None:
            return self._finish(state, exit_val, state.get("exit_reason", ""))
        code, reason = run_outcome(
            state.get("status", {}),
            state.get("reasons", {}),
            state.get("excluded", {}),
            state.get("same_as_red", []),
            run_blocked=bool(self._run_controls_told(state).failed),
        )
        idle = state.get("idle_reason")
        if idle and code == int(ExitCode.OK):
            reason = idle
        return self._finish(state, code, reason, at="end")


def _control_list(controls: Sequence[Control]) -> list[dict[str, Any]]:
    """How `run.started` lists the controls of a moment other than `attempt` (ADR-0007)."""
    return [
        {
            "id": control.id,
            "level": control.level,
            "mode": control.mode,
            "min_score": control.min_score,
        }
        for control in controls
    ]


def _green_of(
    records: Mapping[str, GreenRecord], classes: Mapping[str, str], sid: str
) -> dict[str, Any]:
    """Say which commit a green scenario is green from, and whether Lictor made it."""
    if classes.get(sid) != "green":
        return {}
    record = records[sid]
    green = {"commit": record.commit, "by_lictor": record.by_lictor, "run": record.run}
    return {
        "green": {**green, "asserted_by": record.asserted_by, "asserted_via": record.asserted_via}
    }


def _last_idle(state: GraphState) -> int:
    """The idle attempts in a row the scenario ends with, only if its last call was idle.

    A quarantine that doesn't go through `verify` (a declared conflict with no tree to verify)
    would otherwise carry the count, and the answer, of the attempt before it.
    """
    if not is_idle(state.get("agent_signal"), state.get("last_failed_at")):
        return 0
    return state.get("idle_attempts", 0)


def _quarantine_reason(
    state: GraphState, sid: str, conflict: bool, idle: int, paths_driver: Sequence[str]
) -> tuple[QuarantineReason, str]:
    """Why the scenario goes to quarantine, by `quarantine_class`'s precedence, and its text."""
    failures = [(f[0], f[1]) if f else None for f in state.get("failures", [])]
    kind = quarantine_class(
        conflict=conflict, idle_attempts=idle, suspicious=suspicious_driver(failures, paths_driver)
    )
    details = state.get("last_error") or ""
    if kind == "conflict":
        return _conflict_quarantine(state, sid)
    if kind == IDLE_CLASS:
        return IDLE_CLASS, f"{idle_note(idle)}\n{details}"
    if kind == "driver_sospechoso":
        origin = next(f[1] for f in reversed(failures) if f is not None)
        return (
            "driver_sospechoso",
            f"{_SUSPICIOUS_DRIVER.format(sid=sid, origin=origin)}\n{details}",
        )
    return "intentos agotados", details


def _idle_answer(state: GraphState, idle: int, max_chars: int) -> str | None:
    """The end of the agent's last answer when its last attempt was idle (0.36.0), else None."""
    if not idle:
        return None
    return answer_excerpt(state.get("agent_detail") or "", max_chars)


def _conflict_quarantine(state: GraphState, sid: str) -> tuple[QuarantineReason, str]:
    """The quarantine of an agent whose declared conflict stands: about its scenario or rules,
    or about the sealed driver, which only a person may change (S68, 0.33.0)."""
    declared = conflict_from_record(state.get("conflict"))
    reason: QuarantineReason = "spec_conflict"
    details = conflict_text(declared) if declared else ""
    if declared is not None and declared.kind == "driver":
        reason, details = "driver_declarado", driver_declared_text(sid, declared)
    # With a tree, verify judged this very attempt: the conflict stands because it failed.
    if state.get("attempt_tree") and state.get("last_failed_at"):
        details = f"{details}\n\nY el intento no pasa la verificación: falló en " + str(
            state["last_failed_at"]
        )
    return reason, details


def _never_moved(state: GraphState, sid: str) -> bool:
    """Whether every attempt at `sid` that reached the acceptance failed as its red (S69)."""
    return always_as_red(state.get("red_signs", {}).get(sid), state.get("attempt_signs", []))


def _told_same_as_red(
    state: GraphState, sid: str, same: bool, conflict: bool, details: str
) -> tuple[str, dict[str, Any]]:
    """The quarantine's text with the note of a Then that never moved, and what the state keeps
    of it for the run's last line. A declared conflict keeps its own text. Only the person reads
    it: the agent is never told (S69)."""
    if conflict or not same:
        return details, {}
    return f"{same_as_red_text([sid])}\n{details}", {
        "same_as_red": [*state.get("same_as_red", []), sid]
    }


# The exits that tell, under each scenario not green, the person's tests that wait for it.
_TELLS_WAITING: frozenset[int] = frozenset(
    {int(ExitCode.PRECONDITION), int(ExitCode.SPEC_CONFLICT), int(ExitCode.QUARANTINED)}
)


def _told_waiting(state: GraphState, sid: str, details: str) -> str:
    """The quarantine's text with what a person's test that waited for `sid` says (ADR-0026):
    that it never ran before this scenario, and, when the attempt had nothing to write, that
    the second run couldn't prove the tree already met it."""
    notes = []
    held = state.get("person_held", {}).get(sid)
    if held is not None and state.get("last_failed_at") == NO_CHANGES:
        notes.append(unproved_note(sid, held))
    modules = waiting_modules(_person_waits(state), (sid,))
    if modules:
        notes.append(never_ran_note(sid, modules, held))
    return "\n".join([*notes, details]) if notes else details


def _with_waiting(reason: str, code: int, state: GraphState) -> str:
    """An exit of 10, 11 or 30 names, under each scenario not green, the person's tests that
    wait for it (ADR-0026, point 7)."""
    if code not in _TELLS_WAITING:
        return reason
    lines = waiting_at_end(state.get("status", {}), _person_waits(state))
    return "\n".join([reason, *lines]) if lines else reason


def _person_waits(state: GraphState) -> tuple[WaitingTest, ...]:
    """The person's tests that wait for a scenario, as the state keeps them (ADR-0026)."""
    return waits_from_record(state.get("person_waits"))


def _greens(state: GraphState) -> list[str]:
    return [sid for sid, st in state.get("status", {}).items() if st == "green"]


def _probe_class(state: GraphState, sid: str) -> ProbeClass:
    """A reopened scenario's test is the same one: the interface never judges it (ADR-0011)."""
    return "reopened" if sid in state.get("reopened", []) else "new"


def _waits(state: GraphState, scenario: str | None = None) -> WaitRules:
    """What is due in a verification of the run (ADR-0026): every green of the state, those green
    at load too, never a test still to assert; in an attempt, its scenario as well."""
    greens = [sid for sid, st in state.get("status", {}).items() if st == "green"]
    return WaitRules.of(
        attempt_due(greens, scenario),
        [s["id"] for s in state.get("scenarios", [])],
        state.get("retired", []),
    )


def _guarded(state: GraphState) -> list[str]:
    """The tests a person still has to assert: each verification guards them as greens (A1)."""
    return to_assert_left(state.get("excluded", {}), state.get("status", {}))


def _guarded_broken(state: GraphState, res: VerifyResult) -> dict[str, Any]:
    """The guarded tests a failed verification broke, which its quarantine names (M6)."""
    if res.ok or not res.scenario_results:
        return {}
    broken = broken_guarded(_guarded(state), res.scenario_results)
    return {"guarded_broken": broken} if broken else {}


def _held_passed(state: GraphState, res: VerifyResult) -> dict[str, Any]:
    """The held scenarios whose test a passing tree also met, which `report.md` tells (M16)."""
    held = excluded_for(state.get("excluded", {}), HELD)
    passed = [sid for sid in held if res.ok and res.scenario_results.get(sid) == "passed"]
    return {"held_passed": passed} if passed else {}


def _scenario_of(state: GraphState, sid: str) -> Scenario | None:
    """The scenario of the loaded spec with that id, or None if the spec doesn't have it."""
    found = next((s for s in state.get("scenarios", []) if s["id"] == sid), None)
    if found is None:
        return None
    return Scenario(
        id=ScenarioId(found["id"]), name=found["name"], file=found["file"], line=found["line"]
    )


def _lost_base(state: GraphState, used: RepairBase, prefix: str = "driver") -> dict[str, Any]:
    """The base the state drops when the call had to start from HEAD: git no longer has the
    attempt's tree, or HEAD is that tree. A call that spends no attempt keeps it otherwise."""
    if state.get(f"{prefix}_base_tree") is None or used.tree is not None:
        return {}
    return used.record(prefix)


def _agent_totals(result: AgentResult) -> dict[str, Any]:
    """What one agent call adds to the run's totals."""
    return {
        "tokens": tokens_data(result),
        "cost_usd": result.cost_usd or 0.0,
        "agent_duration_ms": result.duration_ms,
        "verify_duration_ms": 0,
    }


def _verify_totals(duration_ms: int) -> dict[str, Any]:
    """What one verification adds to the run's totals."""
    return {
        "tokens": {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0},
        "cost_usd": 0.0,
        "agent_duration_ms": 0,
        "verify_duration_ms": duration_ms,
    }


def _pending_files(state: GraphState) -> list[str]:
    """The feature files the driver writes for: those with a scenario not green, in order."""
    status = state.get("status", {})
    return list(
        dict.fromkeys(
            s["file"] for s in state.get("scenarios", []) if status.get(s["id"]) != "green"
        )
    )


def _scenario_records(scenarios: Sequence[Scenario]) -> list[dict[str, Any]]:
    """What the state keeps of each scenario of the specification."""
    return [
        {"id": s.id.value, "name": s.name, "file": s.file, "line": s.line, "spec_hash": s.spec_hash}
        for s in scenarios
    ]


def _pending_scenarios(state: GraphState) -> list[PendingScenario]:
    """Each scenario not green, in the specification's order (0.36.0)."""
    status = state.get("status", {})
    return [
        PendingScenario(s["file"], s["id"], s.get("name", ""))
        for s in state.get("scenarios", [])
        if status.get(s["id"]) != "green"
    ]


def _scenario_files(state: GraphState) -> dict[str, str]:
    """Each scenario's feature file: the one its test must execute it from."""
    return {s["id"]: s["file"] for s in state.get("scenarios", [])}


def _connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.execute("PRAGMA synchronous = FULL")
    return conn


def get_sqlite_saver(db_path: Path) -> SqliteSaver:
    """Instantiate and configure SqliteSaver with synchronous durability."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    saver = SqliteSaver(_connect(db_path))
    saver.setup()
    return saver


@contextmanager
def writing_checkpoints(db_path: Path) -> Iterator[SqliteSaver]:
    """The saver a command writes with, closed before the command lets go of the project.

    Closing the last connection folds the WAL into the main file and deletes `-wal`. The graph and
    its saver refer to each other, so a connection nobody closes stays open until the collector
    finds them, whenever that is: inside a later `IntegritySnapshot` of the same process it read as
    tampering. `saver.conn` is read at the end because `_reconnected` replaces it, and under the
    saver's lock, so a write in progress ends first.

    The wait is bounded: a Ctrl-C between taking the lock and its node leaves it held for good, and
    waiting for it here would hang the exit the person asked for. Without the lock nothing is
    closed, and the connection stays open until the process ends, as before 0.39.0.
    """
    saver = get_sqlite_saver(db_path)
    try:
        yield saver
    finally:
        if saver.lock.acquire(timeout=CLOSE_WAIT_S):
            try:
                saver.conn.close()
            finally:
                saver.lock.release()


def _database_file(conn: sqlite3.Connection) -> Path | None:
    """The file behind the connection's main database, or None if it lives in memory."""
    row = conn.execute("PRAGMA database_list").fetchone()
    return Path(row[2]) if row is not None and row[2] else None


@contextmanager
def _reconnected(saver: SqliteSaver) -> Iterator[None]:
    """Read the checkpoint through a new connection once code that isn't trusted has run (F19).

    `IntegritySnapshot` restores a tampered checkpoint by writing its old bytes back. The run's
    connection kept descriptors to whatever the tampering left, unlinked `-wal` and `-shm`
    included, and reading the restored main file through them gave `no such table`: the run died
    instead of failing the attempt. So that connection is never read again: it is closed after the
    node and a new one opened. It stays open during the node on purpose: while it lives, a reader
    that may write can't be the last connection, so closing can't fold the WAL into the main file.

    Closing it must leave the files as they are, or the WAL would go into the main file and `-wal`
    would be deleted. The caller holds the saver's lock, so nothing is writing meanwhile.
    """
    try:
        yield
    finally:
        db_path = _database_file(saver.conn)
        if db_path is not None:
            saver.conn.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
            saver.conn.close()
            saver.conn = _connect(db_path)


def read_only_sqlite_saver(db_path: Path) -> SqliteSaver | None:
    """Open the checkpoint for reading only, or None if there is none: nothing here may write.

    A run in progress guards these files, so whoever only looks at them must leave them as they
    were. A connection that may write runs `setup()` and, when it closes, can move the WAL into the
    main file and delete it; read-only, SQLite can do neither. It may still create `-shm`, the
    index readers share, which `IntegritySnapshot` doesn't count.
    """
    if not db_path.is_file():
        return None
    conn = sqlite3.connect(
        f"{db_path.resolve().as_uri()}?mode=ro", uri=True, check_same_thread=False
    )
    conn.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
    saver = SqliteSaver(conn)
    saver.is_setup = True  # its tables exist: the run that wrote them created them
    return saver


def checkpoint_state(db_path: Path, run_id: str) -> tuple[Checkpoint, str]:
    """Say what a run's checkpoint holds, reading it alone: no graph, no `lictor.json` (G8).

    Building the graph to ask `get_state` loads the project's configuration, and a worktree half
    removed had none: the error read as «the run goes on». `exit_code` is enough: only `_finish`
    writes it, and every route goes to END once it is there. A file without tables (a kill between
    creating it and `setup()`) holds no run yet. Returns the state and, when it can't be read, why.
    """
    try:
        saver = read_only_sqlite_saver(db_path)
        if saver is None:
            return "none", ""
        with closing(saver.conn):
            tables = saver.conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'checkpoints'"
            ).fetchone()
            found = saver.get_tuple({"configurable": {"thread_id": run_id}}) if tables else None
    except (sqlite3.Error, ValueError, TypeError, KeyError) as exc:
        return "unreadable", str(exc) or type(exc).__name__
    values = found.checkpoint.get("channel_values", {}) if found is not None else {}
    if not values:
        return "none", ""
    return ("finished" if values.get("exit_code") is not None else "open"), ""


class _Node(Protocol):
    """A graph node; LangGraph calls `state` by name, which a plain Callable can't say."""

    def __call__(self, state: GraphState) -> dict[str, Any]: ...


def _holding_checkpoint_writes(
    checkpointer: BaseCheckpointSaver[Any] | None,
) -> Callable[[_Node], _Node]:
    """Keep the saver from writing while a node runs code that isn't trusted.

    `DURABILITY` waits for checkpoints, but not for `put_writes`, which LangGraph leaves to a thread
    of its own. Inside a node's `IntegritySnapshot` that write would read as tampering, and copying
    the WAL halfway through it would restore a torn file. The saver takes this lock for every
    write, so one in progress ends before the node starts and one not started waits for it to end.
    Nothing is lost if the run dies meanwhile: the checkpoint after those writes is already stored.
    Still under the lock, the saver reads through a new connection once the node ends.
    """

    def guarded() -> AbstractContextManager[object]:
        if not isinstance(checkpointer, SqliteSaver):
            return nullcontext()
        stack = ExitStack()
        stack.enter_context(checkpointer.lock)
        stack.enter_context(_reconnected(checkpointer))
        return stack

    def holding(node: _Node) -> _Node:
        def run(state: GraphState) -> dict[str, Any]:
            with guarded():
                return node(state)

        return run

    return holding


def worst_driver_prompt(ctx: GraphContext) -> str:
    """The next driver's prompt at its biggest: the scenarios as git leaves them, and the repair
    of a rejection at its worst, as a retry would get it: the error at its cap
    (`error_max_chars`), every pending scenario named as accepted and as left to a person, paths
    Lictor discarded, each list at its own cap, and a problem of the whole driver (0.33.0).

    `doctor` and a new run measure it before any call (0.25.0 learned its size from E2BIG).
    Every scenario green was the worst case while each feature went whole; an integrated one is
    now a line (S65), so the next driver's is the one that counts.
    """
    scenarios = ctx.spec_source.load(ctx.project_root / "features")
    classes = ctx.spec_history.classify({s.id.value: s.spec_hash for s in scenarios})
    ids = [sid for sid, cls in classes.items() if cls != "green"]  # the tests a driver judges
    worst = DriverRejection(
        1, "mapeo", tests=tuple((sid, RESPECIFIED) for sid in ids), accepted=tuple(ids)
    )
    state = GraphState(
        run_id="doctor",
        scenarios=[{"id": s.id.value, "file": s.file, "name": s.name} for s in scenarios],
        status={sid: "green" if cls == "green" else "pending" for sid, cls in classes.items()},
        reopened=[sid for sid, cls in classes.items() if cls == "reopened"],
        driver_attempts=1,
        last_error="x" * ctx.error_max_chars,
        driver_rejections=rejections_record([worst]),
        driver_base_tree="0" * 40,
        driver_base_discarded=["d" * (IDS_MAX_CHARS // 4)] * 8,
    )
    return ctx.prepare_driver.prompt(_GraphNodes(ctx).driver_request(state))


def _after_verifying(*nodes: str) -> dict[Hashable, str]:
    """Where a verification goes: to one of `nodes`, to the end of the run, or to the pause for
    a service Lictor doesn't start (ADR-0031)."""
    return {**{node: node for node in nodes}, "pause": "pause", END: END}


def _add_consolidation(
    builder: StateGraph[Any, Any, Any, Any],
    nodes: _GraphNodes,
    untrusted: Callable[[_Node], _Node],
) -> None:
    """The consolidation at the end of the run (0.36.0): its three nodes and their edges. Its
    call and its verification run what the agent left, held off the checkpoint."""
    builder.add_node("consolidate", untrusted(nodes.consolidate))
    builder.add_node(
        "verify_consolidation",
        untrusted(_resumes_verifying("verify_consolidation", nodes.verify_consolidation)),
    )
    builder.add_node("commit_consolidation", nodes.commit_consolidation)
    builder.add_conditional_edges(
        "consolidate",
        route_consolidate,
        {
            "pause": "pause",
            "consolidate": "consolidate",
            "verify_consolidation": "verify_consolidation",
            "verify_run": "verify_run",
            END: END,
        },
    )
    # A consolidation it stops for nothing to judge it against goes on to the run's end too:
    # before 0.38.0 that route had no edge here.
    builder.add_conditional_edges(
        "verify_consolidation",
        route_verify_consolidation,
        _after_verifying("commit_consolidation", "consolidate", "verify_run"),
    )
    builder.add_conditional_edges(
        "commit_consolidation",
        route_commit_consolidation,
        {"pause": "pause", "consolidate": "consolidate", "verify_run": "verify_run"},
    )


def create_graph(
    context: GraphContext,
    checkpointer: BaseCheckpointSaver[Any] | None = None,
) -> CompiledStateGraph[Any, Any, Any, Any]:
    """Build and compile the 20-node LangGraph execution graph."""
    nodes = _GraphNodes(context)

    def route_preflight(state: GraphState) -> str:
        if state.get("exit_code") is not None:
            return END
        return "load_spec"

    def route_implement_edge(state: GraphState) -> str:
        return route_implement(state, max_attempts=context.max_attempts)

    def route_pick_next_edge(state: GraphState) -> str:
        if state.get("agent_signal") == "budget":
            return "pause"
        if state.get("current") is not None:
            return "implement"
        # Nothing left to implement: the work's design is consolidated (0.36.0), then the run's
        # end is checked (0.38.0), and a person asserts what passes unproved, before the end.
        return route_after_scenarios(state, consolidate=context.consolidate)

    def route_verify_edge(state: GraphState) -> str:
        return route_verify(state, max_attempts=context.max_attempts)

    def route_commit_edge(state: GraphState) -> str:
        return route_commit(state, refactor=context.refactor)

    untrusted = _holding_checkpoint_writes(checkpointer)
    builder = StateGraph(GraphState)

    # It builds the verification environment, which runs code the project's lock file brings in.
    builder.add_node("preflight", untrusted(nodes.preflight))
    # Either may end the run, and the end surveys what it changed (H2 of 0.20.0) in the environment.
    builder.add_node("load_spec", untrusted(nodes.load_spec))
    builder.add_node("build_driver", untrusted(nodes.build_driver))
    builder.add_node("red_check", untrusted(_resumes_verifying("red_check", nodes.red_check)))
    builder.add_node("pick_next", nodes.pick_next)
    builder.add_node("implement", untrusted(nodes.implement))
    builder.add_node("verify", untrusted(_resumes_verifying("verify", nodes.verify)))
    builder.add_node("commit", nodes.commit)
    builder.add_node("refactor", untrusted(nodes.refactor))
    builder.add_node(
        "verify_refactor", untrusted(_resumes_verifying("verify_refactor", nodes.verify_refactor))
    )
    builder.add_node("commit_refactor", nodes.commit_refactor)
    _add_consolidation(builder, nodes, untrusted)
    # The controls of the run's end run project code, as every verification: off the checkpoint.
    builder.add_node("verify_run", untrusted(nodes.verify_run))
    builder.add_node("quarantine", nodes.quarantine)
    builder.add_node("pause", nodes.pause)
    # It runs the whole acceptance, as the red check does: project code, held off the checkpoint.
    builder.add_node(
        "assert_scenarios",
        untrusted(_resumes_verifying("assert_scenarios", nodes.assert_scenarios)),
    )
    builder.add_node("commit_assertions", nodes.commit_assertions)
    builder.add_node("report", untrusted(nodes.report))

    builder.set_entry_point("preflight")

    builder.add_conditional_edges(
        "preflight",
        route_preflight,
        {"load_spec": "load_spec", END: END},
    )
    builder.add_conditional_edges(
        "load_spec",
        route_load_spec,
        {"red_check": "red_check", "build_driver": "build_driver", END: END},
    )
    builder.add_conditional_edges(
        "build_driver",
        route_build_driver,
        {"pause": "pause", "red_check": "red_check", "build_driver": "build_driver", END: END},
    )
    builder.add_conditional_edges(
        "red_check",
        route_red_check,
        {"build_driver": "build_driver", "pick_next": "pick_next", "pause": "pause", END: END},
    )
    builder.add_conditional_edges(
        "pick_next",
        route_pick_next_edge,
        {
            "implement": "implement",
            "pause": "pause",
            "consolidate": "consolidate",
            "verify_run": "verify_run",
        },
    )
    builder.add_conditional_edges(
        "verify_run",
        route_verify_run,
        {"assert_scenarios": "assert_scenarios", "report": "report", END: END},
    )
    builder.add_conditional_edges(
        "assert_scenarios",
        route_assert_scenarios,
        {"pause": "pause", "report": "report", END: END},
    )
    builder.add_conditional_edges(
        "commit_assertions",
        route_commit_assertions,
        {"pause": "pause", "report": "report", END: END},
    )
    builder.add_conditional_edges(
        "implement",
        route_implement_edge,
        {
            "pause": "pause",
            "quarantine": "quarantine",
            "verify": "verify",
            "implement": "implement",
            END: END,
        },
    )
    builder.add_conditional_edges(
        "verify",
        route_verify_edge,
        _after_verifying("commit", "implement", "quarantine"),
    )
    builder.add_conditional_edges(
        "commit",
        route_commit_edge,
        {"pick_next": "pick_next", "pause": "pause", "refactor": "refactor"},
    )
    builder.add_conditional_edges(
        "refactor",
        route_refactor,
        {
            "pause": "pause",
            "refactor": "refactor",
            "verify_refactor": "verify_refactor",
            "pick_next": "pick_next",
            END: END,
        },
    )
    builder.add_conditional_edges(
        "verify_refactor",
        route_verify_refactor,
        _after_verifying("commit_refactor", "pick_next"),
    )
    builder.add_conditional_edges(
        "commit_refactor",
        route_commit_refactor,
        {"pick_next": "pick_next", "pause": "pause"},
    )
    builder.add_edge("quarantine", "pick_next")
    builder.add_conditional_edges(
        "pause",
        route_pause,
        {
            "implement": "implement",
            "build_driver": "build_driver",
            "commit": "commit",
            "red_check": "red_check",
            "refactor": "refactor",
            "commit_refactor": "commit_refactor",
            "consolidate": "consolidate",
            "commit_consolidation": "commit_consolidation",
            "pick_next": "pick_next",
            "pause": "pause",
            "assert_scenarios": "assert_scenarios",
            "commit_assertions": "commit_assertions",
            "verify": "verify",
            "verify_refactor": "verify_refactor",
            "verify_consolidation": "verify_consolidation",
        },
    )
    builder.add_edge("report", END)

    return builder.compile(checkpointer=checkpointer)


def _start_measures(report: PreconditionsReport) -> dict[str, object]:
    """What the start measured, each only when it was: the driver's prompt at its worst against
    the default context (0.38.2), and the project's instructions, which each call's context holds
    and HEAD's of another day aren't this run's (0.39.0)."""
    measures: dict[str, object] = {}
    if report.prompt_measure is not None:
        measures["driver_prompt_measure"] = report.prompt_measure.record()
    if report.instruction_bytes is not None:
        measures["instruction_bytes"] = report.instruction_bytes
    # The entry points and the test base, each only when it is declared (0.39.0).
    return {**measures, **report.foundations}


def _inherit_record(warnings: Sequence[str]) -> dict[str, object]:
    """`run.started`'s `inherit`, only when a variable `lictor.json` asks for is missing."""
    return {"inherit": list(warnings)} if warnings else {}


def _services_record(uses: Sequence[ServiceUse]) -> dict[str, object]:
    """What the services did, as an event carries it: no key without one."""
    return {"services": service_uses_record(uses)} if uses else {}


def _harness_paths_record(paths: HarnessPaths | None) -> dict[str, object]:
    """`run.started`'s `harness_paths` and `local_harness`, when the backend has a harness."""
    if paths is None:
        return {}
    return {"harness_paths": paths.record(), "local_harness": paths.local_record()}


def _api_start(compared: ApiComparison | None) -> dict[str, object] | None:
    """What HEAD already broke against `api.base` at the start (H4 of 0.20.0), if compared."""
    if compared is None or compared.problem is not None:
        return None
    return api_start_record(compared.base, (b.name for b in compared.broken))
