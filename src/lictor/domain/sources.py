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
    if not roots:
        raise ConfigError(no_roots_message(workspace))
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


# `{source}` in the configuration (ADR-0027, point 2).

SOURCE_PLACEHOLDER = "{source}"
SOURCES_VARIABLE = "LICTOR_SOURCES"
_WORD = re.compile(r"\S*\{source\}\S*")
_TRAILING = re.compile(r"[.,;:]+$")


def sources_value(roots: Sequence[str]) -> str:
    """`LICTOR_SOURCES`: the roots, relative to the project, joined by `:` on every platform."""
    return ":".join(roots)


def expand_command(command: str, roots: Sequence[str]) -> str:
    """Each word with `{source}` once per root, the copies separated by a space."""
    return _WORD.sub(
        lambda word: " ".join(word.group().replace(SOURCE_PLACEHOLDER, r) for r in roots),
        command,
    )


def expand_paths(paths: Sequence[str], roots: Sequence[str]) -> list[str]:
    """Each path with `{source}` once per root, in order and without repeating one."""
    expanded: list[str] = []
    for path in paths:
        copies = (
            [path.replace(SOURCE_PLACEHOLDER, r) for r in roots]
            if SOURCE_PLACEHOLDER in path
            else [path]
        )
        expanded.extend(copy for copy in copies if copy not in expanded)
    return expanded


def expand_text(text: str, roots: Sequence[str]) -> str:
    """Each word with `{source}` once per root, joined by `, `, its final punctuation once."""

    def _list(word: re.Match[str]) -> str:
        found = _TRAILING.search(word.group())
        body = word.group()[: found.start()] if found else word.group()
        tail = found.group() if found else ""
        return ", ".join(body.replace(SOURCE_PLACEHOLDER, r) for r in roots) + tail

    return _WORD.sub(_list, text)


def no_roots_message(workspace: str) -> str:
    return (
        f"Ningún miembro del workspace de {workspace} tiene código en src/, así que no hay nada "
        "que verificar: confirma el primer fichero del paquete de un miembro "
        "(<miembro>/src/<paquete>/__init__.py)"
    )


def placeholder_message(where: str, allowed: bool) -> str:
    """Why `{source}` can't be where it was written."""
    if not allowed:
        return (
            f"{where} usa {SOURCE_PLACEHOLDER}, y el perfil no resuelve raíces del código: "
            "escribe las rutas tal cual"
        )
    return (
        f"{where} usa {SOURCE_PLACEHOLDER}, que solo se expande en las órdenes de los controles "
        "y de la aceptación, en paths (writable, protected, generated), en code_paths, en hints "
        "y en el texto de scoped_hints"
    )


# What `doctor` and a new run say of the roots (ADR-0027, point 8).

SOURCES_CHECK = "Raíces del código"
_REQUIREMENT_NAME = re.compile(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


@dataclass(frozen=True)
class TopModule:
    """A module or package at the top of a root; a namespace one has no `__init__.py`."""

    name: str
    namespace: bool = False


@dataclass(frozen=True)
class Member:
    """A member of a workspace as its project file names it, with what it depends on."""

    folder: str
    name: str
    requires: tuple[str, ...] = ()


@dataclass(frozen=True)
class SourcesFacts:
    """What the disk says of the roots now, outside the fingerprint: it changes as code is written.

    `modules` gives each root's top modules; `flat` the members without a root whose code is at
    their top; `root_requires` what a root that is a project depends on (None for a virtual one),
    and `members` each member's name and requirements, to tell which ones it reaches.
    """

    sources: Sources
    modules: Mapping[str, tuple[TopModule, ...]]
    flat: tuple[str, ...] = ()
    root_requires: tuple[str, ...] | None = None
    members: tuple[Member, ...] = ()


def normalized_name(name: str) -> str:
    """A distribution's name as PEP 503 compares it."""
    return re.sub(r"[-_.]+", "-", name).lower()


def requirement_name(requirement: str) -> str | None:
    """The name a PEP 508 requirement installs, whatever its extras, version or markers."""
    found = _REQUIREMENT_NAME.match(requirement)
    return normalized_name(found.group(1)) if found else None


def unreached_members(root_requires: Sequence[str], members: Sequence[Member]) -> tuple[str, ...]:
    """The members a root that is a project doesn't reach through its dependencies.

    Outside Lictor its tool installs only what the root reaches, so verification would import
    code the agent's copy and the person's machine can't.
    """
    by_name = {normalized_name(member.name): member for member in members}
    reached: set[str] = set()
    pending = [requirement_name(r) for r in root_requires]
    while pending:
        name = pending.pop()
        if name is None or name in reached or name not in by_name:
            continue
        reached.add(name)
        pending.extend(requirement_name(r) for r in by_name[name].requires)
    return tuple(m.folder for m in members if normalized_name(m.name) not in reached)


def shared_modules(modules: Mapping[str, Sequence[TopModule]]) -> list[tuple[str, list[str]]]:
    """Top modules more than one root has, each with its roots, unless a namespace in all."""
    holders: dict[str, list[TopModule]] = {}
    roots: dict[str, list[str]] = {}
    for root, found in modules.items():
        for module in found:
            holders.setdefault(module.name, []).append(module)
            roots.setdefault(module.name, []).append(root)
    return [
        (name, roots[name])
        for name in sorted(holders)
        if len(holders[name]) > 1 and not all(m.namespace for m in holders[name])
    ]


def sources_check(facts: SourcesFacts) -> tuple[str, tuple[str, ...], tuple[str, ...]]:
    """«Raíces del código»: the detail of a ✓, the warnings, and what stops a run."""
    sources = facts.sources
    detail = f"{', '.join(sources.paths)} (del workspace de {sources.workspace})"
    warnings = tuple(
        _without_root(owner) for owner in sources.without_root if owner not in facts.flat
    )
    problems = [
        f"{member} tiene código fuera de src/ y ninguna raíz: Lictor no puede poner su carpeta en "
        f"el path sin poner también su {sources.workspace} y sus tests. Mueve su código a "
        f"{member}/src/<paquete>/"
        for member in facts.flat
    ]
    problems.extend(
        f"{name} está en varias raíces ({', '.join(where)}): en el path, la primera esconde a las "
        "demás. Cambia el nombre de uno, o hazlo un paquete de espacio de nombres (sin "
        "__init__.py) en todas"
        for name, where in shared_modules(facts.modules)
    )
    if facts.root_requires is not None:
        problems.extend(
            f"La raíz es un proyecto y no depende de {member}: fuera de Lictor no se instala, y la "
            "verificación vería código que nadie más puede importar. Añádelo a sus dependencias "
            f"({{ workspace = true }}), o haz la raíz virtual (sin [project])"
            for member in unreached_members(facts.root_requires, facts.members)
        )
    return detail, warnings, tuple(problems)


def _without_root(owner: str) -> str:
    if owner == PROJECT_OWNER:
        return "La raíz es un proyecto sin código en src/: no tiene raíz hasta que lo tenga."
    return (
        f"{owner} no tiene código en src/, así que no tiene raíz: confirma el primer fichero de su "
        f"paquete ({owner}/src/<paquete>/__init__.py) para que el agente escriba ahí."
    )
