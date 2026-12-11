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
    Candidate,
    Sources,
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
