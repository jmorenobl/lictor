"""What runs a step: the only module that starts processes."""

import subprocess


def run_step(command: list[str]) -> int:
    """Runs a step's command and returns its exit code."""
    return subprocess.run(command, check=False).returncode
