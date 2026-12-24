"""What each call's context held before the agent worked, as a run's journal measured it (0.39.0).

`context_at_start` is the input the main loop's first model call read; the prompt Lictor gave it
is known by its bytes (`prompt.bytes`). What is left over the prompt is never «the harness»: it is
the backend's own system prompt and tools, which nobody can remove, the project's and the user's
instructions, and the person's harness, and nothing tells the first from the last without a call
with an empty harness. So the texts say what was measured, of which run, and promise no saving.

Lictor informs and the person decides (ADR-0028): `doctor` adds what their own configuration can
leave out, in the words of the backend's adapter (`Executor.harness_remedies`).
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, Final

from lictor.domain.harness_record import declaration_from_record
from lictor.domain.model import Event, HarnessDeclaration, HarnessPlugin, McpServer, role_text
from lictor.domain.prompt_budget import estimated_tokens

START_CONTEXT_CHECK: Final = "Contexto de partida"
NO_MEASURE_YET: Final = (
    "aún sin medir: ningún run guardado dejó la medida; la dará el informe del próximo"
)
UNMEASURED: Final = "- *Sin medir: ninguna llamada dejó su contexto y el tamaño de su prompt.*"
DOCTOR_TELLS: Final = (
    "- `lictor doctor` dice qué puedes quitar en tu configuración: Lictor no elige qué se carga."
)
REMEDY_TITLE: Final = "Lo que puedes quitar, en tu configuración: Lictor no elige qué se carga."


@dataclass(frozen=True)
class StartCall:
    """One call that left both facts: the context it started with, and its prompt's size."""

    context: int
    prompt_bytes: int
    role: str = ""
    model: str = ""
    turns: int = 0
    cost_usd: float = 0.0

    @property
    def outside_prompt(self) -> int:
        """The tokens that weren't Lictor's prompt, on the low side: a prompt's are estimated on
        the high one."""
        return max(0, self.context - estimated_tokens(self.prompt_bytes))

    @classmethod
    def of(cls, data: Mapping[str, Any]) -> "StartCall | None":
        """The call an `agent.finished` tells of; None when it lacks either fact."""
        context, prompt = data.get("context_at_start"), data.get("prompt")
        size = prompt.get("bytes") if isinstance(prompt, Mapping) else None
        if not isinstance(context, int) or not isinstance(size, int) or context <= 0:
            return None
        turns, cost = data.get("turns"), data.get("cost_usd")
        return cls(
            context,
            size,
            str(data.get("role") or ""),
            str(data.get("model") or ""),
            turns if isinstance(turns, int) else 0,
            float(cost) if isinstance(cost, int | float) else 0.0,
        )


@dataclass(frozen=True)
class StartContext:
    """What a run's calls started with. `harness` is the run's first declaration, with the most
    that came from the account in one call: it comes and goes between calls (ADR-0028)."""

    run_id: str
    calls: tuple[StartCall, ...]
    # The project's instructions as the run's own start measured them; None: it didn't say.
    instruction_bytes: int | None = None
    harness: HarnessDeclaration | None = None
    account_skills: int = 0

    @property
    def outside_prompt_min(self) -> int:
        """The least any call started with over its prompt."""
        return min(call.outside_prompt for call in self.calls)

    @property
    def instruction_tokens(self) -> int | None:
        """What the project's instructions took, estimated as a prompt's size is."""
        return None if self.instruction_bytes is None else estimated_tokens(self.instruction_bytes)

    @property
    def shortest(self) -> StartCall | None:
        """The call of fewest turns whose cost is known; None in a run of one call, where there
        is nothing to compare."""
        priced = [call for call in self.calls if call.turns and call.cost_usd]
        if len(self.calls) == 1 or not priced:
            return None
        return min(priced, key=lambda call: (call.turns, call.cost_usd))

    def record(self) -> dict[str, object]:
        """The data `doctor --json` gives: its sentence comes from here and nothing else."""
        contexts = [call.context for call in self.calls]
        shortest, harness = self.shortest, self.harness
        return {
            "run": self.run_id,
            "calls": len(self.calls),
            "context_min": min(contexts),
            "context_max": max(contexts),
            "outside_prompt_min": self.outside_prompt_min,
            "instruction_tokens": self.instruction_tokens,
            "shortest": None
            if shortest is None
            else {
                "role": shortest.role,
                "model": shortest.model,
                "turns": shortest.turns,
                "cost_usd": shortest.cost_usd,
            },
            "skills": None if harness is None else len(harness.skills),
            "plugins": None if harness is None else len(harness.plugins),
            "mcp_servers": None if harness is None else len(harness.mcp_servers),
            "account": None
            if harness is None
            else {
                "skills": self.account_skills,
                "plugins": len(harness.account_plugins),
                "mcp_servers": len(harness.account_mcp_servers),
            },
        }


def start_context(run_id: str, events: Iterable[Event]) -> StartContext | None:
    """What a run's journal measured; None when no call left the measure."""
    held = list(events)
    finished = [event.data for event in held if event.type == "lictor.agent.finished.v1"]
    calls = tuple(filter(None, map(StartCall.of, finished)))
    if not calls:
        return None
    accounts = [
        a for a in (data.get("harness_account") for data in finished) if isinstance(a, dict)
    ]
    return StartContext(
        run_id, calls, _instruction_bytes(held), _harness(finished, accounts), _skills(accounts)
    )


def _instruction_bytes(events: Iterable[Event]) -> int | None:
    """What the run's first start that says it measured of the project's instructions."""
    started = (event.data for event in events if event.type == "lictor.run.started.v1")
    sizes = (data.get("instruction_bytes") for data in started)
    return next((size for size in sizes if isinstance(size, int)), None)


def _skills(accounts: Iterable[Mapping[str, Any]]) -> int:
    """The most skills of the account one call had."""
    counts = (account.get("skills") for account in accounts)
    return max((count for count in counts if isinstance(count, int)), default=0)


def _harness(
    finished: Iterable[Mapping[str, Any]], accounts: Sequence[Mapping[str, Any]]
) -> HarnessDeclaration | None:
    """The run's first declaration, with the most plugins and servers of the account one call
    had."""
    declared = (declaration_from_record(data.get("harness")) for data in finished)
    first = next(filter(None, declared), None)
    if first is None:
        return None
    return replace(
        first,
        account_plugins=tuple(HarnessPlugin(name) for name in _most(accounts, "plugins")),
        account_mcp_servers=tuple(McpServer(name) for name in _most(accounts, "mcp_servers")),
    )


def _most(accounts: Sequence[Mapping[str, Any]], key: str) -> list[str]:
    listed = [names for names in (account.get(key) for account in accounts) if names]
    return max((names for names in listed if isinstance(names, list)), key=len, default=[])


def _number(count: int) -> str:
    """A figure as Spanish writes it: `39.379`."""
    return f"{count:,}".replace(",", ".")


def _pieces(skills: int, plugins: int, servers: int) -> str:
    """What there is of each piece of a harness, without what there isn't; empty with nothing."""
    counted = (
        (skills, "skill", "skills"),
        (plugins, "plugin", "plugins"),
        (servers, "servidor MCP", "servidores MCP"),
    )
    *rest, last = [f"{n} {one if n == 1 else many}" for n, one, many in counted if n] or [""]
    return f"{', '.join(rest)} y {last}" if rest else last


def _measured(calls: Sequence[StartCall]) -> str:
    return "1 llamada medida" if len(calls) == 1 else f"{len(calls)} llamadas medidas"


def start_context_text(found: StartContext) -> str:
    """What was measured, in one paragraph: `doctor` and the report tell the same."""
    contexts = [call.context for call in found.calls]
    low, high = min(contexts), max(contexts)
    span = _number(low) if low == high else f"entre {_number(low)} y {_number(high)}"
    each = "la llamada" if len(contexts) == 1 else "cada llamada"
    parts = [
        f"en el run `{found.run_id}` ({_measured(found.calls)}), {each} empezó con {span} tokens."
    ]
    if found.outside_prompt_min:
        parts.append(_outside_text(found))
    if (declared := _declared_text(found)) is not None:
        parts.append(declared)
    if (shortest := found.shortest) is not None:
        turns = "1 turno" if shortest.turns == 1 else f"{shortest.turns} turnos"
        cost = f"{shortest.cost_usd:.2f}".replace(".", ",")
        parts.append(
            f"La llamada más corta del run ({role_text(shortest.role)} con `{shortest.model}`, "
            f"{turns}) costó {cost} $."
        )
    return " ".join(parts)


def _outside_text(found: StartContext) -> str:
    """What wasn't Lictor's prompt, with the project's instructions apart when the run said."""
    tokens = found.instruction_tokens
    told = (
        f"unos {_number(tokens)} son las instrucciones del proyecto; el resto es " if tokens else ""
    )
    untold = "las instrucciones del proyecto, " if tokens is None else ""
    return (
        f"De ellos, al menos {_number(found.outside_prompt_min)} no eran del prompt de Lictor: "
        f"{told or 'son '}la base del backend (su prompt de sistema y sus herramientas, que no se "
        f"quita), {untold}tus instrucciones de usuario y tu arnés. Lictor no puede separar la "
        "base de tu arnés sin una llamada con el arnés vacío."
    )


def _declared_text(found: StartContext) -> str | None:
    """The pieces the run's first declaration holds, and the account's; None with neither."""
    harness = found.harness
    if harness is None:
        return None
    files = _pieces(len(harness.skills), len(harness.plugins), len(harness.mcp_servers))
    account = _pieces(
        found.account_skills, len(harness.account_plugins), len(harness.account_mcp_servers)
    )
    told = [
        *([f"{files}, contando lo que trae el propio backend"] if files else []),
        *([f"de tu cuenta, hasta {account} en una llamada"] if account else []),
    ]
    return f"El agente declaró al arrancar {'; y '.join(told)}." if told else None


def start_context_detail(found: StartContext | None, remedies: Sequence[str]) -> str:
    """What `doctor` tells: the last measure, then a line per piece the person can leave out."""
    if found is None:
        return NO_MEASURE_YET
    return "\n  ".join([start_context_text(found), *_remedy_lines(remedies)])


def _remedy_lines(remedies: Sequence[str]) -> list[str]:
    return [REMEDY_TITLE, *(f"- {remedy}" for remedy in remedies)] if remedies else []


def start_context_lines(found: StartContext | None) -> list[str]:
    """The report's section «Contexto de partida»."""
    if found is None:
        return [UNMEASURED]
    text = start_context_text(found)
    return [f"- {text[0].upper()}{text[1:]}", DOCTOR_TELLS]


def run_end_lines(calls: Sequence[StartCall]) -> list[str]:
    """What the terminal adds at the run's end; nothing when no call left the measure."""
    if not calls:
        return []
    least = min(call.outside_prompt for call in calls)
    return [
        f"{START_CONTEXT_CHECK}: al menos {_number(least)} tokens por llamada fuera del prompt de "
        f"Lictor, {_measured(calls)}."
    ]
