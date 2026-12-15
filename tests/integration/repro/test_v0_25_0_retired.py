"""S23: a scenario taken out of `features/` after it was green is retired, and the next run says so.

`features/` is the project's accumulated contract: what is green stays and runs in every attempt.
Before 0.25.0 nothing saw a green that left it: the sealed driver still read it, the acceptance
didn't load, and the next driver met a crashed suite without knowing why. Now `doctor` warns of it,
the next driver hears to take its test out, its commit records it in `Lictor-Retired`, and the
report lists it; from then on it is no longer pending.
"""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from lictor.cli import app
from lictor.domain.model import AgentTask
from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
    DRIVER,
    DRIVER_PATH,
    Agent,
    Outcome,
    git,
    green_ids,
    require,
    run_lictor,
    write,
)

FEATURE = Path("features") / "iva.feature"
WITHOUT_THE_THIRD = DRIVER[: DRIVER.index('@scenario(FEATURE, "Importe negativo")')] + DRIVER[
    DRIVER.index("@given(") :
].replace(
    '\n\n@then("se rechaza por importe no válido")\ndef rechazado(importe):\n'
    "    assert iva.negativo(importe) is True\n",
    "\n",
)


def _retire_the_third(root: Path) -> str:
    text = (root / FEATURE).read_text(encoding="utf-8")
    write(root, str(FEATURE), text[: text.index("  @IVA-003")].rstrip() + "\n")
    git(root, "commit", "-qam", "feat: se retira IVA-003")
    return text


def _doctor(root: Path) -> str:
    return CliRunner().invoke(app, ["doctor", "--cwd", str(root)]).output


@pytest.mark.mechanism("oracle/retired-scenarios", pr=True)
def test_a_green_scenario_taken_out_is_retired_by_the_next_run(
    make_project: ProjectFactory,
) -> None:
    root = make_project()
    require(run_lictor(root, Agent()) == Outcome(0), "el primer run debía acabar en verde")
    _retire_the_third(root)

    warned = _doctor(root)

    def driver(task: AgentTask, _attempt: int = 1) -> None:
        # The code is there already: the new driver only takes the retired one's test out.
        write(task.cwd, DRIVER_PATH, WITHOUT_THE_THIRD)

    agent = Agent(driver=driver)
    assert run_lictor(root, agent, new=True) == Outcome(0)

    assert "IVA-003 estaban en verde y ya no están en features/: se retiraron" in warned
    told = agent.prompts["driver"][0]
    assert "- Los escenarios IVA-003 se retiraron de la especificación: quita del driver" in told
    driver_commit = git(root, "log", "--format=%H", "--grep=driver de aceptación", "-1").strip()
    trailers = git(root, "log", "-1", "--format=%(trailers:key=Lictor-Retired)", driver_commit)
    assert "Lictor-Retired: IVA-003" in trailers
    report = (root / ".lictor" / "report.md").read_text(encoding="utf-8")
    assert "## Escenarios retirados" in report
    assert "IVA-003" in report.split("## Escenarios retirados")[1].split("##")[0]
    assert "se retiraron" not in _doctor(root)


@pytest.mark.mechanism("oracle/retired-scenarios")
def test_a_retired_scenario_that_comes_back_is_new_and_goes_green_again(
    make_project: ProjectFactory,
) -> None:
    """Fable's I1 of the PR: it came back as green from before its retirement, the driver heard
    it worked already, and the run ended in 10 with its test missing."""
    root = make_project()
    require(run_lictor(root, Agent()) == Outcome(0), "el primer run debía acabar en verde")
    original = _retire_the_third(root)

    def short(task: AgentTask, _attempt: int = 1) -> None:
        write(task.cwd, DRIVER_PATH, WITHOUT_THE_THIRD)

    require(run_lictor(root, Agent(driver=short), new=True) == Outcome(0), "el retiro debía entrar")
    write(root, str(FEATURE), original)
    git(root, "commit", "-qam", "feat: vuelve IVA-003")

    def whole(task: AgentTask, _attempt: int = 1) -> None:
        write(task.cwd, DRIVER_PATH, DRIVER)

    agent = Agent(driver=whole)
    assert run_lictor(root, agent, new=True) == Outcome(0)
    # Its first green and a new one: the one from before the retirement no longer counted.
    assert green_ids(root).count("IVA-003") == 2


@pytest.mark.mechanism("oracle/retired-scenarios")
def test_a_scenario_retired_with_its_test_by_hand_is_recorded_by_the_next_run(
    make_project: ProjectFactory,
) -> None:
    """Fable's I5 of the PR: the person takes out the scenario and its test in one commit, which
    keeps the CI green; the driver changes nothing, and `doctor` kept saying it was pending."""
    root = make_project()
    require(run_lictor(root, Agent()) == Outcome(0), "el primer run debía acabar en verde")
    text = (root / FEATURE).read_text(encoding="utf-8")
    write(root, str(FEATURE), text[: text.index("  @IVA-003")].rstrip() + "\n")
    write(root, DRIVER_PATH, WITHOUT_THE_THIRD)
    git(root, "commit", "-qam", "feat: se retira IVA-003 con su test")

    def unchanged(task: AgentTask, _attempt: int = 1) -> None:
        return None

    assert run_lictor(root, Agent(driver=unchanged), new=True) == Outcome(0)
    trailers = git(root, "log", "--format=%(trailers:key=Lictor-Retired)", "-3")
    assert "Lictor-Retired: IVA-003" in trailers
    assert "se retiraron" not in _doctor(root)
