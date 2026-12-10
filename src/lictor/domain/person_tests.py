"""A person's test that waits for the scenario that brings its piece (ADR-0026).

Lictor tells every control command which scenarios must already be met, in `LICTOR_DUE`: their
IDs, sorted, separated by one space. Empty is not absent: in the first run the variable is there
and empty, so every test that waits skips; without it, every test runs, as in the project's CI.

A skipped case of a JUnit control whose reason carries `lictor: espera a <ID>` waits for that
scenario. The reason may be in the skip's message or in its text: a whole module that skips says
`collection skipped` in the message and the reason in the text. A case is named by its class name
and name, which is all a JUnit report gives. The mark is invalid on an expected failure, which the
report also gives as a skip, and when it names no scenario or more than one.

A case with the mark fails its control (`overdue`) when its scenario is due, when it isn't a
scenario of `features/` or was retired, and when the mark is invalid. One that waits and isn't
overdue is no skip for `max_skipped`; a skip without the mark is still a skip (S33).
"""

import hashlib
import re
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, TypeGuard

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
    isn't set, so everything is), the scenarios of `features/`, and the retired ones."""

    due: frozenset[str] | None
    scenarios: frozenset[str]
    retired: frozenset[str] = frozenset()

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
        return tuple(case for case in self.cases if case.overdue is None)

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
    """Why a case that waits for that scenario fails its control, or None if it may wait."""
    if scenario not in rules.scenarios:
        if scenario in rules.retired:
            return (
                f"espera a {scenario}, que se retiró de features/: átalo a otro escenario o "
                "quítale el salto"
            )
        return f"espera a {scenario}, que no es un escenario de features/"
    if rules.due is None:
        return (
            f"saltó cuando ya le tocaba: espera a {scenario}, y sin {DUE_VARIABLE} todo test "
            "tiene que correr"
        )
    if scenario in rules.due:
        return (
            f"saltó cuando ya le tocaba: espera a {scenario}, que ya debe cumplirse, y tiene que "
            f"correr. Un test que espera salta solo si su escenario no está en {DUE_VARIABLE}; "
            "este saltó sin mirarla, y eso se arregla en el test, no en el código"
        )
    return None


def judge_person_tests(cases: Sequence[TestCaseResult], rules: WaitRules) -> PersonTests:
    """Every case of a report with the mark, and whether each one fails its control."""
    found: list[PersonCase] = []
    for case in cases:
        mark = read_mark(case)
        if mark is None:
            continue
        reason = skip_reason(case)
        if isinstance(mark, InvalidMark):
            found.append(PersonCase(case.classname, case.name, None, reason, mark.why))
            continue
        why = overdue_why(mark.scenario, rules)
        found.append(PersonCase(case.classname, case.name, mark.scenario, reason, why))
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


# What `lictor check` says when it can't tell what is due.
SHALLOW_DUE: Final = (
    f"Clon superficial: no se ven los verdes de git, así que {DUE_VARIABLE} no se fija y todo "
    "test de la persona corre, también los que esperan a un escenario."
)
UNLOADED_DUE: Final = (
    f"Los escenarios no cargan: {DUE_VARIABLE} no se fija y todo test de la persona corre."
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


@dataclass(frozen=True)
class RecordedPersonTests:
    """What a record kept of a control's cases with the mark."""

    due_hash: str | None
    waiting: int
    overdue: int
    by_scenario: Mapping[str, int]
    cases: tuple[PersonCase, ...] = ()


def person_tests_from_record(raw: object) -> RecordedPersonTests | None:
    """That projection read back, or None if it doesn't follow its shape."""
    if not isinstance(raw, Mapping):
        return None
    due, waiting, overdue = raw.get("due_hash"), raw.get("waiting"), raw.get("overdue")
    counts, cases = _counts_from(raw.get("by_scenario")), _cases_from(raw.get("cases"))
    if not (_optional_text(due) and _count(waiting) and _count(overdue)):
        return None
    if counts is None or cases is None:
        return None
    return RecordedPersonTests(due, waiting, overdue, counts, cases)


def _count(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _optional_text(value: object) -> TypeGuard[str | None]:
    return value is None or isinstance(value, str)


def _counts_from(raw: object) -> dict[str, int] | None:
    if not isinstance(raw, Mapping):
        return None
    counts = {k: v for k, v in raw.items() if isinstance(k, str) and _count(v)}
    return counts if len(counts) == len(raw) else None


def _cases_from(raw: object) -> tuple[PersonCase, ...] | None:
    if not isinstance(raw, list):
        return None
    read = [_case_from(item) for item in raw]
    return tuple(case for case in read if case is not None) if None not in read else None


def _case_from(item: object) -> PersonCase | None:
    if not isinstance(item, Mapping):
        return None
    classname, name, reason = item.get("classname"), item.get("name"), item.get("reason")
    scenario, overdue = item.get("scenario"), item.get("overdue")
    if not (isinstance(classname, str) and isinstance(name, str) and isinstance(reason, str)):
        return None
    if not (_optional_text(scenario) and _optional_text(overdue)):
        return None
    return PersonCase(classname, name, scenario, reason, overdue)
