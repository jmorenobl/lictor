"""Verification clones for tests that run commands without git (0.38.2).

A clone travels with its commit, and whoever runs commands in it brings it back to that commit
between them, from a fresh export: `ExportingVcs` exports by copying a directory that stands for
the commit, and fails if nothing should have come back.
"""

import shutil
from pathlib import Path

from lictor.application.clean_turns import ExportedClone


class ExportingVcs:
    """What a clone's restore needs of `Vcs`: the export of its commit, here a copy of `commit`.

    Without `commit`, an export is a test failure: nothing versioned should have changed.
    """

    def __init__(self, commit: Path | None = None) -> None:
        self.commit = commit
        self.exports: list[tuple[str, Path]] = []

    def export_tree(self, rev: str, dest: Path) -> None:
        self.exports.append((rev, dest))
        if self.commit is None:
            raise AssertionError(f"Nada versionado debía cambiar, y se exportó {rev}")
        shutil.copytree(self.commit, dest, symlinks=True)


NO_EXPORT = ExportingVcs()


def a_clone(tmp_path: Path, name: str = "clon") -> ExportedClone:
    """An empty clone of `HEAD` under `tmp_path`, apart from the project's own directory."""
    tree = tmp_path / f"verify-{name}" / "tree"
    tree.mkdir(parents=True, exist_ok=True)
    return ExportedClone(tree, "HEAD")
