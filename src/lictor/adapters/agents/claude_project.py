"""What HEAD holds of the person's harness for Claude Code, read for `doctor` and a run (0.37.0).

Claude Code's vocabulary stays here: which files hold the project's instructions and how they
import others, where the project's settings and MCP servers live, and the shape of their hooks
and permissions. `doctor` checks only what a file says: that a settings file parses (`-p` ignores
one that doesn't, silently), which servers and hook commands start with no approval asked, and
how many `allow` rules the project's settings give, which the CLI ignores in the copy, a folder
the person never trusted (D6). It never interprets a rule.

A run reads here what those files name (`harness_names`): the files the instructions import, the
files hooks and servers run, and the folders plugins load from, which only a person changes
(P3). The local files the CLI loads, which git ignores, are a closed list (`LOCAL_PATTERNS`, C1).
"""

import json
import re
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from pathlib import PurePosixPath
from typing import Any, Final

from lictor.domain.harness_paths import HarnessNames
from lictor.domain.project_harness import InstructionFile, ProjectHarness

# The project's instructions the CLI loads from the copy's root: its own file, the one under its
# folder, the local one, and `AGENTS.md`, which a built-in plugin loads.
INSTRUCTION_FILES: Final = ("CLAUDE.md", ".claude/CLAUDE.md", "CLAUDE.local.md", "AGENTS.md")
# The names of an instruction file in any folder; the `.md` files under `.claude/` are too.
_INSTRUCTION_NAMES: Final = frozenset({"CLAUDE.md", "CLAUDE.local.md", "AGENTS.md"})
SETTINGS_FILE: Final = ".claude/settings.json"
SETTINGS_LOCAL_FILE: Final = ".claude/settings.local.json"
MCP_FILE: Final = ".mcp.json"
# What the CLI loads of the person's that git ignores: the local settings and instructions, and
# under `.claude/` only what it loads as harness, in any folder (C1). Never `.claude/worktrees/`,
# the CLI's lock and state files, nor anything else.
LOCAL_PATTERNS: Final = (
    SETTINGS_LOCAL_FILE,
    "CLAUDE.local.md",
    ".claude/agents/",
    ".claude/skills/",
    ".claude/commands/",
    ".claude/rules/",
    ".claude/output-styles/",
    ".claude/hooks/",
    ".claude/agent-memory-local/",
)
# What a command names its project's files with, before their path.
_PROJECT_PREFIXES: Final = ("$CLAUDE_PROJECT_DIR/", "${CLAUDE_PROJECT_DIR}/", "./")
_WORDS: Final = re.compile(r"[\s;&|()<>]+")
_QUOTES: Final = str.maketrans("", "", "\"'`")
# How deep the CLI follows `@path` imports from an instruction file.
MAX_IMPORT_DEPTH: Final = 5
_IMPORT: Final = re.compile(r"(?:^|\s)@((?:[^\s\\]|\\ )+)")
_INLINE_CODE: Final = re.compile(r"`[^`]*`")
_FENCE: Final = "```"

Read = Callable[[str], str | None]


def _imports(text: str) -> Iterator[str]:
    """The paths a file imports with `@path`, outside code blocks and code spans."""
    fenced = False
    for line in text.splitlines():
        if line.lstrip().startswith(_FENCE):
            fenced = not fenced
            continue
        if fenced:
            continue
        for match in _IMPORT.finditer(_INLINE_CODE.sub("", line)):
            yield match.group(1).replace("\\ ", " ")


def _resolved(importer: str, imported: str) -> str | None:
    """Where an import points within the project, or None if it points outside it."""
    if imported.startswith(("~", "/")):
        return None
    parts: list[str] = []
    for part in (PurePosixPath(importer).parent / imported).parts:
        if part == "..":
            if not parts:
                return None
            parts.pop()
        elif part != ".":
            parts.append(part)
    return "/".join(parts) or None


def _walk(starts: Iterable[str], read: Read) -> tuple[dict[str, str], list[str]]:
    """Follow `@path` imports from `starts`, as the CLI does up to `MAX_IMPORT_DEPTH` hops.

    It gives the files read, by path, in the order found, and every path imported, whether it
    exists or not: one that doesn't would be an instruction as soon as someone wrote it.
    """
    found: dict[str, str] = {}
    imported: list[str] = []
    pending = [(path, 0) for path in starts]
    while pending:
        path, depth = pending.pop(0)
        if path in found:
            continue
        text = read(path)
        if text is None:
            continue
        found[path] = text
        if depth < MAX_IMPORT_DEPTH:
            targets = [
                target
                for target in (_resolved(path, item) for item in _imports(text))
                if target is not None
            ]
            imported.extend(targets)
            pending.extend((target, depth + 1) for target in targets)
    return found, imported


def instructions(read: Read) -> tuple[InstructionFile, ...]:
    """The project's instruction files and what they import, each once, in the order found."""
    found, _ = _walk(INSTRUCTION_FILES, read)
    return tuple(InstructionFile(path, text) for path, text in found.items())


def _parsed(read: Read, path: str, invalid: list[str]) -> Mapping[str, Any]:
    """A settings file as an object, or empty: missing, or not JSON (noted in `invalid`)."""
    text = read(path)
    if text is None:
        return {}
    try:
        data = json.loads(text)
    except ValueError:
        invalid.append(path)
        return {}
    return data if isinstance(data, dict) else {}


def _hook_commands(settings: Mapping[str, Any]) -> tuple[str, ...]:
    """The commands of the settings' hooks, each once, in order."""
    hooks = settings.get("hooks")
    commands: list[str] = []
    for groups in hooks.values() if isinstance(hooks, dict) else ():
        for group in groups if isinstance(groups, list) else ():
            listed = group.get("hooks") if isinstance(group, dict) else None
            for hook in listed if isinstance(listed, list) else ():
                command = hook.get("command") if isinstance(hook, dict) else None
                if isinstance(command, str) and command:
                    commands.append(command)
    return tuple(dict.fromkeys(commands))


def _allow_count(settings: Mapping[str, Any]) -> int:
    """How many `allow` rules the settings give; none when they aren't a list."""
    permissions = settings.get("permissions")
    allow = permissions.get("allow") if isinstance(permissions, dict) else None
    return len(allow) if isinstance(allow, list) else 0


def project_harness(read: Read) -> ProjectHarness:
    """What HEAD holds of the harness, from `read`, which gives a file of HEAD or None, and the
    local files that reach the copy, which `read` also gives: their settings and instructions
    count as the project's (D6, P3)."""
    invalid: list[str] = []
    settings = {path: _parsed(read, path, invalid) for path in (SETTINGS_FILE, SETTINGS_LOCAL_FILE)}
    servers = _parsed(read, MCP_FILE, invalid).get("mcpServers")
    allowed = {path: _allow_count(found) for path, found in settings.items()}
    hooks = (command for found in settings.values() for command in _hook_commands(found))
    return ProjectHarness(
        instructions=instructions(read),
        invalid_json=tuple(invalid),
        mcp_servers=tuple(str(name) for name in servers) if isinstance(servers, dict) else (),
        hook_commands=tuple(dict.fromkeys(hooks)),
        ignored_allow=tuple((path, count) for path, count in allowed.items() if count),
    )


def _instruction(path: str) -> bool:
    """Whether the CLI reads `path` as instructions, in whatever folder it is."""
    parts = path.split("/")
    return parts[-1] in _INSTRUCTION_NAMES or (path.endswith(".md") and ".claude" in parts[:-1])


def _run_commands(settings: Mapping[str, Any]) -> list[str]:
    """What the settings run with no one asking: hooks, the status line, the key helper."""
    found = list(_hook_commands(settings))
    status = settings.get("statusLine")
    if isinstance(status, dict) and isinstance(status.get("command"), str):
        found.append(status["command"])
    if isinstance(settings.get("apiKeyHelper"), str):
        found.append(settings["apiKeyHelper"])
    return found


def _server_commands(servers: object) -> list[str]:
    """The command and the arguments of each MCP server, as the words they are."""
    found: list[str] = []
    for server in servers.values() if isinstance(servers, dict) else ():
        if not isinstance(server, dict):
            continue
        if isinstance(server.get("command"), str):
            found.append(server["command"])
        args = server.get("args")
        if isinstance(args, list):
            found.extend(arg for arg in args if isinstance(arg, str))
    return found


def _command_files(command: str, files: Collection[str]) -> Iterator[str]:
    """The paths a command names by a word of its own, never a folder of HEAD.

    A word that is a path, one that carried the project's directory or `./` in front or holds a
    `/`, is named whether HEAD holds it or not, as an import is: a script the attempt wrote there
    would run with the harness. A bare word counts only as a file of `files`: `bash` or `run` name
    nothing. Quotes don't separate (a script inside `bash -c '…'` counts). A name built from
    another variable, an option, a URL, a scoped package, a folder (ending in `/`) and a path
    outside the project aren't resolved.
    """
    for word in _WORDS.split(command.translate(_QUOTES)):
        path = _in_project(word)
        if path in files:
            yield path
        elif path != word or "/" in path:
            named = _named_path(path)
            if named is not None and not any(f.startswith(f"{named}/") for f in files):
                yield named


def _named_path(word: str) -> str | None:
    """The project's path a command's word names, or None if it names none it can resolve.

    A word ending in `/` names a folder, never named even when HEAD has nothing under it yet (a
    hook over `$CLAUDE_PROJECT_DIR/tests/acceptance/` would close a folder the agent must write).
    One starting with `@` is a scoped package (`npx @playwright/mcp@latest`), not a path.
    """
    if not word or word.endswith("/") or word.startswith(("-", "@")):
        return None
    if any(mark in word for mark in "$:="):
        return None
    return _resolved("", word)


def _in_project(word: str) -> str:
    """A command's word without the project's directory in front, however many times."""
    while prefix := next((p for p in _PROJECT_PREFIXES if word.startswith(p)), None):
        word = word[len(prefix) :]
    return word


def _marketplaces(settings: Mapping[str, Any]) -> Iterator[str]:
    """The folders of the project the settings load plugins from (`source: directory`)."""
    known = settings.get("extraKnownMarketplaces")
    for entry in known.values() if isinstance(known, dict) else ():
        source = entry.get("source") if isinstance(entry, dict) else None
        if not isinstance(source, dict) or source.get("source") not in ("directory", "path"):
            continue
        path = source.get("path")
        folder = _resolved("settings", path) if isinstance(path, str) else None
        if folder is not None:
            yield folder


def harness_names(files: Collection[str], read: Read) -> HarnessNames:
    """What the harness's files name in the project (P3, C6).

    `files` are the paths the copy holds (HEAD's, and the local files that reach it), and `read`
    gives the text of one of them, or of any file of HEAD, or None. The instructions are every
    instruction file in any folder and what it imports; the commands, those of the project's and
    the local settings and of the project's MCP servers.
    """
    _, imported = _walk(sorted(path for path in files if _instruction(path)), read)
    invalid: list[str] = []
    settings = [_parsed(read, path, invalid) for path in (SETTINGS_FILE, SETTINGS_LOCAL_FILE)]
    commands = [command for found in settings for command in _run_commands(found)]
    commands.extend(_server_commands(_parsed(read, MCP_FILE, invalid).get("mcpServers")))
    named = (path for command in commands for path in _command_files(command, files))
    return HarnessNames(
        imports=tuple(dict.fromkeys(imported)),
        commands=tuple(dict.fromkeys(named)),
        plugins=tuple(dict.fromkeys(path for found in settings for path in _marketplaces(found))),
    )
