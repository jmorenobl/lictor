"""How much one invocation of `lictor run` may spend before it pauses (S61, ADR-0023).

The budget is checked between scenarios, never inside one: the scenario that crosses it ends,
and the run pauses before the next. It is checked before each call of the driver too (aip §9.1,
0.36.0): a run that already spent it pauses before writing the driver. It counts from each
invocation, so a resume gets a budget of its own, written in `lictor.json` or given with the
command.
"""

from dataclasses import dataclass
from datetime import datetime

from lictor.domain.progress import cost_text


@dataclass(frozen=True)
class Budget:
    """What one invocation may spend: dollars, minutes, both or neither."""

    cost_usd: float | None = None
    minutes: int | None = None


def budget_exceeded(
    budget: Budget, spent_usd: float, started: datetime, now: datetime
) -> str | None:
    """Why this invocation went past its budget, or None while it is within it."""
    minutes = int((now - started).total_seconds() // 60)
    past: list[str] = []
    if budget.cost_usd is not None and spent_usd >= budget.cost_usd:
        past.append(
            f"lleva {cost_text(spent_usd)} y su presupuesto es de {cost_text(budget.cost_usd)}"
        )
    if budget.minutes is not None and minutes >= budget.minutes:
        past.append(f"lleva {minutes} min y su presupuesto es de {budget.minutes} min")
    return f"esta invocación {', y '.join(past)}" if past else None


def budget_pause_text(detail: str, before_driver: bool) -> str:
    """What a pause for the budget says: where it stopped, and how the run goes on."""
    where = (
        "se detuvo antes de llamar al driver" if before_driver else "terminó el escenario en curso"
    )
    return (
        f"Ejecución pausada por presupuesto, sin penalizar ningún escenario: {where} y {detail}. "
        "Vuelve a lanzar `lictor run` para seguir, con otro presupuesto si hace falta."
    )
