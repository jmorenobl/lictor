"""0.36.0 (amendment of ADR-0010): the run consolidates its design at its end.

With the real profile and `uv`. Each green plants a function above the complexity limit, and
its refactor leaves it: what one scenario's refactor may not see whole is the run's design. Once
nothing is left to implement, one agent gets every finding of the work, removes them in one
attempt, and its change passes the same verification as a refactor's; the run commits it with
its own subject and trailers, stops because nothing stays open, and says so in `report.md`.
"""

import pytest

from lictor.application.ports import AgentTask
from lictor.domain.consolidation import CONSOLIDATION_SUBJECT, CONSOLIDATION_TRAILER
from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
    GOOD_BY_SCENARIO,
    MODULE_PATH,
    Agent,
    Outcome,
    events_of,
    false_greens,
    git,
    green_ids,
    planted_impl,
    run_lictor,
    with_consolidation,
    write,
)

ALL = ["IVA-001", "IVA-002", "IVA-003"]
PLANTED = ("_ramas_001", "_ramas_002", "_ramas_003")


def _refactor(task: AgentTask, scenario_id: str, _attempt: int) -> None:
    """A green's refactor leaves its finding; the consolidation removes every one."""
    if not scenario_id:
        write(task.cwd, MODULE_PATH, GOOD_BY_SCENARIO["IVA-003"])


@with_consolidation
@pytest.mark.mechanism("refactor/consolidation", pr=True)
def test_the_consolidation_closes_what_the_refactors_left_and_the_run_says_so(
    make_project: ProjectFactory,
) -> None:
    root = make_project()
    agent = Agent(impl=planted_impl, refactor=_refactor)

    assert run_lictor(root, agent) == Outcome(0)

    assert green_ids(root) == ALL
    assert agent.calls.count("consolidation") == 1
    [prompt] = agent.prompts["refactor:None"]
    assert all(f"`{name}`" in prompt for name in PLANTED)
    applied, stopped = [e["data"] for e in events_of(root, "run.consolidated")]
    assert (applied["outcome"], len(applied["asked"]), applied["open"]) == ("applied", 3, [])
    assert (stopped["outcome"], stopped["stopped"]) == ("stopped", "nothing")
    started = [e["data"] for e in events_of(root, "agent.started")]
    assert [d["attempt"] for d in started if d.get("phase") == "consolidation"] == [1]
    [finished] = events_of(root, "run.finished")
    assert finished["data"]["design_open"] == []
    message = git(root, "log", "-1", "--format=%B")
    assert message.startswith(CONSOLIDATION_SUBJECT)
    assert f"{CONSOLIDATION_TRAILER}: 1" in message
    report = (root / ".lictor" / "report.md").read_text(encoding="utf-8")
    section = report.split("## Consolidación")[1].split("\n## ")[0]
    assert "- Intento 1: aplicado en `" in section
    assert "- Terminada: nada del trabajo sigue abierto." in section
    assert false_greens(root) == []
