"""A person's test that waits, with the reporters of `generic`: `gotestsum` and `node --test`.

ADR-0026 reads the mark `lictor: espera a <ID>` from the JUnit of a skipped case, and `generic`'s
recipe offers the pattern to Go and Node only if their reporters keep it. This is the adapter's
contract, without a run (docs/internals/repro.md): each tool runs the rule test `generic.skill.md`
shows (`tests/fixtures/person_marks/`) on a toy project, and Lictor's own reader and functions read
its report.

- Without the scenario in `LICTOR_DUE`, the case skips and `read_mark` reads `Waits(<ID>)`.
- With it due, the rule passes on code that keeps it, and fails without a mark on code that
  breaks it; the rule reaches what `condense_error` writes for the retry. `gotestsum` writes
  `message="Failed"` and the rule in the failure's text, so the rule goes in the first line of
  `t.Errorf`, which Lictor keeps from the details (P5 of 0.37.0, finding 6).
- Without the variable, as in the project's CI, the rule runs.
- In Node, a test inside `describe('<path>')` is named by that path from Node 24.21 and 26.8 on
  (nodejs/node#60220); before them, and on 25, its class name is `test` with or without one, and
  two files with a case of the same name would be the same case for Lictor. Each case expects
  what the `node` on the PATH gives, as the skill tells it.

Without the tools, each case skips locally and fails with `LICTOR_REQUIRE_TOOLCHAINS=1`, as in the
CI's job of the toolchains, which pins a Node of each line that names the `describe`; there a Node
that doesn't fails each Node case, instead of passing by `test`. The gates job
and the self-verification collect it too: without `gotestsum` the Go cases skip, and the Node ones
run on the runner's default Node (22 on ubuntu-24.04), which gives `test`.
"""

import os
import re
import subprocess
from pathlib import Path

import pytest

from lictor.adapters.readers.junit import JUnitReader
from lictor.domain.model import TestCaseResult
from lictor.domain.person_tests import DUE_VARIABLE, Waits, read_mark
from lictor.domain.reports import JUnitReport
from lictor.domain.rules import condense_error
from tests.integration.repro.harness import write
from tests.integration.repro.toolchains import require_tools

pytestmark = pytest.mark.toolchain

SCENARIO = "PED-001"
RULE = "Regla: el dominio no importa los adaptadores"

# The rule tests `generic.skill.md` shows, byte for byte (`tests/unit/test_skill_examples.py`). The
# Go one reads the code with `go/parser` and doesn't import the package it judges, which wouldn't
# compile before its scenario and would fail, not skip; the Node one is inside a `describe` named
# after its file.
RULES = Path(__file__).resolve().parents[1] / "fixtures" / "person_marks" / "reglas"
GO_RULE_TEST = (RULES / "capas_test.go").read_text(encoding="utf-8")
NODE_RULE_TEST = (RULES / "capas.test.mjs").read_text(encoding="utf-8")

GO_CLEAN = "package dominio\n\n// Total de un pedido.\nfunc Total(n int) int { return n }\n"
GO_BROKEN = 'package dominio\n\nimport _ "example.com/pedidos/adaptadores"\n'
NODE_CLEAN = "export const total = (lineas) => lineas.length;\n"
NODE_BROKEN = "import { guarda } from '../adaptadores/db.mjs';\n\nexport const total = guarda;\n"


def _env(due: str | None) -> dict[str, str]:
    env = {name: value for name, value in os.environ.items() if name != DUE_VARIABLE}
    if due is not None:
        env[DUE_VARIABLE] = due
    return env


def _cases(report: Path) -> tuple[TestCaseResult, ...]:
    read = JUnitReader().read(report)
    assert isinstance(read, JUnitReport), read
    return read.cases


def _go_project(root: Path, domain: str) -> Path:
    require_tools("go", "gotestsum")
    write(root, "go.mod", "module example.com/pedidos\n\ngo 1.22\n")
    write(root, "adaptadores/db.go", "package adaptadores\n")
    write(root, "dominio/pedido.go", domain)
    write(root, "reglas/capas_test.go", GO_RULE_TEST)
    return root


def _go(root: Path, due: str | None) -> tuple[TestCaseResult, ...]:
    report = root / "reglas.xml"
    env = _env(due) | {"GOTOOLCHAIN": "local", "GOFLAGS": "-mod=mod"}
    subprocess.run(
        ["gotestsum", "--junitfile", str(report), "--", "-count=1", "./reglas/..."],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    # gotestsum names the package as a case of its own as well when it fails: the rule is the
    # case of the test function.
    return tuple(case for case in _cases(report) if case.name.startswith("Test"))


def _node_project(root: Path, domain: str) -> Path:
    require_tools("node")
    write(root, "package.json", '{"type": "module", "private": true}\n')
    write(root, "adaptadores/db.mjs", "export const guarda = () => 0;\n")
    write(root, "dominio/pedido.mjs", domain)
    write(root, "reglas/capas.test.mjs", NODE_RULE_TEST)
    return root


def _names_its_describe(version: str) -> bool:
    """Whether `node --test`'s JUnit reporter at `version` names a case by its `describe`s.

    nodejs/node#60220 came in 26.8.0 and was backported to 24.21.0; 22 and 25 never got it.
    """
    found = re.match(r"v?(\d+)\.(\d+)", version.strip())
    assert found, version
    line = (int(found[1]), int(found[2]))
    return line >= (26, 8) or (24, 21) <= line < (25, 0)


def _node_class_name() -> str:
    """The class name of the rule test's case with the `node` on the PATH, as the skill says."""
    version = subprocess.run(
        ["node", "--version"], capture_output=True, text=True, timeout=30, check=True
    ).stdout
    if os.environ.get("LICTOR_REQUIRE_TOOLCHAINS") == "1":
        assert _names_its_describe(version), (
            f"node {version.strip()} no nombra el describe en su informe JUnit, y el job de "
            "toolchains tiene que probar uno que sí (24.21+ o 26.8+)"
        )
    return "reglas/capas.test.mjs" if _names_its_describe(version) else "test"


@pytest.mark.parametrize(
    ("version", "names"),
    [
        ("v20.20.2", False),
        ("v22.24.0", False),
        ("v24.20.0", False),
        ("v24.21.0", True),
        ("v24.24.0", True),
        ("v25.9.0", False),
        ("v26.7.0", False),
        ("v26.8.0", True),
        ("v26.13.1", True),
        ("v27.0.0", True),
    ],
)
def test_node_names_a_case_by_its_describe_from_24_21_and_26_8(version: str, names: bool) -> None:
    assert _names_its_describe(version) is names


def _node(root: Path, due: str | None) -> tuple[TestCaseResult, ...]:
    report = root / "reglas.xml"
    subprocess.run(
        [
            "node",
            "--test",
            "--test-reporter=junit",
            f"--test-reporter-destination={report}",
            "reglas/capas.test.mjs",
        ],
        cwd=root,
        env=_env(due),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    return _cases(report)


def _the_rule_reaches_the_retry(case: TestCaseResult) -> None:
    assert case.status == "failure", case
    assert read_mark(case) is None
    condensed = condense_error("L2 reglas", "El control reglas falló.", [case])
    assert RULE in condensed, condensed
    assert "recibe un puerto" in condensed, condensed


@pytest.mark.parametrize("domain", [GO_CLEAN, GO_BROKEN], ids=["clean", "broken"])
def test_go_a_rule_that_waits_skips_with_the_mark_gotestsum_keeps(
    tmp_path: Path, domain: str
) -> None:
    root = _go_project(tmp_path, domain)

    (case,) = _go(root, "")

    assert case.status == "skipped", case
    assert read_mark(case) == Waits(SCENARIO)


def test_go_a_rule_that_is_due_passes_on_code_that_keeps_it(tmp_path: Path) -> None:
    root = _go_project(tmp_path, GO_CLEAN)

    (case,) = _go(root, f"AAA-001 {SCENARIO}")

    assert case.status == "passed", case


@pytest.mark.parametrize("due", [SCENARIO, None], ids=["due", "without-the-variable"])
def test_go_a_broken_rule_fails_without_a_mark_and_its_rule_reaches_the_retry(
    tmp_path: Path, due: str | None
) -> None:
    root = _go_project(tmp_path, GO_BROKEN)

    (case,) = _go(root, due)

    _the_rule_reaches_the_retry(case)


@pytest.mark.parametrize("domain", [NODE_CLEAN, NODE_BROKEN], ids=["clean", "broken"])
def test_node_a_rule_that_waits_skips_with_the_mark_and_the_name_of_its_describe(
    tmp_path: Path, domain: str
) -> None:
    root = _node_project(tmp_path, domain)

    (case,) = _node(root, "")

    assert case.status == "skipped", case
    assert read_mark(case) == Waits(SCENARIO)
    assert case.classname == _node_class_name()


def test_node_a_rule_that_is_due_passes_on_code_that_keeps_it(tmp_path: Path) -> None:
    root = _node_project(tmp_path, NODE_CLEAN)

    (case,) = _node(root, SCENARIO)

    assert case.status == "passed", case
    assert case.classname == _node_class_name()


@pytest.mark.parametrize("due", [SCENARIO, None], ids=["due", "without-the-variable"])
def test_node_a_broken_rule_fails_without_a_mark_and_its_rule_reaches_the_retry(
    tmp_path: Path, due: str | None
) -> None:
    root = _node_project(tmp_path, NODE_BROKEN)

    (case,) = _node(root, due)

    _the_rule_reaches_the_retry(case)
    assert case.classname == _node_class_name()
