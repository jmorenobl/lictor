"""How an agent deletes a file: a command of Lictor's own, confined to its copy (0.36.0).

Edit and Write can't delete, and the profiles' Bash rules allow only their checks, so before 0.36.0
no agent could delete or rename a file: GAT-001 left a dead module saying it could be deleted (aip
§6.1). The command lives in a directory of Lictor's, apart from the profile's files, and runs with
Lictor's interpreter; the adapter gives it the call's copy in `REMOVE_ROOT_VARIABLE`, and it
refuses anything outside. What a deletion breaks, the gates judge as any change.
"""

import shlex
from typing import Final

# The directory of Lictor's own tools for one call, written into its command and its rule.
LICTOR_TOOLS: Final[str] = "{lictor_tools}"
REMOVE_SCRIPT: Final[str] = "lictor_remove.py"
# The copy the call works in: the only root the command deletes under.
REMOVE_ROOT_VARIABLE: Final[str] = "LICTOR_REMOVE_ROOT"


def remove_command(python: str, tools_dir: str) -> str:
    """The command that deletes files in this call, as the agent runs it before the paths."""
    return f"{shlex.quote(python)} -I -B {shlex.quote(tools_dir)}/{REMOVE_SCRIPT}"


def remove_rule(command: str) -> str:
    """The Bash rule that allows the command, by prefix."""
    return f"Bash({command}:*)"


def remove_text(command: str | None) -> str:
    """The prompt's line on deleting files: with the command, or nothing without one."""
    if command is None:
        return ""
    return (
        f"- Para borrar un fichero, ejecuta `{command} <ruta> [<ruta>…]` (rutas relativas a la "
        "copia); para moverlo, créalo con Write en su sitio nuevo y borra el viejo así.\n"
    )
