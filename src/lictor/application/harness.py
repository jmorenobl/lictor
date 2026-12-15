"""The paths of the agent's harness a run protects, and the person's local files it brings
(0.37.0, P3).

The closure (`HarnessClosure`) is a function of HEAD: what the files under the backend's roots
name, and what the local files that reach the copy name (C6). It is computed when the run's
preconditions are checked, at each start and resume, and kept for the process; HEAD only moves
with Lictor's commits, which can't touch those paths.

The local files (`LocalHarness`) are read again at every call, from the run's worktree first and
then from the main checkout: the person may change their own settings during a long run, and
that is theirs. They never reach a candidate: the copy's captures skip them.
"""

import hashlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from lictor.application.ports import Executor, Vcs
from lictor.domain.harness_paths import HarnessPaths, LocalCandidate, choose_local
from lictor.domain.rules import forbidden_paths, path_within


@dataclass(frozen=True)
class LocalFile:
    """A local file of the person's harness, as a call's copy gets it."""

    path: str
    data: bytes

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()


@dataclass(frozen=True)
class LocalHarnessFiles:
    """The local files a call's copy gets, and those left out with their reason."""

    files: tuple[LocalFile, ...] = ()
    omitted: tuple[tuple[str, str], ...] = ()

    @property
    def paths(self) -> tuple[str, ...]:
        return tuple(local.path for local in self.files)

    @property
    def shas(self) -> tuple[tuple[str, str], ...]:
        """Each file's path with its sha256, as the harness's declaration keeps them."""
        return tuple((local.path, local.sha256) for local in self.files)

    def text(self, path: str) -> str | None:
        """A local file's text, or None if it isn't one of them or doesn't decode."""
        for local in self.files:
            if local.path == path:
                try:
                    return local.data.decode("utf-8")
                except UnicodeDecodeError:
                    return None
        return None

    def changed_in(self, workspace: Path) -> tuple[str, ...]:
        """The local files a call changed or removed in its copy: lost with it, and told."""
        changed: list[str] = []
        for local in self.files:
            target = workspace / local.path
            now = target.read_bytes() if target.is_file() and not target.is_symlink() else None
            if now != local.data:
                changed.append(local.path)
        return tuple(changed)


NO_LOCAL_FILES = LocalHarnessFiles()


@dataclass(frozen=True)
class LocalHarness:
    """Where the person's local files of the harness are, and which the backend loads.

    `sources` are the checkouts they are read from, in order: the run's worktree, then the main
    checkout (C1). `patterns` are the backend's (`Executor.harness_local`), `roots` its roots.
    """

    vcs: Vcs
    patterns: tuple[str, ...]
    roots: tuple[str, ...]
    sources: tuple[Path, ...]

    def read(self) -> LocalHarnessFiles:
        """The local files a copy gets now: those HEAD doesn't hold, within their limits."""
        if not self.patterns:
            return NO_LOCAL_FILES
        found: dict[str, Path] = {}
        for source in dict.fromkeys(self.sources):
            for path in self.vcs.ignored_files(source, self.patterns):
                found.setdefault(path, source / path)
        head = {entry.path for entry in self.vcs.tree_entries("HEAD")}
        candidates = [_candidate(path, file) for path, file in found.items()]
        choice = choose_local(candidates, self.patterns, self.roots, head)
        files: list[LocalFile] = []
        omitted = list(choice.omitted)
        for path in choice.brought:
            try:
                files.append(LocalFile(path, found[path].read_bytes()))
            except OSError as exc:
                omitted.append((path, f"no se puede leer: {exc.strerror or exc}"))
        return LocalHarnessFiles(tuple(files), tuple(sorted(omitted)))


def _candidate(path: str, file: Path) -> LocalCandidate:
    link = file.is_symlink()
    try:
        size = 0 if link else file.stat().st_size
    except OSError:
        size = 0
    return LocalCandidate(path, size, link=link or not file.is_file())


@dataclass
class HarnessClosure:
    """The harness's paths of the run, computed from HEAD and kept for the process.

    `refresh` computes them, as a run's preconditions do at each start and resume; `paths` gives
    those computed, or computes them the first time.
    """

    vcs: Vcs
    executor: Executor
    local: LocalHarness | None = None
    _paths: HarnessPaths | None = field(default=None, init=False, repr=False)

    def refresh(self, local: LocalHarnessFiles | None = None) -> HarnessPaths:
        """Compute the paths from HEAD and from the local files given, or read now."""
        files = local if local is not None else self.local_files()
        held, read = self.reader(files)
        names = self.executor.harness_named((*held, *files.paths), read)
        roots = self.executor.harness_roots()
        named = names.named(roots)
        protected = sorted(
            path for path in held if forbidden_paths([path], roots) or path_within(path, named)
        )
        self._paths = HarnessPaths(
            roots=roots,
            named=named,
            files=tuple((path, _sha(self.vcs.read_bytes("HEAD", path))) for path in protected),
            local=files.shas,
            omitted=files.omitted,
        )
        return self._paths

    def paths(self) -> HarnessPaths:
        return self._paths if self._paths is not None else self.refresh()

    def named(self) -> tuple[str, ...]:
        """The exact paths the harness names, which no role may write."""
        return self.paths().named

    def local_files(self) -> LocalHarnessFiles:
        return self.local.read() if self.local is not None else NO_LOCAL_FILES

    def reader(
        self, local: LocalHarnessFiles
    ) -> tuple[tuple[str, ...], Callable[[str], str | None]]:
        """HEAD's files, and a reader of HEAD's files and of the local ones that reach the copy.

        A local file never shadows one of HEAD's (C1): HEAD's is read first.
        """
        held = tuple(entry.path for entry in self.vcs.tree_entries("HEAD") if entry.is_file)
        known = set(held)

        def read(path: str) -> str | None:
            return self.vcs.read_file("HEAD", path) if path in known else local.text(path)

        return held, read


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def harness_named(closure: HarnessClosure | None) -> Sequence[str]:
    """The paths a run's harness names, or none without a closure."""
    return closure.named() if closure is not None else ()
