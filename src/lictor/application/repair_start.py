"""What a call that repairs an attempt starts from: the attempt's tree, or HEAD and why.

Shared by the driver's retry (0.33.0) and the implementer's (0.39.0): ADR-0025, point 7 and its
amendment.
"""

from dataclasses import dataclass

from lictor.application.ports import Vcs
from lictor.domain.driver_repair import GONE, MOVED, UNCHANGED, HeadReason, RepairBase

# The loose commit a repair's copy is exported from. It moves no branch and not HEAD; the
# export points its private ref (`refs/worktree/lictor/verified`) at it, as every export does.
REPAIR_COMMIT_MESSAGE = "lictor: intento anterior"


@dataclass(frozen=True)
class RepairStart:
    """What a call really starts from: its base, and the commit its copy is exported from."""

    base: RepairBase
    rev: str = "HEAD"
    # Why the attempt it was asked to repair couldn't be used; None: it was, or none was asked.
    lost: HeadReason | None = None

    def started_data(self, attempts: int) -> dict[str, object]:
        """What `agent.started` says of it: `attempts` spent so far, the last the one repaired."""
        return {
            "repairs": attempts if self.base.tree is not None else None,
            "from": self.base.tree or "HEAD",
        }

    def finished_data(self) -> dict[str, object]:
        """What `agent.finished` adds: why the attempt to repair couldn't be used, if so."""
        return {"head_reason": self.lost} if self.lost is not None else {}


def start_of(vcs: Vcs, wanted: RepairBase) -> RepairStart:
    """Start from the attempt's tree, through a loose commit that moves no branch and not HEAD.

    From HEAD if there is no tree, if git no longer has the whole of it (a `gc` may prune what
    only the state names), if HEAD isn't the one its base says it was made over (the copy would
    undo what came after), or if it is HEAD's own.
    """
    if wanted.tree is None:
        return RepairStart(wanted)
    if not vcs.has_tree(wanted.tree):
        return RepairStart(RepairBase(reason=GONE), lost=GONE)
    head = vcs.get_tree("HEAD")
    if wanted.head not in (None, head):
        return RepairStart(RepairBase(reason=MOVED), lost=MOVED)
    if head == wanted.tree:
        return RepairStart(RepairBase(reason=UNCHANGED), lost=UNCHANGED)
    return RepairStart(wanted, vcs.commit_tree(wanted.tree, REPAIR_COMMIT_MESSAGE).sha)
