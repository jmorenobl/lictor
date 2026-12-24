"""CheckProject use case for verifying project controls and acceptance."""

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import assert_never

from lictor.application.clean_turns import CleanTurns, ExportedClone
from lictor.application.control_reports import (
    ControlEvidence,
    ControlRun,
    Judging,
    Place,
    Readings,
    failure_reason,
    lent_note,
    not_run,
    run_control,
    second_path,
    served,
    take_turn,
)
from lictor.application.integrity import describe_tampering
from lictor.application.ports import (
    CommandRunner,
    ReportReaders,
    ServiceOpener,
    Vcs,
)
from lictor.application.run_files import (
    CHECK_DIR,
    aside_dir,
    fill_report_paths,
    relative_to_project,
    save_output,
)
from lictor.application.service_session import NO_OPENER
from lictor.domain.api import ApiBase, broken_reason
from lictor.domain.controls import (
    ACCEPTANCE_ID,
    Added,
    CheckSelection,
    Control,
    ControlMode,
    RunStep,
    Step,
    check_selection,
    verification_steps,
)
from lictor.domain.durations import OverBudget
from lictor.domain.errors import InternalLictorError
from lictor.domain.model import CommandOutput, TestCaseResult
from lictor.domain.person_tests import WaitRules
from lictor.domain.reports import ApiComparison
from lictor.domain.results import (
    AcceptanceRun,
    Block,
    Consequence,
    ControlEntry,
    Executed,
    Judged,
    NotExecuted,
    Proceed,
    Ran,
    Skipped,
    StateTampered,
    Unjudged,
    acceptance_cases,
    consequence,
    failure_of,
    nothing_to_measure,
)
from lictor.domain.rules import (
    ACCEPTANCE_ENV,
    condense_error,
    control_path_status,
    plugin_skip_reason,
    render_full_error,
)
from lictor.domain.services import Consumer, ServiceDown, ServiceUse
from lictor.domain.verdicts import (
    Execution,
    Failed,
    Passed,
    Verdict,
    acceptance_check_verdict,
    budget_reason,
    enforce_budget,
    over_budget,
    trust,
)

# What a failure keeps of its cases where a person reads it: its reason and its first cases.
FAILURE_CHARS = 800
# What it keeps of a reason without cases: a list Lictor already bounds, or a command's output.
REASON_CHARS = 4000


@dataclass(frozen=True)
class ControlFailure:
    """A control that ran and failed, blocking or measuring, with why (H1 of 0.20.0)."""

    id: str
    mode: ControlMode
    reason: str
    cases: tuple[TestCaseResult, ...] = ()

    def condensed(self) -> str:
        """What a person reads under the control's line: the reason, and the first cases."""
        limit = FAILURE_CHARS if self.cases else REASON_CHARS
        text = condense_error(self.id, self.reason, self.cases, max_chars=limit)
        return text.removeprefix(f"Falló {self.id}").lstrip("\n")


@dataclass(frozen=True)
class CheckAcceptanceSpec:
    """Specification for acceptance tests."""

    run: str
    timeout_s: int = 600
    failure_exit_codes: Sequence[int] = (1,)
    needs: Sequence[str] = ()  # the services it needs (0.38.1)
    budget_s: int | None = None  # the suite's budget (0.38.0)


@dataclass(frozen=True)
class CheckProjectRequest:
    """Request payload for CheckProject use case.

    The commands run in `clone`, a clean clone of a commit that each of them starts from
    (0.38.2), and leave their reports and logs in `evidence_dir`. `deleted` are the paths the
    checked tree removed from HEAD: a control whose `when_exists` path is among them fails
    instead of being skipped. `installed_plugins`
    are what the environment loads: a control whose `when_plugin` isn't among them is skipped.
    """

    project_root: Path
    controls: Sequence[Control]  # all of them, of both stages, in their order
    installed_plugins: Sequence[str] = field(kw_only=True)
    clone: ExportedClone = field(kw_only=True)
    acceptance: CheckAcceptanceSpec | None = None
    levels: Sequence[str] | None = None
    error_max_chars: int = 4000
    evidence_dir: Path | None = None
    keep_going: bool = False
    control_ids: Sequence[str] | None = None
    deleted: Sequence[str] = ()
    # The base the public API is compared with (`--base`), measured already (ADR-0017).
    api_base: ApiBase | None = None
    # Nothing was ever green, and the whole history says so: a minimum of coverage with no code
    # to measure doesn't block yet (S18; `project_unstarted`). Never in an attempt.
    unstarted: bool = False
    # The work is closed, as `lictor check` judges it: `max_skipped` applies (S33). HEAD before
    # an attempt and the driver's commit still have work open, so they leave it False.
    closed_work: bool = False
    # What is due where the controls run (ADR-0026): every control command gets it in its
    # environment, the acceptance never; without it nothing says what is due, nor is judged.
    waits: WaitRules | None = None
    # What only Lictor sets for its controls: the impostor's variable, to observe where the test
    # base enters. And the variables they don't get: those of a service withdrawn from it
    # (0.39.0), which `run_on_head` gives the runner.
    extra_env: Mapping[str, str] = field(default_factory=dict)
    withheld_env: Sequence[str] = ()


@dataclass(frozen=True)
class CheckProjectResult:
    """Result of CheckProject use case."""

    ok: bool
    failed_at: str | None = None
    controls: tuple[ControlEntry, ...] = ()
    acceptance: AcceptanceRun | None = None  # None when it wasn't selected or wasn't reached
    condensed_error: str | None = None
    # What ran although it wasn't selected, because a selected reader reads it (ADR-0008).
    added: tuple[Added, ...] = ()
    # The note of each control that ran with the arguments of a reader that only runs in check.
    lent: Mapping[str, str] = field(default_factory=dict)
    # Each control that ran and failed, in the order they ran, whatever its mode.
    failures: tuple[ControlFailure, ...] = ()
    # The coverage controls that measured nothing: a project with no code yet (S18).
    not_measured: tuple[str, ...] = ()
    # What each service the commands needed did (0.38.1); empty without one.
    services: tuple[ServiceUse, ...] = ()
    # What ran above its budget, with the work closed or open (0.38.0).
    over_budget: tuple[OverBudget, ...] = ()
    # The failures that say nothing of what was checked, by control: a service Lictor doesn't
    # start didn't answer (0.39.0), so whoever reads them tells they couldn't be judged.
    external: Mapping[str, ServiceDown] = field(default_factory=dict)

    @property
    def blocked(self) -> tuple[ControlFailure, ...]:
        """The failures of the controls that block."""
        return tuple(failure for failure in self.failures if failure.mode == "block")

    @property
    def unanswered(self) -> bool:
        """Whether all that fails it is a service Lictor doesn't start that didn't answer: then
        what was checked isn't at fault, and nothing says it is right either."""
        failed = {failure.id for failure in self.blocked}
        return bool(self.external) and failed <= set(self.external)

    @property
    def acceptance_verdict(self) -> Verdict | None:
        """The verdict of the acceptance in `check`: a report it can trust, with no failed case."""
        if self.acceptance is None or isinstance(self.acceptance.judgement, Unjudged):
            return None
        return acceptance_check_verdict(self.acceptance.judgement)


class CheckProject:
    """Use case to run controls and acceptance suite without AI agent or graph."""

    def __init__(
        self,
        runner: CommandRunner,
        readers: ReportReaders,
        services: ServiceOpener = NO_OPENER,
        *,
        vcs: Vcs,
    ) -> None:
        self.runner = runner
        self.readers = readers
        # What brings the clone back to its commit between two commands (0.38.2).
        self.vcs = vcs
        # Who opens the services the selected commands need, in the tree they run in (0.38.1).
        self.services = services

    def execute(self, req: CheckProjectRequest) -> CheckProjectResult:
        """Run the selected controls, then acceptance; stop at the first blocking failure.

        `check` runs the controls of both stages, so every reader runs where it is verified: the
        command of its read control is the same whatever was selected (ADR-0008, point 4).
        """
        installed = req.installed_plugins
        selection = check_selection(req.controls, req.levels, req.control_ids, installed)
        steps = verification_steps(selection.controls, req.controls, installed)
        plan = _consumers(steps, req.acceptance if selection.acceptance else None)
        turns = CleanTurns(self.vcs, req.clone)
        with self.services.services(req.clone.tree, plan, self._evidence_dir(req)) as session:
            place = Place(session, turns)
            done = self._execute(req, steps, selection, place)
        silent = {f.id: place.unjudged(f.id, req.controls) for f in done.blocked}
        done = replace(
            done,
            external={cid: down for cid, down in silent.items() if down is not None},
            controls=turns.told(done.controls),
            acceptance=turns.told_acceptance(done.acceptance),
        )
        return replace(done, services=session.uses) if session.uses else done

    def _execute(
        self,
        req: CheckProjectRequest,
        steps: Sequence[Step],
        selection: CheckSelection,
        place: Place,
    ) -> CheckProjectResult:
        entries: list[ControlEntry] = []
        overs: list[OverBudget] = []
        readings = Readings()
        lent: dict[str, str] = {}
        first_failure: tuple[str, Block] | None = None
        failures: list[ControlFailure] = []

        for step in steps:
            # Each turn starts from the commit: before its path is looked at, or a service reset.
            place.turns.before()
            ctrl_run = take_turn(
                step, readings, lambda run: self._control(req, run, readings, place)
            )
            entries.append(ctrl_run.entry)
            overs.extend(_told(ctrl_run.over_budget))
            if note := lent_note(step, ctrl_run.entry):
                lent[step.control.id] = note
            found, failure = self._judge_turn(req, step, ctrl_run)
            failures.extend(found)
            if failure is not None:
                first_failure = first_failure or (step.control.id, failure)
                if not req.keep_going:
                    break

        accepted: AcceptanceRun | None = None
        if (
            req.acceptance is not None
            and selection.acceptance
            and (first_failure is None or req.keep_going)
        ):
            place.turns.before()
            accepted, over, failure = self._acceptance_turn(req, req.acceptance, place)
            overs.extend(over)
            if failure is not None:
                first_failure = first_failure or (ACCEPTANCE_ID, failure)
                failures.append(
                    ControlFailure(ACCEPTANCE_ID, "block", failure.reason, failure.cases)
                )

        done = CheckProjectResult(
            ok=True,
            controls=tuple(entries),
            acceptance=accepted,
            added=selection.added,
            lent=lent,
            failures=tuple(failures),
            not_measured=_not_measured(entries, req.unstarted),
            over_budget=tuple(overs),
        )
        if first_failure is None:
            return done
        failed_at, failed = first_failure
        condensed = condense_error(
            failed_at=failed_at,
            raw_error=failed.reason,
            test_cases=failed.cases,
            max_chars=req.error_max_chars,
        )
        return replace(done, ok=False, failed_at=failed_at, condensed_error=condensed)

    def _write_error(
        self,
        req: CheckProjectRequest,
        failed_at: str,
        reason: str,
        cases: Sequence[TestCaseResult],
    ) -> None:
        path = self._evidence_dir(req) / f"{failed_at}.error.txt"
        path.write_text(render_full_error(failed_at, reason, cases), encoding="utf-8")

    def _control(
        self, req: CheckProjectRequest, step: RunStep, readings: Readings, place: Place
    ) -> ControlRun:
        """Skip a control whose path the tree lacks and HEAD never had; fail one it removed; leave
        unrun, with why, one whose service isn't there."""
        ctrl = step.control
        tree = req.clone.tree
        if step.missing is not None:
            return not_run(step, Skipped(plugin_skip_reason(step.missing)), readings)
        if ctrl.when_exists:
            in_tree = os.path.lexists(tree / ctrl.when_exists)
            status = control_path_status(ctrl.when_exists, in_tree=in_tree, deleted=req.deleted)
            if status == "absent":
                reason = f"No existe {ctrl.when_exists} en lo verificado"
                return not_run(step, Skipped(reason), readings)
            if status == "removed":
                reason = (
                    f"Lo verificado elimina {ctrl.when_exists}, que existía en HEAD: "
                    f"el control {ctrl.id} ya no puede ejecutarse"
                )
                return not_run(step, NotExecuted(reason), readings)
        told = served(step, place, readings)
        if isinstance(told, ControlRun):
            return told

        def execute(
            command: Sequence[str], timeout_s: int
        ) -> tuple[CommandOutput, tuple[str, ...]]:
            # `check` keeps no snapshot: nothing it runs is trusted to leave the state alone.
            due = dict(req.waits.env) if req.waits is not None else {}
            env = {**due, **told, **req.extra_env} or None
            # A second run by its budget starts from the commit too.
            place.turns.before()
            output = self.runner.run(cmd=command, cwd=tree, timeout_s=timeout_s, env=env)
            place.turns.ran(ctrl.id)
            return output, ()

        evidence = partial(self._evidence, req)
        judging = Judging(self.readers, req.api_base, closed_work=req.closed_work, waits=req.waits)
        ran = run_control(step, judging, evidence, execute, readings)
        place.after(ctrl.id)
        return ran

    def _judge_turn(
        self, req: CheckProjectRequest, step: Step, ctrl_run: ControlRun
    ) -> tuple[tuple[ControlFailure, ...], Block | None]:
        """A turn's failures, and what blocks of it, with its reason as the agent reads it.

        A minimum of coverage before there is code to measure doesn't block (S18 of 0.25.0).
        """
        found = self._failures(req, step, ctrl_run)
        failure = _blocking(consequence(ctrl_run.entry, ctrl_run.output))
        if failure is None:
            return found, None
        if req.unstarted and nothing_to_measure(ctrl_run.entry):
            return tuple(replace(f, mode="measure") for f in found), None
        reason = failure_reason(step, ctrl_run.entry, failure.reason)
        return found, replace(failure, reason=reason)

    def _failures(
        self, req: CheckProjectRequest, step: Step, ctrl_run: ControlRun
    ) -> tuple[ControlFailure, ...]:
        """Why a control that ran failed, whatever its mode, with all of it left beside its log;
        nothing if it didn't."""
        failed = failure_of(ctrl_run.entry.outcome, ctrl_run.output)
        if failed is None:
            return ()
        reason = failure_reason(step, ctrl_run.entry, failed.reason)
        failure = ControlFailure(step.control.id, step.control.mode, reason, failed.cases)
        self._full_error(req, ctrl_run.entry, failure)
        return (failure,)

    def _full_error(
        self, req: CheckProjectRequest, entry: ControlEntry, failure: ControlFailure
    ) -> None:
        """Leave the whole failure beside the control's log: an API's every break, uncut."""
        reason = failure.reason
        outcome = entry.outcome
        if (
            isinstance(outcome, Executed)
            and isinstance(outcome.judgement, Judged)
            and isinstance(outcome.judgement.report, ApiComparison)
            and outcome.judgement.report.problem is None
        ):
            reason = broken_reason(outcome.judgement.report, named=None)
        path = self._evidence_dir(req) / f"{failure.id}.error.txt"
        path.write_text(render_full_error(failure.id, reason, failure.cases), encoding="utf-8")

    def _evidence_dir(self, req: CheckProjectRequest) -> Path:
        evidence_dir = req.evidence_dir or aside_dir(req.project_root, CHECK_DIR)
        evidence_dir.mkdir(parents=True, exist_ok=True)
        return evidence_dir

    def _evidence(self, req: CheckProjectRequest, step_id: str) -> ControlEvidence:
        evidence_dir = self._evidence_dir(req)
        return ControlEvidence(
            evidence_dir / f"{step_id}.xml", evidence_dir / f"{step_id}.log", req.project_root
        )

    def _acceptance_turn(
        self, req: CheckProjectRequest, acceptance: CheckAcceptanceSpec, place: Place
    ) -> tuple[AcceptanceRun | None, tuple[OverBudget, ...], Block | None]:
        """The acceptance, how it went against its budget, and what of it fails `check`: a case
        that failed, a report it can't trust, or two runs above its budget. A service it needs
        that isn't there leaves it unrun (0.38.1). A failure is left whole beside its log."""
        turns = place.turns
        told = place.before(ACCEPTANCE_ID)
        if isinstance(told, str):
            failure = Block(told)
            self._write_error(req, ACCEPTANCE_ID, failure.reason, failure.cases)
            return None, (), failure
        accepted = self._run_acceptance(req, acceptance, (told, turns))
        verdict = CheckProjectResult(ok=True, acceptance=accepted).acceptance_verdict
        # The second run against the budget uses the services of the first, before they stop.
        over = self._acceptance_budget(req, acceptance, accepted, verdict, (told, turns))
        place.after(ACCEPTANCE_ID)
        overs = _told(over)
        if isinstance(verdict, Failed):
            reason = verdict.reason
        elif over is not None and over.failed:
            reason = _over_reason(over)
        else:
            return accepted, overs, None
        failure = Block(reason, acceptance_cases(accepted))
        self._write_error(req, ACCEPTANCE_ID, failure.reason, failure.cases)
        return accepted, overs, failure

    def _acceptance_budget(
        self,
        req: CheckProjectRequest,
        acceptance: CheckAcceptanceSpec,
        accepted: AcceptanceRun,
        verdict: Verdict | None,
        told: "_Told",
    ) -> OverBudget | None:
        """The acceptance against its budget, as a control's (`run_control`): told with work
        open; with it closed, run once more, timed and never read, failed if both were above.
        One that failed, or crashed, says why itself."""
        budget, first = acceptance.budget_s, accepted.ran.execution.duration_ms
        if not req.closed_work or not isinstance(verdict, Passed):
            return None
        if budget is None or not over_budget(first, budget):
            return None
        over = OverBudget(ACCEPTANCE_ID, budget, first)
        if not Judging(self.readers, closed_work=True, waits=req.waits).budget_decides:
            return over
        evidence = self._evidence(req, ACCEPTANCE_ID)
        command, second = self._accept(req, acceptance, second_path(evidence.report), told)
        save_output(second_path(evidence.log), command, second)
        decided = enforce_budget(verdict, first, second.duration_ms, budget)
        return replace(over, second_ms=second.duration_ms, failed=isinstance(decided, Failed))

    def _accept(
        self,
        req: CheckProjectRequest,
        acceptance: CheckAcceptanceSpec,
        report: Path,
        told: "_Told",
    ) -> tuple[list[str], CommandOutput]:
        """One run of the acceptance, its report to `report`, with what its services tell it,
        from the commit."""
        env, turns = told
        command = fill_report_paths([(acceptance.run, report)])
        turns.before()
        output = self.runner.run(
            cmd=command,
            cwd=req.clone.tree,
            timeout_s=acceptance.timeout_s,
            env={**ACCEPTANCE_ENV, **env},
        )
        turns.ran(ACCEPTANCE_ID)
        return command, output

    def _run_acceptance(
        self, req: CheckProjectRequest, acceptance: CheckAcceptanceSpec, told: "_Told"
    ) -> AcceptanceRun:
        """The acceptance is judged as in a run: a report it can trust, then its cases. `told` is
        what its services give it (0.38.1)."""
        evidence = self._evidence(req, ACCEPTANCE_ID)
        command, cmd_out = self._accept(req, acceptance, evidence.report, told)
        save_output(evidence.log, command, cmd_out)
        junit = self.readers.junit.read(evidence.report)
        execution = Execution.of(cmd_out, acceptance.timeout_s)
        ran = Ran(tuple(command), execution, relative_to_project(evidence.log, req.project_root))
        return AcceptanceRun(ran, trust(junit, execution, acceptance.failure_exit_codes))


# What the acceptance is told by its services, and the clone it starts from.
type _Told = tuple[Mapping[str, str], CleanTurns]


def _consumers(steps: Sequence[Step], acceptance: CheckAcceptanceSpec | None) -> list[Consumer]:
    """The commands a `check` runs, in their order, each with the services it needs."""
    found = [Consumer(s.control.id, s.control.needs) for s in steps if isinstance(s, RunStep)]
    if acceptance is not None:
        found.append(Consumer(ACCEPTANCE_ID, tuple(acceptance.needs)))
    return found


def _blocking(outcome: Consequence) -> Block | None:
    """What fails a `check`. It keeps no snapshot, so a tampering can only be a failure here."""
    match outcome:
        case Proceed():
            return None
        case Block():
            return outcome
        case StateTampered(changes=changes):
            return Block(describe_tampering(changes))
        case _:
            assert_never(outcome)


def _told(over: OverBudget | None) -> tuple[OverBudget, ...]:
    """What went above its budget, to tell: nothing if nothing did."""
    return () if over is None else (over,)


def _over_reason(over: OverBudget) -> str:
    """Why the acceptance failed by time: both its runs against its budget."""
    if over.second_ms is None:
        raise InternalLictorError("La aceptación falló por un presupuesto sin segunda ejecución")
    return budget_reason(over.first_ms, over.second_ms, over.budget_s)


def _not_measured(entries: Sequence[ControlEntry], unstarted: bool) -> tuple[str, ...]:
    """The coverage controls whose report measured nothing: no code yet (S18); none once a
    scenario was green."""
    if not unstarted:
        return ()
    return tuple(entry.control.id for entry in entries if nothing_to_measure(entry))
