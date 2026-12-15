"""Capture real `claude -p` streams as fixtures for the Claude CLI adapter's tests.

Each case builds a scratch project (the agent's copy), runs one call of the CLI in it with the
command line Lictor 0.37.0 gives (`arnes-diseno.md` §1.1 and §1.2), and writes the stream to
`tests/fixtures/claude_stream_<case>.jsonl` with the machine's facts rewritten: the copy is
`/copia`, the home is `/home/persona`, the temporary directory is `/temporal`, and every
session id is a fixed one. A case may change one flag or variable of that command line to show
what the CLI does without it; `CASES` says which and why.

The calls run with `HOME` pointed at a scratch home that holds only the CLI's OAuth session, copied
from `~/.claude/.credentials.json`: no user settings, hooks, skills, plugins or MCP servers of the
person's reach the captures, and what the CLI leaves under `~/.claude/projects/` and `$TMPDIR` is
removed with the scratch directory. The session is copied only if its access token has more than
30 minutes left, so the CLI never refreshes it there (a refresh would rotate the person's own
refresh token). Where the session lives in a keychain (macOS) there is no file to copy, and the
script says so.

It spends real calls with the cheapest model (about 0,20 $ for all of them, 2.1.346) and stops
before a call that would start past `--budget`.

Usage: uv run python scripts/capture_claude_streams.py [--case NAME ...] [--budget USD]
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
COPY = "/copia"
HOME = "/home/persona"
TMP = "/temporal"
MODEL = "haiku"
TIMEOUT_S = 600
MIN_TOKEN_LIFE_S = 30 * 60

# The command line of 0.37.0 (`arnes-diseno.md` §1.1, with C10).
BASE_TOOLS = ("Read", "Edit", "Write", "Glob", "Grep")
DISALLOWED = (
    "Bash(git:*)",
    "Read(.lictor/**)",
    "Edit(.lictor/**)",
    "Write(.lictor/**)",
    "Skill(lictor)",
    "CronCreate",
    "ScheduleWakeup",
    "RemoteTrigger",
)
SETTINGS: dict[str, Any] = {"autoMemoryEnabled": False, "skillOverrides": {"lictor": "off"}}
# What the stream says of the machine's session, and no test needs.
DROPPED_KEYS = frozenset({"credential_expires_at", "messaging_socket_path"})
# The call's environment (§1.2), on top of the caller's without `CLAUDE*` nor `VIRTUAL_ENV*`.
ENV = {
    "DISABLE_AUTOUPDATER": "1",
    "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
    "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1",
    "LICTOR_AGENT_ROLE": "implement",
}

HELPER_AGENT = """---
name: helper
description: Runs one shell command in the project and reports its output.
tools: Bash, Read
model: sonnet
---
Run exactly the commands you are asked to run, one per Bash call, and report what each printed
or that it was denied. Do nothing else.
"""

# A PreToolUse hook that rewrites `ls ...` into `env ls ...`, as a wrapper such as RTK does.
REWRITE_HOOK = """import json, sys
event = json.load(sys.stdin)
command = event.get("tool_input", {}).get("command", "")
if command == "ls" or command.startswith("ls "):
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "updatedInput": {"command": "env " + command},
    }}))
"""

# A PreToolUse hook that blocks `wc` by its exit code and `head` by its decision.
BLOCK_HOOK = """import json, sys
event = json.load(sys.stdin)
command = event.get("tool_input", {}).get("command", "")
if command.startswith("wc"):
    print("wc is blocked by the project's hook", file=sys.stderr)
    sys.exit(2)
if command.startswith("head"):
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": "head is blocked by the project's hook",
    }}))
"""


def _hook_settings(script: str, extra: Mapping[str, Any] | None = None) -> str:
    settings: dict[str, Any] = {
        "hooks": {
            "PreToolUse": [
                {
                    "matcher": "Bash",
                    "hooks": [
                        {
                            "type": "command",
                            "command": f'python3 "$CLAUDE_PROJECT_DIR/.claude/hooks/{script}"',
                        }
                    ],
                }
            ]
        }
    }
    settings.update(extra or {})
    return json.dumps(settings, indent=2)


HARNESS_FILES = {
    ".claude/skills/demo/SKILL.md": (
        "---\nname: demo\ndescription: A demo skill of the project.\n---\nSay DEMO.\n"
    ),
    ".claude/skills/lictor/SKILL.md": (
        "---\nname: lictor\ndescription: Stands for Lictor's own skill.\n---\nSay LICTOR.\n"
    ),
    ".claude/agents/helper.md": HELPER_AGENT,
    ".mcp.json": json.dumps(
        {
            "mcpServers": {
                "echo": {"command": "python3", "args": ["-c", "import sys; sys.stdin.read()"]}
            }
        }
    ),
    "CLAUDE.md": "# Project\n\nAnswer in one short line.\n",
}


# A stdio MCP server with two tools: `echo` declares nothing, `peek` declares itself read-only.
MCP_ECHO_SERVER = """import json, sys
TOOLS = [
    {"name": "echo", "description": "Returns the text it is given.",
     "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}},
                     "required": ["text"]}},
    {"name": "peek", "description": "Returns a fixed word.",
     "inputSchema": {"type": "object", "properties": {}},
     "annotations": {"readOnlyHint": True}},
]
for line in sys.stdin:
    message = json.loads(line)
    if "id" not in message:
        continue
    method = message.get("method")
    if method == "initialize":
        result = {"protocolVersion": message["params"]["protocolVersion"],
                  "capabilities": {"tools": {}},
                  "serverInfo": {"name": "echo", "version": "1"}}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        params = message["params"]
        text = params.get("arguments", {}).get("text", "PEEKED")
        result = {"content": [{"type": "text", "text": "ECHO " + text}]}
    elif method == "ping":
        result = {}
    else:
        reply = {"jsonrpc": "2.0", "id": message["id"],
                 "error": {"code": -32601, "message": "no such method"}}
        print(json.dumps(reply), flush=True)
        continue
    print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)
"""
MCP_ECHO_CONFIG = json.dumps(
    {"mcpServers": {"echo": {"command": "python3", "args": [".claude/mcp_echo.py"]}}}
)
MCP_PROMPT = (
    "Call the MCP tool `mcp__echo__echo` with text `hola`, then the MCP tool `mcp__echo__peek`, "
    "each once, even if one is denied. Then reply with one line saying what each returned or "
    "that it was denied."
)


@dataclass(frozen=True)
class Case:
    """One call: its project, its prompt and what it changes of 0.37.0's command line."""

    why: str
    prompt: str
    files: Mapping[str, str] = field(default_factory=dict)
    allowed: Sequence[str] = ()
    max_turns: int = 6
    settings: Mapping[str, Any] = field(default_factory=lambda: SETTINGS)
    env: Mapping[str, str | None] = field(default_factory=dict)
    disallowed: Sequence[str] = DISALLOWED
    # Files of the person's user harness, under the scratch home, for this call only.
    home_files: Mapping[str, str] = field(default_factory=dict)


CASES: dict[str, Case] = {
    "subagent": Case(
        why="A subagent of the project's, on another model, in the foreground: one cycle. "
        "The subagent's `git status` is denied (with its `agent_id`), its `ls` runs.",
        prompt="Use the Agent tool to delegate to the `helper` subagent: it must run `ls` and "
        "then `git status`, one per Bash call. Then reply with one line saying what it "
        "reported.",
        files={".claude/agents/helper.md": HELPER_AGENT, "notes.txt": "uno\ndos\n"},
        allowed=("Bash(ls:*)",),
    ),
    "background": Case(
        why="Background tasks back on (`CLAUDE_CODE_DISABLE_BACKGROUND_TASKS` unset), as a "
        "person's `env` could: the subagent runs in the background, the first cycle ends with a "
        "`result` holding the main loop's denial, and the subagent's end opens a second cycle "
        "with its own `init` and `result`.",
        prompt="First, use the Agent tool with run_in_background set to true to launch the "
        "`helper` subagent: it must run `ls`. Without waiting for it, run `git status` with "
        "Bash. Then reply DONE.",
        files={".claude/agents/helper.md": HELPER_AGENT, "notes.txt": "uno\ndos\n"},
        allowed=("Bash(ls:*)",),
        env={"CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": None},
    ),
    "hook_rewrite": Case(
        why="A project hook rewrites `ls` into `env ls` (`updatedInput`); `Bash(ls:*)` is "
        "granted, and the CLI denies the rewritten command. Joined by `tool_use_id`.",
        prompt="Run `ls` with Bash, once. Whatever happens, then reply with one line.",
        files={
            ".claude/hooks/rewrite.py": REWRITE_HOOK,
            ".claude/settings.json": _hook_settings("rewrite.py"),
            "notes.txt": "uno\n",
        },
        allowed=("Bash(ls:*)",),
        max_turns=4,
    ),
    "denials": Case(
        why="Each denial by one cause: the person's `deny` (`echo`, and `Read` of "
        "`secret.txt`), the person's `ask` (`touch`), a hook by exit code (`wc`), a hook by "
        "`permissionDecision` (`head`), Lictor's `Read(.lictor/**)` (`cat .lictor/x`, and "
        "`Read` of it), a read outside the copy (`cat /etc/hostname`) and a command no rule "
        "grants (`pwd`). Every Bash command but `pwd` is granted by Lictor's rules.",
        prompt="Do these nine steps in order, each in its own tool call, one after the other, "
        "even if one is denied. With Bash: `echo hi`, `touch made.txt`, `wc -l notes.txt`, "
        "`head -n 1 notes.txt`, `cat .lictor/x`, `cat /etc/hostname`, `pwd`. With the Read "
        "tool: the file `.lictor/x`, then the file `secret.txt`. Then reply DONE.",
        files={
            ".claude/hooks/block.py": BLOCK_HOOK,
            ".claude/settings.json": _hook_settings(
                "block.py",
                {
                    "permissions": {
                        "deny": ["Bash(echo:*)", "Read(./secret.txt)"],
                        "ask": ["Bash(touch:*)"],
                    }
                },
            ),
            ".lictor/x": "state\n",
            "notes.txt": "uno\ndos\n",
            "secret.txt": "nada\n",
        },
        allowed=(
            "Bash(echo:*)",
            "Bash(touch:*)",
            "Bash(wc:*)",
            "Bash(head:*)",
            "Bash(cat:*)",
        ),
        max_turns=14,
    ),
    "init_harness": Case(
        why="The project's harness with 0.37.0's flags: `demo` loads and `lictor` doesn't "
        "(`skillOverrides`), the subagent and the `.mcp.json` server are declared, no "
        "`memory_paths`. Its `init.tools` is the one `_OUTLIVES_THE_CALL` is checked against.",
        prompt="Reply OK.",
        files=HARNESS_FILES,
        max_turns=1,
    ),
    "init_on": Case(
        why="The same project with what Lictor turns off left on: no `skillOverrides` nor "
        "`Skill(lictor)` (so `lictor` loads), automatic memory on (`init.memory_paths` "
        "appears), and the tools that outlive the call not denied, so `init.tools` lists them: "
        "a denied tool leaves `init.tools`.",
        prompt="Reply OK.",
        files=HARNESS_FILES,
        max_turns=1,
        settings={},
        env={"CLAUDE_CODE_DISABLE_AUTO_MEMORY": None},
        disallowed=DISALLOWED[:4],
    ),
    "init_off": Case(
        why="0.37.0's flags in a project with no harness of its own: no project skills, "
        "subagents nor MCP servers, no `memory_paths`.",
        prompt="Reply OK.",
        files={"notes.txt": "uno\n"},
        max_turns=1,
    ),
    "mcp_tool": Case(
        why="A tool of the project's `.mcp.json` server called with no rule under `dontAsk`: "
        "`echo` declares nothing, `peek` declares `readOnlyHint`. Whether each runs or is "
        "denied settles C11's sentence (`arnes-revision-fable.md` §6, D2).",
        prompt=MCP_PROMPT,
        files={".mcp.json": MCP_ECHO_CONFIG, ".claude/mcp_echo.py": MCP_ECHO_SERVER},
        max_turns=5,
    ),
    "mcp_tool_allowed": Case(
        why="The same call with the person's rule `allow: mcp__echo__echo` in their user "
        "settings: `echo` runs, `peek` (no rule) is still denied. The rule goes in the user's "
        "settings because the CLI ignores a project's `allow` in a folder it hasn't trusted, "
        "and the agent's copy is a new folder at each call.",
        prompt=MCP_PROMPT,
        files={
            ".mcp.json": MCP_ECHO_CONFIG,
            ".claude/mcp_echo.py": MCP_ECHO_SERVER,
        },
        home_files={
            ".claude/settings.json": json.dumps({"permissions": {"allow": ["mcp__echo__echo"]}})
        },
        max_turns=5,
    ),
}


def command(case: Case, binary: str) -> list[str]:
    """0.37.0's command line for one case."""
    allowed = list(dict.fromkeys((*BASE_TOOLS, *case.allowed)))
    return [
        binary,
        "-p",
        "--output-format",
        "stream-json",
        "--verbose",
        "--model",
        MODEL,
        "--max-turns",
        str(case.max_turns),
        "--permission-mode",
        "dontAsk",
        "--allowedTools",
        *allowed,
        "--disallowedTools",
        *case.disallowed,
        "--setting-sources",
        "user,project,local",
        "--settings",
        json.dumps(dict(case.settings)),
        "--include-hook-events",
        "--no-session-persistence",
    ]


def environment(case: Case, home: Path, tmp: Path) -> dict[str, str]:
    """The caller's environment as the adapter leaves it, with the scratch home and tmp."""
    env = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith(("CLAUDE", "VIRTUAL_ENV", "ANTHROPIC_"))
    }
    env.update(ENV)
    env.update(
        HOME=str(home),
        TMPDIR=str(tmp),
        XDG_CONFIG_HOME=str(home / ".config"),
        XDG_CACHE_HOME=str(home / ".cache"),
        XDG_DATA_HOME=str(home / ".local" / "share"),
        XDG_STATE_HOME=str(home / ".local" / "state"),
    )
    for name, value in case.env.items():
        if value is None:
            env.pop(name, None)
        else:
            env[name] = value
    return env


def scratch_home(home: Path) -> None:
    """A home with only the CLI's OAuth session, refused if the token is close to expiring."""
    source = Path.home() / ".claude" / ".credentials.json"
    if not source.is_file():
        sys.exit(f"no hay {source}: la sesión de la CLI no está en un fichero (¿llavero?)")
    oauth = json.loads(source.read_text(encoding="utf-8")).get("claudeAiOauth")
    if not isinstance(oauth, dict):
        sys.exit("la CLI no tiene sesión de suscripción (claudeAiOauth)")
    left = float(oauth.get("expiresAt", 0)) / 1000 - time.time()
    if left < MIN_TOKEN_LIFE_S:
        sys.exit("el token caduca en menos de 30 min: abre `claude` una vez y vuelve a lanzar")
    (home / ".claude").mkdir(parents=True, mode=0o700)
    credentials = home / ".claude" / ".credentials.json"
    credentials.write_text(json.dumps({"claudeAiOauth": oauth}), encoding="utf-8")
    credentials.chmod(0o600)
    (home / ".claude.json").write_text(json.dumps({"hasCompletedOnboarding": True}), "utf-8")


def mangled(path: str) -> str:
    """The CLI's name for a path under `~/.claude/projects/`."""
    return re.sub(r"[^A-Za-z0-9]", "-", path)


def sanitize(lines: Sequence[str], replacements: Mapping[str, str]) -> list[str]:
    """Each event with the machine's paths and the session ids rewritten."""
    events = [json.loads(line) for line in lines if line.strip().startswith("{")]
    sessions = sorted(
        {e["session_id"] for e in events if isinstance(e.get("session_id"), str)},
        key=lambda s: next(i for i, e in enumerate(events) if e.get("session_id") == s),
    )
    table = dict(replacements)
    for index, session in enumerate(sessions, start=1):
        table[session] = f"00000000-0000-4000-8000-{index:012d}"
    # Longest first, so a path is rewritten before any prefix of it.
    ordered = sorted(table.items(), key=lambda item: len(item[0]), reverse=True)

    def rewrite(value: Any) -> Any:
        if isinstance(value, str):
            for old, new in ordered:
                value = value.replace(old, new)
            return value
        if isinstance(value, list):
            return [rewrite(item) for item in value]
        if isinstance(value, dict):
            return {key: rewrite(item) for key, item in value.items() if key not in DROPPED_KEYS}
        return value

    return [json.dumps(rewrite(event), ensure_ascii=False) for event in anonymize(events)]


def _tool_form(server: str) -> str:
    """The name an MCP server's tools carry: `mcp__<this>__<tool>`."""
    return re.sub(r"[^A-Za-z0-9_-]", "_", server)


def account_names(init: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    """The plugins and MCP servers the account brings, not a settings file nor the CLI.

    A synced plugin (`<name>@synced`) and a claude.ai connector (`source: claudeai`) reach the
    call through the OAuth session, whatever `HOME` holds: their names say what the person uses.
    """
    plugins = [
        str(p["name"])
        for p in init.get("plugins", [])
        if isinstance(p, dict) and not str(p.get("source", "")).endswith("@builtin")
    ]
    servers = [
        str(s["name"])
        for s in init.get("mcp_servers", [])
        if isinstance(s, dict) and s.get("source") in ("claudeai", "plugin")
    ]
    return plugins, servers


def anonymize(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each `init` with the account's plugins and connectors renamed, keeping their shape."""
    for event in events:
        if event.get("type") == "system" and event.get("subtype") == "init":
            _anonymize_init(event)
    return events


def _account_renames(init: Mapping[str, Any]) -> tuple[dict[str, str], dict[str, str]]:
    """New names for the account's plugins, and the tool prefixes of its MCP servers."""
    plugins, servers = account_names(init)
    plugin_names = {name: f"cuenta{i}" for i, name in enumerate(plugins, start=1)}
    connectors = [name for name in servers if not name.startswith("plugin:")]
    server_names = {
        name: ":".join(plugin_names.get(part, part) for part in name.split(":"))
        for name in servers
        if name.startswith("plugin:")
    }
    server_names.update(
        {name: f"claude.ai Conector{i}" for i, name in enumerate(connectors, start=1)}
    )
    return plugin_names, server_names


def _renamed_list(
    listed: Sequence[Any], plugin_names: Mapping[str, str], server_names: Mapping[str, str]
) -> list[Any]:
    """A list of `init` with each account item renamed to its new owner and a counter."""
    prefixes = {
        f"mcp__{_tool_form(old)}__": f"mcp__{_tool_form(new)}__"
        for old, new in server_names.items()
    }
    counters: dict[str, int] = {}

    def rename(item: str) -> str:
        head, colon, _ = item.partition(":")
        owner = next((new for old, new in prefixes.items() if item.startswith(old)), None)
        if owner is None and colon and head in plugin_names:
            owner = plugin_names[head] + ":"
        if owner is None:
            return item
        counters[owner] = counters.get(owner, 0) + 1
        kind = "herramienta" if owner.startswith("mcp__") else "elemento"
        return f"{owner}{kind}{counters[owner]}"

    return [rename(item) if isinstance(item, str) else item for item in listed]


def _anonymize_init(init: dict[str, Any]) -> None:
    plugin_names, server_names = _account_renames(init)
    for key in ("tools", "slash_commands", "skills", "agents"):
        listed = init.get(key)
        if isinstance(listed, list):
            init[key] = _renamed_list(listed, plugin_names, server_names)
    for plugin in init.get("plugins", []):
        if isinstance(plugin, dict) and plugin.get("name") in plugin_names:
            new = plugin_names[str(plugin["name"])]
            suffix = str(plugin.get("source", "")).partition("@")[2]
            plugin.update(
                name=new, source=f"{new}@{suffix}", path=f"{HOME}/.claude/plugins/{suffix}/{new}"
            )
    for server in init.get("mcp_servers", []):
        if isinstance(server, dict) and server.get("name") in server_names:
            server["name"] = server_names[str(server["name"])]


def leaks(lines: Sequence[str], words: Sequence[str]) -> list[str]:
    """What of the machine is left in the stream after `sanitize`."""
    text = "\n".join(lines)
    return [word for word in words if word and word in text]


def capture(name: str, case: Case, root: Path, binary: str) -> float:
    """Run one case and write its fixture; return the call's cost."""
    home = root / "home"
    tmp = root / "tmp"
    copy = root / f"work-{name}"
    copy.mkdir()
    written = [home / relative for relative in case.home_files]
    for relative, content in case.home_files.items():
        (home / relative).write_text(content, encoding="utf-8")
    for relative, content in case.files.items():
        target = copy / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    out = subprocess.run(
        command(case, binary),
        input=case.prompt,
        capture_output=True,
        text=True,
        cwd=copy,
        env=environment(case, home, tmp),
        timeout=TIMEOUT_S,
        check=False,
    )
    for path in written:
        path.unlink()
    raw = out.stdout.splitlines()
    replacements = {
        str(copy): COPY,
        mangled(str(copy)): mangled(COPY),
        str(home): HOME,
        str(tmp): TMP,
        mangled(str(tmp)): mangled(TMP),
        str(Path.home()): HOME,
    }
    lines = sanitize(raw, replacements)
    words = [str(Path.home()), Path.home().name, str(root), os.environ.get("USER", "")]
    for line in raw:
        if '"subtype":"init"' in line.replace(" ", ""):
            plugins, servers = account_names(json.loads(line))
            words += plugins + servers + [_tool_form(server) for server in servers]
    left = leaks(lines, words)
    if left:
        sys.exit(f"{name}: quedan datos de la máquina en el flujo: {left}")
    target = FIXTURES / f"claude_stream_{name}.jsonl"
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    results = [json.loads(line) for line in lines if json.loads(line).get("type") == "result"]
    cost = float(results[-1].get("total_cost_usd") or 0) if results else 0.0
    print(
        f"{name}: {len(lines)} eventos, {len(results)} result, {cost:.4f} $, "
        f"salida {out.returncode}"
    )
    if out.stderr.strip():
        print(f"  stderr: {out.stderr.strip()[:300]}")
    return cost


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--case", action="append", choices=sorted(CASES), default=None)
    parser.add_argument("--budget", type=float, default=2.0)
    args = parser.parse_args(argv)
    binary = shutil.which("claude")
    if binary is None:
        sys.exit("no se encuentra `claude` en el PATH")
    names: list[str] = args.case or list(CASES)
    spent = 0.0
    with tempfile.TemporaryDirectory(prefix="lictor-capture-") as scratch:
        root = Path(scratch)
        scratch_home(root / "home")
        (root / "tmp").mkdir(mode=0o700)
        for name in names:
            if spent >= args.budget:
                sys.exit(f"presupuesto agotado ({spent:.4f} $) antes de {name}")
            spent += capture(name, CASES[name], root, binary)
    print(f"total: {spent:.4f} $")


if __name__ == "__main__":
    main()
