"""0.36.0 (ADR-0010): the threshold is the refactor's goal, and the run says what stayed open.

With the real profile and `uv`. In the aip pass a green left a function above the limit and a
probe named `test_tmp_probe.py` (§22.4), and no agent could delete a file (§6.1). Here the
refactor is told both with their ids, deletes the probe with Lictor's command, leaves the
function with a reason on `LICTOR: OPEN`, and is applied; the run exits 0 and its last line
names what stays open, whose reason only `report.md` tells.
"""

import os
import subprocess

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
    green_ids,
    run_lictor,
    with_refactor,
    write,
)

ALL = ["IVA-001", "IVA-002", "IVA-003"]
PROBE = "src/iva/tmp_probe.py"
# Complexity 12 with Lictor's definition, the same as in the case of 0.13.0.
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
REASON = "las ramas son la tabla del reglamento, una por caso"


def _impl(task: AgentTask, scenario_id: str, _attempt: int) -> None:
    write(task.cwd, MODULE_PATH, GOOD_BY_SCENARIO[scenario_id] + COMPLEX)
    if scenario_id == "IVA-001":
        write(task.cwd, PROBE, "PRUEBA = 1\n")


def _refactor(task: AgentTask, scenario_id: str, _attempt: int) -> None:
    if scenario_id != "IVA-001":
        return
    [rule] = [t for t in task.allowed_tools if t.endswith("lictor_remove.py:*)")]
    command = rule.removeprefix("Bash(").removesuffix(":*)").split()
    # The backend's adapter gives the command its copy; this agent runs in the harness's process.
    env = {**os.environ, "LICTOR_REMOVE_ROOT": str(task.cwd)}
    subprocess.run([*command, PROBE], cwd=task.cwd, env=env, check=True, capture_output=True)


@with_refactor
@pytest.mark.mechanism("refactor/design-findings", pr=True)
def test_a_finding_left_with_its_reason_is_applied_and_the_run_names_what_stays(
    make_project: ProjectFactory,
) -> None:
    root = make_project()
    agent = Agent(impl=_impl, refactor=_refactor)
    agent.executor.answers = {"refactor:IVA-001": f'LICTOR: OPEN {{"C1": "{REASON}"}}'}

    assert run_lictor(root, agent) == Outcome(0)

    assert green_ids(root) == ALL
    [prompt] = agent.prompts["refactor:IVA-001"]
    assert "- C1 src/iva/__init__.py:" in prompt
    assert f"- N1 {PROBE}" in prompt
    [first] = [e for e in events_of(root, "scenario.refactored") if e["scenarioid"] == "IVA-001"]
    assert first["data"]["outcome"] == "applied"
    assert first["data"]["declared"] == {"C1": REASON}
    [left] = first["data"]["open"]
    assert (left["kind"], left["subject"], left["reason"]) == ("complexity", "`_clasifica`", REASON)
    assert not (root / PROBE).exists()
    [finished] = events_of(root, "run.finished")
    assert (
        finished["data"]["reason"].count(
            "Diseño del trabajo: sigue abierto en 1 función por encima de 10"
        )
        == 1
    )
    assert REASON not in finished["data"]["reason"]
    design = (root / ".lictor" / "report.md").read_text(encoding="utf-8").split("## Diseño")[1]
    assert f"(motivo: {REASON})" in design.split("##")[0]
    assert false_greens(root) == []
