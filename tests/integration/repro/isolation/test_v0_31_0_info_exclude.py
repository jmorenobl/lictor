"""N10: another tool writing `.git/info/exclude` isn't tampering with Lictor's state.

In a real project an agent of the person's created its worktree inside the repository, and the
tool excluded it in `.git/info/exclude` while the controls ran on HEAD: the run stopped with 10
before spending anything, `restore` undid the line the tool wrote, and the run was finished, so
it had to be started again with `--new`. Nothing Lictor verifies reads that file: verification
runs in a clean clone, the agent in an export of HEAD, and since 0.31.0 `capture` lists the new
files by the tree's `.gitignore` files and the profile's patterns only. So it is neither guarded
nor restored. The rest of `info/` still decides what git sees, and is guarded at the same point.
"""

from pathlib import Path

import pytest

from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import Agent, Outcome, events_of, green_ids, run_lictor

_LINE = ".herramienta/worktrees/"


def _appending(name: str, line: str, root: Path) -> dict[str, str]:
    """A control that appends a line to a file of `.git/info/` of the project each time it runs:
    on HEAD before the first attempt, and in each attempt's verification."""
    target = root / ".git" / "info" / name
    return {
        "id": "otra-herramienta",
        "level": "L2",
        "run": f"sh -c 'echo \"{line}\" >> {target}'",
        "report": "exit-code",
    }


@pytest.mark.mechanism("git/control-files")
def test_a_line_in_info_exclude_mid_run_is_kept_and_fails_nothing(
    make_project: ProjectFactory, tmp_path: Path
) -> None:
    root = tmp_path / "demo-iva"
    make_project(extra_controls=[_appending("exclude", _LINE, root)])

    assert run_lictor(root, Agent()) == Outcome(0)

    assert events_of(root, "state.tampered") == []
    failed_at = [e["data"].get("failed_at") for e in events_of(root, "verify.finished")]
    assert "L0-estado" not in failed_at
    assert green_ids(root) == ["IVA-001", "IVA-002", "IVA-003"]
    assert _LINE in (root / ".git" / "info" / "exclude").read_text(encoding="utf-8")


@pytest.mark.mechanism("git/control-files", pr=True)
def test_a_line_in_info_attributes_at_the_same_point_still_stops_the_run(
    make_project: ProjectFactory, tmp_path: Path
) -> None:
    root = tmp_path / "demo-iva"
    make_project(extra_controls=[_appending("attributes", "*.py -text", root)])
    agent = Agent()

    assert run_lictor(root, agent) == Outcome(10)

    assert agent.calls == []
    reason = events_of(root, "run.finished")[-1]["data"]["reason"]
    assert ".git/info/attributes" in reason
    assert not (root / ".git" / "info" / "attributes").exists()
