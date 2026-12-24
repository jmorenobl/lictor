Para proyectos Python gestionados con `uv` (`lictor init` lo detecta por `pyproject.toml`).

- **Todas las dependencias antes del run**, de ejecución y de desarrollo: el agente no puede tocar
  `pyproject.toml` ni `uv.lock`. Como mínimo, `uv add --dev pytest pytest-bdd ruff mypy`. Pregunta
  si hará falta algo más (una librería, `pytest-cov` si quiere medir cobertura) y añádelo ahora.
- **El proyecto no se instala en el entorno de verificación**, y `src/` está en el path de
  importación detrás de las dependencias. Su metadata sí está, dentro de pytest, si es un paquete
  (con `[build-system]`): `version()` y sus entry points funcionan, salvo con una versión que sale
  de git. Una CLI se prueba en el proceso: el
  driver llama a `main(argv)` y lee la salida con `capsys`, nunca lanza el ejecutable. Eso va en
  `hints`.
- **Un mínimo de cobertura se escribe como `min_score`, nunca como `fail_under`**: `{"id":
  "coverage", "mode": "block", "min_score": 80}`. Y nada de `--cov` en el `run` de `unit`: los
  argumentos de cobertura los pone `coverage`, y dos veces chocarían.
- **Adoptar un proyecto con código:** `lictor doctor` dice qué dependencia falta (✗) y «lo que los
  controles no ven» (⚠): tests sin control, ficheros que cargan los tests y el agente no puede
  cambiar, código que nadie lee. Repásalo con la persona aviso por aviso (detalle, abajo).
- **Código que ya cumple escenarios:** Lictor lo prueba alterando lo que devuelve la interfaz desde
  el Cuando y el Entonces: si una aserción del Entonces lo nota, el escenario sale en verde sin
  llamar al agente. Lo que no puede alterar (un servicio, un `Flag` combinado) no lo reintenta:
  el driver se sella sin él y el run lo pregunta a una persona al final. El nivel de prueba es
  «resultado probado».
- **Un workspace de uv** (`[tool.uv.workspace]` en el `pyproject.toml` raíz): cada miembro con
  código en `src/` es una raíz del código, y los controles, las rutas y las `hints` las nombran
  todas. Código en `<miembro>/src/<paquete>/`, nunca suelto en el miembro (detalle, abajo).
- **Cuándo corre un control añadido:** una mutación o una auditoría de dependencias, con
  `"stage": "check"`; uno de secretos (`gitleaks`), en cada intento.

<!-- lictor: detalle -->

**Preparar:**

1. `uv init --lib <nombre>`. Ya crea el repositorio git, con la rama por defecto de la persona:
   para llamarla `main`, `git branch -m main`; un `git init` después no hace nada.
2. Las dependencias, todas ahora (lo esencial, arriba).
3. Lo que exija `pyproject.toml` se fija ahora también: el `[project.scripts]` de una CLI, por
   ejemplo. El módulo y la función que fijes ahí van luego en `hints`.
4. `uv init` deja un `hello()` de ejemplo en el paquete y un `requires-python` con la versión de la
   persona. `lictor init` toma de ahí la versión de Python de `hints`; el resto de `hints` sí hay
   que ajustarlo al proyecto.
5. En `[tool.pytest.ini_options]` de `pyproject.toml`, `addopts = "--import-mode=importlib"`: así
   `tests/unit/test_x.py` y el `tests/acceptance/test_x.py` del driver no chocan por el nombre al
   correr `pytest` a secas. Con él, un test no importa un módulo auxiliar de su carpeta sin
   `pythonpath`.

**Cómo se prueba una CLI:**

- Decide con la persona si `main` devuelve el código de salida o termina el proceso, y escríbelo en
  `hints`. Que `argparse` termina con `SystemExit` también en `--help` y en sus propios errores es
  un hueco que preguntar.
- Un ejemplo de `hints` para una CLI: «Python 3.14, gestor uv, tests con pytest. El código va en
  src/romanos/. La CLI es `romanos.cli:main(argv: list[str]) -> int`, declarada en
  `[project.scripts]`; los tests la llaman en el proceso y leen stdout y stderr con `capsys`; el
  proyecto no está instalado, así que no se lanza el ejecutable.»

**Errores agrupados en el driver.** El perfil ya le dice al driver que un helper que busca el
código de un error de transporte desenvuelve antes los `ExceptionGroup` (`except*`): no hace falta
repetirlo en `hints`.

**Adoptar un proyecto con código.** Antes del primer run, `lictor doctor`, y cada aviso de «Lo que
los controles no ven» se decide con la persona. Arreglarlo es del proyecto, en `lictor.json`; Lictor
solo lo ve:

- **Dependencias (✗).** Si falta `pytest-bdd` o una herramienta de un control (`ruff`, `mypy`), se
  añade con `uv add --dev` y se confirman `pyproject.toml` y `uv.lock`. Un programa que solo está en
  la máquina tampoco vale: se usaría otro intérprete, sin las dependencias.
- **La metadata del proyecto (⚠ en «Dependencias»).** Lictor lee de `pyproject.toml`, sin
  ejecutar nada, el nombre, la versión y los entry points, y los registra dentro de pytest como si
  el proyecto estuviera instalado. Un proyecto sin `[build-system]` no es un paquete: `uv` no lo
  instala y no tiene metadata, ni en la verificación ni fuera, así que `doctor` lo dice con ✓ y no
  hay nada que arreglar. Si `doctor` avisa (⚠), el código que lee su versión (`version()`) o recorre
  un grupo propio fallará o no encontrará nada en la verificación. Se arregla en `pyproject.toml`,
  con una versión estática o leída de un fichero (`tool.hatch.version.path`,
  `tool.setuptools.dynamic.version`). Una versión de git (`hatch-vcs`, `setuptools-scm`) no se
  registra. Si el código no lee su metadata, el aviso se puede dejar. Un `python -c` que lance un
  test tampoco la ve, igual que no ve `src/`.
- **Tests que ningún control ejecuta.** Si deben contar, se amplía el `run` de `unit` por `id` y se
  añade su directorio a `paths.writable`. Por ejemplo, para todos los tests sin la marca
  `integration`: `{"id": "unit", "run": "uv run pytest tests -m \"not integration\"
  --ignore=tests/acceptance -q --junitxml {out}", "when_exists": "tests"}`, y el `agent_run` de
  `coverage` con los mismos argumentos: sin él, `lictor.json` no carga. Lo que `-m` deja fuera no
  se ve.
- **Otro `run` de `lint` o de `format`.** El agente comprueba con el `run` de cada control que
  bloquea, así que basta con cambiarlo. `format` además le da la orden de formatear
  (`agent_fix`): quien cambia su `run` escribe también su `agent_fix` con los mismos ficheros, o
  `lictor.json` no carga.
- **Tests que el run ejecuta y el agente no puede cambiar.** Su directorio va a `paths.writable`, o
  se sacan del `run`: si no, cambiar la API que usan para el run a la espera de una persona.
- **Ficheros que cargan los tests e importan el código** (un `conftest.py`, o un módulo que importan
  los tests). El agente nunca puede tocar un `conftest.py`. Si los escenarios van a cambiar lo que
  importa (el aviso dice qué nombres), se mueve la fixture o el auxiliar junto a los tests que lo
  usan, en una ruta escribible.
- **Código que usa el proyecto y ningún control lee** (`examples/`, `scripts/`). Se añade su
  directorio al `run` de `lint` y `types`, o se acepta.
- **Nombres de módulo de los tests (⚠).** Dos carpetas de tests sin `__init__.py` (`tests/unit` y la
  del driver) dan el mismo nombre a dos ficheros que se llamen igual, y `pytest` a secas se para.
  Lo propio es `--import-mode=importlib` en `addopts` (Preparar, paso 5); lo pone la persona, Lictor
  no cambia `pyproject.toml`. Si prefiere paquetes, un `__init__.py` en cada carpeta de tests que
  no sea de `paths.driver`: uno ahí cuenta como fichero del driver.
- **«No se puede saber qué ejecuta el comando».** El análisis no lee un comando que lanza otro
  programa (`uv run python tools/mutar.py`), y mientras haya uno así calla tres avisos para todo el
  proyecto. Si la persona sabe qué tests ejecuta, lo declara en ese control: `"executes":
  ["tests/unit"]` (`[]` si no ejecuta tests). `doctor` lo dice con ✓ como declarado, no leído; en
  un comando que el análisis sí lee es un error (10).
- **Lo que la persona acepta** va en `lictor.json`: `"blind_spots": {"accepted":
  ["tests/integration/"]}`. Deja de repetirse y solo se cuenta. Lo que el código ya cumple lo
  prueba el run, o se lo pregunta a la persona al final.

**Controles del perfil:** `lint` (ruff), `format` (`ruff format --check`, todo el proyecto según la configuración de ruff), `types` (mypy) y
`unit` (pytest de `tests/unit`), y la aceptación (pytest de `tests/acceptance`). Además, `coverage` mide la cobertura de `src` (en un workspace, de cada raíz) en modo
`measure`: no bloquea nada, y su porcentaje sale en «Puntuaciones» de `report.md` y en
`lictor check`. No ejecuta nada: lee la ejecución de `unit`, que recibe al final de su comando
`--cov=src --cov-branch --cov-fail-under=0 --cov-report=json:{out}` (un `--cov` por raíz), así que los unitarios corren
una sola vez. Solo mide si el proyecto tiene `pytest-cov`; sin él, `unit` corre tal cual y cada run
muestra `coverage` como omitido, no como fallido. Si la persona quiere medir cobertura, o un
mínimo, que lo añada antes del run con `uv add --dev pytest-cov`. Y `suite` (`"stage": "check"`):
`pytest` sin ruta, todo junto, como lo lanza la persona; un run no lo ejecuta, y `lictor check`
falla (bloquea) si un test solo falla al correr con los demás, por estado que deja una suite a
otra. Para solo verlo, `{"id": "suite", "mode": "measure"}`; si la CI ya corre `pytest` entero,
`{"id": "suite", "enabled": false}`. Su `timeout_s` (1800) cubre `unit` y la aceptación, 600 cada
uno: si la persona sube el de `unit`, sube también el de `suite`. En `suite`, los tests del driver
corren con los filtros de aviso del proyecto, como en la aceptación; un aviso de lo que quitará la
próxima versión de pytest que salte al importar un fichero del driver, al recogerlo, sí falla
`suite`: arréglalo en el driver (con `--new`) o, si la persona lo decide, ignóralo en
`filterwarnings` del proyecto (`ignore::pytest.PytestRemovedIn<N>Warning`).

**El agente comprueba su escenario mientras trabaja.** El perfil acota la aceptación con
`acceptance.agent_select` (`-k test_{scenario_name}`), que va detrás de la orden de aceptación que
use el proyecto: si cambia `acceptance.run` (otra carpeta, `-n auto`), lo hereda igual. Si sus tests
no se llaman `test_<id>`, escribe otro selector en `lictor.json` o `"agent_select": null`, y el
agente usará la aceptación entera. La verificación ejecuta siempre la aceptación entera.
Cuando la aceptación tarda 10 s o más, el prompt dice cuánto y pide ejecutarla una sola vez, al
final. Con `"agent_whole": false` en `acceptance`, el implementador ni la ejecuta ni la tiene en su
lista: comprueba solo su escenario, y si rompe otro verde lo ve la verificación, a costa de un
intento. Lo decide la persona; sin `agent_select` no tiene efecto y `doctor` avisa. Lo que
`acceptance` no escribe sigue siendo lo del perfil: basta con ese campo, sin copiar `run`.

**`lint` y `format` miran todo el proyecto**, también ficheros de la persona y los bloques de código
de los `.md` (ruff los formatea). Si fallan en HEAD por un fichero fuera de `paths.writable`, solo
la persona puede arreglarlo: formatéalo en un commit suyo, o déjalo fuera con `extend-exclude` en
la configuración de ruff (`docs/`, `scripts/`).

**Controles que miran el código del agente.** El commit del driver pasa los controles que bloquean
en cada intento, y su código es de stubs que lanzan `NotImplementedError`. Un control de la persona
que comprueba esas funciones tiene que tolerarlos, o llevar `"driver": false`: entonces no comprueba
nada del commit del driver (tampoco sus datos), y los intentos lo siguen pasando. `doctor` avisa de
los controles añadidos que corren sobre el driver, salvo los que llevan `"driver": true`
escrito. Un test unitario que fija la lista exacta de
nombres públicos de un módulo rompe el commit del driver del hito que la amplíe: fija lo que no
debe ser público, no la lista entera.

**Los valores que prueban el driver.** Lictor sustituye cada stub por `None`, por `True` y por dos
dobles (`ONE`: uno, verdadero, con un elemento; `EMPTY`: vacío, falso), y corre la aceptación con
cada uno. Un test vale si alguno hace fallar una aserción de un Entonces: un resultado correcto igual
a un sustituto no lo rechaza mientras otro lo haga fallar. Un `NotImplementedError` de un servicio
llamado desde un Dado es un rojo válido.

**Proyectos con ORM.** El driver escribe stubs de servicios, nunca modelos ni migraciones: no puede
generarlas, y un control que compara modelos y migraciones lo rechazaría. Los Dado crean los datos
con servicios de la interfaz (stubs en el commit del driver: su `NotImplementedError` es el rojo), y
ningún paso pasa a una biblioteca lo que devolvió un stub. Las migraciones van en
`"paths": {"generated": ["src/*/migrations"]}` y su generador en `"generators": ["uv run python
manage.py makemigrations"]`: el agente puede ejecutarlo y añadir migraciones, pero ninguna que ya
esté en HEAD se cambia ni se borra (el refactor tampoco), y no cuentan en complejidad ni
duplicación. Siguen pasando por el lint y el formato: si lo que escribe el generador no los pasa,
excluye esas rutas en `[tool.ruff]` (`extend-exclude`), que es decisión tuya. Dentro del escenario
que crea una migración nadie compara su forma con la del generador: revísala. Una migración que
escribe la persona, con su ruta exacta en `paths.protected`.

**Tests que solo valen en un motor de base de datos**: `pytest.mark.skipif` está prohibido en lo que
escribe el agente. Que la CI del otro motor los quite por nombre, o que los escriba la persona;
`doctor` avisa si `hints` pide la marca.

**Un servicio que necesitan los tests** (una API, una base de datos, una cola): decláralo en
`services` y di quién lo necesita con `needs`, y Lictor lo arranca en el clon de cada
verificación, con puertos suyos, y lo para al acabar, también si Lictor muere. Sin `services`
nada cambia.

```json
"services": [
  {
    "id": "api",
    "start": "uv run python -I -B scripts/servicio.py --puerto {port.http}",
    "ready": "uv run python -I -B scripts/listo.py {port.http}",
    "reset": "uv run python -I -B scripts/limpia.py {port.http}",
    "ports": ["http"]
  }
],
"controls": [{"id": "integracion", "level": "L2", "run": "...", "report": "junit", "needs": ["api"]}],
"acceptance": {"needs": ["api"]}
```

- El puerto llega a las órdenes por la variable `LICTOR_SERVICE_API_PORT_HTTP` (en mayúsculas
  el `id` y el nombre del puerto); `{port.http}` solo vale en las órdenes del propio servicio.
- Con `reset` se arranca una vez por verificación y se limpia antes de cada orden que lo usa;
  con `"stateless": true`, una vez y sin limpiar; sin ninguno, una vez por orden.
- `ready` termina con 0 cuando el servicio contesta: Lictor lo pregunta hasta `ready_timeout_s`.
- Lo que el servicio deje en disco, bajo su `HOME` o el clon: el temporal del sistema lo comparte
  con las órdenes y con otro run a la vez.
- Lictor arranca `start` en un grupo de procesos que lidera su guardián: un script que limpia a
  sus hijos con `kill -- -$$` no los encuentra, y no hace falta; al parar, el guardián mata el
  grupo entero.
- Un servicio que necesita alguna orden arranca una vez en HEAD antes del primer intento: si no
  arranca, `doctor` y el run salen con 10. Si el servicio aún no existe en HEAD, no lo declares
  todavía en `needs`.
- `acceptance.needs` se escribe solo: lo demás de `acceptance`, su `run` incluido, sigue siendo lo
  del perfil.
- Un control con `agent_fix` no puede tener `needs` (el arreglo corre en un clon aparte, sin
  servicios), ni el control de la API (su base se mide en otro clon).
- En la copia del agente no hay servicio ni variable: si las órdenes que ejecuta mientras trabaja
  (la de su escenario, la aceptación entera) lo necesitan, que tus tests arranquen el suyo cuando
  falte `LICTOR_SERVICE_API_PORT_HTTP`, como antes de declararlo.
- El impostor de la interfaz no entra en el servicio: lo que solo corre ahí no lo prueba, y lo
  afirma una persona; `doctor` lo avisa.

**Plugins de pytest:** cada plugin instalado en el grupo por defecto carga en todas las órdenes de
pytest de la verificación, `unit` y la aceptación incluidas (no hay `PYTEST_ADDOPTS` que lo
evite). Uno que cambia el orden o la semilla (`pytest-randomly`) va en un grupo que no se instala
por defecto (`[dependency-groups]` aparte, `uv sync --group <grupo>` en la CI); `doctor` avisa de
los que conoce. Un `timeout` de pytest-timeout no corta la aceptación: la corta Lictor.
En `unit`, lo que quitará la próxima versión mayor de pytest es un error; los avisos de
deprecación de otras bibliotecas siguen siendo avisos, salvo que el proyecto los convierta en error
en su `filterwarnings`.

**Una herramienta que importa el proyecto fuera de pytest** (import-linter): el proyecto no está
instalado, así que se lanza con el lanzador del perfil, que pone `src` al final del camino:
`"run": "uv run python -I -B -m lictor_with_src lint-imports --config pyproject.toml"` y
`"agent_run": "uv run python -I -B {lictor_files}/lictor_with_src.py lint-imports --config
pyproject.toml"`. No uses `uv run --directory src`: mete `src` delante de las dependencias.

**Un test de la persona que espera a un escenario** (el patrón de la skill de Lictor): en
`tests/personas/`, protegida (`"paths": {"protected": ["tests/personas/"]}`), con su control en
cada intento: `{"id": "personas", "level": "L2", "run": "uv run pytest tests/personas -q
--junitxml {out}", "report": "junit", "mode": "block", "stage": "attempt", "empty_exit_codes":
[5]}`. Un caso que espera:

```python
import os

import pytest


def espera(escenario: str) -> None:
    due = os.environ.get("LICTOR_DUE")
    if due is not None and escenario not in due.split():
        pytest.skip(f"lictor: espera a {escenario}")


def test_la_tarifa_reducida_es_publica() -> None:
    espera("IVA-002")
    from iva import TIPO_REDUCIDO

    assert TIPO_REDUCIDO == 0.10
```

Si todos los tests del módulo usan la pieza, impórtala en una fixture que salte antes: cada test
que la pide se salta con la marca, y el módulo se puede importar aunque la pieza aún no exista.

```python
import importlib
from types import ModuleType

import pytest


@pytest.fixture(scope="module")
def iva() -> ModuleType:
    espera("IVA-002")
    return importlib.import_module("iva")


def test_la_tarifa_reducida_es_publica(iva: ModuleType) -> None:
    assert iva.TIPO_REDUCIDO == 0.10
```

Esa fixture espera por todo el módulo: no llames a `espera` con otro escenario en un test que la
pide, ni pongas en ese módulo tests que esperen a otro. El informe solo dice el primer salto, así
que el segundo escenario no se ve esperando y puede pasar a verde sin que su test corra. Un
escenario esperado por test o por módulo.

Nunca `xfail` con la marca (es un fallo esperado, no un salto, y su control falla), ni
`os.environ["LICTOR_DUE"]` sin mirar si existe: fuera de Lictor la variable no está y el test
tiene que correr.

**Una regla de estructura, como test** (la receta de la skill): cada regla en un módulo de
`tests/architecture/`, una ruta de la persona (se suma a las protegidas del perfil), con su
control en cada intento y el aviso de «Lo que los controles no ven» aceptado, así el agente no
puede relajarla:

```json
"paths": {"protected": ["tests/architecture/"]},
"controls": [{"id": "architecture", "level": "L2",
  "run": "uv run pytest tests/architecture -q --junitxml {out}",
  "report": "junit", "mode": "block", "stage": "attempt", "empty_exit_codes": [5]}],
"blind_spots": {"accepted": ["tests/architecture/"]}
```

Con `"max_skipped": 0` en el control, `lictor check` no admite al cerrar el hito un salto sin
marca. Cuatro formas, por este orden de preferencia; las que esperan usan `espera`, el de arriba,
tal cual. Son los módulos de `examples/structure-rules/` en el repositorio de Lictor, donde un
test los hace fallar una vez cada uno. Las reglas del ejemplo: un grupo es un nodo `Group` del
modelo, no un alias de su primer paso; `Group` y `Check` guardan su condición (campo, operador,
valor) en el mismo registro inmutable; solo `pipeline.adapters` lanza procesos; las excepciones
viven en `pipeline/errors.py` y acaban en `Error`. Las dos primeras esperan a `GRP-001`, el
escenario que trae los grupos.

- **Lo que el código produce**: llama a la interfaz pública y mira el resultado.

<!-- ejemplo: tests/architecture/test_shape_by_result.py -->
```python
"""Regla: un grupo es un nodo Group del modelo, no un alias de su primer paso."""

import importlib
import os
from types import ModuleType

import pytest

PIPELINE = "step fetch -> clean\ngroup clean: dedupe trim\nstep dedupe -> trim\n"


def espera(escenario: str) -> None:
    due = os.environ.get("LICTOR_DUE")
    if due is not None and escenario not in due.split():
        pytest.skip(f"lictor: espera a {escenario}")


@pytest.fixture(scope="module")
def parser() -> ModuleType:
    espera("GRP-001")
    return importlib.import_module("pipeline.parser")


def test_a_reference_to_a_group_keeps_naming_it(parser: ModuleType) -> None:
    fetch = next(s for s in parser.parse_pipeline(PIPELINE).steps if s.name == "fetch")
    assert fetch.next_step == "clean", (
        "Regla: un grupo no es un alias de su primer paso; quita la sustitución del nombre del "
        f"grupo por su primer paso. `fetch -> clean` quedó en {fetch.next_step!r}."
    )
```

- **Introspección del modelo**: encuentra la condición compartida sin saber cómo se llama, bajando
  por todos los argumentos de cada tipo (`X | None`, `tuple[X, ...]`). Prohíbe los campos sueltos
  que existen en HEAD (`Check.field`); `Group`, que aún no existe, lo nombra la regla.

<!-- ejemplo: tests/architecture/test_shape_by_introspection.py -->
```python
"""Regla: la condición de un grupo y la de un check son el mismo registro inmutable."""

import dataclasses
import os
import typing

import pytest

FIELDS = {"field", "operator", "value"}


def espera(escenario: str) -> None:
    due = os.environ.get("LICTOR_DUE")
    if due is not None and escenario not in due.split():
        pytest.skip(f"lictor: espera a {escenario}")


def _records(hint: object) -> set[type]:
    found = {hint} if isinstance(hint, type) and dataclasses.is_dataclass(hint) else set()
    return found.union(*map(_records, typing.get_args(hint)))  # X | None, tuple[X, ...]


def _conditions(cls: type) -> set[type]:
    held = set().union(*map(_records, typing.get_type_hints(cls).values()))
    return {r for r in held if FIELDS <= {f.name for f in dataclasses.fields(r)}}


def test_a_group_and_a_check_share_their_condition() -> None:
    espera("GRP-001")
    from pipeline import model

    loose = [f"Check.{f.name}" for f in dataclasses.fields(model.Check) if f.name in FIELDS]
    assert not loose, f"Regla: la condición va en su registro inmutable; retira {', '.join(loose)}."
    shared = _conditions(getattr(model, "Group", object)) & _conditions(model.Check)
    assert any(r.__dataclass_params__.frozen for r in shared), (
        "Regla: Group y Check guardan su condición (campo, operador, valor) en el mismo registro "
        "inmutable; añade pipeline.model.Group y compártelo."
    )
```

- **Importaciones**: un contrato de import-linter dentro de pytest, que informa a JUnit y puede
  esperar. Con `cache_dir=None`: sin él deja `.import_linter_cache/` en la copia del agente. El
  mensaje lleva la regla y solo las líneas de la cadena rota. Para lo que ya se cumple,
  `banned-api` de ruff en `pyproject.toml` es lo más barato, y `lint-imports` con
  `lictor_with_src` (arriba) también vale.

<!-- ejemplo: tests/architecture/importlinter.ini -->
```ini
[importlinter]
root_package = pipeline
include_external_packages = True

[importlinter:contract:only-adapters-start-processes]
name = Solo pipeline.adapters lanza procesos
type = forbidden
source_modules =
    pipeline.model
    pipeline.parser
    pipeline.errors
forbidden_modules =
    pipeline.adapters
    subprocess
```

<!-- ejemplo: tests/architecture/test_layers.py -->
```python
"""Regla: solo pipeline.adapters lanza procesos; el modelo y el parser no lo importan."""

from pathlib import Path

import pytest
from importlinter import configuration
from importlinter.application.use_cases import lint_imports

configuration.configure()


def test_only_the_adapters_start_processes(capsys: pytest.CaptureFixture[str]) -> None:
    config = str(Path(__file__).with_name("importlinter.ini"))
    kept = lint_imports(config_filename=config, cache_dir=None, no_logo=True)
    chains = [line.strip(" -") for line in capsys.readouterr().out.splitlines() if " -> " in line]
    assert kept, (
        "Regla: solo pipeline.adapters lanza procesos; corta la importación de subprocess o de "
        f"los adaptadores en: {'; '.join(chains)}"
    )
```

- **Lugar y nombres**: `ast` sobre el código.

<!-- ejemplo: tests/architecture/test_place_and_names.py -->
```python
"""Regla: las excepciones viven en pipeline/errors.py y su nombre acaba en Error."""

import ast
from pathlib import Path

SOURCE = Path(__file__).parents[2] / "src" / "pipeline"


def _exceptions() -> list[str]:
    """Every class whose base is named like an exception, as `file:Class`."""
    return [
        f"{path.name}:{node.name}"
        for path in sorted(SOURCE.rglob("*.py"))
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.ClassDef)
        and any(ast.unparse(base).endswith(("Error", "Exception")) for base in node.bases)
    ]


def test_exceptions_live_in_errors_and_end_in_error() -> None:
    wrong = [
        found
        for found in _exceptions()
        if not found.startswith("errors.py:") or not found.endswith("Error")
    ]
    assert not wrong, (
        "Regla: las excepciones viven en pipeline/errors.py y su nombre acaba en Error; "
        f"muévelas o renómbralas: {', '.join(wrong)}"
    )
```

- Los tests de la persona pasan también `lint` y `format`, que miran todo el árbol en HEAD.
- Mutación: `--ignore=tests/architecture` en la configuración de mutmut; un test que lee el
  código fuente lee también los mutantes.
- El control sin `"driver": false`: una regla siempre vigente juzga también los stubs del driver
  (un stub que importa `subprocess` en el núcleo). Escribe `"driver": true` en el control: es lo
  que decides, y `doctor` lo dice con ✓ en lugar de avisar.
- Dos carpetas de tests con módulos del mismo nombre: nombres únicos o `--import-mode=importlib`.

**Un workspace de uv (varios paquetes en un repositorio):**

- **Las raíces.** Lictor lee `members` y `exclude` de `[tool.uv.workspace]` como uv: cada miembro
  cuyo `src/` tiene algún fichero es una raíz (`portal/src`, `cli/src`). `lictor doctor` las dice
  en «Raíces del código». Un miembro sin código aún sale con ⚠ y no tiene raíz: confirma con la
  persona el primer fichero de su paquete (`cli/src/encina_cli/__init__.py`) antes del run, o el
  agente no podrá escribir ahí.
- **`{source}` en `lictor.json`** vale por todas las raíces: en una orden, una palabra por raíz
  (`--cov={source}` da `--cov=portal/src --cov=cli/src`); en una ruta, una entrada por raíz
  (`"generated": ["{source}/*/migrations"]`); en un texto, la lista. Solo se puede usar en el
  `run`, `adds`, `agent_run` y `agent_fix` de un control, `acceptance.run`, `paths.writable`,
  `protected` y `generated`, `code_paths`, `hints` y el texto de `scoped_hints`; en otro sitio
  `lictor.json` no carga. `lictor init` escribe las `hints` con `{source}`: un miembro nuevo entra
  solo.
- **Lo que `doctor` para (✗):** un miembro con código fuera de `src/` (un `.py` o un paquete
  suelto en su carpeta: muévelo a `<miembro>/src/<paquete>/`); dos raíces con el mismo paquete de
  primer nivel (cámbiale el nombre a uno, o que sea un paquete de espacio de nombres, sin
  `__init__.py`, en todas); y, si la raíz es un proyecto (tiene `[project]`), un miembro del que no
  depende ni ella ni su grupo `dev`, directamente o por otro miembro: fuera de Lictor uv no lo
  instalaría. Lo más simple es una raíz virtual, sin `[project]`, con las herramientas en su
  `[dependency-groups]`.
- **Las dependencias**, de todos los miembros, antes del run: el `pyproject.toml` de cada miembro
  está protegido como el de la raíz. La verificación instala las de todos y ningún miembro.
- **Los tests de un miembro** (`portal/tests/`) no los ejecuta `unit`, que corre `tests/unit`:
  `doctor` los avisa como tests sin control. Si la persona los quiere en cada intento, un control
  suyo, o se aceptan en `blind_spots.accepted`.

**Un fichero de la persona entre los del agente** (una migración que solo hace algo en otro motor
de base de datos, escrita a mano): su ruta exacta en `paths.protected`, aunque esté dentro de
`src/`. Ningún papel puede cambiarla: el intento que la toca se rechaza.

**Cobertura con pytest:**

- **Por qué `min_score` y no `fail_under`.** El perfil pasa `--cov-fail-under=0`, así que un
  `fail_under` de `[tool.coverage.report]` no se aplica: si se aplicara, haría fallar `unit` sin
  ningún test en rojo.
- **Otro `run` de `unit`.** Si la persona lo cambia (otro directorio, `-n auto`), `coverage` lee
  esa ejecución igual, y tiene que seguir siendo de pytest. Se escribe también el `agent_run` de
  `coverage` con los mismos argumentos, o `null`: si no, `lictor.json` no carga.
- **Con pytest-xdist (`-n auto`)**, cada trabajador encuentra `src` antes que cualquier otro
  plugin, y un trabajador que cae es un test fallido, nunca una suite «sin tests». Si `unit` falla
  con «El proceso gw0 de pytest-xdist cayó», la causa va en su mensaje.
- **Para medir otra cosa, el `adds` completo.** Se escribe entero, y lo que no se escriba no se
  añade: `{"id": "coverage", "adds": "--cov=src/mipaquete --cov-branch --cov-fail-under=0
  --cov-report=json:{out}"}`. Quitar `--cov-fail-under=0` vuelve a aplicar el `fail_under` del
  proyecto.
  El agente mide la cobertura con el `agent_run` de `coverage`, que usa el módulo del perfil
  `lictor_coverage.py`: cuenta lo que queda sin cubrir como Lictor y, en un refactor, dice dónde
  sube frente al verde. Si se cambia `adds`, se cambia también `agent_run`, o no carga (por ejemplo,
  `"uv run python -I -B {lictor_files}/lictor_coverage.py tests/unit -q --cov=src/mipaquete"`), para
  que mida lo mismo.
- **Medir solo en `lictor check`:** `{"id": "coverage", "stage": "check"}`. El run ejecuta `unit`
  tal cual y `check` con los argumentos de cobertura, así que un test que solo falla bajo
  cobertura pasa en el run y falla en `check`, en la línea de `unit`, que lo marca. Al revés no
  vale: `unit` en `check` con `coverage` en cada intento es un error, porque en el run no habría
  qué leer; van los dos en `check`, o se quita `coverage`.
- **Un `coverage` con su propio comando:** se le escribe `run`, con todo lo que esa ejecución
  necesita (`--cov=src --cov-branch --cov-report=json:{out}`, y `empty_exit_codes`, `timeout_s`
  o `when_exists` si hacen falta, porque no los hereda de nadie), y ejecuta los tests otra vez.
  Conserva del perfil `mode: "measure"` y `when_plugin: "pytest_cov.plugin"`: si mide con otra
  herramienta, escribe también `"when_plugin": null`, o se saltará por un plugin que no usa. Solo
  tiene sentido si mide otra suite que `unit`.

**Qué corre en cada etapa.** En cada intento, lo rápido que el agente puede arreglar: `lint`,
`format`, `types`, `unit` y los tests de arquitectura de la persona; todo lo que corre ahí se
multiplica por los intentos del hito (`report.md` da la duración de cada verificación). En
`lictor check`, lo lento o lo que el agente no puede cambiar: mutación, auditoría de dependencias,
`max_skipped` de los tests de la persona, y `suite` (todos los tests juntos), que el perfil ya trae.
Al final del run, una vez (`"stage": "run"`): lo lento que no falla en los intentos y que el agente
no necesita ver; si falla ahí, el run sale con 20, ningún escenario se culpa y lo arregla la
persona. Ningún control del perfil va ahí, y `report.md` lo propone cuando lo mide. `unit` no puede
ir solo, porque `coverage` lee su ejecución: van los dos
(`{"id": "unit", "stage": "run"}, {"id": "coverage", "stage": "run"}`), y entonces el agente deja
de tener en cada intento los tests unitarios y el mínimo de cobertura, y `report.md` nunca lo
propone por sí solo. Proponlo solo cuando `unit` pesa en «Duración de los controles» y no falla, y
la persona lo acepta sabiendo eso. El control `api` no puede ir ahí.
Fuera de Lictor, en la CI: otros motores de base de datos y servicios (`doctor` los cuenta en «Tests
de la CI»); `suite` también los recoge, en el entorno vacío de la verificación, así que al adoptar
ejecuta `lictor check --control suite`: si falla porque falta un servicio, acota su `run` (por
ejemplo, `{"id": "suite", "run": "uv run pytest -q -m 'not servicio' --junitxml {out}"}`) o
desactívalo, y explícale a la persona por qué. Las versiones de las dependencias se actualizan
entre hitos, en un commit de la persona, nunca durante un run.

**Cuándo corre cada control:** los del perfil (`lint`, `format`, `types`, `unit` y `coverage`) van
en cada intento, y `suite`, solo en `lictor check`; ninguno al final del run. Los que bloquean tienen que pasar en HEAD antes del primer run: si `doctor` dice
«Los controles pasan en HEAD» con ✗, es del proyecto (un proyecto sin formatear se formatea en un
commit de la persona, o se desactiva `format`). Si la persona añade una mutación (por ejemplo, con `mutmut`) o una auditoría de
dependencias (`pip-audit`), propón `"stage": "check"`: la mutación es demasiado lenta para cada
intento, y el agente no puede cambiar las dependencias que se auditan. Por ejemplo, con
`pip-audit` añadido antes del run con `uv add --dev pip-audit`:
`{"id": "audit", "level": "L4", "run": "uv run pip-audit", "report": "exit-code", "stage": "check"}`.
Si un control que añadió ya está en `lictor.json`, basta con añadirle `"stage": "check"`.
Un control de secretos (`gitleaks`) va en cada intento: el agente puede escribir un secreto en
`src/`, y es rápido.
