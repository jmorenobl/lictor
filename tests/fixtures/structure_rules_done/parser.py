"""Reads a pipeline from its text, once groups repeat (GRP-001 of `examples/structure-rules/`).

step <name> -> <next>
group <name> [until <field> <operator> <value>]: <first step> <second step> ...
check <name>: <field> <operator> <value>
"""

from pipeline.errors import PipelineError
from pipeline.model import Check, Condition, Group, Pipeline, Step


def parse_pipeline(text: str) -> Pipeline:
    """The pipeline the text describes."""
    steps: list[Step] = []
    groups: list[Group] = []
    checks: list[Check] = []
    for line in text.splitlines():
        match line.replace(":", " ").split():
            case []:
                continue
            case ["step", name, "->", next_step]:
                steps.append(Step(name, next_step))
            case ["group", name, "until", field, operator, value, *body]:
                groups.append(Group(name, tuple(body), Condition(field, operator, int(value))))
            case ["group", name, *body]:
                groups.append(Group(name, tuple(body), None))
            case ["check", name, field, operator, value]:
                checks.append(Check(name, Condition(field, operator, int(value))))
            case _:
                raise PipelineError(f"no entiendo la línea: {line!r}")
    return Pipeline(tuple(steps), tuple(groups), tuple(checks))
