"""What the next major of pytest removes is an error in the project's own tests (S44).

pytest marks what it will remove in its next major with `PytestRemovedIn<N+1>Warning`, a warning
while the major is N, and an error once it is N+1. A test the agent writes with one passes every
control, and fails when the project updates pytest, or in a CI that runs with `-W error`.

Every verification command loads it with the profile's plugins. It leaves the driver's tests as
they are, which are sealed and judged by the acceptance: in the acceptance, which Lictor marks
(`LICTOR_ACCEPTANCE`), it does nothing, and in any other run that collects them (as `suite`, all
the tests together) it lifts its filter for each test under `paths.driver`, which Lictor gives
in `LICTOR_DRIVER`. Its filter goes before the project's own `filterwarnings`, which come after it
and win: a person who ignores those warnings in the project's configuration decided so.

It runs in the project's interpreter, so it is written for Python 3.9.
"""

from __future__ import annotations

import os
from collections.abc import Generator, Sequence
from pathlib import Path

import pytest

# Lictor sets it in every run of the acceptance, and only there, as `lictor_outcome` reads it.
ACCEPTANCE_VARIABLE = "LICTOR_ACCEPTANCE"
# `paths.driver`, relative to the project, joined by `:`: Lictor sets it in every command.
DRIVER_VARIABLE = "LICTOR_DRIVER"
_ENTRY_KEY = pytest.StashKey[str]()


def next_removal() -> str | None:
    """The name of the warning of what the next major removes, if this pytest has one."""
    major = int(pytest.__version__.split(".")[0])
    name = f"PytestRemovedIn{major + 1}Warning"
    return name if hasattr(pytest, name) else None


def driver_paths(value: str) -> list[str]:
    """The driver's folders or files, as `LICTOR_DRIVER` gives them, without trailing slashes."""
    return [path.strip("/") for path in value.split(":") if path.strip("/")]


def is_driver(relative: str, paths: Sequence[str]) -> bool:
    """Whether a path relative to the project is one of the driver's, or inside one."""
    return any(relative == path or relative.startswith(f"{path}/") for path in paths)


def pytest_configure(config: pytest.Config) -> None:
    name = next_removal()
    if name is not None and os.environ.get(ACCEPTANCE_VARIABLE) != "1":
        entry = f"error::pytest.{name}"
        config.getini("filterwarnings").insert(0, entry)
        config.stash[_ENTRY_KEY] = entry


def _of_driver(item: pytest.Item) -> bool:
    paths = driver_paths(os.environ.get(DRIVER_VARIABLE, ""))
    if not paths:
        return False
    root = Path(item.config.invocation_params.dir)
    try:
        relative = Path(item.path).resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return False
    return is_driver(relative, paths)


@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_runtest_protocol(item: pytest.Item) -> Generator[None, None, None]:
    """Run a driver's test with the project's filters alone, as the acceptance runs it.

    pytest reads `filterwarnings` again for each test, so taking the entry out around the test
    leaves the rest of the run as it was.
    """
    entry = item.config.stash.get(_ENTRY_KEY, None)
    filters = item.config.getini("filterwarnings")
    lifted = entry is not None and entry in filters and _of_driver(item)
    if lifted:
        filters.remove(entry)
    try:
        yield
    finally:
        if lifted:
            filters.insert(0, entry)
