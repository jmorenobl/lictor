"""What a refactor rewrote that its scenario didn't write (S63, S43, S88; amendments of
ADR-0010)."""

from lictor.domain.line_span import LineSpan
from lictor.domain.rewritten import (
    NOTHING_REWRITTEN,
    GreenRewrites,
    LineOrigin,
    Provenance,
    Rewritten,
    prior_commits,
    rewritten,
    unreadable,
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


_REFACTOR = "r" * 40  # a refactor before the base, whose green was INT-016's


def test_an_implementation_names_who_wrote_what_was_there_before_the_base() -> None:
    """0.32.0: the owners of the lines before the base, by their commits' scenarios; neither
    the work's nor the driver's lines name any."""
    origins = [
        _origin("services.py", 840, _EARLIER),
        _origin("selectors.py", 1758, _REFACTOR),
        _origin("selectors.py", 1759, _EARLIER),
        _origin("src/x.py", 3, _WORK),
        _origin("src/tarifas.py", 9, _OLD_DRIVER),
    ]
    owners = {
        _EARLIER: ("CON-006",),
        _REFACTOR: ("INT-016",),
        _WORK: ("RIT-001",),
        _OLD_DRIVER: ("X-1",),
    }
    provenance = Provenance(
        frozenset({_GREEN}), frozenset({_WORK}), _DRIVER_SUBJECT, _BASE, owners=owners
    )

    found = rewritten(origins, provenance)

    assert found.owners == ("CON-006", "INT-016")
    assert found.warning("RIT-003") == (
        f"RIT-003 reescribió código anterior a este run (base `{_BASE[:12]}`), de CON-006, INT-016"
    )
    assert found.prior_spans_text() == (
        "`selectors.py` 1758-1759; `services.py` 840; `src/tarifas.py` 9"
    )
    assert found.record()["owners"] == ["CON-006", "INT-016"]
    assert Rewritten.of(found.record()) == found


def test_a_line_without_an_owner_names_none() -> None:
    found = rewritten([_origin("a.py", 1, _EARLIER)], _provenance())

    assert found.owners == ()
    assert (
        found.warning()
        == f"el refactor reescribió código anterior a este run (base `{_BASE[:12]}`)"
    )
    assert "owners" not in found.record()


def test_owners_that_cant_be_read_are_none() -> None:
    record = {**rewritten([_origin("a.py", 1, _EARLIER)], _provenance()).record()}

    assert Rewritten.of({**record, "owners": "CON-006"}).owners == ()
    assert Rewritten.of({**record, "owners": ["CON-006", 3]}).owners == ("CON-006",)


def test_the_report_of_what_each_green_rewrote() -> None:
    record = Rewritten(
        prior={"services.py": (LineSpan(840, 840),)}, base=_BASE, owners=("CON-006",)
    ).record()
    rewrites = GreenRewrites()
    rewrites.green(
        "RIT-003", {"commit": "c" * 40, "rewritten": record, "conflict_owners": ["CON-006"]}
    )
    rewrites.green("RIT-001", {"commit": "f" * 40, "rewritten": Rewritten(base=_BASE).record()})
    rewrites.green("RIT-004", {"commit": 3, "rewritten": record, "conflict_owners": "CON-006"})

    assert rewrites.summary_lines() == [
        "- **Código del conflicto reescrito**: RIT-003 reescribió código de CON-006, con el que "
        "el driver declaró el conflicto"
    ]
    assert rewrites.section_lines() == [
        f"- **RIT-003** (`{'c' * 12}`):",
        f"  - Reescribió código anterior a este run (base `{_BASE[:12]}`): `services.py` 840",
        "  - Lo escribieron por última vez: CON-006 (de cada línea solo se sabe su último commit)",
        "  - CON-006: con el que el driver declaró el conflicto",
        "- **RIT-004** (``):",
        f"  - Reescribió código anterior a este run (base `{_BASE[:12]}`): `services.py` 840",
        "  - Lo escribieron por última vez: CON-006 (de cada línea solo se sabe su último commit)",
    ]


def test_the_commits_whose_owners_are_asked_are_those_of_the_lines_before_the_base() -> None:
    """M4 of the code review of 0.32.0: one rule, `rewritten`'s, says which commits those are."""
    origins = [
        _origin("a.py", 1, _EARLIER),
        _origin("a.py", 2, _GREEN),
        _origin("a.py", 3, _WORK),
        _origin("a.py", 4, _OLD_DRIVER),
        _origin("a.py", 5, _DRIVER),
        _origin("b.py", 1, _EARLIER),
    ]

    assert prior_commits(origins, _provenance()) == (_EARLIER,)


def test_what_couldnt_be_read_is_told_and_reads_back() -> None:
    """M3 of the code review of 0.32.0: git failing there never blocks the step it tells of."""
    found = unreadable(_BASE, None, RuntimeError("git blame falló"))

    assert not found.empty
    assert not found.touches_prior
    assert found.warning("IVA-001") == (
        "no se pudo saber qué código anterior reescribió IVA-001 (RuntimeError: git blame falló)"
    )
    assert found.report_lines() == [
        "  - No se pudo saber qué código anterior reescribió: RuntimeError: git blame falló"
    ]
    assert Rewritten.of(found.record()) == found
    assert "unread" not in NOTHING_REWRITTEN.record()


def test_a_repeated_green_is_told_once_and_the_last_one_counts() -> None:
    """M1 of the code review of 0.32.0: a kill in `commit` after its event repeats the event."""
    record = Rewritten(prior={"services.py": (LineSpan(840, 840),)}, base=_BASE).record()
    data = {"commit": "c" * 40, "rewritten": record, "conflict_owners": ["CON-006"]}
    rewrites = GreenRewrites()

    rewrites.green("RIT-003", data)
    rewrites.green("RIT-003", data)

    assert len(rewrites.summary_lines()) == 1
    assert [line for line in rewrites.section_lines() if "RIT-003" in line] == [
        f"- **RIT-003** (`{'c' * 12}`):"
    ]


def test_several_owners_of_the_conflict_take_the_plural() -> None:
    record = Rewritten(prior={"a.py": (LineSpan(1, 1),)}, base=_BASE).record()
    rewrites = GreenRewrites()
    rewrites.green("X-001", {"commit": "c", "rewritten": record, "conflict_owners": ["A", "B"]})

    assert rewrites.summary_lines()[0].endswith(
        "de A, B, con los que el driver declaró el conflicto"
    )
    assert "  - A, B: con los que el driver declaró el conflicto" in rewrites.section_lines()


_HAND = "7" * 40  # a commit by hand, before the base
_MERGE = "3" * 40


def _asked(owners: dict[str, tuple[str, ...]] | None) -> Provenance:
    return Provenance(frozenset({_GREEN}), frozenset({_WORK}), _DRIVER_SUBJECT, _BASE, None, owners)


def test_the_commits_before_the_base_without_a_scenario_are_named_once_in_order() -> None:
    """E20: a commit by hand or a merge names no scenario; the driver's and the work's aren't it."""
    origins = [
        LineOrigin("a.py", 1, _HAND, "fix: a mano"),
        _origin("a.py", 2, _EARLIER),
        LineOrigin("a.py", 3, _MERGE, "Merge x"),
        LineOrigin("b.py", 1, _HAND, "fix: a mano"),
        _origin("b.py", 2, _OLD_DRIVER),
        _origin("b.py", 3, _WORK),
        _origin("b.py", 4, _GREEN),
    ]

    found = rewritten(origins, _asked({_EARLIER: ("ORG-002",)}))

    assert found.owners == ("ORG-002",)
    assert found.unowned == ((_HAND, "fix: a mano"), (_MERGE, "Merge x"))
    assert found.record()["unowned"] == [[_HAND, "fix: a mano"], [_MERGE, "Merge x"]]
    assert "unowned_more" not in found.record()
    assert Rewritten.of(found.record()) == found
    assert found.owners_text() == ", de ORG-002 y de 2 commits sin escenario"


def test_only_where_the_owners_were_asked_a_commit_has_none() -> None:
    """A refactor asks nobody's scenarios: it can't say that a commit names none."""
    origins = [LineOrigin("a.py", 1, _HAND, "fix: a mano")]

    unasked, asked = rewritten(origins, _asked(None)), rewritten(origins, _asked({}))

    assert (unasked.owners, unasked.unowned, unasked.owners_text()) == ((), (), "")
    assert "unowned" not in unasked.record()
    assert asked.unowned == ((_HAND, "fix: a mano"),)
    assert asked.owners_text() == ", de 1 commit sin escenario"


def test_the_record_names_the_first_twenty_commits_and_counts_the_rest() -> None:
    commits = tuple((f"{n:040d}", f"c{n}") for n in range(22))
    prior = {"a.py": (LineSpan(1, 22),)}
    twenty = Rewritten(prior=prior, base=_BASE, unowned=commits[:20])
    many = Rewritten(prior=prior, base=_BASE, unowned=commits)

    read = Rewritten.of(many.record())

    assert "unowned_more" not in twenty.record()
    assert (read.unowned, read.unowned_more) == (commits[:20], 2)
    assert Rewritten.of(read.record()) == read
    assert read.owners_text() == many.owners_text() == ", de 22 commits sin escenario"
    assert read.unowned_text().startswith("22 commits sin escenario: `000000000000` «c0»; ")
    assert read.unowned_text().endswith("`000000000000` «c19» y 2 más")


def test_commits_without_a_scenario_that_cant_be_read_are_none() -> None:
    record = Rewritten(
        prior={"a.py": (LineSpan(1, 1),)}, base=_BASE, unowned=((_HAND, "x"),)
    ).record()
    broken: list[dict[str, object]] = [
        {"unowned": "x"},
        {"unowned": [[_HAND, "x"], [_MERGE]], "unowned_more": 2},
        {"unowned": [[_HAND, 3]]},
        {"unowned_more": "2"},
    ]

    for change in broken:
        found = Rewritten.of({**record, **change})
        assert (found.unowned, found.unowned_more) == ((), 0)
        assert found.prior == {"a.py": (LineSpan(1, 1),)}


def test_the_report_names_the_commits_without_a_scenario_after_the_owners() -> None:
    found = Rewritten(
        prior={"a.py": (LineSpan(1, 1),)},
        base=_BASE,
        owners=("ORG-002",),
        unowned=((_HAND, "fix: a mano"), (_MERGE, "Merge x")),
    )
    rewrites = GreenRewrites()
    rewrites.green("ORG-009", {"commit": "c" * 40, "rewritten": found.record()})

    assert rewrites.section_lines()[2:] == [
        "  - Lo escribieron por última vez: ORG-002 (de cada línea solo se sabe su último commit)",
        "  - 2 commits sin escenario: `777777777777` «fix: a mano»; `333333333333` «Merge x»",
    ]


def test_the_report_names_a_single_commit_without_a_scenario_and_no_owner() -> None:
    found = Rewritten(
        prior={"a.py": (LineSpan(1, 1),)}, base=_BASE, unowned=((_HAND, "fix: a mano"),)
    )
    rewrites = GreenRewrites()
    rewrites.green("ORG-009", {"commit": "c" * 40, "rewritten": found.record()})

    assert rewrites.section_lines()[2:] == [
        "  - 1 commit sin escenario: `777777777777` «fix: a mano»"
    ]
