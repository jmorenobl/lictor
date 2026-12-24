"""Run controls on a clean clone of HEAD, guarded: what the start contract and the check at the
run's end share (0.38.0).

Project code runs there, so the run's state is snapshotted around it and the environment is
checked afterwards, as in an attempt. Each caller builds its verdict on top of what this tells.
"""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from lictor.application.clean_turns import ExportedClone, verification_clone
from lictor.application.integrity import IntegritySnapshot
from lictor.application.ports import ReportReaders, Vcs
from lictor.application.usecases.check_project import (
    CheckProject,
    CheckProjectRequest,
    CheckProjectResult,
)
from lictor.application.verification_env import EnvironmentRunner, VerificationEnvironment


@dataclass(frozen=True)
class HeadRun:
    """What ran on HEAD, what it changed of the run's state, and why the environment it left
    can't be trusted, if it can't."""

    result: CheckProjectResult
    tampered: tuple[str, ...] = ()
    environment: str | None = None


@dataclass(frozen=True)
class HeadPlace:
    """Where controls run on HEAD: the environment, git, the readers and the project."""

    environment: VerificationEnvironment
    vcs: Vcs
    readers: ReportReaders
    project_root: Path


def run_on_head(
    place: HeadPlace, env_id: str, request: Callable[[ExportedClone], CheckProjectRequest | None]
) -> HeadRun | None:
    """Run on a clean clone of HEAD what `request` builds for it; None when it builds nothing.

    `request` gets the clone, which each command starts from (0.38.2), so what depends on HEAD's
    files (what is due, whether anything was ever specified) is read from there.
    The environment is checked once everything ran.
    """
    snapshot = IntegritySnapshot(place.project_root / ".lictor", place.project_root, place.vcs)
    with verification_clone(place.vcs, "HEAD", place.project_root) as clone:
        built = request(clone)
        if built is None:
            return None
        environment, withheld = place.environment, built.withheld_env
        runner = EnvironmentRunner(environment.withholding(withheld) if withheld else environment)
        # The environment opens the services those commands need, inside the snapshot (0.38.1).
        result = CheckProject(runner, place.readers, place.environment, vcs=place.vcs).execute(
            built
        )
    snapshot.verify_and_restore()
    return HeadRun(result, tuple(snapshot.changes), place.environment.ensure(env_id))
