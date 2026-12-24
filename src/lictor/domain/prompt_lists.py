"""The rules of the agents' prompts that name a list, with a sentence of their own without one.

A rule with an empty list read «No añadas supresiones: ninguna.» or «Los escenarios ninguno ya
funcionan» (0.23.0, M8 of Fable's review of the pull request). Each rule here is a whole line of
its prompt, ending in a line break, or nothing when an empty list leaves nothing to say: the
template has the placeholder at the start of the line that follows.
"""

import re
from collections.abc import Mapping, Sequence
from typing import Final, Literal, NamedTuple

from lictor.domain.entry_points import EntryPoint
from lictor.domain.model import AgentRole
from lictor.domain.person_tests import WaitingTest

Role = AgentRole  # the role of the prompt a rule goes to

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


class PendingScenario(NamedTuple):
    """A scenario not green, as the driver's prompt names it: its file, its ID and its name."""

    file: str
    id: str
    name: str


def driver_pending_list(pending: Sequence[PendingScenario]) -> str:
    """Every scenario the driver must cover, grouped by its feature file (aip §7.1, 0.36.0).

    `pending` holds each scenario not green, in the specification's order.
    The features come whole further down, among the greens: without this list at the start the
    driver found its scenarios as it read, and a rejection named the one it missed, one a run.
    """
    if not pending:
        return ""
    by_file: dict[str, list[str]] = {}
    for file, sid, name in pending:
        by_file.setdefault(file, []).append(f"- {sid}: {name}" if name else f"- {sid}")
    count = len(pending)
    files = len(by_file)
    head = (
        "Escenario pendiente, que necesita su test:"
        if count == 1
        else f"Escenarios pendientes, cada uno necesita su test ({count} en "
        f"{'1 fichero' if files == 1 else f'{files} ficheros'}):"
    )
    groups = "\n".join(f"{file}\n" + "\n".join(lines) for file, lines in by_file.items())
    return f"{head}\n{groups}\n\n"


# The ms of the last whole run of the acceptance Lictor made in the run, or None before any.
type AcceptanceCost = int | None

# From how long a whole acceptance the agent hears its cost: below it there is nothing to save,
# and the prompts of small projects stay as they were (0.38.0).
COST_TOLD_MS: Final = 10_000


def told_seconds(cost: AcceptanceCost) -> int | None:
    """The seconds of the acceptance the prompt tells, rounded, or None below `COST_TOLD_MS`."""
    if cost is None or cost < COST_TOLD_MS:
        return None
    return (cost + 500) // 1000  # half up: 66.5 s is 67, never the even neighbour


def _again(after_acceptance: bool) -> str:
    if not after_acceptance:
        return ""
    return " Si el intento anterior falló en otro escenario, compruébalo también."


def loop_rule(
    scenario_check: str | None, after_acceptance: bool, cost: AcceptanceCost = None
) -> str:
    """What the agent runs while it works: its scenario's test, not the whole acceptance.

    Each whole run grew with the project, and the verification repeats it anyway (principle 6 of
    the test pattern). A selector that picks nothing falls back to the whole acceptance. After a
    failure in the acceptance, the scenario that broke is checked too: the narrowed run misses it.
    From `COST_TOLD_MS` the agent hears what the whole acceptance costs, and to run it once, at
    the end (0.38.0): it ran it almost once a call without knowing.
    """
    seconds = told_seconds(cost)
    if seconds is None:
        if scenario_check is None:
            return ""
        return (
            f"- Mientras trabajas, comprueba el escenario con `{scenario_check}`; si no selecciona "
            f"ningún test, usa la aceptación entera.{_again(after_acceptance)}\n"
        )
    told = (
        f"- La aceptación entera tarda ahora unos {seconds} s, y Lictor la ejecuta cuando "
        "termines. Ejecútala una sola vez, al final"
    )
    if scenario_check is None:
        return f"{told}.\n"
    return (
        f"{told}; mientras trabajas, comprueba el escenario con `{scenario_check}`; si no "
        f"selecciona ningún test, usa la aceptación entera.{_again(after_acceptance)}\n"
    )


def whole_rule(
    cost: AcceptanceCost, whole: bool, scenario_check: str | None, after_acceptance: bool
) -> str:
    """The implementer's loop when the person turned off its whole acceptance, or nothing.

    Only with an order for its scenario: without one the agent would be left with nothing to
    check its work with, so `acceptance.agent_whole` false changes nothing then. In place of
    `loop_rule`, so the prompt never says both to run the whole once and not to run it. It keeps
    the loop's way out for a selector that picks nothing, found mid-run: the whole one, once.
    """
    if whole or scenario_check is None:
        return ""
    seconds = told_seconds(cost)
    takes = f"tarda unos {seconds} s y " if seconds is not None else ""
    return (
        f"- Mientras trabajas y antes de terminar, comprueba el escenario con `{scenario_check}`. "
        f"No ejecutes la aceptación entera: {takes}Lictor la ejecuta cuando termines. Si rompes "
        "otro escenario, lo sabrás en el siguiente intento. Solo si esa orden no selecciona "
        f"ningún test, usa la aceptación entera, una vez.{_again(after_acceptance)}\n"
    )


def protected_rule(protected: Sequence[str]) -> str:
    """What the driver doesn't touch besides its own paths."""
    named = f" No toques {_listed(protected)}." if protected else ""
    return f"- No implementes la funcionalidad.{named}\n"


# How many class names of a person's tests a prompt names: the rest are counted (ADR-0026).
PERSON_TESTS_SHOWN: Final = 20


def _bounded(names: Sequence[str]) -> str:
    shown = _listed(names[:PERSON_TESTS_SHOWN])
    rest = len(names) - PERSON_TESTS_SHOWN
    return f"{shown} y {rest} más" if rest > 0 else shown


def person_tests_rule(waits: Sequence[WaitingTest]) -> str:
    """The person's tests that wait for the implementer's scenario, by class name with their
    control (ADR-0026, point 5): due now, they run in its verification."""
    if not waits:
        return ""
    by_control: dict[str, dict[str, int]] = {}
    for test in waits:
        counts = by_control.setdefault(test.control, {})
        counts[test.module] = counts.get(test.module, 0) + 1
    lines = [
        "- Estos tests de la persona esperan a este escenario y ahora tienen que pasar; no puedes "
        "cambiarlos, y un salto de ellos es un fallo:\n"
    ]
    for control, counts in sorted(by_control.items()):
        named = [f"{module} ({_cases(count)})" for module, count in sorted(counts.items())]
        lines.append(f"  - control {control}: {_bounded(named)}.\n")
    return "".join(lines)


def _cases(count: int) -> str:
    return "1 caso" if count == 1 else f"{count} casos"


def driver_person_tests_rule(modules: Sequence[str]) -> str:
    """The class names of the person's tests that wait for the scenarios the driver writes: it
    fixes the interface's names, and the seal doesn't let them change (ADR-0026, point 5)."""
    if not modules:
        return ""
    return (
        f"- Tests de la persona esperan a escenarios que escribes: {_bounded(modules)}. Léelos "
        "antes de fijar los nombres de la interfaz: el sello no deja cambiarlos, y esos tests "
        "no los toca nadie más que la persona.\n"
    )


def entry_points_block(points: Sequence[EntryPoint], role: Role, *, observed: bool = True) -> str:
    """The project's entry points (ADR-0029): the driver hears the rule its steps are judged by
    and how each point is entered; the others, a line that names them. Nothing without any.

    `observed` says whether the profile can check it: the driver isn't told that Lictor does
    what it doesn't.
    """
    if not points:
        return ""
    if role != "driver":
        return f"Puntos de entrada: {_entry_calls(points)}.\n"
    checked = " Lictor lo comprueba." if observed else ""
    head = (
        "Puntos de entrada del proyecto. Un paso Cuando que nombra uno entra por él en ese paso; "
        "un Entonces que lo nombra entra por él o comprueba lo que devolvió un paso anterior que "
        f"entró.{checked} Si el escenario no nombra por dónde se entra y lo eliges tú, decláralo "
        "siempre con `LICTOR: DECIDED`."
    )
    return "\n".join([head, *(_entry_line(point) for point in points)]) + "\n\n"


def _entry_line(point: EntryPoint) -> str:
    where = (
        f"en proceso, por `{point.enters}`"
        if point.enters is not None
        else f"fuera del proceso, por {_carried_by(point.needs)}"
    )
    named = ", ".join(f"«{literal}»" for literal in point.named_by)
    how = " ".join(point.how.split())
    return f"- `{point.id}` ({point.form}), {where}. Lo nombran: {named}.{f' {how}' if how else ''}"


def _carried_by(needs: Sequence[str]) -> str:
    names = " y ".join(f"`{need}`" for need in needs)
    return f"{'el servicio' if len(needs) == 1 else 'los servicios'} {names}"


def _entry_calls(points: Sequence[EntryPoint]) -> str:
    """Each point in process with its call, then the ones that run outside."""
    inside = [f"`{p.id}` (`{p.enters}`)" for p in points if p.in_process]
    outside = [f"`{p.id}`" for p in points if not p.in_process]
    parts = [", ".join(inside)] if inside else []
    if outside:
        run = "corre" if len(outside) == 1 else "corren"
        parts.append(f"{' y '.join(outside)} {run} fuera del proceso")
    return "; ".join(parts)


def filled(template: str, replacements: Mapping[str, str]) -> str:
    """The template with each placeholder replaced, in one pass over the template: what a
    replacement brings is never read again, so no text of the person's is read as a placeholder,
    whatever its order. The longest placeholder wins where one starts another."""
    keys = sorted((key for key in replacements if key), key=len, reverse=True)
    if not keys:
        return template
    pattern = re.compile("|".join(re.escape(key) for key in keys))
    return pattern.sub(lambda found: replacements[found.group(0)], template)
