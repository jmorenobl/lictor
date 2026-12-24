"""The start context the last run measured, read from the journals the checkout can reach (0.39.0).

`doctor` calls no model, so what a call starts with is only known from a run before: the ones of
the index, whose worktree holds the journal, and the ones kept in `.lictor/retired/`. A run's id
opens with its date, so the newest is the greatest. A journal that is damaged, unreadable or older
than the measure isn't an error: it measured nothing, and the one before is asked.
"""

from collections.abc import Callable, Sequence
from pathlib import Path

from lictor.application.run_files import RETIRED_DIR
from lictor.application.run_index import read_run_index
from lictor.domain.model import Event
from lictor.domain.rules import RUN_ID
from lictor.domain.start_context import StartContext, start_context

JOURNAL = "journal.jsonl"
# The events of one run in the journal at a path.
type JournalReader = Callable[[Path, str], Sequence[Event]]


def last_start_context(main_root: Path, read: JournalReader) -> StartContext | None:
    """The measure of the newest run that has one; None when none does."""
    for run_id, journal in sorted(_journals(main_root).items(), reverse=True):
        try:
            found = start_context(run_id, read(journal, run_id))
        except OSError:
            continue
        if found is not None:
            return found
    return None


def _journals(main_root: Path) -> dict[str, Path]:
    """Each run's journal by its id: its worktree's while it stands, or the kept copy."""
    lictor_dir = main_root / ".lictor"
    kept = {
        found[-1]: journal
        for journal in lictor_dir.glob(f"{RETIRED_DIR}/*/{JOURNAL}")
        if (found := RUN_ID.findall(journal.parent.name)) and not _partial(journal.parent)
    }
    worktrees = {
        run.run_id: Path(run.worktree) / ".lictor" / JOURNAL for run in read_run_index(main_root)
    }
    return {**kept, **{rid: path for rid, path in worktrees.items() if path.is_file()}}


def _partial(directory: Path) -> bool:
    """A copy a replacement left halfway: `.<name>.partial` or `.<name>.old`."""
    return directory.name.startswith(".")
