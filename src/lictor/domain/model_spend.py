"""What each role's calls spent with each model and effort: calls, turns and cost.

Each role may have its own model and effort (`backend.model.<role>`, `backend.effort.<role>`),
so a run's cost is told by role and model: two runs with different choices can then be compared
call for call, which a single total or a split by role alone can't (aip §6.7). The journal's
finished calls carry their role, model and effort; a call whose process never started reached no
model, and counts nowhere here.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final

from lictor.domain.model import AGENT_ROLES

# What an older journal's call, which didn't say its model, is told as.
UNKNOWN_MODEL: Final = "desconocido"

# A row's key: the role, the model and the effort ("" when the call asked none).
SpendKey = tuple[str, str, str]


@dataclass
class ModelSpend:
    """What the calls of one role with one model and effort spent."""

    calls: int = 0
    turns: int = 0
    cost_usd: float = 0.0


def _number(raw: object) -> float:
    return float(raw) if isinstance(raw, (int, float)) and not isinstance(raw, bool) else 0.0


_ROLE_INDEX: Final[dict[str, int]] = {role: index for index, role in enumerate(AGENT_ROLES)}


def _role_order(key: SpendKey) -> tuple[int, str, str]:
    role, model, effort = key
    return _ROLE_INDEX.get(role, len(AGENT_ROLES)), model, effort


@dataclass
class SpendByModel:
    """The finished calls of a run, added up by role, model and effort."""

    _rows: dict[SpendKey, ModelSpend] = field(default_factory=dict)

    def add(self, data: Mapping[str, object]) -> None:
        """Add a finished call, from its event's data; one that never started adds nothing."""
        if data.get("status") == "not_started":
            return
        role = str(data.get("role") or "")
        model = str(data.get("model") or UNKNOWN_MODEL)
        effort = str(data.get("effort") or "")
        row = self._rows.setdefault((role, model, effort), ModelSpend())
        row.calls += 1
        row.turns += int(_number(data.get("turns")))
        row.cost_usd += _number(data.get("cost_usd"))

    def rows(self) -> list[tuple[SpendKey, ModelSpend]]:
        """Each role's rows, in the order of the roles, then by model and effort."""
        return sorted(self._rows.items(), key=lambda item: _role_order(item[0]))

    def models(self) -> list[str]:
        """The models the run's calls used, each once, in the order of the rows."""
        return list(dict.fromkeys(model for (_, model, _), _ in self.rows()))

    def record(self) -> list[dict[str, object]]:
        """The rows as JSON values, for `status --json`."""
        return [
            {
                "role": role,
                "model": model,
                "effort": effort or None,
                "calls": spend.calls,
                "turns": spend.turns,
                "cost_usd": round(spend.cost_usd, 6),
            }
            for (role, model, effort), spend in self.rows()
        ]
