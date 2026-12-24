"""What a run's calls started with, from its journal, and how it is told (0.39.0, D2)."""

from typing import Any

import pytest

from lictor.domain.model import Event, HarnessDeclaration, HarnessPlugin, McpServer
from lictor.domain.start_context import (
    DOCTOR_TELLS,
    NO_MEASURE_YET,
    REMEDY_TITLE,
    UNMEASURED,
    StartCall,
    StartContext,
    run_end_lines,
    start_context,
    start_context_detail,
    start_context_lines,
    start_context_text,
)

RUN = "20261223-164330-b97c"
HARNESS = {
    "skills": ["a", "b"],
    "plugins": [{"name": "p", "source": "p@tienda"}],
    "mcp_servers": [{"name": "s", "source": "project"}],
}
BASE = "Ahí van la base del backend (su prompt de sistema y sus herramientas, que no se quita), "
REST = "tus instrucciones de usuario y tu arnés: Lictor no los separa."


def _event(kind: str, **data: Any) -> Event:
    return Event("1", f"lictor.{kind}.v1", "lictor/0.39.0", "t", runid=RUN, data=data)


def _call(context: object, size: object, **data: Any) -> Event:
    return _event("agent.finished", context_at_start=context, prompt={"bytes": size}, **data)


def _measured(*events: Event) -> StartContext:
    found = start_context(RUN, events)
    assert found is not None
    return found


# Synthetic, with the magnitudes of a real run: two roles, the driver's prompt twice as long.
EVENTS = (
    _event("run.started", instruction_bytes=6_300),
    _call(
        44_340,
        20_779,
        role="driver",
        model="claude-opus-5-5",
        turns=14,
        cost_usd=1.02,
        harness=HARNESS,
        harness_account={"plugins": ["q"], "mcp_servers": [], "skills": 16},
    ),
    _call(
        39_379,
        9_190,
        role="implement",
        model="claude-sonnet-5-5",
        turns=3,
        cost_usd=0.374,
        harness_account={"plugins": [], "mcp_servers": ["c", "d"], "skills": 4},
    ),
)


def test_the_data_holds_the_range_the_least_over_a_prompt_and_what_was_declared() -> None:
    assert _measured(*EVENTS).record() == {
        "run": RUN,
        "calls": 2,
        "context_min": 39_379,
        "context_max": 44_340,
        "outside_prompt_min": 36_315,
        "instruction_tokens": 2_100,
        "shortest": {
            "role": "implement",
            "model": "claude-sonnet-5-5",
            "turns": 3,
            "cost_usd": 0.374,
        },
        "skills": 2,
        "plugins": 1,
        "mcp_servers": 1,
        "account": {"skills": 16, "plugins": 1, "mcp_servers": 2},
    }


def test_the_text_says_what_was_measured_and_never_that_all_of_it_is_the_harness() -> None:
    assert start_context_text(_measured(*EVENTS)) == (
        f"en el run `{RUN}`, 2 llamadas medidas: cada una empezó con entre 39.379 y 44.340 "
        "tokens, y al menos 36.315 no eran del prompt de Lictor. "
        f"{BASE}las instrucciones del proyecto (unos 2.100), {REST} Declarado al arrancar: 2 "
        "skills, 1 plugin y 1 servidor MCP, contando lo que trae el backend; de tu cuenta, hasta "
        "16 skills, 1 plugin y 2 servidores MCP. La llamada más corta (implementación, "
        "`claude-sonnet-5-5`, 3 turnos) costó 0,37 $."
    )


def test_a_run_of_one_call_gives_one_figure_and_no_shortest() -> None:
    found = _measured(_call(39_379, 9_190, turns=1, cost_usd=0.3))

    assert found.shortest is None
    assert found.record()["shortest"] is None
    assert start_context_text(found) == (
        f"en el run `{RUN}`, 1 llamada medida: empezó con 39.379 tokens, y al menos 36.315 no "
        f"eran del prompt de Lictor. {BASE}las instrucciones del proyecto, {REST}"
    )


def test_calls_that_started_alike_give_one_figure() -> None:
    text = start_context_text(_measured(_call(900, 3), _call(900, 6)))

    assert "2 llamadas medidas: cada una empezó con 900 tokens, y" in text


def test_a_project_without_instructions_isnt_told_of_them() -> None:
    """Zero is a fact of the run's start; its absence, that the start didn't say (P6-2)."""
    found = _measured(_event("run.started", instruction_bytes=0), _call(900, 3))

    assert found.instruction_tokens == 0
    assert "instrucciones del proyecto" not in start_context_text(found)
    assert _measured(_event("run.started"), _call(900, 3)).instruction_tokens is None


def test_the_first_start_that_says_its_instructions_is_the_one_kept() -> None:
    found = _measured(
        _event("run.started"),
        _event("run.started", instruction_bytes=30),
        _event("run.started", instruction_bytes=60),
        _call(900, 3),
    )

    assert found.instruction_bytes == 30


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"context_at_start": 900},
        {"context_at_start": 900, "prompt": None},
        # A journal of 0.38.2: the prompt's file and its hash, without its size.
        {"context_at_start": 900, "prompt": {"path": "p", "hash": "h"}},
        {"context_at_start": 900, "prompt": {"bytes": "3"}},
        {"context_at_start": "900", "prompt": {"bytes": 3}},
        # Cut before the model answered: no context was read.
        {"context_at_start": 0, "prompt": {"bytes": 3}},
        {"prompt": {"bytes": 3}},
        # A journal somebody wrote by hand: neither is a count.
        {"context_at_start": True, "prompt": {"bytes": 3}},
        {"context_at_start": 900, "prompt": {"bytes": True}},
        {"context_at_start": 900, "prompt": {"bytes": -3}},
    ],
)
def test_a_call_without_both_facts_measured_nothing(data: dict[str, Any]) -> None:
    assert StartCall.of(data) is None
    assert start_context(RUN, [_event("agent.finished", **data)]) is None


def test_only_finished_calls_count() -> None:
    other = _event("agent.started", context_at_start=5, prompt={"bytes": 3}, harness=HARNESS)

    assert start_context(RUN, [other]) is None
    found = _measured(other, _call(1, 1))
    assert (len(found.calls), found.harness) == (1, None)


def test_a_call_keeps_what_the_journal_says_of_it() -> None:
    data = {"role": "refactor", "model": "m", "turns": 2, "cost_usd": 1}
    both = {"context_at_start": 1, "prompt": {"bytes": 0}}

    assert StartCall.of({**both, **data}) == StartCall(1, 0, "refactor", "m", 2, 1.0)
    odd = {"role": None, "model": None, "turns": "2", "cost_usd": "1"}
    assert StartCall.of({**both, **odd}) == StartCall(1, 0)


def test_a_prompt_estimated_over_the_context_leaves_nothing_over_it() -> None:
    """The estimate is on the high side: the text says nothing rather than a negative figure."""
    found = _measured(_call(100, 301))

    assert found.outside_prompt_min == 0
    assert start_context_text(found) == (
        f"en el run `{RUN}`, 1 llamada medida: empezó con 100 tokens."
    )
    assert _measured(_call(102, 303)).outside_prompt_min == 1


def test_the_shortest_call_has_a_known_cost_and_the_least_of_a_tie() -> None:
    """A call the timeout cut declares no cost, and the journal keeps a zero: not a price."""
    calls = (
        StartCall(9, 3, "driver", "m", turns=1),
        StartCall(9, 3, "driver", "m", turns=0, cost_usd=0.1),
        StartCall(9, 3, "driver", "m", turns=2, cost_usd=0.5),
        StartCall(9, 3, "implement", "m", turns=2, cost_usd=0.4),
        StartCall(9, 3, "driver", "m", turns=5, cost_usd=0.2),
    )

    assert StartContext(RUN, calls).shortest == calls[3]
    assert StartContext(RUN, calls[:2]).shortest is None
    one = StartContext(RUN, (calls[0], StartCall(9, 3, "driver", "m", 1, 1.5)))
    assert "(driver, `m`, 1 turno) costó 1,50 $." in start_context_text(one)


def test_without_a_declaration_nothing_is_told_of_the_harness() -> None:
    found = _measured(_call(900, 3, harness_account={"skills": 3}))

    assert "Declarado" not in start_context_text(found)
    record = found.record()
    assert [record[key] for key in ("skills", "plugins", "mcp_servers", "account")] == [None] * 4


@pytest.mark.parametrize(
    ("harness", "skills", "told"),
    [
        (HarnessDeclaration(), 0, None),
        (HarnessDeclaration(skills=("a",)), 0, "1 skill, contando lo que trae el backend."),
        (
            HarnessDeclaration(plugins=(HarnessPlugin("p"), HarnessPlugin("q")), skills=("a",)),
            0,
            "1 skill y 2 plugins, contando lo que trae el backend.",
        ),
        (
            HarnessDeclaration(account_mcp_servers=(McpServer("c"),)),
            0,
            "de tu cuenta, hasta 1 servidor MCP.",
        ),
        (HarnessDeclaration(), 2, "de tu cuenta, hasta 2 skills."),
    ],
)
def test_only_the_pieces_there_are_get_named(
    harness: HarnessDeclaration, skills: int, told: str | None
) -> None:
    found = StartContext(RUN, (StartCall(900, 3),), harness=harness, account_skills=skills)
    text = start_context_text(found)

    if told is None:
        assert "Declarado" not in text
    else:
        assert text.endswith(f" Declarado al arrancar: {told}")


def test_the_first_declaration_is_the_one_kept_and_odd_accounts_are_left_out() -> None:
    found = _measured(
        _call(900, 3, harness={"skills": ["a"]}, harness_account="x"),
        _call(900, 3, harness={"skills": ["b", "c"]}, harness_account={"plugins": "zzz"}),
        _call(900, 3, harness_account={"plugins": ["p"], "skills": "9"}),
    )

    assert found.harness == HarnessDeclaration(skills=("a",), account_plugins=(HarnessPlugin("p"),))
    assert found.account_skills == 0


@pytest.mark.parametrize("key", ["plugins", "mcp_servers"])
def test_the_account_counts_the_most_one_call_had_wherever_it_came(key: str) -> None:
    listed: list[list[str]] = [["a"], ["b", "c", "d"], ["e", "f"]]
    calls = [_call(900, 3, harness=HARNESS, harness_account={key: names}) for names in listed]

    account = _measured(*calls).record()["account"]

    assert account == {"skills": 0, "plugins": 0, "mcp_servers": 0, key: 3}


def test_doctor_tells_the_measure_then_a_line_per_remedy() -> None:
    found = _measured(*EVENTS)
    text = start_context_text(found)

    assert start_context_detail(found, ("uno", "dos")) == (
        f"{text}\n  {REMEDY_TITLE}\n  - uno\n  - dos"
    )
    assert "Lictor no elige qué se carga" in REMEDY_TITLE
    assert start_context_detail(found, ()) == text
    assert start_context_detail(None, ("uno",)) == NO_MEASURE_YET


def test_the_reports_section_tells_the_same_and_sends_to_doctor() -> None:
    found = _measured(*EVENTS)

    assert start_context_lines(found) == [
        f"- E{start_context_text(found)[1:]}",
        DOCTOR_TELLS,
    ]
    assert start_context_lines(None) == [UNMEASURED]


def test_the_runs_end_adds_one_line_and_none_without_a_measure() -> None:
    assert run_end_lines([]) == []
    assert run_end_lines([StartCall(1_234_567, 0), StartCall(31_000, 3)]) == [
        "Contexto de partida: al menos 30.999 tokens por llamada fuera del prompt de Lictor, "
        "2 llamadas medidas."
    ]
