"""The fresh driver judged test by test (0.33.0, ADR-0025).

The red check no longer stops at its first phase that objects. Each test in play gets a verdict,
and only a problem of the whole driver (`WholeProblem`: L0, a suite that crashed, a mapping, a test
of no scenario, a blocking control, a green that stops passing, an impostor run that tells nothing)
cuts the phases that follow.

Each cause (`kind`) always leads to the same verdict, whatever the attempt:
- `to_fix`: what the driver's agent can change by writing the test again;
- `to_assert`: what no retry changes, since Lictor can't prove the test checks the result; the
  driver is sealed without them, and a person decides at the end of the run;
- `unchecked`: accepted, though nothing could check it (`stub_unchecked`);
- `accepted`: the rest.

Every attempt is judged whole and from scratch: an «accepted» is never inherited. The texts are
rebuilt from the kinds and the attempt's facts; the state only ever keeps IDs, verdicts and kinds.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final, Literal

TestVerdict = Literal["accepted", "unchecked", "to_fix", "to_assert"]
NextStep = Literal["seal", "retry", "stop"]

# The kinds of each verdict that aren't a family (`interface_final:<resultado>` is).
RED_RULE: Final = "red_rule"
UNDEFINED_STEP: Final = "undefined_step"
STUB_IMPOSTOR: Final = "stub_impostor"
BASIC_IMPOSTOR: Final = "basic_impostor"
KEPT_STUB: Final = "kept_stub"
INTERFACE_FIXABLE: Final = "interface_fixable"
# A step doesn't enter through the entry point it names (0.39.0, ADR-0029).
ENTRY_POINT: Final = "entry_point"
INTERFACE_FINAL: Final = "interface_final"  # followed by `:<resultado>`
NO_INTERFACE_IMPOSTOR: Final = "no_interface_impostor"
RESPECIFIED: Final = "respecified"
# What a seal names as unproved without a kind this version knows (0.33.0): still a person's.
SEALED_WITHOUT: Final = "sealed_without"
STUB_UNCHECKED: Final = "stub_unchecked"
RED: Final = "red"  # a pending test that fails with a valid red
PROVED: Final = "proved"  # a new test that passes, proved by the impostor of the interface

# `failed_at` and `reason` of a rejection with no problem of the whole driver.
SCENARIOS_KIND: Final = "escenarios"

# The results of the impostor of the interface that no retry of the driver changes.
FINAL_INTERFACE_RESULTS: Final = frozenset(
    {
        "sin_alterar",
        "a_traves",
        "no_concluyente",
        "provocada",
        "solo_el_valor",
        "ilegible",
        "fuera_del_proceso",
        "pasa_con_otro_valor",
    }
)

_TO_FIX: Final = frozenset(
    {
        RED_RULE,
        UNDEFINED_STEP,
        STUB_IMPOSTOR,
        BASIC_IMPOSTOR,
        KEPT_STUB,
        INTERFACE_FIXABLE,
        ENTRY_POINT,
    }
)
_TO_ASSERT: Final = frozenset({NO_INTERFACE_IMPOSTOR, RESPECIFIED, SEALED_WITHOUT})


def interface_final(result: str) -> str:
    """The kind of a test the impostor of the interface couldn't prove, for good."""
    return f"{INTERFACE_FINAL}:{result}"


def verdict_of(kind: str) -> TestVerdict:
    """The verdict each cause leads to; never the attempt's."""
    if kind in _TO_FIX:
        return "to_fix"
    if kind in _TO_ASSERT or kind.startswith(f"{INTERFACE_FINAL}:"):
        return "to_assert"
    if kind == STUB_UNCHECKED:
        return "unchecked"
    return "accepted"


def sealed_unproved_kind(kind: object) -> str:
    """The kind of a test the seal says it was sealed without, read back from the seal.

    It is always one a person decides: what isn't such a kind is `sealed_without`, so nothing the
    seal holds turns an unproved test into an accepted one (0.33.0).
    """
    if isinstance(kind, str) and verdict_of(kind) == "to_assert":
        return kind
    return SEALED_WITHOUT


@dataclass(frozen=True)
class ScenarioJudgement:
    """What the attempt's red check said of one scenario's test."""

    sid: str
    verdict: TestVerdict
    kind: str

    @classmethod
    def of(cls, sid: str, kind: str) -> "ScenarioJudgement":
        return cls(sid, verdict_of(kind), kind)


@dataclass(frozen=True)
class WholeProblem:
    """What concerns the whole driver: its kind is the rejection's, its text the evidence."""

    kind: str
    text: str


@dataclass(frozen=True)
class DriverJudgement:
    """A fresh driver's attempt judged whole: its problems of the whole, and each test."""

    whole: tuple[WholeProblem, ...] = ()
    scenarios: Mapping[str, ScenarioJudgement] = field(default_factory=dict)

    def having(self, verdict: TestVerdict) -> tuple[str, ...]:
        """The scenarios with that verdict, in the order they were judged."""
        return tuple(sid for sid, j in self.scenarios.items() if j.verdict == verdict)

    @property
    def to_fix(self) -> tuple[str, ...]:
        return self.having("to_fix")

    @property
    def to_assert(self) -> tuple[str, ...]:
        return self.having("to_assert")

    @property
    def accepted(self) -> tuple[str, ...]:
        return self.having("accepted")

    @property
    def reason(self) -> str:
        """The rejection's `reason` and `failed_at`: its first problem of the whole, if any."""
        return self.whole[0].kind if self.whole else SCENARIOS_KIND

    def record(self) -> dict[str, dict[str, str]]:
        """What the journal keeps of each test: its verdict and kind, never a text."""
        return {sid: {"verdict": j.verdict, "kind": j.kind} for sid, j in self.scenarios.items()}

    def causes(self) -> dict[str, str]:
        """The kind of every test that keeps the driver from its seal, or from being whole."""
        return {
            sid: j.kind for sid, j in self.scenarios.items() if j.verdict in ("to_fix", "to_assert")
        }


# What stands when two phases judge the same test: a problem over an acceptance, and an
# acceptance without a check over a plain one.
_RANK: Final[Mapping[TestVerdict, int]] = {
    "accepted": 0,
    "unchecked": 1,
    "to_fix": 2,
    "to_assert": 2,
}


def judged(kinds: Iterable[tuple[str, str]], whole: Sequence[WholeProblem] = ()) -> DriverJudgement:
    """The judgement of `(sid, kind)` pairs as the phases found them, in order.

    A later phase may only make a test's verdict worse: what the red accepted the stubs may
    reject, never the other way. Between two problems, the first one stands.
    """
    scenarios: dict[str, ScenarioJudgement] = {}
    for sid, kind in kinds:
        found, new = scenarios.get(sid), ScenarioJudgement.of(sid, kind)
        if found is None or _RANK[new.verdict] > _RANK[found.verdict]:
            scenarios[sid] = new
    return DriverJudgement(tuple(whole), scenarios)


def next_step(judgement: DriverJudgement, attempt: int, max_attempts: int) -> NextStep:
    """Seal, try again, or stop: only for a fresh driver.

    A problem of the whole or a test to fix rejects the attempt: another one if any is left, or
    a stop, which exits 10 as before (P7: never sealed without what was to fix). Otherwise it is
    sealed, and the tests to assert are left out of it.
    """
    if not judgement.whole and not judgement.to_fix:
        return "seal"
    return "retry" if attempt < max_attempts else "stop"


def regressions(judgement: DriverJudgement, accepted_before: Iterable[str]) -> tuple[str, ...]:
    """What the attempt before accepted and this one no longer does."""
    now = judgement.scenarios
    return tuple(sid for sid in accepted_before if sid in now and now[sid].verdict != "accepted")


# What each kind says in a few words; what isn't here is said by its result.
_KIND_TEXT: Final[Mapping[str, str]] = {
    RED_RULE: "su test no falla por un rojo válido",
    UNDEFINED_STEP: "un paso de su escenario no tiene definición",
    STUB_IMPOSTOR: "su test no comprueba lo que devuelven los stubs",
    BASIC_IMPOSTOR: "su test no comprueba lo que devuelven las constantes del driver",
    KEPT_STUB: "su test falla por NotImplementedError y no hay ningún stub que sustituir",
    INTERFACE_FIXABLE: "su test no comprueba lo que devuelve la interfaz",
    ENTRY_POINT: "su test no entra por el punto de entrada que nombra su escenario",
    NO_INTERFACE_IMPOSTOR: (
        "pasa con un driver nuevo y el perfil no tiene impostor de la interfaz que pruebe que "
        "su test compruebe el resultado"
    ),
    RESPECIFIED: (
        "cambió su especificación y su test pasa con un driver nuevo: nada distingue un código "
        "que ya cumple la nueva de un test que no detecta el cambio"
    ),
    SEALED_WITHOUT: "el driver se selló sin probar que su test compruebe el resultado",
    STUB_UNCHECKED: "aceptado sin comprobar",
    RED: "falla por un rojo válido",
    PROVED: "el impostor de la interfaz probó que el código ya lo cumple",
}

_INTERFACE_RESULT_TEXT: Final[Mapping[str, str]] = {
    "sin_alterar": "nada de lo que devuelve la interfaz desde el Cuando se pudo alterar",
    "a_traves": "llega a la interfaz solo a través de una librería",
    "no_concluyente": "las ejecuciones del impostor no dijeron nada de él",
    "provocada": "un valor alterado volvió a la interfaz y la hizo lanzar",
    "solo_el_valor": "solo se probó que lee el valor de su escenario",
    "ilegible": "un Entonces no pudo leer el resultado alterado",
    "fuera_del_proceso": (
        "no llama al código desde sus pasos, y desde el Cuando y el Entonces abre conexiones o "
        "lanza procesos"
    ),
    "pasa_con_otro_valor": (
        "con otro valor en lugar de alguno de los de su escenario, su test sigue pasando, y "
        "ninguno lo caza una aserción de su Entonces. Puede ser una negación o una entrada, o un "
        "test que no compara nada. Léelo"
    ),
}

# What a person reads of a new test that passes with no impostor of the interface (M11).
NO_IMPOSTOR_REMEDY: Final = (
    "si el código no lo cumple, el test no comprueba nada: corrígelo a mano y relanza"
)


def interface_result_text(result: str) -> str:
    """What a final result of the impostor of the interface says, in a few words."""
    return _INTERFACE_RESULT_TEXT.get(result, result)


def kind_text(kind: str) -> str:
    """The cause in a few words, rebuilt from its kind."""
    if kind.startswith(f"{INTERFACE_FINAL}:"):
        why = interface_result_text(kind.split(":", 1)[1])
        return f"pasa con un driver nuevo y el impostor de la interfaz no pudo probarlo: {why}"
    if kind == NO_INTERFACE_IMPOSTOR:
        return f"{_KIND_TEXT[kind]}; {NO_IMPOSTOR_REMEDY}"
    return _KIND_TEXT.get(kind, kind)


_HEADINGS: Final[Mapping[TestVerdict, str]] = {
    "to_fix": "Tests por corregir:",
    "to_assert": (
        "Tests que Lictor no puede probar (otro intento no lo cambia; si el resto se corrige, el "
        "driver se sella sin ellos y los decide una persona):"
    ),
}
# Against the last judged attempt, which an L0 rejection in between may leave further back (N5).
_REGRESSION: Final = " (un intento anterior lo aceptó)"
_MORE_RESERVE: Final = 80
# When the whole doesn't fit, the most of the text one test's facts may take: one long trace
# leaves room for the rest (M6).
_TEST_SHARE: Final = 4
_CUT: Final = "\n…\n"


def _clipped(facts: str, limit: int) -> str:
    """The facts within `limit`, their head and their tail: a trace ends with its assertion."""
    if len(facts) <= limit:
        return facts
    room = max(limit - len(_CUT), 0)
    head = room // 2
    tail = room - head
    return f"{facts[:head].rstrip()}{_CUT}{facts[len(facts) - tail :].lstrip()}"


# Every cause the red check found of each test: its kind and the attempt's facts, in order.
type Causes = Mapping[str, Sequence[tuple[str, str]]]


def _causes_told(judgement: DriverJudgement, sid: str, causes: Causes) -> list[tuple[str, str]]:
    """The cause that stands with its facts, then the rest the agent can fix too: told one by
    one, each would cost it an attempt. What a person decides has only the one that stands."""
    judged_as = judgement.scenarios[sid]
    found = list(causes.get(sid, ()))
    first = next((cause for cause in found if cause[0] == judged_as.kind), (judged_as.kind, ""))
    if judged_as.verdict != "to_fix":
        return [first]
    rest = [cause for cause in found if cause != first and verdict_of(cause[0]) == "to_fix"]
    return [first, *rest]


def _entry(
    sid: str, causes: Sequence[tuple[str, str]], regression: bool, limit: int | None = None
) -> str:
    (kind, detail), *rest = causes
    share = None if limit is None else limit // len(causes)
    head = f"- {sid}{_REGRESSION if regression else ''}: {kind_text(kind)}."
    parts = [head, *_facts(detail, share)]
    for other, facts in rest:
        parts += [f"  Además: {kind_text(other)}.", *_facts(facts, share)]
    return "\n".join(parts)


def _facts(detail: str, limit: int | None) -> list[str]:
    facts = detail.strip()
    if limit is not None:
        facts = _clipped(facts, limit)
    return [f"  {line}" if line else line for line in facts.splitlines()]


def _ordered(judgement: DriverJudgement, regressed: Sequence[str]) -> list[tuple[TestVerdict, str]]:
    """The tests to tell, by heading: the regressions first, then the rest in order."""
    found: list[tuple[TestVerdict, str]] = []
    told: tuple[TestVerdict, ...] = ("to_fix", "to_assert")
    for verdict in told:
        ids = judgement.having(verdict)
        first = [sid for sid in ids if sid in regressed]
        found.extend((verdict, sid) for sid in [*first, *(s for s in ids if s not in first)])
    return found


def judgement_text(
    judgement: DriverJudgement,
    causes: Causes,
    accepted_before: Iterable[str],
    max_chars: int,
) -> str:
    """What the rejection says: the problems of the whole, then each test with its causes,
    the regressions first. Bounded by `max_chars`: whole if it fits; if not, each test's facts by a
    share of it, head and tail, and the tests that still don't fit are named in «y N más».
    """
    regressed = regressions(judgement, accepted_before)
    whole = "\n\n".join(problem.text.strip() for problem in judgement.whole)
    if len(whole) >= max_chars:  # no room left for a test, not even for «y N más»
        return whole[:max_chars]
    parts = [whole] if whole else []
    entire = "\n\n".join([*parts, *(p for _, p in _pieces(judgement, causes, regressed, None))])
    if len(entire) <= max_chars:
        return entire
    pieces = _pieces(judgement, causes, regressed, max_chars // _TEST_SHARE)
    if len("\n\n".join([*parts, *(piece for _, piece in pieces)])) <= max_chars:
        return "\n\n".join([*parts, *(piece for _, piece in pieces)])
    return "\n\n".join([*parts, *_fitting(pieces, len(whole), max_chars)])


def _fitting(pieces: Sequence[tuple[str, str]], used: int, max_chars: int) -> list[str]:
    """The tests' entries that fit after `used` characters, and «y N más» naming the rest."""
    parts: list[str] = []
    for index, (_sid, piece) in enumerate(pieces):
        left = [s for s, _ in pieces[index + 1 :]]
        reserve = _MORE_RESERVE + sum(len(s) + 2 for s in left)
        if used + len(piece) + 2 + reserve > max_chars:
            rest = [s for s, _ in pieces[index:]]
            parts.append(f"… y {len(rest)} más: {', '.join(rest)}")
            break
        parts.append(piece)
        used += len(piece) + 2
    return parts


def _pieces(
    judgement: DriverJudgement,
    causes: Causes,
    regressed: Sequence[str],
    per_test: int | None,
) -> list[tuple[str, str]]:
    """Each test's entry, its facts bounded by `per_test`, the first of each verdict under its
    heading."""
    pieces: list[tuple[str, str]] = []
    heading: TestVerdict | None = None
    for verdict, sid in _ordered(judgement, regressed):
        line = _entry(sid, _causes_told(judgement, sid, causes), sid in regressed, per_test)
        pieces.append((sid, f"{_HEADINGS[verdict]}\n{line}" if verdict != heading else line))
        heading = verdict
    return pieces


def to_assert_text(judgement: DriverJudgement, causes: Causes) -> str:
    """What a person reads of the tests a seal left out: each with why Lictor couldn't prove it."""
    return "\n\n".join(
        _entry(sid, _causes_told(judgement, sid, causes), False) for sid in judgement.to_assert
    )
