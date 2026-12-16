"""0.33.0, second part (ADR-0025, point 7): the driver's retry repairs the attempt it rejected.

In a real project the third run's first attempt was rejected for one `skip` mark and its retry,
from HEAD, rewrote 78 tests. Now the retry works on a copy of the attempt, and the journal
measures each attempt as a repair (`lictor.driver.measured.v1`, `repair`) beside what its call
cost (`agent.finished`): what deciding `max_driver_attempts` against whole attempts needs.
"""

from typing import Any

import pytest

from lictor.domain.model import AgentTask
from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
    DRIVER,
    DRIVER_PATH,
    NEGATIVE_CHECK,
    Agent,
    Outcome,
    events_of,
    false_greens,
    good_driver,
    green_ids,
    require,
    run_lictor,
    write,
)

# IVA-003's Then fails by an error of its own, not by the stub: its red is not valid.
_BROKEN_THEN = DRIVER.replace(NEGATIVE_CHECK, 'raise RuntimeError("sin escribir")')
_REDUCED = "def reducido(importe):\n    return lambda: iva.reducido(importe)\n"
# IVA-002's When fails by an error of its own: a test the attempt before accepted, broken.
_BROKEN_WHEN = DRIVER.replace(_REDUCED, 'def reducido(importe):\n    raise RuntimeError("roto")\n')


def _repairing_driver(task: AgentTask, attempt: int) -> None:
    """A whole first attempt; each retry reads what the one before left and changes one step."""
    if attempt == 1:
        good_driver(task)
        write(task.cwd, DRIVER_PATH, _BROKEN_THEN)
        return
    left = (task.cwd / DRIVER_PATH).read_text(encoding="utf-8")
    require(left == (_BROKEN_THEN if attempt == 2 else _BROKEN_WHEN), "la copia no es el intento")
    write(task.cwd, DRIVER_PATH, _BROKEN_WHEN if attempt == 2 else DRIVER)


def _by_attempt(root: Any, kind: str) -> dict[int, dict[str, Any]]:
    """Each driver event of a kind, by the attempt it belongs to."""
    found = [
        e["data"] for e in events_of(root, kind) if e["data"].get("role", "driver") == "driver"
    ]
    return {int(data["attempt"]): data for data in found}


@pytest.mark.mechanism("oracle/driver-retry-repairs", pr=True)
def test_each_retry_repairs_its_attempt_and_the_journal_measures_it(
    make_project: ProjectFactory,
) -> None:
    root = make_project(config_changes={"limits": {"max_driver_attempts": 3}})
    agent = Agent(driver=_repairing_driver)

    outcome = run_lictor(root, agent)

    assert outcome == Outcome(0), agent.calls
    assert agent.calls[:3] == ["driver", "driver", "driver"]
    started = _by_attempt(root, "agent.started")
    trees = {n: started[n]["from"] for n in (1, 2, 3)}
    assert [(started[n]["repairs"], trees[n] == "HEAD") for n in (1, 2, 3)] == [
        (None, True),
        (1, False),
        (2, False),
    ]
    assert trees[2] != trees[3]
    # The second attempt fixed IVA-003 and broke IVA-002, which the first accepted: the third
    # hears it first, as a regression.
    rejected = _by_attempt(root, "driver.rejected")
    assert {
        sid: s["kind"] for sid, s in rejected[1]["scenarios"].items() if s["kind"] != "red"
    } == {"IVA-003": "red_rule"}
    told = agent.prompts["driver"][2]
    assert "En el intento 2 el rojo aceptó los tests de IVA-001, IVA-003." in told
    assert "- IVA-002 (un intento anterior lo aceptó): su test no falla por un rojo válido." in told
    measured = _by_attempt(root, "driver.measured")
    assert [measured[n]["repair"] for n in (2, 3)] == [
        {
            "from_tree": trees[2],
            "files_changed": 1,
            "accepted_before": 2,
            "accepted_after": 2,
            "regressions": ["IVA-002"],
        },
        {
            "from_tree": trees[3],
            "files_changed": 1,
            "accepted_before": 2,
            "accepted_after": 3,
            "regressions": [],
        },
    ]
    whole = measured[1]["repair"]
    assert (whole["from_tree"], whole["accepted_before"], whole["regressions"]) == (None, 0, [])
    assert whole["files_changed"] > 1, "a whole attempt writes the stubs and the driver"
    # What each call cost and how many turns it took, beside its measure.
    finished = _by_attempt(root, "agent.finished")
    assert all(finished[n]["cost_usd"] > 0 and finished[n]["turns"] for n in (1, 2, 3))
    assert green_ids(root) == ["IVA-001", "IVA-002", "IVA-003"]
    assert false_greens(root) == []
