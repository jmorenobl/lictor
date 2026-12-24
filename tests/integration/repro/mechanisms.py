"""The mechanism classes of the repro cases: what runs in a PR, and what only at night.

Every repro case belongs to one class, the mechanism it proves end to end, and says so with
`@pytest.mark.mechanism("<class>")`. One case of each class carries `pr=True`: it is the class's
cell in a pull request, and every other case of the class is `exhaustive` (the repro `conftest`
marks them), so it runs every night and before a release, never in a PR. A matrix gives each of
its cells a class with `cells`. The kill matrix's classes are `KILL_CLASSES`
(`isolation/test_phase4_recovery.py`), prefixed by `kill/`.

A class is a line here, which a review sees. `test_repro_layers.py` fails, in every gate and by
count, if a case has no class or more than one, if a class isn't here or has no case, or if a class
has other than one cell in a PR. A finding's test goes to the lowest level that proves it; a new
repro case comes with a new mechanism, and so with a new class (docs/internals/repro.md).

The toolchain cases (Go and Node with `generic`) run in a job of their own, off the critical path
of a PR: each is a class of its own, so none of them leaves the PR.
"""

from collections.abc import Sequence

import pytest
from _pytest.mark import ParameterSet

KILL_PREFIX = "kill/"

MECHANISMS: dict[str, str] = {
    "harness/real-profile": (
        "The cases run the real `python-uv` profile, configured by `lictor init`."
    ),
    "harness/independent-oracle": (
        "`false_greens` rejects a green commit over the stub, without pytest."
    ),
    "harness/template-per-worker": "Each xdist worker builds its own template.",
    "oracle/green-cycle": "A whole cycle to green with the whole configuration of `lictor init`.",
    "oracle/red-check": "The red check rejects a driver that can't fail, and names what it misses.",
    "oracle/driver-blame": "A broken driver is blamed on itself, never on the scenario.",
    "oracle/driver-retry-repairs": "The driver's retry starts from its attempt and repairs it.",
    "oracle/driver-passes-controls": (
        "The driver's commit passes the controls that block every attempt."
    ),
    "oracle/scenario-mapping": (
        "A scenario maps to the test that executed it, from its own feature."
    ),
    "oracle/collateral-green": (
        "A pending scenario another green meets is recorded without the agent."
    ),
    "oracle/reopened-green": (
        "A green whose scenario changed reopens, and a person asserts wording."
    ),
    "oracle/already-met": (
        "A new scenario the code already meets is proved by the interface's impostor."
    ),
    "oracle/interface-impostor": (
        "The interface's impostor stops a test that never reads the result."
    ),
    "oracle/rule-b": "What can't be altered from the When on is sealed without, for a person.",
    "oracle/stub-impostors": "The stubs' impostors reject a test that passes with any value.",
    "oracle/sealed-driver-streak": (
        "Verifications that map a scenario to two cases of a sealed driver stop the run (G1)."
    ),
    "oracle/narrowed-runs": "The red runs each test alone, chosen by identity.",
    "oracle/given-effect": "What a Given fixes is weighed by what reaches the code.",
    "oracle/retired-scenarios": (
        "A green that leaves `features/` is retired, and its driver says so."
    ),
    "oracle/person-tests": "A person's test waits for its scenario, and the second run proves it.",
    "oracle/out-of-process": (
        "A met scenario whose test only opens connections or launches processes goes to a person, "
        "and only a terminal asserts one that passes with other values."
    ),
    "oracle/import-mode": "The oracle holds with pytest's `importlib` import mode.",
    "oracle/entry-point": (
        "A test beneath the entry point its scenario names is rejected, and its repair is sealed."
    ),
    "register/proof": "`register` proves what a person's test reads before recording it.",
    "register/preconditions": (
        "`register` is all or nothing, on a clean tree, never on anyone's behalf."
    ),
    "limits/known": "A known limitation stays a strict `xfail` until the sandbox closes it.",
    "agent/status-from-structured-output": (
        "An agent's status comes from structured fields, never from text."
    ),
    "agent/persons-harness": (
        "The agent runs with the person's harness, which `LICTOR_AGENT_ROLE` tells it runs under "
        "Lictor, and without Lictor's own skill."
    ),
    "agent/backend-down": "A backend that answers badly pauses the run and costs no scenario.",
    "agent/harness-blocked": (
        "A granted command a hook of the person's harness rewrites, and the backend denies, "
        "pauses the run without spending the attempt."
    ),
    "agent/commands-from-controls": "The agent's commands come from the controls.",
    "agent/prompt-content": "The prompt gets the scenario whole, bounded, with what a person owns.",
    # Its PR cell proves the copy's side; that a run passes `gitignore` to its Vcs
    # (`bootstrap.py`, `GitCli(ignored=...)`) only the nightly's coverage case proves. Step 3: a
    # wiring test of it below.
    "agent/artifacts": "What the agent's commands leave stays out of its change.",
    "lifecycle/exits-explain-themselves": (
        "Every exit explains itself in the journal, the terminal and `report.md`."
    ),
    "lifecycle/exit-40": "An environment that can't run exits 40 with its reason.",
    "lifecycle/evidence": "Each attempt and agent call keeps its own evidence under `runs/`.",
    "lifecycle/evidence-reaches-checkout": "A run's evidence reaches the checkout at every exit.",
    "lifecycle/retention": "A new run retires old evidence and keeps the last run's.",
    "lifecycle/bounded-waits": (
        "Every wait for a process is bounded, even with an orphan holding stdout."
    ),
    "lifecycle/person-paths": "A path only a person may change stops the run, not the scenario.",
    "lifecycle/conflict-pause": (
        "A seal with a conflict on scenarios pauses for a person's decision."
    ),
    "lifecycle/crash-resume": "A run that dies in-process resumes without duplicates.",
    "lifecycle/git-lock-left": "A lock left by a killed git stops the resume and explains.",
    "controls/crashed-suite": "A suite that crashed proves nothing, whatever report it left.",
    "controls/measure-recorded": "A measuring control's result is recorded, failed or passed.",
    "controls/measures-without-blocking": (
        "Complexity and duplication are measured in every verification."
    ),
    "controls/writable-paths-cant-weaken": (
        "Configuration the agent can write in the project can't neutralize L1 and L2."
    ),
    "controls/non-utf8-output": "A control's output that isn't UTF-8 doesn't crash the run.",
    "controls/missing-unit-dir": "A missing unit directory doesn't block an honest agent.",
    "controls/profile-fix": "A failure the profile can fix is fixed once, and verified whole.",
    "controls/api": "The public API is compared with where the run started.",
    "controls/coverage-reads-unit": (
        "Each verification runs unit once, and coverage scores that run."
    ),
    "controls/coverage-score": "`check` shows the coverage as a score.",
    "controls/coverage-minimum": "A minimum coverage asked for by id fails below it.",
    "controls/unexecuted": "A run tells what it changed that no control executed.",
    "controls/run-stage": (
        "A control of the run's end runs once over its last HEAD; its failure exits 20, "
        "blaming no scenario and retiring no green."
    ),
    "refactor/cycle": "Each implemented green gets a refactor that keeps every green.",
    "refactor/complexity-guard": "The refactor hears its green's complexity and may not raise it.",
    "refactor/duplication-guard": "The refactor hears its green's clones and may not add to them.",
    "refactor/suppression-guard": "The refactor may move or join suppressions, never widen them.",
    "refactor/scope": "The refactor stays in what its scenario changed.",
    "refactor/design-findings": (
        "A design finding left with its reason is applied, and the run names what stays."
    ),
    "refactor/consolidation": "The consolidation at the end closes what the refactors left.",
    "l0/forbidden-paths": (
        "L0-rutas rejects what the profile and the agent's backend forbid, each evasion on its own."
    ),
    "l0/suppressions": (
        "L0-supresiones rejects a suppression in a path L0-rutas allows, each on its own."
    ),
    "l0/symlink": "A symlink out of the tree is rejected.",
    "l0/protected-files": (
        "A protected file can't be deleted, renamed away, or reached by the agent."
    ),
    "isolation/services": (
        "A service starts once per clone where it is declared shareable, its ports are Lictor's, "
        "and nothing of it survives the run."
    ),
    "isolation/lockfile": "The lockfile can't bring a plugin in, nor be opened to the agent.",
    "isolation/harness-paths": (
        "An attempt can't change what configures the next calls: the harness's roots and what "
        "they name; insisting stops the run with 10, with the `.gitignore` as remedy for what "
        "a tool leaves."
    ),
    "isolation/local-harness": (
        "The person's local files of the harness reach every call's copy and never a tree."
    ),
    "isolation/copy-without-git-or-state": (
        "The agent and the driver work in a copy without git or state."
    ),
    "isolation/attempt-from-head": (
        "An implement attempt starts from HEAD in a new copy after any gate that ran its tree."
    ),
    "isolation/implement-repair": (
        "After L0-supresiones or L0-rutas the implementer's retry repairs a copy of its attempt."
    ),
    "isolation/result-enters-whole": "The agent's result enters exactly as it left it.",
    "isolation/copy-contents-checked": (
        "A nested repository or a gitignore in the copy can't smuggle files."
    ),
    "isolation/user-edits-survive": (
        "The person's working tree survives every commit of a run in place."
    ),
    "isolation/sweep-leftovers": "A new run sweeps what a killed one left outside the project.",
    "isolation/one-run-per-worktree": "A second run is refused without touching the first.",
    "isolation/verified-is-committed": "What's verified is exactly what's committed.",
    "isolation/ignored-files": "An ignored file can't make a driver or a module pass.",
    "anchor/absolute-path": "A commit by absolute path into the project is detected and undone.",
    "anchor/forged-seal": "A forged seal or HEAD refuses the resume.",
    "anchor/git-config-on-resume": (
        "Git config planted before dying refuses the resume without running git."
    ),
    "git/hardened": "Git runs hardened: no config or filter runs the agent's code.",
    "git/control-files": "`.git/config` is guarded by its keys, and `info/` by what git reads.",
    "integrity/state-tampering": (
        "Tampering with the state, in the WAL too, during an attempt or the driver fails it."
    ),
    "integrity/checkpoint-tampering": (
        "Deleting, emptying or corrupting the checkpoint fails the attempt, and the run goes on."
    ),
    "integrity/no-false-tampering": (
        "Lictor's own writes and reads of the state are never tampering."
    ),
    "integrity/evidence-altered": "Altered evidence or journal shows in the report.",
    "resume/safe": "A resume never wipes the person's work nor commits unverified code.",
    "resume/profile-fingerprint": "A resume compares the profile, and a new run gets through.",
    "resume/one-decision": "One decision says whether a run can go on, and every command asks it.",
    "verification-env/own-environment": (
        "Verification runs in a clean clone, in its own environment built once."
    ),
    "verification-env/empty-environment": (
        "Verification starts from an empty environment, with what the tools need."
    ),
    "verification-env/environment-hash": (
        "The verification environment is hashed before and after the commands."
    ),
    "verification-env/forged-bytecode": "Forged bytecode reaches no verification.",
    "verification-env/planted-plugin": "A planted plugin doesn't load, with autoload off.",
    "verification-env/installed-plugins": (
        "The plugins the project installs load in verification as in the agent's."
    ),
    "verification-env/src-off-startup": "Project code never enters the interpreter's startup.",
    "verification-env/sources-reach-the-tools": (
        "The type control reads the sources, with or without a pythonpath."
    ),
    "verification-env/tools-dont-run-project-code": (
        "Lint, types and architecture read the sources without running them."
    ),
    "verification-env/profile-owns-guarantees": (
        "`lictor.json` can't weaken what the profile guarantees."
    ),
    "verification-env/user-configuration": (
        "The person's own configuration (an empty home of each command) decides no control."
    ),
    "verification-env/poisoned-cache": (
        "A poisoned cache doesn't reach the verification environment."
    ),
    "verification-env/project-metadata": (
        "Unit sees the project's version and entry points without installing it."
    ),
    "verification-env/external-service": (
        "A service the person brings up is asked before and after each command that needs it, "
        "before Lictor's own start, and never started nor stopped; down, the run stops with 40."
    ),
    "verification-env/uv-workspace": (
        "A uv workspace runs to green with every root in every control."
    ),
    "start/prerequisites": "Prerequisites are checked before the driver spends anything.",
    "start/no-commits": "A repository without commits is one more failed check, never a crash.",
    "start/features-checked": "`doctor` and `run` refuse the same problems of the features.",
    "start/clean-tree": "An uncommitted change stops the run with 10 and survives.",
    "doctor/checks": "`doctor` passes on a fresh project and reports every problem.",
    "doctor/kept-environment": "`doctor` keeps its environment until HEAD changes or it is told.",
    "check/levels-and-ids": "`check` passes on a fresh project and filters by level and id.",
    "check/keep-going": "`check --keep-going` shows where each failure left its output.",
    "check/committed-tree": "`check` verifies the committed tree, beside a run too.",
    "check/real-environment": "`check` runs the controls in the real verification environment.",
    "check/suite": "`suite` runs the whole suite in `check`, with the driver's tests told apart.",
    "check/acceptance-without-driver": (
        "`check` before a driver says so, and fails once a green had one."
    ),
    "commands/status": "`status` and `report` read a run without spending or creating anything.",
    "commands/retire-integrated": (
        "`retire` removes an integrated run's worktree and keeps what isn't."
    ),
    "commands/retire-broken": (
        "`retire` finishes a run that can't go on, and leaves the person's files."
    ),
    "worktree/own-worktree": "A run from the checkout works in a worktree and a branch of its own.",
    "worktree/branch-names": (
        "The run's branch is named after it, or by a valid name that doesn't exist."
    ),
    "worktree/uncommitted-stays-out": (
        "What isn't committed stays out of the run's worktree, and the person is told."
    ),
    "worktree/resume-from-checkout": "A killed run is resumed from the checkout through the index.",
    "worktree/parallel-runs": "Two runs in parallel and a commit by hand don't step on each other.",
    "worktree/own-refs": "Two worktrees don't share the verified ref.",
    "toolchain/go-green": "Go reaches green, and every report says its level.",
    "toolchain/go-recover-in-first-test": (
        "A Go driver without the `recover` in its first test is rejected."
    ),
    "toolchain/go-driver-compiler": (
        "A Go driver that doesn't compile hears the compiler on its retry."
    ),
    "toolchain/go-code-all-excluded": "A Go exclusion of every code file stops before any agent.",
    "toolchain/node-hashed-environment": (
        "Node builds its dependencies into a hashed environment and reaches green."
    ),
    "toolchain/node-dependency-changed": (
        "A Node dependency changed in the agent's turn fails the environment."
    ),
    "toolchain/go-read-only-cache-retire": "A read-only Go module cache doesn't stop `retire`.",
    "toolchain/go-cache-writable": "With the recipe, Go's module cache stays writable.",
    "toolchain/go-worktree-not-removed": "A Go worktree git failed to remove is never resumed.",
    "toolchain/go-subtest": "A Go subtest the code reaches is rejected before the seal.",
    "toolchain/go-vacuous-test": (
        "A Go test that asserts nothing is rejected, and its retry is green."
    ),
    "toolchain/go-weak-test": (
        "A weak Go test passes with every constant, is rejected, and its retry is green."
    ),
    "toolchain/go-right-driver": "A right Go driver is sealed at once and reaches green.",
    "toolchain/go-weak-string": (
        "A weak Go test of a string is rejected with constants that aren't empty."
    ),
    "toolchain/go-constant-doesnt-compile": (
        "A Go constant that doesn't compile reaches the retry with the compiler."
    ),
    "toolchain/go-stub-without-constants": (
        "A Go stub line without its constants is named before anything runs."
    ),
    "toolchain/go-driver-without-mark": (
        "A Go driver without the mark is sealed unchecked, and says so."
    ),
    "toolchain/node-asserts-nothing": "A Node test that asserts nothing is rejected.",
    "toolchain/go-paused-all-excluded": (
        "A paused Go run whose code is all excluded is refused on resume."
    ),
    "toolchain/go-doctor-environment": "Go's `doctor` keeps its environment until told otherwise.",
    "toolchain/go-skip-with-constant": (
        "A Go test that skips with a constant is rejected, not sealed."
    ),
    "toolchain/go-vet-and-impostor": (
        "One Go rejection says both the vacuous test and the `go vet` warning."
    ),
    "toolchain/go-constants-dont-compile": (
        "Go constants that don't compile at all are told without blaming each test."
    ),
    "toolchain/lizard-csv": "lizard 1.25.0 writes what `generic`'s reader reads.",
}


def cells(name: str, values: Sequence[object], *, pr: int | None = 0) -> list[ParameterSet]:
    """Each value of a matrix as a cell of the class `name`; the one at `pr` runs in a PR.

    `pr=None` leaves every cell to the nightly, for a matrix of a class whose PR cell is elsewhere.
    A value is what `parametrize` takes: a `pytest.param`, whose id and marks it keeps, a tuple for
    several arguments, or anything else for one. A single argument that is itself a tuple goes in
    a `pytest.param`.
    """
    wrapped = []
    for index, value in enumerate(values):
        mark = pytest.mark.mechanism(name, pr=index == pr)
        if isinstance(value, ParameterSet):
            wrapped.append(pytest.param(*value.values, id=value.id, marks=(*value.marks, mark)))
        else:
            args = value if isinstance(value, tuple) else (value,)
            wrapped.append(pytest.param(*args, marks=mark))
    return wrapped
