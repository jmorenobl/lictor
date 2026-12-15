"""What a refactor was asked to close and left open, with the reason it gave (0.36.0, ADR-0010).

The threshold is the refactor's goal, not its gate: a function it lowers without reaching the
limit is kept, and what stays above it is an open finding. The open list is measured on what the
refactor left, never matched by identity to what it was asked, so a function moved or renamed
still counts. A reason is the agent's own words, read only by the person: no route, outcome, gate
or count reads it, and no later prompt carries it.
"""

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from typing import Final, Literal

FindingKind = Literal["complexity", "duplication", "empty", "shadowed", "scratch"]
_KINDS: Final[Mapping[str, FindingKind]] = {
    kind: kind for kind in ("complexity", "duplication", "empty", "shadowed", "scratch")
}
# The id's letter of each kind in the prompt: `C1`, `D1`, `M1` (a module), `N1` (a name).
ID_LETTER: Final[Mapping[FindingKind, str]] = {
    "complexity": "C",
    "duplication": "D",
    "empty": "M",
    "shadowed": "M",
    "scratch": "N",
}


@dataclass(frozen=True)
class OpenFinding:
    """One finding of a change: what it is, where, what it measures, and the reason it stayed.

    `subject` names it for a person: the function, the places of a clone, the module or the file.
    `key` ties a declared reason to it: the path and the function (and its line when the name
    repeats in the file), the files of a clone, or the path.
    """

    kind: FindingKind
    control: str | None  # the control that found it; None for a scratch name, which is git's
    path: str
    subject: str
    key: str
    line: int | None = None
    end_line: int | None = None
    amount: str = ""  # «12 (límite 10)», «63 tokens», or nothing
    reason: str | None = None

    def record(self) -> dict[str, object]:
        """What `scenario.refactored` and `run.finished` keep."""
        return asdict(self)

    @staticmethod
    def of(value: object) -> "OpenFinding | None":
        """Read back what `record` wrote; one that can't be read is None."""
        if not isinstance(value, Mapping):
            return None
        kind = _KINDS.get(str(value.get("kind")))
        path, subject, key = value.get("path"), value.get("subject"), value.get("key")
        if kind is None or not isinstance(path, str) or not isinstance(subject, str):
            return None
        control, reason, amount = value.get("control"), value.get("reason"), value.get("amount")
        return OpenFinding(
            kind,
            control if isinstance(control, str) else None,
            path,
            subject,
            key if isinstance(key, str) else path,
            _line(value.get("line")),
            _line(value.get("end_line")),
            amount if isinstance(amount, str) else "",
            reason if isinstance(reason, str) else None,
        )

    def text(self) -> str:
        """One finding as `report.md` names it, with its reason when it has one."""
        where = f"{self.path}:{self.line}" if self.line is not None else self.path
        subject = f" {self.subject}" if self.subject != self.path else ""
        amount = f": {self.amount}" if self.amount else ""
        why = f" (motivo: {self.reason})" if self.reason else " (sin motivo)"
        return f"{_KIND_WORDS[self.kind]}: `{where}`{subject}{amount}{why}"


_KIND_WORDS: Final[Mapping[FindingKind, str]] = {
    "complexity": "complejidad",
    "duplication": "clon",
    "empty": "módulo sin código",
    "shadowed": "módulo tapado",
    "scratch": "nombre provisional",
}


def _line(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def findings_of(value: object) -> tuple[OpenFinding, ...] | None:
    """Read back a list of findings; None when there is no list (nothing was measured)."""
    if not isinstance(value, list):
        return None
    found = [OpenFinding.of(item) for item in value]
    return tuple(f for f in found if f is not None)


def design_record(found: Sequence[OpenFinding] | None) -> list[dict[str, object]] | None:
    """What `run.finished` keeps of the design: each finding, or None when nothing measured it."""
    return None if found is None else [finding.record() for finding in found]


def with_reasons(
    findings: Sequence[OpenFinding], reasons: Mapping[str, str]
) -> tuple[OpenFinding, ...]:
    """The findings, each with the reason declared for its key, if one was."""
    return tuple(replace(f, reason=reasons[f.key]) if f.key in reasons else f for f in findings)


def counts_text(findings: Sequence[OpenFinding], limits: Sequence[int] = ()) -> str:
    """The open findings counted by kind, in one phrase: «1 función por encima de 10 y 1 clon»."""
    by_kind: dict[FindingKind, int] = {}
    for finding in findings:
        by_kind[finding.kind] = by_kind.get(finding.kind, 0) + 1
    modules = by_kind.get("empty", 0) + by_kind.get("shadowed", 0)
    limit = f" de {limits[0]}" if len(set(limits)) == 1 else " del límite"
    parts = [
        *_counted(by_kind.get("complexity", 0), "función", "funciones", f" por encima{limit}"),
        *_counted(by_kind.get("duplication", 0), "clon", "clones", ""),
        *_counted(modules, "módulo muerto", "módulos muertos", ""),
        *_counted(
            by_kind.get("scratch", 0),
            "fichero con nombre provisional",
            "ficheros con nombre provisional",
            "",
        ),
    ]
    if not parts:
        return ""
    return parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} y {parts[-1]}"


def _counted(count: int, one: str, many: str, tail: str) -> list[str]:
    if not count:
        return []
    return [f"1 {one}{tail}" if count == 1 else f"{count} {many}{tail}"]


UNMEASURED_DESIGN: Final[str] = "Diseño: sin medir en este run."


def design_line(
    found: Sequence[OpenFinding] | None, *, told: bool, limits: Sequence[int] = (), ref: str = ""
) -> str:
    """The sentence the run's last line adds on its design (0.36.0): what stays open on what the
    work wrote, or that nothing measured it; nothing when there is nothing to say.

    `told` says whether the run did anything to tell: a run that stopped before any work says
    nothing of its design. The run never blocks a green for it: the sentence only tells.
    """
    if found is None:
        return UNMEASURED_DESIGN if told else ""
    counted = counts_text(found, limits)
    if not counted:
        return ""
    since = f" del trabajo desde {ref}" if ref else " del trabajo"
    verb = "sigue abierto" if len(found) == 1 else "siguen abiertos"
    return f"Diseño{since}: {counted} {verb} (ver report.md)."
