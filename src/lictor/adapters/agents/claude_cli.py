"""Claude CLI adapter executing claude -p non-interactively."""

import errno
import json
import os
from collections import Counter
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Final, Literal

from lictor.adapters.agents import claude_harness
from lictor.adapters.agents.claude_project import LOCAL_PATTERNS, harness_names
from lictor.adapters.agents.claude_remedies import remedies
from lictor.application.ports import InputCommandRunner
from lictor.domain.declared_conflict import declaration_in
from lictor.domain.declared_decisions import decisions_in
from lictor.domain.declared_open import open_declaration_in
from lictor.domain.harness import AGENT_ROLE_VARIABLE, agent_role_value
from lictor.domain.harness_paths import HarnessNames
from lictor.domain.model import (
    AgentResult,
    AgentStatus,
    AgentTask,
    CommandOutput,
    CostKind,
    HarnessDeclaration,
    Health,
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
# Built-in tools that leave work to run after the call's process has ended, which no gate would
# see and the copy, removed at the end, couldn't hold: the one criterion of this closed list
# (0.37.0, C10). They ask no permission under `dontAsk`, so they are denied by name. Every other
# tool is left to `dontAsk` and the person's rules; a name a version of the CLI lacks does nothing.
_OUTLIVES_THE_CALL: Final = ("CronCreate", "ScheduleWakeup", "RemoteTrigger")
# The person's harness comes in: their user settings, the project's (HEAD's, in the copy) and the
# local ones the run brings to the copy.
_SETTING_SOURCES = "user,project,local"
_NO_AUTO_MEMORY = "CLAUDE_CODE_DISABLE_AUTO_MEMORY"
# A call is a bounded process that ends when its work ends: a subagent runs in the foreground.
_NO_BACKGROUND_TASKS = "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS"
# Where the CLI keeps its configuration and OAuth session: dropping it would log the agent out.
_KEPT_CLAUDE_VARIABLES = frozenset({"CLAUDE_CONFIG_DIR"})
# What the caller's virtual environment says, which is Lictor's and not the project's.
_CALLER_VENV_VARIABLES = ("VIRTUAL_ENV", "VIRTUAL_ENV_PROMPT")
# Where the CLI loads the harness of a call from, in any folder of the copy (0.37.0, P3): the
# project's settings, hooks, subagents, skills and commands (`.claude`), its instructions
# (`CLAUDE.md`, `CLAUDE.local.md`, and `AGENTS.md` through the built-in `cc-plugin-agents-md`)
# and its MCP servers, which start under `-p` (`.mcp.json`).
HARNESS_ROOTS: Final = (".claude", "CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", ".mcp.json")


def _parsed_events(stdout: str) -> Iterator[dict[str, Any]]:
    """Each line of the stream that is a JSON object, in order."""
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict):
            yield event


def _reported_duration(results: Sequence[Mapping[str, Any]], measured: int) -> int:
    """The cycles' durations as the backend reported them, added up, or what was measured."""
    reported = [int(r["duration_ms"]) for r in results if r.get("duration_ms") is not None]
    return sum(reported) if reported else measured


def _tokens(result: Mapping[str, Any]) -> Tokens:
    """The tokens of one cycle's main loop, as its `result.usage` counts them."""
    usage = result.get("usage")
    fields = usage if isinstance(usage, dict) else {}
    return Tokens(
        input=int(fields.get("input_tokens", 0)),
        output=int(fields.get("output_tokens", 0)),
        cache_read=int(fields.get("cache_read_input_tokens", 0)),
        cache_write=int(fields.get("cache_creation_input_tokens", 0)),
    )


def _settings(excluded_skills: Sequence[str]) -> str:
    """What `--settings` fixes over every other source: no automatic memory, and Lictor's skills
    off (`skillOverrides`), which the person can't turn back on from their own settings.

    Automatic memory would let one call configure the next.
    """
    settings: dict[str, Any] = {"autoMemoryEnabled": False}
    if excluded_skills:
        settings["skillOverrides"] = dict.fromkeys(excluded_skills, "off")
    return json.dumps(settings)


def _bash_commands(events: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
    """The commands the agent gave Bash, in order, as its assistant messages asked for them.

    A refused one counts too: it was asked for, and cost its turn. A subagent's count as well:
    they are the agent's work.
    """
    items = [item for event in events for item in _assistant_items(event)]
    return tuple(command for item in items if (command := _bash_command(item)) is not None)


def _calls_by_model(events: Sequence[Mapping[str, Any]], *, main: bool) -> Counter[str]:
    """The model calls of the main loop (`main`) or of its subagents, by model.

    The stream gives one `assistant` event per content block, all with their call's `message.id`:
    the distinct ids are the calls. A message the backend made up (`<synthetic>`) isn't one; an
    event with no id counts on its own. A subagent's events carry the `tool_use` that launched it
    in `parent_tool_use_id`, never told by the tool's name (D3).
    """
    ids: dict[str, str] = {}
    anonymous: Counter[str] = Counter()
    for event in events:
        if event.get("type") != "assistant" or (event.get("parent_tool_use_id") is None) != main:
            continue
        message = event.get("message")
        if not isinstance(message, dict) or message.get("model") == SYNTHETIC_MODEL:
            continue
        model = str(message.get("model") or "")
        message_id = message.get("id")
        if isinstance(message_id, str) and message_id:
            ids[message_id] = model
        else:
            anonymous[model] += 1
    return Counter(ids.values()) + anonymous


def _model_calls(events: Sequence[Mapping[str, Any]]) -> int:
    """How many times the main loop called the model, the unit `--max-turns` counts (E3).

    `result.num_turns` isn't this: it counts the calls plus one when a call is cut, and the tool
    results plus one when it ends well.
    """
    return sum(_calls_by_model(events, main=True).values())


def _subagent_turns(events: Sequence[Mapping[str, Any]]) -> tuple[tuple[str, int], ...]:
    """The subagents' model calls, by model, sorted: no limit of Lictor's counts them."""
    return tuple(sorted(_calls_by_model(events, main=False).items()))


def _context_at_start(events: Sequence[Mapping[str, Any]]) -> int:
    """The context the main loop's first model call read: its input, cached or not.

    What the prompt, the instructions and the harness weigh together before the agent does
    anything, which `doctor` can only estimate.
    """
    for event in events:
        if event.get("type") != "assistant" or event.get("parent_tool_use_id") is not None:
            continue
        message = event.get("message")
        usage = message.get("usage") if isinstance(message, dict) else None
        if isinstance(usage, dict):
            keys = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
            return sum(int(usage.get(key) or 0) for key in keys)
    return 0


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
    """What a call's stream of events says, read once, over every cycle it holds.

    A subagent in the background (if the person's `env` turns them back on) closes a cycle with a
    `result` and opens another with its own `system/init` and `result` when it ends (E6): the
    status is the last `result`'s, and what each cycle says is joined.
    """

    events: tuple[dict[str, Any], ...]
    results: tuple[dict[str, Any], ...]
    inits: tuple[dict[str, Any], ...]
    rate_limit_status: str | None

    @property
    def result(self) -> dict[str, Any] | None:
        """The last `result`: its status is the call's, and its cost the call's total (E6)."""
        return self.results[-1] if self.results else None

    @property
    def cli_version(self) -> str:
        return str(self.inits[0].get("claude_code_version") or "") if self.inits else ""

    @property
    def model(self) -> str:
        """The main loop's model, as the first `init` names it; empty without one."""
        return str(self.inits[0].get("model") or "") if self.inits else ""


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
        # The person's harness keeps every tool it has, `Agent` and `Skill` included: they ask no
        # permission under `dontAsk` (E1), so no rule names them.
        excluded = tuple(task.excluded_skills)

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
            # `acceptEdits` also lets through shell commands it takes for edits, such as `touch`;
            # under `dontAsk` what Lictor grants runs, and the person's rules add their own. The
            # flag is over any `defaultMode` of a settings file.
            "--permission-mode",
            "dontAsk",
            "--allowedTools",
            *tools,
            # Lictor's denials win over any rule that allows, the person's or a hook's (E2, E10),
            # over the command as the hooks leave it (C5). `Skill(<name>)` keeps Lictor's skills
            # out even if `--settings` were ignored: in `-p` a setting that doesn't validate is.
            "--disallowedTools",
            *_DEFAULT_DISALLOWED_TOOLS,
            *(f"Skill({name})" for name in excluded),
            *_OUTLIVES_THE_CALL,
            "--setting-sources",
            _SETTING_SOURCES,
            "--settings",
            _settings(excluded),
            # The hooks' runs and what they printed, to record them and to tell a rewritten
            # command from the one the model asked for.
            "--include-hook-events",
            "--no-session-persistence",
        ]

    def _prepare_env(
        self,
        due: Sequence[str] | None = None,
        copy: Path | None = None,
        role: str | None = None,
    ) -> dict[str, str]:
        """The caller's environment, without what belongs to the caller's own session.

        Launched from a Claude Code session, the agent would inherit its variables
        (`CLAUDECODE`, the session id, the effort...), and from Lictor's own virtual environment
        the variables that name it. What is due is never the caller's: it is this call's, or
        none (ADR-0026). Nor is the role the harness is told (C15): the call's, or none.
        """
        env = {
            name: value
            for name, value in os.environ.items()
            if not (name.startswith("CLAUDE") and name not in _KEPT_CLAUDE_VARIABLES)
            and name not in _CALLER_VENV_VARIABLES
        }
        env[_NO_AUTO_MEMORY] = "1"
        env[_NO_BACKGROUND_TASKS] = "1"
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
        env.pop(AGENT_ROLE_VARIABLE, None)
        if role is not None:
            env[AGENT_ROLE_VARIABLE] = role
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

    @staticmethod
    def _read_stream(stdout: str) -> _Stream:
        """Read the events of the stream, skipping what isn't one."""
        events = tuple(_parsed_events(stdout))
        rate_limit_status: str | None = None
        for event in events:
            info = event.get("rate_limit_info") if event.get("type") == "rate_limit_event" else None
            if isinstance(info, dict) and isinstance(info.get("status"), str):
                rate_limit_status = info["status"]
        return _Stream(
            events,
            tuple(e for e in events if e.get("type") == "result"),
            tuple(e for e in events if e.get("type") == "system" and e.get("subtype") == "init"),
            rate_limit_status,
        )

    def _parse_agent_data(
        self,
        stream: _Stream,
        data: dict[str, Any],
        exit_code: int,
        duration_ms: int,
        raw_path: Path,
    ) -> AgentResult:
        """The call's result from its last `result`, `data`, with what every cycle adds up."""
        # error_max_turns has no `result`, only an `errors` list.
        errors = data.get("errors")
        fallback = "; ".join(str(e) for e in errors) if isinstance(errors, list) else ""
        result_text = str(data.get("result") or fallback)

        status = self._determine_status(data, stream.rate_limit_status, exit_code)
        conflict = declaration_in(result_text)
        declared_open = open_declaration_in(result_text)

        # Each cycle's `usage` is its own main loop's; `total_cost_usd` is already the total.
        tokens = sum((_tokens(result) for result in stream.results), Tokens())
        cost_usd = float(data["total_cost_usd"]) if data.get("total_cost_usd") is not None else None
        effective_duration = _reported_duration(stream.results, duration_ms)

        session_id = data.get("session_id")
        return AgentResult(
            status=status,
            conflict=conflict,
            declared_open=declared_open,
            decided=decisions_in(result_text),
            text=result_text,
            session_id=str(session_id) if session_id is not None else None,
            duration_ms=effective_duration,
            tokens=tokens,
            cost_usd=cost_usd,
            cost_kind=self._cost_kind(),
            raw_path=raw_path,
            exit_code=exit_code,
        )

    def _save_stderr(self, raw_path: Path, stderr: str) -> Path | None:
        """Keep stderr beside the raw stdout, which each call already has for itself."""
        if not stderr:
            return None
        stderr_path = raw_path.with_suffix(".stderr.log")
        stderr_path.write_text(stderr, encoding="utf-8", errors="replace")
        return stderr_path

    def harness_roots(self) -> tuple[str, ...]:
        """The paths the CLI loads the harness from: only a person changes them."""
        return HARNESS_ROOTS

    def harness_named(
        self, files: Collection[str], read: Callable[[str], str | None]
    ) -> HarnessNames:
        """What the CLI's files name in the project: only a person changes it either (P3)."""
        return harness_names(files, read)

    def harness_local(self) -> tuple[str, ...]:
        """What the CLI loads of the person's that git ignores (C1)."""
        return LOCAL_PATTERNS

    def harness_remedies(self, harness: HarnessDeclaration) -> tuple[str, ...]:
        """What the person can leave out in Claude Code's settings, of what a call declared."""
        return remedies(harness)

    def run(self, task: AgentTask) -> AgentResult:
        """Run claude -p for the given task and map the output to AgentResult."""
        command = self._build_command(task)
        out = self.runner.run(
            command,
            cwd=task.cwd,
            timeout_s=task.timeout_s,
            env=self._prepare_env(task.due, task.cwd, agent_role_value(task)),
            stdin=task.prompt,
        )

        task.raw_path.parent.mkdir(parents=True, exist_ok=True)
        # Whatever the call left, even cut short by the timeout, is the evidence of what it did.
        task.raw_path.write_text(out.stdout, encoding="utf-8")
        stderr_path = self._save_stderr(task.raw_path, out.stderr)
        stream = self._read_stream(out.stdout)
        subagent_turns = _subagent_turns(stream.events)
        # What the stream says of the call and its harness, whatever way it ended.
        common: dict[str, Any] = {
            "duration_ms": out.duration_ms,
            "cost_kind": self._cost_kind(),
            "raw_path": task.raw_path,
            "stderr_path": stderr_path,
            "cli_version": stream.cli_version,
            "turns": _model_calls(stream.events),
            "permission_denials": claude_harness.denials(stream.events, stream.results),
            "bash_commands": _bash_commands(stream.events),
            "harness": claude_harness.declaration(stream.inits),
            "subagent_turns": subagent_turns,
            "model_usage": claude_harness.model_usage(stream.result, subagent_turns),
            "hooks": claude_harness.hook_runs(stream.events),
            "backgrounded": claude_harness.backgrounded(stream.events),
            "context_at_start": _context_at_start(stream.events),
            "context_window": claude_harness.context_window(stream.result, stream.model),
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

        parsed = self._parse_agent_data(
            stream,
            data=stream.result,
            exit_code=exit_code,
            duration_ms=out.duration_ms,
            raw_path=task.raw_path,
        )
        kept = {"duration_ms", "cost_kind", "raw_path"}
        return replace(parsed, **{k: v for k, v in common.items() if k not in kept})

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
