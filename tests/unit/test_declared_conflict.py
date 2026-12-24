"""What an agent declares with `LICTOR: SPEC_CONFLICT`, judged by its shape (N1, N2 of 0.31.0)."""

import pytest

from lictor.domain.declared_conflict import (
    ConflictKind,
    DeclaredConflict,
    DeclaredConflicts,
    conflict_data,
    conflict_from_record,
    conflict_owners,
    conflict_record,
    conflict_subject,
    conflict_text,
    declaration_in,
    driver_declared_text,
    finished_line,
    judge_declaration,
    judged_answer,
    read_declaration,
    rejection_note,
    sealed_conflict_note,
    sealed_line,
    state_record,
    uncounted_note,
    with_sealed_conflict,
)
from lictor.domain.model import AgentRole, ConflictDeclaration

_PENDING = {"RIT-003", "RIT-004"}
_DRIVER = ("tests/acceptance",)


def _judge(text: str, role: AgentRole = "driver") -> DeclaredConflict:
    return judge_declaration(
        read_declaration(text), role=role, pending=_PENDING, driver_roots=_DRIVER
    )


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ('{"scenarios": ["CON-006", "RIT-003"], "reason": "choca"}', "scenarios"),
        ('{"driver": ["tests/acceptance/test_rit.py"]}', "driver"),
        ('{"rules": ["la forma de los stubs", "arquitectura"]}', "rules"),
        ('{"scenarios": ["CON-006"]}', "no_id"),
        ('{"driver": ["src/rit.py"]}', "no_id"),
        ('{"driver": ["../tests/acceptance/x.py"]}', "no_id"),
        ('{"driver": ["/tests/acceptance/x.py"]}', "no_id"),
        ('{"scenarios": [], "rules": [], "driver": []}', "empty"),
        ('{"rules": ["  ", ""]}', "empty"),
        ("{}", "empty"),
        ("ninguno que declarar", "unformed"),
        ("[1, 2]", "unformed"),
        ('{"scenarios": "RIT-003"}', "unformed"),
        ('{"scenarios": [3]}', "unformed"),
        ('{"reason": 7}', "unformed"),
        ("", "unformed"),
        pytest.param("[" * 200_000, "unformed", id="nested past the parser"),
    ],
)
def test_each_declaration_has_its_class(text: str, kind: ConflictKind) -> None:
    assert _judge(text).kind == kind


def test_a_pending_scenario_wins_over_everything_else_it_names() -> None:
    conflict = _judge('{"scenarios": ["CON-006"], "rules": ["a"], "driver": ["tests/acceptance"]}')
    assert conflict.kind == "driver"
    assert _judge('{"scenarios": ["RIT-003"], "rules": ["a"]}').kind == "scenarios"


def test_the_ids_are_split_into_pending_and_others_once_each() -> None:
    conflict = _judge('{"scenarios": ["CON-006", " RIT-003", "RIT-003", "SUS-003"]}')

    assert conflict.pending_ids == ("RIT-003",)
    assert conflict.other_ids == ("CON-006", "SUS-003")
    assert conflict.declaration.scenarios == ("CON-006", "RIT-003", "SUS-003")


def test_a_declaration_in_backticks_is_read() -> None:
    declaration = read_declaration(' `{"rules": ["a", "b"], "reason": " x "}` ')

    assert declaration == ConflictDeclaration(
        '`{"rules": ["a", "b"], "reason": " x "}`', True, rules=("a", "b"), reason="x"
    )


@pytest.mark.parametrize(
    ("kind_text", "driver_stops", "others_stop"),
    [
        ('{"scenarios": ["RIT-003"]}', True, True),
        ('{"driver": ["tests/acceptance/x.py"]}', True, True),
        ('{"rules": ["a"]}', True, True),
        ('{"scenarios": ["CON-006"]}', False, True),
        ("ninguno que declarar", False, True),
        ('{"scenarios": []}', False, False),
    ],
)
def test_what_stops_each_role(kind_text: str, driver_stops: bool, others_stop: bool) -> None:
    """The driver stops for what Lictor can check; the implementer and the refactor for anything
    but an empty one, as before the shape existed (F2 of the review)."""
    assert _judge(kind_text, "driver").stops is driver_stops
    assert _judge(kind_text, "implement").stops is others_stop
    assert _judge(kind_text, "refactor").stops is others_stop


def test_the_last_line_with_the_mark_is_the_declaration() -> None:
    answer = (
        'LICTOR: SPEC_CONFLICT {"rules": ["a"]}\n'
        "texto\n"
        '  `LICTOR: SPEC_CONFLICT {"scenarios": ["RIT-003"]}`  \n'
        "más texto"
    )

    found = declaration_in(answer)

    assert found is not None
    assert found.scenarios == ("RIT-003",)
    assert declaration_in("sin marca\nLICTOR: OTRA") is None


def _own(text: str, role: AgentRole = "implement") -> DeclaredConflict:
    return judge_declaration(
        read_declaration(text), role=role, pending={"RIT-003"}, driver_roots=_DRIVER
    )


@pytest.mark.parametrize("role", ["implement", "refactor"])
def test_a_reason_alone_is_a_conflict_about_the_agents_own_scenario(role: AgentRole) -> None:
    """I2 of the code review: «impossible on its own» names no other scenario, and stops."""
    conflict = _own('{"scenarios": [], "rules": [], "driver": [], "reason": "IVA negativo"}', role)

    assert (conflict.kind, conflict.stops, conflict.visible) == ("scenarios", True, True)
    assert conflict.pending_ids == ("RIT-003",)
    assert conflict_text(conflict) == "en RIT-003: IVA negativo"


@pytest.mark.parametrize(
    "text", ['{"scenarios": [], "rules": [], "driver": [], "reason": ""}', "{}", '{"reason": " "}']
)
def test_only_nothing_at_all_is_empty_for_the_implementer(text: str) -> None:
    """N2: «nothing to declare» is the three lists and the reason empty."""
    conflict = _own(text)

    assert (conflict.kind, conflict.stops, conflict.visible) == ("empty", False, False)


def test_the_implementer_naming_others_declares_a_conflict_about_its_own() -> None:
    """I3 of the code review: the scenarios it clashes with are others, never `no_id`."""
    conflict = _own('{"scenarios": ["CON-006"], "reason": "r"}')

    assert (conflict.kind, conflict.stops) == ("scenarios", True)
    assert (conflict.pending_ids, conflict.other_ids) == (("RIT-003",), ("CON-006",))
    assert conflict_text(conflict) == "en RIT-003 (con CON-006): r"
    assert conflict_from_record(conflict_record(conflict)) == conflict
    assert _own('{"driver": ["src/x.py"]}').kind == "scenarios"
    assert _own('{"rules": ["a"]}').kind == "rules"
    assert _own('{"driver": ["tests/acceptance/x.py"]}').kind == "driver"
    assert _own("prosa").kind == "unformed"


@pytest.mark.parametrize(
    "text",
    [
        '{"driver": ["tests/acceptance/test_iva.py"], "reason": "r"}',
        '{"driver": ["tests/acceptance/test_iva.py"], "rules": ["a"], "reason": "r"}',
        '{"scenarios": ["RIT-003"], "driver": ["tests/acceptance/test_iva.py"], "reason": "r"}',
        '{"scenarios": ["CON-006"], "driver": ["src/x.py", "tests/acceptance/t.py"]}',
    ],
)
def test_a_path_of_the_driver_comes_first_for_the_implementer(text: str) -> None:
    """S68 (0.33.0): with rules or its own scenario, it is the sealed driver it blames."""
    conflict = _own(text)

    assert (conflict.kind, conflict.stops) == ("driver", True)


def test_the_driver_keeps_its_own_precedence() -> None:
    """For the driver a pending scenario it names comes first, as before."""
    text = '{"scenarios": ["RIT-003"], "driver": ["tests/acceptance/test_iva.py"]}'

    assert _judge(text).kind == "scenarios"


def test_an_implementer_blaming_the_driver_reads_what_a_person_does() -> None:
    conflict = _own(
        '{"driver": ["tests/acceptance/test_iva.py", "tests/acceptance/x.py"], '
        '"reason": "el paso Entonces compara con 0"}'
    )

    assert driver_declared_text("RIT-003", conflict) == (
        "el agente dice que el driver sellado le impide cumplir RIT-003: "
        "`tests/acceptance/test_iva.py`, `tests/acceptance/x.py`; "
        "`el paso Entonces compara con 0`.\n"
        "Para seguir: 1. integra la rama del run; 2. corrige el driver en el checkout sin tocar "
        "el escenario; 3. lanza `lictor run --new`, que juzga ese driver tal como lo dejes antes "
        "de llamar a ningún agente."
    )
    bare = _own('{"driver": ["tests/acceptance/test_iva.py"]}')
    assert driver_declared_text("RIT-003", bare).startswith(
        "el agente dice que el driver sellado le impide cumplir RIT-003: "
        "`tests/acceptance/test_iva.py`.\n"
    )


def test_only_the_paths_of_the_driver_are_told_as_the_sealed_drivers() -> None:
    """N12: a path outside `paths.driver` isn't the sealed driver's; it is told apart, and the
    record keeps which are."""
    conflict = _own('{"driver": ["src/iva.py", "tests/acceptance/test_iva.py"]}')

    assert conflict.driver_paths == ("tests/acceptance/test_iva.py",)
    assert driver_declared_text("RIT-003", conflict).startswith(
        "el agente dice que el driver sellado le impide cumplir RIT-003: "
        "`tests/acceptance/test_iva.py` (nombra además `src/iva.py`, fuera del driver).\n"
    )
    assert conflict_subject(conflict) == "con el driver sellado (tests/acceptance/test_iva.py)"
    assert conflict_from_record(conflict_record(conflict)) == conflict


def test_an_own_conflict_without_its_scenario_says_so() -> None:
    conflict = judge_declaration(
        read_declaration('{"reason": "r"}'), role="implement", pending=(), driver_roots=()
    )

    assert conflict_subject(conflict) == "en su escenario"


def test_judged_answer_is_none_without_a_declaration() -> None:
    assert judged_answer(None, role="driver", pending=_PENDING, driver_roots=_DRIVER) is None
    assert conflict_data(None) == {}
    found = judged_answer(
        read_declaration("{}"), role="driver", pending=_PENDING, driver_roots=_DRIVER
    )
    assert found is not None
    assert conflict_data(found) == {"conflict": conflict_record(found)}


@pytest.mark.parametrize(
    ("text", "subject"),
    [
        ('{"scenarios": ["RIT-003", "CON-006"]}', "en RIT-003 (con CON-006)"),
        ('{"scenarios": ["RIT-003"]}', "en RIT-003"),
        ('{"driver": ["tests/acceptance/a.py"]}', "con el driver sellado (tests/acceptance/a.py)"),
        ('{"rules": ["a", "b"]}', "entre reglas (a; b)"),
        ('{"scenarios": ["CON-006"]}', "sin un escenario pendiente (nombra CON-006)"),
        (
            '{"driver": ["src/x.py"]}',
            "sin un escenario pendiente ni una ruta del driver (nombra src/x.py)",
        ),
        ("{}", "sin nada que declarar"),
        ("ninguno", "sin la forma pedida: «ninguno»"),
    ],
)
def test_the_subject_names_what_the_conflict_is_about(text: str, subject: str) -> None:
    assert conflict_subject(_judge(text)) == subject


def test_a_long_line_without_the_shape_is_cut_when_quoted_in_a_line() -> None:
    subject = conflict_subject(_judge("x" * 400))

    assert subject == f"sin la forma pedida: «{'x' * 300}…»"


def test_the_text_of_a_conflict_keeps_the_whole_line() -> None:
    """M3 of the code review: the quarantine and the report keep the agent's evidence whole."""
    assert conflict_text(_judge("x" * 400)) == f"sin la forma pedida: «{'x' * 400}»"


def test_the_text_adds_the_reason() -> None:
    assert conflict_text(_judge('{"rules": ["a"], "reason": "r"}')) == "entre reglas (a): r"
    assert conflict_text(_judge('{"rules": ["a"]}')) == "entre reglas (a)"


def test_the_sealed_note_asks_to_check_the_scenarios() -> None:
    """N1: the phase 10 run ended with 0 and «213 escenarios en verde», and nothing else. A pause
    or a 30 says it too, where what it names may not be green yet (E2 of the code review)."""
    note = sealed_conflict_note(_judge('{"scenarios": ["RIT-003", "CON-006"]}'))

    assert note == (
        "El driver declaró un conflicto en RIT-003 (con CON-006) y se selló igual: comprueba "
        "esos escenarios antes de integrar. Detalle en .lictor/report.md"
    )
    assert "compruébalo antes de integrar" in sealed_conflict_note(_judge("prosa"))


def test_every_exit_after_the_seal_adds_the_note_once() -> None:
    record = conflict_record(_judge('{"scenarios": ["RIT-003"]}'))

    once = with_sealed_conflict("Ejecución completada: 3 escenarios en verde", record)

    assert once == (
        "Ejecución completada: 3 escenarios en verde\nEl driver declaró un conflicto en RIT-003 "
        "y se selló igual: comprueba esos escenarios antes de integrar. Detalle en "
        ".lictor/report.md"
    )
    assert with_sealed_conflict(once, record) == once
    assert with_sealed_conflict("", record) == sealed_conflict_note(
        _judge('{"scenarios": ["RIT-003"]}')
    )


@pytest.mark.parametrize("record", [None, {"kind": "x"}, conflict_record(_judge("{}"))])
def test_nothing_is_added_without_a_conflict_to_tell(record: object) -> None:
    assert with_sealed_conflict("motivo", record) == "motivo"


def test_a_rejection_notes_only_a_conflict_that_didnt_stop_it() -> None:
    assert rejection_note(None) is None
    assert rejection_note(_judge('{"rules": ["a"]}')) is None
    assert rejection_note(_judge("{}")) is None
    assert rejection_note(_judge('{"scenarios": ["CON-006"]}')) == (
        "declaró un conflicto sin un escenario pendiente (nombra CON-006)"
    )


@pytest.mark.parametrize(
    "text",
    [
        '{"scenarios": ["RIT-003", "CON-006"], "rules": ["a"], "reason": "r"}',
        "ninguno que declarar",
        "{}",
    ],
)
def test_the_record_reads_back(text: str) -> None:
    conflict = _judge(text)

    assert conflict_from_record(conflict_record(conflict)) == conflict


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "x",
        {**conflict_record(_judge("{}")), "kind": "otra"},
        {**conflict_record(_judge("{}")), "stops": "no"},
        {**conflict_record(_judge("{}")), "text": 3},
        {**conflict_record(_judge("{}")), "reason": None},
        {**conflict_record(_judge("{}")), "pending": "RIT-003"},
        {**conflict_record(_judge("{}")), "rules": [1]},
    ],
)
def test_a_record_out_of_its_shape_reads_as_none(raw: object) -> None:
    assert conflict_from_record(raw) is None


def test_the_terminal_line_depends_on_the_role_and_the_class() -> None:
    stops = conflict_record(_judge('{"scenarios": ["RIT-003"]}'))
    no_id = conflict_record(_judge('{"scenarios": ["CON-006"]}'))
    empty = conflict_record(_judge("{}"))

    assert finished_line("driver", "driver", stops) == (
        "driver: declara un conflicto en RIT-003; su intento se comprueba igualmente."
    )
    assert finished_line("driver", "driver", no_id) == (
        "driver: declara un conflicto sin un escenario pendiente (nombra CON-006), que no para "
        "la ejecución; su intento se comprueba como cualquier otro."
    )
    assert finished_line("RIT-003", "implement", stops) == (
        "RIT-003: el agente declara un conflicto en RIT-003; su intento se verifica igualmente "
        "y, si pasa, queda en verde."
    )
    own = _record('{"scenarios": ["CON-006"], "reason": "r"}', "implement", {"RIT-003"})
    assert finished_line("RIT-003", "implement", own) == (
        "RIT-003: el agente declara un conflicto en RIT-003 (con CON-006); su intento se verifica "
        "igualmente y, si pasa, queda en verde."
    )
    assert finished_line("RIT-003", "refactor", own) == (
        "RIT-003: el refactor declara un conflicto en RIT-003 (con CON-006), que no para el "
        "refactor: lo que cambió se verifica como siempre."
    )
    assert finished_line("driver", "driver", empty) is None
    assert finished_line("driver", "driver", None) is None
    assert sealed_line(stops) == "⚠ driver: sellado con un conflicto declarado en RIT-003."
    assert sealed_line(empty) is None
    assert sealed_line(None) is None


def _record(text: str, role: AgentRole = "driver", pending: set[str] = _PENDING) -> object:
    return conflict_record(
        judge_declaration(read_declaration(text), role=role, pending=pending, driver_roots=())
    )


def test_the_report_tells_each_declaration_and_its_fate() -> None:
    conflicts = DeclaredConflicts()
    conflicts.finished(None, "driver", 1, _record('{"scenarios": ["CON-006"], "reason": "r"}'))
    conflicts.rejected(1)
    conflicts.finished(None, "driver", 2, _record('{"scenarios": ["RIT-003", "CON-006"]}'))
    conflicts.sealed(_record('{"scenarios": ["RIT-003", "CON-006"]}'))
    conflicts.finished("RIT-003", "implement", 1, _record("prosa", "implement", {"RIT-003"}))
    conflicts.finished("RIT-003", "implement", 2, None)
    conflicts.scenario("RIT-003", "verde")
    conflicts.finished("RIT-003", "refactor", 1, _record("{}", "refactor", {"RIT-003"}))
    conflicts.finished("RIT-004", "implement", 1, _record('{"rules": ["a"]}', "implement"))

    assert conflicts.section_lines() == [
        "- **driver**, intento 1 (sin un ID válido, no para): conflicto sin un escenario "
        "pendiente (nombra CON-006): r. Destino: intento rechazado.",
        "- **driver**, intento 2 (escenarios): conflicto en RIT-003 (con CON-006). Destino: "
        "sellado igual.",
        "- **RIT-003**, intento 1 (sin la forma pedida): conflicto sin la forma pedida: "
        "«prosa». Destino: verde.",
        "- **RIT-003**, intento 1 (vacía, no cuenta): conflicto sin nada que declarar. Destino: "
        "no para el refactor.",
        "- **RIT-004**, intento 1 (reglas): conflicto entre reglas (a). Destino: sin decidir.",
    ]
    assert conflicts.summary_lines() == [
        "- **Conflicto del driver**: en RIT-003 (con CON-006); se selló igual"
    ]
    assert conflicts.marked("RIT-003")
    assert not conflicts.marked("CON-006")


def test_the_report_tells_an_implementers_conflict_as_its_own() -> None:
    """I3 of the code review: it stopped, so it isn't «sin un ID válido, no para»."""
    conflicts = DeclaredConflicts()
    own = _record('{"scenarios": ["CON-006"], "reason": "r"}', "implement", {"RIT-003"})
    conflicts.finished("RIT-003", "implement", 1, own)
    conflicts.scenario("RIT-003", "cuarentena")

    assert conflicts.section_lines() == [
        "- **RIT-003**, intento 1 (escenarios): conflicto en RIT-003 (con CON-006): r. Destino: "
        "cuarentena."
    ]


def test_a_driver_line_without_the_shape_says_it_stops_nothing() -> None:
    """E3 of the code review: the three classes that don't stop the driver say so."""
    conflicts = DeclaredConflicts()
    conflicts.finished(None, "driver", 1, _record("prosa"))
    conflicts.finished("RIT-003", "implement", 1, _record("prosa", "implement", {"RIT-003"}))

    assert [line.split(": ")[0] for line in conflicts.section_lines()] == [
        "- **driver**, intento 1 (sin la forma pedida, no para)",
        "- **RIT-003**, intento 1 (sin la forma pedida)",
    ]


def test_a_conflict_whose_scenario_left_its_quarantine_says_both() -> None:
    """M2 of the code review: a later green refuted it (S70)."""
    conflicts = DeclaredConflicts()
    conflicts.finished("RIT-003", "implement", 1, _record("x", "implement", {"RIT-003"}))
    conflicts.scenario("RIT-003", "cuarentena")
    conflicts.scenario("RIT-003", "verde")

    assert conflicts.section_lines()[0].endswith(
        "Destino: cuarentena, de la que salió en verde con el código de un commit posterior."
    )


def test_a_driver_conflict_that_stopped_the_run_says_so() -> None:
    conflicts = DeclaredConflicts()
    conflicts.finished(None, "driver", 1, _record('{"rules": ["a"]}'))
    conflicts.rejected("1")
    conflicts.rejected(1)
    conflicts.stopped(10)
    conflicts.stopped(11)

    assert conflicts.section_lines()[0].endswith("Destino: paró la ejecución con 11.")
    assert conflicts.summary_lines() == []
    assert not conflicts.marked("RIT-003")


def test_a_conflict_sealed_before_keeps_its_fate_when_an_implementer_stops_with_11() -> None:
    conflicts = DeclaredConflicts()
    conflicts.finished(None, "driver", 1, _record('{"rules": ["a"]}'))
    conflicts.sealed(_record('{"rules": ["a"]}'))
    conflicts.finished("RIT-003", "implement", 1, _record("x", "implement", {"RIT-003"}))
    conflicts.scenario("RIT-003", "cuarentena")
    conflicts.stopped(11)

    assert [line.rsplit("Destino: ", 1)[1] for line in conflicts.section_lines()] == [
        "sellado igual.",
        "cuarentena.",
    ]


def test_a_seal_belongs_to_the_driver_s_last_call() -> None:
    """An earlier attempt that declared and was dropped without a red keeps no fate of the seal."""
    conflicts = DeclaredConflicts()
    conflicts.finished(None, "driver", 1, _record('{"rules": ["a"]}'))
    conflicts.finished(None, "driver", "2", None)
    conflicts.finished(None, "driver", 2, None)
    conflicts.sealed(None)

    assert conflicts.section_lines()[0].endswith("Destino: sin decidir.")
    assert conflicts.summary_lines() == []


def test_the_report_tells_the_pause_and_the_persons_decision() -> None:
    """0.32.0: «sellado; pausa con 11» and then what the person decided, in «Resumen» too."""
    conflicts = DeclaredConflicts()
    conflicts.finished(None, "driver", 1, _record('{"scenarios": ["RIT-003"]}'))
    conflicts.sealed(_record('{"scenarios": ["RIT-003"]}'))
    conflicts.paused()

    assert conflicts.section_lines()[0].endswith(
        "Destino: sellado; pausa con 11 para que decida una persona."
    )
    conflicts.decided("retuvo RIT-003")

    assert conflicts.section_lines()[0].endswith("Destino: sellado; la persona retuvo RIT-003.")
    assert conflicts.summary_lines()[1] == "- **Decisión de la persona**: retuvo RIT-003"


def test_a_pause_settles_only_the_sealed_attempt() -> None:
    conflicts = DeclaredConflicts()
    conflicts.finished(None, "driver", 1, _record('{"scenarios": ["RIT-003"]}'))
    conflicts.rejected(1)
    conflicts.paused()

    assert conflicts.section_lines()[0].endswith("Destino: intento rechazado.")


def test_the_sealed_note_says_the_decision() -> None:
    conflict = judge_declaration(
        read_declaration('{"scenarios": ["RIT-003"]}'),
        role="driver",
        pending={"RIT-003"},
        driver_roots=(),
    )

    assert sealed_conflict_note(conflict, "la persona decidió seguir") == (
        "El driver declaró un conflicto en RIT-003 y se selló igual; la persona decidió seguir: "
        "comprueba esos escenarios antes de integrar. Detalle en .lictor/report.md"
    )


def test_after_a_hold_the_note_asks_to_check_only_what_was_implemented() -> None:
    """M10 of the code review of 0.32.0: «esos escenarios» had no clear referent after a hold,
    and what was held isn't integrated implemented."""
    conflict = judge_declaration(
        read_declaration('{"scenarios": ["RIT-003", "CON-006"]}'),
        role="driver",
        pending={"RIT-003", "SUS-003"},
        driver_roots=(),
    )
    alone = judge_declaration(
        read_declaration('{"scenarios": ["RIT-003"]}'),
        role="driver",
        pending={"RIT-003"},
        driver_roots=(),
    )

    assert sealed_conflict_note(conflict, "la persona retuvo RIT-003", ("RIT-003",)) == (
        "El driver declaró un conflicto en RIT-003 (con CON-006) y se selló igual; la persona "
        "retuvo RIT-003: comprueba CON-006 antes de integrar. Detalle en .lictor/report.md"
    )
    assert sealed_conflict_note(alone, "la persona retuvo RIT-003", ("RIT-003",)).endswith(
        "retuvo RIT-003: nada de lo que nombra se ha implementado en este run. Detalle en "
        ".lictor/report.md"
    )


def test_the_owners_the_conflict_named() -> None:
    """Its pending side and the other, whatever was decided; only those (M5 of the review)."""
    sealed = conflict_record(
        judge_declaration(
            read_declaration('{"scenarios": ["RIT-003", "CON-006"], "reason": "choca"}'),
            role="driver",
            pending={"RIT-003", "SUS-003"},
            driver_roots=(),
        )
    )

    assert conflict_owners(["INT-016", "CON-006", "RIT-003"], sealed) == ("CON-006", "RIT-003")
    assert conflict_owners(["CON-006"], None) == ()


@pytest.mark.parametrize(
    ("text", "why"),
    [
        (
            '{"scenarios": ["CON-006"]}',
            "no nombra un escenario pendiente, ni una ruta del driver, ni reglas",
        ),
        (
            "ninguno que declarar",
            "no lleva en la misma línea un objeto JSON con `scenarios`, `rules`, `driver` y "
            "`reason`",
        ),
    ],
)
def test_the_drivers_next_attempt_hears_why_its_line_didnt_count(text: str, why: str) -> None:
    assert uncounted_note(_judge(text)) == (
        f"Tu línea `LICTOR: SPEC_CONFLICT` no cuenta como conflicto: {why}. Si hay un conflicto, "
        "declara con esa forma; si no lo hay, no escribas la línea."
    )


def test_a_line_that_counts_an_empty_one_or_none_leaves_no_note() -> None:
    assert uncounted_note(None) is None
    assert uncounted_note(_judge('{"scenarios": ["RIT-003"], "reason": "choca"}')) is None
    assert uncounted_note(_judge("{}")) is None


def test_the_state_keeps_the_calls_conflict_and_none_clears_it() -> None:
    conflict = _judge('{"scenarios": ["RIT-003"], "reason": "choca"}')

    assert state_record(conflict) == conflict_record(conflict)
    assert state_record(None) is None
