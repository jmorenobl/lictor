"""The profile's plugin that fails a test file `pytest` imports with another's name (P-A1)."""

import os
import subprocess
import sys
from pathlib import Path

from lictor.adapters.config.loader import DEFAULT_PROFILES_DIR
from lictor.adapters.config.profiles.python_uv import lictor_module_names

_TEST = "def test_{name}():\n    assert 1 + 1 == 2\n"


def _project(tmp_path: Path, files: dict[str, str], ini: str = "") -> Path:
    project = tmp_path / "aparcamiento"
    project.mkdir(parents=True)
    (project / "pytest.ini").write_text(f"[pytest]\n{ini}\n", encoding="utf-8")
    for rel, text in files.items():
        path = project / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return project


def _run(
    project: Path, *args: str, plugin: bool = True, acceptance: bool = False
) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "PYTHONPATH": str(DEFAULT_PROFILES_DIR / "python_uv"),
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        **({lictor_module_names.ACCEPTANCE_VARIABLE: "1"} if acceptance else {}),
    }
    command = [sys.executable, "-B", "-m", "pytest", "-p", "no:cacheprovider", "-q", *args]
    if plugin:
        command[4:4] = ["-p", "lictor_module_names"]
    return subprocess.run(
        command, cwd=project, env=env, capture_output=True, text=True, check=False, timeout=120
    )


_CLASHING = {
    "tests/unit/test_abonos.py": _TEST.format(name="unit"),
    "tests/acceptance/test_abonos.py": _TEST.format(name="acceptance"),
}


def test_a_unit_file_named_as_an_acceptance_one_fails_the_unit_run(tmp_path: Path) -> None:
    """The pass's case: each folder passed apart, and `pytest` without arguments stopped."""
    project = _project(tmp_path, _CLASHING)

    done = _run(project, "tests/unit")

    assert done.returncode == 1
    assert "1 failed, 1 passed" in done.stdout
    assert f"test_abonos.py::{lictor_module_names.CLASH_TEST}" in done.stdout
    assert "tests/unit/test_abonos.py y tests/acceptance/test_abonos.py" in done.stdout
    assert "test_abonos" in done.stdout
    # What it guards against: the project's own `pytest` can't collect both.
    assert "import file mismatch" in _run(project, plugin=False).stdout


def test_the_message_reaches_the_junit_report(tmp_path: Path) -> None:
    project = _project(tmp_path, _CLASHING)

    _run(project, "tests/unit", "--junitxml", "report.xml")

    report = (project / "report.xml").read_text(encoding="utf-8")
    assert lictor_module_names.CLASH_TEST in report
    assert "import file mismatch" in report


def test_the_acceptance_is_left_alone(tmp_path: Path) -> None:
    """The driver's tests are sealed; the unit run tells the clash."""
    project = _project(tmp_path, _CLASHING)

    assert "1 passed" in _run(project, "tests/acceptance", acceptance=True).stdout


def test_import_mode_importlib_imports_each_file_by_its_path(tmp_path: Path) -> None:
    project = _project(tmp_path, _CLASHING, ini="addopts = --import-mode=importlib")

    assert "1 passed" in _run(project, "tests/unit").stdout
    assert "2 passed" in _run(project, plugin=False).stdout


def test_packages_give_each_file_its_own_name(tmp_path: Path) -> None:
    files = {**_CLASHING, "tests/unit/__init__.py": ""}
    project = _project(tmp_path, files)

    assert "1 passed" in _run(project, "tests/unit").stdout


def test_what_pytest_without_arguments_does_not_collect_does_not_clash(tmp_path: Path) -> None:
    """`testpaths` and `--ignore` of the project's configuration bound what it collects."""
    testpaths = _project(tmp_path / "a", _CLASHING, ini="testpaths = tests/unit")
    ignored = _project(tmp_path / "b", _CLASHING, ini="addopts = --ignore=tests/acceptance")
    norecurse = _project(tmp_path / "c", _CLASHING, ini="norecursedirs = acceptance")

    for project in (testpaths, ignored, norecurse):
        assert "1 passed" in _run(project, "tests/unit").stdout


def test_distinct_names_and_other_files_do_not_clash(tmp_path: Path) -> None:
    files = {
        "tests/unit/test_tarifa.py": _TEST.format(name="unit"),
        "tests/acceptance/test_abonos.py": _TEST.format(name="acceptance"),
        "tests/acceptance/abonos.py": "",  # not a test file
        ".venv/pyvenv.cfg": "",
        ".venv/lib/test_tarifa.py": "",
    }
    project = _project(tmp_path, files)

    assert "1 passed" in _run(project, "tests/unit").stdout


def test_module_name_follows_the_packages_above(tmp_path: Path) -> None:
    package = tmp_path / "tests" / "unit"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")

    assert lictor_module_names.module_name(package / "test_x.py") == "unit.test_x"
    assert lictor_module_names.module_name(tmp_path / "test_x.py") == "test_x"


def test_a_pattern_with_a_separator_matches_the_path() -> None:
    path = Path("/p/tests/unit/test_x.py")

    assert lictor_module_names.matches(path, "test_*.py")
    assert lictor_module_names.matches(path, f"unit{os.sep}test_*.py")
    assert not lictor_module_names.matches(path, f"acceptance{os.sep}test_*.py")
