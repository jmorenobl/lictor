"""A project's code roots, resolved from its workspace (ADR-0027, point 1).

Without a workspace a project has one root, the profile's (`src`), whether or not it exists yet.
With one, each member the workspace names has its root, `<member>/src`, if that folder holds a
file: a command over a root that doesn't exist fails, and git keeps no empty folder, so a root
that exists in the checkout but not in the run's worktree would pass `doctor` and fail the run.

The members are matched as the workspace's tool matches them: each pattern folder by folder, a
`*` standing for one name (a dot-folder included), no brace expansion, and `./x` and `x/` the
same as `x`. A matched folder without the project file is skipped if it is hidden or holds no
file, and refused otherwise, as the tool refuses it. What this module needs of the disk comes in
as `Candidate`s: the adapter reads, this decides.
"""

import fnmatch
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from lictor.domain.errors import ConfigError

# What a root may hold: it is written unquoted in commands and joined by `:` in a variable.
_ROOT_CHARS = re.compile(r"[A-Za-z0-9._/-]+")
PROJECT_OWNER = "."


@dataclass(frozen=True)
class WorkspaceTable:
    """The members a workspace names, as patterns, and those it leaves out."""

    members: tuple[str, ...]
    exclude: tuple[str, ...] = ()


@dataclass(frozen=True)
class Candidate:
    """A folder a member pattern can reach, with what the resolution needs to know of it.

    `path` is relative to the project, with `/` and no trailing one. `has_files` is whether it
    holds any file at any depth; `has_src` whether its `src/` does; `has_workspace` whether its
    project file declares a workspace of its own.
    """

    path: str
    has_file: bool
    has_src: bool = False
    has_files: bool = False
    has_workspace: bool = False


@dataclass(frozen=True)
class WorkspaceRoot:
    """The folder that declares the workspace: its file, the profile's root, and what it holds."""

    file: str
    root: str
    is_project: bool
    has_src: bool


@dataclass(frozen=True)
class Root:
    """A code root and the folder that owns it: a member's, or `.` for the project's own."""

    path: str
    owner: str


@dataclass(frozen=True)
class Sources:
    """The resolved roots, in order, and the members left without one.

    `workspace` is the file the workspace was read from, or None for a project without one.
    """

    roots: tuple[Root, ...]
    without_root: tuple[str, ...] = ()
    workspace: str | None = None

    @property
    def paths(self) -> tuple[str, ...]:
        return tuple(root.path for root in self.roots)


def single_root(root: str) -> Sources:
    """A project without a workspace: the profile's root, owned by the project."""
    return Sources(roots=(Root(root, PROJECT_OWNER),))


def workspace_table(table: object, where: str) -> WorkspaceTable:
    """The workspace table as read from the project file, or ConfigError naming what is wrong."""
    if not isinstance(table, Mapping):
        raise ConfigError(f"{where} debe ser una tabla")
    # Any other key is the tool's own and decides no member.
    return WorkspaceTable(
        members=_patterns(table.get("members", []), f"{where}.members"),
        exclude=_patterns(table.get("exclude", []), f"{where}.exclude"),
    )


def _patterns(value: object, where: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ConfigError(f"{where} debe ser una lista de textos")
    return tuple(_normalized(pattern, where) for pattern in value)


def _normalized(pattern: str, where: str) -> str:
    """`./x` and `x/` are `x`; a pattern outside the project, or with `**`, is refused."""
    parts = [part for part in pattern.split("/") if part not in ("", ".")]
    if pattern.startswith("/") or ".." in parts:
        raise ConfigError(
            f"{where}: {pattern!r} sale del proyecto, y Lictor solo verifica lo que hay en él"
        )
    if any("**" in part for part in parts):
        raise ConfigError(
            f"{where}: {pattern!r} usa **; nombra cada nivel de carpetas, con * para uno"
        )
    return "/".join(parts)


def member_depths(table: WorkspaceTable) -> int:
    """How deep the folders a pattern can name lie: what the adapter must list."""
    return max((len(pattern.split("/")) for pattern in table.members if pattern), default=0)


def _matches(path: str, pattern: str) -> bool:
    parts, names = path.split("/"), pattern.split("/")
    return len(parts) == len(names) and all(
        fnmatch.fnmatchcase(part, name) for part, name in zip(parts, names, strict=True)
    )


def resolve_sources(
    table: WorkspaceTable, candidates: Sequence[Candidate], project: WorkspaceRoot
) -> Sources:
    """The roots of a workspace: the project's own first, then each member's, sorted by path."""
    root, workspace = project.root, project.file
    roots: list[Root] = []
    without: list[str] = []
    if project.is_project:
        if project.has_src:
            roots.append(Root(root, PROJECT_OWNER))
        else:
            without.append(PROJECT_OWNER)
    for candidate in sorted(candidates, key=lambda c: c.path):
        if not is_member(candidate.path, table):
            continue
        if not candidate.has_file:
            _check_skipped(candidate, workspace)
            continue
        if candidate.has_workspace:
            raise ConfigError(
                f"{candidate.path} declara un workspace propio dentro del de {workspace}, y los "
                "workspaces anidados no se admiten: quita su tabla, o sácalo de members"
            )
        if candidate.has_src:
            roots.append(Root(f"{candidate.path}/{root}", candidate.path))
        else:
            without.append(candidate.path)
    for found in roots:
        _check_root(found.path, workspace)
    return Sources(roots=tuple(roots), without_root=tuple(without), workspace=workspace)


def is_member(path: str, table: WorkspaceTable) -> bool:
    """Whether a folder is one the workspace names and doesn't leave out."""
    return any(_matches(path, p) for p in table.members) and not any(
        _matches(path, p) for p in table.exclude
    )


def _check_skipped(candidate: Candidate, workspace: str) -> None:
    """A matched folder without the project file is skipped only if hidden or empty."""
    hidden = candidate.path.rsplit("/", 1)[-1].startswith(".")
    if candidate.has_files and not hidden:
        raise ConfigError(
            f"{candidate.path} casa con members de {workspace} y tiene ficheros, pero no "
            f"{workspace.rsplit('/', 1)[-1]}: el gestor del workspace lo rechaza. Añádele uno, o "
            "sácalo con exclude"
        )


def _check_root(path: str, workspace: str) -> None:
    if not _ROOT_CHARS.fullmatch(path):
        raise ConfigError(
            f"La raíz {path!r} del workspace de {workspace} tiene caracteres que Lictor no puede "
            "escribir sin comillas en una orden: usa solo letras, cifras, '.', '_', '-' y '/'"
        )
