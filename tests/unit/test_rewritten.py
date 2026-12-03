"""What a refactor rewrote that its scenario didn't write (S63, S43; amendment of ADR-0010)."""

from lictor.domain.line_span import LineSpan
from lictor.domain.rewritten import NOTHING_REWRITTEN, LineOrigin, Rewritten, rewritten

_GREEN = "g" * 40
_DRIVER = "d" * 40
_EARLIER = "e" * 40
_DRIVER_SUBJECT = "chore(lictor): driver de aceptación"


def _origin(path: str, line: int, commit: str) -> LineOrigin:
    subject = _DRIVER_SUBJECT if commit == _DRIVER else "feat: algo"
    return LineOrigin(path, line, commit, subject)


def test_lines_of_the_scenario_are_its_own_and_the_rest_are_told_apart() -> None:
    origins = [
        _origin("src/prestamos.py", 10, _GREEN),
        _origin("src/prestamos.py", 11, _EARLIER),
        _origin("src/prestamos.py", 12, _EARLIER),
        _origin("src/prestamos.py", 14, _EARLIER),
        _origin("src/tarifas.py", 3, _DRIVER),
        _origin("src/tarifas.py", 4, _DRIVER),
    ]

    found = rewritten(origins, _GREEN, _DRIVER_SUBJECT)

    assert found == Rewritten(
        earlier={"src/prestamos.py": (LineSpan(11, 12), LineSpan(14, 14))},
        driver={"src/tarifas.py": (LineSpan(3, 4),)},
    )
    assert found.record() == {
        "earlier": {"src/prestamos.py": [[11, 12], [14, 14]]},
        "driver": {"src/tarifas.py": [[3, 4]]},
    }
    assert not found.empty


def test_a_refactor_that_only_rewrote_its_scenario_rewrote_nothing_else() -> None:
    found = rewritten([_origin("src/prestamos.py", 10, _GREEN)], _GREEN, _DRIVER_SUBJECT)

    assert found == Rewritten({}, {})
    assert found.empty


def test_the_record_reads_back_and_a_broken_one_is_none() -> None:
    found = Rewritten({"src/a.py": (LineSpan(1, 2),)}, {"src/b.py": (LineSpan(5, 5),)})

    assert Rewritten.of(found.record()) == found
    assert Rewritten.of({"earlier": {"src/a.py": [[1]]}, "driver": {}}) == NOTHING_REWRITTEN
    assert Rewritten.of(None) == NOTHING_REWRITTEN


def test_the_report_names_each_side_with_lines() -> None:
    found = Rewritten(
        {"src/a.py": (LineSpan(1, 2), LineSpan(7, 7)), "src/b.py": (LineSpan(3, 3),)}, {}
    )

    assert found.report_lines() == [
        "  - Reescribió código que su escenario no escribió: `src/a.py` 1-2, 7; `src/b.py` 3"
    ]
    assert Rewritten({}, {}).report_lines() == []
