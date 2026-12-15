"""A driver HEAD already holds is judged before any agent writes one (0.36.0, ADR-0025)."""

from collections.abc import Iterator

import pytest

from lictor.domain.driver_head import judges_head_first, may_judge_head_first, named_in
from lictor.domain.rules import ScenarioClass

_PENDING: dict[str, ScenarioClass] = {"IVA-001": "green", "IVA-002": "new", "IVA-003": "new"}


def test_an_id_is_named_by_its_normalized_form_whole() -> None:
    texts = ["def test_iva_002():\n", "# see IVA-0030 and xiva_003\n"]

    assert named_in(texts, ["IVA-002", "IVA-003"]) == {"IVA-002"}


def test_an_id_is_named_in_any_of_the_texts_and_at_their_edges() -> None:
    texts = ["iva_003", "", "class Test_IVA_002:"]

    assert named_in(texts, ["IVA-002", "IVA-003", "IVA-004"]) == {"IVA-002", "IVA-003"}


def test_nothing_is_named_without_texts_or_ids() -> None:
    assert named_in([], ["IVA-001"]) == frozenset()
    assert named_in(["iva_001"], []) == frozenset()


def test_the_search_stops_once_every_id_is_named() -> None:
    read: list[str] = []

    def texts() -> Iterator[str]:
        for text in ("iva_001", "iva_002", "never read"):
            read.append(text)
            yield text

    assert named_in(texts(), ["IVA-001"]) == {"IVA-001"}
    assert read == ["iva_001"]


def test_heads_driver_is_judged_first_when_it_names_every_pending_scenario() -> None:
    assert judges_head_first(_PENDING, (), {"IVA-002", "IVA-003"}) is True


@pytest.mark.parametrize(
    ("classes", "retired", "named"),
    [
        # One pending scenario it doesn't name.
        (_PENDING, (), {"IVA-002"}),
        # A green reopened: its test is existing code to rewrite.
        ({**_PENDING, "IVA-001": "reopened"}, (), {"IVA-001", "IVA-002", "IVA-003"}),
        # Something retired: its commit carries `Lictor-Retired` (S2).
        (_PENDING, ("IVA-009",), {"IVA-002", "IVA-003"}),
        # Nothing pending: point 2's run, not attempt 0.
        ({"IVA-001": "green"}, (), {"IVA-001"}),
    ],
    ids=["sin-nombrar", "reabierto", "retirado", "nada-pendiente"],
)
def test_otherwise_the_agent_writes_the_driver_first(
    classes: dict[str, ScenarioClass], retired: tuple[str, ...], named: set[str]
) -> None:
    assert judges_head_first(classes, retired, named) is False


def test_heads_driver_may_be_judged_first_only_with_no_green_reopened_or_retired() -> None:
    """Checked before reading HEAD's driver files: nothing to search for otherwise."""
    pending: dict[str, ScenarioClass] = {"A": "green", "B": "new"}

    assert may_judge_head_first(pending, ())
    assert not may_judge_head_first(pending, ("C",))
    assert not may_judge_head_first({**pending, "C": "reopened"}, ())
