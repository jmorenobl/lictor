"""An attempt that changes nothing stops its scenario with its reason (ADR-0004, 0.36.0).

An *idle* attempt is one whose agent finished its turn (the signal `ok`, which `classify_agent`
gives only to a finished turn without a stopping declaration) and whose verification failed at
`L0-sin-cambios`: it changed nothing and declared nothing. Its answer may ask a person something,
but Lictor never reads it for a decision. The first idle attempt is retried once, told how to
stop; the second in a row quarantines the scenario as `sin_cambios`, a class of its own, distinct
from the level `L0-sin-cambios` where an attempt fails.

A call that didn't finish (`max_turns`, a backend at fault) is never idle: nothing says that
agent gave up. An attempt that changed anything is verified and spends attempts as any other.
"""

from typing import Final, Literal

from lictor.domain.model import AgentSignal

NO_CHANGES: Final[str] = "L0-sin-cambios"  # the level where an attempt that changed nothing fails
IDLE_CLASS: Final[str] = "sin_cambios"  # the class of a quarantine after idle attempts in a row
IDLE_LIMIT: Final[int] = 2  # idle attempts in a row that stop the scenario; not a setting
# What the retry after an idle attempt hears instead of «El intento no cambia nada».
IDLE_RETRY: Final[str] = (
    "Tu intento terminó sin cambios y sin la marca `LICTOR: SPEC_CONFLICT`. Implementa el "
    "escenario. Si no puedes sin que una persona decida algo que la especificación no fija, "
    "declara el conflicto con la marca: Lictor no lee tu respuesta, y otro intento sin cambios "
    "deja el escenario en cuarentena."
)

QuarantineClass = Literal["conflict", "sin_cambios", "driver_sospechoso", "intentos agotados"]


def is_idle(signal: AgentSignal | str | None, failed_at: str | None) -> bool:
    """Whether an attempt changed nothing after a turn that ended without declaring anything."""
    return signal == "ok" and failed_at == NO_CHANGES


def idle_streak(previous: int, signal: AgentSignal | str | None, failed_at: str | None) -> int:
    """The idle attempts in a row after this one: one more if it is idle, else none.

    `previous` is what the saved state holds, so a verification repeated after a cut writes the
    same count. Real work in between (an attempt that changed something) breaks the streak.
    """
    return previous + 1 if is_idle(signal, failed_at) else 0


def stops_idle(idle_attempts: int) -> bool:
    """Whether the idle attempts in a row stop the scenario, whatever attempts it has left."""
    return idle_attempts >= IDLE_LIMIT


def quarantine_class(*, conflict: bool, idle_attempts: int, suspicious: bool) -> QuarantineClass:
    """Why a scenario goes to quarantine, by precedence: a conflict that stands, idle attempts in
    a row, a driver every attempt failed inside, and otherwise its attempts ran out."""
    if conflict:
        return "conflict"
    if stops_idle(idle_attempts):
        return "sin_cambios"
    return "driver_sospechoso" if suspicious else "intentos agotados"


def idle_note(idle_attempts: int) -> str:
    """The person's reading of a `sin_cambios`: neutral, since it also covers an agent whose
    writes were denied, one that thinks it is done, or a scenario a person's test held."""
    return (
        f"el agente terminó {idle_attempts} intentos seguidos sin cambiar nada y sin declarar un "
        "conflicto: lee lo que respondió; si pregunta algo, respóndelo en la especificación o en "
        "`hints` y lanza `lictor run --new`."
    )


def answer_excerpt(text: str, max_chars: int) -> str:
    """The end of the agent's last answer, where a question usually is, within `max_chars`.

    It keeps whole lines from the end when they fit, and cuts the first one it keeps otherwise.
    """
    answer = text.strip()
    if len(answer) <= max_chars:
        return answer
    kept: list[str] = []
    room = max_chars - 1  # the mark of what was cut
    for line in reversed(answer.splitlines()):
        if len(line) + 1 > room:
            if not kept:
                kept.append(line[-room:])
            break
        kept.append(line)
        room -= len(line) + 1
    return "…" + "\n".join(reversed(kept))
