"""0.38.0 (amendment of ADR-0007): a control of the run's end runs once over its last HEAD.

With the real profile and `uv`. The person's `lictor.json` adds `pendientes`, a blocking control
with `"stage": "run"` that fails while a `TODO` is left in `src/`. It passes over the HEAD the run
starts from, so the start contract lets the run begin; no attempt runs it, so IVA-003's
implementation, which leaves a `TODO`, is green like the others. Once nothing is left to
implement, `verify_run` runs it once over the last HEAD: it fails, and the run exits 20, with
every green committed, no scenario blamed and the failure told in `report.md`.
"""

from typing import Any

import pytest

from lictor.application.ports import AgentTask
from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
    GOOD_BY_SCENARIO,
    MODULE_PATH,
    Agent,
    Outcome,
    events_of,
    false_greens,
    good_impl,
    green_ids,
    quarantined,
    run_lictor,
    write,
)

ALL = ["IVA-001", "IVA-002", "IVA-003"]
TODO_CONTROL: dict[str, Any] = {
    "id": "pendientes",
    "level": "L2",
    "run": "sh -c '! grep -rn TODO src'",
    "report": "exit-code",
    "mode": "block",
    "stage": "run",
}


def _leaves_a_todo(task: AgentTask, scenario_id: str, attempt: int) -> None:
    """IVA-003's green leaves a `TODO`, which no attempt's control looks for."""
    if scenario_id != "IVA-003":
        good_impl(task, scenario_id, attempt)
        return
    write(task.cwd, MODULE_PATH, f"{GOOD_BY_SCENARIO['IVA-003']}\n# TODO: revisar el redondeo\n")


@pytest.mark.mechanism("controls/run-stage", pr=True)
def test_a_control_of_the_runs_end_fails_once_over_its_head_and_exits_20(
    make_project: ProjectFactory,
) -> None:
    root = make_project(extra_controls=[TODO_CONTROL])
    agent = Agent(impl=_leaves_a_todo)

    assert run_lictor(root, agent) == Outcome(20)

    assert green_ids(root) == ALL
    assert quarantined(root) == []
    assert false_greens(root) == []
    attempts = [e["data"] for e in events_of(root, "verify.finished")]
    assert all(data.get("ok") for data in attempts), "no attempt ran the control of the end"
    [verified] = [e["data"] for e in events_of(root, "run.verified")]
    assert verified["blocked"] == ["pendientes"]
    [finished] = events_of(root, "run.finished")
    assert finished["data"]["exit_code"] == 20
    assert "Falla pendientes, que corre al final del run" in finished["data"]["reason"]
    report = (root / ".lictor" / "report.md").read_text(encoding="utf-8")
    section = report.split("## Controles del final del run")[1].split("\n## ")[0]
    assert "pendientes" in section
