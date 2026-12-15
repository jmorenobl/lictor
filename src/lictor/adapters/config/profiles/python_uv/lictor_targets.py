"""Runs only the tests of some scenarios, for the red check's runs that judge them alone.

Lictor copies this file into the verification environment, so it runs where Lictor isn't installed
and must import nothing of it; it runs in the project's interpreter, so it stays valid back to
Python 3.9. Without its variable it does nothing. With it, a JSON list with one entry per
scenario: `{"id": ..., "classname": ..., "name": ...}`, the test the red run's report gave for
it, or the bare ID when Lictor has no such report. It keeps each scenario's test by that identity,
as pytest's JUnit report writes it, which no hook of the project changes (0.36.0: a project whose
`pytest_bdd_apply_tag` returns True leaves pytest-bdd's marks out, and every run told to judge one
test ran them all). Failing that, it keeps the tests whose marks name a scenario. Only when each
scenario keeps a test: otherwise every test runs, as without the variable. Lictor reads which
tests ran from the report, says when a run wasn't alone, and decides nothing from this plugin.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Sequence
from typing import Any

import pytest

VARIABLE = "LICTOR_TARGETS"


def junit_identity(nodeid: str, prefix: str | None = None) -> tuple[str, str]:
    """The (classname, name) pytest's JUnit report gives a test of this node ID."""
    path, bracket, params = nodeid.partition("[")
    names = path.split("::")
    names[0] = re.sub(r"\.py$", "", names[0].replace("/", "."))
    names[-1] += bracket + params
    classnames = names[:-1]
    if prefix:
        classnames.insert(0, prefix)
    return ".".join(classnames), names[-1]


def _by_identity(
    items: Sequence[Any], wanted: Sequence[dict[str, str]], prefix: str | None
) -> list[Any] | None:
    """The tests the red run's report named, or None unless each scenario names one found."""
    identities = {(t.get("classname", ""), t.get("name", "")) for t in wanted}
    if not all("name" in t for t in wanted):
        return None
    found = [item for item in items if junit_identity(item.nodeid, prefix) in identities]
    reached = {junit_identity(item.nodeid, prefix) for item in found}
    return found if reached == identities else None


def _by_marks(items: Sequence[Any], ids: Sequence[str]) -> list[Any] | None:
    """The tests whose marks name a scenario, or None when some scenario has none."""
    names = [{mark.name for mark in item.iter_markers()} for item in items]
    if any(not any(sid in found for found in names) for sid in ids):
        return None
    return [item for item, found in zip(items, names) if found & set(ids)]


def kept_for(
    items: Sequence[Any], wanted: Sequence[dict[str, str]], prefix: str | None = None
) -> list[Any] | None:
    """The tests of `wanted`: by their identity, else by their marks; None when neither tells
    each scenario's test."""
    kept = _by_identity(items, wanted, prefix)
    if kept is not None:
        return kept
    return _by_marks(items, [t["id"] for t in wanted])


def _target(entry: str | dict[str, Any]) -> dict[str, str]:
    if isinstance(entry, str):
        return {"id": entry}
    return {str(key): str(value) for key, value in entry.items()}


def _from_environment() -> list[dict[str, str]] | None:
    told = os.environ.get(VARIABLE)
    if not told:
        return None
    return [_target(entry) for entry in json.loads(told)]


TARGETS = _from_environment()


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Keep only the tests of the scenarios told, when each of them can be told apart."""
    if not TARGETS:
        return
    prefix = getattr(config.option, "junitprefix", None)
    kept = kept_for(items, TARGETS, prefix)
    if kept is None:
        return
    keep = {id(item) for item in kept}
    dropped = [item for item in items if id(item) not in keep]
    if dropped:
        config.hook.pytest_deselected(items=dropped)
    items[:] = kept
