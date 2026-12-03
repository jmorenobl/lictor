"""What the next major of pytest removes is an error in the project's own tests (S44).

pytest marks what it will remove in its next major with `PytestRemovedIn<N+1>Warning`, a warning
while the major is N, and an error once it is N+1. A test the agent writes with one passes every
control, and fails when the project updates pytest, or in a CI that runs with `-W error`.

Every verification command loads it with the profile's plugins, and it does nothing in the
acceptance, which Lictor marks (`LICTOR_ACCEPTANCE`): those tests are the driver's, and sealed.
Its filter goes before the project's own `filterwarnings`, which come after it and win: a person
who ignores those warnings in the project's configuration decided so.

It runs in the project's interpreter, so it is written for Python 3.9.
"""

from __future__ import annotations

import os

import pytest

# Lictor sets it in every run of the acceptance, and only there, as `lictor_outcome` reads it.
ACCEPTANCE_VARIABLE = "LICTOR_ACCEPTANCE"


def next_removal() -> str | None:
    """The name of the warning of what the next major removes, if this pytest has one."""
    major = int(pytest.__version__.split(".")[0])
    name = f"PytestRemovedIn{major + 1}Warning"
    return name if hasattr(pytest, name) else None


def pytest_configure(config: pytest.Config) -> None:
    name = next_removal()
    if name is not None and os.environ.get(ACCEPTANCE_VARIABLE) != "1":
        config.getini("filterwarnings").insert(0, f"error::pytest.{name}")
