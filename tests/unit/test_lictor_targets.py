"""The plugin that runs only the tests of the scenarios a run of the red check judges."""

from types import SimpleNamespace
from typing import Any

import pytest

from lictor.adapters.config.profiles.python_uv import lictor_targets


def _item(*tags: str) -> SimpleNamespace:
    return SimpleNamespace(iter_markers=lambda: [SimpleNamespace(name=t) for t in tags])


def _config(deselected: list[Any]) -> SimpleNamespace:
    def told(items: list[Any]) -> None:
        deselected.extend(items)

    return SimpleNamespace(hook=SimpleNamespace(pytest_deselected=told))


def test_it_keeps_only_the_tests_of_the_scenarios_told(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lictor_targets, "TARGETS", ["ENR-005", "ENR-007"])
    first, other, second = _item("ENR-005", "lento"), _item("ENR-001"), _item("ENR-007")
    items: list[Any] = [first, other, second]
    deselected: list[Any] = []

    lictor_targets.pytest_collection_modifyitems(_config(deselected), items)

    assert (items, deselected) == ([first, second], [other])


@pytest.mark.parametrize(
    "tags",
    [
        [(), ("x",)],  # the tags don't reach the marks
        [("ENR-005",), ("ENR-001",)],  # one scenario told has no test: deselecting would lose it
    ],
)
def test_unless_each_scenario_keeps_a_test_everything_runs(
    monkeypatch: pytest.MonkeyPatch, tags: list[tuple[str, ...]]
) -> None:
    monkeypatch.setattr(lictor_targets, "TARGETS", ["ENR-005", "ENR-007"])
    items: list[Any] = [_item(*t) for t in tags]
    deselected: list[Any] = []

    lictor_targets.pytest_collection_modifyitems(_config(deselected), items)

    assert (len(items), deselected) == (2, [])


def test_without_its_variable_it_does_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lictor_targets, "TARGETS", None)
    items: list[Any] = [_item("ENR-001")]

    lictor_targets.pytest_collection_modifyitems(_config([]), items)

    assert len(items) == 1


def test_it_reads_the_scenarios_from_its_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(lictor_targets.VARIABLE, '["ENR-005", "ENR-007"]')
    assert lictor_targets._from_environment() == ["ENR-005", "ENR-007"]
    monkeypatch.delenv(lictor_targets.VARIABLE)
    assert lictor_targets._from_environment() is None
