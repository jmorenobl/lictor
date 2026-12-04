"""How many turns each role's calls took against their limit, and what the cut ones cost.

The turns of an implementation call grow with the project, and a call cut by its limit is lost
when its tree doesn't verify: in a real project two runs lost 3.74 $ and 9.18 $ that way while
nothing said how close the calls came. Each role shares one limit, `backend.max_turns`, so the
section says it by role: raising it for the implementer raises it for the driver too. It also
counts how many times the agent ran the whole acceptance, which its loop should do once.
"""

from dataclasses import dataclass, field
from typing import Final

from lictor.domain.progress import cost_text

# A call at this share of its limit or past it is close to being cut.
NEAR_SHARE: Final = 0.8

_ROLE_TEXT: Final = {"driver": "driver", "implement": "implementación", "refactor": "refactor"}
_HEADER: Final = (
    "| Papel | Llamadas | Turnos (máximo) | Límite | Desde el 80 % | Cortadas | "
    "Coste de las cortadas | Aceptación entera |",
    "|---|---|---|---|---|---|---|---|",
)


@dataclass
class RoleTurns:
    """The calls of one role in a run."""

    calls: int = 0
    most: int = 0
    limit: int = 0  # 0 when the journal doesn't say it, as one written before 0.29.0
    near: int = 0  # calls at NEAR_SHARE of their limit or past it, the cut ones among them
    cut: int = 0
    cut_cost: float = 0.0
    whole_acceptance: int = 0


@dataclass(frozen=True)
class TurnsCall:
    """What one finished call says of its turns."""

    role: str
    turns: int
    limit: int
    cut: bool
    cost_usd: float
    whole_acceptance: int = 0


@dataclass
class Turns:
    """Each role's calls, as the journal's finished calls give them."""

    _by_role: dict[str, RoleTurns] = field(default_factory=dict)

    def add(self, call: TurnsCall) -> None:
        role = self._by_role.setdefault(call.role, RoleTurns())
        role.calls += 1
        role.most = max(role.most, call.turns)
        role.limit = max(role.limit, call.limit)
        if call.cut or (call.limit and call.turns >= NEAR_SHARE * call.limit):
            role.near += 1
        if call.cut:
            role.cut += 1
            role.cut_cost += call.cost_usd
        role.whole_acceptance += call.whole_acceptance

    def lines(self) -> list[str]:
        """The section of `report.md`: a row for each role, and a warning if any came close."""
        roles = [(name, self._by_role[name]) for name in _ROLE_TEXT if name in self._by_role]
        if not roles:
            return ["- *Ninguna llamada al agente.*"]
        rows = [_row(name, role) for name, role in roles]
        near = sum(role.near for _, role in roles)
        if not near:
            return [*_HEADER, *rows]
        return [*_HEADER, *rows, "", _warning(near)]


def _row(name: str, role: RoleTurns) -> str:
    limit = str(role.limit) if role.limit else "—"
    return (
        f"| {_ROLE_TEXT[name]} | {role.calls} | {role.most} | {limit} | {role.near} | "
        f"{role.cut} | {cost_text(role.cut_cost)} | {role.whole_acceptance} |"
    )


def _warning(near: int) -> str:
    calls = "1 llamada llegó" if near == 1 else f"{near} llamadas llegaron"
    return (
        f"- ⚠ {calls} al 80 % de su límite de turnos o lo pasaron. Un intento cortado se pierde "
        "si su árbol no pasa la verificación: valora subir `backend.max_turns`, que es el mismo "
        "para el driver, la implementación y el refactor."
    )
