"""The project's test base: the person's tests that go through its plumbing (0.39.0).

`Base` is what the project declares (ADR-0029). What the base proves is that a service is really
there: its control, which passes on HEAD, runs again with one service withdrawn, and has to fail
(ADR-0030). This module says which services are withdrawn together, what each run showed, and how
it is told; it runs nothing.
"""

from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from typing import Final, Literal

from lictor.domain.model import TestCaseResult
from lictor.domain.person_tests import read_mark
from lictor.domain.services import Declared, ExternalService

BASE_CHECK: Final = "Base de pruebas"
# How many of the cases that proved a service its line names.
_CASES_SHOWN: Final = 2

type PieceOutcome = Literal[
    "demostrado",
    "pasa_sin",
    "se_salta",
    "no_dijo_nada",
    "no_retirable",
    "sin_usar",
    "aceptado",
]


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


@dataclass(frozen=True)
class WithdrawGroup:
    """The services one run withdraws at once, and the variables it doesn't inherit.

    `shared` are the variables more than one of them names, which is why they go together. One
    Lictor doesn't start and that names no variable can't be withdrawn: nothing would change.
    """

    ids: tuple[str, ...]
    variables: tuple[str, ...] = ()
    shared: tuple[str, ...] = ()
    withdrawable: bool = True


@dataclass(frozen=True)
class PieceResult:
    """What the base proved of a piece, by which cases, and what was withdrawn with it."""

    piece: str
    outcome: PieceOutcome
    cases: tuple[str, ...] = ()
    group: tuple[str, ...] = ()

    def record(self) -> dict[str, object]:
        return {"outcome": self.outcome, "cases": list(self.cases), "group": list(self.group)}


@dataclass(frozen=True)
class WithdrawPlan:
    """What is withdrawn, a run per group, and what is settled without running anything."""

    groups: tuple[WithdrawGroup, ...]
    settled: tuple[PieceResult, ...]


def withdraw_groups(services: Sequence[Declared], needed: Collection[str]) -> list[WithdrawGroup]:
    """How the services of `needed` are withdrawn: each one Lictor starts alone, and those it
    doesn't start together when they share a variable, also through another."""
    groups: list[list[Declared]] = []
    for service in services:
        if service.id in needed:
            groups = _with(groups, service)
    order = [service.id for service in services]
    built = [_group(sorted(group, key=lambda s: order.index(s.id))) for group in groups]
    return sorted(built, key=lambda group: order.index(group.ids[0]))


def _with(groups: Sequence[list[Declared]], service: Declared) -> list[list[Declared]]:
    """The groups with a service in: one that shares with several joins them all."""
    apart: list[list[Declared]] = []
    joined = [service]
    for group in groups:
        if any(_share(service, other) for other in group):
            joined += group
        else:
            apart.append(group)
    return [*apart, joined]


def _share(one: Declared, other: Declared) -> bool:
    return bool(set(_variables(one)) & set(_variables(other)))


def _variables(service: Declared) -> tuple[str, ...]:
    return service.env if isinstance(service, ExternalService) else ()


def _group(services: Sequence[Declared]) -> WithdrawGroup:
    named = [name for service in services for name in dict.fromkeys(_variables(service))]
    variables = tuple(dict.fromkeys(named))
    return WithdrawGroup(
        tuple(service.id for service in services),
        variables,
        tuple(name for name in variables if named.count(name) > 1),
        withdrawable=bool(variables) or not isinstance(services[0], ExternalService),
    )


def withdraw_plan(
    services: Sequence[Declared],
    acceptance: Collection[str],
    control: Collection[str],
    uncovered: Sequence[Uncovered],
) -> WithdrawPlan:
    """What to withdraw from the base's control, which needs `control`, and what is known before:
    what the person accepted, what the acceptance needs and the base doesn't, and what can't be
    withdrawn. An accepted service is still withdrawn with those it shares a variable with."""
    accepted = _accepted(uncovered)
    settled = [PieceResult(left.piece, "aceptado") for left in uncovered]
    unused = set(acceptance) - set(control) - accepted
    settled += [PieceResult(s.id, "sin_usar") for s in services if s.id in unused]
    asked = [g for g in withdraw_groups(services, control) if not accepted.issuperset(g.ids)]
    settled += [PieceResult(g.ids[0], "no_retirable") for g in asked if not g.withdrawable]
    return WithdrawPlan(tuple(g for g in asked if g.withdrawable), tuple(settled))


def _accepted(uncovered: Iterable[Uncovered]) -> set[str]:
    return {left.piece for left in uncovered}


def group_results(
    group: WithdrawGroup,
    outcome: PieceOutcome,
    cases: tuple[str, ...],
    uncovered: Sequence[Uncovered],
) -> tuple[PieceResult, ...]:
    """What withdrawing a group says of each of its services the person didn't accept."""
    accepted = _accepted(uncovered)
    together = group.ids if len(group.ids) > 1 else ()
    return tuple(
        PieceResult(piece, outcome, cases, together) for piece in group.ids if piece not in accepted
    )


def case_id(case: TestCaseResult) -> str:
    """How a case of the base is named, in what is kept of it and in what is told."""
    return f"{case.classname}::{case.name}" if case.classname else case.name


def counting(cases: Iterable[TestCaseResult]) -> tuple[TestCaseResult, ...]:
    """The cases that count: one that waits for a scenario (ADR-0026) proves nothing yet."""
    return tuple(case for case in cases if read_mark(case) is None)


def piece_outcome(
    before: Sequence[TestCaseResult], withdrawn: Sequence[TestCaseResult] | None
) -> tuple[PieceOutcome, tuple[str, ...]]:
    """What the base showed without a service, against what it did with it, and in which cases.

    A case that didn't exist before and fails also proves it: a module that can't be collected
    without the service gives one error of its own and none of its tests. Without a report, or
    without a case that passed before, nothing was told.
    """
    passing = _passing(before)
    if not withdrawn or not passing:
        return "no_dijo_nada", ()
    after = counting(withdrawn)
    skipped = set(_ids(before)) - set(passing)
    failed = tuple(name for name in _ids(after, "failure", "error") if name not in skipped)
    if failed:
        return "demostrado", failed
    same = {*_passing(after), *(set(_ids(withdrawn)) - set(_ids(after)))}
    changed = tuple(name for name in passing if name not in same)
    return ("se_salta", changed) if changed else ("pasa_sin", ())


def _ids(cases: Iterable[TestCaseResult], *statuses: str) -> tuple[str, ...]:
    """The names of the cases, once each and in order; only those that ended so, if told."""
    kept = (case for case in cases if not statuses or case.status in statuses)
    return tuple(dict.fromkeys(case_id(case) for case in kept))


def _passing(cases: Sequence[TestCaseResult]) -> tuple[str, ...]:
    """The names every case of which passed."""
    other = _ids(cases, "failure", "error", "skipped")
    return tuple(name for name in _ids(cases) if name not in other)


_PROBLEMS: Final = {
    "pasa_sin": "la base pasa sin `{piece}`: ningún test suyo lo usa",
    "se_salta": "la base se salta sin `{piece}`: en un run sería un verde vacío",
    "sin_usar": (
        "la base no necesita `{piece}`, que la aceptación sí: añádelo a los `needs` de su control "
        "con un test que lo use, o dilo en `base.uncovered` con su motivo"
    ),
}
# One Lictor doesn't start is still up: only how to reach it was withdrawn.
_PROBLEMS_OUTSIDE: Final = {
    **_PROBLEMS,
    "pasa_sin": (
        "la base pasa sin las variables de `{piece}` ({variables}): o ningún test suyo lo usa, o "
        "lo alcanza sin ellas. Si es lo segundo, dilo en `base.uncovered` con su motivo"
    ),
    "se_salta": (
        "la base se salta sin las variables de `{piece}` ({variables}): en un run sería un verde "
        "vacío"
    ),
}
_WARNINGS: Final = {
    "no_dijo_nada": "retirado `{piece}`, la base no dijo nada: no se sabe si lo usa",
    "no_retirable": "`{piece}` no se puede retirar: no declara variables",
}


def base_problems(
    results: Iterable[PieceResult], groups: Iterable[WithdrawGroup]
) -> tuple[str, ...]:
    """What of the base proves nothing and stops the run, a sentence each. Of a service Lictor
    doesn't start it says what was withdrawn, its variables, and no more."""
    withheld = {piece: group.variables for group in groups for piece in group.ids}
    return tuple(
        _problem(result, withheld.get(result.piece, ()))
        for result in results
        if result.outcome in _PROBLEMS
    )


def _problem(result: PieceResult, variables: Sequence[str]) -> str:
    texts = _PROBLEMS_OUTSIDE if variables else _PROBLEMS
    return texts[result.outcome].format(piece=result.piece, variables=_ticked(variables, ", "))


def base_warnings(
    results: Iterable[PieceResult], groups: Iterable[WithdrawGroup]
) -> tuple[str, ...]:
    """What the base couldn't tell, and what was only proved together."""
    untold = [
        _WARNINGS[result.outcome].format(piece=result.piece)
        for result in results
        if result.outcome in _WARNINGS
    ]
    together = [
        f"{_ticked(group.ids, ' y ')}: retirados juntos (comparten {_ticked(group.shared, ', ')})"
        for group in groups
        if group.shared
    ]
    return (*untold, *together)


def base_detail(
    results: Iterable[PieceResult], uncovered: Iterable[Uncovered], runs: int, duration_ms: int
) -> str:
    """What the base proved, what the person left out of it and why, and what it cost."""
    proved = [
        f"falla sin `{result.piece}` ({some_cases(result.cases)})"
        for result in results
        if result.outcome == "demostrado"
    ]
    left = [f"sin cubrir `{one.piece}`: {one.why}" for one in uncovered]
    return "; ".join([*proved, *left, cost(runs, duration_ms)])


def cost(runs: int, duration_ms: int) -> str:
    """How many runs, and how long they took."""
    return f"{runs} {'ejecución' if runs == 1 else 'ejecuciones'}, {round(duration_ms / 1000)} s"


def some_cases(cases: Sequence[str]) -> str:
    """The first cases that proved a service, and how many more there are."""
    rest = len(cases) - _CASES_SHOWN
    shown = ", ".join(cases[:_CASES_SHOWN])
    return f"{shown} y {rest} más" if rest > 0 else shown


def _ticked(names: Iterable[str], between: str) -> str:
    return between.join(f"`{name}`" for name in names)
