"""A run tells what its controls don't see when it starts, and what it changed that none executed.

These were whole runs of `test_v0_16_0_start_contract.py` and `test_v0_36_0_suite.py`. What the
profile's survey sees is `test_lictor_survey.py`, the start contract's judgment
`test_blind_spots.py`, and what tells a change no control executed `test_unexecuted.py` and
`test_unexecuted_survey.py`; here the graph, with fakes, wires them: where the start's survey is
left, what `run.started` and `report.md` keep of it, and that a run asks only of the controls it
ran, never of a `check` control. The class keeps its end-to-end cell in repro
(`controls/unexecuted`): `report.md` lists what a real run changed that no control executed.
"""

import dataclasses
import json
from collections.abc import Collection
from pathlib import Path
from typing import Any

from lictor.adapters.agents.fake import FakeExecutor
from lictor.application.usecases.build_report import BuildReport
from lictor.application.usecases.preconditions import PreconditionsReport, PreconditionsRequest
from lictor.domain.blind_spots import BlindSpot, BlindSpots
from lictor.domain.controls import CommandControl
from lictor.domain.unexecuted import Unexecuted, UnexecutedChanges
from tests.integration.test_graph import GOOD_FILES, _run_to_the_end, _setup_test_environment

SEEN = "Código que usa el proyecto y que ningún control lee: examples/uso.py."
SUITE = CommandControl(id="suite", level="L2", run="suite-runner {out}", report="junit")


@dataclasses.dataclass
class _Survey:
    """The real preconditions, with a blind spot in what the start's survey found."""

    inner: Any
    requests: list[PreconditionsRequest] = dataclasses.field(default_factory=list)

    def execute(self, request: PreconditionsRequest) -> PreconditionsReport:
        self.requests.append(request)
        spots = BlindSpots(
            spots=(BlindSpot("sin_lector", ("examples/uso.py",), SEEN),), lines=(SEEN,)
        )
        return dataclasses.replace(self.inner.execute(request), blind_spots=spots)


def _started(root: Path) -> dict[str, Any]:
    journal = (root / ".lictor" / "journal.jsonl").read_text(encoding="utf-8").splitlines()
    [started] = [json.loads(e) for e in journal if '"lictor.run.started.v1"' in e]
    return dict(started["data"])


def test_a_new_run_records_what_its_controls_dont_see(tmp_path: Path) -> None:
    context = _setup_test_environment(tmp_path, FakeExecutor(files_to_write=GOOD_FILES))
    survey = _Survey(context.preconditions)
    context = dataclasses.replace(
        context, preconditions=survey, build_report=BuildReport(context.event_log)
    )

    assert _run_to_the_end(context, "run-contrato").get("exit_code") == 0

    [request] = survey.requests
    assert request.survey_dir == tmp_path / ".lictor" / "runs" / "run-contrato" / "start"
    recorded = _started(tmp_path)["blind_spots"]
    assert [s["kind"] for s in recorded["spots"]] == ["sin_lector"]
    report = (tmp_path / ".lictor" / "report.md").read_text(encoding="utf-8")
    section = report.split("## Lo que los controles no ven")[1].split("##")[0]
    assert "examples/uso.py" in section


@dataclasses.dataclass
class _Unexecuted:
    """What tells a change no control executed: it keeps what the run says it executed."""

    executed: list[tuple[str, ...]] = dataclasses.field(default_factory=list)

    def execute(
        self,
        _env: object,
        _commits: object,
        _evidence: object,
        _reports: object,
        ran: Collection[str],
    ) -> UnexecutedChanges:
        self.executed.append(tuple(ran))
        return UnexecutedChanges(files=(Unexecuted("tests/unit/test_lento.py", "sin_ejecutar"),))


def test_a_run_asks_what_its_controls_ran_never_a_check_control(tmp_path: Path) -> None:
    """H2 with `suite` (0.36.0): `unit` deselects a test by a mark; `suite` would run it, but
    only in `lictor check`, so the run tells it as never run."""
    context = _setup_test_environment(tmp_path, FakeExecutor(files_to_write=GOOD_FILES))
    finder = _Unexecuted()
    context = dataclasses.replace(
        context,
        unexecuted=finder,
        environment=context.check_red.environment,
        check_controls=(SUITE,),
    )

    assert _run_to_the_end(context, "run-suite").get("exit_code") == 0

    assert finder.executed == [("unit", "acceptance")]
    journal = (tmp_path / ".lictor" / "journal.jsonl").read_text(encoding="utf-8")
    [found] = [json.loads(e)["data"] for e in journal.splitlines() if "run.unexecuted" in e]
    assert {"path": "tests/unit/test_lento.py", "kind": "sin_ejecutar"} in found["files"]
