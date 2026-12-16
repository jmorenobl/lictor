"""A person's test that waits for the scenario that brings its piece (ADR-0026).

Lictor tells every control command which scenarios must already be met, in `LICTOR_DUE`: their
IDs, sorted, separated by one space. Empty is not absent: in the first run the variable is there
and empty, so every test that waits skips; without it, every test runs, as in the project's CI.

A skipped case of a JUnit control whose reason carries `lictor: espera a <ID>` waits for that
scenario. The reason may be in the skip's message or in its text: a whole module that skips says
`collection skipped` in the message and the reason in the text. A case is named by its class name
and name, which is all a JUnit report gives, and that name has to be one case's in its report: a
runner that gives every case the same class name gives two tests of one name in two files the
same identity, and Lictor couldn't tell which of them runs later. The mark is invalid on an
expected failure, which the report also gives as a skip, and when it names no scenario or more
than one.

A case with the mark fails its control (`overdue`) when the mark is invalid, when another case
of its report shares its class name and name, when its scenario is due, and when it isn't a
scenario of `features/` or was retired. One that waits and isn't overdue is no skip for
`max_skipped`; a skip without the mark is still a skip (S33).
"""

import hashlib
import re
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Final

from lictor.domain.errors import SpecError
from lictor.domain.model import ScenarioId, TestCaseResult
from lictor.domain.verdicts import Failed, Verdict

DUE_VARIABLE: Final = "LICTOR_DUE"
WAIT_MARK: Final = "lictor: espera a"
# Linux caps each string of a process's environment, `NAME=value` and its NUL, at 128 KiB
# (`MAX_ARG_STRLEN`): about 12 000 scenarios of ten bytes each.
DUE_MAX_BYTES: Final = 128 * 1024 - len(DUE_VARIABLE) - 2
# How many marked cases a control's record names: the totals are in its counts.
PERSON_CASES_KEPT: Final = 10

# The mark and what follows it up to a colon, a quote or the end of the line: the free text after a
# colon is the person's, and a module's skip comes quoted in its text.
_MARK = re.compile(r"lictor:\s*espera\b(?P<rest>[^:'\"\n]*)")
_WAITS = re.compile(r"\s+a\s+(?P<id>\S+)\s*")
# What a runner calls the skip of a test that was expected to fail.
_EXPECTED_FAILURE = "xfail"
# What a whole module's skip says in its message; its reason is in the text.
_MODULE_SKIP = "collection skipped"


def due_value(ids: Iterable[str]) -> str:
    """What `LICTOR_DUE` says of these scenarios: their IDs, sorted, separated by one space."""
    return " ".join(sorted(set(ids)))


def due_ids(value: str) -> frozenset[str]:
    """The scenarios a value of `LICTOR_DUE` says are due."""
    return frozenset(value.split())


def due_hash(due: Collection[str] | None) -> str | None:
    """The hash of the list a command ran with, to explain an overdue case later; None without
    the variable."""
    if due is None:
        return None
    return hashlib.sha256(due_value(due).encode("utf-8")).hexdigest()


def due_size_problem(ids: Iterable[str]) -> str | None:
    """Why `LICTOR_DUE` couldn't name every one of these scenarios, if it couldn't.

    Every scenario of `features/` may be due at once: a run stops before spending anything.
    """
    size = len(due_value(ids).encode("utf-8"))
    if size <= DUE_MAX_BYTES:
        return None
    return (
        f"Los ID de los escenarios ocupan {size} bytes y {DUE_VARIABLE}, que los lleva a cada "
        f"control, admite {DUE_MAX_BYTES}: el sistema no deja pasar una variable mayor. "
        "Reparte los escenarios en proyectos más pequeños o acorta sus ID."
    )


def attempt_due(greens: Iterable[str], scenario: str | None = None) -> tuple[str, ...]:
    """What is due in a verification: the greens and, in an attempt, its scenario."""
    due = set(greens)
    if scenario is not None:
        due.add(scenario)
    return tuple(sorted(due))


@dataclass(frozen=True)
class WaitRules:
    """What a verification knows to judge the cases that wait: what is due (None: the variable
    isn't set, so everything is), the scenarios of `features/`, and the retired ones.

    `proving` are the candidates of a second run (ADR-0026, point 3): due as well, and a case
    that waits for one and skips again holds it instead of failing its control.
    """

    due: frozenset[str] | None
    scenarios: frozenset[str]
    retired: frozenset[str] = frozenset()
    proving: frozenset[str] = frozenset()

    @classmethod
    def of(
        cls,
        due: Iterable[str] | None,
        scenarios: Iterable[str],
        retired: Iterable[str] = (),
    ) -> "WaitRules":
        return cls(
            None if due is None else frozenset(due), frozenset(scenarios), frozenset(retired)
        )

    @property
    def env(self) -> dict[str, str]:
        """What a control command gets: the variable, unless nothing says what is due."""
        return {} if self.due is None else {DUE_VARIABLE: due_value(self.due)}

    @property
    def hash(self) -> str | None:
        return due_hash(self.due)

    @property
    def open_work(self) -> bool:
        """Whether the work is open: a scenario of `features/` isn't due yet. Without knowing
        what is due (a shallow clone), every scenario is, and the work reads as closed."""
        return self.due is not None and bool(self.scenarios - self.due)

    def proving_with(self, candidates: Iterable[str]) -> "WaitRules":
        """The rules of a second run over these candidates: due, and held by a skip again."""
        found = frozenset(candidates)
        due = None if self.due is None else self.due | found
        return replace(self, due=due, proving=found)


@dataclass(frozen=True)
class Waits:
    """A valid mark: the case waits for this scenario."""

    scenario: str


@dataclass(frozen=True)
class InvalidMark:
    """A mark that can't be honoured, and why, in a sentence that follows the case's name."""

    why: str


type Mark = Waits | InvalidMark

_ON_EXPECTED_FAILURE = (
    f"lleva la marca «{WAIT_MARK}» en un fallo esperado: la marca solo vale en un salto"
)
_MALFORMED = (
    f"lleva una marca mal formada: se escribe «{WAIT_MARK} <ID>», con el ID de un solo "
    "escenario y, si quieres, texto libre tras «:»"
)


def _marks(case: TestCaseResult) -> list[str]:
    """What follows each mark of a skipped case, in its message and its text."""
    if case.status != "skipped":
        return []
    texts = (text for text in (case.message, case.details) if text)
    return [match.group("rest") for text in texts for match in _MARK.finditer(text)]


def read_mark(case: TestCaseResult) -> Mark | None:
    """The mark a skipped case carries in its message or its text, or None if it has none."""
    found = _marks(case)
    if not found:
        return None
    if _EXPECTED_FAILURE in (case.skip_type or "").lower():
        return InvalidMark(_ON_EXPECTED_FAILURE)
    named = {_scenario_named(rest) for rest in found}
    if None in named or len(named) != 1:
        return InvalidMark(_MALFORMED)
    (scenario,) = named
    return Waits(scenario) if scenario is not None else InvalidMark(_MALFORMED)


def _scenario_named(rest: str) -> str | None:
    """The one scenario ID after the mark, or None if it names none or more than one."""
    match = _WAITS.fullmatch(rest)
    if match is None or match.group("id").startswith("@"):
        return None
    try:
        return ScenarioId(match.group("id")).value
    except SpecError:
        return None


def skip_reason(case: TestCaseResult) -> str:
    """What a skip says, from where it says it: a module's skip has it in its text."""
    message = (case.message or "").strip()
    if message and message != _MODULE_SKIP:
        return message
    details = (case.details or "").strip()
    match = _MARK.search(details)
    if match is None:
        return details or message
    return details[match.start() :].splitlines()[0].rstrip("'\")")


def case_key(classname: str, name: str) -> str:
    """How a case is named to a person: its class name and its name."""
    return f"{classname}::{name}" if classname else name


@dataclass(frozen=True)
class PersonCase:
    """A case with the mark: what it waits for, what it said, and why it fails, if it does."""

    classname: str
    name: str
    scenario: str | None  # None when the mark is invalid
    reason: str
    overdue: str | None = None  # the sentence that follows its name when it fails its control
    # In a second run, it skipped again waiting for a candidate: it holds it, failing nothing.
    holds: bool = False

    @property
    def key(self) -> str:
        return case_key(self.classname, self.name)

    @property
    def identity(self) -> tuple[str, str]:
        return (self.classname, self.name)


@dataclass(frozen=True)
class PersonTests:
    """The cases with the mark of one control's report, judged with what was due there."""

    due_hash: str | None
    cases: tuple[PersonCase, ...] = ()

    @property
    def waiting(self) -> tuple[PersonCase, ...]:
        return tuple(case for case in self.cases if case.overdue is None and not case.holds)

    @property
    def held(self) -> tuple[PersonCase, ...]:
        """The cases of a second run that skipped again, each holding its candidate."""
        return tuple(case for case in self.cases if case.holds)

    @property
    def overdue(self) -> tuple[PersonCase, ...]:
        return tuple(case for case in self.cases if case.overdue is not None)

    @property
    def waiting_identities(self) -> frozenset[tuple[str, str]]:
        """The cases that wait and aren't overdue: none of them is a skip for `max_skipped`."""
        return frozenset(case.identity for case in self.waiting)

    def by_scenario(self) -> dict[str, int]:
        """How many cases wait for each scenario, among those that aren't overdue."""
        counts = Counter(case.scenario for case in self.waiting if case.scenario is not None)
        return dict(sorted(counts.items()))


def overdue_why(scenario: str, rules: WaitRules) -> str | None:
    """Why a case that waits for that scenario fails its control, or None if it may wait.

    Without the variable every test has to run, whatever it waits for: in a shallow clone, and
    when the scenarios don't load, which says nothing of what they are.
    """
    if scenario not in rules.scenarios:
        return _unknown_why(scenario, rules)
    if scenario in rules.proving:
        return None
    if rules.due is None:
        return _unset_why(scenario)
    if scenario in rules.due:
        return (
            f"saltó cuando ya le tocaba: espera a {scenario}, que ya debe cumplirse, y tiene que "
            f"correr. Un test que espera salta solo si su escenario no está en {DUE_VARIABLE}; "
            "este saltó sin mirarla, y eso se arregla en el test, no en el código"
        )
    return None


def _unknown_why(scenario: str, rules: WaitRules) -> str:
    if rules.due is None:
        return _unset_why(scenario)
    if scenario in rules.retired:
        return (
            f"espera a {scenario}, que se retiró de features/: átalo a otro escenario o "
            "quítale el salto"
        )
    return f"espera a {scenario}, que no es un escenario de features/"


def _unset_why(scenario: str) -> str:
    return (
        f"saltó cuando ya le tocaba: espera a {scenario}, y sin {DUE_VARIABLE} todo test "
        "tiene que correr"
    )


def shared_why(count: int) -> str:
    """Why a case with the mark fails its control when `count` cases of its report, itself
    among them, have its class name and name."""
    return (
        f"comparte clase y nombre con otro caso de este informe ({count} con ese nombre): "
        "Lictor no puede saber cuál de ellos corre después. Dale un nombre único en el "
        "proyecto, p. ej. con la ruta de su fichero"
    )


def judge_person_tests(cases: Sequence[TestCaseResult], rules: WaitRules) -> PersonTests:
    """Every case of a report with the mark, and whether each one fails its control.

    The identities are counted over every case of the report, with the mark or without it: a
    mark on one that names more than one case can't be honoured.
    """
    identities = Counter((case.classname, case.name) for case in cases)
    found: list[PersonCase] = []
    for case in cases:
        mark = read_mark(case)
        if mark is None:
            continue
        reason = skip_reason(case)
        if isinstance(mark, InvalidMark):
            found.append(PersonCase(case.classname, case.name, None, reason, mark.why))
            continue
        shared = identities[(case.classname, case.name)]
        if shared > 1:
            found.append(PersonCase(case.classname, case.name, None, reason, shared_why(shared)))
            continue
        why = overdue_why(mark.scenario, rules)
        holds = why is None and mark.scenario in rules.proving
        found.append(PersonCase(case.classname, case.name, mark.scenario, reason, why, holds))
    return PersonTests(rules.hash, tuple(found))


def overdue_reason(tests: PersonTests) -> str | None:
    """What the failure of a control with overdue cases says of them, or None if it has none."""
    overdue = tests.overdue
    if not overdue:
        return None
    lines = [f"{len(overdue)} casos de tests de la persona saltaron cuando no debían:"]
    lines += [f"  - {case.key} {case.overdue}." for case in overdue[:PERSON_CASES_KEPT]]
    if len(overdue) > PERSON_CASES_KEPT:
        lines.append(f"  - y {len(overdue) - PERSON_CASES_KEPT} más")
    return "\n".join(lines)


def with_overdue(verdict: Verdict, tests: PersonTests) -> Verdict:
    """The control's verdict once its overdue cases count: each one is a failure of it."""
    reason = overdue_reason(tests)
    if reason is None:
        return verdict
    if isinstance(verdict, Failed):
        return Failed(f"{verdict.reason}\n{reason}")
    return Failed(reason)


def waiting_lines(tests: PersonTests) -> list[str]:
    """What `lictor check` tells of the cases that wait, per scenario: information, no failure."""
    return [
        f"{count} esperan a {scenario}; {scenario} no está en verde"
        for scenario, count in tests.by_scenario().items()
    ]


# What a run keeps of the cases that wait (`person_waits`, ADR-0026, point 5): only the blocking
# controls of an attempt feed it; a measuring one blocks nothing, and a `check` one doesn't run.


@dataclass(frozen=True, order=True)
class WaitingTest:
    """A case of a blocking control of the attempt that waits for a scenario not yet due."""

    scenario: str
    control: str
    classname: str
    name: str

    @property
    def module(self) -> str:
        """What names it to a person and groups it: its class name, or the module a whole
        module's skip names, which has none."""
        return self.classname or self.name

    @property
    def identity(self) -> tuple[str, str]:
        return (self.classname, self.name)


def waiting_in(control: str, tests: PersonTests) -> tuple[WaitingTest, ...]:
    """The cases of one control that wait for a scenario and aren't overdue."""
    return tuple(
        WaitingTest(case.scenario, control, case.classname, case.name)
        for case in tests.waiting
        if case.scenario is not None
    )


def merged_waits(
    earlier: Iterable[WaitingTest], found: Mapping[str, Sequence[WaitingTest]]
) -> tuple[WaitingTest, ...]:
    """What waits after a verification: what each control it ran found now, and what the
    controls it didn't run found before."""
    kept = [test for test in earlier if test.control not in found]
    return tuple(sorted({*kept, *(test for tests in found.values() for test in tests)}))


def without_scenarios(
    waits: Iterable[WaitingTest], scenarios: Collection[str]
) -> tuple[WaitingTest, ...]:
    """What still waits once these scenarios are green: their tests ran."""
    return tuple(test for test in waits if test.scenario not in scenarios)


def waits_for(waits: Iterable[WaitingTest], scenario: str) -> tuple[WaitingTest, ...]:
    return tuple(test for test in waits if test.scenario == scenario)


def waiting_modules(waits: Iterable[WaitingTest], scenarios: Collection[str]) -> list[str]:
    """The class names whose cases wait for any of these scenarios, each once, in order."""
    return sorted({test.module for test in waits if test.scenario in scenarios})


def waits_record(waits: Iterable[WaitingTest]) -> dict[str, list[dict[str, str]]]:
    """What the state keeps: by scenario, each case with its control (`person_waits`)."""
    record: dict[str, list[dict[str, str]]] = {}
    for test in sorted(waits):
        case = {"control": test.control, "classname": test.classname, "name": test.name}
        record.setdefault(test.scenario, []).append(case)
    return record


def waits_from_record(raw: object) -> tuple[WaitingTest, ...]:
    """That record read back; what doesn't follow its shape is left out."""
    if not isinstance(raw, Mapping):
        return ()
    found: list[WaitingTest] = []
    for scenario, cases in raw.items():
        if not isinstance(scenario, str) or not isinstance(cases, list):
            continue
        found.extend(
            WaitingTest(scenario, case["control"], case["classname"], case["name"])
            for case in cases
            if isinstance(case, Mapping)
            and all(isinstance(case.get(key), str) for key in ("control", "classname", "name"))
        )
    return tuple(sorted(found))


def waiting_at_end(status: Mapping[str, str], waits: Iterable[WaitingTest]) -> list[str]:
    """What the end of a run tells under each scenario not green: the tests that wait for it."""
    lines = []
    tests = tuple(waits)
    for scenario in sorted({test.scenario for test in tests}):
        if status.get(scenario) == "green":
            continue
        modules = ", ".join(waiting_modules(tests, (scenario,)))
        lines.append(f"{scenario} no está en verde, y lo esperan {modules}.")
    return lines


# What a second run proved (ADR-0026, point 3), as the journal and the state keep it.

# Why a second run held a candidate: a case that waited for it skipped again, failed, or didn't
# run; or a failure no mark tells whose it is, which holds them all.
HELD_AGAIN: Final = "salta"
HELD_FAILED: Final = "falla"
HELD_ABSENT: Final = "ausente"
HELD_UNATTRIBUTED: Final = "sin_atribuir"
_HELD_TEXT: Final[Mapping[str, str]] = {
    HELD_AGAIN: "un test que lo espera volvió a saltar",
    HELD_FAILED: "un test que lo espera falla",
    HELD_ABSENT: "un test que lo esperaba no corrió, y ausente no es probado",
    HELD_UNATTRIBUTED: "la pasada falló por algo que no se puede atribuir a un escenario",
}


def held_text(why: str) -> str:
    """Why a second run held a candidate, in a clause."""
    return _HELD_TEXT.get(why, why)


@dataclass(frozen=True)
class WaitedProof:
    """What the second run proved of the candidates some test waited for, and why it held the
    rest: none of them is green without its implementer until a run with exactly them due
    passed whole, with a passed case of each test that waited."""

    candidates: tuple[str, ...]
    held: Mapping[str, str] = field(default_factory=dict)
    due_hash: str | None = None  # of the list the last pass ran with
    passes: int = 0
    evidence: str | None = None  # where the last pass left its reports, relative to the project

    @property
    def proved(self) -> tuple[str, ...]:
        return tuple(sid for sid in self.candidates if sid not in self.held)

    def record(self) -> dict[str, object]:
        """What `verify.finished`, the red check's events and those of a green registered
        without an agent keep of it."""
        return {
            "candidates": list(self.candidates),
            "due_hash": self.due_hash,
            "held": dict(self.held),
            "passes": self.passes,
            "evidence": self.evidence,
        }


def waited_from_record(raw: object) -> WaitedProof | None:
    """`WaitedProof.record` read back, as the probe at the end keeps it in the run's state; None
    for one out of its shape."""
    if not isinstance(raw, Mapping) or not _proof_shaped(raw):
        return None
    due, evidence = raw.get("due_hash"), raw.get("evidence")
    return WaitedProof(
        tuple(str(sid) for sid in raw["candidates"]),
        {str(sid): str(why) for sid, why in raw["held"].items()},
        due if isinstance(due, str) else None,
        int(raw["passes"]),
        evidence if isinstance(evidence, str) else None,
    )


def _proof_shaped(raw: Mapping[str, object]) -> bool:
    texts = (raw.get("due_hash"), raw.get("evidence"))
    return (
        isinstance(raw.get("candidates"), list)
        and isinstance(raw.get("held"), Mapping)
        and isinstance(raw.get("passes"), int)
        and all(text is None or isinstance(text, str) for text in texts)
    )


def unproved_note(scenario: str, why: str) -> str:
    """What the quarantine of a scenario the second run held says when its implementer had
    nothing to write: the tree already met it, and the second run couldn't prove it."""
    return (
        f"El árbol ya cumplía la aceptación de {scenario}, pero la segunda pasada de los "
        f"controles no pudo probarlo ({held_text(why)}), así que no se dio por verde sin su "
        "implementador; su intento no cambió nada. Mira los tests de la persona que lo esperan."
    )


def never_ran_note(scenario: str, modules: Sequence[str], held: str | None = None) -> str:
    """What the quarantine of a scenario a person's test waited for says of that test: before
    its attempts it never ran, unless a second run that held the scenario saw it fail."""
    if held == HELD_FAILED:
        before = "antes de este escenario solo habían corrido en la segunda pasada, donde fallaron"
    else:
        before = "nunca habían corrido antes de este escenario"
    return (
        f"Los tests de la persona {', '.join(modules)} esperaban a {scenario} y {before}: "
        "pueden estar rotos por algo que no es la pieza."
    )


# What `lictor check` says when it can't tell what is due.
SHALLOW_DUE: Final = (
    f"Clon superficial: no se ven los verdes de git, así que {DUE_VARIABLE} no se fija y todo "
    "test de la persona corre, también los que esperan a un escenario."
)
UNLOADED_DUE: Final = (
    f"Los escenarios no cargan: {DUE_VARIABLE} no se fija y todo test de la persona corre, "
    "también los que esperan a un escenario."
)


# The journal's projection of the cases with the mark.


def person_tests_record(tests: PersonTests) -> dict[str, object]:
    """What the record of a control keeps of its cases with the mark: totals, how many wait for
    each scenario, the first ones with what they said (the overdue first), and the list's hash."""
    first = (*tests.overdue, *tests.waiting)[:PERSON_CASES_KEPT]
    return {
        "due_hash": tests.due_hash,
        "waiting": len(tests.waiting),
        "overdue": len(tests.overdue),
        "by_scenario": tests.by_scenario(),
        "cases": [
            {
                "classname": case.classname,
                "name": case.name,
                "scenario": case.scenario,
                "reason": case.reason,
                "overdue": case.overdue,
            }
            for case in first
        ],
    }


# What `lictor status` tells of them, from the run's state.


def person_tests_status(
    raw: object, status: Mapping[str, str], held: Mapping[str, str]
) -> list[dict[str, str | None]]:
    """The person's tests that still wait, by class name with their control and the scenario
    they wait for, and why a second run held it, if one did (`status --json`)."""
    still = {
        (test.module, test.control, test.scenario)
        for test in waits_from_record(raw)
        if status.get(test.scenario) != "green"
    }
    return [
        {"classname": module, "control": control, "waits": scenario, "held": held.get(scenario)}
        for module, control, scenario in sorted(still)
    ]


def person_tests_line(found: Sequence[Mapping[str, str | None]]) -> str | None:
    """What plain `status` says when a person's test waits; None when none does."""
    if not found:
        return None
    scenarios = ", ".join(sorted({str(entry["waits"]) for entry in found}))
    count = len({entry["classname"] for entry in found})
    modules = "1 módulo" if count == 1 else f"{count} módulos"
    return f"Tests de la persona: {modules} esperan a {scenarios}"
