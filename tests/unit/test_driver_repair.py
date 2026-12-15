"""The driver's retry repairs its attempt (second part of 0.33.0, ADR-0025, point 7)."""

import pytest

from lictor.domain.driver_rejections import DriverRejection
from lictor.domain.driver_repair import (
    ENVIRONMENT,
    FROM_HEAD,
    GONE,
    IDS_MAX_CHARS,
    JUDGED,
    TAMPERED,
    UNCHANGED,
    UNREADABLE,
    HeadReason,
    RepairBase,
    base_after_call,
    base_after_red,
    base_from_record,
    bounded_ids,
    repair_block,
    repair_measure,
)
from lictor.domain.driver_verdict import RED_RULE, RESPECIFIED, STUB_IMPOSTOR, judged


@pytest.mark.parametrize(
    ("failed_at", "tree", "expected"),
    [
        ("escenarios", "t1", RepairBase(tree="t1")),
        # F2: L0 still cuts, and the repair works on the same tree to fix what L0 found.
        ("L0-supresiones", "t1", RepairBase(tree="t1")),
        # N1: an environment that changed while the tree was judged doesn't trust the tree.
        ("L0-entorno", "t1", RepairBase(reason=ENVIRONMENT)),
        ("suite_caida", "t1", RepairBase(tree="t1")),
        ("L0-estado", "t1", RepairBase(reason=TAMPERED)),
        ("regla_del_rojo", "head", RepairBase(reason=UNCHANGED)),
        ("regla_del_rojo", None, RepairBase(reason=UNCHANGED)),
    ],
)
def test_a_red_checks_rejection_leaves_its_tree_unless_it_tampered_or_is_heads(
    failed_at: str, tree: str | None, expected: RepairBase
) -> None:
    assert base_after_red(failed_at, tree, "head") == expected


@pytest.mark.parametrize(
    ("failed_at", "expected"),
    [
        ("mapeo", RepairBase(reason=JUDGED)),
        ("escenarios", RepairBase(reason=JUDGED)),
        ("L0-supresiones", RepairBase(reason=JUDGED)),
        # What changed outside the copy is still not trusted, HEAD's driver or not.
        ("L0-estado", RepairBase(reason=TAMPERED)),
        ("L0-entorno", RepairBase(reason=ENVIRONMENT)),
    ],
)
def test_attempt_0s_rejection_leaves_heads_driver_as_the_attempt_to_repair(
    failed_at: str, expected: RepairBase
) -> None:
    """0.36.0: HEAD's driver judged with no agent call has no tree of its own, and its copy is
    the attempt, not a start over."""
    base = base_after_red(failed_at, None, "head", judged_head=True)

    assert base == expected
    assert base.holds_attempt is (expected.reason == JUDGED)
    assert base_from_record(base.record()) == base


def test_a_copy_holds_the_attempt_with_its_tree_or_as_heads_judged_driver() -> None:
    assert RepairBase(tree="t1").holds_attempt
    assert RepairBase(reason=JUDGED).holds_attempt
    assert not RepairBase(reason=UNCHANGED).holds_attempt
    assert not FROM_HEAD.holds_attempt


def test_the_repair_after_attempt_0_repairs_the_judged_driver() -> None:
    """Fable's review: not «tu copia parte del proyecto … escribe el driver», and the tests a
    person decides are kept as they are, since the copy has them."""
    previous = DriverRejection(0, "mapeo", tests=(("C", RESPECIFIED),), accepted=("A",))

    block = repair_block(RepairBase(reason=JUDGED), [previous], "Falta el test de B")

    parts = block.split("\n\n")
    assert parts[0] == (
        "Tu copia tiene el driver del proyecto, que Lictor ya juzgó sin llamar a ningún agente: "
        "repáralo. Corrige lo que se dice abajo y conserva lo demás; Lictor vuelve a juzgar el "
        "driver entero."
    )
    assert parts[1].startswith("En el driver de HEAD (sin agente) el rojo aceptó los tests de A.")
    assert parts[2] == "El driver del proyecto falló:\nFalta el test de B"
    assert parts[3] == "No cambies los tests de C: los decide una persona."
    assert block.endswith("rehaz un fichero entero en vez de repararlo, sin cambiar esos tests.")


def test_a_kept_tree_keeps_what_lictor_discarded_from_it() -> None:
    """N2: the repair is told what its copy lacks of what the attempt wrote."""
    assert base_after_red("escenarios", "t1", "head", ["conftest.py"]) == RepairBase(
        tree="t1", discarded=("conftest.py",)
    )
    assert base_after_red("L0-estado", "t1", "head", ["conftest.py"]) == RepairBase(reason=TAMPERED)


def test_a_call_rejected_before_any_red_leaves_nothing_and_says_why() -> None:
    assert base_after_call("L0-estado") == RepairBase(reason=TAMPERED)
    assert base_after_call("L0-rutas") == RepairBase(reason=UNREADABLE)
    assert base_after_call(None) == RepairBase(reason=UNREADABLE)


def test_the_state_keeps_the_base_as_two_fields_and_reads_back_only_what_it_knows() -> None:
    base = RepairBase(tree="t1", discarded=("conftest.py",))

    assert base_from_record(base.record()) == base
    assert base_from_record(RepairBase(reason=GONE).record()) == RepairBase(reason=GONE)
    assert FROM_HEAD.record() == {
        "driver_base_tree": None,
        "driver_head_reason": None,
        "driver_base_discarded": [],
    }
    no_tree = {"driver_base_tree": None, "driver_base_discarded": ["conftest.py"]}
    assert base_from_record(no_tree) == FROM_HEAD
    assert base_from_record({}) == FROM_HEAD
    weird = {"driver_base_tree": "", "driver_head_reason": "otro"}
    assert base_from_record(weird) == FROM_HEAD
    assert base_from_record({"driver_base_tree": 3}) == FROM_HEAD


def test_the_ids_are_named_while_they_fit_and_the_rest_counted() -> None:
    assert bounded_ids(["A", "B"]) == "A, B"
    assert bounded_ids(["AAAA", "BBBB", "CCCC"], max_chars=12) == "AAAA, BBBB y 1 más"
    assert bounded_ids(["AAAA", "BBBB"], max_chars=3) == "2 escenarios"
    assert bounded_ids(["AAAA", "BBBB"], max_chars=3, noun="rutas") == "2 rutas"
    many = [f"S-{n:03}" for n in range(200)]
    assert len(bounded_ids(many)) <= IDS_MAX_CHARS + len(" y 200 más")


_PREVIOUS = DriverRejection(
    1,
    "escenarios",
    tests=(("B", STUB_IMPOSTOR), ("C", RESPECIFIED)),
    accepted=("A", "D"),
)


def test_a_repair_hears_its_copy_holds_the_attempt_and_what_the_red_accepted() -> None:
    block = repair_block(RepairBase(tree="t1"), [_PREVIOUS], "Falló escenarios\n- B: ...")

    parts = block.split("\n\n")
    assert parts[0].startswith("Tu copia tiene el driver del intento anterior tal como lo dejó:")
    assert parts[1] == (
        "En el intento 1 el rojo aceptó los tests de A, D. Es información, no un veredicto que se "
        "conserve: cada intento se juzga entero, y un test aceptado que deje de serlo es una "
        "regresión."
    )
    assert parts[2] == "El intento anterior falló:\nFalló escenarios\n- B: ..."
    assert parts[3] == "No cambies los tests de C: los decide una persona."
    assert "rehaz un fichero entero" not in block


@pytest.mark.parametrize("kind", ["mapeo", "suite_caida"])
def test_a_problem_of_the_whole_driver_lets_the_repair_redo_a_file(kind: str) -> None:
    """M7: a tree wrong at its root (an import that fails) shouldn't anchor the repair."""
    previous = DriverRejection(1, kind)

    block = repair_block(RepairBase(tree="t1"), [previous], "x")

    assert block.endswith("si hace falta, rehaz un fichero entero en vez de repararlo.")
    assert "rehaz" not in repair_block(RepairBase(reason=TAMPERED), [previous], "x")


def test_a_whole_redo_keeps_the_tests_a_person_decides() -> None:
    """N9: «rehaz un fichero entero» and «no cambies los tests de X» say which one rules."""
    previous = DriverRejection(1, "mapeo", tests=(("C", RESPECIFIED),))

    block = repair_block(RepairBase(tree="t1"), [previous], "x")

    assert "No cambies los tests de C: los decide una persona." in block
    assert block.endswith("rehaz un fichero entero en vez de repararlo, sin cambiar esos tests.")


@pytest.mark.parametrize(
    ("reason", "why"),
    [
        (TAMPERED, "porque el estado de la ejecución cambió fuera de tu copia"),
        (ENVIRONMENT, "porque el entorno de verificación cambió fuera de tu copia"),
        (UNCHANGED, "porque el intento anterior no cambió nada"),
        (UNREADABLE, "porque no se pudo leer lo que dejó el intento anterior"),
        (GONE, "porque lo que dejó el intento anterior ya no se conserva"),
    ],
)
def test_a_retry_from_head_says_why(reason: HeadReason, why: str) -> None:
    """I1: a judged rejection with tests left to a person, and a copy that starts over: the block
    never tells it to keep tests its copy may not have, and never blames it (N9)."""
    block = repair_block(RepairBase(reason=reason), [_PREVIOUS], "x")

    assert block.startswith(
        "Tu copia parte del proyecto tal como está, sin nada del intento anterior, "
        f"{why}: escribe el driver."
    )
    assert "No cambies" not in block
    assert "HEAD" not in block
    assert (
        "Lictor no pudo probar los tests de C y los dejaba a una persona: si tu copia no los "
        "tiene, escríbelos de nuevo; Lictor vuelve a juzgarlos."
    ) in block


def test_without_a_reason_or_a_rejection_it_only_says_where_it_starts() -> None:
    assert repair_block(FROM_HEAD, [], "x") == (
        "Tu copia parte del proyecto tal como está, sin nada del intento anterior: escribe el "
        "driver.\n\nEl intento anterior falló:\nx"
    )


def test_a_copy_with_the_attempt_names_what_lictor_discarded_from_it() -> None:
    """N2: «tal como lo dejó» isn't true when Lictor took paths out of it."""
    base = RepairBase(tree="t1", discarded=("conftest.py", "enlace"))

    block = repair_block(base, [], "")

    assert block == (
        "Tu copia tiene el driver del intento anterior tal como lo dejó, sin lo que Lictor "
        "descartó porque no puedes escribirlo (conftest.py, enlace): repáralo. Corrige lo que se "
        "dice abajo y conserva lo demás; Lictor vuelve a juzgar el driver entero."
    )


def test_after_an_l0_rejection_it_tells_what_the_last_judged_attempt_accepted() -> None:
    """N5: an `L0-*` rejection in between judged nothing; the accepted and the tests left to a
    person are the last judged attempt's, and the kind is the last one's."""
    l0 = DriverRejection(2, "L0-supresiones")

    block = repair_block(RepairBase(tree="t2"), [_PREVIOUS, l0], "x")

    assert "En el intento 1 el rojo aceptó los tests de A, D." in block
    assert "No cambies los tests de C: los decide una persona." in block


def test_the_block_is_bounded_by_the_error_and_each_list() -> None:
    ids = tuple(f"S-{n:03}" for n in range(300))
    previous = DriverRejection(
        1, "mapeo", tests=tuple((sid, RESPECIFIED) for sid in ids), accepted=ids
    )

    block = repair_block(RepairBase(tree="t1"), [previous], "e" * 4000)

    assert len(block) < 4000 + 2 * IDS_MAX_CHARS + 800
    assert "y 2" in block


def test_a_repair_is_measured_against_what_the_attempt_before_accepted() -> None:
    judgement = judged([("A", "red"), ("B", RED_RULE), ("C", "red")])

    measure = repair_measure("t1", 3, ("A", "B"), judgement)

    assert measure == {
        "from_tree": "t1",
        "files_changed": 3,
        "accepted_before": 2,
        "accepted_after": 2,
        "regressions": ["B"],
    }


def test_an_attempt_rejected_before_its_tests_were_judged_accepts_nothing_countable() -> None:
    """P-A4 of the 0.33.0 pass: `mapeo` judged no test; neither 0 accepted nor no regression."""
    measure = repair_measure("t1", 1, ("A",), None)

    assert measure == {
        "from_tree": "t1",
        "files_changed": 1,
        "accepted_before": 1,
        "accepted_after": None,
        "regressions": None,
    }
