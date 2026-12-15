"""What the person's harness declared to the agent's call, and what it refused (0.37.0).

The agent runs with the person's harness: their skills, subagents, plugins, MCP servers and hooks.
Lictor doesn't verify it; it records what the backend declared when the call started, tells when
that changed between calls, and reads from the call's denials whether the harness kept the agent
from running what Lictor grants it.

- `HarnessDeclaration` is what the backend declared, filled by its adapter (and `local_files` by
  the application). `harness_digest` hashes what makes it the same harness: not the model, which
  is each role's (C2), nor the MCP servers' status at start, which depends on the moment, nor a
  plugin's path, which holds the person's home, nor what came with the account's session (D2).
- `harness_diff` says what changed, field by field, and `harness_changed` whether the harness
  changed since the call before.
- `harness_refusals` reads the denials: a granted, simple command a hook rewrote into one the
  backend denied blocks the run (`harness_blocks`); one denied as asked, by a rule or a hook of
  the person's, is only warned about, once per run and command (`commands_to_warn`, C3).
"""

import hashlib
import json
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from typing import Final, Literal

from lictor.domain.controls import allowed_by
from lictor.domain.model import DenialCause, PermissionDenial

BASH: Final = "Bash"
# What makes a command more than one: the backend no longer grants it by a rule's prefix.
COMPOUND_MARKERS: Final[tuple[str, ...]] = ("|", ";", "&", ">", "<", "`", "$(", "\n")
# The causes of a denial that are the person's harness, and only those warn (C3).
HARNESS_CAUSES: Final[frozenset[DenialCause]] = frozenset({"person_rule", "hook"})

RefusalKind = Literal["rewritten", "denied"]


@dataclass(frozen=True)
class HarnessPlugin:
    """A plugin the harness loaded, without its path: that holds the person's home."""

    name: str
    source: str = ""
    version: str = ""


@dataclass(frozen=True)
class McpServer:
    """An MCP server the harness declared; `status` is the one at start, out of the digest."""

    name: str
    source: str = ""
    status: str = ""


@dataclass(frozen=True)
class HarnessDeclaration:
    """What the backend declared about the person's harness when the call started.

    `local_files` are the paths the run brought to the copy from the person's checkout, with the
    sha256 of each, as `(path, sha)` pairs. The `account_*` fields are what came with the
    account's session rather than from a file (synced plugins with their skills and servers, the
    account's connectors, an origin the adapter doesn't know): they come and go between calls,
    so they are recorded and never hashed (D2). The adapter splits them, knowing the backend's
    vocabulary.
    """

    cli_version: str = ""
    model: str = ""
    permission_mode: str = ""
    skills: tuple[str, ...] = ()
    agents: tuple[str, ...] = ()
    plugins: tuple[HarnessPlugin, ...] = ()
    mcp_servers: tuple[McpServer, ...] = ()
    memory: bool = False
    api_key_source: str = ""
    additional_directories: tuple[str, ...] = ()
    sandbox: str = ""
    output_style: str = ""
    local_files: tuple[tuple[str, str], ...] = ()
    account_plugins: tuple[HarnessPlugin, ...] = ()
    account_mcp_servers: tuple[McpServer, ...] = ()
    account_skills: tuple[str, ...] = ()


@dataclass(frozen=True)
class HarnessChange:
    """What one field of the declaration gained and lost between two calls."""

    field: str
    added: tuple[str, ...]
    removed: tuple[str, ...]


@dataclass(frozen=True)
class HarnessRefusal:
    """A command Lictor grants that the person's harness kept the agent from running.

    `rewritten`: a hook rewrote `asked` into `denied`, which the backend refused; it blocks the
    run. `denied`: the backend refused `asked` as it was, by a rule or a hook of the person's; it
    is warned about.
    """

    kind: RefusalKind
    asked: str
    denied: str
    by_subagent: bool = False


def _items(decl: HarnessDeclaration) -> dict[str, tuple[str, ...]]:
    """Each field of the digest as its sorted items, one string each."""
    scalars = {
        "cli_version": decl.cli_version,
        "permission_mode": decl.permission_mode,
        "memory": "true" if decl.memory else "false",
        "api_key_source": decl.api_key_source,
        "sandbox": decl.sandbox,
        "output_style": decl.output_style,
    }
    lists = {
        "skills": decl.skills,
        "agents": decl.agents,
        "plugins": tuple(
            f"{plugin.name} ({plugin.source}, {plugin.version})" for plugin in decl.plugins
        ),
        "mcp_servers": tuple(f"{server.name} ({server.source})" for server in decl.mcp_servers),
        "additional_directories": decl.additional_directories,
        "local_files": tuple(f"{path} {sha}" for path, sha in decl.local_files),
    }
    items: dict[str, tuple[str, ...]] = {
        name: (value,) if value else () for name, value in scalars.items()
    }
    items.update({name: tuple(sorted(set(values))) for name, values in lists.items()})
    return items


def harness_digest(decl: HarnessDeclaration) -> str:
    """The sha256 of the declaration's canonical JSON, without the model, the MCP status or the
    account's part."""
    canonical = json.dumps(_items(decl), sort_keys=True)
    return hashlib.sha256(canonical.encode()).hexdigest()


def harness_diff(
    before: HarnessDeclaration, after: HarnessDeclaration
) -> tuple[HarnessChange, ...]:
    """What changed from `before` to `after`, by field, over what the digest covers.

    A field that holds one value lists the old one as removed and the new one as added. It is
    empty exactly when both digests are equal.
    """
    old, new = _items(before), _items(after)
    changes: list[HarnessChange] = []
    for name in sorted(new):
        added = tuple(item for item in new[name] if item not in old[name])
        removed = tuple(item for item in old[name] if item not in new[name])
        if added or removed:
            changes.append(HarnessChange(name, added, removed))
    return tuple(changes)


def harness_changed(previous: str | None, current: str) -> bool:
    """Tell whether the harness changed since the call before: never at a run's first call."""
    return previous is not None and previous != current


def records_declaration(previous: str | None, current: str) -> bool:
    """Tell whether a call records the whole declaration: the run's first one, or a change."""
    return previous != current


def excluded_loaded(decl: HarnessDeclaration, excluded: Collection[str]) -> tuple[str, ...]:
    """The excluded skills the harness declared all the same, in its order."""
    return tuple(skill for skill in decl.skills if skill in excluded)


def is_simple_command(command: str) -> bool:
    """Tell whether `command` is one command, which a rule's prefix can grant."""
    return not any(marker in command for marker in COMPOUND_MARKERS)


def _granted(command: str, rules: Sequence[str]) -> bool:
    return bool(command) and is_simple_command(command) and allowed_by(command, rules)


def _refusal(denial: PermissionDenial, rules: Sequence[str]) -> HarnessRefusal | None:
    if denial.tool != BASH or not _granted(denial.asked, rules):
        return None
    if denial.asked != denial.target:
        return HarnessRefusal("rewritten", denial.asked, denial.target, denial.by_subagent)
    if denial.cause in HARNESS_CAUSES:
        return HarnessRefusal("denied", denial.asked, denial.target, denial.by_subagent)
    return None


def harness_refusals(
    denials: Iterable[PermissionDenial], rules: Sequence[str]
) -> tuple[HarnessRefusal, ...]:
    """The denials of a call that are the person's harness refusing what Lictor grants.

    Only a Bash command the model asked for counts, when it is simple and granted by `rules`, the
    call's tools: rewritten into another command whatever the reason given, or denied as asked by
    a rule or a hook of the person's. Lictor's own denials and the permission mode's aren't the
    harness's (C3), nor is a reason the adapter doesn't know. A subagent's count as the main
    loop's (C14).
    """
    found = (_refusal(denial, rules) for denial in denials)
    return tuple(refusal for refusal in found if refusal is not None)


def harness_blocks(refusals: Iterable[HarnessRefusal]) -> bool:
    """Tell whether a call's refusals pause the run: a hook rewrote a granted command."""
    return any(refusal.kind == "rewritten" for refusal in refusals)


def blocking_refusal(refusals: Iterable[HarnessRefusal]) -> HarnessRefusal | None:
    """The first rewritten command, which the pause's message names."""
    return next((refusal for refusal in refusals if refusal.kind == "rewritten"), None)


def commands_to_warn(
    refusals: Iterable[HarnessRefusal], warned: Collection[str]
) -> tuple[str, ...]:
    """The commands denied as asked that the run hasn't warned about yet, each once, in order."""
    fresh = (r.asked for r in refusals if r.kind == "denied" and r.asked not in warned)
    return tuple(dict.fromkeys(fresh))
