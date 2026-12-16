"""S20: `lictor check` before the first run doesn't fail an acceptance that has no driver yet.

A base just set up, with `doctor` green, made `lictor check --keep-going` fail at `acceptance`
(exit 4, `file or directory not found: tests/acceptance`), so a CI with `check` was born red. Now
the acceptance waits while nothing has a driver: no file under `paths.driver` and no scenario ever
green in git. Once either exists it runs; and a shallow clone, which can't see the greens, runs it
as before and says why.

Those decisions are rows of `CheckWorkingTree` (`tests/unit/test_check_working_tree.py`, `s20`)
and of `acceptance_pending` (`tests/unit/test_rules.py`). Here stay the PR cell and the profile's
`conftest.py`, which the CLI passes to the use case as `driver_exempt_paths`.
"""

from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from lictor.cli import app
from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import DRIVER_PATH, git, write


def _check(root: Path, *chosen: str) -> Result:
    chosen = chosen or ("--control", "acceptance")
    return CliRunner().invoke(app, ["check", *chosen, "--cwd", str(root)])


@pytest.mark.mechanism("check/acceptance-without-driver", pr=True)
def test_check_before_the_first_run_says_the_acceptance_has_no_driver_yet(
    make_project: ProjectFactory,
) -> None:
    root = make_project()

    result = _check(root)

    assert result.exit_code == 0, result.output
    assert "- acceptance: sin driver todavía" in result.output
    assert "✗ acceptance" not in result.output


@pytest.mark.mechanism("check/acceptance-without-driver")
def test_a_conftest_beside_where_the_driver_goes_is_no_driver(
    make_project: ProjectFactory,
) -> None:
    """Fable's M9 of the PR: what the profile lets live beside the driver isn't one."""
    root = make_project()
    write(root, str(Path(DRIVER_PATH).parent / "conftest.py"), "\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "chore: conftest")

    result = _check(root)

    assert "- acceptance: sin driver todavía" in result.output, result.output
