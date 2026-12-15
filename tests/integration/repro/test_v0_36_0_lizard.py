"""lizard 1.25.0's CSV, as `generic`'s recipe reads it (0.36.0, ADR-0010 point 5).

The recipe runs lizard from the machine's `PATH`, so its format is a fact this case pins: a
method, a signature with a quoted comma, a path lizard writes with `./`, a function above the
limit, and one a `lizard forgive` comment drops from the report, which is why the recipe bans it.
"""

import subprocess
from pathlib import Path

import pytest

from lictor.adapters.readers.lizard import LizardReader
from lictor.domain.complexity import over_limit
from lictor.domain.reports import ComplexityReport, FunctionComplexity
from tests.integration.repro.harness import write
from tests.integration.repro.toolchains import require_tools

pytestmark = pytest.mark.toolchain

CODE = """# lizard forgive
def perdonada(a):
    if a:
        return 1
    return 2


class Tarifa:
    def precio(self, a, b=","):
        if a and b:
            return 1
        return 2


def clasifica(a, b, c, d):
    if a and b and c:
        return 1
    if a or d:
        return 2
    if b:
        return 3
    if c and d:
        return 4
    if a and d:
        return 7
    return 5 if d else 6
"""


def _lizard(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["lizard", *args], cwd=cwd, capture_output=True, text=True, check=False)


def test_lizard_1_25_0_writes_what_the_reader_reads(tmp_path: Path) -> None:
    require_tools("lizard")
    assert _lizard("--version", cwd=tmp_path).stdout.strip() == "1.25.0"
    write(tmp_path, "pkg/tarifas.py", CODE)
    report = tmp_path / "lizard.csv"

    done = _lizard("--csv", "-o", str(report), ".", cwd=tmp_path)

    assert done.returncode == 0, done.stderr
    found = LizardReader().read(report)
    assert found == ComplexityReport(
        (
            FunctionComplexity("pkg/tarifas.py", "precio", 9, 3, 12),
            FunctionComplexity("pkg/tarifas.py", "clasifica", 15, 12, 26),
        )
    )
    assert [f.function for f in over_limit(found, 10).functions] == ["clasifica"]
    # The agent's command, as the recipe writes it: it names the function above the limit and
    # ends with 0, so the agent reads a measure and not a failure.
    agent = _lizard("-C", "10", "-i", "-1", "-W", "/dev/null", "pkg", cwd=tmp_path)
    assert agent.returncode == 0, agent.stderr
    assert "clasifica" in agent.stdout.split("!!!!")[-1]
