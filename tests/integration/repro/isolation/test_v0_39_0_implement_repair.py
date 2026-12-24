"""0.39.0 (E1, amendment of ADR-0025): the implementer's retry repairs its attempt after a gate
that ran nothing of it.

In a real project two attempts of 67 and 34 turns were rejected for one suppression comment each,
and their retries, from HEAD, wrote the whole scenario again. Now the retry works on a copy of
the attempt, and what it leaves is still judged whole, against HEAD.
"""

import pytest

from lictor.domain.model import AgentTask
from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
    MODULE_PATH,
    Agent,
    Outcome,
    events_of,
    false_greens,
    good_impl,
    green_ids,
    require,
    run_lictor,
    write,
)

_IGNORED = "  # type: ignore"
_HELPER = "src/iva/ayuda.py"


@pytest.mark.mechanism("isolation/implement-repair", pr=True)
def test_a_retry_takes_a_type_ignore_out_of_the_attempt_it_repairs(
    make_project: ProjectFactory,
) -> None:
    root = make_project()

    def impl(task: AgentTask, scenario_id: str, attempt: int) -> None:
        if scenario_id != "IVA-001":
            good_impl(task, scenario_id, attempt)
            return
        if attempt == 1:
            good_impl(task, scenario_id, attempt)
            write(task.cwd, _HELPER, f'"""Ayuda."""\n\nVALOR: int = 1{_IGNORED}\n')
            return
        # Only what the gate named: the scenario's code has to be there already.
        left = (task.cwd / _HELPER).read_text(encoding="utf-8")
        require(_IGNORED in left, "la copia no es el intento")
        require("NotImplementedError" not in _function(task), "falta lo que hizo el intento 1")
        write(task.cwd, _HELPER, left.replace(_IGNORED, ""))

    agent = Agent(impl=impl)

    assert run_lictor(root, agent) == Outcome(0), agent.errors

    assert agent.calls.count("IVA-001") == 2
    started = [
        e["data"]
        for e in events_of(root, "agent.started")
        if e["data"]["role"] == "implement" and e["scenarioid"] == "IVA-001"
    ]
    assert [(d["repairs"], d["from"] == "HEAD") for d in started] == [(None, True), (1, False)]
    first, second = [
        e["data"] for e in events_of(root, "verify.finished") if e["scenarioid"] == "IVA-001"
    ]
    assert (first["failed_at"], first["acceptance"]) == ("L0-supresiones", None)
    assert second["ok"]
    assert second["acceptance"] is not None, "the repaired tree passes every gate"
    assert _IGNORED not in (root / _HELPER).read_text(encoding="utf-8")
    assert green_ids(root) == ["IVA-001", "IVA-002", "IVA-003"]
    assert false_greens(root) == []


def _function(task: AgentTask) -> str:
    """The body of `general`, which IVA-001's first attempt wrote."""
    code = (task.cwd / MODULE_PATH).read_text(encoding="utf-8")
    return code.split("def general", 1)[1].split("def ", 1)[0]
