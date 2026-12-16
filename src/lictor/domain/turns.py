"""How many turns each role's calls took against their limit, and what the cut ones cost.

The turns of an implementation call grow with the project, and a call cut by its limit is lost
when its tree doesn't verify: in a real project two runs lost 3.74 $ and 9.18 $ that way while
nothing said how close the calls came. A turn is a model call, the unit the backend's limit
counts, and each role has its own limit (`backend.max_turns.<role>`), so the section says it by
role and its warning names the key of each role that came close. It also counts how many times
the agent ran the whole acceptance, which its loop should do once.
"""

from dataclasses import dataclass, field
from typing import Final

from lictor.domain.model import AGENT_ROLES, ROLE_TEXT, AgentRole, TurnLimits
from lictor.domain.progress import cost_text, duration_text

# A call at this share of its limit or past it is close to being cut.
NEAR_SHARE: Final = 0.8
# `doctor`'s line with each role's limit: never a warning.
TURN_LIMITS_CHECK: Final = "Turnos por llamada"

_HEADER: Final = (
    "| Papel | Llamadas | Turnos (máximo) | Límite | Desde el 80 % | Cortadas | Perdidas | "
    "Coste perdido | Aceptación entera | Turnos de subagentes |",
    "|---|---|---|---|---|---|---|---|---|---|",
)

# Which attempt a call was: its role, scenario and attempt, as its verification names it.
Attempt = tuple[str, str | None, int]


@dataclass
class RoleTurns:
    """The calls of one role in a run."""

    calls: int = 0
    most: int = 0
    limit: int = 0  # 0 when the journal doesn't say it, as one written before 0.29.0
    near: int = 0  # calls at NEAR_SHARE of their limit or past it, the cut ones among them
    cut: dict[Attempt, float] = field(default_factory=dict)  # each cut call, and its cost
    whole_acceptance: int = 0
    subagents: int = 0  # the model calls of its subagents, which no limit of Lictor's counts


@dataclass(frozen=True)
class TurnsCall:
    """What one finished call says of its turns."""

    role: str
    turns: int
    limit: int
    cut: bool
    cost_usd: float
    whole_acceptance: int = 0
    scenario: str | None = None
    attempt: int = 0
    subagent_turns: int = 0  # its subagents' model calls, apart from `turns` (0.37.0)


@dataclass
class Turns:
    """Each role's calls, as the journal's finished calls give them.

    A cut call is lost when its attempt's verification failed or never came: its tree is
    verified like any other (`route_implement`), and one that passes is committed. The driver's
    tree goes to the red check, which names no attempt of the call: its losses aren't told.
    """

    _by_role: dict[str, RoleTurns] = field(default_factory=dict)
    _verified: set[Attempt] = field(default_factory=set)

    def add(self, call: TurnsCall) -> None:
        role = self._by_role.setdefault(call.role, RoleTurns())
        role.calls += 1
        role.most = max(role.most, call.turns)
        role.limit = max(role.limit, call.limit)
        if call.cut or (call.limit and call.turns >= NEAR_SHARE * call.limit):
            role.near += 1
        if call.cut:
            key = (call.role, call.scenario, call.attempt)
            role.cut[key] = role.cut.get(key, 0.0) + call.cost_usd
        role.whole_acceptance += call.whole_acceptance
        role.subagents += call.subagent_turns

    @property
    def whole_acceptance_runs(self) -> int:
        """How many times the agent ran the whole acceptance in its copy, every role's."""
        return sum(role.whole_acceptance for role in self._by_role.values())

    def verified(self, role: str, scenario: str | None, attempt: int) -> None:
        """Note an attempt whose verification passed: a cut call of it wasn't lost."""
        self._verified.add((role, scenario, attempt))

    def lines(self, whole_ms: int | None = None) -> list[str]:
        """The section of `report.md`: a row for each role, and a warning if any came close.

        With `whole_ms`, what one run of the whole acceptance took in the run's verifications,
        each role's runs of it say what they cost, an estimate (0.38.0).
        """
        roles = [(name, self._by_role[name]) for name in AGENT_ROLES if name in self._by_role]
        if not roles:
            return ["- *Ninguna llamada al agente.*"]
        rows = [self._row(name, role, whole_ms) for name, role in roles]
        near = [(name, role.near) for name, role in roles if role.near]
        if not near:
            return [*_HEADER, *rows]
        return [*_HEADER, *rows, "", _warning(near)]

    def _row(self, name: AgentRole, role: RoleTurns, whole_ms: int | None) -> str:
        limit = str(role.limit) if role.limit else "—"
        lost = {key: cost for key, cost in role.cut.items() if key not in self._verified}
        if name == "driver":
            lost_text = "— | —"
        else:
            lost_text = f"{len(lost)} | {cost_text(sum(lost.values()))}"
        return (
            f"| {ROLE_TEXT[name]} | {role.calls} | {role.most} | {limit} | {role.near} | "
            f"{len(role.cut)} | {lost_text} | {_whole_text(role.whole_acceptance, whole_ms)} | "
            f"{role.subagents} |"
        )


def _whole_text(runs: int, whole_ms: int | None) -> str:
    """A role's runs of the whole acceptance and, when the run timed one, about what they cost."""
    if not runs or whole_ms is None:
        return str(runs)
    return f"{runs} (unos {duration_text(runs * whole_ms)})"


def limits_detail(limits: TurnLimits) -> str:
    """What `doctor` says of each role's limit, as `report.md` names the roles."""
    return " · ".join(f"{ROLE_TEXT[role]} {limits.for_role(role)}" for role in AGENT_ROLES)


def _warning(near: list[tuple[AgentRole, int]]) -> str:
    """Name the limit of each role that came close: each role has its own."""
    total = sum(calls for _, calls in near)
    calls = "1 llamada llegó" if total == 1 else f"{total} llamadas llegaron"
    keys = " y ".join(f"`backend.max_turns.{name}`" for name, _ in near)
    return (
        f"- ⚠ {calls} al 80 % de su límite de turnos o lo pasaron (un turno es una llamada al "
        "modelo). Un intento cortado se pierde si su árbol no pasa la verificación: valora "
        f"subir {keys}."
    )
