"""The signature of a Then's failure, and whether it never moved from the red (S69)."""

from typing import Literal

import pytest

from lictor.domain.failure_sign import (
    always_as_red,
    failure_sign,
    normalized_message,
    reached_sign,
    same_under_every_constant,
)
from lictor.domain.model import (
    FRAME_PROPERTY,
    LINE_PROPERTY,
    STEP_PROPERTY,
    TestCaseResult,
)

RED_ROOT = "/home/persona/.cache/lictor/verify-abc/tree"
ATTEMPT_ROOT = "/home/persona/.cache/lictor/verify-xyz/tree"
WHERE = {STEP_PROPERTY: "then", FRAME_PROPERTY: "tests/acceptance/test_iva.py", LINE_PROPERTY: "12"}

Status = Literal["passed", "failure", "error", "skipped"]


def _case(
    message: str | None = "assert 0 == 121",
    properties: dict[str, str] | None = None,
    status: Status = "failure",
) -> TestCaseResult:
    return TestCaseResult(
        name="test_iva_001",
        status=status,
        message=message,
        properties=WHERE if properties is None else properties,
    )


def test_the_message_loses_the_clones_root_and_the_memory_addresses() -> None:
    message = f"assert <Factura object at 0x7f3a2b1c> == 121 in {RED_ROOT}/src/iva.py"

    assert normalized_message(message, [RED_ROOT]) == (
        "assert <Factura object at 0x…> == 121 in <clon>/src/iva.py"
    )


def test_the_longest_root_goes_first_and_a_bare_slash_is_no_root() -> None:
    resolved = f"/private{RED_ROOT}"
    message = f"en {resolved}/src/iva.py y /usr/lib"

    assert (
        normalized_message(message, ["/", RED_ROOT, resolved]) == "en <clon>/src/iva.py y /usr/lib"
    )


def test_the_same_failure_in_two_clones_has_the_same_signature() -> None:
    red = _case(f"assert 0 == 121 en {RED_ROOT}/src/iva.py, <X at 0x7f00>")
    attempt = _case(f"assert 0 == 121 en {ATTEMPT_ROOT}/src/iva.py, <X at 0x7fff12>")

    sign = failure_sign(red, [RED_ROOT])

    assert sign is not None
    assert sign == failure_sign(attempt, [ATTEMPT_ROOT])
    assert len(sign) == 16


@pytest.mark.parametrize(
    "other",
    [
        _case("assert 1 == 121"),
        _case(properties={**WHERE, LINE_PROPERTY: "13"}),
        _case(properties={**WHERE, FRAME_PROPERTY: "tests/acceptance/steps.py"}),
        _case(properties={FRAME_PROPERTY: WHERE[FRAME_PROPERTY], LINE_PROPERTY: "12"}),
    ],
    ids=["mensaje", "línea", "frame", "sin paso"],
)
def test_another_message_line_frame_or_step_is_another_signature(other: TestCaseResult) -> None:
    assert failure_sign(other, [ATTEMPT_ROOT]) != failure_sign(_case(), [RED_ROOT])


@pytest.mark.parametrize("status", ["passed", "skipped"])
def test_a_test_that_didnt_fail_has_no_signature(status: Status) -> None:
    assert failure_sign(_case(status=status), [RED_ROOT]) is None
    assert failure_sign(None, [RED_ROOT]) is None


def test_an_error_is_signed_as_a_failure_is() -> None:
    assert failure_sign(_case(status="error"), [RED_ROOT]) is not None


@pytest.mark.parametrize("step", ["given", "when"])
def test_a_failure_in_another_step_is_no_thens(step: str) -> None:
    """A red that fails at a stub in the When says the code isn't written yet."""
    assert failure_sign(_case(properties={**WHERE, STEP_PROPERTY: step}), [RED_ROOT]) is None


def test_without_the_plugins_properties_only_the_message_signs_it() -> None:
    """The generic profile: weaker, two failures with the same message look the same."""
    bare = _case(properties={})

    sign = failure_sign(bare, [RED_ROOT])

    assert sign is not None
    assert sign == failure_sign(_case(properties={}), [ATTEMPT_ROOT])
    assert sign != failure_sign(_case("otro", properties={}), [RED_ROOT])


def test_a_failure_with_neither_frame_nor_message_has_no_signature() -> None:
    assert failure_sign(_case(None, properties={STEP_PROPERTY: "then"}), [RED_ROOT]) is None
    assert failure_sign(_case("  ", properties={}), [RED_ROOT]) is None


def test_an_attempt_that_reached_the_acceptance_keeps_an_empty_sign_without_a_failure() -> None:
    assert reached_sign(_case(status="passed"), [ATTEMPT_ROOT]) == ""
    assert reached_sign(_case(), [ATTEMPT_ROOT]) == failure_sign(_case(), [RED_ROOT])


@pytest.mark.parametrize(
    ("red", "attempts", "same"),
    [
        ("a", ["a", "a"], True),
        # An attempt stopped before the acceptance (a control) says nothing.
        ("a", [None, "a"], True),
        ("a", ["a", None], True),
        # At least one has to reach it.
        ("a", [None, None], False),
        ("a", [], False),
        # One that moved the Then, or passed it while breaking a green, isn't the red's.
        ("a", ["a", "b"], False),
        ("a", ["", "a"], False),
        # A red without a signature compares with nothing.
        (None, ["a"], False),
        ("", ["", ""], False),
    ],
)
def test_always_as_red_asks_every_attempt_that_reached_the_acceptance(
    red: str | None, attempts: list[str | None], same: bool
) -> None:
    assert always_as_red(red, attempts) is same


def test_same_under_every_constant_needs_each_run_to_fail_as_the_red() -> None:
    red = {"IVA-001": "a", "IVA-002": "b", "IVA-003": "c"}
    runs = [
        {"IVA-001": "a", "IVA-002": "b", "IVA-003": "x"},
        {"IVA-001": "a", "IVA-003": "c"},  # IVA-002 passed with this constant
    ]

    assert same_under_every_constant(red, runs) == ("IVA-001",)


def test_same_under_every_constant_with_no_run_is_none_and_sorted_otherwise() -> None:
    assert same_under_every_constant({"IVA-001": "a"}, []) == ()
    red = {"IVA-002": "b", "IVA-001": "a"}
    assert same_under_every_constant(red, [dict(red)]) == ("IVA-001", "IVA-002")
