"""What HEAD holds of the person's harness, as `doctor` tells it before any call (0.37.0).

`doctor` calls no model, so it never sees the harness's declaration: it tells facts of the
files HEAD holds, which the backend's adapter reads in its own vocabulary (`ProjectHarness`):
the project's instructions with what they import, the settings that don't parse (the backend
ignores them silently), the MCP servers and hook commands that start with no approval asked, and
the `allow` rules of the project's settings, which a run doesn't apply (D6).
"""

from dataclasses import dataclass
from typing import Final

from lictor.domain.harness import AGENT_ROLE_VARIABLE
from lictor.domain.harness_record import ACCOUNT_UNSEEN, ignored_allow_text

HARNESS_CHECK: Final = "Arnés del agente"
# What the driver's prompt measure can't count of what the backend puts in the context.
PROMPT_UNCOUNTED: Final = (
    "no cuenta tus instrucciones de usuario, las descripciones de skills y subagentes, los "
    "esquemas de los MCP ni lo que pone el propio backend; el contexto real de la primera "
    "llamada y la ventana que declara el backend salen en el informe del run"
)
# What the person's settings bring that `doctor` doesn't read, and what it may cost a run (0.37.1).
USER_SETTINGS_UNSEEN: Final = (
    "los hooks y las reglas de tus ajustes de usuario (`~/.claude/settings.json`) llegan al "
    "agente y `doctor` no los lee: si un hook reescribe una orden que Lictor concede, el run se "
    "detiene con 40 (`harness_blocked`); haz que no reescriba órdenes cuando "
    f"`{AGENT_ROLE_VARIABLE}` está definida"
)


@dataclass(frozen=True)
class InstructionFile:
    """A file of the project's instructions in HEAD, which the backend loads at every call."""

    path: str
    text: str

    @property
    def size(self) -> int:
        """Its size in bytes, as the context takes it."""
        return len(self.text.encode("utf-8"))


@dataclass(frozen=True)
class ProjectHarness:
    """What HEAD holds of the harness, read by the backend's adapter."""

    instructions: tuple[InstructionFile, ...] = ()
    invalid_json: tuple[str, ...] = ()  # settings files that aren't valid JSON
    mcp_servers: tuple[str, ...] = ()  # those of the project's file, which start unasked
    hook_commands: tuple[str, ...] = ()  # those of the project's settings, which run unasked
    ignored_allow: tuple[tuple[str, int], ...] = ()  # `allow` rules a run doesn't apply, by file

    @property
    def instruction_bytes(self) -> int:
        """What the project's instructions add to every call's context, in bytes."""
        return sum(item.size for item in self.instructions)

    @property
    def instruction_texts(self) -> dict[str, str]:
        """Each instruction file's text by its path, as S51 reads the guidance."""
        return {item.path: item.text for item in self.instructions}


def harness_detail(harness: ProjectHarness) -> str:
    """The informative line of `doctor`: what runs with the agent, and what it can't see."""
    files = ", ".join(f"{item.path} ({item.size} bytes)" for item in harness.instructions)
    instructions = (
        f"instrucciones del proyecto en HEAD: {files}"
        if files
        else ("sin instrucciones del proyecto en HEAD")
    )
    return (
        "el agente corre con tu arnés (skills, subagentes, plugins, MCP y hooks); Lictor excluye "
        f"sus skills y registra lo que el arnés declara en la primera llamada; {instructions}; "
        f"{ACCOUNT_UNSEEN}; {USER_SETTINGS_UNSEEN}"
    )


def harness_warnings(harness: ProjectHarness) -> tuple[str, ...]:
    """What `doctor` warns of in HEAD's harness; none stops a run."""
    warnings = [
        f"`{path}` no es JSON válido: Claude Code lo ignora en silencio al llamar al agente, y "
        "su configuración no se aplica. Corrígelo."
        for path in harness.invalid_json
    ]
    if harness.mcp_servers:
        names = ", ".join(f"`{name}`" for name in harness.mcp_servers)
        warnings.append(
            f"Los servidores MCP del proyecto ({names}) arrancan en cada llamada del agente sin "
            "pedir aprobación; sus herramientas solo corren con una regla `allow` tuya."
        )
    if harness.hook_commands:
        commands = ", ".join(f"`{command}`" for command in harness.hook_commands)
        warnings.append(
            "Los hooks de los ajustes del proyecto, los confirmados y los locales, corren en "
            f"cada llamada del agente sin pedir aprobación: {commands}."
        )
    warnings.extend(f"{ignored_allow_text(path, n)}." for path, n in harness.ignored_allow)
    return tuple(warnings)


def ignored_allow_record(harness: ProjectHarness) -> dict[str, int]:
    """`run.started.ignored_allow`: the `allow` rules a run doesn't apply, by file (D6)."""
    return dict(harness.ignored_allow)


def with_instructions(detail: str, instructions: int) -> str:
    """What the prompt measure adds of the project's instructions, and what it can't count."""
    added = f"; con {instructions} bytes de instrucciones del proyecto" if instructions else ""
    return f"{detail}{added}; {PROMPT_UNCOUNTED}"
