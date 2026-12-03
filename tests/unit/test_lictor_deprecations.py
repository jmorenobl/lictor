"""The profile's plugin that turns what the next pytest removes into an error (S44)."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from lictor.adapters.config.loader import DEFAULT_PROFILES_DIR
from lictor.adapters.config.profiles.python_uv import lictor_deprecations

# A test that uses what the next major of pytest removes, whichever major runs it.
_DEPRECATED = """
import warnings

import pytest


def test_usa_lo_que_se_quitara():
    major = int(pytest.__version__.split(".")[0])
    warnings.warn(getattr(pytest, f"PytestRemovedIn{major + 1}Warning")("se quitará"))


def test_presta_un_libro():
    assert 1 + 1 == 2
"""


def _run(tmp_path: Path, *, plugin: bool, ini: str = "", acceptance: bool = False) -> str:
    project = tmp_path / "biblioteca"
    (project / "tests").mkdir(parents=True)
    (project / "tests" / "test_prestamos.py").write_text(_DEPRECATED, encoding="utf-8")
    if ini:
        (project / "pytest.ini").write_text(f"[pytest]\n{ini}\n", encoding="utf-8")
    env = {
        **os.environ,
        "PYTHONPATH": str(DEFAULT_PROFILES_DIR / "python_uv"),
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        **({lictor_deprecations.ACCEPTANCE_VARIABLE: "1"} if acceptance else {}),
    }
    command = [sys.executable, "-B", "-m", "pytest", "-p", "no:cacheprovider", "-q", "tests"]
    if plugin:
        command[4:4] = ["-p", "lictor_deprecations"]
    done = subprocess.run(
        command, cwd=project, env=env, capture_output=True, text=True, check=False, timeout=120
    )
    return done.stdout


def test_what_the_next_pytest_removes_fails_the_test(tmp_path: Path) -> None:
    out = _run(tmp_path, plugin=True)

    assert "1 failed, 1 passed" in out
    assert "test_usa_lo_que_se_quitara" in out


def test_without_the_plugin_it_only_warns(tmp_path: Path) -> None:
    assert "2 passed, 1 warning" in _run(tmp_path, plugin=False)


def test_the_acceptance_is_left_alone(tmp_path: Path) -> None:
    """The driver's tests are sealed: nobody could change them to pass."""
    assert "2 passed, 1 warning" in _run(tmp_path, plugin=True, acceptance=True)


def test_the_projects_own_filter_still_wins(tmp_path: Path) -> None:
    """A person who ignores them in the project's configuration decided so."""
    major = int(pytest.__version__.split(".")[0])
    ignore = f"filterwarnings =\n    ignore::pytest.PytestRemovedIn{major + 1}Warning"

    assert "2 passed" in _run(tmp_path, plugin=True, ini=ignore)


def test_a_pytest_without_a_next_removal_adds_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pytest, "__version__", "99.0.0")

    assert lictor_deprecations.next_removal() is None
