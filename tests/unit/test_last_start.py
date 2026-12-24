"""Which run's measure `doctor` tells: the newest that has one, wherever its journal is (0.39.0)."""

from pathlib import Path

from lictor.application.last_start import last_start_context
from lictor.application.run_index import RunEntry, add_to_run_index
from lictor.domain.model import Event

OLD, MID, NEW = "20261220-100000-aaaa", "20261221-100000-bbbb", "20261222-100000-cccc"


def _measured(context: int) -> list[Event]:
    data = {"context_at_start": context, "prompt": {"bytes": 3}}
    return [Event("1", "lictor.agent.finished.v1", "lictor/0.39.0", "t", data=data)]


class _Journals:
    """The checkout's journals, and which were read."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.held: dict[Path, list[Event] | OSError] = {}
        self.read: list[tuple[str, str]] = []

    def kept(self, name: str, held: list[Event] | OSError) -> None:
        self._put(self.root / ".lictor" / "retired" / name, held)

    def standing(self, run_id: str, held: list[Event]) -> None:
        worktree = self.root / "worktrees" / run_id
        add_to_run_index(self.root, RunEntry(f"lictor/{run_id}", str(worktree), run_id))
        self._put(worktree / ".lictor", held)

    def _put(self, directory: Path, held: list[Event] | OSError) -> None:
        directory.mkdir(parents=True)
        (directory / "journal.jsonl").touch()
        self.held[directory / "journal.jsonl"] = held

    def __call__(self, path: Path, run_id: str) -> list[Event]:
        self.read.append((path.parent.name, run_id))
        found = self.held[path]
        if isinstance(found, OSError):
            raise found
        return found


def test_a_checkout_without_runs_has_no_measure(tmp_path: Path) -> None:
    assert last_start_context(tmp_path, _Journals(tmp_path)) is None


def test_the_newest_run_with_a_measure_is_told_past_those_without(tmp_path: Path) -> None:
    """A journal of before the measure or one that can't be read measured nothing: no error."""
    journals = _Journals(tmp_path)
    journals.kept(f"z-{OLD}", _measured(10))
    journals.kept(f"a-{MID}", OSError("ilegible"))
    journals.standing(NEW, [])

    found = last_start_context(tmp_path, journals)

    assert found is not None
    assert (found.run_id, found.calls[0].context) == (OLD, 10)
    assert [run_id for _, run_id in journals.read] == [NEW, MID, OLD]


def test_a_standing_runs_journal_wins_over_its_kept_copy(tmp_path: Path) -> None:
    journals = _Journals(tmp_path)
    journals.kept(f"{NEW}-{NEW}", _measured(10))
    journals.standing(NEW, _measured(20))

    found = last_start_context(tmp_path, journals)

    assert found is not None
    assert found.calls[0].context == 20


def test_a_worktree_that_is_gone_leaves_the_kept_copy(tmp_path: Path) -> None:
    journals = _Journals(tmp_path)
    journals.kept(f"x-{NEW}", _measured(10))
    add_to_run_index(tmp_path, RunEntry("lictor/x", str(tmp_path / "ya-no"), NEW))

    found = last_start_context(tmp_path, journals)

    assert found is not None
    assert found.calls[0].context == 10


def test_a_copy_left_halfway_or_a_folder_without_a_run_id_isnt_a_run(tmp_path: Path) -> None:
    journals = _Journals(tmp_path)
    journals.kept(f".x-{NEW}.partial", _measured(10))
    journals.kept("notas", _measured(10))

    assert last_start_context(tmp_path, journals) is None
    assert journals.read == []
