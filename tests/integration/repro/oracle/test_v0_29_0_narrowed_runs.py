"""The red check's runs that judge the new tests run them alone, behind a witness.

In a real project the stubs' four constants ran the whole acceptance (1,383 tests) for 65 new ones.
Now the first constant runs it whole, and again over the new tests alone (`impostor-1-solos`): if
each ends as in the whole one, the other constants run them alone, through `lictor_targets`, by
the identity the red run's report gave each test (0.36.0; before, by the marks pytest-bdd makes of
the tags, which a project's `pytest_bdd_apply_tag` may leave out). The red itself stays whole: it
judges every green.
"""

from pathlib import Path

import pytest
from defusedxml import ElementTree

from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
    Agent,
    Outcome,
    events_of,
    false_greens,
    git,
    run_lictor,
)
from tests.integration.repro.oracle.test_v0_8_0_interface_impostor import (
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


@pytest.mark.mechanism("oracle/narrowed-runs")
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
    assert measured["data"]["crowded"] == []
    assert false_greens(root, _ORACLE) == []


# What encina's `tests/conftest.py` does for `--strict-markers`: pytest-bdd puts no marks.
_NO_MARKS = """

def pytest_bdd_apply_tag(tag, function):
    return True
"""


@pytest.mark.mechanism("oracle/narrowed-runs", pr=True)
def test_the_runs_alone_stay_alone_when_the_project_leaves_no_marks(
    make_project: ProjectFactory,
) -> None:
    """encina (0.36.0): every run told to judge one test ran the 17, 79-107 s each."""
    root = make_project()
    _code_already_meets(root)
    conftest = root / "tests" / "conftest.py"
    before = conftest.read_text(encoding="utf-8") if conftest.is_file() else ""
    conftest.parent.mkdir(parents=True, exist_ok=True)
    conftest.write_text(before + _NO_MARKS, encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "test: sin marcas de pytest-bdd")
    agent = Agent(driver=_driver_over_the_code())

    outcome = run_lictor(root, agent)

    assert outcome == Outcome(0), agent.calls
    [step] = sorted(root.glob(".lictor/runs/*/driver/*-red"))
    assert _tests_run(step / "impostor-1-solos") == ["test_iva_003"]
    assert _tests_run(step / "impostor-2") == ["test_iva_003"]
    [measured] = events_of(root, "driver.measured")
    assert measured["data"]["crowded"] == []
    assert false_greens(root, _ORACLE) == []
