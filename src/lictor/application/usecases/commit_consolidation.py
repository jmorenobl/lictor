"""CommitConsolidation: the branch takes a verified attempt of the consolidation.

It moves the branch like `CommitRefactor`, with one `merge --ff-only`, and marks no scenario
green for itself (0.36.0, ADR-0010, point 3): only the collaterals its tree also turned green. Its
commit has no `Scenario:` and no `Lictor-Refactor-Of`, so every line it rewrote is told by the
run's base alone: the work's, or what was there before.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from lictor.application.events import new_event
from lictor.application.ports import Clock
from lictor.application.usecases.commit_refactor import BranchAdvance
from lictor.domain.consolidation import CONSOLIDATED, ConsolidationRecord, closed_any
from lictor.domain.green_origin import consolidated_by
from lictor.domain.model import Candidate, Event
from lictor.domain.open_findings import OpenFinding
from lictor.domain.refactor import NOTHING_ADDED, Added
from lictor.domain.rewritten import (
    DRIVER_COMMIT_MESSAGE,
    NOTHING_REWRITTEN,
    Provenance,
    Rewritten,
    rewritten,
    unreadable,
)


@dataclass(frozen=True)
class CommitConsolidationRequest:
    """A verified attempt of the consolidation, and the collaterals chained on top of it."""

    run_id: str
    attempt: int
    candidate: Candidate | None
    collateral: Sequence[str] = ()
    # The collaterals that were in quarantine, with the reason they went there (S70).
    released: Mapping[str, str] = field(default_factory=dict)
    # The run's base, and `api.base` if it names it: what came after it is the work's.
    base: str | None = None
    base_ref: str | None = None
    # What it was asked, what stays open on its tree, and the reasons it declared.
    asked: tuple[OpenFinding, ...] = ()
    open: tuple[OpenFinding, ...] | None = ()
    declared: Mapping[str, str] = field(default_factory=dict)
    added: Added = NOTHING_ADDED  # what its verification found new in the interface (S42)
    open_error: str | None = None  # why reading what it was asked and left failed, if it did


@dataclass(frozen=True)
class CommitConsolidationResult:
    """The attempt's own commit, and whether it closed any finding it was asked."""

    commit_sha: str
    closed: bool


def consolidated_event(clock: Clock, run_id: str, record: ConsolidationRecord) -> Event:
    """Record what came of an attempt of the consolidation, or why it stopped."""
    return new_event(clock, CONSOLIDATED, run_id, data=record.data())


class CommitConsolidation(BranchAdvance):
    """Use case to move the branch to a verified attempt of the consolidation."""

    def execute(self, request: CommitConsolidationRequest) -> CommitConsolidationResult:
        """Advance the branch to the verified commit and record the attempt and its collaterals."""
        missing = "No hay consolidación verificada: lanza una ejecución nueva con --new."
        candidate = self._advance(request.candidate, missing)
        own = self._own(candidate, bool(request.collateral))
        left = request.open if request.open is not None else request.asked
        closed = closed_any(request.asked, left)
        self.event_log.append(
            consolidated_event(
                self.clock,
                request.run_id,
                ConsolidationRecord(
                    request.attempt,
                    "applied",
                    stopped=None if closed else "closed_none",
                    commit=own,
                    asked=request.asked,
                    open=request.open,
                    declared=request.declared,
                    rewritten=self._rewritten(request, candidate.parent, own).record(),
                    collateral=tuple(request.collateral),
                    added=request.added,
                    open_error=request.open_error,
                ),
            )
        )
        origin = consolidated_by(own).record()
        self._collaterals(
            request, candidate, {"after_consolidation": request.attempt, "origin": origin}
        )
        return CommitConsolidationResult(commit_sha=own, closed=closed)

    def _rewritten(self, request: CommitConsolidationRequest, parent: str, own: str) -> Rewritten:
        """What the attempt rewrote, told apart by the run's base (S88): it wrote none of the
        lines it changed, so they are the work's or earlier code. A failure reading it is told
        in its place and never keeps the attempt from its event."""
        if not request.base:
            return NOTHING_REWRITTEN
        try:
            provenance = Provenance(
                own=frozenset(),
                work=self.vcs.commits_since(request.base, parent),
                driver_subject=DRIVER_COMMIT_MESSAGE,
                base=request.base,
                ref=request.base_ref,
            )
            return rewritten(self.vcs.line_origins(parent, own), provenance)
        except Exception as error:  # told with the attempt, never swallowed silently
            return unreadable(request.base, request.base_ref, error)
