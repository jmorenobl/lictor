"""Paths a tool generates, as a framework's migrations (ADR-0024).

A generated file is what its generator wrote: an agent may add one, with the generator or by
hand, but never change or delete one HEAD already had, since what it describes may already be
applied somewhere (S48). Its code is the generator's, not the project's: its complexity and its
clones stay out of the measures, which would otherwise ask a refactor to share code between
files nobody should edit.

A pattern names a path folder by folder: `*` stands for exactly one folder or file name, as
`src/*/migrations`, and a path inside what it names is generated too.
"""

import fnmatch
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import overload

from lictor.domain.controls import allowed_by
from lictor.domain.model import TreeChange
from lictor.domain.reports import (
    Clone,
    CodeFile,
    ComplexityReport,
    DuplicationReport,
    InvalidReport,
    MissingReport,
    StructureReport,
    clone_runs,
)
from lictor.domain.rules import path_within


def is_generated(path: str, patterns: Sequence[str]) -> bool:
    """Whether `path` is one a pattern names, or lies inside one."""
    parts = path.strip("/").split("/")
    for pattern in patterns:
        names = pattern.strip("/").split("/")
        if len(names) <= len(parts) and all(
            fnmatch.fnmatchcase(part, name) for part, name in zip(parts, names, strict=False)
        ):
            return True
    return False


def changed_generated(changes: Sequence[TreeChange], patterns: Sequence[str]) -> list[str]:
    """The generated files HEAD had that a tree changes or deletes: only a person may."""
    return [c.path for c in changes if not c.is_new and is_generated(c.path, patterns)]


@overload
def without_generated(report: ComplexityReport, patterns: Sequence[str]) -> ComplexityReport: ...
@overload
def without_generated(report: DuplicationReport, patterns: Sequence[str]) -> DuplicationReport: ...
@overload
def without_generated(report: StructureReport, patterns: Sequence[str]) -> StructureReport: ...
@overload
def without_generated[Unread: (MissingReport, InvalidReport)](
    report: Unread, patterns: Sequence[str]
) -> Unread: ...
def without_generated(
    report: ComplexityReport | DuplicationReport | StructureReport | MissingReport | InvalidReport,
    patterns: Sequence[str],
) -> ComplexityReport | DuplicationReport | StructureReport | MissingReport | InvalidReport:
    """A measure of the code as if the generated files weren't there."""
    if not patterns or isinstance(report, MissingReport | InvalidReport):
        return report
    if isinstance(report, ComplexityReport):
        kept = tuple(f for f in report.functions if not is_generated(f.file, patterns))
        return ComplexityReport(kept)
    if isinstance(report, StructureReport):
        return StructureReport(
            tuple(m for m in report.modules if not is_generated(m.file, patterns))
        )
    return _clones_without(report, patterns)


def _clones_without(report: DuplicationReport, patterns: Sequence[str]) -> DuplicationReport:
    """Each family without its generated places, gone when fewer than two remain; each file's
    runs in a clone merged again from the places that remain."""
    clones: list[Clone] = []
    for clone in report.clones:
        places = tuple(o for o in clone.occurrences if not is_generated(o.file, patterns))
        if len(places) > 1:
            clones.append(Clone(places))
    runs = clone_runs(clones)
    files = tuple(
        CodeFile(f.file, f.tokens, runs.get(f.file, ()))
        for f in report.files
        if not is_generated(f.file, patterns)
    )
    return replace(report, files=files, clones=tuple(clones))


@dataclass(frozen=True)
class Generated:
    """The paths a generator writes and the generators the agent may run, as the person declared
    them in `paths.generated` and `generators`."""

    paths: tuple[str, ...] = ()
    generators: tuple[str, ...] = ()

    @property
    def rule(self) -> str:
        """The line of the prompts that says what the agent may do there, or nothing."""
        if not self.paths:
            return ""
        how = (
            f" Créalos con su generador: {', '.join(f'`{g}`' for g in self.generators)}."
            if self.generators
            else ""
        )
        return (
            f"- En {', '.join(self.paths)} solo se añaden ficheros nuevos.{how} Los que ya hay "
            "ahí\n  no se cambian ni se borran: lo hace solo una persona, y un cambio se "
            "descarta.\n"
        )

    @property
    def doctor_detail(self) -> str:
        """What `doctor` says of them: the controls that block still read what the generator
        writes, and adapting their rules to it is the person's decision (S45)."""
        how = f", con {', '.join(f'`{g}`' for g in self.generators)}" if self.generators else ""
        return (
            f"{', '.join(self.paths)}{how}: el agente solo añade ficheros ahí, y su código no "
            "cuenta en complejidad ni duplicación. Los demás controles que bloquean sí los leen: "
            "si lo que escribe el generador no los pasa, exclúyelos en la configuración de esas "
            "herramientas, o el agente retocará a mano cada fichero nuevo."
        )


NO_GENERATED = Generated()


# What a pattern reads as a wildcard.
_WILDCARDS = frozenset("*?[")


def generated_problem(patterns: Sequence[str], writable: Sequence[str]) -> str | None:
    """Why the generated paths don't fit: each lies inside a writable one, or no agent could add
    a file there. A pattern is judged by its folders before the first wildcard."""
    for pattern in patterns:
        names = pattern.strip("/").split("/")
        fixed = next((i for i, name in enumerate(names) if _WILDCARDS & set(name)), len(names))
        if not path_within("/".join(names[:fixed]), writable):
            return (
                f"paths.generated incluye '{pattern}', que no está dentro de paths.writable: "
                "ningún agente podría añadir un fichero ahí."
            )
    return None


def generator_tools(agent_tools: Sequence[str], generators: Sequence[str]) -> tuple[str, ...]:
    """The agent's tools, with a rule for each generator and whatever follows it: the person
    declared it to be run, with the names and options each new file needs (S4)."""
    granted = [f"Bash({g}:*)" for g in generators if not allowed_by(g, agent_tools)]
    return (*agent_tools, *dict.fromkeys(granted))
