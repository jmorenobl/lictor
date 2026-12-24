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
    FAILURE_PROPERTY,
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


def test_a_failure_at_the_stub_is_no_thens_even_inside_a_then() -> None:
    """A Then that calls the code under test meets the stub there: the code isn't written."""
    at_stub = _case(properties={**WHERE, FAILURE_PROPERTY: "not_implemented"})

    assert failure_sign(at_stub, [RED_ROOT]) is None
    assert failure_sign(_case(properties={FAILURE_PROPERTY: "not_implemented"}), []) is None


def test_a_failure_the_plugin_places_outside_every_step_is_no_thens() -> None:
    """A missing fixture or a setup error: the plugin says no step raised it."""
    outside = _case(properties={**WHERE, STEP_PROPERTY: ""})

    assert failure_sign(outside, [RED_ROOT]) is None


def test_a_root_is_only_replaced_where_the_path_ends() -> None:
    assert normalized_message("en /c/ab/src y /c/a/src y /c/a", ["/c/a"]) == (
        "en /c/ab/src y <clon>/src y <clon>"
    )


def test_the_per_command_home_and_the_runners_numbered_base_are_normalized() -> None:
    scratch = "/var/scratch/lictor-0123456789ab"
    red = (
        f"no existe {scratch}/home-k2j4h5g6/.config/x.toml ni "
        "/var/scratch/runner-of-persona/runner-3/test_iva0/a.csv"
    )
    attempt = (
        f"no existe {scratch}/home-zz9_ab01/.config/x.toml ni "
        "/var/scratch/runner-of-persona/runner-4/test_iva0/a.csv"
    )

    assert normalized_message(red, [RED_ROOT], [scratch]) == (
        "no existe <temporal>/.config/x.toml ni /var/scratch/runner-of-…/runner-…/test_iva0/a.csv"
    )
    assert failure_sign(_case(red), [RED_ROOT], [scratch]) == failure_sign(
        _case(attempt), [ATTEMPT_ROOT], [scratch]
    )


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


# --- a run's own TMPDIR (0.38.2, D6) -------------------------------------------------------------

SCRATCH = "/raiz/lictor-0123456789ab"
OWN = f"{SCRATCH}/t-k2j3h4g5"
MAC_OWN = "/var/folders/xy/T/lictor-0123456789ab/t-k2j3h4g5"
MAC_SERIAL = "/var/folders/xy/T"
MOVED = ((OWN, "/raiz"), (OWN, "/raiz"))
MAC_MOVED = ((MAC_OWN, MAC_SERIAL), (f"/private{MAC_OWN}", f"/private{MAC_SERIAL}"))


def test_the_same_failure_in_serial_and_with_its_own_tmpdir_signs_the_same() -> None:
    serial = _case("FileNotFoundError: /raiz/pytest-of-u/pytest-12/test_x0/f.json")
    batched = _case(f"FileNotFoundError: {OWN}/pytest-of-u/pytest-3/test_x0/f.json")

    assert failure_sign(batched, [ATTEMPT_ROOT], [SCRATCH], MOVED) == failure_sign(
        serial, [RED_ROOT], [SCRATCH]
    )


@pytest.mark.parametrize(
    "own", [pytest.param(MAC_OWN, id="as-made"), pytest.param(f"/private{MAC_OWN}", id="resolved")]
)
def test_either_form_of_the_path_goes_back_to_its_own_serial_root(own: str) -> None:
    serial = _case(f"falta {MAC_SERIAL}/datos.json")
    batched = _case(f"falta {own}/datos.json")
    resolved_serial = _case(f"falta /private{MAC_SERIAL}/datos.json")

    signed = failure_sign(batched, [ATTEMPT_ROOT], [], MAC_MOVED)

    assert signed in (failure_sign(serial, [RED_ROOT]), failure_sign(resolved_serial, [RED_ROOT]))
    assert normalized_message(f"falta {own}/datos.json", [], [], MAC_MOVED).endswith("T/datos.json")


def test_without_pairs_the_signature_is_the_one_before() -> None:
    case = _case(f"assert 0 == 121 en {RED_ROOT}/src/iva.py")

    assert failure_sign(case, [RED_ROOT], [SCRATCH], ()) == failure_sign(
        case, [RED_ROOT], [SCRATCH]
    )


def test_a_pair_only_replaces_a_whole_path() -> None:
    message = f"en {OWN}x/f y en {OWN}/f"

    assert normalized_message(message, [], [], ((OWN, "/raiz"),)) == f"en {OWN}x/f y en /raiz/f"


def test_the_own_tmpdir_goes_back_before_the_scratch_root_takes_it() -> None:
    """Without the pair the scratch root would make it `<temporal>`, which serial never says."""
    message = f"en {OWN}/pytest-of-u/x"

    assert normalized_message(message, [], [SCRATCH]) == "en <temporal>/pytest-of-u/x"
    assert normalized_message(message, [], [SCRATCH], MOVED) == "en /raiz/pytest-of-u/x"


def test_the_longest_pair_goes_first() -> None:
    inner = f"{OWN}/sub"
    message = f"en {inner}/f"

    moved = ((OWN, "/raiz"), (inner, "/otra"))

    assert normalized_message(message, [], [], moved) == "en /otra/f"


def test_a_bare_slash_is_no_pair() -> None:
    assert normalized_message("en /a/b", [], [], (("/", "/x"),)) == "en /a/b"


def test_two_different_failures_never_join_by_their_tmpdir() -> None:
    one = _case(f"falta {OWN}/a.json")
    other = _case(f"falta {OWN}/b.json")

    assert failure_sign(one, [], [], MOVED) != failure_sign(other, [], [], MOVED)


def test_the_longest_own_tmpdir_goes_back_first_whatever_the_order() -> None:
    """The resolved path holds the other one inside it: taken first, the shorter would leave
    `/private` in front of its root."""
    moved = [("/raiz/t-1", "/A"), ("/private/raiz/t-1", "/B")]

    assert normalized_message("en /private/raiz/t-1/x", (), moved=moved) == "en /B/x"
    assert normalized_message("en /raiz/t-1/x", (), moved=moved) == "en /A/x"


def test_an_own_tmpdir_and_its_root_with_a_last_slash_go_back_whole() -> None:
    moved = [("/raiz/t-X/", "/SX/")]

    assert normalized_message("en /raiz/t-X/f", (), moved=moved) == "en /SX/f"


def test_an_own_tmpdir_of_letters_alone_goes_back_too() -> None:
    assert normalized_message("en XX/f", (), moved=[("XX", "/S")]) == "en /S/f"
