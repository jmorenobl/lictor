"""Read a project's code roots from its files, without running anything (ADR-0027, point 1).

The profile says where the workspace is declared (`SourcesSpec`); this module reads that file and
lists the folders the member patterns name, and `lictor.domain.sources` decides.
"""

import os
import tomllib
from pathlib import Path

from lictor.adapters.config.models import SourcesSpec, WorkspaceSpec
from lictor.domain.errors import ConfigError
from lictor.domain.sources import (
    PROJECT_OWNER,
    Candidate,
    Member,
    Sources,
    SourcesFacts,
    TopModule,
    WorkspaceRoot,
    is_member,
    member_depths,
    resolve_sources,
    single_root,
    workspace_table,
)


def read_sources(spec: SourcesSpec, project_root: Path) -> Sources:
    """The roots of the project at `project_root`, as its profile resolves them."""
    workspace = spec.workspace
    if workspace is None:
        return single_root(spec.root)
    document = _toml(project_root / workspace.file, workspace.file)
    if document is None:
        return single_root(spec.root)
    found = _dotted(document, workspace.table)
    if found is None:
        return single_root(spec.root)
    table = workspace_table(found, f"[{workspace.table}] de {workspace.file}")
    candidates = [
        _candidate(project_root, path, spec.root, workspace)
        for path in _folders(project_root, member_depths(table))
        if is_member(path, table)
    ]
    project = WorkspaceRoot(
        file=workspace.file,
        root=spec.root,
        is_project=_dotted(document, workspace.project) is not None,
        has_src=_holds_a_file(project_root / spec.root),
    )
    return resolve_sources(table, candidates, project)


def _toml(path: Path, name: str) -> dict[str, object] | None:
    """The parsed file, None if there is none, or ConfigError if it can't be read."""
    if not path.is_file():
        return None
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        msg = f"No se pudo leer {name} para resolver las raíces del código: {exc}"
        raise ConfigError(msg) from exc


def _dotted(document: dict[str, object], key: str) -> object | None:
    node: object = document
    for part in key.split("."):
        if not isinstance(node, dict):
            return None
        node = node.get(part)
    return node


def _folders(project_root: Path, depth: int) -> list[str]:
    """Every folder down to `depth` levels, relative and with `/`, without following links."""
    found: list[str] = []
    level = [""]
    for _ in range(depth):
        below: list[str] = []
        for relative in level:
            try:
                entries = list(os.scandir(project_root / relative))
            except OSError:
                continue
            below.extend(
                f"{relative}/{entry.name}" if relative else entry.name
                for entry in entries
                if entry.is_dir(follow_symlinks=False)
            )
        found.extend(below)
        level = below
    return found


def _candidate(project_root: Path, path: str, root: str, workspace: WorkspaceSpec) -> Candidate:
    folder = project_root / path
    file = folder / workspace.file
    if not file.is_file():
        return Candidate(path=path, has_file=False, has_files=_holds_a_file(folder))
    document = _toml(file, f"{path}/{workspace.file}") or {}
    return Candidate(
        path=path,
        has_file=True,
        has_src=_holds_a_file(folder / root),
        has_workspace=_dotted(document, workspace.table) is not None,
    )


def _holds_a_file(folder: Path) -> bool:
    """Whether a folder holds a file at any depth: what git would keep of it."""
    if not folder.is_dir() or folder.is_symlink():
        return False
    return any(names for _, _, names in os.walk(folder))


def source_facts(sources: Sources, spec: SourcesSpec, project_root: Path) -> SourcesFacts:
    """What the disk says of the roots now: their modules, the flat members and who depends on
    whom, read from the project files without running anything (ADR-0027, point 8)."""
    modules = {root: _top_modules(project_root / root) for root in sources.paths}
    workspace = spec.workspace
    if sources.workspace is None or workspace is None:
        return SourcesFacts(sources=sources, modules=modules)
    document = _toml(project_root / workspace.file, workspace.file) or {}
    return SourcesFacts(
        sources=sources,
        modules=modules,
        flat=tuple(
            f
            for f in _members_of(sources)
            if f in sources.without_root and _is_flat(project_root / f)
        ),
        root_requires=_root_requires(document, workspace.project),
        members=tuple(_member(project_root, f, workspace) for f in _members_of(sources)),
    )


def _members_of(sources: Sources) -> list[str]:
    """Every member's folder, with a root or without one, sorted."""
    folders = {r.owner for r in sources.roots} | set(sources.without_root)
    return sorted(folder for folder in folders if folder != PROJECT_OWNER)


def _top_modules(root: Path) -> tuple[TopModule, ...]:
    """The modules and packages at the top of a root, as the survey counts them."""
    if not root.is_dir():
        return ()
    found: list[TopModule] = []
    for entry in sorted(root.iterdir()):
        if entry.name.startswith((".", "_")):
            continue
        if entry.is_dir() and any(entry.rglob("*.py")):
            found.append(TopModule(entry.name, namespace=not (entry / "__init__.py").exists()))
        elif entry.suffix == ".py":
            found.append(TopModule(entry.stem))
    return tuple(found)


def _is_flat(folder: Path) -> bool:
    """Whether a member keeps its code at its top: a module, or a package, right there."""
    if not folder.is_dir():
        return False
    return any(
        (entry.is_file() and entry.suffix == ".py")
        or (entry.is_dir() and (entry / "__init__.py").is_file())
        for entry in folder.iterdir()
    )


def _texts(value: object) -> tuple[str, ...]:
    return tuple(item for item in value if isinstance(item, str)) if isinstance(value, list) else ()


def _root_requires(document: dict[str, object], project: str) -> tuple[str, ...] | None:
    """What a root that is a project reaches: its dependencies and its `dev` group, the ones its
    tool syncs; None for a virtual root, which reaches every member."""
    if not isinstance(_dotted(document, project), dict):
        return None
    return (
        *_texts(_dotted(document, f"{project}.dependencies")),
        *_texts(_dotted(document, "dependency-groups.dev")),
    )


def _member(project_root: Path, folder: str, workspace: WorkspaceSpec) -> Member:
    document = _toml(project_root / folder / workspace.file, f"{folder}/{workspace.file}") or {}
    name = _dotted(document, f"{workspace.project}.name")
    return Member(
        folder=folder,
        name=name if isinstance(name, str) else folder,
        requires=_texts(_dotted(document, f"{workspace.project}.dependencies")),
    )
