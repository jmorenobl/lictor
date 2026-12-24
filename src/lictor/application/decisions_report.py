"""What `report.md` tells of what the agents decided where the specification is silent (0.39.0).

Only the decisions that stand (`AcceptedDecisions`): a person reads them, and nothing else does.
"""

from collections.abc import Iterable

from lictor.domain.declared_decisions import AcceptedDecisions, CallDecisions
from lictor.domain.model import Decision

TITLE = "Decisiones del agente donde la especificación calla"
_INHERITED = "Declaradas por un intento anterior que este reparó; pueden no seguir en el código:"
_NOTE = "*Lictor las transporta, no las juzga: llévalas a los documentos de tu proyecto si valen.*"


def decision_lines(accepted: AcceptedDecisions) -> list[str]:
    """The sealed driver's, then each green's by its scenario; nothing without any."""
    owners = [
        ("**Driver**", accepted.driver),
        *(
            (f"**{sid}**{_along(accepted.along.get(sid, []))}", found)
            for sid, found in sorted(accepted.scenarios.items())
        ),
    ]
    lines = [line for owner, found in owners for line in _owner_lines(owner, found)]
    return [_NOTE, "", *lines] if lines else []


def _along(collaterals: Iterable[str]) -> str:
    named = ", ".join(collaterals)
    return f" (también puso en verde {named})" if named else ""


def _owner_lines(owner: str, found: CallDecisions) -> list[str]:
    """Its own decisions, and under them those of the attempts it repaired; nothing without any."""
    own = [f"  - {_text(decision)}" for decision in found.own]
    inherited = [f"    - {_text(decision)}" for decision in found.inherited]
    told = [*own, *([f"  - {_INHERITED}", *inherited] if inherited else [])]
    return [f"- {owner}:", *told] if told else []


def _text(decision: Decision) -> str:
    return f"{decision.what}{_where(decision)}"


def _where(decision: Decision) -> str:
    return f" (`{decision.where.replace('`', "'")}`)" if decision.where else ""
