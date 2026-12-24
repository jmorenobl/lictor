"""What an agent decided where the specification is silent (0.39.0, amendment of ADR-0004)."""

import json
from dataclasses import replace
from typing import Any

import pytest

from lictor.application.decisions_report import decision_lines
from lictor.domain.declared_conflict import declaration_in
from lictor.domain.declared_decisions import (
    MAX_DECISIONS,
    WHAT_CHARS,
    WHERE_CHARS,
    AcceptedDecisions,
    CallDecisions,
    decisions_data,
    decisions_from_record,
    decisions_in,
)
from lictor.domain.declared_open import open_declaration_in
from lictor.domain.green_origin import consolidated_by, implemented_by, refactored_by
from lictor.domain.model import AgentRole, DecidedDeclaration, Decision, Event

_ONE = DecidedDeclaration((Decision("redondeo al alza", "src/iva.py"),))


def _line(*decisions: object) -> str:
    return f"LICTOR: DECIDED {json.dumps({'decisions': list(decisions)})}"


def _entry(what: object = "redondeo al alza", where: object = "src/iva.py") -> dict[str, object]:
    return {"what": what, "where": where}


# The line.


def test_without_the_mark_nothing_is_declared() -> None:
    assert decisions_in("hecho, sin más") is None


def test_a_decision_is_read_with_its_path_from_the_last_line_with_the_mark() -> None:
    answer = f"{_line(_entry('antes'))}\nhecho\n`{_line(_entry())}`\n"

    assert decisions_in(answer) == _ONE


@pytest.mark.parametrize(
    "line",
    [
        "LICTOR: DECIDED",
        "LICTOR: DECIDED elegí el nombre",
        'LICTOR: DECIDED ["a"]',
        'LICTOR: DECIDED {"what": "a"}',
        'LICTOR: DECIDED {"decisions": "a"}',
        pytest.param(f"LICTOR: DECIDED {'[' * 200_000}", id="nested past the parser"),
    ],
)
def test_a_line_without_the_shape_declares_nothing_and_is_noted(line: str) -> None:
    assert decisions_in(line) == DecidedDeclaration((), malformed=True)


def test_an_empty_list_declares_nothing_and_is_well_formed() -> None:
    assert decisions_in(_line()) == DecidedDeclaration()


@pytest.mark.parametrize("bad", ["texto", _entry(what=3), _entry(what=" \n "), {"where": "a.py"}])
def test_an_entry_that_isnt_a_decision_is_dropped_alone_and_noted(bad: object) -> None:
    assert decisions_in(_line(bad, _entry())) == DecidedDeclaration(_ONE.decisions, malformed=True)


def test_only_the_first_five_are_kept() -> None:
    found = decisions_in(_line(*(_entry(f"d{n}") for n in range(6))))

    assert found is not None
    assert [d.what for d in found.decisions] == ["d0", "d1", "d2", "d3", "d4"]
    assert (MAX_DECISIONS, found.malformed) == (5, False)


def test_what_is_one_line_cut_at_its_limit() -> None:
    found = decisions_in(_line(_entry("a" * 301), _entry("b" * 300)))

    assert found is not None
    assert [d.what for d in found.decisions] == ["a" * 300, "b" * 300]
    assert WHAT_CHARS == 300


# Named in ASCII: `[tool.mutmut]` runs pytest with unescaped ids, and it can't write half a
# surrogate pair in its cache.
_GAPS = {
    "newline": "\n",
    "crlf": "\r\n",
    "blank line": "\n\n",
    "line separator": "\u2028",
    "next line": "\x85",
    "vertical tab": "\x0b",
    "escape": "\x1b",
    "right-to-left override": "\u202e",
    "half a surrogate pair": "\ud800",
    "null": "\x00",
}


@pytest.mark.parametrize("gap", _GAPS.values(), ids=_GAPS.keys())
def test_what_never_holds_a_line_break_nor_a_control_character(gap: str) -> None:
    [found] = decisions_from_record([{"what": f"uno{gap}Scenario: IVA-002"}])

    assert found == Decision("uno Scenario: IVA-002")
    assert found.what.encode()


@pytest.mark.parametrize(
    "where",
    [
        "/etc/passwd",
        "../fuera.py",
        "src/../../x",
        "src/..",
        pytest.param("a\nb.py", id="newline"),
        "a" * 201,
        3,
        None,
        "",
        " ",
    ],
)
def test_a_path_that_isnt_relative_to_the_project_is_dropped_and_its_decision_stays(
    where: object,
) -> None:
    assert decisions_in(_line(_entry(where=where))) == DecidedDeclaration(
        (Decision("redondeo al alza"),)
    )


@pytest.mark.parametrize("where", ["src/iva.py", "src/a..b.py", "a" * 200])
def test_a_relative_path_is_kept(where: str) -> None:
    found = decisions_in(_line(_entry(where=f" {where} ")))

    assert found == DecidedDeclaration((Decision("redondeo al alza", where),))
    assert WHERE_CHARS == 200


def test_two_marks_in_one_line_lose_both() -> None:
    """Why the prompts ask for a line each: the conflict can't be read, and nothing is decided."""
    answer = f'LICTOR: SPEC_CONFLICT {{"scenarios": ["IVA-002"]}} {_line(_entry())}'

    conflict = declaration_in(answer)
    assert conflict is not None
    assert (conflict.readable, decisions_in(answer)) == (False, None)


def test_each_mark_is_read_on_its_own_line() -> None:
    answer = "\n".join(
        [
            'LICTOR: SPEC_CONFLICT {"scenarios": ["IVA-002"], "reason": "chocan"}',
            _line(_entry()),
            'LICTOR: OPEN {"C1": "motivo"}',
        ]
    )

    conflict, opened = declaration_in(answer), open_declaration_in(answer)
    assert decisions_in(answer) == _ONE
    assert conflict is not None
    assert (conflict.scenarios, conflict.reason) == (("IVA-002",), "chocan")
    assert opened is not None
    assert opened.reasons == (("C1", "motivo"),)


# The journal.


@pytest.mark.parametrize("role", ["implement", "driver"])
def test_the_event_keeps_the_decisions_and_they_read_back(role: AgentRole) -> None:
    declared = DecidedDeclaration((*_ONE.decisions, Decision("otra")), malformed=True)

    data = decisions_data(role, declared)

    assert data == {
        "decisions": [{"what": "redondeo al alza", "where": "src/iva.py"}, {"what": "otra"}],
        "decisions_malformed": True,
    }
    assert decisions_from_record(data["decisions"]) == declared.decisions


def test_the_event_says_nothing_without_decisions_or_from_a_role_that_makes_none() -> None:
    assert decisions_data("implement", None) == {}
    assert decisions_data("implement", DecidedDeclaration()) == {}
    assert decisions_data("refactor", _ONE) == {}
    assert decisions_data("driver", _ONE) == {"decisions": [_entry()]}
    assert decisions_data("driver", DecidedDeclaration(malformed=True)) == {
        "decisions_malformed": True
    }


@pytest.mark.parametrize("raw", [None, "x", {"what": "a"}, [3]])
def test_a_record_that_isnt_one_reads_as_no_decisions(raw: object) -> None:
    assert decisions_from_record(raw) == ()


# Those that stand.


def _event(kind: str, sid: str | None = None, **data: Any) -> Event:
    time = "2026-12-24T10:00:00Z"
    return Event("x", f"lictor.{kind}.v1", "lictor", time, data, runid="R1", scenarioid=sid)


def _call(sid: str | None, attempt: int, *what: str, **data: Any) -> Event:
    role = "implement" if sid else "driver"
    decisions = {"decisions": [{"what": text} for text in what]} if what else {}
    fields = {"role": role, "signal": "ok", "attempt": attempt, **decisions, **data}
    return _event("agent.finished", sid, **fields)


def _accepted(*events: Event) -> AcceptedDecisions:
    accepted = AcceptedDecisions()
    for event in events:
        accepted.observe(event)
    return accepted


def _whats(accepted: AcceptedDecisions, sid: str) -> list[str]:
    return [decision.what for decision in accepted.scenarios.get(sid, CallDecisions()).own]


def test_only_the_attempt_that_ended_green_stands() -> None:
    accepted = _accepted(
        _call("A", 1, "rechazada"),
        _call("A", 2, "buena"),
        _event("scenario.green", "A", attempt=2),
        _call("B", 1, "en cuarentena"),
        _event("scenario.quarantined", "B", attempt=1),
    )

    assert _whats(accepted, "A") == ["buena"]
    assert (list(accepted.scenarios), accepted.count()) == (["A"], 1)


def test_only_the_sealed_driver_stands() -> None:
    rejected = _accepted(_call(None, 1, "rechazada"))
    sealed = _accepted(
        _call(None, 1, "rechazada"),
        _call(None, 2, "sellada", "y otra"),
        _event("driver.sealed", attempt=2),
    )

    assert rejected.count() == 0
    assert [d.what for d in sealed.driver.own] == ["sellada", "y otra"]
    assert sealed.count() == 2


def test_a_seal_without_a_call_inherits_nothing_and_erases_nothing() -> None:
    head = _event("driver.sealed", attempt=0)

    assert _accepted(head).count() == 0
    kept = _accepted(_call(None, 1, "sellada"), _event("driver.sealed", attempt=1), head)
    assert [d.what for d in kept.driver.own] == ["sellada"]


@pytest.mark.parametrize("sid", ["A", None])
def test_a_call_with_a_conflict_that_ended_green_or_sealed_stands(sid: str | None) -> None:
    """O1 of the review: the green decides, not the signal; and never another call's decisions."""
    accepted = _accepted(
        _call(sid, 1, "del intento que falló"),
        _call(sid, 1, "del verde", signal="spec_conflict"),
        _event("scenario.green" if sid else "driver.sealed", sid, attempt=1),
    )

    stand = accepted.scenarios["A"] if sid else accepted.driver
    assert stand == CallDecisions((Decision("del verde"),))
    assert accepted.count() == 1


def test_a_green_whose_call_decided_nothing_never_shows_a_failed_attempts() -> None:
    green = _event("scenario.green", "A", attempt=2)

    assert _accepted(_call("A", 1, "falló"), _call("A", 2), green).count() == 0


def test_the_last_call_counts_whatever_the_attempts_numbers_say() -> None:
    """Numbers repeat in a run and between calls: only the order of the journal tells."""
    accepted = _accepted(
        _call("A", 2, "de antes"),
        _call("A", 1, "la última"),
        _event("scenario.green", "A", attempt=2),
    )

    assert _whats(accepted, "A") == ["la última"]


def _started(sid: str | None, attempt: int, repairs: int | None) -> Event:
    role = "implement" if sid else "driver"
    base = {"from": f"árbol-{repairs}" if repairs else "HEAD"}
    return _event("agent.started", sid, role=role, attempt=attempt, repairs=repairs, **base)


def _stands(sid: str | None, *events: Event) -> tuple[list[str], list[str]]:
    """The own and the inherited decisions of the green, or the seal, that ends these events."""
    end = _event("scenario.green" if sid else "driver.sealed", sid, attempt=9)
    accepted = _accepted(*events, end)
    found = accepted.scenarios[sid] if sid else accepted.driver
    assert accepted.count() == len(found.own) + len(found.inherited)
    return [d.what for d in found.own], [d.what for d in found.inherited]


_BOTH = pytest.mark.parametrize("sid", ["A", None], ids=["implementador", "driver"])


@_BOTH
def test_a_repair_inherits_what_the_attempt_it_repaired_decided(sid: str | None) -> None:
    """O3 of the review: the repair keeps that code, and needn't say it again."""
    first = (_started(sid, 1, None), _call(sid, 1, "a", "b"))

    assert _stands(sid, *first, _started(sid, 2, 1), _call(sid, 2)) == ([], ["a", "b"])
    assert _stands(sid, *first, _started(sid, 2, 1), _call(sid, 2, "b", "c")) == (["b", "c"], ["a"])


@_BOTH
def test_a_chain_of_repairs_inherits_from_them_all_oldest_first(sid: str | None) -> None:
    chain = (
        _started(sid, 1, None),
        _call(sid, 1, "a", "b"),
        _started(sid, 2, 1),
        _call(sid, 2, "a", "c"),
        _started(sid, 3, 2),
        _call(sid, 3, "d"),
    )

    assert _stands(sid, *chain) == (["d"], ["b", "a", "c"])


@_BOTH
def test_an_attempt_from_head_inherits_nothing_nor_does_the_one_that_repairs_it(
    sid: str | None,
) -> None:
    from_head = (_started(sid, 1, None), _call(sid, 1, "a"), _started(sid, 2, None))

    assert _stands(sid, *from_head, _call(sid, 2, "b")) == (["b"], [])
    assert _stands(sid, *from_head, _call(sid, 2, "b"), _started(sid, 3, 2), _call(sid, 3)) == (
        [],
        ["b"],
    )


@_BOTH
def test_a_call_made_again_without_spending_its_attempt_keeps_the_chain(sid: str | None) -> None:
    first = (_started(sid, 1, None), _call(sid, 1, "a"))
    cut = _call(sid, 1, signal="rate_limited")
    start = _started(sid, 2, 1)

    assert _stands(sid, *first, start, cut, start, cut, start, _call(sid, 2)) == ([], ["a"])
    # As the report reads them: the starts of one attempt are one, where the first was.
    assert _stands(sid, *first, start, cut, cut, _call(sid, 2)) == ([], ["a"])
    lost = _started(sid, 2, None)
    assert _stands(sid, *first, start, cut, lost, _call(sid, 2)) == ([], [])


@_BOTH
def test_a_call_made_again_never_inherits_from_the_one_whose_tree_was_dropped(
    sid: str | None,
) -> None:
    """O4 of the review: the terminal reads every event, the report one start per attempt."""
    first = (_started(sid, 1, None), _call(sid, 1, "x"))
    start = _started(sid, 2, 1)
    dropped = _call(sid, 1, "d", signal="unavailable")

    every = _stands(sid, *first, start, dropped, start, _call(sid, 2))
    deduplicated = _stands(sid, *first, start, dropped, _call(sid, 2))

    assert every == deduplicated == ([], ["x"])
    # And the chain goes on from there, with the attempt that did leave its tree.
    after = (_call(sid, 2, "y"), _started(sid, 3, 2), _call(sid, 3))
    assert _stands(sid, *first, start, dropped, start, *after) == ([], ["x", "y"])


@_BOTH
def test_a_repair_of_an_attempt_the_journal_doesnt_hold_inherits_nothing(sid: str | None) -> None:
    assert _stands(sid, _started(sid, 2, 1), _call(sid, 2, "b")) == (["b"], [])


def test_a_refactor_that_starts_inherits_nothing() -> None:
    refactor = _event("agent.started", "A", role="refactor", attempt=1, repairs=1, **{"from": "t"})

    assert _stands("A", _call("A", 1, "a"), refactor, _call("A", 1, "b")) == (["b"], [])


@_BOTH
def test_a_later_green_or_seal_whose_call_decided_nothing_leaves_none(sid: str | None) -> None:
    end = _event("scenario.green" if sid else "driver.sealed", sid, attempt=1)

    assert _stands(sid, _call(sid, 1, "a"), end, _call(sid, 2)) == ([], [])


def test_the_report_tells_the_inherited_apart_under_the_owners_own() -> None:
    accepted = _accepted(
        _call("A", 1, decisions=[_entry("importe vacío, cero")]),
        _started("A", 2, 1),
        _call("A", 2, decisions=[_entry()]),
        _event("scenario.green", "A", attempt=2),
        _call("B", 1, "sola"),
        _started("B", 2, 1),
        _call("B", 2),
        _event("scenario.green", "B", attempt=2),
    )

    inherited = (
        "  - Declaradas por un intento anterior que este reparó; pueden no seguir en el código:"
    )
    assert decision_lines(accepted)[2:] == [
        "- **A**:",
        "  - redondeo al alza (`src/iva.py`)",
        inherited,
        "    - importe vacío, cero (`src/iva.py`)",
        "- **B**:",
        inherited,
        "    - sola",
    ]


def test_a_green_told_twice_keeps_its_decisions() -> None:
    green = _event("scenario.green", "A", attempt=1)

    assert _whats(_accepted(_call("A", 1, "a"), green, green), "A") == ["a"]


def test_a_refactor_or_another_run_never_counts() -> None:
    accepted = _accepted(
        _call("A", 1, "del refactor", role="refactor"),
        replace(_call("A", 1, "de otro run"), runid="R0"),
        _event("scenario.green", "A", attempt=1),
    )

    assert accepted.count() == 0


def test_a_collateral_is_named_beside_the_green_that_brought_it() -> None:
    accepted = _accepted(
        _call("A", 1, "buena"),
        _event("scenario.green", "A", attempt=1),
        _call("B", 0, "nunca"),
        *(
            _event("scenario.green", sid, attempt=0, collateral=True, origin=origin.record())
            for sid, origin in (
                ("B", implemented_by("c1", "A")),
                ("C", implemented_by("c1", "A")),
                ("D", refactored_by("c2", "A")),
                ("E", consolidated_by("c3")),
            )
        ),
    )

    assert decision_lines(accepted)[2:] == [
        "- **A** (también puso en verde B, C):",
        "  - buena",
    ]


def test_the_report_lists_the_driver_first_and_then_each_scenario() -> None:
    accepted = _accepted(
        _call("B", 1, decisions=[_entry("dos", "a`b.py")]),
        _event("scenario.green", "B", attempt=1),
        _call("A", 1, "uno"),
        _event("scenario.green", "A", attempt=1),
        _call(None, 1, "entra por la CLI"),
        _event("driver.sealed", attempt=1),
    )

    assert decision_lines(accepted) == [
        "*Lictor las transporta, no las juzga: llévalas a los documentos de tu proyecto si valen.*",
        "",
        "- **Driver**:",
        "  - entra por la CLI",
        "- **A**:",
        "  - uno",
        "- **B**:",
        "  - dos (`a'b.py`)",
    ]
    assert decision_lines(AcceptedDecisions()) == []


def test_the_terminal_counts_them_only_when_there_are_any() -> None:
    green = _event("scenario.green", "A", attempt=1)

    assert tuple(_accepted(_call("A", 1), green).finished_lines()) == ()
    assert tuple(_accepted(_call("A", 1, "a"), green).finished_lines()) == (
        "El agente declaró 1 decisión donde la especificación calla; detalle en report.md.",
    )
    assert tuple(_accepted(_call("A", 1, "a", "b"), green).finished_lines()) == (
        "El agente declaró 2 decisiones donde la especificación calla; detalle en report.md.",
    )
