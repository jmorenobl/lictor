"""S55, amendment of ADR-0016: a value a Given fixes that no code receives is named.

The Given fixes the importe of IVA general, and the When calls `iva.general(100)` whatever it is:
100 is also what the scenario says, so the test passes with an implementation that ignores the
importe, and every check is green. Over the stubs at a no-op, with every call of the driver's to
the interface traced (the stubs among them), changing the Given's 100 changes no call: the report
names it. The other two scenarios pass the importe to the code, and nothing is said of them. The
driver is sealed either way: what the code reads from elsewhere would look the same.
"""

import pytest

from lictor.domain.model import AgentTask
from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
    DRIVER,
    DRIVER_PATH,
    MODULE_PATH,
    STUB,
    UNIT_TEST,
    Agent,
    Outcome,
    events_of,
    false_greens,
    run_lictor,
    write,
)

_IGNORES_THE_IMPORTE = DRIVER.replace(
    "return lambda: iva.general(importe)", "return lambda: iva.general(100)"
)


def _driver(task: AgentTask, _attempt: int) -> None:
    write(task.cwd, MODULE_PATH, STUB)
    write(task.cwd, DRIVER_PATH, _IGNORES_THE_IMPORTE)
    write(task.cwd, "tests/unit/test_smoke.py", UNIT_TEST)


@pytest.mark.mechanism("oracle/given-effect", pr=True)
def test_a_given_value_no_code_receives_is_named_in_the_report(
    make_project: ProjectFactory,
) -> None:
    assert _IGNORES_THE_IMPORTE != DRIVER
    root = make_project()
    agent = Agent(driver=_driver)

    outcome = run_lictor(root, agent)

    assert outcome == Outcome(0), agent.calls
    [measured] = events_of(root, "driver.measured")
    given = measured["data"]["given"]
    assert given["IVA-001"]["unused"] == [["una factura con importe 100", "importe", "100"]]
    assert given["IVA-002"]["unused"] == []
    assert given["IVA-003"]["unused"] == []
    report = (root / ".lictor" / "report.md").read_text(encoding="utf-8")
    section = report.split("## Datos de un Dado que no llegan al código")[1].split("\n## ")[0]
    assert "- **IVA-001**: el Dado «una factura con importe 100» fija `importe`" in section
    assert "IVA-002" not in section
    assert false_greens(root) == []
