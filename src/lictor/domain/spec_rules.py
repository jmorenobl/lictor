"""What a feature must be for Lictor to load it: the same rule for `load_spec` and `doctor`.

The adapter reads each file and says what it found, with no type of the Gherkin parser; this
module decides what is wrong, where, and what to do about it. Every problem is listed, not only
the first, so a person fixes them all in one pass.
"""

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

from lictor.domain.errors import SpecError
from lictor.domain.model import ScenarioId

ID_FORM = "@PREFIJO-NNN"
FEATURES_DIR = "features/"


@dataclass(frozen=True)
class TagSeen:
    name: str
    line: int


@dataclass(frozen=True)
class StepSeen:
    """A step as written: its kind once «Y»/«Pero» take the one before (`given`, `when` or
    `then`), its text without the keyword, and its line."""

    kind: str
    text: str
    line: int


@dataclass(frozen=True)
class ScenarioSeen:
    """A scenario as written: its tags, and whether its keyword or examples make it an outline."""

    name: str
    line: int
    tags: tuple[TagSeen, ...] = ()
    outline: bool = False
    # The line of its first step when it is an `And`/`But` or a `*`, of no kind (S6, S28).
    leading_conjunction: int | None = None
    # Its steps in the order they run: the feature's background, its rule's, and its own (0.39.0).
    steps: tuple[StepSeen, ...] = ()


@dataclass(frozen=True)
class FeatureFile:
    """One `.feature` file: what couldn't be parsed, or its feature, tags and scenarios.

    `level_tags` are the tags of the feature and of its rules, as ("Feature" | "Rule", tag).
    A file without a feature has `feature_name` None.
    """

    file: str
    error: str | None = None
    error_line: int | None = None
    feature_name: str | None = None
    feature_line: int | None = None
    level_tags: tuple[tuple[str, TagSeen], ...] = ()
    scenarios: tuple[ScenarioSeen, ...] = ()
    # The lines of the backgrounds whose first step is an `And`/`But` (S6).
    leading_background_conjunctions: tuple[int, ...] = ()
    # Every step of its backgrounds and scenarios, whatever kind it is (S9).
    steps: tuple[StepSeen, ...] = ()


@dataclass(frozen=True)
class SpecProblem:
    """Where a feature is wrong, what is wrong and what to do; `line` None means the whole file.

    A problem that isn't `blocking` keeps nothing from loading: an empty file or a feature without
    scenarios demands nothing. `doctor` shows it as a warning and the run goes on without it.
    """

    file: str
    line: int | None
    message: str
    fix: str
    blocking: bool = True

    def __str__(self) -> str:
        place = self.file if self.line is None else f"{self.file}:{self.line}"
        return f"{place}: {self.message}. {self.fix}"


def _is_id(tag: str) -> bool:
    try:
        ScenarioId.from_tag(tag)
    except SpecError:
        return False
    return True


_LEVEL_NAMES = {"Feature": "la característica", "Rule": "una regla"}


def _level_problems(feature: FeatureFile) -> list[SpecProblem]:
    return [
        SpecProblem(
            feature.file,
            tag.line,
            f"la etiqueta {tag.name} está en {_LEVEL_NAMES.get(level, level)}, "
            "y los IDs van en cada escenario",
            "Muévela al escenario que identifica.",
        )
        for level, tag in feature.level_tags
        if _is_id(tag.name)
    ]


def _scenario_problem(file: str, scenario: ScenarioSeen) -> SpecProblem | None:
    """What keeps one scenario from loading, its ID's uniqueness aside."""
    where = f"el escenario «{scenario.name}»"
    names = [tag.name for tag in scenario.tags]
    if scenario.leading_conjunction is not None:
        of = f"del escenario «{scenario.name}»"
        return _leading_conjunction(file, scenario.leading_conjunction, of)
    if scenario.outline:
        return SpecProblem(
            file,
            scenario.line,
            f"{where} es un Esquema del escenario (Scenario Outline), que Lictor no admite",
            "Escribe un escenario por cada fila de Examples, cada uno con su ID.",
        )
    if not names:
        return SpecProblem(
            file,
            scenario.line,
            f"{where} no tiene ID",
            f"Ponle encima una etiqueta única con la forma {ID_FORM}, por ejemplo @ROM-001.",
        )
    if len(names) > 1:
        return SpecProblem(
            file,
            scenario.line,
            f"{where} tiene varias etiquetas: {', '.join(names)}",
            f"Deja solo su ID, {ID_FORM}: Lictor no admite otras etiquetas en un escenario.",
        )
    if not _is_id(names[0]):
        return SpecProblem(
            file,
            scenario.line,
            f"{where} tiene la etiqueta «{names[0]}», que no es un ID",
            f"Usa la forma {ID_FORM}: mayúsculas, un guion y un número, por ejemplo @ROM-001.",
        )
    return None


def _leading_conjunction(file: str, line: int, of: str) -> SpecProblem:
    """A first step that is an `And`/`But` or a `*`: it follows no step, or says no kind, so
    Gherkin gives it none, and a runner may refuse it (the profile's does, at collection) (S6 of
    0.25.0, S28)."""
    return SpecProblem(
        file,
        line,
        f"el primer paso {of} empieza por «Y», «Pero» o «*», que no dicen si es un Dado, un "
        "Cuando o un Entonces",
        "Empiézalo por Dado, Cuando o Entonces.",
    )


def _file_problems(feature: FeatureFile, seen: dict[str, tuple[str, int]]) -> list[SpecProblem]:
    if feature.error is not None:
        return [
            SpecProblem(
                feature.file,
                feature.error_line,
                f"no se puede leer: {feature.error}",
                "Corrige la sintaxis Gherkin.",
            )
        ]
    if feature.feature_name is None:
        return [
            SpecProblem(
                feature.file,
                None,
                "está vacío: no tiene ninguna característica",
                "Escribe en él una característica con sus escenarios, o bórralo.",
                blocking=False,
            )
        ]
    problems = _level_problems(feature)
    problems.extend(
        _leading_conjunction(feature.file, line, "de unos antecedentes")
        for line in feature.leading_background_conjunctions
    )
    if not feature.scenarios:
        problems.append(
            SpecProblem(
                feature.file,
                feature.feature_line,
                f"la característica «{feature.feature_name}» no tiene escenarios",
                "Añade al menos uno, o borra el fichero.",
                blocking=False,
            )
        )
    for scenario in feature.scenarios:
        problem = _scenario_problem(feature.file, scenario)
        if problem is not None:
            problems.append(problem)
            continue
        sid = scenario.tags[0].name
        if sid in seen:
            first_file, first_line = seen[sid]
            problems.append(
                SpecProblem(
                    feature.file,
                    scenario.line,
                    f"el escenario «{scenario.name}» usa el ID {sid}, "
                    f"que ya tiene {first_file}:{first_line}",
                    f"Cambia uno de los dos: cada ID es único en {FEATURES_DIR}.",
                )
            )
        else:
            seen[sid] = (feature.file, scenario.line)
    return problems


_QUOTED = re.compile(r'"[^"]*"')
_HOLE = '"…"'
_KIND_WORD = {"given": "Dado", "when": "Cuando", "then": "Entonces"}


def _pattern(text: str) -> str:
    """A step's text with each value in quotes as a hole, as a step's pattern reads it."""
    return _QUOTED.sub(_HOLE, text)


def step_overlaps(files: Sequence[FeatureFile]) -> list[SpecProblem]:
    """The steps whose text, with the values in quotes as holes, begins with another's of the
    same kind, and which that other's pattern matches whole (S9).

    A pattern with a hole matches a longer line that starts as it does when the hole can take
    the rest: `dura "…" días` matches `dura "41" días y su prórroga "69" días`, but `es "…" 0`
    doesn't match `es "x" 0.0`, whose text doesn't end in ` 0`.
    If the shorter step's pattern wins, the test fails by an error of its own step, not by an
    assertion, and Lictor reads it as a faulty driver. A warning: two steps can be meant so.
    """
    shorter = _patterns_with_holes(files)
    return [
        _overlap(feature.file, step, begun)
        for feature in files
        for step in feature.steps
        if (begun := _begun_by(step, shorter)) is not None
    ]


type _Patterns = dict[tuple[str, str], tuple[str, int]]


def _patterns_with_holes(files: Sequence[FeatureFile]) -> _Patterns:
    """Each kind and pattern with a hole, and where it is first written."""
    found: _Patterns = {}
    for feature in files:
        for step in feature.steps:
            pattern = _pattern(step.text)
            if _HOLE in pattern:
                found.setdefault((step.kind, pattern), (feature.file, step.line))
    return found


def _begun_by(step: StepSeen, shorter: _Patterns) -> tuple[str, int] | None:
    """Where a shorter pattern of the step's kind that it begins with is written, if any."""
    pattern = _pattern(step.text)
    return next(
        (
            where
            for (kind, short), where in shorter.items()
            if kind == step.kind
            and short != pattern
            and pattern.startswith(short)
            and _matches_whole(short, step.text)
        ),
        None,
    )


def _matches_whole(short: str, text: str) -> bool:
    """Whether a pattern matches the whole text when each hole takes any text in quotes."""
    regex = '".*"'.join(re.escape(part) for part in short.split(_HOLE))
    return re.fullmatch(regex, text) is not None


def _overlap(file: str, step: StepSeen, begun: tuple[str, int]) -> SpecProblem:
    kind = _KIND_WORD.get(step.kind, "paso")
    return SpecProblem(
        file,
        step.line,
        f"el {kind} «{step.text}» empieza como otro, de {begun[0]}:{begun[1]}: con los valores "
        "entre comillas como huecos, el patrón de ese también casa con este",
        "Un valor por paso, o textos que no empiecen por el entero de otro del mismo tipo.",
        blocking=False,
    )


# The control and format characters a person may mean, and still can't see in a step.
_HIDDEN_CATEGORIES = ("Cc", "Cf")
# The last code point a four-digit escape can write; past it, the escape takes eight.
_LAST_SHORT_ESCAPE = 0xFFFF


def _hidden(char: str) -> bool:
    return unicodedata.category(char) in _HIDDEN_CATEGORIES


def _escape(char: str) -> str:
    """The escape of a character, as a step written with escapes would carry it."""
    code = ord(char)
    return f"\\u{code:04x}" if code <= _LAST_SHORT_ESCAPE else f"\\U{code:08x}"


def _shown(text: str, marks: bool) -> str:
    """`text` with each character nobody sees, and with `marks` each combining mark, escaped."""
    return "".join(
        _escape(char) if _hidden(char) or (marks and unicodedata.combining(char)) else char
        for char in text
    )


def _hidden_problem(file: str, step: StepSeen) -> SpecProblem | None:
    """Why a step's text holds what nobody sees, or None."""
    hidden = [char for char in dict.fromkeys(step.text) if _hidden(char)]
    if hidden:
        codes = ", ".join(f"U+{ord(char):04X}" for char in hidden)
        what, example, marks = f"un carácter que no se ve ({codes})", _escape(hidden[0]), False
    elif unicodedata.normalize("NFC", step.text) != step.text:
        mark = next(char for char in step.text if unicodedata.combining(char))
        what, example = "una letra con su acento aparte (no está en NFC)", _escape(mark)
        marks = True
    else:
        return None
    return SpecProblem(
        file,
        step.line,
        f"el paso «{_shown(step.text, marks)}» tiene {what}",
        f"Si el escenario lo quiere, escríbelo como escape ({example}) y di en hints que el driver "
        "convierte los escapes antes de llamar a la interfaz; si no, quítalo.",
        blocking=False,
    )


def hidden_characters(files: Sequence[FeatureFile]) -> list[SpecProblem]:
    """The steps whose text holds a character nobody sees, or isn't in NFC (S67).

    A zero-width space, a byte order mark or a letter with a combining accent look like nothing,
    or like their composed form, in a review and in a diff; an editor may also drop or normalize
    them on save, which changes the scenario without anyone seeing it. A warning: the scenario
    may mean them, and then an escape the driver converts, as `hints` asks, says so where it can
    be read. Only the text of steps is read, not their tables or doc strings.
    """
    return [
        problem
        for feature in files
        for step in feature.steps
        if (problem := _hidden_problem(feature.file, step)) is not None
    ]


def spec_problems(files: Sequence[FeatureFile]) -> list[SpecProblem]:
    """Everything that keeps these features from loading, file by file and in order."""
    seen: dict[str, tuple[str, int]] = {}
    problems = [problem for feature in files for problem in _file_problems(feature, seen)]
    problems.extend(step_overlaps(files))
    problems.extend(hidden_characters(files))
    if not any(feature.scenarios or feature.error for feature in files):
        problems.append(
            SpecProblem(
                FEATURES_DIR,
                None,
                "no hay ningún escenario",
                "Escribe al menos un fichero .feature con un escenario.",
            )
        )
    return problems


_ORDER_SHOWN = 8


def pending_order(files: Sequence[str]) -> str | None:
    """In which order a run takes the files with pending scenarios (S47), or None if none."""
    if not files:
        return None
    shown = ", ".join(files[:_ORDER_SHOWN])
    rest = f" y {len(files) - _ORDER_SHOWN} más" if len(files) > _ORDER_SHOWN else ""
    return f"un run los implementa por ruta, y dentro de cada fichero en su orden: {shown}{rest}"


def blocking(problems: Sequence[SpecProblem]) -> list[SpecProblem]:
    """The problems that keep the features from loading."""
    return [problem for problem in problems if problem.blocking]


def describe_spec_problems(problems: Sequence[SpecProblem]) -> str:
    """One problem per line, for an error that has to list them all."""
    return "\n".join(f"- {problem}" for problem in problems)
