"""What the person reads when the driver's attempts run out, or the driver declares a conflict."""

import pytest

from lictor.domain.driver_rejections import (
    DriverRejection,
    driver_conflict_reason,
    driver_exhausted_reason,
    rejections_from_record,
    rejections_record,
)

_ARCH = DriverRejection(1, "control", ("arquitectura",))
_RED = DriverRejection(2, "regla_del_rojo")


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


def test_a_driver_that_declared_a_conflict_is_told_with_it() -> None:
    """S37: the driver stops naming the two rules, instead of working around them."""
    reason = driver_conflict_reason(" los stubs rompen el control 'arquitectura' ", "falla")

    assert reason == (
        "El driver declara un conflicto: los stubs rompen el control 'arquitectura'\n"
        "Su intento no se pudo sellar:\nfalla"
    )
