"""The rules of the agents' prompts that name a list, with a sentence of their own without one.

A rule with an empty list read «No añadas supresiones: ninguna.» or «Los escenarios ninguno ya
funcionan» (0.23.0, M8 of Fable's review of the pull request). Each rule here is a whole line of
its prompt, ending in a line break, or nothing when an empty list leaves nothing to say: the
template has the placeholder at the start of the line that follows.
"""

import re
from collections.abc import Mapping, Sequence
from typing import Final, Literal

Role = Literal["driver", "implement", "refactor"]

_KEEP_MOVED: Final = (
    "Mover o juntar las que ya hay no cuenta, aunque sea a otro fichero; cambiar su texto, sí."
)
_SEALED: Final = "El driver queda sellado: si las lleva, se rechaza."
_NO_LIST: Final = (
    "- No añadas supresiones: ningún comentario ni llamada que calle un aviso o salte un test.\n"
)


def _listed(items: Sequence[str]) -> str:
    return ", ".join(items)


def suppressions_rule(suppressions: Sequence[str], role: Role, *, gated: bool = False) -> str:
    """The suppressions the agent mustn't add: the profile's and the project's, or the idea.

    `gated` says `L0-supresiones` judges them, with `banned_patterns` alone too: then a sealed
    driver with one is still rejected, and the driver hears so.
    """
    sealed = f" {_SEALED}" if role == "driver" and gated else ""
    if not suppressions:
        return f"{_NO_LIST.rstrip()}{sealed}\n"
    tail = sealed if role == "driver" else f" {_KEEP_MOVED}"
    return f"- No añadas supresiones: {_listed(suppressions)}.{tail}\n"


def forbidden_rule(
    forbidden: Sequence[str], role: Role, exempt: Sequence[str] = (), driver: Sequence[str] = ()
) -> str:
    """The paths no agent creates or changes anywhere, and the driver's exception to them."""
    if not forbidden:
        return ""
    paths = _listed(forbidden)
    if role == "driver":
        allowed = f", salvo {_listed(exempt)} dentro de {_listed(driver)}" if exempt else ""
        return (
            f"- No crees ni modifiques, en ninguna carpeta: {paths}{allowed}. Se descartan: lo que "
            "hay ahí\n  lo cambia solo una persona.\n"
        )
    if role == "implement":
        return (
            f"- Tampoco crees ni modifiques, en ninguna carpeta: {paths}.\n"
            "  Lo que hay ahí lo cambia solo una persona.\n"
        )
    return f"- Tampoco crees ni modifiques, en ninguna carpeta: {paths}.\n"


_CHECKED_WHOLE: Final = "Lictor lo comprueba con la aceptación entera"


def _greens_count(count: int) -> str:
    if count == 1:
        return "el escenario en verde debe seguir funcionando"
    return f"los {count} escenarios en verde deben seguir funcionando"


def greens_rule(count: int, role: Literal["implement", "refactor"]) -> str:
    """The scenarios already green, counted, not named: the verification runs them all.

    A list of every green grew with the project and told the agent nothing it could act on: the
    acceptance decides, whatever the prompt names. The refactor's rule stands without them.
    """
    if role == "refactor":
        kept = f": {_greens_count(count)}, y {_CHECKED_WHOLE}" if count else ""
        return f"- No cambies el comportamiento{kept}.\n"
    if not count:
        return ""
    said = _greens_count(count)
    return f"- {said[0].upper()}{said[1:]}: {_CHECKED_WHOLE}.\n"


def guarded_rule(guarded: Sequence[str]) -> str:
    """The tests a person still has to assert, which each verification guards (0.33.0, A1).

    They aren't greens, and the prompts count only greens: without this line a rejection for
    breaking one reads as a regression of something the agent never heard of.
    """
    if not guarded:
        return ""
    ids = _listed(guarded)
    if len(guarded) == 1:
        return (
            f"- El código ya cumple {ids}, que espera que una persona lo afirme: no rompas su "
            "test; la verificación lo comprueba como un verde.\n"
        )
    return (
        f"- El código ya cumple {ids}, que esperan que una persona los afirme: no rompas sus "
        "tests; la verificación los comprueba como verdes.\n"
    )


def driver_greens_rule(listed: Sequence[str], integrated: int) -> str:
    """The greens whose tests the driver must keep: named in a file it reads whole, counted in
    the integrated ones, which it reads as a line each (S65).

    A file with a pending scenario comes whole, and only the names tell the driver which of its
    scenarios already have a test: without them it could write a second one.
    """
    rest = (
        f"los {integrated} de los ficheros integrados"
        if integrated != 1
        else "el de un fichero integrado"
    )
    if listed:
        tail = f", como {rest}" if integrated else ""
        return f"- Los escenarios {_listed(listed)} ya funcionan y sus tests deben pasar{tail}.\n"
    if not integrated:
        return ""
    if integrated == 1:
        return "- El escenario de un fichero integrado ya funciona y su test debe pasar.\n"
    return (
        f"- Los {integrated} escenarios de los ficheros integrados ya funcionan y sus tests "
        "deben pasar.\n"
    )


def loop_rule(scenario_check: str | None, after_acceptance: bool) -> str:
    """What the implementer runs while it works: its scenario's test, not the whole acceptance.

    Each whole run grew with the project, and the verification repeats it anyway (principle 6 of
    the test pattern). A selector that picks nothing falls back to the whole acceptance. After a
    failure in the acceptance, the scenario that broke is checked too: the narrowed run misses it.
    """
    if scenario_check is None:
        return ""
    again = (
        " Si el intento anterior falló en otro escenario, compruébalo también."
        if after_acceptance
        else ""
    )
    return (
        f"- Mientras trabajas, comprueba el escenario con `{scenario_check}`; si no selecciona "
        f"ningún test, usa la aceptación entera.{again}\n"
    )


def protected_rule(protected: Sequence[str]) -> str:
    """What the driver doesn't touch besides its own paths."""
    named = f" No toques {_listed(protected)}." if protected else ""
    return f"- No implementes la funcionalidad.{named}\n"


def filled(template: str, replacements: Mapping[str, str]) -> str:
    """The template with each placeholder replaced, in one pass over the template: what a
    replacement brings is never read again, so no text of the person's is read as a placeholder,
    whatever its order. The longest placeholder wins where one starts another."""
    keys = sorted((key for key in replacements if key), key=len, reverse=True)
    if not keys:
        return template
    pattern = re.compile("|".join(re.escape(key) for key in keys))
    return pattern.sub(lambda found: replacements[found.group(0)], template)
