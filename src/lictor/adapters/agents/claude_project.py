"""What HEAD holds of the person's harness for Claude Code, read for `doctor` (0.37.0).

Claude Code's vocabulary stays here: which files hold the project's instructions and how they
import others, where the project's settings and MCP servers live, and the shape of their hooks
and permissions. `doctor` checks only what a file says: that a settings file parses (`-p` ignores
one that doesn't, silently), which servers and hook commands start with no approval asked, and
how many `allow` rules the project's settings give, which the CLI ignores in the copy, a folder
the person never trusted (D6). It never interprets a rule.
"""

import json
import re
from collections.abc import Callable, Iterator, Mapping
from pathlib import PurePosixPath
from typing import Any, Final

from lictor.domain.project_harness import InstructionFile, ProjectHarness

# The project's instructions the CLI loads from the copy's root: its own file, the one under its
# folder, and `AGENTS.md`, which a built-in plugin loads.
INSTRUCTION_FILES: Final = ("CLAUDE.md", ".claude/CLAUDE.md", "AGENTS.md")
SETTINGS_FILE: Final = ".claude/settings.json"
MCP_FILE: Final = ".mcp.json"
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


def instructions(read: Read) -> tuple[InstructionFile, ...]:
    """The project's instruction files and what they import, each once, in the order found."""
    found: dict[str, str] = {}
    pending = [(path, 0) for path in INSTRUCTION_FILES]
    while pending:
        path, depth = pending.pop(0)
        if path in found:
            continue
        text = read(path)
        if text is None:
            continue
        found[path] = text
        if depth < MAX_IMPORT_DEPTH:
            targets = (_resolved(path, imported) for imported in _imports(text))
            pending.extend((target, depth + 1) for target in targets if target is not None)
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
    """What HEAD holds of the harness, from `read`, which gives a file of HEAD or None."""
    invalid: list[str] = []
    settings = _parsed(read, SETTINGS_FILE, invalid)
    servers = _parsed(read, MCP_FILE, invalid).get("mcpServers")
    allowed = _allow_count(settings)
    return ProjectHarness(
        instructions=instructions(read),
        invalid_json=tuple(invalid),
        mcp_servers=tuple(str(name) for name in servers) if isinstance(servers, dict) else (),
        hook_commands=_hook_commands(settings),
        ignored_allow=((SETTINGS_FILE, allowed),) if allowed else (),
    )
