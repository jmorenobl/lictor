"""A person registers scenarios as green: what Lictor can't prove, said by someone who knows.

With a fresh driver, a scenario the code already meets passes exactly like one whose test checks
nothing, so Lictor never marks it green on its own. This is how a person does, and says so. Since
0.33.0 the scenario needs a test in HEAD, judged first as the run judges one at its end
(`AssertScenarios`): what the interface proves is registered as proved, without asking; what it
can't prove the person asserts, with what they read in the commit; and a scenario without a test,
whose test fails, or doesn't check the result, isn't registered at all, nor are the others. Nor
is one a person's test waits for that the second run of the blocking controls, with git's greens
and it due, couldn't prove (ADR-0026, point 3).
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace

from lictor.application.ports import AuditSink, Vcs
from lictor.application.spec_history import SpecHistory
from lictor.application.usecases.assert_scenarios import (
    AssertionProbe,
    AssertScenarios,
    ProbeClass,
    ProbeRequest,
)
from lictor.domain.assertion import STOPPING, Asserter, Via, claim_text, problem_text
from lictor.domain.conflict_pause import split_ids
from lictor.domain.errors import EnvironmentUnavailableError, SpecError
from lictor.domain.model import PreconditionProblem, Scenario
from lictor.domain.person_tests import WaitRules
from lictor.domain.rules import ScenarioClass, registration_problems


@dataclass(frozen=True)
class RegistrationPlan:
    """What registering would register and assert, or why it can't be done."""

    probe: AssertionProbe | None = None
    identity: str = ""
    problems: tuple[PreconditionProblem, ...] = ()
    run_id: str = ""

    @property
    def proved(self) -> list[str]:
        return [test.sid for test in self.probe.having("proved")] if self.probe else []

    @property
    def unproved(self) -> list[str]:
        return [test.sid for test in self.probe.having("unproved")] if self.probe else []

    @property
    def notes(self) -> tuple[str, ...]:
        """What Lictor saw of the tests it couldn't prove, to read before asserting them."""
        return self.probe.notes if self.probe else ()

    def leaving(self, ids: Collection[str]) -> "RegistrationPlan":
        """The same plan without those scenarios."""
        if self.probe is None:
            return self
        tests = {sid: test for sid, test in self.probe.tests.items() if sid not in ids}
        return replace(self, probe=replace(self.probe, tests=tests))

    def statements(self) -> list[str]:
        """What the person asserts of each test the interface couldn't prove."""
        if self.probe is None:
            return []
        return [
            f"{claim_text('Afirmas', test, 'register')}." for test in self.probe.having("unproved")
        ]


@dataclass(frozen=True)
class _Asked:
    """What a plan starts from: the identity, and each asked scenario's class."""

    identity: str
    classes: dict[str, ProbeClass] = field(default_factory=dict)
    scenarios: tuple[Scenario, ...] = ()
    # What is due by git's greens for HEAD's specification (ADR-0026).
    waits: WaitRules | None = None


class RegisterScenarios:
    """Check what a person asks to register, judge its tests, then commit it on top of HEAD."""

    def __init__(
        self, vcs: Vcs, history: SpecHistory, audit: AuditSink, asserting: AssertScenarios
    ) -> None:
        self.vcs = vcs
        self.history = history
        self.audit = audit
        self.asserting = asserting
        self.project_root = asserting.project_root

    def plan(self, requested: Sequence[str], run_id: str) -> RegistrationPlan:
        """Say what registering `requested` does; all of them or none.

        The IDs go repeated or separated by commas, as `lictor run --assert` takes them (P-A6 of
        the 0.33.0 pass: `register A,B` looked for a scenario named «A,B»).
        """
        asked = self._asked(split_ids(requested))
        if isinstance(asked, tuple):
            return RegistrationPlan(problems=asked, run_id=run_id)
        probe = self.asserting.probe(
            ProbeRequest(
                run_id=run_id,
                classes=asked.classes,
                scenario_ids=[s.id.value for s in asked.scenarios],
                scenario_files={s.id.value: s.file for s in asked.scenarios},
                waits=asked.waits,
            )
        )
        if probe.error is not None:
            cause = f"No se pudo juzgar el test en HEAD: {probe.error.cause}"
            problem = (
                PreconditionProblem("environment", cause)
                if probe.error.environment
                else PreconditionProblem("config", cause)
            )
            return RegistrationPlan(problems=(problem,), run_id=run_id)
        stopping = probe.having(*STOPPING)
        if stopping:
            problems = tuple(
                PreconditionProblem("config", probe.reasons.get(t.sid) or problem_text(t))
                for t in stopping
            )
            return RegistrationPlan(problems=problems, run_id=run_id)
        return RegistrationPlan(probe, asked.identity, run_id=run_id)

    def _asked(self, requested: Sequence[str]) -> _Asked | tuple[PreconditionProblem, ...]:
        """The identity and the classes of what is asked, or why nothing can be registered."""
        changed = self.vcs.status()
        if changed:
            message = (
                f"El árbol de trabajo tiene cambios sin confirmar: {', '.join(changed)}. "
                "Confírmalos o descártalos: el registro va sobre HEAD."
            )
            return (PreconditionProblem("repository", message),)
        try:
            identity = self.vcs.committer_identity()
        except EnvironmentUnavailableError as err:
            return (PreconditionProblem("environment", str(err)),)
        try:
            scenarios = self.history.spec_source.load(self.project_root / "features")
        except SpecError as err:
            return (PreconditionProblem("config", f"Spec inválida: {err}"),)
        classes = self.history.classify({s.id.value: s.spec_hash for s in scenarios})
        problems = registration_problems(requested, classes)
        if problems:
            return tuple(PreconditionProblem("config", problem) for problem in problems)
        chosen: dict[str, ProbeClass] = {
            sid: "reopened" if classes[sid] == "reopened" else "new"
            for sid in dict.fromkeys(requested)
        }
        return _Asked(identity, chosen, tuple(scenarios), self._waits(classes))

    def _waits(self, classes: Mapping[str, ScenarioClass]) -> WaitRules:
        """What is due by git for HEAD's specification: its greens (ADR-0026)."""
        greens = [sid for sid, found in classes.items() if found == "green"]
        return WaitRules.of(greens, classes, self.history.retired(classes.keys()))

    def register_proved(self, plan: RegistrationPlan) -> str | None:
        """Register what the interface proved, without asking: the commit, or None."""
        if plan.probe is None or not plan.proved:
            return None
        return self.asserting.commit_proved(plan.probe, plan.proved, plan.run_id, "register")

    def execute(self, plan: RegistrationPlan, via: Via) -> str | None:
        """Commit what was asserted, answered the way `via` says, and move the branch to it: the
        commit, or None."""
        if plan.probe is None or not plan.unproved:
            return None
        asserter = Asserter(plan.identity, via)
        return self.asserting.commit_asserted(
            plan.probe, plan.unproved, asserter, plan.run_id, "register"
        )
