"""A work in several runs is compared with where it left the branch of `api.base` (H4, 0.20.0).

This was a whole run of `test_v0_20_0_base_and_unexecuted.py`. Where the base is is
`resolve_base` (`test_api_baseline.py`), and what HEAD already broke against it is
`CheckPreconditions` (`test_preconditions.py`); here the graph, with fakes, wires both: the
base every verification is compared with, and the start's breaks in `run.started`, told once.
The class keeps its end-to-end cell in repro (`controls/api`): a blocking `api` control of the
real profile fails an attempt that breaks the API, and its retry hears what broke.
"""

import dataclasses
import json
import subprocess
from pathlib import Path
from typing import Any

from lictor.adapters.agents.fake import FakeExecutor
from lictor.application.usecases.preconditions import PreconditionsReport, PreconditionsRequest
from lictor.application.usecases.verify_attempt import VerifyAttemptRequest
from lictor.domain.reports import ApiBreak, ApiComparison, ApiReport
from lictor.domain.results import VerifyResult
from tests.integration.test_graph import GOOD_FILES, _run_to_the_end, _setup_test_environment


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True)
    return done.stdout.strip()


@dataclasses.dataclass
class _StartBroken:
    """The real preconditions, with what HEAD already broke against the base at the start."""

    inner: Any
    base: str

    def execute(self, request: PreconditionsRequest) -> PreconditionsReport:
        broken = (ApiBreak("iva.extra.tasa", "param_removed", "pais"),)
        compared = ApiComparison(ApiReport(), self.base, broken)
        return dataclasses.replace(self.inner.execute(request), api_start=compared)


@dataclasses.dataclass
class _Bases:
    """Every verification's base of the API, as the graph hands it."""

    inner: Any
    seen: list[str | None] = dataclasses.field(default_factory=list)

    def execute(self, request: VerifyAttemptRequest) -> VerifyResult:
        self.seen.append(request.api_base)
        result: VerifyResult = self.inner.execute(request)
        return result


def test_a_second_run_of_a_work_is_compared_where_the_work_left_its_branch(tmp_path: Path) -> None:
    context = _setup_test_environment(tmp_path, FakeExecutor(files_to_write=GOOD_FILES))
    integrated = _git(tmp_path, "rev-parse", "--abbrev-ref", "HEAD")
    fork = _git(tmp_path, "rev-parse", "HEAD")
    # A first run of the work, already in its branch, moved it past the fork.
    _git(tmp_path, "checkout", "-q", "-b", "trabajo")
    (tmp_path / "notas.txt").write_text("primera pasada\n", encoding="utf-8")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "feat: primera pasada")
    bases = _Bases(context.verify_attempt)
    context = dataclasses.replace(
        context,
        api_base_ref=integrated,
        preconditions=_StartBroken(context.preconditions, fork),
        verify_attempt=bases,
    )

    final = _run_to_the_end(context, "run-base")

    assert final.get("exit_code") == 0, final.get("exit_reason")
    assert final["api_base"] == fork
    assert bases.seen
    assert set(bases.seen) == {fork}
    journal = (tmp_path / ".lictor" / "journal.jsonl").read_text(encoding="utf-8").splitlines()
    [started] = [json.loads(line)["data"] for line in journal if '"lictor.run.started.v1"' in line]
    assert started["api_start"] == {"base": fork, "broken": ["iva.extra.tasa"]}
