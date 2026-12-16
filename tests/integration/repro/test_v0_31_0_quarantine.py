"""S70 and S71 of 0.31.0: a quarantine the code already meets, and a fix the profile knows.

S70: IVA-001 runs out of attempts; IVA-002's code also meets it (the good code of a scenario keeps
the earlier ones'), so the passing verification of IVA-002 turns it green as a collateral, with
the same guarantees as a pending one, and the run exits 0. The same way after a refactor: when the
code IVA-002's refactor leaves meets IVA-001, its verification turns IVA-001 green. Both are
the graph's, with fakes:
`test_a_quarantine_a_later_greens_tree_makes_pass_leaves_it_and_the_run_exits_0`
(`test_graph.py`) and `test_a_quarantine_a_later_refactors_code_meets_leaves_it_as_a_collateral`
(`test_graph_collateral.py`); the report's lines are `test_build_report.py`'s.

S71: the agent leaves the code right but unformatted. The first blocking control to fail is
`format`, which has an `agent_fix`: Lictor runs it once in a clean clone, takes the fixed tree
because it only rewrote the file the attempt changed, verifies it whole, and the attempt is green
at once, its commit saying `Lictor-Fixed: format`.
"""

import pytest

from lictor.domain.model import AgentTask
from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
    GOOD_BY_SCENARIO,
    GOOD_LINES,
    MODULE_PATH,
    Agent,
    Outcome,
    all_controls,
    events_of,
    false_greens,
    git,
    good_impl,
    green_commits,
    run_lictor,
    write,
)

# Right, but not as the formatter leaves it; the default rules of the linter don't mind.
_UNFORMATTED = GOOD_BY_SCENARIO["IVA-001"].replace(
    GOOD_LINES["IVA-001"], "return round(importe*1.21,  2)"
)


@all_controls
@pytest.mark.mechanism("controls/profile-fix", pr=True)
def test_an_attempt_that_only_misses_the_format_is_fixed_once_and_green(
    make_project: ProjectFactory,
) -> None:
    root = make_project()

    def impl(task: AgentTask, scenario_id: str, attempt: int) -> None:
        if scenario_id == "IVA-001":
            write(task.cwd, MODULE_PATH, _UNFORMATTED)
        else:
            good_impl(task, scenario_id, attempt)

    agent = Agent(impl=impl)
    outcome = run_lictor(root, agent)

    assert outcome == Outcome(0)
    assert agent.calls.count("IVA-001") == 1, "el arreglo salva el intento, sin otro"
    own = dict((sid, sha) for sha, sid in green_commits(root))["IVA-001"]
    trailers = git(root, "log", "-1", "--format=%(trailers:key=Lictor-Fixed,valueonly)", own)
    assert trailers.strip() == "format"
    # What the branch holds is what the formatter leaves, and that is what was verified.
    committed = git(root, "show", f"{own}:{MODULE_PATH}")
    assert GOOD_LINES["IVA-001"] in committed
    (verified,) = [
        e["data"]
        for e in events_of(root, "verify.finished")
        if e["scenarioid"] == "IVA-001" and e["data"].get("ok")
    ]
    assert verified["fixed"]["files"] == [MODULE_PATH]
    assert verified["fixed"]["first_failed_at"] == "format"
    assert false_greens(root) == []
