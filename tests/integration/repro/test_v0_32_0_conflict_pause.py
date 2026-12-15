"""0.32.0, amendment of ADR-0004: a driver sealed with a conflict on scenarios pauses the run.

Phase 10 of a real project: the driver declared that RIT-003 couldn't pass without breaking
CON-006, its attempt was sealed, and the run went on 17 min and 3.47 $ implementing on a
specification nobody had decided; RIT-003's implementer relaxed the rule. Here the driver declares
a conflict in the first scenario its prompt names: the run stops with 11 right after the seal,
before any implementer is called, repeats the pause while no decision comes, and resumes with each
decision a person may take.
"""

from pathlib import Path

import pytest

from lictor.domain.conflict_pause import Decision
from lictor.domain.model import AgentTask
from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
    GOOD_1,
    MODULE_PATH,
    Agent,
    Outcome,
    events_of,
    false_greens,
    git,
    green_ids,
    planted,
    planted_impl,
    run_from_checkout,
    run_worktree,
    with_refactor,
    write,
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


@pytest.mark.mechanism("lifecycle/conflict-pause")
def test_hold_keeps_the_scenarios_out_of_the_run_and_ends_with_11(
    make_project: ProjectFactory,
) -> None:
    root = make_project()
    agent = _conflicting()
    worktree = _paused(root, agent)

    held = Decision("hold", ("IVA-001", "IVA-003"))
    outcome = run_from_checkout(root, agent, branch="conflicto", decision=held)

    assert outcome == Outcome(11)
    assert agent.calls == ["driver", "IVA-002"]
    assert green_ids(worktree) == ["IVA-002"]
    assert false_greens(worktree) == []
    [finished] = events_of(worktree, "run.finished")
    assert finished["data"]["reason"].startswith("Retenidos por la persona: IVA-001, IVA-003.")
    report = (worktree / ".lictor" / "report.md").read_text(encoding="utf-8")
    assert "## Retenidos" in report
    assert "Destino: sellado; la persona retuvo IVA-001, IVA-003." in report


@pytest.mark.mechanism("lifecycle/conflict-pause")
def test_holding_a_scenario_that_isnt_pending_is_10_and_the_pause_stays(
    make_project: ProjectFactory,
) -> None:
    root = make_project()
    agent = _conflicting()
    worktree = _paused(root, agent)

    wrong = run_from_checkout(
        root, agent, branch="conflicto", decision=Decision("hold", ("IVA-999",))
    )

    assert wrong == Outcome(10)
    assert agent.calls == ["driver"]
    assert not events_of(worktree, "conflict.decided")
    assert run_from_checkout(root, agent, branch="conflicto") == Outcome(11)


def _refactor_meeting_iva_003(task: AgentTask, scenario_id: str, _attempt: int) -> None:
    """IVA-001's refactor also writes IVA-003's function, in the file its green changed: its
    tree meets the held scenario's test."""
    if scenario_id != "IVA-001":
        return
    head, _, tail = GOOD_1.rpartition("raise NotImplementedError")
    write(task.cwd, MODULE_PATH, f"{head}return importe < 0{tail}{planted('IVA-001')}")


@with_refactor
@pytest.mark.mechanism("lifecycle/conflict-pause")
def test_a_held_scenario_never_turns_green_as_a_refactors_collateral(
    make_project: ProjectFactory,
) -> None:
    """I1 of the code review of 0.32.0: `verify_refactor` leaves the held out of the collateral
    candidates as `verify` does. A refactor that changes code may make a held scenario's test
    pass, and `commit_refactor` would turn it green «tras el refactor de IVA-001»."""
    root = make_project()
    agent = _conflicting(Agent(impl=planted_impl, refactor=_refactor_meeting_iva_003))
    worktree = _paused(root, agent)

    held = Decision("hold", ("IVA-003",))
    outcome = run_from_checkout(root, agent, branch="conflicto", decision=held)

    assert outcome == Outcome(11)
    refactors = git(worktree, "log", "--format=%s", "--grep", "^refactor(IVA-001)")
    assert refactors, "IVA-001's refactor had to be applied for the case to prove anything"
    assert green_ids(worktree) == ["IVA-001", "IVA-002"]
    collaterals = [e for e in events_of(worktree, "scenario.green") if e["data"].get("collateral")]
    assert collaterals == []
    assert false_greens(worktree) == []
    report = (worktree / ".lictor" / "report.md").read_text(encoding="utf-8")
    assert "- **IVA-003**: retenido por la persona; su test pasa desde `" in report
    assert "el árbol verificado de IVA-001" in report
