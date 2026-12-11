"""Audit what `uv.lock` installs: run alone, `pip-audit` only sees the environment it runs in.

An advisory with no fixed release can be accepted, for the exact version locked and with its
reason. The exception expires on its own: once the lock no longer holds that version, the audit
fails until the exception is deleted, so an upgrade can't leave it behind silently.
"""

import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Accepted:
    """Advisories accepted for one locked version of one package."""

    package: str
    version: str
    ids: tuple[str, ...]
    reason: str


ACCEPTED: tuple[Accepted, ...] = (
    Accepted(
        package="orjson",
        version="3.13.0",
        ids=("PYSEC-2026-4403", "PYSEC-2026-4404", "PYSEC-2026-4405", "PYSEC-2026-4406"),
        reason=(
            "No release fixes them (3.13.0 is the latest). It is transitive, through langsmith "
            "(a hard dependency of langchain-core) and langgraph-sdk; Lictor turns on no "
            "tracing and uses no SDK client, so no outside input reaches orjson."
        ),
    ),
)

_PINNED = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;\\]+)", re.MULTILINE)


def _normalized(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _locked_versions(requirements: str) -> dict[str, str]:
    return {_normalized(name): version for name, version in _PINNED.findall(requirements)}


def _stale(accepted: tuple[Accepted, ...], locked: dict[str, str]) -> list[str]:
    return [
        f"{entry.package}=={entry.version} ya no está en uv.lock "
        f"(está {locked.get(_normalized(entry.package), 'ausente')}): "
        f"borra su excepción de {Path(__file__).name} ({', '.join(entry.ids)})"
        for entry in accepted
        if locked.get(_normalized(entry.package)) != entry.version
    ]


def main(accepted: tuple[Accepted, ...] = ACCEPTED) -> int:
    with tempfile.TemporaryDirectory() as tmp:
        requirements = Path(tmp) / "requirements.txt"
        subprocess.run(
            [
                "uv",
                "export",
                "--frozen",
                "--no-emit-project",
                "--format",
                "requirements-txt",
                "--quiet",
                "--output-file",
                str(requirements),
            ],
            check=True,
        )
        stale = _stale(accepted, _locked_versions(requirements.read_text(encoding="utf-8")))
        if stale:
            print("\n".join(stale), file=sys.stderr)
            return 1
        audit = ["uvx", "pip-audit", "-r", str(requirements), "--disable-pip", "--require-hashes"]
        for entry in accepted:
            print(f"aceptadas en {entry.package}=={entry.version}: {', '.join(entry.ids)}")
            audit += [arg for vuln in entry.ids for arg in ("--ignore-vuln", vuln)]
        return subprocess.run(audit, check=False).returncode


if __name__ == "__main__":
    sys.exit(main())
