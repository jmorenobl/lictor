"""Una biblioteca web mínima: rutas GET y un cliente que las pide sin abrir un puerto."""

from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class Respuesta:
    """Lo que contesta la aplicación."""

    estado: int
    cuerpo: str


class App:
    """Una aplicación: qué función contesta a cada ruta."""

    def __init__(self) -> None:
        self._rutas: dict[str, Callable[[], str]] = {}

    def get(self, ruta: str, contesta: Callable[[], str]) -> None:
        """Hace que GET a esa ruta conteste lo que devuelva la función."""
        self._rutas[ruta] = contesta

    def atiende(self, ruta: str) -> Respuesta:
        """Contesta a un GET, con 404 si la ruta no existe."""
        contesta = self._rutas.get(ruta)
        return Respuesta(404, "no existe") if contesta is None else Respuesta(200, contesta())


class Cliente:
    """El cliente de los tests: pide una ruta a la aplicación en el mismo proceso."""

    def __init__(self, app: App) -> None:
        self._app = app

    def get(self, ruta: str) -> Respuesta:
        """Pide la ruta y devuelve la respuesta."""
        return self._app.atiende(ruta)
