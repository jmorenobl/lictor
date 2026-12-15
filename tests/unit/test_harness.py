"""What the person's harness declared to the agent's call, and what it refused (0.37.0)."""

import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest

from lictor.domain.consolidation import CONSOLIDATION
from lictor.domain.harness import (
    AGENT_ROLE_VARIABLE,
    COMPOUND_MARKERS,
    HARNESS_CAUSES,
    HarnessChange,
    HarnessRefusal,
    agent_role_value,
    blocking_refusal,
    commands_to_warn,
    excluded_loaded,
    harness_blocks,
    harness_changed,
    harness_diff,
    harness_digest,
    harness_refusals,
    is_simple_command,
    records_declaration,
)
from lictor.domain.model import (
    DENIAL_CAUSES,
    AgentRole,
    AgentTask,
    DenialCause,
    HarnessDeclaration,
    HarnessPlugin,
    McpServer,
    PermissionDenial,
)

RULES = ("Read", "Edit", "Bash(ls:*)", "Bash(uv run pytest:*)", "Bash(make check)")

DECLARATION = HarnessDeclaration(
    cli_version="2.1.346",
    model="claude-sonnet-5-5",
    permission_mode="dontAsk",
    skills=("review", "deploy"),
    agents=("tester", "Explore"),
    plugins=(
        HarnessPlugin("agents-md", "builtin", "1.0.0"),
        HarnessPlugin("tools", "market", "2.3"),
    ),
    mcp_servers=(McpServer("drive", "user", "pending"), McpServer("db", "project", "connected")),
    memory=False,
    api_key_source="none",
    additional_directories=("/srv/shared",),
    sandbox="off",
    output_style="default",
    local_files=((".claude/settings.local.json", "a" * 64), ("CLAUDE.local.md", "b" * 64)),
)


def test_the_digest_is_the_sha256_of_each_field_s_sorted_items() -> None:
    items = {
        "cli_version": ["2.1.346"],
        "permission_mode": ["dontAsk"],
        "memory": ["false"],
        "api_key_source": ["none"],
        "sandbox": ["off"],
        "output_style": ["default"],
        "skills": ["deploy", "review"],
        "agents": ["Explore", "tester"],
        "plugins": ["agents-md (builtin, 1.0.0)", "tools (market, 2.3)"],
        "mcp_servers": ["db (project)", "drive (user)"],
        "additional_directories": ["/srv/shared"],
        "local_files": [f".claude/settings.local.json {'a' * 64}", f"CLAUDE.local.md {'b' * 64}"],
    }
    canonical = json.dumps(items, sort_keys=True).encode()

    assert harness_digest(DECLARATION) == hashlib.sha256(canonical).hexdigest()


def test_an_empty_declaration_has_no_items() -> None:
    canonical = json.dumps(_empty_items(), sort_keys=True).encode()

    assert harness_digest(HarnessDeclaration()) == hashlib.sha256(canonical).hexdigest()


def test_the_digest_tells_non_ascii_names_apart() -> None:
    canonical = json.dumps({**_empty_items(), "skills": ["revisión"]}, sort_keys=True)

    assert harness_digest(HarnessDeclaration(skills=("revisión",))) == (
        hashlib.sha256(canonical.encode()).hexdigest()
    )
    assert harness_digest(HarnessDeclaration(skills=("revision",))) != harness_digest(
        HarnessDeclaration(skills=("revisión",))
    )


def _empty_items() -> dict[str, list[str]]:
    names = [
        "cli_version",
        "permission_mode",
        "api_key_source",
        "sandbox",
        "output_style",
        "skills",
        "agents",
        "plugins",
        "mcp_servers",
        "additional_directories",
        "local_files",
    ]
    return {**{name: [] for name in names}, "memory": ["false"]}


def test_the_digest_doesn_t_depend_on_the_order_of_any_list() -> None:
    reordered = replace(
        DECLARATION,
        skills=("deploy", "review", "deploy"),
        agents=("tester", "Explore"),
        plugins=tuple(reversed(DECLARATION.plugins)),
        mcp_servers=tuple(reversed(DECLARATION.mcp_servers)),
        local_files=tuple(reversed(DECLARATION.local_files)),
    )

    assert harness_digest(reordered) == harness_digest(DECLARATION)


@pytest.mark.parametrize(
    "changed",
    [
        replace(DECLARATION, model="claude-haiku-5-5"),
        replace(
            DECLARATION,
            mcp_servers=(McpServer("drive", "user", "connected"), McpServer("db", "project")),
        ),
    ],
    ids=["model (C2)", "MCP status at start"],
)
def test_the_digest_leaves_out_the_role_s_model_and_the_mcp_status(
    changed: HarnessDeclaration,
) -> None:
    assert harness_digest(changed) == harness_digest(DECLARATION)
    assert harness_diff(DECLARATION, changed) == ()


ACCOUNT = replace(
    DECLARATION,
    account_plugins=(HarnessPlugin("design", "design@synced", "0.4"),),
    account_mcp_servers=(McpServer("claude.ai Gmail", "claudeai", "pending"),),
    account_skills=("design:sync", "anthropic-skills:pdf"),
)


def test_the_account_s_part_is_recorded_and_never_hashed() -> None:
    """D2: what comes with the account's session flaps between calls."""
    assert ACCOUNT.account_skills == ("design:sync", "anthropic-skills:pdf")
    assert harness_digest(ACCOUNT) == harness_digest(DECLARATION)
    assert harness_diff(DECLARATION, ACCOUNT) == ()
    assert harness_diff(ACCOUNT, replace(ACCOUNT, account_skills=())) == ()
    assert not harness_changed(harness_digest(DECLARATION), harness_digest(ACCOUNT))


def test_an_empty_declaration_has_no_account_part() -> None:
    empty = HarnessDeclaration()

    assert (empty.account_plugins, empty.account_mcp_servers, empty.account_skills) == ((), (), ())


def test_a_rewritten_command_pauses_even_when_the_backend_says_mode() -> None:
    """D1: the rewrite never depends on the cause; in the capture it is `mode`."""
    refusals = harness_refusals([_bash("ls", "rtk ls", cause="mode")], RULES)

    assert refusals == (HarnessRefusal("rewritten", "ls", "rtk ls"),)
    assert harness_blocks(refusals)


@pytest.mark.parametrize(
    ("changed", "expected"),
    [
        (
            replace(DECLARATION, cli_version="2.1.400"),
            HarnessChange("cli_version", ("2.1.400",), ("2.1.346",)),
        ),
        (
            replace(DECLARATION, permission_mode="default"),
            HarnessChange("permission_mode", ("default",), ("dontAsk",)),
        ),
        (replace(DECLARATION, memory=True), HarnessChange("memory", ("true",), ("false",))),
        (
            replace(DECLARATION, api_key_source="ANTHROPIC_API_KEY"),
            HarnessChange("api_key_source", ("ANTHROPIC_API_KEY",), ("none",)),
        ),
        (replace(DECLARATION, sandbox=""), HarnessChange("sandbox", (), ("off",))),
        (
            replace(DECLARATION, output_style="explanatory"),
            HarnessChange("output_style", ("explanatory",), ("default",)),
        ),
        (
            replace(DECLARATION, skills=("review", "lint")),
            HarnessChange("skills", ("lint",), ("deploy",)),
        ),
        (
            replace(DECLARATION, agents=("tester", "Explore", "planner")),
            HarnessChange("agents", ("planner",), ()),
        ),
        (
            replace(
                DECLARATION,
                plugins=(DECLARATION.plugins[0], HarnessPlugin("tools", "market", "2.4")),
            ),
            HarnessChange("plugins", ("tools (market, 2.4)",), ("tools (market, 2.3)",)),
        ),
        (
            replace(DECLARATION, mcp_servers=(McpServer("db", "user"),)),
            HarnessChange("mcp_servers", ("db (user)",), ("db (project)", "drive (user)")),
        ),
        (
            replace(DECLARATION, additional_directories=()),
            HarnessChange("additional_directories", (), ("/srv/shared",)),
        ),
        (
            replace(DECLARATION, local_files=(("CLAUDE.local.md", "c" * 64),)),
            HarnessChange(
                "local_files",
                (f"CLAUDE.local.md {'c' * 64}",),
                (f".claude/settings.local.json {'a' * 64}", f"CLAUDE.local.md {'b' * 64}"),
            ),
        ),
    ],
)
def test_a_change_in_any_other_field_changes_the_digest_and_is_told(
    changed: HarnessDeclaration, expected: HarnessChange
) -> None:
    assert harness_digest(changed) != harness_digest(DECLARATION)
    assert harness_diff(DECLARATION, changed) == (expected,)


def test_the_diff_lists_its_fields_by_name() -> None:
    changed = replace(DECLARATION, skills=(), agents=(), cli_version="3")

    assert [change.field for change in harness_diff(DECLARATION, changed)] == [
        "agents",
        "cli_version",
        "skills",
    ]
    assert harness_diff(DECLARATION, DECLARATION) == ()


def test_the_harness_changes_only_after_a_first_call() -> None:
    assert not harness_changed(None, "abc")
    assert not harness_changed("abc", "abc")
    assert harness_changed("abc", "def")


def test_the_declaration_is_recorded_at_the_first_call_and_at_each_change() -> None:
    assert records_declaration(None, "abc")
    assert not records_declaration("abc", "abc")
    assert records_declaration("abc", "def")


def test_an_excluded_skill_the_harness_declared_is_told_in_its_order() -> None:
    decl = HarnessDeclaration(skills=("review", "lictor", "deploy", "lictor-bootstrap"))

    assert excluded_loaded(decl, ("lictor-bootstrap", "lictor")) == ("lictor", "lictor-bootstrap")
    assert excluded_loaded(decl, ()) == ()
    assert excluded_loaded(HarnessDeclaration(), ("lictor",)) == ()


@pytest.mark.parametrize(
    ("command", "simple"),
    [
        ("ls -la .", True),
        ("uv run pytest tests/x.py -q", True),
        *[(f"ls{marker}x", False) for marker in COMPOUND_MARKERS],
    ],
)
def test_a_simple_command_has_no_pipe_list_redirection_or_substitution(
    command: str, simple: bool
) -> None:
    assert is_simple_command(command) is simple


def test_the_compound_markers_are_those_the_backend_won_t_grant_by_prefix() -> None:
    assert COMPOUND_MARKERS == ("|", ";", "&", ">", "<", "`", "$(", "\n")


def test_only_a_person_s_rule_or_hook_is_the_harness_s_cause() -> None:
    assert {"person_rule", "hook"} == HARNESS_CAUSES
    assert DENIAL_CAUSES == ("lictor", "mode", "person_rule", "hook", "unknown")


def _bash(
    asked: str,
    denied: str,
    *,
    cause: DenialCause = "unknown",
    by_subagent: bool = False,
) -> PermissionDenial:
    return PermissionDenial(
        tool="Bash",
        target=denied,
        tool_use_id="toolu_1",
        asked=asked,
        by_subagent=by_subagent,
        cause=cause,
    )


def test_a_denial_doesn_t_change_its_defaults() -> None:
    denial = PermissionDenial(tool="Bash")

    assert (denial.target, denial.tool_use_id, denial.asked) == ("", "", "")
    assert denial.by_subagent is False
    assert denial.cause == "unknown"


@pytest.mark.parametrize("cause", DENIAL_CAUSES)
def test_a_granted_command_a_hook_rewrote_is_refused_whatever_the_reason(
    cause: DenialCause,
) -> None:
    refusals = harness_refusals([_bash("ls -la .", "rtk ls -la .", cause=cause)], RULES)

    assert refusals == (HarnessRefusal("rewritten", "ls -la .", "rtk ls -la .", False),)
    assert harness_blocks(refusals)


def test_a_subagent_s_rewritten_command_counts_as_the_main_loop_s() -> None:
    """C14."""
    refusals = harness_refusals([_bash("ls", "rtk ls", by_subagent=True)], RULES)

    assert refusals == (HarnessRefusal("rewritten", "ls", "rtk ls", True),)
    assert harness_blocks(refusals)


@pytest.mark.parametrize(
    "denial",
    [
        _bash("cat x", "rtk cat x"),
        _bash("ls | head", "rtk ls | head"),
        _bash("ls; rm x", "rtk ls; rm x"),
        _bash("", "rtk ls"),
        _bash("make check -k", "rtk make check -k"),
        PermissionDenial(tool="Read", target="/etc/x", asked="/etc/hostname"),
        PermissionDenial(tool="Bash", target="rtk ls"),
    ],
    ids=["not granted", "pipe", "list", "nothing asked", "exact rule", "not Bash", "not joined"],
)
def test_a_rewrite_counts_only_for_a_simple_granted_bash_command(
    denial: PermissionDenial,
) -> None:
    assert harness_refusals([denial], RULES) == ()


def test_an_exact_rule_grants_its_command_only() -> None:
    refusals = harness_refusals([_bash("make check", "rtk make check")], RULES)

    assert refusals == (HarnessRefusal("rewritten", "make check", "rtk make check"),)


@pytest.mark.parametrize("cause", sorted(HARNESS_CAUSES))
def test_a_granted_command_the_person_s_harness_denied_as_asked_is_warned(
    cause: DenialCause,
) -> None:
    refusals = harness_refusals([_bash("ls", "ls", cause=cause, by_subagent=True)], RULES)

    assert refusals == (HarnessRefusal("denied", "ls", "ls", True),)
    assert not harness_blocks(refusals)
    assert blocking_refusal(refusals) is None


@pytest.mark.parametrize("cause", ["lictor", "mode", "unknown"])
def test_a_command_denied_as_asked_by_another_cause_isn_t_the_harness_s(
    cause: DenialCause,
) -> None:
    """C3: Lictor's own `Read(.lictor/**)` reaching `cat`, or a command reading outside the copy."""
    assert harness_refusals([_bash("ls .lictor/x", "ls .lictor/x", cause=cause)], RULES) == ()


@pytest.mark.parametrize(
    "denial",
    [_bash("cat x", "cat x", cause="hook"), _bash("ls && rm x", "ls && rm x", cause="hook")],
    ids=["not granted", "compound"],
)
def test_a_denial_as_asked_counts_only_for_a_simple_granted_command(
    denial: PermissionDenial,
) -> None:
    assert harness_refusals([denial], RULES) == ()


def test_the_refusals_keep_the_order_of_the_denials() -> None:
    denials = [
        _bash("ls a", "ls a", cause="person_rule"),
        PermissionDenial(tool="Write", target="x"),
        _bash("ls b", "rtk ls b"),
        _bash("ls c", "rtk ls c"),
    ]

    refusals = harness_refusals(denials, RULES)

    assert refusals == (
        HarnessRefusal("denied", "ls a", "ls a"),
        HarnessRefusal("rewritten", "ls b", "rtk ls b"),
        HarnessRefusal("rewritten", "ls c", "rtk ls c"),
    )
    assert harness_blocks(refusals)
    assert blocking_refusal(refusals) == HarnessRefusal("rewritten", "ls b", "rtk ls b")
    assert not harness_blocks(())
    assert blocking_refusal(()) is None


def test_each_denied_command_is_warned_once_per_run() -> None:
    refusals = (
        HarnessRefusal("denied", "ls b", "ls b"),
        HarnessRefusal("rewritten", "ls c", "rtk ls c"),
        HarnessRefusal("denied", "ls a", "ls a"),
        HarnessRefusal("denied", "ls b", "ls b", by_subagent=True),
        HarnessRefusal("denied", "ls d", "ls d"),
    )

    assert commands_to_warn(refusals, ()) == ("ls b", "ls a", "ls d")
    assert commands_to_warn(refusals, {"ls a", "ls c"}) == ("ls b", "ls d")
    assert commands_to_warn(refusals, {"ls a", "ls b", "ls d"}) == ()


def _task(role: AgentRole, phase: str | None = None) -> AgentTask:
    return AgentTask(
        role=role,
        prompt="x",
        prompt_sha="sha256:x",
        cwd=Path("/copia"),
        model="haiku",
        allowed_tools=(),
        max_turns=1,
        timeout_s=1,
        raw_path=Path("/r.json"),
        phase=phase,
    )


@pytest.mark.parametrize(
    ("role", "phase", "value"),
    [
        ("driver", None, "driver"),
        ("implement", None, "implement"),
        ("refactor", None, "refactor"),
        ("refactor", CONSOLIDATION, "consolidate"),
        ("implement", "otra", "implement"),
    ],
)
def test_the_role_a_call_tells_the_harness(role: AgentRole, phase: str | None, value: str) -> None:
    assert agent_role_value(_task(role, phase)) == value
    assert AGENT_ROLE_VARIABLE == "LICTOR_AGENT_ROLE"
