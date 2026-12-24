from collections.abc import Sequence
from enum import IntEnum


class ExitCode(IntEnum):
    """Códigos de salida estables de Lictor v0.1."""

    OK = 0
    INTERNAL_ERROR = 1
    PRECONDITION = 10
    SPEC_CONFLICT = 11
    RUN_CONTROL = 20  # The work is on its branch and a control of the run's end fails
    QUARANTINED = 30
    ENVIRONMENT_UNAVAILABLE = 40  # Could not run: fix the environment; no scenario is to blame
    RATE_LIMITED = 50
    BUDGET = 60  # Paused by the budget of this invocation (S61): `lictor run` resumes it


class LictorError(Exception):
    """Excepción base de Lictor con código de salida asociado."""

    exit_code: int = int(ExitCode.INTERNAL_ERROR)

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class InternalLictorError(LictorError):
    """Error interno inesperado de Lictor (código 1)."""

    exit_code: int = int(ExitCode.INTERNAL_ERROR)


class PreconditionError(LictorError):
    """Precondición, spec, configuración o driver inválidos (código 10)."""

    exit_code: int = int(ExitCode.PRECONDITION)


class ConfigError(PreconditionError):
    """Configuración o perfil inválidos (código 10)."""


class SpecError(PreconditionError, ValueError):
    """Especificación Gherkin inválida (código 10)."""


class DriverError(PreconditionError):
    """Driver de aceptación inválido (código 10)."""


class DriverExhaustedError(DriverError):
    """Los intentos del driver se agotaron (código 10); `kind` es lo que rechazó el último."""

    def __init__(self, message: str, kind: str) -> None:
        super().__init__(message)
        self.kind = kind


class AmbiguousMappingError(DriverError):
    """Un escenario sale en varios casos del informe (código 10).

    Con el driver fresco es un rechazo que su reintento arregla; con el driver sellado, casi
    siempre algo que solo una persona puede cambiar (un subtest de Go aparece cuando el código ya
    llega a él), y por eso lleva el escenario y los casos.

    `scenario` and `cases` are the first scenario with several cases; `others` the rest of them,
    told in the same line; `also` the other mapping problems found in the same report, so that
    one rejection names them all.
    """

    def __init__(
        self,
        scenario: str,
        cases: Sequence[str],
        also: Sequence[str] = (),
        others: Sequence[tuple[str, Sequence[str]]] = (),
    ) -> None:
        self.scenario = scenario
        self.cases = tuple(cases)
        self.also = tuple(also)
        self.others = tuple((sid, tuple(found)) for sid, found in others)
        message = ambiguous_mapping_message([(scenario, self.cases), *self.others])
        super().__init__("\n".join((message, *self.also)))


_ONE_CASE_EACH = (
    "Cada escenario es un solo caso: un subtest o un test parametrizado sale como otro caso con "
    "el mismo ID. Recorre los casos dentro de un solo test, y que el mensaje de cada fallo diga "
    "cuál falló."
)


def ambiguous_mapping_message(found: Sequence[tuple[str, Sequence[str]]]) -> str:
    """What a driver reads when scenarios map to several cases, and how it fixes it: the remedy
    once, however many there are."""
    if len(found) == 1:
        scenario, cases = found[0]
        return (
            f"El escenario '{scenario}' sale en {len(cases)} casos del informe: {list(cases)}. "
            f"{_ONE_CASE_EACH}"
        )
    each = ", ".join(f"'{sid}' en {list(cases)}" for sid, cases in found)
    return f"{len(found)} escenarios salen en varios casos del informe: {each}. {_ONE_CASE_EACH}"


class SealTamperedError(PreconditionError):
    """La especificación o el driver sellado cambiaron fuera de Lictor (código 10)."""


class CandidateError(PreconditionError):
    """El commit verificado ya no puede convertirse en verde (código 10)."""


class UnattendedAssertionError(PreconditionError):
    """An assertion without a terminal of a test only asserted at one (exit 10, 0.39.0)."""


class RunInProgressError(PreconditionError):
    """Otra ejecución de Lictor tiene el proyecto (código 10)."""


class EnvironmentUnavailableError(LictorError):
    """No se pudo preparar el entorno de verificación (código 40)."""

    exit_code: int = int(ExitCode.ENVIRONMENT_UNAVAILABLE)


class AbandonedError(LictorError):
    """A run given up because its batch failed elsewhere (0.38.2): never a conclusion of its own.

    Only raised once something else already failed: whoever reads the batch raises that instead.
    Seen coming out of a batch (outside `RedBatches`), it is an internal defect of Lictor, not a
    result.
    """


class CloneRestoreError(EnvironmentUnavailableError):
    """Un clon de verificación no pudo volver al commit entre dos órdenes (código 40)."""


class CleanupError(EnvironmentUnavailableError):
    """Lictor no pudo borrar algo suyo, ni devolviéndole el permiso de escritura (código 40)."""


class SpecConflictError(LictorError):
    """El agente declaró conflicto o imposibilidad en la especificación (código 11)."""

    exit_code: int = int(ExitCode.SPEC_CONFLICT)


class QuarantineError(LictorError):
    """Escenarios en cuarentena por intentos agotados (código 30)."""

    exit_code: int = int(ExitCode.QUARANTINED)


class RateLimitError(LictorError):
    """Límite de uso de la suscripción alcanzado (código 50)."""

    exit_code: int = int(ExitCode.RATE_LIMITED)
