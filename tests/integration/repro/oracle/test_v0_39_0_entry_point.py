"""0.39.0 (ADR-0029): a scenario that names an entry point has a test that goes in through it.

In a real project the scenarios named the command and the API, their tests called the domain below,
and both interfaces were written by hand under no oracle. Here the project declares its till
(`iva.caja:cobrar`) and the first driver is the suite's good one, which calls `iva.general`: its
red is valid and its assertion right, and it is rejected all the same. The till calls the driver's
stub, so what the repair enters by is seen with the stub at a constant. The case ends at the seal,
where the mechanism does: a whole run, without stubs and with a library's entry point, is in
`test_example_entry_points.py`.
"""

from typing import Any

import pytest

from lictor.domain.model import AgentTask
from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
    DRIVER,
    DRIVER_PATH,
    Agent,
    Outcome,
    events_of,
    git,
    good_driver,
    run_lictor,
    write,
)

# The till exists before the run, and works for what needs no VAT: the base goes through it.
TILL = (
    '"""La caja."""\n\nimport iva\n\n\ndef cobrar(importe: float) -> float:\n    """Cobra."""\n'
    "    return iva.general(importe) if importe else 0\n"
)
BASE_TEST = "from iva import caja\n\n\ndef test_caja():\n    assert caja.cobrar(0) == 0\n"
CONFIG: dict[str, Any] = {
    "entry_points": [
        {
            "id": "caja",
            "form": "cli",
            "enters": "iva.caja:cobrar",
            "named_by": ["calculo el IVA general"],
        }
    ],
    "base": {"control": "base", "paths": ["tests/base/"]},
    "paths": {"protected": ["tests/base/"]},
}
BASE_CONTROL: dict[str, Any] = {
    "id": "base",
    "level": "L2",
    "run": "uv run pytest tests/base -q --junitxml {out}",
    "report": "junit",
    "mode": "block",
}
_BENEATH = "def general(importe):\n    return lambda: iva.general(importe)\n"
_ENTERING = "def general(importe):\n    total = caja.cobrar(importe)\n    return lambda: total\n"
REPAIRED = DRIVER.replace(_BENEATH, _ENTERING).replace(
    "import iva\n", "import iva\nfrom iva import caja\n", 1
)


def _driver(task: AgentTask, attempt: int) -> None:
    if attempt == 1:
        good_driver(task)
    else:
        write(task.cwd, DRIVER_PATH, REPAIRED)


@pytest.mark.mechanism("oracle/entry-point", pr=True)
def test_a_test_beneath_its_entry_point_is_rejected_and_its_repair_sealed(
    make_project: ProjectFactory,
) -> None:
    root = make_project(extra_controls=[BASE_CONTROL], config_changes=CONFIG)
    write(root, "src/iva/caja.py", TILL)
    write(root, "tests/base/test_caja.py", BASE_TEST)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "feat: la caja y su base de pruebas")
    agent = Agent(driver=_driver, impl=lambda *_: "rate_limited")

    outcome = run_lictor(root, agent)

    assert outcome == Outcome(50), agent.calls
    assert agent.calls == ["driver", "driver", "IVA-001"]
    [rejected] = events_of(root, "driver.rejected")
    assert {sid: s["kind"] for sid, s in rejected["data"]["scenarios"].items()} == {
        "IVA-001": "entry_point",
        "IVA-002": "red",
        "IVA-003": "entry_point",
    }
    assert (
        "ninguna llamada que el driver hace en ese paso es a `iva.caja:cobrar`"
        in (agent.prompts["driver"][1])
    )
    beneath, sealed = [e["data"]["entry"]["IVA-001"] for e in events_of(root, "driver.measured")]
    assert (beneath["outcome"], sealed["outcome"], sealed["entered"]) == (
        "por_debajo",
        "entra",
        ["caja"],
    )
    assert len(events_of(root, "driver.sealed")) == 1
