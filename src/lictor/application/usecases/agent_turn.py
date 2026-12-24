"""One call to the agent in a copy of the project, as the implementer and the refactor make it.

The call is recorded before it starts, runs inside `IntegritySnapshot`, and ends with what it means
for the run (`classify_agent`) and its events. What differs between roles is the prompt and which
attempt the call belongs to once it ends.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from lictor.application.harness import NO_LOCAL_FILES, LocalHarness, LocalHarnessFiles
from lictor.application.integrity import IntegritySnapshot
from lictor.application.ports import Clock, EventLog, Executor, Vcs
from lictor.application.repair_start import RepairStart
from lictor.application.run_files import agent_workspace
from lictor.application.usecases.agent_events import (
    AgentCall,
    agent_finished_event,
    agent_started_event,
    call_harness,
    denial_event,
    tamper_event,
)
from lictor.application.usecases.verify_attempt import AgentCopyOutcome
from lictor.domain.declared_conflict import DeclaredConflict, conflict_data, judged_answer
from lictor.domain.driver_repair import FROM_HEAD
from lictor.domain.errors import CandidateError
from lictor.domain.harness import HarnessRefusal, blocking_refusal, harness_blocks
from lictor.domain.harness_record import HarnessCall
from lictor.domain.model import AgentResult, AgentSignal, AgentTask, Event
from lictor.domain.rules import classify_agent, count_agent_failures, keeps_attempt


@dataclass(frozen=True)
class AgentTurn:
    """What a call left, what it means, and how many calls in a row the backend has failed."""

    outcome: AgentCopyOutcome
    signal: AgentSignal
    failures: int
    keeps: bool  # the backend failed, not the work: the attempt isn't spent
    conflict: DeclaredConflict | None = None  # what the call declared, judged
    # The command a hook of the person's harness rewrote into a denied one: the run pauses.
    blocked: HarnessRefusal | None = None


def call_signal(
    outcome: AgentCopyOutcome,
    failures: int,
    conflict: DeclaredConflict | None,
    harness: HarnessCall,
) -> AgentSignal:
    """What a call means for the run (`classify_agent`), from what it left and its harness."""
    return classify_agent(
        outcome.agent_result.status,
        failures,
        spec_conflict=conflict is not None and conflict.stops,
        tampered=bool(outcome.tampered),
        unreadable=outcome.unreadable is not None,
        harness_blocked=harness_blocks(harness.refusals),
    )


def blocked_by(signal: AgentSignal, harness: HarnessCall) -> HarnessRefusal | None:
    """The command a hook rewrote, when it is what made the call unavailable."""
    return blocking_refusal(harness.refusals) if signal == "unavailable" else None


def record_finished(event_log: EventLog, finished: Event, outcome: AgentCopyOutcome) -> None:
    """Write a finished call's event, and what the backend refused it and what it tampered."""
    result = outcome.agent_result
    event_log.append(finished)
    if result.permission_denials:
        event_log.append(denial_event(result, finished))
    if outcome.tampered:
        event_log.append(tamper_event(finished, outcome.tampered))


@dataclass(frozen=True)
class AgentTurns:
    """Make calls to the agent, each in a fresh copy of HEAD, or of the attempt it repairs,
    outside the project."""

    vcs: Vcs
    executor: Executor
    event_log: EventLog
    clock: Clock
    driver_roots: Sequence[str] = ()  # where a path a declaration names is the driver's
    local: LocalHarness | None = None  # the person's local files of the harness (0.37.0, P3)
    # What a role that may repair its attempt starts from, which the journal tells; None: HEAD.
    start: RepairStart | None = None

    def take(
        self,
        task: AgentTask,
        started: AgentCall,
        *,
        max_attempts: int,
        agent_failures: int,
        attempt_if_kept: int,
    ) -> AgentTurn:
        """Run the call and record it; one that keeps its attempt is recorded under the old one.

        Its scenario is implicit in what it declares: anything but an empty declaration stops it.
        """
        repairs = self.start.started_data(attempt_if_kept) if self.start is not None else None
        start = self.start or RepairStart(FROM_HEAD)
        self.event_log.append(agent_started_event(self.clock, started, max_attempts, repairs))
        outcome = self._run_in_copy(task, started.project_root, start.rev)
        result = outcome.agent_result

        failures = count_agent_failures(result.status, agent_failures)
        conflict = judged_answer(
            result.conflict,
            role=task.role,
            pending={started.scenario_id} if started.scenario_id else set(),
            driver_roots=self.driver_roots,
        )
        harness = call_harness(started, task, result)
        signal = call_signal(outcome, failures, conflict, harness)
        keeps = keeps_attempt(signal, failures)
        call = replace(
            started,
            attempt=attempt_if_kept if keeps else started.attempt,
            signal=signal,
            cli_version=result.cli_version,
        )
        extra = {
            **harness.data,
            **local_data(outcome),
            **conflict_data(conflict),
            **start.finished_data(),
        }
        event = agent_finished_event(self.clock, call, result, extra=extra)
        record_finished(self.event_log, event, outcome)
        return AgentTurn(outcome, signal, failures, keeps, conflict, blocked_by(signal, harness))

    def _run_in_copy(self, task: AgentTask, project_root: Path, rev: str) -> AgentCopyOutcome:
        return AgentCopy(self.vcs, self.executor, self.local).run(task, project_root, rev=rev)


def local_data(outcome: AgentCopyOutcome) -> dict[str, object]:
    """What `agent.finished` says of the local files the call changed in its copy, if any: lost
    with it, as evidence and never as tampering (0.37.0, P3)."""
    return {"local_harness_changed": list(outcome.local_changed)} if outcome.local_changed else {}


@dataclass(frozen=True)
class AgentCopy:
    """Where every agent call runs: a fresh copy outside the project, without its repository.

    The person's local files of the harness (`local`), read at every call, are written over the
    copy and skipped by both of its captures: they never reach a candidate, `discard` never sees
    them and `L0-rutas` never judges them (0.37.0, P3).
    """

    vcs: Vcs
    executor: Executor
    local: LocalHarness | None = None

    def run(
        self,
        task: AgentTask,
        project_root: Path,
        *,
        rev: str = "HEAD",
        discard: Callable[[str], Sequence[str]] | None = None,
    ) -> AgentCopyOutcome:
        """Run one call in a fresh copy of `rev` inside `IntegritySnapshot`, and read what it left.

        What it leaves is read over HEAD, whatever `rev` is (a retry may start from its attempt's
        tree, 0.33.0 and 0.39.0), so what `discard` names of that tree, the paths a role may not
        write, is measured against HEAD too; the tree is read again without them.
        """
        vcs = self.vcs
        snapshot = IntegritySnapshot(project_root / ".lictor", project_root, vcs)
        local = self.local.read() if self.local is not None else NO_LOCAL_FILES
        skip = list(local.paths)
        with agent_workspace(vcs, project_root, rev, local.files) as workspace:
            agent_result = with_local_files(self.executor.run(replace(task, cwd=workspace)), local)
            changed = local.changed_in(workspace)
            snapshot.verify_and_restore()
            if snapshot.changes:
                return AgentCopyOutcome(
                    agent_result, tampered=tuple(snapshot.changes), local_changed=changed
                )
            # A declared conflict keeps its tree: what decides is whether it verifies (F54).
            if agent_result.status == "rate_limited":
                return AgentCopyOutcome(agent_result, local_changed=changed)
            try:
                tree = vcs.capture(workspace, skip=skip)
                reverted = list(discard(tree)) if discard is not None else []
                if reverted:
                    tree = vcs.capture(workspace, skip=[*skip, *reverted])
            except CandidateError as exc:
                return AgentCopyOutcome(agent_result, unreadable=str(exc), local_changed=changed)
        return AgentCopyOutcome(
            agent_result, tree=tree, reverted=tuple(reverted), local_changed=changed
        )


def with_local_files(result: AgentResult, local: LocalHarnessFiles) -> AgentResult:
    """The call's result with the local files it got in its harness's declaration: the
    application brought them, so it declares them (P2, `local_files`)."""
    if result.harness is None or not local.files:
        return result
    return replace(result, harness=replace(result.harness, local_files=local.shas))
