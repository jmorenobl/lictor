"""Whether a value a Given fixes ever reaches the code (S55, amendment of ADR-0016)."""

import json
from typing import Literal

from lictor.domain.given_effect import GivenFacts, given_facts, given_outcome, given_targets
from lictor.domain.model import (
    GHERKIN_GIVEN_ALTERABLE_PROPERTY,
    GHERKIN_GIVEN_ALTERED_PROPERTY,
    GHERKIN_GIVEN_SHOWN_PROPERTY,
    INTERFACE_OPAQUE_PROPERTY,
    INTERFACE_TRACE_PROPERTY,
    STEP_PROPERTY,
    StepValue,
    TestCaseResult,
)

_SHOWN = json.dumps([["la espera es de 10 minutos", "espera", "10"], ["un socio", "n", "Ana"]])


def _case(
    trace: str,
    *,
    altered: bool = False,
    status: Literal["passed", "failure", "error", "skipped"] = "failure",
    step: str = "then",
    opaque: int = 0,
) -> TestCaseResult:
    return TestCaseResult(
        name="test_pre_001",
        status=status,
        properties={
            INTERFACE_TRACE_PROPERTY: trace,
            INTERFACE_OPAQUE_PROPERTY: str(opaque),
            GHERKIN_GIVEN_SHOWN_PROPERTY: _SHOWN,
            GHERKIN_GIVEN_ALTERABLE_PROPERTY: "0,1",
            GHERKIN_GIVEN_ALTERED_PROPERTY: "1" if altered else "0",
            STEP_PROPERTY: step,
        },
    )


_CONTROL = _case("0:aaaaaa:11111111,2:bbbbbb:22222222")


def test_a_value_that_changes_a_call_to_the_interface_reaches_the_code() -> None:
    changed = _case("0:aaaaaa:11111111,2:bbbbbb:33333333", altered=True)

    assert given_outcome(changed, _CONTROL, _CONTROL) == "llega"


def test_a_value_that_changes_no_call_has_no_effect_on_the_code() -> None:
    """The Given stores it, and no When passes it: an implementation that ignores it passes."""
    same = _case("0:aaaaaa:11111111,2:bbbbbb:22222222", altered=True)

    assert given_outcome(same, _CONTROL, _CONTROL) == "sin_efecto"


def test_what_can_t_be_told_is_not_judged() -> None:
    same = "0:aaaaaa:11111111,2:bbbbbb:22222222"
    # A call carried an object whose fields the trace can't see: the value may be inside.
    opaque = _case(same, opaque=1)
    assert given_outcome(_case(same, altered=True), opaque, opaque) == "sin_concluir"
    # The run didn't change it, told nothing, or the change broke the Given itself.
    assert given_outcome(_case(same), _CONTROL, _CONTROL) == "sin_concluir"
    assert given_outcome(None, _CONTROL, _CONTROL) == "sin_concluir"
    assert given_outcome(_case(same, altered=True, status="skipped"), _CONTROL, None) == (
        "sin_concluir"
    )
    assert given_outcome(_case("", altered=True, step="given"), _CONTROL, None) == "sin_concluir"


def test_an_argument_that_changes_by_itself_doesn_t_count() -> None:
    """The second control tells what changes between two runs (the time)."""
    again = _case("0:aaaaaa:99999999,2:bbbbbb:22222222")
    moved = _case("0:aaaaaa:55555555,2:bbbbbb:22222222", altered=True)

    assert given_outcome(moved, _CONTROL, again) == "sin_efecto"


def test_the_facts_name_each_value_without_effect_and_count_what_wasn_t_judged() -> None:
    runs = {0: _case("0:aaaaaa:11111111,2:bbbbbb:22222222", altered=True), 1: None}

    facts = given_facts(_CONTROL, dict.fromkeys((0, 1), _CONTROL), runs)

    assert facts == GivenFacts(
        values=2, unused=(StepValue("la espera es de 10 minutos", "espera", "10"),), unjudged=1
    )


def test_only_tests_with_a_value_to_change_are_targets() -> None:
    none = TestCaseResult(name="t", properties={GHERKIN_GIVEN_ALTERABLE_PROPERTY: ""})

    assert given_targets({"PRE-001": _CONTROL, "PRE-002": none}) == ["PRE-001"]


def test_a_run_without_the_second_control_of_its_tests_is_unjudged() -> None:
    runs = {0: _case("0:aaaaaa:11111111,2:bbbbbb:22222222", altered=True)}

    facts = given_facts(_CONTROL, {1: _CONTROL}, runs)

    assert facts == GivenFacts(values=2, unused=(), unjudged=2)


def test_a_second_control_that_ended_otherwise_leaves_the_value_unjudged() -> None:
    changed = _case("0:aaaaaa:11111111,2:bbbbbb:22222222", altered=True)
    passed_alone = _case("0:aaaaaa:11111111,2:bbbbbb:22222222", status="passed")

    facts = given_facts(_CONTROL, {0: passed_alone, 1: passed_alone}, {0: changed, 1: changed})

    assert facts == GivenFacts(values=2, unused=(), unjudged=2)
