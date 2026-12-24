"""CommitGreen use case for recording green scenarios to version control.

Since 0.32.0 it also says what the implementation rewrote that was there before the run's base,
as `CommitRefactor` does for a refactor (S88), and who wrote it: the scenarios of those commits.
Nothing is refused for it: rewriting earlier code is the usual thing.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace

from lictor.application.events import new_event
from lictor.application.ports import Clock, EventLog, Vcs
from lictor.domain.declared_conflict import conflict_owners
from lictor.domain.errors import CandidateError
from lictor.domain.generated import is_generated
from lictor.domain.green_origin import implemented_by
from lictor.domain.model import Candidate, ScenarioId
from lictor.domain.refactor import REFACTOR_OF_TRAILER
from lictor.domain.rewritten import (
    DRIVER_COMMIT_MESSAGE,
    NOTHING_REWRITTEN,
    Provenance,
    Rewritten,
    prior_commits,
    rewritten,
    unreadable,
)

SCENARIO_TRAILER = "Scenario"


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
    # The services Lictor doesn't start its verification used (ADR-0031): told with each green.
    external: Sequence[str] = ()
    fixed: Sequence[str] = ()  # the controls whose fix Lictor applied to the attempt (S71)
    # The run's base: where it started, or where it left `api.base` (`base_ref`). What the
    # implementation rewrote that was there before it is told (0.32.0); without it, nothing.
    base: str | None = None
    base_ref: str | None = None
    generated: Sequence[str] = ()  # `paths.generated`: a lock file is not reviewed code
    # The conflict the driver was sealed with: an owner it named is marked (0.32.0).
    sealed_conflict: object = None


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
        # A collateral also names the scenario's own commit, whose tree turned it green (0.36.0).
        own = self.vcs.parent_of(candidate.sha) if request.collateral else candidate.sha
        attempts: dict[str, object] = {"attempt": request.attempt, "attempts": request.attempt}
        if request.fixed:
            attempts["fixed"] = list(request.fixed)
        attempts |= self._rewritten_data(request, candidate.parent, own)
        self._green(request, own, candidate.tree, sid_str, attempts)
        for collateral in request.collateral:
            data: dict[str, object] = {
                "attempt": 0,
                "collateral": True,
                "origin": implemented_by(own, sid_str).record(),
            }
            if collateral in request.released:
                data["quarantined"] = request.released[collateral]
            self._green(request, candidate.sha, candidate.tree, collateral, data)

        return CommitGreenResult(commit_sha=candidate.sha, scenario_commit=own)

    def _rewritten_data(
        self, request: CommitGreenRequest, parent: str, own: str
    ) -> dict[str, object]:
        """What the scenario's own green adds of the code it rewrote, if any; collaterals none.

        It only tells, after the branch moved: a failure reading it, as git failing on a large
        diff, is told in its place and never keeps the green from its event (M3).
        """
        try:
            found = self._rewritten(request, parent, own)
        except Exception as error:  # told with the green, never swallowed silently
            found = unreadable(request.base or "", request.base_ref, error)
        if found.empty:
            return {}
        data: dict[str, object] = {"rewritten": found.record()}
        named = conflict_owners(found.owners, request.sealed_conflict)
        if named:
            data["conflict_owners"] = list(named)
        return data

    def _rewritten(self, request: CommitGreenRequest, parent: str, own: str) -> Rewritten:
        """The lines of `parent` its own commit changed, by who wrote them and the base."""
        if not request.base:
            return NOTHING_REWRITTEN
        origins = [
            origin
            for origin in self.vcs.line_origins(parent, own)
            if not is_generated(origin.path, request.generated)
        ]
        provenance = Provenance(
            own=frozenset({own}),
            work=self.vcs.commits_since(request.base, parent),
            driver_subject=DRIVER_COMMIT_MESSAGE,
            base=request.base,
            ref=request.base_ref,
        )
        owners = self._owners(prior_commits(origins, provenance))
        return rewritten(origins, replace(provenance, owners=owners))

    def _owners(self, commits: Iterable[str]) -> dict[str, tuple[str, ...]]:
        """The scenarios of each commit: its `Scenario:` trailer, or its refactor's green's."""
        found: dict[str, tuple[str, ...]] = {}
        for commit in commits:
            scenarios = self.vcs.get_trailers(SCENARIO_TRAILER, commit)
            if not scenarios:
                greens = self.vcs.get_trailers(REFACTOR_OF_TRAILER, commit)
                trailers = (self.vcs.get_trailers(SCENARIO_TRAILER, green) for green in greens)
                scenarios = [sid for found_in in trailers for sid in found_in]
            if scenarios:
                found[commit] = tuple(dict.fromkeys(scenarios))
        return found

    def _green(
        self, request: CommitGreenRequest, commit: str, tree: str, sid: str, data: dict[str, object]
    ) -> None:
        external = {"external": list(request.external)} if request.external else {}
        self.event_log.append(
            new_event(
                self.clock,
                "lictor.scenario.green.v1",
                request.run_id,
                scenario_id=sid,
                data={"commit": commit, "tree": tree, **data, **external},
            )
        )
