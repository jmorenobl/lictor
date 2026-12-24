"""Ports (Protocols) of the application layer in hexagonal architecture."""

import threading
from collections.abc import Callable, Collection, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from lictor.domain.ci import CiSteps
from lictor.domain.entry_points import ScenarioStep
from lictor.domain.harness_paths import HarnessNames
from lictor.domain.line_span import LineSpan
from lictor.domain.model import (
    AgentResult,
    AgentTask,
    Candidate,
    CommandOutput,
    Event,
    HarnessDeclaration,
    Health,
    JournalDamage,
    RepoPin,
    Scenario,
    TreeChange,
    TreeEntry,
)
from lictor.domain.reports import (
    ApiReport,
    ComplexityReport,
    CoverageReport,
    DuplicationReport,
    JUnitReport,
    MutationReport,
    ReportOf,
    StructureReport,
)
from lictor.domain.rewritten import LineOrigin
from lictor.domain.run_standing import Link
from lictor.domain.services import Consumer, NotStarted, ServiceDown, ServiceUse, StopReport
from lictor.domain.spec_rules import SpecProblem


@runtime_checkable
class Executor(Protocol):
    """Abstraction for calling an AI agent executor."""

    def health(self) -> Health:
        """Check CLI availability and authentication status."""
        ...

    def run(self, task: AgentTask) -> AgentResult:
        """Execute an agent task and return the result."""
        ...

    def harness_roots(self) -> tuple[str, ...]:
        """The paths the backend loads its harness from: instructions, settings, MCP servers.

        Patterns with the meaning of `forbidden_paths` (each path component, ignoring case). An
        attempt that changed them would reconfigure every call after its commit, which no gate
        judges, so no role may write them (0.37.0, P3). A backend that declares none protects
        none of its harness.
        """
        ...

    def harness_named(
        self, files: Collection[str], read: Callable[[str], str | None]
    ) -> HarnessNames:
        """The paths of the project the harness's files name: what its instructions import,
        whether it exists or not; the files its hooks and servers run; the folders it loads
        plugins from (0.37.0, P3).

        `files` are the paths the copy will hold, HEAD's and the local ones; `read` gives the text
        of one of them, or of another file of HEAD, or None. A backend that names nothing leaves
        only its roots protected.
        """
        ...

    def harness_local(self) -> tuple[str, ...]:
        """What the backend loads of the person's that git ignores, a closed list (C1).

        Each is a path matched in any folder; one ending in `/` stands for what is under that
        folder. They reach every call's copy, never a candidate.
        """
        ...

    def harness_remedies(self, harness: HarnessDeclaration) -> tuple[str, ...]:
        """How the person leaves out, in their own configuration, each piece a declaration shows
        (0.39.0). The names are the backend's; Lictor tells them and sets none (ADR-0028).
        """
        ...


@runtime_checkable
class EventLog(Protocol):
    """Abstraction for appending and retrieving CloudEvents journal entries."""

    def append(self, event: Event) -> None:
        """Append an event to the journal."""
        ...

    def events(self, run_id: str | None = None) -> list[Event]:
        """Retrieve all recorded events, optionally filtered by run ID."""
        ...

    def damage(self) -> JournalDamage:
        """Count the lines that reading the journal has to skip."""
        ...


@runtime_checkable
class Clock(Protocol):
    """Abstraction for time and run identifier generation."""

    def now(self) -> datetime:
        """Return current timezone-aware datetime."""
        ...

    def now_iso(self) -> str:
        """Return current time formatted as ISO 8601 UTC string."""
        ...

    def generate_run_id(self) -> str:
        """Generate a run identifier formatted as YYYYMMDD-HHMMSS-<4 hex>."""
        ...


@runtime_checkable
class Worktrees(Protocol):
    """Where a run works: a linked worktree with a branch of its own (ADR-0005)."""

    def is_linked_worktree(self) -> bool:
        """Tell, by reading files and not by asking git, whether this checkout is linked."""
        ...

    def main_checkout(self) -> Path:
        """The checkout whose `.git` this one shares; itself when it isn't linked."""
        ...

    def current_branch(self) -> str:
        """Name the branch HEAD points to, or "" when it is detached."""
        ...

    def branch_exists(self, branch: str) -> bool:
        """Tell whether a local branch with that name exists."""
        ...

    def add_worktree(self, path: Path, branch: str) -> None:
        """Create a worktree at `path` on a new branch from HEAD, running none of the hooks."""
        ...

    def remove_worktree(self, path: Path) -> None:
        """Remove a clean worktree; git refuses one with untracked or modified files."""
        ...

    def link_of(self, path: Path) -> Link:
        """Tell, from this checkout and by reading files, how git knows the worktree at `path`."""
        ...

    def delete_branch(self, branch: str) -> None:
        """Delete a branch only if it is integrated into HEAD, as `git branch -d` does."""
        ...

    def own_commits(self, branch: str) -> int:
        """Count the commits of `branch` no other local branch holds: what deleting it loses."""
        ...

    def branch_tip(self, branch: str) -> str:
        """The commit a local branch points to."""
        ...

    def discard_branch(self, branch: str) -> None:
        """Delete a branch whatever it holds; only after `own_commits` said what that is."""
        ...


class TextSearch(Protocol):
    """Where a word is written in the committed project: `report.md` says where a broken public
    name is still cited (ADR-0017)."""

    def cited_in(self, word: str) -> list[str]:
        """The files of HEAD that hold `word` as a whole word, relative to the project."""
        ...


@runtime_checkable
class Vcs(Protocol):
    """Abstraction for Version Control System operations."""

    def status(self) -> list[str]:
        """Return modified or untracked file paths."""
        ...

    def ignored_files(self, root: Path, patterns: Sequence[str]) -> list[str]:
        """The files git ignores and doesn't index in the checkout at `root`, among `patterns`.

        Each pattern is a path matched in any folder, and one ending in `/` what is under that
        folder. Any source of what is ignored counts, the person's own too: it says what is local
        to them, not what enters a candidate (0.37.0, P3).
        """
        ...

    def capture(self, workdir: Path, skip: Sequence[str] = ()) -> str:
        """Return the tree of HEAD with what `workdir` holds, leaving the paths in `skip` alone."""
        ...

    def tree_without(self, tree: str, paths: Sequence[str]) -> str:
        """Return `tree` with those literal paths as HEAD has them: one HEAD lacks leaves it."""
        ...

    def changes(self, tree: str) -> list[TreeChange]:
        """Return every path of `tree` that differs from HEAD, deleted ones included."""
        ...

    def added_lines(self, tree: str) -> list[str]:
        """Return the lines that `tree` adds over HEAD."""
        ...

    def removed_lines(self, tree: str) -> list[str]:
        """Return the lines that `tree` removes from HEAD."""
        ...

    def changed_paths(self, base: str, head: str) -> list[str]:
        """Return the paths that differ between two commits or two trees, deleted ones
        included."""
        ...

    def changed_lines(self, base: str, head: str) -> dict[str, tuple[LineSpan, ...]]:
        """Return each path `head` still has and that differs from `base`, with the lines it adds
        or changes in its own numbering; a path with no lines (an empty file added, a change of
        mode) is there with none."""
        ...

    def added_paths(self, base: str, head: str) -> list[str]:
        """Return the paths `head` has and `base` didn't: the files a range added (0.36.0)."""
        ...

    def line_origins(self, base: str, head: str) -> list[LineOrigin]:
        """Return each line of `base` that `head` changes or deletes, in `base`'s numbering, with
        the commit that last wrote it there and its subject."""
        ...

    def commits_since(self, base: str, head: str) -> frozenset[str]:
        """Return the commits `head` reaches and `base` doesn't: the work since `base`."""
        ...

    def commit_tree(
        self,
        tree: str,
        message: str,
        trailers: Mapping[str, str | Sequence[str]] | None = None,
        *,
        parent: str | None = None,
        empty: bool = False,
    ) -> Candidate:
        """Build a commit of `tree` on `parent`, or HEAD, leaving the branch alone.

        A commit that changes nothing over its parent is refused unless `empty` says it registers.
        """
        ...

    def export_tree(self, rev: str, dest: Path) -> None:
        """Materialize a commit in a clean clone at `dest`, with nothing ignored or untracked."""
        ...

    def export_copy(self, rev: str, dest: Path) -> None:
        """Materialize a commit at `dest` as plain files, with no repository around them."""
        ...

    def advance_head(self, sha: str, expected: str) -> None:
        """Fast-forward from `expected` to `sha`, refusing to overwrite what the user changed."""
        ...

    def pin(self) -> RepoPin:
        """Record HEAD and the repository's control files before untrusted code runs."""
        ...

    def restore(self, pin: RepoPin) -> list[str]:
        """Bring back what changed since `pin`, control files first, and say what it was."""
        ...

    def fingerprint(self) -> str:
        """Hash the repository's control files without running git, which would obey them."""
        ...

    def get_tree(self, rev: str) -> str:
        """Return the tree hash of a commit."""
        ...

    def has_tree(self, tree: str) -> bool:
        """Tell whether the repository still has the tree `tree` names and every object under
        it: a `gc` may take what nothing points to."""
        ...

    def get_trailers(self, key: str, commit_ref: str | None = None) -> list[str]:
        """Get trailer values for the given key from git log, optionally limited to a commit."""
        ...

    def trailer_commits(self, key: str, rev: str = "HEAD") -> list[tuple[str, list[str]]]:
        """Return each commit of `rev`'s history with trailer `key`, newest first, with all its
        values."""
        ...

    def list_files(self, rev: str, directory: str) -> list[str]:
        """Return the paths of the files under `directory` in the tree of `rev`."""
        ...

    def read_file(self, rev: str, path: str) -> str:
        """Return the content of a file in the tree of `rev`."""
        ...

    def tree_entries(self, rev: str) -> list[TreeEntry]:
        """Return every file and link of the tree of `rev`, at any depth, with its mode."""
        ...

    def read_bytes(self, rev: str, path: str) -> bytes:
        """Return the bytes of a file, or of a link's target, in the tree of `rev`."""
        ...

    def resolve_commit(self, ref: str) -> str | None:
        """The commit a reference names, or None if the repository has no such commit."""
        ...

    def merge_base(self, a: str, b: str) -> str | None:
        """The best common ancestor of two commits, or None if they share none here (a shallow
        clone may lack it)."""
        ...

    def parent_of(self, rev: str) -> str:
        """Return the first parent of a commit, or "" for a root commit."""
        ...

    def is_executable(self, rev: str, path: str) -> bool:
        """Tell whether `path` is an executable file in the tree of `rev`."""
        ...

    def committer_identity(self) -> str:
        """Return who `commit_tree` would record as committer, or say why git refuses.

        Raises `EnvironmentUnavailableError` with git's own message when there is none.
        """
        ...

    def has_commits(self) -> bool:
        """Tell whether HEAD names a commit: a repository just created has none."""
        ...

    def is_repository(self) -> bool:
        """Tell whether the project is inside a git repository at all (S56)."""
        ...

    def is_shallow(self) -> bool:
        """Tell whether the clone lacks part of its history: a shallow one, as a CI makes."""
        ...

    def get_head_sha(self) -> str:
        """Return the commit sha of HEAD."""
        ...

    def get_head_message(self) -> str:
        """Return the subject line of HEAD commit."""
        ...


@runtime_checkable
class CommandRunner(Protocol):
    """Abstraction for running system commands without shell."""

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None = None,
        env: Mapping[str, str] | None = None,
        *,
        cancel: threading.Event | None = None,
    ) -> CommandOutput:
        """Execute a command synchronously; `env` replaces what it would inherit, if given.

        Once `cancel` is set the command is killed, its whole group, and its output says it was
        `abandoned` (0.38.2): only a batch of the red check's runs passes one.
        """
        ...


@runtime_checkable
class InputCommandRunner(CommandRunner, Protocol):
    """A `CommandRunner` that can also give a command its input: what the agent's backend needs.

    Verification commands never read one, so only the backend's runner has to offer it.
    """

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None = None,
        env: Mapping[str, str] | None = None,
        stdin: str | None = None,
        *,
        cancel: threading.Event | None = None,
    ) -> CommandOutput:
        """As `CommandRunner.run`; `stdin` is what the command reads, whatever its size.

        Without it the command reads nothing. A text that grows with the project goes here, never
        in an argument: Linux caps each argument at 128 KiB (`MAX_ARG_STRLEN`).
        """
        ...


@dataclass(frozen=True)
class ServiceLaunch:
    """What the host needs to start one instance of a service and to stop it, also alone.

    `env` is whole: the guard inherits nothing. `workdir` is the instance's own directory, where
    the guard runs; `cwd` is where `start` and `stop` run, the clone. `ports` are the ones the
    host handed for it, which it hands to nobody else until the instance stops.
    """

    start: tuple[str, ...]
    stop: tuple[str, ...] | None
    cwd: Path
    env: Mapping[str, str]
    log: Path
    workdir: Path
    detached: bool = False
    stop_timeout_s: int = 30
    ports: tuple[int, ...] = ()


@dataclass(frozen=True)
class ServiceHandle:
    """A running instance, as the host knows it: `key` is opaque, `pid` only a fact for logs."""

    key: int
    pid: int


class ServiceHost(Protocol):
    """Keeps a long-running command alive between verification commands, and ends it, also
    when Lictor dies: every wait it makes is bounded, and so is its stop."""

    def free_ports(self, count: int) -> tuple[int, ...]:
        """Ports nobody listens on, distinct, and not handed to a running instance."""
        ...

    def start(self, launch: ServiceLaunch) -> ServiceHandle | NotStarted: ...

    def alive(self, handle: ServiceHandle) -> bool:
        """Whether the instance is still what it was started as, without waiting."""
        ...

    def stop(self, handle: ServiceHandle) -> StopReport:
        """Run its `stop`, end its whole group, and release its ports."""
        ...


class ServiceGate(Protocol):
    """What whoever runs verification commands sees of the services of one clone.

    `before` gives a command the variables of the services it needs, starting or resetting them
    first, or the first of them that isn't there; `after` tells the session the command ended,
    and says if a service it needed died meanwhile.
    """

    def before(self, consumer: str) -> Mapping[str, str] | ServiceDown: ...

    def after(self, consumer: str) -> ServiceDown | None: ...

    @property
    def uses(self) -> tuple[ServiceUse, ...]: ...


class ServiceOpener(Protocol):
    """Opens the services of a clone for some commands, and closes them all when it ends."""

    def services(
        self,
        tree: Path,
        consumers: Sequence[Consumer],
        log_dir: Path,
        extra_env: Mapping[str, str] | None = None,
    ) -> AbstractContextManager[ServiceGate]:
        """The services of `tree` for `consumers`, their logs in `log_dir`; `extra_env` goes over
        each service's environment, as `run` puts it over a command's."""
        ...


class VerificationCommands(ServiceOpener, Protocol):
    """Where a run's verification commands run: an environment of their own, guarded by a hash.

    `installed_plugins` is what the commands load: the profile's and what its `plugins_command`
    found, none if it declares no command. A control can only need a plugin when it does.
    """

    @property
    def installed_plugins(self) -> tuple[str, ...]: ...

    def ensure(self, run_id: str) -> str | None:
        """Build it if needed; say what changed under the last commands, if anything."""
        ...

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None,
        extra_env: Mapping[str, str] | None = None,
        *,
        cancel: threading.Event | None = None,
    ) -> CommandOutput:
        """Run a verification command inside the environment; `extra_env` is Lictor's own, and
        `cancel` abandons it, as `CommandRunner.run` says."""
        ...


class ReportReader[R](Protocol):
    """Reads what a command left at its report path, as facts; it never judges (ADR-0009).

    Nothing at the path is a `MissingReport`; anything there that can't be read as this kind of
    report is an `InvalidReport` with its reason. It never raises because of what the file holds.
    """

    def read(self, path: Path) -> ReportOf[R]: ...


class CiReader(Protocol):
    """Reads the commands of the project's CI from a tree: its workflows and its pre-commit.

    It reads files and runs nothing; a file it can't read is named in `unreadable`, never raised.
    """

    def read(self, root: Path) -> CiSteps: ...


@dataclass(frozen=True)
class ReportReaders:
    """One reader per format that leaves a report; `exit-code` leaves none and needs no reader."""

    junit: ReportReader[JUnitReport]
    coverage: ReportReader[CoverageReport]
    mutation: ReportReader[MutationReport]
    complexity: ReportReader[ComplexityReport]
    lizard: ReportReader[ComplexityReport]  # the same kind, as lizard writes it (0.36.0)
    duplication: ReportReader[DuplicationReport]
    api: ReportReader[ApiReport]
    structure: ReportReader[StructureReport]


@runtime_checkable
class SpecSource(Protocol):
    """Abstraction for discovering, parsing, and sealing Gherkin specification scenarios."""

    def load(self, features_dir: Path) -> list[Scenario]:
        """Load and validate all scenarios from the given directory."""
        ...

    def steps(self, features_dir: Path) -> dict[str, tuple[ScenarioStep, ...]]:
        """The steps of each scenario by its ID, its backgrounds' first, in the order they run."""
        ...

    def problems(self, features_dir: Path) -> list[SpecProblem]:
        """Every problem of the features, warnings included; `load` refuses the blocking ones."""
        ...

    def spec_hashes(self, text: str) -> dict[str, str]:
        """Hash each tagged scenario of a feature's text; what can't be read is left out."""
        ...

    def verify_seal(self, project_root: Path, driver_paths: Sequence[str]) -> bool:
        """Verify that current features and driver files match .lictor/seal.json."""
        ...

    def scenario_text(self, project_root: Path, scenario: Scenario) -> str:
        """The scenario's own text with its backgrounds; only its header if it can't be found."""
        ...

    def write_seal(
        self,
        project_root: Path,
        run_id: str,
        driver_paths: Sequence[str],
        source_root: Path | None = None,
        unproved: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        """Hash `source_root`, or the project, and write the seal to .lictor/seal.json, with the
        tests the driver was sealed without (`unproved`, by scenario, with their kind)."""
        ...

    def read_seal_unproved(self, project_root: Path) -> dict[str, str]:
        """The tests the driver of .lictor/seal.json was sealed without, with their kind."""
        ...


@dataclass(frozen=True)
class AuditSink:
    """Audit sink grouping EventLog and Clock dependencies."""

    event_log: EventLog
    clock: Clock


@dataclass(frozen=True)
class ProfileInitConfig:
    """Configuration payload and gitignore entries for project initialization."""

    profile_name: str
    gitignore_entries: Sequence[str]
    config_json: str
    model: str = ""
    hints: str = ""
    # What the profile leaves to the person to write in `lictor.json` (ADR-0020), and how mature
    # the profile is: `init` says both.
    to_write: Sequence[str] = ()
    status: str = "stable"


@runtime_checkable
class ConfigInitializer(Protocol):
    """Abstraction for detecting profiles and generating project configuration."""

    def generate_config(
        self,
        project_root: Path,
        profile_name: str | None = None,
        model: str | None = None,
    ) -> ProfileInitConfig:
        """Generate project configuration JSON and gitignore entries from profile."""
        ...


class ProfileCatalog(Protocol):
    """What this version's skills say, and its profiles as they need them, read when asked."""

    def names(self) -> Sequence[str]:
        """Every profile's name, sorted."""
        ...

    def skill_text(self, name: str, part: str | None = None) -> str:
        """The body of the skill `name`, or one of its parts.

        Raises `ConfigError` for a skill or a part this version doesn't have.
        """
        ...

    def profile_text(self, name: str, suffix: str) -> str | None:
        """The profile's `<name>.<suffix>.md`, its part of a skill, or None if it has none."""
        ...

    def requested(self, name: str) -> str:
        """The name of the profile `name` asks for, as `lictor init --profile` would take it.

        Raises `ConfigError` for an unknown profile or a version this one isn't.
        """
        ...

    def detected(self, project_root: Path) -> str | None:
        """The profile `lictor init` would choose in `project_root`, or None."""
        ...
