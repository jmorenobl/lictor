"""The code measures of the real `python-uv` profile, as the refactor's prompt gives them.

The refactor hears what its green left with a command to measure it (ADR-0013, F60; ADR-0014,
F65): the control's `agent_run`, run from the copy of the profile's files each call gets. Each row
was an end-to-end run of the audit (`test_the_refactor_hears_what_its_green_left_and_lowering_it_is_
applied` in `test_v0_13_0_complexity.py`, `test_the_refactor_hears_the_clones_its_green_left_and_
removing_one_is_applied` in `test_v0_14_0_duplication.py`, and the duplication cell of
`test_every_verification_measures_duplication_without_blocking`, F65) that ran that command. Here
it is the configuration `lictor init` gives the demo project: the control measures without
blocking, its two commands use the same module of the profile, and the command the agent gets,
run from the copy, measures what Lictor measured. That the prompt names the command and the copy
holds the files is `test_refactor_scenario.py`; the case of coverage (F71) stays end to end.
"""

import json
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from lictor.adapters.config.loader import load_config, load_profile, resolve_defences
from lictor.adapters.config.models import CommandControlConfig
from lictor.application.run_files import agent_files_dir
from lictor.domain.controls import with_agent_files

DEMO = Path(__file__).resolve().parents[2] / "examples" / "demo-iva"
_BRANCHES = '''
def _clasifica(a: bool, b: bool, c: bool, d: bool) -> int:
    """Una función con muchas ramas."""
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
'''
_BODY = """
    total = 0
    for e in datos:
        if e is None:
            continue
        total += e * factor
        if total > limite:
            raise ValueError("demasiado")
    return round(-total / len(datos), 2)
"""
# Two functions with the same body: one clone of 50 tokens, 100 in clones.
_REPEATED = f"""
def _suma(datos: list[int], factor: int, limite: int) -> float:{_BODY}

def _resta(datos: list[int], factor: int, limite: int) -> float:{_BODY}
"""

# What `lictor init` writes: the profile at its current version.
PROFILE = f"python-uv@{load_profile('python-uv').version}"


def _project(root: Path, code: str) -> Path:
    root.mkdir()
    shutil.copy(DEMO / "pyproject.toml", root / "pyproject.toml")
    shutil.copytree(DEMO / "src", root / "src")
    (root / "src" / "iva" / "extra.py").write_text(code, encoding="utf-8")
    (root / "lictor.json").write_text(json.dumps({"profile": PROFILE}), encoding="utf-8")
    return root


@pytest.mark.parametrize(
    ("control_id", "code", "says"),
    [
        pytest.param(
            "complexity", _BRANCHES, "  12  src/iva/extra.py:2  _clasifica", id="F60-complexity"
        ),
        pytest.param("duplication", _REPEATED, "100 tokens en clones", id="F65-duplication"),
    ],
)
def test_the_command_the_refactor_gets_measures_with_the_profiles_module(
    tmp_path: Path, control_id: str, code: str, says: str
) -> None:
    root = _project(tmp_path / "proyecto", code)
    config = load_config(root)
    files = resolve_defences(config).verification.files
    [control] = [c for c in config.controls if c.id == control_id]
    assert isinstance(control, CommandControlConfig)
    assert control.agent_run is not None

    # It measures every verification and never blocks one.
    assert control.mode == "measure"
    # Lictor's measure and the agent's are the same module of the profile.
    module = shlex.split(control.run)[shlex.split(control.run).index("-m") + 1]
    script = next(word for word in shlex.split(control.agent_run) if word.endswith(".py"))
    assert script == f"{{lictor_files}}/{module}.py"
    with agent_files_dir(root, files) as files_dir:
        assert files_dir is not None
        command = shlex.split(with_agent_files(control.agent_run, str(files_dir)))
        assert command[:3] == ["uv", "run", "python"]
        done = subprocess.run(
            [sys.executable, *command[3:]],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )

    assert done.returncode == 0, done.stderr
    assert any(line.startswith(says) for line in done.stdout.splitlines()), done.stdout
