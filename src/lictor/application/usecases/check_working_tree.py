"""What `lictor check` verifies: the project as a run would, in a clean clone of a commit.

With nothing to commit it is HEAD. Otherwise the working tree is read over HEAD, as the agent's
copy is, into a commit outside the branch, so what is verified is exactly what committing now
would record. The environment is built for that same commit, apart from any run's.
"""

import shutil
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from lictor.application.api_baseline import ApiBaseline, resolve_base
from lictor.application.clean_turns import verification_clone
from lictor.application.ports import ReportReaders, SpecSource, Vcs, VerificationCommands
from lictor.application.run_files import CHECK_DIR, aside_dir
from lictor.application.spec_history import (
    SpecHistory,
    history_waits,
    specified,
    tree_scenarios,
)
from lictor.application.unexecuted import UnexecutedSurvey
from lictor.application.usecases.check_project import (
    CheckAcceptanceSpec,
    CheckProject,
    CheckProjectRequest,
    CheckProjectResult,
)
from lictor.application.verification_env import EnvironmentRunner, VerificationEnvironment
from lictor.domain.api import ApiBase, UnresolvedBase
from lictor.domain.controls import ACCEPTANCE_ID, Control, check_selection
from lictor.domain.errors import PreconditionError, SpecError
from lictor.domain.model import CommandOutput
from lictor.domain.person_tests import SHALLOW_DUE, UNLOADED_DUE, WaitRules
from lictor.domain.results import Executed
from lictor.domain.rules import (
    NO_COMMITS,
    NO_DRIVER_YET,
    SHALLOW_HISTORY,
    acceptance_pending,
    forbidden_paths,
    project_unstarted,
)
from lictor.domain.unexecuted import UnexecutedChanges

CANDIDATE_MESSAGE = "chore(lictor): árbol de trabajo verificado por lictor check"


@dataclass(frozen=True)
class CheckWorkingTreeRequest:
    """What to check; `rev` verifies that commit instead of the working tree."""

    run_id: str
    controls: Sequence[Control]
    acceptance: CheckAcceptanceSpec | None = None
    levels: Sequence[str] | None = None
    control_ids: Sequence[str] | None = None
    keep_going: bool = False
    error_max_chars: int = 4000
    rev: str | None = None
    # A commit to compare the public API with (ADR-0017); without one it only gives facts.
    api_base: str | None = None
    # Where the driver lives: without a file there nor a green in git, the acceptance waits (S20).
    driver_paths: Sequence[str] = ()
    # What the profile lets live beside the driver (`conftest.py`): none of it is a driver.
    driver_exempt_paths: Sequence[str] = ()


@dataclass(frozen=True)
class CheckWorkingTreeResult:
    """What was verified, how it went, and whether the environment changed under the commands."""

    subject: str
    check: CheckProjectResult
    tampered: str | None = None
    # With a base, what changed from it that no control executed, or why it can't be told (H2).
    unexecuted: UnexecutedChanges | str | None = None
    # With a base and no API control, the API wasn't compared with it: said, not hidden (M4).
    api_uncompared: bool = False
    # Why the acceptance didn't run although it was chosen: the project has no driver yet (S20).
    acceptance_pending: str | None = None
    # Why a missing driver can't be told from a project that hasn't started: a shallow clone.
    acceptance_note: str | None = None
    # Why the controls ran without `LICTOR_DUE`, every test with them (ADR-0026).
    due_note: str | None = None


@dataclass(frozen=True)
class _Subject:
    rev: str
    description: str
    deleted: tuple[str, ...] = ()


@dataclass
class CheckWorkingTree:
    """Verify the working tree, or a commit, in a clone and in a verification environment.

    With a base (`--base`, or `api.base`), it also compares the public API with it and tells what
    changed from it that no control executed (H2 and H4 of 0.20.0).
    """

    vcs: Vcs
    environment: VerificationEnvironment
    readers: ReportReaders
    project_root: Path
    api: ApiBaseline | None = None
    unexecuted: UnexecutedSurvey | None = None
    # What reads the specification of the verified tree, and with git its greens (ADR-0026):
    # without it, nothing says what is due.
    spec_source: SpecSource | None = None
    evidence_dir: Path = field(init=False)

    def __post_init__(self) -> None:
        self.evidence_dir = aside_dir(self.project_root, CHECK_DIR)

    def execute(self, req: CheckWorkingTreeRequest) -> CheckWorkingTreeResult:
        """Check; raise `EnvironmentUnavailableError` if git can't commit or nothing builds.

        Raise `PreconditionError` if the repository has no commit: there is nothing to verify on.
        """
        subject = self._subject(req.rev)
        base = self._base(req, subject.rev)
        # Each check replaces what the previous one left.
        shutil.rmtree(self.evidence_dir, ignore_errors=True)
        self.evidence_dir.mkdir(parents=True)
        with self.environment.throwaway(subject.rev, self.evidence_dir) as environment:
            environment.ensure(req.run_id)
            check = CheckProject(
                EnvironmentRunner(environment), self.readers, environment, vcs=self.vcs
            )
            api_base = self._api_base(base, environment)
            with verification_clone(self.vcs, subject.rev, self.project_root) as clone:
                tree = clone.tree
                pending, note = self._acceptance_state(req, tree)
                waits, due_note = self._waits(tree, subject.rev)
                result = check.execute(
                    CheckProjectRequest(
                        project_root=self.project_root,
                        controls=req.controls,
                        acceptance=None if pending else req.acceptance,
                        levels=req.levels,
                        error_max_chars=req.error_max_chars,
                        clone=clone,
                        evidence_dir=self.evidence_dir,
                        keep_going=req.keep_going,
                        control_ids=req.control_ids,
                        deleted=subject.deleted,
                        installed_plugins=environment.installed_plugins,
                        api_base=api_base,
                        unstarted=self._unstarted(tree),
                        closed_work=True,
                        waits=waits,
                    )
                )
            unexecuted = self._unexecuted(environment, base, subject.rev, _executed(result))
            tampered = environment.ensure(req.run_id)
        uncompared = base is not None and self.api is None
        return CheckWorkingTreeResult(
            subject.description,
            result,
            tampered,
            unexecuted,
            api_uncompared=uncompared,
            acceptance_pending=NO_DRIVER_YET if pending else None,
            acceptance_note=note,
            due_note=due_note,
        )

    def _waits(self, tree: Path, rev: str) -> tuple[WaitRules | None, str | None]:
        """What is due in the verified tree: the greens of `rev`'s history for its specification.

        With work open, a case that waits for a scenario not yet green is told and fails nothing;
        with it closed every scenario is due, and none can wait. A shallow clone doesn't see the
        greens: no variable, so every test runs, and it says why; the same when the scenarios
        don't load.
        """
        if self.spec_source is None:
            return None, None
        try:
            scenarios = tree_scenarios(self.spec_source, tree)
        except SpecError:
            # As in a shallow clone: nothing says what is due, so a test that skips with the mark
            # fails its control instead of passing as a common skip.
            return WaitRules.of(None, ()), UNLOADED_DUE
        shallow = self.vcs.is_shallow()
        history = SpecHistory(self.vcs, self.spec_source, rev=rev)
        waits = history_waits(history, scenarios, shallow=shallow)
        return waits, SHALLOW_DUE if shallow else None

    def _unstarted(self, tree: Path) -> bool:
        return project_unstarted(
            specified=specified(tree),
            any_green=bool(self.vcs.trailer_commits("Scenario")),
            shallow=self.vcs.is_shallow(),
        )

    def _acceptance_state(
        self, req: CheckWorkingTreeRequest, tree: Path
    ) -> tuple[bool, str | None]:
        """Whether nothing has a driver yet (scenarios, no file under `paths.driver`, no green in
        git), and why that can't be told when the clone is shallow. Nothing when this check
        doesn't run the acceptance."""
        if not _runs_acceptance(req):
            return False, None
        is_specified = specified(tree)
        driver_files = bool(_driver_files(req, tree))
        shallow = self.vcs.is_shallow()
        pending = acceptance_pending(
            specified=is_specified,
            driver_files=driver_files,
            any_green=bool(self.vcs.trailer_commits("Scenario")),
            shallow=shallow,
        )
        unknown = is_specified and shallow and not driver_files
        return pending, SHALLOW_HISTORY if unknown else None

    def _unexecuted(
        self,
        environment: VerificationCommands,
        base: str | None,
        rev: str,
        executed: Collection[str],
    ) -> UnexecutedChanges | str | None:
        """From the base to what was checked, what no control executed, by this check's JUnit."""
        if base is None or self.unexecuted is None:
            return None
        evidence = self.evidence_dir

        def reports(command: str) -> Path:
            return evidence / f"{command}.xml"

        return self.unexecuted.execute(
            environment, (base, rev), evidence / "sin-ejecutar", reports, executed
        )

    def _base(self, req: CheckWorkingTreeRequest, rev: str) -> str | None:
        """Where what is checked left `--base`, or `api.base` as a run compares (H4 of 0.20.0).

        Raise `PreconditionError` if that names no commit, or none it shares here: before any
        environment is built for nothing.
        """
        ref = req.api_base or (self.api.ref if self.api is not None else None)
        if ref is None:
            return None
        found = resolve_base(self.vcs, rev, ref)
        if isinstance(found, UnresolvedBase):
            raise PreconditionError(found.message)
        return found

    def _api_base(self, sha: str | None, environment: VerificationCommands) -> ApiBase | None:
        """That base, measured in a clean clone of it like what is checked."""
        if sha is None or self.api is None:
            return None

        def run_in(
            command: Sequence[str], tree: Path, timeout_s: int
        ) -> tuple[CommandOutput, tuple[str, ...]]:
            # `check` keeps no snapshot: nothing it runs is trusted to leave the state alone.
            return environment.run(command, tree, timeout_s), ()

        return self.api.base(sha, self.vcs, self.project_root, run_in, self.evidence_dir)

    def _subject(self, rev: str | None) -> _Subject:
        if rev is not None:
            return _Subject(rev, f"commit {rev[:12]}")
        if not self.vcs.has_commits():
            raise PreconditionError(NO_COMMITS)
        head = self.vcs.get_head_sha()
        tree = self.vcs.capture(self.project_root, skip=[".lictor"])
        if tree == self.vcs.get_tree(head):
            return _Subject(head, f"HEAD {head[:12]}")
        # Only a candidate needs an identity: it is a commit, even outside the branch.
        self.vcs.committer_identity()
        candidate = self.vcs.commit_tree(tree, CANDIDATE_MESSAGE, parent=head)
        changes = self.vcs.changes(tree)
        return _Subject(
            candidate.sha,
            f"árbol de trabajo ({len(changes)} ficheros sin confirmar) sobre HEAD {head[:12]}",
            tuple(change.path for change in changes if change.is_deleted),
        )


def _executed(result: CheckProjectResult) -> tuple[str, ...]:
    """The commands this check ran: the controls that executed theirs, and the acceptance."""
    ran = [e.control.id for e in result.controls if isinstance(e.outcome, Executed)]
    return (*ran, ACCEPTANCE_ID) if result.acceptance is not None else tuple(ran)


def _runs_acceptance(req: CheckWorkingTreeRequest) -> bool:
    """Whether this check runs the acceptance: it has one, and `--level`/`--control` choose it."""
    if req.acceptance is None or not req.driver_paths:
        return False
    return check_selection(req.controls, req.levels, req.control_ids, ()).acceptance


def _driver_files(req: CheckWorkingTreeRequest, tree: Path) -> list[str]:
    """The files under `paths.driver` that the profile doesn't exempt: a `conftest.py` there
    before the first run is no driver (Fable's M9 of the PR). A path that is a file counts
    itself (M10)."""
    found = [
        path.relative_to(tree).as_posix()
        for root in req.driver_paths
        for path in ((tree / root), *(tree / root).rglob("*"))
        if path.is_file()
    ]
    exempt = set(forbidden_paths(found, req.driver_exempt_paths))
    return [path for path in found if path not in exempt]
