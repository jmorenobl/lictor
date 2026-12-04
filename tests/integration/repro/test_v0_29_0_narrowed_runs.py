"""The red check's runs that judge the new tests run them alone, behind a witness.

In a real project the stubs' four constants ran the whole acceptance (1,383 tests) for 65 new ones.
Now the first constant runs it whole, and again over the new tests alone (`impostor-1-solos`): if
each ends as in the whole one, the other constants run them alone, through `lictor_targets` and
the tags pytest-bdd turns into marks. The red itself stays whole: it judges every green.
"""

from pathlib import Path

from defusedxml import ElementTree

from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import Agent, Outcome, events_of, false_greens, run_lictor
from tests.integration.repro.test_v0_8_0_interface_impostor import (
    _code_already_meets,
    _driver_over_the_code,
)

_ORACLE = {
    "IVA-001": "iva.general(100) == 121",
    "IVA-002": "iva.reducido(100) == 110",
    "IVA-003": "iva.negativo(-5) is True",
}


def _tests_run(run: Path) -> list[str]:
    tree = ElementTree.parse(run / "acceptance.xml")
    return sorted(str(case.get("name")) for case in tree.iter("testcase"))


def test_the_constants_after_the_first_run_only_the_new_test(make_project: ProjectFactory) -> None:
    """IVA-001 and IVA-002 were met before Lictor ran: only IVA-003 is a new pending test."""
    root = make_project()
    _code_already_meets(root)
    agent = Agent(driver=_driver_over_the_code())

    outcome = run_lictor(root, agent)

    assert outcome == Outcome(0), agent.calls
    [step] = sorted(root.glob(".lictor/runs/*/driver/*-red"))
    every = ["test_iva_001", "test_iva_002", "test_iva_003"]
    assert _tests_run(step) == every  # the red
    assert _tests_run(step / "impostor-1") == every
    assert _tests_run(step / "impostor-1-solos") == ["test_iva_003"]
    assert _tests_run(step / "impostor-2") == ["test_iva_003"]
    [measured] = events_of(root, "driver.measured")
    assert measured["data"]["apart"] == []
    assert false_greens(root, _ORACLE) == []
