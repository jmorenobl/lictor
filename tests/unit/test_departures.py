"""What a test's steps opened or launched, as the plugin lists it and as a person reads it."""

import pytest

from lictor.domain.departures import (
    Departure,
    acting,
    departures_text,
    other_value,
    parse_departures,
    survivors_text,
)

WEB = Departure("when", "connect", "127.0.0.1:41233")
KUBECTL = Departure("then", "launch", "kubectl")


def test_what_the_plugin_lists_is_read_in_its_order() -> None:
    text = '[["when", "connect", "127.0.0.1:41233"], ["then", "launch", "kubectl"]]'

    assert parse_departures(text) == (WEB, KUBECTL)
    assert parse_departures("") == ()


@pytest.mark.parametrize(
    "entry",
    [
        '["when", "connect"]',
        '["when", "connect", 5]',
        '["before", "connect", "x"]',
        '["when", "read", "x"]',
        '"when"',
        "3",
    ],
)
def test_an_entry_that_isnt_one_is_left_out_and_the_rest_stay(entry: str) -> None:
    assert parse_departures(f'[{entry}, ["then", "launch", "kubectl"]]') == (KUBECTL,)


@pytest.mark.parametrize("text", ["{", '{"when": 1}', "3", "null"])
def test_what_isnt_a_list_says_nothing(text: str) -> None:
    assert parse_departures(text) == ()


def test_only_a_when_and_a_then_act() -> None:
    assert acting((Departure("given", "launch", "initdb"), WEB, KUBECTL)) == (WEB, KUBECTL)


def test_each_place_is_told_once_by_what_was_done() -> None:
    again = Departure("then", "connect", "127.0.0.1:41233")
    other = Departure("then", "connect", "/run/x.sock")
    git = Departure("when", "launch", "git")

    assert departures_text((WEB,)) == "se conectó a 127.0.0.1:41233"
    assert departures_text((KUBECTL,)) == "lanzó `kubectl`"
    assert departures_text((KUBECTL, WEB, again, other, git)) == (
        "se conectó a 127.0.0.1:41233, /run/x.sock; lanzó `kubectl`, `git`"
    )


def test_the_values_are_named_only_when_the_profile_told_them() -> None:
    assert other_value(("121", "ES")) == "con otro valor en lugar de «121», «ES»"
    assert survivors_text(("estudio-jorge",)) == (
        "con otro valor en lugar de «estudio-jorge» sigue pasando: Lictor no distingue una entrada "
        "o una negación de un valor que no se compara"
    )
    assert survivors_text(()).startswith(
        "con otro valor en lugar de alguno de los de su escenario sigue pasando: "
    )
