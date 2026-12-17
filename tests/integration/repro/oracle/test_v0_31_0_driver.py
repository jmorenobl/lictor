"""0.31.0: a step without a definition is a cause of its own, seen at the red.

A real project, phase 7, run 2: CON-004 had a When with no definition. At the red a stub in a Given
before it raised first, so pytest-bdd never looked the When up, and the red looked valid. Only the
runs with the stubs replaced reached it, and told the agent a wrong recipe («compara con assert…»)
as an error outside the project.

Here the Given of every scenario calls the stub, and the When of IVA-001 and IVA-003 has no
definition. The profile's plugin looks every step up before the first one runs, with pytest-bdd's
own lookup, so the red already names it: the first attempt is rejected with both tests to fix as
`undefined_step` (0.33.0: judged test by test, the rejection's `reason` is `escenarios`). The
stubs' impostors still run for the tests in play, but the cause the red found first stands. If
that lookup went away, only pytest-bdd's hook would tell it, past the Given, and this case would
fail: it is the test that the internal API still holds.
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
    good_driver,
    run_lictor,
    write,
)

_GIVEN = "def factura(importe):\n    return importe\n"
_GIVEN_REACHES_THE_STUB = "def factura(importe):\n    iva.general(importe)\n    return importe\n"
_WHEN = (
    '@when("calculo el IVA general", target_fixture="calculo")\n'
    "def general(importe):\n    return lambda: iva.general(importe)\n\n\n"
)
_HIDDEN_WHEN = DRIVER.replace(_GIVEN, _GIVEN_REACHES_THE_STUB).replace(_WHEN, "")


def _driver(task: AgentTask, attempt: int) -> None:
    if attempt > 1:
        good_driver(task, attempt)
        return
    write(task.cwd, MODULE_PATH, STUB)
    write(task.cwd, DRIVER_PATH, _HIDDEN_WHEN)
    write(task.cwd, "tests/unit/test_smoke.py", UNIT_TEST)


@pytest.mark.mechanism("oracle/red-check")
def test_an_undefined_step_a_stub_hides_is_named_at_the_red(make_project: ProjectFactory) -> None:
    assert _GIVEN in DRIVER
    assert _WHEN in DRIVER
    root = make_project()
    agent = Agent(driver=_driver)

    outcome = run_lictor(root, agent)

    assert outcome == Outcome(0), agent.calls
    [rejected] = events_of(root, "driver.rejected")
    assert (rejected["data"]["attempt"], rejected["data"]["reason"]) == (1, "escenarios")
    undefined = {"verdict": "to_fix", "kind": "undefined_step"}
    scenarios = rejected["data"]["scenarios"]
    assert (scenarios["IVA-001"], scenarios["IVA-003"]) == (undefined, undefined)
    assert "«Cuando calculo el IVA general»" in rejected["data"]["error"]
    assert "defínelo en tests/acceptance" in rejected["data"]["error"]
    # The red names it first: the stubs' impostors, which still run for the tests in play,
    # never tell it the wrong recipe of a test that doesn't check what the stubs return.
    assert "compara con assert" not in rejected["data"]["error"]
    assert "pasa también" not in rejected["data"]["error"]
    assert "«Cuando calculo el IVA general»" in agent.prompts["driver"][1]
    assert false_greens(root) == []
