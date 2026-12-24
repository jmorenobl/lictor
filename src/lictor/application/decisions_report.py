"""What `report.md` tells of what the agents decided where the specification is silent (0.39.0).

Only the decisions that stand (`AcceptedDecisions`): a person reads them, and nothing else does.
"""

from collections.abc import Iterable

from lictor.domain.declared_decisions import AcceptedDecisions
from lictor.domain.model import Decision

TITLE = "Decisiones del agente donde la especificación calla"
_NOTE = "*Lictor las transporta, no las juzga: llévalas a los documentos de tu proyecto si valen.*"


def decision_lines(accepted: AcceptedDecisions) -> list[str]:
    """The sealed driver's, then each green's by its scenario; nothing without any."""
    owners = [("**Driver**", accepted.driver)] if accepted.driver else []
    owners += [
        (f"**{sid}**{_along(accepted.along.get(sid, []))}", found)
        for sid, found in sorted(accepted.scenarios.items())
    ]
    lines = [line for owner, found in owners for line in _owner_lines(owner, found)]
    return [_NOTE, "", *lines] if lines else []


def _along(collaterals: Iterable[str]) -> str:
    named = ", ".join(collaterals)
    return f" (también puso en verde {named})" if named else ""


def _owner_lines(owner: str, found: Iterable[Decision]) -> list[str]:
    return [f"- {owner}:", *(f"  - {decision.what}{_where(decision)}" for decision in found)]


def _where(decision: Decision) -> str:
    return f" (`{decision.where.replace('`', "'")}`)" if decision.where else ""
