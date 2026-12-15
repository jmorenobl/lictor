"""0.7.0 (ADR-0010): a refactor after each implemented green, verified like an attempt.

With the real profile and `uv`: a refactor that keeps behaviour goes in as a commit of its own,
and the run's final tree, which no `Scenario:` commit names any more, still meets every green.
One that passes fewer unit tests than its green is discarded, and the green stays: that is
`refactor_regressions` in `tests/unit/test_refactor.py` and the gate `L0-regresión` in
`test_a_refactor_that_passes_fewer_unit_tests_than_its_green_is_a_regression`
(`tests/unit/test_verify_attempt.py`); the run that keeps the green after a discarded refactor is
the PR cell of `refactor/complexity-guard`.
"""

from pathlib import Path

import pytest

from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
    Agent,
    Outcome,
    events_of,
    false_greens,
    git,
    good_refactor,
    green_ids,
    planted_impl,
    run_lictor,
    with_refactor,
)

ALL = ["IVA-001", "IVA-002", "IVA-003"]
SUBJECT = "mejorar el código sin cambiar el comportamiento"


def _refactor_commits(root: Path) -> list[str]:
    log = git(root, "log", "--reverse", "--format=%s")
    return [line for line in log.splitlines() if line.startswith("refactor(")]


def _outcomes(root: Path) -> dict[str, tuple[str, str | None]]:
    return {
        e["scenarioid"]: (e["data"]["outcome"], e["data"]["failed_at"])
        for e in events_of(root, "scenario.refactored")
    }


@with_refactor
@pytest.mark.mechanism("refactor/cycle", pr=True)
def test_each_implemented_green_gets_a_refactor_that_keeps_every_green(
    make_project: ProjectFactory,
) -> None:
    root = make_project()
    agent = Agent(impl=planted_impl, refactor=good_refactor)

    assert run_lictor(root, agent) == Outcome(0)

    assert green_ids(root) == ALL
    assert _refactor_commits(root) == [f"refactor({sid}): {SUBJECT}" for sid in ALL]
    assert _outcomes(root) == dict.fromkeys(ALL, ("applied", None))
    # The final tree is the last refactor's, which no `Scenario:` commit names.
    assert git(root, "log", "-1", "--format=%s").startswith("refactor(IVA-003)")
    assert false_greens(root) == []
    assert not git(root, "status", "--short")
