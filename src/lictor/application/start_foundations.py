"""What a project's scenarios stand on, checked before anything is spent (0.39.0, ADR-0030).

Two checks, for `doctor` and for a new run, after the controls passed on HEAD: that each entry
point in process was seen entering there, by a green or by the test base, and that the base fails
without each service. A project that declares neither has none of them: no run, no line, no field.
"""

import shutil
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

from lictor.application.base_proof import BaseGround, BaseObserved, ProveBase, control_cases
from lictor.application.entry_check import EntryCheck, Observation, joined
from lictor.application.head_run import HeadPlace
from lictor.application.interface_check import RunBroken
from lictor.application.observed_memory import ObservedMemory, Stored
from lictor.application.ports import Clock, SpecSource
from lictor.application.run_files import relative_to_project
from lictor.application.spec_history import SpecHistory
from lictor.application.usecases.check_project import CheckProjectResult
from lictor.application.verification_env import VerificationEnvironment
from lictor.domain.base_proof import (
    BASE_CHECK,
    base_detail,
    base_problems,
    base_warnings,
)
from lictor.domain.entry_points import EntryOutcome, EntryPoint, ScenarioStep
from lictor.domain.entry_start import (
    ENTRIES_CHECK,
    EntryStart,
    Seen,
    below_ids,
    below_warnings,
    entered_points,
    entry_start_problems,
    point_record,
    rest_note,
    seen_entering,
)
from lictor.domain.errors import SpecError
from lictor.domain.external_service import ExternalServiceDownError
from lictor.domain.model import PreconditionKind, PreconditionProblem, TestCaseResult
from lictor.domain.observed_memory import ObservedKey, memory_key, worth_keeping
from lictor.domain.person_tests import WaitRules
from lictor.domain.services import Declared

SCENARIOS_UNLOADED = "no comprobado: los escenarios no cargan"
NO_BASE = "sin base de pruebas: nada demuestra los servicios antes del primer run"
NOTHING_PASSED = (
    "ningún test de la base pasó en HEAD (se saltan o esperan a un escenario): no demuestra nada"
)
NO_BASE_NOR_SERVICES = "sin base de pruebas: a los puntos de entrada solo los recorren los verdes"

# Builds what observes the greens in an environment, from each scenario's file and its steps.
type EntryCheckOf = Callable[
    [VerificationEnvironment, Mapping[str, str], Mapping[str, tuple[ScenarioStep, ...]]], EntryCheck
]


@dataclass(frozen=True)
class FoundationCheck:
    """One of the two checks, as `CheckPreconditions` tells it."""

    name: str
    problems: tuple[PreconditionProblem, ...] = ()
    warnings: tuple[str, ...] = ()
    detail: str | None = None
    skipped: str | None = None


@dataclass(frozen=True)
class Foundations:
    """The checks made, and what `run.started` keeps of them."""

    checks: tuple[FoundationCheck, ...] = ()
    record: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class HeadGround:
    """HEAD as its controls left it: where they ran, what they gave and what was due there.

    `stop` is why nothing else runs, if something found before already stops everything. `fresh`
    observes again what is remembered.
    """

    place: HeadPlace
    env_id: str
    survey_dir: Path
    result: CheckProjectResult | None = None
    waits: WaitRules | None = None
    stop: str | None = None
    fresh: bool = False


@dataclass(frozen=True)
class Watching:
    """What an observation of this project depends on besides the commit and its tests."""

    driver: tuple[str, ...]
    writable: tuple[str, ...]
    acceptance_run: str
    lictor_version: str
    profile: str
    profile_version: str


@dataclass(frozen=True)
class _Before:
    """The base as it ran with the other controls: its cases, or why it can't be run again.

    `excused` when something already says so with a ✗ of its own: then a point nobody was seen
    entering may be the base's, and isn't told as missing.
    """

    cases: tuple[TestCaseResult, ...] = ()
    untold: str | None = None
    excused: bool = False


@dataclass(frozen=True)
class _Look:
    """What some tests entered by, now or before: how many ran for it and how long they took,
    what stopped it, and the key it is kept by if it told something of every one."""

    observation: Observation = field(default_factory=Observation)
    problems: tuple[PreconditionProblem, ...] = ()
    warnings: tuple[str, ...] = ()
    tests: int = 0
    duration_ms: int = 0
    keep: str | None = None
    remembered_at: str = ""

    @property
    def entered(self) -> frozenset[str]:
        return entered_points(self.observation.facts.values())


@dataclass(frozen=True)
class _Looks:
    """What the greens and the base entered by, together."""

    greens: _Look
    base: _Look
    outcomes: Mapping[str, EntryOutcome]
    seen: Seen
    observed_at: str
    note: str = ""  # why greens that name no point were observed too, if they were

    @property
    def both(self) -> tuple[_Look, _Look]:
        return self.greens, self.base

    @property
    def problems(self) -> tuple[PreconditionProblem, ...]:
        return (*self.greens.problems, *self.base.problems)

    @property
    def tests(self) -> int:
        return sum(look.tests for look in self.both)

    @property
    def duration_ms(self) -> int:
        return sum(look.duration_ms for look in self.both)

    @property
    def remembered_at(self) -> str | None:
        """When what is told was seen, if nothing ran now: the oldest of what is remembered."""
        if self.tests:
            return None
        return min((look.remembered_at for look in self.both if look.remembered_at), default=None)

    def cost(self) -> str:
        """Whether it was seen now or before in this same commit; nothing if no test was."""
        if self.tests:
            tests = f"{self.tests} {'test' if self.tests == 1 else 'tests'}"
            return f" Observado ahora en {tests}, {round(self.duration_ms / 1000)} s{self.note}."
        if self.remembered_at is None:
            return ""
        day, _, hour = self.remembered_at.partition("T")
        return f" Observado el {day} {hour[:5]} UTC en este mismo commit."


@dataclass(frozen=True)
class StartFoundations:
    """Check the entry points and the test base on HEAD.

    `observer` is None when the profile can't observe the entry points, or none is in process.
    `base_runs` is None without a declared base.
    """

    points: tuple[EntryPoint, ...]
    services: Sequence[Declared]
    acceptance_needs: Sequence[str]
    watching: Watching
    spec_source: SpecSource
    clock: Clock
    memory: ObservedMemory
    observer: EntryCheckOf | None = None
    base_runs: ProveBase | None = None

    @property
    def names(self) -> tuple[str, ...]:
        """The checks this project has."""
        return ((ENTRIES_CHECK,) if self.points else ()) + (BASE_CHECK,)

    def execute(self, ground: HeadGround) -> Foundations:
        """Both checks, in order: the base's cases are read once, for what it enters and for what
        it needs."""
        before = self._base_before(ground)
        looked = _Look()
        checks: list[FoundationCheck] = []
        record: dict[str, object] = {}
        if self.points:
            entries, looked, kept = self._entries(ground, before)
            checks.append(entries)
            record["entry_points"] = kept
        base, kept_base = self._base(ground, before, looked)
        checks.append(base)
        if kept_base:
            record["base"] = kept_base
        else:  # why there is none, which the report tells apart
            record["base_missing"] = "sin_comprobar" if self.base_runs else "sin_declarar"
        return Foundations(tuple(checks), record)

    def _base_before(self, ground: HeadGround) -> _Before:
        """The cases the base had with the other controls on HEAD, if any passed."""
        if self.base_runs is None:
            return _Before()
        control = self.base_runs.base.control
        result = ground.result
        if result is None or not _went_well(result, control):
            untold = f"no comprobado: el control '{control}' de la base no pasó en HEAD"
            return _Before(untold=untold, excused=True)
        cases = control_cases(result, control) or ()
        if not any(case.status == "passed" for case in cases):
            return _Before(untold=NOTHING_PASSED)
        return _Before(cases)

    # The entry points.

    def _entries(
        self, ground: HeadGround, before: _Before
    ) -> tuple[FoundationCheck, _Look, dict[str, object]]:
        """«Puntos de entrada», what the base cost in it, and its record."""
        features = ground.place.project_root / "features"
        kept: dict[str, object] = {"points": [point_record(point) for point in self.points]}
        try:
            scenarios = self.spec_source.load(features)
            steps = self.spec_source.steps(features)
        except SpecError:
            return FoundationCheck(ENTRIES_CHECK, skipped=SCENARIOS_UNLOADED), _Look(), kept
        classes = SpecHistory(ground.place.vcs, self.spec_source).classify(
            {s.id.value: s.spec_hash for s in scenarios}
        )
        greens = [sid for sid, found in classes.items() if found == "green"]
        start = EntryStart(self.points, steps, set(steps) - set(greens))
        told = FoundationCheck(
            ENTRIES_CHECK,
            warnings=(
                *start.warnings(self.services, self.acceptance_needs),
                *self._unobservable(),
            ),
            detail=start.detail(),
        )
        if self.observer is None:
            return told, _Look(), kept
        if ground.stop is not None:
            return replace(told, skipped=ground.stop), _Look(), kept
        files = {s.id.value: s.file for s in scenarios}
        check = self.observer(ground.place.environment, files, steps)
        looks = self._look(ground, check, greens, base=bool(before.cases))
        self._remember(looks)
        kept |= self._record(looks)
        return self._judged(told, looks, before), looks.base, kept

    def _unobservable(self) -> tuple[str, ...]:
        """That the profile can't observe the points in process, if there are any."""
        if self.observer is not None or not any(point.in_process for point in self.points):
            return ()
        return (
            f"el perfil {self.watching.profile} no observa los puntos de entrada: no se comprueba "
            "que los tests entren por ellos",
        )

    def _look(
        self, ground: HeadGround, check: EntryCheck, greens: Sequence[str], *, base: bool
    ) -> _Looks:
        """What the greens that name a point entered by, then the base's tests, if it has any
        that passed; nothing more runs once a problem was found."""
        asked = check.naming(greens)
        first = self._look_at_greens(ground, check, asked) if asked else _Look()
        second = _Look()
        if self.base_runs is not None and base and not first.problems:
            second = self._look_at_base(ground, self.base_runs)
        looks = _Looks(
            first,
            second,
            check.judged(first.observation, asked),
            self._seen(first, second),
            self.clock.now_iso(),
        )
        left = [sid for sid in greens if sid not in asked]
        if looks.problems or not looks.seen.unseen or not left:
            return looks
        return self._with_the_rest(looks, self._look_at_greens(ground, check, left, rest=True))

    def _seen(self, greens: _Look, base: _Look) -> Seen:
        """Who saw each point enter, between the greens and the base."""
        states = joined(greens.observation, base.observation).states
        return seen_entering(states, greens.entered, base.entered, self.points)

    def _with_the_rest(self, looks: _Looks, rest: _Look) -> _Looks:
        """The greens that name no point, observed only because one wasn't seen: they may enter it
        with other words. They count for who saw it, and nothing else is judged of them."""
        first = looks.greens
        greens = replace(
            first,
            observation=joined(first.observation, rest.observation),
            problems=rest.problems,
            tests=first.tests + rest.tests,
            duration_ms=first.duration_ms + rest.duration_ms,
            # Kept as one, and only if neither run left a test untold.
            keep=None if first.warnings or rest.warnings else rest.keep or first.keep,
            remembered_at=first.remembered_at or rest.remembered_at,
        )
        return replace(
            looks,
            greens=greens,
            seen=self._seen(greens, looks.base),
            note=rest_note(rest.tests, tuple(looks.seen.unseen)),
        )

    def _look_at_greens(
        self, ground: HeadGround, check: EntryCheck, asked: Sequence[str], *, rest: bool = False
    ) -> _Look:
        """The greens' entries: what is remembered of them, and a run of the others alone. `rest`
        are those that name no point."""
        key = self._key(ground, self.watching.driver, (), self.watching.acceptance_run)
        stored = self._stored(ground, key)
        missing = [sid for sid in asked if sid not in stored.observation.facts]
        if not missing:
            return _Look(stored.observation, remembered_at=stored.observed_at)
        began = time.monotonic()
        ran = self._observe(ground, check, missing, rest=rest)
        if isinstance(ran, PreconditionProblem):
            return _Look(problems=(ran,))
        seen = joined(stored.observation, ran)
        return _Look(
            seen,
            warnings=_untold([sid for sid in missing if sid not in ran.facts]),
            tests=len(missing),
            duration_ms=int((time.monotonic() - began) * 1000),
            keep=key if worth_keeping(seen.facts, asked) else None,
        )

    def _observe(
        self, ground: HeadGround, check: EntryCheck, asked: Sequence[str], *, rest: bool
    ) -> Observation | PreconditionProblem:
        """Run these greens alone, observed; or why nothing was read of any of them."""
        evidence = ground.survey_dir / ("entrada-resto" if rest else "entrada")
        shutil.rmtree(evidence, ignore_errors=True)
        evidence.mkdir(parents=True)
        try:
            ran = check.observe_head(ground.env_id, evidence, asked)
        except ExternalServiceDownError as silent:
            reason = silent.downs[0].reason.partition("\n")[0]
            return PreconditionProblem(
                "environment", f"no se pudo observar por dónde entran los verdes: {reason}"
            )
        if isinstance(ran, RunBroken):
            kind: PreconditionKind = "environment" if ran.kind == "L0-entorno" else "config"
            return PreconditionProblem(kind, ran.reason)
        if ran.observation.facts:
            return ran.observation
        shown = relative_to_project(evidence, ground.place.project_root)
        why = f"{ran.untold}. " if ran.untold else ""
        return PreconditionProblem(
            "config",
            f"los tests que {'no ' if rest else ''}nombran un punto de entrada no dijeron nada en "
            f"HEAD: {', '.join(asked)}. {why}Lo que dejaron está en {shown}/",
        )

    def _look_at_base(self, ground: HeadGround, base: ProveBase) -> _Look:
        """The base's entries, remembered or from one run of its control."""
        control = base.control
        command = control.run if control is not None else ""
        key = self._key(ground, (), base.base.paths, command)
        stored = self._stored(ground, key)
        if stored.observed_at:
            return _Look(stored.observation, remembered_at=stored.observed_at)
        seen: BaseObserved = base.observe(_base_ground(ground))
        if seen.run.problems:
            return _Look(problems=seen.run.problems)
        if not seen.observation.facts:
            shown = relative_to_project(
                ground.survey_dir / "base" / "entrada", ground.place.project_root
            )
            why = (
                "la base de pruebas no dijo nada al observar por dónde entra: lo que dejó está en "
                f"{shown}/"
            )
            return _Look(problems=_config([why]))
        return _Look(
            seen.observation,
            tests=len(seen.asked),
            duration_ms=seen.run.duration_ms,
            keep=key if worth_keeping(seen.observation.facts, seen.asked) else None,
        )

    def _stored(self, ground: HeadGround, key: str) -> Stored:
        """What is remembered under a key: nothing, seen never, when there is none to read."""
        kept = None if ground.fresh else self.memory.read(key)
        return kept or Stored(Observation(), "")

    def _key(
        self, ground: HeadGround, driver: tuple[str, ...], base: tuple[str, ...], command: str
    ) -> str:
        """What an observation of HEAD is kept by."""
        return memory_key(
            ObservedKey(
                head=ground.place.vcs.get_head_sha(),
                entries=tuple((p.id, str(p.enters)) for p in self.points if p.in_process),
                driver_roots=driver,
                base_roots=base,
                writable=self.watching.writable,
                command=command,
                lictor_version=self.watching.lictor_version,
                profile=self.watching.profile,
                profile_version=self.watching.profile_version,
            )
        )

    def _remember(self, looks: _Looks) -> None:
        """Keep what was observed now, unless it ends in a ✗: that is always seen again."""
        if looks.problems or looks.seen.unseen:
            return
        for look in looks.both:
            if look.keep is not None:
                self.memory.write(look.keep, look.observation, looks.observed_at)

    def _judged(self, told: FoundationCheck, looks: _Looks, before: _Before) -> FoundationCheck:
        """The check with what was observed: a point nobody was seen entering is the project's to
        fix, unless its base, which might enter it, couldn't be run."""
        told = replace(
            told,
            warnings=(
                *told.warnings,
                *looks.greens.warnings,
                *below_warnings(looks.outcomes, self.points),
            ),
            detail=f"{told.detail}{looks.cost()}",
        )
        if looks.problems:
            return replace(told, problems=looks.problems)
        if looks.seen.unseen and before.excused:
            return replace(told, skipped=before.untold)
        unseen = entry_start_problems(looks.seen, self.points)
        return replace(told, problems=_config(unseen))

    def _record(self, looks: _Looks) -> dict[str, object]:
        """What `run.started` keeps of the observation: who saw each point, and since when."""
        remembered = looks.remembered_at
        return {
            "seen": dict(looks.seen.by),
            "below": below_ids(looks.outcomes),
            "observed": "now" if remembered is None else "remembered",
            "observed_at": remembered or looks.observed_at,
            "tests": sum(len(look.observation.facts) for look in looks.both),
            "duration_ms": looks.duration_ms,
        }

    # The test base.

    def _base(
        self, ground: HeadGround, before: _Before, looked: _Look
    ) -> tuple[FoundationCheck, dict[str, object]]:
        """«Base de pruebas»: each service it uses, withdrawn; a warning when there is no base."""
        if self.base_runs is None:
            why = NO_BASE if self.services else NO_BASE_NOR_SERVICES
            return FoundationCheck(BASE_CHECK, warnings=(why,)), {}
        if ground.stop is not None or before.excused:
            return FoundationCheck(BASE_CHECK, skipped=ground.stop or before.untold), {}
        if before.untold is not None:
            return FoundationCheck(BASE_CHECK, warnings=(before.untold,)), {}
        proof = self.base_runs.withdraw(_base_ground(ground), before.cases)
        uncovered = self.base_runs.base.uncovered
        runs = proof.runs + bool(looked.tests)
        took = proof.duration_ms + looked.duration_ms
        check = FoundationCheck(
            BASE_CHECK,
            (*_config(base_problems(proof.results, proof.groups)), *proof.problems),
            base_warnings(proof.results, proof.groups),
            base_detail(proof.results, uncovered, runs, took),
        )
        return check, {
            "pieces": {result.piece: result.record() for result in proof.results},
            "uncovered": [{"piece": left.piece, "why": left.why} for left in uncovered],
            "runs": runs,
            "duration_ms": took,
        }


def _went_well(result: CheckProjectResult, control: str) -> bool:
    """Whether a control had its turn on HEAD and nothing says it failed."""
    failed = {failure.id for failure in result.failures}
    return control in {entry.control.id for entry in result.controls} - failed


def _base_ground(ground: HeadGround) -> BaseGround:
    return BaseGround(ground.place, ground.env_id, ground.survey_dir / "base", ground.waits)


def _untold(ids: Sequence[str]) -> tuple[str, ...]:
    """The greens that name a point and whose test nothing was read of, although others' was."""
    if not ids:
        return ()
    return (f"nombran un punto de entrada y su test no se pudo observar: {', '.join(ids)}",)


def _config(messages: Sequence[str]) -> tuple[PreconditionProblem, ...]:
    return tuple(PreconditionProblem("config", message) for message in messages)
