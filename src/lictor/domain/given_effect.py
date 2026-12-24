"""Whether a value a Given fixes ever reaches the code (S55, amendment of ADR-0016).

A Given can fix a value («the first wait is 10 minutes») that no When ever passes to the code: the
value is the parameter's default, the step stores it, and nothing reads it. The test passes with
an implementation that ignores it, and nothing says so. The impostor of the Gherkin changes each
value a Given receives, alone, over the stubs at a no-op and with the interface tracing the
driver's calls, the stubs among them: a value whose change changes no call reached no code.

What the trace can't see stays unjudged: a call that carried an object whose fields it can only
name by its class (an instance of an ORM), a run that didn't change the value or told nothing, and
a change the Given itself broke on. A test whose control already carried such an object isn't run
again: nothing its changes said would count. Nor is a value denied where no call changed but the
trace can't tell (0.38.3): the changed test stopped before calls its control made (its When broke
on the value), or its calls change by themselves between the two controls (a random part of an
argument), and the value may travel right there. Nothing here rejects a driver: a value the code
reads from a place no call shows (a clock, a setting) would look the same, so the person reads
what was found.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from lictor.domain.gherkin_proof import reached_the_interface, with_control
from lictor.domain.model import StepValue, TestCaseResult

GivenOutcome = Literal[
    "llega",  # changing it changed a call of the driver's to the interface
    "sin_efecto",  # changing it changed no call: no code received it
    "sin_concluir",  # nothing can be told
]


@dataclass(frozen=True)
class GivenFacts:
    """What the impostor of the Gherkin saw of one test's Given values."""

    values: int
    unused: tuple[StepValue, ...] = ()  # those whose change reached no call
    unjudged: int = 0  # those nothing could be told of


def given_targets(control: Mapping[str, TestCaseResult]) -> list[str]:
    """The tests with a Given value the impostor of the Gherkin can change, but those with a call
    that carried an opaque object: `given_outcome` tells nothing of them, whatever a run says."""
    return [
        sid for sid, case in control.items() if case.given.alterable and not case.given.opaque_calls
    ]


def given_outcome(
    case: TestCaseResult | None, control: TestCaseResult, again: TestCaseResult | None
) -> GivenOutcome:
    """What one run that changed a Given's value says of it."""
    if case is None or case.status == "skipped" or not case.given.altered:
        return "sin_concluir"
    if control.given.opaque_calls or case.failed_step == "given":
        return "sin_concluir"
    if reached_the_interface(case, control, again):
        return "llega"
    return "sin_concluir" if _cant_deny(case, control, again) else "sin_efecto"


def _cant_deny(case: TestCaseResult, control: TestCaseResult, again: TestCaseResult | None) -> bool:
    """Whether a run that changed no call still can't say the value has no effect: its trace is
    shorter than its base's (the one `reached_the_interface` compares with), or the test's calls
    differ between the two controls. Coarse on purpose: the measure says less, never more."""
    base = control if again is None else again
    return (
        len(case.interface_trace) < len(base.interface_trace)
        or control.interface_trace != base.interface_trace
    )


def given_facts(
    control: TestCaseResult,
    again: Mapping[int, TestCaseResult | None],
    runs: Mapping[int, TestCaseResult | None],
) -> GivenFacts:
    """Judge each Given value of one test by the run that changed it (`runs`: by number), beside
    the second control of that run's tests (`again`, by number)."""
    values = control.given.values
    outcomes = {
        n: given_outcome(with_control(runs.get(n), control, again.get(n)), control, again.get(n))
        for n in control.given.alterable
    }
    unused = tuple(values[n] for n, o in outcomes.items() if o == "sin_efecto" and n < len(values))
    judged = sum(1 for outcome in outcomes.values() if outcome != "sin_concluir")
    return GivenFacts(len(values), unused, len(values) - judged)
