"""What HEAD holds of the person's harness, in Claude Code's own files (0.37.0)."""

import json
from collections.abc import Callable

import pytest

from lictor.adapters.agents.claude_project import (
    LOCAL_PATTERNS,
    MAX_IMPORT_DEPTH,
    harness_names,
    instructions,
    project_harness,
)
from lictor.domain.harness_paths import HarnessNames, local_unit
from lictor.domain.project_harness import InstructionFile, ProjectHarness


def _reader(files: dict[str, str]) -> Callable[[str], str | None]:
    return files.get


def test_nothing_in_head_is_an_empty_harness() -> None:
    assert project_harness(_reader({})) == ProjectHarness()


def test_the_instructions_follow_their_imports_once_and_never_outside_the_project() -> None:
    files = {
        "CLAUDE.md": (
            "Lee @docs/rules.md y @~/personal.md y @/etc/x y @../fuera.md\n"
            "```\n@docs/en-bloque.md\n```\n"
            "No `@docs/en-codigo.md`. Otra vez @docs/rules.md\n"
        ),
        "docs/rules.md": "Más en @./more.md y @../CLAUDE.md, y @con\\ espacio.md\n",
        "docs/more.md": "fin",
        "docs/con espacio.md": "sí",
        "AGENTS.md": "agentes",
        "docs/en-bloque.md": "no",
        "docs/en-codigo.md": "no",
    }

    found = instructions(_reader(files))

    assert [item.path for item in found] == [
        "CLAUDE.md",
        "AGENTS.md",
        "docs/rules.md",
        "docs/more.md",
        "docs/con espacio.md",
    ]
    assert found[0] == InstructionFile("CLAUDE.md", files["CLAUDE.md"])


def test_the_imports_stop_at_the_clis_depth() -> None:
    files = {"CLAUDE.md": "@n1.md"}
    for level in range(1, MAX_IMPORT_DEPTH + 2):
        files[f"n{level}.md"] = f"@n{level + 1}.md"

    found = [item.path for item in instructions(_reader(files))]

    assert found == ["CLAUDE.md", *(f"n{level}.md" for level in range(1, MAX_IMPORT_DEPTH + 1))]


def test_the_instructions_folder_holds_one_too() -> None:
    found = instructions(_reader({".claude/CLAUDE.md": "@rules.md", ".claude/rules.md": "r"}))

    assert [item.path for item in found] == [".claude/CLAUDE.md", ".claude/rules.md"]


def test_the_settings_name_their_hooks_and_count_their_allow_rules() -> None:
    settings = {
        "permissions": {"allow": ["Bash(make:*)", "Bash(npm:*)"], "deny": ["Bash(rm:*)"]},
        "hooks": {
            "PreToolUse": [
                {"matcher": "Bash", "hooks": [{"type": "command", "command": "rtk hook"}]},
                {"hooks": [{"command": "rtk hook"}, {"command": ""}, "x"]},
                "x",
            ],
            "Stop": [{"hooks": [{"command": "scripts/stop.sh"}]}],
            "Bad": "x",
        },
    }
    mcp = {"mcpServers": {"echo": {"command": "echo"}, "db": {}}}
    files = {".claude/settings.json": json.dumps(settings), ".mcp.json": json.dumps(mcp)}

    found = project_harness(_reader(files))

    assert found == ProjectHarness(
        mcp_servers=("echo", "db"),
        hook_commands=("rtk hook", "scripts/stop.sh"),
        ignored_allow=((".claude/settings.json", 2),),
    )


@pytest.mark.parametrize(
    "settings",
    [
        {"permissions": {"allow": []}},
        {"permissions": {"allow": "Bash(make:*)"}},
        {"permissions": "x"},
        {"hooks": "x"},
        ["no es un objeto"],
    ],
)
def test_settings_without_a_list_of_allow_rules_give_nothing(settings: object) -> None:
    found = project_harness(_reader({".claude/settings.json": json.dumps(settings)}))

    assert found == ProjectHarness()


def test_a_file_that_isnt_json_is_named_and_gives_nothing_else() -> None:
    files = {".claude/settings.json": "{permissions", ".mcp.json": "{"}

    assert project_harness(_reader(files)) == ProjectHarness(
        invalid_json=(".claude/settings.json", ".mcp.json")
    )
    assert project_harness(_reader({".mcp.json": '{"mcpServers": []}'})) == ProjectHarness()


def test_the_local_settings_and_instructions_count_as_the_projects() -> None:
    """D6: the local `allow` rules don't apply in the copy either; P3: they reach it."""
    local = {
        "permissions": {"allow": ["Bash(make:*)"]},
        "hooks": {"Stop": [{"hooks": [{"command": "scripts/mio.sh"}]}]},
    }
    files = {
        ".claude/settings.local.json": json.dumps(local),
        "CLAUDE.local.md": "local",
    }

    found = project_harness(_reader(files))

    assert found == ProjectHarness(
        instructions=(InstructionFile("CLAUDE.local.md", "local"),),
        hook_commands=("scripts/mio.sh",),
        ignored_allow=((".claude/settings.local.json", 1),),
    )
    broken = project_harness(_reader({".claude/settings.local.json": "{"}))
    assert broken.invalid_json == (".claude/settings.local.json",)


def _names(files: dict[str, str], *also: str) -> HarnessNames:
    return harness_names({*files, *also}, _reader(files))


def test_the_imports_count_whether_they_exist_or_not() -> None:
    files = {
        "CLAUDE.md": (
            "Lee @docs/reglas.md y @docs/nueva.md y no @~/x.md ni @../fuera.md\n"
            "```\n@docs/bloque.md\n```\nNi `@docs/codigo.md`.\n"
        ),
        "docs/reglas.md": "Y @mas.md",
        "src/CLAUDE.md": "@../docs/sub.md",
        ".claude/agents/revisor.md": "@guia.md",
        "notes.md": "@docs/no-es-instruccion.md",
    }

    found = _names(files)

    assert found.imports == (
        ".claude/agents/guia.md",
        "docs/reglas.md",
        "docs/nueva.md",
        "docs/sub.md",
        "docs/mas.md",
    )
    assert found.commands == found.plugins == ()


def test_the_imports_follow_the_clis_depth() -> None:
    files = {"CLAUDE.md": "@n1.md"}
    for level in range(1, MAX_IMPORT_DEPTH + 2):
        files[f"n{level}.md"] = f"@n{level + 1}.md"

    found = _names(files).imports

    assert found == tuple(f"n{level}.md" for level in range(1, MAX_IMPORT_DEPTH + 1))


def test_hooks_status_line_and_key_helper_name_the_files_they_run() -> None:
    settings = {
        "hooks": {
            "PreToolUse": [{"hooks": [{"command": "$CLAUDE_PROJECT_DIR/scripts/x.sh --json"}]}],
            "Stop": [{"hooks": [{"command": "bash -c './scripts/y.sh --flag'"}]}],
            "Post": [{"hooks": [{"command": '"${CLAUDE_PROJECT_DIR}"/scripts/z.sh;echo'}]}],
        },
        "statusLine": {"type": "command", "command": "tools/status.py"},
        "apiKeyHelper": "./tools/key.sh",
    }
    files = {".claude/settings.json": json.dumps(settings)}
    present = ("scripts/x.sh", "scripts/y.sh", "scripts/z.sh", "tools/status.py", "tools/key.sh")

    found = _names(files, *present, "scripts")

    assert sorted(found.commands) == sorted(present)


def test_a_path_a_hook_names_is_named_whether_head_holds_it_or_not() -> None:
    """E2: a script the attempt wrote at a path a hook names would run with the harness."""
    command = (
        "$CLAUDE_PROJECT_DIR/scripts/nuevo.sh; ./tools/k.sh; bash hooks/a.py; ./suelto.sh; "
        "revisa.sh; /usr/bin/env x; ~/x.sh; ../vecino.sh; $HOME/y.sh; https://e.com/a/b; "
        "--config=a/b; ./scripts; ./src"
    )
    settings = {"hooks": {"Stop": [{"hooks": [{"command": command}]}]}}

    found = _names({".claude/settings.json": json.dumps(settings)}, "src/a.py")

    assert found.commands == (
        "scripts/nuevo.sh",
        "tools/k.sh",
        "hooks/a.py",
        "suelto.sh",
        "scripts",
    )


def test_a_folder_a_hook_names_is_never_named_even_on_a_fresh_project() -> None:
    """A trailing `/` names a folder: closing it would close what the agent must create."""
    command = "pytest $CLAUDE_PROJECT_DIR/tests/acceptance/ ./docs/ tools/x/ && ./tools/x"
    settings = {"hooks": {"Stop": [{"hooks": [{"command": command}]}]}}

    found = _names({".claude/settings.json": json.dumps(settings)})

    assert found.commands == ("tools/x",)


def test_a_scoped_package_a_server_runs_is_no_path() -> None:
    mcp = {
        "mcpServers": {
            "web": {"command": "npx", "args": ["@playwright/mcp@latest"]},
            "fs": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem"]},
            "mio": {"command": "node", "args": ["servers/fs.js"]},
        }
    }

    found = _names({".mcp.json": json.dumps(mcp)})

    assert found.commands == ("servers/fs.js",)


def test_a_bare_word_names_a_file_only_if_head_holds_it() -> None:
    settings = {"hooks": {"Stop": [{"hooks": [{"command": "revisa.sh && uv run x"}]}]}}
    files = {".claude/settings.json": json.dumps(settings)}

    assert _names(files).commands == ()
    assert _names(files, "revisa.sh").commands == ("revisa.sh",)


def test_a_server_names_its_files_but_never_a_folder() -> None:
    mcp = {
        "mcpServers": {
            "mio": {"command": "uv", "args": ["run", "--directory", "src", "tools/mcp.py"]},
            "otro": {"command": "./bin/server", "args": "x"},
            "roto": "x",
        }
    }
    files = {".mcp.json": json.dumps(mcp)}

    found = _names(files, "tools/mcp.py", "bin/server", "src/a.py")

    assert found.commands == ("tools/mcp.py", "bin/server")


def test_a_directory_marketplace_names_its_folder_whole() -> None:
    settings = {
        "extraKnownMarketplaces": {
            "propio": {"source": {"source": "directory", "path": "./plugins/propio"}},
            "otro": {"source": {"source": "path", "path": "herramientas"}},
            "remoto": {"source": {"source": "github", "repo": "a/b"}},
            "fuera": {"source": {"source": "directory", "path": "/opt/plugins"}},
            "arriba": {"source": {"source": "directory", "path": "../vecino"}},
            "roto": {"source": "x"},
        }
    }

    found = _names({".claude/settings.json": json.dumps(settings)})

    assert found.plugins == ("plugins/propio", "herramientas")


def test_what_the_local_settings_name_enters_the_closure() -> None:
    """C6: a hook of `settings.local.json` makes its script the harness's."""
    local = {"hooks": {"Stop": [{"hooks": [{"command": "scripts/revisa.sh"}]}]}}

    found = _names({".claude/settings.local.json": json.dumps(local)}, "scripts/revisa.sh")

    assert found.commands == ("scripts/revisa.sh",)


@pytest.mark.parametrize(
    ("path", "local"),
    [
        (".claude/settings.local.json", True),
        ("CLAUDE.local.md", True),
        (".claude/agents/a.md", True),
        (".claude/skills/s/SKILL.md", True),
        (".claude/commands/c.md", True),
        (".claude/rules/r.md", True),
        (".claude/output-styles/o.md", True),
        (".claude/hooks/h.sh", True),
        (".claude/agent-memory-local/a/m.md", True),
        (".claude/agent-memory/a/m.md", False),
        (".claude/worktrees/w/CLAUDE.local.md", False),
        (".claude/scheduled_tasks.lock", False),
    ],
)
def test_the_local_harness_is_a_closed_list(path: str, local: bool) -> None:
    roots = (".claude", "CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", ".mcp.json")

    assert (local_unit(path, LOCAL_PATTERNS, roots) is not None) is local
