"""Immutable domain models and value objects for Lictor."""

import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Final, Literal, get_args

from lictor.domain.departures import parse_departures
from lictor.domain.entry_points import EntryFacts, parse_entered, parse_states
from lictor.domain.errors import SpecError

_TAG_PATTERN = re.compile(r"^@[A-Z][A-Z0-9]*-[0-9]+$")
_ID_PATTERN = re.compile(r"^[A-Z][A-Z0-9]*-[0-9]+$")


@dataclass(frozen=True)
class ScenarioId:
    """Strictly validated Gherkin scenario identifier.

    Canonical format matches [A-Z][A-Z0-9]*-[0-9]+ (e.g. 'IVA-001').
    Associated Gherkin tag matches @[A-Z][A-Z0-9]*-[0-9]+ (e.g. '@IVA-001').
    """

    value: str

    def __init__(self, value: str) -> None:
        if not isinstance(value, str):
            raise SpecError(f"Scenario ID must be a string, got {type(value).__name__}")

        raw = value.strip()
        if raw.startswith("@"):
            if not _TAG_PATTERN.match(raw):
                raise SpecError(f"Invalid scenario ID or tag: {value!r}")
            raw = raw[1:]
        elif not _ID_PATTERN.match(raw):
            raise SpecError(f"Invalid scenario ID or tag: {value!r}")

        object.__setattr__(self, "value", raw)

    @classmethod
    def from_tag(cls, tag: str) -> "ScenarioId":
        """Instantiate ScenarioId from a Gherkin tag like '@IVA-001'."""
        if not isinstance(tag, str) or not _TAG_PATTERN.match(tag.strip()):
            raise SpecError(f"Invalid scenario ID or tag: {tag!r}")
        return cls(tag.strip())

    @property
    def tag(self) -> str:
        """Gherkin tag format, e.g. '@IVA-001'."""
        return f"@{self.value}"

    @property
    def normalized(self) -> str:
        """Normalized string for matching test names, e.g. 'iva_001'.

        Converts to lowercase and replaces non-alphanumeric chars with '_'.
        """
        return re.sub(r"[^a-z0-9]+", "_", self.value.lower()).strip("_")

    def __str__(self) -> str:
        return self.value

    def __repr__(self) -> str:
        return f"ScenarioId({self.value!r})"


@dataclass(frozen=True)
class Scenario:
    """A single specification scenario."""

    id: ScenarioId
    name: str
    file: str
    line: int
    spec_hash: str = ""  # what the scenario demands, without names, tags or comments

    def __post_init__(self) -> None:
        if not isinstance(self.id, ScenarioId):
            object.__setattr__(self, "id", ScenarioId(self.id))


@dataclass(frozen=True)
class Tokens:
    """Token accounting across input, output, and prompt caching."""

    input: int = 0
    output: int = 0
    cache_read: int = 0
    cache_write: int = 0

    def __add__(self, other: "Tokens") -> "Tokens":
        if not isinstance(other, Tokens):
            return NotImplemented
        return Tokens(
            input=self.input + other.input,
            output=self.output + other.output,
            cache_read=self.cache_read + other.cache_read,
            cache_write=self.cache_write + other.cache_write,
        )


@dataclass(frozen=True)
class Totals:
    """Accumulator for tokens, cost, and execution durations."""

    tokens: Tokens = field(default_factory=Tokens)
    cost_usd: float = 0.0
    agent_duration_ms: int = 0
    verify_duration_ms: int = 0

    def add_agent(
        self,
        tokens: Tokens,
        cost_usd: float | None,
        duration_ms: int,
    ) -> "Totals":
        return Totals(
            tokens=self.tokens + tokens,
            cost_usd=self.cost_usd + (cost_usd or 0.0),
            agent_duration_ms=self.agent_duration_ms + duration_ms,
            verify_duration_ms=self.verify_duration_ms,
        )

    def add_verify(self, duration_ms: int) -> "Totals":
        return Totals(
            tokens=self.tokens,
            cost_usd=self.cost_usd,
            agent_duration_ms=self.agent_duration_ms,
            verify_duration_ms=self.verify_duration_ms + duration_ms,
        )

    def __add__(self, other: "Totals") -> "Totals":
        if not isinstance(other, Totals):
            return NotImplemented
        return Totals(
            tokens=self.tokens + other.tokens,
            cost_usd=self.cost_usd + other.cost_usd,
            agent_duration_ms=self.agent_duration_ms + other.agent_duration_ms,
            verify_duration_ms=self.verify_duration_ms + other.verify_duration_ms,
        )


AgentRole = Literal["driver", "implement", "refactor"]
# The one list of the roles: each per-role type has a field of each, in this order (a test holds
# it), so a new role is a new entry here and a field in each.
AGENT_ROLES: Final[tuple[AgentRole, ...]] = get_args(AgentRole)
# The effort a role's call asks of the model, the values the backend's `--effort` takes.
Effort = Literal["low", "medium", "high", "xhigh", "max"]
EFFORTS: Final[tuple[Effort, ...]] = get_args(Effort)
# How the reports and `doctor` name each role, in Spanish: a key for each of `AGENT_ROLES`.
ROLE_TEXT: Final[Mapping[AgentRole, str]] = {
    "driver": "driver",
    "implement": "implementación",
    "refactor": "refactor",
}


def role_text(role: str) -> str:
    """How a role read from the journal is named: its text, or itself if no role has it."""
    return next((text for known, text in ROLE_TEXT.items() if known == role), role)


_FILE_MODES = ("100644", "100755")
_LINK_MODE = "120000"


@dataclass(frozen=True)
class TreeEntry:
    """A path of a commit's tree with its git mode."""

    path: str
    mode: str

    @property
    def is_file(self) -> bool:
        return self.mode in _FILE_MODES

    @property
    def is_link(self) -> bool:
        return self.mode == _LINK_MODE


@dataclass(frozen=True)
class ModelChoice:
    """The model a role's calls use, and the effort they ask of it."""

    model: str
    effort: Effort | None = None  # None: the backend's own effort, nothing asked


@dataclass(frozen=True)
class RoleModels:
    """The model and the effort of each role's calls: every role may have its own.

    The driver writes the tests of a whole phase, the implementer one scenario and the refactor
    tidies a green: a cheaper model or a lower effort may do for some, and the report sets each
    role's cost by its model, so that runs with different choices can be compared.
    """

    driver: ModelChoice
    implement: ModelChoice
    refactor: ModelChoice

    def for_role(self, role: AgentRole) -> ModelChoice:
        """The model and the effort of a call of `role`."""
        if role == "driver":
            return self.driver
        if role == "implement":
            return self.implement
        return self.refactor


@dataclass(frozen=True)
class TurnLimits:
    """How many model calls each role's call may make, the unit of `AgentTask.max_turns`.

    One limit per role: the driver writes the tests of a whole phase and grows with it, the
    implementer one scenario, and the refactor is optional and needs no margin.
    """

    driver: int = 100
    implement: int = 80
    refactor: int = 40

    def for_role(self, role: AgentRole) -> int:
        """The limit of a call of `role`."""
        if role == "driver":
            return self.driver
        if role == "implement":
            return self.implement
        return self.refactor


@dataclass(frozen=True)
class AgentTask:
    """Task passed to an agent executor."""

    role: AgentRole
    prompt: str
    prompt_sha: str
    cwd: Path
    model: str
    allowed_tools: Sequence[str]
    max_turns: int
    timeout_s: int
    raw_path: Path
    # The scenarios due in the verification of this call (ADR-0026), which its process gets as
    # `LICTOR_DUE` so its own run of the tests gives what Lictor's does; None: it gets none.
    due: Sequence[str] | None = None
    effort: Effort | None = None  # the role's effort, as `--effort`; None: the backend's own
    # Lictor's own skills, which the backend keeps out of the call by the means of its CLI.
    excluded_skills: Sequence[str] = ()
    phase: str | None = None  # the call's phase, as the journal names it (the consolidation's)

    def __post_init__(self) -> None:
        object.__setattr__(self, "allowed_tools", tuple(self.allowed_tools))
        object.__setattr__(self, "excluded_skills", tuple(self.excluded_skills))
        if self.due is not None:
            object.__setattr__(self, "due", tuple(self.due))
        object.__setattr__(self, "cwd", Path(self.cwd))
        object.__setattr__(self, "raw_path", Path(self.raw_path))


# `not_started`: the backend's process couldn't be launched, so no model was ever called.
AgentStatus = Literal["ok", "error", "auth", "max_turns", "rate_limited", "timeout", "not_started"]
# The statuses of a call whose agent finished its turn: only then did it stop of its own accord.
# A refactor that finished and changed nothing had nothing to improve (ADR-0010), and an attempt
# that finished, changed nothing and declared nothing is idle (amendment of ADR-0004, 0.36.0).
FINISHED_TURN: Final[frozenset[str]] = frozenset({"ok"})
# What a call means for the run, once its status and what it left in the copy are read.
AgentSignal = Literal["ok", "spec_conflict", "rate_limited", "unavailable", "error", "rejected"]
CostKind = Literal["notional_subscription", "estimated"]
# Why the backend refused a tool call, reduced by its adapter from what the backend says: one of
# Lictor's own denials, the permission mode (a granted command reaching outside the copy), a rule
# of the person's, a hook of the person's, or a reason the adapter doesn't know (0.37.0, C3).
DenialCause = Literal["lictor", "mode", "person_rule", "hook", "unknown"]
DENIAL_CAUSES: Final[tuple[DenialCause, ...]] = get_args(DenialCause)


@dataclass(frozen=True)
class PermissionDenial:
    """A tool call the agent attempted and the backend refused.

    `target` is what was refused (for Bash, the command as the backend judged it, after any hook);
    `asked` is the command the model asked for in that call, joined by `tool_use_id`, empty when
    the stream doesn't hold it.
    """

    tool: str
    target: str = ""
    tool_use_id: str = ""
    asked: str = ""
    by_subagent: bool = False
    cause: DenialCause = "unknown"


@dataclass(frozen=True)
class ConflictDeclaration:
    """What an agent wrote after `LICTOR: SPEC_CONFLICT`: its text, and its fields when it has
    the shape asked for; `domain/declared_conflict.py` reads and judges it."""

    text: str
    readable: bool
    scenarios: tuple[str, ...] = ()
    rules: tuple[str, ...] = ()
    driver: tuple[str, ...] = ()
    reason: str = ""


@dataclass(frozen=True)
class OpenDeclaration:
    """What an agent wrote after `LICTOR: OPEN`: the id-to-reason pairs of its JSON object;
    `domain/declared_open.py` reads and judges it. Only a person reads the reasons."""

    reasons: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Decision:
    """Something an agent chose where the specification is silent; `where`, a relative path."""

    what: str
    where: str = ""


@dataclass(frozen=True)
class DecidedDeclaration:
    """What an agent wrote after `LICTOR: DECIDED`: `domain/declared_decisions.py` reads it.
    `malformed`: the line, or an entry of it, didn't have the shape asked for."""

    decisions: tuple[Decision, ...] = ()
    malformed: bool = False


@dataclass(frozen=True)
class HarnessPlugin:
    """A plugin the harness loaded, without its path: that holds the person's home."""

    name: str
    source: str = ""
    version: str = ""


@dataclass(frozen=True)
class McpServer:
    """An MCP server the harness declared; `status` is the one at start, out of the digest."""

    name: str
    source: str = ""
    status: str = ""


@dataclass(frozen=True)
class HarnessDeclaration:
    """What the backend declared about the person's harness when the call started.

    `local_files` are the paths the run brought to the copy from the person's checkout, with the
    sha256 of each, as `(path, sha)` pairs. The `account_*` fields are what came with the
    account's session rather than from a file (synced plugins with their skills and servers, the
    account's connectors, an origin the adapter doesn't know): they come and go between calls,
    so they are recorded and never hashed (D2). The adapter splits them, knowing the backend's
    vocabulary.
    """

    cli_version: str = ""
    model: str = ""
    permission_mode: str = ""
    skills: tuple[str, ...] = ()
    agents: tuple[str, ...] = ()
    plugins: tuple[HarnessPlugin, ...] = ()
    mcp_servers: tuple[McpServer, ...] = ()
    memory: bool = False
    api_key_source: str = ""
    additional_directories: tuple[str, ...] = ()
    sandbox: str = ""
    output_style: str = ""
    local_files: tuple[tuple[str, str], ...] = ()
    account_plugins: tuple[HarnessPlugin, ...] = ()
    account_mcp_servers: tuple[McpServer, ...] = ()
    account_skills: tuple[str, ...] = ()


@dataclass(frozen=True)
class ModelUsage:
    """What one model of a call spent, its subagents' included: the backend's own count."""

    model: str
    cost_usd: float = 0.0
    tokens: Tokens = field(default_factory=Tokens)


@dataclass(frozen=True)
class HookRuns:
    """How many times a hook of the harness ran in a call, and how many of those rewrote the
    tool's input."""

    name: str
    runs: int = 0
    rewrote: int = 0


@dataclass(frozen=True)
class AgentResult:
    """Result returned by an agent executor."""

    status: AgentStatus
    conflict: ConflictDeclaration | None = None  # the last one its answer declared
    text: str = ""
    session_id: str | None = None
    turns: int = 0  # the main loop's model calls, the unit of `AgentTask.max_turns`
    duration_ms: int = 0
    tokens: Tokens = field(default_factory=Tokens)
    cost_usd: float | None = None
    cost_kind: CostKind = "notional_subscription"
    raw_path: Path | None = None
    permission_denials: tuple[PermissionDenial, ...] = ()
    exit_code: int | None = None
    stderr_path: Path | None = None
    cli_version: str = ""  # as the backend reported it when the call started
    bash_commands: tuple[str, ...] = ()  # what the agent gave Bash, in order, refused or not
    declared_open: OpenDeclaration | None = None  # the last `LICTOR: OPEN` its answer wrote
    decided: DecidedDeclaration | None = None  # the last `LICTOR: DECIDED` its answer wrote
    # What the person's harness declared when the call started (0.37.0); None: nothing declared.
    harness: HarnessDeclaration | None = None
    # The subagents' model calls, by model, apart from `turns`: no limit of Lictor's counts them.
    subagent_turns: tuple[tuple[str, int], ...] = ()
    # The cost and tokens of each model, when more than one model worked or a subagent did.
    model_usage: tuple[ModelUsage, ...] = ()
    hooks: tuple[HookRuns, ...] = ()  # the harness's hooks that ran, by name
    backgrounded: bool = False  # a subagent ran in the background despite Lictor turning it off
    # The context the main loop's first model call read, in tokens (input and cache): what the
    # prompt, the instructions and the harness weigh together before any work.
    context_at_start: int = 0
    # The context window the backend declared for the main loop's model, in tokens (0.38.2);
    # 0: it declared none.
    context_window: int = 0


@dataclass(frozen=True)
class Health:
    """CLI and authentication health check result."""

    ok: bool
    cli_version: str
    auth_status: str
    message: str | None = None


PreconditionKind = Literal["config", "repository", "environment"]


@dataclass(frozen=True)
class PreconditionProblem:
    """Something that keeps a command from starting, and who has to fix it.

    `config` and `repository` are fixed in the project; `environment` is fixed on the machine.
    """

    kind: PreconditionKind
    message: str


@dataclass(frozen=True)
class MutationScore:
    """Mutants of a mutation run by outcome, and the share the tests killed."""

    killed: int = 0
    survived: int = 0
    timeout: int = 0
    no_tests: int = 0
    suspicious: int = 0
    segfault: int = 0
    skipped: int = 0
    total: int = 0
    percent: float = 0.0
    kind: Literal["mutation"] = "mutation"


@dataclass(frozen=True)
class CoverageScore:
    """Lines and branches the tests ran, and the share of both together, as coverage.py counts."""

    covered_lines: int = 0
    num_statements: int = 0
    covered_branches: int = 0
    num_branches: int = 0
    percent: float = 0.0
    kind: Literal["coverage"] = "coverage"


# What a control's report scores; `kind` tells them apart once in the journal.
Score = MutationScore | CoverageScore


@dataclass(frozen=True)
class CommandOutput:
    """Captured output of a system process execution."""

    returncode: int
    stdout: str
    stderr: str
    duration_ms: int = 0
    timed_out: bool = False  # killed for running out of time; the returncode says nothing then
    started: bool = True  # False when the command couldn't even start, e.g. it wasn't found
    errno: int | None = None  # the system's error when it couldn't start (E2BIG, ENOENT...)
    # Killed because its batch was given up elsewhere (0.38.2): it says nothing of what it ran.
    abandoned: bool = False


# Properties a profile's runner may attach to each test case. Lictor names them, not the tool.
FAILURE_PROPERTY = "lictor.failure"  # assertion | not_implemented | impostor | error
ORIGIN_PROPERTY = "lictor.origin"  # innermost frame of the failure, relative to the project
FRAME_PROPERTY = "lictor.frame"  # last frame of the failure inside the project, relative to it
LINE_PROPERTY = "lictor.line"  # the line of that frame, from 1
# The statements the failure was raised in, one per frame of the project from the step's own:
# `file:line:fed,lines;…`, each with the lines of its function that load what it binds (F85).
STATEMENT_PROPERTY = "lictor.statement"
INTERFACE_CALLS_PROPERTY = "lictor.interface.calls"  # calls from the driver to the interface
INTERFACE_ALTERED_PROPERTY = "lictor.interface.altered"  # those whose result the impostor altered
# Of those, the ones whose real result was None, as an order that only changes the state returns.
INTERFACE_ALTERED_NONE_PROPERTY = "lictor.interface.altered_none"
# Calls the driver made through a library, never altered: the project calling the interface after
# the driver entered it through a library, and a library calling a function the driver handed it.
INTERFACE_VIA_PROPERTY = "lictor.interface.via"
INTERFACE_HANDED_PROPERTY = "lictor.interface.handed"
INTERFACE_ENTRY_PROPERTY = "lictor.interface.entry"  # by step: the libraries, comma-separated
# What the control run saw of the declared entry points (ADR-0029): the entries, `index:kind:id`;
# the index of the last step that began, -1 if none; and each point's state, `id:state`.
INTERFACE_ENTERED_PROPERTY = "lictor.interface.entered"
INTERFACE_LAST_STEP_PROPERTY = "lictor.interface.last_step"
INTERFACE_ENTRIES_PROPERTY = "lictor.interface.entries"
# What the control run's steps opened or launched, as JSON: from their own thread, and from others.
INTERFACE_LEFT_PROPERTY = "lictor.interface.left"
INTERFACE_LEFT_OTHER_PROPERTY = "lictor.interface.left_other"
SCENARIO_PROPERTY = "lictor.scenario"  # tags of the Gherkin scenario the test executed
FEATURE_PROPERTY = "lictor.feature"  # its feature file, relative to the project
STEP_PROPERTY = "lictor.step"  # the kind of Gherkin step the failure was raised in
# The driver's calls to the interface, numbered from 0 in each test: those that raised unaltered,
# and those whose exception the impostor swallowed or replaced, with their step (`3:then`).
INTERFACE_RAISED_AT_PROPERTY = "lictor.interface.raised_at"
INTERFACE_SWALLOWED_AT_PROPERTY = "lictor.interface.swallowed_at"
# Each call of the driver's, in a run that traces them: `step:function:hash.hash` (ADR-0016).
INTERFACE_TRACE_PROPERTY = "lictor.interface.trace"
GHERKIN_VALUES_PROPERTY = "lictor.gherkin.values"  # the values the Then steps got from the Gherkin
GHERKIN_ALTERABLE_PROPERTY = "lictor.gherkin.alterable"  # which of them could be changed
GHERKIN_SHOWN_PROPERTY = "lictor.gherkin.shown"  # JSON: [step, parameter, value] of each such
GHERKIN_UNREAD_PROPERTY = "lictor.gherkin.unread"  # JSON: [step, parameter, value] of each unread
GHERKIN_UNRECEIVED_PROPERTY = "lictor.gherkin.unreceived"  # extracted, not taken by the step
GHERKIN_ALTERED_PROPERTY = "lictor.gherkin.altered"  # "1" if the run changed the value it was told
# The same of the values the Given steps got, when the impostor of the Gherkin was told them (S55).
GHERKIN_GIVEN_ALTERABLE_PROPERTY = "lictor.gherkin.given.alterable"
GHERKIN_GIVEN_SHOWN_PROPERTY = "lictor.gherkin.given.shown"  # JSON: [step, parameter, value] each
GHERKIN_GIVEN_ALTERED_PROPERTY = "lictor.gherkin.given.altered"
INTERFACE_OPAQUE_PROPERTY = "lictor.interface.opaque"  # traced calls with an object of no value
# The steps of the test's scenario no definition matches, as JSON: `[keyword, line, text]` each,
# found before the first step runs, so a failure in an earlier step doesn't hide them.
UNDEFINED_STEP_PROPERTY = "lictor.undefined_step"

# The kinds of a Gherkin step, as the runner names them: «And» and «But» take the one before.
Step = Literal["given", "when", "then"]
STEPS: tuple[Step, ...] = ("given", "when", "then")
InterfaceCount = Literal["calls", "altered", "via", "handed"]
_INTERFACE_PROPERTIES: Mapping[InterfaceCount, str] = {
    "calls": INTERFACE_CALLS_PROPERTY,
    "altered": INTERFACE_ALTERED_PROPERTY,
    "via": INTERFACE_VIA_PROPERTY,
    "handed": INTERFACE_HANDED_PROPERTY,
}


def step_property(name: str, step: Step) -> str:
    """The property that counts, for one kind of step, what `name` counts for the whole test."""
    return f"{name}.{step}"


def _count(value: str) -> int:
    """Read a count a plugin reported; anything that isn't one counts as nothing."""
    return int(value) if value.isascii() and value.isdigit() else 0


def _entries(value: str) -> tuple[str, ...]:
    return tuple(entry for entry in value.split(",") if entry)


def _number(value: str) -> bool:
    """Whether a plugin reported a whole number: ASCII digits only, never `٣` or `-1`."""
    return value.isascii() and value.isdigit()


def _numbers(value: str) -> tuple[int, ...]:
    return tuple(int(n) for n in _entries(value) if _number(n))


@dataclass(frozen=True)
class Statement:
    """A statement a failure went through: its file, its first line, and what it feeds.

    `feeds` are the first lines of the statements of the same function that load a name this one
    binds, followed from one to the next: `root = parse(x)` feeds `assert root.find(…) == v`.
    """

    path: str
    line: int
    feeds: frozenset[int] = frozenset()


def statements_text(chain: Sequence[Statement]) -> str:
    """The statements as the plugin reports them, which `statements_from_text` reads back."""
    return ";".join(f"{s.path}:{s.line}:{','.join(str(n) for n in sorted(s.feeds))}" for s in chain)


def statements_from_text(value: str) -> tuple[Statement, ...]:
    """The statements a plugin reported, up to the first it didn't say whole."""
    found: list[Statement] = []
    for entry in value.split(";"):
        parts = entry.rsplit(":", 2)  # from the right: the path is what is left
        if len(parts) != len(fields(Statement)) or not parts[0] or not _number(parts[1]):
            break
        path, line, fed = parts
        found.append(Statement(path, int(line), frozenset(_numbers(fed))))
    return tuple(found)


@dataclass(frozen=True)
class StepValue:
    """A value of the Gherkin a step got: the step, its parameter, the value (as a Then's that it
    never reads or that can be changed, or a Given's that reaches no call to the interface)."""

    step: str
    parameter: str
    value: str


@dataclass(frozen=True)
class StepCounts:
    """A count of one test, split by the kind of step it happened in, and what fell outside one."""

    given: int = 0
    when: int = 0
    then: int = 0
    outside: int = 0

    @property
    def from_when(self) -> int:
        """What happened from the When on: what a step that acts and one that checks did."""
        return self.when + self.then


@dataclass(frozen=True)
class GivenReport:
    """What the impostors said of a test's Given values, when told to weigh them (S55): each value,
    in order, which the Gherkin's could change, whether the run changed the one told, and how many
    traced calls carried an object the trace could only name by its class."""

    values: tuple[StepValue, ...] = ()
    alterable: tuple[int, ...] = ()
    altered: bool = False
    opaque_calls: int = 0

    @classmethod
    def of(cls, properties: Mapping[str, str]) -> "GivenReport":
        """Read from a test's properties, as the two impostors wrote them."""
        return cls(
            _step_values(properties.get(GHERKIN_GIVEN_SHOWN_PROPERTY)),
            _numbers(properties.get(GHERKIN_GIVEN_ALTERABLE_PROPERTY, "")),
            properties.get(GHERKIN_GIVEN_ALTERED_PROPERTY, "") == "1",
            _count(properties.get(INTERFACE_OPAQUE_PROPERTY, "")),
        )


def _step_values(text: str | None) -> tuple[StepValue, ...]:
    """The values a plugin listed as JSON, `[step, parameter, value]` each; none if it listed
    none or can't be read."""
    try:
        raw = json.loads(text or "[]")
    except ValueError:
        return ()
    if not isinstance(raw, list):
        return ()
    return tuple(
        StepValue(*entry)
        for entry in raw
        if isinstance(entry, list)
        and len(entry) == len(fields(StepValue))
        and all(isinstance(part, str) for part in entry)
    )


@dataclass(frozen=True)
class UndefinedStep:
    """A step of a scenario that no step definition matches, as the feature file has it."""

    keyword: str
    line: int
    text: str

    def __str__(self) -> str:
        return f"«{self.keyword} {self.text}» (línea {self.line})"


def _undefined_step(entry: object) -> UndefinedStep | None:
    """One entry, `[keyword, line, text]`; None if it isn't that."""
    if not isinstance(entry, list) or len(entry) != len(fields(UndefinedStep)):
        return None
    keyword, line, step = entry
    if isinstance(keyword, str) and isinstance(line, int) and isinstance(step, str):
        return UndefinedStep(keyword, line, step)
    return None


def undefined_steps_from_text(text: str) -> tuple[UndefinedStep, ...]:
    """The undefined steps a plugin listed as JSON; none if it listed none or can't be read."""
    try:
        raw = json.loads(text or "[]")
    except ValueError:
        return ()
    if not isinstance(raw, list):
        return ()
    return tuple(step for step in map(_undefined_step, raw) if step is not None)


def _step_index(text: str) -> int:
    """The index of a step, from 0; -1 if there is none or it can't be read."""
    return int(text) if text.isascii() and text.isdigit() else -1


class _Reported[T]:
    """What a plugin reported of a test case under one name, read as one kind of value."""

    def __init__(self, name: str, parse: Callable[[str], T]) -> None:
        self._name, self._parse = name, parse

    def __get__(self, case: "TestCaseResult", owner: type | None = None) -> T:
        return self._parse(case.properties.get(self._name, ""))


@dataclass(frozen=True)
class TestCaseResult:
    """Outcome of an individual test case."""

    name: str
    classname: str = ""
    status: Literal["passed", "failure", "error", "skipped"] = "passed"
    message: str | None = None
    details: str | None = None
    properties: Mapping[str, str] = field(default_factory=dict)
    # The `type` a report gives a skip: an expected failure is also reported as one (ADR-0026).
    skip_type: str | None = None
    # How long the case took, as its report says; absent, unreadable or negative is None, never 0.
    seconds: float | None = None
    # The services Lictor had started for the run, by the port it gave each (ADR-0031): Lictor's
    # word, never the report's.
    services: Mapping[int, str] = field(default_factory=dict)

    @property
    def failure_kind(self) -> str:
        """What kind of failure the runner saw, or "" if it didn't say."""
        return self.properties.get(FAILURE_PROPERTY, "")

    @property
    def origin(self) -> str:
        """Where the failure was raised, or "" if outside the project or not reported."""
        return self.properties.get(ORIGIN_PROPERTY, "")

    @property
    def frame(self) -> str:
        """The last frame of the failure inside the project, or "" if none is or it isn't said.

        An assertion the test runner raises for the test, as when an expected exception never
        came, has its innermost frame inside the runner: this is the test's own line.
        """
        return self.properties.get(FRAME_PROPERTY, "")

    @property
    def frame_line(self) -> int | None:
        """The line of `frame`, or None if it isn't said."""
        line = _count(self.properties.get(LINE_PROPERTY, ""))
        return line or None

    @property
    def statements(self) -> tuple[Statement, ...]:
        """The statements the failure was raised in, from the step's own inward (F85); empty when
        no step raised it or the plugin couldn't tell."""
        return statements_from_text(self.properties.get(STATEMENT_PROPERTY, ""))

    #: How many times the test called the interface, as the impostor counted them.
    interface_calls = _Reported(INTERFACE_CALLS_PROPERTY, _count)

    #: The steps of its scenario no definition matches (0.31.0): none if the plugin didn't say.
    undefined_steps = _Reported(UNDEFINED_STEP_PROPERTY, undefined_steps_from_text)

    #: How many results of those calls the impostor managed to alter.
    interface_altered = _Reported(INTERFACE_ALTERED_PROPERTY, _count)

    #: How many of the altered results were None: telling them apart says nothing of a test.
    interface_altered_none = _Reported(INTERFACE_ALTERED_NONE_PROPERTY, _count)

    @property
    def failed_step(self) -> Step | None:
        """The kind of step the failure was raised in, or None outside a step or not reported."""
        value = self.properties.get(STEP_PROPERTY, "")
        return next((step for step in STEPS if step == value), None)

    def interface_by_step(self, count: InterfaceCount) -> StepCounts:
        """What the impostor counted for this test, by step; `outside` is what no step holds."""
        name = _INTERFACE_PROPERTIES[count]
        given, when, then = (
            _count(self.properties.get(step_property(name, step), "")) for step in STEPS
        )
        total = _count(self.properties.get(name, ""))
        return StepCounts(given, when, then, max(total - given - when - then, 0))

    def interface_entries(self, steps: Sequence[Step]) -> tuple[str, ...]:
        """The libraries the driver called into from these steps, as the impostor named them."""
        found = {
            name
            for step in steps
            for name in self.properties.get(
                step_property(INTERFACE_ENTRY_PROPERTY, step), ""
            ).split(",")
            if name
        }
        return tuple(sorted(found))

    @property
    def interface_raised_at(self) -> frozenset[int]:
        """The driver's calls, by number, that raised with nothing altered."""
        return frozenset(_numbers(self.properties.get(INTERFACE_RAISED_AT_PROPERTY, "")))

    @property
    def interface_swallowed_at(self) -> tuple[tuple[int, Step | None], ...]:
        """The driver's calls whose exception the impostor swallowed or replaced, with the step."""
        found: list[tuple[int, Step | None]] = []
        for entry in _entries(self.properties.get(INTERFACE_SWALLOWED_AT_PROPERTY, "")):
            number, _, step = entry.partition(":")
            if number.isascii() and number.isdigit():
                found.append((int(number), next((s for s in STEPS if s == step), None)))
        return tuple(found)

    #: Each call of the driver's to the interface, in a run that traced them.
    interface_trace = _Reported(INTERFACE_TRACE_PROPERTY, _entries)

    #: The entry points the driver called, with the step it called each one from (ADR-0029).
    interface_entered = _Reported(INTERFACE_ENTERED_PROPERTY, parse_entered)

    #: The index of the last step that began, from 0: -1 if none did or the plugin didn't say.
    interface_last_step = _Reported(INTERFACE_LAST_STEP_PROPERTY, _step_index)

    #: What became of the call of each entry point the plugin was told, by its id.
    interface_entry_states = _Reported(INTERFACE_ENTRIES_PROPERTY, parse_states)

    #: The connections the steps opened and the processes they launched from their own thread.
    interface_left = _Reported(INTERFACE_LEFT_PROPERTY, parse_departures)

    #: The same of any other thread while a step ran: it may be nobody's.
    interface_left_other = _Reported(INTERFACE_LEFT_OTHER_PROPERTY, parse_departures)

    def entry_facts(self) -> EntryFacts | None:
        """What a run that observed the entry points saw of this test; None if none did."""
        if INTERFACE_LAST_STEP_PROPERTY not in self.properties:
            return None
        return EntryFacts(self.interface_entered, self.interface_last_step)

    #: How many values the Then steps received from the Gherkin, as its impostor counted.
    gherkin_values = _Reported(GHERKIN_VALUES_PROPERTY, _count)

    #: The numbers of those values the impostor of the Gherkin can change.
    gherkin_alterable = _Reported(GHERKIN_ALTERABLE_PROPERTY, _numbers)

    #: Those values, in the same order, as the control told them: none if the plugin didn't.
    gherkin_shown = _Reported(GHERKIN_SHOWN_PROPERTY, _step_values)

    #: The values a Then received from the Gherkin and its code never reads.
    gherkin_unread = _Reported(GHERKIN_UNREAD_PROPERTY, _step_values)

    @property
    def given(self) -> GivenReport:
        """What the impostors said of the values the Given steps received, when told them."""
        return GivenReport.of(self.properties)

    #: How many values the step's parser extracted that its function doesn't take.
    gherkin_unreceived = _Reported(GHERKIN_UNRECEIVED_PROPERTY, _count)

    @property
    def gherkin_altered(self) -> bool:
        """Whether the run changed the value of the Gherkin it was told to."""
        return self.properties.get(GHERKIN_ALTERED_PROPERTY, "") == "1"

    @property
    def scenario_tags(self) -> tuple[str, ...]:
        """Tags of the Gherkin scenario the test executed; empty if it executed none."""
        return tuple(self.properties.get(SCENARIO_PROPERTY, "").split())

    @property
    def feature(self) -> str:
        """Feature file of the scenario the test executed, or ""."""
        return self.properties.get(FEATURE_PROPERTY, "")


@dataclass(frozen=True)
class JournalDamage:
    """Lines of the journal that were skipped when reading it.

    `corrupt` lines aren't JSON: a write cut short, or an edit. `foreign` lines are JSON that no
    Lictor event looks like, which only someone else can have written. `older` are events of a
    shape this version no longer reads, left by an earlier one. A forged line with the exact shape
    of an event can't be told apart here, and is in no count.
    """

    corrupt: int = 0
    foreign: int = 0
    older: int = 0

    @property
    def total(self) -> int:
        return self.corrupt + self.foreign + self.older


@dataclass(frozen=True)
class RepoPin:
    """What a repository holds before untrusted code runs: its HEAD and its control files."""

    head: str
    files: dict[str, bytes] = field(default_factory=dict)


_SYMLINK_MODE = "120000"
_GITLINK_MODE = "160000"
DELETED_MODE = "000000"


@dataclass(frozen=True)
class Candidate:
    """A commit outside the branch: only what passes verification becomes green."""

    sha: str
    tree: str
    parent: str


@dataclass(frozen=True)
class TreeChange:
    """A path that differs from HEAD in a tree, with the mode it has there and the one it had."""

    path: str
    mode: str
    old_mode: str  # `000000` for a path HEAD doesn't have

    @property
    def is_link(self) -> bool:
        """Tell links and nested repositories: what they point to is not in the commit."""
        return self.mode in (_SYMLINK_MODE, _GITLINK_MODE)

    @property
    def is_deleted(self) -> bool:
        """Tell a path the tree no longer has."""
        return self.mode == DELETED_MODE

    @property
    def is_new(self) -> bool:
        """Tell a path HEAD didn't have."""
        return self.old_mode == DELETED_MODE


@dataclass(frozen=True)
class Event:
    """Event in CloudEvents 1.0 format."""

    id: str
    type: str
    source: str
    time: str
    data: dict[str, object]
    specversion: str = "1.0"
    runid: str | None = None
    scenarioid: str | None = None

    def to_dict(self) -> dict[str, object]:
        """Convert to a CloudEvents JSON-serializable dictionary."""
        res: dict[str, object] = {
            "specversion": self.specversion,
            "id": self.id,
            "source": self.source,
            "type": self.type,
            "time": self.time,
            "data": self.data,
        }
        if self.runid is not None:
            res["runid"] = self.runid
        if self.scenarioid is not None:
            res["scenarioid"] = self.scenarioid
        return res

    @classmethod
    def from_dict(cls, d: dict[str, object]) -> "Event":
        """Reconstruct an Event from a dictionary."""
        data_raw = d.get("data")
        data_dict: dict[str, object] = data_raw if isinstance(data_raw, dict) else {}
        runid_raw = d.get("runid")
        scenarioid_raw = d.get("scenarioid")
        return cls(
            specversion=str(d.get("specversion", "1.0")),
            id=str(d["id"]),
            source=str(d["source"]),
            type=str(d["type"]),
            time=str(d["time"]),
            runid=str(runid_raw) if runid_raw is not None else None,
            scenarioid=str(scenarioid_raw) if scenarioid_raw is not None else None,
            data=data_dict,
        )
