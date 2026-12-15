"""The pipeline's model once groups repeat (GRP-001 of `examples/structure-rules/`)."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Condition:
    """`field operator value`, as a check and a group's `until` write it."""

    field: str
    operator: str
    value: int


@dataclass(frozen=True)
class Step:
    """A step and the one that runs after it."""

    name: str
    next_step: str


@dataclass(frozen=True)
class Group:
    """Steps that run in order, again until their condition holds."""

    name: str
    steps: tuple[str, ...]
    until: Condition | None


@dataclass(frozen=True)
class Check:
    """Stops the pipeline unless its condition holds."""

    name: str
    condition: Condition


@dataclass(frozen=True)
class Pipeline:
    """The steps, groups and checks of a pipeline, in the order they were written."""

    steps: tuple[Step, ...]
    groups: tuple[Group, ...]
    checks: tuple[Check, ...]

    def after(self, name: str) -> str:
        """The step that runs after `name`: a group starts at its first step."""
        following = next(step.next_step for step in self.steps if step.name == name)
        group = next((group for group in self.groups if group.name == following), None)
        return group.steps[0] if group is not None else following
