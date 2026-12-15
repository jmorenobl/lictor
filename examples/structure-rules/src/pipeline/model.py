"""The pipeline's model."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Step:
    """A step and the one that runs after it."""

    name: str
    next_step: str


@dataclass(frozen=True)
class Check:
    """Stops the pipeline unless `field operator value` holds."""

    name: str
    field: str
    operator: str
    value: int


@dataclass(frozen=True)
class Pipeline:
    """The steps and checks of a pipeline, in the order they were written."""

    steps: tuple[Step, ...]
    checks: tuple[Check, ...]

    def after(self, name: str) -> str:
        """The step that runs after `name`."""
        return next(step.next_step for step in self.steps if step.name == name)
