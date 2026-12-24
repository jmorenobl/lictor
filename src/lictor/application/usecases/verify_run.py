"""The check at the run's end (ADR-0007, amendment of 0.38.0): the `run` controls, once, over
the HEAD of the run's branch, in a clean clone.

It writes nothing in git: no green is created, retired or marked. Every `run` control runs, even
after one fails, and they get every green as due, as a refactor's verification does. A failure
blames no scenario; the run ends with 20, and the agent never hears of it.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from lictor.application.clean_turns import ExportedClone
from lictor.application.head_run import HeadPlace, run_on_head
from lictor.application.run_files import new_step_dir
from lictor.application.usecases.check_project import CheckProjectRequest, CheckProjectResult
from lictor.domain.controls import Control, run_selection
from lictor.domain.person_tests import WaitRules
from lictor.domain.results import ControlEntry, Executed, verification_duration
from lictor.domain.run_stage import RunStageVerdict, run_stage_blocked, spoiled_reason
from lictor.domain.services import ServiceUse, check_unanswered
from lictor.domain.stages import RUN
from lictor.domain.waited_proof import waits_found


@dataclass(frozen=True)
class VerifyRunRequest:
    """For which run, and what is due on its HEAD: every green."""

    run_id: str
    waits: WaitRules


@dataclass(frozen=True)
class VerifyRunResult:
    """What each control did, what blocks, how long it took and where its reports are.

    `unavailable` is why nothing ran, or why nothing it says counts: the environment changed
    since the last verification, or a service Lictor doesn't start didn't answer (0.39.0), so no
    `run` control is to blame; the run ends with 40.
    """

    entries: tuple[ControlEntry, ...] = ()
    verdict: RunStageVerdict = field(default_factory=RunStageVerdict)
    duration_ms: int = 0
    step: Path | None = None
    unavailable: str | None = None
    # What each service its commands needed did (0.38.1); empty without one.
    services: tuple[ServiceUse, ...] = ()


class VerifyRun:
    """Run the controls of the run's end on HEAD, and judge what blocks."""

    def __init__(self, place: HeadPlace, controls: Sequence[Control]) -> None:
        # The `attempt` and the `run` controls, in their order: a `run` reader's read control
        # runs here with the reader's arguments. Never a `check` one.
        self.place = place
        self.controls = tuple(controls)
        self.run_ids = tuple(control.id for control in controls if control.stage == RUN)

    def execute(self, req: VerifyRunRequest) -> VerifyRunResult:
        """Check the environment, run the selection on a clean clone of HEAD, and judge it.

        An environment that can't be built raises, as in any verification: the run stays at this
        node and a resume runs it. One that changed before anything ran is no control's fault.
        """
        environment = self.place.environment
        if (changed := environment.ensure(req.run_id)) is not None:
            return VerifyRunResult(unavailable=changed)
        step = new_step_dir(self.place.project_root / ".lictor" / "runs" / req.run_id / "run-stage")
        selection = run_selection(self.controls)

        def request(clone: ExportedClone) -> CheckProjectRequest:
            return CheckProjectRequest(
                project_root=self.place.project_root,
                controls=self.controls,
                control_ids=selection,
                clone=clone,
                evidence_dir=step,
                keep_going=True,
                installed_plugins=environment.installed_plugins,
                waits=req.waits,
            )

        ran = run_on_head(self.place, req.run_id, request)
        if ran is None:
            return VerifyRunResult(step=step)
        result = ran.result
        spoiled = spoiled_reason(tampered=bool(ran.tampered), environment=ran.environment)
        unavailable = _unanswered(result, spoiled)
        if unavailable is not None:
            return VerifyRunResult(unavailable=unavailable, services=result.services)
        verdict = run_stage_blocked(
            _failed(result),
            {
                cid: [t.scenario for t in tests]
                for cid, tests in waits_found(result.controls).items()
                if cid in self.run_ids
            },
            ran=[e.control.id for e in result.controls if isinstance(e.outcome, Executed)],
            order=[control.id for control in self.controls],
            spoiled=spoiled,
        )
        return VerifyRunResult(
            entries=result.controls,
            verdict=verdict,
            duration_ms=verification_duration(result.controls, None),
            step=step,
            services=result.services,
        )


def _failed(result: CheckProjectResult) -> dict[str, str]:
    """The blocking controls that failed, with the first line a person reads of why."""
    return {failure.id: _first_line(failure.condensed()) for failure in result.blocked}


def _unanswered(result: CheckProjectResult, spoiled: str | None) -> str | None:
    """Why nothing here is a control's fault, if only services Lictor doesn't start failed it
    and nothing spoiled it. Its log stays in the step's directory: the reason goes on after this."""
    if spoiled is not None or not result.unanswered:
        return None
    return check_unanswered(result.external).splitlines()[0].rstrip(".")


def _first_line(text: str) -> str:
    stripped = text.strip()
    return stripped.splitlines()[0] if stripped else "falló"
