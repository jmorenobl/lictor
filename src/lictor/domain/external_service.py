"""What a service Lictor doesn't start costs when it doesn't answer, and whom (0.39.0, ADR-0031).

Lictor only probes it: before each command that needs it, and after it. Its silence is the
machine's, so the first one pauses the run with 40 and nobody pays. But a candidate can be what
takes it down, again and again, and then a pause that never counts would hide it: the state keeps
which service went silent over which tree (`Unanswered`), and the second time the same tree does
it, the attempt fails. `unanswering` is that rule, whole and pure.

A verification opens several sessions, some side by side, and each one tells its own: the gravest
decides (`gravest`). Otherwise the run of the impostors that starts after the one that took the
service down would pause, and the attempt would never pay. For the same reason a service that
answered an earlier session of the verification had answered, for all of it (`answering`).
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Final, Literal, Self

from lictor.domain.errors import LictorError
from lictor.domain.services import ServiceDown, ServiceUse

# The signal and the reason of the pause, and the kind of the probe's error at the run's end.
EXTERNAL_SERVICE: Final = "external_service"


@dataclass(frozen=True)
class Unanswered:
    """What a pause remembers: which service went silent, over which candidate's tree."""

    service: str
    tree: str

    def record(self) -> dict[str, str]:
        """What the graph's state keeps."""
        return {"service": self.service, "tree": self.tree}

    @classmethod
    def of(cls, raw: object) -> Self | None:
        """What the state kept, or None."""
        if not isinstance(raw, Mapping):
            return None
        return cls(str(raw.get("service", "")), str(raw.get("tree", "")))


type Unanswering = Literal["note", "pause", "remember", "fail"]
_GRAVITY: Final[tuple[Unanswering, ...]] = ("note", "pause", "remember", "fail")


def unanswering(
    down: ServiceDown, *, passed: bool, tree: str, previous: Unanswered | None
) -> Unanswering:
    """What a service that didn't answer means for what is verified.

    `passed` says the command it was probed after passed; it counts for nothing in a probe before
    one. `tree` is the candidate's, "" when HEAD is verified without one, and then nothing fails.
    `previous` is what the last pause remembered.
    """
    if not down.answered:
        return "pause"
    if down.after and passed:
        return "note"
    return "fail" if tree and previous == Unanswered(down.service, tree) else "remember"


def unjudged(down: ServiceDown | None, *, passed: bool) -> ServiceDown | None:
    """The service Lictor doesn't start that keeps a command from being judged, if it is that:
    none of Lictor's own, nor one that went silent after a command that passed."""
    if down is None or not down.external:
        return None
    noted = down.answered and down.after and passed
    return None if noted else down


def answering(uses: Sequence[ServiceUse]) -> tuple[str, ...]:
    """The services Lictor doesn't start that answered some probe of these uses."""
    return tuple(use.id for use in uses if use.probes > use.unanswered)


def gravest(results: Sequence[Unanswering]) -> Unanswering:
    """What counts when the sessions of one verification differ: `fail`, then `remember`, then
    `pause`, then `note`."""
    return max(results, key=_GRAVITY.index)


@dataclass(frozen=True)
class ExternalPause:
    """A pause for a service that doesn't answer: `remember` is what the state keeps of it, None
    when it never answered and nobody could have taken it down."""

    down: ServiceDown
    remember: Unanswered | None = None

    @property
    def service(self) -> str:
        return self.down.service

    def text(self, subject: "PauseSubject") -> str:
        """What the person reads, with the end of the log of its `ready`."""
        head, _, tail = self.down.reason.partition("\n")
        if self.remember is None:
            told = (
                f"Ejecución detenida: {head}. Lictor no lo arranca: levántalo y relanza "
                f"`lictor run`; {subject.again}."
            )
        else:
            told = f"Ejecución detenida: {_went_silent(self.down)}. {self._retry(subject)}"
        return f"{told}\n{tail}" if tail else told

    def _retry(self, subject: "PauseSubject") -> str:
        if self.remember is None or not self.remember.tree or not subject.attempt:
            return f"Levántalo y relanza `lictor run`; {subject.again}."
        return (
            f"{subject.attempt} pudo tirarlo. Levántalo y relanza `lictor run`: se verifica de "
            f"nuevo lo mismo, y si vuelve a dejarlo sin responder, {subject.cost}."
        )


def _went_silent(down: ServiceDown) -> str:
    if not down.order:
        return (
            f"el servicio de fuera '{down.service}' respondía en esta misma verificación y ya no "
            "responde; la orden siguiente no llegó a correr"
        )
    how = "la orden falló" if down.after else "la orden siguiente no llegó a correr"
    return (
        f"el servicio de fuera '{down.service}' respondía antes de `{down.order}` y no después; "
        f"{how}"
    )


@dataclass(frozen=True)
class PauseSubject:
    """What a paused node verifies, as its pause tells it: what is done again, what could have
    taken the service down, and what that costs it the second time."""

    again: str
    attempt: str = ""
    cost: str = "el intento falla"


def pause_subject(node: str, scenario: str) -> PauseSubject:
    """What the node of the graph that pauses was verifying."""
    subjects = {
        "verify": PauseSubject(
            f"{scenario} se verifica de nuevo, sin gastar el intento", f"El intento de {scenario}"
        ),
        "red_check": PauseSubject(
            "el driver se juzga de nuevo, sin gastar el intento", "El intento del driver"
        ),
        "verify_refactor": PauseSubject(
            f"el refactor de {scenario} se verifica de nuevo",
            f"El refactor de {scenario}",
            "el refactor se descarta",
        ),
        "verify_consolidation": PauseSubject(
            "la consolidación se verifica de nuevo",
            "La consolidación",
            "ese intento se descarta",
        ),
    }
    return subjects.get(node, PauseSubject("lo que queda por afirmar se juzga de nuevo"))


def left_unanswering(down: ServiceDown) -> str:
    """Why a candidate that took the service down twice fails."""
    _, _, tail = down.reason.partition("\n")
    told = (
        f"el servicio de fuera '{down.service}' respondía antes de la orden y no después, dos "
        "veces con este mismo intento: lo deja sin responder."
    )
    return f"{told}\n{tail}" if tail else told


def silent_line(service: object) -> str:
    """The pause, in one line of the terminal."""
    return f"⏸ el servicio de fuera '{service}' no responde"


def greens_with_external(greens: int, asserted: int, services: Sequence[str]) -> str:
    """What the report says the greens are worth when a service Lictor didn't start was there."""
    green = f"{greens} {'verde' if greens == 1 else 'verdes'}"
    claimed = f"{asserted} {'afirmación' if asserted == 1 else 'afirmaciones'}"
    verb = "se verificó" if greens + asserted == 1 else "se verificaron"
    return (
        f"{green} y {claimed} {verb} con servicios de fuera ({', '.join(services)}): Lictor "
        "comprobó que respondían, no qué ejecutan."
    )


class ExternalServiceDownError(LictorError):
    """Some runs of a verification told nothing, because a service Lictor doesn't start didn't
    answer: whoever verifies a candidate settles what that costs it."""

    def __init__(self, downs: Sequence[ServiceDown]) -> None:
        super().__init__(downs[0].reason)
        self.downs = tuple(downs)


class ExternalPauseError(LictorError):
    """A verification of a run ends in a pause, and nothing it would write is written."""

    def __init__(self, pause: ExternalPause) -> None:
        super().__init__(pause.down.reason)
        self.pause = pause


# The call that left the tree each node verifies, and the count of its attempts, if it has one.
_CALLS: Final[Mapping[str, tuple[str, str | None]]] = {
    "verify": ("implement", "attempt"),
    "red_check": ("build_driver", "driver_attempts"),
    "verify_refactor": ("refactor", None),
    "verify_consolidation": ("consolidate", "consolidation_attempt"),
}


def repeated_call(node: str, state: Mapping[str, object]) -> dict[str, object]:
    """Where a run paused at `node` goes on when git lost the tree it was verifying: to the call
    that left it, which its attempts don't count again. Nothing where no call left one."""
    if node not in _CALLS or (node == "red_check" and state.get("driver_fresh") is False):
        return {}
    call, count = _CALLS[node]
    if count is None:
        return {"resume_to": call}
    counted = state.get(count)
    spent = {count: max(counted - 1, 0)} if isinstance(counted, int) else {}
    return {"resume_to": call, **spent}


def settle(
    downs: Sequence[ServiceDown],
    tree: str,
    previous: Unanswered | None,
    heard: Collection[str],
) -> ExternalPause | str:
    """What the commands these services kept from being judged cost: the pause, or why the
    candidate fails, when it took the service down again.

    `heard` are the services that answered an earlier session of this same verification: for them
    a first probe without an answer isn't the machine's alone. The only way a verification decides
    it, an attempt's or the red check's.
    """
    downs = [replace(d, answered=True) if d.service in heard else d for d in downs]
    found = [unanswering(d, passed=False, tree=tree, previous=previous) for d in downs]
    result = gravest(found)
    down = downs[found.index(result)]
    if result == "fail":
        return left_unanswering(down)
    return ExternalPause(down, Unanswered(down.service, tree) if result == "remember" else None)
