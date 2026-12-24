"""The entry points the impostor observes in its control run (ADR-0029), in real pytest processes.

`marco` is a library outside the project that calls it back, as a runner of commands or a test
client does. Each test of the driver enters in one way, and `ENTERED` says what it must report;
with and without the entry points, everything else it reports must be the same.
"""

import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from lictor.adapters.config.profiles.python_uv.lictor_impostor import (
    ENTERED as ENTERED_PROPERTY,
)
from lictor.adapters.config.profiles.python_uv.lictor_impostor import (
    ENTRIES,
    LAST_STEP,
    LESS,
    MORE,
    _Impostor,
)
from lictor.adapters.readers.junit import JUnitReader
from lictor.domain.model import TestCaseResult
from lictor.domain.reports import JUnitReport
from tests.unit.test_lictor_impostor import _pytest, _told

LIBRARY = """
ORDENES = []


def registra(orden):
    ORDENES.append(orden)
    return orden


class Cliente:
    def invoca(self):
        return ORDENES[0]()

    def pide(self, orden, *args):
        return orden(*args)

    @classmethod
    def nuevo(cls):
        return cls()

    @staticmethod
    def suelto(orden):
        return orden()

    async def pide_luego(self, orden):
        return orden()

    def falla(self, error):
        raise error


class Hijo(Cliente):
    pass


class _Cerrada(type):
    def __setattr__(cls, name, value):
        raise TypeError("no se deja")


class Cerrada(metaclass=_Cerrada):
    def pide(self):
        return 1


COMPARTIDO = Cliente()


def trozos():
    yield 1
"""

CODE = """
import asyncio

from marco import Cliente, registra


def crear():
    return "creado"


def main(argv):
    if not argv:
        raise ValueError("sin orden")
    return crear()


@registra
def orden():
    return crear()


def por_dentro():
    return Cliente().pide(crear)


def por_dentro_luego():
    return asyncio.run(Cliente().pide_luego(crear))


class Base:
    def heredado(self):
        return 1


class Caso(Base):
    def ejecuta(self):
        return crear()

    @classmethod
    def de_clase(cls):
        return crear()

    @staticmethod
    def suelto():
        return crear()

    async def luego(self):
        return crear()
"""

DRIVER = """
import asyncio
import inspect
import json
import threading
from types import SimpleNamespace

import lictor_impostor as plugin
import pytest
from app import Caso, main, orden, por_dentro, por_dentro_luego
from app.fachada import main as fachada
from json import loads
from marco import Cliente, Hijo


class paso:
    def __init__(self, kind):
        self.kind = kind

    def __enter__(self):
        plugin.pytest_bdd_before_step(SimpleNamespace(type=self.kind))

    def __exit__(self, kind, error, trace):
        if error is None:
            plugin.pytest_bdd_after_step()
        else:
            plugin.pytest_bdd_step_error()


@pytest.fixture
def pedida():
    return main(["x"])


@pytest.fixture
def recoge():
    yield
    main(["x"])


def test_del_proyecto():
    with paso("given"):
        main(["x"])
    with paso("when"):
        assert main(["x"]) == main(["x"]) == "creado"
    with paso("then"):
        fachada(["x"])


def test_metodos_del_proyecto():
    with paso("when"):
        assert Caso().ejecuta() == Caso.de_clase() == Caso.suelto() == "creado"
        assert asyncio.run(Caso().luego()) == "creado"
        assert Caso().heredado() == 1


def test_de_una_biblioteca():
    with paso("when"):
        assert Cliente().pide(orden) == "creado"


def test_biblioteca_que_entra_en_el_proyecto():
    with paso("when"):
        assert Cliente().invoca() == "creado"
        assert Cliente().pide(orden) == "creado"


def test_metodos_de_una_biblioteca():
    with paso("when"):
        assert type(Hijo.nuevo()) is Hijo
        assert type(Cliente.nuevo()) is Cliente
        assert Cliente.suelto(orden) == Cliente().suelto(orden) == "creado"
        assert asyncio.run(Cliente().pide_luego(orden)) == "creado"


def test_siguen_siendo_lo_que_eran():
    assert isinstance(vars(Cliente)["nuevo"], classmethod)
    assert isinstance(vars(Cliente)["suelto"], staticmethod)
    assert asyncio.iscoroutinefunction(Cliente.pide_luego)
    assert list(inspect.signature(Cliente.pide).parameters) == ["self", "orden", "args"]
    assert Cliente.pide.__qualname__ == "Cliente.pide"


def test_ya_cargado():
    with paso("when"):
        assert json.loads("[1]") == [1]
    with paso("then"):
        assert loads("[1]") == [1]


def test_heredado():
    with paso("when"):
        with pytest.raises(OSError):
            Cliente().falla(OSError())
    with paso("when"):
        with pytest.raises(OSError):
            Hijo().falla(OSError())


def test_el_proyecto_la_llama():
    with paso("when"):
        assert por_dentro() == por_dentro_luego() == "creado"


def test_una_fixture_del_paso(request):
    with paso("when"):
        request.getfixturevalue("pedida")


def test_una_fixture_previa(pedida):
    with paso("when"):
        pass


def test_entre_pasos():
    with paso("when"):
        pass
    main(["x"])


def test_al_recoger(recoge):
    with paso("when"):
        pass


def test_dos_hilos():
    hilos = [
        threading.Thread(target=lambda: main(["x"])),
        threading.Thread(target=lambda: Cliente().pide(orden)),
    ]
    with paso("when"):
        for hilo in hilos:
            hilo.start()
            hilo.join()


def test_un_hilo_que_sigue_vivo():
    seguir, hecho = threading.Event(), threading.Event()

    def entra_dos_veces():
        for _ in range(2):
            seguir.wait()
            seguir.clear()
            main(["x"])
            hecho.set()

    hilo = threading.Thread(target=entra_dos_veces)
    with paso("given"):
        hilo.start()
    with paso("when"):
        seguir.set()
        hecho.wait()
        hecho.clear()
    seguir.set()
    hilo.join()


def test_un_paso_que_falla():
    error = OSError("el mismo")
    with paso("given"):
        pass
    with pytest.raises(OSError) as visto, paso("when"):
        Cliente().falla(error)
    assert visto.value is error


def test_un_paso_que_falla_al_entrar():
    with pytest.raises(ValueError), paso("when"):
        main([])


def test_el_hilo_del_paso():
    with paso("when"):
        assert plugin.IMPOSTOR.in_step_thread()
    assert plugin.IMPOSTOR.step_thread is None
    with pytest.raises(ValueError), paso("then"):
        raise ValueError
    assert plugin.IMPOSTOR.step_thread is None


def test_sin_pasos():
    pass
"""

# What each entry point is told as: two of them share a call.
POINTS = {
    "cli": "app:main",
    "cli2": "app:main",
    "fachada": "app.fachada:main",
    "metodo": "app:Caso.ejecuta",
    "clase": "app:Caso.de_clase",
    "suelto": "app:Caso.suelto",
    "luego": "app:Caso.luego",
    "invoca": "marco:Cliente.invoca",
    "pide": "marco:Cliente.pide",
    "nuevo": "marco:Cliente.nuevo",
    "estatico": "marco:Cliente.suelto",
    "asincrono": "marco:Cliente.pide_luego",
    "hijo": "marco:Hijo.falla",
    "json": "json:loads",
    # Those that can't be observed.
    "base": "app:Caso.heredado",
    "objeto": "marco:COMPARTIDO",
    "instancia": "marco:COMPARTIDO.pide",
    "generador": "marco:trozos",
    "cerrada": "marco:Cerrada.pide",
    "errata": "app:mian",
    "errata_clase": "marco:Cliente.pid",
    "nadie": "sin_importar:main",
}
FIXED = ("base", "objeto", "instancia", "generador", "cerrada")
STATES = {
    **dict.fromkeys(POINTS, "envuelta"),
    **dict.fromkeys(FIXED, "fija"),
    **dict.fromkeys(("errata", "errata_clase"), "sin_nombre"),
    "nadie": "sin_cargar",
}


def _main(place: str) -> list[str]:
    """`app:main` entered there: it is three entry points, one of them where it is re-exported."""
    return [f"{place}:{entry}" for entry in ("cli", "cli2", "fachada")]


# What each test enters by, and the last step it began.
SEEN: dict[str, tuple[list[str], int]] = {
    "test_del_proyecto": ([*_main("0:given"), *_main("1:when"), *_main("2:then")], 2),
    "test_metodos_del_proyecto": (
        ["0:when:metodo", "0:when:clase", "0:when:suelto", "0:when:luego"],
        0,
    ),
    "test_de_una_biblioteca": (["0:when:pide"], 0),
    "test_biblioteca_que_entra_en_el_proyecto": (["0:when:invoca", "0:when:pide"], 0),
    "test_metodos_de_una_biblioteca": (
        ["0:when:nuevo", "0:when:estatico", "0:when:asincrono"],
        0,
    ),
    "test_siguen_siendo_lo_que_eran": ([], -1),
    "test_ya_cargado": (["0:when:json", "1:then:json"], 1),
    "test_heredado": (["1:when:hijo"], 1),
    "test_el_proyecto_la_llama": ([], 0),
    "test_una_fixture_del_paso": (_main("0:when"), 0),
    "test_una_fixture_previa": (_main("-1:"), 0),
    "test_entre_pasos": (_main("-1:"), 0),
    "test_al_recoger": (_main("-1:"), 0),
    "test_dos_hilos": ([*_main("0:when"), "0:when:pide"], 0),
    "test_un_hilo_que_sigue_vivo": ([*_main("1:when"), *_main("-1:")], 1),
    "test_un_paso_que_falla": ([], 1),
    "test_un_paso_que_falla_al_entrar": (_main("0:when"), 0),
    "test_el_hilo_del_paso": ([], 1),
    "test_sin_pasos": ([], -1),
}
NEW = {ENTERED_PROPERTY, LAST_STEP, ENTRIES}

Runs = dict[str, dict[str, TestCaseResult]]


def _entries() -> list[dict[str, str]]:
    pairs = [(entry, *enters.split(":")) for entry, enters in POINTS.items()]
    return [{"id": entry, "module": module, "name": name} for entry, module, name in pairs]


def _observed(project: Path, mode: str, name: str, **more: Any) -> dict[str, TestCaseResult]:
    report = project / f"{name}.xml"
    done = _pytest(project, {**_told(project, mode), "trace": True, **more}, report)
    result = JUnitReader().read(report)
    assert isinstance(result, JUnitReport), (result, done.stdout, done.stderr)
    return {case.name: case for case in result.cases}


@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("entradas")
    files = {
        "src/app/__init__.py": CODE,
        "src/app/fachada.py": "from app import main as main\n",
        "lib/marco.py": LIBRARY,
        "tests/acceptance/test_entradas.py": DRIVER,
        "pyproject.toml": "[tool.pytest.ini_options]\n",
    }
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8")
    return root


@pytest.fixture(scope="module")
def runs(project: Path) -> Runs:
    return {
        "sin": _observed(project, "control", "sin"),
        "con": _observed(project, "control", "con", entries=_entries()),
        **{
            f"{mode}-{name}": _observed(project, mode, f"{mode}-{name}", **more)
            for mode in (MORE, LESS)
            for name, more in (("sin", {}), ("con", {"entries": _entries()}))
        },
    }


def test_the_code_gives_the_same_with_its_entry_points_observed(runs: Runs) -> None:
    for name in ("sin", "con"):
        assert {case.name: (case.status, case.details) for case in runs[name].values()} == (
            dict.fromkeys(SEEN, ("passed", None))
        )


@pytest.mark.parametrize(("name", "seen"), SEEN.items(), ids=SEEN)
def test_each_entry_is_noted_in_the_step_that_makes_it(
    runs: Runs, name: str, seen: tuple[list[str], int]
) -> None:
    properties = runs["con"][name].properties

    assert (properties[ENTERED_PROPERTY], properties[LAST_STEP]) == (
        ",".join(seen[0]),
        str(seen[1]),
    )


@pytest.mark.parametrize(("entry", "state"), STATES.items(), ids=STATES)
def test_each_entry_point_says_what_became_of_its_name(runs: Runs, entry: str, state: str) -> None:
    for case in runs["con"].values():
        assert dict(pair.split(":") for pair in case.properties[ENTRIES].split(","))[entry] == state


def test_observing_changes_nothing_else_the_impostor_reports(runs: Runs) -> None:
    """A library's watched function is no frame to `through`: what the project gets through it is
    still counted, and named by its library (M6)."""
    others = {
        name: {key: value for key, value in case.properties.items() if key not in NEW}
        for name, case in runs["con"].items()
    }

    assert others == {name: case.properties for name, case in runs["sin"].items()}
    through = runs["con"]["test_biblioteca_que_entra_en_el_proyecto"]
    assert through.interface_by_step("handed").when == 1
    assert through.interface_by_step("via").when == 1
    assert through.interface_entries(("when",)) == ("marco",)


@pytest.mark.parametrize("mode", [MORE, LESS])
def test_a_run_that_alters_ignores_the_entry_points(runs: Runs, mode: str) -> None:
    def said(run: str) -> dict[str, tuple[str, dict[str, str]]]:
        return {name: (c.status, dict(c.properties)) for name, c in runs[run].items()}

    assert said(f"{mode}-con") == said(f"{mode}-sin")
    assert not any(NEW & c.properties.keys() for c in runs[f"{mode}-con"].values())


def test_the_entries_arrive_with_the_tests_spread_over_processes(project: Path, runs: Runs) -> None:
    config = project / "pyproject.toml"
    before = config.read_text(encoding="utf-8")
    config.write_text(before + 'addopts = "-p xdist.plugin -n 2"\n', encoding="utf-8")
    try:
        spread = _observed(project, "control", "repartidos", entries=_entries())
    finally:
        config.write_text(before, encoding="utf-8")

    assert {name: case.properties for name, case in spread.items()} == {
        name: case.properties for name, case in runs["con"].items()
    }


LOADED_LATE = """
import sys
import zipfile
from types import SimpleNamespace

import lictor_impostor as plugin


def paso():
    plugin.pytest_bdd_before_step(SimpleNamespace(type="when"))


def test_1_una_biblioteca_importada_en_el_paso():
    paso()
    from tarde import pide

    assert pide() == 1


def test_2_otro_buscador_la_carga_en_el_paso(tmp_path):
    with zipfile.ZipFile(tmp_path / "z.zip", "w") as z:
        z.writestr("comprimida.py", "def pide():\\n    return 2\\n")
    sys.path.insert(0, str(tmp_path / "z.zip"))
    paso()
    from comprimida import pide

    assert pide() == 2


def test_3_ya_cargada_por_el_otro():
    paso()
    from comprimida import pide

    assert pide() == 2
"""


def test_a_module_loaded_in_a_step_is_observed_there_or_the_test_brings_no_facts(
    tmp_path: Path,
) -> None:
    """Loaded as the path does, its entry counts in that very step. Loaded by another finder, the
    plugin can't have seen the entry: the test says nothing of it, never that there was none."""
    files = {
        "lib/tarde.py": "def pide():\n    return 1\n",
        "tests/acceptance/test_tarde.py": LOADED_LATE,
        "pyproject.toml": "[tool.pytest.ini_options]\n",
    }
    for path, text in files.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding="utf-8")
    entries = [{"id": m, "module": m, "name": "pide"} for m in ("tarde", "comprimida")]

    cases = _observed(tmp_path, "control", "tarde", entries=entries)
    late, unseen, next_one = (cases[name] for name in sorted(cases))

    assert {case.status for case in cases.values()} == {"passed"}
    assert late.properties[ENTERED_PROPERTY] == "0:when:tarde"
    assert late.interface_entry_states == {"tarde": "envuelta", "comprimida": "sin_cargar"}
    assert NEW & unseen.properties.keys() == {ENTRIES}
    assert unseen.entry_facts() is None
    assert unseen.interface_entry_states == {"tarde": "envuelta", "comprimida": "sin_cargar"}
    assert next_one.properties[ENTERED_PROPERTY] == "0:when:comprimida"
    assert next_one.interface_entry_states["comprimida"] == "envuelta"


def test_a_module_something_else_loaded_is_observed_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    impostor = _Impostor(
        "control", [], [], [], {}, entries=[{"id": "x", "module": "modulo_ajeno", "name": "f"}]
    )
    impostor.watch_loaded()
    assert impostor.states == {"x": "sin_cargar"}

    module = ModuleType("modulo_ajeno")
    vars(module)["f"] = lambda: 3
    monkeypatch.setitem(sys.modules, "modulo_ajeno", module)
    impostor.watch_loaded()

    assert impostor.states == {"x": "envuelta"}
    observed = vars(module)["f"]
    assert observed() == 3

    impostor.watch_loaded()  # before each test: a layer more in each would end in a RecursionError
    assert vars(module)["f"] is observed


def test_the_domain_reads_what_the_plugin_writes(runs: Runs) -> None:
    case = runs["con"]["test_un_hilo_que_sigue_vivo"]
    facts = case.entry_facts()

    assert facts is not None
    assert [f"{e.index}:{e.kind}:{e.entry}" for e in facts.entered] == [
        *_main("1:when"),
        *_main("-1:"),
    ]
    assert facts.last_step == 1
    assert case.interface_entry_states == STATES
    assert runs["sin"]["test_un_hilo_que_sigue_vivo"].entry_facts() is None


def test_only_the_thread_that_runs_the_step_is_its_thread() -> None:
    """What a later hook asks (E5): an entry counts from any thread, and doesn't ask it."""
    impostor = _Impostor("control", [], [], [], {})
    assert not impostor.in_step_thread()

    with ThreadPoolExecutor(1) as pool:
        impostor.step_thread = pool.submit(threading.get_ident).result()
        assert pool.submit(impostor.in_step_thread).result()
    assert not impostor.in_step_thread()
