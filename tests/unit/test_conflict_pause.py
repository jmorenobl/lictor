"""The pause after a seal with a conflict on scenarios, and a person's decision (0.32.0)."""

import pytest

from lictor.domain.conflict_pause import (
    NO_RUN_TO_DECIDE,
    Decision,
    HeldScenarios,
    awaiting_decision,
    decided_line,
    decision_of,
    decision_verdict,
    hold_problem,
    last_decided,
    options_problem,
    pause_text,
    paused_line,
    pausing_ids,
    problem_text,
    split_ids,
    with_decided_conflict,
)
from lictor.domain.declared_conflict import (
    conflict_record,
    judge_declaration,
    read_declaration,
)


def _sealed(text: str, pending: set[str]) -> dict[str, object]:
    return conflict_record(
        judge_declaration(read_declaration(text), role="driver", pending=pending, driver_roots=())
    )


SCENARIOS = _sealed(
    '{"scenarios": ["RIT-003", "CON-006"], "reason": "choca"}', {"RIT-003", "SUS-003"}
)
RULES = _sealed('{"rules": ["A", "B"]}', {"RIT-003"})


def test_a_conflict_on_a_pending_scenario_still_red_pauses() -> None:
    assert pausing_ids(SCENARIOS, {"RIT-003": "pending"}) == ("RIT-003",)
    assert pausing_ids(SCENARIOS, {}) == ("RIT-003",), "a scenario without status is pending"


def test_a_named_scenario_that_passed_in_the_red_check_refutes_it() -> None:
    """ADR-0011: registered as a collateral after the seal, that tree refuted the conflict."""
    assert pausing_ids(SCENARIOS, {"RIT-003": "green"}) == ()


@pytest.mark.parametrize(
    "sealed",
    [
        RULES,
        _sealed('{"driver": ["tests/acceptance/x.py"]}', set()),
        _sealed('{"scenarios": ["ZZZ-001"]}', set()),
        _sealed("{}", set()),
        _sealed("prosa", set()),
        None,
        "no es un registro",
    ],
)
def test_only_a_conflict_of_scenarios_pauses(sealed: object) -> None:
    """`rules` and `driver` don't pause by decision; no_id, empty and unformed never give 11."""
    assert pausing_ids(sealed, {}) == ()


def test_a_decision_reads_back_what_it_records() -> None:
    held = Decision("hold", ("RIT-003", "SUS-003"))

    assert Decision.of(held.record()) == held
    assert Decision.of(Decision("dismiss").record()) == Decision("dismiss")
    assert held.flags() == "--conflict hold --hold RIT-003,SUS-003"
    assert Decision("dismiss").flags() == "--conflict dismiss"


@pytest.mark.parametrize(
    "raw",
    [
        True,
        None,
        {"decision": "amend", "held": []},
        {"decision": "hold", "held": []},
        {"decision": "dismiss", "held": ["RIT-003"]},
        {"decision": "hold", "held": "RIT-003"},
        {"decision": "hold", "held": [3]},
    ],
)
def test_anything_else_is_no_decision(raw: object) -> None:
    """M5: `Command(resume=True)` doesn't decide a sealed conflict."""
    assert Decision.of(raw) is None


def test_the_same_hold_is_the_same_set_of_ids() -> None:
    """N3: in any order; one ID less is another decision."""
    recorded = Decision("hold", ("A", "B"))

    assert recorded.same(Decision("hold", ("B", "A")))
    assert not recorded.same(Decision("hold", ("A",)))
    assert not recorded.same(Decision("dismiss"))


def test_hold_takes_ids_repeated_or_with_commas() -> None:
    assert split_ids(["RIT-003,SUS-003", " SUS-007 ", "RIT-003", ","]) == (
        "RIT-003",
        "SUS-003",
        "SUS-007",
    )


@pytest.mark.parametrize(
    ("conflict", "hold", "new", "says"),
    [
        (None, ["A"], False, "`--hold` va con `--conflict hold`."),
        ("dismiss", [], True, "una ejecución nueva"),
        ("amend", [], False, "no `amend`"),
        ("hold", [], False, "necesita los escenarios"),
        ("hold", [" , "], False, "necesita los escenarios"),
        ("dismiss", ["A"], False, "no con `--conflict dismiss`"),
    ],
)
def test_options_that_dont_make_a_decision(
    conflict: str | None, hold: list[str], new: bool, says: str
) -> None:
    problem = options_problem(conflict, hold, new=new)

    assert problem is not None
    assert says in problem


def test_options_that_make_one() -> None:
    assert options_problem(None, [], new=True) is None
    assert options_problem("dismiss", [], new=False) is None
    assert options_problem("hold", ["A,B"], new=False) is None
    assert decision_of("hold", ["A,B"]) == Decision("hold", ("A", "B"))
    assert decision_of("dismiss", []) == Decision("dismiss")
    assert decision_of(None, []) is None


@pytest.mark.parametrize(
    ("awaiting", "recorded", "given", "verdict"),
    [
        (True, None, None, "ask"),
        (True, None, Decision("dismiss"), "apply"),
        (False, None, None, "go_on"),
        (False, Decision("dismiss"), None, "go_on"),
        (False, None, Decision("dismiss"), "nothing_to_decide"),
        (False, Decision("dismiss"), Decision("dismiss"), "go_on"),
        (False, Decision("dismiss"), Decision("hold", ("A",)), "differs"),
        (False, Decision("hold", ("A", "B")), Decision("hold", ("A",)), "differs"),
        # M2: a kill between the decision's event and its checkpoint leaves it in the journal.
        (True, Decision("dismiss"), None, "apply"),
        (True, Decision("hold", ("A", "B")), Decision("hold", ("B", "A")), "apply"),
        (True, Decision("hold", ("A",)), Decision("dismiss"), "differs"),
    ],
)
def test_what_a_resume_does_with_the_decision(
    awaiting: bool, recorded: Decision | None, given: Decision | None, verdict: str
) -> None:
    assert decision_verdict(awaiting, recorded, given) == verdict


def test_the_journal_gives_the_last_decision_on_that_same_conflict() -> None:
    """M2: a decision whose checkpoint a kill lost is still taken; one on another conflict isn't."""
    hold = {**Decision("hold", ("RIT-003",)).record(), "conflict": SCENARIOS}
    dismiss = {**Decision("dismiss").record(), "conflict": SCENARIOS}
    other = {**Decision("dismiss").record(), "conflict": RULES}

    assert last_decided([hold, dismiss], SCENARIOS) == Decision("dismiss")
    assert last_decided([dismiss, hold, other], SCENARIOS) == Decision("hold", ("RIT-003",))
    assert last_decided([other, {"conflict": SCENARIOS}], SCENARIOS) is None
    assert last_decided([], SCENARIOS) is None


def test_the_refusals_say_what_to_do() -> None:
    differs = problem_text("differs", Decision("dismiss"))
    assert "(`--conflict dismiss`)" in differs
    assert "relanza con esa misma, o sin `--conflict`" in differs
    assert "relanza sin `--conflict`" in problem_text("nothing_to_decide", None)
    assert "no hay ninguna que reanudar" in NO_RUN_TO_DECIDE


def test_the_pause_is_read_from_the_snapshot_not_its_interrupts() -> None:
    """M4: a kill before the interrupt leaves `pause` next with none."""
    assert awaiting_decision(("pause",), {"agent_signal": "sealed_conflict"})
    assert not awaiting_decision(("pause",), {"agent_signal": "budget"})
    assert not awaiting_decision(("pick_next",), {"agent_signal": "sealed_conflict"})
    assert not awaiting_decision((), {"agent_signal": "sealed_conflict"})


STATUS = {"RIT-003": "pending", "SUS-003": "pending", "CON-006": "green"}
IDS = ["RIT-003", "SUS-003", "CON-006"]


def test_any_pending_scenario_may_be_held() -> None:
    """Not only the named: the driver of phase 10 named one of three in its line."""
    assert hold_problem(["RIT-003", "SUS-003"], STATUS, IDS) is None


def test_a_scenario_left_to_assert_may_be_held() -> None:
    """M3 (0.33.0): its status is still pending; once held, held wins over to_assert."""
    status = {**STATUS, "MAX-001": "pending"}

    assert hold_problem(["MAX-001"], status, [*IDS, "MAX-001"]) is None


@pytest.mark.parametrize(
    ("held", "says"),
    [
        ([], "al menos un escenario"),
        (["ZZZ-001"], "ZZZ-001 no es un escenario de la especificación."),
        (["ZZZ-001", "ZZZ-002"], "ZZZ-001, ZZZ-002 no son"),
        (["CON-006"], "CON-006 ya está en verde: solo se retiene uno pendiente."),
        (["CON-006", "CON-006b"], "CON-006b no es"),
    ],
)
def test_what_cant_be_held(held: list[str], says: str) -> None:
    problem = hold_problem(held, STATUS, IDS)

    assert problem is not None
    assert says in problem


def test_two_greens_are_named_together() -> None:
    problem = hold_problem(["A", "B"], {"A": "green", "B": "green"}, ["A", "B"])

    assert problem == "A, B ya están en verde: solo se retiene uno pendiente."


def test_the_pause_names_the_three_ways_on() -> None:
    text = pause_text(SCENARIOS, ("RIT-003",), name="fase10", report="/w/.lictor/report.md")

    assert text.startswith(
        "Ejecución detenida antes de implementar nada: el driver se selló con un conflicto en "
        "RIT-003 (con CON-006)."
    )
    assert "`lictor run --branch fase10 --conflict dismiss` (seguir así)" in text
    assert "`lictor run --branch fase10 --conflict hold --hold RIT-003` (retenerlos" in text
    assert "haz un commit con la corrección en tu checkout sin integrar la rama" in text
    assert "`lictor run --new --branch fase10 --replace`" in text
    assert text.endswith("Detalle en /w/.lictor/report.md")


def test_the_pause_of_a_run_without_a_name() -> None:
    text = pause_text(SCENARIOS, ("RIT-003",), name=None, report="r")

    assert "`lictor run --conflict dismiss`" in text
    assert "`lictor run --new --branch <nombre> --replace`" in text


def test_the_terminal_lines() -> None:
    assert paused_line(SCENARIOS) == (
        "⏸ driver: sellado con un conflicto en RIT-003 (con CON-006); se detiene antes de "
        "implementar: decide al reanudar."
    )
    assert decided_line(Decision("dismiss").record()) == (
        "Conflicto del driver: la persona decidió seguir; se implementa todo."
    )
    assert decided_line(Decision("hold", ("A", "B")).record()) == (
        "Conflicto del driver: la persona retuvo A, B; no se implementan ni pasan a verde como "
        "colaterales."
    )
    assert decided_line(True) is None


def test_every_exit_after_the_decision_says_it_once() -> None:
    dismissed = with_decided_conflict("Fin.", SCENARIOS, Decision("dismiss").record())
    held = with_decided_conflict("Fin.", SCENARIOS, Decision("hold", ("RIT-003",)).record())
    undecided = with_decided_conflict("", RULES, None)

    assert dismissed == (
        "Fin.\nEl driver declaró un conflicto en RIT-003 (con CON-006) y se selló igual; la "
        "persona decidió seguir: comprueba esos escenarios antes de integrar. Detalle en "
        ".lictor/report.md"
    )
    assert "; la persona retuvo RIT-003: comprueba" in held
    assert undecided.startswith("El driver declaró un conflicto entre reglas (A; B) y se selló")
    assert with_decided_conflict(dismissed, SCENARIOS, Decision("dismiss").record()) == dismissed
    assert with_decided_conflict("Fin.", None, None) == "Fin."
    assert with_decided_conflict("Fin.", _sealed("{}", set()), None) == "Fin."


def test_the_report_of_held_scenarios() -> None:
    held = HeldScenarios()
    held.decided(Decision("hold", ("RIT-003", "SUS-003", "SUS-007")).record())
    held.verified("SUS-001", {"ok": True, "held_passed": ["SUS-003"], "candidate": "abc" * 5})
    held.verified("SUS-002", {"ok": True, "held_passed": ["SUS-003"], "candidate": "fff"})
    held.verified("SUS-004", {"ok": False, "held_passed": ["SUS-007"], "candidate": "eee"})
    held.verified("SUS-005", {"ok": True, "held_passed": "SUS-007"})

    lines = held.section_lines(["SUS-007"])

    assert held.waiting(["SUS-007"]) == ["RIT-003", "SUS-003"]
    assert lines == [
        "- **RIT-003**: retenido por la persona; su test no ha pasado en ningún árbol verificado",
        "- **SUS-003**: retenido por la persona; su test pasa desde `abcabcabcabc`, el árbol "
        "verificado de SUS-001",
        "- Retenidos por la persona: RIT-003, SUS-003. Un run nuevo los implementará tal como "
        "están: corrige sus .feature antes.",
    ]


def test_a_repeated_decision_replaces_the_last() -> None:
    held = HeldScenarios()
    held.decided(Decision("hold", ("A",)).record())
    held.decided(Decision("dismiss").record())

    assert held.section_lines([]) == []


def test_each_problem_of_the_options_is_told_in_full() -> None:
    assert options_problem(None, ["A"], new=False) == "`--hold` va con `--conflict hold`."
    assert options_problem("hold", [], new=True) == (
        "`--conflict` decide al reanudar una ejecución pausada por un conflicto del driver; una "
        "ejecución nueva (`--new`) no tiene nada que decidir."
    )
    assert options_problem("hold", [], new=False) == (
        "`--conflict hold` necesita los escenarios que retiene: `--hold <ID>`, repetido o con "
        "comas."
    )
    assert options_problem("dismiss", ["A"], new=False) == (
        "`--hold` va con `--conflict hold`, no con `--conflict dismiss`."
    )
    assert hold_problem([], {}, ["A"]) == (
        "`--conflict hold` necesita al menos un escenario: `--hold <ID>`."
    )


def test_a_resume_refused_says_why_in_full() -> None:
    nothing = (
        "esta ejecución no está pausada por un conflicto del driver ni tiene una decisión sobre "
        "uno. No se ha tocado nada: relanza sin `--conflict`."
    )
    assert problem_text("nothing_to_decide", None) == nothing
    assert problem_text("nothing_to_decide", Decision("dismiss")) == nothing
    assert problem_text("differs", Decision("dismiss")).startswith(
        "la persona ya decidió sobre el conflicto del driver de esta ejecución (`"
    )


def test_a_dismiss_without_held_ids_reads_back_as_one() -> None:
    assert Decision.of({"decision": "dismiss"}) == Decision("dismiss")


def test_the_pause_and_its_line_without_a_conflict_to_name() -> None:
    text = pause_text(None, ("RIT-003",), name="fase10", report="r")

    assert text == (
        "Ejecución detenida antes de implementar nada: el driver se selló con un conflicto . "
        "Decide y reanuda: `lictor run --branch fase10 --conflict dismiss` (seguir así), o "
        "`lictor run --branch fase10 --conflict hold --hold RIT-003` (retenerlos; puedes nombrar "
        "cualquier pendiente). Para corregir los .feature: haz un commit con la corrección en tu "
        "checkout sin integrar la rama de la ejecución y empieza de nuevo con "
        "`lictor run --new --branch fase10 --replace`, que juzga de nuevo el driver: el de HEAD "
        "tal como esté, si nombra todos los pendientes, o uno que escribe el agente. Detalle en r"
    )
    assert paused_line(None) == (
        "⏸ driver: sellado con un conflicto ; se detiene antes de implementar: decide al reanudar."
    )


def test_a_hold_tells_only_the_rest_of_what_the_conflict_names_to_check() -> None:
    held = with_decided_conflict("Fin.", SCENARIOS, Decision("hold", ("RIT-003",)).record())

    assert held == (
        "Fin.\nEl driver declaró un conflicto en RIT-003 (con CON-006) y se selló igual; la "
        "persona retuvo RIT-003: comprueba CON-006 antes de integrar. Detalle en "
        ".lictor/report.md"
    )


def test_the_note_follows_the_reason_with_its_indent_and_without_its_trailing_space() -> None:
    noted = with_decided_conflict("  Fin.  ", SCENARIOS, Decision("dismiss").record())

    assert noted.startswith("  Fin.\nEl driver declaró")


def test_a_decision_that_doesnt_read_holds_nothing() -> None:
    held = HeldScenarios()
    held.decided(Decision("hold", ("A",)).record())
    held.decided({"decision": "otra"})

    assert held.held == []


def test_a_failed_verification_or_one_without_a_commit_says_nothing_of_what_it_passed() -> None:
    held = HeldScenarios()
    held.verified("SUS-001", {"ok": False, "held_passed": ["A"], "candidate": "abc"})
    assert held.passed == {}

    held.verified("SUS-002", {"ok": True, "held_passed": ["A"]})
    assert held.passed == {"A": ("SUS-002", "")}
