"""An attempt repairs the one before it, after a gate that ran nothing of it (0.39.0, ADR-0025)."""

import pytest

from lictor.domain.attempt_repair import (
    IMPLEMENT_BASE,
    KEPT_GATES,
    RepairsTold,
    base_after_verify,
    implement_base,
    implement_record,
    repair_lines,
    with_status,
)
from lictor.domain.driver_repair import (
    FROM_HEAD,
    GONE,
    ONLY_DISCARDED,
    UNCHANGED,
    RepairBase,
    base_from_record,
)

_GATE = "L0-supresiones"
_VERIFIED_WHOLE = "Lictor verifica el intento entero de nuevo."


@pytest.mark.parametrize("gate", ["L0-supresiones", "L0-rutas"])
def test_a_gate_that_ran_nothing_leaves_the_tree_to_repair(gate: str) -> None:
    assert base_after_verify(gate, "t1", "head") == RepairBase(tree="t1", head="head")
    assert base_after_verify(gate, "t2", "head", ["uv.lock"], started_from="t1") == RepairBase(
        tree="t2", discarded=("uv.lock",), head="head"
    )


@pytest.mark.parametrize(
    "failed_at",
    [
        "L0-estado",
        "L0-entorno",
        "L0-sello",
        "L0-sin-cambios",
        "L0-alcance",
        "L0-regresión",
        "L0-una-puerta-nueva",
        "unit",
        "acceptance",
        None,
    ],
)
def test_anything_else_starts_from_head_as_always(failed_at: str | None) -> None:
    """A closed list: a gate nobody decided on starts from HEAD, and nothing new is told."""
    assert base_after_verify(failed_at, "t1", "head", ["uv.lock"]) == FROM_HEAD
    assert base_after_verify(failed_at, "head", "head") == FROM_HEAD
    assert frozenset({"L0-supresiones", "L0-rutas"}) == KEPT_GATES


@pytest.mark.parametrize("tree", ["head", "t0", None])
def test_a_tree_that_is_heads_or_its_own_base_repairs_nothing(tree: str | None) -> None:
    """P1-1: a repair that changed nothing would be handed over and rejected again as it is."""
    base = base_after_verify(_GATE, tree, "head", started_from="t0")

    assert base == RepairBase(reason=UNCHANGED)


@pytest.mark.parametrize("tree", ["head", "t0"])
def test_an_attempt_whose_every_change_was_discarded_says_so(tree: str) -> None:
    """O1 of the branch's review: «no cambió nada» denied the error told right after it."""
    base = base_after_verify("L0-rutas", tree, "head", ["uv.lock"], started_from="t0")

    assert base == RepairBase(reason=ONLY_DISCARDED)
    assert repair_lines(base, "L0-rutas", "el error").startswith(
        "Tu copia parte del proyecto tal como está, sin nada del intento anterior, porque todo lo "
        "que cambió eran rutas que no puedes escribir y Lictor lo descartó: implementa el "
        "escenario de nuevo.\n\n"
    )


@pytest.mark.parametrize(
    ("status", "cut"), [("max_turns", True), ("timeout", True), ("ok", False), (None, False)]
)
def test_the_base_knows_whether_its_attempt_was_cut(status: str | None, cut: bool) -> None:
    """O2: it travels with the tree, not with the run's last call."""
    base = with_status(RepairBase(tree="t1", head="h"), status)

    assert base == RepairBase(tree="t1", head="h", cut=cut)
    assert implement_base(implement_record(base)) == base
    assert with_status(FROM_HEAD, status) == FROM_HEAD


def test_the_state_reads_back_the_cut_and_the_head_only_with_a_tree() -> None:
    assert implement_record(RepairBase(tree="t1", head="h", cut=True)) == {
        "implement_base_tree": "t1",
        "implement_head_reason": None,
        "implement_base_discarded": [],
        "implement_base_cut": True,
        "implement_base_head": "h",
    }
    left = {"implement_base_cut": True, "implement_base_head": "h"}
    assert implement_base(left) == FROM_HEAD
    weird = {"implement_base_tree": "t1", "implement_base_cut": "no", "implement_base_head": 3}
    assert implement_base(weird) == RepairBase(tree="t1")


def test_the_state_keeps_the_base_apart_from_the_drivers() -> None:
    base = RepairBase(tree="t1", discarded=("uv.lock",))

    assert base.record(IMPLEMENT_BASE) == {
        "implement_base_tree": "t1",
        "implement_head_reason": None,
        "implement_base_discarded": ["uv.lock"],
    }
    assert base_from_record(base.record(IMPLEMENT_BASE), IMPLEMENT_BASE) == base
    assert base_from_record(base.record(), IMPLEMENT_BASE) == FROM_HEAD
    lost = RepairBase(reason=GONE)
    assert base_from_record(lost.record(IMPLEMENT_BASE), IMPLEMENT_BASE) == lost


def test_after_a_suppression_the_repair_removes_it_and_what_it_hid() -> None:
    assert repair_lines(RepairBase(tree="t1"), _GATE, "sobra `# noqa`") == (
        "Tu copia tiene tu intento anterior tal como lo dejaste: no lo rehagas. Lictor lo rechazó "
        "en L0-supresiones antes de ejecutar nada:\nsobra `# noqa`\n\n"
        "Quita cada supresión arreglando lo que tapaba: no la cambies por otra forma de callar la "
        "herramienta. Conserva lo demás y vuelve a pasar tus comprobaciones. "
        f"{_VERIFIED_WHOLE}"
    )


def test_after_a_route_the_repair_fits_what_is_left_without_what_was_discarded() -> None:
    base = RepairBase(tree="t1", discarded=("pyproject.toml", "uv.lock"))

    assert repair_lines(base, "L0-rutas", "rutas") == (
        "Tu copia tiene tu intento anterior tal como lo dejaste, sin lo que Lictor descartó porque "
        "no puedes escribirlo (pyproject.toml, uv.lock): no lo rehagas. Lictor lo rechazó en "
        "L0-rutas antes de ejecutar nada:\nrutas\n\n"
        "Lo que queda puede depender de lo descartado: ajústalo para que funcione sin ello, y "
        f"vuelve a pasar tus comprobaciones. {_VERIFIED_WHOLE}"
    )
    many = RepairBase(tree="t1", discarded=("a" * 700,))
    assert "(1 rutas)" in repair_lines(many, "L0-rutas", "rutas")


@pytest.mark.parametrize("gate", sorted(KEPT_GATES))
def test_after_a_cut_the_repair_finishes_the_scenario_too(gate: str) -> None:
    """P1-2: «keep the rest» lies about an attempt that didn't end."""
    told = repair_lines(RepairBase(tree="t1", cut=True), gate, "el error")

    assert told.endswith(
        "el error\n\nEl intento se cortó antes de acabar: termina el escenario y corrige además lo "
        f"que se dice arriba. {_VERIFIED_WHOLE}"
    )
    assert "Conserva lo demás" not in told


def test_a_copy_that_had_to_start_over_says_why() -> None:
    assert repair_lines(RepairBase(reason=GONE), _GATE, "el error") == (
        "Tu copia parte del proyecto tal como está, sin nada del intento anterior, porque lo que "
        "dejó el intento anterior ya no se conserva: implementa el escenario de nuevo.\n\n"
        "El intento anterior falló en L0-supresiones:\nel error"
    )


def test_without_a_base_asked_for_nothing_is_told() -> None:
    assert repair_lines(FROM_HEAD, "acceptance", "el error") == ""


def _implement(attempt: object, **data: object) -> dict[str, object]:
    return {"role": "implement", "attempt": attempt, **data}


def test_an_attempts_line_tells_what_it_repairs_and_what_rejected_that() -> None:
    told = RepairsTold()
    told.started("A", _implement(1, repairs=None))
    told.verified("A", _implement(1, failed_at="L0-rutas"))
    told.verified("B", _implement(1, failed_at="unit"))
    told.started("A", _implement(2, repairs=1))
    told.verified("A", _implement(2, failed_at=None))

    assert told.note("A", _implement(2)) == "; repara el intento 1, rechazado en L0-rutas"
    assert told.note("A", _implement(1)) == ""
    assert told.note("B", _implement(2)) == ""
    # The refactor of the green carries its attempt's number, and repairs nothing.
    assert told.note("A", {"role": "refactor", "attempt": 2}) == ""
    assert told.note(None, _implement(2)) == ""
    assert told.note("A", _implement("2")) == ""


def test_a_repair_whose_rejection_the_journal_lacks_names_only_the_attempt() -> None:
    told = RepairsTold()
    told.started("A", _implement(2, repairs=1))
    told.verified("A", {"role": "refactor", "attempt": 1, "failed_at": "unit"})
    told.verified(None, _implement(1, failed_at="unit"))
    told.verified("A", _implement(None, failed_at="unit"))

    assert told.note("A", _implement(2)) == "; repara el intento 1"


def test_a_call_made_again_from_head_repairs_nothing() -> None:
    told = RepairsTold()
    told.started("A", _implement(2, repairs=1))
    # None of these is a call of the implementer's second attempt.
    told.started("A", {"role": "refactor", "attempt": 2, "repairs": None})
    told.started(None, _implement(2, repairs=None))
    told.started("A", _implement(None, repairs=None))
    assert told.note("A", _implement(2)) == "; repara el intento 1"

    told.started("A", _implement(2, repairs=None))

    assert told.note("A", _implement(2)) == ""
