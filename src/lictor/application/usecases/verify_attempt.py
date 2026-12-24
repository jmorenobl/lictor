"""VerifyAttempt use case with deterministic verification pipeline.

Includes ADR-0001 integrity snapshot for state protection.
"""

import json
import os
import shlex
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal

from lictor.application.api_baseline import ApiBaseline, RunIn
from lictor.application.clean_turns import CleanTurns, verification_clone
from lictor.application.control_reports import (
    ControlEvidence,
    ControlRun,
    Judging,
    Place,
    Readings,
    failure_reason,
    not_run,
    run_control,
    served,
    take_turn,
)
from lictor.application.integrity import (
    STATE_TAMPERED,
    IntegritySnapshot,
    describe_tampering,
)
from lictor.application.ports import ReportReaders, Vcs, VerificationCommands
from lictor.application.refactor_scope import target_scope
from lictor.application.run_files import (
    attempt_prefix,
    clone_roots,
    describe_crash,
    fill_report_paths,
    format_output,
    new_step_dir,
    relative_to_project,
    save_output,
    scratch_roots,
    step_evidence,
    verification_tree,
    write_text,
)
from lictor.application.seal import collect_monitored_files
from lictor.application.waited_run import WaitedRun
from lictor.domain.api import ApiBase
from lictor.domain.code_measures import GREEN_SUBJECT, WORK_SUBJECT
from lictor.domain.consolidation import RefactorTarget
from lictor.domain.controls import (
    ACCEPTANCE_ID,
    AgentFix,
    Control,
    RunStep,
    command_controls,
    fix_outside,
    profile_fixes,
    verification_steps,
)
from lictor.domain.errors import (
    AmbiguousMappingError,
    DriverError,
    InternalLictorError,
    SpecError,
)
from lictor.domain.external_service import (
    EXTERNAL_SERVICE,
    ExternalPause,
    Unanswered,
    answering,
    settle,
)
from lictor.domain.failure_sign import reached_sign
from lictor.domain.generated import changed_generated
from lictor.domain.model import (
    AgentResult,
    Candidate,
    CommandOutput,
    ScenarioId,
    TestCaseResult,
)
from lictor.domain.person_tests import (
    WaitedProof,
    WaitingTest,
    WaitRules,
    merged_waits,
    without_scenarios,
)
from lictor.domain.refactor import (
    REFACTOR_REGRESSION,
    Measure,
    oracle_measures,
    refactor_regressions,
    regression_reason,
)
from lictor.domain.refactor_scope import (
    NO_CODE,
    REFACTOR_SCOPE,
    CodePaths,
    excluded_everything,
    out_of_scope,
    out_of_scope_reason,
)
from lictor.domain.results import (
    FIX_OUTSIDE,
    FIX_UNCHANGED,
    AcceptanceRun,
    Block,
    ControlEntry,
    FixRecord,
    NotExecuted,
    Proceed,
    Ran,
    Skipped,
    StateTampered,
    Unjudged,
    VerifyResult,
    consequence,
    control_record,
    fix_failed_reason,
)
from lictor.domain.rules import (
    ACCEPTANCE_ENV,
    HarnessRoutes,
    MapLink,
    acceptance_failure,
    also_ambiguous,
    always_a_persons,
    ambiguous_with_sealed_driver,
    carved_out,
    collateral_greens,
    condense_error,
    control_path_status,
    describe_suppressions,
    forbidden_paths,
    map_test_cases_to_scenarios,
    mapping_failure_reason,
    path_within,
    plugin_skip_reason,
    present_scenarios,
    registration_subject,
    render_full_error,
    routes_rejected,
    suppression_matches,
    suppressions_not_moved,
)
from lictor.domain.scratch import ScratchArea
from lictor.domain.services import (
    Consumer,
    ServiceDown,
    ServiceUse,
    merge_uses,
)
from lictor.domain.verdicts import (
    Crashed,
    Execution,
    report_cases,
    trust,
)
from lictor.domain.waited_proof import WaitedRequest, waits_found

RoleKind = Literal["implement", "driver", "refactor"]


@dataclass(frozen=True, kw_only=True)
class VerifyAttemptRequest:
    """Request payload for VerifyAttempt use case; paths and suppressions come from the profile."""

    scenario_id: str | ScenarioId
    run_id: str
    role: RoleKind = "implement"
    paths_writable: Sequence[str]
    paths_driver: Sequence[str]
    suppressions: Sequence[str]
    controls: Sequence[Control] = field(default_factory=tuple)  # the `attempt` ones
    acceptance_run: str = ""
    acceptance_timeout_s: int = 600
    acceptance_needs: Sequence[str] = ()  # the services the acceptance needs (0.38.1)
    green_scenario_ids: Sequence[str] = field(default_factory=tuple)
    # What a passing tree may also turn green: the pending and the quarantined (S70).
    collateral_candidates: Sequence[str] = field(default_factory=tuple)
    # The tests a person still has to assert (0.33.0, A1): guarded as a green's, never turned green.
    guarded_ids: Sequence[str] = field(default_factory=tuple)
    all_scenario_ids: Sequence[str | ScenarioId] = field(default_factory=tuple)
    scenario_files: Mapping[str, str] = field(default_factory=dict)  # relative to the project
    error_max_chars: int = 4000
    attempt: int = 1
    acceptance_failure_exit_codes: Sequence[int] = (1,)
    forbidden_paths: Sequence[str] = ()
    # The backend's harness roots, already among `forbidden_paths`: here only for `L0-rutas` to
    # tell the agent that a rejected path configures it (0.37.0, P3).
    harness_roots: Sequence[str] = ()
    # The exact paths the harness names, which no role may write, even inside `paths_writable`.
    harness_named: Sequence[str] = ()
    banned_patterns: Sequence[str] = ()
    tree: str | None = None
    link: MapLink = "name"
    # A refactor (ADR-0010): the green it starts from, and what its verification measured.
    # The person's files among the writable paths, which no role may change (S59).
    paths_protected: Sequence[str] = ()
    paths_generated: Sequence[str] = ()  # new files only, and out of the measures (ADR-0024)
    # What a refactor is about (0.36.0): a green's lines or the work's, its candidate's subject
    # and trailers, and its directory. Required with `role="refactor"`, the only role both use.
    target: RefactorTarget | None = None
    baseline: Mapping[str, Measure] = field(default_factory=dict)
    code_paths: CodePaths = NO_CODE  # where the code is: a refactor stays in its own (F84)
    # The commit the run started from, against which the public API is compared (ADR-0017).
    api_base: str | None = None
    api: ApiBase | None = None  # filled in by VerifyAttempt.execute
    # What is due in this verification, for its controls and their cases that wait (ADR-0026):
    # in an attempt the greens and its scenario, in a refactor the greens. None tells nothing.
    waits: WaitRules | None = None
    # What the run's state says waits for a scenario, by the earlier verifications (ADR-0026):
    # this one's controls tell theirs again, and its collaterals some test waits for run again.
    person_waits: Sequence[WaitingTest] = ()
    # What the last pause for a service Lictor doesn't start left, if it was over this attempt.
    unanswered: Unanswered | None = None
    fixed: FixRecord | None = None  # set by VerifyAttempt for the tree its one fix left (S71)
    attempt_tree: str = ""  # `tree` as it came, filled in by VerifyAttempt.execute
    # The services Lictor doesn't start that answered an earlier session of this verification,
    # filled in by VerifyAttempt too (0.39.0): only they can have been taken down by it.
    heard: tuple[str, ...] = ()
    step_dir: Path | None = None  # filled in by VerifyAttempt.execute
    tree_dir: Path | None = None  # filled in by VerifyAttempt.execute


@dataclass(frozen=True)
class _Failure:
    """A failed gate: what the agent reads next is condensed, the rest goes to `runs/`."""

    failed_at: str
    reason: str
    label: str | None = None
    ambiguous: tuple[str, tuple[str, ...]] | None = None  # the sealed driver's, with its cases
    cases: Sequence[TestCaseResult] = ()
    all_cases: Sequence[TestCaseResult] | None = None
    output: str = ""
    controls: tuple[ControlEntry, ...] = ()
    acceptance: AcceptanceRun | None = None
    scenario_results: dict[str, str] = field(default_factory=dict)
    reverted_files: tuple[str, ...] = ()
    failure: tuple[str, str] | None = None
    failure_sign: str | None = None  # see `VerifyResult.failure_sign`


@dataclass(frozen=True)
class _Tampered:
    """A fix that changed the run's state: restored, and the attempt fails at `L0-estado`."""

    changes: tuple[str, ...]


@dataclass(frozen=True)
class _FixFailed:
    """A fix whose command didn't end well: the first failure stays."""

    reason: str


def _with_fix(result: VerifyResult, record: FixRecord) -> VerifyResult:
    """The result with Lictor's fix in it; a failure also tells the agent what the fix did."""
    if result.ok:
        return replace(result, fixed=record)
    error = f"{result.condensed_error}\n\n{record.note()}" if result.condensed_error else None
    return replace(result, fixed=record, condensed_error=error or record.note())


def control_summaries(result: VerifyResult) -> dict[str, dict[str, object]]:
    """What the journal keeps of each control's result, by its id (ADR-0009)."""
    return {entry.control.id: control_record(entry) for entry in result.controls}


def isolated_run_in(environment: VerificationCommands, vcs: Vcs, project_root: Path) -> RunIn:
    """Run a command of the API's measure as any control: in the environment, and saying what it
    changed of the run's state."""

    def run_in(
        command: Sequence[str], tree: Path, timeout_s: int
    ) -> tuple[CommandOutput, tuple[str, ...]]:
        snapshot = IntegritySnapshot(project_root / ".lictor", project_root, vcs)
        output = environment.run(command, tree, timeout_s)
        snapshot.verify_and_restore()
        return output, tuple(snapshot.changes)

    return run_in


@dataclass(frozen=True)
class AgentCopyOutcome:
    """What an agent call left: its result and what could be read from its copy."""

    agent_result: AgentResult
    tree: str | None = None
    tampered: tuple[str, ...] = ()
    unreadable: str | None = None
    reverted: tuple[str, ...] = ()
    # The person's local files of the harness the call changed in its copy, lost with it (P3).
    local_changed: tuple[str, ...] = ()

    @property
    def failed_at(self) -> str:
        return "L0-estado" if self.tampered else "L0-rutas"

    @property
    def error(self) -> str | None:
        return describe_tampering(self.tampered) if self.tampered else self.unreadable


def _scenario_str(scenario_id: str | ScenarioId) -> str:
    return str(scenario_id.value if isinstance(scenario_id, ScenarioId) else scenario_id).strip()


class VerifyAttempt:
    """Deterministic multi-gate verification pipeline for an agent attempt."""

    def __init__(
        self,
        vcs: Vcs,
        environment: VerificationCommands,
        readers: ReportReaders,
        project_root: Path,
        api: ApiBaseline | None = None,
    ) -> None:
        self.vcs = vcs
        self.environment = environment
        self.readers = readers
        self.project_root = project_root
        self.api = api
        # The second run before a collateral some person's test waits for (ADR-0026).
        self.waited = WaitedRun(environment, readers, vcs, project_root)

    def execute(self, req: VerifyAttemptRequest) -> VerifyResult:
        """Run verification steps L0 to Acceptance sequentially."""
        scenario = _scenario_str(req.scenario_id)
        prefix = attempt_prefix(self.project_root, req.run_id, scenario, req.attempt)
        step = self._target(req).step if req.role == "refactor" else "verify"
        step_dir = new_step_dir(prefix.with_name(f"{prefix.name}-{step}"))
        req = replace(req, step_dir=step_dir, attempt_tree=req.tree or "")
        result = self._verify(req, scenario)
        evidence = step_evidence(step_dir, self.project_root)
        return replace(result, evidence=evidence, reports=result.reports or evidence["path"])

    def _verify(self, req: VerifyAttemptRequest, scenario: str) -> VerifyResult:
        gates = self._run_gates(req)
        if not gates.ok:
            return gates

        # Entorno, candidato y clon limpio: nada de lo ignorado o sin versionar cuenta
        env_problem = self._environment_problem(req)
        if env_problem:
            return self._fail(req, _Failure("L0-entorno", env_problem))

        candidate = self._create_candidate(req, scenario)
        req = replace(req, api=self._api_base(req))
        result = self._in_clone(req, candidate)
        if not result.ok:
            return self._fix(req, scenario, candidate, result)

        # The commands above run project code, which can reach the environment as well.
        env_problem = self._environment_problem(req)
        if env_problem:
            changed = _Failure(
                "L0-entorno", env_problem, controls=result.controls, acceptance=result.acceptance
            )
            return replace(self._fail(req, changed), services=result.services)
        collateral = collateral_greens(result.scenario_results, req.collateral_candidates, scenario)
        waits = merged_waits(req.person_waits, waits_found(result.controls))
        after = replace(req, heard=(*req.heard, *answering(result.services)))
        proved, waited_uses = self._prove_waited(after, candidate, collateral, waits)
        # The second run's services are this verification's too, also when it rejects (0.38.3).
        result = replace(result, services=merge_uses(result.services, waited_uses))
        if isinstance(proved, VerifyResult):
            return replace(
                proved,
                controls=result.controls,
                acceptance=result.acceptance,
                services=result.services,
            )
        if proved is not None:
            collateral = list(proved.proved) + [c for c in collateral if c not in proved.candidates]
            waits = without_scenarios(waits, proved.proved)
        if collateral:
            candidate = self._chain_collateral(req, candidate, collateral)
        return replace(
            result,
            candidate=candidate,
            collateral=tuple(collateral),
            person_waits=waits,
            waited=proved,
        )

    def _in_clone(self, req: VerifyAttemptRequest, candidate: Candidate) -> VerifyResult:
        """Run the controls and the acceptance in a clean clone of the candidate, with the
        services they need (0.38.1).

        A service lives between commands, where no command's snapshot watches: with one in the
        plan, a snapshot of the whole session catches what it writes there (D5). Lictor writes no
        file it guards between taking and checking it: `_fail` writes in the step's directory.
        """
        plan = self._consumers(req)
        guard = (
            IntegritySnapshot(self.project_root / ".lictor", self.project_root, self.vcs)
            if any(consumer.needs for consumer in plan)
            else None
        )
        with verification_clone(self.vcs, candidate.sha, self.project_root) as clone:
            # Each command starts from the commit (0.38.2): the base is taken before any service.
            turns = CleanTurns(self.vcs, clone)
            with self.environment.services(clone.tree, plan, self._step_dir(req)) as session:
                place = Place(session, turns)
                result = self._run_commands(replace(req, tree_dir=clone.tree), place)
        result = replace(
            result,
            controls=turns.told(result.controls),
            acceptance=turns.told_acceptance(result.acceptance),
        )
        if session.uses:
            result = replace(result, services=session.uses)
        if guard is None or guard.verify_and_restore():
            down = place.unjudged(result.failed_at, req.controls)
            return result if down is None else self._unanswered(req, result, (down,))
        tampering = _Failure(
            "L0-estado",
            describe_tampering(guard.changes),
            controls=result.controls,
            acceptance=result.acceptance,
        )
        return replace(self._fail(req, tampering), services=result.services)

    def _unanswered(
        self, req: VerifyAttemptRequest, result: VerifyResult, downs: Sequence[ServiceDown]
    ) -> VerifyResult:
        """What a verification tells when a service Lictor doesn't start kept a command from
        being judged (0.39.0): a pause nobody pays, or the attempt's failure if it was already
        paused for leaving that service silent."""
        settled = settle(downs, req.attempt_tree, req.unanswered, req.heard)
        found = _Failure(
            EXTERNAL_SERVICE if isinstance(settled, ExternalPause) else ACCEPTANCE_ID,
            downs[0].reason if isinstance(settled, ExternalPause) else settled,
            controls=result.controls,
            acceptance=result.acceptance,
        )
        pause = settled if isinstance(settled, ExternalPause) else None
        return replace(self._fail(req, found), services=result.services, external_pause=pause)

    def _consumers(self, req: VerifyAttemptRequest) -> list[Consumer]:
        """The commands of the verification in their order, each with the services it needs."""
        steps = verification_steps(req.controls, req.controls, self.environment.installed_plugins)
        controls = [
            Consumer(step.control.id, step.control.needs)
            for step in steps
            if isinstance(step, RunStep)
        ]
        return [*controls, Consumer(ACCEPTANCE_ID, tuple(req.acceptance_needs))]

    def _prove_waited(
        self,
        req: VerifyAttemptRequest,
        candidate: Candidate,
        collateral: Sequence[str],
        waits: Sequence[WaitingTest],
    ) -> tuple[WaitedProof | VerifyResult | None, tuple[ServiceUse, ...]]:
        """Run the blocking controls again for the collaterals a person's test waits for
        (ADR-0026, point 3): what it holds stays pending. What its tests say never fails the
        attempt; a change of the state or of the environment does. None: nothing ran again.
        With it, what the services of that run did."""
        if req.waits is None or not collateral:
            return None, ()
        outcome = self.waited.prove(
            WaitedRequest(
                run_id=req.run_id,
                rev=candidate.sha,
                candidates=collateral,
                controls=req.controls,
                rules=req.waits,
                evidence_dir=self._step_dir(req) / "waited-verify",
                waits=waits,
            )
        )
        if outcome.downs:
            silent = self._unanswered(req, VerifyResult(ok=False), outcome.downs)
            return silent, outcome.services
        if outcome.failed_at is not None:
            failed = self._fail(req, _Failure(outcome.failed_at, outcome.reason))
            return failed, outcome.services
        return outcome.proof if outcome.proof.passes else None, outcome.services

    def _fix(
        self, req: VerifyAttemptRequest, scenario: str, candidate: Candidate, failed: VerifyResult
    ) -> VerifyResult:
        """Apply the profile's fixes once, when the first control to block has one (S71).

        They run in a clean clone of the candidate, in the verification environment and inside
        `IntegritySnapshot`, as any project command. The fixed tree is taken only if it changes
        nothing but files the attempt changed, and then it is verified whole, as a new candidate;
        otherwise the first failure stays, saying why. There is never a second fix.
        """
        fixes = profile_fixes(failed.failed_at, req.controls, self.environment.installed_plugins)
        if not fixes:
            return failed
        if req.fixed is not None:
            return _with_fix(failed, replace(req.fixed, enough=False))
        step_dir = self._step_dir(req)
        fix_dir = new_step_dir(step_dir / "fix")
        record = FixRecord(
            controls=tuple(f.control_id for f in fixes),
            commands=tuple(f.command for f in fixes),
            first_failed_at=failed.failed_at or "",
            first_error_path=failed.error_path,
        )
        applied = self._apply_fixes(req, candidate, fixes, fix_dir)
        if isinstance(applied, _Tampered):
            tampering = _Failure(
                "L0-estado", describe_tampering(applied.changes), controls=failed.controls
            )
            discarded = replace(record, discarded=STATE_TAMPERED.lower())
            stopped = self._fail(replace(req, step_dir=fix_dir), tampering)
            return _with_fix(replace(stopped, services=failed.services), discarded)
        if isinstance(applied, _FixFailed):
            return _with_fix(failed, replace(record, discarded=applied.reason))
        record = self._judge_fix(req, candidate, applied, record, fix_dir)
        if record.discarded is not None:
            return _with_fix(failed, record)
        again = replace(req, tree=applied, heard=answering(failed.services))
        fixed = self._verify_fixed(again, scenario, record, step_dir)
        # The first verification's services ran too, though the fixed one decides (0.38.3).
        return replace(fixed, services=merge_uses(failed.services, fixed.services))

    def _verify_fixed(
        self, req: VerifyAttemptRequest, scenario: str, record: FixRecord, step_dir: Path
    ) -> VerifyResult:
        """Verify the fixed tree whole: this verification decides the attempt, and its reports
        are the ones the refactor's baseline and the run's survey read (S71)."""
        fixed_dir = new_step_dir(step_dir / "fixed-verify")
        result = self._verify(replace(req, fixed=record, step_dir=fixed_dir), scenario)
        reports = relative_to_project(fixed_dir, self.project_root)
        if result.fixed is not None:
            # It failed again at a control with a fix, and already says the fix isn't enough.
            return replace(result, reports=reports)
        return replace(_with_fix(result, record), reports=reports)

    def _judge_fix(
        self,
        req: VerifyAttemptRequest,
        candidate: Candidate,
        fixed_tree: str,
        record: FixRecord,
        fix_dir: Path,
    ) -> FixRecord:
        """Take a fixed tree only if it rewrites nothing but files the attempt changed (S71)."""
        if fixed_tree == candidate.tree:
            return replace(record, discarded=FIX_UNCHANGED)
        files = tuple(self.vcs.changed_paths(candidate.tree, fixed_tree))
        write_text(fix_dir / "files.txt", "".join(f"{path}\n" for path in files))
        attempt = [change.path for change in self.vcs.changes(self._tree(req))]
        outside = tuple(fix_outside(files, attempt))
        if outside:
            return replace(record, files=files, outside=outside, discarded=FIX_OUTSIDE)
        return replace(record, files=files)

    def _apply_fixes(
        self,
        req: VerifyAttemptRequest,
        candidate: Candidate,
        fixes: Sequence[AgentFix],
        fix_dir: Path,
    ) -> str | _FixFailed | _Tampered:
        """Run each fix in a clean clone of the candidate: the tree it leaves, or why not."""
        timeouts = {c.id: c.timeout_s for c in command_controls(req.controls)}
        with verification_tree(self.vcs, candidate.sha, self.project_root) as clone:
            for fix in fixes:
                command = shlex.split(fix.command)
                snapshot = IntegritySnapshot(
                    self.project_root / ".lictor", self.project_root, self.vcs
                )
                output = self.environment.run(command, clone, timeouts[fix.control_id])
                snapshot.verify_and_restore()
                save_output(fix_dir / f"{fix.control_id}.log", command, output)
                if snapshot.changes:
                    return _Tampered(tuple(snapshot.changes))
                if output.timed_out or output.returncode != 0:
                    return _FixFailed(
                        fix_failed_reason(
                            fix.command, output.returncode, timed_out=output.timed_out
                        )
                    )
            return self.vcs.capture(clone)

    def _chain_collateral(
        self, req: VerifyAttemptRequest, candidate: Candidate, collateral: Sequence[str]
    ) -> Candidate:
        """Register on top of the candidate what the same tree also turns green.

        The branch then moves to both at once: no state in between can be left by a crash.
        """
        chained = self.vcs.commit_tree(
            candidate.tree,
            message=registration_subject(collateral, "verde colateral"),
            trailers={
                "Scenario": list(collateral),
                "Lictor-Collateral": candidate.sha,
                "Lictor-Run": req.run_id,
            },
            parent=candidate.sha,
            empty=True,
        )
        return Candidate(chained.sha, candidate.tree, candidate.parent)

    def _api_base(self, req: VerifyAttemptRequest) -> ApiBase | None:
        """The run's base for an API control the verification runs, measured once per run.

        Its command is Lictor's module, but a project may change it, so it runs as any control.
        """
        if self.api is None or req.api_base is None:
            return None
        if not any(control.report == "api" for control in req.controls):
            return None
        run_in = isolated_run_in(self.environment, self.vcs, self.project_root)
        return self.api.base(req.api_base, self.vcs, self.project_root, run_in, self._step_dir(req))

    def _run_gates(self, req: VerifyAttemptRequest) -> VerifyResult:
        """Run L0 over what the agent left: the tree read from its copy, before any project code."""
        if not self.vcs.changes(self._tree(req)):
            return self._fail(req, _Failure("L0-sin-cambios", "El intento no cambia nada"))

        routes_res = self._check_routes(req)
        if not routes_res.ok:
            return routes_res

        if req.role == "refactor":
            scope_res = self._check_scope(req)
            if not scope_res.ok:
                return scope_res

        if req.role != "driver":
            seal_res = self._check_seal(req)
            if not seal_res.ok:
                return seal_res

        return self._check_suppressions(req)

    def _environment_problem(self, req: VerifyAttemptRequest) -> str | None:
        return self.environment.ensure(req.run_id)

    def _run_project_command(
        self,
        cmd: Sequence[str],
        req: VerifyAttemptRequest,
        timeout_s: int,
        services: Mapping[str, str],
    ) -> CommandOutput:
        """A control's command, told what is due (ADR-0026), which the acceptance never is, and
        the ports of the services it needs."""
        due = dict(req.waits.env) if req.waits is not None else {}
        return self.environment.run(
            cmd, self._tree_dir(req), timeout_s, {**due, **services} or None
        )

    def _create_candidate(self, req: VerifyAttemptRequest, scenario: str) -> Candidate:
        # Git tells which greens aren't literally the agent's: Lictor applied a fix (S71).
        fixed = {"Lictor-Fixed": ", ".join(req.fixed.controls)} if req.fixed else {}
        if req.role == "refactor":
            target = self._target(req)
            return self.vcs.commit_tree(
                self._tree(req),
                message=target.subject,
                trailers={**target.trailer_map, **fixed},
            )
        return self.vcs.commit_tree(
            self._tree(req),
            message=f"feat({scenario}): implementar escenario",
            trailers={
                "Scenario": scenario,
                "Lictor-Run": req.run_id,
                "Lictor-Attempts": str(req.attempt),
                **fixed,
            },
        )

    def _run_commands(self, req: VerifyAttemptRequest, place: Place) -> VerifyResult:
        """Run the controls of a run, which are all the `attempt` ones, then the acceptance,
        each from the commit (0.38.2)."""
        entries: list[ControlEntry] = []
        readings = Readings()
        installed = self.environment.installed_plugins
        for step in verification_steps(req.controls, req.controls, installed):
            # Before its path is looked at, or a service reset.
            place.turns.before()
            ctrl_run = take_turn(
                step, readings, lambda run: self._run_present_control(run, req, readings, place)
            )
            entries.append(ctrl_run.entry)
            ctrl = step.control
            match consequence(ctrl_run.entry, ctrl_run.output):
                case StateTampered(changes=changes):
                    failure = _Failure(
                        "L0-estado", describe_tampering(changes), controls=tuple(entries)
                    )
                    return self._fail(req, failure)
                case Block(reason=reason, cases=cases):
                    failure = _Failure(
                        ctrl.id,
                        _noted(failure_reason(step, ctrl_run.entry, reason), place, ctrl.id),
                        label=f"{ctrl.level} ({ctrl.id})" if ctrl.level else ctrl.id,
                        cases=cases,
                        output=ctrl_run.output,
                        controls=tuple(entries),
                    )
                    return self._fail(req, failure)
                case Proceed():
                    pass
        if req.role == "refactor":
            regressions = refactor_regressions(req.baseline, oracle_measures(entries))
            if regressions:
                failure = _Failure(
                    REFACTOR_REGRESSION, regression_reason(regressions), controls=tuple(entries)
                )
                return self._fail(req, failure)
        place.turns.before()
        return self._run_acceptance(req, tuple(entries), place)

    def _fail(self, req: VerifyAttemptRequest, failure: _Failure) -> VerifyResult:
        """Condense the failure for the agent and keep it whole in the attempt's directory."""
        label = failure.label or failure.failed_at
        all_cases = failure.cases if failure.all_cases is None else failure.all_cases
        error_path = self._step_dir(req) / "error.txt"
        write_text(
            error_path,
            render_full_error(label, failure.reason, all_cases, failure.output),
        )
        return VerifyResult(
            ok=False,
            failed_at=failure.failed_at,
            condensed_error=condense_error(
                label, failure.reason, failure.cases, max_chars=req.error_max_chars
            ),
            controls=failure.controls,
            acceptance=failure.acceptance,
            scenario_results=failure.scenario_results,
            reverted_files=failure.reverted_files,
            error_path=relative_to_project(error_path, self.project_root),
            failure=failure.failure,
            failure_sign=failure.failure_sign,
            ambiguous=failure.ambiguous,
        )

    def _tree(self, req: VerifyAttemptRequest) -> str:
        if req.tree is None:
            raise InternalLictorError("El intento llegó a verificación sin árbol")
        return req.tree

    @staticmethod
    def _target(req: VerifyAttemptRequest) -> RefactorTarget:
        if req.target is None:
            raise InternalLictorError("El refactor llegó a verificación sin su objetivo")
        return req.target

    def _step_dir(self, req: VerifyAttemptRequest) -> Path:
        if req.step_dir is None:
            raise InternalLictorError("step_dir lo asigna execute")
        return req.step_dir

    def _tree_dir(self, req: VerifyAttemptRequest) -> Path:
        if req.tree_dir is None:
            raise InternalLictorError("tree_dir lo asigna execute")
        return req.tree_dir

    def _check_routes(self, req: VerifyAttemptRequest) -> VerifyResult:
        allowed = list(req.paths_writable)
        if req.role == "driver":
            allowed.extend(req.paths_driver)

        changes = self.vcs.changes(self._tree(req))
        changed_files = [change.path for change in changes]
        rejected = set(forbidden_paths(changed_files, req.forbidden_paths))
        # A link in the commit can point to what the commit leaves out.
        rejected.update(change.path for change in changes if change.is_link)
        generated = changed_generated(changes, req.paths_generated)
        rejected.update(generated)
        harness = HarnessRoutes(req.harness_roots, req.harness_named)
        rejected.update(always_a_persons(changed_files, harness))
        carved = carved_out(req.paths_writable, req.paths_protected)
        forbidden: list[str] = [
            f
            for f in changed_files
            if f in rejected or not path_within(f, allowed) or path_within(f, carved)
        ]

        if forbidden:
            err = routes_rejected(forbidden, req.paths_driver, generated, harness)
            return self._fail(req, _Failure("L0-rutas", err, reverted_files=tuple(forbidden)))
        return VerifyResult(ok=True)

    def _check_scope(self, req: VerifyAttemptRequest) -> VerifyResult:
        """`L0-alcance`: a refactor changes only the code its target changed (F84), and the
        consolidation only the files holding a finding of the work (0.36.0)."""
        target = self._target(req)
        if req.code_paths.exclude:
            # A project that started without code is judged here, on its target's tree (0.23.1).
            head_files = [entry.path for entry in self.vcs.tree_entries(target.head)]
            blind = excluded_everything(head_files, req.code_paths)
            if blind is not None:
                return self._fail(req, _Failure(REFACTOR_SCOPE, blind))
        area = ScratchArea(
            tuple(req.paths_writable),
            (*req.paths_protected, *req.harness_named),
            tuple(req.paths_generated),
            tuple(req.forbidden_paths),
        )
        scope = target_scope(self.vcs, target, req.baseline, req.code_paths, area)
        outside = out_of_scope(scope, self.vcs.changes(self._tree(req)), req.code_paths)
        if outside:
            failure = _Failure(
                REFACTOR_SCOPE,
                out_of_scope_reason(
                    outside, scope, WORK_SUBJECT if target.whole_run else GREEN_SUBJECT
                ),
                reverted_files=tuple(outside),
            )
            return self._fail(req, failure)
        return VerifyResult(ok=True)

    def _check_seal(self, req: VerifyAttemptRequest) -> VerifyResult:
        seal_path = self.project_root / ".lictor" / "seal.json"
        if not seal_path.is_file():
            err = "No se encontró el archivo de sello .lictor/seal.json"
            return self._fail(req, _Failure("L0-sello", err))

        try:
            seal_data = json.loads(seal_path.read_text(encoding="utf-8"))
            sealed_files: dict[str, str] = seal_data.get("files", {})
        except (json.JSONDecodeError, OSError):
            err = "El archivo de sello .lictor/seal.json es inválido o ilegible"
            return self._fail(req, _Failure("L0-sello", err))

        validation_err = self._validate_sealed_files(sealed_files, req)
        if validation_err:
            return self._fail(req, _Failure("L0-sello", validation_err))

        return VerifyResult(ok=True)

    def _validate_sealed_files(
        self,
        sealed_files: dict[str, str],
        req: VerifyAttemptRequest,
    ) -> str | None:
        if not sealed_files:
            return "El archivo de sello .lictor/seal.json no contiene archivos sellados"

        try:
            current_files = collect_monitored_files(self.project_root, req.paths_driver)
        except SpecError as exc:
            return str(exc)

        for rel_path in sorted(sealed_files):
            if rel_path not in current_files:
                return f"Falta archivo sellado: {rel_path}"
            if current_files[rel_path] != sealed_files[rel_path]:
                return f"El sello no coincide para {rel_path}"

        for rel_path in sorted(current_files):
            if rel_path not in sealed_files:
                prefix = (
                    "Archivo de características no sellado"
                    if rel_path.startswith("features/")
                    else "Archivo de driver no sellado"
                )
                return f"{prefix}: {rel_path}"

        return None

    def _check_suppressions(self, req: VerifyAttemptRequest) -> VerifyResult:
        if not req.suppressions and not req.banned_patterns:
            return VerifyResult(ok=True)

        tree = self._tree(req)
        added_lines = self.vcs.added_lines(tree)
        if req.role == "driver":
            detected = suppression_matches(added_lines, req.suppressions, req.banned_patterns)
        else:
            # The implementer and the refactor move code that already had its suppressions (F72).
            detected = suppressions_not_moved(
                added_lines, self.vcs.removed_lines(tree), req.suppressions, req.banned_patterns
            )
        if detected:
            return self._fail(req, _Failure("L0-supresiones", describe_suppressions(detected)))

        return VerifyResult(ok=True)

    def _run_present_control(
        self, step: RunStep, req: VerifyAttemptRequest, readings: Readings, place: Place
    ) -> ControlRun:
        """Skip a control whose path neither HEAD nor the candidate has; fail one removed.

        Skip one whose plugin the environment lacks, too: the dependency is the project's.
        """
        ctrl = step.control
        if step.missing is not None:
            return not_run(step, Skipped(plugin_skip_reason(step.missing)), readings)
        if ctrl.when_exists is None:
            return self._run_single_control(step, req, readings, place)
        in_tree = os.path.lexists(self._tree_dir(req) / ctrl.when_exists)
        deleted = [change.path for change in self.vcs.changes(self._tree(req)) if change.is_deleted]
        status = control_path_status(ctrl.when_exists, in_tree=in_tree, deleted=deleted)
        if status == "absent":
            reason = f"No existe {ctrl.when_exists} ni en HEAD ni en el intento"
            return not_run(step, Skipped(reason), readings)
        if status == "removed":
            reason = (
                f"El intento elimina {ctrl.when_exists}, que existía: "
                f"el control {ctrl.id} ya no puede ejecutarse"
            )
            return not_run(step, NotExecuted(reason), readings)
        return self._run_single_control(step, req, readings, place)

    def _run_single_control(
        self, step: RunStep, req: VerifyAttemptRequest, readings: Readings, place: Place
    ) -> ControlRun:
        """Run a control with the services it needs: one that isn't there leaves it unrun, with
        why; one that died while it ran is noted beside its failure."""
        step_dir = self._step_dir(req)
        ctrl = step.control
        told = served(step, place, readings)
        if isinstance(told, ControlRun):
            return told

        def evidence_of(control_id: str) -> ControlEvidence:
            return ControlEvidence(
                step_dir / f"control_{control_id}.xml",
                step_dir / f"control_{control_id}.log",
                self.project_root,
            )

        def execute(
            command: Sequence[str], timeout_s: int
        ) -> tuple[CommandOutput, tuple[str, ...]]:
            # Lictor's own restore, outside the window of the untrusted command.
            place.turns.before()
            snapshot = IntegritySnapshot(self.project_root / ".lictor", self.project_root, self.vcs)
            output = self._run_project_command(command, req, timeout_s, told)
            snapshot.verify_and_restore()
            place.turns.ran(ctrl.id)
            return output, tuple(snapshot.changes)

        judging = Judging(self.readers, req.api, waits=req.waits)
        ran = run_control(step, judging, evidence_of, execute, readings)
        place.after(ctrl.id)
        return ran

    def _acceptance_output(
        self,
        req: VerifyAttemptRequest,
        cmd_tokens: list[str],
        told: Mapping[str, str],
        place: Place,
    ) -> tuple[CommandOutput, tuple[str, ...] | None]:
        """Run the acceptance with its services' environment: its output, and what it changed if
        it tampered. The place keeps what became of a service it needs."""
        place.turns.before()
        snapshot = IntegritySnapshot(self.project_root / ".lictor", self.project_root, self.vcs)
        cmd_out = self.environment.run(
            cmd_tokens, self._tree_dir(req), req.acceptance_timeout_s, {**ACCEPTANCE_ENV, **told}
        )
        changes = None if snapshot.verify_and_restore() else tuple(snapshot.changes)
        place.turns.ran(ACCEPTANCE_ID)
        place.after(ACCEPTANCE_ID)
        return cmd_out, changes

    def _run_acceptance(
        self, req: VerifyAttemptRequest, controls: tuple[ControlEntry, ...], place: Place
    ) -> VerifyResult:
        step_dir = self._step_dir(req)
        out_file = step_dir / "acceptance.xml"
        log_file = step_dir / "acceptance.log"
        cmd_tokens = fill_report_paths([(req.acceptance_run, out_file)])

        told = place.before(ACCEPTANCE_ID)
        if isinstance(told, str):
            return self._fail(req, _Failure("acceptance", told, controls=controls))
        cmd_out, changes = self._acceptance_output(req, cmd_tokens, told, place)
        save_output(log_file, cmd_tokens, cmd_out)
        execution = Execution.of(cmd_out, req.acceptance_timeout_s)
        ran = Ran(tuple(cmd_tokens), execution, relative_to_project(log_file, self.project_root))
        if changes is not None:
            tampering = _Failure(
                "L0-estado",
                describe_tampering(changes),
                controls=controls,
                acceptance=AcceptanceRun(ran, Unjudged(changes)),
            )
            return self._fail(req, tampering)

        output = format_output(cmd_out)
        junit = self.readers.junit.read(out_file)
        trusted = trust(junit, execution, req.acceptance_failure_exit_codes)
        acceptance = AcceptanceRun(ran, trusted)
        if isinstance(trusted, Crashed):
            return self._fail(
                req,
                _Failure(
                    "acceptance",
                    _noted(describe_crash(trusted.reason, output), place),
                    cases=report_cases(junit),
                    output=output,
                    controls=controls,
                    acceptance=acceptance,
                ),
            )

        # Map test cases to scenario IDs
        try:
            mapped = map_test_cases_to_scenarios(
                trusted.cases, req.all_scenario_ids, req.link, req.scenario_files
            )
        except DriverError as exc:
            reason, ambiguous = _unmapped_reason(req, exc, trusted.cases, output)
            return self._fail(
                req,
                _Failure(
                    "acceptance",
                    _noted(reason, place),
                    cases=trusted.cases,
                    output=output,
                    controls=controls,
                    acceptance=acceptance,
                    ambiguous=ambiguous,
                ),
            )

        scenario_results: dict[str, str] = {sid: str(tc.status) for sid, tc in mapped.items()}

        target, current = _target_case(req, mapped)
        failure = acceptance_failure(target, req.green_scenario_ids, mapped, req.guarded_ids)
        if failure is not None:
            reason, relevant_cases = failure
            failed = current is not None and current.status != "passed"
            return self._fail(
                req,
                _Failure(
                    "acceptance",
                    _noted(reason, place),
                    cases=relevant_cases,
                    all_cases=trusted.cases,
                    output=output,
                    controls=controls,
                    acceptance=acceptance,
                    scenario_results=scenario_results,
                    failure=(current.failure_kind, current.origin) if failed and current else None,
                    failure_sign=_reached(current, self._tree_dir(req), self.project_root),
                ),
            )

        return VerifyResult(
            ok=True,
            controls=controls,
            acceptance=acceptance,
            scenario_results=scenario_results,
        )


def _target_case(
    req: VerifyAttemptRequest, mapped: Mapping[str, TestCaseResult]
) -> tuple[str | None, TestCaseResult | None]:
    """The scenario the attempt turns green, and its test as the acceptance reported it.

    A refactor has no scenario of its own to turn green: only the greens must stay green.
    """
    if req.role == "refactor":
        return None, None
    target = _scenario_str(req.scenario_id)
    return target, mapped.get(target)


def _noted(reason: str, place: Place, order: str = ACCEPTANCE_ID) -> str:
    """A failure's reason, with the service that died while its command ran: the result may be
    that (D7 of the review: in an attempt the command still gives its result)."""
    died = place.died.get(order)
    return f"{reason}\n{died}" if died else reason


def _reached(case: TestCaseResult | None, tree: Path, project_root: Path) -> str | None:
    """What an attempt keeps of its scenario's test, once the acceptance judged it (S69)."""
    if case is None:
        return None
    return reached_sign(case, clone_roots(tree), scratch_roots(project_root))


def _unmapped_reason(
    req: VerifyAttemptRequest, exc: DriverError, cases: Sequence[TestCaseResult], output: str
) -> tuple[str, tuple[str, tuple[str, ...]] | None]:
    """Why the sealed driver's report doesn't map, and the scenario it gave several cases if so.

    Several cases are what the implementer can't change (G1 of 0.23.2); a case missing was cut
    short. Beside several cases, the other scenarios with several cases and the other problems of
    the report are told too.
    """
    if isinstance(exc, AmbiguousMappingError):
        found = (exc.scenario, exc.cases)
        told = "\n".join((ambiguous_with_sealed_driver(*found), *also_ambiguous(exc.others)))
        if exc.also:
            # The rest of the report's problems too: a case missing was cut short (0.36.0).
            rest = _cut_short_reason(req, "\n".join(exc.also), cases, output)
            told = f"{told}\n{rest}"
        return told, found
    return _cut_short_reason(req, str(exc), cases, output), None


def _cut_short_reason(
    req: VerifyAttemptRequest, reason: str, cases: Sequence[TestCaseResult], output: str
) -> str:
    """Why the report doesn't map, with the driver sealed: a case missing was cut short."""
    ids = [_scenario_str(sid) for sid in req.all_scenario_ids]
    present = present_scenarios(cases, ids, req.link)
    return mapping_failure_reason(reason, ids, present, sealed=True, output=output)
