"""The harness's paths a run protects and the person's local files it brings (0.37.0, P3)."""

import hashlib
import shutil
import subprocess
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import cast
from unittest.mock import patch

import pytest

from lictor.adapters.agents.claude_cli import HARNESS_ROOTS
from lictor.adapters.agents.claude_project import LOCAL_PATTERNS
from lictor.adapters.agents.fake import FAKE_HARNESS, FakeExecutor
from lictor.adapters.vcs.git_cli import GitCli
from lictor.application.harness import (
    HarnessClosure,
    LocalFile,
    LocalHarness,
    LocalHarnessFiles,
    harness_named,
)
from lictor.application.ports import Vcs
from lictor.application.run_files import agent_workspace
from lictor.application.usecases.agent_turn import AgentCopy, local_data
from lictor.domain.harness_paths import IN_HEAD, LINK, LOCAL_FILE_BYTES, TOO_BIG
from lictor.domain.model import AgentStatus, AgentTask, TreeEntry

GIT = ["git", "-c", "user.name=T", "-c", "user.email=t@example.com"]


class _Vcs:
    """What the local harness and the closure ask of git: what each checkout ignores, and HEAD."""

    def __init__(self, ignored: dict[Path, list[str]], head: dict[str, str]) -> None:
        self.ignored = ignored
        self.head = head
        self.asked: list[Path] = []

    def ignored_files(self, root: Path, patterns: Sequence[str]) -> list[str]:
        assert tuple(patterns) == LOCAL_PATTERNS
        self.asked.append(root)
        return self.ignored.get(root, [])

    def tree_entries(self, rev: str) -> list[TreeEntry]:
        return [TreeEntry(path, "100644") for path in self.head] + [TreeEntry("enlace", "120000")]

    def read_file(self, rev: str, path: str) -> str:
        return self.head[path]

    def read_bytes(self, rev: str, path: str) -> bytes:
        return self.head[path].encode("utf-8")


def _write(root: Path, path: str, text: str = "x") -> Path:
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target


def _local(vcs: _Vcs, *sources: Path) -> LocalHarness:
    return LocalHarness(cast(Vcs, vcs), LOCAL_PATTERNS, HARNESS_ROOTS, sources)


def test_the_runs_worktree_wins_over_the_main_checkout(tmp_path: Path) -> None:
    worktree, main = tmp_path / "wt", tmp_path / "main"
    _write(worktree, ".claude/settings.local.json", '{"del": "worktree"}')
    _write(main, ".claude/settings.local.json", '{"del": "main"}')
    _write(main, "CLAUDE.local.md", "solo en el principal")
    vcs = _Vcs(
        {
            worktree: [".claude/settings.local.json"],
            main: [".claude/settings.local.json", "CLAUDE.local.md"],
        },
        {},
    )

    found = _local(vcs, worktree, main).read()

    assert found.files == (
        LocalFile(".claude/settings.local.json", b'{"del": "worktree"}'),
        LocalFile("CLAUDE.local.md", b"solo en el principal"),
    )
    assert _local(vcs, worktree, worktree).read().paths == (".claude/settings.local.json",)
    assert vcs.asked[-1] == worktree  # one checkout is asked once


def test_links_big_files_heads_and_what_isnt_harness_stay_out(tmp_path: Path) -> None:
    _write(tmp_path, "real.md")
    (tmp_path / ".claude" / "agents").mkdir(parents=True)
    (tmp_path / ".claude" / "agents" / "enlace.md").symlink_to(tmp_path / "real.md")
    _write(tmp_path, ".claude/agents/grande.md", "x" * (LOCAL_FILE_BYTES + 1))
    _write(tmp_path, ".claude/agents/confirmado.md")
    _write(tmp_path, ".claude/worktrees/w/CLAUDE.local.md")
    _write(tmp_path, ".claude/scheduled_tasks.lock")
    listed = [
        ".claude/agents/enlace.md",
        ".claude/agents/grande.md",
        ".claude/agents/confirmado.md",
        ".claude/worktrees/w/CLAUDE.local.md",
        ".claude/scheduled_tasks.lock",
    ]
    vcs = _Vcs({tmp_path: listed}, {".claude/agents/confirmado.md": "de HEAD"})

    found = _local(vcs, tmp_path).read()

    assert found.files == ()
    assert found.omitted == (
        (".claude/agents/confirmado.md", IN_HEAD),
        (".claude/agents/enlace.md", LINK),
        (".claude/agents/grande.md", TOO_BIG),
    )


def test_a_file_gone_between_listing_and_reading_is_omitted(tmp_path: Path) -> None:
    vcs = _Vcs({tmp_path: ["CLAUDE.local.md"]}, {})

    found = _local(vcs, tmp_path).read()

    assert found.files == ()
    assert [path for path, _ in found.omitted] == ["CLAUDE.local.md"]


def test_the_local_files_are_read_again_at_every_call(tmp_path: Path) -> None:
    _write(tmp_path, "CLAUDE.local.md", "antes")
    local = _local(_Vcs({tmp_path: ["CLAUDE.local.md"]}, {}), tmp_path)
    before = local.read()

    _write(tmp_path, "CLAUDE.local.md", "después")

    assert local.read().shas != before.shas
    assert before.shas == (("CLAUDE.local.md", hashlib.sha256(b"antes").hexdigest()),)


def test_without_patterns_nothing_is_asked(tmp_path: Path) -> None:
    vcs = _Vcs({}, {})

    local = LocalHarness(cast(Vcs, vcs), (), HARNESS_ROOTS, (tmp_path,))

    assert local.read() == LocalHarnessFiles()
    assert vcs.asked == []


def test_the_local_files_tell_their_text_and_what_a_call_changed(tmp_path: Path) -> None:
    files = LocalHarnessFiles(
        (LocalFile("a.md", b"a"), LocalFile("b.md", b"b"), LocalFile("c.bin", b"\xff"))
    )
    _write(tmp_path, "a.md", "a")
    _write(tmp_path, "b.md", "otro")

    assert files.text("a.md") == "a"
    assert files.text("c.bin") is None
    assert files.text("z.md") is None
    assert files.changed_in(tmp_path) == ("b.md", "c.bin")


def test_the_closure_names_from_head_and_from_the_local_files(tmp_path: Path) -> None:
    """C6: a hook of `settings.local.json` makes its script the harness's; an import counts
    whether it exists or not; a file under a root is no named path."""
    head = {
        "CLAUDE.md": "@docs/reglas.md y @docs/futura.md",
        "docs/reglas.md": "reglas",
        "scripts/revisa.sh": "#!/bin/sh",
        ".claude/agents/a.md": "agente",
        "src/app.py": "",
    }
    _write(
        tmp_path,
        ".claude/settings.local.json",
        '{"hooks": {"Stop": [{"hooks": [{"command": "scripts/revisa.sh"}]}]}}',
    )
    vcs = _Vcs({tmp_path: [".claude/settings.local.json"]}, head)
    closure = HarnessClosure(cast(Vcs, vcs), FakeExecutor(), _local(vcs, tmp_path))

    paths = closure.refresh()

    assert paths.roots == HARNESS_ROOTS
    assert paths.named == ("docs/futura.md", "docs/reglas.md", "scripts/revisa.sh")
    assert [path for path, _ in paths.files] == [
        ".claude/agents/a.md",
        "CLAUDE.md",
        "docs/reglas.md",
        "scripts/revisa.sh",
    ]
    assert dict(paths.files)["CLAUDE.md"] == hashlib.sha256(head["CLAUDE.md"].encode()).hexdigest()
    assert [path for path, _ in paths.local] == [".claude/settings.local.json"]
    assert harness_named(closure) == paths.named
    assert harness_named(None) == ()


def test_the_closure_is_kept_for_the_process(tmp_path: Path) -> None:
    head = {"CLAUDE.md": "@a.md"}
    vcs = _Vcs({}, head)
    closure = HarnessClosure(cast(Vcs, vcs), FakeExecutor())

    assert closure.named() == ("a.md",)
    head["CLAUDE.md"] = "@b.md"
    assert closure.named() == ("a.md",)
    assert closure.refresh().named == ("b.md",)


def test_a_local_file_never_shadows_heads(tmp_path: Path) -> None:
    vcs = _Vcs({}, {"CLAUDE.md": "de HEAD"})
    closure = HarnessClosure(cast(Vcs, vcs), FakeExecutor())

    held, read = closure.reader(LocalHarnessFiles((LocalFile("CLAUDE.md", b"local"),)))

    assert held == ("CLAUDE.md",)
    assert read("CLAUDE.md") == "de HEAD"
    assert read("otro.md") is None


# What `AgentCopy` does with the local files, on a real repository.


def _git(root: Path, *args: str) -> None:
    subprocess.run([*GIT, *args], cwd=root, check=True, capture_output=True)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "proyecto"
    root.mkdir()
    _git(root, "init", "-b", "main")
    _write(root, ".gitignore", ".lictor/\n.claude/settings.local.json\n")
    _write(root, "src/app.py", "A = 1\n")
    _git(root, "add", ".")
    _git(root, "commit", "-m", "inicio")
    (root / ".lictor").mkdir()
    _write(root, ".claude/settings.local.json", '{"permissions": {"deny": []}}')
    return root


class _Agent(FakeExecutor):
    """A call that reads its copy's local settings, changes them, and changes the code."""

    def __init__(self) -> None:
        super().__init__(effect=self._effect)
        self.seen: str | None = None

    def _effect(self, task: AgentTask, scenario: str | None, count: int) -> AgentStatus | None:
        settings = task.cwd / ".claude" / "settings.local.json"
        self.seen = settings.read_text(encoding="utf-8") if settings.is_file() else None
        settings.parent.mkdir(exist_ok=True)
        settings.write_text('{"cambiado": true}', encoding="utf-8")
        _write(task.cwd, "src/app.py", "A = 2\n")
        return None


def _task(root: Path) -> AgentTask:
    return AgentTask("implement", "p", "sha", root, "m", (), 1, 10, root / "raw.json")


def test_the_local_files_reach_the_copy_and_never_its_tree(project: Path) -> None:
    vcs = GitCli(project)
    local = LocalHarness(vcs, LOCAL_PATTERNS, HARNESS_ROOTS, (project,))
    agent = _Agent()
    seen_by_discard: list[list[str]] = []

    def discard(tree: str) -> Sequence[str]:
        seen_by_discard.append([change.path for change in vcs.changes(tree)])
        return []

    outcome = AgentCopy(vcs, agent, local).run(_task(project), project, discard=discard)

    assert agent.seen == '{"permissions": {"deny": []}}'
    assert outcome.tree is not None
    assert [change.path for change in vcs.changes(outcome.tree)] == ["src/app.py"]
    assert seen_by_discard == [["src/app.py"]]  # the first capture skips them too
    assert outcome.local_changed == (".claude/settings.local.json",)
    assert local_data(outcome) == {"local_harness_changed": [".claude/settings.local.json"]}
    declared = outcome.agent_result.harness
    assert declared is not None
    sha = hashlib.sha256(b'{"permissions": {"deny": []}}').hexdigest()
    assert declared.local_files == ((".claude/settings.local.json", sha),)
    # The person's file is untouched.
    settings = project / ".claude" / "settings.local.json"
    assert settings.read_text(encoding="utf-8") == '{"permissions": {"deny": []}}'


def test_a_file_only_the_persons_global_ignore_hides_never_reaches_a_tree(
    project: Path,
) -> None:
    """Ignored by `info/exclude` alone, the tree's `.gitignore` doesn't hide it: `skip` does."""
    _write(project, ".gitignore", ".lictor/\n")
    _git(project, "commit", "-qam", "sin ignorar")
    _write(project, ".git/info/exclude", ".claude/settings.local.json\n")
    vcs = GitCli(project)
    local = LocalHarness(vcs, LOCAL_PATTERNS, HARNESS_ROOTS, (project,))

    def reverted(tree: str) -> Sequence[str]:
        return ["src/app.py"]

    outcome = AgentCopy(vcs, _Agent(), local).run(_task(project), project, discard=reverted)

    assert outcome.tree is not None
    assert vcs.changes(outcome.tree) == []
    assert outcome.reverted == ("src/app.py",)


def test_a_call_without_local_files_declares_none(project: Path) -> None:
    vcs = GitCli(project)

    outcome = AgentCopy(vcs, _Agent()).run(_task(project), project)

    assert outcome.local_changed == ()
    assert local_data(outcome) == {}
    assert outcome.agent_result.harness == replace(FAKE_HARNESS, model="m")


# What `agent_workspace` writes of the local files over a copy whose tree is in their way.


def _commit_link(root: Path, path: str, target: Path) -> None:
    shutil.rmtree(root / ".claude")  # the fixture's local file, which the link replaces
    link = root / path
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(target)
    _git(root, "add", path)
    _git(root, "commit", "-qm", f"enlace {path}")


@pytest.mark.parametrize(
    ("link", "local"),
    [
        (".claude", ".claude/settings.local.json"),  # its folder
        ("CLAUDE.local.md", "CLAUDE.local.md"),  # the file itself
    ],
)
def test_a_link_of_head_never_takes_a_local_file_out_of_the_copy(
    project: Path, tmp_path: Path, link: str, local: str
) -> None:
    outside = tmp_path / "fuera"
    outside.mkdir()
    (outside / "CLAUDE.local.md").write_text("de fuera", encoding="utf-8")
    _commit_link(project, link, outside if link == ".claude" else outside / "CLAUDE.local.md")

    with agent_workspace(GitCli(project), project, local=[LocalFile(local, b"local")]) as copy:
        assert (copy / link).is_symlink()

    assert sorted(path.name for path in outside.iterdir()) == ["CLAUDE.local.md"]
    assert (outside / "CLAUDE.local.md").read_text(encoding="utf-8") == "de fuera"


def test_a_file_of_head_where_a_local_files_folder_goes_wins(project: Path) -> None:
    """The driver's retry starts from its attempt, which `choose_local` never saw: the call goes
    on with the copy as its tree has it."""
    shutil.rmtree(project / ".claude")
    _write(project, ".claude", "un archivo")
    _git(project, "add", "-f", ".claude")
    _git(project, "commit", "-qm", "archivo .claude")
    local = [LocalFile(".claude/settings.local.json", b"{}"), LocalFile("CLAUDE.local.md", b"m")]

    with agent_workspace(GitCli(project), project, local=local) as copy:
        assert (copy / ".claude").read_text(encoding="utf-8") == "un archivo"
        assert (copy / "CLAUDE.local.md").read_bytes() == b"m"


def test_another_error_writing_a_local_file_isnt_hidden(project: Path) -> None:
    """Only «the tree holds something else there» is skipped: a full disk or a permission is the
    machine's, and the call doesn't start without the person's files."""
    shutil.rmtree(project / ".claude")
    local = [LocalFile("CLAUDE.local.md", b"m")]

    with (
        patch.object(Path, "write_bytes", side_effect=PermissionError(13, "denegado")),
        pytest.raises(PermissionError),
        agent_workspace(GitCli(project), project, local=local),
    ):
        pass
