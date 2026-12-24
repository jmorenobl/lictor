"""Run the project's test base on HEAD to see by where it enters, and what it needs (ADR-0030).

Its control already passed there with the others. Here it runs once more told the entry points,
as the control of the interface's impostor, and once per service with that service withdrawn. The
domain says what each run proved (`domain/base_proof.py`).
"""

import json
import shutil
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from lictor.application.clean_turns import ExportedClone
from lictor.application.entry_check import Observation, observation
from lictor.application.head_run import HeadPlace, HeadRun, run_on_head
from lictor.application.usecases.check_project import CheckProjectRequest, CheckProjectResult
from lictor.domain.base_proof import (
    Base,
    PieceResult,
    WithdrawGroup,
    case_id,
    counting,
    group_results,
    piece_outcome,
    withdraw_plan,
)
from lictor.domain.controls import CommandControl, Control
from lictor.domain.entry_points import EntryPoint, told_entries
from lictor.domain.head_controls import head_tampered
from lictor.domain.interface_proof import ALTERED_STEPS, InterfaceImpostor
from lictor.domain.model import PreconditionProblem, TestCaseResult
from lictor.domain.person_tests import WaitRules
from lictor.domain.results import Executed, Judged
from lictor.domain.services import Declared, unjudged_on_head
from lictor.domain.verdicts import report_cases


@dataclass(frozen=True)
class BaseGround:
    """Where the base runs: HEAD in this environment, its evidence, and what is due there."""

    place: HeadPlace
    env_id: str
    evidence: Path
    waits: WaitRules | None


@dataclass(frozen=True)
class BaseRun:
    """One run of the base's control: its cases (None: it left none to read), what makes it say
    nothing of the base, and how long it took."""

    cases: tuple[TestCaseResult, ...] | None
    problems: tuple[PreconditionProblem, ...] = ()
    duration_ms: int = 0


@dataclass(frozen=True)
class BaseObserved:
    """What the base entered by, of which of its cases it was asked, and the run it cost."""

    observation: Observation
    asked: tuple[str, ...]
    run: BaseRun


@dataclass(frozen=True)
class BaseProof:
    """What each piece showed, what was withdrawn together, and what it cost."""

    results: tuple[PieceResult, ...] = ()
    groups: tuple[WithdrawGroup, ...] = ()
    problems: tuple[PreconditionProblem, ...] = ()
    runs: int = 0
    duration_ms: int = 0


def control_cases(result: CheckProjectResult, control_id: str) -> tuple[TestCaseResult, ...] | None:
    """The cases of a control's report; None when it didn't run or its report couldn't be read."""
    for entry in result.controls:
        outcome = entry.outcome
        if (
            entry.control.id == control_id
            and isinstance(outcome, Executed)
            and isinstance(outcome.judgement, Judged)
        ):
            return report_cases(outcome.judgement.report) or None
    return None


@dataclass(frozen=True)
class ProveBase:
    """The base and what its runs are built from: the controls of a run, the services declared
    and the acceptance's needs, and how the profile's impostor is told the entry points."""

    base: Base
    controls: Sequence[Control]
    services: Sequence[Declared] = ()
    acceptance_needs: Sequence[str] = ()
    impostor: InterfaceImpostor | None = None
    writable: Sequence[str] = ()
    points: Sequence[EntryPoint] = ()

    @property
    def control(self) -> CommandControl | None:
        """The base's own control; the configuration only loads with one that runs a command."""
        found = (c for c in self.controls if c.id == self.base.control)
        return next((c for c in found if isinstance(c, CommandControl)), None)

    def observe(self, ground: BaseGround) -> BaseObserved:
        """Run the base in the impostor's control, its own folders as the driver's, so that a
        call made from one of its tests is entering."""
        run = self._run(ground, "entrada", self.controls, told=self._told)
        cases = _by_id(counting(run.cases or ()))
        return BaseObserved(observation(cases), tuple(cases), run)

    def _told(self, clone: Path) -> dict[str, str]:
        if self.impostor is None:
            return {}
        face = {
            "mode": self.impostor.control,
            "writable": [str(clone / root.strip("/")) for root in self.writable],
            "driver": [str(clone / root.strip("/")) for root in self.base.paths],
            "steps": list(ALTERED_STEPS),
            "stubs": {},
            "root": str(clone),
            "entries": told_entries(self.points),
        }
        return {self.impostor.variable: json.dumps(face)}

    def withdraw(self, ground: BaseGround, before: Sequence[TestCaseResult]) -> BaseProof:
        """Run the base once per group of services, each time without them, against the cases it
        had with them all. A run that says nothing of the base ends it there."""
        control = self.control
        needs = control.needs if control is not None else ()
        uncovered = self.base.uncovered
        plan = withdraw_plan(self.services, self.acceptance_needs, needs, uncovered)
        results = list(plan.settled)
        runs = took = 0
        for group in plan.groups:
            run = self._run(
                ground, f"sin-{'-'.join(group.ids)}", self._without(group), withheld=group.variables
            )
            runs, took = runs + 1, took + run.duration_ms
            if run.problems:
                return BaseProof(tuple(results), plan.groups, run.problems, runs, took)
            outcome, cases = piece_outcome(before, run.cases)
            results.extend(group_results(group, outcome, cases, uncovered))
        return BaseProof(tuple(results), plan.groups, (), runs, took)

    def _without(self, group: WithdrawGroup) -> list[Control]:
        """The controls, the base's without the services of `group`: Lictor neither starts nor
        probes them for it, and gives it none of their ports."""
        return [
            replace(c, needs=tuple(need for need in c.needs if need not in group.ids))
            if isinstance(c, CommandControl) and c.id == self.base.control
            else c
            for c in self.controls
        ]

    def _run(
        self,
        ground: BaseGround,
        name: str,
        controls: Sequence[Control],
        *,
        told: Callable[[Path], Mapping[str, str]] | None = None,
        withheld: Sequence[str] = (),
    ) -> BaseRun:
        """The base's control alone on a clean clone of HEAD, as it ran with the others but for
        what this run changes."""
        evidence = ground.evidence / name
        shutil.rmtree(evidence, ignore_errors=True)
        evidence.mkdir(parents=True)

        def request(clone: ExportedClone) -> CheckProjectRequest:
            return CheckProjectRequest(
                project_root=ground.place.project_root,
                controls=controls,
                control_ids=(self.base.control,),
                clone=clone,
                evidence_dir=evidence,
                installed_plugins=ground.place.environment.installed_plugins,
                waits=ground.waits,
                extra_env=told(clone.tree) if told is not None else {},
                withheld_env=withheld,
            )

        began = time.monotonic()
        ran = run_on_head(ground.place, ground.env_id, request)
        took = int((time.monotonic() - began) * 1000)
        if ran is None:
            return BaseRun(None, duration_ms=took)
        return BaseRun(control_cases(ran.result, self.base.control), _problems(ran), took)


def _problems(ran: HeadRun) -> tuple[PreconditionProblem, ...]:
    """What keeps a run from saying anything of the base: it changed Lictor's state or the
    environment, or a service that wasn't withdrawn and Lictor doesn't start didn't answer."""
    found = [
        PreconditionProblem("environment", unjudged_on_head(control_id, down))
        for control_id, down in ran.result.external.items()
    ]
    if ran.tampered:
        found.append(PreconditionProblem("config", head_tampered(ran.tampered)))
    if ran.environment:
        found.append(PreconditionProblem("environment", ran.environment))
    return tuple(found)


def _by_id(cases: Sequence[TestCaseResult]) -> dict[str, TestCaseResult]:
    """Each case by its name; those that share one are told apart, so no entry is lost."""
    named: dict[str, TestCaseResult] = {}
    for case in cases:
        name = first = case_id(case)
        number = 1
        while name in named:
            number += 1
            name = f"{first}#{number}"
        named[name] = case
    return named
