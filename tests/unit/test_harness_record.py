"""What the journal keeps of the person's harness, and what the terminal and report say (0.37.0)."""

from dataclasses import replace
from typing import Any

import pytest

from lictor.domain.harness import HarnessRefusal, harness_digest
from lictor.domain.harness_paths import HarnessPaths, harness_paths_lines
from lictor.domain.harness_record import (
    HARNESS_TITLE,
    NOT_VERIFIED,
    UNSEEN,
    HarnessReport,
    HarnessWatch,
    account_record,
    changes_text,
    declaration_from_record,
    declaration_record,
    declaration_warnings,
    harness_blocked_reason,
    harness_call,
    harness_summary,
    ignored_allow_text,
    model_matches,
    refusal_from_record,
    refusals_from_record,
    refusals_record,
)
from lictor.domain.model import (
    AgentResult,
    HarnessDeclaration,
    HarnessPlugin,
    HookRuns,
    McpServer,
    ModelUsage,
    Tokens,
)

DECL = HarnessDeclaration(
    cli_version="2.1.346",
    model="claude-haiku-5-5",
    permission_mode="dontAsk",
    skills=("demo", "review"),
    agents=("helper",),
    plugins=(HarnessPlugin("agents-md", "builtin", "1.0"),),
    mcp_servers=(McpServer("echo", "project", "pending"),),
    memory=False,
    api_key_source="none",
    additional_directories=("/srv",),
    sandbox="off",
    output_style="default",
    local_files=(("CLAUDE.local.md", "a" * 64),),
)
ACCOUNT = replace(
    DECL,
    account_plugins=(HarnessPlugin("tools", "tools@synced", "2"),),
    account_mcp_servers=(McpServer("Gmail", "claudeai"), McpServer("Drive", "claudeai")),
    account_skills=("anthropic-skills:pdf", "anthropic-skills:docx", "tools:x"),
)
REWRITTEN = HarnessRefusal("rewritten", "uv run pytest -q", "rtk uv run pytest -q")
DENIED = HarnessRefusal("denied", "uv run ruff check", "uv run ruff check")


def _result(decl: HarnessDeclaration | None = DECL, **fields: Any) -> AgentResult:
    return AgentResult(status="success", harness=decl, **fields)


def _call(
    previous: HarnessDeclaration | None,
    result: AgentResult,
    *,
    model: str = "haiku",
    excluded: tuple[str, ...] = ("lictor",),
    refusals: tuple[HarnessRefusal, ...] = (),
) -> dict[str, object]:
    return dict(
        harness_call(previous, result, model=model, excluded=excluded, refusals=refusals).data
    )


# The records


def test_a_declaration_survives_its_record_without_the_accounts_part() -> None:
    record = declaration_record(ACCOUNT)

    assert declaration_from_record(record) == DECL
    assert record["local_files"] == {"CLAUDE.local.md": "a" * 64}
    assert record["mcp_servers"] == [{"name": "echo", "source": "project", "status": "pending"}]
    assert record["plugins"] == [{"name": "agents-md", "source": "builtin", "version": "1.0"}]


def test_a_record_with_memory_on_keeps_it() -> None:
    on = replace(DECL, memory=True)

    assert declaration_from_record(declaration_record(on)) == on


@pytest.mark.parametrize("raw", [None, "x", ["a"]])
def test_what_isnt_a_record_holds_no_declaration(raw: object) -> None:
    assert declaration_from_record(raw) is None


def test_a_damaged_record_keeps_what_it_can_read() -> None:
    raw = {
        "cli_version": 3,
        "skills": ["demo", 4],
        "plugins": ["x", {"name": "p"}],
        "mcp_servers": "no",
        "memory": "true",
        "local_files": {"a": "1", "b": 2},
    }

    assert declaration_from_record(raw) == HarnessDeclaration(
        skills=("demo",), plugins=(HarnessPlugin("p"),), local_files=(("a", "1"),)
    )
    assert declaration_from_record({"local_files": ["a"]}) == HarnessDeclaration()


def test_the_accounts_part_is_named_and_its_skills_counted() -> None:
    assert account_record(ACCOUNT) == {
        "plugins": ["tools"],
        "mcp_servers": ["Gmail", "Drive"],
        "skills": 3,
    }
    assert account_record(DECL) is None
    assert account_record(replace(DECL, account_skills=("a:b",))) == {
        "plugins": [],
        "mcp_servers": [],
        "skills": 1,
    }
    assert account_record(replace(DECL, account_mcp_servers=(McpServer("x"),))) is not None
    assert account_record(replace(DECL, account_plugins=(HarnessPlugin("x"),))) is not None


def test_refusals_survive_their_record() -> None:
    sub = replace(REWRITTEN, by_subagent=True)
    record = refusals_record([sub, DENIED])

    assert record[0] == {
        "kind": "rewritten",
        "asked": "uv run pytest -q",
        "denied": "rtk uv run pytest -q",
        "by_subagent": True,
    }
    assert refusals_from_record(record) == (sub, DENIED)


@pytest.mark.parametrize(
    "raw",
    [None, "x", {"kind": "otro", "asked": "a"}, {"asked": "a"}],
)
def test_what_isnt_a_refusal_is_left_out(raw: object) -> None:
    assert refusal_from_record(raw) is None
    assert refusals_from_record([raw, refusals_record([DENIED])[0]]) == (DENIED,)
    assert refusals_from_record("x") == ()


def test_a_damaged_refusal_keeps_its_kind() -> None:
    assert refusal_from_record({"kind": "denied", "asked": 1, "by_subagent": "yes"}) == (
        HarnessRefusal("denied", "", "")
    )


# The model


@pytest.mark.parametrize(
    ("role", "declared", "matches"),
    [
        ("haiku", "claude-haiku-5-5", True),
        ("claude-sonnet-5-5", "claude-sonnet-5-5", True),
        ("claude-opus-5-5", "claude-opus-5-5-20261101", True),
        ("opus[1m]", "claude-opus-5-5[1m]", True),
        ("opus[1m]", "claude-opus-5-5", True),
        ("haiku", "claude-sonnet-5-5", False),
        ("claude-opus-5", "claude-opus-5-5x", False),
        ("son", "claude-sonnet-5-5", False),
        ("claude-sonnet-5-5", "claude-sonnet-5-5-x", False),
        ("claude-sonnet-5-5", "claude-sonnet-5-5-2026110", False),
        ("claude-sonnet-5-5", "claude-sonnet-5-5-2026110x", False),
        ("claude-sonnet-5", "claude-sonnet-5-20261101", True),
        ("", "claude-haiku-5-5", True),
        ("haiku", "", True),
        ("[1m]", "claude-haiku-5-5", True),
    ],
)
def test_the_declared_model_is_the_roles_by_name_date_or_alias(
    role: str, declared: str, matches: bool
) -> None:
    assert model_matches(role, declared) is matches


# What a call writes


def test_the_runs_first_call_records_the_whole_declaration_and_its_digest() -> None:
    data = _call(None, _result())

    assert data == {"harness_sha": harness_digest(DECL), "harness": declaration_record(DECL)}


def test_a_call_with_the_same_harness_records_only_its_digest() -> None:
    other_model = replace(DECL, model="claude-sonnet-5-5")

    data = _call(DECL, _result(other_model), model="sonnet")

    assert data == {"harness_sha": harness_digest(DECL)}


def test_a_call_whose_harness_changed_records_it_and_what_changed() -> None:
    changed = replace(DECL, skills=("demo", "deploy"), memory=True)

    data = _call(DECL, _result(changed))

    assert data["harness"] == declaration_record(changed)
    assert data["harness_changed"] == [
        {"field": "memory", "added": ["true"], "removed": ["false"]},
        {"field": "skills", "added": ["deploy"], "removed": ["review"]},
    ]


def test_a_call_that_declared_nothing_keeps_only_its_refusals_and_facts() -> None:
    harness = harness_call(
        DECL,
        _result(None, backgrounded=True),
        model="haiku",
        excluded=(),
        refusals=(REWRITTEN,),
    )

    assert harness.sha is None
    assert harness.refusals == (REWRITTEN,)
    assert dict(harness.data) == {
        "backgrounded": True,
        "harness_refusals": refusals_record([REWRITTEN]),
    }


def test_a_call_writes_the_accounts_part_the_skills_it_shouldnt_have_and_another_model() -> None:
    loaded = replace(ACCOUNT, skills=("demo", "lictor"), model="claude-sonnet-5-5")

    harness = harness_call(
        loaded, _result(loaded), model="haiku", excluded=("lictor",), refusals=()
    )

    assert harness.sha == harness_digest(loaded)
    assert harness.data == {
        "harness_sha": harness_digest(loaded),
        "harness_account": account_record(ACCOUNT),
        "lictor_skills_loaded": ["lictor"],
        "harness_model": "claude-sonnet-5-5",
    }


def test_what_the_subagents_and_hooks_did_goes_with_the_call_when_there_is_any() -> None:
    result = _result(
        subagent_turns=(("claude-sonnet-5-5", 4),),
        model_usage=(
            ModelUsage("claude-haiku-5-5", 0.01, Tokens(1, 2, 3, 4)),
            ModelUsage("claude-sonnet-5-5", 0.02, Tokens(5, 6, 7, 8)),
        ),
        hooks=(HookRuns("PreToolUse:Bash", 3, 1),),
        context_at_start=21_000,
        context_window=1_000_000,
    )

    data = _call(DECL, result)

    assert data["subagent_turns"] == {"claude-sonnet-5-5": 4}
    assert data["model_usage"] == {
        "claude-haiku-5-5": {
            "cost_usd": 0.01,
            "input": 1,
            "output": 2,
            "cache_read": 3,
            "cache_write": 4,
        },
        "claude-sonnet-5-5": {
            "cost_usd": 0.02,
            "input": 5,
            "output": 6,
            "cache_read": 7,
            "cache_write": 8,
        },
    }
    assert data["hooks"] == {"PreToolUse:Bash": {"runs": 3, "rewrote": 1}}
    assert data["context_at_start"] == 21_000
    assert data["context_window"] == 1_000_000
    assert "backgrounded" not in data


def test_a_call_that_declared_no_window_keeps_none() -> None:
    data = _call(DECL, _result(context_at_start=21_000))

    assert "context_window" not in data


# The terminal


def test_the_summary_counts_what_a_file_configures_and_the_accounts_part_apart() -> None:
    assert harness_summary(DECL) == (
        "2 skills, 1 subagente, 1 plugin, 1 servidor MCP; memoria apagada"
    )
    many = replace(
        DECL,
        skills=("a",),
        agents=(),
        plugins=(),
        mcp_servers=(McpServer("a"), McpServer("b")),
        memory=True,
    )
    assert harness_summary(many, {"plugins": ["p"], "mcp_servers": ["a", "b", 3]}) == (
        "1 skill, 0 subagentes, 0 plugins, 2 servidores MCP; memoria encendida; de la cuenta: "
        "1 plugin, 2 servidores"
    )
    assert harness_summary(DECL, {"plugins": [], "mcp_servers": ["g"]}).endswith(
        "; de la cuenta: 0 plugins, 1 servidor"
    )
    assert harness_summary(DECL, {}) == harness_summary(DECL)


def test_what_changed_is_told_field_by_field() -> None:
    raw = [
        {"field": "skills", "added": ["deploy"], "removed": ["review"]},
        {"field": "memory", "added": [], "removed": []},
        "x",
    ]

    assert changes_text(raw) == "skills +deploy -review; memory"
    assert changes_text(None) == ""


def test_a_declaration_warns_of_memory_another_mode_and_an_api_key() -> None:
    assert declaration_warnings(DECL, subscription=True) == []
    odd = replace(DECL, memory=True, permission_mode="acceptEdits", api_key_source="ANTHROPIC")

    [memory, mode, key] = declaration_warnings(odd, subscription=True)

    assert memory.startswith("la memoria automática del agente está encendida")
    assert "`acceptEdits`, no en `dontAsk`" in mode
    assert "(`ANTHROPIC`)" in key
    assert "no por la suscripción" in key
    assert len(declaration_warnings(odd, subscription=False)) == 2
    assert declaration_warnings(replace(DECL, permission_mode=""), subscription=True) == []
    assert declaration_warnings(replace(DECL, api_key_source=""), subscription=True) == []


def _finished(**data: object) -> dict[str, object]:
    return {"model": "haiku", "cost_kind": "notional_subscription", **data}


def test_the_terminal_names_the_harness_at_the_runs_first_call() -> None:
    watch = HarnessWatch()
    first = _finished(
        harness=declaration_record(DECL), harness_account={"plugins": ["p"], "mcp_servers": []}
    )

    assert watch.observe("driver", first) == [
        "Arnés del agente: 2 skills, 1 subagente, 1 plugin, 1 servidor MCP; memoria apagada; "
        "de la cuenta: 1 plugin, 0 servidores."
    ]
    assert watch.observe("driver", _finished(harness_account="x")) == []
    assert watch.observe("driver", _finished(harness=declaration_record(DECL))) == [
        "Arnés del agente: 2 skills, 1 subagente, 1 plugin, 1 servidor MCP; memoria apagada."
    ]


def test_the_terminal_warns_when_the_harness_changed_and_of_what_it_declares() -> None:
    changed = replace(DECL, memory=True)
    data = _finished(
        harness=declaration_record(changed),
        harness_changed=[{"field": "memory", "added": ["true"], "removed": ["false"]}],
    )

    lines = HarnessWatch().observe("IVA-001", data)

    assert lines[0] == "⚠ IVA-001: el arnés cambió entre llamadas: memory +true -false."
    assert lines[1].startswith("⚠ IVA-001: la memoria automática del agente está encendida")
    assert lines[1].endswith("versión de Claude Code.")
    assert len(lines) == 2


def test_an_api_key_warns_only_under_a_subscription() -> None:
    keyed = declaration_record(replace(DECL, api_key_source="ANTHROPIC_API_KEY"))

    assert len(HarnessWatch().observe("x", _finished(harness=keyed))) == 2
    assert len(HarnessWatch().observe("x", _finished(harness=keyed, cost_kind="estimated"))) == 1


def test_what_repeats_at_every_call_is_told_once_per_run() -> None:
    watch = HarnessWatch()
    data = _finished(
        lictor_skills_loaded=["lictor"],
        harness_model="claude-sonnet-5-5",
        harness_refusals=refusals_record([DENIED, DENIED, REWRITTEN]),
    )

    lines = watch.observe("IVA-001", data)

    assert lines == [
        "⚠ IVA-001: el agente cargó la skill de Lictor (lictor), y no debería: comprueba la "
        "versión de Claude Code.",
        "⚠ IVA-001: el agente trabajó con `claude-sonnet-5-5`, no con el modelo de su papel "
        "(`haiku`): lo cambia tu arnés.",
        "⚠ IVA-001: tu arnés denegó `uv run ruff check`, que Lictor concede al agente: lo "
        "deniega una regla o un hook tuyos, y sin esa orden el agente no puede comprobar su "
        "trabajo.",
    ]
    assert watch.observe("IVA-002", data) == []
    another = _finished(lictor_skills_loaded=["lictor", "lictor-x"], harness_model=3)
    assert watch.observe("IVA-002", another) == [
        "⚠ IVA-002: el agente cargó la skill de Lictor (lictor-x), y no debería: comprueba la "
        "versión de Claude Code."
    ]
    assert watch.observe("IVA-002", _finished(harness_model="")) == []


# The report


def _report(*calls: tuple[str, str, dict[str, object]]) -> HarnessReport:
    report = HarnessReport()
    for where, role, data in calls:
        report.finished(where, role, data)
    return report


def test_the_section_says_lictor_doesnt_verify_and_what_it_cant_see() -> None:
    report = HarnessReport()
    report.run_started({"ignored_allow": {".claude/settings.json": 3, "x": "y"}})

    assert report.lines() == [
        NOT_VERIFIED,
        "",
        f"- {UNSEEN}",
        f"- ⚠ {ignored_allow_text('.claude/settings.json', 3)}",
        "- *Ninguna llamada declaró su arnés.*",
    ]
    assert HARNESS_TITLE == "Arnés del agente"


def test_the_section_lists_the_harness_paths_and_the_local_files() -> None:
    """P3: what only a person changes, from `run.started`, before what the calls declared."""
    paths = HarnessPaths(roots=(".claude",), named=("docs/r.md",), files=(("docs/r.md", "a" * 64),))
    report = HarnessReport()
    report.run_started({"harness_paths": paths.record(), "local_harness": paths.local_record()})

    assert report.lines()[3:5] == harness_paths_lines(paths)
    assert report.paths == paths


def test_a_start_with_only_the_local_files_reads_them() -> None:
    paths = HarnessPaths(local=(("CLAUDE.local.md", "a" * 64),))
    report = HarnessReport()
    report.run_started({"local_harness": paths.local_record()})

    assert report.paths == paths


def test_a_start_without_the_field_ignores_nothing() -> None:
    report = HarnessReport()
    report.run_started({"ignored_allow": "x"})

    assert report.ignored_allow == {}
    assert report.paths is None


def test_the_section_gives_the_first_declaration_with_its_context() -> None:
    first = _finished(
        harness=declaration_record(DECL),
        context_at_start=21_000,
        harness_account={"plugins": ["tools"], "mcp_servers": ["Gmail"], "skills": 3},
    )
    later = _finished(
        harness=declaration_record(replace(DECL, model="otro")),
        context_at_start=5,
        harness_account={"plugins": ["tools", "more"], "mcp_servers": [], "skills": "x"},
    )

    lines = _report(("driver, intento 1", "driver", first), ("IVA-001", "implement", later))
    found = lines.lines()

    assert found[3:] == [
        "",
        "Primera declaración:",
        "- Claude Code 2.1.346, modelo `claude-haiku-5-5`, modo `dontAsk`, memoria apagada",
        "- Skills: `demo`, `review`",
        "- Subagentes: `helper`",
        "- Plugins: `agents-md (builtin, 1.0)`",
        "- Servidores MCP (estado al arrancar): `echo (project, pending)`",
        f"- Ficheros locales: `CLAUDE.local.md ({'a' * 12})`",
        "- Contexto al empezar: 21000 tokens",
        "- De la cuenta (no entra en el hash): plugins `more`, `tools`, servidores `Gmail`, "
        "3 skills",
    ]


def test_an_empty_declaration_says_what_it_doesnt_know() -> None:
    bare = _finished(harness=declaration_record(HarnessDeclaration(mcp_servers=(McpServer("m"),))))

    found = _report(("driver", "driver", bare)).lines()

    assert found[5] == "- Claude Code ?, modelo `?`, modo `?`, memoria apagada"
    assert found[6] == "- Skills: ninguno"
    assert found[9] == "- Servidores MCP (estado al arrancar): `m (, ?)`"
    assert len(found) == 11


def test_the_section_gives_the_changes_each_roles_extras_and_the_warnings() -> None:
    changed = [{"field": "skills", "added": ["deploy"], "removed": []}]
    calls = [
        ("driver, intento 1", "driver", _finished(harness=declaration_record(DECL))),
        (
            "IVA-001, intento 1",
            "implement",
            _finished(
                harness_changed=changed,
                subagent_turns={"claude-sonnet-5-5": 4, "bad": "x"},
                model_usage={"claude-sonnet-5-5": {"cost_usd": 0.5}, "bad": "x", "n": {}},
                hooks={"PreToolUse:Bash": {"runs": 2, "rewrote": 1}, "bad": "x"},
                harness_refusals=refusals_record([DENIED, REWRITTEN]),
                lictor_skills_loaded=["lictor"],
                harness_model="claude-sonnet-5-5",
            ),
        ),
        (
            "IVA-001, intento 2",
            "implement",
            _finished(
                subagent_turns={"claude-sonnet-5-5": 1},
                model_usage={"claude-sonnet-5-5": {"cost_usd": 0.25}},
                hooks={"PreToolUse:Bash": {"runs": 1}},
                harness_refusals=refusals_record([DENIED, REWRITTEN]),
                harness_model="",
            ),
        ),
        ("IVA-002, intento 1", "refactor", _finished(subagent_turns="x", hooks="x")),
    ]

    found = _report(*calls).lines()

    tail = found[found.index("Cambios entre llamadas:") :]
    assert tail == [
        "Cambios entre llamadas:",
        "- IVA-001, intento 1: skills +deploy",
        "",
        "Por papel:",
        "- implementación: turnos de subagentes: claude-sonnet-5-5 5; coste por modelo: "
        "claude-sonnet-5-5 0.75 $; hooks: PreToolUse:Bash 3 (1 reescrituras)",
        "- Los tokens de los subagentes están en el coste por modelo, no en los de la llamada.",
        "",
        "- ⚠ El agente cargó la skill de Lictor `lictor`.",
        "- ⚠ El agente trabajó con `claude-sonnet-5-5`, no con el modelo de su papel.",
        "- ⚠ tu arnés denegó `uv run ruff check`, que Lictor concede al agente: lo deniega una "
        "regla o un hook tuyos, y sin esa orden el agente no puede comprobar su trabajo "
        "(2 llamadas).",
        "- ⚠ Un hook reescribió `uv run pytest -q` en `rtk uv run pytest -q`, que se denegó "
        "(2 llamadas).",
    ]


def test_one_call_of_each_is_counted_as_one() -> None:
    calls = [
        ("driver", "driver", _finished(harness=declaration_record(DECL))),
        ("IVA-001", "implement", _finished(harness_refusals=refusals_record([DENIED, REWRITTEN]))),
    ]

    found = _report(*calls).lines()

    assert found[-2].endswith("(1 llamada).")
    assert found[-1].endswith("(1 llamada).")
    assert "Por papel:" not in found


# The pause


def test_the_pause_names_the_rewritten_command_and_puts_the_roles_remedy_first() -> None:
    reason = harness_blocked_reason(REWRITTEN)

    assert reason.startswith(
        "Ejecución detenida: un hook de tu arnés reescribió `uv run pytest -q`, una orden que "
        "Lictor concede al agente, en `rtk uv run pytest -q`, y Claude Code la denegó."
    )
    assert "no se ha gastado ningún intento" in reason
    first, second = reason.index("`LICTOR_AGENT_ROLE`"), reason.index("ajustes de usuario")
    assert first < second
    assert "permitir `rtk uv run pytest -q` en tus ajustes de usuario" in reason
    assert "una regla en los ajustes del proyecto no se aplica en un run" in reason
    assert reason.endswith("Vuelve a lanzar `lictor run` y se reanuda.")


def test_a_subagents_rewritten_command_says_so() -> None:
    reason = harness_blocked_reason(replace(REWRITTEN, by_subagent=True))

    assert "concede al agente y que pidió un subagente, en `rtk" in reason


def test_a_pause_whose_refusal_was_lost_still_gives_its_remedies() -> None:
    reason = harness_blocked_reason(None)

    assert "reescribió una orden que Lictor concede al agente en la forma reescrita" in reason
    assert "permitir la forma reescrita en tus ajustes de usuario" in reason


# The texts, whole


def test_each_warning_of_a_declaration_reads_whole() -> None:
    odd = replace(DECL, memory=True, permission_mode="acceptEdits", api_key_source="ANTHROPIC")

    assert declaration_warnings(odd, subscription=True) == [
        "la memoria automática del agente está encendida, y Lictor la apaga: comprueba la "
        "versión de Claude Code",
        "el agente corre en modo `acceptEdits`, no en `dontAsk`: lo fija un ajuste gestionado de "
        "tu organización; las denegaciones de Lictor siguen",
        "el arnés pone una clave de API (`ANTHROPIC`): la llamada se cobra por API, no por la "
        "suscripción",
    ]


def test_the_pause_reads_whole() -> None:
    assert harness_blocked_reason(REWRITTEN) == (
        "Ejecución detenida: un hook de tu arnés reescribió `uv run pytest -q`, una orden que "
        "Lictor concede al agente, en `rtk uv run pytest -q`, y Claude Code la denegó. El agente "
        "no puede comprobar su trabajo así, y la causa se repetiría en cada llamada: no se ha "
        "gastado ningún intento ni se ha penalizado ningún escenario. Dos remedios: 1) que el "
        "hook no reescriba órdenes cuando la variable `LICTOR_AGENT_ROLE` está definida, lo que "
        "deja las concesiones y las denegaciones de Lictor como son; o 2) permitir `rtk uv run "
        "pytest -q` en tus ajustes de usuario (`~/.claude/settings.json`), sabiendo que pasará "
        "toda orden que el hook envuelva, también las que Lictor deniega por prefijo; una regla "
        "en los ajustes del proyecto no se aplica en un run. Vuelve a lanzar `lictor run` y se "
        "reanuda."
    )


def test_a_role_model_with_brackets_is_read_up_to_the_first() -> None:
    assert model_matches("haiku[x[y]", "claude-haiku-5-5")


def test_an_account_part_that_isnt_a_mapping_is_left_out_of_the_first_line() -> None:
    data = _finished(harness=declaration_record(DECL), harness_account="x")

    assert HarnessWatch().observe("driver", data) == [
        "Arnés del agente: 2 skills, 1 subagente, 1 plugin, 1 servidor MCP; memoria apagada."
    ]


def test_several_skills_and_a_call_without_its_roles_model_read_whole() -> None:
    data = {"lictor_skills_loaded": ["lictor", "lictor-x"], "harness_model": "otro"}

    assert HarnessWatch().observe("x", data) == [
        "⚠ x: el agente cargó la skill de Lictor (lictor, lictor-x), y no debería: comprueba la "
        "versión de Claude Code.",
        "⚠ x: el agente trabajó con `otro`, no con el modelo de su papel (``): lo cambia tu arnés.",
    ]


def test_the_report_reads_memory_one_skill_of_the_account_and_each_role_whole() -> None:
    on = replace(DECL, memory=True)
    calls = [
        (
            "driver",
            "driver",
            _finished(
                harness=declaration_record(on), harness_account={"mcp_servers": [], "skills": 1}
            ),
        ),
        (
            "IVA-001",
            "implement",
            _finished(
                harness_changed=[{"field": "skills", "added": ["x"], "removed": []}],
                subagent_turns={"a": 1, "b": 2},
                model_usage={"a": {"cost_usd": 0.1}, "b": {"cost_usd": 0.2}},
                hooks={"h1": {"rewrote": 1}, "h2": {"runs": 2}},
            ),
        ),
    ]

    found = _report(*calls).lines()

    assert found[5] == (
        "- Claude Code 2.1.346, modelo `claude-haiku-5-5`, modo `dontAsk`, memoria encendida"
    )
    assert "- De la cuenta (no entra en el hash): plugins ninguno, servidores ninguno, 1 skill" in (
        found
    )
    at = found.index("Cambios entre llamadas:")
    assert found[at - 1] == ""
    assert found[at + 4] == (
        "- implementación: turnos de subagentes: a 1, b 2; coste por modelo: a 0.10 $, b 0.20 $; "
        "hooks: h1 0 (1 reescrituras), h2 2 (0 reescrituras)"
    )


def test_an_account_whose_skills_arent_counted_has_none() -> None:
    calls = [
        ("driver", "driver", _finished(harness=declaration_record(DECL))),
        ("x", "implement", _finished(harness_account={"plugins": ["p"], "skills": "x"})),
    ]

    found = _report(*calls).lines()

    assert "- De la cuenta (no entra en el hash): plugins `p`, servidores ninguno, 0 skills" in (
        found
    )


# What the context weighs (H4c and H5 of P7, 0.38.2)

_MEASURE = {"bytes": 147_276, "tokens": 49_092, "window": 200_000}


def _context_report(
    role: str, start: dict[str, object] | None = None, **first: object
) -> list[str]:
    report = HarnessReport()
    for data in [start] if start is not None else []:
        report.run_started(data)
    report.finished("primera", role, _finished(harness=declaration_record(DECL), **first))
    return [
        line for line in report.lines() if "Contexto" in line or "prompt" in line or "resto" in line
    ]


def test_the_context_at_start_goes_against_the_window_and_the_rest_is_the_harnesss() -> None:
    lines = _context_report(
        "driver",
        {"driver_prompt_measure": _MEASURE},
        context_at_start=83_859,
        context_window=1_000_000,
    )

    assert lines == [
        "- Contexto al empezar: 83859 tokens de 1000000 (lo que declara el backend)",
        "- El prompt del driver, medido al empezar el run en su peor caso y con las "
        "instrucciones del proyecto: unos 49092 tokens",
        "- El resto, unos 34767 o más, es del backend y de tu arnés: su prompt de sistema y sus "
        "herramientas, tus instrucciones de usuario, las descripciones de skills y subagentes, y "
        "los esquemas de los MCP",
    ]


@pytest.mark.parametrize("role", ["implement", "refactor"])
def test_a_first_call_that_isnt_a_drivers_gives_no_rest(role: str) -> None:
    """The measure is of the driver's prompt: against another call's context it says nothing."""
    lines = _context_report(role, {"driver_prompt_measure": _MEASURE}, context_at_start=83_859)

    assert lines == [
        "- Contexto al empezar: 83859 tokens",
        "- El prompt del driver, medido al empezar el run en su peor caso y con las "
        "instrucciones del proyecto: unos 49092 tokens",
    ]


@pytest.mark.parametrize(("context", "told"), [(49_092, False), (49_093, True), (0, False)])
def test_the_rest_is_told_only_when_the_context_passes_the_measure(
    context: int, told: bool
) -> None:
    lines = _context_report("driver", {"driver_prompt_measure": _MEASURE}, context_at_start=context)

    assert any(line.startswith("- El resto, unos 1 o más") for line in lines) is told
    assert any(line.startswith("- El resto") for line in lines) is told


def test_without_a_measure_the_context_goes_alone() -> None:
    """A run whose scenarios didn't load measured nothing; a journal before 0.38.2 neither."""
    assert _context_report("driver", {}, context_at_start=21_000, context_window=200_000) == [
        "- Contexto al empezar: 21000 tokens de 200000 (lo que declara el backend)"
    ]
    assert _context_report("driver", None, context_at_start=21_000) == [
        "- Contexto al empezar: 21000 tokens"
    ]


def test_the_first_starts_measure_is_the_one_kept() -> None:
    """A resumed run starts again: the measure before its first call is the first one."""
    report = HarnessReport()
    report.run_started({"driver_prompt_measure": _MEASURE})
    report.run_started({"driver_prompt_measure": {**_MEASURE, "tokens": 7}})
    report.run_started({})

    assert report.prompt_measure is not None
    assert report.prompt_measure.tokens == 49_092


def test_the_window_and_the_role_are_the_first_calls() -> None:
    report = HarnessReport()
    first = _finished(harness=declaration_record(DECL), context_at_start=10, context_window=5)
    later = _finished(harness=declaration_record(DECL), context_at_start=20, context_window=9)
    report.finished("a", "driver", first)
    report.finished("b", "implement", later)

    assert (report.context_at_start, report.context_window, report.first_role) == (
        10,
        5,
        "driver",
    )
