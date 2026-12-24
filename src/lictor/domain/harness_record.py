"""What the journal keeps of the person's harness, and what the terminal and the report say of it.

The run records the harness and never verifies it (0.37.0). Each call's `agent.finished` holds
its digest (`harness_sha`); the run's first call, and any whose digest isn't the last one, the
whole declaration (`harness`), with what changed (`harness_changed`); every call, what came with
the account's session (`harness_account`), the commands the harness refused
(`harness_refusals`), the excluded skills it loaded all the same (`lictor_skills_loaded`), and
the main loop's model when it isn't the role's (`harness_model`).

- `HarnessWatch` reads those events for the terminal: a line with the harness at the run's
  first call, and a ⚠ for each fact worth telling, none of which stops the run. What repeats at
  every call is told once per run.
- `HarnessReport` reads them for `report.md`'s «Arnés del agente».
- `harness_blocked_reason` is what the pause says when a hook rewrote a granted command into one
  the backend denied (`harness_blocks`): the run exits with 40, the attempt unspent.
"""

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from lictor.domain.harness import (
    AGENT_ROLE_VARIABLE,
    HarnessChange,
    HarnessRefusal,
    RefusalKind,
    commands_to_warn,
    excluded_loaded,
    harness_changed,
    harness_diff,
    harness_digest,
    records_declaration,
)
from lictor.domain.harness_paths import HarnessPaths, harness_paths_from_record, harness_paths_lines
from lictor.domain.model import (
    AgentResult,
    HarnessDeclaration,
    HarnessPlugin,
    McpServer,
    role_text,
)
from lictor.domain.prompt_budget import PromptMeasure

# The permission mode Lictor asks for: another one is an organisation's managed setting.
NON_INTERACTIVE_MODE: Final = "dontAsk"
# What `api_key_source` says when the backend uses no API key.
NO_API_KEY: Final = "none"
# The cost kind of a call billed to a subscription (`AgentResult.cost_kind`).
SUBSCRIPTION: Final = "notional_subscription"
HARNESS_TITLE: Final = "Arnés del agente"
NOT_VERIFIED: Final = "*Lictor registra el arnés; no lo verifica.*"
# What the record can't see (C9): `init` declares no instruction file, and a hook shows only
# when it runs.
UNSEEN: Final = (
    "Lo que el agente no declara al arrancar no está en el registro: las instrucciones de "
    "usuario (tu `CLAUDE.md` personal) y lo que hacen los hooks, que solo se ven al correr."
)
ACCOUNT_UNSEEN: Final = (
    "los plugins y conectores de tu cuenta llegan con la sesión; `doctor` no los ve, y salen en "
    "el informe del run"
)
DENIALS_NOTE: Final = (
    "Una orden denegada por falta de regla la permite una regla `allow` en tus ajustes de usuario "
    "(las del proyecto no se aplican en un run). Las que deniega Lictor (git, `.lictor/`, lo que "
    "sobrevive a la llamada) no las abre ninguna regla."
)
# A model's name with its date, as `claude-opus-5-5-20261101`.
DATE_DIGITS: Final = 8
_KINDS: Final[frozenset[RefusalKind]] = frozenset({"rewritten", "denied"})


def _plugin_text(plugin: HarnessPlugin) -> str:
    return f"{plugin.name} ({plugin.source}, {plugin.version})"


def declaration_record(decl: HarnessDeclaration) -> dict[str, object]:
    """The declaration as the journal and the graph's state keep it, the account's part apart."""
    return {
        "cli_version": decl.cli_version,
        "model": decl.model,
        "permission_mode": decl.permission_mode,
        "skills": list(decl.skills),
        "agents": list(decl.agents),
        "plugins": [
            {"name": p.name, "source": p.source, "version": p.version} for p in decl.plugins
        ],
        "mcp_servers": [
            {"name": s.name, "source": s.source, "status": s.status} for s in decl.mcp_servers
        ],
        "memory": decl.memory,
        "api_key_source": decl.api_key_source,
        "additional_directories": list(decl.additional_directories),
        "sandbox": decl.sandbox,
        "output_style": decl.output_style,
        "local_files": dict(decl.local_files),
    }


def _text(raw: Mapping[str, Any], key: str) -> str:
    value = raw.get(key)
    return value if isinstance(value, str) else ""


def _texts(value: object) -> tuple[str, ...]:
    return tuple(v for v in value if isinstance(v, str)) if isinstance(value, list) else ()


def _entries(value: object) -> list[tuple[str, Any]]:
    """A recorded mapping's items, keyed by text; nothing if it isn't one."""
    return [(str(key), item) for key, item in value.items()] if isinstance(value, dict) else []


def _dicts(value: object) -> list[Mapping[str, Any]]:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def declaration_from_record(raw: object) -> HarnessDeclaration | None:
    """The declaration a record holds, or None if it holds none."""
    if not isinstance(raw, dict):
        return None
    local = raw.get("local_files")
    return HarnessDeclaration(
        cli_version=_text(raw, "cli_version"),
        model=_text(raw, "model"),
        permission_mode=_text(raw, "permission_mode"),
        skills=_texts(raw.get("skills")),
        agents=_texts(raw.get("agents")),
        plugins=tuple(
            HarnessPlugin(_text(p, "name"), _text(p, "source"), _text(p, "version"))
            for p in _dicts(raw.get("plugins"))
        ),
        mcp_servers=tuple(
            McpServer(_text(s, "name"), _text(s, "source"), _text(s, "status"))
            for s in _dicts(raw.get("mcp_servers"))
        ),
        memory=raw.get("memory") is True,
        api_key_source=_text(raw, "api_key_source"),
        additional_directories=_texts(raw.get("additional_directories")),
        sandbox=_text(raw, "sandbox"),
        output_style=_text(raw, "output_style"),
        local_files=tuple(
            (path, sha)
            for path, sha in (local.items() if isinstance(local, dict) else ())
            if isinstance(path, str) and isinstance(sha, str)
        ),
    )


def account_record(decl: HarnessDeclaration) -> dict[str, object] | None:
    """What came with the account's session (D2): its plugins and servers by name, and how many
    skills; None when nothing did."""
    if not (decl.account_plugins or decl.account_mcp_servers or decl.account_skills):
        return None
    return {
        "plugins": [plugin.name for plugin in decl.account_plugins],
        "mcp_servers": [server.name for server in decl.account_mcp_servers],
        "skills": len(decl.account_skills),
    }


def changes_record(changes: Iterable[HarnessChange]) -> list[dict[str, object]]:
    """What changed, field by field, as the journal keeps it."""
    return [{"field": c.field, "added": list(c.added), "removed": list(c.removed)} for c in changes]


def refusals_record(refusals: Iterable[HarnessRefusal]) -> list[dict[str, object]]:
    """The commands the harness refused, as the journal keeps them."""
    return [
        {"kind": r.kind, "asked": r.asked, "denied": r.denied, "by_subagent": r.by_subagent}
        for r in refusals
    ]


def refusal_from_record(raw: object) -> HarnessRefusal | None:
    """A refusal a record holds, or None if it holds none."""
    if not isinstance(raw, dict):
        return None
    kind = raw.get("kind")
    if kind not in _KINDS:
        return None
    return HarnessRefusal(
        "rewritten" if kind == "rewritten" else "denied",
        _text(raw, "asked"),
        _text(raw, "denied"),
        raw.get("by_subagent") is True,
    )


def refusals_from_record(raw: object) -> tuple[HarnessRefusal, ...]:
    """The refusals a record holds, in order; what isn't one is left out."""
    found = (refusal_from_record(item) for item in (raw if isinstance(raw, list) else ()))
    return tuple(refusal for refusal in found if refusal is not None)


def _bare_model(model: str) -> str:
    """The model's name without what asks for its context (`opus[1m]`)."""
    return model.partition("[")[0]


def model_matches(role_model: str, declared: str) -> bool:
    """Tell whether the model the backend declared is the role's: the same name, the role's
    with a date, or the role's alias (`haiku`) as a part of the declared name.

    With either one empty there is nothing to compare.
    """
    role, found = _bare_model(role_model), _bare_model(declared)
    if not role or not found:
        return True
    dated = found.removeprefix(f"{role}-")
    dated_ok = dated != found and len(dated) == DATE_DIGITS and dated.isdigit()
    return found == role or dated_ok or role in found.split("-")


@dataclass(frozen=True)
class HarnessCall:
    """What one call's harness leaves: the journal's data, its digest, and its refusals."""

    data: Mapping[str, object]
    sha: str | None
    refusals: tuple[HarnessRefusal, ...] = ()


def harness_call(
    previous: HarnessDeclaration | None,
    result: AgentResult,
    *,
    model: str,
    excluded: Collection[str],
    refusals: tuple[HarnessRefusal, ...],
) -> HarnessCall:
    """What a call's `agent.finished` says of its harness, against the run's last declaration.

    A call that declared nothing (its process never started, or the backend never got to say)
    keeps only its refusals and what its subagents did; the run's last digest stays.
    """
    data: dict[str, object] = {**_call_facts(result)}
    if refusals:
        data["harness_refusals"] = refusals_record(refusals)
    decl = result.harness
    if decl is None:
        return HarnessCall(data, None, refusals)
    before = harness_digest(previous) if previous is not None else None
    sha = harness_digest(decl)
    data["harness_sha"] = sha
    if records_declaration(before, sha):
        data["harness"] = declaration_record(decl)
    if previous is not None and harness_changed(before, sha):
        data["harness_changed"] = changes_record(harness_diff(previous, decl))
    if (account := account_record(decl)) is not None:
        data["harness_account"] = account
    if loaded := excluded_loaded(decl, excluded):
        data["lictor_skills_loaded"] = list(loaded)
    if not model_matches(model, decl.model):
        data["harness_model"] = decl.model
    return HarnessCall(data, sha, refusals)


def _call_facts(result: AgentResult) -> dict[str, object]:
    """What the call's subagents and hooks did, only what isn't empty: out of the digest."""
    facts: dict[str, object] = {}
    if result.subagent_turns:
        facts["subagent_turns"] = dict(result.subagent_turns)
    if result.model_usage:
        facts["model_usage"] = {
            usage.model: {
                "cost_usd": usage.cost_usd,
                "input": usage.tokens.input,
                "output": usage.tokens.output,
                "cache_read": usage.tokens.cache_read,
                "cache_write": usage.tokens.cache_write,
            }
            for usage in result.model_usage
        }
    if result.hooks:
        facts["hooks"] = {h.name: {"runs": h.runs, "rewrote": h.rewrote} for h in result.hooks}
    if result.backgrounded:
        facts["backgrounded"] = True
    if result.context_at_start:
        facts["context_at_start"] = result.context_at_start
    if result.context_window:
        facts["context_window"] = result.context_window
    return facts


def _count(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


def _cost(value: float) -> str:
    """A cost with two decimals and a decimal comma, apart from the model's name, which may
    hold a point of its own."""
    return f"{value:.2f}".replace(".", ",")


def harness_summary(decl: HarnessDeclaration, account: Mapping[str, Any] | None = None) -> str:
    """The harness in one line: what a file configures, and the account's part apart (D2)."""
    memory = "encendida" if decl.memory else "apagada"
    line = (
        f"{_count(len(decl.skills), 'skill', 'skills')}, "
        f"{_count(len(decl.agents), 'subagente', 'subagentes')}, "
        f"{_count(len(decl.plugins), 'plugin', 'plugins')}, "
        f"{_count(len(decl.mcp_servers), 'servidor MCP', 'servidores MCP')}; memoria {memory}"
    )
    if account:
        plugins = len(_texts(account.get("plugins")))
        servers = len(_texts(account.get("mcp_servers")))
        line += (
            f"; de la cuenta: {_count(plugins, 'plugin', 'plugins')}, "
            f"{_count(servers, 'servidor', 'servidores')}"
        )
    return line


def changes_text(raw: object) -> str:
    """What changed, by field, with `+` and `-` for each item."""
    parts: list[str] = []
    for change in _dicts(raw):
        items = [
            *(f"+{item}" for item in _texts(change.get("added"))),
            *(f"-{item}" for item in _texts(change.get("removed"))),
        ]
        parts.append(f"{_text(change, 'field')} {' '.join(items)}".strip())
    return "; ".join(parts)


def declaration_warnings(decl: HarnessDeclaration, *, subscription: bool) -> list[str]:
    """What a declaration says that Lictor turns off or asks otherwise: none stops the run."""
    warnings: list[str] = []
    if decl.memory:
        warnings.append(
            "la memoria automática del agente está encendida, y Lictor la apaga: comprueba la "
            "versión de Claude Code"
        )
    if decl.permission_mode and decl.permission_mode != NON_INTERACTIVE_MODE:
        warnings.append(
            f"el agente corre en modo `{decl.permission_mode}`, no en `{NON_INTERACTIVE_MODE}`: "
            "lo fija un ajuste gestionado de tu organización; las denegaciones de Lictor siguen"
        )
    if subscription and decl.api_key_source not in ("", NO_API_KEY):
        warnings.append(
            f"el arnés pone una clave de API (`{decl.api_key_source}`): la llamada se cobra por "
            "API, no por la suscripción"
        )
    return warnings


def denied_warning(command: str) -> str:
    """A command Lictor grants that a rule or a hook of the person's denied as asked (C3)."""
    return (
        f"tu arnés denegó `{command}`, que Lictor concede al agente: lo deniega una regla o un "
        "hook tuyos, y sin esa orden el agente no puede comprobar su trabajo"
    )


@dataclass
class HarnessWatch:
    """What the terminal says of the harness over a run, one call's `agent.finished` at a time.

    What repeats at every call (a loaded skill, another model, a denied command) is told once.
    """

    _skills: set[str] = field(default_factory=set)
    _models: set[str] = field(default_factory=set)
    _commands: set[str] = field(default_factory=set)

    def observe(self, owner: str, data: Mapping[str, Any]) -> list[str]:
        """The lines a finished call adds: the harness at the run's first, and its ⚠."""
        lines: list[str] = []
        decl = declaration_from_record(data.get("harness"))
        changed = data.get("harness_changed")
        if decl is not None and changed is None:
            account = data.get("harness_account")
            summary = harness_summary(decl, account if isinstance(account, dict) else None)
            lines.append(f"Arnés del agente: {summary}.")
        if changed is not None:
            lines.append(f"⚠ {owner}: el arnés cambió entre llamadas: {changes_text(changed)}.")
        if decl is not None:
            subscription = data.get("cost_kind") == SUBSCRIPTION
            warnings = declaration_warnings(decl, subscription=subscription)
            lines.extend(f"⚠ {owner}: {warning}." for warning in warnings)
        lines.extend(self._once(owner, data))
        return lines

    def _once(self, owner: str, data: Mapping[str, Any]) -> list[str]:
        lines: list[str] = []
        skills = [s for s in _texts(data.get("lictor_skills_loaded")) if s not in self._skills]
        if skills:
            self._skills.update(skills)
            lines.append(
                f"⚠ {owner}: el agente cargó la skill de Lictor ({', '.join(skills)}), y no "
                "debería: comprueba la versión de Claude Code."
            )
        model = data.get("harness_model")
        if isinstance(model, str) and model and model not in self._models:
            self._models.add(model)
            lines.append(
                f"⚠ {owner}: el agente trabajó con `{model}`, no con el modelo de su papel "
                f"(`{data.get('model', '')}`): lo cambia tu arnés."
            )
        refusals = refusals_from_record(data.get("harness_refusals"))
        for command in commands_to_warn(refusals, self._commands):
            self._commands.add(command)
            lines.append(f"⚠ {owner}: {denied_warning(command)}.")
        return lines


@dataclass
class _RoleHarness:
    """What one role's calls did beyond the main loop."""

    subagent_turns: dict[str, int] = field(default_factory=dict)
    cost_by_model: dict[str, float] = field(default_factory=dict)
    hooks: dict[str, list[int]] = field(default_factory=dict)


@dataclass
class HarnessReport:
    """«Arnés del agente» of `report.md`, from the journal: the first declaration, its changes
    with the call they appeared in, what each role's subagents and hooks did, and the commands
    the harness refused."""

    first: HarnessDeclaration | None = None
    account: dict[str, set[str]] = field(default_factory=dict)
    account_skills: int = 0
    changes: list[str] = field(default_factory=list)
    context_at_start: int = 0
    # The window the backend declared for that first call, and what the run's start measured of
    # the driver's prompt (0.38.2).
    context_window: int = 0
    prompt_measure: PromptMeasure | None = None
    ignored_allow: dict[str, int] = field(default_factory=dict)
    paths: HarnessPaths | None = None  # what only a person changes, and the local files (P3)
    _roles: dict[str, _RoleHarness] = field(default_factory=dict)
    _denied: dict[str, int] = field(default_factory=dict)
    _rewritten: dict[tuple[str, str], int] = field(default_factory=dict)
    _loaded: set[str] = field(default_factory=set)
    _models: set[str] = field(default_factory=set)

    def run_started(self, data: Mapping[str, Any]) -> None:
        """What the run's start says: the `allow` rules of the project's settings that don't
        apply (D6), and the harness's paths and local files (P3)."""
        self.paths = harness_paths_from_record(data.get("harness_paths"), data.get("local_harness"))
        if self.prompt_measure is None:
            # The first start's: the one before the run's first call.
            self.prompt_measure = PromptMeasure.of(data.get("driver_prompt_measure"))
        found = data.get("ignored_allow")
        if isinstance(found, dict):
            self.ignored_allow = {
                str(path): int(count) for path, count in found.items() if isinstance(count, int)
            }

    def finished(self, where: str, role: str, data: Mapping[str, Any]) -> None:
        """Note one call's `agent.finished`; `where` names the call, as the report does."""
        decl = declaration_from_record(data.get("harness"))
        if decl is not None and self.first is None:
            self.first = decl
            self.context_at_start = int(data.get("context_at_start") or 0)
            self.context_window = int(data.get("context_window") or 0)
        changed = data.get("harness_changed")
        if changed is not None:
            self.changes.append(f"- {where}: {changes_text(changed)}")
        self._account(data.get("harness_account"))
        self._role(role, data)
        for refusal in refusals_from_record(data.get("harness_refusals")):
            if refusal.kind == "denied":
                self._denied[refusal.asked] = self._denied.get(refusal.asked, 0) + 1
            else:
                key = (refusal.asked, refusal.denied)
                self._rewritten[key] = self._rewritten.get(key, 0) + 1
        self._loaded.update(_texts(data.get("lictor_skills_loaded")))
        model = data.get("harness_model")
        if isinstance(model, str) and model:
            self._models.add(model)

    def _account(self, raw: object) -> None:
        if not isinstance(raw, dict):
            return
        for key in ("plugins", "mcp_servers"):
            self.account.setdefault(key, set()).update(_texts(raw.get(key)))
        skills = raw.get("skills")
        self.account_skills = max(self.account_skills, skills if isinstance(skills, int) else 0)

    def _role(self, role: str, data: Mapping[str, Any]) -> None:
        held = self._roles.setdefault(role, _RoleHarness())
        for model, count in _entries(data.get("subagent_turns")):
            if isinstance(count, int):
                held.subagent_turns[model] = held.subagent_turns.get(model, 0) + count
        for model, spent in _entries(data.get("model_usage")):
            cost = spent.get("cost_usd") if isinstance(spent, dict) else None
            if isinstance(cost, int | float):
                held.cost_by_model[model] = held.cost_by_model.get(model, 0.0) + cost
        for name, ran in _entries(data.get("hooks")):
            if isinstance(ran, dict):
                counts = held.hooks.setdefault(name, [0, 0])
                counts[0] += int(ran.get("runs") or 0)
                counts[1] += int(ran.get("rewrote") or 0)

    def lines(self) -> list[str]:
        """The section's lines, under its title."""
        lines = [NOT_VERIFIED, "", f"- {UNSEEN}"]
        lines.extend(harness_paths_lines(self.paths) if self.paths is not None else [])
        lines.extend(f"- ⚠ {ignored_allow_text(path, n)}" for path, n in self.ignored_allow.items())
        if self.first is None:
            return [*lines, "- *Ninguna llamada declaró su arnés.*"]
        lines.extend(["", *self._declaration_lines(self.first)])
        if self.changes:
            lines.extend(["", "Cambios entre llamadas:", *self.changes])
        lines.extend(self._role_lines())
        lines.extend(self._warning_lines())
        return lines

    def _declaration_lines(self, decl: HarnessDeclaration) -> list[str]:
        def listed(items: Sequence[str]) -> str:
            return ", ".join(f"`{item}`" for item in items) or "ninguno"

        servers = [f"{s.name} ({s.source}, {s.status or '?'})" for s in decl.mcp_servers]
        local = [f"{path} ({sha[:12]})" for path, sha in decl.local_files]
        lines = [
            "Primera declaración:",
            f"- Claude Code {decl.cli_version or '?'}, modelo `{decl.model or '?'}`, modo "
            f"`{decl.permission_mode or '?'}`, memoria "
            f"{'encendida' if decl.memory else 'apagada'}",
            f"- Skills: {listed(decl.skills)}",
            f"- Subagentes: {listed(decl.agents)}",
            f"- Plugins: {listed([_plugin_text(p) for p in decl.plugins])}",
            f"- Servidores MCP (estado al arrancar): {listed(servers)}",
            f"- Ficheros locales: {listed(local)}",
        ]
        lines.extend(self._context_lines())
        if self.account:
            # `_account` notes both lists together.
            plugins = sorted(self.account["plugins"])
            servers_of_account = sorted(self.account["mcp_servers"])
            lines.append(
                f"- De la cuenta (no entra en el hash): plugins {listed(plugins)}, servidores "
                f"{listed(servers_of_account)}, {_count(self.account_skills, 'skill', 'skills')}"
            )
        return lines

    def _context_lines(self) -> list[str]:
        """The context the first call read, against the window the backend declared, beside
        what the run's start measured of the driver's prompt (H4c and H5 of P7). What of every
        call's context wasn't its prompt is `start_context`'s (0.39.0)."""
        lines: list[str] = []
        if self.context_at_start:
            window = (
                f" de {self.context_window} (lo que declara el backend)"
                if self.context_window
                else ""
            )
            lines.append(f"- Contexto al empezar: {self.context_at_start} tokens{window}")
        measure = self.prompt_measure
        if measure is None:
            return lines
        lines.append(
            "- El prompt del driver, medido al empezar el run en su peor caso y con las "
            f"instrucciones del proyecto: unos {measure.tokens} tokens"
        )
        return lines

    def _role_lines(self) -> list[str]:
        lines: list[str] = []
        for role, held in sorted(self._roles.items()):
            parts: list[str] = []
            if held.subagent_turns:
                turns = ", ".join(f"{m} {n}" for m, n in sorted(held.subagent_turns.items()))
                parts.append(f"turnos de subagentes: {turns}")
            if held.cost_by_model:
                costs = ", ".join(
                    f"{m} {_cost(c)} $" for m, c in sorted(held.cost_by_model.items())
                )
                parts.append(f"coste por modelo: {costs}")
            if held.hooks:
                hooks = ", ".join(
                    f"{name} {runs} ({rewrote} reescrituras)"
                    for name, (runs, rewrote) in sorted(held.hooks.items())
                )
                parts.append(f"hooks: {hooks}")
            if parts:
                lines.append(f"- {role_text(role)}: {'; '.join(parts)}")
        if not lines:
            return []
        note = "Los tokens de los subagentes están en el coste por modelo, no en los de la llamada."
        return ["", "Por papel:", *lines, f"- {note}"]

    def _warning_lines(self) -> list[str]:
        lines: list[str] = []
        lines.extend(
            f"- ⚠ El agente cargó la skill de Lictor `{skill}`." for skill in sorted(self._loaded)
        )
        lines.extend(
            f"- ⚠ El agente trabajó con `{model}`, no con el modelo de su papel."
            for model in sorted(self._models)
        )
        lines.extend(
            f"- ⚠ {denied_warning(command)} ({_count(calls, 'llamada', 'llamadas')})."
            for command, calls in self._denied.items()
        )
        lines.extend(
            f"- ⚠ Un hook reescribió `{asked}` en `{denied}`, que se denegó "
            f"({_count(calls, 'llamada', 'llamadas')})."
            for (asked, denied), calls in self._rewritten.items()
        )
        return ["", *lines] if lines else []


def denial_lines(denials: Sequence[str]) -> list[str]:
    """«Denegaciones» of the report, with one note on what a rule of the person's can open: what
    Lictor denies, none can (E17, 0.39.0)."""
    if not denials:
        return ["- *El backend no denegó nada al agente.*"]
    return [*denials, "", DENIALS_NOTE]


def ignored_allow_text(path: str, count: int) -> str:
    """The `allow` rules of a project's settings that a run doesn't apply (D6)."""
    return (
        f"`{path}` permite {count} reglas que no se aplican en un run: la CLI ignora los `allow` "
        "de un proyecto en una carpeta que no ha aprobado, y el agente trabaja en una copia nueva "
        "cada vez. Las que quieras para el agente, ponlas en tus ajustes de usuario "
        "(`~/.claude/settings.json`)"
    )


def harness_blocked_reason(refusal: HarnessRefusal | None) -> str:
    """What the pause says when a hook rewrote a granted command into one the backend denied.

    The remedy that leaves Lictor's grants and denials as they are comes first (C5); allowing
    the rewritten form works only from the user's settings (D6), and opens every command the
    hook wraps.
    """
    if refusal is None:
        named = "una orden que Lictor concede al agente"
        rewritten = "la forma reescrita"
    else:
        who = " y que pidió un subagente" if refusal.by_subagent else ""
        named = f"`{refusal.asked}`, una orden que Lictor concede al agente{who},"
        rewritten = f"`{refusal.denied}`"
    return (
        f"Ejecución detenida: un hook de tu arnés reescribió {named} en {rewritten}, y Claude "
        "Code la denegó. El agente no puede comprobar su trabajo así, y la causa se repetiría "
        "en cada llamada: no se ha gastado ningún intento ni se ha penalizado ningún escenario. "
        "Dos remedios: 1) que el hook no reescriba órdenes cuando la variable "
        f"`{AGENT_ROLE_VARIABLE}` está definida, lo que deja las concesiones y las denegaciones "
        f"de Lictor como son; o 2) permitir {rewritten} en tus ajustes de usuario "
        "(`~/.claude/settings.json`), sabiendo que pasará toda orden que el hook envuelva, "
        "también las que Lictor deniega por prefijo; una regla en los ajustes del proyecto no se "
        "aplica en un run. Vuelve a lanzar `lictor run` y se reanuda."
    )
