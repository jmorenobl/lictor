"""The tree each command of a verification clone starts from (0.38.2, H3 of P7).

Every command of a verification (each control with a command, a second run by its budget, the
acceptance) starts from the tree that was there before the first one: what the previous command
left and the commit doesn't have is removed, and a versioned file it changed comes back. The order
of the controls stays the person's; only what one leaves for the next goes.

Nothing in the clone is trusted to say what changed: the previous command wrote where it liked,
its `.git` included. A pass over the file system compares each entry with the base, by `lstat`
and never following a link. A file or link is the same when its mode, size, inode and `ctime`
are; one whose `ctime` wasn't strictly older than the base's own instant (read from the file
system, as git's «racily clean») is compared by content too. A directory is compared by type and
permissions only: its own `ctime` moves with every entry made and removed inside it. What has to
come back is copied from a fresh export of the same commit (`Vcs.export_tree`, from the
project's repository, never from the clone's `.git`), so what is restored is what was exported.

The clone's `.git` follows the same rule: what isn't an object comes back by its bytes, kept in
memory; an object of the base that changed or went missing replaces the whole `.git` with the
fresh export's; anything new goes. A restore that can't be done stops the verification as one
that couldn't run (`CloneRestoreError`, exit 40), never as a verdict.
"""

import contextlib
import hashlib
import os
import shutil
import stat
import subprocess
import tempfile
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

from lictor.application.ports import Vcs
from lictor.application.run_files import remove_tree, verification_tree
from lictor.domain.controls import ACCEPTANCE_ID
from lictor.domain.errors import CloneRestoreError
from lictor.domain.results import AcceptanceRun, CommandEntry, ControlEntry, Executed, Leftovers

GIT_DIR = ".git"
_OBJECTS = f"{GIT_DIR}/objects"


@dataclass(frozen=True)
class ExportedClone:
    """A clean clone of a commit, and which commit: they travel together, so whoever runs
    commands in it can bring it back to that commit between them."""

    tree: Path
    rev: str


@contextlib.contextmanager
def verification_clone(vcs: Vcs, rev: str, project_root: Path) -> Iterator[ExportedClone]:
    """Yield a clean clone of `rev`, outside the project, with its commit; gone afterwards.

    A name (`HEAD`, a branch) is resolved once, here: the clone is exported from that commit and
    carries it, so what a restore brings back comes from the commit the clone was made from even
    if the name moves meanwhile."""
    sha = vcs.resolve_commit(rev)
    if sha is None:
        raise CloneRestoreError(
            f"{rev} no nombra un commit del repositorio: no hay clon que verificar"
        )
    with verification_tree(vcs, sha, project_root) as tree:
        yield ExportedClone(tree, sha)


@dataclass(frozen=True)
class _Entry:
    """What the base keeps of one path: its `lstat`, its content when its time can't tell, and
    the bytes of what in `.git` isn't an object."""

    mode: int
    size: int
    ino: int
    ctime_ns: int
    digest: bytes | None = None
    data: bytes | None = None

    @property
    def is_dir(self) -> bool:
        return stat.S_ISDIR(self.mode)


def _in_git(rel: str) -> bool:
    return rel == GIT_DIR or rel.startswith(f"{GIT_DIR}/")


def _is_object(rel: str) -> bool:
    return rel == _OBJECTS or rel.startswith(f"{_OBJECTS}/")


def _kept_bytes(rel: str) -> bool:
    """What of the clone's `.git` comes back by its bytes: all of it but its objects."""
    return rel.startswith(f"{GIT_DIR}/") and not _is_object(rel)


def _lstat(path: str | Path) -> os.stat_result:
    """A path's own `lstat`, never following a link: every comparison goes through here."""
    return os.lstat(path)


def _content(path: Path, mode: int) -> bytes:
    """What a link points to, or a regular file's bytes; nothing of anything else."""
    if stat.S_ISLNK(mode):
        return os.fsencode(os.readlink(path))
    if stat.S_ISREG(mode):
        return path.read_bytes()
    return b""


def _digest(path: Path, mode: int) -> bytes:
    return hashlib.sha256(_content(path, mode)).digest()


def _scan(root: Path) -> dict[str, os.stat_result]:
    """Every path under `root`, by its `lstat`; one gone while it is read is left out."""
    found: dict[str, os.stat_result] = {}
    pending = [""]
    while pending:
        rel = pending.pop()
        with contextlib.suppress(FileNotFoundError), os.scandir(root / rel) as entries:
            for entry in entries:
                child = f"{rel}/{entry.name}" if rel else entry.name
                with contextlib.suppress(FileNotFoundError):
                    info = _lstat(entry.path)
                    found[child] = info
                    if stat.S_ISDIR(info.st_mode):
                        pending.append(child)
    return found


def _instant(near: Path) -> int:
    """Now, as the file system that holds `near` tells it: the `ctime` of a new file beside it."""
    fd, witness = tempfile.mkstemp(dir=near)
    try:
        return os.fstat(fd).st_ctime_ns
    finally:
        os.close(fd)
        os.unlink(witness)


@dataclass
class _Base:
    """The tree before the first command: every entry, and the instant it was taken."""

    tree: Path
    entries: dict[str, _Entry] = field(default_factory=dict)

    def take(self) -> None:
        scanned = _scan(self.tree)
        instant = _instant(self.tree.parent)
        self.entries = {rel: self.entry_of(rel, info, instant) for rel, info in scanned.items()}

    def retake(self, rel: str) -> None:
        """Take a path again after it came back: new inode and `ctime`, compared by content."""
        self.entries[rel] = self.entry_of(rel, _lstat(self.tree / rel), None)

    def retake_git(self) -> None:
        """Take the whole `.git` again, after it came from the export."""
        for rel in [r for r in self.entries if _in_git(r)]:
            del self.entries[rel]
        self.retake(GIT_DIR)
        for rel, info in _scan(self.tree / GIT_DIR).items():
            self.entries[f"{GIT_DIR}/{rel}"] = self.entry_of(f"{GIT_DIR}/{rel}", info, None)

    def entry_of(self, rel: str, info: os.stat_result, instant: int | None) -> _Entry:
        """A path's entry: by content too if its `ctime` isn't older than `instant` (None:
        always); by its bytes if it is of `.git` and isn't an object."""
        path = self.tree / rel
        mode = info.st_mode
        if _kept_bytes(rel):
            data = b"" if stat.S_ISDIR(mode) else _content(path, mode)
            return _Entry(mode, info.st_size, info.st_ino, info.st_ctime_ns, None, data)
        racy = not stat.S_ISDIR(mode) and (instant is None or info.st_ctime_ns >= instant)
        digest = _digest(path, mode) if racy else None
        return _Entry(mode, info.st_size, info.st_ino, info.st_ctime_ns, digest)


def _changed(path: Path, info: os.stat_result, base: _Entry, kept: bool) -> bool:
    """Whether a path the base has differs from it: type and permissions for a directory."""
    if stat.S_IFMT(info.st_mode) != stat.S_IFMT(base.mode):
        return True
    if base.is_dir:
        return stat.S_IMODE(info.st_mode) != stat.S_IMODE(base.mode)
    if kept:
        return info.st_mode != base.mode or _content(path, info.st_mode) != base.data
    current = (info.st_mode, info.st_size, info.st_ino, info.st_ctime_ns)
    if current != (base.mode, base.size, base.ino, base.ctime_ns):
        return True
    return base.digest is not None and _digest(path, info.st_mode) != base.digest


def _sorted_damage(damaged: list[str]) -> tuple[list[str], list[str], bool]:
    """What of `.git` comes back by bytes, what of the worktree from the export, and whether an
    object changed: then the whole `.git` comes from the export and none of it by bytes."""
    objects = any(_is_object(rel) for rel in damaged)
    if objects:
        damaged = [rel for rel in damaged if not _in_git(rel)]
    kept = [rel for rel in damaged if _kept_bytes(rel)]
    worktree = [rel for rel in damaged if rel != GIT_DIR and not _kept_bytes(rel)]
    return kept, worktree, objects


def _remove(path: Path, info: os.stat_result) -> None:
    """Remove what a command left, never following a link: a directory with `remove_tree`,
    anything else (a file, a link even to a directory, a socket, a pipe) with `unlink`."""
    if stat.S_ISDIR(info.st_mode):
        remove_tree(path)
        return
    try:
        os.unlink(path)
    except FileNotFoundError:
        return
    except OSError as err:
        raise CloneRestoreError(_cannot(path, "quitar", err)) from err


def _cannot(path: Path, what: str, err: OSError) -> str:
    return (
        f"no se ha podido {what} {path} ({err.strerror or err}) para que la orden siguiente "
        "arranque del commit: lo verificado ya no sería el commit, así que no se verifica"
    )


@dataclass
class _Found:
    """What one pass found: what is new, and which entries of the base differ or are gone."""

    new: list[str] = field(default_factory=list)
    damaged: list[str] = field(default_factory=list)
    seen: set[str] = field(default_factory=set)


class CleanTurns:
    """The tree each command of one verification clone starts from.

    `ran(owner)` after a command; `before()` before the next one, and wherever a command may
    follow (it does nothing if no command ran since the last time). What a restore removes or
    brings back is kept by the owner of the command that left it (`left`), the next command's
    services' included: what appeared while it ran.
    """

    def __init__(self, vcs: Vcs, clone: ExportedClone) -> None:
        self.vcs = vcs
        self.clone = clone
        self._base = _Base(clone.tree)
        try:
            self._base.take()
        except OSError as err:
            raise CloneRestoreError(_cannot(clone.tree, "leer", err)) from err
        self._owner: str | None = None
        self.left: dict[str, Leftovers] = {}

    def ran(self, owner: str) -> None:
        """A command of `owner` ran in the clone."""
        self._owner = owner

    def before(self) -> None:
        """Bring the clone back to its base if a command ran since the last time.

        Only a restore that finished makes the clone clean: after one that failed, the next call
        tries again, and never lets a command run on what is left half done."""
        owner = self._owner
        if owner is None:
            return
        try:
            found = self._restore()
        except OSError as err:
            raise CloneRestoreError(_cannot(self.clone.tree, "devolver", err)) from err
        self._owner = None
        if found.left_behind or found.restored:
            self.left[owner] = self.left.get(owner, Leftovers()).merged(found)

    def told(self, entries: Sequence[ControlEntry]) -> tuple[ControlEntry, ...]:
        """The entries, each command's with what it left."""
        return tuple(self._told(entry) for entry in entries)

    def told_acceptance(self, acceptance: AcceptanceRun | None) -> AcceptanceRun | None:
        """The acceptance, with what its first run left for its second."""
        left = self.left.get(ACCEPTANCE_ID)
        if acceptance is None or left is None:
            return acceptance
        return replace(acceptance, ran=replace(acceptance.ran, left=left))

    def _told(self, entry: ControlEntry) -> ControlEntry:
        left = self.left.get(entry.control.id)
        if left is None or not isinstance(entry, CommandEntry):
            return entry
        if not isinstance(entry.outcome, Executed):
            return entry
        ran = replace(entry.outcome.ran, left=left)
        return replace(entry, outcome=replace(entry.outcome, ran=ran))

    def _restore(self) -> Leftovers:
        tree = self.clone.tree
        found = _Found()
        self._pass(tree, "", found)
        missing = [rel for rel in self._base.entries if rel not in found.seen]
        damaged = sorted(set(found.damaged) | set(missing))
        restored: list[str] = []
        if damaged:
            restored = self._bring_back(damaged)
        return Leftovers(left_behind=tuple(sorted(found.new)), restored=tuple(restored))

    def _pass(self, tree: Path, rel: str, found: _Found) -> None:
        """Walk one directory of the base: remove what is new, note what differs, and give a
        directory its permissions back before going down it."""
        try:
            entries = list(os.scandir(tree / rel))
        except FileNotFoundError:
            return
        except OSError as err:
            raise CloneRestoreError(_cannot(tree / rel, "leer", err)) from err
        for entry in entries:
            child = f"{rel}/{entry.name}" if rel else entry.name
            self._visit(tree, child, found)

    def _visit(self, tree: Path, rel: str, found: _Found) -> None:
        path = tree / rel
        try:
            info = _lstat(path)
        except FileNotFoundError:
            return
        base = self._base.entries.get(rel)
        if base is None:
            _remove(path, info)
            found.new.append(f"{rel}/" if stat.S_ISDIR(info.st_mode) else rel)
            return
        found.seen.add(rel)
        if not _changed(path, info, base, _kept_bytes(rel)):
            if base.is_dir:
                self._pass(tree, rel, found)
            return
        if base.is_dir and stat.S_ISDIR(info.st_mode):
            _chmod(path, stat.S_IMODE(base.mode))
            self._pass(tree, rel, found)
            return
        if stat.S_IFMT(info.st_mode) != stat.S_IFMT(base.mode):
            _remove(path, info)
        found.damaged.append(rel)

    def _bring_back(self, damaged: list[str]) -> list[str]:
        """Bring back what differs or is gone from a fresh export of the same commit: by bytes
        for what of `.git` isn't an object, the whole `.git` if an object changed; the names of
        the versioned files and links that came back."""
        kept, worktree, objects = _sorted_damage(damaged)
        for rel in kept:
            self._write_kept(rel)
        if worktree or objects:
            self._from_export(worktree, objects)
        return [rel for rel in worktree if not self._base.entries[rel].is_dir]

    def _from_export(self, worktree: list[str], objects: bool) -> None:
        """Bring back from one fresh export the worktree entries, and the whole `.git` too
        when an object changed."""
        with tempfile.TemporaryDirectory(dir=self.clone.tree.parent) as tmp:
            fresh = Path(tmp) / "tree"
            self._export(fresh)
            if objects:
                self._replace_git(fresh)
            for rel in worktree:
                self._copy(fresh, rel)

    def _export(self, fresh: Path) -> None:
        try:
            self.vcs.export_tree(self.clone.rev, fresh)
        except (OSError, subprocess.SubprocessError) as err:
            raise CloneRestoreError(
                f"no se ha podido exportar {self.clone.rev} para devolver lo que cambió una orden "
                f"({err}): lo verificado ya no sería el commit, así que no se verifica"
            ) from err

    def _write_kept(self, rel: str) -> None:
        """Put back a path of `.git` that isn't an object, from the bytes the base kept."""
        base = self._base.entries[rel]
        path = self.clone.tree / rel
        try:
            if base.is_dir:
                path.mkdir(parents=True, exist_ok=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(path)
                if stat.S_ISLNK(base.mode):
                    os.symlink(os.fsdecode(base.data or b""), path)
                    return
                path.write_bytes(base.data or b"")
            os.chmod(path, stat.S_IMODE(base.mode))
        except OSError as err:
            raise CloneRestoreError(_cannot(path, "devolver", err)) from err
        self._base.retake(rel)

    def _replace_git(self, fresh: Path) -> None:
        """An object of the base changed or went missing: the whole `.git` comes from the export."""
        target = self.clone.tree / GIT_DIR
        if os.path.lexists(target):
            _remove(target, _lstat(target))
        try:
            shutil.copytree(fresh / GIT_DIR, target, symlinks=True)
        except OSError as err:
            raise CloneRestoreError(_cannot(target, "devolver", err)) from err
        self._base.retake_git()

    def _copy(self, fresh: Path, rel: str) -> None:
        """Put back one entry of the base from the export: bytes and mode, or where a link
        points; a path the commit doesn't have can't come back."""
        source, target = fresh / rel, self.clone.tree / rel
        try:
            info = _lstat(source)
        except FileNotFoundError:
            raise CloneRestoreError(
                f"{rel} cambió o desapareció del clon y no está en el commit, así que no se puede "
                "devolver: lo verificado ya no sería el commit, así que no se verifica"
            ) from None
        try:
            if os.path.lexists(target):
                _remove(target, _lstat(target))
            target.parent.mkdir(parents=True, exist_ok=True)
            if stat.S_ISDIR(info.st_mode):
                target.mkdir()
            elif stat.S_ISLNK(info.st_mode):
                os.symlink(os.readlink(source), target)
            else:
                shutil.copyfile(source, target, follow_symlinks=False)
            if not stat.S_ISLNK(info.st_mode):
                os.chmod(target, stat.S_IMODE(info.st_mode))
        except OSError as err:
            raise CloneRestoreError(_cannot(target, "devolver", err)) from err
        self._base.retake(rel)


def _chmod(path: Path, mode: int) -> None:
    try:
        os.chmod(path, mode)
    except OSError as err:
        raise CloneRestoreError(_cannot(path, "devolver los permisos de", err)) from err
