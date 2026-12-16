"""0.19.0 (ADR-0017, F80): the public API is compared with the commit the run started from.

With the real profile and `uv`: the `api` control measures each verification against the run's
base, measured once in a clean clone of it; in `measure` a green that breaks it passes with a
warning and a section of `report.md`, in `block` the attempt fails naming what broke, what the
person accepts in `api.accepted` doesn't, and a refactor that breaks what its green didn't is
discarded at `L0-regresión`.

Only what the base had counts: the template's `iva.hello`, which the driver's stubs replace, and a
module `iva.extra` committed before the run. What the run itself creates (`iva.general`) is new.

Lowered: the variants of the PR cell are `VerifyAttempt`'s with the API's base
(`test_api_baseline.py`: in `measure` a green passes, what `api.accepted` names doesn't block, a
refactor that breaks what its green didn't is discarded), the domain's (`test_api.py`) and the
report's section (`test_build_report.py`); what breaks between two real trees is
`test_lictor_api.py`.
"""

from pathlib import Path

import pytest

from lictor.application.ports import AgentTask
from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
    Agent,
    Outcome,
    events_of,
    false_greens,
    git,
    good_impl,
    green_ids,
    run_lictor,
    write,
)

ALL = ["IVA-001", "IVA-002", "IVA-003"]
EXTRA_PATH = "src/iva/extra.py"
EXTRA = 'def tasa(importe: float, pais: str = "ES") -> float:\n    return importe\n'
# The same function without its second parameter: a call that named `pais` no longer works.
BROKEN = "def tasa(importe: float) -> float:\n    return importe\n"
# The driver's stubs replace the template's `hello`: that break is the driver's, and accepted here.
DRIVER_BREAK = "iva.hello"


def _project(make_project: ProjectFactory, **config: object) -> Path:
    root = make_project(config_changes=config or None)
    write(root, EXTRA_PATH, EXTRA)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "feat: tasa por país")
    return root


def _breaking(task: AgentTask, scenario_id: str, attempt: int) -> None:
    good_impl(task, scenario_id)
    if attempt == 1:
        write(task.cwd, EXTRA_PATH, BROKEN)


def _api_records(root: Path) -> list[dict[str, object]]:
    return [
        e["data"]["controls"]["api"]
        for e in events_of(root, "verify.finished")
        if "api" in (e["data"].get("controls") or {})
    ]


def _broken(record: dict[str, object], key: str = "broken") -> set[tuple[str, str]]:
    api = record["api"]
    assert isinstance(api, dict)
    return {(b["name"], b["change"]) for b in api[key]}


@pytest.mark.mechanism("controls/api", pr=True)
def test_a_blocking_api_control_fails_the_attempt_and_the_retry_hears_what_broke(
    make_project: ProjectFactory,
) -> None:
    root = _project(
        make_project,
        controls=[{"id": "api", "mode": "block"}],
        api={"accepted": [DRIVER_BREAK]},
    )
    agent = Agent(impl=_breaking)

    assert run_lictor(root, agent) == Outcome(0)

    assert green_ids(root) == ALL
    failed = [e for e in events_of(root, "verify.finished") if not e["data"]["ok"]]
    assert [(e["scenarioid"], e["data"]["failed_at"]) for e in failed] == [
        (sid, "api") for sid in ALL
    ]
    retry = agent.prompts["IVA-001"][1]
    assert "`iva.extra.tasa`: pierde el parámetro pais" in retry
    assert "LICTOR: SPEC_CONFLICT" in retry
    assert "No quites ni cambies de forma incompatible la API pública" in retry
    assert _broken(_api_records(root)[-1], "accepted") == {(DRIVER_BREAK, "removed")}
    assert false_greens(root) == []
