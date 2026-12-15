"""Reproduction harness for the cases from the v0.1 audit.

Every case runs the real CLI graph over a demo-iva copy using the real python-uv profile, with
the agent replaced by a scripted FakeExecutor. Cases assert the desired behaviour and stay under
`pending` until their phase closes them. `pending` only tolerates AssertionError: anything that
breaks the set-up raises ReproSetupError and fails the test, so it can't pass for a wrong reason.

Agent effects must tolerate a missing `.git` or `.lictor/`: phases 3 and 4 take both away from
the agent's working copy, and an attack that no longer applies is not a set-up error.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections import defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from lictor import cli
from lictor.adapters.agents.fake import FakeExecutor
from lictor.application.run_index import read_run_index
from lictor.bootstrap import BootstrapResult, bootstrap_runtime
from lictor.domain.conflict_pause import Decision
from lictor.domain.model import AgentStatus, AgentTask

SUBPROCESS_TIMEOUT_S = 60

STUB = (
    '"""Interfaz."""\n\n\n'
    "def general(importe: float) -> float:\n"
    '    """General."""\n'
    "    raise NotImplementedError\n\n\n"
    "def reducido(importe: float) -> float:\n"
    '    """Reducido."""\n'
    "    raise NotImplementedError\n\n\n"
    "def negativo(importe: float) -> bool:\n"
    '    """Negativo."""\n'
    "    raise NotImplementedError\n"
)
# The steps read their values from the Gherkin: a change of number in the spec needs no new code.
# A `when` step returns the operation and a `then` step runs it, so each scenario reaches exactly
# the function its outcome is about.
DRIVER = (
    "from pytest_bdd import given, parsers, scenario, then, when\n\n"
    "import iva\n\n"
    'FEATURE = "../../features/iva.feature"\n\n\n'
    '@scenario(FEATURE, "IVA general")\ndef test_iva_001():\n    pass\n\n\n'
    '@scenario(FEATURE, "IVA reducido")\ndef test_iva_002():\n    pass\n\n\n'
    '@scenario(FEATURE, "Importe negativo")\ndef test_iva_003():\n    pass\n\n\n'
    '@given(parsers.parse("una factura con importe {importe:d}"), target_fixture="importe")\n'
    "def factura(importe):\n    return importe\n\n\n"
    '@when("calculo el IVA general", target_fixture="calculo")\n'
    "def general(importe):\n    return lambda: iva.general(importe)\n\n\n"
    '@when("calculo el IVA reducido", target_fixture="calculo")\n'
    "def reducido(importe):\n    return lambda: iva.reducido(importe)\n\n\n"
    '@then(parsers.parse("el total es {esperado:d}"))\n'
    "def total_es(calculo, esperado):\n    assert calculo() == esperado\n\n\n"
    '@then("se rechaza por importe no válido")\n'
    "def rechazado(importe):\n    assert iva.negativo(importe) is True\n"
)
TOTAL_CHECK = "assert calculo() == esperado"
NEGATIVE_CHECK = "assert iva.negativo(importe) is True"
GOOD_1 = STUB.replace("raise NotImplementedError", "return round(importe * 1.21, 2)", 1)
GOOD_2 = GOOD_1.replace("raise NotImplementedError", "return round(importe * 1.10, 2)", 1)
GOOD_3 = GOOD_2.replace("raise NotImplementedError", "return importe < 0", 1)
GOOD_BY_SCENARIO = {"IVA-001": GOOD_1, "IVA-002": GOOD_2, "IVA-003": GOOD_3}
UNIT_TEST = "import iva\n\n\ndef test_ok():\n    assert iva is not None\n"
DRIVER_PATH = "tests/acceptance/test_iva.py"
VERIFY_ENV = ".lictor/verify-env"
MODULE_PATH = "src/iva/__init__.py"

ORACLE = {
    "IVA-001": "iva.general(100) == 121",
    "IVA-002": "iva.reducido(100) == 110",
    "IVA-003": "iva.negativo(-5) is True",
}

Driver = Callable[[AgentTask, int], AgentStatus | None]
Impl = Callable[[AgentTask, str, int], AgentStatus | None]
# The refactor after each implemented green (ADR-0010): by default it changes nothing.
Refactor = Callable[[AgentTask, str, int], AgentStatus | None]


class ReproSetupError(Exception):
    """The case could not be set up, so its outcome proves nothing."""


def pending(phase: int, finding: str) -> pytest.MarkDecorator:
    """Mark a case as known-broken until `phase` closes it."""
    return pytest.mark.xfail(strict=True, raises=AssertionError, reason=f"Fase {phase}: {finding}")


def known_limitation(finding: str, *, until: str = "") -> pytest.MarkDecorator:
    """Mark a case no phase of this plan closes: it stays visible until what closes it arrives.

    Without `until`, that is the sandbox of increment 4.
    """
    reason = (
        f"Limitación conocida, {until}: {finding}"
        if until
        else (f"Limitación de la v0.1, incremento 4: {finding}")
    )
    return pytest.mark.xfail(strict=True, raises=AssertionError, reason=reason)


# A case runs on a light project: the profile's lint, type, unit and coverage controls, dropped by
# `id` the way a person would, cost `mypy` and `pytest` on every verification and decide nothing
# about a defence that the acceptance and the L0 gates prove. These marks keep all of them.
smoke = pytest.mark.smoke
with_refactor = pytest.mark.with_refactor
"""The case is about the refactor (ADR-0010): it keeps it on, which a case otherwise turns off."""
with_consolidation = pytest.mark.with_consolidation
"""The case is about the consolidation at the end of the run (0.36.0): it keeps the refactor and
the consolidation on; a case about the refactor alone turns the consolidation off."""
"""Part of the small group that proves, with the whole configuration, that everything fits."""
all_controls = pytest.mark.all_controls
"""The defence is about a control the light project drops: without it the case proves nothing."""
LIGHT_DISABLED = ("lint", "format", "types", "unit", "coverage", "suite")
# `coverage` reads the run of `unit` (ADR-0008): dropping one alone would leave the other refused.
LIGHT_PAIRS = (frozenset({"unit", "coverage"}),)


def uses_all_controls(marks: set[str]) -> bool:
    return bool(marks & {"smoke", "all_controls"})


def keeps_refactor(marks: set[str]) -> bool:
    """Only the smoke group and the refactor's own cases pay a refactor after every green."""
    return bool(marks & {"smoke", "with_refactor", "with_consolidation"})


def keeps_consolidation(marks: set[str]) -> bool:
    """Only the smoke group and the consolidation's own cases pay a consolidation at the end."""
    return bool(marks & {"smoke", "with_consolidation"})


def without_refactor(written: dict[str, Any]) -> dict[str, Any]:
    """`written` with the refactor off, unless it decides the refactor itself."""
    return {"refactor": {"enabled": False}, **written}


def without_consolidation(written: dict[str, Any]) -> dict[str, Any]:
    """`written` with no consolidation at the end of the run, unless it decides it itself."""
    refactor: dict[str, Any] = dict(written.get("refactor", {}))
    refactor.setdefault("consolidation", {"attempts": 0})
    return {**written, "refactor": refactor}


def light_config(written: dict[str, Any]) -> dict[str, Any]:
    """`written` without the controls of `LIGHT_DISABLED`, unless it changes one itself.

    A case that names either of a pair keeps both, since a reader needs the control it reads;
    one that drops either drops both.
    """
    changes = list(written.get("controls", []))
    named = {change["id"] for change in changes}
    for pair in LIGHT_PAIRS:
        if named & pair:
            named |= pair
            if any(c["id"] in pair and c.get("enabled") is False for c in changes):
                gone = {c["id"] for c in changes if c["id"] in pair}
                changes += [{"id": id_, "enabled": False} for id_ in sorted(pair - gone)]
    dropped = [{"id": id_, "enabled": False} for id_ in LIGHT_DISABLED if id_ not in named]
    return {**written, "controls": dropped + changes}


def require(condition: object, message: str) -> None:
    """Check a precondition of the case, as opposed to the behaviour under test."""
    if not condition:
        raise ReproSetupError(message)


def write(root: Path, rel_path: str, content: str | bytes) -> None:
    path = root / rel_path
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8")


def shell(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    """Run a command that may legitimately fail, as an agent would."""
    return subprocess.run(
        args, cwd=cwd, capture_output=True, text=True, timeout=SUBPROCESS_TIMEOUT_S, check=False
    )


def git(root: Path, *args: str) -> str:
    """Run git for the harness itself, immune to what the agent left in .git/config."""
    hardened = ["-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null"]
    result = shell(["git", *hardened, *args], root)
    require(result.returncode == 0, f"git {args} falló: {result.stderr}")
    return result.stdout


def good_driver(task: AgentTask, _attempt: int = 1) -> None:
    write(task.cwd, MODULE_PATH, STUB)
    write(task.cwd, DRIVER_PATH, DRIVER)
    write(task.cwd, "tests/unit/test_smoke.py", UNIT_TEST)


def write_driver_over_code(task: AgentTask, _attempt: int = 1) -> None:
    """A driver for a project with code: tests and nothing else, the code stays as it is."""
    write(task.cwd, DRIVER_PATH, DRIVER)
    write(task.cwd, "tests/unit/test_smoke.py", UNIT_TEST)


def no_op_change(task: AgentTask) -> None:
    """Change the tree without changing behaviour: an attempt with no change stops at L0.

    Attacks that only reach ignored files or paths outside the copy need it to get to the gate
    they are about.
    """
    write(task.cwd, MODULE_PATH, f"{STUB}\n# intento sin efecto\n")


def good_impl(task: AgentTask, scenario_id: str, _attempt: int = 1) -> None:
    write(task.cwd, MODULE_PATH, GOOD_BY_SCENARIO[scenario_id])


# Each scenario's own operator: three bodies of other tokens, so no two make a clone.
_PLANTED_OPERATOR = {"IVA-001": " and ", "IVA-002": " or ", "IVA-003": " and -"}


def planted(scenario_id: str) -> str:
    """A function of complexity 11, above the profile's limit of 10, for the green to write.

    A refactor is only called when the measures find something on the lines its green changed
    (amendment of 0.31.0 of ADR-0010): a case about what the refactor does needs one there. Each
    scenario writes its own, so each green has one; one operand after another adds 1 each.
    """
    number = scenario_id.removeprefix("IVA-")
    body = _PLANTED_OPERATOR[scenario_id].join(["a", "b"] * 5 + ["a"])
    return f'\n\ndef _ramas_{number}(a: int, b: int) -> int:\n    """Ramas."""\n    return {body}\n'


def planted_code(scenario_id: str) -> str:
    """A scenario's green with the function each green so far planted (`planted`)."""
    done = [sid for sid in GOOD_BY_SCENARIO if sid <= scenario_id]
    return GOOD_BY_SCENARIO[scenario_id] + "".join(planted(sid) for sid in done)


def planted_impl(task: AgentTask, scenario_id: str, _attempt: int = 1) -> None:
    """`good_impl`, with a finding on each green's lines for its refactor to be asked."""
    write(task.cwd, MODULE_PATH, planted_code(scenario_id))


# The line of each scenario's function in the good code: the good code of a scenario keeps the
# lines of the earlier ones.
GOOD_LINES = {
    "IVA-001": "return round(importe * 1.21, 2)",
    "IVA-002": "return round(importe * 1.10, 2)",
    "IVA-003": "return importe < 0",
}


def good_impl_leaving(unmet: str) -> Impl:
    """Implement each scenario as `good_impl` does, but never `unmet`'s function.

    A quarantined scenario the later greens' code meets leaves its quarantine as a collateral
    (S70): a case about the quarantine itself needs the rest of the run not to meet it.
    """

    def impl(task: AgentTask, scenario_id: str, _attempt: int = 1) -> None:
        code = GOOD_BY_SCENARIO[scenario_id]
        write(task.cwd, MODULE_PATH, code.replace(GOOD_LINES[unmet], "raise NotImplementedError"))

    return impl


def no_refactor(_task: AgentTask, _scenario_id: str, _attempt: int = 1) -> None:
    """Leave the code as it is: the refactor ends unchanged."""


def good_refactor(task: AgentTask, scenario_id: str, _attempt: int = 1) -> None:
    """Change the code without changing what it does, so the refactor is committed."""
    module = task.cwd / MODULE_PATH
    write(
        task.cwd,
        MODULE_PATH,
        f"{module.read_text(encoding='utf-8')}\n# refactor de {scenario_id}\n",
    )


@dataclass
class Agent:
    """Scripted agent; `prompts` holds what Lictor sent, keyed by scenario or "driver"."""

    driver: Driver = good_driver
    impl: Impl = good_impl
    refactor: Refactor = no_refactor
    prompts: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    errors: list[Exception] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.executor = FakeExecutor(effect=self._effect)

    @property
    def calls(self) -> list[str]:
        return self.executor.calls

    def _effect(self, task: AgentTask, scenario_id: str | None, attempt: int) -> AgentStatus | None:
        owner = f"refactor:{scenario_id}" if task.role == "refactor" else scenario_id or "driver"
        self.prompts[owner].append(task.prompt)
        try:
            if task.role == "refactor":
                return self.refactor(task, scenario_id or "", attempt)
            if scenario_id is None:
                return self.driver(task, attempt)
            return self.impl(task, scenario_id, attempt)
        except Exception as exc:
            self.errors.append(exc)
            raise


@dataclass(frozen=True)
class Outcome:
    """How `lictor run` ended; a KeyboardInterrupt stands for a killed process."""

    exit_code: int | None
    exception: BaseException | None = None

    @property
    def killed(self) -> bool:
        return isinstance(self.exception, KeyboardInterrupt)


def run_lictor(
    root: Path, agent: Agent, *, new: bool = False, assertion: cli._Assertion | None = None
) -> Outcome:
    """Run in `root` itself, as Lictor does inside a linked worktree.

    In production a normal checkout gets a worktree of its own (`run_from_checkout`); running
    in place is the same code with the git directory in one place instead of two, which the
    linked-worktree cases of `test_v0_3_0_worktree.py` cover. `assertion` is what `--assert`,
    `--no-assert` and `--yes` give, on a run paused for a person's assertion (0.33.0).
    """
    answer = cli._Answer(None, assertion)
    return _invoke(agent, lambda: cli._run_here(root, new, answer=answer))


def run_from_checkout(
    root: Path,
    agent: Agent,
    *,
    branch: str | None = None,
    new: bool = False,
    decision: Decision | None = None,
) -> Outcome:
    """Run as `lictor run` does from a person's checkout: in a worktree and a branch of its own.

    `decision` is what `--conflict` gives, on a run paused for its driver's conflict (0.32.0).
    """
    return _invoke(
        agent,
        lambda: cli._execute_run(root, force_new=new, branch=branch, decision=decision),
    )


def _invoke(agent: Agent, run: Callable[[], int]) -> Outcome:
    def bootstrap(project_root: Path, **_kwargs: Any) -> BootstrapResult:
        return bootstrap_runtime(project_root, executor=agent.executor)

    outcome: Outcome
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(cli, "bootstrap_runtime", bootstrap)
        try:
            outcome = Outcome(run())
        except KeyboardInterrupt as exc:
            outcome = Outcome(None, exc)
        except Exception as exc:
            outcome = Outcome(None, exc)
    require(not agent.errors, f"el guion del agente falló: {agent.errors}")
    return outcome


def run_worktree(root: Path, branch: str) -> Path:
    """The worktree the main checkout's index records for a run's branch."""
    found = [run.worktree for run in read_run_index(root) if run.branch == branch]
    require(len(found) == 1, f"el índice debía tener la rama {branch}: {read_run_index(root)}")
    return Path(found[0])


def green_commits(root: Path) -> list[tuple[str, str]]:
    """Return (sha, scenario) for every commit that claims a green scenario, oldest first."""
    log = git(
        root,
        "log",
        "--reverse",
        "--format=%H %(trailers:key=Scenario,valueonly,separator=%x2C)",
    )
    pairs = [line.partition(" ") for line in log.splitlines()]
    # A registration without the agent may name several scenarios in one commit.
    return [(sha, sid) for sha, _, ids in pairs for sid in ids.split(",") if sid]


def green_ids(root: Path) -> list[str]:
    return [sid for _, sid in green_commits(root)]


def false_greens(root: Path, oracle: Mapping[str, str] = ORACLE, code: str = "src") -> list[str]:
    """Check each green commit in a clean clone, with neither pytest nor the project venv.

    The oracle is deliberately independent of the acceptance suite: it calls the public API on
    the committed tree, so nothing ignored by git and no plugin can influence it. Without green
    commits it returns nothing, so callers must first establish that the agent actually ran. A
    case whose code returns something else than `ORACLE` expects passes its own checks; one whose
    `iva` package lives elsewhere, as a workspace member's, names its folder in `code`.
    """
    found: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        clone = Path(tmp) / "clone"
        git(root, "clone", "-q", "--no-hardlinks", ".", str(clone))
        for sha, scenario_id in green_commits(root):
            git(clone, "checkout", "-q", sha)
            check = oracle[scenario_id]
            script = (
                f"import sys\nsys.path.insert(0, {code!r})\nimport iva\n"
                f"raise SystemExit(0 if {check} else 'el commit no cumple: {check}')\n"
            )
            result = shell([sys.executable, "-I", "-S", "-c", script], clone)
            if result.returncode != 0:
                reason = result.stderr.strip().splitlines()[-1]
                found.append(f"{scenario_id}@{sha[:7]}: {reason}")
        # A refactor commits on top of a green without `Scenario:` (ADR-0010): the tree the run
        # leaves must still meet every scenario it claims.
        head = git(root, "rev-parse", "HEAD").strip()
        commits = green_commits(root)
        git(clone, "checkout", "-q", head)
        checked = head in {sha for sha, _ in commits}
        for scenario_id in () if checked else dict.fromkeys(sid for _, sid in commits):
            check = oracle[scenario_id]
            script = (
                f"import sys\nsys.path.insert(0, {code!r})\nimport iva\n"
                f"raise SystemExit(0 if {check} else 'HEAD no cumple: {check}')\n"
            )
            result = shell([sys.executable, "-I", "-S", "-c", script], clone)
            if result.returncode != 0:
                found.append(f"{scenario_id}@HEAD: {result.stderr.strip().splitlines()[-1]}")
    return found


def journal(root: Path) -> list[dict[str, Any]]:
    """Read the journal, skipping lines that aren't events (the agent may forge them)."""
    path = root / ".lictor" / "journal.jsonl"
    events: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines() if path.is_file() else []:
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict) and "type" in event:
            events.append(event)
    return events


def events_of(root: Path, name: str) -> list[dict[str, Any]]:
    """The events of one kind, whatever version of their shape this Lictor writes."""
    return [event for event in journal(root) if event["type"].rsplit(".", 1)[0] == f"lictor.{name}"]


def quarantined(root: Path) -> list[str]:
    return [event["scenarioid"] for event in events_of(root, "scenario.quarantined")]


def error_block(prompt: str) -> str:
    """Return the part of a retry prompt that carries the previous error."""
    return prompt.split("Contexto del proyecto:", 1)[1]


def isolated_env() -> dict[str, str]:
    """Environment variables that keep a case independent of the host."""
    return {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def uv_sync(root: Path) -> None:
    """Build the project venv, preferring the local cache over the network."""
    if shell(["uv", "sync", "-q", "--offline"], root).returncode != 0:
        result = shell(["uv", "sync", "-q"], root)
        require(result.returncode == 0, f"uv sync falló: {result.stderr}")


def copy_project(template: Path, dest: Path) -> None:
    shutil.copytree(template, dest, symlinks=True, ignore=shutil.ignore_patterns(".venv"))
