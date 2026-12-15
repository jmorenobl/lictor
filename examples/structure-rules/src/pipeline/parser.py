"""Reads a pipeline from its text, one statement per line.

step <name> -> <next>
group <name>: <first step> <second step> ...
check <name>: <field> <operator> <value>
"""

from pipeline.errors import PipelineError
from pipeline.model import Check, Pipeline, Step


def parse_pipeline(text: str) -> Pipeline:
    """The pipeline the text describes."""
    groups: dict[str, str] = {}
    steps: list[Step] = []
    checks: list[Check] = []
    for line in text.splitlines():
        match line.replace(":", " ").split():
            case []:
                continue
            case ["step", name, "->", next_step]:
                steps.append(Step(name, next_step))
            case ["group", name, first, *_]:
                groups[name] = first
            case ["check", name, field, operator, value]:
                checks.append(Check(name, field, operator, int(value)))
            case _:
                raise PipelineError(f"no entiendo la línea: {line!r}")
    # A group is an alias of its first step.
    steps = [Step(step.name, groups.get(step.next_step, step.next_step)) for step in steps]
    return Pipeline(tuple(steps), tuple(checks))
