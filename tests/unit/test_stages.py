import pytest

from lictor.domain.run_branches import integration_hint
from lictor.domain.stages import (
    ResultBranch,
    check_controls_warning,
    check_stage_note,
    committed_greens,
    final_reason,
    integration_with_check_stage,
    profile_check_controls_note,
    spoken_list,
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


def test_doctor_names_a_single_check_control_in_the_singular() -> None:
    assert check_controls_warning(["audit"]) == (
        "Control que solo corre en `lictor check`: audit. Un run no lo ejecuta: solo protege lo "
        "que integras si tu CI ejecuta `lictor check`."
    )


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


def test_doctor_warns_naming_the_check_controls() -> None:
    assert check_controls_warning(["mutation", "audit"]) == (
        "Controles que solo corren en `lictor check`: mutation y audit. Un run no los "
        "ejecuta: solo protegen lo que integras si tu CI ejecuta `lictor check`."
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
