"""Whether a run can go on: one decision for `run`, `run --new`, `retire` and `status` (0.26.0).

Before 0.26.0 each command decided it its own way and sent the person to another: `run --new`
called a branch "not of a run that can be resumed" without looking, `retire` called every open
checkpoint resumable, and the resume itself refused it for a configuration that had changed. Here
the guard a resume runs (`resume_refusal`) is the one every command asks, through `resumption`.

What the guard reads is the run's own: its worktree's configuration, its checkpoint and its
repository, never the person's checkout.
"""

from contextlib import closing
from pathlib import Path
from typing import Any

from langchain_core.runnables import RunnableConfig

from lictor.application.anchor import observe_anchor
from lictor.application.run_index import RunEntry
from lictor.application.spec_history import ASSERTED_TRAILER
from lictor.application.usecases.assert_scenarios import PROOF_TRAILER
from lictor.bootstrap import BootstrapResult, bootstrap_runtime
from lictor.domain.assertion import AssertionDecision, awaited
from lictor.domain.errors import LictorError
from lictor.domain.excluded import TO_ASSERT, excluded_for
from lictor.domain.rules import (
    CheckpointNames,
    HeadCommit,
    anchor_from_older_version,
    anchor_problems,
    baseline_head_accepted,
)
from lictor.domain.run_standing import (
    ResumeRefusal,
    Resumption,
    WorktreeFacts,
    run_standing,
)
from lictor.orchestration.graph import create_graph, read_only_sqlite_saver

_OLDER_VERSION = (
    "esta ejecución la empezó una versión anterior de Lictor, que anclaba el repositorio de otra "
    "forma, y no se puede reanudar con esta"
)
_CONTROL_FILES = (
    "cambiaron los ficheros de control de .git (config, hooks o info) a mitad de ejecución, y no "
    "se ha ejecutado git con ellos"
)
_CONFIGURATION = (
    "la configuración cambió a mitad de ejecución: lictor.json, el perfil o los ficheros del "
    "perfil (que cambian también al subir de versión de Lictor)"
)
_SEAL = "la especificación o el driver cambiaron a mitad de ejecución"


def read_only_state(project_root: Path, run_id: str, runtime: BootstrapResult | None = None) -> Any:
    """Read a run's checkpoint without writing it: a run in progress guards it (F13)."""
    saver = read_only_sqlite_saver(project_root / ".lictor" / "checkpoints.sqlite")
    if saver is None:
        return None
    with closing(saver.conn):
        context = (runtime or bootstrap_runtime(project_root)).graph_context
        graph = create_graph(context, checkpointer=saver)
        chk_config: RunnableConfig = {"configurable": {"thread_id": run_id}}
        return graph.get_state(config=chk_config)


def current_run_id(worktree: Path) -> str | None:
    """The run `current_run` names in a worktree, or None when it names none."""
    try:
        return (worktree / ".lictor" / "current_run").read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def resumption(run: RunEntry, facts: WorktreeFacts) -> Resumption:
    """Whether a run of the checkout's index can go on, as its resume would decide.

    Only an open checkpoint is guarded: one that never started has nothing to compare, and the
    other standings say for themselves why they can't go on. A run another process holds is in
    progress, and what it leaves meanwhile isn't a change under it. A configuration that no
    longer loads, as after a new version of Lictor, can't be resumed either.
    """
    standing = run_standing(facts)
    if standing != "goes_on" or facts.held:
        return Resumption(standing, held=facts.held)
    worktree = Path(run.worktree)
    try:
        runtime = bootstrap_runtime(worktree)
        snapshot = read_only_state(worktree, current_run_id(worktree) or run.run_id, runtime)
    except LictorError as err:
        cause = f"su configuración ya no carga ({str(err).rstrip('.')})"
        return Resumption(standing, ResumeRefusal(cause, "start_over"))
    if snapshot is None or not snapshot.values:
        return Resumption(standing)
    pending = snapshot.next[0] if snapshot.next else None
    return Resumption(
        standing,
        resume_refusal(runtime, worktree, snapshot.values, pending),
        awaiting=awaited(snapshot.next, snapshot.values),
    )


def resume_refusal(
    runtime: BootstrapResult, resolved_cwd: Path, values: Any, pending_node: str | None = None
) -> ResumeRefusal | None:
    """Say why this run can't go on. Control files come first: they are read without git."""
    refusal = _control_files_refusal(runtime, values.get("anchor") or {})
    if refusal is not None:
        return refusal

    saved_cfg_hash = values.get("config_hash")
    if saved_cfg_hash and runtime.config_hash != saved_cfg_hash:
        return ResumeRefusal(_CONFIGURATION, "undo_or_start_over")

    problems = _anchor_problems(runtime, resolved_cwd, values, pending_node)
    if problems:
        return ResumeRefusal("; ".join(problems), "undo_or_start_over")

    if values.get("seal_ok") and not runtime.spec_source.verify_seal(
        resolved_cwd, runtime.graph_context.paths_driver
    ):
        return ResumeRefusal(_SEAL, "undo_or_start_over")

    changed = runtime.vcs.status()
    if changed:
        return ResumeRefusal(
            f"hay cambios sin confirmar: {', '.join(changed)}", "commit_or_discard"
        )
    return None


def _control_files_refusal(
    runtime: BootstrapResult, anchor: dict[str, str]
) -> ResumeRefusal | None:
    """Compare the control files, read without git, with what the anchor recorded."""
    if anchor_from_older_version(anchor):
        return ResumeRefusal(_OLDER_VERSION, "start_over")
    if anchor.get("repo") and runtime.vcs.fingerprint() != anchor["repo"]:
        return ResumeRefusal(_CONTROL_FILES, "undo_or_start_over")
    return None


def _anchor_problems(
    runtime: BootstrapResult, resolved_cwd: Path, values: Any, pending_node: str | None
) -> list[str]:
    """Compare the repository with the run's record, allowing what a crash can leave behind."""
    anchor = values.get("anchor") or {}
    observed = observe_anchor(runtime.vcs, resolved_cwd)
    accepted = {anchor.get("head")}
    # A red check registers greens with an empty commit; repeating it tests them all again. The
    # probe at the end and the assertion register theirs the same way (0.33.0).
    if (
        anchor.get("head")
        and observed["head"] != anchor["head"]
        and baseline_head_accepted(
            pending_node=pending_node,
            head=_head_commit(runtime),
            anchored_head=anchor["head"],
            anchored_tree=runtime.vcs.get_tree(anchor["head"]),
            names=_checkpoint_names(values),
        )
    ):
        accepted.add(observed["head"])
    verified = (values.get("last_verify") or {}).get("candidate")
    if verified:
        accepted.add(verified["sha"])
    # A driver commits inside its node: the checkpoint only knows the tree it was built from.
    tree = values.get("attempt_tree")
    if tree and not values.get("seal_ok") and runtime.vcs.get_tree("HEAD") == tree:
        accepted.add(observed["head"])
    return anchor_problems(anchor, observed, {sha for sha in accepted if sha})


def _head_commit(runtime: BootstrapResult) -> HeadCommit:
    """HEAD as the guard reads it: its parent, its tree and the trailers of a registration."""
    vcs = runtime.vcs
    return HeadCommit(
        parent=vcs.parent_of("HEAD"),
        tree=vcs.get_tree("HEAD"),
        scenarios=vcs.get_trailers("Scenario", "HEAD"),
        proof=vcs.get_trailers(PROOF_TRAILER, "HEAD"),
        asserted_by=vcs.get_trailers(ASSERTED_TRAILER, "HEAD"),
    )


def _checkpoint_names(values: Any) -> CheckpointNames:
    """What the checkpoint lets the pending node's empty commit name."""
    decision = AssertionDecision.of(values.get("assertion_decision"))
    return CheckpointNames(
        to_assert=excluded_for(values.get("excluded"), TO_ASSERT),
        asserted=decision.asserted if decision is not None else (),
    )
