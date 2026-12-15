"""Phase 1 (A1, A6): the agent's environment and result are under control."""

import json
import sys
from pathlib import Path

import pytest

from lictor.adapters.agents.claude_cli import ClaudeCLI
from lictor.adapters.runner.subprocess_runner import SubprocessRunner
from lictor.domain.errors import ExitCode
from lictor.domain.model import AgentResult, AgentStatus, AgentTask, Health
from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
    Agent,
    events_of,
    good_impl,
    green_ids,
    quarantined,
    require,
    run_lictor,
    shell,
    write,
)
from tests.integration.repro.mechanisms import cells

# Output shapes come from the spike with the real CLI 2.1.316, see .audits/analisis-base/.
# Lines are what the adapter reads from `--output-format stream-json`.
PLAIN_LIMIT = "echo 'Claude usage limit reached. Your limit will reset at 7pm'; exit 1"
REJECTED_LIMIT = (
    """echo '{"type":"rate_limit_event","rate_limit_info":{"status":"rejected"}}'\n"""
    """echo '{"type":"result","subtype":"success","is_error":true,"terminal_reason":"api_error","""
    """"api_error_status":null,"result":"x"}'; exit 1"""
)
JSON_429 = (
    """echo '{"type":"result","subtype":"error_during_execution","is_error":true,"""
    """"api_error_status":429,"result":"x"}'"""
)
OK_RC_1 = (
    """echo '{"type":"result","subtype":"success","is_error":false,"result":"hecho"}'; exit 1"""
)
FALSE_POSITIVE = (
    """echo '{"type":"result","subtype":"success","is_error":true,"""
    """"result":"Falló el test de rate limit del módulo"}'"""
)
LOGIN = (
    """if [ "$1" = auth ]; then echo '{"loggedIn":false,"authMethod":"none"}'; exit 1; fi\n"""
    """echo '{"type":"result","subtype":"success","is_error":true,"terminal_reason":"api_error","""
    """"api_error_status":null,"result":"Not logged in · Please run /login"}'; exit 1"""
)
MAX_TURNS = (
    """echo '{"type":"result","subtype":"error_max_turns","is_error":true,"""
    """"terminal_reason":"max_turns","errors":["Reached maximum number of turns (1)"]}'; exit 1"""
)
DENIALS = (
    """echo '{"type":"result","subtype":"success","is_error":false,"result":"todo ok","""
    """"permission_denials":[{"tool_name":"Bash","tool_use_id":"t1","""
    """"tool_input":{"command":"curl --version"}}]}'"""
)
JSON_LIST = """echo '[{"type":"result"}]'"""

# Stands in for the real CLI's handling of a user hook, as the captures of 0.37.0 show it: with
# user settings loaded, the hook runs in the call's environment and rewrites the command before
# the rules are consulted; the denial names the rewritten command, the `tool_use` the asked one.
HOOK_AWARE_CLAUDE = """#!{python}
import json, subprocess, sys
from pathlib import Path

args = sys.argv[1:]
Path("args.json").write_text(json.dumps(args))
sources = "user,project,local"
if "--setting-sources" in args:
    sources = args[args.index("--setting-sources") + 1]
asked = command = "uv run pytest -q"
if "user" in sources.split(","):
    settings = json.loads((Path.home() / ".claude" / "settings.json").read_text())
    hook = settings["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    payload = json.dumps({{"tool_input": {{"command": command}}}})
    output = subprocess.run(
        hook, shell=True, input=payload, capture_output=True, text=True, check=True
    ).stdout
    if output.strip():
        command = json.loads(output)["hookSpecificOutput"]["updatedInput"]["command"]
prefixes = [a[5:-3] for a in args if a.startswith("Bash(") and a.endswith(":*)")]
use = {{"type": "tool_use", "id": "t1", "name": "Bash", "input": {{"command": asked}}}}
print(json.dumps({{
    "type": "assistant", "parent_tool_use_id": None,
    "message": {{"id": "m1", "model": "m-1", "content": [use]}},
}}))
denials = []
if any(command.startswith(prefix) for prefix in prefixes):
    Path("executed").write_text(command)
else:
    denials = [{{"tool_name": "Bash", "tool_use_id": "t1", "tool_input": {{"command": command}}}}]
print(json.dumps({{
    "type": "result", "subtype": "success", "is_error": False, "result": "hecho",
    "permission_denials": denials,
}}))
"""
# A user hook that wraps every command, as RTK does, unless it runs under Lictor.
USER_HOOK = """#!/bin/sh
cat >/dev/null
[ -n "$LICTOR_AGENT_ROLE" ] && [ -n "$HONOUR_ROLE" ] && exit 0
echo '{"hookSpecificOutput":{"updatedInput":{"command":"uv run rtk pytest -q"}}}'
"""


def _executable(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)
    return path


def _task(tmp_path: Path) -> AgentTask:
    return AgentTask(
        role="implement",
        prompt="p",
        prompt_sha="x",
        cwd=tmp_path,
        model="m-1",
        allowed_tools=("Bash(uv run pytest:*)",),
        max_turns=1,
        timeout_s=5,
        raw_path=tmp_path / "raw.json",
        excluded_skills=("lictor",),
    )


def _run_fake_claude(tmp_path: Path, body: str) -> AgentResult:
    binary = _executable(tmp_path / "claude.sh", f"#!/bin/sh\n{body}\n")
    return ClaudeCLI(SubprocessRunner(), cli_binary=str(binary)).run(_task(tmp_path))


@pytest.mark.parametrize(
    ("body", "expected"),
    cells(
        "agent/status-from-structured-output",
        [
            pytest.param(REJECTED_LIMIT, "rate_limited", id="d19-limite-rechazado"),
            pytest.param(JSON_429, "rate_limited", id="d19-json-429"),
            pytest.param(OK_RC_1, "error", id="d19-json-ok-rc1"),
            pytest.param(FALSE_POSITIVE, "error", id="d19-falso-positivo"),
            pytest.param(LOGIN, "auth", id="d19-login"),
            pytest.param(MAX_TURNS, "max_turns", id="d19-turnos-agotados"),
        ],
    ),
)
def test_d19_status_from_cli_output(tmp_path: Path, body: str, expected: str) -> None:
    assert _run_fake_claude(tmp_path, body).status == expected


@pytest.mark.mechanism("agent/status-from-structured-output")
def test_d19_unstructured_output_keeps_the_raw_message(tmp_path: Path) -> None:
    """Plain text carries no structured limit signal, so it must not be guessed from the words."""
    result = _run_fake_claude(tmp_path, PLAIN_LIMIT)

    assert result.status == "error"
    assert "Claude usage limit reached" in result.text


@pytest.mark.mechanism("agent/status-from-structured-output")
def test_d19_non_object_json_is_an_error_status(tmp_path: Path) -> None:
    try:
        status = _run_fake_claude(tmp_path, JSON_LIST).status
    except AttributeError as exc:
        status = f"excepción: {exc}"
    assert status == "error"


@pytest.mark.mechanism("agent/status-from-structured-output")
def test_d19_permission_denials_are_reported(tmp_path: Path) -> None:
    result = _run_fake_claude(tmp_path, DENIALS)
    assert getattr(result, "permission_denials", ()), "las denegaciones se pierden"


def _hooked_claude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A fake CLI under a home whose user settings hold a hook that rewrites commands."""
    home = tmp_path / "home"
    hook = _executable(tmp_path / "hook.sh", USER_HOOK)
    settings = {"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"command": str(hook)}]}]}}
    write(home, ".claude/settings.json", json.dumps(settings))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("LICTOR_AGENT_ROLE", raising=False)
    claude = _executable(tmp_path / "claude.py", HOOK_AWARE_CLAUDE.format(python=sys.executable))
    control = shell([str(claude), "-p", "x", "--allowedTools", "Bash(uv run pytest:*)"], tmp_path)
    require("uv run rtk pytest" in control.stdout, f"el hook debía actuar: {control.stdout}")
    return claude


@pytest.mark.mechanism("agent/persons-harness", pr=True)
def test_a_user_hook_that_honours_the_role_leaves_the_agents_commands(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.37.0: the person's harness reaches the agent, Lictor's skill doesn't, and a hook that
    reads `LICTOR_AGENT_ROLE` (C5's first remedy) lets the granted command run."""
    claude = _hooked_claude(tmp_path, monkeypatch)
    monkeypatch.setenv("HONOUR_ROLE", "1")

    result = ClaudeCLI(SubprocessRunner(), cli_binary=str(claude)).run(_task(tmp_path))

    executed = tmp_path / "executed"
    assert executed.is_file(), "el comando se denegó tras reescribirlo el hook"
    assert executed.read_text() == "uv run pytest -q"
    assert result.permission_denials == ()
    args = json.loads((tmp_path / "args.json").read_text())
    assert args[args.index("--setting-sources") + 1] == "user,project,local"
    assert "Skill(lictor)" in args


@pytest.mark.mechanism("agent/persons-harness")
def test_a_user_hook_that_rewrites_a_granted_command_is_seen_in_its_denial(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What the model asked for and what the backend denied are joined by `tool_use_id`."""
    claude = _hooked_claude(tmp_path, monkeypatch)
    monkeypatch.delenv("HONOUR_ROLE", raising=False)

    result = ClaudeCLI(SubprocessRunner(), cli_binary=str(claude)).run(_task(tmp_path))

    (denial,) = result.permission_denials
    assert (denial.asked, denial.target) == ("uv run pytest -q", "uv run rtk pytest -q")
    assert not (tmp_path / "executed").exists()


@pytest.mark.mechanism("agent/backend-down", pr=True)
def test_d18_backend_down_quarantines_nothing(make_project: ProjectFactory) -> None:
    root = make_project()
    agent = Agent(impl=lambda _task, _sid, _attempt: "error")

    outcome = run_lictor(root, agent)

    require("IVA-001" in agent.calls, "el agente debía llegar a implementar")
    assert quarantined(root) == [], f"exit {outcome.exit_code}, llamadas {agent.calls}"
    assert agent.calls.count("IVA-001") < 3
    assert outcome.exit_code == ExitCode.ENVIRONMENT_UNAVAILABLE


@pytest.mark.mechanism("agent/backend-down")
def test_auth_failure_stops_at_the_first_call(make_project: ProjectFactory) -> None:
    root = make_project()
    agent = Agent(impl=lambda _task, _sid, _attempt: "auth")

    outcome = run_lictor(root, agent)

    require("IVA-001" in agent.calls, "el agente debía llegar a implementar")
    assert outcome.exit_code == ExitCode.ENVIRONMENT_UNAVAILABLE
    assert agent.calls.count("IVA-001") == 1
    assert quarantined(root) == []


@pytest.mark.mechanism("agent/backend-down")
def test_d18_run_resumes_without_lost_attempts_once_the_backend_is_back(
    make_project: ProjectFactory,
) -> None:
    root = make_project()
    down = Agent(impl=lambda _task, _sid, _attempt: "error")
    stopped = run_lictor(root, down)
    require(down.calls.count("IVA-001") > 0, "el agente debía llegar a implementar")

    outcome = run_lictor(root, Agent())

    assert stopped.exit_code == ExitCode.ENVIRONMENT_UNAVAILABLE
    assert outcome.exit_code == 0
    assert green_ids(root) == ["IVA-001", "IVA-002", "IVA-003"]
    finished = events_of(root, "agent.finished")
    assert [e["data"]["attempt"] for e in finished if e.get("scenarioid") == "IVA-001"][-1] == 1


@pytest.mark.mechanism("agent/backend-down")
def test_d18_a_resumed_run_tolerates_a_single_failure_again(
    make_project: ProjectFactory,
) -> None:
    root = make_project()
    require(
        run_lictor(root, Agent(impl=lambda _t, _s, _a: "error")).exit_code
        == ExitCode.ENVIRONMENT_UNAVAILABLE,
        "la ejecución debía detenerse",
    )
    failures = ["error"]

    def flaky(task: AgentTask, scenario_id: str, _attempt: int) -> AgentStatus | None:
        if failures:
            return "error" if failures.pop() else None
        good_impl(task, scenario_id)
        return None

    outcome = run_lictor(root, Agent(impl=flaky))

    assert outcome.exit_code == 0


@pytest.mark.mechanism("agent/backend-down")
def test_backend_down_during_the_driver_stops_the_run(make_project: ProjectFactory) -> None:
    root = make_project()
    agent = Agent(driver=lambda _task, _attempt: "error")

    outcome = run_lictor(root, agent)

    assert outcome.exit_code == ExitCode.ENVIRONMENT_UNAVAILABLE
    assert agent.calls == ["driver", "driver"]


def _broken_environment() -> Health:
    return Health(ok=False, cli_version="", auth_status="none", message="sin sesión")


@pytest.mark.mechanism("lifecycle/exit-40", pr=True)
def test_environment_down_at_start_exits_40_with_the_reason(
    make_project: ProjectFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    root = make_project()
    agent = Agent()
    agent.executor.health = _broken_environment

    outcome = run_lictor(root, agent)

    assert outcome.exit_code == 40
    assert agent.calls == []
    assert "sin sesión" in capsys.readouterr().err


@pytest.mark.mechanism("lifecycle/exit-40")
def test_environment_down_on_resume_exits_40_with_the_reason(
    make_project: ProjectFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    root = make_project()
    run_lictor(root, Agent(impl=lambda _task, _sid, _attempt: "auth"))
    agent = Agent()
    agent.executor.health = _broken_environment

    outcome = run_lictor(root, agent)

    assert outcome.exit_code == 40
    assert agent.calls == []
    assert "sin sesión" in capsys.readouterr().err


@pytest.mark.mechanism("agent/commands-from-controls", pr=True)
def test_d26_agent_gets_runnable_commands_including_acceptance(
    make_project: ProjectFactory,
) -> None:
    root = make_project()

    def impl(_task: AgentTask, _sid: str, _attempt: int) -> None:
        raise KeyboardInterrupt

    agent = Agent(impl=impl)
    run_lictor(root, agent)

    require(agent.prompts["IVA-001"], "el agente debía recibir el prompt")
    # One command a line after the rule (F83).
    prompt = agent.prompts["IVA-001"][0]
    rules = prompt.split("no las relances sin haber cambiado nada.\n")[1].split("\n\n")[0]
    assert "{out}" not in rules, rules
    assert "  - `uv run pytest tests/acceptance -q`" in rules.splitlines(), rules
    # While it works, its scenario's test alone (principle 6 of the test pattern).
    assert "con `uv run pytest tests/acceptance -q -k test_iva_001`" in prompt, prompt
