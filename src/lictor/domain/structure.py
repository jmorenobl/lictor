"""What a structure report leaves dead, and how the refactor hears of it (0.36.0, ADR-0010).

A module with nothing but its docstring, or one a package of the same name shadows, is code no
import reaches: GAT-001 left `adapters.py` beside the new `adapters/` saying so (aip §6.1), and no
control saw it. How many there are is a fact, so a refactor may not raise it; deleting one is what
the refactor is asked to do.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from lictor.domain.code_measures import (
    ALONE,
    GREEN_SUBJECT,
    WHOLE_PROJECT,
    RefactorBlock,
    Subject,
    named_lines,
)
from lictor.domain.reports import DeadModule, StructureReport


@dataclass(frozen=True)
class Structure:
    """The dead modules a structure report found, by file."""

    modules: tuple[DeadModule, ...] = ()


def structure_of(report: StructureReport) -> Structure:
    """The dead modules of a report, by file."""
    return Structure(tuple(sorted(report.modules, key=lambda m: m.file)))


def module_line(module: DeadModule) -> str:
    """One dead module as a message names it."""
    if module.kind == "shadowed":
        return f"{module.file}: lo tapa el paquete {module.by}; ningún import llega a él"
    return f"{module.file}: no tiene código, solo su docstring"


def named_modules(modules: Sequence[DeadModule], ids: Sequence[str] = ()) -> list[str]:
    """The lines of the first `NAMED` modules, with their ids if given, and how many more."""
    return named_lines(modules, module_line, ids)


def structure_reason(structure: Structure) -> str:
    """Why a structure control fails: which modules no import reaches with code."""
    head = (
        "Un módulo no tiene código que llegue a importarse:"
        if len(structure.modules) == 1
        else f"{len(structure.modules)} módulos no tienen código que llegue a importarse:"
    )
    return "\n".join([head, *named_modules(structure.modules)])


def refactor_structure_text(
    structure: Structure | None,
    named: Sequence[DeadModule],
    command: str | None,
    ids: Sequence[str] = (),
    subject: Subject = GREEN_SUBJECT,
) -> str:
    """The lines of the refactor's prompt on dead modules: which, what to do, and the rule."""
    if structure is None:
        return ""
    return RefactorBlock(
        f"Módulos muertos en {subject.changed}, medidos en {subject.measured} (un módulo sin más "
        "código que su docstring, o tapado por un paquete con su mismo nombre):",
        named_modules(named, ids),
        "Bórralos: nada los importa. Si uno tapado tenía código que el paquete aún necesita, "
        "muévelo al paquete antes de borrarlo.",
        f"- Ningún módulo muerto en {subject.changed}.",
        "La verificación descarta el refactor si deja más módulos muertos que el verde en todo el "
        f"proyecto ({len(structure.modules)}).",
        f"Mídelo tú con `{command}`, {ALONE} {WHOLE_PROJECT}" if command else None,
    ).text()


def describe_structure(count: int) -> str:
    """What a structure measure says in one phrase, as `report.md` and `check` show it."""
    if count == 0:
        return "ningún módulo muerto"
    return "1 módulo muerto" if count == 1 else f"{count} módulos muertos"
