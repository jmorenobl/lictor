"""La base de pruebas: la orden y la web contestan, sin nada de la lista todavía."""

import pytest
from miniweb import Cliente

from compra.cli import main
from compra.web import crear_app


def test_la_orden_dice_su_version(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["version"]) == 0
    assert capsys.readouterr().out == "0.1.0\n"


def test_la_web_contesta() -> None:
    respuesta = Cliente(crear_app()).get("/salud")

    assert (respuesta.estado, respuesta.cuerpo) == (200, "ok")
