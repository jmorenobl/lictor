"""The project's hints: a common text every prompt gets, and texts scoped to feature files (0.34.0).

`hints` reaches every agent of a run. A project that grows writes a block per milestone, notes
for the driver alone and the template of its root features; a real project reached 52 183
characters in one text, and every prompt carried all of it. `scoped_hints` keeps each block
with the paths of `features/` it is for, by prefix as `path_within` reads them, and, if it is
not for all of them, the roles that hear it.

The implementer and the refactor of a scenario hear the entries whose paths hold its feature
file; the driver, those that hold a feature file it writes for (new or reopened scenarios). Each
text is capped at load, as `conventions.text` is: the worst prompt is measured by
`prompt_budget`, so there is no cap on the number of entries.
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from lictor.domain.conventions import PromptRole, conventions_block
from lictor.domain.rules import path_within

# The longest block of a milestone in the real project measured was 7 946 characters: this
# leaves room for what it shares with others, and a text above it is several texts.
MAX_HINTS_CHARS = 10000
# Who hears a scoped hint by default: today every role. Whether `review` hears them is 0.37.0's
# decision, so this list stays apart from `AGENT_ROLES`.
HINT_ROLES: tuple[PromptRole, ...] = ("driver", "implement", "refactor")
FEATURES_ROOT = "features"


@dataclass(frozen=True)
class ScopedHint:
    """A text for the scenarios of some feature files, and the roles that hear it."""

    paths: tuple[str, ...]
    text: str
    roles: tuple[PromptRole, ...] = HINT_ROLES


def hints_for(
    features: Collection[str], role: PromptRole, scoped: Sequence[ScopedHint]
) -> tuple[str, ...]:
    """The scoped texts a role hears for these feature files, in the order they were written.

    One feature is the implementer's or the refactor's scenario; the driver's are the files it
    writes for. An entry is heard once, however many of the features it holds.
    """
    return tuple(
        hint.text
        for hint in scoped
        if role in hint.roles and any(path_within(feature, hint.paths) for feature in features)
    )


def scoped_hints_block(texts: Sequence[str]) -> str:
    """The scoped texts for a prompt, right after the common one, or "" without any.

    It ends with a newline, so a prompt writes it right before what follows it.
    """
    kept = [text.strip() for text in texts if text.strip()]
    if not kept:
        return ""
    return "Contexto de estos escenarios:\n" + "\n\n".join(kept) + "\n"


@dataclass(frozen=True)
class Guidance:
    """What the person tells every agent: the project's rules and the hints, common and scoped."""

    conventions: str
    hints: str
    scoped: Sequence[ScopedHint]


def guidance_placeholders(
    guidance: Guidance, features: Collection[str], role: PromptRole
) -> dict[str, str]:
    """The person's guidance in a prompt: the project's rules, the common hints and the scoped
    ones the role hears for these feature files. `filled` replaces every placeholder in one pass,
    so no text of theirs is read as a placeholder."""
    conventions, scoped = guidance.conventions, guidance.scoped
    return {
        "{hints}": guidance.hints,
        "{conventions}": conventions_block(conventions, role),
        "{contexto_con_alcance}": scoped_hints_block(hints_for(features, role, scoped)),
    }


def hints_too_long_message(length: int) -> str:
    """Why the common `hints` is refused at load, and how to split it into `scoped_hints`."""
    return (
        f"hints tiene {length} caracteres y el máximo es {MAX_HINTS_CHARS}: llega entero a cada "
        "prompt. Repártelo en scoped_hints: cada entrada con su texto, las carpetas o los "
        "ficheros de features/ a los que vale (paths) y, si es solo para el driver, "
        'roles: ["driver"]. En hints queda solo lo que vale para todos los escenarios.'
    )


def scoped_too_long_message(length: int) -> str:
    """Why a text of `scoped_hints` is refused at load, and how to split it."""
    return (
        f"Un texto de scoped_hints tiene {length} caracteres y el máximo es {MAX_HINTS_CHARS}: "
        "llega entero a cada prompt que lo oye. Divídelo en varias entradas, cada una con las "
        "carpetas o los ficheros de features/ a los que vale; lo que comparten varias fases "
        "puede ir en una entrada con todas sus rutas."
    )


def scoped_path_problem(path: str) -> str | None:
    """Why a path of `scoped_hints` can't scope anything, or None: it must be in `features/`,
    and it is a prefix, so a glob would hold nothing. An absolute path is never within
    `features/`."""
    if any(char in path for char in "*?["):
        return (
            f"scoped_hints tiene la ruta '{path}', con un comodín: las rutas son prefijos, sin "
            "comodines. Nombra la carpeta, o cada fichero .feature en la lista de paths."
        )
    if ".." in path.split("/") or not path_within(path, (FEATURES_ROOT,)):
        return (
            f"scoped_hints tiene la ruta '{path}', que no está en features/: cada ruta es una "
            "carpeta o un fichero .feature de features/, relativa a la raíz del proyecto "
            "(features/pedidos, features/alta.feature), sin comodines."
        )
    return None


def unmatched_paths(scoped: Sequence[ScopedHint], feature_files: Collection[str]) -> list[str]:
    """What `doctor` warns of: each path of an entry that holds no feature file.

    A retired milestone or a misspelt name: the text reaches nobody, and nothing else tells.
    """
    warnings: list[str] = []
    for index, hint in enumerate(scoped):
        for path in hint.paths:
            if not any(path_within(file, (path,)) for file in feature_files):
                warnings.append(
                    f"scoped_hints[{index}] nombra '{path}', que no contiene ningún .feature: su "
                    "texto no llega a ningún agente por esa ruta. Corrige el nombre o quítala."
                )
    return warnings


def hints_detail(common: str, scoped: Sequence[ScopedHint]) -> str:
    """How long each text is against its cap, as `doctor` tells it."""
    sizes = [f"hints, {len(common)}"]
    sizes += [
        f"scoped_hints[{index}] ({', '.join(hint.paths)}), {len(hint.text)}"
        for index, hint in enumerate(scoped)
    ]
    return f"caracteres de cada texto (máximo {MAX_HINTS_CHARS}): {'; '.join(sizes)}"


def guidance_texts(
    common: str, conventions: str, scoped: Sequence[ScopedHint]
) -> Mapping[str, str]:
    """What the agents are told, by the field it comes from, for S51's clashes."""
    texts = {"hints": common, "conventions.text": conventions}
    texts.update({f"scoped_hints[{i}]": hint.text for i, hint in enumerate(scoped)})
    return texts
