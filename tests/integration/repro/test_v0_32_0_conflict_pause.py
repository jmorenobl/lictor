"""0.32.0, amendment of ADR-0004: a driver sealed with a conflict on scenarios pauses the run.

Phase 10 of a real project: the driver declared that RIT-003 couldn't pass without breaking
CON-006, its attempt was sealed, and the run went on 17 min and 3.47 $ implementing on a
specification nobody had decided; RIT-003's implementer relaxed the rule. Here the driver declares
a conflict in the first scenario its prompt names: the run stops with 11 right after the seal,
before any implementer is called, repeats the pause while no decision comes, and resumes with each
decision a person may take.

Lowered: holding (the held neither implemented nor collaterals, of a green's tree or of a
refactor's, and an end with 11) is `test_graph.py`
(`test_held_scenarios_are_neither_implemented_nor_collaterals_and_end_with_11`,
`test_a_held_scenario_never_turns_green_as_a_refactors_collateral`); holding what isn't pending is
`test_cli_conflict.py`, `test_conflict_pause.py` and the graph's
`test_holding_what_isnt_a_scenario_decides_nothing_and_the_pause_stays`.
"""

from pathlib import Path

import pytest

from lictor.domain.conflict_pause import Decision
from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
    Agent,
    Outcome,
    events_of,
    false_greens,
    green_ids,
    run_from_checkout,
    run_worktree,
)

ALL = ["IVA-001", "IVA-002", "IVA-003"]


def _conflicting(agent: Agent | None = None) -> Agent:
    """A driver that declares a conflict on the first scenario its prompt names; the
    implementers are the harness's good ones, or `agent`'s."""
    agent = agent or Agent()
    agent.executor.default_mode = "conflict_scenario"
    agent.executor.scenario_modes = dict.fromkeys(ALL, "good")
    return agent


def _paused(root: Path, agent: Agent) -> Path:
    outcome = run_from_checkout(root, agent, branch="conflicto")
    assert outcome == Outcome(11), outcome
    return run_worktree(root, "lictor/conflicto")


@pytest.mark.mechanism("lifecycle/conflict-pause", pr=True)
def test_a_sealed_conflict_pauses_before_implementing_and_dismiss_goes_on(
    make_project: ProjectFactory,
) -> None:
    root = make_project()
    agent = _conflicting()

    worktree = _paused(root, agent)

    assert agent.calls == ["driver"], "nothing is implemented on an undecided conflict"
    [stop] = events_of(worktree, "run.stopped")
    assert stop["data"]["pause"] == "sealed_conflict"
    assert stop["data"]["pending"] == ["IVA-001"]
    report = (worktree / ".lictor" / "report.md").read_text(encoding="utf-8")
    assert "Destino: sellado; pausa con 11 para que decida una persona." in report
    journal = (worktree / ".lictor" / "journal.jsonl").read_bytes()

    again = run_from_checkout(root, agent, branch="conflicto")

    assert again == Outcome(11), "without a decision the pause repeats"
    assert agent.calls == ["driver"]
    assert (worktree / ".lictor" / "journal.jsonl").read_bytes() == journal, "and writes nothing"

    decided = run_from_checkout(root, agent, branch="conflicto", decision=Decision("dismiss"))

    assert decided == Outcome(0)
    assert green_ids(worktree) == ALL
    assert false_greens(worktree) == []
    [decision] = events_of(worktree, "conflict.decided")
    assert decision["data"]["decision"] == "dismiss"
    [finished] = events_of(worktree, "run.finished")
    assert "la persona decidió seguir" in finished["data"]["reason"]
