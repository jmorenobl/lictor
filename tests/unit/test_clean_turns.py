"""Each command of a verification clone starts from its commit (0.38.2, H3 of P7).

With real git: the clone is exported as every verification exports it, and what a command leaves
is removed or brought back from a fresh export of the same commit, never from the clone's `.git`.
"""

import contextlib
import os
import shutil
import socket
import stat
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from lictor.adapters.vcs.git_cli import GitCli
from lictor.application import clean_turns
from lictor.application.clean_turns import CleanTurns, ExportedClone, verification_clone
from lictor.domain.errors import CloneRestoreError, EnvironmentUnavailableError
from lictor.domain.results import Leftovers

GIT = shutil.which("git") or "git"


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        [GIT, *args], cwd=root, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "proyecto"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.name", "Test")
    _git(root, "config", "user.email", "test@example.com")
    (root / ".gitignore").write_text("mutants/\n*.cache\n", encoding="utf-8")
    (root / "README.md").write_text("# Proyecto\n", encoding="utf-8")
    (root / "src" / "pkg").mkdir(parents=True)
    (root / "src" / "pkg" / "mod.py").write_text("VALUE = 1\n", encoding="utf-8")
    (root / "run.sh").write_text("echo hola\n", encoding="utf-8")
    (root / "run.sh").chmod(0o755)
    os.symlink("README.md", root / "LEEME")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "base")
    return root


class _Counting(GitCli):
    """The project's git, counting the exports a restore asks for."""

    def __init__(self, repo: Path) -> None:
        super().__init__(repo)
        self.exports = 0
        self.revs: list[str] = []

    def export_tree(self, rev: str, dest: Path) -> None:
        self.exports += 1
        self.revs.append(rev)
        super().export_tree(rev, dest)


@pytest.fixture
def clone(project: Path) -> Iterator[tuple[ExportedClone, _Counting]]:
    vcs = _Counting(project)
    with verification_clone(vcs, "HEAD", project) as exported:
        vcs.exports = 0
        yield exported, vcs


def _turn(turns: CleanTurns, owner: str = "primera") -> Leftovers:
    """A command of `owner` ran; the next one comes: what `owner` left."""
    turns.ran(owner)
    turns.before()
    return turns.left.get(owner, Leftovers())


def test_what_the_commit_lacks_goes_and_is_named(clone: tuple[ExportedClone, _Counting]) -> None:
    exported, vcs = clone
    tree = exported.tree
    turns = CleanTurns(vcs, exported)
    (tree / "mutants" / "tests").mkdir(parents=True)
    (tree / "mutants" / "tests" / "test_roto.py").write_text("assert False\n", encoding="utf-8")
    (tree / "x.cache").write_text("c", encoding="utf-8")
    (tree / "src" / "pkg" / "__pycache__").mkdir()

    left = _turn(turns)

    assert left == Leftovers(left_behind=("mutants/", "src/pkg/__pycache__/", "x.cache"))
    assert not (tree / "mutants").exists()
    assert not (tree / "x.cache").exists()
    assert (tree / "src" / "pkg" / "mod.py").read_text(encoding="utf-8") == "VALUE = 1\n"
    # A directory where a cache appeared isn't a versioned change: nothing came back.
    assert vcs.exports == 0


def test_the_first_command_and_a_turn_without_one_restore_nothing(
    clone: tuple[ExportedClone, _Counting],
) -> None:
    exported, vcs = clone
    turns = CleanTurns(vcs, exported)
    (exported.tree / "nuevo").write_text("n", encoding="utf-8")

    turns.before()

    assert (exported.tree / "nuevo").exists()
    assert turns.left == {}


def test_what_was_there_before_the_first_command_stays(project: Path) -> None:
    vcs = _Counting(project)
    with verification_clone(vcs, "HEAD", project) as exported:
        (exported.tree / ".venv").mkdir()
        (exported.tree / ".venv" / "pyvenv.cfg").write_text("home", encoding="utf-8")
        turns = CleanTurns(vcs, exported)
        (exported.tree / "otro").write_text("o", encoding="utf-8")

        left = _turn(turns)

        assert (exported.tree / ".venv" / "pyvenv.cfg").read_text(encoding="utf-8") == "home"
        assert left.left_behind == ("otro",)


def test_a_changed_versioned_file_comes_back_once(clone: tuple[ExportedClone, _Counting]) -> None:
    exported, vcs = clone
    tree = exported.tree
    turns = CleanTurns(vcs, exported)
    (tree / "src" / "pkg" / "mod.py").write_text("VALUE = 2\n", encoding="utf-8")
    (tree / "run.sh").chmod(0o644)
    (tree / "README.md").unlink()

    left = _turn(turns)

    assert left.restored == ("README.md", "run.sh", "src/pkg/mod.py")
    assert (tree / "src" / "pkg" / "mod.py").read_text(encoding="utf-8") == "VALUE = 1\n"
    assert (tree / "README.md").read_text(encoding="utf-8") == "# Proyecto\n"
    assert stat.S_IMODE((tree / "run.sh").stat().st_mode) & 0o111
    assert vcs.exports == 1
    # The base takes what came back again: the third command doesn't see it as changed.
    assert _turn(turns, "segunda") == Leftovers()
    assert vcs.exports == 1


def test_a_removed_versioned_directory_comes_back_whole(
    clone: tuple[ExportedClone, _Counting],
) -> None:
    exported, vcs = clone
    turns = CleanTurns(vcs, exported)
    shutil.rmtree(exported.tree / "src")

    left = _turn(turns)

    assert left.restored == ("src/pkg/mod.py",)
    assert (exported.tree / "src" / "pkg" / "mod.py").read_text(encoding="utf-8") == "VALUE = 1\n"


def test_a_change_of_type_is_removed_and_brought_back(
    clone: tuple[ExportedClone, _Counting],
) -> None:
    exported, vcs = clone
    tree = exported.tree
    turns = CleanTurns(vcs, exported)
    (tree / "README.md").unlink()
    (tree / "README.md").mkdir()
    (tree / "README.md" / "dentro").write_text("d", encoding="utf-8")
    shutil.rmtree(tree / "src")
    (tree / "src").write_text("ahora un fichero", encoding="utf-8")
    (tree / "LEEME").unlink()
    (tree / "LEEME").write_text("ya no es enlace", encoding="utf-8")

    left = _turn(turns)

    assert left.restored == ("LEEME", "README.md", "src/pkg/mod.py")
    assert (tree / "README.md").read_text(encoding="utf-8") == "# Proyecto\n"
    assert os.readlink(tree / "LEEME") == "README.md"
    assert (tree / "src" / "pkg" / "mod.py").is_file()


def test_a_new_link_is_removed_without_following_it(
    clone: tuple[ExportedClone, _Counting], tmp_path: Path
) -> None:
    exported, vcs = clone
    outside = tmp_path / "fuera"
    outside.mkdir()
    (outside / "testigo").write_text("sigue", encoding="utf-8")
    turns = CleanTurns(vcs, exported)
    os.symlink(outside, exported.tree / "enlace")
    os.symlink(tmp_path / "no-existe", exported.tree / "roto")

    left = _turn(turns)

    assert left.left_behind == ("enlace", "roto")
    assert not os.path.lexists(exported.tree / "enlace")
    assert (outside / "testigo").read_text(encoding="utf-8") == "sigue"


def test_a_new_read_only_directory_and_a_socket_go(
    clone: tuple[ExportedClone, _Counting],
) -> None:
    exported, vcs = clone
    tree = exported.tree
    turns = CleanTurns(vcs, exported)
    cache = tree / "modcache" / "pkg"
    cache.mkdir(parents=True)
    (cache / "go.mod").write_text("module x\n", encoding="utf-8")
    cache.chmod(0o555)
    (tree / "modcache").chmod(0o555)
    sock = socket.socket(socket.AF_UNIX)
    # By a relative name: an AF_UNIX path has a limit (104 bytes on macOS) a tmp_path passes.
    try:
        with contextlib.chdir(tree):
            sock.bind("s.sock")
    finally:
        sock.close()
    assert stat.S_ISSOCK(os.lstat(tree / "s.sock").st_mode)

    left = _turn(turns)

    assert left.left_behind == ("modcache/", "s.sock")
    assert not os.path.lexists(tree / "modcache")
    assert not os.path.lexists(tree / "s.sock")


def test_a_directory_of_the_base_gets_its_permissions_back(
    clone: tuple[ExportedClone, _Counting],
) -> None:
    exported, vcs = clone
    pkg = exported.tree / "src" / "pkg"
    turns = CleanTurns(vcs, exported)
    (pkg / "nuevo.py").write_text("n", encoding="utf-8")
    pkg.chmod(0o500)

    left = _turn(turns)

    assert left == Leftovers(left_behind=("src/pkg/nuevo.py",))
    assert stat.S_IMODE(pkg.stat().st_mode) & 0o200


def _freeze_marks(monkeypatch: pytest.MonkeyPatch, path: Path) -> os.stat_result:
    """From now on `path` shows the marks it has, whatever is written to it."""
    frozen = os.lstat(path)
    real = clean_turns._lstat

    def coarse(asked: str | Path) -> os.stat_result:
        return frozen if Path(asked) == path else real(asked)

    monkeypatch.setattr(clean_turns, "_lstat", coarse)
    return frozen


def test_a_rewrite_its_time_cant_tell_is_seen_by_its_content(
    clone: tuple[ExportedClone, _Counting], monkeypatch: pytest.MonkeyPatch
) -> None:
    """On a file system whose `ctime` has a coarse grain, a rewrite of the same size within the
    base's tick moves nothing: the base keeps its content and compares it (git's racily clean)."""
    exported, vcs = clone
    mod = exported.tree / "src" / "pkg" / "mod.py"
    frozen = _freeze_marks(monkeypatch, mod)
    monkeypatch.setattr(clean_turns, "_instant", lambda near: frozen.st_ctime_ns)
    turns = CleanTurns(vcs, exported)
    mod.write_text("VALUE = 9\n", encoding="utf-8")

    left = _turn(turns)

    assert left.restored == ("src/pkg/mod.py",)
    assert mod.read_text(encoding="utf-8") == "VALUE = 1\n"


def test_what_came_back_and_is_rewritten_in_the_same_tick_is_seen_by_its_content(
    clone: tuple[ExportedClone, _Counting], monkeypatch: pytest.MonkeyPatch
) -> None:
    """What a restore brought back is always compared by content: the next command may rewrite
    it, with the same size, within the tick it came back in."""
    exported, vcs = clone
    mod = exported.tree / "src" / "pkg" / "mod.py"
    turns = CleanTurns(vcs, exported)
    mod.write_text("VALUE = 2\n", encoding="utf-8")
    assert _turn(turns).restored == ("src/pkg/mod.py",)
    _freeze_marks(monkeypatch, mod)
    mod.write_text("VALUE = 9\n", encoding="utf-8")

    left = _turn(turns, "segunda")

    assert left.restored == ("src/pkg/mod.py",)
    assert mod.read_text(encoding="utf-8") == "VALUE = 1\n"


def test_an_entry_older_than_the_base_is_compared_by_its_marks(
    clone: tuple[ExportedClone, _Counting], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Strictly older than the base's instant, an entry's `ctime` is enough: no content read."""
    exported, vcs = clone
    monkeypatch.setattr(clean_turns, "_instant", lambda near: 2**62)
    read: list[Path] = []
    real = clean_turns._digest

    def counted(path: Path, mode: int) -> bytes:
        read.append(path)
        return real(path, mode)

    turns = CleanTurns(vcs, exported)
    monkeypatch.setattr(clean_turns, "_digest", counted)

    assert _turn(turns) == Leftovers()
    assert read == []


def test_a_rewritten_object_of_the_clone_doesnt_reach_what_comes_back(
    clone: tuple[ExportedClone, _Counting],
) -> None:
    """What comes back is exported from the project's repository, not read from the clone."""
    exported, vcs = clone
    tree = exported.tree
    blob = _git(tree, "rev-parse", "HEAD:src/pkg/mod.py")
    obj = tree / ".git" / "objects" / blob[:2] / blob[2:]
    turns = CleanTurns(vcs, exported)
    obj.chmod(0o644)
    obj.write_bytes(b"falso")
    (tree / "src" / "pkg" / "mod.py").write_text("VALUE = 2\n", encoding="utf-8")

    left = _turn(turns)

    assert left.restored == ("src/pkg/mod.py",)
    assert (tree / "src" / "pkg" / "mod.py").read_text(encoding="utf-8") == "VALUE = 1\n"
    assert _git(tree, "cat-file", "-p", blob) == "VALUE = 1"


def test_the_clones_git_comes_back_too(clone: tuple[ExportedClone, _Counting]) -> None:
    """A commit, a tag or a config a test made in its `cwd` doesn't reach the next command."""
    exported, vcs = clone
    tree = exported.tree
    head = _git(tree, "rev-parse", "HEAD")
    config = (tree / ".git" / "config").read_bytes()
    turns = CleanTurns(vcs, exported)
    _git(tree, "-c", "user.name=t", "-c", "user.email=t@t", "tag", "-a", "v9", "-m", "nueve")
    _git(tree, "config", "core.fsmonitor", "touch /tmp/no")

    left = _turn(turns)

    assert (tree / ".git" / "config").read_bytes() == config
    assert _git(tree, "tag") == ""
    assert _git(tree, "rev-parse", "HEAD") == head
    assert any(path.startswith(".git/") for path in left.left_behind)
    assert left.restored == ()


def test_a_file_of_the_clones_git_gets_its_mode_back(
    clone: tuple[ExportedClone, _Counting],
) -> None:
    """Its bytes are the same: only its permissions tell that a command changed it."""
    exported, vcs = clone
    config = exported.tree / ".git" / "config"
    data, mode = config.read_bytes(), stat.S_IMODE(config.stat().st_mode)
    turns = CleanTurns(vcs, exported)
    config.chmod(mode ^ 0o100)

    _turn(turns)

    assert stat.S_IMODE(config.stat().st_mode) == mode
    assert config.read_bytes() == data


def test_a_lost_object_brings_the_whole_git_back(clone: tuple[ExportedClone, _Counting]) -> None:
    exported, vcs = clone
    tree = exported.tree
    turns = CleanTurns(vcs, exported)
    shutil.rmtree(tree / ".git" / "objects")

    _turn(turns)

    assert _git(tree, "cat-file", "-p", "HEAD:README.md") == "# Proyecto"
    assert vcs.exports == 1
    assert _turn(turns, "segunda") == Leftovers()


def test_what_changed_and_isnt_in_the_commit_stops(project: Path) -> None:
    vcs = _Counting(project)
    with verification_clone(vcs, "HEAD", project) as exported:
        (exported.tree / ".venv").mkdir()
        (exported.tree / ".venv" / "pyvenv.cfg").write_text("home", encoding="utf-8")
        turns = CleanTurns(vcs, exported)
        (exported.tree / ".venv" / "pyvenv.cfg").write_text("otro sitio", encoding="utf-8")
        turns.ran("primera")

        with pytest.raises(CloneRestoreError, match=r"\.venv/pyvenv\.cfg"):
            turns.before()


def test_an_export_that_fails_stops_as_couldnt_verify(
    clone: tuple[ExportedClone, _Counting], monkeypatch: pytest.MonkeyPatch
) -> None:
    exported, vcs = clone
    turns = CleanTurns(vcs, exported)
    (exported.tree / "README.md").write_text("otra cosa más larga\n", encoding="utf-8")

    def fails(rev: str, dest: Path) -> None:
        raise subprocess.CalledProcessError(128, ["git", "fetch"])

    monkeypatch.setattr(vcs, "export_tree", fails)
    turns.ran("primera")

    with pytest.raises(CloneRestoreError) as raised:
        turns.before()
    assert isinstance(raised.value, EnvironmentUnavailableError)
    assert raised.value.exit_code == 40


def test_after_a_restore_that_failed_the_clone_isnt_taken_for_clean(
    clone: tuple[ExportedClone, _Counting], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A4 of the P7-C review: every later call tries again, and none lets a command run on the
    tree half done; once the restore can be done, it is."""
    exported, vcs = clone
    turns = CleanTurns(vcs, exported)
    (exported.tree / "README.md").write_text("otra cosa más larga\n", encoding="utf-8")

    def fails(rev: str, dest: Path) -> None:
        raise subprocess.CalledProcessError(128, ["git", "fetch"])

    with monkeypatch.context() as broken:
        broken.setattr(vcs, "export_tree", fails)
        turns.ran("primera")
        for _ in range(2):
            with pytest.raises(CloneRestoreError):
                turns.before()

    turns.before()

    assert (exported.tree / "README.md").read_text(encoding="utf-8") == "# Proyecto\n"
    assert turns.left["primera"].restored == ("README.md",)


def test_what_the_file_system_refuses_stops_as_couldnt_verify(
    clone: tuple[ExportedClone, _Counting],
) -> None:
    """A5 of the P7-C review: no room beside the clone for the export is exit 40 too."""
    exported, vcs = clone
    turns = CleanTurns(vcs, exported)
    (exported.tree / "README.md").write_text("otra cosa más larga\n", encoding="utf-8")
    beside = exported.tree.parent
    beside.chmod(0o500)
    try:
        turns.ran("primera")
        with pytest.raises(CloneRestoreError) as raised:
            turns.before()
    finally:
        beside.chmod(0o700)
    assert raised.value.exit_code == 40


def test_a_base_that_cant_be_taken_stops_as_couldnt_verify(
    clone: tuple[ExportedClone, _Counting], monkeypatch: pytest.MonkeyPatch
) -> None:
    exported, vcs = clone

    def refused(near: Path) -> int:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(clean_turns, "_instant", refused)

    with pytest.raises(CloneRestoreError):
        CleanTurns(vcs, exported)


def test_what_comes_back_is_the_clones_commit_though_head_moved(project: Path) -> None:
    """A1 and A2 of the P7-C review: `HEAD` is resolved once, the clone carries its commit, and
    a restore exports that commit even after the person committed meanwhile."""
    first = _git(project, "rev-parse", "HEAD")
    vcs = _Counting(project)
    with verification_clone(vcs, "HEAD", project) as exported:
        (project / "src" / "pkg" / "mod.py").write_text("VALUE = 2\n", encoding="utf-8")
        _git(project, "commit", "-q", "-am", "la persona sigue")
        turns = CleanTurns(vcs, exported)
        (exported.tree / "src" / "pkg" / "mod.py").write_text("tocado\n", encoding="utf-8")

        left = _turn(turns)

        assert exported.rev == first
        assert vcs.revs == [first, first]
        assert left.restored == ("src/pkg/mod.py",)
        mod = (exported.tree / "src" / "pkg" / "mod.py").read_text(encoding="utf-8")
        assert mod == "VALUE = 1\n"


def test_a_name_that_is_no_commit_makes_no_clone(project: Path) -> None:
    with (
        pytest.raises(CloneRestoreError, match="no-existe"),
        verification_clone(GitCli(project), "no-existe", project),
    ):
        pass
