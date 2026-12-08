"""What an agent declares when it ends with `LICTOR: SPEC_CONFLICT`, and what that means.

The line carries a JSON object with three fields an agent fills in (0.31.0): `scenarios`, the IDs
it says clash; `rules`, the rules that can't both be met (S37); and `driver`, the paths of the
sealed driver it says stop it. Lictor reads the shape, never the sense of the words: a line
without that object, or one with every field empty, declares nothing Lictor can name.

Whether a declaration stops a role is decided here, by its class:
- the driver stops for a pending scenario it names, for rules, or for a path of the driver; one
  naming only greens (`no_id`), with nothing in it (`empty`) or without the shape (`unformed`) is
  judged as any other attempt, and only ever told (N1, N2);
- the implementer and the refactor stop for anything but `empty`, which for them is a declaration
  with its three lists and its reason empty. Their scenario is implicit: one naming other
  scenarios, or giving only a reason, is a conflict about their own (`scenarios`), and what
  blamed the sealed driver before the shape existed still stops. A path of the driver comes
  first for them (`driver`, 0.33.0): naming their own scenario too, it is the sealed driver
  they say stops them, and only a person may change it.

Every declaration but an empty one is told: in the journal, in `report.md` and, for a driver
that was sealed with it, in the line every exit ends with.
"""

import json
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal

from lictor.domain.errors import ExitCode
from lictor.domain.model import AgentRole, ConflictDeclaration
from lictor.domain.rules import path_within

CONFLICT_MARK = "LICTOR: SPEC_CONFLICT"
SPEC_CONFLICT_EXIT = int(ExitCode.SPEC_CONFLICT)

ConflictKind = Literal["scenarios", "driver", "rules", "no_id", "empty", "unformed"]
_KINDS: Mapping[str, ConflictKind] = {
    kind: kind for kind in ("scenarios", "driver", "rules", "no_id", "empty", "unformed")
}
# What stops a fresh driver: something it names that Lictor can check, or the rules (S37).
_DRIVER_STOPS: frozenset[ConflictKind] = frozenset({"scenarios", "driver", "rules"})
_FIELDS = ("scenarios", "rules", "driver")
_MAX_QUOTED = 300  # characters of a line without the shape, as the final line quotes it


@dataclass(frozen=True)
class DeclaredConflict:
    """A declaration judged against the run: its class, what it names, and whether it stops."""

    declaration: ConflictDeclaration
    kind: ConflictKind
    stops: bool
    pending_ids: tuple[str, ...] = ()  # the pending scenarios it names
    other_ids: tuple[str, ...] = ()  # the scenarios it names that aren't pending
    driver_paths: tuple[str, ...] = ()  # the paths it names that are the driver's (N12)

    @property
    def visible(self) -> bool:
        """Whether it is told: an empty one declares nothing (N2)."""
        return self.kind != "empty"


def _unique(values: Sequence[str]) -> tuple[str, ...]:
    """The non-blank values, stripped, once each, in their order."""
    found: list[str] = []
    for value in values:
        cleaned = value.strip()
        if cleaned and cleaned not in found:
            found.append(cleaned)
    return tuple(found)


def _strings(raw: object) -> tuple[str, ...] | None:
    """A list of strings as a tuple; None if it is anything else. A missing field is empty."""
    if raw is None:
        return ()
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        return None
    return _unique(raw)


def _declared(raw: Mapping[str, object], text: str, readable: bool) -> ConflictDeclaration | None:
    """The declaration a mapping holds: its three lists and its reason; None if one isn't."""
    scenarios, rules, driver = (_strings(raw.get(name)) for name in _FIELDS)
    reason = raw.get("reason", "")
    if scenarios is None or rules is None or driver is None or not isinstance(reason, str):
        return None
    return ConflictDeclaration(text, readable, scenarios, rules, driver, reason.strip())


def _unquoted(text: str) -> str:
    """The text without the backticks that wrap it, if they do."""
    if len(text) > 1 and text.startswith("`") and text.endswith("`"):
        return text.strip("`").strip()
    return text


def read_declaration(text: str) -> ConflictDeclaration:
    """Read what follows the mark: the JSON object, maybe wrapped in backticks, or nothing."""
    written = text.strip()
    try:
        raw = json.loads(_unquoted(written))
    except ValueError:
        raw = None
    found = _declared(raw, written, True) if isinstance(raw, dict) else None
    return found if found is not None else ConflictDeclaration(written, readable=False)


def declaration_in(answer: str) -> ConflictDeclaration | None:
    """The last declaration of an agent's answer, from a line that starts with the mark."""
    found: ConflictDeclaration | None = None
    for line in answer.splitlines():
        stripped = line.strip().strip("`").strip()
        if stripped.startswith(CONFLICT_MARK):
            found = read_declaration(stripped[len(CONFLICT_MARK) :])
    return found


def _checked_kind(
    declaration: ConflictDeclaration,
    pending: Collection[str],
    driver_roots: Sequence[str],
    *,
    own: bool,
) -> ConflictKind | None:
    """What it names that Lictor can check: a pending scenario, a path of the driver, or rules.

    For a role whose scenario is implicit, a path of the driver comes first (S68, 0.33.0).
    """
    blames_driver = any(_in_driver(path, driver_roots) for path in declaration.driver)
    if own and blames_driver:
        return "driver"
    if any(sid in pending for sid in declaration.scenarios):
        return "scenarios"
    if blames_driver:
        return "driver"
    return "rules" if declaration.rules else None


def _kind(
    declaration: ConflictDeclaration,
    pending: Collection[str],
    driver_roots: Sequence[str],
    *,
    own: bool,
) -> ConflictKind:
    """Its class by its shape; `own` for a role whose scenario is implicit in what it declares."""
    if not declaration.readable:
        return "unformed"
    checked = _checked_kind(declaration, pending, driver_roots, own=own)
    if checked is not None:
        return checked
    named = bool(declaration.scenarios or declaration.driver)
    if not own:
        return "no_id" if named else "empty"
    # Naming others, or only saying why, is a conflict about its own scenario (0.30.0 stopped too).
    return "scenarios" if named or declaration.reason else "empty"


def _in_driver(path: str, roots: Sequence[str]) -> bool:
    """A relative path inside the driver's paths, by its prefix; it needn't exist in HEAD."""
    if not path or path.startswith("/") or ".." in path.split("/"):
        return False
    return bool(roots) and path_within(path, roots)


def judge_declaration(
    declaration: ConflictDeclaration,
    *,
    role: AgentRole,
    pending: Collection[str],
    driver_roots: Sequence[str],
) -> DeclaredConflict:
    """Judge a declaration by its class, and by its role whether it stops.

    `pending` are the IDs a driver's conflict may name: the scenarios not green, new and
    reopened; for the implementer and the refactor, their own scenario, which a conflict about
    it names whether it wrote it or not.
    """
    own = role != "driver"
    kind = _kind(declaration, pending, driver_roots, own=own)
    named = tuple(sid for sid in declaration.scenarios if sid in pending)
    return DeclaredConflict(
        declaration,
        kind,
        kind != "empty" if own else kind in _DRIVER_STOPS,
        pending_ids=tuple(pending) if own and kind == "scenarios" else named,
        other_ids=tuple(sid for sid in declaration.scenarios if sid not in pending),
        driver_paths=tuple(path for path in declaration.driver if _in_driver(path, driver_roots)),
    )


def judged_answer(
    declaration: ConflictDeclaration | None,
    *,
    role: AgentRole,
    pending: Collection[str],
    driver_roots: Sequence[str],
) -> DeclaredConflict | None:
    """The call's declaration judged, or None if its answer declared nothing."""
    if declaration is None:
        return None
    return judge_declaration(declaration, role=role, pending=pending, driver_roots=driver_roots)


def conflict_data(conflict: DeclaredConflict | None) -> dict[str, object]:
    """What `agent.finished` adds of a call's declaration: nothing without one."""
    return {"conflict": conflict_record(conflict)} if conflict is not None else {}


def _ids(values: Sequence[str]) -> str:
    return ", ".join(values)


def _quoted(text: str, limit: int | None) -> str:
    cut = text if limit is None or len(text) <= limit else f"{text[:limit].rstrip()}…"
    return f"«{cut}»"


def _subject(conflict: DeclaredConflict, limit: int | None) -> str:
    declaration = conflict.declaration
    if conflict.kind == "scenarios":
        others = f" (con {_ids(conflict.other_ids)})" if conflict.other_ids else ""
        return f"en {_ids(conflict.pending_ids) or 'su escenario'}{others}"
    if conflict.kind == "driver":
        return f"con el driver sellado ({_ids(conflict.driver_paths)})"
    if conflict.kind == "rules":
        return f"entre reglas ({'; '.join(declaration.rules)})"
    if conflict.kind == "no_id":
        named = _ids(declaration.scenarios + declaration.driver)
        path = " ni una ruta del driver" if declaration.driver else ""
        return f"sin un escenario pendiente{path} (nombra {named})"
    if conflict.kind == "empty":
        return "sin nada que declarar"
    return f"sin la forma pedida: {_quoted(declaration.text, limit)}"


def driver_declared_text(sid: str, conflict: DeclaredConflict) -> str:
    """The quarantine of an implementer that says the sealed driver stops it (S68, 0.33.0).

    Neither the agent nor Lictor may change the sealed driver: a person does, in this order.
    """
    declaration = conflict.declaration
    paths = ", ".join(f"`{path}`" for path in conflict.driver_paths)
    outside = [path for path in declaration.driver if path not in conflict.driver_paths]
    also = f" (nombra además {', '.join(f'`{p}`' for p in outside)}, fuera del driver)"
    reason = f"; `{declaration.reason}`" if declaration.reason else ""
    return (
        f"el agente dice que el driver sellado le impide cumplir {sid}: {paths}"
        f"{also if outside else ''}{reason}.\n{DRIVER_DECLARED_REMEDY}"
    )


# What a person does when the implementer blames the sealed driver: nobody else may change it.
DRIVER_DECLARED_REMEDY = (
    "Para seguir: 1. integra la rama del run; 2. corrige el driver en el checkout sin tocar el "
    "escenario; 3. lanza `lictor run --new`."
)


def conflict_subject(conflict: DeclaredConflict) -> str:
    """What the conflict is about, in a few words for a line: «en RIT-003 (con CON-006)»."""
    return _subject(conflict, _MAX_QUOTED)


def conflict_text(conflict: DeclaredConflict) -> str:
    """The conflict with its reason, as the agent gave it, whole: the evidence of what it said."""
    reason = conflict.declaration.reason
    subject = _subject(conflict, None)
    return f"{subject}: {reason}" if reason else subject


def sealed_conflict_note(
    conflict: DeclaredConflict, decided: str | None = None, held: Sequence[str] = ()
) -> str:
    """What the line a run ends with says of a driver sealed with a conflict it declared (N1).

    Any exit after the seal says it, a pause too, where what it names may not be green yet;
    `decided` is the person's decision on it, when it paused for one (0.32.0), and `held` what
    it held: those weren't implemented, so only the rest it names is to be checked.
    """
    after = f"; {decided}" if decided else ""
    check = _what_to_check(conflict, held)
    return (
        f"El driver declaró un conflicto {conflict_subject(conflict)} y se selló igual{after}: "
        f"{check}. Detalle en .lictor/report.md"
    )


def _what_to_check(conflict: DeclaredConflict, held: Sequence[str]) -> str:
    """What a person checks before integrating: what the conflict names, but what was held."""
    if conflict.kind != "scenarios":
        return "compruébalo antes de integrar"
    if not held:
        return "comprueba esos escenarios antes de integrar"
    rest = [sid for sid in (*conflict.pending_ids, *conflict.other_ids) if sid not in held]
    if not rest:
        return "nada de lo que nombra se ha implementado en este run"
    return f"comprueba {_ids(rest)} antes de integrar"


def conflict_owners(owners: Sequence[str], sealed: object) -> tuple[str, ...]:
    """The owners of rewritten code that the sealed conflict named, its pending side or the
    other, whatever a person decided on it (0.32.0).

    Only the last commit that wrote each line counts: its absence doesn't rule the crossing out.
    """
    conflict = conflict_from_record(sealed)
    if conflict is None:
        return ()
    named = {*conflict.pending_ids, *conflict.other_ids}
    return tuple(sid for sid in owners if sid in named)


def with_sealed_conflict(reason: str, record: object) -> str:
    """The reason of any exit after the seal, with the note of the conflict the driver declared.

    Every exit goes through it, the graph's and the pauses' alike, and it adds the note once.
    """
    conflict = conflict_from_record(record)
    if conflict is None or not conflict.visible:
        return reason
    note = sealed_conflict_note(conflict)
    if note in reason:
        return reason
    return f"{reason.rstrip()}\n{note}" if reason.strip() else note


def rejection_note(conflict: DeclaredConflict | None) -> str | None:
    """What a rejected driver attempt adds of a conflict that didn't stop it, if it declared one."""
    if conflict is None or conflict.stops or not conflict.visible:
        return None
    return f"declaró un conflicto {conflict_subject(conflict)}"


# Why a driver's line didn't count, for the attempt after it: a real conflict written the same way
# again would be rejected again (M4 of the code review).
_UNCOUNTED: Mapping[ConflictKind, str] = {
    "no_id": "no nombra un escenario pendiente, ni una ruta del driver, ni reglas",
    "unformed": (
        "no lleva en la misma línea un objeto JSON con `scenarios`, `rules`, `driver` y `reason`"
    ),
}


def uncounted_note(conflict: DeclaredConflict | None) -> str | None:
    """What the driver's next attempt hears of a declaration that didn't count, if it made one."""
    why = _UNCOUNTED.get(conflict.kind) if conflict is not None and not conflict.stops else None
    if why is None:
        return None
    return (
        f"Tu línea `{CONFLICT_MARK}` no cuenta como conflicto: {why}. Si hay un conflicto, "
        "declara con esa forma; si no lo hay, no escribas la línea."
    )


def conflict_record(conflict: DeclaredConflict) -> dict[str, object]:
    """The conflict as the journal and the graph's state keep it."""
    declaration = conflict.declaration
    return {
        "kind": conflict.kind,
        "stops": conflict.stops,
        "scenarios": list(declaration.scenarios),
        "pending": list(conflict.pending_ids),
        "rules": list(declaration.rules),
        "driver": list(declaration.driver),
        "driver_paths": list(conflict.driver_paths),
        "reason": declaration.reason,
        "text": declaration.text,
    }


def state_record(conflict: DeclaredConflict | None) -> dict[str, object] | None:
    """The call's conflict as the graph's state keeps it: None clears the last call's."""
    return conflict_record(conflict) if conflict is not None else None


def conflict_from_record(raw: object) -> DeclaredConflict | None:
    """The conflict a record kept; None without one or if it can't be read."""
    if not isinstance(raw, Mapping):
        return None
    found = _KINDS.get(str(raw.get("kind")))
    stops, text, pending = raw.get("stops"), raw.get("text", ""), _strings(raw.get("pending"))
    if found is None or not isinstance(stops, bool) or not isinstance(text, str) or pending is None:
        return None
    driver_paths = _strings(raw.get("driver_paths"))
    if driver_paths is None:
        return None
    declaration = _declared(raw, text, found != "unformed")
    if declaration is None:
        return None
    return DeclaredConflict(
        declaration,
        found,
        stops,
        pending_ids=pending,
        other_ids=tuple(sid for sid in declaration.scenarios if sid not in pending),
        driver_paths=driver_paths,
    )


_ROLE_NAMES: Mapping[str, str] = {"implement": "agente", "refactor": "refactor"}
# What the terminal says after the subject, by the role and whether the conflict stops it.
_FINISHED_TAIL: Mapping[tuple[str, bool], str] = {
    ("driver", True): "; su intento se comprueba igualmente.",
    ("driver", False): ", que no para la ejecución; su intento se comprueba como cualquier otro.",
    ("implement", True): "; su intento se verifica igualmente y, si pasa, queda en verde.",
    ("refactor", True): ", que no para el refactor: lo que cambió se verifica como siempre.",
}


def finished_line(owner: str, role: str, record: object) -> str | None:
    """What the terminal says of a call that declared a conflict, by its role and its class."""
    conflict = conflict_from_record(record)
    if conflict is None or not conflict.visible:
        return None
    who = "declara" if role == "driver" else f"el {_ROLE_NAMES.get(role, 'agente')} declara"
    tail = _FINISHED_TAIL.get((role, conflict.stops), ".")
    return f"{owner}: {who} un conflicto {conflict_subject(conflict)}{tail}"


def sealed_line(record: object) -> str | None:
    """What the terminal warns of a driver sealed with a conflict it declared (N1)."""
    conflict = conflict_from_record(record)
    if conflict is None or not conflict.visible:
        return None
    return f"⚠ driver: sellado con un conflicto declarado {conflict_subject(conflict)}."


_KIND_WORDS: Mapping[ConflictKind, str] = {
    "scenarios": "escenarios",
    "driver": "driver sellado",
    "rules": "reglas",
    "no_id": "sin un ID válido",
    "empty": "vacía, no cuenta",
    "unformed": "sin la forma pedida",
}
# The fate a declaration's scenario got when a later green's code took it out of quarantine (S70).
_RELEASED_FATE = "cuarentena, de la que salió en verde con el código de un commit posterior"


def _kind_words(conflict: DeclaredConflict) -> str:
    """Its class in the report, saying when it stopped nothing: a driver's that Lictor can't
    check. The refactor's says so in its fate."""
    words = _KIND_WORDS[conflict.kind]
    return words if conflict.stops or conflict.kind == "empty" else f"{words}, no para"


@dataclass
class _Declared:
    owner: str
    role: str
    attempt: int
    conflict: DeclaredConflict
    fate: str = ""


@dataclass
class DeclaredConflicts:
    """Every conflict a run's calls declared, and what became of each, as `report.md` tells it.

    The fate comes from the events after the call: the driver's attempt sealed, rejected or
    stopping the run with 11; the implementer's scenario green or in quarantine.
    """

    _entries: list[_Declared] = field(default_factory=list)
    _sealed: DeclaredConflict | None = None
    _driver_attempt: int = 0  # the driver's last call: the attempt a seal belongs to
    decision: str = ""  # what the person decided on the sealed conflict, if it paused (0.32.0)

    def finished(self, owner: str | None, role: str, attempt: object, record: object) -> None:
        """Note a finished call, and its declaration if it made one."""
        number = attempt if isinstance(attempt, int) else 0
        if role == "driver":
            self._driver_attempt = number
        conflict = conflict_from_record(record)
        if conflict is not None:
            # The refactor's declaration stops nothing (`settled_without_verifying`).
            fate = "no para el refactor" if role == "refactor" else ""
            self._entries.append(_Declared(owner or "driver", role, number, conflict, fate))

    def _settle(self, fate: str, attempt: int) -> None:
        """Give its fate to the undecided declaration of that attempt of the driver."""
        for entry in self._entries:
            if entry.role == "driver" and entry.attempt == attempt and not entry.fate:
                entry.fate = fate

    def sealed(self, record: object) -> None:
        self._sealed = conflict_from_record(record)
        self._settle("sellado igual", self._driver_attempt)

    def rejected(self, attempt: object) -> None:
        if isinstance(attempt, int):
            self._settle("intento rechazado", attempt)

    def paused(self) -> None:
        """The run paused after the seal for the conflict (0.32.0): a person decides."""
        self._settle_sealed("sellado; pausa con 11 para que decida una persona")

    def decided(self, clause: str) -> None:
        """A person decided on the sealed conflict, «decidió seguir» or «retuvo X»: its fate
        says what (0.32.0)."""
        self.decision = clause
        self._settle_sealed(f"sellado; la persona {clause}")

    def _settle_sealed(self, fate: str) -> None:
        for entry in self._entries:
            sealed = entry.role == "driver" and entry.fate.startswith("sellado")
            if sealed and entry.attempt == self._driver_attempt:
                entry.fate = fate

    def stopped(self, exit_code: object) -> None:
        """A run that ends with 11 by the driver's conflict: its last attempt, rejected, stopped
        it. One sealed before, or an implementer's conflict, keeps its fate."""
        if exit_code != SPEC_CONFLICT_EXIT:
            return
        for entry in self._entries:
            last = entry.role == "driver" and entry.attempt == self._driver_attempt
            if last and entry.conflict.stops and entry.fate in ("", "intento rechazado"):
                entry.fate = "paró la ejecución con 11"

    def scenario(self, sid: str | None, fate: str) -> None:
        """A scenario that ended green or in quarantine: so did every attempt that declared.

        A green after its quarantine left it (S70): the conflict was refuted, and both are told.
        """
        for entry in self._entries:
            if entry.owner != sid or entry.role == "driver":
                continue
            if not entry.fate:
                entry.fate = fate
            elif entry.fate == "cuarentena" and fate == "verde":
                entry.fate = _RELEASED_FATE

    def marked(self, sid: str) -> bool:
        """Whether a green is one the sealed driver named as the pending side of its conflict."""
        return self._sealed is not None and sid in self._sealed.pending_ids

    def summary_lines(self) -> list[str]:
        """The line of «Resumen»: the conflict the driver was sealed with, if it is told."""
        if self._sealed is None or not self._sealed.visible:
            return []
        lines = [f"- **Conflicto del driver**: {conflict_text(self._sealed)}; se selló igual"]
        if self.decision:
            lines.append(f"- **Decisión de la persona**: {self.decision}")
        return lines

    def section_lines(self) -> list[str]:
        """«Conflictos declarados»: each declaration, its class, what it names and its fate."""
        return [
            f"- **{entry.owner}**, intento {entry.attempt} ({_kind_words(entry.conflict)}): "
            f"conflicto {conflict_text(entry.conflict)}. Destino: {entry.fate or 'sin decidir'}."
            for entry in self._entries
        ]
