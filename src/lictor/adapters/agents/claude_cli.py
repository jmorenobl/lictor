"""Claude CLI adapter executing claude -p non-interactively."""

import errno
import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal

from lictor.application.ports import InputCommandRunner
from lictor.domain.declared_conflict import declaration_in
from lictor.domain.declared_open import open_declaration_in
from lictor.domain.model import (
    AgentResult,
    AgentStatus,
    AgentTask,
    CommandOutput,
    CostKind,
    Health,
    PermissionDenial,
    Tokens,
)
from lictor.domain.person_tests import DUE_VARIABLE, due_value
from lictor.domain.removal import REMOVE_ROOT_VARIABLE
from lictor.domain.rules import SYNTHETIC_MODEL, model_responded
from lictor.domain.sources import SOURCES_VARIABLE

AuthKind = Literal["subscription", "api_key"]
_HTTP_UNAUTHORIZED = 401
_HTTP_TOO_MANY_REQUESTS = 429
_AUTH_CHECK_TIMEOUT_S = 10
_VERSION_TIMEOUT_S = 10
# Linux's cap on one argument (`MAX_ARG_STRLEN`, 32 pages): above it `execve` fails with E2BIG.
MAX_ARG_STRLEN = 131_072
_DEFAULT_BASE_TOOLS = ("Read", "Edit", "Write", "Glob", "Grep")
_DEFAULT_DISALLOWED_TOOLS = (
    "Bash(git:*)",
    "Read(.lictor/**)",
    "Edit(.lictor/**)",
    "Write(.lictor/**)",
)
# Automatic memory is on even with no setting sources: it would let one call configure the next.
_SETTINGS = json.dumps({"autoMemoryEnabled": False})
_NO_AUTO_MEMORY = "CLAUDE_CODE_DISABLE_AUTO_MEMORY"
# Where the CLI keeps its configuration and OAuth session: dropping it would log the agent out.
_KEPT_CLAUDE_VARIABLES = frozenset({"CLAUDE_CONFIG_DIR"})
# What the caller's virtual environment says, which is Lictor's and not the project's.
_CALLER_VENV_VARIABLES = ("VIRTUAL_ENV", "VIRTUAL_ENV_PROMPT")


def _bash_commands(events: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
    """The commands the agent gave Bash, in order, as its assistant messages asked for them.

    A refused one counts too: it was asked for, and cost its turn.
    """
    items = [item for event in events for item in _assistant_items(event)]
    return tuple(command for item in items if (command := _bash_command(item)) is not None)


def _model_calls(events: Sequence[Mapping[str, Any]]) -> int:
    """How many times the model was called, the unit `--max-turns` counts.

    The stream gives one `assistant` event per content block, all with their call's `message.id`:
    the distinct ids are the calls. A message the backend made up (`<synthetic>`) isn't one; an
    event with no id counts on its own. `result.num_turns` isn't this: it counts the calls plus
    one when a call is cut, and the tool results plus one when it ends well.
    """
    ids: set[str] = set()
    anonymous = 0
    for event in events:
        if event.get("type") != "assistant":
            continue
        message = event.get("message")
        if not isinstance(message, dict) or message.get("model") == SYNTHETIC_MODEL:
            continue
        message_id = message.get("id")
        if isinstance(message_id, str) and message_id:
            ids.add(message_id)
        else:
            anonymous += 1
    return len(ids) + anonymous


def _assistant_items(event: Mapping[str, Any]) -> list[Any]:
    if event.get("type") != "assistant":
        return []
    message = event.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    return content if isinstance(content, list) else []


def _bash_command(item: Any) -> str | None:
    if not (isinstance(item, dict) and item.get("type") == "tool_use"):
        return None
    if item.get("name") != "Bash":
        return None
    tool_input = item.get("input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    return command if isinstance(command, str) else None


@dataclass(frozen=True)
class _Stream:
    """What a call's stream of events says, read once."""

    events: tuple[dict[str, Any], ...]
    result: dict[str, Any] | None
    rate_limit_status: str | None
    cli_version: str
    skills: tuple[str, ...] = ()


def _project_skills(loaded: tuple[str, ...], cwd: Path) -> tuple[str, ...]:
    """The skills of the copy that the backend says it loaded, which `--setting-sources ""` stops.

    `system/init` lists every skill loaded, its own built-in ones included; only a name the copy
    holds under `.claude/skills/` can be the project's.
    """
    return tuple(name for name in loaded if (cwd / ".claude" / "skills" / name).is_dir())


# The context the CLI gives a model, in tokens: 200 000 unless its name asks for the million
# (`opus[1m]`). The models' own may be larger; this is what the CLI is known to grant by default.
DEFAULT_CONTEXT_TOKENS = 200_000
LONG_CONTEXT_TOKENS = 1_000_000
_LONG_CONTEXT_SUFFIX = "[1m]"


def context_tokens(model: str) -> int:
    """The context, in tokens, the CLI gives `model`: what bounds a prompt passed by stdin."""
    return LONG_CONTEXT_TOKENS if model.endswith(_LONG_CONTEXT_SUFFIX) else DEFAULT_CONTEXT_TOKENS


def not_started_text(binary: str, out: CommandOutput, command: Sequence[str], prompt: str) -> str:
    """Why the backend's process never started, with what the system said.

    With E2BIG, the sizes that decide it: the command line and its longest argument against the
    system's caps, and the prompt, which goes by stdin and counts for neither.
    """
    told = out.stderr.strip() or "sin detalle del sistema"
    text = f"No se pudo lanzar el proceso del agente ({binary}): {told}."
    if out.errno != errno.E2BIG:
        return text
    sizes = [len(os.fsencode(arg)) + 1 for arg in command]
    return (
        f"{text} La línea de órdenes ocupa {sum(sizes)} bytes y su argumento más largo "
        f"{max(sizes)}; el sistema admite {_arg_max()} en total, entorno incluido, y "
        f"{MAX_ARG_STRLEN} por argumento. El prompt ({len(prompt.encode('utf-8'))} bytes) va "
        "por la entrada estándar y no cuenta para ninguno."
    )


def _arg_max() -> int | str:
    try:
        return os.sysconf("SC_ARG_MAX")
    except (OSError, ValueError):
        return "lo que diga ARG_MAX"


class ClaudeCLI:
    """Executes Claude Code CLI commands non-interactively through a command runner."""

    def __init__(
        self,
        runner: InputCommandRunner,
        auth: AuthKind = "subscription",
        cli_binary: str = "claude",
        lictor_env: Mapping[str, str] | None = None,
    ) -> None:
        self.runner = runner
        self.auth: AuthKind = auth
        self.cli_binary: str = cli_binary
        # Lictor's own variables, the same for every call of a run: the code roots (ADR-0027).
        self.lictor_env: dict[str, str] = dict(lictor_env or {})

    def health(self) -> Health:
        """Verify CLI availability and authentication configuration."""
        res = self.runner.run(
            [self.cli_binary, "--version"], cwd=Path.cwd(), timeout_s=_VERSION_TIMEOUT_S
        )
        if not res.started:
            return Health(
                ok=False,
                cli_version="",
                auth_status="none",
                message=f"No se pudo ejecutar el CLI '{self.cli_binary}': {res.stderr.strip()}",
            )
        if res.timed_out or res.returncode != 0:
            return Health(
                ok=False,
                cli_version="",
                auth_status="error",
                message=f"El CLI devolvió el código {res.returncode}: {res.stderr.strip()}",
            )
        version_str = res.stdout.strip()

        if self.auth == "subscription":
            return self._subscription_health(version_str)

        return Health(ok=True, cli_version=version_str, auth_status="api_key")

    def _subscription_health(self, version: str) -> Health:
        if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
            return Health(
                ok=False,
                cli_version=version,
                auth_status="api_key_override",
                message=(
                    "ANTHROPIC_API_KEY or ANTHROPIC_AUTH_TOKEN present while auth is 'subscription'"
                ),
            )
        logged_in = self._logged_in()
        if logged_in is None:
            return Health(
                ok=False,
                cli_version=version,
                auth_status="error",
                message="No se pudo comprobar la sesión del CLI",
            )
        if not logged_in:
            return Health(
                ok=False,
                cli_version=version,
                auth_status="none",
                message="El CLI no tiene sesión iniciada",
            )
        return Health(ok=True, cli_version=version, auth_status="subscription")

    def _logged_in(self) -> bool | None:
        """Ask the CLI for its session, which costs no model call; None if it can't tell."""
        res = self.runner.run(
            [self.cli_binary, "auth", "status", "--json"],
            cwd=Path.cwd(),
            timeout_s=_AUTH_CHECK_TIMEOUT_S,
            env=self._prepare_env(),
        )
        try:
            data = json.loads(res.stdout)
        except json.JSONDecodeError:
            return None
        logged_in = data.get("loggedIn") if isinstance(data, dict) else None
        return logged_in if isinstance(logged_in, bool) else None

    def _build_command(self, task: AgentTask) -> list[str]:
        tools: list[str] = list(_DEFAULT_BASE_TOOLS)
        for tool in task.allowed_tools:
            if tool not in tools:
                tools.append(tool)
        # `--tools` takes names, not rules: `Bash(cmd:*)` makes Bash available, the rule limits it.
        available = list(dict.fromkeys(tool.split("(", 1)[0] for tool in tools))

        # The prompt goes by stdin (`run`): it holds every scenario of `features/` and grows with
        # the project, and Linux refuses any argument over 128 KiB with E2BIG.
        return [
            self.cli_binary,
            "-p",
            "--output-format",
            "stream-json",
            "--verbose",
            "--model",
            task.model,
            # The role's effort, by its flag: the caller's own (`CLAUDE_EFFORT`) never reaches the
            # agent, `_prepare_env` drops it. None asks nothing: the backend's own.
            *(("--effort", task.effort) if task.effort is not None else ()),
            "--max-turns",
            str(task.max_turns),
            # Only the listed tools exist for the agent: no web, subagents, schedules or messages.
            "--tools",
            ",".join(available),
            # `acceptEdits` also lets through shell commands it takes for edits, such as `touch`;
            # `dontAsk` refuses whatever no rule allows.
            "--permission-mode",
            "dontAsk",
            "--allowedTools",
            *tools,
            "--disallowedTools",
            *_DEFAULT_DISALLOWED_TOOLS,
            # No user, project or local settings: their hooks, permissions and CLAUDE.md would
            # make the run depend on the machine, and the agent can write the project's ones.
            "--setting-sources",
            "",
            "--settings",
            _SETTINGS,
            "--strict-mcp-config",
            "--no-session-persistence",
        ]

    def _prepare_env(
        self, due: Sequence[str] | None = None, copy: Path | None = None
    ) -> dict[str, str]:
        """The caller's environment, without what belongs to the caller's own session.

        Launched from a Claude Code session, the agent would inherit its variables
        (`CLAUDECODE`, the session id, the effort...), and from Lictor's own virtual environment
        the variables that name it. What is due is never the caller's: it is this call's, or
        none (ADR-0026).
        """
        env = {
            name: value
            for name, value in os.environ.items()
            if not (name.startswith("CLAUDE") and name not in _KEPT_CLAUDE_VARIABLES)
            and name not in _CALLER_VENV_VARIABLES
        }
        env[_NO_AUTO_MEMORY] = "1"
        if self.auth == "subscription":
            env.pop("ANTHROPIC_API_KEY", None)
            env.pop("ANTHROPIC_AUTH_TOKEN", None)
        env["DISABLE_AUTOUPDATER"] = "1"
        env.pop(DUE_VARIABLE, None)
        if due is not None:
            env[DUE_VARIABLE] = due_value(due)
        env.pop(SOURCES_VARIABLE, None)
        # Where Lictor's delete command may delete: the call's copy, never the caller's (0.36.0).
        env.pop(REMOVE_ROOT_VARIABLE, None)
        if copy is not None:
            env[REMOVE_ROOT_VARIABLE] = str(copy)
        env.update(self.lictor_env)
        return env

    def _is_auth_failure(self, data: dict[str, Any]) -> bool:
        if data.get("api_error_status") == _HTTP_UNAUTHORIZED:
            return True
        return data.get("terminal_reason") == "api_error" and self._logged_in() is False

    def _determine_status(
        self,
        data: dict[str, Any],
        rate_limit_status: str | None,
        exit_code: int,
    ) -> AgentStatus:
        subtype = str(data.get("subtype", ""))
        is_error = bool(data.get("is_error", False))
        failed = is_error or exit_code != 0 or subtype == "error_during_execution"

        if subtype == "error_max_turns":
            return "max_turns"
        if subtype == "rate_limited":
            return "rate_limited"
        if failed and data.get("api_error_status") == _HTTP_TOO_MANY_REQUESTS:
            return "rate_limited"
        if failed and rate_limit_status == "rejected":
            return "rate_limited"
        if is_error and self._is_auth_failure(data):
            return "auth"
        return "error" if failed else "ok"

    def _cost_kind(self) -> CostKind:
        return "notional_subscription" if self.auth == "subscription" else "estimated"

    def _read_stream(self, stdout: str) -> _Stream:
        """Read the events of the stream, skipping what isn't one."""
        events: list[dict[str, Any]] = []
        result: dict[str, Any] | None = None
        rate_limit_status: str | None = None
        cli_version = ""
        skills: tuple[str, ...] = ()
        for line in stdout.splitlines():
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(event, dict):
                continue
            events.append(event)
            kind = event.get("type")
            if kind == "result":
                result = event
            elif kind == "rate_limit_event":
                info = event.get("rate_limit_info")
                if isinstance(info, dict) and isinstance(info.get("status"), str):
                    rate_limit_status = info["status"]
            elif kind == "system" and event.get("subtype") == "init":
                cli_version = str(event.get("claude_code_version") or "")
                listed = event.get("skills")
                if isinstance(listed, list):
                    skills = tuple(str(name) for name in listed)
        return _Stream(tuple(events), result, rate_limit_status, cli_version, skills)

    def _read_denials(self, data: dict[str, Any]) -> tuple[PermissionDenial, ...]:
        denials = data.get("permission_denials")
        if not isinstance(denials, list):
            return ()
        parsed: list[PermissionDenial] = []
        for denial in denials:
            if not isinstance(denial, dict):
                parsed.append(PermissionDenial(tool="", target=str(denial)))
                continue
            tool_input = denial.get("tool_input")
            fields = tool_input if isinstance(tool_input, dict) else {}
            target = fields.get("command") or fields.get("file_path") or ""
            parsed.append(
                PermissionDenial(tool=str(denial.get("tool_name", "")), target=str(target))
            )
        return tuple(parsed)

    def _parse_agent_data(
        self,
        data: dict[str, Any],
        rate_limit_status: str | None,
        exit_code: int,
        duration_ms: int,
        raw_path: Path,
    ) -> AgentResult:
        # error_max_turns has no `result`, only an `errors` list.
        errors = data.get("errors")
        fallback = "; ".join(str(e) for e in errors) if isinstance(errors, list) else ""
        result_text = str(data.get("result") or fallback)

        status = self._determine_status(data, rate_limit_status, exit_code)
        conflict = declaration_in(result_text)
        declared_open = open_declaration_in(result_text)

        usage = data.get("usage") or {}
        tokens = Tokens(
            input=int(usage.get("input_tokens", 0)),
            output=int(usage.get("output_tokens", 0)),
            cache_read=int(usage.get("cache_read_input_tokens", 0)),
            cache_write=int(usage.get("cache_creation_input_tokens", 0)),
        )

        cost_usd = float(data["total_cost_usd"]) if data.get("total_cost_usd") is not None else None
        reported_duration = data.get("duration_ms")
        effective_duration = (
            int(reported_duration) if reported_duration is not None else duration_ms
        )

        session_id = data.get("session_id")
        return AgentResult(
            status=status,
            conflict=conflict,
            declared_open=declared_open,
            text=result_text,
            session_id=str(session_id) if session_id is not None else None,
            duration_ms=effective_duration,
            tokens=tokens,
            cost_usd=cost_usd,
            cost_kind=self._cost_kind(),
            raw_path=raw_path,
            permission_denials=self._read_denials(data),
            exit_code=exit_code,
        )

    def _save_stderr(self, raw_path: Path, stderr: str) -> Path | None:
        """Keep stderr beside the raw stdout, which each call already has for itself."""
        if not stderr:
            return None
        stderr_path = raw_path.with_suffix(".stderr.log")
        stderr_path.write_text(stderr, encoding="utf-8", errors="replace")
        return stderr_path

    def run(self, task: AgentTask) -> AgentResult:
        """Run claude -p for the given task and map the output to AgentResult."""
        command = self._build_command(task)
        out = self.runner.run(
            command,
            cwd=task.cwd,
            timeout_s=task.timeout_s,
            env=self._prepare_env(task.due, task.cwd),
            stdin=task.prompt,
        )

        task.raw_path.parent.mkdir(parents=True, exist_ok=True)
        # Whatever the call left, even cut short by the timeout, is the evidence of what it did.
        task.raw_path.write_text(out.stdout, encoding="utf-8")
        stderr_path = self._save_stderr(task.raw_path, out.stderr)
        stream = self._read_stream(out.stdout)
        common: dict[str, Any] = {
            "duration_ms": out.duration_ms,
            "cost_kind": self._cost_kind(),
            "raw_path": task.raw_path,
            "stderr_path": stderr_path,
            "cli_version": stream.cli_version,
            "project_skills": _project_skills(stream.skills, task.cwd),
            "turns": _model_calls(stream.events),
        }
        if not out.started:
            return AgentResult(
                status="not_started",
                text=not_started_text(self.cli_binary, out, command, task.prompt),
                exit_code=None,
                **common,
            )
        if out.timed_out:
            return self._timed_out(task, stream, common)

        exit_code = out.returncode
        if stream.result is None:
            return AgentResult(
                status="rate_limited" if stream.rate_limit_status == "rejected" else "error",
                text=(
                    f"El CLI no emitió el evento result (código de salida {exit_code}). "
                    f"Stderr: {out.stderr}\nStdout: {out.stdout}"
                ),
                exit_code=exit_code,
                **common,
            )

        return replace(
            self._parse_agent_data(
                data=stream.result,
                rate_limit_status=stream.rate_limit_status,
                exit_code=exit_code,
                duration_ms=out.duration_ms,
                raw_path=task.raw_path,
            ),
            stderr_path=stderr_path,
            cli_version=stream.cli_version,
            project_skills=common["project_skills"],
            turns=common["turns"],
            bash_commands=_bash_commands(stream.events),
        )

    @staticmethod
    def _timed_out(task: AgentTask, stream: _Stream, common: dict[str, Any]) -> AgentResult:
        """A model that wrote something ran out of time; one that never answered is the backend.

        A backend that rejected the call for its rate limit before answering is that limit.
        """
        if model_responded(stream.events):
            return AgentResult(
                status="timeout", text=f"Sin tiempo tras {task.timeout_s} s", **common
            )
        if stream.rate_limit_status == "rejected":
            return AgentResult(
                status="rate_limited",
                text=f"Límite de uso alcanzado; el modelo no respondió en {task.timeout_s} s",
                **common,
            )
        return AgentResult(
            status="error", text=f"El modelo no respondió en {task.timeout_s} s", **common
        )
