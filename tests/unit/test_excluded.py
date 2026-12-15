"""The pending scenarios a run leaves out, and why (0.33.0)."""

from lictor.domain.excluded import (
    excluded_for,
    merge_excluded,
    to_assert_left,
    to_assert_outcome,
)


def test_the_reducer_joins_both_and_held_wins() -> None:
    """M3: what a person held is never asked about at the end."""
    current = {"A": "held", "B": "to_assert"}

    merged = merge_excluded(current, {"A": "to_assert", "B": "held", "C": "to_assert"})

    assert merged == {"A": "held", "B": "held", "C": "to_assert"}
    assert current == {"A": "held", "B": "to_assert"}, "the reducer changes neither side"


def test_the_reducer_keeps_what_it_has_without_an_update() -> None:
    assert merge_excluded(None, None) == {}
    assert merge_excluded({"A": "to_assert"}, None) == {"A": "to_assert"}
    assert merge_excluded(None, {"A": "held"}) == {"A": "held"}
    assert merge_excluded({"A": "to_assert"}, {"A": "to_assert"}) == {"A": "to_assert"}


def test_what_is_left_out_for_each_reason() -> None:
    excluded = {"A": "held", "B": "to_assert", "C": "to_assert"}

    assert excluded_for(excluded, "held") == ["A"]
    assert excluded_for(excluded, "to_assert") == ["B", "C"]
    assert excluded_for(None, "held") == []


def test_what_is_left_to_assert_is_what_still_isn_t_green() -> None:
    excluded = {"A": "held", "B": "to_assert", "C": "to_assert"}

    assert to_assert_left(excluded, {"B": "green", "C": "pending"}) == ["C"]
    assert to_assert_left(excluded, {}) == ["B", "C"]
    assert to_assert_left(None, {}) == []


def test_the_outcome_names_what_a_person_didnt_assert_and_the_way_on() -> None:
    """M4 of the third review: pending, asked again by the next run here, or a fresh driver."""
    assert to_assert_outcome(["A"]) == (
        "Sin afirmar: A. Su test pasa, Lictor no pudo probar que compruebe el resultado y la "
        "persona no lo afirmó: queda pendiente. El run siguiente en este worktree te volverá a "
        "preguntar. Corrige el test a mano y relanza, o empieza con un driver fresco que lo "
        "juzgue de nuevo: `lictor run --new --branch <nombre> --replace` desde el checkout "
        "principal, que juzga tal como esté el test que HEAD ya tenga, sin reescribirlo."
    )
    assert to_assert_outcome(["A", "B"]).startswith(
        "Sin afirmar: A, B. Sus tests pasan, Lictor no pudo probar que comprueben el resultado y "
        "la persona no los afirmó: quedan pendientes."
    )
