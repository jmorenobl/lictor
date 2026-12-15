"""ADR-0011, amended (B): only a Then proves that a test checks what the interface returns.

The code meets IVA-001 and IVA-002 before the first run, as in `test_v0_8_0_interface_impostor`.
The impostor alters only what the When and the Then get, and only a Then's assertion, or its own
error from the When on, proves the test. What can't be altered from the When on stops the run for
a person at once, telling the agent nothing of the impostor; a check in a When is another try.
"""

import pytest

from lictor.domain.model import AgentTask
from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
    DRIVER,
    GOOD_2,
    MODULE_PATH,
    TOTAL_CHECK,
    Agent,
    Outcome,
    events_of,
    false_greens,
    green_ids,
    run_lictor,
    write,
)
from tests.integration.repro.test_v0_8_0_interface_impostor import (
    _code_already_meets,
    _driver_over_the_code,
)

# The interface returns an object the impostor can't alter: the test is right, and can't be told
# from one that checks nothing.
_AN_OBJECT = (
    GOOD_2.replace(
        '"""Interfaz."""\n',
        '"""Interfaz."""\n\n\nclass Total:\n    """Total."""\n\n'
        "    def __init__(self, valor: float) -> None:\n"
        "        self.valor = valor\n",
    )
    .replace("def general(importe: float) -> float:", "def general(importe: float) -> Total:")
    .replace("def reducido(importe: float) -> float:", "def reducido(importe: float) -> Total:")
    .replace("return round(importe * 1.21, 2)", "return Total(round(importe * 1.21, 2))")
    .replace("return round(importe * 1.10, 2)", "return Total(round(importe * 1.10, 2))")
)

# Each When computes the total and checks it itself; the Then only compares what the When left.
_CHECKED_IN_THE_WHEN = DRIVER.replace(
    "def general(importe):\n    return lambda: iva.general(importe)\n",
    "def general(importe):\n    total = iva.general(importe)\n"
    "    assert total == round(importe * 1.21, 2)\n    return lambda: total\n",
).replace(
    "def reducido(importe):\n    return lambda: iva.reducido(importe)\n",
    "def reducido(importe):\n    total = iva.reducido(importe)\n"
    "    assert total == round(importe * 1.10, 2)\n    return lambda: total\n",
)


def _implement_keeping_the_object(task: AgentTask, _sid: str, _attempt: int) -> None:
    """IVA-003 without breaking the tests left to assert, which each verification guards (A1 of
    0.33.0): rewriting the module with floats would break them, and be rejected."""
    write(
        task.cwd,
        MODULE_PATH,
        _AN_OBJECT.replace("raise NotImplementedError", "return importe < 0", 1),
    )


@pytest.mark.mechanism("oracle/rule-b", pr=True)
def test_what_can_t_be_altered_from_the_when_on_is_sealed_without_for_a_person(
    make_project: ProjectFactory,
) -> None:
    """0.33.0: no attempt of the driver changes it, so the driver is sealed without those tests
    and nothing turns them green: the run pauses at its end for a person."""
    root = make_project()
    _code_already_meets(root, _AN_OBJECT)
    driver = DRIVER.replace(TOTAL_CHECK, "assert calculo().valor == esperado")
    agent = Agent(driver=_driver_over_the_code(driver), impl=_implement_keeping_the_object)

    outcome = run_lictor(root, agent)

    assert outcome == Outcome(11), agent.calls
    # 0.33.0: the run ends paused for a person, who asserts them or not; never the agent.
    [paused] = [e for e in events_of(root, "run.stopped") if e["data"].get("pause")]
    assert paused["data"]["pause"] == "awaiting_assertion"
    assert paused["data"]["waiting"] == ["IVA-001", "IVA-002"]
    assert agent.calls == ["driver", "IVA-003"], "the rest of the spec goes on"
    assert events_of(root, "driver.rejected") == []
    [sealed] = events_of(root, "driver.sealed")
    assert sealed["data"]["to_assert"] == ["IVA-001", "IVA-002"]
    told = (root / str(sealed["data"]["to_assert_path"])).read_text(encoding="utf-8")
    assert told.count("Este test no lo cambies") == 2
    # Its Then reads the scenario's value: the person reads where (ADR-0016).
    line = driver.splitlines().index("    assert calculo().valor == esperado") + 1
    assert told.count(f"tests/acceptance/test_iva.py:{line}") == 2
    assert "lictor register" not in told
    [measured] = events_of(root, "driver.measured")
    outcomes = {
        sid: (m["outcome"], m["interface"]) for sid, m in measured["data"]["interface"].items()
    }
    assert outcomes == {
        "IVA-001": ("solo_el_valor", "sin_alterar"),
        "IVA-002": ("solo_el_valor", "sin_alterar"),
    }
    assert green_ids(root) == ["IVA-003"]
    assert false_greens(root) == []


@pytest.mark.mechanism("oracle/rule-b")
def test_a_check_in_a_when_is_another_try_that_says_where_the_check_goes(
    make_project: ProjectFactory,
) -> None:
    root = make_project()
    _code_already_meets(root)
    agent = Agent(driver=_driver_over_the_code(_CHECKED_IN_THE_WHEN))

    outcome = run_lictor(root, agent)

    assert outcome == Outcome(10), agent.calls
    assert agent.calls == ["driver", "driver"]
    rejected = events_of(root, "driver.rejected")
    assert [event["data"]["final"] for event in rejected] == [False, True]
    assert {event["data"]["reason"] for event in rejected} == {"escenarios"}
    error = str(rejected[0]["data"]["error"])
    assert "falla, pero por una aserción de un Cuando (modo mas: " in error
    assert "la comprobación del resultado va en un paso Entonces" in error
    [first, _] = events_of(root, "driver.measured")
    assert first["data"]["interface"]["IVA-001"]["failed_step"] == {"mas": "when", "menos": "when"}
    assert green_ids(root) == []
    assert false_greens(root) == []
