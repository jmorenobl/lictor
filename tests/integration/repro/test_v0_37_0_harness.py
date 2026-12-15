"""0.37.0: the agent runs with the person's harness, and Lictor records what it can't fix."""

from dataclasses import replace

import pytest

from lictor.adapters.agents.fake import FakeExecutor
from lictor.domain.errors import ExitCode
from lictor.domain.model import AgentResult, AgentTask, PermissionDenial
from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
    Agent,
    events_of,
    false_greens,
    green_ids,
    quarantined,
    require,
    run_lictor,
)


class _RewritingHook(FakeExecutor):
    """The backend as it answers when a hook of the person's harness rewrites the implementer's
    first command that Lictor grants (`<cmd>` into `rtk <cmd>`) and denies the result (E5)."""

    rewrites = True

    def run(self, task: AgentTask) -> AgentResult:
        result = super().run(task)
        prefixes = [
            r[5:-3] for r in task.allowed_tools if r.startswith("Bash(") and r.endswith(":*)")
        ]
        if not (self.rewrites and task.role == "implement" and prefixes):
            return result
        asked = f"{prefixes[0]} -q"
        denial = PermissionDenial("Bash", f"rtk {asked}", "toolu_1", asked, cause="mode")
        return replace(result, permission_denials=(denial,))


@pytest.mark.mechanism("agent/harness-blocked", pr=True)
def test_a_rewritten_granted_command_pauses_the_run(make_project: ProjectFactory) -> None:
    """It pauses with 40 at the first call, spends no attempt, and the relaunch resumes."""
    root = make_project()
    agent = Agent()
    hooked = _RewritingHook(effect=agent._effect)
    agent.executor = hooked

    paused = run_lictor(root, agent)

    require("IVA-001" in agent.calls, "el agente debía llegar a implementar")
    assert paused.exit_code == ExitCode.ENVIRONMENT_UNAVAILABLE
    assert quarantined(root) == []
    [stopped] = events_of(root, "run.stopped")
    assert "LICTOR_AGENT_ROLE" in stopped["data"]["reason"]
    assert "rtk " in stopped["data"]["reason"]

    hooked.rewrites = False
    resumed = run_lictor(root, agent)

    assert resumed.exit_code == ExitCode.OK
    assert "IVA-001" in green_ids(root)
    implement = [e for e in events_of(root, "agent.finished") if e["data"]["role"] == "implement"]
    # The blocked call spent no attempt: it is recorded under the one before, and repeated.
    assert [e["data"]["attempt"] for e in implement[:2]] == [0, 1]
    assert implement[0]["data"]["harness_refusals"][0]["kind"] == "rewritten"
    assert false_greens(root) == []
