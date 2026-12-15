"""What the person reads when the driver's attempts run out, or the driver declares a conflict."""

import pytest

from lictor.domain.declared_conflict import DeclaredConflict, judge_declaration
from lictor.domain.driver_rejections import (
    DriverRejection,
    accepted_before,
    attempt_name,
    driver_conflict_reason,
    driver_exhausted_reason,
    last_judged,
    rejections_from_record,
    rejections_record,
    unjudged_conflict_reason,
)
from lictor.domain.model import ConflictDeclaration

_ARCH = DriverRejection(1, "control", ("arquitectura",))
_RED = DriverRejection(2, "regla_del_rojo")


def test_attempt_0_is_named_as_heads_driver_judged_with_no_agent() -> None:
    """0.36.0: attempt 0 is outside `max_driver_attempts`, and the reason says so."""
    head = DriverRejection(0, "mapeo")

    reason = driver_exhausted_reason(1, (head, DriverRejection(1, "regla_del_rojo")), "x")

    assert reason.splitlines()[:3] == [
        "Driver rechazado tras 1 intento y el driver de HEAD:",
        "- Driver de HEAD (sin agente): un test no se pudo asociar a su escenario.",
        "- Intento 1: el rojo no es válido.",
    ]
    assert attempt_name(0) == "el driver de HEAD (sin agente)"
    assert attempt_name(2) == "el intento 2"


def test_the_exhausted_driver_names_the_cause_of_every_attempt() -> None:
    reason = driver_exhausted_reason(2, (_ARCH, _RED), "el rojo falla con error en src/x.py")

    assert reason.splitlines()[:3] == [
        "Driver rechazado tras 2 intentos:",
        "- Intento 1: no pasa el control 'arquitectura'.",
        "- Intento 2: el rojo no es válido.",
    ]
    assert "Último error:\nel rojo falla con error en src/x.py" in reason


def test_a_control_that_rejected_any_attempt_brings_the_note_for_the_person() -> None:
    """S36: the note came only when the last attempt failed by a control."""
    reason = driver_exhausted_reason(2, (_ARCH, _RED), "x")

    assert reason.endswith(
        'escribe "driver": false en ese control de lictor.json, y el commit del driver dejará '
        "de pasarlo antes del sello."
    )
    assert "'arquitectura'" in reason.split("\n\n")[-1]


def test_without_a_control_there_is_no_note() -> None:
    assert '"driver": false' not in driver_exhausted_reason(1, (_RED,), "x")


def test_a_kind_without_its_own_words_is_named_as_it_is() -> None:
    reason = driver_exhausted_reason(1, (DriverRejection(1, "L0-rutas"),), "x")

    assert "- Intento 1: L0-rutas." in reason


@pytest.mark.parametrize(
    "rejections", [(), (_ARCH,), (_ARCH, _RED, DriverRejection(3, "impostor"))]
)
def test_the_rejections_read_back_from_the_state(rejections: tuple[DriverRejection, ...]) -> None:
    assert rejections_from_record(rejections_record(rejections)) == rejections


@pytest.mark.parametrize("raw", [None, "x", [{"attempt": "1", "kind": "x"}], [{"kind": "x"}], [3]])
def test_a_state_out_of_its_shape_reads_as_no_rejection(raw: object) -> None:
    assert rejections_from_record(raw) == ()


def _conflict(declaration: ConflictDeclaration) -> DeclaredConflict:
    return judge_declaration(declaration, role="driver", pending={"RIT-003"}, driver_roots=())


def test_a_driver_that_declared_a_conflict_is_told_with_it() -> None:
    """S37: the driver stops naming the two rules, instead of working around them."""
    declared = ConflictDeclaration(
        "{}", True, rules=("la forma de los stubs", "arquitectura"), reason="rompen las capas"
    )

    reason = driver_conflict_reason(_conflict(declared), "falla")

    assert reason == (
        "El driver declara un conflicto entre reglas (la forma de los stubs; arquitectura): "
        "rompen las capas\nSu intento no se pudo sellar:\nfalla"
    )


def test_a_driver_conflict_names_the_pending_scenario_and_the_others() -> None:
    declared = ConflictDeclaration("{}", True, scenarios=("CON-006", "RIT-003"))

    reason = driver_conflict_reason(_conflict(declared), "falla")

    assert reason.startswith("El driver declara un conflicto en RIT-003 (con CON-006)\n")


def test_a_conflict_the_environment_left_unjudged_is_named() -> None:
    declared = ConflictDeclaration("{}", True, scenarios=("RIT-003",), reason="choca")

    reason = unjudged_conflict_reason(_conflict(declared), " sin red ")

    assert reason == (
        "sin red\n\nEl driver declaró además un conflicto, que no se juzgó porque su intento no "
        "llegó a verificarse: en RIT-003: choca"
    )


def test_a_rejection_that_declared_a_conflict_says_so() -> None:
    """N1: a conflict with no pending scenario doesn't stop the driver, and isn't lost."""
    rejection = DriverRejection(
        1, "regla_del_rojo", declared="declaró un conflicto sin un escenario pendiente (nombra X-1)"
    )

    reason = driver_exhausted_reason(1, (rejection,), "x")

    assert reason.splitlines()[1] == (
        "- Intento 1: el rojo no es válido (declaró un conflicto sin un escenario pendiente "
        "(nombra X-1))."
    )
    assert rejections_from_record(rejections_record((rejection,))) == (rejection,)


def test_an_undefined_step_has_its_own_line() -> None:
    reason = driver_exhausted_reason(1, (DriverRejection(1, "paso_sin_definir"),), "x")

    assert "- Intento 1: un paso del Gherkin no tiene definición." in reason


def test_a_declared_note_out_of_its_shape_reads_as_no_rejection() -> None:
    raw = [{"attempt": 1, "kind": "x", "controls": [], "declared": 3}]

    assert rejections_from_record(raw) == ()


def test_an_attempt_rejected_for_its_tests_names_each_cause() -> None:
    """0.33.0: once the attempts run out, the person reads each attempt's tests and causes."""
    first = DriverRejection(1, "control", ("lint",), tests=(("A", "stub_impostor"),))
    second = DriverRejection(2, "escenarios", tests=(("A", "red_rule"), ("B", "respecified")))

    reason = driver_exhausted_reason(2, (first, second), "x")

    assert (
        "- Intento 1: no pasa el control 'lint'.\n"
        "  A: su test no comprueba lo que devuelven los stubs.\n"
        "- Intento 2: hay tests que el rojo no acepta.\n"
        "  A: su test no falla por un rojo válido; B: cambió su especificación"
    ) in reason


def test_the_tests_and_the_accepted_ones_survive_the_state() -> None:
    rejection = DriverRejection(2, "escenarios", tests=(("A", "red_rule"),), accepted=("B", "C"))

    record = rejections_record((rejection,))

    assert record == [
        {
            "attempt": 2,
            "kind": "escenarios",
            "controls": [],
            "tests": {"A": "red_rule"},
            "accepted": ["B", "C"],
        }
    ]
    assert rejections_from_record(record) == (rejection,)


@pytest.mark.parametrize(
    "item",
    [
        {"attempt": 1, "kind": "x", "tests": ["A"]},
        {"attempt": 1, "kind": "x", "accepted": "A"},
    ],
)
def test_tests_of_another_shape_lose_only_the_list(item: dict[str, object]) -> None:
    assert rejections_from_record([item]) == ()


def test_what_was_accepted_before_is_the_last_judged_attempts() -> None:
    """N5 of 0.33.0's second review: an `L0-*` rejection, or a rejected call, judged no test; a
    repair after it is measured against the last attempt the red check judged."""
    judged = DriverRejection(1, "escenarios", tests=(("B", "regla_del_rojo"),), accepted=("A",))
    l0 = DriverRejection(2, "L0-supresiones")

    assert last_judged([judged, l0]) == judged
    assert accepted_before([judged, l0]) == ("A",)
    assert last_judged([l0]) is None
    assert accepted_before([]) == ()
    tests_only = DriverRejection(3, "escenarios", tests=(("B", "regla_del_rojo"),))
    assert last_judged([judged, tests_only, l0]) == tests_only
    assert accepted_before([judged, tests_only]) == ()


def test_each_attempt_names_its_controls_only_when_they_rejected_it() -> None:
    both = DriverRejection(1, "control", ("lint", "types"))
    mapped = DriverRejection(2, "mapeo", ("lint",))

    assert driver_exhausted_reason(2, (both, mapped), "x").splitlines()[1:3] == [
        "- Intento 1: no pasa los controles 'lint', 'types'.",
        "- Intento 2: un test no se pudo asociar a su escenario.",
    ]


def test_a_rejection_keeps_only_what_it_has() -> None:
    assert rejections_record([DriverRejection(1, "mapeo")]) == [
        {"attempt": 1, "kind": "mapeo", "controls": []}
    ]


@pytest.mark.parametrize(
    "raw",
    [
        [{"attempt": 1, "kind": "mapeo"}, {"attempt": 2, "kind": 3, "controls": []}],
        [{"attempt": 1, "kind": "mapeo"}, "nada"],
    ],
)
def test_one_rejection_that_cant_be_read_loses_the_list(raw: list[object]) -> None:
    assert rejections_from_record(raw) == ()
    assert rejections_from_record(raw[:1]) == (DriverRejection(1, "mapeo"),)
