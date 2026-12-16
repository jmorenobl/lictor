"""How long each control took across a run's verifications (S14).

A run's cost is mostly its agent calls and its verifications; the report already says each
verification's total. A control that grows slow, or one whose time varies widely, shows by its own
runs: how many, the median, the 95th percentile by nearest rank and the slowest.
"""

import math
from dataclasses import dataclass, field
from statistics import median_low

from lictor.domain.progress import duration_text

_P95 = 0.95
_HEADER = ("| Control | Ejecuciones | Mediana | p95 | Máximo |", "|---|---|---|---|---|")


@dataclass(frozen=True)
class ControlDurations:
    """The runs of one control in a run, and how long they took."""

    control_id: str
    runs: int
    median_ms: int
    p95_ms: int
    max_ms: int


@dataclass
class Durations:
    """Each control's durations, as the journal's verifications give them."""

    _by_control: dict[str, list[int]] = field(default_factory=dict)

    def add(self, control_id: str, duration_ms: int) -> None:
        self._by_control.setdefault(control_id, []).append(duration_ms)

    def by_control(self) -> dict[str, list[int]]:
        """Each control's durations, in milliseconds, in the order they ran."""
        return {cid: list(ms) for cid, ms in self._by_control.items()}

    def stats(self) -> list[ControlDurations]:
        """Each control's runs, by its id."""
        return [_stats(cid, sorted(ms)) for cid, ms in sorted(self._by_control.items())]

    def lines(self) -> list[str]:
        """The section of `report.md`: a row for each control."""
        rows = [
            f"| {s.control_id} | {s.runs} | {duration_text(s.median_ms)} | "
            f"{duration_text(s.p95_ms)} | {duration_text(s.max_ms)} |"
            for s in self.stats()
        ]
        if not rows:
            return ["- *Ningún control ejecutado.*"]
        return [*_HEADER, *rows]


def _stats(control_id: str, ordered: list[int]) -> ControlDurations:
    p95 = ordered[math.ceil(_P95 * len(ordered)) - 1]
    return ControlDurations(control_id, len(ordered), median_low(ordered), p95, ordered[-1])
