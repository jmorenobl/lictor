"""What HEAD holds of the person's harness, as `doctor` tells it (0.37.0)."""

from lictor.domain.harness_record import ACCOUNT_UNSEEN, ignored_allow_text
from lictor.domain.project_harness import (
    HARNESS_CHECK,
    PROMPT_UNCOUNTED,
    USER_SETTINGS_UNSEEN,
    InstructionFile,
    ProjectHarness,
    harness_detail,
    harness_warnings,
    ignored_allow_record,
    with_instructions,
)

HARNESS = ProjectHarness(
    instructions=(InstructionFile("CLAUDE.md", "Reglas ñ\n"), InstructionFile("docs/x.md", "x")),
    invalid_json=(".mcp.json",),
    mcp_servers=("echo", "db"),
    hook_commands=("scripts/hook.sh", "rtk hook"),
    ignored_allow=((".claude/settings.json", 4),),
)


def test_the_instructions_are_measured_in_bytes_and_read_by_path() -> None:
    assert HARNESS.instructions[0].size == 10
    assert HARNESS.instruction_bytes == 11
    assert HARNESS.instruction_texts == {"CLAUDE.md": "Reglas ñ\n", "docs/x.md": "x"}
    assert ProjectHarness().instruction_bytes == 0


def test_the_detail_names_what_runs_with_the_agent_and_what_doctor_cant_see() -> None:
    assert HARNESS_CHECK == "Arnés del agente"
    assert harness_detail(HARNESS) == (
        "el agente corre con tu arnés (skills, subagentes, plugins, MCP y hooks); Lictor excluye "
        "sus skills y registra lo que el arnés declara en la primera llamada; instrucciones del "
        "proyecto en HEAD: CLAUDE.md (10 bytes), docs/x.md (1 bytes); "
        f"{ACCOUNT_UNSEEN}; {USER_SETTINGS_UNSEEN}"
    )
    assert USER_SETTINGS_UNSEEN == (
        "los hooks y las reglas de tus ajustes de usuario (`~/.claude/settings.json`) llegan al "
        "agente y `doctor` no los lee: si un hook reescribe una orden que Lictor concede, el run "
        "se detiene con 40 (`harness_blocked`); haz que no reescriba órdenes cuando "
        "`LICTOR_AGENT_ROLE` está definida"
    )
    assert "; sin instrucciones del proyecto en HEAD; " in harness_detail(ProjectHarness())


def test_doctor_warns_of_bad_json_what_starts_unasked_and_the_allow_rules_a_run_ignores() -> None:
    assert harness_warnings(HARNESS) == (
        "`.mcp.json` no es JSON válido: Claude Code lo ignora en silencio al llamar al agente, y "
        "su configuración no se aplica. Corrígelo.",
        "Los servidores MCP del proyecto (`echo`, `db`) arrancan en cada llamada del agente sin "
        "pedir aprobación; sus herramientas solo corren con una regla `allow` tuya.",
        "Los hooks de los ajustes del proyecto, los confirmados y los locales, corren en cada "
        "llamada del agente sin pedir aprobación: `scripts/hook.sh`, `rtk hook`.",
        f"{ignored_allow_text('.claude/settings.json', 4)}.",
    )
    assert harness_warnings(ProjectHarness()) == ()
    assert ignored_allow_record(HARNESS) == {".claude/settings.json": 4}


def test_the_allow_rules_are_named_with_the_remedy() -> None:
    assert ignored_allow_text(".claude/settings.json", 2) == (
        "`.claude/settings.json` permite 2 reglas que no se aplican en un run: la CLI ignora los "
        "`allow` de un proyecto en una carpeta que no ha aprobado, y el agente trabaja en una "
        "copia nueva cada vez. Las que quieras para el agente, ponlas en tus ajustes de usuario "
        "(`~/.claude/settings.json`)"
    )


def test_the_prompt_measure_adds_the_instructions_and_says_what_it_cant_count() -> None:
    assert with_instructions("100 bytes", 40) == (
        f"100 bytes; con 40 bytes de instrucciones del proyecto; {PROMPT_UNCOUNTED}"
    )
    assert with_instructions("100 bytes", 0) == f"100 bytes; {PROMPT_UNCOUNTED}"
