"""Regla: la condición de un grupo y la de un check son el mismo registro inmutable."""

import dataclasses
import os
import typing

import pytest

FIELDS = {"field", "operator", "value"}


def espera(escenario: str) -> None:
    due = os.environ.get("LICTOR_DUE")
    if due is not None and escenario not in due.split():
        pytest.skip(f"lictor: espera a {escenario}")


def _records(hint: object) -> set[type]:
    found = {hint} if isinstance(hint, type) and dataclasses.is_dataclass(hint) else set()
    return found.union(*map(_records, typing.get_args(hint)))  # X | None, tuple[X, ...]


def _conditions(cls: type) -> set[type]:
    held = set().union(*map(_records, typing.get_type_hints(cls).values()))
    return {r for r in held if FIELDS <= {f.name for f in dataclasses.fields(r)}}


def test_a_group_and_a_check_share_their_condition() -> None:
    espera("GRP-001")
    from pipeline import model

    loose = [f"Check.{f.name}" for f in dataclasses.fields(model.Check) if f.name in FIELDS]
    assert not loose, f"Regla: la condición va en su registro inmutable; retira {', '.join(loose)}."
    shared = _conditions(getattr(model, "Group", object)) & _conditions(model.Check)
    assert any(r.__dataclass_params__.frozen for r in shared), (
        "Regla: Group y Check guardan su condición (campo, operador, valor) en el mismo registro "
        "inmutable; añade pipeline.model.Group y compártelo."
    )
