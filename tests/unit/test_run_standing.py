"""Where a run of the index stands, and what `run` and `retire` may do with it (G8 of 0.23.2)."""

import pytest

from lictor.domain.run_standing import (
    Remedy,
    ResumeRefusal,
    Resumption,
    Standing,
    WorktreeFacts,
    assertion_commands,
    broken_reason,
    counts_for_resume,
    decision_commands,
    foreign_leftovers,
    foreign_target,
    leftovers_problem,
    nothing_to_resume,
    refusal_advice,
    refusal_text,
    replace_refusal,
    replaced_line,
    resumption_lines,
    retire_refusal,
    run_command,
    run_standing,
    standing_note,
    unlinked_note,
)

LINKED_OPEN = WorktreeFacts(exists=True, link="linked", checkpoint="open")


@pytest.mark.parametrize(
    ("facts", "standing"),
    [
        (WorktreeFacts(exists=False), "gone"),
        (WorktreeFacts(exists=False, retiring=True), "retiring"),
        (WorktreeFacts(exists=True, retiring=True, held=True), "retiring"),
        (WorktreeFacts(exists=True, held=True, link="orphan", checkpoint="unreadable"), "goes_on"),
        (LINKED_OPEN, "goes_on"),
        (WorktreeFacts(exists=True, link="linked", checkpoint="none"), "not_started"),
        (WorktreeFacts(exists=True, link="linked", checkpoint="finished"), "finished"),
        (WorktreeFacts(exists=True, link="linked", checkpoint="unreadable"), "broken"),
        (WorktreeFacts(exists=True, link="orphan", checkpoint="finished"), "broken"),
        (WorktreeFacts(exists=True, link="orphan", checkpoint="open"), "broken"),
        (WorktreeFacts(exists=True, link="unlinked", checkpoint="open"), "unlinked"),
        (WorktreeFacts(exists=True, link="unlinked", checkpoint="unreadable"), "unlinked"),
    ],
)
def test_each_run_stands_by_its_facts(facts: WorktreeFacts, standing: Standing) -> None:
    assert run_standing(facts) == standing


@pytest.mark.parametrize(
    ("facts", "counts"),
    [
        (LINKED_OPEN, True),
        (WorktreeFacts(exists=True, held=True, link="orphan"), True),
        (WorktreeFacts(exists=True, link="linked", checkpoint="none"), True),
        (WorktreeFacts(exists=True, link="linked", checkpoint="finished"), False),
        # Before 0.23.2 a worktree whose checkpoint couldn't be read counted as one that goes on.
        (WorktreeFacts(exists=True, link="linked", checkpoint="unreadable"), False),
        (WorktreeFacts(exists=True, link="orphan", checkpoint="finished"), False),
        (WorktreeFacts(exists=True, link="orphan", checkpoint="open"), False),
        (WorktreeFacts(exists=True, retiring=True, checkpoint="open"), False),
        (WorktreeFacts(exists=False), False),
        # Counted so that choosing it refuses: `lictor run` must not start another one and spend.
        (WorktreeFacts(exists=True, link="unlinked", checkpoint="open"), True),
        (WorktreeFacts(exists=True, link="unlinked", checkpoint="none"), True),
        (WorktreeFacts(exists=True, link="unlinked", checkpoint="finished"), False),
    ],
)
def test_lictor_run_resumes_only_what_can_go_on(facts: WorktreeFacts, counts: bool) -> None:
    assert counts_for_resume(facts) is counts


def test_a_broken_run_says_why() -> None:
    assert broken_reason(WorktreeFacts(exists=True, link="orphan")) == (
        "git ya no conoce su worktree"
    )
    unreadable = WorktreeFacts(exists=True, checkpoint="unreadable", problem="file is not a db")
    assert broken_reason(unreadable) == "su checkpoint no se puede leer (file is not a db)"


@pytest.mark.parametrize("standing", ["gone", "goes_on", "not_started", "finished"])
def test_a_run_that_can_go_on_or_be_retired_has_no_note(standing: Standing) -> None:
    facts = WorktreeFacts(exists=True)
    assert standing_note(standing, facts, name="x", worktree="/w", checkout="/c") is None


def test_each_run_that_cant_go_on_names_its_way_out() -> None:
    orphan = WorktreeFacts(exists=True, link="orphan")

    def note(standing: Standing) -> str | None:
        return standing_note(standing, orphan, name="h9", worktree="/w/h9", checkout="/c")

    assert note("retiring") == (
        "la ejecución de la rama lictor/h9 se estaba retirando y el retiro quedó a medias: "
        "termínalo con `lictor retire h9`."
    )
    assert note("broken") == (
        "la ejecución de la rama lictor/h9 no se puede seguir: git ya no conoce su worktree "
        "(/w/h9). Retírala con `lictor retire h9`."
    )
    assert note("unlinked") == unlinked_note("lictor/h9", "/w/h9", "/c")
    assert unlinked_note("lictor/h9", "/w/h9", "/c") == (
        "el worktree de la rama lictor/h9 (/w/h9) ya no está enlazado con el repositorio "
        "(¿se movió el checkout o se borró su .git?). No se ha tocado nada: arréglalo con "
        "`git -C /c worktree repair /w/h9` y vuelve a lanzar."
    )


def test_what_lictor_and_git_left_is_never_foreign() -> None:
    entries = [
        (".git", "file"),
        (".lictor", "dir"),
        (".lictor/verify-env", "dir"),
        (".lictor/verify-env/gomod/x", "file"),
        (".lictor/checkpoints.sqlite", "file"),
    ]
    assert foreign_leftovers(entries, None) == []
    assert foreign_leftovers(entries, set()) == []


def test_a_git_directory_is_someones_repository() -> None:
    """V5 of the second review: only a `.git` file is the pointer git leaves behind."""
    assert foreign_leftovers([(".git", "dir"), (".git/HEAD", "file")], None) == [".git"]


def test_unmarked_only_lictors_own_may_go() -> None:
    entries = [(".lictor", "dir"), ("b", "file"), ("src", "dir"), ("src/x.go", "file")]
    assert foreign_leftovers(entries, None) == ["b", "src"]


def test_marked_what_the_branch_has_may_go_and_nothing_else() -> None:
    entries = [
        (".git", "file"),
        ("b", "file"),
        ("nif", "dir"),
        ("nif/nif.go", "file"),
        ("nif/sub", "dir"),
        ("nif/sub/a.go", "file"),
        ("nif/__pycache__", "dir"),
        ("nif/__pycache__/x.pyc", "file"),
        ("enlace", "link"),
        ("z", "file"),
    ]
    tracked = {"b", "nif/nif.go", "nif/sub/a.go", "enlace"}
    assert foreign_leftovers(entries, tracked) == ["nif/__pycache__", "z"]


def test_a_tracked_file_doesnt_make_a_directory_of_the_same_name_the_branchs() -> None:
    assert foreign_leftovers([("b", "dir"), ("b/c", "file")], {"b"}) == ["b"]


def test_the_leftovers_message_lists_five_and_says_whose_they_may_be() -> None:
    assert leftovers_problem("/w", [f"f{n}" for n in range(7)], "branch") == (
        "git ya no conoce el worktree /w, y en él queda f0, f1, f2, f3, f4 y 2 más. No son de la "
        "rama: si son ignorados que git iba a borrar con el worktree, bórralos tú. No se ha tocado "
        "nada: después vuelve a lanzar `lictor retire`."
    )
    assert leftovers_problem("/w", [f"f{n}" for n in range(5)], "unmarked") == (
        "git ya no conoce el worktree /w, y en él queda f0, f1, f2, f3, f4. Lictor no dejó este "
        "retiro a medias, así que no sabe si son tuyos: revísalos y bórralos tú. No se ha tocado "
        "nada: después vuelve a lanzar `lictor retire`."
    )


def test_a_mark_without_its_branch_doesnt_claim_lictor_never_marked_it() -> None:
    """P4 of the PR's review: the run was marked, but its branch was deleted since."""
    assert leftovers_problem("/w", ["b"], "no_branch") == (
        "git ya no conoce el worktree /w, y en él queda b. La rama ya no existe, así que Lictor no "
        "puede saber qué era suyo: revísalos y bórralos tú. No se ha tocado nada: después vuelve a "
        "lanzar `lictor retire`."
    )


def test_a_lictor_dir_is_lictors_only_by_its_whole_name() -> None:
    assert foreign_leftovers([(".lictor-x", "file"), (".lictor/a/b", "file")], None) == [
        ".lictor-x"
    ]


def test_a_directory_holding_only_directories_of_the_branch_is_the_branchs() -> None:
    entries = [("a", "dir"), ("a/b", "dir"), ("a/b/c", "dir"), ("a/b/c/d.go", "file")]
    assert foreign_leftovers(entries, {"a/b/c/d.go"}) == []


CONFIG = ResumeRefusal("la configuración cambió", "undo_or_start_over")
OLDER = ResumeRefusal("la empezó una versión anterior", "start_over")
DIRTY = ResumeRefusal("hay cambios sin confirmar: a.py", "commit_or_discard")


@pytest.mark.parametrize(
    ("verdict", "resumable"),
    [
        (Resumption("goes_on"), True),
        (Resumption("not_started"), True),
        (Resumption("goes_on", CONFIG), False),
        (Resumption("goes_on", held=True), False),
        (Resumption("finished"), False),
        (Resumption("gone"), False),
        (Resumption("broken"), False),
    ],
)
def test_only_a_run_that_goes_on_unheld_and_unrefused_is_resumable(
    verdict: Resumption, resumable: bool
) -> None:
    assert verdict.resumable is resumable


@pytest.mark.parametrize(
    ("name", "new", "command"),
    [
        (None, False, "`lictor run`"),
        ("uno", False, "`lictor run --branch uno`"),
        (None, True, "`lictor run --new`"),
        ("uno", True, "`lictor run --new --branch uno`"),
    ],
)
def test_the_run_command_names_the_run_when_it_has_a_name(
    name: str | None, new: bool, command: str
) -> None:
    assert run_command(name, new=new) == command


@pytest.mark.parametrize(
    ("remedy", "text"),
    [
        (
            "undo_or_start_over",
            "x. Si fuiste tú, deshazlo y relanza, o empieza de nuevo con "
            "`lictor run --new --branch uno`.",
        ),
        (
            "start_over",
            "x. No se ha tocado nada: empieza de nuevo con `lictor run --new --branch uno`.",
        ),
        (
            "commit_or_discard",
            "x. No se ha tocado nada: confírmalos o descártalos y vuelve a lanzar "
            "`lictor run --branch uno`.",
        ),
    ],
)
def test_a_refusal_says_its_cause_and_what_lifts_it(remedy: Remedy, text: str) -> None:
    assert refusal_text(ResumeRefusal("x", remedy), "uno") == text


def test_without_a_name_the_refusal_is_what_it_was_before_0_26_0() -> None:
    assert refusal_text(CONFIG, None) == (
        "la configuración cambió. Si fuiste tú, deshazlo y relanza, o empieza de nuevo con "
        "`lictor run --new`."
    )
    assert refusal_advice(OLDER, None) == "empieza de nuevo con `lictor run --new`"


def test_retire_sends_a_resumable_run_to_its_resume_or_to_abandon() -> None:
    text = retire_refusal(Resumption("goes_on"), name="uno", branch="lictor/uno")

    assert text == (
        "la ejecución de la rama lictor/uno no ha terminado y se puede reanudar. No se ha tocado "
        "nada: termínala con `lictor run --branch uno`, o abandónala con "
        "`lictor retire uno --abandon`, que guarda su evidencia."
    )


def test_retire_never_sends_a_refused_run_to_its_resume() -> None:
    text = retire_refusal(Resumption("goes_on", CONFIG), name="uno", branch="lictor/uno")

    assert text == (
        "la ejecución de la rama lictor/uno no ha terminado y no se puede reanudar: la "
        "configuración cambió. No se ha tocado nada: abandónala con `lictor retire uno --abandon`, "
        "que guarda su evidencia, o reemplázala por una nueva con `lictor run --new --branch uno`."
    )
    assert "`lictor run --branch uno`" not in text


def test_retire_of_a_run_with_uncommitted_changes_asks_for_a_decision_on_them() -> None:
    text = retire_refusal(Resumption("goes_on", DIRTY), name="uno", branch="lictor/uno")

    assert text == (
        "la ejecución de la rama lictor/uno no ha terminado y su worktree tiene cambios sin "
        "confirmar (hay cambios sin confirmar: a.py). No se ha tocado nada: confírmalos o "
        "descártalos allí y vuelve a lanzar."
    )


@pytest.mark.parametrize(
    ("verdict", "state", "follow"),
    [
        (
            Resumption("goes_on"),
            "sin terminar, se puede reanudar",
            "sigue con `lictor run --branch uno`",
        ),
        (
            Resumption("goes_on", OLDER),
            "sin terminar, no se puede reanudar: la empezó una versión anterior",
            "empieza de nuevo con `lictor run --new --branch uno`",
        ),
        (
            Resumption("goes_on", held=True),
            "sin terminar, en curso en otro proceso",
            "espera a que termine",
        ),
    ],
)
def test_status_names_an_unfinished_run_and_what_follows(
    verdict: Resumption, state: str, follow: str
) -> None:
    assert resumption_lines(verdict, "uno") == (state, follow)


@pytest.mark.parametrize(
    ("verdict", "where"),
    [
        (Resumption("finished"), "ha terminado"),
        (Resumption("not_started"), "no llegó a empezar"),
        (Resumption("gone"), "ya no tiene worktree"),
        (Resumption("goes_on", held=True), "está en curso en otro proceso"),
        (
            Resumption("goes_on", CONFIG),
            "no ha terminado y no se puede reanudar (la configuración cambió)",
        ),
        (
            Resumption("goes_on"),
            "no ha terminado y se puede reanudar con `lictor run --branch uno`",
        ),
    ],
)
def test_a_replaced_run_is_told_by_where_it_stood(verdict: Resumption, where: str) -> None:
    line = replaced_line(verdict, name="uno", own=0, tip="", kept=".lictor/retired/uno-r1/")

    assert line == (
        f"Reemplazada la ejecución anterior de la rama lictor/uno, que {where}; su evidencia está "
        "en .lictor/retired/uno-r1/."
    )


def test_a_replaced_branch_says_the_commits_it_lost_and_how_to_get_them_back() -> None:
    line = replaced_line(Resumption("finished"), name="uno", own=3, tip="a" * 40, kept=None)

    assert line == (
        "Reemplazada la ejecución anterior de la rama lictor/uno, que ha terminado. Se descartan "
        f"sus 3 commits propios: el último era {'a' * 12}, y `git branch <nombre> {'a' * 12}` lo "
        "recupera mientras git no lo recoja."
    )


@pytest.mark.parametrize(("own", "said"), [(1, "1 commit que"), (2, "2 commits que")])
def test_a_branch_with_commits_of_its_own_needs_replace(own: int, said: str) -> None:
    text = replace_refusal(Resumption("finished"), name="uno", own=own)

    assert text == (
        f"la rama lictor/uno es de una ejecución que ha terminado, y tiene {said} ninguna otra "
        "rama tiene. No se ha tocado nada: intégralos y vuelve a lanzar, o reemplázala con "
        "`lictor run --new --branch uno --replace`, que los descarta (su evidencia se guarda "
        "antes)."
    )


def test_a_run_with_nothing_to_resume_says_how_to_start_over_or_retire() -> None:
    assert nothing_to_resume(Resumption("finished"), name="uno") == (
        "la ejecución de la rama lictor/uno ha terminado, y no hay nada que reanudar. No se ha "
        "tocado nada: empieza otra en su lugar con `lictor run --new --branch uno`, que la "
        "reemplaza guardando su evidencia, o retírala con `lictor retire uno`."
    )


def test_a_name_taken_by_something_that_isnt_a_run_says_what_was_found() -> None:
    assert foreign_target("lictor/x", "/w/x", True) == (
        "ya existe la rama lictor/x, y no es de ninguna ejecución de este checkout. No se ha "
        "tocado nada: elige otro nombre con `--branch`, o bórrala tú si ya no la quieres "
        "(`git branch -d lictor/x`)."
    )
    assert foreign_target("lictor/x", "/w/x", False) == (
        "ya existe el directorio /w/x, que no es el worktree de ninguna ejecución de este "
        "checkout. No se ha tocado nada: elige otro nombre con `--branch`, o quítalo tú si ya no "
        "lo quieres."
    )


def test_a_resumable_run_is_named_with_its_resume_wherever_it_is_told() -> None:
    resumable = Resumption("goes_on")

    assert "se puede reanudar con `lictor run --branch uno`, y no hay nada" in (
        nothing_to_resume(resumable, name="uno")
    )
    assert "se puede reanudar con `lictor run --branch uno`, y tiene 2 commits" in (
        replace_refusal(resumable, name="uno", own=2)
    )


AWAITING = Resumption("goes_on", awaiting="conflict")


def test_a_run_waiting_for_a_decision_names_both_decisions_everywhere() -> None:
    """N7: `retire`, `run --new` and `status` send to `--conflict`, never to a plain resume."""
    dismiss = "`lictor run --branch f10 --conflict dismiss`"
    hold = "`lictor run --branch f10 --conflict hold --hold <ID>`"

    retire = retire_refusal(AWAITING, name="f10", branch="lictor/f10")
    replace = replace_refusal(AWAITING, name="f10", own=1)
    replaced = replaced_line(AWAITING, name="f10", own=0, tip="", kept=None)
    state, follow = resumption_lines(AWAITING, "f10")

    assert retire.startswith("la ejecución de la rama lictor/f10 está pausada: su driver se selló")
    assert f"decide con {dismiss} o con {hold}" in retire
    assert "`lictor retire f10 --abandon`" in retire
    assert "está pausada por un conflicto de su driver y espera una decisión" in replace
    assert "sin integrar esta rama y reemplázala con `lictor run --new --branch f10" in replace
    assert "intégralos" not in replace, "M9: the pause says not to integrate the run's branch"
    assert dismiss in replaced
    assert state == "pausada, espera tu decisión sobre el conflicto del driver"
    assert follow == f"decide con {dismiss} o con {hold}"


def test_a_refusal_goes_before_the_decision() -> None:
    refused = Resumption(
        "goes_on", ResumeRefusal("HEAD se movió", "undo_or_start_over"), awaiting="conflict"
    )

    assert "no se puede reanudar" in retire_refusal(refused, name="f10", branch="lictor/f10")
    assert resumption_lines(refused, "f10")[0].startswith("sin terminar, no se puede reanudar")


def test_the_decision_commands_name_the_pending_ids() -> None:
    assert decision_commands(None, ["A", "B"]) == (
        "`lictor run --conflict dismiss`",
        "`lictor run --conflict hold --hold A,B`",
    )


ASSERTING = Resumption("goes_on", awaiting="assertion")


def test_a_run_waiting_for_an_assertion_names_both_answers_everywhere() -> None:
    """0.33.0: `retire`, `run --new` and `status` send to `--assert` or `--no-assert`."""
    answers = (
        "afirma con `lictor run --branch f10 --assert <ID>` o deja pendiente con "
        "`lictor run --branch f10 --no-assert`"
    )

    assert retire_refusal(ASSERTING, name="f10", branch="lictor/f10") == (
        "la ejecución de la rama lictor/f10 está pausada: espera que una persona afirme lo que "
        f"Lictor no pudo probar. No se ha tocado nada: {answers}, o abandónala con "
        "`lictor retire f10 --abandon`, que guarda su evidencia."
    )
    assert replaced_line(ASSERTING, name="f10", own=0, tip="", kept=None) == (
        "Reemplazada la ejecución anterior de la rama lictor/f10, que está pausada al final y "
        f"espera que una persona afirme lo que Lictor no pudo probar ({answers})."
    )
    assert resumption_lines(ASSERTING, "f10") == (
        "pausada al final, espera tu afirmación",
        answers,
    )


def test_the_assertion_commands_name_the_waiting_ids() -> None:
    assert assertion_commands(None, ["A", "B"]) == (
        "`lictor run --assert A,B`",
        "`lictor run --no-assert`",
    )
    assert assertion_commands("f10") == (
        "`lictor run --branch f10 --assert <ID>`",
        "`lictor run --branch f10 --no-assert`",
    )
