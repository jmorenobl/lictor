"""What `report.md` tells of the project's entry points and of its test base (0.39.0, ADR-0029).

Four sections, read from the journal: where each scenario goes in, the greens that don't prove the
interface they name, those no constant of the stubs moved, and what the base proved at the start.
Each has three states: its data, «Ninguno» only of what was measured, and «Sin medir» with why. A
project without entry points has only the third, and without a base not the fourth. An asserted
green is never listed as unproved: the sections of the assertions tell it (D-6).
"""

from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from lictor.application.decisions_report import TITLE as DECISIONS_TITLE
from lictor.domain.assertion import SCENARIO_ASSERTED
from lictor.domain.base_proof import cost, some_cases
from lictor.domain.declared_decisions import CallDecisions
from lictor.domain.entry_journal import EntryJournal, ScenarioTold, StepTold
from lictor.domain.entry_start import seen_by_base
from lictor.domain.model import Event
from lictor.domain.unmoved_tests import UnmovedTests

ENTRIES_TITLE = "Por dónde entra cada escenario"
UNPROVED_TITLE = "Verdes que no prueban la interfaz que nombran"
UNMOVED_TITLE = "Verdes que ninguna constante movió"
BASE_TITLE = "Base de pruebas"

_RULE = (
    "*Un paso que nombra un punto de entrada en proceso tiene que entrar por él o, si es un "
    "Entonces, leer lo que obtuvo un paso anterior que entró. La tabla dice lo que se vio de cada "
    "paso: en el rojo del driver o, lo que el rojo no alcanzó, al final del run.*"
)
_NO_SEAL = "- *Sin medir: este run no selló ningún driver.*"
_KEYWORDS = {"when": "Cuando", "then": "Entonces"}
_OBSERVED = {"red": "en el rojo", "end": "al final", "never": "-"}
_FINDINGS = {
    "entra": "entra",
    "por_debajo": "no entra",
    "sin_observar": "sin observar",
    "sin_medir": "sin medir",
    "fuera": "corre fuera del proceso: no se observa",
}
# How the summary counts each scenario by its worst step: of one, and of several. One whose Then
# reads what an earlier step got went in as well (`entra_antes`).
_COUNTED = {
    "entra": ("entra por él", "entran por él"),
    "por_debajo": ("no entra por él", "no entran por él"),
    "sin_observar": ("sin observar", "sin observar"),
    "sin_medir": ("sin medir", "sin medir"),
    "fuera": (
        "nombra solo puntos de fuera del proceso",
        "nombran solo puntos de fuera del proceso",
    ),
}


@dataclass
class EntryReport:
    """What the journal says of the entry points, the unmoved tests and the base."""

    journal: EntryJournal = field(default_factory=EntryJournal)
    unmoved: UnmovedTests = field(default_factory=UnmovedTests)
    base: Mapping[str, object] | None = None
    # Why there is no base (`base_missing`); empty with one, or in a journal without the field.
    base_missing: str = ""
    # The points the base entered on HEAD, as the start of the run saw it.
    base_entered: tuple[str, ...] = ()
    profile: str = ""
    # The scenarios a person asserted, before this run or in it.
    asserted: set[str] = field(default_factory=set)

    def observe(self, event: Event) -> None:
        self.journal.observe(event)
        self.unmoved.observe(event)
        if event.type == "lictor.run.started.v1":
            base = event.data.get("base")
            self.base = base if isinstance(base, Mapping) else None
            self.base_missing = str(event.data.get("base_missing") or "")
            self.base_entered = _base_entered(event.data.get("entry_points"))
            self.profile = str(event.data.get("profile") or "")
        elif event.type == "lictor.spec.loaded.v1":
            self.asserted |= _asserted_before(event.data.get("scenarios"))
        elif event.scenarioid and event.type == SCENARIO_ASSERTED:
            self.asserted.add(event.scenarioid)
        elif event.scenarioid and event.type == "lictor.scenario.green.v1":
            self.asserted.discard(event.scenarioid)

    def sections(self, greens: Collection[str], driver: CallDecisions) -> list[str]:
        """The sections of a project with entry points or a base; none for any other."""
        lines: list[str] = []
        if self.journal.declared:
            lines += ["", f"## {ENTRIES_TITLE}", *self.entry_lines(driver)]
            lines += ["", f"## {UNPROVED_TITLE}", *self.unproved_lines(greens)]
        if self.journal.declared or self.base is not None or self.base_missing:
            lines += ["", f"## {BASE_TITLE}", *self.base_section()]
        return lines

    def base_section(self) -> list[str]:
        """The points the base entered, and what it proved of each service."""
        entered = self.base_entered
        by = [f"- La base entra por {_ticked(entered, ' y ')}."] if entered else []
        return [*by, *base_lines(self.base, self.base_missing)]

    # Where each scenario goes in.

    def entry_lines(self, driver: CallDecisions) -> list[str]:
        """The rule, how many scenarios there are of each outcome, and a row per step."""
        found = self.journal.scenarios()
        if not found:
            return [self._nothing_observed()]
        naming = {sid: told for sid, told in found.items() if told.outcome != "sin_nombrar"}
        unnamed = {sid: told for sid, told in found.items() if sid not in naming}
        choices = self._unnamed_lines(unnamed, declared=bool(driver.handed_on()))
        if not naming:
            none = "- *Ninguno: ningún escenario que este run comprobó nombra un punto de entrada.*"
            return [none, *choices]
        return [*self._rule(naming), _summary(naming, len(unnamed)), *self._table(naming), *choices]

    def _table(self, naming: Mapping[str, ScenarioTold]) -> list[str]:
        """A row per step that names a point, and why some are still untold."""
        return [
            "",
            "| Escenario | Paso | Nombra | Resultado | Entró por | Observado |",
            "|---|---|---|---|---|---|",
            *(row for sid, told in naming.items() for row in _rows(sid, told)),
            *self._untold_notes(naming),
        ]

    def _unnamed_lines(self, unnamed: Mapping[str, ScenarioTold], *, declared: bool) -> list[str]:
        """Each scenario that names no point and by which its test went in, a fact of the run; what
        the driver declared of it is in its own section, never matched by its text."""
        if not unnamed:
            return []
        nowhere = (
            "no entró por ningún punto de entrada declarado"
            if self.journal.watched
            else "sin medir"
        )
        lines = [
            f"- **{sid}**: {f'entró por {_ticked(told.entered)}' if told.entered else nowhere}"
            for sid, told in unnamed.items()
        ]
        where = f"Lo que el driver declaró al elegir por dónde entrar está en «{DECISIONS_TITLE}»."
        return [
            "",
            "Los que no nombran ningún punto de entrada, y por dónde entró su test:",
            "",
            *lines,
            *(["", where] if declared else []),
        ]

    def _nothing_observed(self) -> str:
        if self.journal.sealed:
            return "- *Sin medir: este run no tenía tests nuevos que observar.*"
        return _NO_SEAL

    def _rule(self, naming: Mapping[str, ScenarioTold]) -> list[str]:
        """What a step that names a point has to do; nothing when no step was observed."""
        steps = [step for told in naming.values() for step in told.steps]
        return [] if all(step.observed == "never" for step in steps) else [_RULE, ""]

    def _untold_notes(self, naming: Mapping[str, ScenarioTold]) -> list[str]:
        """Why some steps are still untold, once per cause."""
        notes = [self._blind_text()] if self.journal.blind & set(naming) else []
        waiting = any(_waits(told) for sid, told in naming.items() if sid not in self.journal.blind)
        if waiting:
            notes.append(f"Lo que sigue sin observar: {self._late_cause(None)}.")
        return [line for note in notes for line in ("", f"*{note}*")]

    def _blind_text(self) -> str:
        profile = f" `{self.profile}`" if self.profile else ""
        return f"Sin medir: el perfil{profile} no puede observar por dónde entra un test."

    def _late_cause(self, sid: str | None) -> str:
        """Why the steps the red left untold still are: those of a green, or of them all."""
        if sid is not None and self.journal.ended(sid):
            return "la observación del final tampoco lo alcanzó"
        if self.journal.problem:
            return f"la observación del final no dio resultado ({_one_line(self.journal.problem)})"
        if self.journal.end_ran:
            return "al final del run solo se observaron los escenarios que estaban en verde"
        return "se observa al final del run, si el escenario está en verde, y no se ha llegado"

    # The greens that don't prove the interface they name.

    def unproved_lines(self, greens: Collection[str]) -> list[str]:
        """Each green, none asserted, with a step nothing saw going in, and why."""
        found = self.journal.scenarios()
        mine = [sid for sid in greens if sid not in self.asserted]
        lines = [
            *self._unproved_now({sid: told for sid, told in found.items() if sid in mine}),
            *(
                f"- **{sid}**: verde de antes de este run; al empezar, su test no entraba por el "
                "punto que nombra."
                for sid in self.journal.below_at_start
                if sid in mine and sid not in found
            ),
        ]
        if lines:
            return lines
        if not found:
            return [self._nothing_observed()]
        return [
            "- *Ninguno: cada verde de este run que nombra un punto de entrada entró por "
            f"él{self._asserted_apart(greens)}.*"
        ]

    def _asserted_apart(self, greens: Collection[str]) -> str:
        """That the asserted greens that name a point aren't counted, if there is any: their own
        section tells them, and nothing saw them going in."""
        found = self.journal.scenarios()
        asserted = any(
            told.steps for sid, told in found.items() if sid in greens and sid in self.asserted
        )
        return ", sin contar los afirmados" if asserted else ""

    def _unproved_now(self, mine: Mapping[str, ScenarioTold]) -> list[str]:
        """Those of this run's red check, and apart the ones the profile can't see."""
        whys = {sid: self._unproved(sid, told) for sid, told in mine.items()}
        lines = [f"- **{sid}**: {'; '.join(why)}." for sid, why in whys.items() if why]
        blind = [sid for sid in mine if sid in self.journal.blind]
        if blind:
            lines.append(f"- *{self._blind_text()} Sin saberse: {', '.join(blind)}.*")
        return lines

    def _unproved(self, sid: str, told: ScenarioTold) -> list[str]:
        """What each of its steps leaves unproved; what the profile can't see is told apart."""
        if told.listed == "fuera":
            return ["nombra un punto que corre fuera del proceso: su test no prueba ese paso"]
        if told.listed:
            return [f"sus pasos siguen sin observar: {self._late_cause(sid)}"]
        late = None if sid in self.journal.blind else self._late_cause(sid)
        return [why for step in told.steps for why in _step_unproved(step, late)]

    # The greens no constant moved.

    def unmoved_lines(self, greens: Collection[str]) -> list[str]:
        """How many there are, and those no other section lists."""
        if not self.unmoved.sealed:
            return [_NO_SEAL]
        if not self.unmoved.known:
            return ["- *Sin medir: el rojo de este run no puso ningún valor en los stubs.*"]
        found = self.unmoved.among([sid for sid in greens if sid not in self.asserted])
        if not found.count():
            return ["- *Ninguno: algún valor cambió cómo falla cada test nuevo que está en verde.*"]
        lines = [_UNMOVED_NOTE, "", f"- **Total**: {found.count()}"]
        if found.red_only:
            lines.append(_elsewhere(found.red_only, "Tests que prueba un solo valor"))
        if found.unchecked:
            lines.append(_elsewhere(found.unchecked, "Tests aceptados sin comprobar"))
        return lines + [
            f"- **{sid}**: falla igual que en el rojo con cualquier valor{self.entry_note(sid)}"
            for sid in found.same
        ]

    def entry_note(self, sid: str) -> str:
        """Where a listed test goes in, after its line; nothing without entry points."""
        told = self.journal.scenarios().get(sid)
        if told is None:
            return ""
        if told.entered:
            return f"; entra por {_ticked(told.entered)}"
        named = dict.fromkeys(entry for step in told.steps for entry in step.entries)
        if named:
            return f"; nombra {_ticked(named)}, y no se le vio entrar"
        return "; no nombra ningún punto de entrada ni se le vio entrar por uno"


_UNMOVED_NOTE = (
    "*Ningún valor puesto en lugar de los stubs cambió cómo falla su test, o el driver no creó "
    "stubs y no hubo valor que poner: que falle en el rojo es lo único que dice que el test mira "
    "lo que hace el código. Es normal en un escenario de rechazo o sobre código que ya existía; en "
    "los demás, lee el test antes de fiarte de su verde.*"
)


def _elsewhere(ids: Sequence[str], title: str) -> str:
    return f"- En «{title}»: {len(ids)} ({', '.join(ids)})"


def _asserted_before(scenarios: object) -> set[str]:
    """The greens of earlier commits a person asserted, as `spec.loaded` tells them."""
    found = scenarios if isinstance(scenarios, list) else []
    return {
        str(scenario.get("id"))
        for scenario in found
        if isinstance(scenario, Mapping)
        and isinstance(green := scenario.get("green"), Mapping)
        and green.get("asserted_by")
    }


def _summary(naming: Mapping[str, ScenarioTold], unnamed: int) -> str:
    outcomes = (told.outcome for told in naming.values())
    counts = Counter("entra" if found == "entra_antes" else found for found in outcomes)
    parts = [
        f"{counts[outcome]} {one if counts[outcome] == 1 else many}"
        for outcome, (one, many) in _COUNTED.items()
        if counts[outcome]
    ]
    total = len(naming)
    named = "1 escenario nombra" if total == 1 else f"{total} escenarios nombran"
    rest = f" Otros {unnamed} no nombran ninguno." if unnamed > 1 else ""
    rest = " Otro no nombra ninguno." if unnamed == 1 else rest
    return f"{named} un punto de entrada: {', '.join(parts)}.{rest}"


def _rows(sid: str, told: ScenarioTold) -> list[str]:
    if not told.steps:
        return [f"| {sid} | - | - | {_FINDINGS[told.outcome]} | - | - |"]
    return [
        f"| {sid} | {_place(step)} | {_ticked(step.entries)} | {_finding_text(step)} "
        f"| {_ticked(step.entered) or '-'} | {_OBSERVED[step.observed]} |"
        for step in told.steps
    ]


def _place(step: StepTold) -> str:
    return f"{_KEYWORDS.get(step.kind, step.kind)}, línea {step.line}"


def _finding_text(step: StepTold) -> str:
    if step.finding == "entra_antes":
        text = f"entró antes, en la línea {step.read_from}"
    else:
        text = _FINDINGS.get(step.finding, step.finding)
    if step.outside and step.inside:
        return f"{text}; {_ticked(step.outside)} corre fuera del proceso"
    return text


def _waits(told: ScenarioTold) -> bool:
    return told.listed == "sin_medir" or any(step.untold for step in told.steps)


def _step_unproved(step: StepTold, late: str | None) -> list[str]:
    """What a step leaves unproved, each reason a clause; `late` None leaves out what the
    profile can't see."""
    where = f"el paso de la línea {step.line}"
    told = []
    if step.outside:
        run = "corre" if len(step.outside) == 1 else "corren"
        told.append(
            f"{where} nombra {_ticked(step.outside)}, que {run} fuera del proceso: su test no lo "
            "prueba"
        )
    if step.finding == "por_debajo":
        told.append(f"{where} no entra por {_ticked(step.inside, ' ni por ')}")
    elif step.untold and late is not None:
        told.append(f"{where}, que nombra {_ticked(step.inside)}, sigue sin observar: {late}")
    return told


_PIECES = {
    "demostrado": "la base lo usa: sin él falla ({cases})",
    "pasa_sin": "sin demostrar: la base pasa igual sin él",
    "se_salta": "sin demostrar: sin él, los tests de la base se saltan en vez de fallar",
    "no_dijo_nada": "sin demostrar: sin él, la base no dejó un informe que leer",
    "no_retirable": "sin demostrar: no declara variables y no se le puede quitar a la base",
    "sin_usar": "sin demostrar: la aceptación lo necesita y la base no",
    "aceptado": "sin cubrir, y `lictor.json` lo acepta: {why}",
}


# Why a run has no base, as `run.started` says it.
_NO_BASE = {
    "sin_declarar": "- *Sin base de pruebas: `lictor.json` no declara ninguna.*",
    "sin_comprobar": (
        "- *Sin medir: la base de pruebas que declara `lictor.json` no se pudo probar al empezar "
        "el run; `lictor doctor` dice por qué.*"
    ),
}
_NO_BASE_TOLD = (
    "- *Sin medir: el arranque de este run no probó ninguna base de pruebas; `lictor doctor` dice "
    "por qué.*"
)


def base_lines(base: Mapping[str, object] | None, missing: str = "") -> list[str]:
    """What the base proved of each service at the start of the run and what it cost, or why
    there is none."""
    if base is None:
        return [_NO_BASE.get(missing, _NO_BASE_TOLD)]
    pieces = base.get("pieces")
    whys = _whys(base.get("uncovered"))
    lines = [
        f"- **{piece}**: {_piece_text(raw, whys.get(str(piece), 'sin motivo'))}."
        for piece, raw in (pieces if isinstance(pieces, Mapping) else {}).items()
        if isinstance(raw, Mapping)
    ]
    if not lines:
        return [
            "- *La base no necesita ningún servicio: no hay ninguno que quitarle para demostrar "
            "que lo usa.*"
        ]
    runs, took = base.get("runs"), base.get("duration_ms")
    if isinstance(runs, int) and isinstance(took, int):
        lines.append(f"- *Al empezar el run: {cost(runs, took)}.*")
    return lines


def _base_entered(raw: object) -> tuple[str, ...]:
    seen = raw.get("seen") if isinstance(raw, Mapping) else None
    return seen_by_base(seen) if isinstance(seen, Mapping) else ()


def _piece_text(raw: Mapping[str, object], why: str) -> str:
    outcome = str(raw.get("outcome"))
    text = _PIECES.get(outcome, outcome).format(
        cases=some_cases(_strings(raw.get("cases"))), why=why
    )
    group = _strings(raw.get("group"))
    return f"{text}; se quitaron juntos {_ticked(group, ' y ')}" if group else text


def _whys(uncovered: object) -> dict[str, str]:
    """Why the person left each piece out of the base."""
    left = uncovered if isinstance(uncovered, list) else []
    return {
        str(one.get("piece")): _one_line(str(one.get("why"))).rstrip(".")
        for one in left
        if isinstance(one, Mapping)
    }


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _strings(value: object) -> list[str]:
    return [str(item) for item in value] if isinstance(value, list) else []


def _ticked(names: Iterable[str], between: str = ", ") -> str:
    return between.join(f"`{name}`" for name in names)
