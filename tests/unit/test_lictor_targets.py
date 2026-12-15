"""The plugin that runs only the tests of the scenarios a run of the red check judges."""

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from defusedxml import ElementTree

from lictor.adapters.config.profiles.python_uv import lictor_targets


def _item(nodeid: str = "tests/x.py::test_x", *tags: str) -> SimpleNamespace:
    return SimpleNamespace(
        nodeid=nodeid, iter_markers=lambda: [SimpleNamespace(name=t) for t in tags]
    )


def _config(deselected: list[Any], prefix: str | None = None) -> SimpleNamespace:
    def told(items: list[Any]) -> None:
        deselected.extend(items)

    return SimpleNamespace(
        hook=SimpleNamespace(pytest_deselected=told), option=SimpleNamespace(junitprefix=prefix)
    )


def _by_id(sid: str, classname: str, name: str) -> dict[str, str]:
    return {"id": sid, "classname": classname, "name": name}


@pytest.mark.parametrize(
    ("nodeid", "prefix", "identity"),
    [
        (
            "tests/acceptance/test_iva.py::test_iva_001",
            None,
            ("tests.acceptance.test_iva", "test_iva_001"),
        ),
        ("tests/a/test_b.py::TestC::test_d[x-1]", None, ("tests.a.test_b.TestC", "test_d[x-1]")),
        ("tests/a/test_b.py::test_d", "pre", ("pre.tests.a.test_b", "test_d")),
    ],
)
def test_the_identity_is_what_pytests_junit_report_writes(
    nodeid: str, prefix: str | None, identity: tuple[str, str]
) -> None:
    assert lictor_targets.junit_identity(nodeid, prefix) == identity


_PROJECT = {
    "tests/a/test_b.py": (
        "import pytest\n\n"
        "class TestC:\n"
        "    @pytest.mark.parametrize('v', ['x-1', 2])\n"
        "    def test_d(self, v):\n"
        "        pass\n\n"
        "    class TestE:\n"
        "        def test_f(self):\n"
        "            pass\n\n"
        "def test_g():\n"
        "    assert False\n"
    ),
    "pytest.ini": "[pytest]\n",
    "conftest.py": (
        "def pytest_collection_modifyitems(items):\n"
        "    with open('nodeids.txt', 'w') as out:\n"
        "        out.writelines(item.nodeid + '\\n' for item in items)\n"
    ),
}


@pytest.mark.parametrize("prefix", [None, "pre"])
def test_the_identity_is_what_a_real_pytest_run_writes(tmp_path: Path, prefix: str | None) -> None:
    for name, text in _PROJECT.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8")
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-c", "pytest.ini"]
    command += ["--rootdir", str(tmp_path), "--junitxml", "report.xml"]
    command += [f"--junit-prefix={prefix}"] if prefix else []
    ran = subprocess.run(command, cwd=tmp_path, capture_output=True, timeout=60, check=False)

    assert ran.returncode == 1, ran.stdout
    nodeids = (tmp_path / "nodeids.txt").read_text(encoding="utf-8").split()
    cases = ElementTree.parse(tmp_path / "report.xml").iter("testcase")
    written = sorted((case.get("classname", ""), case.get("name", "")) for case in cases)
    assert len(nodeids) == 4
    assert sorted(lictor_targets.junit_identity(n, prefix) for n in nodeids) == written


def test_it_keeps_each_test_by_the_identity_the_red_reported_without_any_mark(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """encina, 0.36.0: `pytest_bdd_apply_tag` returning True leaves no marks at all."""
    monkeypatch.setattr(
        lictor_targets,
        "TARGETS",
        [_by_id("CTA-004", "tests.acceptance.test_cuenta", "test_cta_004")],
    )
    wanted = _item("tests/acceptance/test_cuenta.py::test_cta_004")
    other = _item("tests/acceptance/test_cuenta.py::test_cta_001")
    items: list[Any] = [other, wanted]
    deselected: list[Any] = []

    lictor_targets.pytest_collection_modifyitems(_config(deselected), items)

    assert (items, deselected) == ([wanted], [other])


def test_an_identity_not_found_falls_back_to_the_marks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        lictor_targets, "TARGETS", [_by_id("ENR-005", "tests.otro", "test_enr_005")]
    )
    marked, other = _item("tests/x.py::test_a", "ENR-005"), _item("tests/x.py::test_b")
    items: list[Any] = [marked, other]

    lictor_targets.pytest_collection_modifyitems(_config([]), items)

    assert items == [marked]


def test_it_keeps_only_the_tests_of_the_scenarios_told(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lictor_targets, "TARGETS", [{"id": "ENR-005"}, {"id": "ENR-007"}])
    first = _item("t.py::a", "ENR-005", "lento")
    other, second = _item("t.py::b", "ENR-001"), _item("t.py::c", "ENR-007")
    items: list[Any] = [first, other, second]
    deselected: list[Any] = []

    lictor_targets.pytest_collection_modifyitems(_config(deselected), items)

    assert (items, deselected) == ([first, second], [other])


@pytest.mark.parametrize(
    "tags",
    [
        [(), ("x",)],  # the tags don't reach the marks
        [("ENR-005",), ("ENR-001",)],  # one scenario told has no test: deselecting would lose it
    ],
)
def test_unless_each_scenario_keeps_a_test_everything_runs(
    monkeypatch: pytest.MonkeyPatch, tags: list[tuple[str, ...]]
) -> None:
    monkeypatch.setattr(
        lictor_targets,
        "TARGETS",
        [_by_id("ENR-005", "t", "test_enr_005"), _by_id("ENR-007", "t", "test_enr_007")],
    )
    items: list[Any] = [_item(f"t.py::n{i}", *t) for i, t in enumerate(tags)]
    deselected: list[Any] = []

    lictor_targets.pytest_collection_modifyitems(_config(deselected), items)

    assert (len(items), deselected) == (2, [])


def test_without_its_variable_it_does_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lictor_targets, "TARGETS", None)
    items: list[Any] = [_item("t.py::a", "ENR-001")]

    lictor_targets.pytest_collection_modifyitems(_config([]), items)

    assert len(items) == 1


def test_it_reads_the_scenarios_from_its_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        lictor_targets.VARIABLE, '[{"id": "ENR-005", "classname": "t", "name": "n"}, "ENR-007"]'
    )
    assert lictor_targets._from_environment() == [
        {"id": "ENR-005", "classname": "t", "name": "n"},
        {"id": "ENR-007"},
    ]
    monkeypatch.delenv(lictor_targets.VARIABLE)
    assert lictor_targets._from_environment() is None
