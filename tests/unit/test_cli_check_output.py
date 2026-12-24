"""How `lictor check` shows a reader: «lee unit», its score, the mark and its control's log."""

from dataclasses import replace

from lictor.application.usecases.check_project import CheckProjectResult, ControlFailure
from lictor.application.usecases.check_working_tree import CheckWorkingTreeResult
from lictor.cli import (
    _acceptance_notes,
    _check_lines,
    _check_output,
    _service_notes,
    _unexecuted_output,
)
from lictor.domain.api import API_ACCEPT_HINT
from lictor.domain.controls import Added, CommandControl, ReaderControl
from lictor.domain.durations import OverBudget
from lictor.domain.model import TestCaseResult
from lictor.domain.person_tests import SHALLOW_DUE, WaitRules, judge_person_tests
from lictor.domain.reports import (
    ApiBreak,
    ApiComparison,
    ApiReport,
    ApiSymbol,
    CodeFile,
    CoverageReport,
    DuplicationReport,
    JUnitReport,
    MissingReport,
)
from lictor.domain.results import (
    CommandEntry,
    ControlEntry,
    Executed,
    Judged,
    Leftovers,
    Ran,
    Read,
    ReaderEntry,
)
from lictor.domain.rules import NO_DRIVER_YET, SHALLOW_HISTORY
from lictor.domain.services import ServiceUse
from lictor.domain.unexecuted import Unexecuted, UnexecutedChanges
from lictor.domain.verdicts import Execution, Failed, Passed

_UNIT = CommandControl("unit", "L2", "pytest {out}", "junit", mode="measure")
_READER = ReaderControl("coverage", "L2", "unit", "--cov {out}", mode="measure")
_RAN = Ran(("pytest",), Execution(1, 60, duration_ms=7), ".lictor/check/unit.log")


def _entries(unit_passed: bool, read: Read) -> list[ControlEntry]:
    verdict = Passed() if unit_passed else Failed("Fallaron 1 casos de test")
    unit = CommandEntry(_UNIT, Executed(_RAN, Judged(JUnitReport(()), verdict)))
    return [unit, ReaderEntry(_READER, read)]


def test_a_reader_reads_its_control_with_its_score() -> None:
    entries = _entries(True, Read("unit", CoverageReport(3, 4), Passed()))

    assert _check_lines("coverage", "", entries[1], entries) == [
        "✓ coverage lee unit: 75,0 % (3 de 4 líneas)"
    ]


def test_a_score_read_from_a_failed_unit_is_marked() -> None:
    entries = _entries(False, Read("unit", CoverageReport(3, 4), Passed()))

    assert _check_lines("coverage", "", entries[1], entries) == [
        "✓ coverage lee unit: 75,0 % (3 de 4 líneas) (de un unit fallido)"
    ]


def test_a_failed_reader_points_to_the_log_of_the_run_it_read() -> None:
    entries = _entries(True, Read("unit", MissingReport(), Failed("Sin informe de cobertura")))

    assert _check_lines("coverage", " (solo en check)", entries[1], entries) == [
        "✗ coverage (solo en check) lee unit: Sin informe de cobertura",
        "  salida: .lictor/check/unit.log",
    ]


def test_check_says_what_it_added_and_marks_what_ran_with_a_check_readers_arguments() -> None:
    unit = CommandControl("unit", "L2", "pytest {out}", "junit")
    reader = ReaderControl("coverage", "L2", "unit", "--cov {out}", stage="check")
    ran = CommandEntry(unit, Executed(_RAN, Judged(JUnitReport(()), Passed())))
    read = ReaderEntry(reader, Read("unit", CoverageReport(3, 4), Passed()))
    check = CheckProjectResult(
        ok=True,
        controls=(ran, read),
        added=(Added(unit, reader),),
        lent={"unit": " (con los argumentos de coverage, que solo corre en check)"},
    )

    assert _check_output(check, {"coverage"}) == [
        "Se ejecuta también unit, cuya ejecución lee coverage.",
        "✓ unit (con los argumentos de coverage, que solo corre en check) (7ms)",
        "✓ coverage (solo en check) lee unit: 75,0 % (3 de 4 líneas)",
    ]


def test_check_says_how_much_code_is_repeated() -> None:
    """ADR-0014: `check` shows the measure of duplication beside its result."""
    control = CommandControl("duplication", "L1", "medir {out}", "duplication", mode="measure")
    report = DuplicationReport(50, (CodeFile("src/a.py", 900),))
    entry = CommandEntry(control, Executed(_RAN, Judged(report, Passed())))

    assert _check_lines("duplication", "", entry, [entry]) == ["✓ duplication (7ms): ningún clon"]


_API = CommandControl("api", "L1", "api {out}", "api", mode="measure")
_SYMBOL = ApiSymbol("p.f", "function", "p.f", "src/p.py", 1)


def _api_line(report: ApiReport | ApiComparison, verdict: Passed | Failed) -> list[str]:
    entry = CommandEntry(_API, Executed(_RAN, Judged(report, verdict)))
    return _check_lines("api", "", entry, [entry])


def test_check_gives_the_facts_of_the_api_without_a_base() -> None:
    """ADR-0017: no base, no verdict: how many public names."""
    assert _api_line(ApiReport((_SYMBOL,)), Passed()) == ["✓ api (7ms): 1 nombre público"]


def test_check_with_a_base_says_what_broke_against_it() -> None:
    compared = ApiComparison(ApiReport((_SYMBOL,)), "d" * 40, (ApiBreak("p.g", "removed"),))

    lines = _api_line(compared, Failed("roto"))

    assert lines[0] == f"✗ api (7ms): 1 nombre público; 1 rotura respecto a {'d' * 12}"


def test_a_failed_control_says_why_under_its_line_and_where_all_of_it_is() -> None:
    """H1 of 0.20.0: an API's breaks by name, what the person can do, and the whole list."""
    compared = ApiComparison(ApiReport((_SYMBOL,)), "d" * 40, (ApiBreak("p.g", "removed"),))
    entry = CommandEntry(_API, Executed(_RAN, Judged(compared, Failed("Se rompe:\n- `p.g`"))))
    check = CheckProjectResult(
        ok=True,
        controls=(entry,),
        failures=(ControlFailure("api", "measure", "Se rompe:\n- `p.g`"),),
    )

    assert _check_output(check, set()) == [
        f"✗ api (7ms): 1 nombre público; 1 rotura respecto a {'d' * 12}",
        "  Se rompe:",
        "  - `p.g`",
        f"  {API_ACCEPT_HINT}",
        "  salida: .lictor/check/unit.log",
        "  completo: .lictor/check/api.error.txt",
    ]


def test_check_with_a_base_says_what_changed_that_no_control_executed() -> None:
    """H2 of 0.20.0: after the controls, by kind; or why it can't be told; or nothing at all."""
    found = UnexecutedChanges(files=(Unexecuted("README.md", "no_es_codigo"),))

    assert _unexecuted_output(found) == [
        "\nCambios que ningún control ejecutó desde la base:",
        "- No es Python: ningún control lo ejecuta: `README.md`",
    ]
    assert _unexecuted_output("sin survey")[-1] == "- No se puede saber: sin survey"
    assert _unexecuted_output(None) == []


def test_check_tells_the_cases_that_wait_under_their_control() -> None:
    """ADR-0026: with work open, what waits is information, not a failure."""
    rules = WaitRules.of(["A-1"], ["A-1", "B-1"])
    case = TestCaseResult("t", classname="m", status="skipped", message="lictor: espera a B-1")
    report = JUnitReport((case, replace(case, name="u")))
    people = judge_person_tests(report.cases, rules)
    entry = CommandEntry(_UNIT, Executed(_RAN, Judged(report, Passed(), people)))

    assert _check_output(CheckProjectResult(ok=True, controls=(entry,)), set()) == [
        "✓ unit (7ms)",
        "  2 esperan a B-1; B-1 no está en verde",
    ]


def test_check_says_why_nothing_was_due() -> None:
    result = CheckWorkingTreeResult("HEAD", CheckProjectResult(ok=True), due_note=SHALLOW_DUE)

    assert _acceptance_notes(result) == [f"\n{SHALLOW_DUE}"]


def test_check_tells_a_control_above_its_suite_budget_under_its_line() -> None:
    """0.38.0: with work open it would fail; with it closed, a second run below it passes."""
    entry = CommandEntry(_UNIT, Executed(_RAN, Judged(JUnitReport(()), Passed())))
    opened = CheckProjectResult(
        ok=True, controls=(entry,), over_budget=(OverBudget("unit", 30, 41_000),)
    )
    noise = replace(opened, over_budget=(OverBudget("unit", 30, 41_000, 20_000),))
    failed = replace(opened, over_budget=(OverBudget("unit", 30, 41_000, 39_000, failed=True),))

    assert _check_output(opened, set()) == [
        "✓ unit (7ms)",
        "  ⚠ por encima de su presupuesto de la suite (41 s de 30 s): con el trabajo cerrado "
        "fallaría",
    ]
    assert _check_output(noise, set())[1] == (
        "  ⚠ por encima de su presupuesto de la suite (41 s de 30 s); la segunda ejecución, "
        "20 s, no: pasa"
    )
    assert _check_output(failed, set()) == ["✓ unit (7ms)"]


def test_check_says_why_the_acceptance_waits_or_why_that_cant_be_told() -> None:
    """S20: the line of an acceptance without a driver, and the note of a shallow clone."""
    pending = CheckWorkingTreeResult(
        "HEAD", CheckProjectResult(ok=True), acceptance_pending=NO_DRIVER_YET
    )
    shallow = CheckWorkingTreeResult(
        "HEAD", CheckProjectResult(ok=True), acceptance_note=SHALLOW_HISTORY
    )

    assert _acceptance_notes(pending) == [f"- acceptance: {NO_DRIVER_YET}"]
    assert _acceptance_notes(shallow) == [f"  {SHALLOW_HISTORY}"]


def test_check_warns_only_of_a_stop_it_had_to_force() -> None:
    uses = (ServiceUse("db", starts=1, forced_stops=1), ServiceUse("api", starts=2, died=1))
    result = CheckWorkingTreeResult("HEAD", CheckProjectResult(ok=True, services=uses))

    assert _service_notes(result) == [
        "⚠ El servicio 'db' no paró con SIGTERM y hubo que matar su grupo."
    ]
    assert _service_notes(CheckWorkingTreeResult("HEAD", CheckProjectResult(ok=True))) == []


def test_check_warns_of_a_command_that_changed_versioned_files() -> None:
    """0.38.2, C5 of P7-C: the next command didn't see that change, so a control that checked it
    passes; never silently. What the commit lacks is no warning."""
    gen = replace(_RAN, left=Leftovers(left_behind=(".cache/",), restored=("api.py",)))
    cache = replace(_RAN, left=Leftovers(left_behind=(".cache/",)))
    passed = Judged(JUnitReport(()), Passed())
    entries = (CommandEntry(_UNIT, Executed(gen, passed)),)

    assert _check_output(CheckProjectResult(ok=True, controls=entries), set()) == [
        "✓ unit (7ms)",
        "  ⚠ La orden unit cambió ficheros versionados (api.py): la siguiente no los ve. Si otro "
        "control comprobaba ese cambio, únelos en una orden.",
    ]
    quiet = (CommandEntry(_UNIT, Executed(cache, passed)),)
    assert _check_output(CheckProjectResult(ok=True, controls=quiet), set()) == ["✓ unit (7ms)"]
