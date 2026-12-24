"""What a test's steps opened or launched, and what Lictor can say of it (0.39.0, ADR-0031).

The profile's impostor hears, in its control run, each connection opened and each process launched
while a step runs. It says where to, and nothing else: not that the product was there, nor that it
runs in another process. A test that calls no code from its When nor its Then and opens or launches
something there can't be proved by Lictor, and no retry changes it: a person reads what Lictor saw
of it, which these texts tell with the same words everywhere.
"""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Literal

How = Literal["connect", "launch"]
StepKind = Literal["given", "when", "then"]
# The values of a scenario that did something, by their text: None when none did, and empty when
# some did and the profile didn't say which.
Names = tuple[str, ...] | None

_KINDS: Final[tuple[StepKind, ...]] = ("given", "when", "then")
_HOW: Final[tuple[How, ...]] = ("connect", "launch")


@dataclass(frozen=True)
class Departure:
    """A connection a kind of step opened (`host:port`, or a socket's path), or a process it
    launched (the program, never its arguments)."""

    step: StepKind
    how: How
    to: str


@dataclass(frozen=True)
class ValuesSeen:
    """What a test did with another value in place of each of its scenario's: those an assertion
    of its Then caught, those it went on passing with, and the rest: it failed some other way, or
    that run told nothing."""

    caught: Names = None
    survived: Names = None
    failed: Names = None


NO_VALUES: Final = ValuesSeen()


def parse_departures(text: str) -> tuple[Departure, ...]:
    """What the plugin listed as JSON, `[step, how, where to]` each; what isn't that is left out."""
    try:
        raw = json.loads(text or "[]")
    except ValueError:
        return ()
    found = (_departure(entry) for entry in raw) if isinstance(raw, list) else ()
    return tuple(departure for departure in found if departure is not None)


def _departure(entry: object) -> Departure | None:
    match entry:
        case [step, how, str(to)] if step in _KINDS and how in _HOW:
            return Departure(step, how, to)
    return None


def acting(found: Sequence[Departure]) -> tuple[Departure, ...]:
    """Those of a When or a Then: what a Given opens only prepares."""
    return tuple(departure for departure in found if departure.step != "given")


def departures_text(found: Sequence[Departure]) -> str:
    """«se conectó a 127.0.0.1:41233; lanzó `kubectl`»: each place once."""
    connected = dict.fromkeys(d.to for d in found if d.how == "connect")
    launched = dict.fromkeys(f"`{d.to}`" for d in found if d.how == "launch")
    told = [f"se conectó a {', '.join(connected)}"] if connected else []
    return "; ".join([*told, *([f"lanzó {', '.join(launched)}"] if launched else [])])


def other_value(names: tuple[str, ...]) -> str:
    """«con otro valor en lugar de «121»»; unnamed when the profile didn't say which."""
    which = ", ".join(f"«{name}»" for name in names) or "alguno de los de su escenario"
    return f"con otro valor en lugar de {which}"


def survivors_text(names: tuple[str, ...]) -> str:
    """What a test that passes with those values changed says, and what it doesn't: the same
    words in every note (O8)."""
    return (
        f"{other_value(names)} sigue pasando: Lictor no distingue una entrada o una negación de "
        "un valor que no se compara"
    )
