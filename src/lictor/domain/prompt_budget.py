"""Whether the driver's prompt still leaves the agent room to work (punto 3 of 0.26.0).

The driver's prompt holds every scenario of `features/`, integrated milestones included, the
common hints and the scoped ones of what is pending: it grows with the project, which can't make
it smaller. In 0.25.0 it went in an argument of the backend's command and the first sign of its
size was E2BIG; it now goes by the backend's input, where what bounds it is the model's context.
`doctor` and a new run measure it at its worst, before any call, and warn while there is still
time to act.
"""

import math
from collections.abc import Mapping
from dataclasses import dataclass

PROMPT_CHECK = "Prompt del driver"
# Bytes per token, on the low side: Spanish prose and code run nearer 4. Underestimating the bytes
# a token takes overestimates the tokens, so the warning comes early rather than late.
BYTES_PER_TOKEN = 3
# Past half of the context the agent has little room left for the files it reads and its own
# turns: the warning comes there, not at the cap.
WARN_SHARE = 0.5


@dataclass(frozen=True)
class PromptBudget:
    """What bounds a prompt: the model's context, in tokens, and the medium it goes through."""

    context_tokens: int
    model: str
    medium: str = "la entrada estándar del agente"


def estimated_tokens(size_bytes: int) -> int:
    """The tokens a prompt of this size takes, rounded up and on the high side."""
    return math.ceil(size_bytes / BYTES_PER_TOKEN)


@dataclass(frozen=True)
class PromptMeasure:
    """What a new run measured of its driver's prompt at its worst, before any call (0.38.2):
    its bytes, the project's instructions included, the tokens they take, and the context it was
    measured against. `run.started` keeps it, and the report sets it beside the context the
    first call read."""

    size_bytes: int
    tokens: int
    window: int

    def record(self) -> dict[str, int]:
        """The journal's form."""
        return {"bytes": self.size_bytes, "tokens": self.tokens, "window": self.window}

    @classmethod
    def of(cls, raw: object) -> "PromptMeasure | None":
        """The measure a journal kept; None without one, or with one that doesn't read."""
        if not isinstance(raw, Mapping):
            return None
        size_bytes, tokens, window = raw.get("bytes"), raw.get("tokens"), raw.get("window")
        if isinstance(size_bytes, int) and isinstance(tokens, int) and isinstance(window, int):
            return cls(size_bytes, tokens, window)
        return None


def prompt_measure(size_bytes: int, budget: PromptBudget) -> PromptMeasure:
    """The measure of a prompt of this size against what bounds it."""
    return PromptMeasure(size_bytes, estimated_tokens(size_bytes), budget.context_tokens)


def prompt_detail(size_bytes: int, budget: PromptBudget) -> str:
    """What `doctor` tells of a prompt that fits: its size against the model's context."""
    tokens = estimated_tokens(size_bytes)
    share = round(100 * tokens / budget.context_tokens)
    return (
        f"en el peor caso, {size_bytes} bytes (unos {tokens} tokens, el {share} % de los "
        f"{budget.context_tokens} de contexto que el backend da por defecto a {budget.model}), "
        f"por {budget.medium}"
    )


def prompt_warning(size_bytes: int, budget: PromptBudget) -> str | None:
    """Warn when the prompt at its worst takes more than half the model's context."""
    tokens = estimated_tokens(size_bytes)
    if tokens <= budget.context_tokens * WARN_SHARE:
        return None
    return (
        f"El prompt del próximo driver ocupa, en el peor caso (el error de un rechazo con "
        f"`limits.error_max_chars` caracteres), {size_bytes} bytes: unos {tokens} tokens, más "
        f"de la mitad de los {budget.context_tokens} de contexto que el backend da por defecto a "
        f"{budget.model}. Al agente le "
        "queda poco sitio para trabajar. Lo integrado va en una línea por fichero: pesan los "
        "escenarios nuevos, `hints` y las `scoped_hints` de lo pendiente. Confirma los .feature "
        "del hito en varias tandas, reparte `hints` en `scoped_hints` con las rutas a las que "
        "vale cada texto, o usa un modelo de más contexto."
    )
