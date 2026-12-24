"""`entry_points` and `base` in `lictor.json` (0.39.0, ADR-0029): what loads, what is refused at
load, who may declare them, and the fingerprint."""

import json
import unicodedata
from pathlib import Path

import pytest

from lictor.adapters.config.loader import (
    DEFAULT_PROFILES_DIR,
    config_fingerprint,
    domain_base,
    domain_entry_points,
    fingerprint_payload,
    load_config,
    load_profile,
    resolve_defences,
)
from lictor.adapters.config.models import (
    InterfaceImpostorConfig,
    Profile,
    person_only_entries_message,
)
from lictor.domain.base_proof import Base, Uncovered
from lictor.domain.entry_points import EntryPoint, EntryTarget
from lictor.domain.errors import ConfigError, ExitCode

CLI = {"id": "cli", "form": "cli", "enters": "app.main:main", "named_by": ["con la CLI"]}
REMOTE = {"id": "instalacion", "form": "http", "needs": ["instancia"]}
SERVICE = {"id": "instancia", "start": "python up.py", "ready": "python ready.py"}
CONTROL = {
    "id": "base",
    "level": "L2",
    "report": "junit",
    "stage": "run",
    "run": "uv run pytest tests/base --junitxml={out}",
}
PROTECTED = {"protected": ["tests/base"]}
BASE = {"control": "base", "paths": ["tests/base"]}


def _project(root: Path, **fields: object) -> Path:
    payload = {"profile": "python-uv@0.6", **fields}
    (root / "lictor.json").write_text(json.dumps(payload), encoding="utf-8")
    return root


def _with_base(root: Path, base: object = None, **fields: object) -> Path:
    whole: dict[str, object] = {"controls": [CONTROL], "paths": PROTECTED, "base": base or BASE}
    return _project(root, **{**whole, **fields})


def _refusal(root: Path) -> str:
    with pytest.raises(ConfigError) as raised:
        load_config(root)
    assert raised.value.exit_code == int(ExitCode.PRECONDITION)
    return str(raised.value)


def _fingerprint(root: Path) -> str:
    config = load_config(root)
    return config_fingerprint(config, resolve_defences(config))


def test_without_them_there_are_none(tmp_path: Path) -> None:
    config = load_config(_project(tmp_path))

    assert domain_entry_points(config) == ()
    assert domain_base(config) is None


def test_the_points_reach_the_domain_in_their_order_and_need_no_base(tmp_path: Path) -> None:
    points = [{**CLI, "how": "Llama a run_cli."}, REMOTE]
    config = load_config(_project(tmp_path, entry_points=points, services=[SERVICE]))

    assert domain_entry_points(config) == (
        EntryPoint(
            "cli",
            "cli",
            EntryTarget("app.main", "main"),
            (),
            ("con la CLI",),
            "Llama a run_cli.",
        ),
        EntryPoint("instalacion", "http", None, ("instancia",), (), ""),
    )
    assert domain_base(config) is None


@pytest.mark.parametrize(
    "point",
    [
        {"id": "cli", "form": "cli"},
        {**CLI, "needs": ["instancia"]},
        {"id": "cli", "form": "cli", "needs": []},
    ],
)
def test_a_point_says_where_it_runs_and_only_once(tmp_path: Path, point: object) -> None:
    refusal = _refusal(_project(tmp_path, entry_points=[point], services=[SERVICE]))

    assert (
        "El punto de entrada 'cli' necesita `enters` (corre en el proceso de la aceptación) o "
        "`needs` (lo lleva un servicio), y solo uno" in refusal
    )


@pytest.mark.parametrize(
    "change",
    [
        {"id": 1},
        {"form": "libreria"},
        {"enters": 1},
        {"how": "x" * 1001},
        {"otra": 1},
    ],
)
def test_a_point_out_of_its_shape_does_not_load(tmp_path: Path, change: dict[str, object]) -> None:
    assert _refusal(_project(tmp_path, entry_points=[{**CLI, **change}]))


@pytest.mark.parametrize("entry", ["CLI", "a" * 33, "", "1a", "cli\n"])
def test_an_id_out_of_its_shape_says_how_it_is_written(tmp_path: Path, entry: str) -> None:
    refusal = _refusal(_project(tmp_path, entry_points=[{**CLI, "id": entry}]))

    assert refusal.endswith(
        f"El id '{entry}' de un punto de entrada debe empezar por minúscula y llevar solo "
        "minúsculas, cifras, '-' y '_', hasta 32 caracteres"
    )
    assert "pattern" not in refusal


@pytest.mark.parametrize(
    ("enters", "example"),
    [
        ("encina_cli.main.main", ", como 'encina_cli.main:main'"),
        ("main", ""),
        ("app.main:", ""),
        ("app.main:main()", ""),
        ("app..main:main", ""),
        ("app.main:main.", ""),
        ("app.main:Client..get", ""),
    ],
)
def test_an_enters_out_of_its_shape_says_how_it_is_written(
    tmp_path: Path, enters: str, example: str
) -> None:
    refusal = _refusal(_project(tmp_path, entry_points=[{**CLI, "enters": enters}]))

    assert refusal.endswith(
        f"El punto de entrada 'cli' tiene `enters` '{enters}': se escribe módulo:nombre{example}"
    )
    assert "pattern" not in refusal


def test_a_method_of_a_library_is_an_enters(tmp_path: Path) -> None:
    point = {**CLI, "enters": "django.test.client:Client.request"}
    config = load_config(_project(tmp_path, entry_points=[point]))

    assert domain_entry_points(config)[0].enters == EntryTarget(
        "django.test.client", "Client.request"
    )


@pytest.mark.parametrize("form", ["cli", "http", "worker", "ui", "mcp"])
def test_every_form_loads(tmp_path: Path, form: str) -> None:
    config = load_config(_project(tmp_path, entry_points=[{**CLI, "form": form}]))

    assert domain_entry_points(config)[0].form == form


def test_a_literal_is_kept_in_nfc_and_has_three_characters_there(tmp_path: Path) -> None:
    written = unicodedata.normalize("NFD", "instalación")
    config = load_config(_project(tmp_path, entry_points=[{**CLI, "named_by": [written]}]))
    assert domain_entry_points(config)[0].named_by == ("instalación",)

    short = unicodedata.normalize("NFD", "ló")
    refusal = _refusal(_project(tmp_path, entry_points=[{**CLI, "named_by": [short]}]))
    assert "El literal 'ló' de 'cli' tiene menos de 3 caracteres" in refusal


@pytest.mark.parametrize("literal", ["    ", " a ", " ab"])
def test_the_spaces_at_its_ends_do_not_make_a_literal_long_enough(
    tmp_path: Path, literal: str
) -> None:
    refusal = _refusal(_project(tmp_path, entry_points=[{**CLI, "named_by": [literal]}]))

    assert (
        f"El literal '{literal}' de 'cli' tiene menos de 3 caracteres sin contar los espacios de "
        "los extremos" in refusal
    )


def test_a_literal_keeps_the_spaces_it_was_written_with(tmp_path: Path) -> None:
    config = load_config(_project(tmp_path, entry_points=[{**CLI, "named_by": [" /v1/ "]}]))

    assert domain_entry_points(config)[0].named_by == (" /v1/ ",)


def test_a_literal_is_repeated_in_two_points_and_never_in_one(tmp_path: Path) -> None:
    other = {**CLI, "id": "otra"}
    assert len(load_config(_project(tmp_path, entry_points=[CLI, other])).entry_points) == 2

    twice = ["sesión", unicodedata.normalize("NFD", "sesión")]
    refusal = _refusal(_project(tmp_path, entry_points=[{**CLI, "named_by": twice}]))
    assert "El literal 'sesión' de 'cli' está repetido" in refusal


def test_two_points_with_an_id_do_not_load(tmp_path: Path) -> None:
    refusal = _refusal(_project(tmp_path, entry_points=[CLI, CLI]))

    assert "El punto de entrada 'cli' está escrito dos veces" in refusal


def test_a_point_needs_a_declared_service(tmp_path: Path) -> None:
    assert _refusal(_project(tmp_path, entry_points=[REMOTE])) == (
        "El punto de entrada 'instalacion' necesita el servicio 'instancia', que `services` no "
        "declara"
    )


def test_a_profile_that_observes_nothing_still_loads_the_points(tmp_path: Path) -> None:
    fields: dict[str, object] = {
        "profile": "generic@0.2",
        "paths": {"writable": ["app/"], "driver": ["accept/"], "protected": ["features/"]},
        "acceptance": {"run": "make accept OUT={out}"},
        "code_paths": ["app/"],
    }
    config = load_config(_project(tmp_path, **fields, entry_points=[CLI]))

    assert [point.id for point in domain_entry_points(config)] == ["cli"]


def test_the_base_reaches_the_domain(tmp_path: Path) -> None:
    left = [{"piece": "instancia", "why": "fase 5"}, {"piece": "cli", "why": "aún no existe"}]
    root = _with_base(tmp_path, {**BASE, "uncovered": left}, services=[SERVICE], entry_points=[CLI])

    assert domain_base(load_config(root)) == Base(
        "base",
        ("tests/base",),
        (Uncovered("instancia", "fase 5"), Uncovered("cli", "aún no existe")),
    )


def test_a_base_of_every_attempt_loads(tmp_path: Path) -> None:
    root = _with_base(tmp_path, controls=[{**CONTROL, "stage": "attempt"}])

    assert load_config(root).base is not None


@pytest.mark.parametrize(
    ("control", "changes", "why"),
    [
        ("otro", {}, "no existe"),
        ("coverage", {}, "lee la ejecución de 'unit' y no ejecuta nada"),
        ("lint", {}, 'no deja un informe JUnit (report: "exit-code")'),
        ("base", {"mode": "measure", "stage": "attempt"}, 'no bloquea (mode: "measure")'),
        ("base", {"stage": "check"}, 'solo corre en `lictor check` (stage: "check")'),
    ],
)
def test_the_control_of_the_base_runs_leaves_a_junit_and_blocks_a_run(
    tmp_path: Path, control: str, changes: dict[str, object], why: str
) -> None:
    root = _with_base(tmp_path, {**BASE, "control": control}, controls=[{**CONTROL, **changes}])

    assert _refusal(root) == f"La base de pruebas nombra el control '{control}', que {why}"


@pytest.mark.parametrize("path", ["tests/otra", "src/base"])
def test_the_base_is_out_of_the_agents_reach(tmp_path: Path, path: str) -> None:
    refusal = _refusal(_with_base(tmp_path, {**BASE, "paths": ["tests/base", path]}))

    assert refusal == (
        f"'{path}' es de la base de pruebas y el agente puede escribirla: añádela a "
        "`paths.protected`"
    )


INSIDE = "está en 'tests/acceptance/', que escribe el driver: lleva la base a una carpeta propia"
AROUND = (
    "contiene 'tests/acceptance/', que escribe el driver: da a la base una carpeta propia, como "
    "'tests/base'"
)


@pytest.mark.parametrize(
    ("path", "why"),
    [
        ("tests/acceptance", INSIDE),
        ("tests/acceptance/base", INSIDE),
        ("tests", AROUND),
        (".", AROUND),
    ],
)
def test_the_base_is_out_of_the_drivers_reach_though_the_profile_protects_it(
    tmp_path: Path, path: str, why: str
) -> None:
    """The profile protects the driver's folder from the implementer; the driver writes it. The
    remedy is never to take it out of `paths.driver`: the project would have no driver."""
    assert _refusal(_with_base(tmp_path, {**BASE, "paths": [path]})) == (
        f"'{path}' es de la base de pruebas y {why}"
    )


@pytest.mark.parametrize("path", ["features/base", "tests/base/interna", ".github/base"])
def test_a_path_under_a_protected_or_a_forbidden_one_is_the_persons(
    tmp_path: Path, path: str
) -> None:
    assert load_config(_with_base(tmp_path, {**BASE, "paths": [path]})).base is not None


@pytest.mark.parametrize("profile", ["python-uv@0.6", "generic@0.2"])
def test_the_base_is_protected_beside_lictor_json(tmp_path: Path, profile: str) -> None:
    """Both rules hold at once: the engine protects `lictor.json` and the person, the base."""
    paths = {"writable": ["app/"], "driver": ["accept/"], "protected": ["tests/base"]}
    fields: dict[str, object] = {
        "paths": paths,
        "acceptance": {"run": "make accept OUT={out}"},
        "code_paths": ["app/"],
    }
    config = load_config(_with_base(tmp_path, profile=profile, **fields))

    assert domain_base(config) == Base("base", ("tests/base",))
    assert {"lictor.json", "tests/base"} <= set(config.paths.protected)

    unprotected = {**fields, "paths": {**paths, "protected": ["features/"]}}
    assert "'tests/base' es de la base de pruebas y el agente puede escribirla" in _refusal(
        _with_base(tmp_path, profile=profile, **unprotected)
    )


def test_a_path_the_project_forbids_is_the_persons(tmp_path: Path) -> None:
    root = _with_base(tmp_path, paths={}, forbidden_paths=["base"])

    assert load_config(root).base is not None


def test_a_base_without_paths_of_the_project_is_judged_too(tmp_path: Path) -> None:
    root = _project(tmp_path, controls=[CONTROL], base=BASE)

    assert "añádela a `paths.protected`" in _refusal(root)


@pytest.mark.parametrize("path", ["", " ", "/tests/base", "tests/base/../unit"])
def test_a_path_of_the_base_stays_in_the_project(tmp_path: Path, path: str) -> None:
    refusal = _refusal(_with_base(tmp_path, {**BASE, "paths": [path]}))

    assert f"base.paths debe tener rutas relativas dentro del proyecto: '{path}'" in refusal


@pytest.mark.parametrize("base", [{"control": "base"}, {"control": "base", "paths": []}])
def test_a_base_says_where_its_tests_are(tmp_path: Path, base: object) -> None:
    assert _refusal(_with_base(tmp_path, base))


def test_what_the_base_leaves_out_is_a_service_or_a_point_with_its_reason(tmp_path: Path) -> None:
    left = {"piece": "valkey", "why": "fase 5"}
    assert _refusal(_with_base(tmp_path, {**BASE, "uncovered": [left]})) == (
        "base.uncovered nombra 'valkey', que no es un servicio ni un punto de entrada"
    )

    silent = {**BASE, "uncovered": [{"piece": "instancia", "why": ""}]}
    assert _refusal(_with_base(tmp_path, silent, services=[SERVICE]))


def test_everything_wrong_is_told_at_once(tmp_path: Path) -> None:
    base = {"control": "otro", "paths": ["src"], "uncovered": [{"piece": "x", "why": "y"}]}

    refusal = _refusal(_with_base(tmp_path, base, entry_points=[REMOTE]))

    assert len(refusal.splitlines()) == 4


@pytest.mark.parametrize("field", ["entry_points", "base"])
def test_no_profile_declares_them(field: str) -> None:
    raw = json.loads((DEFAULT_PROFILES_DIR / "python-uv.json").read_text(encoding="utf-8"))

    with pytest.raises(ValueError, match="el proyecto, no el perfil") as raised:
        Profile.model_validate({**raw, field: []})
    assert person_only_entries_message() in str(raised.value)


def test_python_uv_observes_the_entries_and_a_profile_does_not_by_default() -> None:
    impostor = load_profile("python-uv").oracle.interface_impostor
    assert impostor is not None
    assert impostor.entries is True
    assert InterfaceImpostorConfig.model_fields["entries"].default is False


def test_a_project_without_them_keeps_its_fingerprint(tmp_path: Path) -> None:
    """Neither key is in the payload: before 0.39.0 there was none."""
    config = load_config(_project(tmp_path))
    payload = fingerprint_payload(config, resolve_defences(config))["config"]

    assert isinstance(payload, dict)
    assert not {"entry_points", "base"} & payload.keys()
    before = _fingerprint(tmp_path)
    assert _fingerprint(_project(tmp_path, entry_points=[])) == before


@pytest.mark.parametrize(
    "change",
    [{"form": "ui"}, {"enters": "app.main:run"}, {"named_by": ["otro"]}, {"how": "De otro modo."}],
)
def test_the_fingerprint_changes_with_any_field_of_a_point(
    tmp_path: Path, change: dict[str, object]
) -> None:
    before = _fingerprint(_project(tmp_path, entry_points=[CLI]))

    assert _fingerprint(_project(tmp_path, entry_points=[{**CLI, **change}])) != before


def test_the_fingerprint_has_the_base_and_not_what_it_leaves_out(tmp_path: Path) -> None:
    controls = [CONTROL, {**CONTROL, "id": "otra"}]
    without = _fingerprint(
        _project(tmp_path, controls=controls, paths=PROTECTED, services=[SERVICE])
    )

    def fingerprint(**change: object) -> str:
        base = {**BASE, **change}
        return _fingerprint(_with_base(tmp_path, base, controls=controls, services=[SERVICE]))

    before = fingerprint()
    assert before != without
    assert fingerprint(control="otra") != before
    assert fingerprint(paths=["tests/base/interna"]) != before
    assert fingerprint(uncovered=[{"piece": "instancia", "why": "fase 5"}]) == before


def test_whether_the_profile_observes_them_is_in_the_fingerprint_only_with_one(
    tmp_path: Path,
) -> None:
    """It changes what a verdict proves, but only where there is an entry point to observe."""

    def told(**fields: object) -> object:
        config = load_config(_project(tmp_path, **fields))
        defences = fingerprint_payload(config, resolve_defences(config))["defences"]
        assert isinstance(defences, dict)
        return defences["interface_impostor"].get("entries")

    assert told() is None
    assert told(entry_points=[CLI]) is True
