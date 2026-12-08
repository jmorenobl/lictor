"""CommitGreen use case for recording green scenarios to version control."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from lictor.application.events import new_event
from lictor.application.ports import Clock, EventLog, Vcs
from lictor.domain.errors import CandidateError
from lictor.domain.model import Candidate, ScenarioId


@dataclass(frozen=True)
class CommitGreenRequest:
    """Request payload for CommitGreen use case."""

    scenario_id: str | ScenarioId
    run_id: str
    attempt: int
    candidate: Candidate | None = None
    collateral: Sequence[str] = ()
    # The collaterals that were in quarantine, with the reason they went there (S70).
    released: Mapping[str, str] = field(default_factory=dict)
    fixed: Sequence[str] = ()  # the controls whose fix Lictor applied to the attempt (S71)


@dataclass(frozen=True)
class CommitGreenResult:
    """Result of CommitGreen use case."""

    commit_sha: str
    scenario_commit: str = ""  # the commit whose `Scenario:` trailer names the scenario itself


class CommitGreen:
    """Use case to commit changes for a successfully verified scenario."""

    def __init__(self, vcs: Vcs, event_log: EventLog, clock: Clock) -> None:
        self.vcs = vcs
        self.event_log = event_log
        self.clock = clock

    def execute(self, request: CommitGreenRequest) -> CommitGreenResult:
        """Advance the branch to the verified commit and append CloudEvent."""
        sid_str = str(request.scenario_id)

        candidate = request.candidate
        if candidate is None:
            raise CandidateError(
                f"No hay commit verificado para {sid_str}: lanza una ejecución nueva con --new."
            )
        if self.vcs.get_tree(candidate.sha) != candidate.tree:
            raise CandidateError(f"El commit {candidate.sha[:12]} no es el árbol verificado.")

        # After a crash the branch may already be there. Nothing is added here: what the working
        # tree holds now was not verified.
        if self.vcs.get_head_sha() != candidate.sha:
            self.vcs.advance_head(candidate.sha, expected=candidate.parent)

        # With collaterals the candidate is the empty commit chained on top of the scenario's own,
        # and each green names the commit whose `Scenario:` trailer names it, as git history does.
        own = self.vcs.parent_of(candidate.sha) if request.collateral else candidate.sha
        attempts: dict[str, object] = {"attempt": request.attempt, "attempts": request.attempt}
        if request.fixed:
            attempts["fixed"] = list(request.fixed)
        self._green(request, own, candidate.tree, sid_str, attempts)
        for collateral in request.collateral:
            data: dict[str, object] = {"attempt": 0, "collateral": True}
            if collateral in request.released:
                data |= {"quarantined": request.released[collateral], "with": sid_str}
            self._green(request, candidate.sha, candidate.tree, collateral, data)

        return CommitGreenResult(commit_sha=candidate.sha, scenario_commit=own)

    def _green(
        self, request: CommitGreenRequest, commit: str, tree: str, sid: str, data: dict[str, object]
    ) -> None:
        self.event_log.append(
            new_event(
                self.clock,
                "lictor.scenario.green.v1",
                request.run_id,
                scenario_id=sid,
                data={"commit": commit, "tree": tree, **data},
            )
        )
