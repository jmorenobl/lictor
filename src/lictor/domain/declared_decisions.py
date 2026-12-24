"""What an agent decided where the specification is silent, as `LICTOR: DECIDED` declares it.

The line carries `{"decisions": [{"what": "…", "where": "<path>"}]}` (0.39.0, amendment of
ADR-0004). The implementer and the driver may end with it; Lictor reads its shape, never the
sense of the words, and only carries it to a person: no route, verdict, gate or count of attempts
reads it, no later prompt holds it and no commit message does, since an agent's text there could
forge a trailer. It never replaces a conflict: `LICTOR: SPEC_CONFLICT` is read on its own.

`AcceptedDecisions` folds the journal into the decisions that stand: those of the last call before
a scenario's green or the driver's seal, and those of the attempts it repaired, whose code it kept.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final

from lictor.domain.green_origin import GreenOrigin
from lictor.domain.marked_line import json_object, marked_text
from lictor.domain.model import AgentRole, DecidedDeclaration, Decision, Event

DECIDED_MARK: Final[str] = "LICTOR: DECIDED"
MAX_DECISIONS: Final[int] = 5
WHAT_CHARS: Final[int] = 300
WHERE_CHARS: Final[int] = 200
# The roles that decide behaviour: a refactor and the consolidation change none.
_DECIDING_ROLES: Final[frozenset[AgentRole]] = frozenset({"implement", "driver"})


def decisions_in(answer: str) -> DecidedDeclaration | None:
    """The last `LICTOR: DECIDED` line of an answer, within its limits; None without one."""
    text = marked_text(answer, DECIDED_MARK)
    if text is None:
        return None
    raw = json_object(text) or {}
    return _declaration(raw.get("decisions"))


def _declaration(raw: object) -> DecidedDeclaration:
    """The first decisions of a list; what isn't one is dropped alone and noted as malformed."""
    if not isinstance(raw, list):
        return DecidedDeclaration(malformed=True)
    read = [_decision(item) for item in raw]
    found = tuple(decision for decision in read if decision is not None)
    return DecidedDeclaration(found[:MAX_DECISIONS], malformed=len(found) < len(read))


def _decision(raw: object) -> Decision | None:
    if not isinstance(raw, Mapping):
        return None
    what = raw.get("what")
    said = _one_line(what)[:WHAT_CHARS] if isinstance(what, str) else ""
    return Decision(said, _relative_path(raw.get("where"))) if said else None


def _one_line(text: str) -> str:
    """The text in one line, without control characters nor half a surrogate pair."""
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())


def _relative_path(raw: object) -> str:
    """A relative path that stays inside the project, or "": a bad one never drops its decision."""
    path = raw.strip() if isinstance(raw, str) else ""
    if not path.isprintable() or len(path) > WHERE_CHARS or path.startswith("/"):
        return ""
    return "" if ".." in path.split("/") else path


def decisions_data(role: AgentRole, declared: DecidedDeclaration | None) -> dict[str, object]:
    """What `agent.finished` adds of a call's decisions: nothing without them, nor for a role
    that decides no behaviour."""
    if declared is None or role not in _DECIDING_ROLES:
        return {}
    data: dict[str, object] = {}
    if declared.decisions:
        data["decisions"] = [_record(decision) for decision in declared.decisions]
    if declared.malformed:
        data["decisions_malformed"] = True
    return data


def _record(decision: Decision) -> dict[str, str]:
    where = {"where": decision.where} if decision.where else {}
    return {"what": decision.what, **where}


def decisions_from_record(raw: object) -> tuple[Decision, ...]:
    """The decisions an event kept, read within the same limits as an answer's."""
    return _declaration(raw).decisions


@dataclass(frozen=True)
class CallDecisions:
    """What a call decided, and what it found decided in the tree it repaired."""

    own: tuple[Decision, ...] = ()
    # Those of the attempts its copy started from, oldest first, that it didn't repeat. Whether
    # the repair undid one can't be known without reading its sense: it is said, never guessed.
    inherited: tuple[Decision, ...] = ()

    def handed_on(self) -> tuple[Decision, ...]:
        """All of them, for the call that repairs this one's attempt."""
        return (*self.inherited, *self.own)


@dataclass
class AcceptedDecisions:
    """The decisions that stand in a run, gathered event by event.

    The last call before a green or a seal is the one it comes from, whatever its signal: one that
    declared a conflict may end green too. Its attempt tells nothing, since numbers repeat.
    A call whose `agent.started` says what it `repairs` inherits from the attempt whose tree it
    starts `from`; one that starts from HEAD inherits nothing, as that code isn't there. Two calls
    in a row from the same tree inherit the same: the first spent no attempt and left none.
    """

    driver: CallDecisions = CallDecisions()
    scenarios: dict[str, CallDecisions] = field(default_factory=dict)
    # The scenarios the implementation of each one turned green too.
    along: dict[str, list[str]] = field(default_factory=dict)
    # The last call of each run and scenario (None: the driver), until its green or its seal.
    _last: dict[tuple[str | None, str | None], CallDecisions] = field(default_factory=dict)
    # The tree each call in progress started from, when it repairs one.
    _bases: dict[tuple[str | None, str | None], object] = field(default_factory=dict)
    # What the call in progress of each inherits. It outlives the call: the report reads several
    # `agent.started` of one attempt as one, before the first of its calls.
    _inherited: dict[tuple[str | None, str | None], tuple[Decision, ...]] = field(
        default_factory=dict
    )

    def observe(self, event: Event) -> None:
        if event.type == "lictor.agent.started.v1":
            self._started(event)
        elif event.type == "lictor.agent.finished.v1":
            self._finished(event)
        elif event.type == "lictor.driver.sealed.v1":
            self.driver = self._take(event, self.driver)
        elif event.type == "lictor.scenario.green.v1" and event.scenarioid:
            self._green(event.scenarioid, event)

    def _started(self, event: Event) -> None:
        if event.data.get("role") in _DECIDING_ROLES:
            key = (event.runid, event.scenarioid)
            base = event.data.get("from") if isinstance(event.data.get("repairs"), int) else None
            if base is None:
                self._inherited[key] = ()
            elif base != self._bases.get(key):
                self._inherited[key] = self._last.get(key, CallDecisions()).handed_on()
            # The same base again: the call before left no tree, and this one inherits what it did.
            self._bases[key] = base

    def _finished(self, event: Event) -> None:
        if event.data.get("role") in _DECIDING_ROLES:
            key = (event.runid, event.scenarioid)
            own = decisions_from_record(event.data.get("decisions"))
            inherited = tuple(d for d in self._inherited.get(key, ()) if d not in own)
            self._last[key] = CallDecisions(own, inherited)

    def _take(self, event: Event, kept: CallDecisions) -> CallDecisions:
        """The decisions of the call a seal or a green comes from; without one since the last,
        as for HEAD's driver judged before any call, those `kept`."""
        return self._last.pop((event.runid, event.scenarioid), kept)

    def _green(self, sid: str, event: Event) -> None:
        origin = GreenOrigin.of(event.data.get("origin"))
        if origin is not None and origin.kind == "implementation":
            self.along.setdefault(origin.scenario, []).append(sid)
        found = self._take(event, self.scenarios.get(sid, CallDecisions()))
        if not event.data.get("collateral"):
            self.scenarios[sid] = found

    def count(self) -> int:
        return sum(len(call.handed_on()) for call in (self.driver, *self.scenarios.values()))

    def finished_lines(self) -> Sequence[str]:
        """What the terminal says at the run's end: how many there are, and where to read them."""
        count = self.count()
        if not count:
            return ()
        told = "1 decisión" if count == 1 else f"{count} decisiones"
        return (f"El agente declaró {told} donde la especificación calla; detalle en report.md.",)
