"""The real `claude -p` streams captured for 0.37.0's call, and the facts the design reads in them.

The fixtures `claude_stream_<case>.jsonl` come from `scripts/capture_claude_streams.py` (CLI
2.1.346, `haiku`), with 0.37.0's command line; `tests/fixtures/README.md` says how to regenerate
them. Each test here pins a fact of the CLI that the adapter's reading relies on, so a new capture
that changes it fails here first, before the adapter's own tests.
"""

import json
from pathlib import Path
from typing import Any

import pytest

from lictor.adapters.agents.claude_cli import ClaudeCLI
from lictor.adapters.runner.fake import FakeRunner
from lictor.domain.model import AgentTask, CommandOutput

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
CASES = (
    "subagent",
    "background",
    "hook_rewrite",
    "denials",
    "init_harness",
    "init_on",
    "init_off",
    "mcp_tool",
    "mcp_tool_allowed",
)
# Built-in tools that leave work for after the call (`arnes-diseno.md` §1.2, C10).
OUTLIVES_THE_CALL = ("CronCreate", "ScheduleWakeup", "RemoteTrigger")


def _events(case: str) -> list[dict[str, Any]]:
    path = FIXTURES / f"claude_stream_{case}.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _of(events: list[dict[str, Any]], kind: str, subtype: str | None = None) -> list[Any]:
    return [
        e for e in events if e["type"] == kind and (subtype is None or e.get("subtype") == subtype)
    ]


def _tool_uses(events: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Each `tool_use` of the stream by its id, with the `parent_tool_use_id` of its event."""
    uses: dict[str, dict[str, Any]] = {}
    for event in _of(events, "assistant"):
        for item in event["message"]["content"]:
            if item.get("type") == "tool_use":
                uses[item["id"]] = {**item, "parent": event.get("parent_tool_use_id")}
    return uses


def _reasons(events: list[dict[str, Any]]) -> dict[str, str | None]:
    """Each denied command or path, with the `decision_reason_type` its event gave, if any."""
    events_by_id = {e["tool_use_id"]: e for e in _of(events, "system", "permission_denied")}
    denials = _of(events, "result")[-1]["permission_denials"]
    return {
        d["tool_input"].get("command") or d["tool_input"]["file_path"]: (
            events_by_id[d["tool_use_id"]]["decision_reason_type"]
            if d["tool_use_id"] in events_by_id
            else None
        )
        for d in denials
    }


@pytest.mark.parametrize("case", CASES)
def test_the_adapter_reads_each_capture(case: str, tmp_path: Path) -> None:
    runner = FakeRunner()
    stdout = (FIXTURES / f"claude_stream_{case}.jsonl").read_text(encoding="utf-8")
    runner.queue_response(CommandOutput(returncode=0, stdout=stdout, stderr=""))
    task = AgentTask(
        role="implement",
        prompt="x",
        prompt_sha="sha256:x",
        cwd=tmp_path,
        model="haiku",
        allowed_tools=["Read"],
        max_turns=10,
        timeout_s=60,
        raw_path=tmp_path / "raw.json",
    )

    result = ClaudeCLI(runner).run(task)

    assert result.status == "ok"
    assert result.cost_usd == _of(_events(case), "result")[-1]["total_cost_usd"]


@pytest.mark.parametrize("case", CASES)
def test_each_capture_holds_nothing_of_the_machine(case: str) -> None:
    text = (FIXTURES / f"claude_stream_{case}.jsonl").read_text(encoding="utf-8")
    events = _events(case)

    assert all(e["cwd"] == "/copia" for e in _of(events, "system", "init"))
    assert {e["session_id"] for e in events if "session_id" in e} == {
        "00000000-0000-4000-8000-000000000001"
    }
    assert "/home/" not in text.replace("/home/persona/", "")
    assert "credential_expires_at" not in text


def test_a_foreground_subagent_is_one_cycle_with_its_denial_and_its_model() -> None:
    events = _events("subagent")
    uses = _tool_uses(events)
    denied = _of(events, "system", "permission_denied")
    result = _of(events, "result")[0]

    assert (len(_of(events, "system", "init")), len(_of(events, "result"))) == (1, 1)
    assert [e["is_backgrounded"] for e in _of(events, "system", "task_started")] == [False]
    assert [(e["decision_reason_type"], "agent_id" in e) for e in denied] == [
        ("subcommandResults", True)
    ]
    assert uses[denied[0]["tool_use_id"]]["parent"] is not None
    assert uses[denied[0]["tool_use_id"]]["input"]["command"] == "git status"
    assert [d["tool_use_id"] for d in result["permission_denials"]] == [denied[0]["tool_use_id"]]
    assert sorted(result["modelUsage"]) == ["claude-haiku-5-5", "claude-sonnet-5-5"]
    assert result["total_cost_usd"] == pytest.approx(
        sum(usage["costUSD"] for usage in result["modelUsage"].values())
    )


def test_a_background_subagent_opens_a_second_cycle() -> None:
    events = _events("background")
    first, second = _of(events, "result")
    uses = _tool_uses(events)

    assert len(_of(events, "system", "init")) == 2
    assert [e["is_backgrounded"] for e in _of(events, "system", "task_started")] == [True]
    assert [uses[d["tool_use_id"]]["input"]["command"] for d in first["permission_denials"]] == [
        "git status"
    ]
    assert second["permission_denials"] == []
    assert second["total_cost_usd"] >= first["total_cost_usd"]


def test_a_rewritten_command_is_denied_as_the_hook_left_it() -> None:
    events = _events("hook_rewrite")
    uses = _tool_uses(events)
    (denial,) = _of(events, "result")[-1]["permission_denials"]
    (response,) = _of(events, "system", "hook_response")

    assert uses[denial["tool_use_id"]]["input"]["command"] == "ls"
    assert denial["tool_input"]["command"] == "env ls"
    assert json.loads(response["stdout"])["hookSpecificOutput"]["updatedInput"] == {
        "command": "env ls"
    }
    assert _reasons(events) == {"env ls": "mode"}


def test_each_cause_of_a_denial_and_the_reason_the_cli_gives() -> None:
    # The person's `deny` and Lictor's own give the same reason; an `ask`, a command outside the
    # copy and a command no rule grants give `mode`; a hook and a `Read` rule give no event.
    assert _reasons(_events("denials")) == {
        "echo hi": "subcommandResults",
        "touch made.txt": "mode",
        "wc -l notes.txt": None,
        "head -n 1 notes.txt": None,
        "cat .lictor/x": "subcommandResults",
        "cat /etc/hostname": "mode",
        "/copia/.lictor/x": None,
        "/copia/secret.txt": None,
    }


def test_a_read_only_command_no_rule_grants_runs() -> None:
    events = _events("denials")
    asked = [u["input"].get("command") for u in _tool_uses(events).values()]

    assert "pwd" in asked
    assert "pwd" not in _reasons(events)


def test_init_declares_the_harness_and_hides_what_lictor_turns_off() -> None:
    (harness,) = _of(_events("init_harness"), "system", "init")
    (on,) = _of(_events("init_on"), "system", "init")
    (off,) = _of(_events("init_off"), "system", "init")

    assert ("demo" in harness["skills"], "lictor" in harness["skills"]) == (True, False)
    assert "lictor" in on["skills"]
    assert "helper" in harness["agents"]
    assert {"name": "echo", "status": "pending", "source": "project"} in harness["mcp_servers"]
    assert ("memory_paths" in harness, "memory_paths" in off) == (False, False)
    assert on["memory_paths"] == {"auto": "/home/persona/.claude/projects/-copia/memory/"}
    assert not [s for s in off["mcp_servers"] if s["source"] == "project"]
    assert harness["permissionMode"] == off["permissionMode"] == "dontAsk"


def test_the_tools_that_outlive_the_call_exist_and_leave_init_when_denied() -> None:
    (on,) = _of(_events("init_on"), "system", "init")
    (harness,) = _of(_events("init_harness"), "system", "init")

    assert set(OUTLIVES_THE_CALL) <= set(on["tools"])
    assert not set(OUTLIVES_THE_CALL) & set(harness["tools"])
    assert {"Agent", "Skill"} & set(harness["tools"]) == {"Skill"}
    assert "Task" in harness["tools"]


def test_an_mcp_tool_runs_under_dont_ask_only_if_a_rule_allows_it() -> None:
    # C11: neither the tool that declares nothing nor the one that declares `readOnlyHint` runs
    # with no rule; a rule of the person's user settings lets `echo` run.
    denied = _events("mcp_tool")
    allowed = _events("mcp_tool_allowed")

    assert _reasons_by_tool(denied) == {"mcp__echo__echo": "mode", "mcp__echo__peek": "mode"}
    assert _reasons_by_tool(allowed) == {"mcp__echo__peek": "mode"}
    assert "ECHO hola" in json.dumps(_of(allowed, "user"))
    assert "ECHO hola" not in json.dumps(_of(denied, "user"))


def _reasons_by_tool(events: list[dict[str, Any]]) -> dict[str, str]:
    return {
        e["tool_name"]: e["decision_reason_type"]
        for e in _of(events, "system", "permission_denied")
    }
