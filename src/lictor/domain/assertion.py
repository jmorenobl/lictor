"""What a person asserts, and only a person (0.33.0, ADR-0025).

A test that passes and that Lictor couldn't prove checks the result is the driver's to fix only
when writing it again can prove it. The rest no retry changes: the driver is sealed without them
(`excluded == "to_assert"`), and at the end of the run, once everything else is done, a probe of
the whole acceptance over HEAD says of each one:
- `proved`: the impostor of the interface proves it now; it is registered without asking;
- `unproved`: a final result of the interface, no impostor in the profile, or a reopened one
  (`respecified`); a person asserts it, or not, at a pause (exit 11);
- `invalid`, `failing`, `no_test`, `ambiguous`: nothing to ask; the run ends with 10;
- `waited` (ADR-0026): a person's test waits for it, and the second run of the blocking controls
  couldn't prove it; no one implements it in this run, so nothing to ask either: 10.

`register` asks the same of a test a person wrote, and says so.

The state keeps only kinds and IDs; every text here is rebuilt from them. A decision is taken
once: the same one given again changes nothing, and another is refused with 10, as the
decision on a sealed conflict (`conflict_pause`).
"""

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Final, Literal

from lictor.domain.conflict_pause import awaiting_decision, split_ids
from lictor.domain.driver_verdict import (
    ENTRY_POINT,
    INTERFACE_FINAL,
    INTERFACE_FIXABLE,
    NO_INTERFACE_IMPOSTOR,
    PROVED,
    RESPECIFIED,
    SEALED_WITHOUT,
    interface_final,
    interface_result_text,
)
from lictor.domain.entry_points import EntryOutcome
from lictor.domain.excluded import REMEDY, excluded_for
from lictor.domain.interface_proof import InterfaceProof
from lictor.domain.person_tests import held_text
from lictor.domain.run_standing import Awaiting
from lictor.domain.scenario_tests import AMBIGUOUS, NO_TEST, ScenarioTest

ASSERTION_DECIDED: Final = "lictor.assertion.decided.v1"
SCENARIO_ASSERTED: Final = "lictor.scenario.asserted.v1"
# The signal `assert_scenarios` leaves when it pauses for a person, and the pause's reason.
AWAITING_ASSERTION: Final = "awaiting_assertion"
FAILING: Final = "failing"
# The kind of a test the second run held (ADR-0026): `waited:<why>`.
WAITED: Final = "waited"

ProbeOutcome = Literal["proved", "unproved", "invalid", "failing", "no_test", "ambiguous", "waited"]
Moment = Literal["pause", "register"]
# How an assertion's answer reached Lictor, the only thing it knows of who gave it (0.38.1): someone
# answered the question at a terminal, or nobody did, where the run's commit allows it (0.38.2).
# Lictor can't authenticate a person, and says no more.
Via = Literal["terminal", "unattended"]
_VIAS: Final[tuple[Via, ...]] = ("terminal", "unattended")
# The ways an answer counts without a delegation: only at a terminal.
ANSWERED: Final[tuple[Via, ...]] = ("terminal",)
# What a command that would assert does before taking the answer: ask at a terminal, assert
# without asking where the commit allows it (0.38.2), or refuse.
Confirmation = Literal["ask", "unattended", "refused_yes", "refused_no_terminal"]
# Whether an assertion without a terminal counts here (0.38.2, ADR-0025): `lictor.json` of the
# commit allows it (`allowed`); the tree says so and the commit the run started from doesn't
# (`not_counted`); a commit the run didn't start from says so (`later`); or nothing says so.
DelegationKind = Literal["none", "allowed", "not_counted", "later"]
# What a resume does with `--assert` or `--no-assert`, as `decision_verdict` does with
# `--conflict`: ask (11), apply, go on, or refuse with 10 writing nothing.
AssertionVerdict = Literal["ask", "apply", "go_on", "conflict_pause", "not_waiting", "not_yet"]

# What the run can't ask a person about: the remedy of each is to change the test.
STOPPING: Final[frozenset[str]] = frozenset({"invalid", "failing", "no_test", "ambiguous", WAITED})
_OUTCOMES: Final[Mapping[str, ProbeOutcome]] = {
    "proved": "proved",
    "unproved": "unproved",
    "invalid": "invalid",
    "failing": "failing",
    "no_test": "no_test",
    "ambiguous": "ambiguous",
    "waited": "waited",
}

_FIXABLE_TEXT: Final[Mapping[str, str]] = {
    "no_llama": "no llama a la interfaz desde un Cuando ni desde un Entonces",
    "sobrevive": "sigue pasando con lo que devuelve la interfaz alterado",
    "no_aserta": "con lo que devuelve la interfaz alterado falla, pero no por una aserción suya",
    "fuera_del_entonces": "comprueba el resultado fuera de un Entonces",
    "ignora_el_valor": "un Entonces recibe un valor del escenario y nunca lo lee",
}
_WHY: Final[Mapping[str, str]] = {
    NO_INTERFACE_IMPOSTOR: "el perfil no tiene impostor de la interfaz",
    RESPECIFIED: (
        "cambió su especificación, y nada distingue un código que ya cumple la nueva de un test "
        "que no detecta el cambio"
    ),
    SEALED_WITHOUT: "el driver se selló sin probar que su test compruebe el resultado",
    PROVED: "el impostor de la interfaz probó que el código ya lo cumple",
    NO_TEST: "no tiene test",
    AMBIGUOUS: "su test no se puede atribuir a un solo escenario",
}
# What only an answer at a terminal asserts, whatever the run's commit delegated (0.39.0): the test
# goes on passing with some value of its scenario changed, and no assertion of a Then catches it
# with any; whether it compares anything takes reading it.
TERMINAL_ONLY: Final = frozenset({interface_final("pasa_con_otro_valor")})
# The kinds of the tests that call no code from their steps, which the report counts apart (O9).
UNCALLED: Final = TERMINAL_ONLY | {interface_final("fuera_del_proceso")}
_REGISTER_NOTE: Final = "el test lo escribió una persona: Lictor no lo ha juzgado frente al rojo"


@dataclass(frozen=True)
class ProbedTest:
    """What the probe found of one scenario's test: its outcome and kind, never a text."""

    sid: str
    outcome: ProbeOutcome
    kind: str
    test: str = ""
    # The entry points outside the process its scenario names, when its test only opens
    # connections or launches processes: what a person asserts it by (0.39.0).
    by: tuple[str, ...] = ()

    def record(self) -> dict[str, object]:
        told: dict[str, object] = {
            "test": self.test,
            "outcome": self.outcome,
            "kind": self.kind,
        }
        return {**told, **self.entry_point()}

    def entry_point(self) -> dict[str, object]:
        """What an event keeps of those points; nothing without one."""
        return {"entry_point": list(self.by)} if self.by else {}

    @staticmethod
    def of(sid: str, raw: object) -> "ProbedTest | None":
        """Read one back from the state; None for anything that isn't one."""
        if not isinstance(raw, Mapping):
            return None
        outcome = _OUTCOMES.get(str(raw.get("outcome")))
        kind, test = raw.get("kind"), raw.get("test", "")
        if outcome is None or not isinstance(kind, str):
            return None
        named = test if isinstance(test, str) else ""
        return ProbedTest(sid, outcome, kind, named, asserted_by_point(raw))


def asserted_by_point(raw: Mapping[str, object]) -> tuple[str, ...]:
    """The entry points an event or the state says a test is asserted by; none if it says none."""
    found = raw.get("entry_point")
    return tuple(str(point) for point in found) if isinstance(found, list) else ()


def terminal_only(tests: Iterable[ProbedTest]) -> tuple[str, ...]:
    """The scenarios whose test is only asserted at a terminal."""
    return tuple(test.sid for test in tests if test.kind in TERMINAL_ONLY)


def probed(
    sid: str,
    cls: str,
    found: ScenarioTest,
    proof: InterfaceProof | None,
    entry: EntryOutcome | None = None,
) -> ProbedTest:
    """Judge one test the probe ran: whether it passes, and what the interface proved of it.

    A reopened one never goes through the impostor (ADR-0011): its test is the same one, and only
    a person knows whether the change was only of wording. `proof` is None for a new one only
    when the profile has no impostor of the interface. `entry` is what its control showed of the
    entry points: a step that goes in beneath the one it names is told first, whatever the
    interface proved, since a green promises that interface (ADR-0029).
    """
    if isinstance(found, str):
        return ProbedTest(sid, found, found)
    if found.status != "passed":
        return ProbedTest(sid, "failing", f"{FAILING}:{found.status}", found.name)
    if entry is not None and entry.below:
        return ProbedTest(sid, "invalid", entry_kind(entry), found.name)
    return _passing(sid, cls, found.name, proof)


def entry_kind(entry: EntryOutcome) -> str:
    """The kind of a test a step of which goes in beneath the points it names: the first such
    step's points in process, and its line."""
    step = entry.having("por_debajo")[0]
    wanted = [point for point in step.named.entries if point not in step.outside]
    return f"{ENTRY_POINT}:{','.join(wanted)}:{step.named.step.line}"


def _passing(sid: str, cls: str, test: str, proof: InterfaceProof | None) -> ProbedTest:
    """A test that passes: by its class, and by what the interface proved of a new one."""
    if cls == "reopened":
        return ProbedTest(sid, "unproved", RESPECIFIED, test)
    if proof is None:
        return ProbedTest(sid, "unproved", NO_INTERFACE_IMPOSTOR, test)
    if proof.proved:
        return ProbedTest(sid, "proved", PROVED, test)
    if proof.fixable:
        return ProbedTest(sid, "invalid", f"{INTERFACE_FIXABLE}:{proof.outcome}", test)
    kind = interface_final(proof.outcome)
    by = tuple(point.id for point in proof.named) if kind in UNCALLED else ()
    return ProbedTest(sid, "unproved", kind, test, by)


def why_text(kind: str) -> str:
    """Why Lictor couldn't prove a test, or what stops it, rebuilt from its kind."""
    family, _, detail = kind.partition(":")
    if family == INTERFACE_FINAL:
        return interface_result_text(detail)
    if family == INTERFACE_FIXABLE:
        return _FIXABLE_TEXT.get(detail, detail or "no comprueba el resultado")
    if family == ENTRY_POINT:
        return _entry_why(detail)
    if family == FAILING:
        return f"su test no pasa en HEAD ({detail})"
    if family == WAITED:
        return (
            f"un test de la persona lo espera y la segunda pasada no lo probó: {held_text(detail)}"
        )
    return _WHY.get(kind, kind)


def _entry_why(detail: str) -> str:
    """`cli:14`, or `cli,api:14`, in words."""
    entries, _, line = detail.partition(":")
    named = [f"`{entry}`" for entry in entries.split(",")]
    if len(named) == 1:
        return f"no entra por el punto de entrada {named[0]}, que nombra el paso de la línea {line}"
    return (
        f"no entra por ninguno de los puntos de entrada {' y '.join(named)}, que nombra el paso "
        f"de la línea {line}"
    )


def by_text(points: Sequence[str]) -> str:
    """« por `instalacion`», the points a scenario is asserted by; nothing without one."""
    return f" por {' y '.join(f'`{point}`' for point in points)}" if points else ""


def assertion_text(found: ProbedTest, moment: Moment = "pause") -> str:
    """What a person asserts of one scenario: a clause, «Afirmas que …» before it."""
    sid, test, kind = found.sid, found.test, found.kind
    if kind == RESPECIFIED:
        told = f"solo cambió la redacción de {sid}; su test `{test}` sigue pasando"
    else:
        told = f"el código de HEAD cumple {sid}{by_text(found.by)} y su test `{test}` lo comprueba"
        if kind not in TERMINAL_ONLY:
            told = f"{told}; Lictor no pudo probarlo: {why_text(kind)}"
    return f"{told}; {_REGISTER_NOTE}" if moment == "register" else told


def claim_text(verb: str, test: ProbedTest, moment: Moment = "pause") -> str:
    """The whole sentence a person reads before asserting one, without its final stop: `verb`
    («Afirmas», «afirmarías») and what; the fact against a test goes first (0.39.0)."""
    said = f"que {assertion_text(test, moment)}"
    if test.kind not in TERMINAL_ONLY:
        return f"{verb} {said}"
    fact = why_text(test.kind)
    first = fact[0].upper() if verb[0].isupper() else fact[0]
    return f"{first}{fact[1:]}. Aun así {verb.lower()} {said}"


def problem_text(found: ProbedTest, moment: Moment = "register") -> str:
    """Why nobody is asked about a test: what is wrong with it, by its outcome.

    Without a test, `register` sends to a run, whose driver writes it; at the end of a run the
    sealed driver already wrote one, which the probe no longer finds (N10).
    """
    sid, test = found.sid, found.test
    if found.outcome == "no_test" and moment == "pause":
        return f"{sid} no tiene test en HEAD, aunque lo tenía cuando se selló el driver"
    if found.outcome == "no_test":
        return (
            f"{sid} no tiene test en HEAD. Si el código ya lo cumple, lanza `lictor run`: su "
            "driver escribirá el test y, si Lictor no puede probarlo, el run te preguntará al final"
        )
    if found.outcome == "invalid":
        entry = found.kind.startswith(f"{ENTRY_POINT}:")
        what = "" if entry else "no comprueba el resultado: "
        return f"{sid}: su test `{test}` {what}{why_text(found.kind)}; corrígelo"
    if found.outcome == "failing":
        return f"{sid}: {why_text(found.kind)}, `{test}`"
    if found.outcome == WAITED:
        return _waited_problem(found, moment)
    return f"{sid}: {why_text(found.kind)}"


def _waited_problem(found: ProbedTest, moment: Moment) -> str:
    """Why a test the second run held is no one's to assert: at the end of a run nobody will
    implement it; at `register`, a run's implementer can."""
    told = f"{found.sid}: {why_text(found.kind)}."
    if moment == "pause":
        return f"{told} {WAITED_REMEDY}"
    return (
        f"{told} Un test de la persona que lo espera tiene que pasar antes de registrarlo: lanza "
        "`lictor run` para que su implementador lo haga pasar"
    )


# What a test held at the end can do (ADR-0026): nobody implements its scenario in this run.
WAITED_REMEDY: Final = (
    "El test de la persona espera a un escenario que nadie implementará en este run: átalo a "
    "otro, o corrige el driver en el checkout y lanza `--new`, que juzga el driver de HEAD tal "
    "como esté, sin reescribirlo"
)


def waited_test(found: ProbedTest, why: str) -> ProbedTest:
    """A test the second run held: no one is asked about it, and nothing registers it."""
    return ProbedTest(found.sid, "waited", f"{WAITED}:{why}", found.test)


def stop_reason(stopping: Sequence[ProbedTest], unasked: Sequence[str] = ()) -> str:
    """The 10 of a run whose tests to assert can't be asked about (M5 of the third review).

    `unasked` are the ones a person could have asserted: this run ends without asking (N10).
    """
    ids = ", ".join(found.sid for found in stopping)
    each = "; ".join(problem_text(found, "pause") for found in stopping)
    told = f"No se puede preguntar a una persona por {ids}: {each}."
    # A held test is the person's, whose remedy its text already gives; the rest are the driver's.
    if any(found.outcome != WAITED for found in stopping):
        told = f"{told} {REMEDY}"
    return f"{told} {unasked_note(unasked, ending=True)}" if unasked else told


def probe_error_reason(ids: Sequence[str], cause: str) -> str:
    """The 10 of a run whose probe at its end told nothing: the acceptance or the impostor fell."""
    return (
        f"No se pudo juzgar {', '.join(ids)} al final de la ejecución, y no se pregunta a nadie: "
        f"{cause.rstrip('.')}. Corrige la causa y relanza: te preguntará entonces."
    )


def gap_reason(ids: Sequence[str]) -> str:
    """The 10 of a repeated probe that doesn't prove what a killed one registered (F1)."""
    return (
        f"La ejecución registró {', '.join(ids)} como "
        f"{_plural(ids, 'probado', 'probados')} por la interfaz antes de "
        "interrumpirse, y la prueba repetida ya no lo dice. "
        "Revisa ese commit: deshazlo si no es tuyo y relanza."
    )


def moved_reason(ids: Sequence[str], head: str) -> str:
    """The 10 of an assertion over a tree no one judged: HEAD moved since the probe."""
    return (
        f"No se registra la afirmación de {', '.join(ids)}: el árbol de HEAD ya no es el que se "
        f"probó (`{head[:12]}`). Relanza `lictor run`: volverá a probarlo y te preguntará."
    )


def _plural(ids: Sequence[str], one: str, many: str) -> str:
    return one if len(ids) == 1 else many


def unasked_note(ids: Sequence[str], *, ending: bool) -> str:
    """What an exit before the assertion says of what it never asked a person about (M10).

    A pause goes on, and that run asks at its end; an exit that ends the run leaves it to the
    next run in the worktree, whose sealed red check leaves them to assert again (N10).
    """
    names = ", ".join(ids)
    who = "el run siguiente en este worktree" if ending else "el run"
    return (
        f"Sin preguntar todavía: {names}. {_plural(ids, 'Su test pasa', 'Sus tests pasan')} y "
        f"Lictor no pudo probar que {_plural(ids, 'compruebe', 'comprueben')} el resultado: "
        f"{who} te preguntará al final."
    )


@dataclass(frozen=True)
class AssertionDecision:
    """What was asserted at the pause, what wasn't, with whose identity (git's), and how the
    answer arrived (`via`, 0.38.1): never who gave it, which Lictor can't know."""

    asserted: tuple[str, ...]
    declined: tuple[str, ...] = ()
    by: str = ""
    via: Via | Literal[""] = ""

    def same(self, other: "AssertionDecision") -> bool:
        """The same decision: the same IDs asserted, in any order; neither who nor how counts
        (M8)."""
        return set(self.asserted) == set(other.asserted)

    def record(self) -> dict[str, object]:
        return {
            "asserted": list(self.asserted),
            "declined": list(self.declined),
            "by": self.by,
            "via": self.via,
        }

    def flags(self) -> str:
        """The options of `lictor run` that give it."""
        return f"--assert {','.join(self.asserted)}" if self.asserted else "--no-assert"

    def answered(self, via: Via) -> "AssertionDecision":
        """The same decision, answered the way `via` says."""
        return replace(self, via=via)

    def leaving(self, ids: Collection[str]) -> "AssertionDecision":
        """The same decision without asserting those."""
        return replace(self, asserted=tuple(sid for sid in self.asserted if sid not in ids))

    def counts(self, vias: Sequence[Via], held: Collection[str]) -> bool:
        """Whether the answer counts: it arrived in a way that does here (`vias`: without a
        terminal only where the run's commit allows it, 0.38.2) and, without one, asserts none of
        `held`, which only a terminal asserts (0.39.0)."""
        if not self.via or self.via not in vias:
            return False
        return self.via == "terminal" or not set(self.asserted) & set(held)

    def against(
        self, waiting: Sequence[ProbedTest], vias: Sequence[Via]
    ) -> "AssertionDecision | None":
        """The decision over the tests that wait: every other one declined; None if it names
        another, or asserts something without saying with whose identity, or by an answer that
        doesn't count (`counts`). It takes the tests, not their IDs, so what they are is never
        left out."""
        ids = [test.sid for test in waiting]
        if not set(self.asserted) <= set(ids):
            return None
        if self.asserted and not (self.by and self.counts(vias, terminal_only(waiting))):
            return None
        declined = tuple(sid for sid in ids if sid not in self.asserted)
        return AssertionDecision(self.asserted, declined, self.by, self.via)

    @staticmethod
    def of(raw: object) -> "AssertionDecision | None":
        """Read a decision back; None for anything that isn't one (`Command(resume=True)`).

        A record without `via` is one from before 0.38.1: read, with nothing said of how."""
        if not isinstance(raw, Mapping):
            return None
        asserted, declined = _ids(raw.get("asserted")), _ids(raw.get("declined", []))
        by, via = raw.get("by", ""), raw.get("via", "")
        if asserted is None or declined is None or not isinstance(by, str):
            return None
        how = _via(via)
        if how is None:
            return None
        return AssertionDecision(asserted, declined, by, how)

    def asserter(self, vias: Sequence[Via], held: Collection[str]) -> "Asserter | None":
        """With whose identity and how it was answered; None for a decision that asserts nothing,
        says nothing of how, or whose answer doesn't count (`counts`)."""
        if not self.via or not self.asserted or not self.counts(vias, held):
            return None
        return Asserter(self.by, self.via)


@dataclass(frozen=True)
class Asserter:
    """With whose git identity an assertion was answered, and how the answer arrived (0.38.1)."""

    by: str
    via: Via

    def subject(self) -> str:
        """What the subject of the assertion's commit says after the IDs."""
        return _SUBJECT_VIA[self.via]


_SUBJECT_VIA: Final[Mapping[Via, str]] = {
    "terminal": "afirmado en un terminal",
    "unattended": "afirmado sin terminal",
}


# What a green asserted before 0.38.1 says: `Lictor-Asserted-By` and no `Lictor-Asserted-Via`.
NO_VIA_NOTE: Final = "sin registro de cómo (anterior a la 0.38.1)"


def asserted_how(by: object, via: object) -> str:
    """How a green was asserted, as far as Lictor knows: how the answer arrived and with whose
    git identity, never who gave it (0.38.1). Without `via`, only the identity."""
    who = f"con la identidad {by}" if by else "sin identidad"
    how = _via(via)
    if how:
        return f"{_SUBJECT_VIA[how]}, {who}"
    return f"afirmado {who}"


def how_note(via: object) -> str:
    """What follows a green asserted with nothing that says how (before 0.38.1): `NO_VIA_NOTE`,
    after a «; »; nothing for an answer whose way Lictor recorded. One place for every line that
    tells an asserted green, so they can't diverge."""
    return "" if via in _VIAS else f"; {NO_VIA_NOTE}"


@dataclass(frozen=True)
class Delegation:
    """Whether an assertion without a terminal counts here, and the commit that says why
    (0.38.2): the one whose `lictor.json` allows it, or, when it doesn't count, the run's start
    (`not_counted`) or the commit the run didn't start from (`later`)."""

    kind: DelegationKind = "none"
    sha: str = ""

    @property
    def allowed(self) -> bool:
        return self.kind == "allowed"

    def vias(self) -> tuple[Via, ...]:
        """The ways an answer counts: without a terminal too, only where the commit allows it."""
        return _VIAS if self.allowed else ANSWERED


NO_DELEGATION: Final = Delegation()


def unattended_start(raw: object) -> str:
    """The commit the run started from, when `run.started` says its `lictor.json` allows an
    assertion without a terminal (0.38.2); "" when it doesn't say so."""
    if not isinstance(raw, Mapping) or raw.get("unattended") is not True:
        return ""
    commit = raw.get("commit")
    return commit if isinstance(commit, str) else ""


# What a delegation doesn't cover, wherever one is told (0.39.0).
_BUT_AT_A_TERMINAL: Final = (
    "salvo el test que sigue pasando con otro valor en lugar de alguno de los de su escenario sin "
    "que una aserción de su Entonces cace ninguno, que solo se afirma en un terminal"
)


def unattended_line(start: str) -> str:
    """What the run's start, its report and `status` say of a start that allows an assertion
    without a terminal, beside the level of proof (0.38.2)."""
    return (
        f"Este run salió de `{start[:12]}`, cuyo `lictor.json` permite afirmar sin terminal: lo "
        "que Lictor no pueda probar puede afirmarse sin que nadie responda a una pregunta, "
        f"{_BUT_AT_A_TERMINAL}; esos verdes quedan marcados «afirmados sin terminal»."
    )


# What the report says after the greens asserted without a terminal (0.38.2).
UNATTENDED_NOTE: Final = (
    "- *Un verde «afirmado sin terminal» no lo respondió nadie: vale lo que valga la delegación "
    "que la persona escribió en `lictor.json`, no una prueba de Lictor.*"
)


# What `doctor` says of a `lictor.json` that allows an assertion without a terminal (0.38.2). It
# names no option: the pause and the refusal without a terminal say the command where it works.
UNATTENDED_CHECK: Final = "Afirmación sin terminal"


def unattended_check(*, at_head: bool, in_tree: bool) -> str | None:
    """What `doctor` tells of an assertion without a terminal: HEAD's `lictor.json` allows it,
    or only the tree's says so and it doesn't count; None when neither says so."""
    if at_head:
        return (
            f"`lictor.json` de HEAD permite afirmar sin terminal, {_BUT_AT_A_TERMINAL}; esos "
            "verdes quedan marcados «afirmados sin terminal»."
        )
    if in_tree:
        return (
            "`lictor.json` de este árbol permite afirmar sin terminal, y el de HEAD no: no cuenta "
            "hasta que esté en un commit de la persona. Si eres un agente, no lo escribas ni lo "
            "commitees."
        )
    return None


def allows_nothing(rev: str) -> bool:
    """What reads no commit: no assertion without a terminal anywhere (0.38.2)."""
    return False


def delegation(start: str, *, at_start: bool, in_tree: bool = False, later: str = "") -> Delegation:
    """Whether the commit an assertion is read from allows one without a terminal (0.38.2).

    Only a commit counts: `start` is the commit the run started from, or `register`'s HEAD, and
    `at_start` whether its `lictor.json` allows it. Neither the tree (`in_tree`) nor a commit the
    run didn't start from (`later`, its SHA) allows anything: they are only named. Without a
    commit to read, nothing is said."""
    if not start:
        return NO_DELEGATION
    if at_start:
        return Delegation("allowed", start)
    if later:
        return Delegation("later", later)
    return Delegation("not_counted", start) if in_tree else NO_DELEGATION


def confirmation(*, terminal: bool, yes: bool, unattended: bool) -> Confirmation:
    """Whether an assertion is asked at a terminal, taken without asking, or refused (0.38.1,
    0.38.2, ADR-0025).

    The key allows; the option asks: only `yes` where the commit allows it (`unattended`)
    asserts without a question, with a terminal or without one. `yes` elsewhere no longer
    asserts. Without a terminal there is no one to ask."""
    if yes:
        return "unattended" if unattended else "refused_yes"
    return "ask" if terminal else "refused_no_terminal"


# The only Lictor text that names the option, to say it no longer asserts (0.38.1).
YES_REFUSED: Final = (
    "`--yes` ya no afirma: una afirmación la responde una persona en un terminal. Lanza la misma "
    "orden sin `--yes` en tu terminal. Si eres un agente, no afirmes: díselo a la persona y espera."
)
NO_TERMINAL_REFUSED: Final = (
    "Una afirmación la responde una persona en un terminal, y esta orden no tiene uno en la "
    "entrada. Lanza la misma orden en tu terminal. Si eres un agente, no afirmes: díselo a la "
    "persona y espera."
)
# The only other Lictor text that names the option: where the run's commit allows it (0.38.2).
UNATTENDED_YES: Final = (
    "con `--yes` en la misma orden se afirma sin pregunta, y esos verdes quedan marcados "
    "«afirmados sin terminal» (`Lictor-Asserted-Via: unattended`), nunca como respondidos en un "
    "terminal."
)
# What the pause adds of a test that option doesn't assert, where it asserts the rest (0.39.0).
UNATTENDED_LEAVES: Final = "solo se afirma en un terminal: con `--yes` queda sin afirmar."
# What an assertion's pause and its refusal say to an agent where the commit allows it.
DELEGATED_AGENT_NOTE: Final = (
    "Si eres un agente: afirma solo si la persona te lo delegó a ti; si no, o si no lo sabes, no "
    "afirmes: enséñale esto y espera. Antes de afirmar comprueba cada test: cambia lo que espera, "
    "míralo fallar y déjalo como estaba, sin ningún cambio en el árbol."
)


def confirmation_refusal(kind: Confirmation, delegation: Delegation = NO_DELEGATION) -> str:
    """Why an assertion was refused, and what to do: never a way around the question, except
    the one the run's commit allows (0.38.2)."""
    if kind == "refused_yes":
        return f"{YES_REFUSED}{_uncounted(delegation)}"
    if delegation.allowed:
        return (
            "Una afirmación la responde una persona en un terminal, y esta orden no tiene uno en "
            f"la entrada. `lictor.json` del commit `{delegation.sha[:12]}` permite afirmar sin "
            f"terminal: {UNATTENDED_YES} {DELEGATED_AGENT_NOTE}"
        )
    return f"{NO_TERMINAL_REFUSED}{_uncounted(delegation)}"


def not_unattended(sid: str) -> str:
    """Why an answer without a terminal doesn't assert one, wherever a delegation allows the
    rest (0.39.0)."""
    return (
        f"{sid} no se afirma sin terminal: con otro valor en lugar de alguno de los de su "
        "escenario su test sigue pasando y ninguno lo caza una aserción de su Entonces, y eso lo "
        "lee una persona."
    )


def terminal_only_text(sid: str, then: Literal["paused", "closed", "register"]) -> str:
    """Why the option doesn't assert one, and what comes next: the pause goes on, it closes
    without it, or `register` leaves it out."""
    why = not_unattended(sid)
    if then == "paused":
        return (
            f"{why} No se ha afirmado nada: la pausa sigue. Lanza `lictor run --assert {sid}` en "
            "un terminal."
        )
    if then == "closed":
        return (
            f"{why} Queda sin afirmar: el run siguiente en este worktree te lo preguntará al "
            "final, en un terminal."
        )
    return f"{why} No se ha registrado: lanza `lictor register {sid}` en un terminal."


def uncalled_note(kinds: Mapping[str, str]) -> str | None:
    """How many of these asserted scenarios (their kind, by ID) have a test that calls no code
    from its steps, and of them how many pass with other values too; None without any (O9)."""
    uncalled = [sid for sid, kind in kinds.items() if kind in UNCALLED]
    if not uncalled:
        return None
    blind = sum(kinds[sid] in TERMINAL_ONLY for sid in uncalled)
    return (
        f"{len(uncalled)} ({', '.join(uncalled)}); de ellos, con un test que sigue pasando con "
        f"otros valores: {blind}"
    )


def _uncounted(delegation: Delegation) -> str:
    """The sentence that names a delegation that doesn't count here, after a space; "" else.

    It never says to write the key or to commit it: allowing it is the person's (O3)."""
    sha = delegation.sha[:12]
    if delegation.kind == "not_counted":
        return (
            f" `lictor.json` de este árbol permite afirmar sin terminal, pero el commit del que "
            f"salió este run (`{sha}`) no: en este run no cuenta. Permitirlo es de la persona, y "
            "cuenta en un run que salga de un commit suyo que lo diga. Si eres un agente, no lo "
            "escribas ni lo commitees."
        )
    if delegation.kind == "later":
        return (
            f" `lictor.json` en `{sha}` permite afirmar sin terminal, pero este run no salió de "
            "ese commit: aquí no cuenta. Responde en un terminal, o empieza otro run desde ese "
            "commit."
        )
    return ""


def _via(raw: object) -> Via | Literal[""] | None:
    """How a recorded answer arrived: `""` when the record doesn't say; None for no way known."""
    if raw == "":
        return ""
    return next((via for via in _VIAS if via == raw), None)


def _ids(raw: object) -> tuple[str, ...] | None:
    """The IDs of a list of strings, once each; None for anything else."""
    if not isinstance(raw, list) or not all(isinstance(sid, str) for sid in raw):
        return None
    return split_ids(raw)


def decided_record(
    decision: AssertionDecision, head: str, waiting: Sequence[str]
) -> dict[str, object]:
    """What `assertion.decided` keeps: the decision, and what it answers (M8)."""
    return {**decision.record(), "head": head, "waiting": sorted(waiting)}


def last_asserted(
    decided: Iterable[Mapping[str, object]],
    head: str,
    waiting: Sequence[ProbedTest],
    vias: Sequence[Via],
) -> AssertionDecision | None:
    """The last decision the journal recorded on this pause, matched by HEAD and what waited.

    Only one `against` accepts counts: a decision that asserts without saying how (0.38.0's) is
    no decision, and the pause asks as if there were none (review of P7-A, C3); nor is one
    without a terminal where the run's commit doesn't allow it (0.38.2), or that asserts what only
    a terminal does (0.39.0)."""
    ids = sorted(test.sid for test in waiting)
    found: AssertionDecision | None = None
    for data in decided:
        decision = AssertionDecision.of(data)
        answers = data.get("head") == head and data.get("waiting") == ids
        if decision is not None and answers and decision.against(waiting, vias) is not None:
            found = decision
    return found


def assertion_verdict(
    pause: Awaiting | None,
    waiting: Sequence[str],
    recorded: AssertionDecision | None,
    given: AssertionDecision | None,
) -> AssertionVerdict | Literal["differs"]:
    """What a resume does with the assertion given, against the one already recorded.

    At the assertion's pause a decision may be recorded only in the journal: a kill fell before
    its checkpoint, and it is applied again. Anywhere else one given is the one recorded, or a 10.
    """
    if given is not None and pause == "conflict":
        return "conflict_pause"
    if given is not None and recorded is not None and not recorded.same(given):
        return "differs"
    if pause == "assertion":
        return _at_the_pause(waiting, recorded, given)
    if given is not None and recorded is None:
        return "not_yet"
    return "go_on"


def _at_the_pause(
    waiting: Sequence[str], recorded: AssertionDecision | None, given: AssertionDecision | None
) -> AssertionVerdict:
    """At the assertion's pause: only the tests that wait, and applied once there is one."""
    if given is None:
        return "ask" if recorded is None else "apply"
    return "apply" if set(given.asserted) <= set(waiting) else "not_waiting"


def refusal_text(
    verdict: AssertionVerdict | Literal["differs"],
    *,
    waiting: Sequence[str] = (),
    given: AssertionDecision | None = None,
    recorded: AssertionDecision | None = None,
) -> str:
    """Why a resume refuses `--assert` or `--no-assert`, and what to do instead."""
    if verdict == "conflict_pause":
        return (
            "el run espera la decisión del conflicto del driver, no una afirmación. No se ha "
            "tocado nada: decide con `--conflict`."
        )
    if verdict == "differs" and recorded is not None:
        return (
            "la persona ya decidió sobre la afirmación de esta ejecución "
            f"(`{recorded.flags()}`), y una decisión no se cambia. No se ha tocado nada: relanza "
            "con esa misma, o sin opciones."
        )
    if verdict == "not_waiting":
        others = [sid for sid in (given.asserted if given else ()) if sid not in waiting]
        return (
            f"{', '.join(others)} no {_plural(others, 'espera', 'esperan')} afirmación en esta "
            f"ejecución; la esperan {', '.join(waiting)}. No se ha tocado nada."
        )
    return (
        "el run aún no espera afirmación: reanuda sin `--assert`; te preguntará al final. No se "
        "ha tocado nada."
    )


NO_RUN_TO_ASSERT: Final = (
    "`--assert` y `--no-assert` responden a una ejecución pausada para que afirmes, y no hay "
    "ninguna que reanudar. No se ha tocado nada."
)


def options_problem(
    asserted: Sequence[str] | None, no_assert: bool, *, conflict: bool, new: bool
) -> str | None:
    """Why `--assert` and `--no-assert` can't go as given; None when they can."""
    if asserted is None and not no_assert:
        return None
    if asserted is not None and no_assert:
        return "`--assert` y `--no-assert` no van juntos."
    if new:
        return (
            "`--assert` y `--no-assert` responden a una ejecución pausada para que afirmes; una "
            "ejecución nueva (`--new`) no tiene nada que afirmar."
        )
    if conflict:
        return (
            "`--assert` y `--conflict` no van juntos: cada uno responde a una pausa distinta, y "
            "nunca hay dos a la vez."
        )
    if asserted is not None and not split_ids(asserted):
        return (
            "`--assert` necesita los escenarios que afirmas: `--assert <ID>`, repetido o con comas."
        )
    return None


def given_decision(
    asserted: Sequence[str] | None, no_assert: bool, by: str
) -> AssertionDecision | None:
    """The decision the options give, once `options_problem` found none; None without one."""
    if no_assert:
        return AssertionDecision(())
    return AssertionDecision(split_ids(asserted), by=by) if asserted is not None else None


def waiting_tests(probe: object) -> list[ProbedTest]:
    """The tests an assertion's pause waits on, as `assertion_probe` keeps them."""
    ids = probe.get("ids") if isinstance(probe, Mapping) else None
    if not isinstance(ids, Mapping):
        return []
    found = [ProbedTest.of(str(sid), raw) for sid, raw in ids.items()]
    return [test for test in found if test is not None and test.outcome == "unproved"]


def held_at_end(probe: object) -> dict[str, str]:
    """The tests the probe's second run held, as `assertion_probe` keeps them: by scenario, why
    (ADR-0026), what the run's end and its report tell."""
    ids = probe.get("ids") if isinstance(probe, Mapping) else None
    if not isinstance(ids, Mapping):
        return {}
    found = [ProbedTest.of(str(sid), raw) for sid, raw in ids.items()]
    return {
        test.sid: test.kind.partition(":")[2]
        for test in found
        if test is not None and test.outcome == WAITED
    }


def pause_text(
    waiting: Sequence[ProbedTest],
    *,
    name: str | None,
    report: str,
    unfinished: Mapping[str, Sequence[str]] | None = None,
    delegation: Delegation = NO_DELEGATION,
) -> str:
    """What the assertion's pause says: what a person asserts, and the two ways on.

    Each line is what the person would assert, never a fact (N8). `unfinished` names what the
    run leaves undone besides, by why («en cuarentena», «retenidos»): the answer doesn't change
    them, and the run ends by them after it (N7). Where the run's commit allows an assertion
    without a terminal, it says so, with the command and the mark it leaves (0.38.2); without
    that, the text is 0.38.1's.
    """
    ids = [test.sid for test in waiting]
    branch = f" --branch {name}" if name else ""
    allowed = delegation.allowed
    each = "\n".join(_waiting_line(test, delegated=allowed) for test in waiting)
    who = (
        f"o quien ella delegó: `lictor.json` en `{delegation.sha[:12]}` permite afirmar sin "
        "terminal"
        if allowed
        else "nunca el agente que orquesta"
    )
    ways = f"; {UNATTENDED_YES} O deja " if allowed else ", o deja "
    note = DELEGATED_AGENT_NOTE if allowed else f"{AGENT_NOTE}{_uncounted(delegation)}"
    return (
        f"Ejecución pausada al final, {_besides(unfinished or {})}: Lictor no pudo probar que "
        f"{_plural(ids, 'el test de', 'los tests de')} {', '.join(ids)} "
        f"{_plural(ids, 'compruebe', 'comprueben')} el resultado, y lo decide una persona, "
        f"{who}.\n{each}\n"
        f"La persona afirma en su terminal con `lictor run{branch} --assert {','.join(ids)}`, "
        f"y responde a la pregunta{ways}"
        f"{_plural(ids, 'el escenario pendiente', 'los escenarios pendientes')} con "
        f"`lictor run{branch} --no-assert`. {note} Detalle en {report}"
    )


def _waiting_line(test: ProbedTest, *, delegated: bool) -> str:
    """What asserting one test means, and, where the option asserts, that it doesn't this one."""
    line = f"- {test.sid}: {claim_text('afirmarías', test)}."
    if not delegated or test.kind not in TERMINAL_ONLY:
        return line
    return f"{line} {test.sid} {UNATTENDED_LEAVES}"


# What every assertion's pause says to whoever reads it, which is most often an agent (0.38.1).
AGENT_NOTE: Final = (
    "Si eres un agente: no respondas a esta pausa; enséñale esto a la persona y espera."
)


def unfinished_scenarios(
    status: Mapping[str, str], excluded: Mapping[str, str] | None
) -> dict[str, list[str]]:
    """What a run leaves undone besides what waits for a person: by why, as the pause says it."""
    return {
        "en cuarentena": [sid for sid, st in status.items() if st == "quarantined"],
        "retenidos": [sid for sid in excluded_for(excluded, "held") if status.get(sid) != "green"],
    }


def _besides(unfinished: Mapping[str, Sequence[str]]) -> str:
    """What else the run leaves undone, which an answer doesn't change; or that it did the rest."""
    named = [f"{why}: {', '.join(ids)}" for why, ids in unfinished.items() if ids]
    if not named:
        return "con todo lo demás hecho"
    return (
        f"con lo demás terminado ({'; '.join(named)}; la respuesta no los cambia, y el run "
        "acabará por ellos)"
    )


def paused_line(ids: Sequence[str]) -> str:
    """What the terminal says when the run pauses for a person's assertion."""
    return f"⏸ al final: espera que una persona afirme {', '.join(ids)}."


def decided_line(raw: object) -> str | None:
    """What the terminal says when a resume applies the assertion."""
    decision = AssertionDecision.of(raw)
    if decision is None:
        return None
    if decision.asserted:
        asserted = f"{asserted_how(decision.by, decision.via)}: {', '.join(decision.asserted)}"
    else:
        asserted = "no se afirmó nada"
    left = f"; quedan sin afirmar {', '.join(decision.declined)}" if decision.declined else ""
    return f"Afirmación: {asserted}{left}."


def proved_subject(moment: Moment) -> str:
    """What the subject of the proved commit says after the IDs: when it was proved (N6)."""
    return f"probado por la interfaz {_SUBJECT_MOMENT[moment]}"


def proved_body(moment: Moment) -> str:
    """The body of the commit that registers what the interface proved at the end."""
    told = f"Probado por el impostor de la interfaz al final ({_MOMENT[moment]})."
    return (
        f"{told} Test escrito por una persona: no juzgado frente al rojo."
        if (moment == "register")
        else told
    )


def asserted_body(tests: Sequence[ProbedTest], passed_at: str, moment: Moment) -> str:
    """The body of an assertion's commit: each scenario's test, where it passed, the interface's
    result and the moment (F3)."""
    return "\n".join(
        f"{test.sid}: test `{test.test}`; pasó en {passed_at[:12]}; interfaz: "
        f"{why_text(test.kind)}{asserted_by_note(test.entry_point())}; momento: {_MOMENT[moment]}."
        for test in tests
    )


def asserted_by_note(told: Mapping[str, object]) -> str:
    """«; afirmado por `instalacion`», after what a commit or the report says of an assertion;
    nothing for one that names no point outside."""
    points = asserted_by_point(told)
    return f"; afirmado{by_text(points)}" if points else ""


_SUBJECT_MOMENT: Final[Mapping[Moment, str]] = {
    "pause": "al final",
    "register": "con lictor register",
}
_MOMENT: Final[Mapping[Moment, str]] = {
    "pause": "pausa al final de la ejecución",
    "register": "lictor register",
}


def awaiting_assertion(next_nodes: Sequence[str], values: Mapping[str, object]) -> bool:
    """Whether the run stands at the assertion's pause, as `awaiting_decision` reads the
    conflict's: from the snapshot, since a kill may leave `pause` next with no interrupt yet."""
    return (
        bool(next_nodes)
        and next_nodes[0] == "pause"
        and values.get("agent_signal") == AWAITING_ASSERTION
    )


def awaited(next_nodes: Sequence[str], values: Mapping[str, object]) -> Awaiting | None:
    """What a paused run waits for from a person: a decision on a conflict, an assertion, or
    nothing."""
    if awaiting_decision(next_nodes, values):
        return "conflict"
    return "assertion" if awaiting_assertion(next_nodes, values) else None
