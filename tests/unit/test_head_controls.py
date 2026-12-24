"""How a blocking control that fails on HEAD is told to the person."""

from dataclasses import replace

import pytest

from lictor.domain.controls import CommandControl, ReaderControl
from lictor.domain.head_controls import (
    blocking_on_head,
    driver_control_problem,
    driver_controls,
    driver_controls_note,
    head_api_broken,
    head_control_problem,
    head_not_started,
    head_tampered,
    not_measured_yet,
    stub_tolerance,
    stub_tolerance_note,
    stub_tolerance_warning,
)
from lictor.domain.reports import ApiBreak, ApiComparison, ApiReport


def test_a_control_failing_on_head_is_named_with_its_error_and_where_its_output_is() -> None:
    message = head_control_problem("unit", "Falló unit\n\n- caso\n", ".lictor/doctor/controles/")

    assert message.startswith("El control 'unit' no pasa en HEAD")
    assert "desactiva el control 'unit' en lictor.json" in message
    assert "Su salida entera está en .lictor/doctor/controles/." in message
    assert message.endswith("Falló unit\n\n- caso")


def test_a_tampering_on_head_names_what_changed() -> None:
    assert head_tampered(["seal.json", "journal.jsonl"]) == (
        "Los controles cambiaron el estado de Lictor al ejecutarse en HEAD "
        "(seal.json, journal.jsonl); se ha restaurado. Lo escribió un control o, mientras corrían, "
        "otro programa abierto sobre el repositorio (un editor con git, otra terminal): vuelve a "
        "lanzar, y si se repite, es del proyecto."
    )


def _command(control_id: str, mode: str = "block") -> CommandControl:
    return CommandControl(id=control_id, level="L1", run=control_id, report="exit-code", mode=mode)


def test_only_blocking_controls_that_can_start_run_on_head() -> None:
    controls = [
        _command("lint"),
        _command("unit"),
        _command("medida", "measure"),
        ReaderControl(id="cobertura", level="L4", reads="unit", adds="--cov", mode="block"),
        ReaderControl(id="otra", level="L4", reads="lint", adds="--x", mode="block"),
    ]

    assert blocking_on_head(controls, {"unit"}) == (("lint", "otra"), ("unit", "cobertura"))
    assert blocking_on_head(controls, set()) == (("lint", "unit", "cobertura", "otra"), ())


def test_the_controls_left_out_are_named() -> None:
    assert head_not_started(["unit", "cobertura"]) == (
        "No se ejecutan en HEAD 'unit', 'cobertura': su programa no arranca, como dice "
        "«Comandos de verificación»."
    )


def test_the_drivers_commit_passes_every_blocking_control_but_those_said_it_cant() -> None:
    """G3: the person writes `"driver": false` on a control a right driver can't pass."""
    controls = [
        _command("lint"),
        replace(_command("largo"), checks_driver=False),
        _command("medida", "measure"),
        ReaderControl(id="cobertura", level="L4", reads="lint", adds="--x", checks_driver=False),
        ReaderControl(id="otra", level="L4", reads="lint", adds="--y"),
    ]

    assert driver_controls(controls) == ("lint", "otra")


def test_the_driver_hears_why_its_commit_must_pass_a_control() -> None:
    message = driver_control_problem("lint", "Falló lint\n\nmain.go:3: x\n")

    assert message == (
        "El commit del driver no pasa el control 'lint', que bloquea cada intento: lo que escribe "
        "el driver (sus tests y sus stubs) tiene que pasarlo, porque una vez sellado nadie puede "
        "cambiarlo.\nFalló lint\n\nmain.go:3: x"
    )
    assert driver_controls_note(["lint", "largo"]) == (
        "Si un driver correcto no puede pasar 'lint', 'largo' (un umbral propio, el largo de la "
        "línea de un stub, algo que choca con las instrucciones del driver), cambia una de las dos "
        'cosas: el control, o acceptance.driver_hints; o escribe "driver": false en ese control de '
        "lictor.json, y el commit del driver dejará de pasarlo antes del sello."
    )


def test_a_minimum_with_no_code_yet_is_told_not_failed() -> None:
    assert not_measured_yet(["coverage"]) == (
        "'coverage' no midió nada: el proyecto aún no tiene código que medir. No bloquea hasta "
        "que lo haya; desde el primer verde tendrá que llegar a su mínimo."
    )
    assert not_measured_yet(["a", "b"]).startswith("'a', 'b' no midió nada")


def test_a_persons_control_on_the_drivers_commit_is_told_to_tolerate_stubs() -> None:
    """S39: a control that checks the agent's functions fails on any stub, attempt after attempt."""
    assert stub_tolerance_warning(["arquitectura", "dominio"]) == (
        "'arquitectura', 'dominio' bloquean cada intento y corren también sobre el commit del "
        "driver, cuyos stubs lanzan NotImplementedError: tienen que tolerarlos, o escribe "
        '"driver": false en cada uno, y no comprobarán nada del commit del driver. Si es lo que '
        'quieres, escribe "driver": true en cada uno.'
    )
    assert stub_tolerance_warning(["arquitectura"]) == (
        "'arquitectura' bloquea cada intento y corre también sobre el commit del driver, cuyos "
        'stubs lanzan NotImplementedError: tiene que tolerarlos, o escribe "driver": false en '
        'él, y no comprobará nada del commit del driver. Si es lo que quieres, escribe "driver": '
        "true en él."
    )


def test_a_written_driver_true_is_told_with_a_tick_in_its_number() -> None:
    """0.38.2: `"driver": true` written in lictor.json is the person's decision."""
    assert stub_tolerance_note(["arquitectura"]) == (
        "'arquitectura' corre también sobre el commit del driver, como dice tu lictor.json "
        '("driver": true): tiene que tolerar sus stubs, que lanzan NotImplementedError.'
    )
    assert stub_tolerance_note(["arquitectura", "dominio"]) == (
        "'arquitectura', 'dominio' corren también sobre el commit del driver, como dice tu "
        'lictor.json ("driver": true): tienen que tolerar sus stubs, que lanzan '
        "NotImplementedError."
    )


@pytest.mark.parametrize(
    ("written", "warned", "decided"),
    [
        (set(), ["arquitectura", "dominio"], []),
        ({"arquitectura"}, ["dominio"], ["arquitectura"]),
        ({"arquitectura", "dominio"}, [], ["arquitectura", "dominio"]),
        # A written `driver` of another control decides nothing of these.
        ({"lint"}, ["arquitectura", "dominio"], []),
    ],
)
def test_only_a_written_driver_turns_the_warning_into_a_tick(
    written: set[str], warned: list[str], decided: list[str]
) -> None:
    warnings, detail = stub_tolerance(["arquitectura", "dominio"], written)

    assert warnings == ((stub_tolerance_warning(warned),) if warned else ())
    assert detail == (stub_tolerance_note(decided) if decided else None)


_BROKEN = ApiComparison(
    ApiReport(()),
    "0123456789abcdef",
    broken=(
        ApiBreak("p.prestar", "removed", detail="ya no existe"),
        ApiBreak("p.Socio.alta", "removed", detail="ya no existe"),
    ),
)


def test_what_head_breaks_of_the_api_blocks_every_attempt_and_says_how_to_go_on() -> None:
    """H4 of 0.20.0: when `api` blocks, only the person can accept the breaks or change it."""
    assert head_api_broken(_BROKEN, "v1.0", blocks=True) == (
        "HEAD ya rompe 2 nombres de la API pública respecto a «v1.0» (0123456789ab), sin "
        "aceptar:\n- `p.prestar`: ya no existe\n- `p.Socio.alta`: ya no existe\n"
        "Con el control 'api' en block, cada intento fallaría haga lo que haga el agente: "
        "acepta esas roturas en `api.accepted` de lictor.json, o pon 'api' en measure."
    )


def test_what_head_breaks_of_a_measured_api_only_warns_of_new_breaks() -> None:
    one = replace(_BROKEN, broken=_BROKEN.broken[:1])

    assert head_api_broken(one, "main", blocks=False) == (
        "HEAD ya rompe 1 nombre de la API pública respecto a «main» (0123456789ab), sin "
        "aceptar:\n- `p.prestar`: ya no existe\nEl run solo avisará de lo que rompa de nuevo."
    )
