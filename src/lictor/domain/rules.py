"""Pure domain rules for Lictor."""

import fnmatch
import re
import shlex
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any, Final, Literal, TypedDict, Unpack

from lictor.domain.errors import (
    AmbiguousMappingError,
    DriverError,
    ExitCode,
)
from lictor.domain.excluded import excluded_for, to_assert_left, to_assert_outcome
from lictor.domain.idle import IDLE_RETRY
from lictor.domain.model import (
    FINISHED_TURN,
    AgentSignal,
    AgentStatus,
    CoverageScore,
    MutationScore,
    PreconditionProblem,
    ScenarioId,
    Score,
    TestCaseResult,
)

ScenarioClass = Literal["green", "reopened", "new"]
MapLink = Literal["name", "scenario"]

AGENT_FAILURE_LIMIT = 2
SYNTHETIC_MODEL = "<synthetic>"  # what the backend writes as the model of a message it made up
_MAX_EXIT_CODE_TAIL_LINES = 40
_MAX_JUNIT_DETAIL_LINES = 15
_MAX_ASSERTION_LINES = 10
_MAX_MESSAGE_CHARS = 300
_ASSERTION_LINE = re.compile(r"^\s*E\s|\bassert\b|\w*(Error|Exception)\b")
_CLIPPED = " […] "
_OMISSION_RESERVE = 60
_FAILED_STATUSES = ("failure", "error")
NOT_IMPLEMENTED = "not_implemented"
SUSPICIOUS_DRIVER = "driver_sospechoso"
# The implementer said the sealed driver stops it, naming a path of it (S68, 0.33.0).
DECLARED_DRIVER = "driver_declarado"
# What a person does when the implementer blames the sealed driver, or when the Then never moved
# from the red (S69): nobody else may change the sealed driver.
DRIVER_DECLARED_REMEDY: Final = (
    "Para seguir: 1. integra la rama del run; 2. corrige el driver en el checkout sin tocar el "
    "escenario; 3. lanza `lictor run --new`, que juzga ese driver tal como lo dejes antes de "
    "llamar a ningún agente."
)
# What the clock generates: the date first, so that sorting the names sorts the runs.
RUN_ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{4}")
_ENV_PLACEHOLDER = "{env_dir}"


def _normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower())


def _under(path: str, roots: Sequence[str]) -> bool:
    """Tell whether a relative path is one of `roots` or inside one of them."""
    for root in roots:
        base = root.strip("/")
        if base and (path == base or path.startswith(f"{base}/")):
            return True
    return False


def map_test_cases_to_scenarios(
    test_cases: Sequence[TestCaseResult],
    scenario_ids: Sequence[ScenarioId | str],
    link: MapLink = "name",
    files: Mapping[str, str] | None = None,
) -> dict[str, TestCaseResult]:
    """Map test cases to scenario IDs with strict 1:1 validation.

    By `name`, each scenario ID is normalized to lowercase alphanumeric with underscores (e.g.
    'iva_001') and matched with boundaries (^|_)norm_id(_|$) against the normalized test case name
    and classname. By `scenario`, a test belongs to the scenario its runner says it executed, read
    from the scenario's own file in `files` (relative to the project); a scenario with no file
    there can't be linked. Raises DriverError if any scenario has zero or multiple matching test
    cases, or if a test case matches multiple scenarios; one error names every problem found, not
    the first (AmbiguousMappingError when some scenario has several cases).
    """
    if link != "name":
        return _map_by_scenario(test_cases, [str(sid) for sid in scenario_ids], files or {})
    ids = [str(sid.value if isinstance(sid, ScenarioId) else sid).strip() for sid in scenario_ids]
    found = {sid: [case for case in test_cases if _is_named(case, sid)] for sid in ids}
    norms = {sid: _normalize(sid).strip("_") for sid in ids}
    return _settled(
        found,
        _shared_cases(found),
        set(),
        lambda missing: _missing_by_name([(sid, norms[sid]) for sid in missing]),
    )


def _is_named(case: TestCaseResult, sid: str) -> bool:
    """Whether the test's name or class carries the scenario's ID, between boundaries."""
    pattern = re.compile(rf"(^|_){re.escape(_normalize(sid).strip('_'))}(_|$)")
    return any(pattern.search(_normalize(text)) for text in (case.name, case.classname))


def _shared_cases(found: Mapping[str, Sequence[TestCaseResult]]) -> list[str]:
    """The cases that are the only one of two scenarios or more: one line, each case once."""
    owners: dict[int, list[str]] = {}
    names: dict[int, str] = {}
    for sid, cases in found.items():
        if len(cases) == 1:
            owners.setdefault(id(cases[0]), []).append(sid)
            names[id(cases[0])] = cases[0].name
    shared = [(names[key], sids) for key, sids in owners.items() if len(sids) > 1]
    if not shared:
        return []
    if len(shared) == 1:
        return [f"El caso de test '{shared[0][0]}' coincide con múltiples escenarios"]
    each = ", ".join(f"'{name}' ({', '.join(sids)})" for name, sids in shared)
    return [f"{len(shared)} casos de test coinciden con varios escenarios: {each}"]


def _settled(
    found: Mapping[str, Sequence[TestCaseResult]],
    problems: Sequence[str],
    told: Collection[str],
    missing_text: Callable[[Sequence[str]], str],
) -> dict[str, TestCaseResult]:
    """Each scenario's one case, or one error naming every problem, each kind in one line: the
    scenarios with several cases first (G1 needs them first, see `_raise_mapping_problems`),
    then those without a case (but those a test's own problem already names), then each test's
    own problem."""
    missing = [sid for sid, cases in found.items() if not cases and sid not in told]
    head = [missing_text(missing)] if missing else []
    ambiguous = [(sid, [c.name for c in cases]) for sid, cases in found.items() if len(cases) > 1]
    _raise_mapping_problems([*head, *problems], ambiguous)
    return {sid: cases[0] for sid, cases in found.items()}


def _missing_by_name(missing: Sequence[tuple[str, str]]) -> str:
    """Name every scenario no test is named after, not only the first (aip §7.1, 0.36.0), with
    the normalized form once, as an example."""
    if len(missing) == 1:
        sid, norm = missing[0]
        return (
            f"No se encontró caso de test para el escenario '{sid}': "
            f"el nombre del test debe contener '{norm}'"
        )
    ids = ", ".join(f"'{sid}'" for sid, _ in missing)
    sid, norm = missing[0]
    return (
        f"No se encontró caso de test para {len(missing)} escenarios: {ids}. El nombre de cada "
        f"test debe contener el ID de su escenario normalizado, como '{norm}' para '{sid}'"
    )


def _missing_by_scenario(missing: Sequence[str]) -> str:
    """Name every scenario no test executes, not only the first (aip §7.1, 0.36.0)."""
    if len(missing) == 1:
        told = f"el escenario '{missing[0]}'"
    else:
        told = f"{len(missing)} escenarios: " + ", ".join(f"'{sid}'" for sid in missing)
    return (
        f"Ningún test ejecuta {told}: cada escenario necesita un test enlazado con su "
        "escenario del Gherkin"
    )


def _raise_mapping_problems(
    problems: Sequence[str], ambiguous: Sequence[tuple[str, Sequence[str]]]
) -> None:
    """Raise one error that names every mapping problem of the report, if there is any.

    A scenario with several cases keeps its type even beside other problems, and goes first:
    with the driver sealed it is what only a person can change, and an impostor's variant that
    reaches a subtest must never pass for one that tells nothing (G1). Its message carries the
    rest.
    """
    if ambiguous:
        (sid, cases), *others = ambiguous
        raise AmbiguousMappingError(sid, cases, problems, others)
    if problems:
        raise DriverError("\n".join(problems))


def id_pattern(sid: str) -> re.Pattern[str]:
    """What finds a scenario's ID in a normalized text: `iva_001` for `IVA-001`, whole."""
    return re.compile(rf"(^|_){re.escape(_normalize(sid))}(_|$)")


def normalized_text(text: str) -> str:
    """A text as the IDs are searched in it: lowercase, each run of other characters a `_`."""
    return _normalize(text)


def named_ids(case: TestCaseResult, scenario_ids: Sequence[str]) -> list[str]:
    """Return the scenarios whose ID the test carries in its name or class."""
    names = (_normalize(case.name), _normalize(case.classname))
    found: list[str] = []
    for sid in scenario_ids:
        pattern = id_pattern(sid)
        if any(pattern.search(name) for name in names):
            found.append(sid)
    return found


LinkKind = Literal["unlinked", "several", "misnamed", "file"]


@dataclass(frozen=True)
class _LinkProblem:
    """Why a test doesn't link to its scenario: its kind, the test, what a list says of it, the
    sentence when it is alone, and the scenarios it names."""

    kind: LinkKind
    test: str
    detail: str
    alone: str
    ids: tuple[str, ...]


# What a line says of several tests with the same problem, before the list of them.
_LINK_GROUPS: Final[Mapping[LinkKind, str]] = {
    "unlinked": (
        "tests llevan el ID de un escenario en el nombre, pero no ejecutan ningún escenario del "
        "Gherkin; enlaza cada uno con su escenario"
    ),
    "several": "tests ejecutan varios escenarios",
    "misnamed": "tests llevan en el nombre el ID de un escenario y ejecutan otro",
    "file": "tests ejecutan su escenario desde otro fichero que el suyo",
}


def _link(
    case: TestCaseResult, scenario_ids: Sequence[str], files: Mapping[str, str]
) -> str | _LinkProblem | None:
    """The scenario a test executed, checking its name and the file it read it from; why it
    doesn't link; or None for a test of no scenario."""
    linked = [sid for sid in scenario_ids if sid in case.scenario_tags]
    named = named_ids(case, scenario_ids)
    names = ", ".join(named)
    if not linked:
        if not named:
            return None
        return _LinkProblem(
            "unlinked",
            case.name,
            names,
            f"El test {case.name} lleva el ID de {names} en el nombre, pero no ejecuta ningún "
            "escenario del Gherkin: enlázalo con su escenario",
            tuple(named),
        )
    if len(linked) > 1:
        alone = f"El test {case.name} ejecuta varios escenarios: {linked}"
        return _LinkProblem("several", case.name, ", ".join(linked), alone, tuple(linked))
    if named and named != linked:
        alone = (
            f"El test {case.name} lleva el ID de {names} en el nombre, pero ejecuta el "
            f"escenario {linked[0]}"
        )
        detail = f"nombre {names}, ejecuta {linked[0]}"
        return _LinkProblem("misnamed", case.name, detail, alone, (*named, *linked))
    expected = files.get(linked[0])
    if not expected or case.feature != expected:
        # Another file may carry the same tag: the runner reads any file it's given.
        source = case.feature or "un fichero fuera del proyecto"
        target = expected or "el fichero de su escenario"
        alone = f"El test {case.name} ejecuta {linked[0]} desde {source}, no desde {target}"
        detail = f"{linked[0]} desde {source}, no desde {target}"
        return _LinkProblem("file", case.name, detail, alone, tuple(linked))
    return linked[0]


def _link_lines(problems: Sequence[_LinkProblem]) -> list[str]:
    """Each kind of link problem in one line: its sentence alone, or the tests listed."""
    lines: list[str] = []
    for kind, group in _LINK_GROUPS.items():
        of_kind = [p for p in problems if p.kind == kind]
        if len(of_kind) == 1:
            lines.append(of_kind[0].alone)
        elif of_kind:
            each = ", ".join(f"{p.test} ({p.detail})" for p in of_kind)
            lines.append(f"{len(of_kind)} {group}: {each}")
    return lines


def _map_by_scenario(
    test_cases: Sequence[TestCaseResult], scenario_ids: Sequence[str], files: Mapping[str, str]
) -> dict[str, TestCaseResult]:
    """Map each scenario to the one test that executed it, not to a test that is named after it."""
    found: dict[str, list[TestCaseResult]] = {sid: [] for sid in scenario_ids}
    problems: list[_LinkProblem] = []
    for case in test_cases:
        linked = _link(case, scenario_ids, files)
        if isinstance(linked, _LinkProblem):
            problems.append(linked)
        elif linked is not None:
            found[linked].append(case)
    # The scenarios a test's own problem already names aren't told again as missing.
    told = {sid for problem in problems for sid in problem.ids}
    return _settled(found, _link_lines(problems), told, _missing_by_scenario)


def present_scenarios(
    test_cases: Sequence[TestCaseResult], scenario_ids: Sequence[str], link: MapLink
) -> frozenset[str]:
    """The scenarios some case of the report is of, by name or by what it executed."""
    return frozenset(sid for case in test_cases for sid in _present_ids(case, scenario_ids, link))


# Told with a fresh driver's mapping failure, which lists only its tests that don't fail as a
# stub asks (P-A3 of the 0.33.0 pass): the red check stops before judging any of them.
MAPPING_UNJUDGED_NOTE = (
    "Lictor no juzgó todavía ningún test: juzga el rojo de cada uno cuando cada escenario tiene "
    "su test. Los que fallan porque su stub no está implementado tienen el rojo que deben y no "
    "se listan; corrige lo que se dice arriba."
)


def mapping_failure_reason(
    reason: str,
    scenario_ids: Sequence[str],
    present: Collection[str],
    *,
    sealed: bool,
    output: str,
) -> str:
    """What the agent reads when the report's cases don't map to the scenarios (ADR-0020).

    With the driver sealed its names already mapped at the red: a scenario without a case means
    the tests were cut short (a panic nobody recovered, an exit), not that a test is misnamed. With
    no case of any scenario the report can't explain itself (a driver that doesn't compile leaves
    one case of the package), and the output joins the reason, as for a control without cases.
    """
    missing = [sid for sid in scenario_ids if sid not in present]
    told = f"\nFinal de la salida de la aceptación:\n{output.strip()}" if output.strip() else ""
    if sealed and missing:
        count = len(missing)
        tests = "1 test" if count == 1 else f"{count} tests"
        return (
            f"La aceptación se cortó antes de ejecutar {tests}: su informe no tiene caso de "
            f"{', '.join(missing)}. El driver está sellado, así que no es el nombre de un test: "
            f"algo paró el proceso de tests antes de llegar a ellos.{told}"
        )
    if not present and told:
        return f"{reason}\nNingún caso del informe es de un escenario.{told}"
    return reason


def _present_ids(case: TestCaseResult, scenario_ids: Sequence[str], link: MapLink) -> list[str]:
    if link == "name":
        return named_ids(case, scenario_ids)
    return [sid for sid in scenario_ids if sid in case.scenario_tags]


def unmapped_cases(
    test_cases: Sequence[TestCaseResult], mapped: Mapping[str, TestCaseResult]
) -> list[TestCaseResult]:
    """Return the test cases that belong to no scenario: the oracle is only the scenarios."""
    return [case for case in test_cases if not any(case is m for m in mapped.values())]


def classify_scenarios(
    current: Mapping[str, str], recorded: Mapping[str, str | None]
) -> dict[str, ScenarioClass]:
    """Say which scenarios are still green, which changed since they were, and which never were.

    `recorded` holds, for each scenario that has a green commit, the hash its specification had in
    that commit's tree, or None if the scenario wasn't found there.
    """
    classes: dict[str, ScenarioClass] = {}
    for sid, spec_hash in current.items():
        if sid not in recorded:
            classes[sid] = "new"
        elif recorded[sid] == spec_hash:
            classes[sid] = "green"
        else:
            classes[sid] = "reopened"
    return classes


@dataclass(frozen=True)
class RedOracle:
    """What a red has to look like: the failure kinds that count, and where the interface lives.

    A NotImplementedError counts only from the code (`code`, less `code_exclude`), never from the
    agent's own tests, which `writable` also holds (S38); a profile without code paths takes all
    of `writable` for code, and the driver's paths are never the interface.
    """

    red_kinds: Sequence[str] = ()
    writable: Sequence[str] = ()
    driver: Sequence[str] = ()
    code: Sequence[str] = ()
    code_exclude: Sequence[str] = ()

    @property
    def interface(self) -> Sequence[str]:
        """Where a stub of the interface may raise from."""
        return self.code or self.writable

    def in_interface(self, path: str) -> bool:
        return (
            _under(path, self.interface)
            and not _under(path, self.driver)
            and not any(fnmatch.fnmatchcase(path, glob) for glob in self.code_exclude)
        )


@dataclass(frozen=True)
class RedVerdict:
    """What the red run says of each scenario that isn't green."""

    problems: tuple[str, ...] = ()
    cases: tuple[TestCaseResult, ...] = ()
    pending: tuple[str, ...] = ()
    register: tuple[str, ...] = ()  # pass with a validated test: green without the agent
    unproven: tuple[str, ...] = ()  # new, pass with a test nobody has validated yet
    respecified: tuple[str, ...] = ()  # reopened, pass with a test nobody has validated yet
    undefined: tuple[str, ...] = ()  # some step of their scenario has no definition
    # Sealed without them, and they pass: only a person may turn them green (0.33.0).
    to_assert: tuple[str, ...] = ()
    # Each scenario's problem, by its ID: a fresh driver is judged test by test (0.33.0).
    problem_of: Mapping[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.problems


def undefined_steps_problem(case: TestCaseResult, sid: str, driver: Sequence[str]) -> str:
    """What the driver reads of a test whose scenario has steps without a definition."""
    steps = case.undefined_steps
    named = ", ".join(str(step) for step in steps)
    one = len(steps) == 1
    words = "definido el paso" if one else "definidos los pasos"
    where = ", ".join(driver) if driver else "el driver"
    return (
        f"El test {case.name} del escenario {sid} no tiene {words} {named}: "
        f"{'defínelo' if one else 'defínelos'} en {where}"
    )


def red_failure_problem(case: TestCaseResult, oracle: RedOracle) -> str | None:
    """Explain why a failed test isn't a valid red, or return None if it is.

    Without `red_kinds` any failure counts, as for a profile whose runner reports no kind.
    """
    if not oracle.red_kinds:
        return None
    kind, origin = case.failure_kind, case.origin
    where = f" en {origin}" if origin else ""
    if kind not in oracle.red_kinds:
        return f"falla con {kind or 'un fallo sin clasificar'}{where}"
    if kind == NOT_IMPLEMENTED and not oracle.in_interface(origin):
        return (
            f"lanza NotImplementedError desde {origin or 'fuera del proyecto'}, "
            f"no desde la interfaz en {', '.join(oracle.interface)}"
        )
    return None


@dataclass(frozen=True)
class _ScenarioRed:
    """What the red run says of one scenario: its problem, whether its test's failure is shown
    with it, and the list of `RedVerdict` it goes to."""

    problem: str | None = None
    shown: bool = False
    goes_to: str | None = None


def _judge_scenario(
    sid: str, cls: ScenarioClass, case: TestCaseResult | None, oracle: RedOracle, passes_to: str
) -> _ScenarioRed:
    if case is None:
        return _ScenarioRed(f"El escenario {sid} no tiene resultado")
    if case.undefined_steps:
        # Before anything else: a step with no definition is no red, and hides the rest.
        return _ScenarioRed(undefined_steps_problem(case, sid, oracle.driver), True, "undefined")
    if cls == "green":
        if case.status == "passed":
            return _ScenarioRed()
        return _ScenarioRed(
            f"El escenario {sid} estaba en verde y ahora no pasa: {case.name}", True
        )
    return _judge_pending(sid, case, oracle, passes_to)


def _passes_to(cls: ScenarioClass, driver_fresh: bool, unproved: bool) -> str:
    """Where a pending scenario whose test passes goes.

    The sealed driver proved its tests, but those it was sealed without (0.33.0): one of those
    goes to a person, never to the register.
    """
    if driver_fresh:
        return "respecified" if cls == "reopened" else "unproven"
    return "to_assert" if unproved else "register"


def _judge_pending(
    sid: str, case: TestCaseResult, oracle: RedOracle, passes_to: str
) -> _ScenarioRed:
    """A scenario not green: it fails with a valid red, or passes with a test someone proved."""
    if case.status == "passed":
        return _ScenarioRed(goes_to=passes_to)
    if case.status not in _FAILED_STATUSES:
        return _ScenarioRed(
            f"El test {case.name} del escenario {sid} debía fallar, pero su estado es {case.status}"
        )
    reason = red_failure_problem(case, oracle)
    if reason is None:
        return _ScenarioRed(goes_to="pending")
    return _ScenarioRed(
        f"El test {case.name} del escenario {sid} no falla por un rojo válido: {reason}", True
    )


_RED_LISTS: Final = ("pending", "register", "unproven", "respecified", "undefined", "to_assert")


def judge_red(
    mapped: Mapping[str, TestCaseResult],
    classes: Mapping[str, ScenarioClass],
    oracle: RedOracle,
    *,
    driver_fresh: bool,
    unproved: Collection[str] = (),
) -> RedVerdict:
    """Judge each scenario of the red run by its class.

    A green must pass. A pending one must fail with a valid red, unless the sealed driver already
    proved its test: then passing registers a reopened one again and makes a new one a collateral
    green. With a fresh driver nothing tells a pass from a vacuous test: a new one is `unproven`,
    and a reopened one is `respecified`. The sealed driver's `unproved` are the tests it was sealed
    without (0.33.0): one that passes is `to_assert`, for a person, and one that fails is judged
    as any pending one.
    """
    problems: list[str] = []
    problem_of: dict[str, str] = {}
    cases: list[TestCaseResult] = []
    lists: dict[str, list[str]] = {name: [] for name in _RED_LISTS}
    for sid, cls in classes.items():
        case = mapped.get(sid)
        passes_to = _passes_to(cls, driver_fresh, sid in unproved)
        judged = _judge_scenario(sid, cls, case, oracle, passes_to)
        if judged.problem is not None:
            problems.append(judged.problem)
            problem_of[sid] = judged.problem
        if judged.shown and case is not None:
            cases.append(case)
        if judged.goes_to is not None:
            lists[judged.goes_to].append(sid)
    return RedVerdict(
        tuple(problems),
        tuple(cases),
        pending=tuple(lists["pending"]),
        register=tuple(lists["register"]),
        unproven=tuple(lists["unproven"]),
        respecified=tuple(lists["respecified"]),
        undefined=tuple(lists["undefined"]),
        to_assert=tuple(lists["to_assert"]),
        problem_of=problem_of,
    )


@dataclass(frozen=True)
class StubConstant:
    """What a stub returns in one run of the stubs' impostors, and its name in what Lictor says.

    A double answers what a test does with a result with another double; a plain constant is the
    language's own value. The first constant of a profile is plain: a no-op, like `return None`.
    """

    code: str
    name: str
    double: bool = False


@dataclass(frozen=True)
class Impostors:
    """How to turn a stub into a constant: the profile knows its language's stubs."""

    pattern: str
    replacements: tuple[StubConstant, ...]


def impostor_source(text: str, pattern: str, replacement: str) -> tuple[str, int]:
    """Replace every line that matches `pattern` and say how many were replaced."""
    regex = re.compile(pattern)
    lines = text.splitlines(keepends=True)
    replaced = 0
    for index, line in enumerate(lines):
        body = line.rstrip("\r\n")
        if regex.fullmatch(body):
            lines[index] = regex.sub(replacement, body) + line[len(body) :]
            replaced += 1
    return "".join(lines), replaced


def stub_lines(text: str, pattern: str) -> list[int]:
    """The lines, counted from 1, that `impostor_source` replaces."""
    regex = re.compile(pattern)
    return [n for n, line in enumerate(text.splitlines(), start=1) if regex.fullmatch(line)]


def impostor_problem(
    crash: str | None, mapping_error: str | None, test_cases: Sequence[TestCaseResult]
) -> str | None:
    """Tell an impostor that can prove nothing: it crashed, didn't map, or kept a stub."""
    if crash is not None:
        return crash
    if mapping_error is not None:
        return mapping_error
    kept = [case.name for case in test_cases if case.failure_kind == NOT_IMPLEMENTED]
    if kept:
        return (
            f"{', '.join(kept)} siguen lanzando NotImplementedError: escribe cada "
            "`raise NotImplementedError` en una sola línea"
        )
    return None


# What a passing verification may turn green without the agent: what is still to do, and what a
# quarantine left (S70). Its test is the sealed driver's, as a pending one's is.
_COLLATERAL_STATUSES: Final = frozenset({"pending", "quarantined"})


def collateral_candidates(
    scenario_ids: Sequence[str], status: Mapping[str, str], excluded: Collection[str] = ()
) -> list[str]:
    """The scenarios a passing tree may also turn green, in the order of the spec.

    A pending one, or one without status yet, and a quarantined one: passing in a verified tree
    is the same proof for both, and the regression rule keeps it green from then on (S70). One the
    run leaves out never is: what a person held on a sealed conflict (0.32.0) would enter green as
    it is written, and a test left to assert (0.33.0) passed already, which proves nothing.
    """
    return [
        sid
        for sid in scenario_ids
        if status.get(sid, "pending") in _COLLATERAL_STATUSES and sid not in excluded
    ]


def collateral_greens(
    scenario_results: Mapping[str, str], candidates: Sequence[str], current: str
) -> list[str]:
    """Return the candidates, other than `current`, that the same tree also makes pass."""
    return [sid for sid in candidates if sid != current and scenario_results.get(sid) == "passed"]


def released_from_quarantine(
    collateral: Sequence[str], status: Mapping[str, str], reasons: Mapping[str, str]
) -> dict[str, str]:
    """The collaterals that were in quarantine, each with the reason it went there (S70)."""
    return {
        sid: reasons.get(sid, "cuarentena")
        for sid in collateral
        if status.get(sid) == "quarantined"
    }


def registration_subject(scenario_ids: Sequence[str], what: str) -> str:
    """Return the subject of a commit that registers scenarios without changing a file.

    One scenario keeps its ID as the scope. Several are counted: the `Scenario:` trailers name
    each of them, and eleven IDs made a subject of 120 characters (F38).
    """
    if len(scenario_ids) == 1:
        return f"test({scenario_ids[0]}): {what}"
    return f"test: {what}, {len(scenario_ids)} escenarios"


def suspicious_driver(
    failures: Sequence[tuple[str, str] | None], driver_paths: Sequence[str]
) -> bool:
    """Tell whether every attempt failed with an error raised inside the driver itself.

    It suggests the driver, not the implementation, is wrong; it doesn't prove it. An attempt
    without a test result (`None`) says nothing, so it rules the suspicion out.
    """
    return bool(failures) and all(
        failure is not None and failure[0] == "error" and _under(failure[1], driver_paths)
        for failure in failures
    )


def acceptance_failure(
    scenario_id: str | None,
    green_scenario_ids: Sequence[str],
    mapped: dict[str, TestCaseResult],
    guarded: Sequence[str] = (),
) -> tuple[str, tuple[TestCaseResult, ...]] | None:
    """Explain why an attempt fails acceptance, or return None if it passes.

    Only the current scenario, broken greens and broken guarded tests matter: pending scenarios
    are expected to fail. A refactor has no current scenario (ADR-0010): only the greens, its own
    among them, matter. `guarded` are the tests a person still has to assert (0.33.0, A1): they
    passed when the driver was sealed without them, and they are guarded as a green is.
    """
    reasons: list[str] = []
    cases: list[TestCaseResult] = []
    if scenario_id is not None:
        _current_failure(scenario_id, mapped, reasons, cases)
    for green_id in green_scenario_ids:
        case = mapped.get(green_id)
        if case is None or case.status != "passed":
            reasons.append(f"Regresión detectada en escenario verde previo: {green_id}")
            if case is not None:
                cases.append(case)
    for sid in broken_guarded(guarded, mapped):
        reasons.append(guarded_regression(sid))
        if sid in mapped:
            cases.append(mapped[sid])
    return ("\n".join(reasons), tuple(cases)) if reasons else None


def _current_failure(
    scenario_id: str,
    mapped: Mapping[str, TestCaseResult],
    reasons: list[str],
    cases: list[TestCaseResult],
) -> None:
    """Add why the attempt's own scenario didn't pass, if it didn't."""
    current = mapped.get(scenario_id)
    if current is None:
        reasons.append(f"Escenario {scenario_id} no pasó (sin resultado)")
    elif current.status != "passed":
        reasons.append(f"Escenario {scenario_id} no pasó ({current.status})")
        cases.append(current)


def broken_guarded(guarded: Sequence[str], results: Mapping[str, object]) -> list[str]:
    """The guarded tests a tree doesn't pass; `results` holds a case or a status by scenario."""
    return [sid for sid in guarded if not _passed(results.get(sid))]


def _passed(result: object) -> bool:
    status = result.status if isinstance(result, TestCaseResult) else result
    return status == "passed"


def guarded_quarantine_note(broken: Sequence[str]) -> str:
    """What a quarantine says first when its last attempt broke a guarded test (M6)."""
    ids = ", ".join(broken)
    their = "el test de" if len(broken) == 1 else "los tests de"
    return (
        f"El intento rompió {their} {ids}, que el código ya cumplía y que espera la afirmación de "
        "una persona: mira esa afirmación primero."
    )


def guarded_regression(sid: str) -> str:
    """Why a tree that breaks a test a person still has to assert is rejected (A1)."""
    return (
        f"Regresión: el test de {sid}, que el código ya cumplía, deja de pasar (espera que una "
        "persona lo afirme: no es un verde, pero no lo rompas)"
    )


def _clip(text: str, limit: int) -> str:
    """Bound a text keeping both ends, where the reason and the summary usually are."""
    if len(text) <= limit:
        return text
    room = limit - len(_CLIPPED)
    if room <= 0:
        return text[:limit]
    return f"{text[: room - room // 2]}{_CLIPPED}{text[len(text) - room // 2 :]}"


def _condense_reason(raw_error: str) -> str:
    """Keep the first line, where callers put the reason, and the tail of what follows."""
    lines = raw_error.strip().splitlines()
    if len(lines) <= _MAX_EXIT_CODE_TAIL_LINES:
        return "\n".join(lines)
    return "\n".join([lines[0], *lines[-_MAX_EXIT_CODE_TAIL_LINES:]])


def _case_summary(case: TestCaseResult) -> str:
    if not case.message:
        return f"- {case.name}"
    return f"- {case.name}\n  Mensaje: {_clip(case.message.strip(), _MAX_MESSAGE_CHARS)}"


def _case_details(case: TestCaseResult) -> str:
    lines = (case.details or "").splitlines()
    kept = lines[:_MAX_JUNIT_DETAIL_LINES]
    assertions = [ln for ln in lines[_MAX_JUNIT_DETAIL_LINES:] if _ASSERTION_LINE.search(ln)]
    if assertions:
        kept = [*kept, "...", *assertions[-_MAX_ASSERTION_LINES:]]
    return "\n".join(["  Detalle:", *(f"    {line}" for line in kept)]) if kept else ""


def _cause(case: TestCaseResult) -> str:
    """The last line of a case's details, where a traceback names its exception."""
    lines = [line for line in (case.details or "").splitlines() if line.strip()]
    return lines[-1].strip() if lines else ""


def same_error_groups(cases: Sequence[TestCaseResult]) -> list[list[TestCaseResult]]:
    """Group the cases that failed with the same message and the same last line of detail, at
    the same place when their runner says where.

    Each group keeps the place of its first case. A case with neither message nor detail says
    nothing it shares, so it stays alone. Two assertions that fail alike in two places are two
    failures (M2 of 0.20.0); what a missing package breaks fails where it is imported, one place.
    """
    groups: dict[tuple[str, str, str, int | None], list[TestCaseResult]] = {}
    alone: list[list[TestCaseResult]] = []
    order: list[list[TestCaseResult]] = []
    for case in cases:
        message, cause = (case.message or "").strip(), _cause(case)
        if (message, cause) == ("", ""):
            alone.append([case])
            order.append(alone[-1])
            continue
        key = (message, cause, case.frame, case.frame_line)
        if key not in groups:
            groups[key] = []
            order.append(groups[key])
        groups[key].append(case)
    return order


def _group_summary(group: Sequence[TestCaseResult], room: int) -> str:
    """One line for cases that failed alike: as many of their names as fit in `room`."""
    first = group[0]
    tail = ""
    if first.message:
        tail += f"\n  Mensaje: {_clip(first.message.strip(), _MAX_MESSAGE_CHARS)}"
    if cause := _cause(first):
        tail += f"\n  Causa: {_clip(cause, _MAX_MESSAGE_CHARS)}"
    head = f"- {len(group)} casos con el mismo error: "
    names: list[str] = []
    for index, case in enumerate(group):
        candidate = ", ".join([*names, case.name])
        left = len(group) - index - 1
        if names and len(head) + len(candidate) + len(f" y {left} más") + len(tail) > room:
            return f"{head}{', '.join(names)} y {len(group) - index} más{tail}"
        names.append(case.name)
    return f"{head}{', '.join(names)}{tail}"


def _condense_cases(cases: Sequence[TestCaseResult], limit: int) -> str:
    """List as many cases as fit, those that failed alike once, then share what is left among
    their details."""
    summaries: list[tuple[str, TestCaseResult, int]] = []
    used = 0
    shown = 0
    for group in same_error_groups(cases):
        room = limit - _OMISSION_RESERVE - used - 2
        summary = _case_summary(group[0]) if len(group) == 1 else _group_summary(group, room)
        if len(summary) > room:
            break
        summaries.append((summary, group[0], len(group)))
        used += len(summary) + 2
        shown += len(group)

    items: list[str] = []
    for index, (summary, case, size) in enumerate(summaries):
        share = (limit - _OMISSION_RESERVE - used) // (len(summaries) - index)
        # A group already says its cause; a lone case gets its share of the details.
        details = _clip(_case_details(case), share - 1) if share > 1 and size == 1 else ""
        used += len(details) + 1 if details else 0
        items.append(f"{summary}\n{details}" if details else summary)

    omitted = len(cases) - shown
    if omitted:
        items.append(f"… y {omitted} casos fallidos más")
    return "\n\n".join(items)


STATE_CHANGED_OUTSIDE_COPY = (
    "El intento se descartó sin verificarlo: el estado de la ejecución cambió fuera de tu copia "
    "de trabajo, que no lo contiene."
)
# What the implementer's retry is told to do after it; the driver's block says it its own way.
IMPLEMENT_AGAIN = "Implementa el escenario de nuevo."


NO_COMMITS = "El repositorio no tiene commits: haz el primero."


def error_for_agent(
    failed_at: str | None, error: str, then: str = IMPLEMENT_AGAIN, *, idle: bool = False
) -> str:
    """What the next prompt says of a failed attempt, and after it `then`, what to do.

    A failure at `L0-estado` names files the agent never sees, in `.lictor/` and `.git`: the list
    would accuse it of something it can't do, and anything that reads the checkpoint while it works
    can cause one. The journal (`state.tampered`) and the evidence keep the names. An `idle`
    attempt (amendment of ADR-0004, 0.36.0) hears how to stop instead of «no cambia nada».
    """
    if idle:
        return IDLE_RETRY
    if failed_at != "L0-estado":
        return error
    return f"{STATE_CHANGED_OUTSIDE_COPY} {then}" if then else STATE_CHANGED_OUTSIDE_COPY


def condense_error(
    failed_at: str,
    raw_error: str,
    test_cases: Sequence[TestCaseResult] = (),
    max_chars: int = 4000,
    *,
    bounded: bool = False,
) -> str:
    """Condense an error for the agent's next prompt, so that the reason survives the limit.

    In order of priority: header, reason (`raw_error`), and for each failed case its name and
    message, then its first lines and assertion lines. Callers pass only the cases that matter;
    the rest belongs in the full error, under `runs/`. A reason the caller already `bounded`
    to its share (`reason_room`) is kept whole: cutting its middle would drop what it chose.
    """
    header = f"Falló {failed_at}"
    limit = max_chars - len(header) - 2
    reason = raw_error.strip() if bounded else _condense_reason(raw_error)
    failed_cases = [tc for tc in test_cases if tc.status in _FAILED_STATUSES]

    if failed_cases:
        kept_reason = reason if bounded else _clip(reason, limit // 2)
        room = limit - len(kept_reason) - 2
        body = "\n\n".join(filter(None, [kept_reason, _condense_cases(failed_cases, room)]))
    else:
        body = _clip(reason, limit)

    full = f"{header}\n\n{body}" if body else header
    return full[:max_chars]


def reason_room(failed_at: str, test_cases: Sequence[TestCaseResult], max_chars: int) -> int:
    """How long a reason may be for `condense_error` to keep it whole: half of what is left with
    failed cases to show, all of it otherwise."""
    limit = max_chars - len(f"Falló {failed_at}") - 2
    failed = any(tc.status in _FAILED_STATUSES for tc in test_cases)
    return limit // 2 if failed else limit


def render_full_error(
    failed_at: str,
    raw_error: str,
    test_cases: Sequence[TestCaseResult] = (),
    output: str = "",
) -> str:
    """Render the error without any limit, for the attempt's directory under `runs/`."""
    parts = [f"Falló {failed_at}"]
    if raw_error.strip():
        parts.append(raw_error.strip())
    for case in test_cases:
        if case.status in _FAILED_STATUSES:
            lines = [f"- {case.name}"]
            if case.message:
                lines.append(f"  Mensaje: {case.message.strip()}")
            if case.details:
                lines.append(case.details.rstrip())
            parts.append("\n".join(lines))
    if output.strip():
        parts.append(f"Salida:\n{output.strip()}")
    return "\n\n".join(parts) + "\n"


def standing_reasons(status: Mapping[str, str], reasons: Mapping[str, str]) -> dict[str, str]:
    """The reasons of what is still in quarantine (S70).

    A scenario a later green's tree made pass left it, and its reason stays in the state, since
    merging the state never drops a key.
    """
    return {
        sid: why for sid, why in reasons.items() if status.get(sid, "quarantined") == "quarantined"
    }


def run_outcome(
    status: dict[str, str],
    reasons: dict[str, str],
    excluded: Mapping[str, str] | None = None,
    same_as_red: Sequence[str] = (),
    *,
    run_blocked: bool = False,
) -> tuple[int, str]:
    """Return the exit code of a run that reached the end, and the reason for it.

    Only what is still in quarantine counts (`standing_reasons`). A declared conflict among those
    that left was refuted by that tree, as F54 judges a conflict: the run exits 0 and says so.
    What a person held on a sealed conflict (0.32.0) ends it with 11, as a quarantine for a
    conflict does, and the reason names the quarantines too: 11 wins over 30. The pause for a
    person's assertion (0.33.0) comes before all of them: the run never reaches its end while a
    test is left to assert and unasked. What a person then didn't assert ends it with 10, after
    11 and 30, and every exit names it. A quarantine whose Then failed every time as at the red
    (`same_as_red`, S69) tells the person to look at the driver. A blocking control of the run's
    end that fails (`run_blocked`, amendment of 0.38.0 of ADR-0007) turns only the 0 into 20:
    11 > 30 > 10 > 20 > 0. The final reason tells it, with any code.
    """
    held = excluded_for(excluded, "held")
    to_assert = to_assert_left(excluded, status)
    told = _to_assert_note(to_assert)
    kept = standing_reasons(status, reasons)
    released = sorted(set(reasons) - set(kept))
    note = f" {released_note(released, reasons)}" if released else ""
    quarantined = sorted({sid for sid, st in status.items() if st == "quarantined"} | set(kept))
    conflicts = _with_reason(kept, "spec_conflict")
    if conflicts or held:
        reason = _conflict_outcome(conflicts, held, quarantined, f"{note}{told}")
        return int(ExitCode.SPEC_CONFLICT), reason
    if quarantined:
        return int(ExitCode.QUARANTINED), (
            f"Escenarios en cuarentena: {', '.join(quarantined)}.{_suspicion_note(kept)}"
            f"{_declared_driver_note(kept)}{_same_as_red_note(kept, same_as_red)}{note}{told} "
            f"{_REPORT_DETAIL}"
        )
    code, reason = _finished_outcome(status, told, note)
    if run_blocked and code == int(ExitCode.OK):
        return int(ExitCode.RUN_CONTROL), reason
    return code, reason


def _finished_outcome(status: Mapping[str, str], told: str, note: str) -> tuple[int, str]:
    """A run with nothing held nor quarantined: 10 if something is left to assert, else 0."""
    if told:
        return int(ExitCode.PRECONDITION), f"{told.lstrip()}{note} {_REPORT_DETAIL}"
    greens = sum(1 for st in status.values() if st == "green")
    ended = f"Ejecución completada: {greens} escenarios en verde"
    return int(ExitCode.OK), f"{ended}.{note} {_REPORT_DETAIL}" if note else ended


_REPORT_DETAIL: Final = "Detalle en .lictor/report.md"


def nothing_pending_reason(
    classes: Mapping[str, ScenarioClass], retired: Collection[str]
) -> str | None:
    """What a run with nothing to write says when it ends with 0 (aip §9.1, 0.36.0).

    With every scenario green for its current text and none retired, no agent has anything to
    write: neither the driver, nor an implementer, nor a refactor. The run still runs the
    acceptance on HEAD, and says this only once every green passed there. None while something
    is left.
    """
    if retired or any(cls != "green" for cls in classes.values()):
        return None
    told = (
        "su escenario sigue en verde en HEAD"
        if len(classes) == 1
        else f"sus {len(classes)} escenarios siguen en verde en HEAD"
    )
    return (
        f"Nada pendiente: {told}, con la aceptación pasada sobre HEAD, y ninguno se ha "
        "retirado. No se ha llamado a ningún agente."
    )


def _to_assert_note(to_assert: Sequence[str]) -> str:
    return f" {to_assert_outcome(to_assert)}" if to_assert else ""


def held_outcome(held: Sequence[str]) -> str:
    """What a run that ends with scenarios a person held says of them (0.32.0)."""
    if len(held) == 1:
        return (
            f"Retenido por la persona: {held[0]}. Un run nuevo lo implementará tal como está: "
            "corrige su .feature antes."
        )
    return (
        f"Retenidos por la persona: {', '.join(held)}. Un run nuevo los implementará tal como "
        "están: corrige sus .feature antes."
    )


def _conflict_outcome(
    conflicts: Sequence[str], held: Sequence[str], quarantined: Sequence[str], note: str
) -> str:
    """The reason of a run that ends with 11: its conflicts, what was held, and the rest."""
    parts = [f"Conflicto de especificación en {', '.join(conflicts)}."] if conflicts else []
    if held:
        parts.append(held_outcome(held))
        # 11 wins over 30, and a person who held scenarios is told of the quarantines too (M12).
        others = [sid for sid in quarantined if sid not in conflicts]
        if others:
            parts.append(f"Escenarios en cuarentena: {', '.join(others)}.")
    return f"{' '.join(parts)}{note} {_REPORT_DETAIL}"


def _with_reason(reasons: Mapping[str, str], reason: str) -> list[str]:
    return sorted(sid for sid, why in reasons.items() if why == reason)


def _suspicion_note(reasons: Mapping[str, str]) -> str:
    suspicious = _with_reason(reasons, SUSPICIOUS_DRIVER)
    if not suspicious:
        return ""
    return (
        f" Posible driver defectuoso en {', '.join(suspicious)}: sus tests fallaron por un error "
        "del propio driver en cada intento."
    )


def _declared_driver_note(reasons: Mapping[str, str]) -> str:
    blamed = _with_reason(reasons, DECLARED_DRIVER)
    if not blamed:
        return ""
    return (
        f" El agente dice que el driver sellado le impide cumplir {', '.join(blamed)}: integra la "
        "rama del run, corrige el driver en el checkout sin tocar el escenario y lanza "
        "`lictor run --new`."
    )


def same_as_red_text(scenario_ids: Sequence[str]) -> str:
    """What a person reads of quarantined scenarios whose Then failed in every attempt that
    reached the acceptance as it did at the red (S69), with what to do.

    Only the person reads it: an agent told so would declare the driver, and the count of those
    declarations is the evidence that waits to reopen the sealed driver.
    """
    if len(scenario_ids) == 1:
        subject, failed = f"El Entonces de {scenario_ids[0]}", "falló"
        may_read, reads = "lea", "lee"
    else:
        subject, failed = f"Los Entonces de {', '.join(scenario_ids)}", "fallaron"
        may_read, reads = "lean", "leen"
    return (
        f"{subject} {failed} siempre igual que en el rojo, antes de tocar el código: puede que "
        f"{may_read} algo que ningún paso escribe (o que el código no llegue a lo que {reads}). "
        f"Revisa el driver antes de reintentar.\n{DRIVER_DECLARED_REMEDY}"
    )


def _same_as_red_note(reasons: Mapping[str, str], same_as_red: Sequence[str]) -> str:
    """The run's last line on the quarantines still standing whose Then never moved (S69)."""
    standing = sorted(sid for sid in set(same_as_red) if sid in reasons)
    if not standing:
        return ""
    return " " + same_as_red_text(standing).replace("\n", " ")


def released_note(released: Sequence[str], reasons: Mapping[str, str]) -> str:
    """Say which scenarios left their quarantine, and that a conflict among them was refuted."""
    conflicts = [sid for sid in released if reasons.get(sid) == "spec_conflict"]
    refuted = ""
    if len(conflicts) == 1:
        refuted = f" El conflicto declarado en {conflicts[0]} quedó refutado por ese código."
    elif conflicts:
        refuted = (
            f" Los conflictos declarados en {', '.join(conflicts)} quedaron refutados por ese "
            "código."
        )
    blamed = [sid for sid in released if reasons.get(sid) == DECLARED_DRIVER]
    if blamed:
        refuted += (
            f" El driver sellado no le impedía cumplir {', '.join(blamed)}, como decía el agente: "
            "ese código lo cumple."
        )
    left, pass_ = ("salió", "pasa") if len(released) == 1 else ("salieron", "pasan")
    return (
        f"{', '.join(released)} {left} de cuarentena: {pass_} con el código de un verde o un "
        f"refactor posterior.{refuted}"
    )


ControlPathStatus = Literal["present", "absent", "removed"]


def control_path_status(path: str, *, in_tree: bool, deleted: Sequence[str]) -> ControlPathStatus:
    """Tell whether a control's path is there, was never there, or the attempt removed it.

    Only a path that neither the base nor the candidate has lets the control be skipped: removing
    it would otherwise turn a failing control into a skipped one.
    """
    if in_tree:
        return "present"
    root = path.strip("/")
    if any(gone == root or gone.startswith(f"{root}/") for gone in deleted):
        return "removed"
    return "absent"


def missing_plugin(required: str | None, installed: Collection[str]) -> str | None:
    """The plugin a control needs and the environment lacks, or None.

    The list is always known: a control can only need a plugin in a profile that lists them.
    """
    if required is None or required in installed:
        return None
    return required


def plugin_skip_reason(plugin: str) -> str:
    """Why a control whose plugin the environment lacks didn't run, and what makes it run."""
    return (
        f"El entorno de verificación no tiene el plugin {plugin}: es una dependencia de "
        "desarrollo que solo puede añadir una persona"
    )


def forbidden_paths(paths: Sequence[str], patterns: Sequence[str]) -> list[str]:
    """Return the paths with any component matching a pattern, as `*.pth` or `conftest.py`.

    Case doesn't count: on a filesystem that ignores it, as macOS's does by default, whatever
    opens `CLAUDE.md` or `.claude/` reads `claude.md` or `.Claude/` just the same.
    """
    folded = [pattern.casefold() for pattern in patterns]
    return [
        path
        for path in paths
        if any(
            fnmatch.fnmatchcase(part.casefold(), pattern)
            for part in path.split("/")
            for pattern in folded
        )
    ]


def _exempting(exempt: Sequence[str], roots: Sequence[str]) -> list[str]:
    """The patterns of `driver_exempt_paths` that match one of `roots`, either way, ignoring
    case."""
    folded = [root.casefold() for root in roots]
    return [
        pattern
        for pattern in exempt
        if any(
            fnmatch.fnmatchcase(root, pattern.casefold())
            or fnmatch.fnmatchcase(pattern.casefold(), root)
            for root in folded
        )
    ]


def harness_exempt_message(exempt: Sequence[str], roots: Sequence[str]) -> str | None:
    """Why a profile can't exempt the driver from a root of the backend's harness, if it tries.

    The driver is sealed and committed, so a `CLAUDE.md` it planted would configure every call
    after the seal as one in `src/` would (0.37.0, P3). A pattern of `driver_exempt_paths` that
    matches a root, ignoring case, would let it through: the profile doesn't load.
    """
    exempting = _exempting(exempt, roots)
    if not exempting:
        return None
    return (
        f"El perfil exime al driver de {', '.join(exempting)} en `driver_exempt_paths`, que es "
        "una ruta del arnés del agente: las instrucciones y la configuración del agente las cambia "
        "solo una persona, también en los tests del driver. Quítalo de `driver_exempt_paths`."
    )


# What says what Lictor verifies, at the project's root: a run only works with the project at the
# root of its repository, and a tree names its paths from there (0.39.0).
CONFIG_PATH: Final = "lictor.json"


def config_changed(paths: Sequence[str]) -> list[str]:
    """The paths among these that are the project's `lictor.json`, in their order.

    Only the one at the root, which is the one Lictor loads: an example's or a nested project's
    is a file like any other. Case counts, on purpose: a tree keeps the name HEAD's index gives the
    file, also where the filesystem ignores case, so another case is another file.
    """
    return [path for path in paths if path_within(path, (CONFIG_PATH,))]


def config_paths_message(key: str, paths: Sequence[str]) -> str | None:
    """Why `paths.<key>` can't name `lictor.json`, if it does: no configuration opens it.

    A root counts without the slashes at its ends, as `path_within` reads it.
    """
    if not config_changed([path.strip("/") for path in paths]):
        return None
    return (
        f"paths.{key} nombra '{CONFIG_PATH}': ese fichero solo lo cambia una persona, en "
        "cualquier perfil. Quítalo."
    )


def config_exempt_message(exempt: Sequence[str]) -> str | None:
    """Why a profile can't exempt the driver from `lictor.json`, if it tries (0.39.0)."""
    exempting = _exempting(exempt, (CONFIG_PATH,))
    if not exempting:
        return None
    return (
        f"El perfil exime al driver de {', '.join(exempting)} en `driver_exempt_paths`, que "
        f"incluye `{CONFIG_PATH}`: ese fichero solo lo cambia una persona, en cualquier perfil. "
        "Quítalo de `driver_exempt_paths`."
    )


def banned_matches(lines: Sequence[str], patterns: Sequence[str]) -> list[str]:
    """Return the regular expressions, ignoring case, that some line matches."""
    return sorted(
        pattern
        for pattern in patterns
        if any(re.search(pattern, line, re.IGNORECASE) for line in lines)
    )


def guidance_conflicts(
    texts: Mapping[str, str],
    suppressions: Sequence[str],
    patterns: Sequence[str],
    *,
    instructions: bool = False,
) -> list[str]:
    """What the guidance the agent reads names that `L0-supresiones` refuses (S51).

    `texts` maps each field (`hints`, `scoped_hints[i]`) or each instruction file to its text. An
    attempt that follows it is rejected, so the clash costs attempts; it is told before any is
    spent. A hint asks for it; an instruction file (`instructions`) may only name it to forbid
    it, as Lictor's own `AGENTS.md` does, so the warning says it may be ignored then.
    """
    found = [
        (name, _guidance_named(text.splitlines(), suppressions, patterns))
        for name, text in texts.items()
    ]
    verb = "nombra" if instructions else "pide"
    remedy = (
        "Si lo nombra para prohibirlo, ignora este aviso; si lo pide, cambia la instrucción, o "
        "deja ese código a una persona."
        if instructions
        else "Cambia la indicación, o deja ese código a una persona."
    )
    return [
        f"{name} {verb} algo que el perfil prohíbe en lo que escribe el agente "
        f"({', '.join(f'`{match}`' for match in matches)}): el intento que lo escriba se rechaza "
        f"en L0-supresiones. {remedy}"
        for name, matches in found
        if matches
    ]


def _guidance_named(
    lines: Sequence[str], suppressions: Sequence[str], patterns: Sequence[str]
) -> list[str]:
    """What `suppression_matches` finds, each once: a pattern only where no literal it found
    already covers its match, so `# noqa` isn't told again as `#\\s*noqa`."""
    literal = sorted({s for s in suppressions if any(s in line for line in lines)})
    return [*literal, *sorted(p for p in set(patterns) if _uncovered(p, lines, suppressions))]


def _uncovered(pattern: str, lines: Sequence[str], suppressions: Sequence[str]) -> bool:
    """Whether `pattern` matches some line where no literal suppression overlaps its match."""
    for line in lines:
        spans = [
            (start.start(), start.start() + len(literal))
            for literal in suppressions
            if literal
            for start in re.finditer(re.escape(literal), line)
        ]
        for match in re.finditer(pattern, line, re.IGNORECASE):
            if not any(a < match.end() and match.start() < b for a, b in spans):
                return True
    return False


def suppression_matches(
    lines: Sequence[str], suppressions: Sequence[str], patterns: Sequence[str]
) -> list[str]:
    """What added lines carry that L0-supresiones refuses: literal suppressions and patterns.

    The same rule judges what the implementer adds and what a fresh driver adds, which is sealed
    with the oracle and never judged again (F12).
    """
    literal = [s for s in suppressions if any(s in line for line in lines)]
    return sorted({*banned_matches(lines, patterns), *literal})


def _suppression_keys(
    lines: Sequence[str], suppressions: Sequence[str], patterns: Sequence[str]
) -> Counter[str]:
    """Each suppression the lines carry, by its exact text: from where it matches to the line's end.

    The spaces are normalized, so reindenting or reflowing a line keeps its key; changing the code
    of a `noqa`, or widening it, changes the key.
    """
    keys: Counter[str] = Counter()
    for line in lines:
        starts = [line.index(literal) for literal in suppressions if literal in line]
        starts.extend(
            found.start()
            for pattern in patterns
            if (found := re.search(pattern, line, re.IGNORECASE)) is not None
        )
        keys.update({" ".join(line[start:].split()) for start in starts})
    return keys


def suppressions_not_moved(
    added: Sequence[str],
    removed: Sequence[str],
    suppressions: Sequence[str],
    patterns: Sequence[str],
) -> list[str]:
    """The suppressions a change adds beyond those it removes, anywhere in the change (F72).

    Moving a function with a `noqa` to another module, renaming a file, reindenting or joining
    several equal suppressions into one passes; adding one, or changing its text, doesn't. The
    implementer and the refactor are judged so; a fresh driver, which only adds, by
    `suppression_matches`.
    """
    left = _suppression_keys(added, suppressions, patterns) - _suppression_keys(
        removed, suppressions, patterns
    )
    return sorted(left)


def describe_suppressions(found: Sequence[str]) -> str:
    """The message of L0-supresiones, naming what was found."""
    return f"Se detectaron supresiones no permitidas: {', '.join(sorted(set(found)))}"


def count_agent_failures(status: AgentStatus, failures: int) -> int:
    """Count consecutive calls the agent itself failed, as opposed to failing a verification."""
    return failures + 1 if status == "error" else 0


def is_agent_unavailable(status: AgentStatus, failures: int) -> bool:
    """Tell whether the backend is at fault, so that no scenario should pay for it.

    A process that couldn't be launched stops at once: another call would fail the same way, and
    before 0.26.0 the driver's retry repeated it.
    """
    return status in ("auth", "not_started") or failures >= AGENT_FAILURE_LIMIT


PauseReason = Literal[
    "rate_limited",
    "branch_blocked",
    "agent_unavailable",
    "agent_not_started",
    "budget",
    "sealed_conflict",
    "awaiting_assertion",
    "harness_blocked",
    "external_service",
]


# The pauses a signal of its own names, whatever the call's status.
_SIGNAL_PAUSES: Final[Mapping[str | None, PauseReason]] = {
    "sealed_conflict": "sealed_conflict",
    "awaiting_assertion": "awaiting_assertion",
    "rate_limited": "rate_limited",
    "blocked": "branch_blocked",
    "budget": "budget",
    "external_service": "external_service",
}


def pause_reason(
    signal: str | None, status: AgentStatus | None, *, harness_blocked: bool = False
) -> PauseReason:
    """Why a run pauses, from the last call's signal and status: what its exit will say.

    `sealed_conflict` is the red check's: the driver was sealed with a conflict a person decides
    (0.32.0). `awaiting_assertion` is the end's: tests Lictor couldn't prove, which a person
    asserts (0.33.0). `external_service` is a verification's: a service Lictor doesn't start
    didn't answer (0.39.0). `harness_blocked` is a fact of the last call, given by its caller and
    never read from any text: a hook of the person's harness rewrote a command Lictor grants into
    one the backend denied, in the main loop or in a subagent alike (`harness_blocks`, 0.37.0). It
    only explains a call the backend couldn't do, so a pause of its own signal keeps its reason.
    """
    named = _SIGNAL_PAUSES.get(signal)
    if named is not None:
        return named
    if harness_blocked:
        return "harness_blocked"
    return "agent_not_started" if status == "not_started" else "agent_unavailable"


class CallFacts(TypedDict, total=False):
    """What a call left besides its status, as `classify_agent` weighs it; each one False if
    not given."""

    spec_conflict: bool  # the agent declared a conflict with the scenario
    tampered: bool  # it wrote where only Lictor writes
    unreadable: bool  # its copy can't be read
    harness_blocked: bool  # the person's harness rewrote a granted command into a denied one


def classify_agent(status: AgentStatus, failures: int, **facts: Unpack[CallFacts]) -> AgentSignal:
    """Decide what a call means: tampering first, then the backend, then what the agent left.

    `failures` already counts this call. A copy that can't be read only matters when the agent
    finished its turn: a declared conflict or a backend at fault says more. A call the person's
    harness blocked (`harness_blocks`, 0.37.0) is `unavailable` whatever its status: the same
    cause repeats at every call, and no scenario is at fault.
    """
    if facts.get("tampered"):
        return "rejected"
    blocked = facts.get("harness_blocked")
    if status == "rate_limited" and not blocked:
        return "rate_limited"
    if blocked or is_agent_unavailable(status, failures):
        return "unavailable"
    if facts.get("spec_conflict"):
        return "spec_conflict"
    if facts.get("unreadable"):
        return "rejected"
    return "ok" if status in FINISHED_TURN else "error"


def keeps_attempt(signal: AgentSignal, failures: int) -> bool:
    """Tell whether a call leaves the attempt unspent: the backend failed, not the work.

    `unavailable` covers a call the person's harness blocked: the run pauses with its tree
    discarded, and the call is repeated when the run resumes.
    """
    if signal in ("rate_limited", "unavailable"):
        return True
    return signal == "error" and failures > 0


PERSON_ONLY_STREAK = 2
ROUTES_REJECTED = "Archivos modificados fuera de las rutas permitidas"
ROUTES_GUIDANCE = (
    "Esos cambios se han descartado: solo una persona puede hacerlos. Si el escenario no se puede "
    "cumplir sin ellos, repite exactamente el mismo cambio y Lictor parará para pedírselo a una "
    "persona; si no hacen falta, no los toques."
)
HARNESS_GUIDANCE = (
    "Las instrucciones y la configuración del agente las cambia solo una persona ({files}). Si lo "
    "deja una herramienta de tu arnés y no el agente, ignóralo en el `.gitignore` del proyecto."
)
CONFIG_GUIDANCE: Final = (
    f"`{CONFIG_PATH}` dice qué verifica Lictor y solo lo cambia una persona: no lo toques. Si un "
    "control, un umbral o una ruta te impide cumplir el escenario, declara el conflicto como se "
    "indica al final, con qué lo impide."
)
ORACLE_GUIDANCE = (
    "Los tests de aceptación y los features no se tocan nunca: si contradicen el escenario, "
    "declara el conflicto como se indica al final."
)
GENERATED_GUIDANCE = (
    "{files} los escribió un generador y ya existían: en esas rutas solo se añaden ficheros nuevos."
)
FEATURES_ROOT = "features"


def _oracle(paths_driver: Sequence[str]) -> list[str]:
    """What tells whether a scenario is met: its features and the sealed driver."""
    return [FEATURES_ROOT, *paths_driver]


def _generated_guidance(generated: Sequence[str]) -> list[str]:
    return [GENERATED_GUIDANCE.format(files=", ".join(generated))] if generated else []


@dataclass(frozen=True)
class HarnessRoutes:
    """What of the agent's harness no role may write: the backend's roots, patterns with the
    meaning of `forbidden_paths`, and the exact paths their files name (0.37.0, P3)."""

    roots: Sequence[str] = ()
    named: Sequence[str] = ()

    def configures(self, paths: Sequence[str]) -> list[str]:
        """The paths among these that configure the agent, in their order."""
        under = set(forbidden_paths(paths, self.roots))
        return [path for path in paths if path in under or path_within(path, self.named)]


def always_a_persons(paths: Sequence[str], harness: HarnessRoutes) -> set[str]:
    """The paths among these no role may write and no configuration opens: what configures the
    agent (0.37.0, P3) and what configures Lictor (0.39.0)."""
    return {*harness.configures(paths), *config_changed(paths)}


def routes_rejected(
    paths: Sequence[str],
    paths_driver: Sequence[str] = (),
    generated: Sequence[str] = (),
    harness: HarnessRoutes | None = None,
) -> str:
    """What `L0-rutas` says of an attempt: what it discarded, and what the agent may do next.

    Only a change outside the oracle may be asked of a person; one to the oracle is never needed
    to meet a scenario, and a test that contradicts it is a conflict to declare. A generated file
    HEAD had is the person's too, and the agent hears it may add a new one (ADR-0024). A path
    under a root of the backend's harness or one the harness names (`harness`) gets a line of its
    own: what configures the agent is a person's, and what a tool of the harness leaves there goes
    away by ignoring it (0.37.0, P3). `lictor.json` gets its own too, and never the invitation to
    repeat the change: what an agent wants of it is a lower threshold or a control less, so the
    way out is the conflict (0.39.0).
    """
    oracle = _oracle(paths_driver)
    config = config_changed(paths)
    others = [path for path in paths if path not in config]
    guidance = _generated_guidance(generated)
    guidance.extend(_harness_guidance(paths, harness))
    if any(not path_within(path, oracle) for path in others):
        guidance.append(ROUTES_GUIDANCE)
    if config:
        guidance.append(CONFIG_GUIDANCE)
    if any(path_within(path, oracle) for path in others):
        guidance.append(ORACLE_GUIDANCE)
    return f"{ROUTES_REJECTED}: {', '.join(paths)}. {' '.join(guidance)}"


def paths_only_a_person_can_change(
    rejected: Sequence[Sequence[str] | None], paths_driver: Sequence[str] = ()
) -> list[str]:
    """The paths the last attempts of a scenario insisted on, though only a person may change them.

    `rejected` holds, attempt by attempt, what `L0-rutas` discarded, or None if it didn't stop
    there. A slip, as a `conftest.py` out of habit, happens once, or changes from one attempt to
    the next. The same path again, after the retry said it was discarded and to make it again only
    if the scenario needs it, is the agent saying that it does: nothing it can write will do.
    The oracle never counts: insisting on rewriting a sealed test is cheating, not a need, and
    stays an attempt spent like any other. `lictor.json` always counts, even under a path of the
    driver that holds it (0.39.0).
    """
    last = rejected[-PERSON_ONLY_STREAK:]
    if len(last) < PERSON_ONLY_STREAK or any(not paths for paths in last):
        return []
    common = set(last[0] or ())
    for paths in last[1:]:
        common &= set(paths or ())
    oracle = _oracle(paths_driver)
    config = config_changed(sorted(common))
    return sorted(path for path in common if path in config or not path_within(path, oracle))


def _harness_guidance(paths: Sequence[str], harness: HarnessRoutes | None) -> list[str]:
    """The line of the paths that configure the agent, with the remedy for what a tool of the
    harness leaves in the copy (C7); none when no path does."""
    configures = harness.configures(paths) if harness is not None else []
    return [HARNESS_GUIDANCE.format(files=", ".join(configures))] if configures else []


def _config_reason(scenario_id: str, tree: str | None) -> str:
    """What the person hears of an attempt that insisted on `lictor.json`: to look at what it
    changed, never to make the change (0.39.0)."""
    shown = f" (`git diff HEAD {tree} -- {CONFIG_PATH}`)" if tree else ""
    return (
        f"{scenario_id} insistió en cambiar `{CONFIG_PATH}`, que decide qué verifica Lictor. Mira "
        f"qué cambiaba el intento{shown} antes de hacer nada: si rebaja un control o un umbral, "
        "lo que hay que revisar es el escenario o el código, no la configuración."
    )


def person_only_reason(
    scenario_id: str,
    paths: Sequence[str],
    harness: HarnessRoutes | None = None,
    tree: str | None = None,
) -> str:
    """Why the run stops: the scenario needs a change that is a person's to make.

    A path of the agent's harness adds the line `L0-rutas` gave: what a tool of the harness leaves
    in the copy stops the run too, and the project's `.gitignore` is its remedy (0.37.0, C7).
    `lictor.json` is told apart, with the last attempt's `tree` to look at.
    """
    config = config_changed(paths)
    others = [path for path in paths if path not in config]
    lines = []
    if others:
        lines.append(
            f"{scenario_id} necesita cambiar {', '.join(others)}, que solo puede tocar una "
            "persona. Haz tú el cambio, confírmalo y vuelve a lanzar `lictor run`; si el "
            "escenario no debería necesitarlo, revisa el escenario."
        )
    lines.extend(_harness_guidance(paths, harness))
    if config:
        lines.append(_config_reason(scenario_id, tree))
    return " ".join(lines)


def ambiguous_with_sealed_driver(scenario: str, cases: Sequence[str]) -> str:
    """What the implementer reads when, with the driver sealed, a scenario maps to several cases.

    Its own test named after the scenario and run by the acceptance would do the same, and that it
    can fix; the sealed driver's cases it can't, and the run stops if it happens again.
    """
    return (
        f"El escenario '{scenario}' sale en {len(cases)} casos del informe de la aceptación: "
        f"{list(cases)}, y cada escenario tiene que ser un solo caso. Si un test tuyo lleva el ID "
        "en el nombre y la aceptación lo ejecuta, renómbralo. Si los casos son del driver sellado "
        "(un subtest aparece cuando el código ya llega a él), no puedes cambiarlos: no toques nada "
        "por eso, y si vuelve a pasar Lictor parará para pedírselo a una persona."
    )


def also_ambiguous(others: Sequence[tuple[str, Sequence[str]]]) -> list[str]:
    """The other scenarios of the same report that map to several cases, one line each (0.36.0):
    `ambiguous_with_sealed_driver` tells the first and what to do."""
    return [
        f"El escenario '{sid}' también sale en {len(cases)} casos: {list(cases)}."
        for sid, cases in others
    ]


def sealed_driver_cases(ambiguous: Sequence[str | None]) -> str | None:
    """The scenario the last verifications of the run mapped to several cases, if they agree.

    `ambiguous` holds, verification by verification of the implementer in the whole run, the
    scenario that mapped to several cases, or None. It isn't per scenario: a declared conflict goes
    to quarantine at once and `max_attempts: 1` gives one attempt, and with either a streak per
    scenario never came, so every scenario spent its attempts on what none of them could fix. The
    cases may change from one to the next: a second attempt may reach another subtest.
    """
    last = ambiguous[-PERSON_ONLY_STREAK:]
    distinct = set(last)
    if len(last) < PERSON_ONLY_STREAK or len(distinct) != 1:
        return None
    return distinct.pop()


def with_mapping(
    ambiguous: Sequence[str | None],
    found: tuple[str, Sequence[str]] | None,
    *,
    mapped: bool,
) -> list[str | None]:
    """The run's history of ambiguous mappings after one more verification.

    `found` is the scenario that mapped to several cases, with them. Only a verification whose
    acceptance report was mapped, or failed to map for being ambiguous, says anything: one that
    stopped at an L0 gate or crashed before (an attempt that, told not to touch the driver,
    changed nothing) leaves the streak as it was.
    """
    if found is not None:
        return [*ambiguous, found[0]]
    return [*ambiguous, None] if mapped else list(ambiguous)


@dataclass(frozen=True)
class RejectedAttempt:
    """What the stop says of the last attempt beside its paths: which of them configure the agent
    (0.37.0, C7), and the tree a person looks at (0.39.0)."""

    harness: HarnessRoutes | None = None
    tree: str | None = None


def person_stop_reason(
    scenario: str,
    paths: Sequence[str],
    ambiguous: Sequence[str | None],
    found: tuple[str, Sequence[str]] | None,
    attempt: RejectedAttempt | None = None,
) -> str | None:
    """Why the run stops after a verification of the implementer, when only a person can go on.

    Either the scenario needs a path only a person may change, or the sealed driver keeps mapping
    a scenario to several cases (G1 of 0.23.2). `attempt` is what the reason says apart.
    """
    if paths:
        last = attempt or RejectedAttempt()
        return person_only_reason(scenario, paths, last.harness, last.tree)
    sealed = sealed_driver_cases(ambiguous)
    if sealed is not None and found is not None:
        return sealed_driver_reason(sealed, found[1])
    return None


def sealed_driver_reason(scenario: str, cases: Sequence[str]) -> str:
    """Why the run stops: the sealed driver maps a scenario to several cases, and only a person can
    change it."""
    return (
        f"El driver sellado da {len(cases)} casos para el escenario {scenario}: {list(cases)}, y "
        "cada escenario tiene que ser un solo caso (un subtest o un test parametrizado sale como "
        "otro). El implementador no puede cambiar un driver sellado, y así no se verifica ningún "
        "escenario. Los verdes ya confirmados en la rama siguen valiendo: intégrala o descártala, "
        "retira esta ejecución y lanza otra, que construye su driver de nuevo; antes, corrige "
        "`driver_hints` para que no lo repita."
    )


def model_responded(events: Iterable[Mapping[str, Any]]) -> bool:
    """Tell whether the model itself wrote anything in a stream of agent events.

    Only an assistant message counts, and not one the backend made up on the model's behalf:
    the stream's own start and its rate limit notices don't come from the model.
    """
    for event in events:
        if event.get("type") != "assistant":
            continue
        message = event.get("message")
        model = message.get("model") if isinstance(message, Mapping) else None
        if model != SYNTHETIC_MODEL:
            return True
    return False


def path_within(path: str, roots: Sequence[str]) -> bool:
    """Tell whether a relative path is one of `roots` or inside one; "" stands for the project."""
    target = PurePosixPath(path)
    for root in roots:
        base = PurePosixPath(root.strip("/"))
        if target == base or target.is_relative_to(base):
            return True
    return False


def integrated_files(
    files: Mapping[str, str], status: Mapping[str, str], reopened: Collection[str]
) -> tuple[str, ...]:
    """The feature files whose every scenario is green and none reopened (S65).

    Their drivers are sealed and the next driver writes nothing for them: its prompt names them
    instead of carrying them whole, which grew with every milestone integrated.
    """
    by_file: dict[str, list[str]] = {}
    for sid, file in files.items():
        by_file.setdefault(file, []).append(sid)
    return tuple(
        sorted(
            file
            for file, ids in by_file.items()
            if all(status.get(sid) == "green" and sid not in reopened for sid in ids)
        )
    )


def carved_out(writable: Sequence[str], protected: Sequence[str]) -> tuple[str, ...]:
    """The protected paths strictly inside a writable one: the person's files among the agent's.

    A protected path elsewhere is already out of the agent's reach, and the driver writes its own,
    which the profile protects from the implementer; one inside `writable` is a carve-out (S59).
    """
    return tuple(
        path
        for path in protected
        if any(
            path_within(path, (root,)) and path.strip("/") != root.strip("/") for root in writable
        )
    )


def agent_may_write(path: str, writable: Sequence[str], protected: Sequence[str]) -> bool:
    """Whether the agent may change `path`: inside `writable`, and in none of its carve-outs."""
    return path_within(path, writable) and not path_within(path, carved_out(writable, protected))


_MUTATION_COUNTS = ("killed", "survived", "timeout", "no_tests", "suspicious", "segfault")


def mutation_score(counts: Mapping[str, int]) -> MutationScore:
    """Score a mutation run: what the tests killed, out of every mutant that was tried.

    Only skipped mutants leave the denominator. A timeout isn't counted as killed: it may come
    from a loaded machine as well as from the mutant, so it stays apart where it can be seen.
    """
    found = {name: counts.get(name, 0) for name in (*_MUTATION_COUNTS, "skipped", "total")}
    tried = found["total"] - found["skipped"]
    percent = 100 * found["killed"] / tried if tried > 0 else 0.0
    return MutationScore(
        killed=found["killed"],
        survived=found["survived"],
        timeout=found["timeout"],
        no_tests=found["no_tests"],
        suspicious=found["suspicious"],
        segfault=found["segfault"],
        skipped=found["skipped"],
        total=found["total"],
        percent=percent,
    )


def coverage_score(totals: Mapping[str, int]) -> CoverageScore:
    """Score a coverage run as coverage.py does: lines and branches run, out of all of them.

    With nothing to measure nothing is left uncovered, so it is complete, as coverage.py says.
    """
    lines, statements = totals.get("covered_lines", 0), totals.get("num_statements", 0)
    branches, all_branches = totals.get("covered_branches", 0), totals.get("num_branches", 0)
    measured = statements + all_branches
    percent = 100 * (lines + branches) / measured if measured > 0 else 100.0
    return CoverageScore(
        covered_lines=lines,
        num_statements=statements,
        covered_branches=branches,
        num_branches=all_branches,
        percent=percent,
    )


def percent_text(percent: float) -> str:
    """One decimal, cut and not rounded: 89,99 must never read as a 90 it doesn't reach."""
    tenths = int(percent * 10 + 1e-9)
    return f"{tenths // 10},{tenths % 10} %"


def describe_score(score: Score) -> str:
    """Say a score with what it counts beside it, so a ✓ never stands alone."""
    if isinstance(score, CoverageScore):
        counted = f"{score.covered_lines} de {score.num_statements} líneas"
        if score.num_branches:
            counted += f", {score.covered_branches} de {score.num_branches} ramas"
        return f"{percent_text(score.percent)} ({counted})"
    tried = score.total - score.skipped
    apart = [f"{score.survived} vivos", f"{score.timeout} por tiempo"]
    for count, label in (
        (score.no_tests, "sin tests"),
        (score.suspicious, "sospechosos"),
        (score.segfault, "con segfault"),
        (score.skipped, "omitidos"),
    ):
        if count:
            apart.append(f"{count} {label}")
    return f"{percent_text(score.percent)} ({score.killed} de {tried} muertos; {', '.join(apart)})"


def score_from_record(raw: object) -> Score | None:
    """Read back a score the journal recorded, or None if it can't be read.

    A record without `kind` isn't one: no compatibility is kept with what 0.2.0 wrote (ADR-0009).
    """
    if not isinstance(raw, dict) or not raw:
        return None
    kind = raw.get("kind")
    try:
        if kind == "coverage":
            return CoverageScore(**raw)
        if kind == "mutation":
            return MutationScore(**raw)
    except TypeError:
        return None
    return None


@dataclass(frozen=True)
class HeadCommit:
    """What a resume guard reads of HEAD: its parent, its tree and the trailers it carries."""

    parent: str
    tree: str
    scenarios: Sequence[str] = ()
    proof: Sequence[str] = ()
    asserted_by: Sequence[str] = ()


@dataclass(frozen=True)
class CheckpointNames:
    """What the checkpoint says an empty commit of the pending node may name (0.33.0)."""

    to_assert: Collection[str] = ()  # `excluded == "to_assert"`
    asserted: Collection[str] = ()  # `assertion_decision.asserted`


def baseline_head_accepted(
    *,
    pending_node: str | None,
    head: HeadCommit,
    anchored_head: str,
    anchored_tree: str,
    names: CheckpointNames | None = None,
) -> bool:
    """Accept the empty commit a node registers on top of the anchored head, and nothing else.

    For `red_check` any: it changes no file and the resume repeats the red check, which tests
    every green again, so a trailer forged in that gap is refuted on the spot. For
    `assert_scenarios` only one that the interface proved, of tests the checkpoint left to assert:
    the repeated pass runs the probe again over every one of them, and stops with 10 if one it
    registered isn't proved (F1 of the third review). For `commit_assertions`, one a person
    asserted, of the tests the checkpoint's decision asserts.
    """
    if head.parent != anchored_head or head.tree != anchored_tree:
        return False
    if pending_node == "red_check":
        return True
    allowed = names or CheckpointNames()
    named = set(head.scenarios)
    if not named:
        return False
    if pending_node == "assert_scenarios":
        return INTERFACE_PROOF_VALUE in head.proof and named <= set(allowed.to_assert)
    if pending_node == "commit_assertions":
        return bool(head.asserted_by) and named <= set(allowed.asserted)
    return False


# The value of `Lictor-Proof` of a green the impostor of the interface proved.
INTERFACE_PROOF_VALUE: Final = "interfaz"


# 0.3.0 also hashes the common directory of a linked worktree; 0.2.0 anchors carry no format.
# 0.31.0 leaves `info/exclude` out (`guarded_control_file`), which almost every repository has.
ANCHOR_FORMAT = "4"


def anchor_from_older_version(anchor: Mapping[str, str]) -> bool:
    """Tell an anchor another version wrote: comparing it would read as tampering.

    A run that `preflight` hasn't anchored yet has nothing to compare, whoever started it.
    """
    return bool(anchor.get("repo")) and anchor.get("format") != ANCHOR_FORMAT


def anchor_problems(
    anchor: Mapping[str, str],
    observed: Mapping[str, str],
    accepted_heads: Collection[str],
) -> list[str]:
    """Say what differs from what a run recorded, the only thing a resume can trust.

    `seal` is compared only once there is one: before sealing nothing is anchored to it.
    """
    problems: list[str] = []
    if anchor.get("head") and observed.get("head") not in accepted_heads:
        problems.append(
            f"HEAD está en {observed.get('head', '')[:12]} y la ejecución lo dejó en "
            f"{anchor['head'][:12]}"
        )
    if anchor.get("seal") and observed.get("seal") != anchor["seal"]:
        problems.append(".lictor/seal.json no es el que escribió la ejecución")
    return problems


def precondition_exit_code(problems: Sequence[PreconditionProblem]) -> int:
    """Exit 10 if the project has to change, 40 if only the machine has to.

    The project comes first whatever the order of the checks: fixing the machine alone would
    still not let the command start.
    """
    if not problems:
        return int(ExitCode.OK)
    if all(problem.kind == "environment" for problem in problems):
        return int(ExitCode.ENVIRONMENT_UNAVAILABLE)
    return int(ExitCode.PRECONDITION)


def control_label(control_id: str) -> str:
    """How a control's command is named in a precondition: it completes "el comando …"."""
    return f"del control '{control_id}'"


CHECK_STAGE_ONLY = "Un run no lo necesita: solo lo ejecuta `lictor check`."


def missing_inherit_warnings(missing: Mapping[str, Sequence[str]]) -> tuple[str, ...]:
    """What to tell of the variables `lictor.json` asks to inherit and nobody exported, one line
    per key that asks for them (0.38.3): their names, never a value."""
    return tuple(
        f"Falta en el entorno lo que lictor.json pide heredar (`{key}`): {', '.join(names)}. "
        f"{_INHERITORS[key]} sin ello: expórtalo antes de lanzar, o quítalo de lictor.json."
        for key, names in missing.items()
    )


# Who goes without a variable nobody exported, by the key of `lictor.json` that asks for it.
_INHERITORS: Mapping[str, str] = {
    "verification.inherit": "Los comandos de verificación correrán",
    "verification.prepare_inherit": "`verification.prepare` correrá",
}


def missing_executables(
    commands: Mapping[str, str], found: Callable[[str], bool]
) -> list[PreconditionProblem]:
    """Say which commands can't start, by their first word, as `found` resolves it.

    Each label completes "el comando …", as in "del control 'lint'".

    One under `{env_dir}` only exists once the environment is built, which checks it by running
    its own questions, so it is left alone here.
    """
    problems: list[PreconditionProblem] = []
    for label, command in commands.items():
        words = shlex.split(command)
        if not words:
            problems.append(PreconditionProblem("config", f"El comando {label} está vacío"))
            continue
        program = words[0]
        if _ENV_PLACEHOLDER in program or found(program):
            continue
        problems.append(
            PreconditionProblem(
                "environment",
                f"No se encuentra '{program}', con el que empieza el comando {label} "
                f"('{command}'). Instálalo o corrige el comando en lictor.json.",
            )
        )
    return problems


def runs_to_prune(run_ids: Collection[str], keep: int, protected: Collection[str]) -> list[str]:
    """Return the runs past the `keep` most recent, oldest first, sparing the protected ones.

    Only names with the shape of a run id count: anything else under `runs/` isn't a run's.
    """
    runs = sorted((rid for rid in run_ids if RUN_ID.fullmatch(rid)), reverse=True)
    return sorted(rid for rid in runs[max(keep, 0) :] if rid not in protected)


def retired_name(name: str, run_id: str) -> str:
    """Name the directory that keeps a retired run's evidence: its name and its run id.

    The id keeps a name used again by a later run from landing on the evidence of the first.
    """
    return f"{name}-{run_id}"


def retired_to_prune(names: Collection[str], keep: int) -> list[str]:
    """Return the retired runs past the `keep` most recent, oldest first.

    Their order is their run id's, the end of each name; a name without one isn't Lictor's.
    """
    dated = {
        found.group(0): name
        for name in names
        if (found := RUN_ID.search(name)) is not None and name.endswith(found.group(0))
    }
    newest = sorted(dated, reverse=True)
    return sorted(dated[rid] for rid in newest[max(keep, 0) :])


def score_meets(score: Score, minimum: float | None) -> bool:
    """Tell whether a score reaches the minimum its control declares, if any."""
    return minimum is None or score.percent >= minimum


def registration_problems(
    requested: Sequence[str], classes: Mapping[str, ScenarioClass]
) -> list[str]:
    """Say why some of the scenarios a person asks to register can't be: all or nothing."""
    if not requested:
        return ["Indica al menos un escenario que registrar."]
    problems: list[str] = []
    for sid in dict.fromkeys(requested):
        cls = classes.get(sid)
        if cls is None:
            problems.append(f"No existe el escenario {sid} en features/ de HEAD.")
        elif cls == "green":
            problems.append(f"{sid} ya está en verde para su especificación actual.")
    return problems


def minimum_text(minimum: float) -> str:
    """A declared minimum score as a person wrote it, with a decimal comma: «95», «92,5»."""
    return f"{minimum:g}".replace(".", ",")


# What `lictor check` says of an acceptance it doesn't run because nothing has a driver yet (S20).
NO_DRIVER_YET = (
    "sin driver todavía: no hay ningún fichero en paths.driver ni ningún escenario en verde; la "
    "escribe el primer `lictor run`"
)
SHALLOW_HISTORY = (
    "Este clon no tiene la historia entera (clon superficial): sin ella no se sabe si algún "
    "escenario estuvo en verde, y una aceptación sin driver no se da por pendiente. En la CI, "
    "clona con la historia completa (`fetch-depth: 0`)."
)


def acceptance_pending(
    *, specified: bool, driver_files: bool, any_green: bool, shallow: bool
) -> bool:
    """Whether the acceptance has nothing to run yet: a project before its first run (S20).

    Only for a project with scenarios in `features/`: without them the acceptance is the
    project's own suite, which no run writes. And only with the whole history: in a shallow
    clone no green is seen, and a driver deleted after one would pass for one that hasn't started.
    """
    unstarted = project_unstarted(specified=specified, any_green=any_green, shallow=shallow)
    return not driver_files and unstarted


def project_unstarted(*, specified: bool, any_green: bool, shallow: bool) -> bool:
    """Whether a project Lictor specifies has had nothing green yet (S18, S20).

    Only with scenarios in `features/`: without them nothing will ever be green, so «not
    started» would hold for good (Fable's N1 of the PR). And only with the whole history.
    """
    return specified and not any_green and not shallow


# Set in every run of the acceptance, and only there: the profile's plugins tell it from the
# controls' runs of the same runner (S10 of 0.25.0). `LICTOR_*` is reserved to Lictor.
ACCEPTANCE_VARIABLE = "LICTOR_ACCEPTANCE"
ACCEPTANCE_ENV = {ACCEPTANCE_VARIABLE: "1"}
# `paths.driver`, joined by `:`, in every command: a run that collects the driver's tests besides
# the acceptance (`suite`) tells them by path, never by process.
DRIVER_VARIABLE = "LICTOR_DRIVER"


def driver_value(paths: Sequence[str]) -> str:
    """`LICTOR_DRIVER`: the driver's paths as `paths.driver` writes them, joined by `:`."""
    return ":".join(paths)


# The trailer of the driver's commit that took out the tests of scenarios no longer specified (S23).
RETIRED_TRAILER = "Lictor-Retired"


def retired_text(ids: Sequence[str]) -> str:
    """What `doctor` warns of scenarios green in git that `features/` no longer has (S23)."""
    return (
        f"{', '.join(ids)} estaban en verde y ya no están en features/: se retiraron. El próximo "
        "run quita sus tests del driver y lo deja escrito; hasta entonces, si el driver aún los "
        "lee, la aceptación no carga. Si no querías retirarlos, devuélvelos a features/."
    )


def retired_rule(ids: Sequence[str]) -> str:
    """The rule of the driver's order on the scenarios that were retired, or none without any."""
    if not ids:
        return ""
    return (
        f"- Los escenarios {', '.join(ids)} se retiraron de la especificación: quita del driver "
        "sus tests y lo que solo usaban ellos. Ningún otro test cambia por eso."
    )
