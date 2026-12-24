Para proyectos Python gestionados con `uv` (`lictor init` lo detecta por `pyproject.toml`).

- **Todas las dependencias, ahora**: el agente no puede tocar `pyproject.toml` ni `uv.lock`. Como
  mínimo, `uv add --dev pytest pytest-bdd ruff mypy`, y `pytest-cov` si se quiere medir cobertura.
- **Un punto de entrada se declara por lo que llaman los tests en el proceso.** El proyecto no está
  instalado en la verificación: no se lanza el ejecutable de `[project.scripts]`.
- **La base va en `tests/base/`**, protegida, con un control `base`. Las fixtures que comparte con el
  driver, en `tests/conftest.py`, que el agente nunca puede cambiar; sin importar el proyecto.
- **Este perfil observa por dónde entra cada test**: rechaza el que nombra un punto con `enters` y
  llama al código de debajo.

<!-- lictor: detalle -->

**Crear el proyecto (paso 4).** En el repositorio que ya existe, `uv init --lib --name <nombre>`:
escribe en la raíz. Sin repositorio, `uv init --lib <nombre>` crea la carpeta y el repositorio git.
Quita el `hello()` de muestra. En `pyproject.toml`, antes de añadir dependencias:

```toml
[tool.uv]
exclude-newer = "7 days"

[tool.pytest.ini_options]
addopts = "--import-mode=importlib"
```

`exclude-newer` deja fuera lo publicado en los últimos días; escrito aquí vale para todos, y como
opción de la orden rompe `uv sync --locked`. `importlib` evita que choquen dos ficheros de tests con
el mismo nombre en `tests/base/` y en `tests/acceptance/`.

**Qué es `enters` (paso 2):**

| El test llama a… | `enters` |
|---|---|
| una función `main(argv)` del proyecto | `pedidos.cli:main` |
| una CLI de Click | `click.testing:CliRunner.invoke` |
| una CLI de Typer | `typer.testing:CliRunner.invoke` |
| una aplicación de Starlette o FastAPI, con su `TestClient` | `starlette.testclient:TestClient.request` |
| Django, con su cliente de pruebas | `django.test.client:Client.request` |

El `app` de Typer o de FastAPI no vale: es un objeto que se llama. Si los tests usan una función
auxiliar del proyecto para entrar, declara esa función. Con otra biblioteca, busca en su código el
método por el que pasan todas las llamadas y declara la clase que lo escribe; `lictor doctor` dice si
acertaste.

Si se puede elegir, `main(argv)` del proyecto prueba más que una biblioteca: cuando el código ya cumple
un escenario y la llamada pasa por una biblioteca, Lictor no puede probar ese test y se lo pregunta a
una persona.

**La base, entera (paso 6):**

```json
{
  "paths": {"protected": ["tests/base/", "scripts/"]},
  "entry_points": [
    {
      "id": "cli",
      "form": "cli",
      "enters": "pedidos.cli:main",
      "named_by": ["con la CLI"],
      "how": "Llama a main(argv) y lee la salida con capsys; comprueba también lo que devuelve."
    }
  ],
  "services": [
    {
      "id": "buzon",
      "start": "uv run python -I -B scripts/buzon.py {port.http}",
      "ready": "uv run python -I -B scripts/buzon_responde.py {port.http}",
      "stateless": true,
      "ports": ["http"]
    }
  ],
  "acceptance": {"needs": ["buzon"]},
  "controls": [
    {
      "id": "base",
      "level": "L2",
      "run": "uv run pytest tests/base -q --junitxml {out}",
      "report": "junit",
      "mode": "block",
      "stage": "run",
      "needs": ["buzon"]
    },
    {"id": "suite", "needs": ["buzon"]}
  ],
  "base": {"control": "base", "paths": ["tests/base/"]},
  "blind_spots": {"accepted": ["tests/base/"]}
}
```

```python
import os
import urllib.request

import pytest

from pedidos.cli import main


def test_la_cli_arranca(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    assert "pedidos" in capsys.readouterr().out


def test_el_buzon_responde() -> None:
    puerto = os.environ["LICTOR_SERVICE_BUZON_PORT_HTTP"]
    with urllib.request.urlopen(f"http://127.0.0.1:{puerto}/") as respuesta:
        assert respuesta.read() == b"[]"
```

`os.environ[…]`, sin valor por defecto y sin `skipif`: sin el servicio, el test falla.
`suite` (todos los tests juntos, solo en `lictor check`) recoge también `tests/base/`: lleva los
mismos `needs`.

**Las nueve capacidades (paso 8).** El perfil trae la 1 (`lint`, `format`), la 2 (`complexity`,
`duplication`, que miden y no bloquean), la 3 (`types`) y la 6 (`unit`); de la 4, `structure` mide
los módulos que nadie importa, no las dependencias sin usar. Faltan, y se deciden con la persona:

- 3: el modo estricto se pone en `[tool.mypy]` (`strict = true`).
- 5: un contrato de import-linter o `banned-api` de ruff. Cómo se lanza está en la skill `lictor`, en
  «Una herramienta que importa el proyecto fuera de pytest».
- 7 y 8: los servicios y la base.
- 9: una auditoría de dependencias con `"stage": "check"`, y `gitleaks` en cada intento.
