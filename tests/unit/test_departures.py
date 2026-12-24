"""What a test's steps opened or launched, as the plugin lists it and as a person reads it."""

import pytest

from lictor.domain.departures import (
    Departure,
    acting,
    at_services,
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


@pytest.mark.parametrize(
    ("found", "service"),
    [
        (WEB, "api"),
        (Departure("then", "connect", "localhost:41233"), "api"),
        (Departure("when", "connect", "127.0.1.1:41233"), "api"),
        (Departure("when", "connect", "[::1]:41233"), "api"),
        (Departure("when", "connect", "127.0.0.1:4123"), ""),
        (Departure("when", "connect", "10.0.0.1:41233"), ""),
        (Departure("when", "connect", "db.127.0.0.1:41233"), ""),
        (Departure("when", "connect", "/run/x.sock"), ""),
        (Departure("when", "launch", "127.0.0.1:41233"), ""),
    ],
    ids=["v4", "name", "v4-other", "v6", "port", "machine", "suffix", "socket", "launched"],
)
def test_only_a_connection_to_a_port_lictor_gave_here_names_a_service(
    found: Departure, service: str
) -> None:
    [seen] = at_services((found,), {41233: "api", 41234: "cola"})

    assert (seen.service, seen.step, seen.how, seen.to) == (
        service,
        found.step,
        found.how,
        found.to,
    )


def test_a_place_says_the_service_that_listens_there() -> None:
    api = at_services((WEB, KUBECTL), {41233: "api"})

    assert departures_text(api) == (
        "se conectó a 127.0.0.1:41233 (el servicio `api`); lanzó `kubectl`"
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
