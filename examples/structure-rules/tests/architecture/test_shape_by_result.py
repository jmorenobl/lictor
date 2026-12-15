"""Regla: un grupo es un nodo Group del modelo, no un alias de su primer paso."""

import importlib
import os
from types import ModuleType

import pytest

PIPELINE = "step fetch -> clean\ngroup clean: dedupe trim\nstep dedupe -> trim\n"


def espera(escenario: str) -> None:
    due = os.environ.get("LICTOR_DUE")
    if due is not None and escenario not in due.split():
        pytest.skip(f"lictor: espera a {escenario}")


@pytest.fixture(scope="module")
def parser() -> ModuleType:
    espera("GRP-001")
    return importlib.import_module("pipeline.parser")


def test_a_reference_to_a_group_keeps_naming_it(parser: ModuleType) -> None:
    fetch = next(s for s in parser.parse_pipeline(PIPELINE).steps if s.name == "fetch")
    assert fetch.next_step == "clean", (
        "Regla: un grupo no es un alias de su primer paso; quita la sustitución del nombre del "
        f"grupo por su primer paso. `fetch -> clean` quedó en {fetch.next_step!r}."
    )
