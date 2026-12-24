"""0.38.2 (`acceptance.parallel`): the impostors' runs of one phase go side by side, each in its
own clone and `TMPDIR`, and the red check gives what it gives one at a time.

The code meets IVA-001 and IVA-002 before the first run: the interface's impostor proves both,
its control and its two modes in one batch, with the real runner, git and environment.
"""

from pathlib import Path

import pytest

from lictor.application.run_files import OWN_TMP_PREFIX, scratch_roots
from lictor.bootstrap import process_cpus
from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
    Agent,
    Outcome,
    events_of,
    false_greens,
    require,
    run_lictor,
)
from tests.integration.repro.oracle.test_v0_8_0_interface_impostor import (
    _code_already_meets,
    _driver_over_the_code,
    _green_events,
)


@pytest.mark.mechanism("oracle/interface-impostor")
def test_the_interface_proves_side_by_side_what_it_proves_one_at_a_time(
    make_project: ProjectFactory,
) -> None:
    require(process_cpus() >= 2, "hacen falta 2 CPU para ir a la vez")
    root = make_project(config_changes={"acceptance": {"parallel": 4}})
    _code_already_meets(root)
    agent = Agent(driver=_driver_over_the_code())

    outcome = run_lictor(root, agent)

    assert outcome == Outcome(0), agent.calls
    assert agent.calls == ["driver", "IVA-003"]
    greens = _green_events(root)
    assert {sid: greens[sid]["proof"] for sid in ("IVA-001", "IVA-002")} == {
        "IVA-001": "interface",
        "IVA-002": "interface",
    }
    [measured] = events_of(root, "driver.measured")
    interface = measured["data"]["phases"]["interface"]
    assert interface["workers"] >= 2
    assert interface["interfered"] is False
    roots = [Path(r) for r in scratch_roots(root)]
    leftovers = [p for r in roots if r.is_dir() for p in r.glob(f"{OWN_TMP_PREFIX}*")]
    assert leftovers == [], "every run's own TMPDIR is gone"
    assert false_greens(root) == []
