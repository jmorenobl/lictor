"""What HEAD holds of the person's harness, in Claude Code's own files (0.37.0)."""

import json
from collections.abc import Callable

import pytest

from lictor.adapters.agents.claude_project import (
    MAX_IMPORT_DEPTH,
    instructions,
    project_harness,
)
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
