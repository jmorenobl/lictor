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
