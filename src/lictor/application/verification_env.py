"""The environment that verification runs in, built once per run and out of the cloned tree.

Project code runs with the user's permissions and can reach this directory, so its hash is
compared around every verification. Everything counts, bytecode included: a stale or planted
`.pyc` runs like any other file, and verifying generates none, as the profile's env must ensure.

The commands start from an empty environment: only the names in `inherit` pass, and `env` then
fixes what must hold, so whatever nobody listed stays out. Each one gets a new, empty home, so no
user configuration decides a control and nothing a previous command wrote there survives. `files`
are copied into the environment before hashing it, to the directory `files_dir_command` prints, so
the tool can reach the project after starting rather than through its startup path.

`prepare` needs what the commands must not have: network settings and credentials pass through
`prepare_inherit`, which the commands never see. It has an empty home as well, so what it does need
from the user's is explicit: `prepare_ask` asks the tool, with the caller's environment, for values
that would otherwise follow the home, and `prepare_home_files` points to files that live in it.

What the tool loads is decided once, when building: `plugins_command` lists what the environment
has installed, the list goes to the manifest and every later check asks again and compares. The
commands get it from memory and not from the manifest, because project code runs between them and
can reach that file.
"""

import contextlib
import json
import os
import re
import shlex
import shutil
import threading
import time
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import NoReturn

from lictor.application.events import new_event
from lictor.application.ports import (
    AuditSink,
    CommandRunner,
    ServiceGate,
    ServiceHost,
    ServiceLaunch,
    Vcs,
    VerificationCommands,
)
from lictor.application.run_files import (
    SHORT_TMP,
    VERIFY_ENV_DIR,
    remove_tree,
    save_output,
    scratch_dir,
    unused_path,
    verification_tree,
)
from lictor.application.seal import hash_tree
from lictor.application.service_session import (
    NO_SERVICES,
    RunningService,
    ServiceSession,
    SessionPlan,
)
from lictor.domain.errors import EnvironmentUnavailableError, InternalLictorError
from lictor.domain.model import CommandOutput
from lictor.domain.services import (
    Consumer,
    Declared,
    ExternalService,
    NotStarted,
    Service,
    StopReport,
    external,
    fill_ports,
    needed_ids,
    service_env,
    started,
)

ENV_DIR_PLACEHOLDER = "{env_dir}"
HOME_DIR_PLACEHOLDER = "{home_dir}"
_PREPARE_TIMEOUT_S = 1800
_QUESTION_TIMEOUT_S = 60
_MAX_ERROR_LINES = 20
_MODULE_NAME = re.compile(r"[A-Za-z_]\w*(\.[A-Za-z_]\w*)*")


@dataclass(frozen=True)
class ServiceHosting:
    """The services declared, and the host that keeps an instance alive between commands."""

    declared: tuple[Declared, ...] = ()
    host: ServiceHost | None = field(default=None, compare=False, repr=False)


NO_HOSTING = ServiceHosting()


@dataclass(frozen=True)
class VerificationEnvSpec:
    """What the profile declares: how to build the environment and how to use it."""

    prepare: str = ""
    prepare_inherit: Sequence[str] = ()
    prepare_ask: Mapping[str, str] = field(default_factory=dict)
    prepare_home_files: Mapping[str, str] = field(default_factory=dict)
    env: Mapping[str, str] = field(default_factory=dict)
    inherit: Sequence[str] = ()
    # What `lictor.json` asks to inherit, without the profile's names (0.38.3): only what the
    # person wrote is worth a warning when it is missing.
    asked_inherit: Sequence[str] = ()
    asked_prepare_inherit: Sequence[str] = ()
    files_dir_command: str = ""
    files: Sequence[Path] = ()
    plugin_variable: str = ""
    plugins: Sequence[str] = ()
    plugins_command: str = ""
    # The services the commands may need, and who keeps them alive (0.38.1): `bootstrap` gives
    # them, from the configuration and the adapter; the profile's spec has none.
    services: ServiceHosting = NO_HOSTING


@dataclass(frozen=True)
class EnvironmentRunner:
    """A `CommandRunner` whose commands run inside an environment, as verification runs them.

    The environment decides the variables: whatever a caller passes as `env` is not used.
    """

    environment: VerificationCommands

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None = None,
        env: Mapping[str, str] | None = None,
        *,
        cancel: threading.Event | None = None,
    ) -> CommandOutput:
        # Only Lictor's own variables pass, for one command (`ACCEPTANCE_VARIABLE`).
        lictor_only = {k: v for k, v in (env or {}).items() if k.startswith("LICTOR_")}
        if cancel is None:
            return self.environment.run(cmd, cwd, timeout_s, lictor_only or None)
        return self.environment.run(cmd, cwd, timeout_s, lictor_only or None, cancel=cancel)


@dataclass(frozen=True)
class EnvironmentPlace:
    """Where an environment lives, which commit it is built from, and where its build log goes.

    Without `log_dir`, the log is the run's, under `runs/<run_id>/env/`.
    """

    env_dir: Path
    manifest: Path
    rev: str = "HEAD"
    log_dir: Path | None = None


class VerificationEnvironment:
    """Builds the verification environment and tells whether it is still what was built."""

    # Whether this environment is one a `doctor` before left, as it left it (G5).
    reused: bool = False

    def __init__(
        self,
        vcs: Vcs,
        runner: CommandRunner,
        audit: AuditSink,
        project_root: Path,
        spec: VerificationEnvSpec,
    ) -> None:
        self.vcs = vcs
        self.runner = runner
        self.audit = audit
        self.project_root = project_root
        self.spec = spec
        self._installed_plugins: list[str] = []
        self.reused = False
        self._move_to(
            EnvironmentPlace(
                project_root / ".lictor" / VERIFY_ENV_DIR,
                project_root / ".lictor" / "verify_env.json",
            )
        )

    def _move_to(self, place: EnvironmentPlace) -> None:
        self.place = place
        self.env_dir = place.env_dir
        self.manifest = place.manifest

    @contextlib.contextmanager
    def throwaway(self, rev: str, log_dir: Path) -> Iterator["VerificationEnvironment"]:
        """Yield an environment for `rev`, apart from any run's and gone afterwards.

        For the commands that aren't a run, `doctor` and `check`: a paused run keeps its own, and
        `ensure` builds this one the first time. Its build log goes to `log_dir`.
        """
        with scratch_dir(self.project_root, "env-") as tmp:
            other = self._copy()
            other._move_to(EnvironmentPlace(tmp / "env", tmp / "env.json", rev, log_dir))
            yield other

    def kept(self, root: Path, rev: str, log_dir: Path) -> "VerificationEnvironment":
        """An environment for `rev` that stays in `root` from one `doctor` to the next (G5).

        No run nor `check` uses it: what it says decides no green, and a new run checks the
        controls on HEAD again in its own. `ensure` with a key rebuilds it when the key changes;
        without `prepare` there is nothing to build, and what the commands left there (their
        caches) stays.
        """
        other = self._copy()
        # A `doctor` before left its manifest, or without `prepare` what its commands wrote.
        other.reused = (root / "env.json").is_file() or (root / "env").is_dir()
        root.mkdir(parents=True, exist_ok=True)
        other._move_to(EnvironmentPlace(root / "env", root / "env.json", rev, log_dir))
        return other

    def withholding(self, names: Collection[str]) -> "VerificationEnvironment":
        """This same environment, already built, whose commands don't get these variables, whether
        they are inherited or fixed (0.39.0): how the test base runs without a service Lictor
        doesn't start. The services of those commands still open in the one it is made from."""
        other = self._copy()
        other.spec = replace(
            self.spec,
            inherit=tuple(name for name in self.spec.inherit if name not in names),
            env={name: value for name, value in self.spec.env.items() if name not in names},
        )
        other._installed_plugins = list(self._installed_plugins)
        other._move_to(self.place)
        return other

    def _copy(self) -> "VerificationEnvironment":
        return VerificationEnvironment(
            self.vcs, self.runner, self.audit, self.project_root, self.spec
        )

    @property
    def installed_plugins(self) -> tuple[str, ...]:
        """The plugins the commands load, once built: the profile's and what its command found.

        Without a `plugins_command` nothing is found, and no control may need a plugin (ADR-0008).
        """
        return (*self.spec.plugins, *self._installed_plugins)

    def missing_inherit(self) -> dict[str, tuple[str, ...]]:
        """The names `lictor.json` asks to inherit that the environment doesn't have, by the key
        that asks for them (0.38.3): never a value. One exported empty is there."""
        asked = {
            "verification.inherit": self.spec.asked_inherit,
            "verification.prepare_inherit": self.spec.asked_prepare_inherit,
        }
        missing = {
            key: tuple(name for name in names if name not in os.environ)
            for key, names in asked.items()
        }
        return {key: names for key, names in missing.items() if names}

    def missing_service_env(self) -> dict[str, tuple[str, ...]]:
        """The variables that say how to reach each service Lictor doesn't start and that nobody
        exported, by the service's id (0.39.0): their names, never a value."""
        missing = {
            service.id: tuple(name for name in service.env if name not in os.environ)
            for service in external(self.spec.services.declared)
        }
        return {name: names for name, names in missing.items() if names}

    def search_path(self) -> str:
        """Return where a verification command looks for its program, as `Popen` reads it."""
        env = self.command_env(Path(HOME_DIR_PLACEHOLDER))
        return os.pathsep.join(os.get_exec_path(env))

    def serial_temp_root(self) -> str | None:
        """The temporary directory a verification command sees with no `TMPDIR` of its own: the
        one it inherits or the profile fixes, or `/tmp`, what a program uses without one (0.38.2,
        D6). None when it depends on each command's home: no run's could stand for another's."""
        told = self.command_env(Path(HOME_DIR_PLACEHOLDER)).get("TMPDIR")
        if told is None:
            return str(SHORT_TMP)
        return None if HOME_DIR_PLACEHOLDER in told else told

    def _fixed_env(self, home: Path) -> dict[str, str]:
        return {
            name: value.replace(ENV_DIR_PLACEHOLDER, str(self.env_dir)).replace(
                HOME_DIR_PLACEHOLDER, str(home)
            )
            for name, value in self.spec.env.items()
        }

    def command_env(self, home: Path) -> dict[str, str]:
        """Return the whole environment of a verification command living in `home`."""
        inherited = {name: os.environ[name] for name in self.spec.inherit if name in os.environ}
        fixed = self._fixed_env(home)
        plugins = [*self.spec.plugins, *self._installed_plugins]
        if plugins:
            fixed[self.spec.plugin_variable] = ",".join(plugins)
        return inherited | fixed

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None,
        extra_env: Mapping[str, str] | None = None,
        *,
        cancel: threading.Event | None = None,
    ) -> CommandOutput:
        """Run a verification command inside this environment, with a home nobody has used.

        `extra_env` is for what only Lictor sets, one run at a time: the variable of the profile's
        impostor (ADR-0011), which the profile reserves so no project can fix it, and the
        `TMPDIR` of a run of the red's impostors with `acceptance.parallel` (0.38.2). `cancel`
        reaches the runner only when there is one: in serial the call is the one of before.
        """
        with scratch_dir(self.project_root, "home-") as home:
            env = {**self.command_env(home), **(extra_env or {})}
            if cancel is None:
                return self.runner.run(cmd, cwd=cwd, timeout_s=timeout_s, env=env)
            return self.runner.run(cmd, cwd=cwd, timeout_s=timeout_s, env=env, cancel=cancel)

    @contextlib.contextmanager
    def services(
        self,
        tree: Path,
        consumers: Sequence[Consumer],
        log_dir: Path,
        extra_env: Mapping[str, str] | None = None,
        *,
        cancel: threading.Event | None = None,
    ) -> Iterator[ServiceGate]:
        """The services of `tree` for `consumers`, all stopped when this ends, however it ends.

        Without a command that needs one nothing happens: no process, no file, no event. With
        `cancel` set, `ready` and `reset` are abandoned at once; `stop` always runs whole.
        """
        if not any(consumer.needs for consumer in consumers):
            yield NO_SERVICES
            return
        if needed_ids(consumers, started(self.spec.services.declared)):
            self._host()  # without one, what follows would fail halfway
        plan = SessionPlan(self.spec.services.declared, consumers, tree, log_dir, extra_env, cancel)
        session = ServiceSession(self, plan)
        try:
            yield session
        finally:
            session.close()

    def free_ports(self, count: int) -> tuple[int, ...]:
        return self._host().free_ports(count) if count else ()

    def start_service(
        self,
        service: Service,
        ports: Mapping[str, int],
        tree: Path,
        log: Path,
        extra_env: Mapping[str, str] | None,
    ) -> RunningService | NotStarted:
        """Start an instance with a home of its own, which lives as long as it does (D4: no
        `TMPDIR` of its own; it sees that of the commands that use it)."""
        held = contextlib.ExitStack()
        scratch = held.enter_context(scratch_dir(self.project_root, "service-"))
        home = scratch / "home"
        home.mkdir()
        env = {**self.command_env(home), **(extra_env or {}), **service_env(service, ports)}
        launch = ServiceLaunch(
            start=tuple(shlex.split(fill_ports(service.start, ports))),
            stop=None
            if service.stop is None
            else tuple(shlex.split(fill_ports(service.stop, ports))),
            cwd=tree,
            env=env,
            log=log,
            workdir=scratch,
            detached=service.detached,
            stop_timeout_s=service.stop_timeout_s,
            ports=tuple(ports.values()),
        )
        try:
            started = self._host().start(launch)
        except BaseException:
            held.close()
            raise
        if isinstance(started, NotStarted):
            held.close()
            return started
        return RunningService(
            service=service,
            ports=dict(ports),
            handle=started,
            env=env,
            log=log,
            tree=tree,
            number=_number(log),
            held=held,
        )

    def service_command(
        self,
        running: RunningService,
        command: str,
        timeout_s: int,
        *,
        cancel: threading.Event | None = None,
    ) -> CommandOutput:
        """One of the service's own commands, `ready` or `reset`, in its instance's environment."""
        tokens = shlex.split(fill_ports(command, running.ports))
        if cancel is None:
            return self.runner.run(tokens, cwd=running.tree, timeout_s=timeout_s, env=running.env)
        return self.runner.run(
            tokens, cwd=running.tree, timeout_s=timeout_s, env=running.env, cancel=cancel
        )

    def probe_command(
        self,
        service: ExternalService,
        tree: Path,
        extra_env: Mapping[str, str] | None,
        timeout_s: int,
        *,
        cancel: threading.Event | None = None,
    ) -> CommandOutput:
        """Ask a service Lictor doesn't start whether it answers, as any verification command
        runs: from the clone, with a home of its own, and no guard nor ports (0.39.0)."""
        return self.run(shlex.split(service.ready), tree, timeout_s, extra_env, cancel=cancel)

    def service_alive(self, running: RunningService) -> bool:
        return self._host().alive(running.handle)

    def stop_service(self, running: RunningService) -> StopReport:
        return self._host().stop(running.handle)

    def _host(self) -> ServiceHost:
        host = self.spec.services.host
        if host is None:
            raise InternalLictorError("Hay órdenes que necesitan servicios y ningún anfitrión")
        return host

    def _prepare_env(self, run_id: str, home: Path) -> dict[str, str]:
        """Return what `prepare` runs with, which no verification command gets to see."""
        inherited = {
            name: os.environ[name] for name in self.spec.prepare_inherit if name in os.environ
        }
        user_home = Path.home()
        files = {
            name: str(user_home / rel_path)
            for name, rel_path in self.spec.prepare_home_files.items()
            if (user_home / rel_path).is_file()
        }
        answers = {
            name: self._ask_the_tool(run_id, name, command)
            for name, command in self.spec.prepare_ask.items()
        }
        return files | inherited | answers | self._fixed_env(home)

    def _ask_the_tool(self, run_id: str, name: str, command: str) -> str:
        """Ask with the caller's own environment: the answer depends on its home."""
        output = self.runner.run(
            shlex.split(command), cwd=self.project_root, timeout_s=_QUESTION_TIMEOUT_S
        )
        answer = output.stdout.strip()
        if output.returncode != 0 or not answer:
            self._fail(run_id, f"No se pudo averiguar {name}: {output.stderr}", output.returncode)
        return answer

    def ensure(self, run_id: str) -> str | None:
        """Build the environment if this run has none, and return why it can't be trusted.

        After a mismatch it is rebuilt, so the next attempt finds it clean.
        """
        if not self.spec.prepare:
            return None
        recorded = self._read_manifest()
        if recorded is None or recorded.get("run_id") != run_id:
            self._build(run_id, "primera verificación")
            return None

        expected_hash = str(recorded.get("hash"))
        actual_hash = hash_tree(self.env_dir)
        if actual_hash != expected_hash:
            return self._tampered(run_id, expected_hash, actual_hash)

        # Only now: the question runs the environment's own interpreter.
        installed = self._list_plugins(run_id)
        if installed != recorded.get("plugins"):
            return self._tampered(run_id, recorded.get("plugins"), installed)
        self._installed_plugins = installed
        return None

    def _tampered(self, run_id: str, expected: object, actual: object) -> str:
        self._emit(run_id, "env.tampered", {"expected": expected, "actual": actual})
        self._build(run_id, "manipulado")
        return f"El entorno de verificación cambió: esperado {expected}, encontrado {actual}"

    def _read_manifest(self) -> dict[str, object] | None:
        try:
            recorded = json.loads(self.manifest.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return recorded if isinstance(recorded, dict) else None

    def _build(self, run_id: str, reason: str) -> None:
        self.reused = False
        started = time.monotonic()
        self.manifest.unlink(missing_ok=True)
        # Building over what a tool left read-only isn't the environment the hash vouches for.
        remove_tree(self.env_dir)

        tokens = self._tokens(self.spec.prepare)
        with (
            verification_tree(self.vcs, self.place.rev, self.project_root) as tree,
            scratch_dir(self.project_root, "home-") as home,
        ):
            output = self.runner.run(
                tokens,
                cwd=tree,
                timeout_s=_PREPARE_TIMEOUT_S,
                env=self._prepare_env(run_id, home),
            )

        log_dir = self.place.log_dir or self.project_root / ".lictor" / "runs" / run_id / "env"
        log = unused_path(log_dir / "build.log")
        save_output(log, tokens, output)
        if output.returncode != 0:
            tail = "\n".join(output.stderr.strip().splitlines()[-_MAX_ERROR_LINES:])
            self._fail(
                run_id, f"No se pudo preparar el entorno de verificación: {tail}", output.returncode
            )

        self._install_files(run_id)
        plugins = self._list_plugins(run_id)
        env_hash = hash_tree(self.env_dir)
        self.manifest.write_text(
            json.dumps({"run_id": run_id, "hash": env_hash, "plugins": plugins}), encoding="utf-8"
        )
        self._installed_plugins = plugins
        duration_ms = int((time.monotonic() - started) * 1000)
        self._emit(
            run_id,
            "env.built",
            {
                "hash": env_hash,
                "reason": reason,
                "duration_ms": duration_ms,
                "plugins": plugins,
            },
        )

    def _tokens(self, command: str) -> list[str]:
        return shlex.split(command.replace(ENV_DIR_PLACEHOLDER, str(self.env_dir)))

    def _install_files(self, run_id: str) -> None:
        if not self.spec.files:
            return
        target = self._files_dir(run_id)
        for source in self.spec.files:
            shutil.copyfile(source, target / source.name)

    def _files_dir(self, run_id: str) -> Path:
        """Ask the environment where its files go: its layout depends on what built it."""
        answer = self._ask(
            run_id,
            self.spec.files_dir_command,
            "El entorno de verificación no dice dónde instalar sus ficheros",
        ).strip()
        target = Path(answer).resolve()
        if not answer or not target.is_dir() or not target.is_relative_to(self.env_dir.resolve()):
            self._fail(run_id, f"'{answer}' no es un directorio del entorno de verificación")
        return target

    def _list_plugins(self, run_id: str) -> list[str]:
        """Ask the environment what it has installed, without importing any of it."""
        if not self.spec.plugins_command:
            return []
        answer = self._ask(
            run_id,
            self.spec.plugins_command,
            "El entorno de verificación no dice qué plugins tiene instalados",
        )
        plugins = sorted({line.strip() for line in answer.splitlines() if line.strip()})
        refused = [name for name in plugins if not _MODULE_NAME.fullmatch(name)]
        if refused:
            names = ", ".join(refused)
            self._fail(run_id, f"Plugins instalados que no se pueden cargar por nombre: {names}")
        return plugins

    def _ask(self, run_id: str, command: str, failure: str) -> str:
        output = self.run(self._tokens(command), self.env_dir, _QUESTION_TIMEOUT_S)
        if output.returncode != 0:
            self._fail(run_id, f"{failure}: {output.stderr}", output.returncode)
        return output.stdout

    def _fail(self, run_id: str, message: str, exit_code: int | None = None) -> NoReturn:
        self._emit(run_id, "env.failed", {"exit_code": exit_code, "error": message})
        raise EnvironmentUnavailableError(message)

    def _emit(self, run_id: str, name: str, data: dict[str, object]) -> None:
        self.audit.event_log.append(
            new_event(
                self.audit.clock,
                f"lictor.{name}.v1",
                run_id,
                data=data,
            )
        )


def _number(log: Path) -> int:
    """The instance's number, from its log's name (`<id>-<n>.log`)."""
    tail = log.stem.rsplit("-", 1)[-1]
    return int(tail) if tail.isdigit() else 0
