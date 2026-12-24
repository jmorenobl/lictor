"""What a `claude -p` stream says of the person's harness: its declaration, its denials, its hooks.

The CLI's vocabulary stays here; the domain gets its facts (`HarnessDeclaration`,
`PermissionDenial` with its `cause`, `HookRuns`, `ModelUsage`). Every fact comes from the stream:
Lictor never reads the person's hooks or settings files.

- **The declaration** (D2): `system/init` lists the skills, subagents, plugins and MCP servers.
  What a file configures is hashed: plugins not synced with the account, MCP servers of a known
  file origin (`project`, `user`, `local`) and those of a hashed plugin, skills with no prefix or
  with a hashed plugin's. Everything else came with the account's session, or from an origin
  Lictor doesn't know, and goes to the `account_*` fields, joined over every `init` of the call.
- **The denials** (D1, D3): joined over every `result` and every `system/permission_denied`, one
  per `tool_use_id`, each with what the model asked for in that `tool_use`, whether a subagent
  asked it (`parent_tool_use_id`), and its cause, inferred only where it is certain.
"""

import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import PurePosixPath
from typing import Any, Final

from lictor.domain.model import (
    DenialCause,
    HarnessDeclaration,
    HarnessPlugin,
    HookRuns,
    McpServer,
    ModelUsage,
    PermissionDenial,
    Tokens,
)

BASH: Final = "Bash"
# The tools whose denial names a path, which `.lictor/**` may deny.
_PATH_TOOLS: Final = frozenset({"Read", "Edit", "Write"})
_LICTOR_DIR: Final = ".lictor"
_GIT: Final = "git"
# `decision_reason_type`: a deny rule matched (Lictor's or the person's), or no rule allowed it.
_RULE_REASON: Final = "subcommandResults"
_MODE_REASON: Final = "mode"
_HOOK_BLOCKS_EXIT: Final = 2
_PRE_TOOL_USE: Final = "PreToolUse"
# Where a server or a plugin comes from when a file configures it (D2); any other is the account's.
_FILE_SERVER_SOURCES: Final = frozenset({"project", "user", "local"})
_PLUGIN_SERVER_SOURCE: Final = "plugin"
_PLUGIN_SERVER_PREFIX: Final = "plugin:"
_SYNCED_SUFFIX: Final = "@synced"


def _events_of(
    events: Iterable[Mapping[str, Any]], kind: str, subtype: str | None = None
) -> list[Mapping[str, Any]]:
    return [
        event
        for event in events
        if event.get("type") == kind and (subtype is None or event.get("subtype") == subtype)
    ]


@dataclass(frozen=True)
class _ToolUse:
    """A `tool_use` of the stream: what the model asked for, and whether a subagent did."""

    name: str
    input: Mapping[str, Any]
    by_subagent: bool


def tool_uses(events: Iterable[Mapping[str, Any]]) -> dict[str, _ToolUse]:
    """Each `tool_use` of the stream by its id, the main loop's and the subagents'."""
    uses: dict[str, _ToolUse] = {}
    for event in _events_of(events, "assistant"):
        message = event.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        for item in content if isinstance(content, list) else []:
            if not (isinstance(item, dict) and item.get("type") == "tool_use"):
                continue
            tool_input = item.get("input")
            uses[str(item.get("id", ""))] = _ToolUse(
                name=str(item.get("name", "")),
                input=tool_input if isinstance(tool_input, dict) else {},
                by_subagent=event.get("parent_tool_use_id") is not None,
            )
    return uses


def _target(tool_input: Mapping[str, Any]) -> str:
    """What a tool call names: a Bash command or a file's path."""
    return str(tool_input.get("command") or tool_input.get("file_path") or "")


def _lictor_command(command: str) -> bool:
    """A command one of Lictor's own denials reaches: git, or anything naming `.lictor`.

    Decided broadly (D1): a command that merely names `.lictor` is Lictor's even if a rule of the
    person's denied it, because a missed warning costs less than one blaming the person for
    Lictor's rule.
    """
    words = command.split()
    return (bool(words) and words[0] == _GIT) or _LICTOR_DIR in command


def _under_lictor(path: str) -> bool:
    return _LICTOR_DIR in PurePosixPath(path).parts


def hook_blocked(events: Iterable[Mapping[str, Any]]) -> bool:
    """Whether a `PreToolUse` hook blocked a tool call: exit code 2, or a `deny` decision.

    Its response has no `tool_use_id`, so this is a fact of the stream, not of one denial (F2).
    """
    for event in _events_of(events, "system", "hook_response"):
        if event.get("hook_event") != _PRE_TOOL_USE:
            continue
        if str(event.get("exit_code")) == str(_HOOK_BLOCKS_EXIT):
            return True
        output = _hook_output(event)
        if output.get("permissionDecision") == "deny":
            return True
    return False


def _hook_output(event: Mapping[str, Any]) -> Mapping[str, Any]:
    """The `hookSpecificOutput` a hook printed as JSON, or nothing."""
    try:
        printed = json.loads(str(event.get("stdout") or ""))
    except json.JSONDecodeError:
        return {}
    output = printed.get("hookSpecificOutput") if isinstance(printed, dict) else None
    return output if isinstance(output, dict) else {}


def denial_cause(tool: str, target: str, reason: str | None, blocked: bool) -> DenialCause:
    """Why the backend refused a call, inferred only where it is certain (D1).

    The CLI doesn't say whose rule denied (F1): `subcommandResults` is any deny rule, `mode` is
    «no rule allowed it», and a blocking hook gives no event (F2). For Bash, in this order: a rule
    over a command of Lictor's is Lictor's and any other rule is the person's; `mode` is the
    mode; no event with a hook that blocked in the stream is the hook. `Read`, `Edit` and `Write`
    give no event: a path under `.lictor` is Lictor's. Anything else is unknown.
    """
    if tool == BASH:
        return _bash_cause(target, reason, blocked)
    if tool in _PATH_TOOLS and _under_lictor(target):
        return "lictor"
    return "mode" if reason == _MODE_REASON else "unknown"


def _bash_cause(command: str, reason: str | None, blocked: bool) -> DenialCause:
    if reason == _RULE_REASON:
        return "lictor" if _lictor_command(command) else "person_rule"
    if reason == _MODE_REASON:
        return "mode"
    return "hook" if reason is None and blocked else "unknown"


def denials(
    events: Sequence[Mapping[str, Any]], results: Sequence[Mapping[str, Any]]
) -> tuple[PermissionDenial, ...]:
    """The call's denials, joined over every `result` and `permission_denied` event (E6).

    One per `tool_use_id`, in the order the stream gives them; a denial without one is kept as
    it comes. What the model asked for, and whether a subagent did, come from the `tool_use` the
    id joins, since a denial with no event has no `agent_id` (D3).
    """
    uses = tool_uses(events)
    reasons: dict[str, str] = {}
    by_agent: set[str] = set()
    for event in _events_of(events, "system", "permission_denied"):
        tool_use_id = str(event.get("tool_use_id", ""))
        reasons[tool_use_id] = str(event.get("decision_reason_type", ""))
        if event.get("agent_id"):
            by_agent.add(tool_use_id)
    blocked = hook_blocked(events)
    found: list[PermissionDenial] = []
    seen: set[str] = set()

    def add(tool: str, tool_use_id: str, denied: Mapping[str, Any] | None) -> None:
        if tool_use_id and tool_use_id in seen:
            return
        seen.add(tool_use_id)
        use = uses.get(tool_use_id)
        asked = _target(use.input) if use is not None else ""
        target = _target(denied) if denied is not None else asked
        found.append(
            PermissionDenial(
                tool=tool,
                target=target,
                tool_use_id=tool_use_id,
                asked=asked,
                by_subagent=(use is not None and use.by_subagent) or tool_use_id in by_agent,
                cause=denial_cause(tool, target, reasons.get(tool_use_id), blocked),
            )
        )

    for result in results:
        listed = result.get("permission_denials")
        for denial in listed if isinstance(listed, list) else []:
            if not isinstance(denial, dict):
                found.append(PermissionDenial(tool="", target=str(denial)))
                continue
            # An input that isn't an object says nothing of what ran: the target is what was asked.
            tool_input = denial.get("tool_input")
            add(
                str(denial.get("tool_name", "")),
                str(denial.get("tool_use_id", "")),
                tool_input if isinstance(tool_input, dict) else None,
            )
    for event in _events_of(events, "system", "permission_denied"):
        add(str(event.get("tool_name", "")), str(event.get("tool_use_id", "")), None)
    return tuple(found)


def _strings(value: Any) -> tuple[str, ...]:
    return tuple(str(item) for item in value) if isinstance(value, list) else ()


def _dicts(value: Any) -> list[Mapping[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _fields(item: Mapping[str, Any], *keys: str) -> tuple[str, ...]:
    return tuple(str(item.get(key, "")) for key in keys)


def _plugins(init: Mapping[str, Any]) -> list[HarnessPlugin]:
    """The plugins `init` declares, without their path: it holds the person's home."""
    listed = _dicts(init.get("plugins"))
    return [HarnessPlugin(*_fields(p, "name", "source", "version")) for p in listed]


def _servers(init: Mapping[str, Any]) -> list[McpServer]:
    listed = _dicts(init.get("mcp_servers"))
    return [McpServer(*_fields(s, "name", "source", "status")) for s in listed]


def _text(init: Mapping[str, Any], key: str) -> str:
    return str(init.get(key) or "")


def _server_plugin(server: McpServer) -> str:
    """The plugin a `plugin:<plugin>:<server>` server belongs to."""
    return server.name.removeprefix(_PLUGIN_SERVER_PREFIX).partition(":")[0]


def _hashed_server(server: McpServer, hashed_plugins: set[str]) -> bool:
    if server.source in _FILE_SERVER_SOURCES:
        return True
    return server.source == _PLUGIN_SERVER_SOURCE and _server_plugin(server) in hashed_plugins


def _hashed_skill(skill: str, hashed_plugins: set[str]) -> bool:
    prefix, colon, _ = skill.partition(":")
    return not colon or prefix in hashed_plugins


@dataclass(frozen=True)
class _Split:
    """One `init`'s declaration, split into what a file configures and the account's part."""

    hashed: HarnessDeclaration
    account_plugins: tuple[HarnessPlugin, ...]
    account_mcp_servers: tuple[McpServer, ...]
    account_skills: tuple[str, ...]


def _partition[T](items: Iterable[T], hashed: Callable[[T], bool]) -> tuple[list[T], list[T]]:
    """`items` split into those `hashed` keeps and the rest, each in its order."""
    kept: list[T] = []
    rest: list[T] = []
    for item in items:
        (kept if hashed(item) else rest).append(item)
    return kept, rest


def split_init(init: Mapping[str, Any]) -> _Split:
    """What one `system/init` declares, split by D2's list of known origins."""
    plugins, account_plugins = _partition(
        _plugins(init), lambda p: not p.source.endswith(_SYNCED_SUFFIX)
    )
    names = {plugin.name for plugin in plugins}
    servers, account_servers = _partition(_servers(init), lambda s: _hashed_server(s, names))
    skills, account_skills = _partition(
        _strings(init.get("skills")), lambda s: _hashed_skill(s, names)
    )
    return _Split(
        hashed=replace(
            _scalars(init),
            skills=tuple(sorted(skills)),
            agents=tuple(sorted(_strings(init.get("agents")))),
            plugins=tuple(plugins),
            mcp_servers=tuple(servers),
        ),
        account_plugins=tuple(account_plugins),
        account_mcp_servers=tuple(account_servers),
        account_skills=tuple(account_skills),
    )


def _scalars(init: Mapping[str, Any]) -> HarnessDeclaration:
    """What one `init` declares that isn't a list of the harness's pieces."""
    return HarnessDeclaration(
        cli_version=_text(init, "claude_code_version"),
        model=_text(init, "model"),
        permission_mode=_text(init, "permissionMode"),
        memory="memory_paths" in init,
        api_key_source=_text(init, "apiKeySource"),
        additional_directories=_strings(init.get("additional_directories")),
        sandbox="enabled" if init.get("sandbox_enabled") is True else "",
        output_style=_text(init, "output_style"),
    )


def declaration(inits: Sequence[Mapping[str, Any]]) -> HarnessDeclaration | None:
    """The harness the call declared: the first `init`'s, with the account's part of every one.

    None when the stream holds no `init`: the backend never started the call.
    """
    if not inits:
        return None
    splits = [split_init(init) for init in inits]
    return _with_account(splits[0].hashed, splits)


def _with_account(hashed: HarnessDeclaration, splits: Sequence[_Split]) -> HarnessDeclaration:
    plugins = {p.name: p for split in splits for p in split.account_plugins}
    servers = {s.name: s for split in reversed(splits) for s in split.account_mcp_servers}
    skills = {s for split in splits for s in split.account_skills}
    return replace(
        hashed,
        account_plugins=tuple(plugins[name] for name in sorted(plugins)),
        account_mcp_servers=tuple(servers[name] for name in sorted(servers)),
        account_skills=tuple(sorted(skills)),
    )


def hook_runs(events: Iterable[Mapping[str, Any]]) -> tuple[HookRuns, ...]:
    """Each hook that ran, by name, and how many of its runs rewrote the tool's input."""
    runs: dict[str, list[int]] = {}
    for event in _events_of(events, "system", "hook_response"):
        counts = runs.setdefault(str(event.get("hook_name", "")), [0, 0])
        counts[0] += 1
        counts[1] += int("updatedInput" in _hook_output(event))
    return tuple(HookRuns(name, ran, rewrote) for name, (ran, rewrote) in sorted(runs.items()))


def backgrounded(events: Iterable[Mapping[str, Any]]) -> bool:
    """Whether a subagent ran in the background, which Lictor turns off."""
    return any(
        event.get("is_backgrounded") is True
        for event in _events_of(events, "system", "task_started")
    )


def model_usage(
    result: Mapping[str, Any] | None, subagent_turns: Sequence[tuple[str, int]]
) -> tuple[ModelUsage, ...]:
    """What each model spent, from the last `result`'s cumulative `modelUsage`.

    Only when it says more than the call's cost and tokens: more than one model, or a subagent.
    """
    listed = result.get("modelUsage") if result is not None else None
    if not isinstance(listed, dict) or not (len(listed) > 1 or subagent_turns):
        return ()
    return tuple(
        _usage(str(model), usage)
        for model, usage in sorted(listed.items())
        if isinstance(usage, dict)
    )


def context_window(result: Mapping[str, Any] | None, model: str) -> int:
    """The context window the last `result`'s `modelUsage` declares for the main loop's model,
    `model` as the call's `init` names it (H4b of P7); 0 when it declares none, or when what it
    declares is ambiguous.

    The entries of the model by its name or its `canonicalModel`, exactly first, and only
    without one by the name without a bracketed suffix such as `[1m]`; entries that match and
    declare different windows give 0. Without a match, a single entry is the main loop's: with
    several, a subagent's on another model would be a guess.
    """
    listed = result.get("modelUsage") if result is not None else None
    if not isinstance(listed, dict):
        return 0
    entries = [(str(name), usage) for name, usage in listed.items() if isinstance(usage, dict)]
    for bare in (False, True):
        wanted = _model_name(model, bare=bare)
        windows = {
            _window(usage)
            for name, usage in entries
            if wanted in _entry_names(name, usage, bare=bare)
        }
        if windows:
            return windows.pop() if len(windows) == 1 else 0
    return _window(entries[0][1]) if len(entries) == 1 else 0


def _model_name(name: str, *, bare: bool) -> str:
    """The name, or without a bracketed suffix when `bare`."""
    return name.split("[", 1)[0] if bare else name


def _entry_names(name: str, usage: Mapping[str, Any], *, bare: bool) -> set[str]:
    """The names of a `modelUsage` entry, its key and its `canonicalModel`, none empty."""
    names = {name, str(usage.get("canonicalModel") or "")}
    return {_model_name(found, bare=bare) for found in names} - {""}


def _window(usage: Mapping[str, Any]) -> int:
    window = usage.get("contextWindow")
    return window if type(window) is int and window > 0 else 0


def _usage(model: str, usage: Mapping[str, Any]) -> ModelUsage:
    def count(key: str) -> int:
        return int(usage.get(key) or 0)

    tokens = Tokens(
        input=count("inputTokens"),
        output=count("outputTokens"),
        cache_read=count("cacheReadInputTokens"),
        cache_write=count("cacheCreationInputTokens"),
    )
    return ModelUsage(model=model, cost_usd=float(usage.get("costUSD") or 0.0), tokens=tokens)
