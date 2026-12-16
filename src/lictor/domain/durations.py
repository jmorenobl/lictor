"""How long each control took across a run's verifications (S14), and against its budget.

A run's cost is mostly its agent calls and its verifications; the report already says each
verification's total. A control that grows slow, or one whose time varies widely, shows by its own
runs: how many, the median, the 95th percentile by nearest rank and the slowest.

A control, or the acceptance, may declare `budget_s`, the suite's budget (0.38.0): the seconds its
command should take. A run never fails by it: each run above it is told, and `lictor check` with
the work closed runs it again and fails only when both runs are above (`enforce_budget`).
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from statistics import median_low

from lictor.domain.progress import duration_text
from lictor.domain.verdicts import budget_seconds, over_budget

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


_BUDGET_HEADER = (
    "| Control | Presupuesto | Ejecuciones | Por encima | La más lenta |",
    "|---|---|---|---|---|",
)
NO_BUDGET = "- *Ningún control tiene presupuesto de la suite (`budget_s`).*"


@dataclass(frozen=True)
class BudgetUse:
    """The runs of one control with a budget in a run: how many, how many above it, the worst."""

    control_id: str
    budget_s: int
    runs: int
    over: int
    worst_ms: int

    def row(self) -> str:
        return (
            f"| {self.control_id} | {self.budget_s} s | {self.runs} | {self.over} | "
            f"{budget_seconds(self.worst_ms)} |"
        )


@dataclass
class Budgets:
    """Each control's runs against the budget it ran with, as the journal kept it."""

    _by_control: dict[str, list[tuple[int, int]]] = field(default_factory=dict)

    def add(self, control_id: str, duration_ms: int, budget_s: int | None) -> None:
        """Count a run; one without a budget isn't any budget's."""
        if budget_s is not None:
            self._by_control.setdefault(control_id, []).append((duration_ms, budget_s))

    def uses(self) -> list[BudgetUse]:
        """Each control's use, by its id, against the last budget it ran with."""
        return [_use(cid, runs) for cid, runs in sorted(self._by_control.items())]

    def lines(self) -> list[str]:
        """The section of `report.md`: a row for each control with a budget."""
        uses = self.uses()
        if not uses:
            return [NO_BUDGET]
        return [
            *_BUDGET_HEADER,
            *(use.row() for use in uses),
            "",
            "*Un run nunca falla por tiempo: `lictor check`, con el trabajo cerrado, ejecuta otra "
            "vez lo que pasa de su presupuesto y falla solo si las dos ejecuciones pasan.*",
        ]

    def summary_lines(self) -> list[str]:
        """The line of «Resumen» when something went above its budget; none otherwise."""
        over = [use for use in self.uses() if use.over]
        if not over:
            return []
        named = ", ".join(
            f"{use.control_id} ({use.over} de {use.runs}, la más lenta "
            f"{budget_seconds(use.worst_ms)} de {use.budget_s} s)"
            for use in over
        )
        return [f"- **Por encima del presupuesto de la suite**: {named}"]


def _use(control_id: str, runs: list[tuple[int, int]]) -> BudgetUse:
    over = sum(1 for ms, budget in runs if over_budget(ms, budget))
    return BudgetUse(control_id, runs[-1][1], len(runs), over, max(ms for ms, _ in runs))


@dataclass(frozen=True)
class OverBudget:
    """A control, or the acceptance, that `lictor check` saw above its budget.

    `second_ms` is the second run's time, only with the work closed; `failed` says whether both
    runs were above it, which fails a control that passed.
    """

    control_id: str
    budget_s: int
    first_ms: int
    second_ms: int | None = None
    failed: bool = False

    def line(self) -> str | None:
        """What `check` prints under the control's line; nothing when it failed by it: the
        failure already says both runs."""
        took = f"{budget_seconds(self.first_ms)} de {self.budget_s} s"
        if self.second_ms is None:
            return (
                f"por encima de su presupuesto de la suite ({took}): con el trabajo cerrado "
                "fallaría"
            )
        if self.failed:
            return None
        return (
            f"por encima de su presupuesto de la suite ({took}); la segunda ejecución, "
            f"{budget_seconds(self.second_ms)}, no: pasa"
        )


def head_budget_lines(runs: Sequence[tuple[str, int, int]]) -> tuple[list[str], list[str]]:
    """What `doctor` says of each control's run on HEAD against its budget: those within it, and
    those above it, which warn and never stop anything."""
    within = [
        f"{cid} {budget_seconds(ms)} de {budget} s"
        for cid, ms, budget in runs
        if not over_budget(ms, budget)
    ]
    over = [
        f"{cid} tardó {budget_seconds(ms)}, por encima de su presupuesto de la suite de "
        f"{budget} s: un run no falla por ello; `lictor check`, con el trabajo cerrado, sí"
        for cid, ms, budget in runs
        if over_budget(ms, budget)
    ]
    return within, over
