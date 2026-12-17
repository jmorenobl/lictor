"""0.13.0 (ADR-0013, F60): the refactor sees the complexity its green left, and can't raise it.

With the real profile and `uv`: the `complexity` control measures every verification without
blocking, and a refactor that leaves more above the limit than its green is discarded at
`L0-regresión`, with the green kept. That the refactor's prompt names the functions its green left
above the limit, with a command to measure them, is `test_refactor_scenario.py` and
`test_complexity.py`; that the command, run from the copy of the profile's files, measures with
the profile's module is `F60-complexity` in `tests/unit/test_measures_python_uv.py`.
"""

from pathlib import Path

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
    git,
    green_ids,
    planted_code,
    planted_impl,
    run_lictor,
    with_refactor,
    write,
)

ALL = ["IVA-001", "IVA-002", "IVA-003"]
# Complexity 12 with Lictor's definition: 6 `if`, 5 operands after the first and a ternary.
COMPLEX = '''

def _clasifica(a: bool, b: bool, c: bool, d: bool) -> int:
    """Una función con muchas ramas."""
    if a and b and c:
        return 1
    if a or d:
        return 2
    if b:
        return 3
    if c and d:
        return 4
    if a and d:
        return 7
    return 5 if d else 6
'''


def _outcomes(root: Path) -> dict[str, tuple[str, str | None]]:
    return {
        e["scenarioid"]: (e["data"]["outcome"], e["data"]["failed_at"])
        for e in events_of(root, "scenario.refactored")
    }


def _with(task: AgentTask, scenario_id: str, extra: str) -> None:
    write(task.cwd, MODULE_PATH, GOOD_BY_SCENARIO[scenario_id] + extra)


@with_refactor
@pytest.mark.mechanism("refactor/complexity-guard", pr=True)
def test_a_refactor_that_leaves_more_complexity_is_discarded_and_the_green_stays(
    make_project: ProjectFactory,
) -> None:
    def refactor(task: AgentTask, scenario_id: str, _attempt: int) -> None:
        write(task.cwd, MODULE_PATH, planted_code(scenario_id) + COMPLEX)

    root = make_project()

    assert run_lictor(root, Agent(impl=planted_impl, refactor=refactor)) == Outcome(0)

    assert green_ids(root) == ALL
    assert _outcomes(root) == dict.fromkeys(ALL, ("discarded", "L0-regresión"))
    assert "_clasifica" not in (root / MODULE_PATH).read_text(encoding="utf-8")
    reasons = [
        line
        for path in (root / ".lictor" / "runs").rglob("*-refactor-verify*/error.txt")
        for line in path.read_text(encoding="utf-8").splitlines()
    ]
    assert any("complejidad por encima del límite" in line for line in reasons)
    assert not git(root, "log", "--format=%s", "--grep", "^refactor(")
    assert false_greens(root) == []


@pytest.mark.mechanism("controls/measures-without-blocking", pr=True)
def test_every_verification_measures_complexity_without_blocking(
    make_project: ProjectFactory,
) -> None:
    def impl(task: AgentTask, scenario_id: str, _attempt: int) -> None:
        _with(task, scenario_id, COMPLEX)

    root = make_project()

    assert run_lictor(root, Agent(impl=impl)) == Outcome(0)

    assert green_ids(root) == ALL
    finished = [e for e in events_of(root, "verify.finished") if e["data"].get("controls")]
    complexity = [e["data"]["controls"]["complexity"] for e in finished]
    assert complexity
    assert all(c["mode"] == "measure" and not c["passed"] for c in complexity)
    assert complexity[-1]["complexity"] == {"limit": 10, "over": 1, "excess": 2, "peak": 2}
    report = (root / ".lictor" / "report.md").read_text(encoding="utf-8")
    assert "1 función supera 10 (la peor, 12)" in report
