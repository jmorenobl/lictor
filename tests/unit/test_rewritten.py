"""What a refactor rewrote that its scenario didn't write (S63, S43, S88; amendments of
ADR-0010)."""

from lictor.domain.line_span import LineSpan
from lictor.domain.rewritten import (
    NOTHING_REWRITTEN,
    LineOrigin,
    Provenance,
    Rewritten,
    rewritten,
)

_GREEN = "g" * 40
_DRIVER = "d" * 40  # a driver of this run
_OLD_DRIVER = "o" * 40  # a driver integrated before the base
_EARLIER = "e" * 40  # before the base
_WORK = "w" * 40  # an earlier scenario of this run
_BASE = "b" * 40
_DRIVER_SUBJECT = "chore(lictor): driver de aceptación"


def _origin(path: str, line: int, commit: str) -> LineOrigin:
    subject = _DRIVER_SUBJECT if commit in (_DRIVER, _OLD_DRIVER) else "feat: algo"
    return LineOrigin(path, line, commit, subject)


def _provenance(
    own: frozenset[str] = frozenset({_GREEN}),
    work: frozenset[str] = frozenset({_GREEN, _DRIVER, _WORK}),
    ref: str | None = None,
) -> Provenance:
    return Provenance(own, work, _DRIVER_SUBJECT, _BASE, ref)


def test_each_line_goes_to_its_side_by_the_base() -> None:
    origins = [
        _origin("src/prestamos.py", 10, _GREEN),
        _origin("src/prestamos.py", 11, _EARLIER),
        _origin("src/prestamos.py", 12, _EARLIER),
        _origin("src/prestamos.py", 14, _EARLIER),
        _origin("src/prestamos.py", 20, _WORK),
        _origin("src/tarifas.py", 3, _DRIVER),
        _origin("src/tarifas.py", 4, _DRIVER),
        _origin("src/tarifas.py", 9, _OLD_DRIVER),
    ]

    found = rewritten(origins, _provenance())

    assert found == Rewritten(
        prior={"src/prestamos.py": (LineSpan(11, 12), LineSpan(14, 14))},
        driver={"src/tarifas.py": (LineSpan(3, 4),)},
        prior_driver={"src/tarifas.py": (LineSpan(9, 9),)},
        work={"src/prestamos.py": (LineSpan(20, 20),)},
        base=_BASE,
    )
    assert found.record() == {
        "base": _BASE,
        "ref": None,
        "prior": {"src/prestamos.py": [[11, 12], [14, 14]]},
        "prior_driver": {"src/tarifas.py": [[9, 9]]},
        "driver": {"src/tarifas.py": [[3, 4]]},
        "work": {"src/prestamos.py": [[20, 20]]},
    }
    assert not found.empty
    assert found.touches_prior


def test_own_goes_before_the_driver_and_the_driver_before_the_work() -> None:
    """A commit that is the step's own is dropped even with the driver's subject; a driver's
    commit of the work is the driver's, not the work's."""
    origins = [
        LineOrigin("src/a.py", 1, _GREEN, _DRIVER_SUBJECT),
        _origin("src/a.py", 2, _DRIVER),
    ]

    found = rewritten(origins, _provenance())

    assert found == Rewritten(driver={"src/a.py": (LineSpan(2, 2),)}, base=_BASE)
    assert not found.touches_prior


def test_a_commit_out_of_the_work_is_before_the_base() -> None:
    """The edge of a shallow clone, or a commit merged in from `api.base`, is not the work's."""
    found = rewritten([_origin("src/a.py", 5, "s" * 40)], _provenance(work=frozenset()))

    assert found.prior == {"src/a.py": (LineSpan(5, 5),)}
    assert found.touches_prior


def test_a_refactor_that_only_rewrote_its_scenario_rewrote_nothing_else() -> None:
    found = rewritten([_origin("src/prestamos.py", 10, _GREEN)], _provenance())

    assert found == Rewritten(base=_BASE)
    assert found.empty
    assert found.report_lines() == []
    assert found.warning() == ""


def test_the_record_reads_back_and_a_broken_one_is_none() -> None:
    found = Rewritten(
        prior={"src/a.py": (LineSpan(1, 2),)},
        driver={"src/b.py": (LineSpan(5, 5),)},
        prior_driver={"src/c.py": (LineSpan(7, 7),)},
        work={"src/d.py": (LineSpan(3, 4),)},
        base=_BASE,
        ref="main",
    )

    assert Rewritten.of(found.record()) == found
    assert Rewritten.of({**found.record(), "prior": {"src/a.py": [[1]]}}) == NOTHING_REWRITTEN
    assert Rewritten.of({**found.record(), "work": None}) == NOTHING_REWRITTEN
    assert Rewritten.of({**found.record(), "base": 3}) == NOTHING_REWRITTEN
    assert Rewritten.of({**found.record(), "ref": 3}) == NOTHING_REWRITTEN
    assert Rewritten.of(None) == NOTHING_REWRITTEN


def test_without_api_base_the_report_says_before_this_run() -> None:
    """Without `api.base` nobody knows what was integrated: only that it came before the run."""
    found = Rewritten(
        prior={"src/a.py": (LineSpan(1, 2), LineSpan(7, 7)), "src/b.py": (LineSpan(3, 3),)},
        prior_driver={"tests/d.py": (LineSpan(4, 4),)},
        driver={"tests/e.py": (LineSpan(2, 3),)},
        work={"src/a.py": (LineSpan(10, 12),), "src/b.py": (LineSpan(5, 5),)},
        base=_BASE,
    )

    assert found.report_lines() == [
        f"  - Reescribió código anterior a este run (base `{_BASE[:12]}`): "
        "`src/a.py` 1-2, 7; `src/b.py` 3",
        "  - Reescribió líneas del driver anteriores a este run: `tests/d.py` 4",
        "  - Reescribió líneas del driver: `tests/e.py` 2-3",
        "  - Reescribió 4 líneas escritas antes en este run",
    ]
    assert found.warning() == (
        f"el refactor reescribió código anterior a este run (base `{_BASE[:12]}`)"
    )


def test_with_api_base_the_report_says_integrated_in_it() -> None:
    found = Rewritten(
        prior_driver={"tests/d.py": (LineSpan(4, 4),)},
        work={"src/a.py": (LineSpan(10, 10),)},
        base=_BASE,
        ref="main",
    )

    assert found.report_lines() == [
        "  - Reescribió líneas del driver integradas en `main`: `tests/d.py` 4",
        "  - Reescribió 1 línea de commits de esta rama sin integrar en `main`",
    ]
    # The driver's integrated lines warn too.
    assert found.warning() == (
        f"el refactor reescribió código integrado en `main` (base `{_BASE[:12]}`)"
    )


def test_only_the_work_warns_of_nothing() -> None:
    found = Rewritten(work={"src/a.py": (LineSpan(1, 1),)}, driver={"t.py": (LineSpan(1, 1),)})

    assert not found.empty
    assert not found.touches_prior
    assert found.warning() == ""
