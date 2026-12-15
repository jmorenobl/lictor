"""ADR-0012: the stubs' impostors ask for an assertion of a Then, with doubles.

Before, a fresh driver's pending test was accepted if it failed with `return None` or with
`return True` in some way: a test that read `.total` of what a stub returned, with no assert,
failed by `AttributeError` and was sealed. And a right test whose stub is an order called from a
Given passed with both and rejected the driver (F64). Now some constant has to make an assertion
of the driver fail in a Then; the doubles let a test that reads an attribute reach it, and a test
that doesn't depend on the stubs goes to the impostor of the interface.

The double that lets a test reading `.total` reach its assertion is a row of the doubles' table
(`test_lictor_doubles.py`, `r.total == D(...)`) and of the red check
(`test_check_red_a_double_lets_a_test_reach_its_assertion`); an order a Given calls, which passes
with every constant and goes to the interface, sealed unchecked (F64, S60), is
`test_check_red_a_test_that_doesn_t_depend_on_the_stubs_goes_to_the_interface`.
"""

from collections.abc import Callable

import pytest

from lictor.domain.model import AgentTask
from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
    DRIVER,
    DRIVER_PATH,
    MODULE_PATH,
    STUB,
    TOTAL_CHECK,
    UNIT_TEST,
    Agent,
    Outcome,
    events_of,
    false_greens,
    run_lictor,
    write,
)

# The interface returns an invoice, and the Then reads its total.
_INVOICE = '"""Interfaz."""\n\n\nclass Factura:\n    """Factura."""\n\n' + (
    "    def __init__(self, total: float) -> None:\n        self.total = total\n"
)
_OBJECT_STUB = STUB.replace('"""Interfaz."""\n', _INVOICE).replace(
    "(importe: float) -> float:", "(importe: float) -> Factura:"
)
_OBJECT_GOOD = (
    _OBJECT_STUB.replace("raise NotImplementedError", "return Factura(round(importe * 1.21, 2))", 1)
    .replace("raise NotImplementedError", "return Factura(round(importe * 1.10, 2))", 1)
    .replace("raise NotImplementedError", "return importe < 0", 1)
)
_OBJECT_ORACLE = {
    "IVA-001": "iva.general(100).total == 121",
    "IVA-002": "iva.reducido(100).total == 110",
    "IVA-003": "iva.negativo(-5) is True",
}


def _object_driver(check: str) -> Callable[[AgentTask, int], None]:
    def write_driver(task: AgentTask, _attempt: int) -> None:
        write(task.cwd, MODULE_PATH, _OBJECT_STUB)
        write(task.cwd, DRIVER_PATH, DRIVER.replace(TOTAL_CHECK, check))
        write(task.cwd, "tests/unit/test_smoke.py", UNIT_TEST)

    return write_driver


def _object_impl(task: AgentTask, _scenario_id: str, _attempt: int) -> None:
    write(task.cwd, MODULE_PATH, _OBJECT_GOOD)


@pytest.mark.mechanism("oracle/stub-impostors", pr=True)
def test_a_test_that_reads_without_asserting_is_rejected(make_project: ProjectFactory) -> None:
    """It failed with None and True by an error, and was sealed: it passes with any value."""
    root = make_project()
    weak = _object_driver("calculo().total")
    good = _object_driver("assert calculo().total == esperado")

    def driver(task: AgentTask, attempt: int) -> None:
        (weak if attempt == 1 else good)(task, attempt)

    agent = Agent(driver=driver, impl=_object_impl)

    outcome = run_lictor(root, agent)

    assert outcome == Outcome(0), agent.calls
    assert agent.calls[:2] == ["driver", "driver"]
    [rejected] = events_of(root, "driver.rejected")
    assert rejected["data"]["reason"] == "escenarios"
    assert rejected["data"]["scenarios"]["IVA-001"]["kind"] == "stub_impostor"
    error = str(rejected["data"]["error"])
    assert (
        "El test test_iva_001 del escenario IVA-001 pasa también cuando los stubs devuelven otro "
        "valor en lugar de lanzar NotImplementedError"
    ) in error
    assert "en los Dados" not in error
    assert false_greens(root, _OBJECT_ORACLE) == []
