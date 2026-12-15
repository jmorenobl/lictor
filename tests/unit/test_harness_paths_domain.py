"""What of the agent's harness only a person changes beyond its roots, and what of the person's
local harness reaches the copy (0.37.0, P3)."""

import pytest

from lictor.domain.harness_paths import (
    IN_HEAD,
    LINK,
    LOCAL_FILE_BYTES,
    LOCAL_TOTAL_BYTES,
    LOCAL_TOTAL_FILES,
    ON_ITS_WAY,
    OVER_CAP,
    TOO_BIG,
    HarnessNames,
    HarnessPaths,
    LocalCandidate,
    choose_local,
    exempt_named_message,
    harness_paths_detail,
    harness_paths_from_record,
    harness_paths_lines,
    in_reach_warning,
    local_unit,
    named_in_reach,
    uncommitted_warning,
)

ROOTS = (".claude", "CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", ".mcp.json")
PATTERNS = (
    ".claude/settings.local.json",
    "CLAUDE.local.md",
    ".claude/agents/",
    ".claude/skills/",
    ".claude/agent-memory-local/",
)


def test_the_named_paths_are_sorted_once_each_without_those_under_a_root() -> None:
    names = HarnessNames(
        imports=("docs/reglas.md", ".claude/rules/a.md", "docs/reglas.md"),
        commands=("scripts/revisa.sh",),
        plugins=("plugins/mio",),
    )

    assert names.named(ROOTS) == ("docs/reglas.md", "plugins/mio", "scripts/revisa.sh")
    assert names.named(()) == (
        ".claude/rules/a.md",
        "docs/reglas.md",
        "plugins/mio",
        "scripts/revisa.sh",
    )


@pytest.mark.parametrize(
    ("path", "unit"),
    [
        (".claude/settings.local.json", ".claude/settings.local.json"),
        ("CLAUDE.local.md", "CLAUDE.local.md"),
        ("docs/CLAUDE.local.md", "docs/CLAUDE.local.md"),  # in any folder
        ("sub/.claude/settings.local.json", "sub/.claude/settings.local.json"),
        (".claude/agents/revisor.md", ".claude/agents/revisor.md"),
        (".claude/skills/mia/SKILL.md", ".claude/skills/mia"),  # the skill comes whole
        (".claude/skills/mia/ref/x.md", ".claude/skills/mia"),
        ("sub/.claude/skills/mia/SKILL.md", "sub/.claude/skills/mia"),
        (".claude/agent-memory-local/a/m.md", ".claude/agent-memory-local/a"),
    ],
)
def test_a_local_file_belongs_to_its_unit(path: str, unit: str) -> None:
    assert local_unit(path, PATTERNS, ROOTS) == unit


@pytest.mark.parametrize(
    "path",
    [
        ".claude/worktrees/agent-1/.claude/settings.local.json",  # a copy of the project
        ".claude/worktrees/agent-1/CLAUDE.local.md",
        ".claude/worktrees/agent-1/.claude/skills/x/SKILL.md",
        ".claude/scheduled_tasks.lock",
        ".claude/settings.json",
        ".claude/agents",  # the folder itself is no file under it
        ".claude/skills",
        "src/claude.local.md",  # case counts: git lists what is there
        "CLAUDE.local.md.bak",
        "x/settings.local.json",
        ".claude/commands/x.md",  # not among these patterns
    ],
)
def test_what_is_not_the_local_harness_has_no_unit(path: str) -> None:
    assert local_unit(path, PATTERNS, ROOTS) is None


def test_a_pattern_is_matched_as_written() -> None:
    assert local_unit("notas.XX", ["notas.XX"], ROOTS) == "notas.XX"
    assert local_unit("notas/XX/a.md", ["notas/XX/"], ROOTS) == "notas/XX/a.md"


def test_the_local_files_reach_the_copy_but_links_big_ones_and_heads() -> None:
    choice = choose_local(
        [
            LocalCandidate("CLAUDE.local.md", 10),
            LocalCandidate(".claude/settings.local.json", 20),
            LocalCandidate(".claude/agents/link.md", 5, link=True),
            LocalCandidate(".claude/agents/big.md", LOCAL_FILE_BYTES + 1),
            LocalCandidate(".claude/agents/edge.md", LOCAL_FILE_BYTES),
            LocalCandidate(".claude/agents/held.md", 5),
            LocalCandidate(".claude/worktrees/w/CLAUDE.local.md", 5),
            LocalCandidate("notes.txt", 5),
        ],
        PATTERNS,
        ROOTS,
        head={".claude/agents/held.md"},
    )

    assert choice.brought == (
        ".claude/agents/edge.md",
        ".claude/settings.local.json",
        "CLAUDE.local.md",
    )
    assert choice.omitted == (
        (".claude/agents/big.md", TOO_BIG),
        (".claude/agents/held.md", IN_HEAD),
        (".claude/agents/link.md", LINK),
    )


@pytest.mark.parametrize("held", [".claude", ".claude/skills", ".claude/skills/zeta"])
def test_a_local_file_whose_folder_head_holds_as_a_file_stays_out(held: str) -> None:
    """A file or a link of HEAD where its folder goes: the copy can't hold both."""
    choice = choose_local(
        [LocalCandidate(".claude/skills/zeta/SKILL.md", 1), LocalCandidate("CLAUDE.local.md", 1)],
        PATTERNS,
        ROOTS,
        head={held, "CLAUDE"},
    )

    assert choice.brought == ("CLAUDE.local.md",)
    assert choice.omitted == ((".claude/skills/zeta/SKILL.md", ON_ITS_WAY),)


def test_past_the_number_of_files_a_whole_skill_stays_out() -> None:
    others = [LocalCandidate(f".claude/agents/a{n:03}.md", 1) for n in range(LOCAL_TOTAL_FILES - 1)]
    skill = [
        LocalCandidate(".claude/skills/zeta/SKILL.md", 1),
        LocalCandidate(".claude/skills/zeta/ref.md", 1),
    ]
    last = LocalCandidate("CLAUDE.local.md", 1)

    choice = choose_local([*others, *skill, last], PATTERNS, ROOTS, head=())

    assert len(choice.brought) == LOCAL_TOTAL_FILES
    assert "CLAUDE.local.md" in choice.brought
    assert choice.omitted == tuple((member.path, OVER_CAP) for member in skill)


def test_the_cap_holds_its_exact_number_of_files() -> None:
    skill = [LocalCandidate(f".claude/skills/s/{n:03}.md", 1) for n in range(LOCAL_TOTAL_FILES)]

    assert len(choose_local(skill, PATTERNS, ROOTS, head=()).brought) == LOCAL_TOTAL_FILES
    one_more = [*skill, LocalCandidate(".claude/skills/s/zzz.md", 1)]
    assert choose_local(one_more, PATTERNS, ROOTS, head=()).brought == ()


def test_past_the_bytes_a_unit_stays_out_and_the_next_that_fits_comes() -> None:
    half = LOCAL_TOTAL_BYTES // 2
    files = [
        LocalCandidate(".claude/skills/a/x.md", LOCAL_FILE_BYTES),
        *(LocalCandidate(f".claude/skills/b/{n}.md", LOCAL_FILE_BYTES) for n in range(16)),
        LocalCandidate("CLAUDE.local.md", 1),
    ]
    assert LOCAL_FILE_BYTES * 17 > LOCAL_TOTAL_BYTES >= half

    choice = choose_local(files, PATTERNS, ROOTS, head=())

    assert choice.brought == (".claude/skills/a/x.md", "CLAUDE.local.md")
    assert {reason for _, reason in choice.omitted} == {OVER_CAP}
    exact = [LocalCandidate(f".claude/skills/b/{n}.md", LOCAL_FILE_BYTES) for n in range(16)]
    assert len(choose_local(exact, PATTERNS, ROOTS, head=()).brought) == 16


def test_a_named_path_in_what_the_agent_writes_or_in_the_oracle_is_in_reach() -> None:
    named = ("src/README.md", "features/x.md", "tests/acceptance/c.py", "docs/r.md")

    assert named_in_reach(named, ["src", "tests"], ["tests/acceptance"]) == (
        "src/README.md",
        "features/x.md",
        "tests/acceptance/c.py",
    )
    assert in_reach_warning("src/README.md") == (
        "El arnés del agente ejecuta o importa `src/README.md`, que está en lo que escribe el "
        "agente: Lictor no le deja cambiarlo. Si es código del proyecto, quita la referencia de "
        "las instrucciones o los ajustes del agente."
    )


def test_the_drivers_exemption_cant_reach_a_named_path() -> None:
    assert exempt_named_message(["conftest.py"], ["docs/r.md"]) is None
    message = exempt_named_message(["conftest.py"], ["tests/conftest.py", "docs/r.md"])

    assert message is not None
    assert message.startswith("El arnés del agente nombra tests/conftest.py, que")
    assert exempt_named_message(["conftest.py"], ["a/conftest.py", "b/conftest.py"]) == (
        "El arnés del agente nombra a/conftest.py, b/conftest.py, que `driver_exempt_paths` deja "
        "escribir al driver: las instrucciones y la configuración del agente las cambia solo una "
        "persona, también en los tests del driver. Quita esa referencia de las instrucciones o "
        "los ajustes del agente, y confírmalo."
    )


def test_an_uncommitted_harness_file_stays_out_of_the_run() -> None:
    assert uncommitted_warning([".claude/agents/nuevo.md"]) == (
        ".claude/agents/nuevo.md configura al agente, y no está confirmado ni ignorado: se queda "
        "fuera del run. Confírmalo o ignóralo."
    )
    assert uncommitted_warning(["a.md", "b.md"]).startswith("a.md, b.md configura al agente")


PATHS = HarnessPaths(
    roots=ROOTS,
    named=("docs/reglas.md",),
    files=(("CLAUDE.md", "a" * 64),),
    local=((".claude/settings.local.json", "b" * 64),),
    omitted=((".claude/agents/big.md", TOO_BIG),),
)


def test_the_roots_held_are_those_some_file_of_head_lies_under() -> None:
    held = HarnessPaths(roots=ROOTS, files=(("sub/.Claude/agents/a.md", "x"), ("AGENTS.md", "y")))

    assert held.roots_held == (".claude", "AGENTS.md")
    assert HarnessPaths(roots=ROOTS, files=(("docs/r.md", "x"),)).roots_held == ()


def test_the_harness_paths_go_to_run_started_and_back() -> None:
    assert PATHS.record() == {
        "roots": list(ROOTS),
        "named": ["docs/reglas.md"],
        "files": {"CLAUDE.md": "a" * 64},
    }
    assert PATHS.local_record() == {
        "files": {".claude/settings.local.json": "b" * 64},
        "omitted": {".claude/agents/big.md": TOO_BIG},
    }
    assert harness_paths_from_record(PATHS.record(), PATHS.local_record()) == PATHS
    assert harness_paths_from_record(None, None) is None
    assert harness_paths_from_record({"named": "x"}, None) == HarnessPaths()
    assert harness_paths_from_record(None, {"files": ["x"]}) == HarnessPaths()


MANY = HarnessPaths(
    roots=ROOTS,
    named=("a.md", "b.md"),
    files=(("AGENTS.md", "c" * 64), ("CLAUDE.md", "d" * 64)),
    local=(("CLAUDE.local.md", "e" * 64), (".claude/settings.local.json", "f" * 64)),
    omitted=((".claude/agents/l.md", LINK), (".claude/agents/z.md", TOO_BIG)),
)


def test_doctor_and_the_report_list_several_of_each() -> None:
    assert harness_paths_detail(MANY) == (
        "solo una persona las cambia: raíces CLAUDE.md, AGENTS.md; 2 rutas que nombran; ficheros "
        "locales que llegan a la copia: CLAUDE.local.md, .claude/settings.local.json; omitido "
        f".claude/agents/l.md: {LINK}; omitido .claude/agents/z.md: {TOO_BIG}"
    )
    assert harness_paths_lines(MANY)[:2] == [
        "- Rutas del arnés (solo una persona las cambia): en HEAD `AGENTS.md`, `CLAUDE.md`; "
        "nombradas `a.md`, `b.md`",
        "- Ficheros locales traídos a cada copia: `CLAUDE.local.md` (eeeeeeeeeeee), "
        "`.claude/settings.local.json` (ffffffffffff)",
    ]


def test_doctor_tells_the_roots_the_named_and_the_local_files() -> None:
    assert harness_paths_detail(PATHS) == (
        "solo una persona las cambia: raíces CLAUDE.md; 1 ruta que nombran; ficheros locales que "
        "llegan a la copia: .claude/settings.local.json; omitido .claude/agents/big.md: "
        f"{TOO_BIG}"
    )
    assert harness_paths_detail(HarnessPaths(roots=ROOTS, named=("a", "b"))) == (
        "solo una persona las cambia: raíces ninguna en HEAD; 2 rutas que nombran; ficheros "
        "locales que llegan a la copia: ninguno"
    )


def test_the_report_lists_the_harness_paths_and_the_local_files() -> None:
    assert harness_paths_lines(PATHS) == [
        "- Rutas del arnés (solo una persona las cambia): en HEAD `CLAUDE.md`; nombradas "
        "`docs/reglas.md`",
        "- Ficheros locales traídos a cada copia: `.claude/settings.local.json` (bbbbbbbbbbbb)",
        f"- Fichero local omitido `.claude/agents/big.md`: {TOO_BIG}",
    ]
    assert harness_paths_lines(HarnessPaths()) == [
        "- Rutas del arnés (solo una persona las cambia): en HEAD ninguna; nombradas ninguna",
        "- Ficheros locales traídos a cada copia: ninguno",
    ]
