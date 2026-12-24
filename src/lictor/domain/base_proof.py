"""The project's test base: the person's tests that go through its plumbing (0.39.0, ADR-0029)."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Uncovered:
    """A service or an entry point the person says the base doesn't cover, and why."""

    piece: str
    why: str


@dataclass(frozen=True)
class Base:
    """The control that runs the base, and where its tests are, which no agent writes."""

    control: str
    paths: tuple[str, ...]
    uncovered: tuple[Uncovered, ...] = ()
