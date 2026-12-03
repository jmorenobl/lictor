"""What a refactor rewrote that its scenario didn't write (S63, S43; amendment of ADR-0010).

The gate of the refactor works by file (F84): inside a file its scenario changed, a refactor may
rewrite code integrated and reviewed in earlier runs, or what the driver wrote as the interface
(literal tables a person compares with a document), and every control stays green. Nothing is
discarded for it; the journal and `report.md` say which lines, so the review knows where to look.

The lines are the parent's, before the refactor: each with the commit that last wrote it there.
The scenario's own are the green's commit; a driver's commit is told by its subject.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from lictor.domain.line_span import LineSpan

# The subject of the commit that seals a driver: what tells the driver's lines apart in a blame.
DRIVER_COMMIT_MESSAGE = "chore(lictor): driver de aceptación"


@dataclass(frozen=True)
class LineOrigin:
    """A line the refactor changed or deleted, in its parent's numbering, and who wrote it."""

    path: str
    line: int
    commit: str
    subject: str


type Spans = Mapping[str, tuple[LineSpan, ...]]


@dataclass(frozen=True)
class Rewritten:
    """What a refactor rewrote outside its scenario: earlier code, and the driver's lines."""

    earlier: Spans
    driver: Spans

    @property
    def empty(self) -> bool:
        return not self.earlier and not self.driver

    def report_lines(self) -> list[str]:
        """What `report.md` says under the refactor: one line for each side with lines."""
        sides = (
            ("Reescribió código que su escenario no escribió", self.earlier),
            ("Reescribió líneas del driver", self.driver),
        )
        return [f"  - {what}: {_spans_text(spans)}" for what, spans in sides if spans]

    def record(self) -> dict[str, object]:
        """What `scenario.refactored` keeps."""
        return {"earlier": _spans_record(self.earlier), "driver": _spans_record(self.driver)}

    @staticmethod
    def of(value: object) -> "Rewritten":
        """Read back what `record` wrote; a record of 0.27.0, or one that can't be read, tells
        nothing."""
        if not isinstance(value, Mapping):
            return NOTHING_REWRITTEN
        earlier, driver = _spans_or_none(value.get("earlier")), _spans_or_none(value.get("driver"))
        if earlier is None or driver is None:
            return NOTHING_REWRITTEN
        return Rewritten(earlier, driver)


NOTHING_REWRITTEN: Final = Rewritten({}, {})


def rewritten(origins: Sequence[LineOrigin], green: str, driver_subject: str) -> Rewritten:
    """The lines a refactor rewrote that its green's commit didn't write, told apart by whether a
    driver's commit wrote them."""
    earlier: dict[str, list[int]] = {}
    driver: dict[str, list[int]] = {}
    for origin in origins:
        if origin.commit == green:
            continue
        side = driver if origin.subject == driver_subject else earlier
        side.setdefault(origin.path, []).append(origin.line)
    return Rewritten(_as_spans(earlier), _as_spans(driver))


def _as_spans(lines: Mapping[str, list[int]]) -> dict[str, tuple[LineSpan, ...]]:
    found: dict[str, tuple[LineSpan, ...]] = {}
    for path, numbers in sorted(lines.items()):
        spans: list[LineSpan] = []
        for number in sorted(set(numbers)):
            if spans and spans[-1].last == number - 1:
                spans[-1] = LineSpan(spans[-1].first, number)
            else:
                spans.append(LineSpan(number, number))
        found[path] = tuple(spans)
    return found


def _spans_text(spans: Spans) -> str:
    return "; ".join(
        f"`{path}` {', '.join(_span_text(s) for s in found)}" for path, found in spans.items()
    )


def _span_text(span: LineSpan) -> str:
    return str(span.first) if span.first == span.last else f"{span.first}-{span.last}"


def _spans_record(spans: Spans) -> dict[str, list[list[int]]]:
    return {path: [[s.first, s.last] for s in found] for path, found in spans.items()}


def _spans_or_none(value: object) -> dict[str, tuple[LineSpan, ...]] | None:
    if not isinstance(value, Mapping):
        return None
    found: dict[str, tuple[LineSpan, ...]] = {}
    for path, raw in value.items():
        spans = [_span_or_none(item) for item in raw] if isinstance(raw, list) else [None]
        if not isinstance(path, str) or None in spans:
            return None
        found[path] = tuple(s for s in spans if s is not None)
    return found


def _span_or_none(item: object) -> LineSpan | None:
    match item:
        case [int(first), int(last)]:
            return LineSpan(first, last)
        case _:
            return None
