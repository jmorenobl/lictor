"""The agent's commands come from the controls the run verifies (F83, S17).

These were whole runs of `test_v0_21_0_agent_commands.py` and `test_v0_25_0_agent_tools.py`. The
derivation is the domain's (`agent_commands`, `granted_tools` in `test_controls.py`) and what the
real profile and a `lictor.json` give it is `test_config.py`; here the graph, with fakes, wires
the context's controls into each implementer's prompt and tools, and into its refactor's. The
class keeps its end-to-end cell in repro (`agent/commands-from-controls`): the implementer hears
the real profile's commands, the acceptance included.
"""

import dataclasses
from pathlib import Path

from lictor.adapters.agents.fake import FakeExecutor
from lictor.domain.controls import CommandControl
from lictor.domain.model import AgentStatus, AgentTask
from tests.integration.test_graph import (
    GOOD_FILES,
    _run_to_the_end,
    _setup_test_environment,
    _with_refactor,
    _with_structure,
)

LINT = CommandControl(id="lint", level="L1", run="lint-runner src -q", report="exit-code")
FORMAT = CommandControl(
    id="format", level="L1", run="fmt-runner --check", report="exit-code", agent_fix="fmt-runner"
)
# A control that only measures: off, it would not be among the context's controls at all.
FORMAT_MEASURED = dataclasses.replace(FORMAT, mode="measure")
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


def test_f83_a_greens_refactor_hears_the_commands_its_implementer_heard(tmp_path: Path) -> None:
    """The refactor's half of F83, which a whole run of `test_v0_21_0_agent_commands.py` held:
    the 4a pass lost a refactor, too, to the profile's fixed list. While `format` doesn't block
    nothing asks either of them to format, which would carry the refactor out of its scope."""
    tasks: dict[str, AgentTask] = {}

    def keep(task: AgentTask, scenario_id: str | None, _calls: int) -> AgentStatus | None:
        if scenario_id == "IVA-002":
            tasks[task.role] = task
        return None

    dead = {"src/iva.py": "# IVA-001: OK\n# IVA-002: OK\n", "src/vacio.py": ""}
    executor = FakeExecutor(
        mode="good",
        files_to_write={**GOOD_FILES, "IVA-002": dead},
        files_to_delete={"refactor:IVA-002": ["src/vacio.py"]},
        effect=keep,
    )
    context = _with_refactor(_with_structure(tmp_path, {}, executor))
    context = dataclasses.replace(
        context, controls=[*context.controls, LINT, FORMAT_MEASURED, SECRETS], allowed_tools=TOOLS
    )

    assert _run_to_the_end(context, "run-refactor").get("exit_code") == 0

    assert set(tasks) == {"implement", "refactor"}
    for role, task in tasks.items():
        lines = task.prompt.splitlines()
        checks = [line for line in lines if line.startswith("  - `")]
        assert checks[:2] == ["  - `lint-runner src -q`", "  - `true --secretos`"], role
        assert not [line for line in lines if "fmt-runner --check" in line], role
        assert not [line for line in lines if line.startswith("- Tras tu último cambio")], role
        assert "Bash(true --secretos)" in task.allowed_tools, role
