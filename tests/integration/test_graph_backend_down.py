"""A backend that answers badly pauses the run and costs no scenario (d18).

These were whole runs of `test_phase1_agent_contract.py`. The decisions are the domain's
(`count_agent_failures`, `is_agent_unavailable`, `classify_agent`, `pause_reason` in
`test_rules.py`) and the exit with 40 is `_paused_exit_code`'s (`test_cli_resume.py`); here the
graph, with fakes, wires them: how many calls a pause takes, by role and by status, that nothing is
quarantined, and that a resume neither loses the attempt nor forgets it may fail once more. The
class keeps its end-to-end cell in repro (`agent/backend-down`): an implementer whose backend
fails twice stops a real run with 40 and quarantines nothing.
"""

from pathlib import Path
from typing import Any

from langgraph.types import Command

from lictor.adapters.agents.fake import FakeExecutor
from lictor.adapters.store.jsonl_eventlog import JsonlEventLog
from lictor.domain.model import AgentStatus, AgentTask
from lictor.orchestration.graph import DURABILITY, create_graph, get_sqlite_saver
from tests.integration.test_graph import GOOD_FILES, _setup_test_environment

RUN = "20261216-150000-0001"
CONFIG: Any = {"configurable": {"thread_id": RUN}}
# The driver and IVA-002; IVA-001's code is the effect's, written only when its backend answers.
FILES = {key: files for key, files in GOOD_FILES.items() if key != "IVA-001"}


class _Backend:
    """Answers `status` to the calls of `role` (a scenario's id or `driver`) while it is down, and
    writes nothing then: what an attempt leaves is verified even after an error."""

    def __init__(self, role: str, status: AgentStatus) -> None:
        self.role, self.status, self.down = role, status, True

    def __call__(self, task: AgentTask, scenario_id: str | None, _calls: int) -> AgentStatus | None:
        if self.down and (scenario_id or task.role) == self.role:
            return self.status
        _write_iva_001(task, scenario_id)
        return None


def _write_iva_001(task: AgentTask, scenario_id: str | None) -> None:
    """IVA-001's good code, which the fake leaves to the effect (`FILES`)."""
    if scenario_id == "IVA-001":
        (task.cwd / "src").mkdir(exist_ok=True)
        (task.cwd / "src" / "iva.py").write_text("# IVA-001: OK\n", encoding="utf-8")


def _start(tmp_path: Path, backend: _Backend) -> tuple[Any, FakeExecutor]:
    executor = FakeExecutor(mode="good", files_to_write=FILES, effect=backend)
    context = _setup_test_environment(tmp_path, executor)
    graph = create_graph(
        context, checkpointer=get_sqlite_saver(tmp_path / ".lictor" / "checkpoints.sqlite")
    )
    graph.invoke(
        {"run_id": RUN, "config_hash": "h", "driver_fresh": True, "driver_attempts": 0},
        config=CONFIG,
        durability=DURABILITY,
    )
    return graph, executor


def _pause(graph: Any) -> str:
    [interrupt] = graph.get_state(CONFIG).tasks[0].interrupts
    return str(interrupt.value["reason"])


def _quarantined(graph: Any) -> list[str]:
    status = graph.get_state(CONFIG).values.get("status", {})
    return [sid for sid, st in status.items() if st == "quarantined"]


def _resume(graph: Any) -> dict[str, Any]:
    return dict(graph.invoke(Command(resume=True), config=CONFIG, durability=DURABILITY))


def test_d18_an_implementer_whose_backend_fails_twice_pauses_and_quarantines_nothing(
    tmp_path: Path,
) -> None:
    graph, executor = _start(tmp_path, _Backend("IVA-001", "error"))

    assert _pause(graph) == "agent_unavailable"
    assert executor.calls.count("IVA-001") == 2
    assert _quarantined(graph) == []


def test_an_auth_failure_pauses_at_the_first_call(tmp_path: Path) -> None:
    graph, executor = _start(tmp_path, _Backend("IVA-001", "auth"))

    assert _pause(graph) == "agent_unavailable"
    assert executor.calls.count("IVA-001") == 1
    assert _quarantined(graph) == []


def test_a_driver_whose_backend_fails_twice_pauses_after_two_calls(tmp_path: Path) -> None:
    graph, executor = _start(tmp_path, _Backend("driver", "error"))

    assert _pause(graph) == "agent_unavailable"
    assert executor.calls == ["driver", "driver"]
    assert graph.get_state(CONFIG).values.get("driver_attempts") == 0


def test_d18_a_resume_once_the_backend_is_back_loses_no_attempt(tmp_path: Path) -> None:
    backend = _Backend("IVA-001", "error")
    graph, _ = _start(tmp_path, backend)
    backend.down = False

    final = _resume(graph)

    assert final.get("exit_code") == 0, final.get("exit_reason")
    assert final.get("status") == {"IVA-001": "green", "IVA-002": "green"}
    events = JsonlEventLog(tmp_path / ".lictor" / "journal.jsonl").events(run_id=RUN)
    attempts = [
        e.data["attempt"]
        for e in events
        if e.type == "lictor.agent.finished.v1" and e.scenarioid == "IVA-001"
    ]
    assert attempts[-1] == 1, attempts


def test_d18_a_resumed_run_tolerates_a_single_failure_again(tmp_path: Path) -> None:
    backend = _Backend("IVA-001", "error")
    graph, executor = _start(tmp_path, backend)
    calls = executor.calls.count("IVA-001")

    def once_more(task: AgentTask, scenario_id: str | None, _calls: int) -> AgentStatus | None:
        if scenario_id == "IVA-001" and executor.calls.count("IVA-001") == calls + 1:
            return "error"
        _write_iva_001(task, scenario_id)
        return None

    executor.effect = once_more
    final = _resume(graph)

    assert final.get("exit_code") == 0, final.get("exit_reason")
    assert executor.calls.count("IVA-001") == calls + 2
