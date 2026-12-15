"""What a complexity report leaves above its limit, and how the refactor hears of it (ADR-0013).

The report is every function with its value; the limit is the control's. What is above the limit
is two numbers that removing or splitting code never raises unfairly: `excess`, what the functions
above the limit exceed it by, summed, and `peak`, what the worst of them exceeds it by. A refactor
may raise neither; one that lowers them without reaching the limit improves the code.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from lictor.domain.code_measures import (
    ALONE,
    GREEN_SUBJECT,
    WHOLE_PROJECT,
    RefactorBlock,
    Subject,
    named_lines,
)
from lictor.domain.reports import ComplexityReport, FunctionComplexity


@dataclass(frozen=True)
class OverLimit:
    """The functions above a limit, most complex first, what they exceed it by, and the
    complexity of every function summed."""

    limit: int
    functions: tuple[FunctionComplexity, ...] = ()
    # Every function's complexity summed: a layer that removes nothing raises it (S42). None in
    # what a checkpoint of 0.27.0 kept.
    total: int | None = None

    @property
    def excess(self) -> int:
        return sum(f.complexity - self.limit for f in self.functions)

    @property
    def peak(self) -> int:
        return max((f.complexity - self.limit for f in self.functions), default=0)


def over_limit(report: ComplexityReport, limit: int) -> OverLimit:
    """The functions of a report above `limit`, most complex first, then by file and line."""
    above = sorted(
        (f for f in report.functions if f.complexity > limit),
        key=lambda f: (-f.complexity, f.file, f.line),
    )
    return OverLimit(limit, tuple(above), report.total)


def function_line(function: FunctionComplexity) -> str:
    """One function as a message names it."""
    return f"{function.file}:{function.line} `{function.function}`: {function.complexity}"


def named_functions(functions: Sequence[FunctionComplexity], ids: Sequence[str] = ()) -> list[str]:
    """The lines of a list of functions, the first `NAMED` by name, each with its id if given,
    and the rest counted."""
    return named_lines(functions, function_line, ids)


def over_limit_reason(over: OverLimit) -> str:
    """Why a complexity control fails: which functions go above its limit."""
    count = len(over.functions)
    head = (
        f"Una función supera la complejidad de {over.limit}:"
        if count == 1
        else f"{count} funciones superan la complejidad de {over.limit}:"
    )
    return "\n".join([head, *named_functions(over.functions)])


def refactor_complexity_text(
    over: OverLimit | None,
    named: Sequence[FunctionComplexity],
    command: str | None,
    ids: Sequence[str] = (),
    subject: Subject = GREEN_SUBJECT,
) -> str:
    """The lines of the refactor's prompt on complexity: what the green left, and how to measure.

    `named` are the functions above the limit on the lines the scenario changed (F84): those are
    what is asked; the rest is counted apart. With no measure of the green there is nothing to
    name, and saying the list is empty would be false. With one, an empty list is said: kept
    silent, the agent estimates by eye (F60). The rule is said with it: the refactor feared the
    discard more than anything (F60). Every function named is the goal (0.36.0): the threshold,
    not «at least one».
    """
    if over is None:
        return ""
    return RefactorBlock(
        f"Complejidad, con un límite de {over.limit} por función, en {subject.changed}, medida "
        f"en {subject.measured}:",
        named_functions(named, ids),
        f"Cada una es tu objetivo: tiene que quedar en {over.limit} o menos. Si una no puede "
        "bajar sin cambiar el comportamiento, salir de lo que puedes tocar o empeorar otra "
        "medida, déjala y di por qué en la línea LICTOR: OPEN (abajo).",
        f"- Ninguna función de {subject.changed} supera el límite.",
        "La verificación descarta el refactor si deja por encima del límite más que el verde, en "
        "total o en la peor función, en todo el proyecto, o si sube la complejidad total del "
        f"proyecto (la suma de todas sus funciones{_green_total(over)}) sin quitar código "
        "repetido ni complejidad por encima del límite: cada ayudante nuevo suma 1. Mejorar una "
        "función sin llegar al límite no se descarta.",
        f"Mídela tú con `{command}`, {ALONE} {WHOLE_PROJECT}" if command else None,
    ).text()


def _green_total(over: OverLimit) -> str:
    return "" if over.total is None else f", {over.total} en el verde"


def implementer_complexity_text(limit: int, command: str | None) -> str:
    """The line of the implementer's prompt when a complexity control blocks: its limit.

    Only a control that blocks reaches the implementer: one that measures is the refactor's.
    """
    how = f" Mídela con `{command}`." if command else ""
    return (
        f"- La verificación exige que ninguna función supere una complejidad ciclomática de "
        f"{limit}.{how}"
    )


def describe_over(count: int, limit: int, peak: int) -> str:
    """What a complexity measure says in one phrase, as `report.md` and `check` show it."""
    if count == 0:
        return f"ninguna función supera {limit}"
    worst = f"la peor, {limit + peak}"
    if count == 1:
        return f"1 función supera {limit} ({worst})"
    return f"{count} funciones superan {limit} ({worst})"
