"""What a run has done so far, folded from its journal.

The same fold gives the lines `lictor run` prints as it works (F10) and the counts `lictor status`
shows (F11), so both say the same thing: what the journal recorded, never a guess.
"""

import re
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from lictor.domain.assertion import (
    ASSERTION_DECIDED,
    AWAITING_ASSERTION,
    SCENARIO_ASSERTED,
    AssertionDecision,
    asserted_how,
    unattended_line,
    unattended_start,
    waiting_tests,
)
from lictor.domain.assertion import decided_line as assertion_decided_line
from lictor.domain.assertion import paused_line as assertion_paused_line
from lictor.domain.attempt_repair import RepairsTold
from lictor.domain.basic_stub_proof import seal_warning
from lictor.domain.blind_spots import blind_spot_lines
from lictor.domain.conflict_pause import (
    CONFLICT_DECIDED,
    SEALED_CONFLICT,
    awaiting_decision,
    decided_line,
    paused_line,
)
from lictor.domain.consolidation import (
    CONSOLIDATED,
    CONSOLIDATION,
    closed_text,
    outcome_text,
    stop_text,
    told_record,
)
from lictor.domain.controls import ACCEPTANCE_ID
from lictor.domain.declared_conflict import (
    conflict_from_record,
    conflict_subject,
    finished_line,
    sealed_line,
)
from lictor.domain.declared_decisions import AcceptedDecisions
from lictor.domain.driver_measures import (
    PROBE_BATCHES,
    PROBE_CROWDED,
    crowded_from_record,
    crowded_text,
    measures_from_record,
)
from lictor.domain.driver_rejections import HEAD_ATTEMPT, HEAD_DRIVER, attempt_name
from lictor.domain.entry_journal import EntryJournal
from lictor.domain.entry_texts import RUN_ENTRIES, end_lines, sealed_lines
from lictor.domain.excluded import ExclusionReason, excluded_for
from lictor.domain.external_service import EXTERNAL_SERVICE, silent_line
from lictor.domain.green_origin import BEFORE_RUN, BEFORE_RUN_MANY, GreenOrigin
from lictor.domain.harness_record import HarnessWatch
from lictor.domain.model import Event
from lictor.domain.model_spend import SpendByModel
from lictor.domain.open_findings import findings_of
from lictor.domain.person_tests import person_tests_line, person_tests_status
from lictor.domain.prompt_budget import PROMPT_CHECK
from lictor.domain.proof_level import (
    ENV_UNHASHED,
    ProofLevel,
    level_name,
    proof_from_record,
    status_line,
    warning_lines,
)
from lictor.domain.refactor import REFACTORED, Outside, skip_reason_of
from lictor.domain.reports import ApiBreak
from lictor.domain.results import (
    VERIFY_FINISHED,
    RecordedAcceptance,
    RecordedControl,
    RecordedExecuted,
    RecordedJudged,
    RecordedSkipped,
    acceptance_from_record,
    recorded_controls,
    recorded_duration,
    recorded_failed,
)
from lictor.domain.rewritten import Rewritten
from lictor.domain.run_standing import Resumption, resumption_lines
from lictor.domain.services import service_troubles, uses_from_record
from lictor.domain.stages import RUN_VERIFIED
from lictor.domain.start_context import StartCall, run_end_lines
from lictor.domain.unmoved_tests import UnmovedTests
from lictor.domain.verdicts import budget_seconds, over_budget

DRIVER_OWNER: Final[str] = "driver"

_STATUS_TEXT: Final[Mapping[str, str]] = {
    "green": "verde",
    "pending": "pendiente",
    "quarantined": "en cuarentena",
}
_NODE_TEXT: Final[Mapping[str, str]] = {
    "preflight": "comprobar las precondiciones",
    "load_spec": "cargar la especificación",
    "build_driver": "escribir el driver",
    "red_check": "comprobar el rojo del driver",
    "pick_next": "elegir el siguiente escenario",
    "implement": "implementar",
    "verify": "verificar",
    "commit": "confirmar el verde",
    "refactor": "refactorizar",
    "verify_refactor": "verificar el refactor",
    "commit_refactor": "confirmar el refactor",
    "consolidate": "consolidar el diseño del trabajo",
    "verify_consolidation": "verificar la consolidación",
    "commit_consolidation": "confirmar la consolidación",
    "verify_run": "comprobar los controles del final del run",
    "quarantine": "poner en cuarentena",
    "pause": "pausa",
    "assert_scenarios": "probar lo que queda por afirmar",
    "commit_assertions": "registrar la afirmación",
    "report": "escribir el informe",
}
REFACTOR_ROLE: Final[str] = "refactor"
_REFACTOR_NODES: Final[frozenset[str]] = frozenset(
    {"refactor", "verify_refactor", "commit_refactor"}
)
CONSOLIDATION_NODES: Final[frozenset[str]] = frozenset(
    {"consolidate", "verify_consolidation", "commit_consolidation"}
)
_MS_PER_S: Final[int] = 1000
_S_PER_MIN: Final[int] = 60
_MIN_PER_H: Final[int] = 60


CONSOLIDATION_OWNER: Final[str] = "consolidación"


def _owner_name(event: Event) -> str:
    """Whose an agent call or a verification is: a scenario, the driver or the consolidation."""
    if event.data.get("phase") == CONSOLIDATION:
        return CONSOLIDATION_OWNER
    return event.scenarioid or DRIVER_OWNER


def status_text(status: str) -> str:
    """A scenario's status as the person reads it."""
    return _STATUS_TEXT.get(status, status)


def node_text(node: str) -> str:
    """What a step of the graph does, instead of its name in the code."""
    return _NODE_TEXT.get(node, node)


def calls_by_role(*, driver: int, implement: int, refactor: int) -> str:
    """The calls of each role that had any, in a fixed order, so the split adds up (S24)."""
    named = (("driver", driver), ("implementación", implement), ("refactor", refactor))
    shown = ", ".join(f"{role}: {calls}" for role, calls in named if calls)
    return f" ({shown})" if shown else ""


def cost_text(usd: float, decimals: int = 2) -> str:
    """A cost in dollars with a decimal comma: `0,12 $`."""
    return f"{usd:.{decimals}f} $".replace(".", ",")


_RED_PHASE_TEXT = {
    "red": "aceptación",
    "entry": "puntos de entrada",
    "stubs": "stubs",
    "interface": "interfaz",
    "gherkin": "Gherkin",
    "controls": "controles",
}


def red_timing_text(data: Mapping[str, object]) -> str | None:
    """How long a red check took and where, from its event (F52): None if it doesn't say."""
    total = data.get("duration_ms")
    if not isinstance(total, int):
        return None
    phases = data.get("phases")
    parts: list[str] = []
    if isinstance(phases, Mapping):
        for phase, label in _RED_PHASE_TEXT.items():
            entry = phases.get(phase)
            if not isinstance(entry, Mapping):
                continue
            runs, took = entry.get("runs"), entry.get("duration_ms")
            if not isinstance(runs, int) or not isinstance(took, int):
                continue
            times = "" if runs == 1 else f" en {runs} ejecuciones"
            parts.append(f"{label} {duration_text(took)}{times}{_batch_text(entry)}")
    detail = f": {'; '.join(parts)}" if parts else ""
    return f"rojo en {duration_text(total)}{detail}"


def _batch_text(entry: Mapping[str, object]) -> str:
    """How many of a phase's runs went at once, and how many ran again alone (0.38.2)."""
    workers, repeated = entry.get("workers"), entry.get("repeated")
    if not isinstance(workers, int) or workers <= 1:
        return ""
    again = f", {repeated} repetidas solas" if isinstance(repeated, int) and repeated else ""
    return f", {workers} a la vez{again}"


def red_interference_text(data: Mapping[str, object]) -> str | None:
    """The phases whose runs side by side stepped on each other, from a red check's event: they
    ran again one at a time, and so does the rest of the invocation (0.38.2). A service that
    didn't start in one of them is named: it may be the cause (P1). None if nothing interfered."""
    phases = data.get("phases")
    if not isinstance(phases, Mapping):
        return None
    hit = [
        (label, entry)
        for phase, label in _RED_PHASE_TEXT.items()
        if isinstance(entry := phases.get(phase), Mapping) and entry.get("interfered") is True
    ]
    if not hit:
        return None
    labels = ", ".join(label for label, _ in hit)
    down = [str(entry["service_down"]) for _, entry in hit if entry.get("service_down")]
    cause = "".join(f"; el servicio '{name}' no arrancó en una de ellas" for name in down)
    return (
        f"las ejecuciones de los impostores a la vez se pisaron ({labels}){cause}: se repitieron "
        "una a una, y el resto de la invocación va en serie"
    )


def _interference_lines(data: Mapping[str, object]) -> list[str]:
    interference = red_interference_text(data)
    return [] if interference is None else [f"⚠ {interference}."]


def duration_text(ms: int) -> str:
    """A duration as a person says it: `59 s`, `2 min 5 s`, `1 h 1 min`."""
    seconds = round(ms / _MS_PER_S)
    if seconds < _S_PER_MIN:
        return f"{seconds} s"
    minutes, seconds = divmod(seconds, _S_PER_MIN)
    if minutes < _MIN_PER_H:
        return f"{minutes} min {seconds} s" if seconds else f"{minutes} min"
    hours, minutes = divmod(minutes, _MIN_PER_H)
    return f"{hours} h {minutes} min" if minutes else f"{hours} h"


def calls_text(count: int) -> str:
    """How many calls to the agent, agreeing in number."""
    return f"{count} llamada" if count == 1 else f"{count} llamadas"


def _pending_text(count: int) -> str:
    return f"{count} pendiente" if count == 1 else f"{count} pendientes"


def pending_detail(waiting: Sequence[str], declined: Collection[str]) -> str:
    """Which of the pending scenarios wait for a person's assertion, after their count: of
    `waiting`, those in `declined` and the rest.

    A scenario the driver was sealed without stays pending, as ADR-0025 says and the person is
    told: «sin probar» until the person answers, «sin afirmar» once they didn't assert it. The
    terminal, `status` and `report.md` count them among the pending, never apart (P-A5 of the
    0.33.0 pass: «1 sin probar, 0 pendientes» beside «queda pendiente»).
    """
    refused = len(set(waiting) & set(declined))
    parts = [
        f"{count} {label}"
        for count, label in ((len(waiting) - refused, "sin probar"), (refused, "sin afirmar"))
        if count
    ]
    return f" ({', '.join(parts)})" if parts else ""


def _skipped_text(sid: str, event: Event) -> str:
    """A refactor never called: nothing found on its green's lines, or nothing measuring them."""
    if skip_reason_of(event.data.get("skipped")) == "no_measures":
        return f"{sid}: refactor omitido, ningún control mide el código."
    outside = Outside.of(event.data.get("outside")).text()
    where = f" (fuera: {outside})" if outside else ""
    return f"{sid}: refactor omitido, nada que pedir en lo que cambió{where}."


@dataclass
class Spend:
    """What the agent calls of one owner, a scenario or the driver, have cost."""

    calls: int = 0
    cost_usd: float = 0.0
    agent_ms: int = 0
    verify_ms: int = 0


# How many broken names a warning of the public API names before it only counts the rest.
_API_NAMED: Final[int] = 3


def api_broken_names(controls: Iterable[RecordedControl]) -> frozenset[str]:
    """The names a passing verification left broken of the public API of its base."""
    return frozenset(b.name for b in _api_breaks(controls))


def _api_breaks(controls: Iterable[RecordedControl]) -> tuple[ApiBreak, ...]:
    for control in controls:
        if not isinstance(control, RecordedExecuted):
            continue
        judged = control.judgement
        if isinstance(judged, RecordedJudged) and judged.api is not None and judged.api.broken:
            return judged.api.broken
    return ()


def api_warning(
    controls: Iterable[RecordedControl], known: Collection[str] = frozenset()
) -> str | None:
    """What a passing verification broke of the public API of the run's base (ADR-0017), in one
    line, or None if it broke nothing the person hasn't accepted.

    `known` are the names already broken: at the run's start, against `api.base`, or by an
    earlier green of the run. Only the rest is news (H4 of 0.20.0).
    """
    broken = tuple(b for b in _api_breaks(controls) if b.name not in known)
    if broken:
        names = ", ".join(f"`{b.name}` ({b.detail})" for b in broken[:_API_NAMED])
        more = f" y {len(broken) - _API_NAMED} más" if len(broken) > _API_NAMED else ""
        return f"rompe la API pública de la base: {names}{more}; lo detalla report.md."
    return None


def _grouped[K](held: Iterable[tuple[str, K]]) -> dict[K, list[str]]:
    """The scenarios held, by what they share, in the order they came."""
    groups: dict[K, list[str]] = {}
    for sid, key in held:
        groups.setdefault(key, []).append(sid)
    return groups


def _collateral_line(sids: Sequence[str], origin: GreenOrigin | None) -> str:
    """«A-002, A-003: verdes colaterales por db4787d, de A-001, sin llamar al agente.»"""
    what = "verde colateral" if len(sids) == 1 else "verdes colaterales"
    by = f" por {origin.by()}" if origin is not None else ""
    return f"{', '.join(sids)}: {what}{by}, sin llamar al agente."


def _met_line(sids: Sequence[str], proved: bool) -> str:
    """Those the code already met: proved by the impostor of the interface, or passing a sealed
    driver's test at the red check."""
    one = len(sids) == 1
    if proved:
        what = (
            "ya se cumplía; su test comprueba el resultado"
            if one
            else "ya se cumplían; sus tests comprueban el resultado"
        )
    else:
        what = (
            f"{BEFORE_RUN}: su test, del driver sellado, ya pasaba"
            if one
            else f"{BEFORE_RUN_MANY}: sus tests, del driver sellado, ya pasaban"
        )
    return f"{', '.join(sids)}: {what}, sin llamar al agente."


def _number(raw: object) -> float:
    return float(raw) if isinstance(raw, (int, float)) and not isinstance(raw, bool) else 0.0


def released_how(data: Mapping[str, object]) -> str:
    """What made a quarantined scenario pass (S70): a later green's commit, or its refactor's,
    named with its scenario (0.36.0)."""
    origin = GreenOrigin.of(data.get("origin"))
    return origin.text() if origin is not None else "pasa con el código de un verde posterior"


def fix_line(event: Event) -> list[str]:
    """What Lictor's one fix of an attempt did (S71), as the verification that ran it recorded."""
    fixed = event.data.get("fixed")
    if not isinstance(fixed, dict):
        return []
    named = ", ".join(_strings(fixed.get("controls")))
    who = f"{_owner_name(event)}: intento {event.data.get('attempt')}"
    discarded = fixed.get("discarded")
    if isinstance(discarded, str):
        return [f"{who}: Lictor no aplicó el arreglo de {named} ({discarded})."]
    commands = " y ".join(f"`{command}`" for command in _strings(fixed.get("commands")))
    files = len(_strings(fixed.get("files")))
    counted = f"{files} fichero" if files == 1 else f"{files} ficheros"
    return [f"{who}: Lictor aplicó {commands} ({named}, {counted}) y verificó de nuevo."]


def _proof_lines(proof: ProofLevel | None) -> list[str]:
    """What the start of a run warns of the level (ADR-0020): nothing when nothing is missing."""
    lines = warning_lines(proof) if proof is not None else ()
    if proof is None or not lines:
        return []
    return [f"⚠ Nivel de prueba: {level_name(proof.level)}. No se comprueba:"] + [
        f"  - {line}" for line in lines
    ]


def _rewritten_lines(event: Event) -> list[str]:
    """What a green's implementation rewrote that was there before the run's base (0.32.0).

    The same rule as the refactor's: a warning for code before the base, whoever wrote it. An
    owner the sealed conflict named is said apart; none named doesn't rule the crossing out.
    """
    sid = str(event.scenarioid)
    found = Rewritten.of(event.data.get("rewritten"))
    warning = found.warning(sid)
    if not warning:
        return []
    if found.unread:
        return [f"⚠ {sid}: {found.warning('su implementación')}."]
    lines = [f"⚠ {warning}: {found.prior_spans_text()}."]
    named = _strings(event.data.get("conflict_owners"))
    if named:
        one = len(named) == 1
        which = "es el escenario con el que" if one else "son los escenarios con los que"
        lines.append(f"⚠ {sid}: {', '.join(named)} {which} el driver declaró el conflicto.")
    return lines


@dataclass
class RunProgress:
    """Fold a run's events, one at a time, into what it has done and a line per step."""

    scenario_ids: list[str] = field(default_factory=list)
    previous: list[str] = field(default_factory=list)  # green before this run started
    implemented: list[str] = field(default_factory=list)
    # Greens by a sibling's work: the commit of an implementation or a refactor of this run.
    collateral: list[str] = field(default_factory=list)
    # New scenarios the code already met: the impostor of the interface proved it (ADR-0011), or
    # a sealed driver's test already passed at the red check, before any work of the run.
    already_met: list[str] = field(default_factory=list)
    # Those of `already_met` the interface didn't prove: a sealed driver's test passed (0.36.0).
    already_met_sealed: list[str] = field(default_factory=list)
    # What turned each collateral green, and each one already met at the red check (0.36.0).
    origins: dict[str, GreenOrigin] = field(default_factory=dict)
    unchecked: int = 0  # new tests the driver's own constants left unchecked (ADR-0021)
    reregistered: list[str] = field(default_factory=list)
    quarantined: list[str] = field(default_factory=list)
    # The pending scenarios a person held on the driver's sealed conflict (0.32.0).
    held: list[str] = field(default_factory=list)
    # Those the driver was sealed without: their tests pass, unproved (0.33.0).
    to_assert: list[str] = field(default_factory=list)
    # Those a person asserted at the end of the run (0.33.0).
    asserted: list[str] = field(default_factory=list)
    # Of those, the ones asserted without a terminal, where the run's commit allowed it (0.38.2).
    unattended: list[str] = field(default_factory=list)
    # The commit the run started from when its `lictor.json` allows that, as `run.started` kept it.
    unattended_start: str = ""
    # Those a person answered without asserting: still pending, «sin afirmar».
    declined: list[str] = field(default_factory=list)
    # How each refactor ended (ADR-0010), by scenario: applied, discarded, unchanged or skipped.
    refactors: dict[str, str] = field(default_factory=dict)
    # What a green of the run can be trusted for, as `run.started` kept it (ADR-0020).
    proof: ProofLevel | None = None
    _spend: dict[str, Spend] = field(default_factory=dict)
    # What the refactors cost, by scenario: apart, so a green's line tells only its own work.
    _refactor_spend: dict[str, Spend] = field(default_factory=dict)
    # What the calls spent by role, model and effort, so runs with other models compare.
    by_model: SpendByModel = field(default_factory=SpendByModel)
    # Collateral greens not told yet, with what turned each green.
    _held: list[tuple[str, GreenOrigin | None]] = field(default_factory=list)
    # Those already met, not told yet, and whether the impostor of the interface proved each.
    _held_met: list[tuple[str, bool]] = field(default_factory=list)
    # What the passing verification of a scenario broke of the public API (ADR-0017), told with
    # its green.
    _api_broken: dict[str, str | None] = field(default_factory=dict)
    # What was already broken: at the start against `api.base`, or by an earlier green.
    _api_known: set[str] = field(default_factory=set)
    # What the person's harness declared and refused, told as it comes (0.37.0).
    _harness: HarnessWatch = field(default_factory=HarnessWatch)
    # What each call's context held at its start, told at the run's end (0.39.0).
    _starts: list[StartCall] = field(default_factory=list)
    # Which attempts repair the one before, and the gate that rejected it (0.39.0).
    _repairs: RepairsTold = field(default_factory=RepairsTold)
    # The controls already told above their suite budget: once each per run (0.38.0).
    _over_budget: set[str] = field(default_factory=set)
    # What the agents decided where the specification is silent, counted at the end (0.39.0).
    _decisions: AcceptedDecisions = field(default_factory=AcceptedDecisions)
    # Where each scenario goes in (ADR-0029), for `status --json`, and the tests no constant of
    # the stubs moved from their red (0.39.0).
    entries: EntryJournal = field(default_factory=EntryJournal)
    _unmoved: UnmovedTests = field(default_factory=UnmovedTests)

    def _all_spend(self) -> list[Spend]:
        return [*self._spend.values(), *self._refactor_spend.values()]

    @property
    def calls(self) -> int:
        return sum(spend.calls for spend in self._all_spend())

    @property
    def cost_usd(self) -> float:
        return sum(spend.cost_usd for spend in self._all_spend())

    def refactor_spend(self) -> Spend:
        """What every refactor of the run has cost, added up."""
        total = Spend()
        for spend in self._refactor_spend.values():
            total.calls += spend.calls
            total.cost_usd += spend.cost_usd
            total.agent_ms += spend.agent_ms
            total.verify_ms += spend.verify_ms
        return total

    @property
    def greens(self) -> list[str]:
        """Every scenario green now, in the order of the spec."""
        green = {
            *self.previous,
            *self.implemented,
            *self.collateral,
            *self.already_met,
            *self.reregistered,
            *self.asserted,
        }
        return [sid for sid in self.scenario_ids if sid in green]

    def spend(self, owner: str) -> Spend:
        """What one owner's calls cost so far; nothing if it made none."""
        return self._spend.get(owner, Spend())

    def observe(self, event: Event) -> list[str]:
        """Take one event and return the lines it tells, if any."""
        self._decisions.observe(event)
        self.entries.observe(event)
        self._unmoved.observe(event)
        collateral = event.type == "lictor.scenario.green.v1" and bool(event.data.get("collateral"))
        told = [] if collateral else self.flush()
        handler = self._handlers().get(event.type)
        return [*told, *(handler(event) if handler else [])]

    def flush(self) -> list[str]:
        """Tell the collateral greens held so far, a line per commit that turned them green, and
        those already met on another."""
        held, self._held = self._held, []
        met, self._held_met = self._held_met, []
        lines = [_collateral_line(sids, origin) for origin, sids in _grouped(held).items()]
        return lines + [_met_line(sids, proved) for proved, sids in _grouped(met).items()]

    def _handlers(self) -> Mapping[str, Callable[[Event], list[str]]]:
        return {
            "lictor.run.started.v1": self._run_started,
            "lictor.run.resumed.v1": self._resumed,
            "lictor.spec.loaded.v1": self._spec_loaded,
            "lictor.agent.started.v1": self._agent_started,
            "lictor.agent.finished.v1": self._agent_finished,
            VERIFY_FINISHED: self._verify_finished,
            "lictor.driver.measured.v1": self._driver_measured,
            PROBE_CROWDED: self._probe_crowded,
            PROBE_BATCHES: self._probe_batches,
            "lictor.driver.rejected.v1": self._driver_rejected,
            "lictor.driver.sealed.v1": self._driver_sealed,
            "lictor.scenario.reopened.v1": lambda event: [
                f"{event.scenarioid}: reabierto, su especificación cambió desde su verde."
            ],
            "lictor.driver.checked.v1": self._driver_checked,
            "lictor.scenario.reregistered.v1": self._reregistered,
            "lictor.scenario.green.v1": self._green,
            "lictor.scenario.quarantined.v1": self._quarantined,
            REFACTORED: self._refactored,
            CONSOLIDATED: self._consolidated,
            RUN_ENTRIES: self._run_entries,
            RUN_VERIFIED: self._run_verified,
            "lictor.run.finished.v1": self._run_finished,
            "lictor.run.stopped.v1": self._run_stopped,
            CONFLICT_DECIDED: self._conflict_decided,
            ASSERTION_DECIDED: self._assertion_decided,
            SCENARIO_ASSERTED: self._asserted,
            "lictor.driver.planned.v1": self._driver_planned,
        }

    def _owner(self, event: Event) -> Spend:
        owner = _owner_name(event)
        if event.data.get("role") == REFACTOR_ROLE:
            return self._refactor_spend.setdefault(owner, Spend())
        return self._spend.setdefault(owner, Spend())

    def _resumed(self, event: Event) -> list[str]:
        return [f"Reanudando la ejecución: {node_text(str(event.data.get('resume_node', '')))}."]

    def _spec_loaded(self, event: Event) -> list[str]:
        raw = event.data.get("scenarios")
        scenarios = [s for s in raw if isinstance(s, dict)] if isinstance(raw, list) else []
        self.scenario_ids = [str(s.get("id", "")) for s in scenarios]
        self.previous = [str(s.get("id", "")) for s in scenarios if s.get("green")]
        total, green = len(self.scenario_ids), len(self.previous)
        return [f"Escenarios: {total} ({green} en verde, {_pending_text(total - green)})."]

    def _agent_started(self, event: Event) -> list[str]:
        if event.data.get("phase") == CONSOLIDATION:
            attempt = event.data.get("attempt")
            return [
                f"{CONSOLIDATION_OWNER}: consolidando el diseño del trabajo, intento {attempt}…"
            ]
        if event.data.get("role") == REFACTOR_ROLE:
            return [f"{event.scenarioid}: refactorizando sin cambiar el comportamiento…"]
        attempt = f"intento {event.data.get('attempt')}"
        if event.data.get("max_attempts"):
            attempt = f"{attempt} de {event.data['max_attempts']}"
        if event.scenarioid is None:
            return [f"driver: escribiendo el driver, {attempt}…"]
        self._repairs.started(event.scenarioid, event.data)
        repairs = self._repairs.note(event.scenarioid, event.data)
        return [f"{event.scenarioid}: implementando, {attempt}{repairs}…"]

    def _agent_finished(self, event: Event) -> list[str]:
        spend = self._owner(event)
        # A call whose process never started reached no agent: the report counts it apart (S41).
        spend.calls += int(event.data.get("status") != "not_started")
        spend.cost_usd += _number(event.data.get("cost_usd"))
        spend.agent_ms += int(_number(event.data.get("duration_ms")))
        self.by_model.add(event.data)
        self._starts.extend(filter(None, [StartCall.of(event.data)]))
        owner = _owner_name(event)
        lines = self._harness.observe(owner, event.data)
        if event.data.get("signal") == "error":
            again = (
                "se repite"
                if event.data.get("role") == REFACTOR_ROLE
                else ("se repite sin gastar el intento")
            )
            lines.append(f"{owner}: la llamada al agente falló; {again}.")
        declared = finished_line(owner, str(event.data.get("role", "")), event.data.get("conflict"))
        if declared is not None:
            lines.append(declared)
        return lines

    def _run_started(self, event: Event) -> list[str]:
        self._api_known.update(api_start_names(event.data.get("api_start")))
        dependencies = event.data.get("dependencies")
        proof = self.proof = proof_from_record(event.data.get("proof"))
        self.unattended_start = unattended_start(event.data.get("assertion"))
        # Without its own environment there is nothing ready: the level's gap says so (ADR-0020).
        unprepared = proof is not None and any(g.code == ENV_UNHASHED for g in proof.gaps)
        return [
            *([] if unprepared else ["Entorno de verificación listo."]),
            *_proof_lines(proof),
            *_unattended_lines(self.unattended_start),
            *(
                f"⚠ Dependencias de la verificación: {line}"
                for line in (dependencies if isinstance(dependencies, list) else [])
                if isinstance(line, str)
            ),
            *_inherit_lines(event.data.get("inherit")),
            *(
                f"⚠ Lo que los controles no ven: {line}"
                for line in blind_spot_lines(event.data.get("blind_spots")) or []
            ),
            *(f"⚠ {PROMPT_CHECK}: {line}" for line in _strings(event.data.get("driver_prompt"))),
            # What the services of the start did that a person should hear (0.38.3).
            *_service_lines(event.data.get("services")),
        ]

    def _verify_finished(self, event: Event) -> list[str]:
        controls = recorded_controls(event.data.get("controls"))
        acceptance = acceptance_from_record(event.data.get("acceptance"))
        self._owner(event).verify_ms += recorded_duration(controls, acceptance)
        self._repairs.verified(event.scenarioid, event.data)
        over = self._over_budget_lines(controls, acceptance)
        return [*over, *self._verify_outcome(event, controls)]

    def _over_budget_lines(
        self, controls: Mapping[str, RecordedControl], acceptance: RecordedAcceptance | None
    ) -> list[str]:
        """The first run of each control above its suite budget (0.38.0): told, never a failure."""
        runs = [(cid, c.ran) for cid, c in controls.items() if isinstance(c, RecordedExecuted)]
        if acceptance is not None:
            runs.append((ACCEPTANCE_ID, acceptance.ran))
        lines = []
        for cid, ran in runs:
            if cid in self._over_budget or not over_budget(ran.duration_ms, ran.budget_s):
                continue
            self._over_budget.add(cid)
            lines.append(
                f"⚠ {cid} pasó de su presupuesto de la suite: {budget_seconds(ran.duration_ms)} "
                f"de {ran.budget_s} s. El run sigue; con el trabajo cerrado, lictor check fallaría."
            )
        return lines

    @staticmethod
    def _run_entries(event: Event) -> list[str]:
        """What the run's end observed of the entry points the red didn't reach (0.39.0)."""
        troubles = service_troubles(uses_from_record(event.data.get("services")))
        return [*(f"⚠ {line}" for line in troubles), *end_lines(event.data)]

    def _run_verified(self, event: Event) -> list[str]:
        """The check at the run's end (0.38.0): what its services did that a person should hear
        (0.38.1) and what went above its suite budget there, told as in any verification and
        once per control, then a line per control."""
        controls = recorded_controls(event.data.get("controls"))
        troubles = service_troubles(uses_from_record(event.data.get("services")))
        return [
            *(f"⚠ {line}" for line in troubles),
            *self._over_budget_lines(controls, None),
            *_run_stage_lines(controls, event.data.get("reasons")),
        ]

    def _verify_outcome(self, event: Event, controls: Mapping[str, RecordedControl]) -> list[str]:
        """What a verification tells of its attempt: Lictor's fix, and a failure."""
        # A refactor that fails tells it once, with `scenario.refactored`.
        if event.data.get("ok") and event.data.get("role") != REFACTOR_ROLE:
            self._api_broken[str(event.scenarioid)] = api_warning(
                controls.values(), self._api_known
            )
            self._api_known.update(api_broken_names(controls.values()))
        # A service that died, stopped by force or lost its guard (0.38.1), one ⚠ line each.
        troubles = [
            f"⚠ {line}" for line in service_troubles(uses_from_record(event.data.get("services")))
        ]
        fixed = [*troubles, *fix_line(event)]
        if event.data.get("ok") or event.data.get("role") == REFACTOR_ROLE:
            return fixed
        attempt = f"{event.scenarioid}: el intento {event.data.get('attempt')}"
        if event.data.get("idle"):
            # Changed nothing and declared nothing (0.36.0): no failure of the code, a stop to be.
            return [*fixed, f"{attempt} terminó sin cambios y sin declarar un conflicto."]
        failed_at = event.data.get("failed_at")
        where = f" en {failed_at}" if failed_at else ""
        return [*fixed, f"{attempt} falló{where}."]

    @staticmethod
    def _driver_measured(event: Event) -> list[str]:
        """The runs told to judge tests alone that ran more of them (0.36.0); nothing else."""
        measures = measures_from_record(event.data)
        told = crowded_text(measures.crowded) if measures is not None else None
        return [f"⚠ driver: {told}"] if told else []

    @staticmethod
    def _probe_crowded(event: Event) -> list[str]:
        """The same of the probe at the end of the run (0.36.0)."""
        told = crowded_text(crowded_from_record(event.data.get("crowded")) or ())
        return [f"⚠ prueba del final: {told}"] if told else []

    @staticmethod
    def _probe_batches(event: Event) -> list[str]:
        """An interference among the runs side by side of the probe at the end (0.38.2)."""
        told = red_interference_text(event.data)
        return [f"⚠ prueba del final: {told}."] if told else []

    @staticmethod
    def _driver_planned(event: Event) -> list[str]:
        """HEAD's driver judged first, with no agent call (attempt 0, 0.36.0); nothing else."""
        if not event.data.get("head_first"):
            return []
        pending = _strings(event.data.get("pending"))
        named = (
            "el escenario pendiente"
            if len(pending) == 1
            else f"los {len(pending)} escenarios pendientes"
        )
        return [
            "driver: se juzga el de HEAD antes de llamar a ningún agente; sus ficheros nombran "
            f"{named}."
        ]

    def _driver_rejected(self, event: Event) -> list[str]:
        attempt, reason = event.data.get("attempt"), event.data.get("reason")
        timing = red_timing_text(event.data)
        took = f"; {timing}" if timing else ""
        lines = [f"driver: {attempt_name(attempt)} se rechazó ({reason}{took})."]
        return [*lines, *_interference_lines(event.data)]

    def _driver_sealed(self, event: Event) -> list[str]:
        spend = self.spend(DRIVER_OWNER)
        timing = red_timing_text(event.data)
        took = f", {timing}" if timing else ""
        what = "el de HEAD, sellado" if event.data.get("attempt") == HEAD_ATTEMPT else "sellado"
        lines = [f"driver: {what} ({calls_text(spend.calls)}, {cost_text(spend.cost_usd)}{took})."]
        lines += _interference_lines(event.data)
        self.to_assert = _strings(event.data.get("to_assert"))
        if self.to_assert:
            lines.append(f"⚠ {to_assert_line(self.to_assert)}")
        unchecked = event.data.get("stub_unchecked")
        ids = [str(sid) for sid in unchecked] if isinstance(unchecked, list) else []
        warning = seal_warning(event.data.get("unchecked_why"), ids)
        if warning is not None:
            self.unchecked = len(ids)
            lines.append(f"⚠ {warning}")
        lines += [*self._unmoved.sealed_lines(), *sealed_lines(event.data)]
        conflict = sealed_line(event.data.get("conflict"))
        return [*lines, conflict] if conflict else lines

    def _driver_checked(self, event: Event) -> list[str]:
        """A sealed driver still valid, and the tests it was sealed without that still pass."""
        self.to_assert = _strings(event.data.get("to_assert"))
        lines = ["driver: el driver sellado sigue siendo válido."]
        return [*lines, f"⚠ {to_assert_line(self.to_assert)}"] if self.to_assert else lines

    def _run_stopped(self, event: Event) -> list[str]:
        """A pause for a person says so: the driver's sealed conflict, the assertion at the end,
        or a service they have to bring up; the others say it on their exit."""
        if event.data.get("pause") == AWAITING_ASSERTION:
            return [assertion_paused_line(_strings(event.data.get("waiting")))]
        if event.data.get("pause") == EXTERNAL_SERVICE:
            return [silent_line(event.data.get("service"))]
        if event.data.get("pause") != SEALED_CONFLICT:
            return []
        return [paused_line(event.data.get("conflict"))]

    def _asserted(self, event: Event) -> list[str]:
        sid = str(event.scenarioid)
        self.asserted.append(sid)
        if event.data.get("via") == "unattended":
            self.unattended.append(sid)
        how = asserted_how(event.data.get("by"), event.data.get("via"))
        return [f"{sid}: verde, {how}; Lictor no lo ha probado."]

    def _conflict_decided(self, event: Event) -> list[str]:
        self.held = _strings(event.data.get("held"))
        line = decided_line(event.data)
        return [line] if line else []

    def _reregistered(self, event: Event) -> list[str]:
        sid = str(event.scenarioid)
        self.reregistered.append(sid)
        return [f"{sid}: sigue pasando con la especificación nueva; registrado sin agente."]

    def _met(self, sid: str, data: Mapping[str, object], origin: GreenOrigin | None) -> bool:
        """Count a green the code already met, if it is one: not a sibling's work (0.36.0)."""
        proved = data.get("proof") == "interface"
        if not proved and (origin is None or not origin.before_run):
            return False
        self.already_met.append(sid)
        if not proved:
            self.already_met_sealed.append(sid)
        self._held_met.append((sid, proved))
        return True

    def _green(self, event: Event) -> list[str]:
        sid = str(event.scenarioid)
        origin = GreenOrigin.of(event.data.get("origin"))
        if origin is not None:
            self.origins[sid] = origin
        if self._met(sid, event.data, origin):
            return []
        released = event.data.get("quarantined")
        if event.data.get("collateral") and isinstance(released, str):
            # It leaves the quarantine (S70): counted green once, and told on a line of its own.
            self.collateral.append(sid)
            if sid in self.quarantined:
                self.quarantined.remove(sid)
            return [f"{sid}: sale de cuarentena ({released}): {released_how(event.data)}."]
        if event.data.get("collateral"):
            self.collateral.append(sid)
            self._held.append((sid, origin))
            return []
        self.implemented.append(sid)
        spend = self.spend(sid)
        took = duration_text(spend.agent_ms + spend.verify_ms)
        attempt = event.data.get("attempt")
        lines = [f"{sid}: verde, intento {attempt}, {took}, {cost_text(spend.cost_usd)}."]
        warning = self._api_broken.pop(sid, None)
        return [*lines, *([f"⚠ {sid}: {warning}"] if warning else []), *_rewritten_lines(event)]

    def _quarantined(self, event: Event) -> list[str]:
        sid = str(event.scenarioid)
        self.quarantined.append(sid)
        spend = self.spend(sid)
        reason = event.data.get("reason")
        return [
            f"{sid}: en cuarentena ({reason}), {calls_text(spend.calls)}, "
            f"{cost_text(spend.cost_usd)}."
        ]

    def _refactored(self, event: Event) -> list[str]:
        sid = str(event.scenarioid)
        outcome = str(event.data.get("outcome", ""))
        self.refactors[sid] = outcome
        spend = self._refactor_spend.get(sid, Spend())
        took = f"{duration_text(spend.agent_ms + spend.verify_ms)}, {cost_text(spend.cost_usd)}"
        if outcome == "applied":
            warning = Rewritten.of(event.data.get("rewritten")).warning()
            applied = f"{sid}: refactor aplicado, {took}."
            return [applied, f"⚠ {sid}: {warning}."] if warning else [applied]
        if outcome == "skipped":
            return [_skipped_text(sid, event)]
        if outcome == "unchanged":
            return [f"{sid}: refactor sin cambios, nada que mejorar, {took}."]
        failed_at = event.data.get("failed_at")
        where = f" en {failed_at}" if failed_at else ""
        return [f"{sid}: refactor descartado (falló{where}); el verde se queda, {took}."]

    def _consolidated(self, event: Event) -> list[str]:
        """An attempt of the consolidation at the end of the run, or why it stopped (0.36.0)."""
        outcome, attempt = event.data.get("outcome"), event.data.get("attempt")
        if not told_record(event.data):
            return []
        if outcome == "stopped":
            return [f"{CONSOLIDATION_OWNER}: terminada, {stop_text(event.data.get('stopped'))}."]
        spend = self._refactor_spend.get(CONSOLIDATION_OWNER, Spend())
        took = f"{duration_text(spend.agent_ms + spend.verify_ms)}, {cost_text(spend.cost_usd)}"
        line = f"{CONSOLIDATION_OWNER}: intento {attempt} {outcome_text(outcome)}"
        if outcome == "applied":
            asked = findings_of(event.data.get("asked")) or ()
            closed = closed_text(asked, findings_of(event.data.get("open")))
            warning = Rewritten.of(event.data.get("rewritten")).warning()
            lines = [f"{line}, {closed}; llevaba {took}."]
            return [*lines, f"⚠ {CONSOLIDATION_OWNER}: {warning}."] if warning else lines
        failed_at = event.data.get("failed_at")
        where = f" (falló en {failed_at})" if failed_at else ""
        return [f"{line}{where}; llevaba {took}."]

    def _assertion_decided(self, event: Event) -> list[str]:
        decision = AssertionDecision.of(event.data)
        if decision is not None:
            self.declined = list(decision.declined)
        return _line(assertion_decided_line(event.data))

    def _run_finished(self, _: Event) -> list[str]:
        if not self.scenario_ids:
            return []
        greens, quarantined = len(self.greens), len(self.quarantined)
        held = len([sid for sid in self.held if sid not in self.greens])
        waiting = [sid for sid in self.to_assert if sid not in self.greens and sid not in self.held]
        pending = len(self.scenario_ids) - greens - quarantined - held
        kept = f", {held} {'retenido' if held == 1 else 'retenidos'}" if held else ""
        detail = pending_detail(waiting, self.declined)
        return [
            *run_end_lines(self._starts),
            f"Total: {calls_text(self.calls)}, {cost_text(self.cost_usd)}; {greens} en verde, "
            f"{quarantined} en cuarentena{kept}, {_pending_text(pending)}{detail}.",
            *self._decisions.finished_lines(),
        ]


def _run_stage_lines(controls: Mapping[str, RecordedControl], raw: object) -> list[str]:
    """A line per control of the check at the run's end, as `report.md` tells each."""
    reasons = raw if isinstance(raw, Mapping) else {}
    return [_run_stage_line(cid, recorded, reasons.get(cid)) for cid, recorded in controls.items()]


def _run_stage_line(control_id: str, recorded: RecordedControl, why: object) -> str:
    """✗ with why it blocks; ⚠ for one that was skipped, which checked nothing, and for one that
    fails where it only measures; ✓ otherwise."""
    if why is not None:
        return f"✗ Final del run: {control_id}, {why}."
    if isinstance(recorded, RecordedSkipped):
        return f"⚠ Final del run: {control_id}, omitido. {recorded.reason}."
    took = (
        f", {duration_text(recorded.ran.duration_ms)}"
        if isinstance(recorded, RecordedExecuted)
        else ""
    )
    if recorded_failed(recorded):
        return f"⚠ Final del run: {control_id}, falla en medición{took}."
    return f"✓ Final del run: {control_id}{took}."


@dataclass(frozen=True)
class StatusView:
    """What `lictor status` puts together: the checkpoint, the journal and git's history."""

    run_id: str
    next_nodes: Sequence[str]
    values: Mapping[str, Any]  # the checkpoint's state
    progress: RunProgress  # the run's journal, folded
    by_hand: frozenset[str]  # greens whose commit lacks `Lictor-Run`
    max_attempts: int
    max_driver_attempts: int
    # Whether the run can go on, decided as `run` would, and the name `--branch` gives it.
    resumption: Resumption | None = None
    name: str | None = None
    asserted: frozenset[str] = frozenset()  # greens a person asserted (0.33.0)
    # Of those, the ones asserted without a terminal (0.38.2).
    unattended: frozenset[str] = frozenset()


_SCENARIO_NODES: Final[frozenset[str]] = frozenset(
    {"implement", "verify", "commit", "pause", *_REFACTOR_NODES}
)
_DRIVER_NODES: Final[frozenset[str]] = frozenset({"build_driver", "red_check"})
_KINDS: Final[tuple[tuple[str, str, str], ...]] = (
    ("implemented", "implementado", "implementados"),
    ("collateral", "colateral", "colaterales"),
    ("already_met", "ya se cumplía", "ya se cumplían"),
    ("reregistered", "registrado de nuevo", "registrados de nuevo"),
    ("asserted", "afirmado", "afirmados"),
    ("unattended", "afirmado sin terminal", "afirmados sin terminal"),
    ("previous", "de antes", "de antes"),
)


def _green_kind(view: StatusView, sid: str) -> str:
    progress = view.progress
    for kind, members in (
        ("reregistered", progress.reregistered),
        ("implemented", progress.implemented),
        ("collateral", progress.collateral),
        ("already_met", progress.already_met),
        ("unattended", progress.unattended),
        ("asserted", progress.asserted),
        ("previous", progress.previous),
    ):
        if sid in members:
            return kind
    return ""


def _state_line(view: StatusView) -> list[str]:
    values = view.values
    if view.next_nodes:
        step = node_text(view.next_nodes[0])
        if view.resumption is None:
            return [f"Estado: sin terminar; siguiente paso: {step}."]
        state, follow = resumption_lines(view.resumption, view.name)
        return [
            f"Estado: {state}; siguiente paso: {step}.",
            *_awaiting_line(view),
            f"Para seguir: {follow}.",
        ]
    code = values.get("exit_code")
    if code is None:
        return ["Estado: sin empezar."]
    reason = values.get("exit_reason")
    return [f"Estado: terminada con código {code}.", *([f"Motivo: {reason}"] if reason else [])]


def _awaiting_line(view: StatusView) -> list[str]:
    """The conflict a paused run waits a decision on, and the third way, a new run (0.32.0); or
    the tests it waits a person's assertion on (0.33.0)."""
    if view.resumption is not None and view.resumption.awaiting == "assertion":
        waiting = waiting_tests(view.values.get("assertion_probe"))
        ids = ", ".join(test.sid for test in waiting)
        start = view.progress.unattended_start
        if start:
            return [
                f"Pausada al final: Lictor no pudo probar {ids}, y lo afirma una persona en su "
                f"terminal o, como permite `lictor.json` de `{start[:12]}`, se afirma sin terminal."
            ]
        return [
            f"Pausada al final: Lictor no pudo probar {ids}, y lo afirma una persona en su "
            "terminal, nunca el agente que orquesta."
        ]
    if not awaiting_decision(view.next_nodes, view.values):
        return []
    conflict = conflict_from_record(view.values.get("sealed_conflict"))
    subject = f" {conflict_subject(conflict)}" if conflict is not None else ""
    branch = f" --branch {view.name}" if view.name else " --branch <nombre>"
    return [
        f"Pausada por un conflicto del driver{subject}: decide una persona, nunca el agente que "
        "orquesta. Para corregir los .feature, confírmalos en tu checkout y empieza de nuevo con "
        f"`lictor run --new{branch} --replace`."
    ]


def _excluded(view: StatusView, reason: ExclusionReason) -> list[str]:
    """The scenarios the run leaves out for that reason, as the checkpoint keeps them."""
    raw = view.values.get("excluded")
    return excluded_for(raw, reason) if isinstance(raw, Mapping) else []


def _excluded_reasons(view: StatusView) -> dict[str, ExclusionReason]:
    """Each scenario the run leaves out, with why."""
    return {sid: why for why in _LEFT_OUT for sid in _excluded(view, why)}


# How `lictor status` labels a scenario the run leaves out, by why.
_LEFT_OUT: Final[Mapping[ExclusionReason, str]] = {
    "held": "retenido por la persona",
    "to_assert": "sin probar: lo decide una persona",
}


def _step(view: StatusView) -> str | None:
    """The step in progress, or the one a resume goes back to; None when the run isn't on one."""
    node = view.next_nodes[0] if view.next_nodes else None
    if node != "pause":
        return node
    resume = view.values.get("resume_to")
    return resume if isinstance(resume, str) else None


def _driver_attempt_line(node: str, values: Mapping[str, Any], limit: int) -> str:
    """The driver's attempt in progress. Its call counts the attempt when it ends: the red check
    judges that one. Attempt 0 judges HEAD's driver before any call, outside the agent's."""
    done = int(values.get("driver_attempts") or 0)
    if node == "red_check" and values.get("head_first") and done == HEAD_ATTEMPT:
        return f"Driver: el {HEAD_DRIVER}, antes de los {limit} intentos del agente."
    attempt = done + 1 if node == "build_driver" else max(done, 1)
    return f"Driver: intento {attempt} de {limit}."


def _attempt_line(view: StatusView) -> list[str]:
    """The step in progress, or the one a resume goes back to, with its attempt."""
    node, values = _step(view), view.values
    if node in _DRIVER_NODES:
        return [_driver_attempt_line(node, values, view.max_driver_attempts)]
    if node in CONSOLIDATION_NODES:
        return [_consolidating_line(values)]
    current = values.get("current")
    if node not in _SCENARIO_NODES or not current:
        return []
    if node in _REFACTOR_NODES:
        return [f"Escenario en curso: {current}, ya en verde; su refactor, sin reintento."]
    done = int(values.get("attempt") or 0)
    attempt = done + 1 if node == "implement" else max(done, 1)
    return [f"Escenario en curso: {current}, intento {attempt} de {view.max_attempts}."]


def _consolidating_line(values: Mapping[str, Any]) -> str:
    """Where the consolidation at the end of the run stands (0.36.0)."""
    done = int(values.get("consolidation_attempt") or 0)
    made = "1 intento hecho" if done == 1 else f"{done} intentos hechos"
    return f"Consolidando el diseño del trabajo: {made}."


def _greens_line(view: StatusView, status: Mapping[str, str]) -> str:
    greens = [sid for sid, st in status.items() if st == "green"]
    quarantined = sum(1 for st in status.values() if st == "quarantined")
    counts = {kind: 0 for kind, _, _ in _KINDS}
    for sid in greens:
        kind = _green_kind(view, sid)
        if kind:
            counts[kind] += 1
    parts = [
        f"{counts[kind]} {one if counts[kind] == 1 else many}"
        for kind, one, many in _KINDS
        if counts[kind]
    ]
    detail = f" ({', '.join(parts)})" if parts else ""
    held = len(_left_out(view, status, "held"))
    waiting = _left_out(view, status, "to_assert")
    pending = len(status) - len(greens) - quarantined - held
    return (
        f"Verdes: {len(greens)} de {len(status)}{detail}. En cuarentena: {quarantined}."
        f"{_held_text(held)} Pendientes: {pending}"
        f"{pending_detail(waiting, view.progress.declined)}."
    )


def _left_out(view: StatusView, status: Mapping[str, str], reason: ExclusionReason) -> list[str]:
    """The scenarios left out for a reason and still pending: a field of their own, never a
    status (N6)."""
    return [sid for sid in _excluded(view, reason) if status.get(sid) == "pending"]


def _held_text(held: int) -> str:
    return f" Retenidos: {held}." if held else ""


def _spend_line(progress: RunProgress) -> str:
    parts = [
        f"{who}: {calls_text(spend.calls)}, {cost_text(spend.cost_usd)}"
        for who, spend in (
            ("driver", progress.spend(DRIVER_OWNER)),
            ("refactor", progress.refactor_spend()),
        )
        if spend.calls
    ]
    split = f" ({'; '.join(parts)})" if parts else ""
    return f"Agente: {calls_text(progress.calls)}, {cost_text(progress.cost_usd)}{split}."


_LABELS: Final[Mapping[str, str]] = {kind: one for kind, one, _ in _KINDS}


_NUMBERED: Final = re.compile(r"(.*?)(\d+)")
SHORTEST_RANGE: Final = 3  # two consecutive IDs read better as they are


def _numbered(sid: str) -> tuple[str, int, int] | None:
    found = _NUMBERED.fullmatch(sid)
    if found is None:
        return None
    return found.group(1), int(found.group(2)), len(found.group(2))


def _follows(previous: str, sid: str) -> bool:
    before, after = _numbered(previous), _numbered(sid)
    return (
        before is not None
        and after is not None
        and (before[0], before[2]) == (after[0], after[2])
        and after[1] == before[1] + 1
    )


def _id_order(sid: str) -> tuple[str, int, int]:
    """By prefix and number, so `A-024` goes before `A-028` wherever the feature puts it."""
    numbered = _numbered(sid)
    return (numbered[0], numbered[1], numbered[2]) if numbered else (sid, -1, 0)


def id_ranges(ids: Sequence[str]) -> str:
    """Write the IDs in order, three or more consecutive ones as a range: `A-003 a A-027`.

    The order is the IDs', not the feature's: a rule written last with the lowest IDs would
    otherwise split one range in three (F50).
    """
    runs: list[list[str]] = []
    for sid in sorted(ids, key=_id_order):
        if runs and _follows(runs[-1][-1], sid):
            runs[-1].append(sid)
        else:
            runs.append([sid])
    parts: list[str] = []
    for run in runs:
        parts.extend([f"{run[0]} a {run[-1]}"] if len(run) >= SHORTEST_RANGE else run)
    return ", ".join(parts)


def _green_label(view: StatusView, sid: str, current: object) -> str | None:
    """How a green got there; None for one from before, which shares a line at the end."""
    kind = _green_kind(view, sid)
    if kind == "previous" and sid not in view.by_hand | view.asserted:
        return None
    label = _origin_label(view.progress, sid, kind)
    if sid in view.by_hand:
        label = "registrado a mano"
    elif sid in view.unattended:
        label = "afirmado sin terminal"
    elif sid in view.asserted:
        label = "afirmado"
    if sid == current and _step(view) in _REFACTOR_NODES:
        label = f"{label}, refactor en curso" if label else "refactor en curso"
    return label


def _origin_label(progress: RunProgress, sid: str, kind: str) -> str:
    """A collateral's label names whose commit turned it green; one a sealed driver's test met
    before the run says so, apart from what the interface proved (0.36.0)."""
    label = _LABELS.get(kind, "")
    origin = progress.origins.get(sid)
    if origin is None:
        return label
    if kind == "collateral":
        return f"{label} por {origin.by()}"
    return origin.text() if sid in progress.already_met_sealed else label


def _labels(view: StatusView, current: object) -> dict[str, str]:
    """The label of each scenario that isn't green by what it is: the one in course, or one
    the run leaves out, with why."""
    labels = {sid: _LEFT_OUT[why] for sid, why in _excluded_reasons(view).items()}
    if current:
        labels[str(current)] = "en curso"
    return labels


def _scenario_lines(view: StatusView, status: Mapping[str, str]) -> list[str]:
    """Each scenario on its line, but the greens from before and those simply waiting.

    Those two say nothing about this run one by one, so each shares a line at the end, with its
    IDs as ranges (F38, F42).
    """
    if not status:
        return []
    order = [sid for sid in view.progress.scenario_ids if sid in status]
    order += [sid for sid in status if sid not in order]
    current = view.values.get("current") if view.next_nodes else None
    labels = _labels(view, current)
    lines = ["Escenarios:"]
    previous: list[str] = []
    waiting: list[str] = []
    for sid in order:
        st = status[sid]
        label = labels.get(sid, "")
        if st == "green":
            found = _green_label(view, sid, current)
            if found is None:
                previous.append(sid)
                continue
            label = found
        elif st == "pending" and not label:
            waiting.append(sid)
            continue
        lines.append(f"  - {sid}: {status_text(st)}{f' ({label})' if label else ''}")
    if previous:
        many = "verdes" if len(previous) > 1 else status_text("green")
        lines.append(f"  - {id_ranges(previous)}: {many} (de antes)")
    if waiting:
        many = "pendientes" if len(waiting) > 1 else status_text("pending")
        lines.append(f"  - {id_ranges(waiting)}: {many}")
    return lines


def person_tests_of(view: StatusView, status: Mapping[str, str]) -> list[dict[str, str | None]]:
    """The person's tests that still wait, from the run's state (ADR-0026)."""
    held = view.values.get("person_held")
    return person_tests_status(
        view.values.get("person_waits"), status, held if isinstance(held, Mapping) else {}
    )


def _person_tests_line(view: StatusView, status: Mapping[str, str]) -> list[str]:
    return _line(person_tests_line(person_tests_of(view, status)))


def describe_status(view: StatusView) -> list[str]:
    """What `lictor status` says, in Spanish and never as Python would print it (F11)."""
    raw = view.values.get("status")
    status: Mapping[str, str] = raw if isinstance(raw, Mapping) else {}
    return [
        f"Ejecución: {view.run_id}",
        *_state_line(view),
        *([status_line(view.progress.proof)] if view.progress.proof is not None else []),
        *(
            [f"{view.progress.unchecked} tests del driver aceptados sin comprobar (ver report.md)"]
            if view.progress.unchecked
            else []
        ),
        *_attempt_line(view),
        *_person_tests_line(view, status),
        _greens_line(view, status),
        _spend_line(view.progress),
        *_scenario_lines(view, status),
    ]


def api_start_record(base: str, broken: Iterable[str]) -> dict[str, object]:
    """What `run.started` keeps of HEAD's API against `api.base` (H4 of 0.20.0)."""
    return {"base": base, "broken": sorted(broken)}


def api_start_names(record: object) -> frozenset[str]:
    """The names a recorded start already broke; none from a run without `api.base`."""
    if not isinstance(record, Mapping):
        return frozenset()
    names = record.get("broken")
    if not isinstance(names, list):
        return frozenset()
    return frozenset(name for name in names if isinstance(name, str))


def _line(line: str | None) -> list[str]:
    return [line] if line else []


def _service_lines(record: object) -> list[str]:
    """A ⚠ line for each service of an event's record that a person should hear of."""
    return [f"⚠ {line}" for line in service_troubles(uses_from_record(record))]


def _unattended_lines(start: str) -> list[str]:
    """The line that says the start's commit allows an assertion without a terminal (0.38.2);
    none without it."""
    return [unattended_line(start)] if start else []


def _inherit_lines(value: object) -> list[str]:
    """What a run was asked to inherit and nobody exported, as its start warned (0.38.3)."""
    return [f"⚠ Variables heredadas: {line}" for line in _strings(value)]


def _strings(value: object) -> list[str]:
    """The strings of a list read from the journal; nothing from anything else."""
    return [line for line in value if isinstance(line, str)] if isinstance(value, list) else []


def to_assert_line(ids: Sequence[str]) -> str:
    """What the terminal warns of a driver sealed without some tests (0.33.0)."""
    names = ", ".join(ids)
    if len(ids) == 1:
        return (
            f"{names}: su test pasa y Lictor no pudo probar que compruebe el resultado; queda "
            "fuera del sello y lo decide una persona."
        )
    return (
        f"{names}: sus tests pasan y Lictor no pudo probar que comprueben el resultado; quedan "
        "fuera del sello y los decide una persona."
    )
