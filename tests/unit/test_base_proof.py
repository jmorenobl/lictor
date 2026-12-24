"""What the test base proves of each service, from its cases with and without it (ADR-0030)."""

from typing import Any

import pytest

from lictor.domain.base_proof import (
    PieceResult,
    Uncovered,
    WithdrawGroup,
    WithdrawPlan,
    base_detail,
    base_problems,
    base_warnings,
    case_id,
    cost,
    counting,
    group_results,
    piece_outcome,
    withdraw_groups,
    withdraw_plan,
)
from lictor.domain.model import TestCaseResult
from lictor.domain.services import Declared, ExternalService, Service


def _service(name: str) -> Service:
    return Service(name, "sirve", "listo")


def _outside(name: str, *env: str) -> ExternalService:
    return ExternalService(name, "listo", env)


def _case(name: str, status: Any = "passed", message: str | None = None) -> TestCaseResult:
    return TestCaseResult(name, "base", status, message)


WAITING = _case("espera", "skipped", "lictor: espera a A-1")


@pytest.mark.parametrize(
    ("services", "expected"),
    [
        ([_service("a"), _service("b")], [("a",), ("b",)]),
        ([_outside("a", "X"), _outside("b", "Y")], [("a",), ("b",)]),
        ([_outside("a", "X"), _outside("b", "Y"), _outside("c", "X")], [("a", "c"), ("b",)]),
        # `c` shares with both, which don't share with each other.
        ([_outside("a", "X"), _outside("b", "Y"), _outside("c", "Y", "X")], [("a", "b", "c")]),
        ([_outside("a"), _outside("b"), _service("c")], [("a",), ("b",), ("c",)]),
        ([], []),
    ],
)
def test_only_services_from_outside_that_share_a_variable_go_together(
    services: list[Declared], expected: list[tuple[str, ...]]
) -> None:
    groups = withdraw_groups(services, {"a", "b", "c"})

    assert [group.ids for group in groups] == expected


def test_a_group_says_what_it_withholds_and_what_is_shared() -> None:
    services = [_outside("a", "X", "Z", "X"), _outside("b", "Y", "X"), _service("c"), _outside("d")]

    assert withdraw_groups(services, {"a", "b", "c", "d"}) == [
        WithdrawGroup(("a", "b"), ("X", "Z", "Y"), ("X",)),
        WithdrawGroup(("c",)),
        WithdrawGroup(("d",), withdrawable=False),
    ]
    assert withdraw_groups(services, {"c"}) == [WithdrawGroup(("c",))]


def test_the_plan_settles_what_needs_no_run() -> None:
    services = [
        _service("correo"),
        _service("cola"),
        _outside("pago", "PAGO"),
        _outside("mudo"),
        _service("cache"),
        _service("suelto"),
    ]
    uncovered = (Uncovered("cache", "fase 5"), Uncovered("cli", "aún no"))

    plan = withdraw_plan(
        services, ("correo", "cola", "cache"), ("correo", "pago", "mudo", "cache"), uncovered
    )

    assert plan == WithdrawPlan(
        (WithdrawGroup(("correo",)), WithdrawGroup(("pago",), ("PAGO",))),
        (
            PieceResult("cache", "aceptado"),
            PieceResult("cli", "aceptado"),
            PieceResult("cola", "sin_usar"),
            PieceResult("mudo", "no_retirable"),
        ),
    )


def test_an_accepted_service_the_acceptance_alone_needs_is_no_problem() -> None:
    plan = withdraw_plan([_service("a")], ("a",), (), (Uncovered("a", "x"),))

    assert plan.settled == (PieceResult("a", "aceptado"),)


def test_an_accepted_service_goes_with_the_one_it_shares_with_and_is_told_apart() -> None:
    services = [_outside("a", "X"), _outside("b", "X")]
    uncovered = (Uncovered("b", "fase 5"),)

    [group] = withdraw_plan(services, (), ("a", "b"), uncovered).groups

    assert group.ids == ("a", "b")
    assert group_results(group, "demostrado", ("base::t",), uncovered) == (
        PieceResult("a", "demostrado", ("base::t",), ("a", "b")),
    )
    alone = WithdrawGroup(("a",))
    assert group_results(alone, "pasa_sin", (), ()) == (PieceResult("a", "pasa_sin"),)


@pytest.mark.parametrize(
    ("before", "withdrawn", "expected"),
    [
        ([_case("t")], [_case("t", "failure")], ("demostrado", ("base::t",))),
        ([_case("t")], [_case("t", "error")], ("demostrado", ("base::t",))),
        ([_case("t")], [_case("t")], ("pasa_sin", ())),
        ([_case("t")], [_case("t", "skipped")], ("se_salta", ("base::t",))),
        # One that fails is enough, whatever the others do.
        (
            [_case("t"), _case("u")],
            [_case("t", "skipped"), _case("u", "failure")],
            ("demostrado", ("base::u",)),
        ),
        # One that only skips isn't covered up by one that still passes.
        (
            [_case("t"), _case("u")],
            [_case("t", "skipped"), _case("u")],
            ("se_salta", ("base::t",)),
        ),
        # A module that can't be collected gives an error of its own, and none of its tests.
        ([_case("t")], [_case("modulo", "error")], ("demostrado", ("base::modulo",))),
        ([_case("t")], [_case("modulo", "skipped")], ("se_salta", ("base::t",))),
        # What didn't pass before proves nothing by failing now.
        (
            [_case("t"), _case("u", "skipped")],
            [_case("t"), _case("u", "failure")],
            ("pasa_sin", ()),
        ),
        # Two cases of one name pass only when both do, and are named once.
        (
            [_case("t"), _case("t")],
            [_case("t", "failure"), _case("t", "error")],
            ("demostrado", ("base::t",)),
        ),
        ([_case("t")], [_case("t"), _case("t", "skipped")], ("se_salta", ("base::t",))),
        # A case that waits for a scenario doesn't count, before or after.
        ([_case("t"), WAITING], [_case("t"), WAITING], ("pasa_sin", ())),
        ([_case("t"), _case("espera")], [_case("t"), WAITING], ("pasa_sin", ())),
        ([WAITING], [WAITING], ("no_dijo_nada", ())),
        ([_case("t", "skipped")], [_case("t", "failure")], ("no_dijo_nada", ())),
        ([_case("t"), _case("t", "failure")], [_case("t")], ("no_dijo_nada", ())),
        ([_case("t"), _case("t", "error")], [_case("t")], ("no_dijo_nada", ())),
        ([_case("t")], None, ("no_dijo_nada", ())),
        ([_case("t")], [], ("no_dijo_nada", ())),
    ],
)
def test_what_a_run_without_a_service_showed(
    before: list[TestCaseResult],
    withdrawn: list[TestCaseResult] | None,
    expected: tuple[str, tuple[str, ...]],
) -> None:
    assert piece_outcome(before, withdrawn) == expected


def test_a_case_is_named_with_its_class_if_it_has_one() -> None:
    assert case_id(TestCaseResult("t", "mod")) == "mod::t"
    assert case_id(TestCaseResult("t")) == "t"
    assert counting([_case("t"), WAITING]) == (_case("t"),)


def test_each_outcome_is_told_by_what_it_asks_of_the_person() -> None:
    results = [
        PieceResult("a", "demostrado", ("base::t",)),
        PieceResult("b", "pasa_sin"),
        PieceResult("c", "se_salta", ("base::t",)),
        PieceResult("d", "sin_usar"),
        PieceResult("e", "no_dijo_nada"),
        PieceResult("f", "no_retirable"),
        PieceResult("g", "aceptado"),
    ]

    assert base_problems(results, []) == (
        "la base pasa sin `b`: ningún test suyo lo usa",
        "la base se salta sin `c`: en un run sería un verde vacío",
        "la base no necesita `d`, que la aceptación sí: añádelo a los `needs` de su control con un "
        "test que lo use, o dilo en `base.uncovered` con su motivo",
    )
    groups = [WithdrawGroup(("a", "b"), ("X", "Y"), ("X", "Y")), WithdrawGroup(("c",), ("Z",))]
    assert base_warnings(results, groups) == (
        "retirado `e`, la base no dijo nada: no se sabe si lo usa",
        "`f` no se puede retirar: no declara variables",
        "`a` y `b`: retirados juntos (comparten `X`, `Y`)",
    )


def test_a_service_from_outside_is_told_by_the_variables_that_were_withheld() -> None:
    """It is still up: a test may reach it without them, and Lictor can't know."""
    results = [
        PieceResult("a", "pasa_sin"),
        PieceResult("b", "se_salta", ("t",)),
        PieceResult("c", "pasa_sin"),
    ]
    groups = [WithdrawGroup(("a", "b"), ("X", "Y"), ("X",)), WithdrawGroup(("c",))]

    assert base_problems(results, groups) == (
        "la base pasa sin las variables de `a` (`X`, `Y`): o ningún test suyo lo usa, o lo alcanza "
        "sin ellas. Si es lo segundo, dilo en `base.uncovered` con su motivo",
        "la base se salta sin las variables de `b` (`X`, `Y`): en un run sería un verde vacío",
        "la base pasa sin `c`: ningún test suyo lo usa",
    )


def test_the_detail_says_what_failed_without_each_service_and_what_was_left_out() -> None:
    results = [
        PieceResult("a", "demostrado", ("t1", "t2")),
        PieceResult("b", "demostrado", ("t1", "t2", "t3", "t4")),
        PieceResult("c", "no_dijo_nada"),
    ]

    assert base_detail(results, [Uncovered("d", "fase 5")], 5, 48_400) == (
        "falla sin `a` (t1, t2); falla sin `b` (t1, t2 y 2 más); sin cubrir `d`: fase 5; "
        "5 ejecuciones, 48 s"
    )
    assert cost(1, 600) == "1 ejecución, 1 s"
    assert cost(2, 1_000_000) == "2 ejecuciones, 1000 s"
    three = [PieceResult("a", "demostrado", ("t1", "t2", "t3"))]
    assert base_detail(three, [], 1, 0).startswith("falla sin `a` (t1, t2 y 1 más); ")


def test_the_record_holds_the_result_whole() -> None:
    assert PieceResult("a", "demostrado", ("t",), ("a", "b")).record() == {
        "outcome": "demostrado",
        "cases": ["t"],
        "group": ["a", "b"],
    }
