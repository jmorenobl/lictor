"""A command that writes the checkpoint closes it before letting go of the project (0.39.0).

`doctor` in the process of a finished run failed now and then: the run's connection was still open,
in a cycle with its graph, and the collector closed it while HEAD's controls ran. Closing the last
connection folds the WAL, which `IntegritySnapshot` rightly read as a change. Here the collector
runs right there: the snapshot is taken with it off, and nothing it closes may move a file.
"""

import gc
import time
from collections.abc import Callable, Iterator
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import empty_checkpoint
from langgraph.checkpoint.sqlite import SqliteSaver
from typer.testing import CliRunner

from lictor import cli
from lictor.application.integrity import IntegritySnapshot
from lictor.domain.budget import Budget
from lictor.orchestration import graph as graph_module
from lictor.orchestration.graph import checkpoint_state, writing_checkpoints

THREAD: RunnableConfig = {"configurable": {"thread_id": "r1", "checkpoint_ns": ""}}


@dataclass
class _Context:
    budget: Budget = field(default_factory=lambda: Budget(None, None))


@dataclass
class _Runtime:
    graph_context: _Context = field(default_factory=_Context)
    clock: Any = field(default_factory=lambda: SimpleNamespace(generate_run_id=lambda: "r1"))
    register_scenarios: Any = field(
        default_factory=lambda: SimpleNamespace(
            plan=lambda *_: SimpleNamespace(problems=[SimpleNamespace(message="no", kind="spec")])
        )
    )


class _Graph:
    """In a cycle with its saver, as LangGraph's: only the collector frees them."""

    def __init__(self, saver: SqliteSaver) -> None:
        self.saver = saver
        self.itself = self

    def write(self) -> None:
        checkpoint = empty_checkpoint()
        checkpoint["channel_values"] = {"run_id": "r1"}
        self.saver.put(THREAD, checkpoint, {}, {})


@pytest.fixture(autouse=True)
def _collector_only_when_asked(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(cli, "bootstrap_runtime", lambda *_args, **_kwargs: _Runtime())
    monkeypatch.setattr(cli, "create_graph", lambda _context, checkpointer: _Graph(checkpointer))
    gc.disable()
    yield
    gc.enable()


def _changed_by_the_collector(root: Path) -> list[str]:
    snapshot = IntegritySnapshot(root / ".lictor")
    gc.collect()
    snapshot.verify_and_restore()
    return snapshot.changes


def _ends(graph: _Graph) -> int:
    graph.write()
    return 0


def _is_interrupted(graph: _Graph) -> int:
    graph.write()
    raise KeyboardInterrupt


@pytest.mark.parametrize("run", [_ends, _is_interrupted])
def test_a_run_leaves_no_connection_for_the_collector_to_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, run: Callable[[_Graph], int]
) -> None:
    monkeypatch.setattr(cli, "_start_new_run", lambda _runtime, graph, *_: run(graph))

    with suppress(KeyboardInterrupt):
        cli._run_here(tmp_path, False)

    assert _changed_by_the_collector(tmp_path) == []
    # What the run wrote is still there.
    db_path = tmp_path / ".lictor" / "checkpoints.sqlite"
    assert checkpoint_state(db_path, "r1") == ("open", "")


def test_register_leaves_no_connection_for_the_collector_to_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def nothing_to_resume(graph: _Graph, _current_run: Path) -> None:
        graph.write()

    monkeypatch.setattr(cli, "_resumable_run", nothing_to_resume)
    monkeypatch.setattr(cli, "precondition_exit_code", lambda _problems: 10)

    result = CliRunner().invoke(cli.app, ["register", "U", "--cwd", str(tmp_path)])

    assert result.exit_code == 10, result.output
    assert _changed_by_the_collector(tmp_path) == []


def test_a_lock_nobody_releases_doesnt_hang_the_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Ctrl-C between taking the lock and its node leaves it held: the connection stays open."""
    monkeypatch.setattr(graph_module, "CLOSE_WAIT_S", 0.05)

    with writing_checkpoints(tmp_path / "checkpoints.sqlite") as saver:
        saver.lock.acquire()
        leaving = time.monotonic()

    assert time.monotonic() - leaving < 2
    assert saver.conn.execute("SELECT 1").fetchone() == (1,)
    saver.conn.close()
