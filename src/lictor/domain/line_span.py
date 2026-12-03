"""The lines a hunk of a diff covers, in the numbering of one side."""

from dataclasses import dataclass


@dataclass(frozen=True)
class LineSpan:
    """Lines a commit adds or changes, `first` to `last` both included, in its own numbering.

    A hunk that only deletes is the line before it, so the function it deleted from counts.
    """

    first: int
    last: int

    def overlaps(self, first: int, last: int) -> bool:
        """Tell whether the lines `first` to `last` share one with this span."""
        return self.first <= last and first <= self.last


def hunk_span(start: int, count: int) -> LineSpan:
    """The span of a hunk `+start,count` of a diff with no context.

    One that only deletes (`count` 0) sits after line `start`: it is that line, the end of what
    held the deleted lines, or the first line when it deleted the start of the file.
    """
    if count == 0:
        line = max(start, 1)
        return LineSpan(line, line)
    return LineSpan(start, start + count - 1)
