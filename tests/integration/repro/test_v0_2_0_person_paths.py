"""0.2.0: a scenario that only a person can fulfil stops the run, it isn't a quarantine.

A scenario that needs a path the agent may never change, as `pyproject.toml` for a new dependency
or `.github/` for a pipeline, spent every attempt at `L0-rutas` and ended in quarantine with exit
30, which reads as «the agent couldn't». The prompt now says which paths are off limits and that
the change, if it is truly needed, must be made anyway so a person sees it; an agent that makes it
again after being told it was discarded has confirmed it. Then the run stops with exit 10, naming
the path, without spending the attempts left.

This case runs it end to end. The variants (a path the profile forbids anywhere, slips on each
attempt, the prompts, the sealed driver that never counts) are tests of the graph with fakes in
`tests/integration/test_graph_person_paths.py`, and the decision is a table in `test_rules.py`.
"""

import pytest

from lictor.domain.model import AgentTask
from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
    Agent,
    Outcome,
    events_of,
    git,
    good_impl,
    green_ids,
    quarantined,
    run_lictor,
    write,
)

DEPENDENCY = '\n[dependency-groups]\nextra = ["requests"]\n'


def _needs(path: str, content: str) -> Agent:
    """An agent that implements IVA-001 and, on every attempt, also changes `path`."""

    def impl(task: AgentTask, scenario_id: str, attempt: int) -> None:
        good_impl(task, scenario_id, attempt)
        if scenario_id == "IVA-001":
            target = task.cwd / path
            before = target.read_text(encoding="utf-8") if target.is_file() else ""
            write(task.cwd, path, before + content)

    return Agent(impl=impl)


@pytest.mark.mechanism("lifecycle/person-paths", pr=True)
def test_the_same_forbidden_path_twice_stops_the_run_with_10(make_project: ProjectFactory) -> None:
    root = make_project()
    agent = _needs("pyproject.toml", DEPENDENCY)
    head = git(root, "rev-parse", "HEAD")

    assert run_lictor(root, agent) == Outcome(10)

    assert agent.calls == ["driver", "IVA-001", "IVA-001"], "no gasta el tercer intento"
    assert quarantined(root) == []
    assert green_ids(root) == []
    (finished,) = events_of(root, "run.finished")
    reason = finished["data"]["reason"]
    assert "IVA-001 necesita cambiar pyproject.toml, que solo puede tocar una persona" in reason
    report = (root / ".lictor" / "report.md").read_text(encoding="utf-8")
    assert "solo puede tocar una persona" in report
    assert git(root, "rev-parse", "HEAD") != head, "el driver sellado sí queda"
    assert "requests" not in (root / "pyproject.toml").read_text(encoding="utf-8")
