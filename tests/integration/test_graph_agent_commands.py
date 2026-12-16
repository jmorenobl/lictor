"""The agent's commands come from the controls the run verifies (F83, S17).

These were whole runs of `test_v0_21_0_agent_commands.py` and `test_v0_25_0_agent_tools.py`. The
derivation is the domain's (`agent_commands`, `granted_tools` in `test_controls.py`) and what the
real profile and a `lictor.json` give it is `test_config.py`; here the graph, with fakes, wires
the context's controls into each implementer's prompt and tools. The class keeps its end-to-end
cell in repro (`agent/commands-from-controls`): the implementer hears the real profile's
commands, the acceptance included.
"""

import dataclasses
from pathlib import Path

from lictor.adapters.agents.fake import FakeExecutor
from lictor.domain.controls import CommandControl
from lictor.domain.model import AgentStatus, AgentTask
from tests.integration.test_graph import GOOD_FILES, _run_to_the_end, _setup_test_environment

LINT = CommandControl(id="lint", level="L1", run="lint-runner src -q", report="exit-code")
FORMAT = CommandControl(
    id="format", level="L1", run="fmt-runner --check", report="exit-code", agent_fix="fmt-runner"
)
SECRETS = CommandControl(id="secretos", level="L4", run="true --secretos", report="exit-code")
KEPT = CommandControl(
    id="guardado", level="L4", run="true --guardado", report="exit-code", grants_agent=False
)
TOOLS = ["Bash(lint-runner:*)", "Bash(fmt-runner:*)", "Bash(acceptance-runner:*)"]


def test_f83_s17_each_implementer_hears_the_controls_commands_and_may_run_them(
    tmp_path: Path,
) -> None:
    calls: list[AgentTask] = []

    def keep(task: AgentTask, scenario_id: str | None, _calls: int) -> AgentStatus | None:
        if scenario_id == "IVA-001":
            calls.append(task)
        return None

    executor = FakeExecutor(mode="good", files_to_write=GOOD_FILES, effect=keep)
    context = _setup_test_environment(tmp_path, executor)
    context = dataclasses.replace(
        context,
        controls=[*context.controls, LINT, FORMAT, SECRETS, KEPT],
        allowed_tools=TOOLS,
    )

    assert _run_to_the_end(context, "run-ordenes").get("exit_code") == 0

    [task] = calls
    lines = task.prompt.splitlines()
    assert any(
        line.startswith("- Tras tu último cambio, ejecuta `fmt-runner` (el control format bloquea)")
        for line in lines
    ), task.prompt
    for check in ("lint-runner src -q", "fmt-runner --check", "true --secretos"):
        assert f"  - `{check}`" in lines, task.prompt
    assert "y estas órdenes tal cual: `true --secretos`" in task.prompt
    assert "Bash(true --secretos)" in task.allowed_tools
    assert not [tool for tool in task.allowed_tools if "guardado" in tool]
    assert "guardado" not in task.prompt
