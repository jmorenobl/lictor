"""What guards the run while untrusted code runs (ADR-0001): its state and its repository,
held in memory and restored, with what changed named."""

from collections.abc import Sequence
from pathlib import Path

from lictor.application.ports import Vcs
from lictor.application.run_files import relative_to_project
from lictor.domain.model import RepoPin

STATE_TAMPERED = "El estado de la ejecución fue modificado indebidamente"


class IntegritySnapshot:
    """ADR-0001: state files and repository, held in memory while untrusted code runs.

    What changed is restored and listed in `changes`. SQLite keeps recent writes in `-wal`, so the
    checkpoint is both files. `-shm` is only an index over them, moved by anyone who merely reads
    the database, so it doesn't count as a change and only returns along with the data.
    """

    MONITORED_LICTOR_FILES = (
        "seal.json",
        "checkpoints.sqlite",
        "checkpoints.sqlite-wal",
        "journal.jsonl",
        "verify_env.json",
        "current_run",
        "fake_executor.json",
    )
    WAL_INDEX = "checkpoints.sqlite-shm"

    def __init__(
        self, lictor_dir: Path, project_root: Path | None = None, vcs: Vcs | None = None
    ) -> None:
        self.lictor_dir = lictor_dir
        self.project_root = project_root if project_root is not None else lictor_dir.parent
        self.vcs = vcs
        self.snapshots: dict[Path, bytes | None] = {}
        self.pin: RepoPin | None = None
        self.changes: list[str] = []
        self.take()

    def _monitored_paths(self) -> list[Path]:
        paths = [self.lictor_dir / name for name in self.MONITORED_LICTOR_FILES]
        paths.append(self.project_root / "lictor.json")
        paths.append(self.lictor_dir / "lictor.json")
        return paths

    def take(self) -> None:
        for target in [*self._monitored_paths(), self.lictor_dir / self.WAL_INDEX]:
            self.snapshots[target] = target.read_bytes() if target.is_file() else None
        self.pin = self.vcs.pin() if self.vcs is not None else None

    def _restore_file(self, target: Path) -> bool:
        """Bring a file back to what it held and tell whether it had changed."""
        initial_bytes = self.snapshots[target]
        if initial_bytes is None:
            if not target.exists():
                return False
            target.unlink(missing_ok=True)
            return True
        if target.is_file() and target.read_bytes() == initial_bytes:
            return False
        target.write_bytes(initial_bytes)
        return True

    def verify_and_restore(self) -> bool:
        """Check if anything monitored changed. If so, restore it and return False."""
        changed = [path for path in self._monitored_paths() if self._restore_file(path)]
        if changed:
            self._restore_file(self.lictor_dir / self.WAL_INDEX)
        self.changes = [relative_to_project(path, self.project_root) for path in changed]
        if self.vcs is not None and self.pin is not None:
            self.changes.extend(self.vcs.restore(self.pin))
        return not self.changes


def describe_tampering(changes: Sequence[str]) -> str:
    """Name what was restored: the agent reads it, and so does whoever audits the run."""
    return f"{STATE_TAMPERED}: {', '.join(changes)}. Se ha restaurado."
