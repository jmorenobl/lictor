"""A verification control as the domain sees it, and how one control reads another's run.

The configuration resolves to these, in one conversion (ADR-0009, point 9); the run and
`lictor check` get them in the order they were declared. A control either runs a command
(`CommandControl`) or reads the run of another (`ReaderControl`, ADR-0008): coverage measured on
the run of the unit tests, which then runs once. The rules of that pairing live here: which
controls a reader may read, what command the read control runs, what `lictor check` adds to a
selection, and the steps a verification follows.
"""

import shlex
from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal

from lictor.domain.errors import ConfigError
from lictor.domain.model import ScenarioId
from lictor.domain.reports import ReportFormat
from lictor.domain.rules import minimum_text, missing_plugin
from lictor.domain.stages import ATTEMPT, CHECK, RUN, Stage, stage_rank
from lictor.domain.verdicts import VerdictRule

ControlMode = Literal["block", "measure"]
ACCEPTANCE_ID = "acceptance"
_ACCEPTANCE_LEVELS = frozenset({"L3", "ACCEPTANCE"})


@dataclass(frozen=True)
class CommandControl:
    """A control that runs a command and is judged by what that command left.

    `when_exists` skips it when that path is in neither HEAD nor what is verified; `when_plugin`,
    when the environment doesn't load that plugin. `min_score` only means something for a report
    with a score.
    """

    id: str
    level: str
    run: str
    report: ReportFormat
    mode: ControlMode = "block"
    stage: Stage = ATTEMPT
    empty_exit_codes: tuple[int, ...] = ()
    timeout_s: int = 600
    when_exists: str | None = None
    when_plugin: str | None = None
    min_score: float | None = None
    # How the agent measures this control by itself: verification never runs it (F55).
    agent_run: str | None = None
    # How the agent leaves done what this control checks, while it blocks every attempt (F83);
    # Lictor applies it once to an attempt this control is the first to block (S71).
    agent_fix: str | None = None
    # The complexity no function may exceed; only, and always, with a complexity report.
    limit: int | None = None
    # Whether the driver's commit passes it before the seal (G3); the person may say it can't.
    checks_driver: bool = True
    # Whether its check is granted to the agent by an exact rule, without `agent_tools` (S17).
    grants_agent: bool = True
    # The skipped cases `lictor check` admits of a JUnit report; an attempt admits any (S33).
    max_skipped: int | None = None
    # The services its command needs (0.38.1): Lictor starts them in its clone before it runs.
    needs: tuple[str, ...] = ()
    # The seconds its command should take: the suite's budget (0.38.0). A run only tells it; only
    # `lictor check` with the work closed fails it, after two runs above it.
    budget_s: int | None = None

    def __post_init__(self) -> None:
        if (self.report in COMPLEXITY_REPORTS) != (self.limit is not None):
            raise ConfigError(complexity_limit_message(self.id, self.report))

    @property
    def verdict_rule(self) -> VerdictRule:
        """What of this control decides its verdict."""
        return VerdictRule(self.report, self.timeout_s, self.empty_exit_codes, self.limit)


# The formats of a complexity report: Lictor's JSON, and lizard's CSV (0.36.0, ADR-0010).
COMPLEXITY_REPORTS: Final[frozenset[str]] = frozenset({"complexity", "lizard"})


def complexity_limit_message(control_id: str, report: str) -> str:
    """What a control is told when `limit` and a complexity report don't come together."""
    if report in COMPLEXITY_REPORTS:
        return (
            f"El control '{control_id}' con report='{report}' necesita limit: la complejidad "
            "que ninguna función puede superar"
        )
    return (
        f"El control '{control_id}' declara limit, que solo vale con report='complexity' o 'lizard'"
    )


@dataclass(frozen=True)
class ReaderControl:
    """A control that runs nothing: it scores the coverage the run of `reads` measured.

    `adds` are the arguments that control's command gets at its end while this reader runs where
    it is verified; its `{out}` is this reader's report. It has nothing of a run of its own: no
    timeout, no exit codes and no path, which are all its read control's.
    """

    id: str
    level: str
    reads: str
    adds: str
    report: Literal["coverage"] = "coverage"
    mode: ControlMode = "block"
    stage: Stage = ATTEMPT
    when_plugin: str | None = None
    min_score: float | None = None
    agent_run: str | None = None
    checks_driver: bool = True


type Control = CommandControl | ReaderControl


# The agent's commands (F83, ADR-0018): they come from the controls, never from a list of their own,
# which went out of date with every control a project changed.

REPORT_PLACEHOLDER: Final = "{out}"


def allowed_by(command: str, agent_tools: Sequence[str]) -> bool:
    """Tell whether the agent's tools let it run `command`, as the backend decides.

    A rule `Bash(<prefix>:*)` allows what starts with that prefix and `Bash(<command>)` that exact
    command. The command is judged as written, `{lictor_files}` included, as its rule is.
    """
    for tool in agent_tools:
        if not (tool.startswith("Bash(") and tool.endswith(")")):
            continue
        rule = tool[len("Bash(") : -1]
        if rule.endswith(":*") and command.startswith(rule[: -len(":*")]):
            return True
        if command == rule:
            return True
    return False


def bash_admits(agent_tools: Sequence[str]) -> str:
    """What the agent's Bash accepts, as its prompt says it: the prefixes, then the exact ones."""
    prefixes, exact = _bash_rules(agent_tools)
    started = ", ".join(f"`{p}`" for p in prefixes) or "ninguna"
    if not exact:
        return started
    return f"{started}, y estas órdenes tal cual: {', '.join(f'`{e}`' for e in exact)}"


def _bash_rules(agent_tools: Sequence[str]) -> tuple[list[str], list[str]]:
    """The prefixes of the `Bash(<p>:*)` rules and the exact commands of the others, each once."""
    rules = [tool[len("Bash(") : -1] for tool in agent_tools if _is_bash_rule(tool)]
    prefixes = [rule.removesuffix(":*") for rule in rules if rule.endswith(":*")]
    exact = [rule for rule in rules if not rule.endswith(":*")]
    return list(dict.fromkeys(prefixes)), list(dict.fromkeys(exact))


def _is_bash_rule(tool: str) -> bool:
    return tool.startswith("Bash(") and tool.endswith(")")


def counts_for_agent(control: Control, installed: Collection[str]) -> bool:
    """Tell whether the agent should check, or fix, what `control` decides before it ends.

    Only what blocks every attempt: a control that measures decides nothing, one of `check` never
    runs in a run, and one whose plugin the environment lacks is skipped.
    """
    return (
        control.mode == "block"
        and control.stage == ATTEMPT
        and missing_plugin(control.when_plugin, installed) is None
    )


def without_report(run: str) -> str | None:
    """A command with its report taken out, as the agent runs it, or None if it can't be.

    The token holding `{out}` goes and, when it is exactly `{out}` after an option, the option
    too: `--junitxml {out}`, `--out {out}`. One alone, a positional argument, can't go without
    changing the command. Known limit: an option without value right before `{out}` goes too.
    """
    if REPORT_PLACEHOLDER not in run:
        return run  # as the person wrote it, quotes and all
    tokens = shlex.split(run)
    kept: list[str] = []
    for token in tokens:
        if REPORT_PLACEHOLDER not in token:
            kept.append(token)
        elif token != REPORT_PLACEHOLDER:
            continue
        elif kept and kept[-1].startswith("-"):
            kept.pop()
        else:
            return None
    return shlex.join(kept)


def scenario_check(
    acceptance_run: str, select: str | None, scenario: ScenarioId, agent_tools: Sequence[str]
) -> str | None:
    """The acceptance narrowed to one scenario's test, for the agent's loop, or None.

    The selector goes after `run` as it is now, so a project that changes `run` keeps it valid.
    Nothing is decided with it: the agent runs every check once before it ends, and the
    verification runs the whole acceptance. Only what the agent's tools admit, as any check.
    """
    if not select:
        return None
    base = without_report(acceptance_run)
    if base is None:
        return None
    narrowed = select.replace("{scenario_name}", scenario.normalized).replace(
        "{scenario}", scenario.value
    )
    command = f"{base} {narrowed}"
    return command if allowed_by(command, agent_tools) else None


def whole_acceptance_runs(
    commands: Sequence[str], acceptance_run: str, select: str | None = None
) -> int:
    """How many of the agent's commands ran the whole acceptance: a measure, not a verdict.

    One counts when it names, in order, what the acceptance runs (its leading words and its
    paths: `make acceptance tests/acceptance`), whatever options it adds or drops (`-x`, `-n auto`,
    `--tb short`), and narrows nothing: no option of the selector (`-k`, also `-ktest_x` and
    `--run=x`), no `--deselect`, and no path inside the acceptance's (`tests/acceptance/x.py`,
    `tests/acceptance::x`). A trailing `/` is the same path. What can't be split counts nothing.
    """
    base = without_report(acceptance_run) if acceptance_run else None
    required = _required(base) if base is not None else None
    if not required:
        return 0
    narrowing = (*_select_options(select), "--deselect")
    return sum(1 for command in commands if _runs_whole(command, required, narrowing))


def _split(command: str) -> list[str] | None:
    try:
        return [token.rstrip("/") or token for token in shlex.split(command)]
    except ValueError:
        return None


def _required(base: str) -> tuple[str, ...] | None:
    """The words that make a command the acceptance: those before its first option, and every
    path among the rest. An option's value that isn't a path (`auto` of `-n auto`) isn't one."""
    tokens = _split(base)
    if tokens is None:
        return None
    leading = 0
    while leading < len(tokens) and not tokens[leading].startswith("-"):
        leading += 1
    paths = [t for t in tokens[leading:] if not t.startswith("-") and _path_like(t)]
    return (*tokens[:leading], *paths)


def _path_like(token: str) -> bool:
    return "/" in token or token.startswith(".")


def _select_options(select: str | None) -> tuple[str, ...]:
    """The options a selector narrows with: each of its tokens that starts with `-`."""
    tokens = _split(select) if select else None
    return tuple(t.split("=", 1)[0] for t in tokens or () if t.startswith("-"))


def _runs_whole(command: str, required: Sequence[str], narrowing: Sequence[str]) -> bool:
    tokens = _split(command)
    if tokens is None or _narrows(tokens, required, narrowing):
        return False
    found = iter(tokens)
    return all(word in found for word in required)


def _narrows(tokens: Sequence[str], required: Sequence[str], narrowing: Sequence[str]) -> bool:
    """Whether a command picks part of the acceptance: by an option, or by a path inside it."""
    if any(token.startswith(option) for token in tokens for option in narrowing):
        return True
    inside = [(f"{path}/", f"{path}::") for path in required if _path_like(path)]
    return any(token.startswith(prefixes) for token in tokens for prefixes in inside)


@dataclass(frozen=True)
class AgentFix:
    """A command with which the agent leaves done what a blocking control checks."""

    control_id: str
    command: str


@dataclass(frozen=True)
class AgentCommands:
    """What the agent runs before it ends: the fixes first, then what checks its work."""

    fixes: tuple[AgentFix, ...] = ()
    checks: tuple[str, ...] = ()

    @property
    def all(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys([*(f.command for f in self.fixes), *self.checks]))


def _check_of(control: Control) -> str | None:
    """How the agent checks one control: its `agent_run`, or its `run` without the report.

    A reader runs nothing of its own, and a read control's command is its `run`, never with the
    reader's `adds`: measuring has its own command, and the agent would leave reports in its copy.
    """
    if control.agent_run is not None:
        return control.agent_run
    if isinstance(control, ReaderControl):
        return None
    return without_report(control.run)


def agent_commands(
    controls: Sequence[Control],
    acceptance_run: str,
    agent_tools: Sequence[str],
    installed: Collection[str],
    *,
    narrowed: str | None = None,
) -> AgentCommands:
    """The agent's commands, from the controls the run verifies and its acceptance (F83).

    A control that counts gives its fix, if it has one, and its check: with both, a fix that
    doesn't fix what the control reads shows before the verification. Only what the agent's tools
    allow stays, each once. `narrowed` (`narrowed_acceptance`) checks the acceptance in place of
    the whole one (`acceptance.agent_whole`, 0.38.0).
    """
    counting = [c for c in controls if counts_for_agent(c, installed)]
    acceptance = _acceptance_check(acceptance_run, narrowed)
    return AgentCommands(_fixes(counting, agent_tools), _checks(counting, acceptance, agent_tools))


def _fixes(counting: Sequence[Control], agent_tools: Sequence[str]) -> tuple[AgentFix, ...]:
    return tuple(
        AgentFix(c.id, c.agent_fix)
        for c in command_controls(counting)
        if c.agent_fix is not None and allowed_by(c.agent_fix, agent_tools)
    )


def profile_fixes(
    failed_at: str | None, controls: Sequence[Control], installed: Collection[str]
) -> tuple[AgentFix, ...]:
    """The fixes Lictor applies to an attempt, once, when the first control to block has one (S71).

    What the prompt asked the agent to run (`fixes_text`): every counting control's `agent_fix`,
    in order, unfiltered by `agent_tools`, since Lictor runs them, not the agent. None when the
    failure is no such control's: an L0 gate, the acceptance, a refactor's regression, a control
    without a fix. A fix naming the profile's files has no copy of them in a verification, so it
    counts as no fix.
    """
    counting = [c for c in controls if counts_for_agent(c, installed)]
    fixes = tuple(
        AgentFix(c.id, c.agent_fix)
        for c in command_controls(counting)
        if c.agent_fix is not None and AGENT_FILES not in c.agent_fix
    )
    return fixes if any(f.control_id == failed_at for f in fixes) else ()


def fix_outside(fixed: Collection[str], attempt: Collection[str]) -> list[str]:
    """What a fix changed that its attempt hadn't: then the fix isn't taken (S71).

    Only a file the attempt changed may be rewritten by it. Anything else, a sealed driver's file,
    a protected one, a by-product of the command, would be blamed on the agent by the next
    verification, and usually means the fix looks at more than its control's `run`.
    """
    return sorted(set(fixed) - set(attempt))


def narrowed_acceptance(whole: bool, scenario_check: str | None) -> str | None:
    """What checks the acceptance in place of the whole one, or None: the order for the
    implementer's scenario, when the person turned the whole off (`acceptance.agent_whole`,
    0.38.0). Without that order the agent keeps the whole one: it is never left with nothing to
    check its work with."""
    return None if whole else scenario_check


def _acceptance_check(acceptance_run: str, narrowed: str | None) -> str | None:
    """How the agent checks the acceptance before it ends: narrowed, or whole."""
    if narrowed is not None:
        return narrowed
    return without_report(acceptance_run) if acceptance_run else None


def _checks(
    counting: Sequence[Control], acceptance: str | None, agent_tools: Sequence[str]
) -> tuple[str, ...]:
    found = [_check_of(c) for c in counting]
    found.append(acceptance)
    return tuple(dict.fromkeys(c for c in found if c is not None and allowed_by(c, agent_tools)))


def granted_tools(
    controls: Sequence[Control],
    acceptance_run: str,
    agent_tools: Sequence[str],
    installed: Collection[str],
    *,
    narrowed: str | None = None,
) -> tuple[str, ...]:
    """The agent's tools, and an exact rule for each check that blocks every attempt (S17).

    Verification runs those commands in every attempt, so the agent may run them too, exactly as
    written: without this a control a project added never reached the agent unless it copied the
    whole `agent_tools` of its profile. A control with `"agent": false` gets no rule, and nor
    does a command with `*`, `?` or `[`: in a rule they are wildcards, and it would admit more
    than the command (Fable's M3 of the PR); `doctor` says it can't run it, as before. With an
    acceptance `narrowed` to the scenario, the whole one gets no rule (0.38.0).
    """
    counting = [c for c in controls if counts_for_agent(c, installed) and _grants(c)]
    checks = [_check_of(c) for c in counting]
    checks.append(_acceptance_check(acceptance_run, narrowed))
    granted = [
        f"Bash({check})"
        for check in dict.fromkeys(c for c in checks if c is not None)
        if _to_grant(check, agent_tools)
    ]
    return (*agent_tools, *granted)


# What a rule of the agent's tools reads as a wildcard: a command with them isn't granted as is.
_WILDCARDS: Final = frozenset("*?[")


def _to_grant(check: str, agent_tools: Sequence[str]) -> bool:
    """Whether a check needs a rule of its own, and an exact one can be written for it."""
    return not allowed_by(check, agent_tools) and not _WILDCARDS & set(check)


def _grants(control: Control) -> bool:
    return not isinstance(control, CommandControl) or control.grants_agent


def unrunnable_by_agent(
    controls: Sequence[Control],
    acceptance_run: str,
    agent_tools: Sequence[str],
    installed: Collection[str],
    select: str | None = None,
) -> tuple[str, ...]:
    """What decides an attempt that the agent's tools don't let it check, as warnings (D10).

    Each such command drops out of the agent's list: it works blind on what it can't run. A
    control with `"agent": false` is the person's decision, and isn't warned of (Fable's N3).
    """
    found = [
        (f"el control {c.id}", c.run, _check_of(c))
        for c in command_controls(controls)
        if counts_for_agent(c, installed) and c.grants_agent
    ]
    if acceptance_run:
        found.append(("la aceptación", acceptance_run, without_report(acceptance_run)))
    warnings = [
        _unrunnable_text(what, run, command)
        for what, run, command in found
        if command is None or not allowed_by(command, agent_tools)
    ]
    return (*warnings, *_unnarrowed(acceptance_run, select, agent_tools))


def _unnarrowed(acceptance_run: str, select: str | None, agent_tools: Sequence[str]) -> list[str]:
    """Why the agent's loop runs the whole acceptance despite a selector: its tools refuse it.

    Its rule may be the exact one each attempt grants for the whole acceptance (S17), which no
    narrowed command meets; a prefix rule admits it.
    """
    if not (acceptance_run and select) or without_report(acceptance_run) is None:
        # Without a command to narrow, the acceptance's own warning says why.
        return []
    if scenario_check(acceptance_run, select, _SAMPLE_SCENARIO, agent_tools) is not None:
        return []
    return [
        f"agent_tools no deja al agente acotar la aceptación a su escenario (`{select}`): "
        "mientras trabaja ejecutará la aceptación entera. Dale una regla por prefijo de la "
        "orden de la aceptación."
    ]


def whole_without_check(
    acceptance_run: str, select: str | None, agent_tools: Sequence[str], whole: bool
) -> tuple[str, ...]:
    """Why `acceptance.agent_whole` false does nothing: the agent has no order for its scenario,
    and it never stays without one to check its work with (0.38.0)."""
    if whole or not acceptance_run:
        return ()
    if scenario_check(acceptance_run, select, _SAMPLE_SCENARIO, agent_tools) is not None:
        return ()
    return (
        "acceptance.agent_whole es false, pero el agente no tiene orden para comprobar su "
        "escenario (falta acceptance.agent_select, o agent_tools no la admite): no tiene efecto "
        "y el agente sigue comprobando con la aceptación entera.",
    )


_SAMPLE_SCENARIO: Final = ScenarioId("X-1")


def _unrunnable_text(what: str, run: str, command: str | None) -> str:
    if command is None:
        # `{out}` alone as an argument (`sh -c '…' {out}`): taking it out would change the command.
        return (
            f"el agente no tiene orden para comprobar {what} (`{run}`): su informe `{{out}}` va "
            "como argumento suelto y no se puede quitar sin cambiar la orden, así que no podrá "
            "comprobarlo antes de acabar."
        )
    if _WILDCARDS & set(command):
        return (
            f"el agente no tiene orden para comprobar {what} (`{command}`): lleva `*`, `?` o `[`, "
            "que en una regla son comodines, así que no se le concede tal cual. Dale un "
            'agent_run sin ellos, o "agent": false si no debe comprobarlo.'
        )
    return (
        f"agent_tools no deja al agente ejecutar {what} (`{command}`): no podrá comprobarlo antes "
        "de acabar. Añade a agent_tools una regla Bash(<prefijo>:*) que lo permita."
    )


def fixes_text(fixes: Sequence[AgentFix]) -> str:
    """The line of the prompt on the fixes: run them after the last change, then the checks."""
    if not fixes:
        return ""
    named = " y ".join(f"`{f.command}` (el control {f.control_id} bloquea)" for f in fixes)
    return f"- Tras tu último cambio, ejecuta {named} y después las comprobaciones."


def commands_list(commands: Sequence[str]) -> str:
    """Commands as a prompt lists them: one per line, between backticks."""
    return "\n".join(f"  - `{command}`" for command in commands) or "  - los tests del proyecto"


def runnable_fixes(fixes: Sequence[AgentFix], files_dir: str | None) -> list[AgentFix]:
    """The fixes the agent can run in this call, as it runs them."""
    return [
        AgentFix(f.control_id, command)
        for f in fixes
        if (command := runnable_command(f.command, files_dir)) is not None
    ]


def call_tools(
    agent_tools: Sequence[str], files_dir: str | None, own: Sequence[str] = ()
) -> tuple[str, ...]:
    """The rules of one call: the agent's tools as this call can run them, then Lictor's own
    (`own`, its delete command, 0.36.0). The call gets them, and its prompt says what Bash admits
    from them: composed once, so the two never disagree."""
    return (*agent_tools_with_files(agent_tools, files_dir), *own)


def agent_command_lines(
    tools: Sequence[str],
    checks: Sequence[str],
    fixes: Sequence[AgentFix],
    files_dir: str | None,
    extra: Sequence[str] = (),
) -> dict[str, str]:
    """The placeholders of a prompt on the agent's commands, as this call can run them (F83).

    `tools` are the call's rules, as `call_tools` composed them for the call itself. `extra` are
    the call's own commands, already runnable: those that measure. What Bash admits comes from
    the rules, by prefix: not from the commands it checks with, which are only some of what it
    may run.
    """
    runnable = [c for raw in checks if (c := runnable_command(raw, files_dir)) is not None]
    return {
        "{bash_admite}": bash_admits(tools),
        "{comprobaciones}": commands_list(list(dict.fromkeys([*runnable, *extra]))),
        "{arreglos}": fixes_text(runnable_fixes(fixes, files_dir)),
    }


@dataclass(frozen=True)
class AgentMeasure:
    """A minimum the verification demands, and the command with which the agent can check it."""

    control_id: str
    command: str
    min_score: float


def agent_measures(
    controls: Sequence[Control], installed: Collection[str]
) -> tuple[AgentMeasure, ...]:
    """What the implementer is told to measure by itself before it ends (F55).

    Only a control that declares a minimum and an `agent_run`, and whose plugin the environment
    loads: a skipped control demands nothing, and its command would fail in the agent's copy.
    `controls` are the ones the run verifies, so the `check` ones never reach the agent.
    """
    return tuple(
        AgentMeasure(control.id, control.agent_run, control.min_score)
        for control in controls
        if control.agent_run
        and control.min_score is not None
        and missing_plugin(control.when_plugin, installed) is None
    )


def agent_measures_text(measures: Sequence[AgentMeasure]) -> str:
    """The lines of the implementer's prompt that name each minimum and how to measure it."""
    if not measures:
        return ""
    lines = [
        "- La verificación también exige una puntuación mínima, medida igual que con estas "
        "órdenes. Mídela antes de terminar y, si no llega, añade tests:"
    ]
    for measure in measures:
        lines.append(
            f"  - {measure.control_id}: al menos {minimum_text(measure.min_score)} %, "
            f"con `{measure.command}`."
        )
    return "\n".join(lines)


def refactor_measures(
    controls: Sequence[Control], installed: Collection[str]
) -> tuple[tuple[str, str], ...]:
    """The id and `agent_run` of every control the refactor can measure by itself (ADR-0010).

    A refactor must not measure less than its green, with or without a minimum, so every
    `agent_run` whose plugin the environment loads counts, not only those with a `min_score`.
    A control that measures the code has its own lines (`refactor_complexity_text`,
    `refactor_duplication_text`): what it measures isn't what is left untested.
    """
    return tuple(
        (control.id, control.agent_run)
        for control in controls
        if control.agent_run
        and control.report not in CODE_REPORTS
        and missing_plugin(control.when_plugin, installed) is None
    )


def refactor_measures_text(
    measures: Sequence[tuple[str, str]], left: Mapping[str, Mapping[str, int]] | None = None
) -> str:
    """The lines of the refactor's prompt that say how to check it leaves no more untested.

    `left` is what the green left untested, by control and kind (`score_misses`): with it the
    refactor can tell a rise from one measure after editing (F71), as with `in_clones`.
    """
    if not measures:
        return ""
    lines = [
        "- La verificación compara lo que estos controles dejan sin probar con lo que dejaban en "
        "el verde, y descarta el refactor si deja más. Quitar código que ya estaba probado no "
        "cuenta. Mídelo antes y después de cambiar nada:"
    ]
    counted = False
    for control_id, command in measures:
        counts = (left or {}).get(control_id)
        green = _green_left(counts) if counts else ""
        counted = counted or bool(green)
        lines.append(f"  - {control_id}: `{command}`.{green}")
    if counted:
        lines.append(
            "  Si sube, es código que el verde no cubría y que has partido o movido (cada función "
            "nueva es una línea más sin cubrir): cúbrelo con un test unitario o no lo partas."
        )
    return "\n".join(lines)


def _green_left(counts: Mapping[str, int]) -> str:
    """What the green left untested, in the words of the refactor's prompt."""
    if "lines" in counts or "branches" in counts:
        return (
            f" El verde dejaba {counts.get('lines', 0)} líneas y {counts.get('branches', 0)} "
            "ramas sin cubrir: el refactor no puede dejar más."
        )
    if "mutants" in counts:
        return (
            f" El verde dejaba {counts['mutants']} mutantes sin matar: el refactor no puede "
            "dejar más."
        )
    return ""


def controls_of_stage[C: CommandControl | ReaderControl](
    controls: Sequence[C], stage: Stage
) -> tuple[C, ...]:
    """The controls of one stage, in the order they were declared (ADR-0007)."""
    return tuple(control for control in controls if control.stage == stage)


def command_controls(controls: Sequence[Control]) -> tuple[CommandControl, ...]:
    """The controls that run a command of their own: only theirs need a program to start."""
    return tuple(control for control in controls if isinstance(control, CommandControl))


def reader_of(control_id: str, controls: Sequence[Control]) -> ReaderControl | None:
    """The reader among `controls` that reads the run of `control_id`, if any."""
    return next(
        (c for c in controls if isinstance(c, ReaderControl) and c.reads == control_id), None
    )


# The rules of the pairing, which `LictorConfig` and `Profile` check whoever builds them.


def reader_problems(controls: Sequence[Control]) -> list[str]:
    """Say what is wrong with how the readers among `controls` read: empty if nothing is.

    A reader reads an active control that runs a JUnit suite, after it, never alone in a stage
    where that control doesn't run; a control has one reader at most.
    """
    problems: list[str] = []
    place = {control.id: i for i, control in enumerate(controls)}
    readers = [c for c in controls if isinstance(c, ReaderControl)]
    for reader in readers:
        read = next((c for c in controls if c.id == reader.reads), None)
        if read is None:
            problems.append(_orphan(reader))
        elif isinstance(read, ReaderControl):
            problems.append(_reads_a_reader(reader, read))
        elif read.report != "junit":
            problems.append(_reads_no_junit(reader, read))
        elif place[read.id] > place[reader.id]:
            problems.append(_reads_ahead(reader, read))
        elif stage_rank(reader.stage) < stage_rank(read.stage):
            problems.append(_reads_where_it_doesnt_run(reader, read))
    counts = Counter(reader.reads for reader in readers)
    for read_id, count in counts.items():
        if count > 1:
            names = [f"'{r.id}'" for r in readers if r.reads == read_id]
            problems.append(
                f"El control '{read_id}' tiene {count} lectores ({', '.join(names)}): la "
                "ejecución de un control la lee como mucho uno. Quita los que sobren o dales un "
                "run propio."
            )
    return problems


def _orphan(reader: ReaderControl) -> str:
    return (
        f"El control '{reader.id}' lee la ejecución de '{reader.reads}', que no está entre los "
        f"controles activos: quita también '{reader.id}' "
        f'({{"id": "{reader.id}", "enabled": false}}) o dale un run propio.'
    )


def _reads_a_reader(reader: ReaderControl, read: ReaderControl) -> str:
    return (
        f"El control '{reader.id}' lee la ejecución de '{read.id}', que también es un lector y "
        "no ejecuta nada: solo se lee la ejecución de un control con run y report 'junit'."
    )


def _reads_no_junit(reader: ReaderControl, read: CommandControl) -> str:
    return (
        f"El control '{reader.id}' lee la ejecución de '{read.id}', cuyo report es "
        f"'{read.report}': un lector de cobertura solo lee un control con report 'junit'."
    )


def _reads_ahead(reader: ReaderControl, read: CommandControl) -> str:
    return (
        f"El control '{reader.id}' va antes que '{read.id}', cuya ejecución lee: escríbelo "
        f"detrás de '{read.id}' en controls."
    )


_WHEN: Mapping[Stage, str] = {
    ATTEMPT: "corre en cada intento",
    RUN: "corre al final del run",
    CHECK: "solo corre en lictor check",
}


def _reads_where_it_doesnt_run(reader: ReaderControl, read: CommandControl) -> str:
    return (
        f"El control '{reader.id}' {_WHEN[reader.stage]} y lee la ejecución de '{read.id}', que "
        f"{_WHEN[read.stage]}: pon '{reader.id}' también en {read.stage} "
        f'({{"id": "{reader.id}", "stage": "{read.stage}"}}), quítalo o dale un run propio.'
    )


def stage_problems(controls: Sequence[Control]) -> list[str]:
    """What can't run at the run's end (amendment of 0.38.0 of ADR-0007): empty if nothing.

    The API control compares with the run's base and judges every attempt: the attempt's
    warning, the implementer's mode, the seal's interface and the refactor's comparison read it.
    """
    stuck = set(run_stage_refused(controls))
    return [
        f"El control '{control.id}' compara la API pública con la base del run y cada intento "
        "se juzga con él: no puede correr al final del run. Déjalo en `attempt`."
        for control in controls
        if control.id in stuck and control.stage == RUN
    ]


def run_stage_refused(controls: Sequence[Control]) -> tuple[str, ...]:
    """The controls that can't run at the run's end, whatever their stage: the API's."""
    return tuple(
        control.id
        for control in controls
        if isinstance(control, CommandControl) and control.report == "api"
    )


def run_selection(controls: Sequence[Control]) -> tuple[str, ...]:
    """What the check at the run's end runs: the `run` controls, and the `attempt` control a
    `run` reader reads, which runs there with the reader's arguments. Never a `check` one."""
    run_ids = [control.id for control in controls if control.stage == RUN]
    read = {
        control.reads
        for control in controls
        if isinstance(control, ReaderControl) and control.stage == RUN
    }
    return tuple(c.id for c in controls if c.id in run_ids or (c.id in read and c.stage == ATTEMPT))


# What command the read control runs, which depends only on the configuration, on where it is
# verified and on the reader's plugin: never on what `--level` or `--control` choose.


@dataclass(frozen=True)
class CommandPart:
    """A piece of a command as it is configured, and the control whose report its `{out}` is."""

    text: str
    owner: str


@dataclass(frozen=True)
class EffectiveCommand:
    """What a control runs: its `run`, and the `adds` of the reader that lends them, if any.

    The parts derive from the two controls, so a command can't carry arguments of no reader.
    """

    control: CommandControl
    reader: ReaderControl | None = None

    @property
    def parts(self) -> tuple[CommandPart, ...]:
        own = CommandPart(self.control.run, self.control.id)
        if self.reader is None:
            return (own,)
        return (own, CommandPart(self.reader.adds, self.reader.id))

    @property
    def configured(self) -> str:
        """The command as configured, each `{out}` where a report goes, for a person to read."""
        return " ".join(part.text for part in self.parts)


# The plugin each control lacks, by id: decided once per verification for every use of it.
type Missing = Mapping[str, str | None]


def missing_plugins(
    controls: Sequence[Control], installed: Collection[str]
) -> dict[str, str | None]:
    """The plugin each control needs and the environment lacks, or None, by its id."""
    return {c.id: missing_plugin(c.when_plugin, installed) for c in controls}


def effective_command(
    control: CommandControl, verified: Sequence[Control], installed: Collection[str]
) -> EffectiveCommand:
    """The command `control` runs where `verified` are the controls that verification runs.

    In a run those are the `attempt` controls; in `lictor check`, all of them, whatever was
    selected. The reader's `adds` join only while the reader runs there and its plugin is loaded:
    without it the arguments would break the read control's own run.
    """
    return _effective(control, verified, missing_plugins(verified, installed))


def _effective(
    control: CommandControl, verified: Sequence[Control], missing: Missing
) -> EffectiveCommand:
    reader = reader_of(control.id, verified)
    if reader is None or missing.get(reader.id) is not None:
        return EffectiveCommand(control)
    return EffectiveCommand(control, reader)


REPORT_PATHS_NOTE = (
    "Cada {out} es la ruta donde Lictor deja un informe, fuera de tu copia: para reproducirlo, "
    "pon en cada uno una ruta distinta fuera del proyecto."
)


def executed_as(command: EffectiveCommand, ran: bool) -> str | None:
    """What the agent reads about a failed control whose command isn't its `run`, or None.

    Its own commands don't measure coverage: naming the command lets it reproduce a test that
    only fails under it, instead of spending attempts with one that passes. A control that never
    ran, skipped or unable to run, ran no command to name.
    """
    if command.reader is None or not ran:
        return None
    return f"{command.control.id} se ejecutó como: {command.configured}\n{REPORT_PATHS_NOTE}"


def lent_by_reader(command: EffectiveCommand) -> str | None:
    """How `lictor check` marks a control that ran with the arguments of a reader of a later
    moment: a `check` reader, or a `run` one (amendment of 0.38.0).

    Its run in each attempt didn't have them, so a failure here may be one the attempts never
    saw. The caller only asks for a control that ran: a skipped one ran with nothing.
    """
    reader = command.reader
    if reader is None or reader.stage == ATTEMPT:
        return None
    if reader.stage == RUN:
        if command.control.stage != ATTEMPT:
            return None
        return f" (con los argumentos de {reader.id}, que corre al final del run)"
    return f" (con los argumentos de {reader.id}, que solo corre en check)"


# The steps a verification follows: what each control does at its turn.


@dataclass(frozen=True)
class RunStep:
    """Run a control's command, and read its reader's report once it ends if `reads` says so.

    `missing` is the control's own plugin the environment lacks: then it is skipped. The reader
    whose report is read can only be the one lending its arguments (`read_by`).
    """

    command: EffectiveCommand
    missing: str | None = None
    reads: bool = False

    @property
    def control(self) -> CommandControl:
        return self.command.control

    @property
    def read_by(self) -> ReaderControl | None:
        return self.command.reader if self.reads else None


@dataclass(frozen=True)
class ReadStep:
    """Give a reader its verdict over what its read control left, or skip it without its plugin."""

    control: ReaderControl
    missing: str | None = None


type Step = RunStep | ReadStep


def verification_steps(
    selected: Sequence[Control], verified: Sequence[Control], installed: Collection[str]
) -> tuple[Step, ...]:
    """The steps for the `selected` controls of a verification that runs `verified`.

    The plugin of each control is decided once, here, and the same decision gives both the
    command of a read control and its reader's own turn, so they can't contradict each other. A
    reader's report is only read when the reader is selected: `lictor check --control unit` runs
    the same command and reads nothing.
    """
    missing = missing_plugins(verified, installed)
    selected_ids = {control.id for control in selected}
    steps: list[Step] = []
    for control in selected:
        if isinstance(control, ReaderControl):
            steps.append(ReadStep(control, missing.get(control.id)))
            continue
        command = _effective(control, verified, missing)
        reads = command.reader is not None and command.reader.id in selected_ids
        steps.append(RunStep(command, missing.get(control.id), reads))
    return tuple(steps)


# What `lictor check` runs of what was asked.


@dataclass(frozen=True)
class Added:
    """A control `lictor check` runs although it wasn't selected: a selected reader reads it."""

    control: CommandControl
    reader: ReaderControl

    @property
    def sentence(self) -> str:
        return f"Se ejecuta también {self.control.id}, cuya ejecución lee {self.reader.id}"


@dataclass(frozen=True)
class CheckSelection:
    """The controls `lictor check` runs, in the order of the configuration, and the acceptance."""

    controls: tuple[Control, ...]
    acceptance: bool
    added: tuple[Added, ...] = ()


def check_selection(
    controls: Sequence[Control],
    levels: Sequence[str] | None,
    control_ids: Sequence[str] | None,
    installed: Collection[str],
) -> CheckSelection:
    """Apply `--level` and `--control` together, and complete the selection in one direction.

    A selected reader brings the control whose run it reads, unless the reader is going to be
    skipped for its plugin: then there is nothing to read. A selected read control brings
    nothing: it runs the same command anyway. An id that names nothing is refused.
    """
    wanted_levels = {lvl.strip().upper() for lvl in levels} if levels is not None else None
    ids = set(control_ids) if control_ids is not None else None
    if ids is not None:
        known = {c.id for c in controls} | {ACCEPTANCE_ID}
        unknown = sorted(ids - known)
        if unknown:
            raise ConfigError(
                f"No hay ningún control {', '.join(unknown)}. "
                f"Los controles son: {', '.join(sorted(known))}."
            )
    chosen = {
        c.id
        for c in controls
        if (wanted_levels is None or c.level.strip().upper() in wanted_levels)
        and (ids is None or c.id in ids)
    }
    by_id = {c.id: c for c in controls}
    added: dict[str, Added] = {}
    for control in controls:
        if not isinstance(control, ReaderControl) or control.id not in chosen:
            continue
        if control.reads in chosen or missing_plugin(control.when_plugin, installed) is not None:
            continue
        read = by_id.get(control.reads)
        if isinstance(read, CommandControl):
            added[read.id] = Added(read, control)
    selected = chosen | set(added)
    acceptance = bool(
        (wanted_levels is None or _ACCEPTANCE_LEVELS & wanted_levels)
        and (ids is None or ACCEPTANCE_ID in ids)
    )
    return CheckSelection(
        tuple(c for c in controls if c.id in selected),
        acceptance,
        tuple(added[c.id] for c in controls if c.id in added),
    )


# Where the files of the profile are copied for an agent call, outside the project and the copy
# (ADR-0013): an `agent_run` and a rule of `agent_tools` may name it.
AGENT_FILES = "{lictor_files}"


def with_agent_files(text: str, files_dir: str) -> str:
    """A command or a rule with the directory of the profile's files written in, quoted once."""
    return text.replace(AGENT_FILES, shlex.quote(files_dir))


def agent_tools_with_files(tools: Sequence[str], files_dir: str | None) -> tuple[str, ...]:
    """The agent's rules for one call: a rule naming the profile's files only when they're there.

    A call without the copy drops it: a rule for a path that doesn't exist allows nothing, and a
    literal placeholder in a rule would say nothing to whoever reads the call.
    """
    if files_dir is None:
        return tuple(tool for tool in tools if AGENT_FILES not in tool)
    return tuple(with_agent_files(tool, files_dir) for tool in tools)


# The reports of a control that measures the code itself, whose findings the refactor's prompt
# names: the functions above a limit (ADR-0013) and the clones (ADR-0014).
CODE_REPORTS: Final[frozenset[str]] = COMPLEXITY_REPORTS | {"duplication", "structure"}


def code_controls(controls: Sequence[Control]) -> tuple[CommandControl, ...]:
    """The controls that measure the code itself, in the order they were declared."""
    return tuple(c for c in command_controls(controls) if c.report in CODE_REPORTS)


def agent_command(control: Control, files_dir: str | None) -> str | None:
    """A control's `agent_run` as the agent can run it in this call, or None if it can't."""
    return runnable_command(control.agent_run, files_dir)


def runnable_command(command: str | None, files_dir: str | None) -> str | None:
    """A command as the agent can run it in this call: one naming the profile's files needs them."""
    if command is None:
        return None
    if AGENT_FILES in command:
        return None if files_dir is None else with_agent_files(command, files_dir)
    return command


# The green's coverage report, next to the profile's files for a refactor call (F71): the
# profile's coverage measure compares with it.
GREEN_COVERAGE: Final = "coverage-del-verde.json"
