"""BuildReport use case for generating .lictor/report.md from event log."""

import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Final, NamedTuple

from lictor.application.decisions_report import TITLE as DECISIONS_TITLE
from lictor.application.decisions_report import decision_lines
from lictor.application.entry_report import UNMOVED_TITLE, EntryReport
from lictor.application.person_tests_report import TITLE as PERSON_TESTS_TITLE
from lictor.application.person_tests_report import PersonTestsReport
from lictor.application.ports import EventLog, TextSearch
from lictor.application.run_stage_report import TITLE as RUN_STAGE_TITLE
from lictor.application.run_stage_report import RunStageReport
from lictor.application.seal import hash_file, hash_tree
from lictor.application.spec_history import by_register
from lictor.domain.api import break_line, describe_api
from lictor.domain.assertion import (
    ASSERTION_DECIDED,
    SCENARIO_ASSERTED,
    UNATTENDED_NOTE,
    AssertionDecision,
    asserted_by_note,
    asserted_how,
    how_note,
    unattended_line,
    unattended_start,
    uncalled_note,
)
from lictor.domain.attempt_repair import RepairsTold
from lictor.domain.basic_stub_proof import (
    QUARANTINED_STUBS_NOTE,
    RELEASED_STUBS_NOTE,
    UNCHECKED_BY_INTERFACE,
    UNMARKED,
    UNMARKED_WITH_CODE,
    driver_exempt_note,
    unchecked_text,
)
from lictor.domain.blind_spots import blind_spot_lines, declared_lines
from lictor.domain.complexity import describe_over
from lictor.domain.conflict_pause import (
    CONFLICT_DECIDED,
    SEALED_CONFLICT,
    Decision,
    HeldScenarios,
    decision_clause,
)
from lictor.domain.consolidation import (
    CONSOLIDATED,
    CONSOLIDATION,
    consolidation_lines,
    told_record,
)
from lictor.domain.controls import ACCEPTANCE_ID, Control
from lictor.domain.declared_conflict import DeclaredConflicts
from lictor.domain.declared_decisions import AcceptedDecisions
from lictor.domain.driver_measures import (
    PROBE_BATCHES,
    PROBE_CROWDED,
    Crowded,
    DriverMeasures,
    InterfaceMeasure,
    StubMeasure,
    crowded_from_record,
    crowded_text,
    lone_catches,
    measures_from_record,
)
from lictor.domain.driver_rejections import HEAD_ATTEMPT, attempt_label
from lictor.domain.duplication import describe_duplication
from lictor.domain.durations import Budgets, Durations
from lictor.domain.external_service import greens_with_external
from lictor.domain.gherkin_proof import GherkinFacts
from lictor.domain.green_origin import GreenOrigin
from lictor.domain.harness_record import HARNESS_TITLE, HarnessReport, denial_lines
from lictor.domain.model import Event, JournalDamage, role_text
from lictor.domain.model_spend import UNKNOWN_MODEL, SpendByModel
from lictor.domain.open_findings import (
    Design,
    OpenFinding,
    design_of,
    findings_of,
    with_reasons,
)
from lictor.domain.progress import (
    CONSOLIDATION_OWNER,
    DRIVER_OWNER,
    REFACTOR_ROLE,
    calls_by_role,
    calls_text,
    cost_text,
    duration_text,
    pending_detail,
    red_interference_text,
    red_timing_text,
    released_how,
    status_text,
)
from lictor.domain.proof_level import (
    BASIC,
    RED_WITHOUT_KIND,
    ProofLevel,
    level_name,
    proof_from_record,
    unchecked_lines,
)
from lictor.domain.pyramid import (
    FailedCost,
    Pyramid,
    TrendPoint,
    pyramid_from_record,
    pyramid_lines,
    time_in_tests_line,
    trend_of,
    whole_run_ms,
)
from lictor.domain.refactor import (
    NOTHING_ADDED,
    NOTHING_OUTSIDE,
    REFACTORED,
    SKIPPED_TEXT,
    Added,
    Outside,
    skip_reason_of,
)
from lictor.domain.results import (
    FIX_SCOPE_HINT,
    OLDER_EVENTS,
    VERIFY_FINISHED,
    RecordedAcceptance,
    RecordedApi,
    RecordedControl,
    RecordedExecuted,
    RecordedJudged,
    RecordedNotExecuted,
    RecordedRead,
    RecordedRun,
    RecordedSkipped,
    RecordedUnjudged,
    acceptance_from_record,
    failed_run_mark,
    recorded_controls,
    recorded_duration,
    recorded_from_failed_run,
    restored_warning,
)
from lictor.domain.rewritten import NOTHING_REWRITTEN, GreenRewrites, Rewritten
from lictor.domain.rules import describe_score, minimum_text, path_within
from lictor.domain.services import services_report, uses_from_record
from lictor.domain.stages import RUN_VERIFIED
from lictor.domain.start_context import START_CONTEXT_CHECK, start_context, start_context_lines
from lictor.domain.structure import describe_structure
from lictor.domain.stub_proof import unchecked_note
from lictor.domain.turns import Turns, TurnsCall
from lictor.domain.unexecuted import (
    UNEXECUTED,
    UNEXECUTED_TITLE,
    UnexecutedChanges,
    unexecuted_from_record,
    unexecuted_lines,
)
from lictor.domain.unmoved_tests import red_only

_MS_PER_SECOND: Final[int] = 1000
_SHORT_SHA: Final[int] = 12
_COST_DECIMALS: Final[int] = 4
_CACHE_NOTE = (
    "*La entrada incluye la caché: los tokens leídos y escritos en ella, que son casi toda la "
    "entrada de un agente.*"
)


def _calls_of(owners: Iterable[Mapping[str, Any]]) -> int:
    """The agent calls of a set of owners of evidence: the scenarios, or the refactors."""
    return sum(int(owner["calls"]) for owner in owners)


def _owner_totals(owners: list[dict[str, Any]]) -> dict[str, int | float]:
    return {
        key: sum(owner[key] for owner in owners)
        for key in ("calls", "tokens_in", "tokens_out", "cost_usd", "agent_ms", "verify_ms")
    }


def _note_versions(info: dict[str, Any], role: str, data: Mapping[str, Any]) -> None:
    """What a call says of the prompt and the CLI it ran with; its model goes by role."""
    sha = data.get("prompt_sha")
    if role and sha:
        info["prompt_shas"][role] = str(sha)
    if data.get("cli_version"):
        info["cli_version"] = str(data.get("cli_version"))


_FILE_KINDS = ("implementado", "colateral", "ya_se_cumplia", "cuarentena", "pendiente")
# A file this small tells nothing by its collaterals: one implemented and one along is normal.
_FEW_SCENARIOS = 3


def _file_kind(scenario: Mapping[str, Any]) -> str:
    if scenario["status"] == "green":
        # The code already met it (0.36.0): no sibling's work, so no collateral either.
        if scenario["already_met"]:
            return "ya_se_cumplia"
        return "colateral" if scenario["collateral"] else "implementado"
    return "cuarentena" if scenario["status"] == "quarantined" else "pendiente"


def _file_lines(info: Mapping[str, Any], total_cost: float) -> list[str]:
    """What each feature file of this run got: implemented, collateral, quarantined, pending, and
    its cost; and a warning where most came along after the first (S53)."""
    by_file, cost = _by_file(info)
    if not by_file:
        return ["- *Ningún escenario en esta ejecución.*"]
    lines = [
        "| Fichero | Implementados | Colaterales | Ya se cumplían | Cuarentena | Pendientes "
        "| Coste |",
        "|---|---|---|---|---|---|---|",
    ]
    for file, counts in sorted(by_file.items()):
        cells = " | ".join(str(counts[kind]) for kind in _FILE_KINDS)
        lines.append(f"| {file} | {cells} | {cost_text(cost[file], _COST_DECIMALS)} |")
    warnings = [line for file, counts in sorted(by_file.items()) if (line := _along(file, counts))]
    implemented = sum(counts["implementado"] for counts in by_file.values())
    per = cost_text(total_cost / implemented, _COST_DECIMALS) if implemented else "-"
    return [*lines, "", *warnings, f"- **Coste por escenario implementado**: {per}"]


def _by_file(info: Mapping[str, Any]) -> tuple[dict[str, Counter[str]], dict[str, float]]:
    """This run's scenarios by feature file and kind, and what each file cost, refactors in."""
    by_file: dict[str, Counter[str]] = {}
    cost: dict[str, float] = {}
    for sid, scenario in info["scenarios"].items():
        if scenario.get("earlier"):
            continue
        file = scenario.get("file") or "-"
        by_file.setdefault(file, Counter())[_file_kind(scenario)] += 1
        refactor = info["refactors"].get(sid, {})
        cost[file] = cost.get(file, 0.0) + scenario["cost_usd"] + refactor.get("cost_usd", 0.0)
    return by_file, cost


def _along(file: str, counts: Counter[str]) -> str:
    """The warning of a file most of whose scenarios came along after its first, or ""."""
    done = counts["implementado"] + counts["colateral"]
    if done < _FEW_SCENARIOS or counts["colateral"] * 2 <= done:
        return ""
    return (
        f"⚠ {file}: {counts['colateral']} de sus {done} escenarios salieron en verde colateral "
        "tras el primero, sin rojo ni refactor propios. Si construyó casi todo el primero, parte "
        "el fichero (la skill dice cómo)."
    )


def _not_started(info: Mapping[str, Any]) -> str:
    count = int(info["not_started"])
    return f", más {count} que no arrancaron" if count else ""


def _seconds_between(start: str, end: str) -> int | None:
    """Milliseconds from one event to another, if both times can be read."""
    try:
        elapsed = datetime.fromisoformat(end) - datetime.fromisoformat(start)
    except ValueError:
        return None
    return int(elapsed.total_seconds() * _MS_PER_SECOND)


def _verification_of(
    info: dict[str, Any], ev: Event, *, refactor: bool
) -> tuple[str, str, dict[str, Any] | None]:
    """Whose a verification is: its name in the report, the label of a refactor's attempt, and
    the record its time adds to; the consolidation's is its own (0.36.0)."""
    if ev.data.get("phase") == CONSOLIDATION:
        return CONSOLIDATION_OWNER, CONSOLIDATION_OWNER, info["consolidation"]
    sid = ev.scenarioid
    return str(sid), "refactor", _verified_owner(info, sid, refactor=refactor)


def _verified_outcome(data: Mapping[str, Any]) -> str:
    """A verification's cell in the attempts table: green, or where it failed."""
    return "verde" if data.get("ok") else str(data.get("failed_at") or "falló")


def _on_agent_started(ev: Event, info: dict[str, Any]) -> None:
    """Only what the attempt repairs, for its line (0.39.0)."""
    info["repairs"].started(ev.scenarioid, ev.data)


def _error_cell(data: Mapping[str, Any]) -> str:
    """Where a verification's full error is, or a dash."""
    error_path = data.get("error_path")
    return f"`{error_path}`" if error_path else "-"


def _verified_owner(
    info: dict[str, Any], sid: str | None, *, refactor: bool
) -> dict[str, Any] | None:
    """Whose verification it is: the scenario's, or its refactor's."""
    if refactor and sid:
        return _refactor_of(info, sid)
    found: dict[str, Any] | None = info["scenarios"].get(sid or "")
    return found


def _note_api(info: dict[str, Any], controls: Mapping[str, Any]) -> None:
    """Keep the API comparison of a passing verification: what the run leaves broken."""
    for control_id, recorded in controls.items():
        api = _compared_api(recorded)
        if api is not None:
            info["api"] = (control_id, api)


def _note_red_check(info: dict[str, Any], outcome: str, ev: Event) -> None:
    """Keep how long a red check took, if its event says it (F52), and what its services did
    that no event before told (0.38.3)."""
    info["service_red"].extend(uses_from_record(ev.data.get("services")))
    timing = red_timing_text(ev.data)
    if timing is None:
        return
    attempt = ev.data.get("attempt")
    which = f"{attempt_label(attempt)}, " if attempt is not None else ""
    took = ev.data.get("duration_ms")
    interference = red_interference_text(ev.data)
    warned = "" if interference is None else f"\n  - ⚠ {interference}."
    info["red_checks"].append(
        (f"- {which}{outcome}: {timing}{warned}", took if isinstance(took, int) else 0)
    )


def _note_lists(info: dict[str, Any], data: Mapping[str, Any], keys: Sequence[str]) -> None:
    """Keep each list of IDs an event names, as strings; one it doesn't name stays as it was."""
    for key in keys:
        listed = data.get(key)
        if isinstance(listed, list):
            info[key] = [str(item) for item in listed]


def _released_line(
    sid: str, reason: str, data: Mapping[str, Any], commit: str, left: Mapping[str, Any]
) -> str:
    """A scenario that left its quarantine: why it went there, and what made it pass (S70)."""
    line = (
        f"- **{sid}**: estaba en cuarentena ({reason}); {released_how(data)}, registrado en "
        f"`{commit}`"
    )
    if reason != "spec_conflict":
        return line
    # F54 judges a declared conflict by the tree, not by its text: this one refuted it.
    declared = str(left.get("last_error") or "").strip()
    refuted = f"{line}. El conflicto que declaró quedó refutado por ese árbol"
    return f"{refuted}:\n  ```\n  {declared}\n  ```" if declared else refuted


def _without_agent_line(
    who: str, data: Mapping[str, Any], origin: GreenOrigin | None, commit: str
) -> tuple[str, str] | None:
    """The section and line of a green the agent wasn't called for: what the interface proved,
    what the code met before the run, or a collateral with the commit that turned it green."""
    if data.get("proof") == "interface":
        return "already_met", (
            f"{who}: el código ya lo cumplía; su test falla cuando la interfaz devuelve otro "
            f"valor, y pasó sin llamar al agente en `{commit}`"
        )
    if origin is not None and origin.before_run:
        # Not a sibling's work (0.36.0): the sealed driver's test passed when the run began.
        return "already_met", (
            f"{who}: {origin.text()}: el test del driver sellado ya pasaba en "
            f"`{origin.commit[:12]}`, y se registró sin llamar al agente en `{commit}`"
        )
    if not data.get("collateral"):
        return None
    how = f"{origin.text()}, sin llamar al agente" if origin else "sin llamar al agente"
    return "collateral", f"{who}: {how}; registrado en `{commit}`"


def _already_met(data: Mapping[str, Any], origin: GreenOrigin | None) -> bool:
    """Whether the code already met it: the interface proved it, or it passed before the run."""
    return data.get("proof") == "interface" or (origin is not None and origin.before_run)


def _mark_green(row: dict[str, Any], data: Mapping[str, Any], *, already_met: bool) -> None:
    """A scenario's row once green: its commit, how it got there and its attempts."""
    row["status"] = "green"
    row["commit"] = str(data.get("commit", "-"))
    row["collateral"] = bool(data.get("collateral"))
    row["already_met"] = already_met
    raw_attempts = data.get("attempt", data.get("attempts", 1))
    if isinstance(raw_attempts, (int, str)):
        row["attempts"] = max(row["attempts"], int(raw_attempts))


def _released_lines(info: dict[str, Any]) -> list[str]:
    if not info["released"]:
        return []
    lines = list(info["released"])
    if any(m.declared for *_, m in info["driver_measures"]):
        lines.append(f"- *{RELEASED_STUBS_NOTE}*")
    return lines


def _note_fix(info: dict[str, Any], sid: str, attempt: object, data: Mapping[str, Any]) -> str:
    """Keep Lictor's fix of an attempt (S71) for its section; the mark of the attempt's row."""
    fixed = data.get("fixed")
    if not isinstance(fixed, dict):
        return ""
    discarded = fixed.get("discarded")
    saved = bool(data.get("ok")) and discarded is None
    where = f"**{sid}**, intento {attempt}: {', '.join(_strings(fixed.get('controls')))}"
    line = (
        _discarded_fix(fixed, discarded)
        if isinstance(discarded, str)
        else _applied_fix(fixed, saved=saved)
    )
    info["fixes"].append((f"- {where}: {line}", saved))
    mark = "arreglado por Lictor" if discarded is None else "arreglo descartado"
    first = fixed.get("first_failed_at")
    return f" ({mark}; antes {first})" if first else f" ({mark})"


def _discarded_fix(fixed: Mapping[str, Any], discarded: str) -> str:
    """Why a fix wasn't taken; one that looked beyond its attempt is the person's to narrow."""
    outside = ", ".join(f"`{path}`" for path in _strings(fixed.get("outside")))
    if not outside:
        return f"no se aplicó, {discarded}"
    return f"no se aplicó, {discarded} ({outside}); {FIX_SCOPE_HINT}"


def _applied_fix(fixed: Mapping[str, Any], *, saved: bool) -> str:
    """What a fix that was taken changed, and what came of the attempt it fixed."""
    if fixed.get("enough") is False:
        return "no bastó, el árbol arreglado vuelve a fallar en un control con arreglo"
    files = ", ".join(f"`{path}`" for path in _strings(fixed.get("files")))
    if saved:
        return f"salvó el intento; cambió {files}"
    return f"cambió {files}; el árbol arreglado falla en otro sitio"


def _strings(value: object) -> list[str]:
    return [str(item) for item in value] if isinstance(value, list) else []


def _fix_lines(info: Mapping[str, Any]) -> list[str]:
    return [line for line, _ in info["fixes"]]


def _section(title: str, lines: Sequence[str]) -> list[str]:
    """A section of what happened only in some runs: there only when it has something to say,
    as its line in «Resumen»."""
    return ["", f"## {title}", *lines] if lines else []


def _released_summary(info: Mapping[str, Any]) -> list[str]:
    released = len(info["released"])
    return [f"- **Salieron de cuarentena**: {released}"] if released else []


def _fix_summary(fixes: Sequence[tuple[str, bool]]) -> list[str]:
    """How many attempts a fix saved, against those it didn't: only when there was one."""
    if not fixes:
        return []
    saved = sum(1 for _, did in fixes if did)
    return [
        f"- **Intentos salvados por un arreglo de Lictor**: {saved}",
        f"- **Arreglos que no salvaron el intento**: {len(fixes) - saved}",
    ]


def _quarantine_lines(info: dict[str, Any]) -> list[str]:
    if not info["quarantines"]:
        return ["- *Ningún escenario en cuarentena.*"]
    lines: list[str] = []
    for q_id, q_data in sorted(info["quarantines"].items()):
        lines.append(f"- **{q_id}**: {q_data['reason']}{_idle_count(q_data.get('idle_attempts'))}")
        if q_data.get("last_error"):
            lines.extend(["  ```", f"  {q_data['last_error']}", "  ```"])
        lines.extend(_answer_lines(q_data.get("answer")))
    if any(m.declared for *_, m in info["driver_measures"]):
        # The stubs a quarantined scenario still has carry Lictor's mark in the branch (ADR-0021).
        lines.append(f"- *{QUARANTINED_STUBS_NOTE}*")
    return lines


def _idle_count(idle: object) -> str:
    """How many attempts in a row ended idle, as the quarantine's event counted them (0.36.0)."""
    if not isinstance(idle, int) or isinstance(idle, bool) or idle < 1:
        return ""
    return f" ({idle} {'intento' if idle == 1 else 'intentos'} sin cambios ni declaración al final)"


def _answer_lines(answer: object) -> list[str]:
    """The end of the agent's last answer, when its last attempt was idle: for the person only."""
    if not isinstance(answer, str) or not answer.strip():
        return []
    body = [f"  {line}" for line in answer.splitlines()]
    # A fence longer than any run of backticks in the answer: its own ``` don't close the block.
    longest = max((len(run) for run in re.findall(r"`+", answer)), default=0)
    fence = "  " + "`" * max(4, longest + 1)
    return ["  Lo que respondió el agente, sin que Lictor lo lea:", fence, *body, fence]


def _on_probe_batches(ev: Event, info: dict[str, Any]) -> None:
    """An interference the probe at the end saw goes beside the red checks' (0.38.2)."""
    interference = red_interference_text(ev.data)
    if interference is not None:
        info["red_checks"].append((f"- prueba del final: ⚠ {interference}.", 0))


def _red_check_lines(info: dict[str, Any]) -> list[str]:
    if not info["red_checks"]:
        return ["- *Ninguna comprobación del rojo dice su duración.*"]
    return [line for line, _ in info["red_checks"]]


def _total_duration(info: dict[str, Any]) -> str:
    """The run's wall clock, from its start to its end, and how much of it went where.

    The agent's and the controls' times leave out what is neither, such as building the
    verification environment, so the wall clock is the one that matches what the person waited.
    """
    owners = _owner_totals(
        [
            *info["scenarios"].values(),
            info["driver"],
            *info["refactors"].values(),
            info["consolidation"],
        ]
    )
    split = (
        f"agente {duration_text(int(owners['agent_ms']))}, "
        f"verificación {duration_text(int(owners['verify_ms']))}"
    )
    red_ms = sum(took for _, took in info["red_checks"])
    if red_ms:
        split += f", rojo {duration_text(red_ms)}"
    # The controls of the run's end are no scenario's verification: told apart (0.38.0).
    if end_ms := info["run_stage"].took_ms:
        split += f", final del run {duration_text(end_ms)}"
    start, end = info["started_at"], info["finished_at"]
    wall = _seconds_between(start, end) if start and end else None
    if wall is None:
        return split
    return f"{duration_text(wall)} ({split})"


def _short(commit: str) -> str:
    return commit[:_SHORT_SHA] if commit and commit != "-" else "-"


def _row(ident: str, name: str, status: str, owner: Mapping[str, Any], refactor: str = "-") -> str:
    """One row of the table: what the agent's calls of one owner cost, or `-` without calls."""
    called = owner["calls"] > 0
    attempts = str(owner["attempts"]) if owner["attempts"] else "-"
    cells = [
        refactor,
        attempts,
        str(owner["calls"]) if called else "-",
        f"{owner['tokens_in']} / {owner['tokens_out']}" if called else "-",
        cost_text(owner["cost_usd"], _COST_DECIMALS) if called else "-",
        duration_text(owner["agent_ms"]) if called else "-",
        duration_text(owner["verify_ms"]) if owner["verify_ms"] else "-",
        _short(owner["commit"]),
    ]
    return f"| {ident} | {name} | {status} | {' | '.join(cells)} |"


_REFACTOR_TEXT: Final[Mapping[str, str]] = {
    "applied": "aplicado",
    "discarded": "descartado",
    "unchanged": "sin cambios",
    "skipped": "omitido",
}


def _refactor_of(info: dict[str, Any], sid: str) -> dict[str, Any]:
    """What the refactor of one scenario ended in and cost, made on first sight."""
    refactors: dict[str, dict[str, Any]] = info["refactors"]
    blank = {
        "status": "",
        "failed_at": "",
        "skipped": None,
        "outside": NOTHING_OUTSIDE,
        "rewritten": NOTHING_REWRITTEN,
        "added": NOTHING_ADDED,
        "open": (),
        "open_error": "",
    }
    return refactors.setdefault(sid, {**_new_owner(), **blank})


def _refactor_text(refactor: Mapping[str, Any] | None) -> str:
    """The refactor's cell: how it ended, and where a discarded one failed."""
    if refactor is None or not refactor["status"]:
        return "-" if refactor is None else "en curso"
    text = _REFACTOR_TEXT.get(refactor["status"], refactor["status"])
    if refactor["skipped"] is not None:
        return f"{text} ({SKIPPED_TEXT[refactor['skipped']]})"
    return f"{text} ({refactor['failed_at']})" if refactor["failed_at"] else text


def _refactor_lines(info: Mapping[str, Any]) -> list[str]:
    """Each refactor with how it ended, its commit and what it cost (ADR-0010)."""
    lines = []
    for sid, refactor in sorted(info["refactors"].items()):
        commit = f" en `{_short(refactor['commit'])}`" if refactor["commit"] != "-" else ""
        spent = duration_text(refactor["agent_ms"] + refactor["verify_ms"])
        lines.append(
            f"- **{sid}**: {_refactor_text(refactor)}{commit}; {calls_text(refactor['calls'])}, "
            f"{cost_text(refactor['cost_usd'], _COST_DECIMALS)}, {spent}"
        )
        outside: Outside = refactor["outside"]
        if outside.text():
            lines.append(f"  - Fuera de lo que cambió su escenario: {outside.text()}")
        lines.extend([*refactor["added"].report_lines(), *refactor["rewritten"].report_lines()])
        lines.extend(_open_lines(refactor))
    return lines or ["- *Ningún refactor.*"]


def _open_lines(refactor: Mapping[str, Any]) -> list[str]:
    """What a refactor left open; one that was called but whose open list nothing measured says
    so, never «nothing open» (0.36.0)."""
    found: tuple[OpenFinding, ...] | None = refactor["open"]
    if found is not None:
        return [f"  - Abierto: {finding.text()}" for finding in found]
    if refactor["status"] == "skipped":
        return []
    why = f" ({refactor['open_error']})" if refactor["open_error"] else ""
    return [f"  - Abierto: sin medir{why}"]


def _owners(info: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Whoever spent in the run: each scenario, the driver, each refactor and the consolidation."""
    consolidation = info["consolidation"]
    return [
        *info["scenarios"].values(),
        *([info["driver"]] if info["driver_seen"] else []),
        *info["refactors"].values(),
        *([consolidation] if consolidation["calls"] or consolidation["verify_ms"] else []),
    ]


def _consolidation_section(info: Mapping[str, Any]) -> list[str]:
    """«Consolidación»: each attempt at the end of the run and why it stopped, with its cost
    (0.36.0); nothing when the run never consolidated."""
    consolidation = info["consolidation"]
    if not consolidation["lines"] and not consolidation["calls"]:
        return []
    spent = duration_text(consolidation["agent_ms"] + consolidation["verify_ms"])
    cost = (
        f"- Coste: {calls_text(consolidation['calls'])}, "
        f"{cost_text(consolidation['cost_usd'], _COST_DECIMALS)}, {spent}"
    )
    return [*consolidation["lines"], cost]


def _design_section(info: Mapping[str, Any]) -> list[str]:
    """«Diseño», once the run reached its end: before it, nothing measured what it left."""
    return ["", "## Diseño", *_design_lines(info)] if info["reached_finish"] else []


def _design_lines(info: Mapping[str, Any]) -> list[str]:
    """What stays open on what the work wrote, with the reasons the refactors gave (0.36.0).

    A refactor's reason follows its finding's key; the run's end measures afresh, so the reason
    of the last refactor that declared one for that key is the one told.
    """
    found: Design = info["design_open"]
    if found == "unmeasured":
        return ["- *Sin medir en este run.*"]
    if found == "no_controls":
        return ["- *Ningún control mide el código.*"]
    if not found:
        return ["- *Nada abierto en lo que cambió el trabajo.*"]
    reasons = {
        **{
            f.key: f.reason
            for refactor in info["refactors"].values()
            for f in refactor["open"] or ()
            if f.reason
        },
        **info["consolidation"]["reasons"],
    }
    return [f"- {with_reasons([f], reasons)[0].text()}" for f in found]


def _add_call(owner: dict[str, Any], data: Mapping[str, Any], *, count_attempt: bool) -> None:
    """Add one agent call to what its owner spent; a refactor's call spends no attempt."""
    owner["calls"] += 1
    tok = data.get("tokens")
    if isinstance(tok, dict):
        # What the model read: its cache is most of an agent's input (F14).
        owner["tokens_in"] += sum(
            int(tok.get(key, 0) or 0) for key in ("input", "cache_read", "cache_write")
        )
        owner["tokens_out"] += int(tok.get("output", 0) or 0)
    raw_cost = data.get("cost_usd")
    if isinstance(raw_cost, (int, float, str)):
        owner["cost_usd"] += float(raw_cost)
    raw_dur = data.get("duration_ms")
    if isinstance(raw_dur, (int, str)):
        owner["agent_ms"] += int(raw_dur)
    raw_att = data.get("attempt")
    if isinstance(raw_att, (int, str)) and count_attempt:
        owner["attempts"] = max(owner["attempts"], int(raw_att))


def _new_owner() -> dict[str, Any]:
    return {
        "status": "pending",
        "attempts": 0,
        "calls": 0,
        "tokens_in": 0,
        "tokens_out": 0,
        "cost_usd": 0.0,
        "agent_ms": 0,
        "verify_ms": 0,
        "commit": "-",
        "collateral": False,
        "already_met": False,
    }


def _judged_score(judged: RecordedJudged) -> str:
    """What a judged control measured, as the report shows it beside its verdict."""
    if judged.complexity is not None:
        c = judged.complexity
        return f", {describe_over(c.over, c.limit, c.peak)}"
    if judged.duplication is not None:
        d = judged.duplication
        return f", {describe_duplication(d.clones, d.in_clones, d.code_tokens)}"
    if judged.structure is not None:
        return f", {describe_structure(judged.structure)}"
    if judged.api is not None:
        a = judged.api
        described = describe_api(a.symbols, a.base, len(a.broken), len(a.accepted), a.problem)
        return f", {described}"
    return f", {describe_score(judged.score)}" if judged.score else ""


def _api_section(
    found: tuple[str, RecordedApi] | None, cited: Mapping[str, Sequence[str]]
) -> list[str]:
    """What the run broke of the public API it started with (ADR-0017), as its last passing
    verification measured it, and where each broken name is still cited outside what the agent
    may write."""
    if found is None:
        return ["- *Ningún control de API comparó con la base del run.*"]
    control_id, api = found
    described = describe_api(api.symbols, api.base, len(api.broken), len(api.accepted), api.problem)
    lines = [f"- **{control_id}**: {described}"]
    for item, accepted in [*((b, False) for b in api.broken), *((b, True) for b in api.accepted)]:
        mark = " (aceptada en `api.accepted`)" if accepted else ""
        lines.append(f"- {break_line(item)}{mark}")
        places = cited.get(item.name, ())
        if places:
            lines.append(f"  - citado fuera de lo escribible en: {', '.join(places)}")
    return lines


_SKIPPED_NOTE = (
    "*Los tests que cada control JUnit dejó saltados en la última verificación que lo ejecutó: un "
    "test saltado no falla nunca. Con `max_skipped`, `lictor check` no los admite.*"
)


def _note_skipped_cases(
    last: dict[str, tuple[str, RecordedJudged]],
    control_id: str,
    where: str,
    recorded: RecordedControl,
) -> None:
    """Keep a judged control's cases as its latest verification: its skipped ones are those."""
    if isinstance(recorded, RecordedExecuted) and isinstance(recorded.judgement, RecordedJudged):
        last[control_id] = (where, recorded.judgement)


def _skipped_case_lines(last: Mapping[str, tuple[str, RecordedJudged]]) -> list[str]:
    """The skipped cases of each control, as its last verification left them (S33)."""
    lines: list[str] = []
    for where, judged in last.values():
        count = judged.cases.get("skipped", 0)
        if not count:
            continue
        lines.append(f"- {where}: {count} casos omitidos")
        lines += [
            f"  - {case.name}: {case.reason}" if case.reason else f"  - {case.name}"
            for case in judged.skipped
        ]
        if judged.skipped and count > len(judged.skipped):
            lines.append(f"  - y {count - len(judged.skipped)} más")
    return [_SKIPPED_NOTE, "", *lines] if lines else ["- *Ningún caso omitido.*"]


def _blind_spot_section(info: dict[str, Any]) -> list[str]:
    """What the run saw at its start that no control sees (ADR-0015), one line each."""
    spots = info["blind_spots"]
    if spots is None:
        return ["- *No se miró al empezar el run.*"]
    told = [f"- {line}" for line in spots] or [
        "- *Nada: algún control ve cada test y cada fichero que usa el código.*"
    ]
    # What lictor.json declares a command executes, always, so it never passes for read (0.38.2).
    return [*told, *(f"- {line}" for line in info.get("declared", []))]


def _compared_api(recorded: RecordedControl) -> RecordedApi | None:
    """What an API control compared with the run's base, if it did."""
    if not isinstance(recorded, RecordedExecuted):
        return None
    judged = recorded.judgement
    if not isinstance(judged, RecordedJudged) or judged.api is None or judged.api.base is None:
        return None
    return judged.api


@dataclass(frozen=True)
class BuildReportRequest:
    """Request payload for BuildReport use case."""

    project_root: Path
    run_id: str | None = None


@dataclass(frozen=True)
class BuildReportResult:
    """Result of BuildReport use case."""

    report_path: Path
    content: str


def _check_control_line(control: Mapping[str, Any]) -> str:
    """A control the run left to `lictor check`, as `run.started` listed it."""
    mode = "mide" if control.get("mode") == "measure" else "bloquea"
    minimum = control.get("min_score")
    # The journal is read as data: a `true` there is no minimum, though Python counts it an int.
    floor = ""
    if isinstance(minimum, int | float) and not isinstance(minimum, bool):
        floor = f", mínimo {minimum_text(minimum)} %"
    return f"- **{control.get('id', '')}** ({control.get('level', '')}, {mode}{floor})"


def _journal_lines(damage: JournalDamage) -> list[str]:
    if damage.total == 0:
        return ["- *Ninguna línea descartada.*"]
    return [
        f"- **Líneas descartadas**: {damage.total}",
        f"  - Corruptas, que no son JSON (escritura cortada o edición): {damage.corrupt}",
        f"  - Ajenas, JSON que no es un evento de Lictor (forjadas): {damage.foreign}",
        f"  - De una versión anterior, sin interpretar: {damage.older}",
        "- Una línea forjada con la forma exacta de un evento no se distingue y no cuenta aquí.",
    ]


_RUNS_DIR = (".lictor", "runs")
_BY_HAND_NOTE = (
    "- *Un verde afirmado lleva `Lictor-Asserted-By`, la identidad de git con la que se afirmó, y "
    "desde la 0.38.1 `Lictor-Asserted-Via: terminal`: alguien respondió a la pregunta en un "
    "terminal, en la pausa del final de un run o con `lictor register`. Lictor registra cómo llegó "
    "la respuesta, no quién la dio. Uno sin esas marcas ni `Lictor-Run` lo registró alguien con "
    "git. Las marcas son informativas: cualquiera puede escribir trailers.*"
)
_EVIDENCE_MATCHES = "- *`runs/` coincide con lo registrado en la bitácora.*"


def _retired_runs(events: list[Event]) -> dict[str, Event]:
    """Map each run whose evidence a later run retired to the event that says so."""
    retired: dict[str, Event] = {}
    for event in events:
        pruned = event.data.get("pruned")
        if event.type == "lictor.runs.pruned.v1" and isinstance(pruned, list):
            retired.update({str(run_id): event for run_id in pruned})
    return retired


def _run_of(evidence_path: str) -> str:
    """Return the run an evidence path belongs to: `.lictor/runs/<run_id>/...`."""
    parts = Path(evidence_path).parts
    root = len(_RUNS_DIR)
    return parts[root] if len(parts) > root and parts[:root] == _RUNS_DIR else ""


def _altered_evidence(
    events: list[Event], project_root: Path, retired: Mapping[str, Event]
) -> list[str]:
    """List the steps in `runs/` that no longer hold what the journal recorded.

    A step missing from a run the retention retired isn't altered: the whole run went at once,
    and a step that differs, or is missing from a run that was kept, still is.
    """
    altered: list[str] = []
    for event in events:
        # A step is a directory; the prompt an agent call was given, a file beside its raw output.
        for key, exists, digest in (
            ("evidence", Path.is_dir, hash_tree),
            ("prompt", Path.is_file, hash_file),
        ):
            recorded = event.data.get(key)
            if not isinstance(recorded, dict) or "path" not in recorded:
                continue
            path = str(recorded["path"])
            if not exists(project_root / path):
                if _run_of(path) not in retired:
                    altered.append(path)
            elif digest(project_root / path) != recorded.get("hash"):
                altered.append(path)
    return sorted(set(altered))


_DENIED_TARGET_CHARS = 120


def _denied_target(denial: Mapping[str, Any]) -> str:
    """The first line of what was refused, short enough for a list and with no code fence."""
    lines = str(denial.get("target", "")).strip().splitlines()
    first = lines[0] if lines else ""
    if len(first) > _DENIED_TARGET_CHARS or len(lines) > 1:
        first = f"{first[:_DENIED_TARGET_CHARS]}…"
    return f"`{first.replace('`', "'")}`" if first else ""


def _call_where(ev: Event) -> str:
    """Which call an event is about: its owner and attempt. The owner says the role: a
    scenario's calls implement it, the driver's write it (F15)."""
    owner = CONSOLIDATION_OWNER if ev.data.get("phase") == CONSOLIDATION else None
    return f"{owner or ev.scenarioid or DRIVER_OWNER}, intento {ev.data.get('attempt', '?')}"


def _subagent_turns(raw: object) -> int:
    """The model calls a call's subagents made, all models together (0.37.0)."""
    counts = raw.values() if isinstance(raw, dict) else ()
    return sum(count for count in counts if isinstance(count, int))


def _turns_call(role: str, scenario: str | None, data: Mapping[str, Any]) -> TurnsCall:
    """What a finished call says of its turns, its model calls; before 0.29.0 it had no limit."""
    return TurnsCall(
        role=role,
        turns=int(data.get("turns") or 0),
        limit=int(data.get("max_turns") or 0),
        cut=data.get("status") == "max_turns",
        cost_usd=float(data.get("cost_usd") or 0.0),
        whole_acceptance=int(data.get("whole_acceptance_runs") or 0),
        subagent_turns=_subagent_turns(data.get("subagent_turns")),
        scenario=scenario,
        attempt=int(data.get("attempt") or 0),
    )


def _note_durations(
    info: Mapping[str, Any],
    controls: Mapping[str, RecordedControl],
    acceptance: RecordedAcceptance | None,
) -> None:
    """How long each command of a verification took, the acceptance's included (S14), and
    against the suite budget it ran with (0.38.0)."""
    durations: Durations = info["durations"]
    budgets: Budgets = info["budgets"]
    for control_id, recorded in controls.items():
        if isinstance(recorded, RecordedExecuted):
            durations.add(control_id, recorded.ran.duration_ms)
            budgets.add(control_id, recorded.ran.duration_ms, recorded.ran.budget_s)
    if acceptance is not None:
        durations.add(ACCEPTANCE_ID, acceptance.ran.duration_ms)
        budgets.add(ACCEPTANCE_ID, acceptance.ran.duration_ms, acceptance.ran.budget_s)


@dataclass
class _BetweenCommands:
    """What the commands of the run's verifications left in their clones, removed before the
    next command (0.38.2): each path with who left it, and the commands that changed versioned
    files."""

    removed: dict[str, list[str]] = field(default_factory=dict)
    warnings: dict[str, None] = field(default_factory=dict)

    def note(self, owner: str, ran: RecordedRun) -> None:
        for path in ran.left_behind:
            owners = self.removed.setdefault(path, [])
            if owner not in owners:
                owners.append(owner)
        if ran.restored:
            self.warnings[restored_warning(owner, ran.restored)] = None

    def lines(self) -> list[str]:
        """One line with what was removed, and a ⚠ for each command that changed versioned
        files; nothing if no command left anything."""
        lines = [f"- ⚠ {warning}." for warning in self.warnings]
        if self.removed:
            removed = ", ".join(f"`{p}` ({', '.join(o)})" for p, o in self.removed.items())
            lines.insert(0, f"- Entre órdenes se quitó: {removed}")
        return lines


def _note_between(
    info: Mapping[str, Any],
    controls: Mapping[str, RecordedControl],
    acceptance: RecordedAcceptance | None,
) -> None:
    """What each command of a verification left for the next one, which didn't see it."""
    between: _BetweenCommands = info["between_commands"]
    for control_id, recorded in controls.items():
        if isinstance(recorded, RecordedExecuted):
            between.note(control_id, recorded.ran)
    if acceptance is not None:
        between.note(ACCEPTANCE_ID, acceptance.ran)


def _note_trend(info: dict[str, Any], acceptance: RecordedAcceptance | None) -> None:
    """A whole acceptance that reported: how long it took, and how many greens there were."""
    if acceptance is None or acceptance.judgement != "reported":
        return
    took = acceptance.ran.duration_ms
    info["acceptance_ms"].append(took)
    info["trend"].append(TrendPoint(len(_greens(info)), took))


def _created_lines(sealed: Mapping[str, Any]) -> list[str]:
    """The public names a sealed driver created (S64), by its commit; nothing if unmeasured.

    A driver sealed as HEAD holds it has no commit of its own: nothing is put down to it, and
    the driver files changed since the newest commit of a run are named instead (0.36.0).
    """
    if sealed.get("no_driver_commit"):
        return _no_commit_lines(sealed)
    names = sealed.get("public_names")
    if not isinstance(names, list):
        return []
    named = ", ".join(f"`{n}`" for n in names) or "ningún nombre público nuevo"
    return [f"- `{_short(str(sealed.get('commit', '')))}`: {named}"]


def _no_commit_lines(sealed: Mapping[str, Any]) -> list[str]:
    """A driver sealed as HEAD holds it: attempt 0, with no agent called, or an attempt whose
    call changed nothing. Either way it has no commit of its own."""
    head = _short(str(sealed.get("commit", "")))
    attempt = sealed.get("attempt")
    if attempt == HEAD_ATTEMPT:
        said = f"- Driver de HEAD (`{head}`), sellado sin llamar a ningún agente: "
    else:
        said = f"- El intento {attempt} no cambió nada; se selló el driver de HEAD (`{head}`): "
    lines = [f"{said}no tiene commit propio, y ninguna interfaz se le atribuye."]
    changed = sealed.get("driver_changed")
    if isinstance(changed, list):
        named = ", ".join(f"`{path}`" for path in changed) or "ninguno"
        lines.append(f"- Ficheros del driver cambiados desde el último commit de un run: {named}.")
    return lines


def _registered_line(sid: str, commit: str, green: Mapping[str, Any]) -> str | None:
    """A green someone registered, in the cases its trailers tell (0.33.0): asserted, at a
    terminal (0.38.1) or with nothing that says how (before it), with the run it was asserted in;
    by hand, without trailers; or Lictor's, None. Never who gave the answer: Lictor can't know."""
    who = green.get("asserted_by")
    if who:
        via = green.get("asserted_via")
        how, within = asserted_how(who, via), _asserted_within(green)
        told = f"{how}{within} en `{commit[:12]}`{how_note(via)}"
        return f"- **{sid}**: {told}; Lictor no lo ha probado"
    if green.get("by_lictor") is False:
        return f"- **{sid}**: registrado a mano en `{commit[:12]}`; Lictor no lo ha probado"
    return None


def _asserted_list(via: object) -> str:
    """Where the report tells an asserted green: apart when nobody answered (0.38.2)."""
    return "unattended" if via == "unattended" else "by_hand"


def _unattended_section(lines: Sequence[str]) -> list[str]:
    """The greens asserted without a terminal, apart from those answered at one (0.38.2); no
    section without any, so a report without them is the one before."""
    if not lines:
        return []
    return ["", "## Afirmados sin terminal (lo permite `lictor.json`)", *lines, UNATTENDED_NOTE]


def _external_summary(info: Mapping[str, Any]) -> list[str]:
    """What the greens verified with a service Lictor didn't start are worth (0.39.0, ADR-0031):
    what a green can be trusted for goes on here; nothing without one."""
    greens, asserted = info["external_greens"], info["external_asserted"]
    told = [name for names in (*greens.values(), *asserted.values()) for name in names]
    if not told:
        return []
    services = list(dict.fromkeys(told))
    return [
        f"- **Servicios de fuera**: {greens_with_external(len(greens), len(asserted), services)}"
    ]


def _note_external(told: dict[str, list[str]], event: Event) -> None:
    """Keep the services Lictor didn't start a scenario's registration names, if any."""
    names = event.data.get("external")
    if event.scenarioid and isinstance(names, list):
        told[event.scenarioid] = [str(name) for name in names]


def _unattended_summary(info: Mapping[str, Any]) -> list[str]:
    """How many greens were asserted without a terminal, and how many in this run (0.38.2)."""
    total, now = len(info["unattended"]), info["unattended_now"]
    if not total:
        return []
    within = f" ({now} en esta ejecución)" if now else ""
    return [f"- **Afirmados sin terminal**: {total}{within}: nadie respondió a la pregunta"]


def _uncalled_summary(info: Mapping[str, Any]) -> list[str]:
    """The greens this run asserted whose test calls no code from its steps (0.39.0, O9)."""
    told = uncalled_note(info["asserted_kinds"])
    if told is None:
        return []
    return [f"- **Afirmados sin que su test llame al código desde sus pasos**: {told}"]


def _asserted_within(green: Mapping[str, Any]) -> str:
    """Where a person asserted a green: with `lictor register`, at a run's pause, or, without a
    `Lictor-Run`, somewhere the commit doesn't say (N6)."""
    if by_register(green.get("run")):
        return " con `lictor register`"
    return " en un run" if green.get("by_lictor") else ""


def _green_sections(info: Mapping[str, Any]) -> list[str]:
    """The scenarios that changed or went green some other way than through the agent."""
    by_hand: list[str] = info["by_hand"]
    return [
        "",
        "## Escenarios reabiertos",
        *(info["reopened"] or ["- *Ningún escenario reabierto.*"]),
        "",
        "## Verdes registrados de nuevo",
        *(info["reregistered"] or ["- *Ningún verde registrado de nuevo.*"]),
        "",
        "## Verdes registrados a mano",
        *([*by_hand, _BY_HAND_NOTE] if by_hand else ["- *Ningún verde registrado a mano.*"]),
        *_unattended_section(info["unattended"]),
        "",
        "## Verdes colaterales",
        *(sorted(info["collateral"]) or ["- *Ningún verde colateral.*"]),
        "",
        "## Escenarios retirados",
        *_retired_lines(info),
        "",
        "## Ya se cumplían",
        *(
            sorted(info["already_met"])
            or ["- *Ningún escenario nuevo que el código ya cumpliera.*"]
        ),
        "",
        "## Tests aceptados sin comprobar",
        *([_unchecked_text(info)] if info["stub_unchecked"] else [_none_unchecked(info)]),
        *_exempt_lines(info),
        "",
        "## Tests que prueba un solo valor",
        *_lone_catch_lines(info),
        *_crowded_lines(info["driver_measures"], info["probe_crowded"]),
        "",
        f"## {UNMOVED_TITLE}",
        *info["entries"].unmoved_lines(_greens(info)),
        "",
        "## Datos de un Dado que no llegan al código",
        *_unused_given_lines(info),
        "",
        "## Interfaz que creó el driver",
        *_driver_names_lines(info["driver_names"]),
        *info["entries"].sections(_greens(info), info["decisions"].driver),
    ]


def _driver_names_lines(lines: list[str]) -> list[str]:
    return lines or ["- *Sin medir: no hay control de API, o su medida falló.*"]


_UNUSED_GIVEN_NOTE = (
    "*Con los stubs sin hacer nada y cada llamada del driver a la interfaz trazada, cambiar el "
    "valor no cambia ninguna llamada: ningún código lo recibe, y una implementación que lo ignore "
    "cumple el escenario. Suele ser el valor por defecto de un parámetro que el Cuando no pasa. "
    "Si el código lo lee de otro sitio (un reloj, un ajuste), no es un problema.*"
)


class _Ran(NamedTuple):
    """Which measures ran on the sealed driver: «none» is said only of what did (E2)."""

    stubs: bool
    constants: bool  # the stubs' impostors, or the driver's own constants (ADR-0021)
    given: bool


def _sealed_measures(info: Mapping[str, Any]) -> list[tuple[int, str, DriverMeasures]]:
    """What the sealed attempt measured; with no seal in the journal, every attempt's. What a
    rejected one measured was of other tests (E2)."""
    entries: list[tuple[int, str, DriverMeasures]] = info["driver_measures"]
    sealed: int | None = info["sealed_attempt"]
    return entries if sealed is None else [e for e in entries if e[0] == sealed]


def _ran(info: Mapping[str, Any]) -> _Ran:
    measures = [m for *_, m in _sealed_measures(info)]
    stubs = any(m.stubs is not None for m in measures)
    return _Ran(
        stubs=stubs,
        constants=stubs or any(m.declared is not None for m in measures),
        given=any(m.given is not None for m in measures),
    )


def _given_unmeasured(info: Mapping[str, Any]) -> str:
    """No red check weighed a Given, and why when the driver created no stub (E2). One that marked
    none of its own constants (ADR-0021) isn't that case: its profile never weighs the Givens."""
    unmarked = info["unchecked_why"] in (UNMARKED, UNMARKED_WITH_CODE)
    no_stubs = info["stub_impostors"] == 0 and not unmarked
    why = ": el driver no creó stubs" if no_stubs else ""
    return f"- *Sin medir: ninguna comprobación del rojo cambió los valores de los Dados{why}.*"


def _unused_given_lines(info: Mapping[str, Any]) -> list[str]:
    """The Given values no code received, in the last red check that weighed them (S55)."""
    if not _ran(info).given:
        return [_given_unmeasured(info)]
    given = _last_measured(_sealed_measures(info), lambda measures: measures.given) or {}
    lines = [
        f"- **{sid}**: el Dado «{value.step}» fija `{value.parameter}` = «{value.value}», y "
        "cambiarlo no cambia ninguna llamada a la interfaz"
        for sid, facts in sorted(given.items())
        for value in facts.unused
    ]
    unjudged = sum(facts.unjudged for facts in given.values())
    values = sum(facts.values for facts in given.values())
    told = f"- *{unjudged} de {values} valores de un Dado sin juzgar: {_UNJUDGED_GIVEN}.*"
    tail = [told] if unjudged else []
    return [_UNUSED_GIVEN_NOTE, "", *lines, *tail] if lines else ["- *Ninguno.*", *tail]


_UNJUDGED_GIVEN = (
    "su test hace una llamada con un objeto que la traza solo nombra por su clase (no se ejecutó "
    "el cambio), el cambio rompió un Dado o cortó el test antes de sus llamadas, las llamadas del "
    "test cambian solas de una ejecución a otra, o la ejecución no dijo nada"
)


_LONE_CATCH_NOTE = (
    "*Solo uno de los valores que Lictor pone en lugar de los stubs hace fallar una aserción de su "
    "Entonces, en la última comprobación del rojo: si esa aserción cambia, o los valores, el test "
    "puede dejar de probar nada. En un Entonces negativo («ninguno contiene…»), compara también "
    "un dato del escenario que sí esté, como el número de elementos.*"
)


_RED_ONLY_NOTE = (
    "*Su test falló en el rojo contra el código que había, y ningún impostor corrió porque el "
    "driver no creó stubs: los prueba un solo valor, el de ese código.*"
)


def _last_measured[M](
    entries: list[tuple[int, str, DriverMeasures]], pick: Callable[[DriverMeasures], M | None]
) -> M | None:
    """What `pick` finds in the last red check that measured it: by attempt, then by step."""
    measured = [(a, step, found) for a, step, m in entries if (found := pick(m)) is not None]
    return max(measured, key=lambda entry: entry[:2])[2] if measured else None


def _lone_catch_lines(info: Mapping[str, Any]) -> list[str]:
    """The tests one value alone proved: one constant, in the last red check that ran the stubs
    (S50), or the code there was, when the driver created none (E2)."""
    if not _ran(info).stubs:
        return _red_only_lines(info["red_only"], info["entries"])
    stubs = _last_measured(_sealed_measures(info), lambda measures: measures.stubs)
    lone = lone_catches(stubs or {})
    if not lone:
        return ["- *Ninguno.*"]
    return [
        _LONE_CATCH_NOTE,
        "",
        *(f"- **{sid}**: solo con `{name}`" for sid, name in sorted(lone.items())),
    ]


def _red_only_lines(accepted: Sequence[str], entries: EntryReport) -> list[str]:
    """The tests only their red proved, each with its entry point if the project declares any
    (0.39.0), or that nothing measured it."""
    if not accepted:
        return ["- *Sin medir: los impostores de los stubs no corrieron.*"]
    return [
        _RED_ONLY_NOTE,
        "",
        *(
            f"- **{sid}**: solo con el código que había{entries.entry_note(sid)}"
            for sid in accepted
        ),
    ]


def _crowded_lines(
    entries: list[tuple[int, str, DriverMeasures]], probe: Sequence[Crowded] = ()
) -> list[str]:
    """The runs that should have judged tests alone and ran more (0.36.0), of the last red check
    and of the probe at the end: told under the section of what the constants proved, which
    those runs measured."""
    last = max(entries, key=lambda entry: entry[:2])[2].crowded if entries else ()
    told = (crowded_text(last), _probe_crowded_text(probe))
    return [line for text in told if text for line in ("", f"*{text}*")]


def _probe_crowded_text(probe: Sequence[Crowded]) -> str | None:
    told = crowded_text(probe)
    return f"En la prueba del final: {told[0].lower()}{told[1:]}" if told else None


def _retired_lines(info: Mapping[str, Any]) -> list[str]:
    """The scenarios whose tests this run's driver took out, retired from `features/` (S23)."""
    if not info["retired"]:
        return ["- *Ningún escenario retirado en esta ejecución.*"]
    return [RETIRED_NOTE, *sorted(info["retired"])]


def _exempt_lines(info: Mapping[str, Any]) -> list[str]:
    """The controls the driver's commit didn't pass before the seal, by the person's decision."""
    exempt: list[str] = info["driver_exempt"]
    return [driver_exempt_note(exempt)] if exempt else []


def _unchecked_text(info: Mapping[str, Any]) -> str:
    """Why the seal accepted some tests unchecked: the interface, or the driver's own constants."""
    why = info["unchecked_why"]
    if why in ("", UNCHECKED_BY_INTERFACE):
        return unchecked_note(info["stub_unchecked"])
    return unchecked_text(why, info["stub_unchecked"])


def _none_unchecked(info: Mapping[str, Any]) -> str:
    """Nothing unchecked, or nothing checked at all: a basic level whose impostors never ran, a
    run that sealed no driver, or one with no stub, whose tests only their red accepted (E2)."""
    proof: ProofLevel | None = info["proof"]
    ran = _ran(info).constants
    if proof is not None and proof.level == BASIC and not ran:
        return "- *Este perfil no comprueba los tests del driver: nivel básico.*"
    if not info["driver_sealed"]:
        return "- *Sin medir: este run no selló ningún driver.*"
    if info["red_only"] and not ran:
        count = len(info["red_only"])
        told = (
            "1 test se aceptó solo por su rojo; está"
            if count == 1
            else f"{count} tests se aceptaron solo por su rojo; están"
        )
        return (
            "- *Sin medir: el driver no creó stubs y ningún impostor corrió. "
            f"{told} en «Tests que prueba un solo valor».*"
        )
    return "- *Ninguno: cada test pendiente del driver se comprobó.*"


# What the report says above the scenarios whose tests this run's driver took out (S23).
RETIRED_NOTE = (
    "*Estaban en verde y ya no están en features/: el driver de este run quitó sus tests (el rojo "
    "rechaza un test sin escenario), y su commit lo registra en `Lictor-Retired`. Su no "
    "regresión deja de comprobarse.*"
)
_MEASURES_NOTE = (
    "*Lo que vio el rojo de cada driver nuevo. «Con C» es lo que decidieron los impostores de "
    "stubs (ADR-0012): alguna constante tiene que hacer fallar una aserción del driver en un "
    "Entonces, y lo que no depende de los stubs lo juzga el impostor de la interfaz. La columna "
    "«Interfaz» es lo que el impostor de la interfaz probó de lo que ya pasaba.*"
)
_STUB_WORDS = {
    "probado": "aceptado",
    "a_la_interfaz": "a la interfaz",
    "fuera_del_entonces": "rechazado: aserción fuera del Entonces",
    "sobrevive": "rechazado: pasa con una constante",
    "no_aserta": "rechazado: falla sin una aserción del driver",
    "sin_definir": "rechazado: un paso sin definir",
    "no_concluyente": "rechazado: sin resultado",
}
_STUB_VERDICT_WORDS = {
    "aceptado": "aceptado",
    "sin_comprobar": "aceptado sin comprobar",
    "rechazado": "rechazado",
}
_STEP_WORDS = {"given": "Dado", "when": "Cuando", "then": "Entonces"}
_CAUGHT_WORDS = {
    "entonces": "aserción de un Entonces",
    "otro_paso": "aserción de otro paso",
    "no_aserta": "falla sin una aserción del driver",
    "sin_definir": "un paso sin definir",
    "sin_implementar": "sin implementar",
    "pasa": "pasa",
    "sin_resultado": "sin resultado",
}


def _step_word(step: str | None) -> str:
    return _STEP_WORDS.get(step or "", "fuera de un paso")


_UNCLASSIFIED_NOTE = (
    "*Lo que vio el rojo de cada driver nuevo. Este perfil no lee cómo falla cada test (nivel "
    "básico): el rojo es el estado del caso en el informe JUnit.*"
)
_STATUS_WORDS = {"failure": "falla", "error": "error", "passed": "pasa", "skipped": "omitido"}


def _driver_measure_lines(
    entries: list[tuple[int, str, DriverMeasures]], *, classified: bool = True
) -> list[str]:
    """A table per red check of a fresh driver, with what C would say of each scenario.

    Without the classes of each failure (ADR-0020) there is only the JUnit status to say, and the
    impostors' columns only when one of them ran.
    """
    if not entries:
        return ["- *Ningún driver nuevo medido.*"]
    if not classified and all(m.stubs is None and m.interface is None for *_, m in entries):
        # Without the classes only the JUnit status and the driver's own constants can be said.
        return _status_lines(entries)
    lines = [_MEASURES_NOTE]
    for attempt, step, measures in sorted(entries, key=lambda entry: entry[:2]):
        where = f" (`{step}`)" if step else ""
        lines += [
            "",
            f"### {attempt_label(attempt, capital=True)}{where}",
            *_measure_totals(measures),
            "",
        ]
        lines += [
            "| Escenario | Rojo | Stubs, por constante | Con C | Interfaz | "
            "Falla en, por modo | "
            "Llamadas del control (Dado / Cuando / Entonces / fuera) | "
            "Por una librería, desde el Cuando | Gherkin |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
        lines += [_measure_row(sid, measures) for sid in _measured_ids(measures)]
    return lines


def _status_lines(entries: list[tuple[int, str, DriverMeasures]]) -> list[str]:
    """The red by JUnit status and, when they ran, the driver's own constants (ADR-0021)."""
    lines = [_UNCLASSIFIED_NOTE]
    for attempt, step, measures in sorted(entries, key=lambda entry: entry[:2]):
        where = f" (`{step}`)" if step else ""
        lines += ["", f"### {attempt_label(attempt, capital=True)}{where}", ""]
        declared = measures.declared
        if declared is None:
            lines += ["| Escenario | Rojo |", "|---|---|"]
        else:
            lines += [
                "| Escenario | Rojo | Con cada constante | Regla básica |",
                "|---|---|---|---|",
            ]
        for sid, red in sorted(measures.red.items()):
            row = f"| {sid} | {_STATUS_WORDS.get(red.status, 'sin resultado')} |"
            found = None if declared is None else declared.get(sid)
            if declared is not None:
                row += (
                    f" {', '.join(_VARIANT_WORDS[w] for w in found.by_variant)} |"
                    f" {_BASIC_WORDS[found.outcome]} |"
                    if found is not None
                    else " - | - |"
                )
            lines.append(row)
    return lines


_VARIANT_WORDS = {
    "pasa": "pasa",
    "falla": "falla",
    "marca": "falla con la marca",
    "no_cuenta": "no cuenta",
}
_BASIC_WORDS = {
    "probado": "aceptado",
    "sobrevive": "rechazado: pasa con todas",
    "sigue_sin_implementar": "rechazado: sigue con la marca",
    "sin_stub": "sin comprobar: no consta que llegue a un stub",
    "sin_juzgar": "rechazado: sin juzgar",
}


def _measured_ids(measures: DriverMeasures) -> list[str]:
    ids = set(measures.red) | set(measures.stubs or {}) | set(measures.interface or {})
    return sorted(ids)


def _measure_totals(measures: DriverMeasures) -> list[str]:
    """How many scenarios fall in each answer of C and of the interface, to compare passes."""
    lines: list[str] = []
    if measures.stubs is not None:
        by_c = Counter[str](m.verdict for m in measures.stubs.values())
        lines.append(f"- **Con C**: {_counted(by_c, _STUB_VERDICT_WORDS)}")
    if measures.interface is not None:
        by_proof = Counter[str](m.outcome for m in measures.interface.values())
        lines.append(
            "- **Interfaz**: "
            + ", ".join(f"{n} `{outcome}`" for outcome, n in sorted(by_proof.items()))
        )
    return lines or ["- *Solo el rojo: ningún impostor corrió.*"]


def _counted(found: Mapping[str, int], words: Mapping[str, str]) -> str:
    return ", ".join(f"{found[key]} {word}" for key, word in words.items() if found[key])


def _measure_row(sid: str, measures: DriverMeasures) -> str:
    red = measures.red.get(sid)
    red_text = f"{_CAUGHT_WORDS[red.caught]} ({_step_word(red.step)})" if red else "-"
    stub = (measures.stubs or {}).get(sid)
    stub_text = (
        "; ".join(f"`{c}`: {_CAUGHT_WORDS[v]}" for c, v in stub.by_constant.items())
        if stub
        else "-"
    )
    rule_c = _stub_text(stub) if stub else "-"
    found = (measures.interface or {}).get(sid)
    if found is None:
        return f"| {sid} | {red_text} | {stub_text} | {rule_c} | - | - | - | - | - |"
    failed = "; ".join(
        f"{mode}: {_step_word(step) if step else 'sin fallo en un paso'}"
        for mode, step in found.failed_step.items()
    )
    calls = found.calls
    return (
        f"| {sid} | {red_text} | {stub_text} | {rule_c} | {_proof_text(found)} | "
        f"{failed or '-'} | {calls.given} / {calls.when} / {calls.then} / {calls.outside} | "
        f"{_library_text(found)} | {_gherkin_text(found.gherkin)} |"
    )


def _proof_text(found: InterfaceMeasure) -> str:
    """What was decided of the test and, when the scenario's values weighed it, what the
    interface alone said; with the modes in which an altered value made the code raise."""
    text = f"`{found.outcome}`"
    if found.interface is not None and found.interface != found.outcome:
        text += f" (interfaz: `{found.interface}`)"
    if found.provoked:
        text += f", lanzó por lo alterado en {', '.join(found.provoked)}"
    return text


def _gherkin_text(facts: GherkinFacts | None) -> str:
    """What the impostor of the Gherkin saw of a test: «3 de 4 leídos, 1 entrada»."""
    if facts is None:
        return "-"
    changed = len(facts.read) + len(facts.inputs) + len(facts.survived) + len(facts.errors)
    first = (
        f"{len(facts.read)} de {changed} leídos"
        if changed
        else _amount(facts.values, "valor", "valores")
    )
    rest = [
        (len(facts.unread), "sin leer", "sin leer"),
        (len(facts.inputs), "entrada", "entradas"),
        (len(facts.survived), "pasa cambiado", "pasan cambiados"),
        (len(facts.errors), "falla sin aserción", "fallan sin aserción"),
        (facts.unreceived, "no recibido", "no recibidos"),
    ]
    return ", ".join([first, *(_amount(*part) for part in rest if part[0])])


def _amount(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


def _library_text(found: InterfaceMeasure) -> str:
    """What reached the interface for the test through a library, from the When on, and which."""
    via, handed = found.via.from_when, found.handed.from_when
    if not via and not handed:
        return "-"
    parts = [
        f"{via} desde el código" if via else "",
        f"{handed} de lo que entrega" if handed else "",
    ]
    names = f" ({', '.join(found.libraries)})" if found.libraries else ""
    return ", ".join(part for part in parts if part) + names


def _stub_text(stub: StubMeasure) -> str:
    """What C decided of one test, and what the interface said of one that went to it."""
    if stub.interface is None:
        return _STUB_WORDS[stub.outcome]
    return f"{_STUB_VERDICT_WORDS[stub.verdict]} (interfaz: `{stub.interface}`)"


def _evidence_lines(info: Mapping[str, Any]) -> list[str]:
    altered = [f"- **Alterada tras registrarse**: `{path}`" for path in info["altered_evidence"]]
    retired: list[str] = info["retired_evidence"]
    return [*retired, *altered] or [_EVIDENCE_MATCHES]


def _retirement_notes(events: list[Event], retired: Mapping[str, Event]) -> list[str]:
    runs = sorted({event.runid for event in events if event.runid and event.runid in retired})
    return [
        f"- *La evidencia de la ejecución {run_id} se retiró el {retired[run_id].time} al "
        f"conservar las {retired[run_id].data.get('keep_runs')} más recientes; la bitácora "
        "conserva sus eventos y el hash de cada paso.*"
        for run_id in runs
    ]


def _status_cell(scenario: Mapping[str, Any], marked: bool, left_out: str = "") -> str:
    """A scenario's status, and for a green how it got there and whether the sealed driver
    named it in a conflict (N1); a pending one the run left out says why: a person held it
    (0.32.0), or its test passes unproved (0.33.0)."""
    status = status_text(scenario["status"])
    if scenario["status"] != "green":
        pending = left_out and scenario["status"] == "pending"
        return f"{status} ({left_out})" if pending else status
    if scenario["already_met"]:
        status = f"{status} (ya se cumplía)"
    elif scenario.get("asserted"):
        unattended = scenario.get("asserted_via") == "unattended"
        status = f"{status} (afirmado sin terminal)" if unattended else f"{status} (afirmado)"
    elif scenario["collateral"]:
        status = f"{status} (colateral)"
    return f"{status} (conflicto declarado)" if marked else status


def _left_out(info: Mapping[str, Any], sid: str) -> str:
    """Why the run left a scenario out, in a word for its status; "" if it didn't."""
    if sid in info["held"].held:
        return "retenido"
    if sid in info["declined"]:
        return "sin afirmar"
    return "sin probar" if sid in info["to_assert"] else ""


def _to_assert_waiting(info: Mapping[str, Any]) -> list[str]:
    """The scenarios the driver was sealed without, still not green nor held (0.33.0)."""
    greens = _greens(info)
    return [sid for sid in info["to_assert"] if sid not in greens and sid not in info["held"].held]


def _scenario_table(
    info: Mapping[str, Any], owners: list[dict[str, Any]], totals: Mapping[str, int | float]
) -> list[str]:
    """A row per scenario, one for the driver if it was called, and the total."""
    lines = [
        (
            "| ID | Nombre | Estado | Refactor | Intentos | Llamadas | Tokens (entrada / salida) | "
            "Coste | Tiempo agente | Tiempo verificación | Commit |"
        ),
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    if info["driver_seen"]:
        driver = info["driver"]
        lines.append(_row(DRIVER_OWNER, "Driver de aceptación", driver["status"], driver))
    for sid, s in sorted(info["scenarios"].items()):
        status = _status_cell(s, info["conflicts"].marked(sid), _left_out(info, sid))
        refactor = info["refactors"].get(sid)
        lines.append(_row(sid, s["name"], status, s, _refactor_text(refactor)))
    refactors = list(info["refactors"].values())
    if refactors:
        spent = {**_new_owner(), **_owner_totals(refactors)}
        lines.append(_row("refactor", "Todos los refactors", "-", spent))
    consolidation = info["consolidation"]
    if consolidation["calls"] or consolidation["lines"]:
        lines.append(_row(CONSOLIDATION_OWNER, "Consolidación del diseño", "-", consolidation))
    if not owners:
        return lines
    tokens = f"{totals['tokens_in']} / {totals['tokens_out']}"
    return [
        *lines,
        (
            f"| **Total** | | | | | {totals['calls']} | {tokens} | "
            f"{cost_text(float(totals['cost_usd']), _COST_DECIMALS)} | "
            f"{duration_text(int(totals['agent_ms']))} | "
            f"{duration_text(int(totals['verify_ms']))} | |"
        ),
        "",
        _CACHE_NOTE,
    ]


class BuildReport:
    """Use case to aggregate journal events and write report.md."""

    def __init__(
        self,
        event_log: EventLog,
        search: TextSearch | None = None,
        writable: Sequence[str] = (),
        controls: Sequence[Control] = (),
    ) -> None:
        self.event_log = event_log
        # The `attempt` controls, which the suggestion of the run's end reads (0.38.0).
        self.controls = tuple(controls)
        # Where a broken public name is still cited, outside what the agent may write (ADR-0017).
        self.search = search
        self.writable = tuple(writable)

    def execute(self, req: BuildReportRequest) -> BuildReportResult:
        """Read journal events, deduplicate, aggregate metrics, and write report.md."""
        raw_events = self.event_log.events(run_id=req.run_id)
        deduped = self._deduplicate_events(raw_events)

        report_md = self._render_report(deduped, req.project_root, req.run_id)

        lictor_dir = req.project_root / ".lictor"
        lictor_dir.mkdir(parents=True, exist_ok=True)
        report_path = lictor_dir / "report.md"
        report_path.write_text(report_md, encoding="utf-8")
        if req.run_id is not None:
            # The one above is the next run's too; this one stays with the run's evidence.
            own = lictor_dir / "runs" / req.run_id / "report.md"
            own.parent.mkdir(parents=True, exist_ok=True)
            own.write_text(report_md, encoding="utf-8")

        return BuildReportResult(report_path=report_path, content=report_md)

    def _deduplicate_events(self, events: list[Event]) -> list[Event]:
        """Keep the last event for each (type, runid, scenarioid, role, attempt, evidence).

        The role tells apart the implementer's call and the refactor's of the same attempt, which
        share scenario and attempt (ADR-0010).

        A node that runs again after a crash repeats its event, and only the last one counts. A
        step that ran twice left two evidence directories, whose names are never reused: both
        happened, so both stay.
        """
        seen: dict[tuple[str, str | None, str | None, Any, Any, Any], Event] = {}
        for ev in events:
            attempt = ev.data.get("attempt")
            evidence = ev.data.get("evidence")
            # A step whose event can't hash it, because others still write there, names it; an
            # agent call, its raw output, never reused: two calls of one attempt are two (S41).
            where = (
                evidence.get("path")
                if isinstance(evidence, dict)
                else ev.data.get("step") or ev.data.get("raw")
            )
            # An attempt of the consolidation and the stop after it share their number (0.36.0).
            if ev.type == CONSOLIDATED:
                where = ev.data.get("outcome")
            key = (ev.type, ev.runid, ev.scenarioid, ev.data.get("role"), attempt, where)
            seen[key] = ev
        return list(seen.values())

    def _render_report(self, events: list[Event], project_root: Path, run_id: str | None) -> str:
        data = self._aggregate_metrics(events)
        data["run_id"] = run_id
        retired = _retired_runs(self.event_log.events())
        data["altered_evidence"] = _altered_evidence(events, project_root, retired)
        data["retired_evidence"] = _retirement_notes(events, retired)
        older = sum(1 for ev in events if ev.type in OLDER_EVENTS)
        data["journal_damage"] = replace(self.event_log.damage(), older=older)
        data["api_cited"] = self._cited(data["api"])
        return self._format_markdown(data)

    def _suggestions(self, info: Mapping[str, Any]) -> list[str]:
        """The `attempt` controls the run's measure says could run at its end (0.38.0)."""
        people = info["person_tests"]
        waited = {test.control for test in (*people.start, *(people.end or ()))}
        runs = info["durations"].by_control()
        return list(info["run_stage"].suggestions(self.controls, runs, waited))

    def _cited(self, found: tuple[str, RecordedApi] | None) -> dict[str, list[str]]:
        """Each broken name's files in HEAD outside `paths.writable`, by its last part."""
        if found is None or self.search is None:
            return {}
        api = found[1]
        cited: dict[str, list[str]] = {}
        for item in (*api.broken, *api.accepted):
            word = item.name.rsplit(".", 1)[-1]
            places = [f for f in self.search.cited_in(word) if not path_within(f, self.writable)]
            if places:
                cited[item.name] = places
        return cited

    def _aggregate_metrics(self, events: list[Event]) -> dict[str, Any]:
        info: dict[str, Any] = {
            "lictor_version": "0.1.0",
            "cli_version": "desconocido",
            "by_model": SpendByModel(),
            "profile": "desconocido",
            "prompt_shas": {},
            "exit_code": 0,
            "exit_reason": "",
            "totals": {},
            "scenarios": {},
            "quarantines": {},
            "released": [],  # what left its quarantine in this run (S70)
            "fixes": [],  # Lictor's fixes of an attempt (S71)
            # The failed attempts by level, and the verification each paid (0.38.0).
            "failed_cost": FailedCost(),
            "attempts": [],
            "check_controls": [],
            "blind_spots": None,
            "proof": None,
            # What the run changed that no control executed (H2), and whether it reached the end.
            "unexecuted": None,
            "reached_finish": False,
            # The last API comparison of a passing verification: what the run leaves broken.
            "api": None,
            "measures": [],
            "scores": [],
            "skipped_controls": [],
            # The agent calls whose process never started, which cost nothing (S41).
            "not_started": 0,
            # The skipped cases of each JUnit control in the last verification that ran it (S33).
            "skipped_cases": {},
            "rejected_drivers": [],
            "driver_measures": [],
            "probe_crowded": (),
            "red_checks": [],
            "reopened": [],
            "reregistered": [],
            "by_hand": [],
            # The services Lictor doesn't start this run's greens and assertions were verified
            # with (0.39.0), by scenario.
            "external_greens": {},
            "external_asserted": {},
            # The greens asserted without a terminal (0.38.2), told apart from those answered at
            # a terminal; how many of them this run asserted; and the start that allowed it.
            "unattended": [],
            "unattended_now": 0,
            # Why Lictor couldn't prove each green this run asserted, by scenario (0.39.0).
            "asserted_kinds": {},
            "unattended_start": "",
            "collateral": [],
            "already_met": [],
            "driver_names": [],
            "durations": Durations(),
            "between_commands": _BetweenCommands(),
            # What the services did (0.38.1): per verification, and in the red's runs.
            "service_verifications": [],
            "service_red": [],
            # Each command against its suite budget, and the acceptance's growth (0.38.0).
            "budgets": Budgets(),
            "trend": [],
            "acceptance_ms": [],
            "pyramid": None,
            "turns": Turns(),
            "harness": HarnessReport(),
            # What each call's context held before the agent worked (0.39.0).
            "start_context": start_context(events[0].runid or "" if events else "", events),
            # Every conflict the calls declared, and what became of each (N1).
            "conflicts": DeclaredConflicts(),
            # What the agents decided where the specification is silent (0.39.0).
            "decisions": AcceptedDecisions(),
            # Where each scenario goes in, and what no constant moved (0.39.0).
            "entries": EntryReport(),
            # What a person held on the sealed conflict (0.32.0), and what each green rewrote.
            "held": HeldScenarios(),
            # What the driver was sealed without: their tests pass, unproved (0.33.0).
            "to_assert": [],
            # What the person didn't assert at the pause, by the last decision (0.33.0).
            "declined": [],
            "green_rewrites": GreenRewrites(),
            "stub_unchecked": [],
            "unchecked_why": "",
            # The last seal's: its attempt, the stubs its impostors replaced, and what only the
            # red proved.
            "driver_sealed": False,
            "sealed_attempt": None,
            "stub_impostors": None,
            "red_only": [],
            "driver_exempt": [],
            "retired": [],
            "denials": [],
            "driver": {**_new_owner(), "status": "-"},
            # What each refactor ended in and cost, by scenario (ADR-0010): apart from its green.
            "refactors": {},
            # What the consolidation at the end of the run cost, and its attempts (0.36.0).
            "consolidation": {**_new_owner(), "lines": [], "reasons": {}},
            # What stays open on what the work wrote, from `run.finished` (0.36.0).
            "design_open": "unmeasured",
            "driver_seen": False,
            # The person's tests that wait for a scenario, and the second runs (ADR-0026).
            "person_tests": PersonTestsReport(),
            # The controls of the run's end, and each control's failures in the run (0.38.0).
            "run_stage": RunStageReport(),
            # Which attempts repaired the one before (0.39.0).
            "repairs": RepairsTold(),
            "started_at": "",
            "finished_at": "",
        }

        for ev in events:
            self._process_event(ev, info)
            info["decisions"].observe(ev)
            info["entries"].observe(ev)

        return info

    def _process_event(self, ev: Event, info: dict[str, Any]) -> None:
        handlers: dict[str, Any] = {
            "lictor.run.started.v1": self._on_run_started,
            "lictor.spec.loaded.v1": self._on_spec_loaded,
            "lictor.agent.started.v1": _on_agent_started,
            "lictor.agent.finished.v1": self._process_agent_finished,
            "lictor.agent.denied.v1": self._on_agent_denied,
            VERIFY_FINISHED: self._process_verify_finished,
            "lictor.scenario.green.v1": self._on_scenario_green,
            "lictor.scenario.quarantined.v1": self._on_scenario_quarantined,
            "lictor.run.finished.v1": self._on_run_finished,
            "lictor.run.stopped.v1": self._on_run_stopped,
            "lictor.driver.rejected.v1": self._on_driver_rejected,
            "lictor.driver.sealed.v1": self._on_driver_sealed,
            "lictor.driver.checked.v1": self._on_driver_checked,
            "lictor.driver.measured.v1": self._on_driver_measured,
            "lictor.scenario.reopened.v1": self._on_scenario_reopened,
            "lictor.scenario.reregistered.v1": self._on_scenario_reregistered,
            REFACTORED: self._on_scenario_refactored,
            CONSOLIDATED: self._on_consolidated,
            UNEXECUTED: self._on_unexecuted,
            CONFLICT_DECIDED: self._on_conflict_decided,
            SCENARIO_ASSERTED: self._on_scenario_asserted,
            ASSERTION_DECIDED: self._on_assertion_decided,
            PROBE_CROWDED: self._on_probe_crowded,
            PROBE_BATCHES: _on_probe_batches,
            RUN_VERIFIED: self._on_run_verified,
        }
        handler = handlers.get(ev.type)
        if handler is not None:
            handler(ev, info)

    def _on_run_started(self, ev: Event, info: dict[str, Any]) -> None:
        info["started_at"] = ev.time
        info["lictor_version"] = ev.data.get("lictor_version", "0.1.0")
        info["cli_version"] = ev.data.get("cli_version", info["cli_version"])
        info["profile"] = ev.data.get("profile", info["profile"])
        # A journal without the field, from before ADR-0007, had no `check` controls.
        listed = ev.data.get("check_controls", [])
        info["check_controls"] = [
            _check_control_line(c)
            for c in (listed if isinstance(listed, list) else [])
            if isinstance(c, dict)
        ]
        info["blind_spots"] = blind_spot_lines(ev.data.get("blind_spots"))
        info["declared"] = declared_lines(ev.data.get("blind_spots"))
        info["proof"] = proof_from_record(ev.data.get("proof"))
        info["unattended_start"] = unattended_start(ev.data.get("assertion"))
        info["person_tests"].started(ev.data)
        info["harness"].run_started(ev.data)
        info["run_stage"].started(ev.data, _check_control_line)
        # What the start did on HEAD counts as one more verification's (0.38.3).
        if used := uses_from_record(ev.data.get("services")):
            info["service_verifications"].append(used)

    def _on_spec_loaded(self, ev: Event, info: dict[str, Any]) -> None:
        scens = ev.data.get("scenarios", [])
        if isinstance(scens, list):
            for s in scens:
                if isinstance(s, dict):
                    sid = str(s.get("id", ""))
                    if sid:
                        info["scenarios"][sid] = {
                            **_new_owner(),
                            "name": str(s.get("name", "")),
                            "file": str(s.get("file", "")),
                        }
                        self._previous_green(sid, s.get("green"), info)

    def _previous_green(self, sid: str, green: object, info: dict[str, Any]) -> None:
        """Show a scenario green from an earlier commit, and whether a person registered it."""
        if not isinstance(green, dict):
            return
        commit = str(green.get("commit", "-"))
        info["scenarios"][sid]["earlier"] = True
        info["scenarios"][sid]["status"] = "green"
        info["scenarios"][sid]["commit"] = commit
        line = _registered_line(sid, commit, green)
        if line:
            info[_asserted_list(green.get("asserted_via"))].append(line)

    def _on_scenario_green(self, ev: Event, info: dict[str, Any]) -> None:
        sid = ev.scenarioid
        _note_external(info["external_greens"], ev)
        commit = str(ev.data.get("commit", ""))[:12]
        released = ev.data.get("quarantined")
        origin = GreenOrigin.of(ev.data.get("origin"))
        if sid and isinstance(released, str):
            # It left its quarantine (S70): no longer counted there, and told apart.
            left = info["quarantines"].pop(sid, {})
            info["released"].append(_released_line(sid, released, ev.data, commit, left))
        else:
            if ev.data.get("proof") == "interface":
                info["person_tests"].second_run(_registered_where(ev.data), ev.data.get("waited"))
            told = _without_agent_line(f"- **{sid}**", ev.data, origin, commit)
            if told is not None:
                info[told[0]].append(told[1])
        if sid and not ev.data.get("collateral"):
            info["green_rewrites"].green(sid, ev.data)
        if sid and sid in info["scenarios"]:
            _mark_green(info["scenarios"][sid], ev.data, already_met=_already_met(ev.data, origin))
            info["conflicts"].scenario(sid, "verde")

    @staticmethod
    def _on_scenario_asserted(ev: Event, info: dict[str, Any]) -> None:
        """A green asserted at this run's pause (0.33.0): green, told apart, and how."""
        sid = ev.scenarioid
        commit = str(ev.data.get("commit", "-"))
        if not sid:
            return
        _note_external(info["external_asserted"], ev)
        info["asserted_kinds"][sid] = str(ev.data.get("kind", ""))
        info["person_tests"].second_run(_registered_where(ev.data), ev.data.get("waited"))
        via = ev.data.get("via")
        if sid in info["scenarios"]:
            info["scenarios"][sid].update(
                status="green", commit=commit, asserted=True, asserted_via=via
            )
            info["conflicts"].scenario(sid, "verde")
        if via == "unattended":
            info["unattended_now"] += 1
        how = asserted_how(ev.data.get("by"), via)
        info[_asserted_list(via)].append(
            f"- **{sid}**: {how} en esta ejecución en `{commit[:12]}`{how_note(via)}"
            f"{asserted_by_note(ev.data)}; Lictor no lo ha probado: "
            f"{ev.data.get('interface') or '-'}"
        )

    @staticmethod
    def _on_assertion_decided(ev: Event, info: dict[str, Any]) -> None:
        """What the person didn't assert at the pause; a repeated decision replaces the last."""
        decision = AssertionDecision.of(ev.data)
        if decision is not None:
            info["declined"] = list(decision.declined)

    def _on_scenario_quarantined(self, ev: Event, info: dict[str, Any]) -> None:
        sid = ev.scenarioid
        if sid:
            if sid in info["scenarios"]:
                info["scenarios"][sid]["status"] = "quarantined"
            info["conflicts"].scenario(sid, "cuarentena")
            info["quarantines"][sid] = {
                "reason": str(ev.data.get("reason", "cuarentena")),
                "last_error": str(ev.data.get("last_error") or ev.data.get("details") or ""),
                # The idle attempts in a row, and what the agent answered last (0.36.0).
                "idle_attempts": ev.data.get("idle_attempts"),
                "answer": ev.data.get("answer"),
            }

    @staticmethod
    def _on_conflict_decided(ev: Event, info: dict[str, Any]) -> None:
        """The person's decision on the sealed conflict; a repeated one replaces the last."""
        info["held"].decided(ev.data)
        decision = Decision.of(ev.data)
        if decision is not None:
            info["conflicts"].decided(decision_clause(decision))

    def _on_run_stopped(self, ev: Event, info: dict[str, Any]) -> None:
        if ev.data.get("pause") == SEALED_CONFLICT:
            info["conflicts"].paused()
        info["finished_at"] = ev.time
        raw_exit = ev.data.get("exit_code", 0)
        if isinstance(raw_exit, (int, str)):
            info["exit_code"] = int(raw_exit)
        info["exit_reason"] = str(ev.data.get("reason", "") or "")

    def _on_driver_sealed(self, ev: Event, info: dict[str, Any]) -> None:
        _note_red_check(info, "sellado", ev)
        info["person_tests"].second_run("al sellar el driver", ev.data.get("waited"))
        info["conflicts"].sealed(ev.data.get("conflict"))
        info["driver_seen"] = True
        info["driver"]["status"] = "sellado"
        info["driver"]["commit"] = str(ev.data.get("commit", "-"))
        # The lists the seal names: what it exempted, retired, and was sealed without (0.33.0).
        _note_lists(info, ev.data, ("driver_exempt", "retired", "to_assert"))
        info["driver_names"].extend(_created_lines(ev.data))
        info["driver_sealed"] = True
        attempt = ev.data.get("attempt")
        info["sealed_attempt"] = attempt if isinstance(attempt, int) else None
        info["stub_impostors"] = ev.data.get("stub_impostors")
        info["red_only"] = red_only(ev.data)
        unchecked = ev.data.get("stub_unchecked")
        if isinstance(unchecked, list) and unchecked:
            info["stub_unchecked"] = [str(sid) for sid in unchecked]
            info["unchecked_why"] = str(ev.data.get("unchecked_why", "") or "")

    def _on_driver_checked(self, ev: Event, info: dict[str, Any]) -> None:
        _note_red_check(info, "comprobado", ev)
        info["person_tests"].second_run("al comprobar el driver sellado", ev.data.get("waited"))
        # What the sealed driver's red check leaves to assert again, as the seal named it (I2).
        _note_lists(info, ev.data, ("to_assert",))
        info["driver_seen"] = True
        info["driver"]["status"] = "comprobado"

    @staticmethod
    def _on_probe_crowded(ev: Event, info: dict[str, Any]) -> None:
        info["probe_crowded"] = crowded_from_record(ev.data.get("crowded")) or ()

    def _on_driver_measured(self, ev: Event, info: dict[str, Any]) -> None:
        info["service_red"].extend(uses_from_record(ev.data.get("services")))
        measures = measures_from_record(ev.data)
        if measures is not None:
            attempt = ev.data.get("attempt")
            step = ev.data.get("step")
            info["driver_measures"].append(
                (attempt if isinstance(attempt, int) else 0, str(step or ""), measures)
            )

    def _on_driver_rejected(self, ev: Event, info: dict[str, Any]) -> None:
        _note_red_check(info, f"rechazado ({ev.data.get('reason')})", ev)
        info["conflicts"].rejected(ev.data.get("attempt"))
        info["driver_seen"] = True
        if ev.data.get("final"):
            info["driver"]["status"] = "rechazado"
        info["rejected_drivers"].append(
            f"- {attempt_label(ev.data.get('attempt'), capital=True)}: {ev.data.get('reason')} "
            f"(`{ev.data.get('error_path')}`)"
        )

    def _on_scenario_reopened(self, ev: Event, info: dict[str, Any]) -> None:
        info["reopened"].append(
            f"- **{ev.scenarioid}**: su especificación cambió desde el verde de "
            f"`{str(ev.data.get('commit', ''))[:12]}`"
        )

    def _on_scenario_reregistered(self, ev: Event, info: dict[str, Any]) -> None:
        sid = ev.scenarioid
        commit = str(ev.data.get("commit", "-"))
        if sid and sid in info["scenarios"]:
            info["scenarios"][sid]["status"] = "green"
            info["scenarios"][sid]["commit"] = commit
        info["reregistered"].append(
            f"- **{sid}**: sigue pasando con la especificación nueva; registrado sin agente "
            f"en `{commit[:12]}`"
        )

    def _on_run_verified(self, ev: Event, info: dict[str, Any]) -> None:
        """The controls of the run's end, once over its HEAD (0.38.0): they count in the
        durations, the scores and the skipped cases as any execution does."""
        info["run_stage"].verified(ev.data)
        # The services its commands needed count as one more verification's (0.38.1).
        if used := uses_from_record(ev.data.get("services")):
            info["service_verifications"].append(used)
        controls = recorded_controls(ev.data.get("controls"))
        _note_durations(info, controls, None)
        _note_between(info, controls, None)
        for control_id, recorded in controls.items():
            where = f"**{control_id}** (final del run)"
            self._process_control(info, where, recorded, controls)
            _note_skipped_cases(info["skipped_cases"], control_id, where, recorded)

    def _on_unexecuted(self, ev: Event, info: dict[str, Any]) -> None:
        info["unexecuted"] = unexecuted_from_record(ev.data)

    def _on_run_finished(self, ev: Event, info: dict[str, Any]) -> None:
        info["reached_finish"] = True
        self._on_run_stopped(ev, info)
        info["person_tests"].finished(ev.data)
        info["run_stage"].finished(ev.data)
        info["conflicts"].stopped(ev.data.get("exit_code"))
        totals = ev.data.get("totals", {})
        if isinstance(totals, dict):
            info["totals"] = totals
        info["design_open"] = design_of(ev.data.get("design_open"), ev.data.get("design_gap"))
        info["pyramid"] = pyramid_from_record(ev.data.get("pyramid"))

    @staticmethod
    def _on_consolidated(ev: Event, info: dict[str, Any]) -> None:
        """An attempt of the consolidation, or why it stopped (0.36.0); a stop before any
        attempt only by the budget, as the terminal (0.38.2)."""
        if not told_record(ev.data):
            return
        info["consolidation"]["lines"].extend(consolidation_lines(ev.data))
        # The reasons it declared, which «Diseño» tells after the refactors' (0.36.0).
        for finding in findings_of(ev.data.get("open")) or ():
            if finding.reason:
                info["consolidation"]["reasons"][finding.key] = finding.reason
        commit = ev.data.get("commit")
        if isinstance(commit, str) and commit:
            info["consolidation"]["commit"] = commit

    def _on_agent_denied(self, ev: Event, info: dict[str, Any]) -> None:
        denials = ev.data.get("denials")
        if not isinstance(denials, list):
            return
        where = _call_where(ev)
        for denial in denials:
            if isinstance(denial, dict):
                tool = str(denial.get("tool", "")) or "?"
                line = f"- **{where}**: {tool} {_denied_target(denial)}"
                info["denials"].append(line.rstrip())

    def _on_scenario_refactored(self, ev: Event, info: dict[str, Any]) -> None:
        if ev.scenarioid:
            refactor = _refactor_of(info, ev.scenarioid)
            refactor["status"] = str(ev.data.get("outcome", "") or "")
            refactor["failed_at"] = str(ev.data.get("failed_at") or "")
            refactor["commit"] = str(ev.data.get("commit") or "-")
            refactor["rewritten"] = Rewritten.of(ev.data.get("rewritten"))
            refactor["added"] = Added.of(ev.data.get("added"))
            refactor["skipped"] = skip_reason_of(ev.data.get("skipped"))
            refactor["outside"] = Outside.of(ev.data.get("outside"))
            refactor["open"] = findings_of(ev.data.get("open"))
            refactor["open_error"] = str(ev.data.get("open_error") or "")

    def _process_agent_finished(self, ev: Event, info: dict[str, Any]) -> None:
        role = str(ev.data.get("role", "") or "")
        _note_versions(info, role, ev.data)
        info["harness"].finished(_call_where(ev), role, ev.data)
        if ev.data.get("phase") == CONSOLIDATION:
            # The consolidation's call: the refactor's role, no scenario and no driver (0.36.0).
            if ev.data.get("status") == "not_started":
                info["not_started"] += 1
                return
            info["turns"].add(_turns_call(role, None, ev.data))
            _add_call(info["consolidation"], ev.data, count_attempt=False)
            return
        sid = ev.scenarioid
        if sid is None:
            info["driver_seen"] = True
        info["conflicts"].finished(sid, role, ev.data.get("attempt"), ev.data.get("conflict"))
        if ev.data.get("status") == "not_started":
            # Its process never ran: no call of the agent, told apart so the journal adds up (S41).
            info["not_started"] += 1
            return
        info["turns"].add(_turns_call(role, sid, ev.data))
        info["by_model"].add(ev.data)
        scen = info["driver"] if sid is None else info["scenarios"].get(sid)
        if sid is not None and role == REFACTOR_ROLE:
            scen = _refactor_of(info, sid)
        if scen is not None:
            _add_call(scen, ev.data, count_attempt=role != REFACTOR_ROLE)

    def _process_verify_finished(self, ev: Event, info: dict[str, Any]) -> None:
        """A verification of a scenario's attempt, of its refactor or of the consolidation
        (0.36.0): one body for all, so nothing they measured drops by omission."""
        sid = ev.scenarioid
        controls = recorded_controls(ev.data.get("controls"))
        acceptance = acceptance_from_record(ev.data.get("acceptance"))
        refactor = ev.data.get("role") == REFACTOR_ROLE
        attempt = ev.data.get("attempt")
        if ev.data.get("ok") and isinstance(attempt, int):
            info["turns"].verified(REFACTOR_ROLE if refactor else "implement", sid, attempt)
        name, label, owner = _verification_of(info, ev, refactor=refactor)
        info["held"].verified(name, ev.data)
        # A verification without services adds nothing to the report's «Servicios».
        info["service_verifications"].append(uses_from_record(ev.data.get("services")))
        if owner is not None:
            owner["verify_ms"] += recorded_duration(controls, acceptance)
        _note_durations(info, controls, acceptance)
        _note_between(info, controls, acceptance)
        info["run_stage"].verification(controls)

        # A refactor's failure costs no attempt: it is told in its own section.
        failed_at = ev.data.get("failed_at")
        if not ev.data.get("ok") and not refactor and failed_at:
            info["failed_cost"].add(str(failed_at), recorded_duration(controls, acceptance))
        _note_trend(info, acceptance)

        attempt = f"{attempt} ({label})" if refactor else attempt
        outcome = _verified_outcome(ev.data) + _note_fix(info, name, attempt, ev.data)
        info["repairs"].verified(sid, ev.data)
        outcome += info["repairs"].note(sid, ev.data)
        info["attempts"].append(f"| {name} | {attempt} | {outcome} | {_error_cell(ev.data)} |")
        info["person_tests"].second_run(f"de {name}, intento {attempt}", ev.data.get("waited"))

        for control_id, recorded in controls.items():
            where = f"**{control_id}** ({name}, intento {attempt})"
            self._process_control(info, where, recorded, controls)
            _note_skipped_cases(info["skipped_cases"], control_id, where, recorded)
        if ev.data.get("ok"):
            _note_api(info, controls)

    @staticmethod
    def _process_control(
        info: dict[str, Any],
        where: str,
        recorded: RecordedControl,
        verification: Mapping[str, RecordedControl],
    ) -> None:
        """Show each result by what happened to it: skipped, not run, tampered, judged or read."""
        match recorded:
            case RecordedSkipped(reason=reason):
                info["skipped_controls"].append(f"- {where}: {reason}")
                return
            case RecordedNotExecuted(reason=reason):
                result, score = f"fallo, no se ejecutó: {reason}", ""
            case RecordedExecuted(judgement=RecordedUnjudged()):
                result, score = "manipuló el estado; sin veredicto", ""
            case RecordedExecuted(judgement=RecordedJudged() as judged):
                result = "correcto" if judged.passed else "fallo"
                score = _judged_score(judged)
                if score:
                    info["scores"].append(f"- {where}: {result}{score}")
            case RecordedRead(reads=reads) as read:
                verdict = "correcto" if read.passed else f"fallo: {read.reason or 'sin motivo'}"
                result = f"lee {reads}, {verdict}"
                score = f", {describe_score(read.score)}" if read.score else ""
                if score and recorded_from_failed_run(read, verification):
                    score += failed_run_mark(reads)
                if score:
                    # As a command control's: the verdict and the score once. The reason of a
                    # minimum not met already carries the score; it stays in error.txt.
                    passed = "correcto" if read.passed else "fallo"
                    info["scores"].append(f"- {where}: lee {reads}, {passed}{score}")
            case _:
                return
        if recorded.mode == "measure":
            ran = recorded.ran if isinstance(recorded, RecordedExecuted) else None
            how = f", código {ran.exit_code}, salida en `{ran.output_path}`" if ran else ""
            info["measures"].append(f"- {where}: {result}{score}{how}")

    def _format_markdown(self, info: dict[str, Any]) -> str:
        greens = sum(1 for s in info["scenarios"].values() if s["status"] == "green")
        quarantined = len(info["quarantines"])
        held = info["held"].section_lines(_greens(info))
        held_count = len(info["held"].waiting(_greens(info)))
        waiting = _to_assert_waiting(info)
        pending = len(info["scenarios"]) - greens - quarantined - held_count
        refactors = list(info["refactors"].values())
        consolidation = info["consolidation"]
        owners = _owners(info)
        totals = _owner_totals(owners)
        split = calls_by_role(
            driver=info["driver"]["calls"],
            implement=_calls_of(info["scenarios"].values()),
            refactor=_calls_of([*refactors, consolidation]),
        )

        lines = [
            "# Informe de ejecución de Lictor",
            "",
            "## Resumen",
            *([f"- **Ejecución**: {info['run_id']}"] if info.get("run_id") else []),
            f"- **Escenarios en verde**: {greens}",
            f"- **Escenarios en cuarentena**: {quarantined}",
            *_held_summary(held_count),
            *_released_summary(info),
            f"- **Escenarios pendientes**: {pending}{pending_detail(waiting, info['declined'])}",
            f"- **Código de salida**: {info['exit_code']}",
            *([f"- **Motivo**: {info['exit_reason']}"] if info["exit_reason"] else []),
            f"- **Llamadas al agente**: {totals['calls']}{split}{_not_started(info)}",
            f"- **Coste total**: {cost_text(float(totals['cost_usd']), _COST_DECIMALS)}",
            f"- **Duración total**: {_total_duration(info)}",
            *info["conflicts"].summary_lines(),
            *info["green_rewrites"].summary_lines(),
            *_fix_summary(info["fixes"]),
            *info["budgets"].summary_lines(),
            *_unattended_summary(info),
            *_uncalled_summary(info),
            *_proof_summary(info["proof"], info["unattended_start"]),
            *_external_summary(info),
        ]
        lines.extend(
            [
                *_section("Conflictos declarados", info["conflicts"].section_lines()),
                *_section(DECISIONS_TITLE, decision_lines(info["decisions"])),
            ]
        )
        lines.extend(["", "## Escenarios", *_scenario_table(info, owners, totals)])

        lines.extend(["", "## Por fichero", *_file_lines(info, float(totals["cost_usd"]))])

        lines.extend(["", "## Cuarentenas", *_quarantine_lines(info)])
        lines.extend(_section("Retenidos", held))
        lines.extend(_section("Salieron de cuarentena", _released_lines(info)))
        lines.extend(_section("Arreglos de Lictor", _fix_lines(info)))
        lines.extend(_section(PERSON_TESTS_TITLE, info["person_tests"].lines(_greens(info))))

        lines.extend(["", "## Comprobaciones del rojo", *_red_check_lines(info)])
        lines.extend(_green_sections(info))
        lines.extend(
            _section(
                "Código anterior reescrito por la implementación",
                info["green_rewrites"].section_lines(),
            )
        )
        lines.extend(
            [
                *["", "## Refactors", *_refactor_lines(info)],
                *_section("Consolidación", _consolidation_section(info)),
                *_design_section(info),
            ]
        )

        lines.extend(["", "## Denegaciones"])
        lines.extend(denial_lines(info["denials"]))

        lines.extend(_attempt_sections(info))

        lines.extend(_agent_sections(info, self._suggestions(info)))
        lines.extend(_section(RUN_STAGE_TITLE, info["run_stage"].lines()))
        lines.extend(["", "## Controles solo en `lictor check`"])
        lines.extend(
            info["check_controls"] or ["- *Ninguno: todos los controles corren en cada intento.*"]
        )

        lines.extend(
            [
                "",
                "## Lo que los controles no ven",
                *_blind_spot_section(info),
                *["", "## API pública", *_api_section(info["api"], info["api_cited"])],
                *["", f"## {UNEXECUTED_TITLE}", *_unexecuted_section(info)],
            ]
        )

        lines.extend(
            _section(
                "Servicios", services_report(info["service_verifications"], info["service_red"])
            )
        )

        lines.extend(["", "## Controles en medición"])
        lines.extend(info["measures"] or ["- *Ningún control en medición.*"])

        lines.extend(
            [
                "",
                "## Puntuaciones",
                *(info["scores"] or ["- *Ningún control registró puntuación.*"]),
            ]
        )

        lines.extend(["", "## Controles omitidos"])
        lines.extend(info["skipped_controls"] or ["- *Ningún control omitido.*"])

        lines.extend(
            [
                "",
                "## Casos omitidos",
                *_skipped_case_lines(info["skipped_cases"]),
                *_section("Entre órdenes", info["between_commands"].lines()),
            ]
        )

        lines.extend(["", "## Drivers rechazados"])
        lines.extend(info["rejected_drivers"] or ["- *Ningún driver rechazado.*"])

        lines.extend(
            [
                "",
                "## Medidas del driver",
                *_driver_measure_lines(
                    info["driver_measures"], classified=not _has_gap(info, RED_WITHOUT_KIND)
                ),
            ]
        )

        lines.extend(["", "## Integridad de la bitácora"])
        lines.extend(_journal_lines(info["journal_damage"]))

        lines.extend(["", "## Integridad de la evidencia", *_evidence_lines(info)])

        lines.extend(
            [
                "",
                "## Versiones",
                f"- **Lictor**: {info['lictor_version']}",
                f"- **CLI**: {info['cli_version']}",
                f"- **Modelos**: {', '.join(info['by_model'].models()) or UNKNOWN_MODEL}",
                f"- **Perfil**: {info['profile']}",
            ]
        )

        if info["prompt_shas"]:
            lines.append("- **Plantillas de prompt**:")
            for role, sha in sorted(info["prompt_shas"].items()):
                lines.append(f"  - `{role}`: {sha}")

        lines.append("")
        return "\n".join(lines)


_MODEL_SPEND_HEADER: Final = (
    "| Papel | Modelo | Esfuerzo | Llamadas | Turnos | Coste |",
    "|---|---|---|---|---|---|",
)


def _agent_sections(info: Mapping[str, Any], suggested: Sequence[str] = ()) -> list[str]:
    """How long the controls took, with what could run at the run's end (0.38.0), and what the
    agent spent, its turns and its harness."""
    return [
        *["", "## Duración de los controles", *info["durations"].lines()],
        *(["", *suggested] if suggested else []),
        *["", "## Presupuesto de la suite", *info["budgets"].lines()],
        *["", "## Pirámide de tests", *_pyramid_section(info)],
        *["", "## Por papel y modelo", *_model_spend_lines(info["by_model"])],
        *["", "## Turnos del agente", *info["turns"].lines(whole_run_ms(info["acceptance_ms"]))],
        *["", f"## {HARNESS_TITLE}", *info["harness"].lines()],
        *["", f"## {START_CONTEXT_CHECK}", *start_context_lines(info["start_context"])],
    ]


def _model_spend_lines(by_model: SpendByModel) -> list[str]:
    """Calls, turns and cost of each role by model and effort: runs with other models compare."""
    rows = by_model.rows()
    if not rows:
        return ["- *Ninguna llamada al agente.*"]
    return [
        *_MODEL_SPEND_HEADER,
        *(
            f"| {role_text(role)} | {model} | {effort or '—'} | {spend.calls} | "
            f"{spend.turns} | {cost_text(spend.cost_usd, _COST_DECIMALS)} |"
            for (role, model, effort), spend in rows
        ),
    ]


def _held_summary(held: int) -> list[str]:
    """«Escenarios retenidos» in «Resumen», only when the person held any (0.32.0)."""
    return [f"- **Escenarios retenidos**: {held}"] if held else []


def _greens(info: Mapping[str, Any]) -> list[str]:
    return [sid for sid, s in info["scenarios"].items() if s["status"] == "green"]


def _has_gap(info: Mapping[str, Any], code: str) -> bool:
    proof: ProofLevel | None = info["proof"]
    return proof is not None and any(gap.code == code for gap in proof.gaps)


def _proof_summary(proof: ProofLevel | None, unattended: str = "") -> list[str]:
    """The level of proof in the summary, and what it doesn't check right after (ADR-0020).
    Beside it, a start whose `lictor.json` allows an assertion without a terminal (0.38.2).

    A run from before 0.23.0 kept no level, and none is said.
    """
    told = [f"- {unattended_line(unattended)}"] if unattended else []
    if proof is None:
        return told
    return [
        f"- **Nivel de prueba**: {level_name(proof.level)}",
        *told,
        "",
        "## Lo que este nivel no comprueba",
        *(f"- {line}" for line in unchecked_lines(proof)),
    ]


def _unexecuted_section(info: Mapping[str, Any]) -> list[str]:
    """What the run changed that no control executed (H2 of 0.20.0), or why it isn't said."""
    found = info["unexecuted"]
    if isinstance(found, UnexecutedChanges):
        return unexecuted_lines(found)
    if isinstance(found, str):
        return [f"- No se puede saber: {found}"]
    if not info["reached_finish"]:
        return ["- *El run no ha terminado: se dirá cuando termine.*"]
    return ["- *El run no movió la rama.*"]


def _attempt_sections(info: dict[str, Any]) -> list[str]:
    """The failed attempts by level and, if any attempt was verified, the table of them."""
    lines = ["", "## Intentos fallidos por nivel", *info["failed_cost"].lines()]
    if info["attempts"]:
        lines.extend(["", "## Verificaciones", "| Escenario | Intento | Resultado | Error |"])
        lines.extend(["|---|---|---|---|", *info["attempts"]])
    return lines


def _pyramid_section(info: Mapping[str, Any]) -> list[str]:
    """The layers of the last verification that passed, the acceptance's growth in the run, and
    how much of the run went to running tests (0.38.0). It only reads: nothing depends on it."""
    pyramid: Pyramid | None = info["pyramid"]
    if pyramid is not None:
        lines = pyramid_lines(pyramid)
    elif info["reached_finish"]:
        lines = ["- *Ninguna verificación aceptada: no hay pirámide que medir.*"]
    else:
        lines = ["- *El run no ha terminado: se dirá cuando termine.*"]
    trend = trend_of(info["trend"])
    owners = _owner_totals(
        [
            *info["scenarios"].values(),
            info["driver"],
            *info["refactors"].values(),
            info["consolidation"],
        ]
    )
    time_line = time_in_tests_line(
        int(owners["verify_ms"]),
        sum(took for _, took in info["red_checks"]),
        info["turns"].whole_acceptance_runs,
        whole_run_ms(info["acceptance_ms"]),
        info["run_stage"].took_ms,
    )
    return [*lines, "", *([trend.line()] if trend else []), time_line]


def _registered_where(data: Mapping[str, object]) -> str:
    """Where the second run of a green registered without an agent ran (ADR-0026)."""
    return "al registrar" if data.get("moment") == "register" else "al final de la ejecución"
