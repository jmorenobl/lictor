"""CommitRefactor: the branch takes a verified refactor, and the journal says what came of it.

It moves the branch like `CommitGreen`, with one `merge --ff-only`, but marks no scenario green
for the refactor itself (ADR-0010): only the collaterals its tree also turned green.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Protocol

from lictor.application.events import new_event
from lictor.application.ports import Clock, EventLog, Vcs
from lictor.domain.errors import CandidateError
from lictor.domain.green_origin import GreenOrigin, refactored_by
from lictor.domain.model import Candidate, Event
from lictor.domain.open_findings import OpenFinding
from lictor.domain.refactor import NOTHING_ADDED, REFACTORED, Added, RefactorRecord
from lictor.domain.rewritten import (
    DRIVER_COMMIT_MESSAGE,
    NOTHING_REWRITTEN,
    Provenance,
    Rewritten,
    rewritten,
    unreadable,
)


@dataclass(frozen=True)
class CommitRefactorRequest:
    """A verified refactor of one scenario, and the collaterals chained on top of it."""

    scenario_id: str
    run_id: str
    attempt: int
    candidate: Candidate | None
    collateral: Sequence[str] = ()
    # The collaterals that were in quarantine, with the reason they went there (S70).
    released: Mapping[str, str] = field(default_factory=dict)
    # The services Lictor doesn't start its verification used (ADR-0031): told with each green.
    external: Sequence[str] = ()
    refactor_of: str | None = None  # the green's commit: what its scenario wrote (S63)
    added: Added = NOTHING_ADDED  # what its verification found new in the interface (S42)
    # The run's base: where it started, or where it left `api.base` (`base_ref`). What came after
    # it is the work's, and only what was there before is flagged (S88).
    base: str | None = None
    base_ref: str | None = None
    # What it left open, measured on its tree, and the reasons it declared (0.36.0).
    open: tuple[OpenFinding, ...] | None = ()
    declared: Mapping[str, str] = field(default_factory=dict)
    open_error: str | None = None  # why reading what it left open failed, if it did (M3)


@dataclass(frozen=True)
class CommitRefactorResult:
    """The refactor's own commit, which the collaterals' empty commit may sit on."""

    commit_sha: str


def refactored_event(clock: Clock, run_id: str, record: RefactorRecord) -> Event:
    """Record what came of the refactor of a scenario: applied, discarded, unchanged or skipped."""
    return new_event(clock, REFACTORED, run_id, scenario_id=record.scenario_id, data=record.data())


class ChainedRequest(Protocol):
    """What a verified refactor's commit says of the collaterals chained on top of it."""

    @property
    def run_id(self) -> str: ...
    @property
    def collateral(self) -> Sequence[str]: ...
    @property
    def released(self) -> Mapping[str, str]: ...
    @property
    def external(self) -> Sequence[str]: ...


class BranchAdvance:
    """Moves the branch to a verified refactor, a green's or the consolidation's (0.36.0), and
    records the collaterals its tree also turned green; the refactor itself turns none."""

    def __init__(self, vcs: Vcs, event_log: EventLog, clock: Clock) -> None:
        self.vcs = vcs
        self.event_log = event_log
        self.clock = clock

    def _advance(self, candidate: Candidate | None, missing: str) -> Candidate:
        """Advance the branch to the verified commit; `missing` says why there is none."""
        if candidate is None:
            raise CandidateError(missing)
        if self.vcs.get_tree(candidate.sha) != candidate.tree:
            raise CandidateError(f"El commit {candidate.sha[:12]} no es el árbol verificado.")
        # After a crash the branch may already be there.
        if self.vcs.get_head_sha() != candidate.sha:
            self.vcs.advance_head(candidate.sha, expected=candidate.parent)
        return candidate

    def _own(self, candidate: Candidate, chained: bool) -> str:
        """The refactor's own commit: with collaterals, the parent of their empty commit."""
        return self.vcs.parent_of(candidate.sha) if chained else candidate.sha

    def _collaterals(
        self, request: ChainedRequest, candidate: Candidate, origin: GreenOrigin
    ) -> None:
        """Mark green each collateral, on the empty commit chained on top of the refactor, with
        the commit that turned it green (0.36.0)."""
        for sid in request.collateral:
            data: dict[str, object] = {
                "commit": candidate.sha,
                "tree": candidate.tree,
                "attempt": 0,
                "collateral": True,
                "origin": origin.record(),
            }
            if sid in request.released:
                data["quarantined"] = request.released[sid]
            if request.external:
                data["external"] = list(request.external)
            self.event_log.append(
                new_event(
                    self.clock,
                    "lictor.scenario.green.v1",
                    request.run_id,
                    scenario_id=sid,
                    data=data,
                )
            )


class CommitRefactor(BranchAdvance):
    """Use case to move the branch to a verified refactor."""

    def execute(self, request: CommitRefactorRequest) -> CommitRefactorResult:
        """Advance the branch to the verified commit and record the refactor and its collaterals."""
        missing = (
            f"No hay refactor verificado para {request.scenario_id}: "
            "lanza una ejecución nueva con --new."
        )
        candidate = self._advance(request.candidate, missing)
        own = self._own(candidate, bool(request.collateral))
        self.event_log.append(
            refactored_event(
                self.clock,
                request.run_id,
                RefactorRecord(
                    request.scenario_id,
                    "applied",
                    request.attempt,
                    commit=own,
                    collateral=tuple(request.collateral),
                    rewritten=self._rewritten(request, candidate.parent, own),
                    added=request.added,
                    open=request.open,
                    declared=request.declared,
                    open_error=request.open_error,
                ),
            )
        )
        # The refactor's own commit turned it green, not its scenario's green (0.36.0).
        self._collaterals(request, candidate, refactored_by(own, request.scenario_id))
        return CommitRefactorResult(commit_sha=own)

    def _rewritten(self, request: CommitRefactorRequest, parent: str, own: str) -> Rewritten:
        """What the refactor rewrote of its parent that its green didn't write (S63, S43), told
        apart by the run's base (S88).

        It only tells, after the branch moved: a failure reading it is told in its place and
        never keeps the refactor from its event (as `CommitGreen`, M3 of 0.32.0).
        """
        if not request.refactor_of or not request.base:
            return NOTHING_REWRITTEN
        try:
            return self._read_rewritten(request, request.refactor_of, request.base, parent, own)
        except Exception as error:  # told with the refactor, never swallowed silently
            return unreadable(request.base, request.base_ref, error)

    def _read_rewritten(
        self, request: CommitRefactorRequest, green: str, base: str, parent: str, own: str
    ) -> Rewritten:
        origins = self.vcs.line_origins(parent, own)
        provenance = Provenance(
            own=frozenset({green}),
            work=self.vcs.commits_since(base, parent),
            driver_subject=DRIVER_COMMIT_MESSAGE,
            base=base,
            ref=request.base_ref,
        )
        return rewritten(origins, provenance)
