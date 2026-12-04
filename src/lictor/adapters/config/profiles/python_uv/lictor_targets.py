"""Runs only the tests of some scenarios, for the red check's runs that judge them alone.

Lictor copies this file into the verification environment, so it runs where Lictor isn't installed
and must import nothing of it; it runs in the project's interpreter, so it stays valid back to
Python 3.9. Without its variable it does nothing. With it, a JSON list of scenario IDs, it keeps
the tests whose marks (pytest-bdd's, from the scenario's tags) name one of them, and deselects the
rest; only when each scenario keeps a test: if one has none, the tags don't tell its test apart,
and every test runs, as without the variable. Lictor reads which tests ran from the report and
decides nothing from this plugin.
"""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from typing import Any

import pytest

VARIABLE = "LICTOR_TARGETS"


def kept_for(items: Sequence[Any], wanted: Sequence[str]) -> list[Any] | None:
    """The tests of `wanted`, or None when some scenario of it has no test to keep."""
    names = [{mark.name for mark in item.iter_markers()} for item in items]
    if any(not any(sid in found for found in names) for sid in wanted):
        return None
    return [item for item, found in zip(items, names) if found & set(wanted)]


def _from_environment() -> list[str] | None:
    told = os.environ.get(VARIABLE)
    if not told:
        return None
    return [str(sid) for sid in json.loads(told)]


TARGETS = _from_environment()


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Keep only the tests of the scenarios told, when their tags tell each of them apart."""
    if not TARGETS:
        return
    kept = kept_for(items, TARGETS)
    if kept is None:
        return
    keep = {id(item) for item in kept}
    dropped = [item for item in items if id(item) not in keep]
    if dropped:
        config.hook.pytest_deselected(items=dropped)
    items[:] = kept
