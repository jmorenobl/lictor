"""A collateral green is in git as any green, and a quarantine a later tree meets leaves it.

These were end-to-end runs: `test_phase5_oracle_cycle.py`'s d17 (a new run registers the
collateral in its baseline), `test_phase4_pending.py`'s (a new run after a collateral needs no
trailer by hand) and `test_v0_31_0_quarantine.py`'s T3 (a quarantine a later refactor's code
meets, S70). The rules are `collateral_candidates` and `collateral_greens` (`test_rules.py`), the
commits `CommitGreen` and `CommitRefactor`, and what git says `SpecHistory`; here the graph, with
fakes and a real git, wires them. The same way out through an implementation is the graph's
`test_a_quarantine_a_later_greens_tree_makes_pass_leaves_it_and_the_run_exits_0`. The class keeps
its end-to-end cell in repro (`oracle/collateral-green`): a real run's collateral skips the agent.
"""

import json
from pathlib import Path
from typing import Any

from lictor.adapters.agents.fake import FakeExecutor
from lictor.adapters.spec.gherkin_source import GherkinSource
from lictor.application.spec_history import SpecHistory
from tests.integration.test_graph import (
    _ALL_THREE,
    _DRIVER_OF_THREE,
    DRIVER_TEST_CODE,
    _a_person_adds_iva_003,
    _run_to_the_end,
    _with_refactor,
    _with_structure,
)

BOTH = "# IVA-001: OK\n# IVA-002: OK\n"


def _greens(root: Path) -> list[dict[str, Any]]:
    journal = (root / ".lictor" / "journal.jsonl").read_text(encoding="utf-8").splitlines()
    events = [json.loads(line) for line in journal if line]
    return [e for e in events if e["type"] == "lictor.scenario.green.v1"]


def test_d17_a_new_run_finds_a_collateral_green_in_git(tmp_path: Path) -> None:
    """d17 of phase 5 and phase 4's way out: IVA-001's code meets IVA-002, which turns green with
    no call; the next run, with IVA-003 new and the seal gone, finds IVA-002 green in git with no
    trailer written by hand, and its fresh driver's red check takes it as a green."""
    files = {
        "driver": {"tests/acceptance/test_iva.py": DRIVER_TEST_CODE},
        "IVA-001": {"src/iva.py": BOTH},
        "IVA-003": {"src/iva.py": _ALL_THREE},
    }
    executor = FakeExecutor(mode="good", files_to_write=files)
    context = _with_structure(tmp_path, {}, executor)
    first = _run_to_the_end(context, "20261216-110000-0001")
    assert (first["exit_code"], executor.calls) == (0, ["driver", "IVA-001"]), first
    _a_person_adds_iva_003(tmp_path, DRIVER_TEST_CODE)
    executor.files_to_write["driver"] = {"tests/acceptance/test_iva.py": _DRIVER_OF_THREE}

    second = _run_to_the_end(context, "20261216-110000-0002")

    assert second["exit_code"] == 0, second.get("exit_reason")
    assert executor.calls == ["driver", "IVA-001", "driver", "IVA-003"]
    assert second["status"] == {"IVA-001": "green", "IVA-002": "green", "IVA-003": "green"}
    history = SpecHistory(context.vcs, GherkinSource())
    assert "IVA-002" in history.records()


def test_a_quarantine_a_later_refactors_code_meets_leaves_it_as_a_collateral(
    tmp_path: Path,
) -> None:
    """T3 of the code review of S70: the same way out as through an implementation, through
    `verify_refactor` and `commit_refactor`. IVA-002's green leaves a dead module, its refactor
    takes it out and writes the code that meets IVA-001 too."""
    executor = FakeExecutor(
        mode="good",
        scenario_modes={"IVA-001": "fail"},
        files_to_write={
            "driver": {"tests/acceptance/test_iva.py": DRIVER_TEST_CODE},
            "fail": {"src/iva.py": "# sin terminar\n"},
            "IVA-002": {"src/iva.py": "# IVA-002: OK\n", "src/vacio.py": ""},
            "refactor:IVA-002": {"src/iva.py": BOTH},
        },
        files_to_delete={"refactor:IVA-002": ["src/vacio.py"]},
    )
    context = _with_refactor(_with_structure(tmp_path, {}, executor))

    final = _run_to_the_end(context, "20261216-110000-0003")

    assert final["exit_code"] == 0, final.get("exit_reason")
    assert final["status"] == {"IVA-001": "green", "IVA-002": "green"}
    [released] = [e["data"] for e in _greens(tmp_path) if e["scenarioid"] == "IVA-001"]
    assert released["collateral"] is True
    assert released["quarantined"] == "intentos agotados"
    origin = released["origin"]
    assert (origin["kind"], origin["scenario"]) == ("refactor", "IVA-002")
    assert context.vcs.get_trailers("Lictor-Collateral", released["commit"]) != []
