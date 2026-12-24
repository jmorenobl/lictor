"""Unit tests for ClaudeCLI agent adapter.

Result shapes come from the spike with the real CLI 2.1.316; `auth status` fields too.
`fixtures/claude_stream.jsonl` is a stream of that spike, cut down to a few events.
`fixtures/claude_stream_2_1_317.jsonl` is a call of the first real pass, with CLI 2.1.317, cut
down the same way: it adds `permission_denied`, `task_started` and `task_notification`.
`fixtures/claude_stream_max_turns.jsonl` is a driver call of a real project cut by
`--max-turns 40`, its events kept and their content emptied.
"""

import json
import os
import stat
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from lictor.adapters.agents.claude_cli import _OUTLIVES_THE_CALL, ClaudeCLI, context_tokens
from lictor.adapters.agents.claude_harness import context_window, split_init
from lictor.adapters.agents.claude_project import LOCAL_PATTERNS
from lictor.adapters.agents.claude_remedies import SKILLS, WHERE
from lictor.adapters.runner.fake import FakeRunner
from lictor.adapters.runner.subprocess_runner import SubprocessRunner
from lictor.application.ports import Executor
from lictor.application.skill import LICTOR_SKILLS
from lictor.domain.harness import (
    excluded_loaded,
    harness_blocks,
    harness_digest,
    harness_refusals,
)
from lictor.domain.model import (
    AgentResult,
    AgentRole,
    AgentTask,
    CommandOutput,
    ConflictDeclaration,
    DecidedDeclaration,
    Decision,
    HarnessDeclaration,
    HookRuns,
    McpServer,
    PermissionDenial,
    Tokens,
)
from tests.conftest import Detached

CAPTURE = Path(__file__).resolve().parents[1] / "fixtures" / "claude_stream.jsonl"
CAPTURE_2_1_317 = CAPTURE.with_name("claude_stream_2_1_317.jsonl")
CAPTURE_MAX_TURNS = CAPTURE.with_name("claude_stream_max_turns.jsonl")


def _sample_task(cwd: Path, raw_path: Path, prompt: str = "Responde OK") -> AgentTask:
    return AgentTask(
        role="implement",
        prompt=prompt,
        prompt_sha="sha256:abc",
        cwd=cwd,
        model="claude-opus-5-5",
        allowed_tools=["Read", "Edit", "Write", "Bash(uv run pytest:*)"],
        max_turns=30,
        timeout_s=1800,
        raw_path=raw_path,
        excluded_skills=("lictor",),
    )


def _stream(*events: dict[str, Any]) -> str:
    return "\n".join(json.dumps(event) for event in events)


def _result(**fields: Any) -> dict[str, Any]:
    return {"type": "result", "subtype": "success", "is_error": False, "result": "x", **fields}


def _output(
    stdout: str = "", returncode: int = 0, stderr: str = "", **fields: Any
) -> CommandOutput:
    return CommandOutput(returncode=returncode, stdout=stdout, stderr=stderr, **fields)


def _cli(*outputs: CommandOutput, **kwargs: Any) -> tuple[ClaudeCLI, FakeRunner]:
    runner = FakeRunner()
    for output in outputs:
        runner.queue_response(output)
    return ClaudeCLI(runner, **kwargs), runner


def _run(tmp_path: Path, stdout: str, returncode: int = 0, stderr: str = "") -> AgentResult:
    cli, _ = _cli(_output(stdout, returncode, stderr))
    return cli.run(_sample_task(tmp_path, tmp_path / "raw.json"))


def _health_with_session(stdout: str) -> tuple[CommandOutput, CommandOutput]:
    return _output("2.1.316 (Claude Code)\n"), _output(stdout)


class TestClaudeCLIHealth:
    def test_implements_executor_protocol(self) -> None:
        cli, _ = _cli()
        assert isinstance(cli, Executor)

    def test_declares_where_the_cli_loads_its_harness_from(self) -> None:
        """0.37.0, P3: what configures a call is the backend's to name, not a profile's."""
        cli, runner = _cli()

        assert cli.harness_roots() == (
            ".claude",
            "CLAUDE.md",
            "CLAUDE.local.md",
            "AGENTS.md",
            ".mcp.json",
        )
        assert runner.calls == []

    def test_declares_what_its_files_name_and_its_local_files(self) -> None:
        """0.37.0, P3: the closure and the local files are the backend's to read, by its files."""
        cli, runner = _cli()
        files = {"CLAUDE.md": "@docs/reglas.md"}

        assert cli.harness_named({"CLAUDE.md"}, files.get).imports == ("docs/reglas.md",)
        assert cli.harness_local() == LOCAL_PATTERNS
        assert ".claude/settings.local.json" in cli.harness_local()
        assert runner.calls == []

    def test_tells_how_the_person_leaves_out_what_a_call_declared(self) -> None:
        """0.39.0, D2: in the person's settings; the CLI isn't called."""
        cli, runner = _cli()

        assert cli.harness_remedies(HarnessDeclaration(skills=("demo",))) == (SKILLS, WHERE)
        assert cli.harness_remedies(HarnessDeclaration()) == ()
        assert runner.calls == []

    def test_health_success(self) -> None:
        cli, runner = _cli(*_health_with_session('{"loggedIn": true, "authMethod": "claude.ai"}'))
        with patch.dict(os.environ, {}, clear=True):
            health = cli.health()
        assert health.ok is True
        assert health.cli_version == "2.1.316 (Claude Code)"
        assert health.auth_status == "subscription"
        assert [call["cmd"] for call in runner.calls] == [
            ["claude", "--version"],
            ["claude", "auth", "status", "--json"],
        ]
        assert [call["timeout_s"] for call in runner.calls] == [10, 10]

    def test_health_without_session_is_not_ok(self) -> None:
        cli, _ = _cli(*_health_with_session('{"loggedIn": false, "authMethod": "none"}'))
        with patch.dict(os.environ, {}, clear=True):
            health = cli.health()
        assert health.ok is False
        assert health.auth_status == "none"

    @pytest.mark.parametrize("stdout", ["no es json", "[]", '{"loggedIn": "si"}', "{}"])
    def test_health_is_not_ok_when_the_session_is_unknown(self, stdout: str) -> None:
        cli, _ = _cli(*_health_with_session(stdout))
        with patch.dict(os.environ, {}, clear=True):
            health = cli.health()
        assert health.ok is False
        assert health.auth_status == "error"

    def test_health_api_key_auth_does_not_ask_for_a_session(self) -> None:
        cli, runner = _cli(_output("2.1.316\n"), auth="api_key")
        health = cli.health()
        assert health.ok is True
        assert len(runner.calls) == 1

    def test_health_api_key_override_when_subscription(self) -> None:
        cli, _ = _cli(_output("2.1.312\n"))
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-ant-test"}):
            health = cli.health()
        assert health.ok is False
        assert health.auth_status == "api_key_override"
        assert "ANTHROPIC_API_KEY" in (health.message or "")

    def test_health_cli_not_found(self) -> None:
        health = ClaudeCLI(SubprocessRunner(), cli_binary="nonexistent-claude-binary").health()
        assert health.ok is False
        assert health.auth_status == "none"
        assert "No se pudo ejecutar el CLI 'nonexistent-claude-binary'" in (health.message or "")

    def test_health_cli_that_fails_is_an_error_not_a_missing_cli(self) -> None:
        cli, _ = _cli(_output(returncode=1, stderr="exec error"))
        health = cli.health()
        assert health.ok is False
        assert health.auth_status == "error"
        assert "exec error" in (health.message or "")

    def test_health_cli_that_hangs_is_an_error(self) -> None:
        cli, _ = _cli(_output(returncode=-9, stderr="Sin tiempo tras 10 s", timed_out=True))
        health = cli.health()
        assert (health.ok, health.auth_status) == (False, "error")


class TestClaudeCLIRun:
    def test_command_line_and_env_construction(self, tmp_path: Path) -> None:
        task = _sample_task(tmp_path, tmp_path / "raw.json")

        sample_output = _result(
            session_id="sess-uuid",
            total_cost_usd=0.05,
            usage={
                "input_tokens": 100,
                "output_tokens": 50,
                "cache_read_input_tokens": 200,
                "cache_creation_input_tokens": 30,
            },
            duration_ms=1200,
            result="Task completed successfully",
        )

        cli, runner = _cli(_output(json.dumps(sample_output)), auth="subscription")
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "secret", "OTHER_VAR": "ok"}):
            res = cli.run(task)

        assert len(runner.calls) == 1
        call = runner.calls[0]
        cmd = call["cmd"]
        assert isinstance(cmd, list)
        assert cmd[0] == "claude"
        assert "-p" in cmd
        assert cmd[cmd.index("--output-format") + 1] == "stream-json"
        assert "--verbose" in cmd
        assert cmd[cmd.index("--permission-mode") + 1] == "dontAsk"
        assert "--allowedTools" in cmd
        assert "Bash(uv run pytest:*)" in cmd
        assert (call["cwd"], call["timeout_s"]) == (tmp_path, 1800)

        env = call["env"]
        assert isinstance(env, dict)
        assert "ANTHROPIC_API_KEY" not in env
        assert env["DISABLE_AUTOUPDATER"] == "1"
        assert env["OTHER_VAR"] == "ok"

        assert res.status == "ok"
        assert res.exit_code == 0
        assert res.session_id == "sess-uuid"
        assert res.cost_usd == 0.05
        assert res.cost_kind == "notional_subscription"
        assert res.tokens == Tokens(input=100, output=50, cache_read=200, cache_write=30)
        assert res.duration_ms == 1200
        assert res.text == "Task completed successfully"
        assert task.raw_path.read_text(encoding="utf-8") == json.dumps(sample_output)

    def test_command_denies_every_protected_tool(self, tmp_path: Path) -> None:
        cmd = _cli()[0]._build_command(_sample_task(tmp_path, tmp_path / "raw.json"))

        start = cmd.index("--disallowedTools") + 1
        denied = cmd[start : cmd.index("--setting-sources")]

        assert denied == [
            "Bash(git:*)",
            "Read(.lictor/**)",
            "Edit(.lictor/**)",
            "Write(.lictor/**)",
            "Skill(lictor)",
            "CronCreate",
            "ScheduleWakeup",
            "RemoteTrigger",
        ]

    def test_command_loads_the_persons_harness(self, tmp_path: Path) -> None:
        cmd = _cli()[0]._build_command(_sample_task(tmp_path, tmp_path / "raw.json"))

        assert cmd[cmd.index("--setting-sources") + 1] == "user,project,local"
        assert "--strict-mcp-config" not in cmd
        assert "--tools" not in cmd
        assert "--include-hook-events" in cmd
        assert "--no-session-persistence" in cmd
        assert not {"--bare", "--safe-mode", "--restricted"} & set(cmd)
        assert cmd[cmd.index("--permission-mode") + 1] == "dontAsk"

    def test_settings_turn_off_memory_and_each_excluded_skill(self, tmp_path: Path) -> None:
        task = replace(
            _sample_task(tmp_path, tmp_path / "raw.json"), excluded_skills=("lictor", "otra")
        )
        cmd = _cli()[0]._build_command(task)

        assert json.loads(cmd[cmd.index("--settings") + 1]) == {
            "autoMemoryEnabled": False,
            "skillOverrides": {"lictor": "off", "otra": "off"},
        }
        assert {"Skill(lictor)", "Skill(otra)"} <= set(cmd)

    def test_without_excluded_skills_settings_only_turn_off_memory(self, tmp_path: Path) -> None:
        task = replace(_sample_task(tmp_path, tmp_path / "raw.json"), excluded_skills=())
        cmd = _cli()[0]._build_command(task)

        assert json.loads(cmd[cmd.index("--settings") + 1]) == {"autoMemoryEnabled": False}
        assert not [arg for arg in cmd if arg.startswith("Skill(")]

    def test_no_rule_names_the_subagent_or_skill_tools(self, tmp_path: Path) -> None:
        """`Agent` and `Skill` ask no permission under `dontAsk` (E1): no rule allows them."""
        cmd = _cli()[0]._build_command(_sample_task(tmp_path, tmp_path / "raw.json"))
        allowed = cmd[cmd.index("--allowedTools") + 1 : cmd.index("--disallowedTools")]

        assert allowed == ["Read", "Edit", "Write", "Glob", "Grep", "Bash(uv run pytest:*)"]

    def test_agent_gets_no_variable_of_the_callers_session_or_virtualenv(
        self, tmp_path: Path
    ) -> None:
        """Launched from Claude Code or `uv run`, the caller's session and venv stay behind."""
        caller = {
            "CLAUDECODE": "1",
            "CLAUDE_CODE_SESSION_ID": "s",
            "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "0",
            "CLAUDE_EFFORT": "high",
            "CLAUDE_CONFIG_DIR": "/home/u/.claude-work",
            "VIRTUAL_ENV": "/lictor/.venv",
            "VIRTUAL_ENV_PROMPT": "lictor",
            "PATH": "/usr/bin",
        }
        cli, runner = _cli(_output(json.dumps(_result())))
        with patch.dict(os.environ, caller, clear=True):
            cli.run(_sample_task(tmp_path, tmp_path / "raw.json"))

        assert runner.calls[0]["env"] == {
            "CLAUDE_CONFIG_DIR": "/home/u/.claude-work",
            "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
            "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1",
            "DISABLE_AUTOUPDATER": "1",
            "LICTOR_AGENT_ROLE": "implement",
            "LICTOR_REMOVE_ROOT": str(tmp_path),
            "PATH": "/usr/bin",
        }

    @pytest.mark.parametrize(
        ("role", "phase", "told"),
        [
            ("driver", None, "driver"),
            ("implement", None, "implement"),
            ("refactor", None, "refactor"),
            ("refactor", "consolidation", "consolidate"),
        ],
    )
    def test_the_harness_is_told_the_calls_role_never_the_callers(
        self, tmp_path: Path, role: AgentRole, phase: str | None, told: str
    ) -> None:
        """C15: the person's hooks and the agent's commands see it; the caller's never passes."""
        cli, runner = _cli(_output(json.dumps(_result())))
        task = replace(_sample_task(tmp_path, tmp_path / "raw.json"), role=role, phase=phase)
        with patch.dict(os.environ, {"LICTOR_AGENT_ROLE": "otro", "PATH": "/b"}, clear=True):
            cli.run(task)
            health_env = cli._prepare_env()

        assert runner.calls[0]["env"]["LICTOR_AGENT_ROLE"] == told
        assert "LICTOR_AGENT_ROLE" not in health_env

    def test_each_call_gets_its_roles_model_and_effort_never_the_callers(
        self, tmp_path: Path
    ) -> None:
        """The effort goes by `--effort`, from the task; the caller's `CLAUDE_EFFORT` stays."""
        cli, runner = _cli(_output(json.dumps(_result())), _output(json.dumps(_result())))
        task = _sample_task(tmp_path, tmp_path / "raw.json")
        with patch.dict(os.environ, {"CLAUDE_EFFORT": "max", "PATH": "/usr/bin"}, clear=True):
            cli.run(replace(task, role="driver", model="claude-opus-5-5", effort="xhigh"))
            cli.run(replace(task, role="refactor", model="claude-haiku-4-5-20251001"))

        with_effort, without = (call["cmd"] for call in runner.calls)
        assert isinstance(with_effort, list)
        assert isinstance(without, list)
        assert with_effort[with_effort.index("--model") + 1] == "claude-opus-5-5"
        assert with_effort[with_effort.index("--effort") + 1] == "xhigh"
        assert without[without.index("--model") + 1] == "claude-haiku-4-5-20251001"
        assert "--effort" not in without
        envs = [call["env"] for call in runner.calls]
        assert all(isinstance(env, dict) and "CLAUDE_EFFORT" not in env for env in envs)

    def test_the_delete_command_is_confined_to_the_calls_copy_never_the_callers(
        self, tmp_path: Path
    ) -> None:
        """0.36.0: `LICTOR_REMOVE_ROOT` is the task's directory, whatever the caller had."""
        cli, runner = _cli(_output(json.dumps(_result())))
        caller = {"LICTOR_REMOVE_ROOT": "/", "PATH": "/usr/bin"}
        with patch.dict(os.environ, caller, clear=True):
            cli.run(_sample_task(tmp_path, tmp_path / "raw.json"))

        env = runner.calls[0]["env"]
        assert isinstance(env, dict)
        assert env["LICTOR_REMOVE_ROOT"] == str(tmp_path)

    def test_what_is_due_is_the_calls_never_the_callers(self, tmp_path: Path) -> None:
        """ADR-0026: `LICTOR_DUE` is set from the task, or removed; never inherited."""
        cli, runner = _cli(_output(json.dumps(_result())), _output(json.dumps(_result())))
        task = _sample_task(tmp_path, tmp_path / "raw.json")
        with patch.dict(os.environ, {"LICTOR_DUE": "X-9", "PATH": "/usr/bin"}, clear=True):
            cli.run(task)
            cli.run(replace(task, due=["B-2", "A-1"]))

        first, second = (call["env"] for call in runner.calls)
        assert isinstance(first, dict)
        assert isinstance(second, dict)
        assert "LICTOR_DUE" not in first
        assert second["LICTOR_DUE"] == "A-1 B-2"

    def test_spec_conflict_extraction(self, tmp_path: Path) -> None:
        conflict_msg = (
            "Analizando el problema...\n"
            'LICTOR: SPEC_CONFLICT {"scenarios": ["IVA-003"], "reason": "IVA al 50%"}'
        )

        res = _run(tmp_path, _stream(_result(result=conflict_msg)))

        assert res.status == "ok"
        assert res.conflict == ConflictDeclaration(
            '{"scenarios": ["IVA-003"], "reason": "IVA al 50%"}',
            readable=True,
            scenarios=("IVA-003",),
            reason="IVA al 50%",
        )

    def test_what_the_agent_decided_is_read_beside_a_conflict(self, tmp_path: Path) -> None:
        """0.39.0: each mark on its line, and neither changes the call's status."""
        answer = (
            'LICTOR: DECIDED {"decisions": [{"what": "redondeo", "where": "src/iva.py"}]}\n'
            'LICTOR: SPEC_CONFLICT {"rules": ["A", "B"]}'
        )

        both = _run(tmp_path, _stream(_result(result=answer)))
        none = _run(tmp_path, _stream(_result(result="Hecho.")))

        assert (both.status, none.status, none.decided) == ("ok", "ok", None)
        assert both.decided == DecidedDeclaration((Decision("redondeo", "src/iva.py"),))
        assert both.conflict is not None
        assert both.conflict.rules == ("A", "B")

    def test_a_declaration_in_backticks_is_read(self, tmp_path: Path) -> None:
        conflict_msg = 'Fin.\n`LICTOR: SPEC_CONFLICT {"rules": ["A", "B"]}`'

        res = _run(tmp_path, _stream(_result(result=conflict_msg)))

        assert res.conflict is not None
        assert res.conflict.rules == ("A", "B")

    def test_the_last_declaration_wins(self, tmp_path: Path) -> None:
        conflict_msg = (
            'LICTOR: SPEC_CONFLICT {"rules": ["A", "B"]}\n'
            'Lo pienso mejor.\nLICTOR: SPEC_CONFLICT {"scenarios": ["IVA-001"]}'
        )

        res = _run(tmp_path, _stream(_result(result=conflict_msg)))

        assert res.conflict is not None
        assert res.conflict.scenarios == ("IVA-001",)
        assert res.conflict.rules == ()

    def test_a_declaration_without_the_shape_keeps_its_text(self, tmp_path: Path) -> None:
        """N2: «ninguno que declarar» is read as a line without the shape, never as a conflict
        whose words Lictor would judge."""
        conflict_msg = "Hecho.\nLICTOR: SPEC_CONFLICT ninguno que declarar"

        res = _run(tmp_path, _stream(_result(result=conflict_msg)))

        assert res.conflict == ConflictDeclaration("ninguno que declarar", readable=False)

    def test_an_answer_without_the_mark_declares_nothing(self, tmp_path: Path) -> None:
        res = _run(tmp_path, _stream(_result(result="Hecho.")))

        assert res.conflict is None

    def test_max_turns_reports_the_cli_errors(self, tmp_path: Path) -> None:
        data = {
            "type": "result",
            "subtype": "error_max_turns",
            "is_error": True,
            "terminal_reason": "max_turns",
            "errors": ["Reached maximum number of turns (1)"],
        }

        res = _run(tmp_path, _stream(data), returncode=1)

        assert res.status == "max_turns"
        assert res.text == "Reached maximum number of turns (1)"

    def test_error_during_execution(self, tmp_path: Path) -> None:
        data = _result(subtype="error_during_execution", is_error=True)
        assert _run(tmp_path, _stream(data)).status == "error"

    def test_rate_limit_from_status_429(self, tmp_path: Path) -> None:
        data = _result(is_error=True, api_error_status=429)
        assert _run(tmp_path, _stream(data)).status == "rate_limited"

    def test_status_429_on_a_successful_call_keeps_the_work(self, tmp_path: Path) -> None:
        data = _result(api_error_status=429)
        assert _run(tmp_path, _stream(data)).status == "ok"

    def test_status_429_counts_when_only_the_exit_code_failed(self, tmp_path: Path) -> None:
        data = _result(api_error_status=429)
        assert _run(tmp_path, _stream(data), returncode=1).status == "rate_limited"

    def test_rejected_counts_when_only_the_exit_code_failed(self, tmp_path: Path) -> None:
        event = {"type": "rate_limit_event", "rate_limit_info": {"status": "rejected"}}
        stdout = _stream(event, _result())
        assert _run(tmp_path, stdout, returncode=1).status == "rate_limited"

    def test_rejected_without_a_result_event_is_a_rate_limit(self, tmp_path: Path) -> None:
        event = {"type": "rate_limit_event", "rate_limit_info": {"status": "rejected"}}

        res = _run(tmp_path, _stream(event), returncode=1, stderr="sin cuota")

        assert res.status == "rate_limited"
        assert res.exit_code == 1
        assert "rate_limit_event" in res.text
        assert "sin cuota" in res.text

    def test_allowed_without_a_result_event_stays_an_error(self, tmp_path: Path) -> None:
        event = {"type": "rate_limit_event", "rate_limit_info": {"status": "allowed_warning"}}
        assert _run(tmp_path, _stream(event), returncode=1).status == "error"

    def test_rate_limit_is_not_read_from_the_text(self, tmp_path: Path) -> None:
        data = _result(is_error=True, result="You have exceeded your usage limit")
        assert _run(tmp_path, _stream(data)).status == "error"

    @pytest.mark.parametrize(
        ("limit_status", "is_error", "expected"),
        [
            ("rejected", True, "rate_limited"),
            ("rejected", False, "ok"),
            ("allowed_warning", True, "error"),
            ("allowed", True, "error"),
        ],
    )
    def test_rate_limit_event_only_counts_on_a_failed_call(
        self, tmp_path: Path, limit_status: str, is_error: bool, expected: str
    ) -> None:
        event = {"type": "rate_limit_event", "rate_limit_info": {"status": limit_status}}
        stdout = _stream(event, _result(is_error=is_error))
        assert _run(tmp_path, stdout).status == expected

    def test_only_the_last_rate_limit_event_counts(self, tmp_path: Path) -> None:
        rejected = {"type": "rate_limit_event", "rate_limit_info": {"status": "rejected"}}
        allowed = {"type": "rate_limit_event", "rate_limit_info": {"status": "allowed"}}
        stdout = _stream(rejected, allowed, _result(is_error=True))
        assert _run(tmp_path, stdout).status == "error"

    @pytest.mark.parametrize("info", [None, {}, {"status": 1}])
    def test_malformed_rate_limit_event_is_ignored(self, tmp_path: Path, info: Any) -> None:
        stdout = _stream({"type": "rate_limit_event", "rate_limit_info": info}, _result())
        assert _run(tmp_path, stdout).status == "ok"

    def test_auth_from_status_401(self, tmp_path: Path) -> None:
        data = _result(is_error=True, api_error_status=401)
        assert _run(tmp_path, _stream(data), returncode=1).status == "auth"

    @pytest.mark.parametrize(
        ("session", "expected"),
        [('{"loggedIn": false}', "auth"), ('{"loggedIn": true}', "error"), ("roto", "error")],
    )
    def test_api_error_asks_the_cli_for_the_session(
        self, tmp_path: Path, session: str, expected: str
    ) -> None:
        data = _result(is_error=True, terminal_reason="api_error", api_error_status=404)
        cli, runner = _cli(_output(_stream(data), 1), _output(session, 1))

        assert cli.run(_sample_task(tmp_path, tmp_path / "raw.json")).status == expected
        assert runner.calls[1]["cmd"] == ["claude", "auth", "status", "--json"]

    def test_failure_other_than_api_error_does_not_ask_for_the_session(
        self, tmp_path: Path
    ) -> None:
        cli, runner = _cli(_output(_stream(_result(is_error=True))))

        assert cli.run(_sample_task(tmp_path, tmp_path / "raw.json")).status == "error"
        assert len(runner.calls) == 1

    def test_exit_code_overrides_a_successful_result(self, tmp_path: Path) -> None:
        res = _run(tmp_path, _stream(_result()), returncode=3)
        assert res.status == "error"
        assert res.exit_code == 3

    def test_noise_in_the_stream_is_skipped(self, tmp_path: Path) -> None:
        stdout = "ruido\n[1, 2]\n" + _stream({"type": "system", "subtype": "init"}, _result())
        assert _run(tmp_path, stdout).status == "ok"

    def test_permission_denials_keep_tool_and_target(self, tmp_path: Path) -> None:
        denials = [
            {"tool_name": "Bash", "tool_use_id": "1", "tool_input": {"command": "curl -V"}},
            {"tool_name": "Read", "tool_use_id": "2", "tool_input": {"file_path": "/a/b"}},
            {"tool_name": "Task"},
            "forma desconocida",
        ]

        res = _run(tmp_path, _stream(_result(permission_denials=denials)))

        assert res.status == "ok"
        assert res.permission_denials == (
            PermissionDenial(tool="Bash", target="curl -V", tool_use_id="1"),
            PermissionDenial(tool="Read", target="/a/b", tool_use_id="2"),
            PermissionDenial(tool="Task"),
            PermissionDenial(tool="", target="forma desconocida"),
        )

    @pytest.mark.parametrize("denials", [None, "x", {}])
    def test_malformed_denials_are_ignored(self, tmp_path: Path, denials: Any) -> None:
        res = _run(tmp_path, _stream(_result(permission_denials=denials)))
        assert res.permission_denials == ()

    def test_timeout_after_the_model_answered_keeps_the_partial_stream(
        self, tmp_path: Path
    ) -> None:
        partial = "\n".join(CAPTURE.read_text(encoding="utf-8").splitlines()[:5]) + "\n"
        cli, _ = _cli(_output(partial, -9, "Sin tiempo tras 1800 s", timed_out=True))
        task = _sample_task(tmp_path, tmp_path / "raw.json")

        res = cli.run(task)

        assert (res.status, res.text) == ("timeout", "Sin tiempo tras 1800 s")
        assert task.raw_path.read_text(encoding="utf-8") == partial
        assert res.stderr_path == tmp_path / "raw.stderr.log"
        assert res.cli_version == "2.1.316"
        assert res.exit_code is None

    @pytest.mark.parametrize(
        "events",
        [
            [],
            [{"type": "system", "subtype": "init", "claude_code_version": "2.1.316"}],
            [{"type": "rate_limit_event", "rate_limit_info": {"status": "allowed"}}],
            [{"type": "assistant", "message": {"model": "<synthetic>", "content": []}}],
        ],
    )
    def test_timeout_before_the_model_answered_is_an_error(
        self, tmp_path: Path, events: list[dict[str, Any]]
    ) -> None:
        cli, _ = _cli(_output(_stream(*events), -9, "", timed_out=True))

        res = cli.run(_sample_task(tmp_path, tmp_path / "raw.json"))

        assert (res.status, res.text) == ("error", "El modelo no respondió en 1800 s")

    def test_timeout_after_a_rejected_rate_limit_is_a_rate_limit(self, tmp_path: Path) -> None:
        events = [
            {"type": "system", "subtype": "init", "claude_code_version": "2.1.316"},
            {"type": "rate_limit_event", "rate_limit_info": {"status": "rejected"}},
        ]
        cli, _ = _cli(_output(_stream(*events), -9, "", timed_out=True))

        res = cli.run(_sample_task(tmp_path, tmp_path / "raw.json"))

        assert res.status == "rate_limited"
        assert res.text == "Límite de uso alcanzado; el modelo no respondió en 1800 s"

    def test_timeout_after_the_model_answered_is_a_timeout_even_if_rejected(
        self, tmp_path: Path
    ) -> None:
        events = [
            {"type": "rate_limit_event", "rate_limit_info": {"status": "rejected"}},
            {"type": "assistant", "message": {"model": "claude-opus-5-5", "content": []}},
        ]
        cli, _ = _cli(_output(_stream(*events), -9, "", timed_out=True))

        assert cli.run(_sample_task(tmp_path, tmp_path / "raw.json")).status == "timeout"

    def test_a_real_stream_is_read_whole(self, tmp_path: Path) -> None:
        res = _run(tmp_path, CAPTURE.read_text(encoding="utf-8"))

        assert res.status == "ok"
        assert res.cli_version == "2.1.316"
        assert res.turns > 0
        assert res.tokens.output > 0

    def test_a_stream_of_the_real_pass_is_read_whole(self, tmp_path: Path) -> None:
        """Events Lictor doesn't read, such as the denial the CLI announces, change nothing."""
        res = _run(tmp_path, CAPTURE_2_1_317.read_text(encoding="utf-8"))

        assert (res.status, res.cli_version, res.turns) == ("ok", "2.1.317", 2)
        assert [d.tool for d in res.permission_denials] == ["Bash"]
        assert res.permission_denials[0].target.startswith("sed -i ")
        assert res.tokens.output > 0

    def test_the_commands_the_agent_gave_bash_are_kept_in_order(self, tmp_path: Path) -> None:
        """What the report counts the agent's whole runs of the acceptance from."""

        def asked(*items: dict[str, Any]) -> dict[str, Any]:
            return {"type": "assistant", "message": {"content": list(items)}}

        def tool(name: str, **fields: Any) -> dict[str, Any]:
            return {"type": "tool_use", "name": name, "input": fields}

        stdout = _stream(
            asked({"type": "text", "text": "voy"}, tool("Bash", command="make test")),
            asked(tool("Read", file_path="/a"), tool("Bash", command="make lint")),
            asked(tool("Bash", description="sin orden")),
            {"type": "assistant", "message": "forma desconocida"},
            {"type": "user", "message": {"content": [tool("Bash", command="no es del agente")]}},
            _result(),
        )

        assert _run(tmp_path, stdout).bash_commands == ("make test", "make lint")

    def test_the_real_stream_gives_its_bash_command(self, tmp_path: Path) -> None:
        res = _run(tmp_path, CAPTURE_2_1_317.read_text(encoding="utf-8"))

        assert len(res.bash_commands) == 1
        assert res.bash_commands[0].startswith("find . -path ./.venv -prune")

    def test_stderr_is_kept_beside_the_raw_output_without_a_result_event(
        self, tmp_path: Path
    ) -> None:
        res = _run(tmp_path, "salida cruda", returncode=7, stderr="Fatal: se cayó")

        assert res.stderr_path == tmp_path / "raw.stderr.log"
        assert res.stderr_path.read_text(encoding="utf-8") == "Fatal: se cayó"
        assert (tmp_path / "raw.json").read_text(encoding="utf-8") == "salida cruda"

    def test_stderr_is_kept_with_a_result_event(self, tmp_path: Path) -> None:
        res = _run(tmp_path, _stream(_result()), stderr="aviso")

        assert res.stderr_path == tmp_path / "raw.stderr.log"

    def test_no_stderr_leaves_no_file(self, tmp_path: Path) -> None:
        res = _run(tmp_path, _stream(_result()))

        assert res.stderr_path is None
        assert not (tmp_path / "raw.stderr.log").exists()

    def test_each_call_keeps_its_own_stderr(self, tmp_path: Path) -> None:
        cli, _ = _cli(_output("", 1, "primero"), _output("", 1, "segundo"))
        first = cli.run(_sample_task(tmp_path, tmp_path / "001-implement.json"))
        second = cli.run(_sample_task(tmp_path, tmp_path / "001-implement-r1.json"))

        assert first.stderr_path is not None
        assert second.stderr_path is not None
        assert first.stderr_path.read_text(encoding="utf-8") == "primero"
        assert second.stderr_path.read_text(encoding="utf-8") == "segundo"

    def test_invalid_json_output(self, tmp_path: Path) -> None:
        task = _sample_task(tmp_path, tmp_path / "raw.json")
        cli, _ = _cli(_output("Not a JSON output", 7, "Fatal error occurred"))

        res = cli.run(task)

        assert res.status == "error"
        assert res.exit_code == 7
        assert "El CLI no emitió el evento result (código de salida 7)" in res.text
        assert "Not a JSON output" in res.text
        assert "Fatal error occurred" in res.text
        assert task.raw_path.exists()


ORPHAN_CLAUDE = """#!{python}
import os
{orphan}os.write(1, open({capture!r}, "rb").read().replace(b'"result":"', b'"result":"\\xff', 1))
"""


def test_a_real_process_with_bad_bytes_and_an_orphan_does_not_hang_the_call(
    tmp_path: Path, detached: Detached
) -> None:
    binary = tmp_path / "claude.py"
    script = ORPHAN_CLAUDE.format(
        python=sys.executable, orphan=detached.code("huérfano"), capture=str(CAPTURE)
    )
    binary.write_text(script)
    binary.chmod(binary.stat().st_mode | stat.S_IXUSR)
    task = _sample_task(tmp_path, tmp_path / "raw.json")

    res = ClaudeCLI(SubprocessRunner(), cli_binary=str(binary)).run(task)

    assert detached.alive("huérfano"), "la llamada esperó al huérfano que sujetaba stdout"
    assert res.status == "ok"
    assert res.text.startswith("\ufffd")
    assert res.cli_version == "2.1.316"


ECHO_PROMPT_CLAUDE = """#!{python}
import json, sys
prompt = sys.stdin.read()
print(json.dumps({{"type": "result", "subtype": "success", "is_error": False,
    "result": str(len(prompt.encode())), "argv": max(len(a) for a in sys.argv)}}))
"""


def test_a_prompt_bigger_than_any_argument_reaches_the_backend_by_stdin(tmp_path: Path) -> None:
    """A prompt of 143 KB failed with E2BIG as an argument of `-p` (0.25.0): every scenario of
    `features/` goes in it, and the project can't make it smaller."""
    binary = tmp_path / "claude.py"
    binary.write_text(ECHO_PROMPT_CLAUDE.format(python=sys.executable))
    binary.chmod(binary.stat().st_mode | stat.S_IXUSR)
    prompt = "Escenario: ñandú\n" * (300 << 10 >> 4)
    task = _sample_task(tmp_path, tmp_path / "raw.json", prompt=prompt)

    res = ClaudeCLI(SubprocessRunner(), cli_binary=str(binary)).run(task)

    assert len(prompt.encode()) > 256 << 10
    assert res.status == "ok", res.text
    assert res.text == str(len(prompt.encode()))


@pytest.mark.parametrize("size", [10, 200_000, 2_000_000])
def test_no_argument_of_the_command_depends_on_the_prompt(tmp_path: Path, size: int) -> None:
    cli, runner = _cli(_output(_stream(_result())))

    cli.run(_sample_task(tmp_path, tmp_path / "raw.json", prompt="x" * size))

    call = runner.calls[0]
    assert call["stdin"] == "x" * size
    assert call["cmd"] == cli._build_command(_sample_task(tmp_path, tmp_path / "r.json", "y"))


def test_a_backend_that_couldnt_start_is_not_started_with_the_systems_error(
    tmp_path: Path,
) -> None:
    cli, _ = _cli(
        _output(
            returncode=1,
            stderr="No se pudo iniciar el proceso: [Errno 2] No such file or directory: 'claude'",
            started=False,
            errno=2,
        )
    )

    res = cli.run(_sample_task(tmp_path, tmp_path / "raw.json"))

    assert res.status == "not_started"
    assert res.text == (
        "No se pudo lanzar el proceso del agente (claude): No se pudo iniciar el proceso: "
        "[Errno 2] No such file or directory: 'claude'."
    )


def test_e2big_tells_the_sizes_of_the_command_line_and_the_prompt(tmp_path: Path) -> None:
    cli, _ = _cli(
        _output(
            returncode=1,
            stderr="No se pudo iniciar el proceso: [Errno 7] Argument list too long: 'claude'",
            started=False,
            errno=7,
        )
    )

    res = cli.run(_sample_task(tmp_path, tmp_path / "raw.json", prompt="ñ" * 1000))

    assert res.status == "not_started"
    assert "[Errno 7] Argument list too long" in res.text
    assert "La línea de órdenes ocupa " in res.text
    assert "131072 por argumento" in res.text
    assert "El prompt (2000 bytes) va por la entrada estándar" in res.text


def _capture(case: str) -> str:
    return CAPTURE.with_name(f"claude_stream_{case}.jsonl").read_text(encoding="utf-8")


def _from_capture(tmp_path: Path, case: str) -> AgentResult:
    return _run(tmp_path, _capture(case))


def _by_target(result: AgentResult) -> dict[str, PermissionDenial]:
    return {denial.target: denial for denial in result.permission_denials}


class TestDenialsFromCaptures:
    """D1's causes, D3's join and E6's cycles, read from the real streams of package F."""

    def test_each_denial_gets_its_cause(self, tmp_path: Path) -> None:
        denials = _by_target(_from_capture(tmp_path, "denials"))

        assert {target: d.cause for target, d in denials.items()} == {
            "echo hi": "person_rule",
            "touch made.txt": "mode",
            "wc -l notes.txt": "hook",
            "head -n 1 notes.txt": "hook",
            "cat .lictor/x": "lictor",
            "cat /etc/hostname": "mode",
            "/copia/.lictor/x": "lictor",
            "/copia/secret.txt": "unknown",
        }

    def test_each_denial_keeps_what_the_model_asked_for_by_its_id(self, tmp_path: Path) -> None:
        result = _from_capture(tmp_path, "denials")

        assert all(d.asked == d.target and d.tool_use_id for d in result.permission_denials)
        assert not any(d.by_subagent for d in result.permission_denials)
        assert [d.tool for d in result.permission_denials] == ["Bash"] * 6 + ["Read"] * 2

    def test_a_subagents_denial_is_lictors_and_told_apart(self, tmp_path: Path) -> None:
        (denial,) = _from_capture(tmp_path, "subagent").permission_denials

        assert (denial.tool, denial.target, denial.asked) == ("Bash", "git status", "git status")
        assert (denial.cause, denial.by_subagent) == ("lictor", True)

    def test_a_rewritten_command_is_denied_as_the_hook_left_it(self, tmp_path: Path) -> None:
        (denial,) = _from_capture(tmp_path, "hook_rewrite").permission_denials

        assert (denial.asked, denial.target, denial.cause) == ("ls", "env ls", "mode")

    def test_a_second_cycle_keeps_the_first_ones_denials_and_turns(self, tmp_path: Path) -> None:
        result = _from_capture(tmp_path, "background")

        assert [(d.target, d.cause) for d in result.permission_denials] == [
            ("git status", "lictor")
        ]
        assert result.cost_usd == pytest.approx(0.02193273)
        # The main loop's calls of both cycles, never the subagent's.
        assert result.turns == 3
        assert result.subagent_turns == (("claude-sonnet-5-5", 2),)
        assert result.backgrounded is True
        assert result.tokens.output == 481 + 78

    def test_a_denial_only_an_event_holds_is_kept(self, tmp_path: Path) -> None:
        """A call cut before its `result` still says what was denied, from the event."""
        lines = [
            line
            for line in _capture("subagent").splitlines()
            if json.loads(line)["type"] != "result"
        ]
        cli, _ = _cli(_output("\n".join(lines), -9, timed_out=True))

        result = cli.run(_sample_task(tmp_path, tmp_path / "raw.json"))

        assert [(d.target, d.cause, d.by_subagent) for d in result.permission_denials] == [
            ("git status", "lictor", True)
        ]

    def test_mcp_tools_with_no_rule_are_denied_by_the_mode(self, tmp_path: Path) -> None:
        """C11: under `dontAsk` an MCP tool runs only if a rule of the person's allows it, even
        one that declares itself read-only (`peek`)."""
        denied = _from_capture(tmp_path, "mcp_tool").permission_denials
        allowed = _from_capture(tmp_path, "mcp_tool_allowed").permission_denials

        assert [(d.tool, d.cause) for d in denied] == [
            ("mcp__echo__echo", "mode"),
            ("mcp__echo__peek", "mode"),
        ]
        assert [(d.tool, d.cause) for d in allowed] == [("mcp__echo__peek", "mode")]


class TestTurnsFromCaptures:
    def test_turns_count_the_main_loop_and_subagents_go_apart_by_model(
        self, tmp_path: Path
    ) -> None:
        result = _from_capture(tmp_path, "subagent")

        assert result.turns == 2
        assert result.subagent_turns == (("claude-sonnet-5-5", 2),)
        assert [usage.model for usage in result.model_usage] == [
            "claude-haiku-5-5",
            "claude-sonnet-5-5",
        ]
        assert sum(usage.cost_usd for usage in result.model_usage) == pytest.approx(result.cost_usd)
        assert result.backgrounded is False

    def test_a_call_of_one_model_and_no_subagent_gives_no_usage_by_model(
        self, tmp_path: Path
    ) -> None:
        result = _from_capture(tmp_path, "denials")

        assert (result.model_usage, result.subagent_turns) == ((), ())

    def test_the_context_at_start_is_the_main_loops_first_call_input(self, tmp_path: Path) -> None:
        """What the prompt, the instructions and the harness weigh before any work (§2.5)."""
        assert _from_capture(tmp_path, "subagent").context_at_start == 2 + 4083 + 13025
        assert _run(tmp_path, "").context_at_start == 0

    def test_the_window_is_the_one_the_backend_declares_for_the_main_loops_model(
        self, tmp_path: Path
    ) -> None:
        """H4b of P7: the window comes from `result.modelUsage`, never from the model's name."""
        assert _from_capture(tmp_path, "subagent").context_window == 1_000_000
        assert _from_capture(tmp_path, "denials").context_window == 1_000_000
        assert _run(tmp_path, "").context_window == 0

    def test_a_call_cut_by_its_timeout_keeps_no_window(self, tmp_path: Path) -> None:
        """Without a `result` the backend declared nothing: no window is guessed."""
        lines = [
            line
            for line in _capture("subagent").splitlines()
            if json.loads(line)["type"] != "result"
        ]
        cli, _ = _cli(_output("\n".join(lines), -9, timed_out=True))

        result = cli.run(_sample_task(tmp_path, tmp_path / "raw.json"))

        assert result.context_window == 0
        assert result.context_at_start > 0

    def test_the_max_turns_capture_still_gives_its_forty(self, tmp_path: Path) -> None:
        assert _run(tmp_path, CAPTURE_MAX_TURNS.read_text(encoding="utf-8")).turns == 40


class TestHooksFromCaptures:
    def test_each_hook_counts_its_runs_and_its_rewrites(self, tmp_path: Path) -> None:
        assert _from_capture(tmp_path, "hook_rewrite").hooks == (
            HookRuns("PreToolUse:Bash", runs=1, rewrote=1),
        )
        assert _from_capture(tmp_path, "denials").hooks == (
            HookRuns("PreToolUse:Bash", runs=7, rewrote=0),
        )


class TestDeclarationFromCaptures:
    """D2: what a file configures is hashed; the account's part is recorded apart."""

    def test_the_projects_harness_is_hashed(self, tmp_path: Path) -> None:
        harness = _from_capture(tmp_path, "init_harness").harness

        assert harness is not None
        assert "demo" in harness.skills
        assert "helper" in harness.agents
        assert McpServer("echo", "project", "pending") in harness.mcp_servers
        assert (harness.cli_version, harness.model) == ("2.1.346", "claude-haiku-5-5")
        assert (harness.permission_mode, harness.api_key_source) == ("dontAsk", "none")
        assert (harness.memory, harness.sandbox, harness.output_style) == (False, "", "default")
        assert all(plugin.source.endswith("@builtin") for plugin in harness.plugins)

    def test_the_accounts_connectors_are_recorded_apart(self, tmp_path: Path) -> None:
        harness = _from_capture(tmp_path, "init_harness").harness

        assert harness is not None
        assert {s.source for s in harness.account_mcp_servers} == {"claudeai"}
        assert not [s for s in harness.mcp_servers if s.source == "claudeai"]

    def test_a_synced_plugin_with_its_server_and_skills_is_the_accounts(
        self, tmp_path: Path
    ) -> None:
        harness = _from_capture(tmp_path, "denials").harness

        assert harness is not None
        assert [p.source for p in harness.account_plugins] == ["cuenta1@synced"]
        assert [s.name for s in harness.account_mcp_servers if s.source == "plugin"] == [
            "plugin:cuenta1:cuenta1"
        ]
        assert {s for s in harness.account_skills if s.startswith("cuenta1:")} == {
            f"cuenta1:elemento{i}" for i in range(1, 5)
        }
        assert not [s for s in harness.skills if ":" in s]
        assert not [p for p in harness.plugins if p.source.endswith("@synced")]
        assert not [s for s in harness.mcp_servers if s.source == "plugin"]

    def test_the_accounts_skills_are_the_union_of_every_init(self, tmp_path: Path) -> None:
        events = [json.loads(line) for line in _capture("background").splitlines()]
        first, second = (e for e in events if e.get("subtype") == "init")
        harness = _from_capture(tmp_path, "background").harness

        assert harness is not None
        assert [s for s in second["skills"] if s.startswith("anthropic-skills:")]
        assert set(harness.account_skills) == {
            s for s in (*first["skills"], *second["skills"]) if s.startswith("anthropic-skills:")
        }
        assert {s.source for s in harness.account_mcp_servers} == {"claudeai"}

    def test_the_two_inits_of_one_call_hash_the_same(self) -> None:
        events = [json.loads(line) for line in _capture("background").splitlines()]
        first, second = (split_init(e).hashed for e in events if e.get("subtype") == "init")

        assert harness_digest(first) == harness_digest(second)
        assert first.skills == second.skills

    def test_lictors_skill_shows_only_when_left_on(self, tmp_path: Path) -> None:
        on = _from_capture(tmp_path, "init_on").harness
        off = _from_capture(tmp_path, "init_harness").harness

        assert on is not None
        assert off is not None
        assert excluded_loaded(on, LICTOR_SKILLS) == ("lictor",)
        assert excluded_loaded(off, LICTOR_SKILLS) == ()
        assert (on.memory, off.memory) == (True, False)

    def test_a_stream_with_no_init_declares_nothing(self, tmp_path: Path) -> None:
        assert _run(tmp_path, _stream(_result())).harness is None

    @pytest.mark.parametrize("case", ["init_on", "init_harness"])
    def test_the_tools_that_outlive_the_call_are_denied_by_name(self, case: str) -> None:
        """C10 and D3: each name exists where nothing denies it and leaves `init.tools` when
        `_OUTLIVES_THE_CALL` denies it."""
        (init,) = (
            e for e in map(json.loads, _capture(case).splitlines()) if e.get("subtype") == "init"
        )
        present = set(_OUTLIVES_THE_CALL) & set(init["tools"])

        assert present == (set(_OUTLIVES_THE_CALL) if case == "init_on" else set())


@pytest.mark.parametrize(
    "case",
    [
        path.stem.removeprefix("claude_stream_")
        for path in sorted(CAPTURE.parent.glob("claude_stream_*.jsonl"))
    ],
)
def test_every_capture_reads_without_losing_a_denial(case: str, tmp_path: Path) -> None:
    events = [json.loads(line) for line in _capture(case).splitlines() if line.strip()]
    listed = {
        d["tool_use_id"]
        for e in events
        if e.get("type") == "result"
        for d in e.get("permission_denials", [])
    }
    told = {e["tool_use_id"] for e in events if e.get("subtype") == "permission_denied"}

    result = _from_capture(tmp_path, case)

    assert {d.tool_use_id for d in result.permission_denials} == listed | told
    assert result.turns >= 0
    assert result.status in ("ok", "max_turns")


@pytest.mark.parametrize(
    ("model", "tokens"),
    [("opus", 200_000), ("claude-opus-5-5", 200_000), ("opus[1m]", 1_000_000), ("", 200_000)],
)
def test_the_context_is_the_clis_default_unless_the_model_asks_for_the_million(
    model: str, tokens: int
) -> None:
    assert context_tokens(model) == tokens


def _assistant(message_id: str | None, *items: dict[str, Any], model: str = "m") -> dict[str, Any]:
    message: dict[str, Any] = {"model": model, "content": list(items)}
    if message_id is not None:
        message["id"] = message_id
    return {"type": "assistant", "message": message}


_TOOL = {"type": "tool_use", "name": "Read", "input": {}}


class TestClaudeCLITurns:
    """Turns are model calls, the unit of `--max-turns`, counted in the stream."""

    def test_a_cut_call_of_a_real_project_made_as_many_calls_as_its_limit(
        self, tmp_path: Path
    ) -> None:
        """The fact the unit rests on: `num_turns` says 41, the backend cut it at 40 calls."""
        res = _run(tmp_path, CAPTURE_MAX_TURNS.read_text(encoding="utf-8"), returncode=1)

        assert (res.status, res.turns) == ("max_turns", 40)

    def test_distinct_messages_are_the_calls_not_num_turns(self, tmp_path: Path) -> None:
        events = [
            _assistant("msg_1", {"type": "text", "text": "a"}),
            _assistant("msg_2", _TOOL),
            _assistant("msg_2", _TOOL),  # two tools of one call come in two events
            _assistant("msg_s", model="<synthetic>"),
            {"type": "user", "message": {"content": []}},
            _assistant("msg_3", {"type": "text", "text": "fin"}),
            _result(num_turns=6),
        ]

        assert _run(tmp_path, _stream(*events)).turns == 3

    def test_an_event_without_an_id_counts_on_its_own(self, tmp_path: Path) -> None:
        events = [_assistant(None), _assistant(None), _assistant("msg_1"), _result()]

        assert _run(tmp_path, _stream(*events)).turns == 3

    def test_a_cut_call_counts_its_calls(self, tmp_path: Path) -> None:
        events = [
            *(_assistant(f"msg_{n}", _TOOL) for n in range(4)),
            _result(subtype="error_max_turns", is_error=True, num_turns=5),
        ]

        res = _run(tmp_path, _stream(*events), returncode=1)

        assert (res.status, res.turns) == ("max_turns", 4)

    def test_a_call_out_of_time_says_its_calls(self, tmp_path: Path) -> None:
        events = [_assistant("msg_1", _TOOL), _assistant("msg_2", _TOOL)]
        cli, _ = _cli(_output(_stream(*events), -9, "", timed_out=True))

        res = cli.run(_sample_task(tmp_path, tmp_path / "raw.json"))

        assert (res.status, res.turns) == ("timeout", 2)

    def test_a_stream_without_result_says_its_calls(self, tmp_path: Path) -> None:
        res = _run(tmp_path, _stream(_assistant("msg_1"), _assistant("msg_2")), returncode=1)

        assert (res.status, res.turns) == ("error", 2)


def _bash_use(tool_use_id: str, command: Any, parent: str | None = None) -> dict[str, Any]:
    """An `assistant` event asking Bash for `command`; a subagent's when `parent` is given."""
    use = {"type": "tool_use", "id": tool_use_id, "name": "Bash", "input": {"command": command}}
    return {
        "type": "assistant",
        "parent_tool_use_id": parent,
        "message": {"id": f"msg_{tool_use_id}", "model": "m", "content": [use]},
    }


def _bash_denial(tool_use_id: str, tool_input: Any) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_use_id": tool_use_id, "tool_input": tool_input}


def _denied_event(tool_use_id: str, **fields: Any) -> dict[str, Any]:
    return {
        "type": "system",
        "subtype": "permission_denied",
        "tool_name": "Bash",
        "tool_use_id": tool_use_id,
        **fields,
    }


class TestStreamOfSeveralCycles:
    """E6: a call whose stream holds more than one `result`, and what each part of it says."""

    def test_a_denial_only_the_first_cycles_result_holds_is_kept(self, tmp_path: Path) -> None:
        """No `permission_denied` tells it (a hook rewrote the target): only the first result."""
        events = [
            _bash_use("t1", "uv run pytest -q"),
            _result(permission_denials=[_bash_denial("t1", {"command": "rtk uv run pytest -q"})]),
            {"type": "system", "subtype": "init"},
            _result(),
        ]

        (denial,) = _run(tmp_path, _stream(*events)).permission_denials

        assert (denial.asked, denial.target, denial.tool_use_id) == (
            "uv run pytest -q",
            "rtk uv run pytest -q",
            "t1",
        )

    @pytest.mark.parametrize(
        ("first", "last", "status"),
        [
            (_result(subtype="error_during_execution", is_error=True), _result(), "ok"),
            (_result(), _result(subtype="error_during_execution", is_error=True), "error"),
        ],
    )
    def test_the_status_is_the_last_results(
        self, tmp_path: Path, first: dict[str, Any], last: dict[str, Any], status: str
    ) -> None:
        stdout = _stream(first, {"type": "system", "subtype": "init"}, last)

        assert _run(tmp_path, stdout).status == status

    def test_a_hooks_deny_decision_alone_makes_the_denial_the_hooks(self, tmp_path: Path) -> None:
        """A `PreToolUse` hook that answers `deny` with exit 0: no exit 2 anywhere in the call."""
        decision = {"hookSpecificOutput": {"permissionDecision": "deny"}}
        hook = {
            "type": "system",
            "subtype": "hook_response",
            "hook_name": "PreToolUse:Bash",
            "hook_event": "PreToolUse",
            "exit_code": 0,
            "stdout": json.dumps(decision),
        }
        events = [
            _bash_use("t1", "wc -l notes.txt"),
            hook,
            _result(permission_denials=[_bash_denial("t1", {"command": "wc -l notes.txt"})]),
        ]

        (denial,) = _run(tmp_path, _stream(*events)).permission_denials

        assert denial.cause == "hook"

    def test_a_subagent_is_told_by_its_tool_use_or_by_its_event(self, tmp_path: Path) -> None:
        """Either fact alone says it: the event's `agent_id`, or the `tool_use`'s parent."""
        events = [
            _bash_use("by_event", "ls"),  # the main loop's, as far as its `tool_use` says
            _denied_event("by_event", agent_id="a1", decision_reason_type="mode"),
            _bash_use("by_use", "pwd", parent="toolu_agent"),
            _denied_event("by_use", decision_reason_type="mode"),
            _bash_use("main", "date"),
            _denied_event("main", decision_reason_type="mode"),
            _result(),
        ]

        denials = _run(tmp_path, _stream(*events)).permission_denials

        assert {d.tool_use_id: d.by_subagent for d in denials} == {
            "by_event": True,
            "by_use": True,
            "main": False,
        }

    @pytest.mark.parametrize("tool_input", ["uv run pytest -q", None, ["uv"]])
    def test_a_denial_whose_input_isnt_an_object_is_denied_as_asked(
        self, tmp_path: Path, tool_input: Any
    ) -> None:
        """Nothing says what it ran: its target is what was asked, never an empty rewrite."""
        events = [
            _bash_use("t1", "uv run pytest -q"),
            _result(permission_denials=[_bash_denial("t1", tool_input)]),
        ]

        (denial,) = _run(tmp_path, _stream(*events)).permission_denials

        assert denial.target == denial.asked == "uv run pytest -q"
        refusals = harness_refusals([denial], ["Bash(uv run pytest:*)"])
        assert not harness_blocks(refusals)


def _usage_of(window: object, canonical: str | None = None) -> dict[str, object]:
    usage: dict[str, object] = {"inputTokens": 1, "contextWindow": window}
    if canonical is not None:
        usage["canonicalModel"] = canonical
    return usage


@pytest.mark.parametrize(
    ("listed", "model", "window"),
    [
        ({"opus": _usage_of(1_000_000), "haiku": _usage_of(200_000)}, "opus", 1_000_000),
        ({"opus": _usage_of(1_000_000), "haiku": _usage_of(200_000)}, "haiku", 200_000),
        ({"opus": _usage_of(1_000_000), "haiku": _usage_of(200_000)}, "opus[1m]", 1_000_000),
        ({"opus[1m]": _usage_of(1_000_000), "haiku": _usage_of(200_000)}, "opus", 1_000_000),
        ({"x-1": _usage_of(500_000, "opus"), "haiku": _usage_of(200_000)}, "opus", 500_000),
        ({"x-1": _usage_of(500_000, "opus[1m]"), "y": _usage_of(1)}, "opus", 500_000),
        ({"sonnet": _usage_of(300_000)}, "opus", 300_000),
        ({"sonnet": _usage_of(300_000)}, "", 300_000),
        ({"sonnet": _usage_of(300_000), "haiku": _usage_of(200_000)}, "opus", 0),
        ({"opus": _usage_of(None)}, "opus", 0),
        ({"opus": _usage_of("1000000")}, "opus", 0),
        ({"opus": _usage_of(0)}, "opus", 0),
        ({"opus": _usage_of(-1)}, "opus", 0),
        ({"opus": _usage_of(True)}, "opus", 0),
        # Without an `init`, two entries are ambiguous: neither is the main loop's.
        ({"opus": _usage_of(1_000_000), "haiku": _usage_of(200_000)}, "", 0),
        ({"opus": _usage_of(1_000_000), "haiku": _usage_of(1_000_000)}, "", 0),
        # The exact entry wins over one that matches without the suffix, in either order.
        ({"x": _usage_of(200_000), "x[1m]": _usage_of(1_000_000)}, "x[1m]", 1_000_000),
        ({"x[1m]": _usage_of(1_000_000), "x": _usage_of(200_000)}, "x[1m]", 1_000_000),
        ({"x[1m]": _usage_of(1_000_000), "x": _usage_of(200_000)}, "x", 200_000),
        # Entries that match alike and declare different windows give none.
        ({"x[1m]": _usage_of(1_000_000), "x[2m]": _usage_of(2_000_000)}, "x", 0),
        ({"a": _usage_of(1_000_000, "x"), "x": _usage_of(200_000)}, "x", 0),
        ({"a": _usage_of(1_000_000, "x"), "x": _usage_of(1_000_000)}, "x", 1_000_000),
        ({"opus": "no"}, "opus", 0),
        ({}, "opus", 0),
    ],
)
def test_the_window_is_the_main_loops_models_entry(
    listed: dict[str, object], model: str, window: int
) -> None:
    """By its name or its canonical one, a bracketed suffix aside; a single entry is the main
    loop's; with several and none of its model, a subagent's would be a guess."""
    assert context_window({"modelUsage": listed}, model) == window


@pytest.mark.parametrize("result", [None, {}, {"modelUsage": []}, {"modelUsage": None}])
def test_a_result_without_usage_by_model_declares_no_window(result: dict[str, Any] | None) -> None:
    assert context_window(result, "opus") == 0
