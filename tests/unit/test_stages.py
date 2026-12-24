import pytest

from lictor.domain.run_branches import integration_hint
from lictor.domain.stages import (
    ATTEMPT,
    CHECK,
    RUN,
    ResultBranch,
    RunControls,
    check_stage_note,
    committed_greens,
    final_reason,
    integration_with_check_stage,
    left_unchecked,
    moment_detail,
    person_check_controls_note,
    profile_check_controls_note,
    run_controls_note,
    run_stage_failed,
    spoken_list,
    stage_rank,
    with_sentence,
)


def test_doctor_tells_the_profiles_check_controls_in_their_number() -> None:
    assert profile_check_controls_note(["suite"]) == (
        "suite solo corre en `lictor check`, como lo declara el perfil: un run no lo ejecuta, y "
        "protege lo que integras si tu CI ejecuta `lictor check`."
    )
    assert profile_check_controls_note(["suite", "otro"]) == (
        "suite y otro solo corren en `lictor check`, como lo declara el perfil: un run no los "
        "ejecuta, y protegen lo que integras si tu CI ejecuta `lictor check`."
    )


def test_doctor_tells_the_persons_check_controls_in_their_number() -> None:
    """0.38.2: `"stage": "check"` is written in lictor.json, so it is told with ✓, never ⚠."""
    assert person_check_controls_note(["audit"]) == (
        'audit solo corre en `lictor check`, como dice tu lictor.json (`"stage": "check"`): '
        "un run no lo ejecuta, y protege lo que integras si tu CI ejecuta `lictor check`. Con "
        '`"stage": "run"` correría una vez al final del run.'
    )
    assert person_check_controls_note(["mutation", "audit"]) == (
        "mutation y audit solo corren en `lictor check`, como dice tu lictor.json "
        '(`"stage": "check"`): un run no los ejecuta, y protegen lo que integras si tu CI '
        'ejecuta `lictor check`. Con `"stage": "run"` correrían una vez al final del run.'
    )


_RUN = "unit corre una vez al final del run"
_THEIRS = "suite solo corre en `lictor check`, como lo declara el perfil"
_YOURS = "mutation solo corre en `lictor check`, como dice tu lictor.json"


@pytest.mark.parametrize(
    ("check_ids", "profile_ids", "run_ids", "starts"),
    [
        ([], [], [], []),
        ([], [], ["unit"], [_RUN]),
        (["suite"], ["suite"], [], [_THEIRS]),
        (["mutation"], ["suite"], [], [_YOURS]),
        (["suite", "mutation"], ["suite"], ["unit"], [_RUN, _THEIRS, _YOURS]),
        (["mutation", "suite"], ["suite"], [], [_THEIRS, _YOURS]),
    ],
)
def test_doctor_tells_each_moment_in_its_order_and_whose_it_is(
    check_ids: list[str], profile_ids: list[str], run_ids: list[str], starts: list[str]
) -> None:
    detail = moment_detail(check_ids, profile_ids, run_ids)

    places = [detail.find(start) for start in starts]
    assert -1 not in places
    assert places == sorted(places)
    assert (detail == "") is (not starts)
    # Each note once, joined by a space: the profile's never claims the person's controls.
    assert detail.count("solo corre") == len([s for s in starts if s != _RUN])
    if starts:
        assert detail.startswith(starts[0])
        assert "  " not in detail


def test_the_hint_names_a_single_check_control_in_the_singular() -> None:
    assert integration_with_check_stage("lictor/x", "/w/x", ["audit"]).startswith(
        "El resultado está en la rama lictor/x, en `/w/x`. Queda sin comprobar audit, que solo "
        "corre en `lictor check`: ejecútalo en ese worktree"
    )


@pytest.mark.parametrize(
    ("names", "spoken"),
    [
        ([], ""),
        (["mutation"], "mutation"),
        (["mutation", "audit"], "mutation y audit"),
        (["a", "b", "c"], "a, b y c"),
    ],
)
def test_names_are_joined_as_spanish_says_them(names: list[str], spoken: str) -> None:
    assert spoken_list(names) == spoken


def test_a_green_from_before_is_not_one_the_run_committed() -> None:
    assert not committed_greens({"A-001": "green", "A-002": "pending"}, ["A-001"])


@pytest.mark.parametrize("status", ["pending", "quarantined"])
def test_a_scenario_that_isnt_green_was_not_committed(status: str) -> None:
    assert not committed_greens({"A-001": status}, [])


def test_a_new_green_is_one_the_run_committed() -> None:
    assert committed_greens({"A-001": "green", "A-002": "green"}, ["A-001"])


def test_the_note_names_the_check_controls_and_says_to_run_check() -> None:
    assert check_stage_note(["mutation", "audit"]) == (
        "Quedan sin comprobar mutation y audit, que solo corren en `lictor check`: "
        "ejecútalo antes de integrar."
    )


def test_the_note_of_a_linked_worktree_says_where_to_run_check() -> None:
    assert check_stage_note(["mutation"], "lictor/x", "/w/x") == (
        "Queda sin comprobar mutation, que solo corre en `lictor check`: ejecútalo en "
        "`/w/x`, donde está la rama lictor/x, antes de integrar."
    )


def test_the_hint_with_check_controls_names_branch_worktree_and_how_to_integrate() -> None:
    assert integration_with_check_stage("lictor/x", "/w/x", ["mutation", "audit"]) == (
        "El resultado está en la rama lictor/x, en `/w/x`. Quedan sin comprobar mutation y "
        "audit, que solo corren en `lictor check`: ejecútalo en ese worktree, o deja que lo "
        "haga la CI de la pull request, antes de integrarlo con `git merge lictor/x` o con una "
        "pull request."
    )


@pytest.mark.parametrize(
    ("reason", "joined"),
    [
        ("Hecho", "Hecho. Frase."),
        ("Hecho.", "Hecho. Frase."),
        ("Hecho. ", "Hecho. Frase."),
        ("", "Frase."),
    ],
)
def test_a_sentence_follows_the_reason_after_one_full_stop(reason: str, joined: str) -> None:
    assert with_sentence(reason, "Frase.") == joined


def test_a_reason_that_already_ends_with_the_sentence_stays_as_it_is() -> None:
    assert with_sentence("Hecho. Frase.", "Frase.") == "Hecho. Frase."


def test_finishing_twice_tells_what_is_left_once() -> None:
    once = final_reason("Hecho", check_ids=["mutation"], committed=True)

    assert final_reason(once, check_ids=["mutation"], committed=True) == once


def test_without_check_controls_the_reason_stays_as_it_was() -> None:
    assert final_reason("Hecho", check_ids=[], committed=True) == "Hecho"


def test_without_commits_nothing_is_left_to_check() -> None:
    assert final_reason("Spec inválida", check_ids=["mutation"], committed=False) == (
        "Spec inválida"
    )


def test_check_controls_after_a_commit_add_the_note() -> None:
    assert final_reason("Hecho", check_ids=["mutation"], committed=True) == (
        f"Hecho. {check_stage_note(['mutation'])}"
    )


def test_at_the_end_of_a_linked_worktree_without_check_controls_the_hint_comes_alone() -> None:
    reason = final_reason(
        "Hecho",
        check_ids=[],
        committed=True,
        result=ResultBranch("lictor/x", "/w", reached_end=True),
    )

    assert reason == f"Hecho. {integration_hint('lictor/x', '/w')}"


def test_at_the_end_of_a_linked_worktree_without_commits_the_hint_comes_alone() -> None:
    reason = final_reason(
        "Hecho",
        check_ids=["mutation"],
        committed=False,
        result=ResultBranch("lictor/x", "/w", reached_end=True),
    )

    assert reason == f"Hecho. {integration_hint('lictor/x', '/w')}"


def test_at_the_end_of_a_linked_worktree_the_note_goes_into_the_hint() -> None:
    reason = final_reason(
        "Hecho",
        check_ids=["mutation"],
        committed=True,
        result=ResultBranch("lictor/x", "/w", reached_end=True),
    )

    assert reason == f"Hecho. {integration_with_check_stage('lictor/x', '/w', ['mutation'])}"


def test_a_linked_worktree_that_stops_early_says_where_to_run_check_without_integrating() -> None:
    reason = final_reason(
        "Parado",
        check_ids=["mutation"],
        committed=True,
        result=ResultBranch("lictor/x", "/w", reached_end=False),
    )

    assert reason == f"Parado. {check_stage_note(['mutation'], 'lictor/x', '/w')}"


def test_a_linked_worktree_that_stops_early_without_commits_adds_nothing() -> None:
    reason = final_reason(
        "Parado",
        check_ids=["mutation"],
        committed=False,
        result=ResultBranch("lictor/x", "/w", reached_end=False),
    )

    assert reason == "Parado"


@pytest.mark.parametrize(
    ("result", "said"),
    [
        (
            ResultBranch("lictor/x", "/w", reached_end=True, empty=True, retirable=True),
            "`lictor retire x` retira el worktree.",
        ),
        (
            ResultBranch("lictor/x", "/w", reached_end=True, empty=True, ahead=2, retirable=True),
            "La rama tiene 2 commits que tu checkout no tiene: intégralos con "
            "`git merge lictor/x` o con una pull request. Después, `lictor retire x` retira el "
            "worktree.",
        ),
        (
            ResultBranch("mia", "/w", reached_end=True, empty=True, ahead=1),
            "La rama tiene 1 commit que tu checkout no tiene: intégralo con `git merge mia` o "
            "con una pull request.",
        ),
        (ResultBranch("mia", "/w", reached_end=True, empty=True), ""),
    ],
    ids=["de-lictor", "con-commits", "de-la-persona-con-commits", "de-la-persona"],
)
def test_a_run_that_wrote_nothing_says_only_that_and_what_its_branch_holds(
    result: ResultBranch, said: str
) -> None:
    """0.36.0, Fable's review: the run added nothing, which says nothing of what the branch
    holds; `lictor retire` only for a worktree of the checkout's index."""
    reason = final_reason("Nada pendiente.", check_ids=["audit"], committed=False, result=result)

    fact = (
        f"Nada pendiente. Esta ejecución no ha añadido commits a la rama {result.branch}, en `/w`."
    )
    assert reason == (f"{fact} {said}" if said else fact)


# The moment `run` (amendment of 0.38.0 of ADR-0007).


def test_the_moments_are_ordered_attempt_run_check() -> None:
    assert [stage_rank(s) for s in (ATTEMPT, RUN, CHECK)] == [0, 1, 2]


@pytest.mark.parametrize(
    ("check_ids", "run_ids", "said"),
    [
        (["a"], [], "Queda sin comprobar a, que solo corre en `lictor check`"),
        (["a", "b"], [], "Quedan sin comprobar a y b, que solo corren en `lictor check`"),
        ([], ["u"], "Queda sin comprobar u, que corre al final del run"),
        ([], ["u", "v"], "Quedan sin comprobar u y v, que corren al final del run"),
        (
            ["a"],
            ["u"],
            "Quedan sin comprobar u, que corre al final del run, y a, que solo corre en "
            "`lictor check`",
        ),
    ],
)
def test_what_is_left_unchecked_names_each_moment_in_its_number(
    check_ids: list[str], run_ids: list[str], said: str
) -> None:
    assert left_unchecked(check_ids, run_ids) == said


def test_a_failure_of_the_runs_end_blames_no_scenario_in_its_number() -> None:
    assert run_stage_failed(["unit"]) == (
        "Falla unit, que corre al final del run: el trabajo está en su rama y ningún escenario "
        "se culpa. Arréglalo antes de integrar."
    )
    assert run_stage_failed(["unit", "lint"]) == (
        "Fallan unit y lint, que corren al final del run: el trabajo está en su rama y ningún "
        "escenario se culpa. Arréglalos antes de integrar."
    )


def test_doctor_tells_the_runs_end_controls_in_their_number() -> None:
    assert run_controls_note(["unit"]) == (
        "unit corre una vez al final del run, sobre su último HEAD: el agente no lo ve en cada "
        "intento y, si falla, ningún escenario se culpa."
    )
    assert run_controls_note(["unit", "lint"]) == (
        "unit y lint corren una vez al final del run, sobre su último HEAD: el agente no los ve "
        "en cada intento y, si fallan, ningún escenario se culpa."
    )


_BRANCH_END = ResultBranch("lictor/x", "/w", reached_end=True)
_BRANCH_EARLY = ResultBranch("lictor/x", "/w", reached_end=False)
_FAILED = RunControls(failed=("unit",))
_UNCHECKED = RunControls(unchecked=("unit",))
_FAILED_ONE = (
    "Falla unit, que corre al final del run: el trabajo está en su rama y ningún escenario se "
    "culpa."
)


@pytest.mark.parametrize(
    ("check_ids", "committed", "result", "run", "expected"),
    [
        pytest.param(
            [],
            True,
            None,
            _FAILED,
            f"Hecho. {_FAILED_ONE} Arréglalo antes de integrar.",
            id="failed",
        ),
        pytest.param(
            [],
            False,
            None,
            _FAILED,
            f"Hecho. {_FAILED_ONE} Arréglalo antes de integrar.",
            id="failed-without-commits",
        ),
        pytest.param(
            ["audit"],
            True,
            None,
            _FAILED,
            f"Hecho. {_FAILED_ONE} Arréglalo antes de integrar. Queda sin comprobar audit, que "
            "solo corre en `lictor check`: ejecútalo antes de integrar.",
            id="failed-and-check",
        ),
        pytest.param(
            [],
            False,
            None,
            _UNCHECKED,
            "Hecho. Queda sin comprobar unit, que corre al final del run: ejecútalo antes de "
            "integrar.",
            id="unchecked-without-commits",
        ),
        pytest.param(
            ["audit"],
            True,
            None,
            _UNCHECKED,
            "Hecho. Quedan sin comprobar unit, que corre al final del run, y audit, que solo corre "
            "en `lictor check`: ejecútalo antes de integrar.",
            id="unchecked-and-check",
        ),
        pytest.param(
            ["audit"],
            True,
            _BRANCH_EARLY,
            _UNCHECKED,
            "Hecho. Quedan sin comprobar unit, que corre al final del run, y audit, que solo corre "
            "en `lictor check`: ejecútalo en `/w`, donde está la rama lictor/x, antes de integrar.",
            id="unchecked-early-worktree",
        ),
        pytest.param(
            [],
            True,
            _BRANCH_END,
            _FAILED,
            f"Hecho. El resultado está en la rama lictor/x, en `/w`. {_FAILED_ONE} Arréglalo en "
            "ese worktree antes de integrarlo.",
            id="failed-end-worktree",
        ),
        pytest.param(
            ["audit"],
            True,
            _BRANCH_END,
            _FAILED,
            f"Hecho. El resultado está en la rama lictor/x, en `/w`. {_FAILED_ONE} Arréglalo en "
            "ese worktree antes de integrarlo. Queda sin comprobar audit, que solo corre en "
            "`lictor check`: ejecútalo también allí.",
            id="failed-and-check-end-worktree",
        ),
        pytest.param(
            [],
            True,
            _BRANCH_END,
            _UNCHECKED,
            "Hecho. El resultado está en la rama lictor/x, en `/w`. Queda sin comprobar unit, que "
            "corre al final del run: ejecútalo en ese worktree, o deja que lo haga la CI de la "
            "pull request, antes de integrarlo con `git merge lictor/x` o con una pull request.",
            id="unchecked-end-worktree",
        ),
        pytest.param(
            [],
            True,
            _BRANCH_EARLY,
            _FAILED,
            f"Hecho. {_FAILED_ONE} Arréglalo antes de integrar.",
            id="failed-early-worktree",
        ),
    ],
)
def test_the_final_reason_tells_the_runs_end_once_with_any_exit(
    check_ids: list[str],
    committed: bool,
    result: ResultBranch | None,
    run: RunControls,
    expected: str,
) -> None:
    """D2: one closing, added once; `report` finishing again leaves it as it was."""
    once = final_reason("Hecho", check_ids=check_ids, committed=committed, result=result, run=run)

    assert once == expected
    again = final_reason(once, check_ids=check_ids, committed=committed, result=result, run=run)
    assert again == once


def test_doctor_joins_the_three_moments_with_one_space() -> None:
    assert moment_detail(["mutation", "suite"], {"suite"}, ["unit"]) == " ".join(
        (
            run_controls_note(["unit"]),
            profile_check_controls_note(["suite"]),
            person_check_controls_note(["mutation"]),
        )
    )


@pytest.mark.parametrize(
    ("ids", "fixed", "offer"),
    [
        (["mutation"], [], ' Con `"stage": "run"` correría una vez al final del run.'),
        (["api"], ["api"], ""),
        (
            ["api", "audit"],
            ["api"],
            ' Con `"stage": "run"`, audit correría una vez al final del run.',
        ),
        (
            ["api", "audit", "mutation"],
            ["api"],
            ' Con `"stage": "run"`, audit y mutation correrían una vez al final del run.',
        ),
        (["api", "audit"], ["otro"], ' Con `"stage": "run"` correrían una vez al final del run.'),
    ],
)
def test_run_is_offered_only_to_the_controls_that_can_run_at_the_end(
    ids: list[str], fixed: list[str], offer: str
) -> None:
    """The API control is judged against every attempt: `run` would be refused at load."""
    note = person_check_controls_note(ids, fixed)

    assert note.endswith(f"si tu CI ejecuta `lictor check`.{offer}")
    assert moment_detail(ids, (), (), fixed) == note
