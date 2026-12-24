"""What a person's Claude Code configuration can leave out of each call, by its declaration.

The names come from Claude Code's documentation as it read on `DOCUMENTED` (`settings-reference`,
`skills`, `mcp`, `managed-mcp`, `plugins/loading`), not from captures of the CLI: none was made
(0.39.0). Lictor sets none of them (ADR-0028).
"""

from typing import Final

from lictor.domain.model import HarnessDeclaration

DOCUMENTED: Final = "2026-12-24"
_BUILTIN_SUFFIX: Final = "@builtin"

SKILLS: Final = (
    'skills tuyas o del proyecto: `"skillOverrides": {"<skill>": "off"}` (o `"name-only"`, que '
    "deja el nombre sin la descripción), en cualquier fichero de ajustes. No vale para las de un "
    "plugin instalado de un marketplace: esas se quitan apagando el plugin"
)
PLUGINS: Final = (
    'plugins: `"enabledPlugins": {"<plugin>@<marketplace>": false}`. Los ajustes del proyecto '
    "están por encima de los de usuario, y apagan uno activado en ellos. Uno que tu organización "
    "exige no se apaga"
)
ACCOUNT_PLUGINS: Final = (
    'plugins de tu cuenta (`<nombre>@synced`): `"enabledPlugins": {"<nombre>@synced": false}` en '
    "tus ajustes de usuario o en el `.claude/settings.json` del proyecto; todos a la vez, "
    '`"syncClaudeAiPlugins": false` en tus ajustes de usuario. Uno que tu organización exige no '
    "se apaga"
)
PROJECT_SERVERS: Final = (
    'servidores del `.mcp.json` del proyecto: `"disabledMcpjsonServers": ["<nombre>"]`, en '
    "cualquier fichero de ajustes"
)
OWN_SERVERS: Final = (
    "servidores que añadiste tú y conectores de tu cuenta, uno a uno: "
    '`"deniedMcpServers": [{"serverName": "<nombre>"}]` (el de un conector es su nombre visible, '
    "p. ej. `claude.ai Slack`), en tus ajustes de usuario"
)
CONNECTORS: Final = (
    'todos los conectores de tu cuenta: `"disableClaudeAiConnectors": true`, en cualquier fichero '
    "de ajustes, o `ENABLE_CLAUDEAI_MCP_SERVERS=false` en el entorno desde el que lanzas Lictor"
)
WHERE: Final = (
    "dónde: lo que quites en `.claude/settings.json` (confirmado en HEAD) o en "
    "`.claude/settings.local.json` vale para el agente y también para tus sesiones en el "
    "proyecto; lo que la CLI guarda por carpeta (`/mcp`, las aprobaciones) no llega al agente, "
    f"que trabaja en una copia. Según la documentación de Claude Code del {DOCUMENTED}"
)


def remedies(harness: HarnessDeclaration) -> tuple[str, ...]:
    """A line per piece the declaration shows, then where the settings go; none with no piece."""
    sources = {server.source for server in harness.mcp_servers}
    shown = (
        (any(":" not in skill for skill in harness.skills), SKILLS),
        (any(not p.source.endswith(_BUILTIN_SUFFIX) for p in harness.plugins), PLUGINS),
        (bool(harness.account_plugins), ACCOUNT_PLUGINS),
        ("project" in sources, PROJECT_SERVERS),
        (bool(sources & {"user", "local"}) or bool(harness.account_mcp_servers), OWN_SERVERS),
        (bool(harness.account_mcp_servers), CONNECTORS),
    )
    lines = tuple(text for present, text in shown if present)
    return (*lines, WHERE) if lines else ()
