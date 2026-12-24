"""What a Claude Code configuration can leave out, by what a call declared (0.39.0, D2)."""

import pytest

from lictor.adapters.agents.claude_remedies import (
    ACCOUNT_PLUGINS,
    CONNECTORS,
    DOCUMENTED,
    OWN_SERVERS,
    PLUGINS,
    PROJECT_SERVERS,
    SKILLS,
    WHERE,
    remedies,
)
from lictor.domain.model import HarnessDeclaration, HarnessPlugin, McpServer


@pytest.mark.parametrize(
    ("harness", "lines"),
    [
        (HarnessDeclaration(), ()),
        (HarnessDeclaration(skills=("demo",)), (SKILLS, WHERE)),
        # A plugin's skill goes with its plugin: `skillOverrides` doesn't reach it.
        (HarnessDeclaration(skills=("p:demo",)), ()),
        (HarnessDeclaration(plugins=(HarnessPlugin("p", "p@tienda"),)), (PLUGINS, WHERE)),
        (HarnessDeclaration(account_plugins=(HarnessPlugin("q"),)), (ACCOUNT_PLUGINS, WHERE)),
        # The CLI's own plugins aren't the person's to have enabled.
        (HarnessDeclaration(plugins=(HarnessPlugin("cc", "cc@builtin"),)), ()),
        (HarnessDeclaration(mcp_servers=(McpServer("s", "project"),)), (PROJECT_SERVERS, WHERE)),
        (HarnessDeclaration(mcp_servers=(McpServer("s", "user"),)), (OWN_SERVERS, WHERE)),
        (HarnessDeclaration(mcp_servers=(McpServer("s", "local"),)), (OWN_SERVERS, WHERE)),
        (HarnessDeclaration(mcp_servers=(McpServer("plugin:p:s", "plugin"),)), ()),
        (
            HarnessDeclaration(account_mcp_servers=(McpServer("claude.ai Slack"),)),
            (OWN_SERVERS, CONNECTORS, WHERE),
        ),
    ],
)
def test_a_line_per_piece_the_declaration_shows(
    harness: HarnessDeclaration, lines: tuple[str, ...]
) -> None:
    assert remedies(harness) == lines


def test_the_text_says_what_reaches_the_agents_copy_and_from_when_it_is() -> None:
    assert "`.claude/settings.local.json`" in WHERE
    assert "(`/mcp`, las aprobaciones) no llega al agente" in WHERE
    assert DOCUMENTED in WHERE
    assert "No vale para las de un plugin" in SKILLS
