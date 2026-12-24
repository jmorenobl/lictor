"""The tests a seal accepted that no constant of the stubs moved from their red (0.39.0, R1).

A constant in the stubs' place that changes how a test fails shows the test reads what the code
gives. Two kinds of accepted test never had that: the ones of a driver that created no stub, where
no constant ran, and the ones that failed with their red's own signature under every constant
(`same_as_red`, S69). It informs: neither rejects a driver.
"""

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field

from lictor.domain.driver_verdict import RED
from lictor.domain.model import Event


@dataclass
class UnmovedTests:
    """The unmoved tests of the sealed driver, gathered event by event; each in one list."""

    # Accepted by their red alone, with no stub: «Tests que prueba un solo valor» lists them.
    red_only: list[str] = field(default_factory=list)
    # Accepted unchecked and unmoved: «Tests aceptados sin comprobar» lists them.
    unchecked: list[str] = field(default_factory=list)
    # Accepted though every constant left them failing as in the red.
    same: list[str] = field(default_factory=list)
    sealed: bool = False
    # Whether the journal can say it: a constant ran, or there was no stub for any.
    known: bool = False
    _same_as_red: list[str] | None = None

    def observe(self, event: Event) -> None:
        if event.type == "lictor.driver.measured.v1":
            raw = event.data.get("same_as_red")
            self._same_as_red = [str(sid) for sid in raw] if isinstance(raw, list) else None
        elif event.type == "lictor.driver.sealed.v1":
            self._sealed(event.data)

    def _sealed(self, data: Mapping[str, object]) -> None:
        no_stubs = data.get("stub_impostors") == 0
        self.sealed = True
        self.known = no_stubs or self._same_as_red is not None
        self.red_only = red_only(data)
        same = self._same_as_red or []
        unchecked = _with_verdict(data, "unchecked")
        self.unchecked = [sid for sid in unchecked if no_stubs or sid in same]
        self.same = [
            sid
            for sid in _with_verdict(data, "accepted")
            if sid in same and sid not in self.red_only
        ]

    def among(self, greens: Collection[str]) -> "UnmovedTests":
        """The same, of those green now."""
        only, unchecked, same = (
            [sid for sid in ids if sid in greens]
            for ids in (self.red_only, self.unchecked, self.same)
        )
        return UnmovedTests(only, unchecked, same, self.sealed, self.known)

    def count(self) -> int:
        return len(self.red_only) + len(self.unchecked) + len(self.same)

    def sealed_lines(self) -> list[str]:
        """What the terminal says at the seal; the unchecked ones have their own warning."""
        count = len(self.red_only) + len(self.same)
        if not count:
            return []
        if count == 1:
            return ["1 test aceptado sin que ninguna constante lo moviera."]
        return [f"{count} tests aceptados sin que ninguna constante los moviera."]


def red_only(sealed: Mapping[str, object]) -> list[str]:
    """The tests a seal accepted by their red alone: the driver created no stub (E2)."""
    if sealed.get("stub_impostors") != 0:
        return []
    return [sid for sid, judged in _judged(sealed).items() if judged.get("kind") == RED]


def _with_verdict(sealed: Mapping[str, object], verdict: str) -> list[str]:
    return [sid for sid, judged in _judged(sealed).items() if judged.get("verdict") == verdict]


def _judged(sealed: Mapping[str, object]) -> dict[str, Mapping[str, object]]:
    """What the seal keeps of each test (`DriverJudgement.record`), by its ID."""
    raw = sealed.get("scenarios")
    scenarios = raw if isinstance(raw, Mapping) else {}
    return {
        str(sid): judged for sid, judged in sorted(scenarios.items()) if isinstance(judged, Mapping)
    }
