"""Two test files the project's own `pytest` imports with one name fail its tests (P-A1 of the
0.33.0 real pass).

With pytest's default import mode (`prepend`, or `append`), a test file outside a package is
imported by its name: `tests/unit/test_abonos.py` and `tests/acceptance/test_abonos.py` are both
`test_abonos`, and `pytest` without arguments stops at collection with «import file mismatch».
Lictor runs the unit tests and the acceptance apart, so neither of its runs saw it, and the person
found it on the branch. This plugin adds to every run but the acceptance's, which Lictor marks
(`LICTOR_ACCEPTANCE`), a failing test for each module of the run that another test file of the
project imports with the same name: one that `pytest` without arguments collects (its `testpaths`,
`python_files`, `norecursedirs` and `--ignore`, from the project's configuration) and this run
didn't. Two of the same run already fail at collection. With `--import-mode=importlib` each file is
imported by its path, and nothing clashes.

Lictor copies this file into the verification environment, so it imports nothing of Lictor; it
runs in the project's interpreter, so it is written for Python 3.9.
"""

from __future__ import annotations

import fnmatch
import glob
import os
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest

# Lictor sets it in every run of the acceptance, and only there, as `lictor_outcome` reads it.
ACCEPTANCE_VARIABLE = "LICTOR_ACCEPTANCE"
# The name of the failing test added to the module that clashes.
CLASH_TEST = "lictor_mismo_nombre_de_modulo"


def module_name(path: Path) -> str:
    """The name the default import mode gives a test file: its stem, under each package above."""
    parts = [path.stem]
    directory = path.parent
    while (directory / "__init__.py").is_file():
        parts.insert(0, directory.name)
        directory = directory.parent
    return ".".join(parts)


def matches(path: Path, pattern: str) -> bool:
    """pytest's own match: a pattern without a separator is matched against the name alone."""
    if os.sep not in pattern:
        return fnmatch.fnmatch(path.name, pattern)
    if not os.path.isabs(pattern):
        pattern = f"*{os.sep}{pattern}"
    return fnmatch.fnmatch(str(path), pattern)


def is_test_file(path: Path, python_files: Sequence[str]) -> bool:
    """Whether `pytest` collects the file as a test module: Python, not a package's `__init__`,
    and named as `python_files` says."""
    return (
        path.suffix == ".py"
        and path.name != "__init__.py"
        and any(matches(path, pattern) for pattern in python_files)
    )


def collected_files(
    roots: Sequence[Path], python_files: Sequence[str], skipped: Callable[[Path], bool]
) -> Iterator[Path]:
    """Every file under `roots` that `pytest` collects as a test module, walking as it does."""
    for root in roots:
        if root.is_file():
            yield root  # named by `testpaths`: collected whatever its name
            continue
        for directory, dirs, files in os.walk(root):
            here = Path(directory)
            dirs[:] = sorted(name for name in dirs if not skipped(here / name))
            paths = (here / name for name in sorted(files))
            yield from (p for p in paths if is_test_file(p, python_files) and not skipped(p))


def _roots(config: pytest.Config) -> list[Path]:
    """Where `pytest` without arguments starts: `testpaths` from the root, or where it runs."""
    base = Path(config.invocation_params.dir)
    if base == config.rootpath:
        found = [
            Path(match)
            for pattern in config.getini("testpaths")
            for match in sorted(glob.glob(str(base / pattern), recursive=True))
        ]
        if found:
            return found
    return [base]


def _skipper(config: pytest.Config) -> Callable[[Path], bool]:
    """What `pytest` doesn't walk into or collect: `--ignore`, `--ignore-glob`, `norecursedirs`,
    `__pycache__` and virtual environments."""
    base = Path(config.invocation_params.dir)
    ignored = {Path(os.path.abspath(base / p)) for p in config.getoption("ignore") or []}
    globs = [os.path.abspath(base / p) for p in config.getoption("ignore_glob") or []]
    norecurse = list(config.getini("norecursedirs"))
    venvs = not config.getoption("collect_in_virtualenv")

    def skipped(path: Path) -> bool:
        if path in ignored or any(fnmatch.fnmatch(str(path), pattern) for pattern in globs):
            return True
        if not path.is_dir():
            return False
        return (
            path.name == "__pycache__"
            or (venvs and (path / "pyvenv.cfg").is_file())
            or any(matches(path, pattern) for pattern in norecurse)
        )

    return skipped


def clash_message(path: Path, others: Sequence[Path], name: str, root: Path) -> str:
    """What the failing test says: both files, the name, and what to change."""

    def shown(file: Path) -> str:
        try:
            return file.relative_to(root).as_posix()
        except ValueError:
            return str(file)

    named = ", ".join(shown(other) for other in others)
    return (
        f"{shown(path)} y {named} se importan con el mismo nombre de módulo, {name}: `pytest` "
        "sin argumentos se para al recogerlos juntos («import file mismatch»), aunque cada "
        "carpeta pase por separado. Cambia el nombre del fichero que hayas escrito tú."
    )


class ModuleNameClash(pytest.Item):
    """A test that fails with why its module clashes with another test file of the project."""

    def __init__(self, *, clash: str, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.clash = clash

    def runtest(self) -> None:
        pytest.fail(self.clash, pytrace=False)

    def reportinfo(self) -> tuple[Path, int | None, str]:
        return self.path, None, self.name


def _modules(items: Sequence[pytest.Item]) -> dict[Path, pytest.Module]:
    """The modules of this run's tests, by path."""
    modules: dict[Path, pytest.Module] = {}
    for item in items:
        module = item.getparent(pytest.Module)
        if module is not None:
            modules.setdefault(module.path, module)
    return modules


def _by_name(config: pytest.Config) -> dict[str, list[Path]]:
    """Every test file `pytest` without arguments collects, by the name it imports it with."""
    by_name: dict[str, list[Path]] = {}
    for path in collected_files(_roots(config), config.getini("python_files"), _skipper(config)):
        by_name.setdefault(module_name(path), []).append(path)
    return by_name


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if os.environ.get(ACCEPTANCE_VARIABLE) == "1" or config.getoption("importmode") == "importlib":
        return
    modules = _modules(items)
    by_name = _by_name(config) if modules else {}
    for path, module in modules.items():
        name = module_name(path)
        others = [other for other in by_name.get(name, []) if other not in modules]
        if others:
            clash = clash_message(path, others, name, config.rootpath)
            items.append(ModuleNameClash.from_parent(module, name=CLASH_TEST, clash=clash))
