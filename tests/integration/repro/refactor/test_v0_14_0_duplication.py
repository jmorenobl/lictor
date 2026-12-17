"""0.14.0 (ADR-0014, F65): the refactor sees the clones its green left, and can't add more.

With the real profile and `uv`: a refactor that leaves more tokens in clones than its green is
discarded at `L0-regresión`, with the green kept. That the refactor's prompt names the clones its
green left, with a command to measure them, is `test_refactor_scenario.py` and
`test_duplication.py`; that the profile's control measures without blocking and its command, run
from the copy of the profile's files, measures with the profile's module is `F65-duplication` in
`tests/unit/test_measures_python_uv.py`; what the journal and `report.md` say of the measure is
`test_duplication.py`. That a measure never blocks a verification is the PR cell of
`controls/measures-without-blocking`, in `test_v0_13_0_complexity.py`.
"""

from pathlib import Path

import pytest

from lictor.application.ports import AgentTask
from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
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
_BODY = """
    total = 0
    for e in datos:
        if e is None:
            continue
        total += e * factor
        if total > limite:
            raise ValueError("demasiado")
    return round(-total / len(datos), 2)
"""
# Two functions with the same body: one clone of 50 tokens, 100 in clones.
REPEATED = f"""

def _suma(datos: list[int], factor: int, limite: int) -> float:{_BODY}

def _resta(datos: list[int], factor: int, limite: int) -> float:{_BODY}
"""


def _outcomes(root: Path) -> dict[str, tuple[str, str | None]]:
    return {
        e["scenarioid"]: (e["data"]["outcome"], e["data"]["failed_at"])
        for e in events_of(root, "scenario.refactored")
    }


@with_refactor
@pytest.mark.mechanism("refactor/duplication-guard", pr=True)
def test_a_refactor_that_leaves_more_repeated_code_is_discarded_and_the_green_stays(
    make_project: ProjectFactory,
) -> None:
    def refactor(task: AgentTask, scenario_id: str, _attempt: int) -> None:
        write(task.cwd, MODULE_PATH, planted_code(scenario_id) + REPEATED)

    root = make_project()

    assert run_lictor(root, Agent(impl=planted_impl, refactor=refactor)) == Outcome(0)

    assert green_ids(root) == ALL
    assert _outcomes(root) == dict.fromkeys(ALL, ("discarded", "L0-regresión"))
    assert "_suma" not in (root / MODULE_PATH).read_text(encoding="utf-8")
    reasons = [
        line
        for path in (root / ".lictor" / "runs").rglob("*-refactor-verify*/error.txt")
        for line in path.read_text(encoding="utf-8").splitlines()
    ]
    assert any("duplication: tokens en clones: 100, y en el verde 0" in line for line in reasons)
    assert not git(root, "log", "--format=%s", "--grep", "^refactor(")
    assert false_greens(root) == []
