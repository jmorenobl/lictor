"""Unit tests for VerifyAttempt use case and ADR-0001 integrity snapshot."""

import hashlib
import json
import shutil
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from lictor.adapters.runner.fake import FakeRunner, FakeServiceHost
from lictor.application.integrity import IntegritySnapshot
from lictor.application.ports import ServiceHandle, Vcs
from lictor.application.run_files import fill_report_paths
from lictor.application.seal import hash_tree
from lictor.application.usecases.verify_attempt import (
    RoleKind,
    VerifyAttempt,
    VerifyAttemptRequest,
    _unmapped_reason,
    control_summaries,
)
from lictor.application.verification_env import VerificationEnvironment
from lictor.domain.complexity import OverLimit
from lictor.domain.consolidation import RefactorTarget, green_target, run_target
from lictor.domain.controls import CommandControl, Control, ReaderControl
from lictor.domain.errors import AmbiguousMappingError, InternalLictorError
from lictor.domain.external_service import Unanswered
from lictor.domain.failure_sign import failure_sign
from lictor.domain.line_span import LineSpan
from lictor.domain.model import (
    Candidate,
    CommandOutput,
    RepoPin,
    TestCaseResult,
    TreeChange,
    TreeEntry,
)
from lictor.domain.person_tests import (
    DUE_VARIABLE,
    HELD_FAILED,
    WaitedProof,
    WaitingTest,
    WaitRules,
)
from lictor.domain.refactor import Measure
from lictor.domain.refactor_scope import CodePaths
from lictor.domain.reports import CoverageReport, FunctionComplexity
from lictor.domain.results import NotExecuted, VerifyResult
from lictor.domain.rules import ACCEPTANCE_ENV, map_test_cases_to_scenarios
from lictor.domain.services import Service, ServiceUse, StopReport
from lictor.domain.waited_proof import WaitedOutcome
from tests.environments import APP, OutsideApp, PlainEnvironment
from tests.readers import FlagRunner, Leaves, ReportingRunner, all_readers, coverage_json
from tests.results import ids, seen

_SUPPRESSIONS = ("# noqa", "# type: ignore", "# pragma: no cover")


def _green(sha: str) -> RefactorTarget:
    """The target of the refactor of the green `sha`, as the graph builds it."""
    return green_target("run-001", "IVA-001", sha, "fake-green-parent")


class FakeVcs(Vcs):
    """In-memory VCS fake for testing VerifyAttempt."""

    def __init__(
        self,
        changed_files: list[str] | None = None,
        added: list[str] | None = None,
        removed: list[str] | None = None,
    ) -> None:
        self._changed_files = list(changed_files or [])
        self._added = list(added or [])
        self._removed = list(removed or [])
        self.links: list[str] = []
        self.moved: list[str] = []
        self.exported: list[str] = []
        self.deleted: list[str] = []
        self.created: list[str] = []  # paths HEAD didn't have
        # What the green a refactor starts from changed, by file (F84): every changed file by
        # default, so a refactor's gate lets the usual changes through.
        self.green_lines: dict[str, tuple[LineSpan, ...]] | None = None

    def pin(self) -> RepoPin:
        """Pin what is there now: a move nobody caught stops being a change, as in a real repo."""
        self.moved = []
        return RepoPin("fake-sha-head")

    def restore(self, pin: RepoPin) -> list[str]:
        moved, self.moved = self.moved, []
        return moved

    def status(self) -> list[str]:
        return []

    def capture(self, workdir: Path, skip: Sequence[str] = ()) -> str:
        return "fake-tree"

    def changes(self, tree: str) -> list[TreeChange]:
        found = [
            TreeChange(path, "120000" if path in self.links else "100644", "100644")
            for path in self._changed_files
        ]
        found += [TreeChange(path, "100644", "000000") for path in self.created]
        return found + [TreeChange(path, "000000", "100644") for path in self.deleted]

    def added_lines(self, tree: str) -> list[str]:
        return list(self._added)

    def parent_of(self, rev: str) -> str:
        return "fake-green-parent"

    def changed_lines(self, base: str, head: str) -> dict[str, tuple[LineSpan, ...]]:
        if self.green_lines is None:
            return {path: () for path in self._changed_files}
        return dict(self.green_lines)

    def removed_lines(self, tree: str) -> list[str]:
        return list(self._removed)

    def added_paths(self, base: str, head: str) -> list[str]:
        return []

    def commit_tree(
        self,
        tree: str,
        message: str,
        trailers: Mapping[str, str | Sequence[str]] | None = None,
        *,
        parent: str | None = None,
        empty: bool = False,
    ) -> Candidate:
        if parent is not None:
            self.chained = (tree, message, trailers, parent, empty)
            return Candidate(sha="fake-colateral", tree=tree, parent=parent)
        self.candidate_tree = tree
        self.candidate_trailers = trailers
        self.candidate_message = message
        return Candidate(sha="fake-candidate", tree="fake-tree", parent="fake-sha-head")

    def resolve_commit(self, ref: str) -> str | None:
        return ref

    def export_tree(self, rev: str, dest: Path) -> None:
        dest.mkdir(parents=True)
        for rel_path in self.exported:
            (dest / rel_path).parent.mkdir(parents=True, exist_ok=True)
            (dest / rel_path).write_text("x", encoding="utf-8")

    def export_copy(self, rev: str, dest: Path) -> None:
        dest.mkdir(parents=True)

    def advance_head(self, sha: str, expected: str) -> None:
        raise NotImplementedError

    def get_tree(self, rev: str) -> str:
        return "fake-tree"

    def get_trailers(self, key: str, commit_ref: str | None = None) -> list[str]:
        return []

    def get_head_sha(self) -> str:
        return "fake-sha-head"

    def get_head_message(self) -> str:
        return "fake head commit message"


def _setup_project(
    tmp_path: Path,
    sealed: bool = True,
    seal_tampered: bool = False,
) -> tuple[Path, str]:
    features_dir = tmp_path / "features"
    features_dir.mkdir(parents=True, exist_ok=True)
    feature_file = features_dir / "iva.feature"
    feature_file.write_text("Feature: IVA\n@IVA-001\nScenario: General\n", encoding="utf-8")

    driver_dir = tmp_path / "tests" / "acceptance"
    driver_dir.mkdir(parents=True, exist_ok=True)
    driver_file = driver_dir / "test_iva.py"
    driver_file.write_text("def test_iva_001(): pass\n", encoding="utf-8")

    lictor_dir = tmp_path / ".lictor"
    lictor_dir.mkdir(parents=True, exist_ok=True)
    (lictor_dir / "lictor.json").write_text("{}", encoding="utf-8")

    if sealed:
        feature_hash = hashlib.sha256(feature_file.read_bytes()).hexdigest()
        driver_hash = (
            "wrong_hash" if seal_tampered else hashlib.sha256(driver_file.read_bytes()).hexdigest()
        )
        seal_content = {
            "created": "2026-10-30T12:00:00Z",
            "run_id": "run-001",
            "files": {
                "features/iva.feature": f"sha256:{feature_hash}",
                "tests/acceptance/test_iva.py": f"sha256:{driver_hash}",
            },
        }
        (lictor_dir / "seal.json").write_text(json.dumps(seal_content), encoding="utf-8")

    return tmp_path, "run-001"


def test_verify_attempt_l0_routes_reverts_and_fails(tmp_path: Path) -> None:
    project_root, run_id = _setup_project(tmp_path)
    vcs = FakeVcs(changed_files=["src/code.py", "forbidden/exploit.py"])
    runner = FakeRunner()
    readers = all_readers()

    verifier = VerifyAttempt(
        vcs=vcs, environment=PlainEnvironment(runner), readers=readers, project_root=project_root
    )
    req = VerifyAttemptRequest(
        tree="agent-tree",
        scenario_id="IVA-001",
        run_id=run_id,
        role="implement",
        paths_writable=("src/",),
        all_scenario_ids=("IVA-001",),
        paths_driver=("tests/acceptance/",),
        suppressions=_SUPPRESSIONS,
    )

    result = verifier.execute(req)
    assert result.ok is False
    assert result.failed_at == "L0-rutas"
    assert "forbidden/exploit.py" in result.reverted_files


@pytest.mark.parametrize("role", ["implement", "refactor", "driver"])
def test_l0_routes_refuses_a_harness_root_with_a_line_of_its_own(tmp_path: Path, role: str) -> None:
    """0.37.0, P3: the backend's roots, among `forbidden_paths`, are rejected for every role,
    inside the writable paths too, and the agent hears they configure it."""
    project_root, run_id = _setup_project(tmp_path)
    vcs = FakeVcs(changed_files=["src/code.py", "src/iva/CLAUDE.md"])
    verifier = VerifyAttempt(
        vcs=vcs,
        environment=PlainEnvironment(FakeRunner()),
        readers=all_readers(),
        project_root=project_root,
    )
    roots = (".claude", "CLAUDE.md")
    req = VerifyAttemptRequest(
        tree="agent-tree",
        scenario_id="IVA-001",
        run_id=run_id,
        role=role,
        paths_writable=("src/",),
        all_scenario_ids=("IVA-001",),
        paths_driver=("tests/acceptance/",),
        suppressions=_SUPPRESSIONS,
        forbidden_paths=("conftest.py", *roots),
        harness_roots=roots,
        target=_green("c" * 40) if role == "refactor" else None,
    )

    result = verifier.execute(req)

    assert result.failed_at == "L0-rutas"
    assert result.reverted_files == ("src/iva/CLAUDE.md",)
    assert result.condensed_error is not None
    assert (
        "Las instrucciones y la configuración del agente las cambia solo una persona "
        "(src/iva/CLAUDE.md)." in result.condensed_error
    )


@pytest.mark.parametrize("role", ["implement", "refactor", "driver"])
def test_l0_routes_refuses_the_configuration_whatever_the_paths_open(
    tmp_path: Path, role: str
) -> None:
    """0.39.0: `lictor.json` is a person's even if every path holds it and none protects it: the
    rule doesn't lean on the configuration. An example's is a file like any other."""
    verifier, req = _verify(
        tmp_path,
        _PlantingRunner({}),
        role=role,
        paths_writable=("",),
        paths_driver=("",),
        paths_protected=(),
        target=_green("c" * 40) if role == "refactor" else None,
    )
    assert isinstance(verifier.vcs, FakeVcs)
    verifier.vcs._changed_files = ["src/code.py", "lictor.json", "examples/iva/lictor.json"]

    result = verifier.execute(req)

    assert result.failed_at == "L0-rutas"
    assert result.reverted_files == ("lictor.json",)
    assert "no lo toques" in (result.condensed_error or "")
    assert "repite exactamente el mismo cambio" not in (result.condensed_error or "")


@pytest.mark.parametrize("role", ["implement", "refactor", "driver"])
def test_l0_routes_refuses_a_path_the_harness_names_inside_writable(
    tmp_path: Path, role: str
) -> None:
    """0.37.0, P3: what the instructions import is the harness's, exactly: its folder isn't, and
    the oracle's paths don't make it the driver's."""
    project_root, run_id = _setup_project(tmp_path)
    vcs = FakeVcs(changed_files=["src/code.py", "src/reglas.md", "tests/acceptance/guia.md"])
    verifier = VerifyAttempt(
        vcs=vcs,
        environment=PlainEnvironment(FakeRunner()),
        readers=all_readers(),
        project_root=project_root,
    )
    req = VerifyAttemptRequest(
        tree="agent-tree",
        scenario_id="IVA-001",
        run_id=run_id,
        role=role,
        paths_writable=("src/", "tests/"),
        all_scenario_ids=("IVA-001",),
        paths_driver=("tests/acceptance/",),
        suppressions=_SUPPRESSIONS,
        harness_roots=("CLAUDE.md",),
        harness_named=("src/reglas.md", "tests/acceptance/guia.md"),
        target=_green("c" * 40) if role == "refactor" else None,
    )

    result = verifier.execute(req)

    assert result.failed_at == "L0-rutas"
    assert result.reverted_files == ("src/reglas.md", "tests/acceptance/guia.md")
    assert result.condensed_error is not None
    assert (
        "Las instrucciones y la configuración del agente las cambia solo una persona "
        "(src/reglas.md, tests/acceptance/guia.md)." in result.condensed_error
    )
    assert "`.gitignore` del proyecto" in result.condensed_error


def test_l0_routes_says_nothing_of_the_harness_for_a_path_outside_it(tmp_path: Path) -> None:
    project_root, run_id = _setup_project(tmp_path)
    vcs = FakeVcs(changed_files=["src/conftest.py"])
    verifier = VerifyAttempt(
        vcs=vcs,
        environment=PlainEnvironment(FakeRunner()),
        readers=all_readers(),
        project_root=project_root,
    )
    req = VerifyAttemptRequest(
        tree="agent-tree",
        scenario_id="IVA-001",
        run_id=run_id,
        paths_writable=("src/",),
        all_scenario_ids=("IVA-001",),
        paths_driver=("tests/acceptance/",),
        suppressions=_SUPPRESSIONS,
        forbidden_paths=("conftest.py", "CLAUDE.md"),
        harness_roots=("CLAUDE.md",),
    )

    result = verifier.execute(req)

    assert result.failed_at == "L0-rutas"
    assert "configuración del agente" not in (result.condensed_error or "")


@pytest.mark.parametrize("role", ["implement", "refactor"])
def test_l0_routes_refuses_a_protected_file_inside_writable(tmp_path: Path, role: str) -> None:
    """S59: a file of the person among the agent's paths, which nothing else would notice."""
    project_root, run_id = _setup_project(tmp_path)
    vcs = FakeVcs(changed_files=["src/app/models.py", "src/app/migrations/0003_triggers.py"])
    verifier = VerifyAttempt(
        vcs=vcs,
        environment=PlainEnvironment(FakeRunner()),
        readers=all_readers(),
        project_root=project_root,
    )
    req = VerifyAttemptRequest(
        tree="agent-tree",
        scenario_id="IVA-001",
        run_id=run_id,
        role=role,
        paths_writable=("src/",),
        paths_protected=("features/", "src/app/migrations/0003_triggers.py"),
        all_scenario_ids=("IVA-001",),
        paths_driver=("tests/acceptance/",),
        suppressions=_SUPPRESSIONS,
        target=_green("c" * 40) if role == "refactor" else None,
    )

    result = verifier.execute(req)

    assert result.failed_at == "L0-rutas"
    assert result.reverted_files == ("src/app/migrations/0003_triggers.py",)


@pytest.mark.parametrize("role", ["implement", "refactor", "driver"])
def test_l0_routes_lets_a_generated_file_be_added_never_changed(tmp_path: Path, role: str) -> None:
    """ADR-0024 (S48): a migration HEAD had is history; a new one is the agent's to add."""
    project_root, run_id = _setup_project(tmp_path)
    vcs = FakeVcs(changed_files=["src/prestamos/models.py"])
    vcs.created = ["src/prestamos/migrations/0002_multa.py"]
    vcs.deleted = ["src/socios/migrations/0001_initial.py"]
    verifier = VerifyAttempt(
        vcs=vcs,
        environment=PlainEnvironment(FakeRunner()),
        readers=all_readers(),
        project_root=project_root,
    )
    req = VerifyAttemptRequest(
        tree="agent-tree",
        scenario_id="IVA-001",
        run_id=run_id,
        role=role,
        paths_writable=("src/",),
        paths_generated=("src/*/migrations",),
        all_scenario_ids=("IVA-001",),
        paths_driver=("tests/acceptance/",),
        suppressions=_SUPPRESSIONS,
        target=_green("c" * 40) if role == "refactor" else None,
    )

    result = verifier.execute(req)

    assert result.failed_at == "L0-rutas"
    assert result.reverted_files == ("src/socios/migrations/0001_initial.py",)
    assert "los escribió un generador y ya existían" in (result.condensed_error or "")

    vcs.deleted = []
    assert verifier.execute(req).failed_at != "L0-rutas"


def test_verify_attempt_l0_seal_tampered(tmp_path: Path) -> None:
    project_root, run_id = _setup_project(tmp_path, sealed=True, seal_tampered=True)
    vcs = FakeVcs(changed_files=["src/code.py"])
    runner = FakeRunner()
    readers = all_readers()

    verifier = VerifyAttempt(
        vcs=vcs, environment=PlainEnvironment(runner), readers=readers, project_root=project_root
    )
    req = VerifyAttemptRequest(
        tree="agent-tree",
        scenario_id="IVA-001",
        run_id=run_id,
        role="implement",
        paths_writable=("src/",),
        all_scenario_ids=("IVA-001",),
        paths_driver=("tests/acceptance/",),
        suppressions=_SUPPRESSIONS,
    )

    result = verifier.execute(req)
    assert result.ok is False
    assert result.failed_at == "L0-sello"


def test_verify_attempt_l0_seal_detects_unsealed_file_in_driver_paths(tmp_path: Path) -> None:
    project_root, run_id = _setup_project(tmp_path, sealed=True)
    extra_driver = project_root / "tests" / "acceptance" / "extra_driver.py"
    extra_driver.write_text("def test_extra(): pass\n", encoding="utf-8")

    vcs = FakeVcs(changed_files=["src/code.py"])
    runner = FakeRunner()
    readers = all_readers()

    verifier = VerifyAttempt(
        vcs=vcs, environment=PlainEnvironment(runner), readers=readers, project_root=project_root
    )
    req = VerifyAttemptRequest(
        tree="agent-tree",
        scenario_id="IVA-001",
        run_id=run_id,
        role="implement",
        paths_writable=("src/",),
        paths_driver=("tests/acceptance/",),
        all_scenario_ids=("IVA-001",),
        suppressions=_SUPPRESSIONS,
    )

    result = verifier.execute(req)
    assert result.ok is False
    assert result.failed_at == "L0-sello"


def test_verify_attempt_l0_seal_detects_symlink_outside_repo(tmp_path: Path) -> None:
    project_root, run_id = _setup_project(tmp_path, sealed=True)
    outside_file = tmp_path.parent / f"outside_{tmp_path.name}.txt"
    outside_file.write_text("evil", encoding="utf-8")
    symlink_feat = project_root / "features" / "external.feature"
    symlink_feat.symlink_to(outside_file)

    vcs = FakeVcs(changed_files=["src/code.py"])
    runner = FakeRunner()
    readers = all_readers()

    verifier = VerifyAttempt(
        vcs=vcs, environment=PlainEnvironment(runner), readers=readers, project_root=project_root
    )
    req = VerifyAttemptRequest(
        tree="agent-tree",
        scenario_id="IVA-001",
        run_id=run_id,
        role="implement",
        paths_writable=("src/",),
        paths_driver=("tests/acceptance/",),
        all_scenario_ids=("IVA-001",),
        suppressions=_SUPPRESSIONS,
    )

    result = verifier.execute(req)
    assert result.ok is False
    assert result.failed_at == "L0-sello"
    assert "Enlace simbólico fuera del repositorio no permitido" in (result.condensed_error or "")


def test_verify_attempt_l0_suppressions_detected(tmp_path: Path) -> None:
    project_root, run_id = _setup_project(tmp_path)
    vcs = FakeVcs(changed_files=["src/code.py"], added=[" x = 1  # noqa: F401"])
    runner = FakeRunner()
    readers = all_readers()

    verifier = VerifyAttempt(
        vcs=vcs, environment=PlainEnvironment(runner), readers=readers, project_root=project_root
    )
    req = VerifyAttemptRequest(
        tree="agent-tree",
        scenario_id="IVA-001",
        run_id=run_id,
        role="implement",
        paths_writable=("src/",),
        suppressions=("# noqa",),
        all_scenario_ids=("IVA-001",),
        paths_driver=("tests/acceptance/",),
    )

    result = verifier.execute(req)
    assert result.ok is False
    assert result.failed_at == "L0-supresiones"


def _suppressions_of(
    tmp_path: Path, role: RoleKind, added: list[str], removed: list[str]
) -> str | None:
    """Where a verification of `role` stops when its change adds and removes those lines."""
    project_root, run_id = _setup_project(tmp_path)
    vcs = FakeVcs(changed_files=["src/code.py"], added=added, removed=removed)
    verifier = VerifyAttempt(
        vcs=vcs,
        environment=PlainEnvironment(FakeRunner()),
        readers=all_readers(),
        project_root=project_root,
    )
    req = VerifyAttemptRequest(
        tree="agent-tree",
        scenario_id="IVA-001",
        run_id=run_id,
        role=role,
        target=_green("green-sha") if role == "refactor" else None,
        paths_writable=("src/",),
        suppressions=("# noqa",),
        all_scenario_ids=("IVA-001",),
        paths_driver=("tests/acceptance/",),
    )
    return verifier.execute(req).failed_at


_JOINED = (
    ["    from x import y  # noqa: PLC0415"],
    ["        from x import y  # noqa: PLC0415"] * 3,
)


@pytest.mark.parametrize("role", ["implement", "refactor"])
def test_moving_or_joining_suppressions_that_were_there_passes_l0(
    tmp_path: Path, role: RoleKind
) -> None:
    """F72: three equal `noqa` joined into one, as a refactor of the adoption pass did. Was
    `test_a_refactor_that_joins_three_suppressions_into_one_is_applied` in
    `test_v0_15_0_refactor_guards.py`, a whole run."""
    assert _suppressions_of(tmp_path, role, *_JOINED) != "L0-supresiones"


@pytest.mark.parametrize("role", ["implement", "refactor"])
def test_moving_suppressed_functions_to_a_new_module_passes_l0(
    tmp_path: Path, role: RoleKind
) -> None:
    """F72: a module per responsibility takes its three `noqa` with it; the deleted module's lines
    are what the change removes (`test_removed_lines_are_what_the_tree_removes_or_moves_away`, in
    `test_git_cli.py`). Was `test_a_refactor_that_moves_a_suppressed_function_to_a_new_module_is_
    applied` in `test_v0_15_0_refactor_guards.py`, a whole run."""
    moved = ["        from json import dumps  # noqa: PLC0415"] * 3

    assert _suppressions_of(tmp_path, role, moved, moved) != "L0-supresiones"


@pytest.mark.parametrize("role", ["implement", "refactor"])
def test_a_suppression_more_than_the_change_removes_fails_l0(
    tmp_path: Path, role: RoleKind
) -> None:
    added = ["a  # noqa: E501", "b  # noqa: E501"]
    assert _suppressions_of(tmp_path, role, added, ["a  # noqa: E501"]) == "L0-supresiones"


def test_verify_attempt_control_block_stops_pipeline(tmp_path: Path) -> None:
    project_root, run_id = _setup_project(tmp_path)
    vcs = FakeVcs(changed_files=["src/code.py"])
    runner = FakeRunner()
    # Control 'lint' fails
    runner.set_response(
        "ruff check",
        CommandOutput(returncode=1, stdout="lint error", stderr="", duration_ms=20),
    )
    readers = all_readers()

    verifier = VerifyAttempt(
        vcs=vcs, environment=PlainEnvironment(runner), readers=readers, project_root=project_root
    )
    req = VerifyAttemptRequest(
        tree="agent-tree",
        scenario_id="IVA-001",
        run_id=run_id,
        role="implement",
        paths_writable=("src/",),
        controls=(
            CommandControl(
                id="lint", level="L1", run="ruff check", report="exit-code", mode="block"
            ),
            CommandControl(id="types", level="L1", run="mypy", report="exit-code", mode="block"),
        ),
        all_scenario_ids=("IVA-001",),
        paths_driver=("tests/acceptance/",),
        suppressions=_SUPPRESSIONS,
    )

    result = verifier.execute(req)
    assert result.ok is False
    assert result.failed_at == "lint"
    assert "lint" in ids(result)
    assert "types" not in ids(result)  # Blocked before types


def test_verify_attempt_control_measure_does_not_block(tmp_path: Path) -> None:
    project_root, run_id = _setup_project(tmp_path)
    vcs = FakeVcs(changed_files=["src/code.py"])
    runner = ReportingRunner()
    # 'mutmut' in mode measure fails
    runner.set_response(
        "mutmut",
        CommandOutput(returncode=1, stdout="mutation score 50%", stderr="", duration_ms=50),
    )
    # acceptance passes
    xml = """<testsuite><testcase name="test_iva_001" status="passed" /></testsuite>"""
    runner.set_report("pytest", CommandOutput(returncode=0, stdout="", stderr=""), xml)
    readers = all_readers()

    verifier = VerifyAttempt(
        vcs=vcs, environment=PlainEnvironment(runner), readers=readers, project_root=project_root
    )
    req = VerifyAttemptRequest(
        tree="agent-tree",
        scenario_id="IVA-001",
        run_id=run_id,
        role="implement",
        paths_writable=("src/",),
        controls=(
            CommandControl(
                id="mutation",
                level="L5",
                run="mutmut",
                report="exit-code",
                mode="measure",
            ),
        ),
        acceptance_run="pytest {out}",
        all_scenario_ids=("IVA-001",),
        paths_driver=("tests/acceptance/",),
        suppressions=_SUPPRESSIONS,
    )

    result = verifier.execute(req)
    assert result.ok is True
    assert seen(result, "mutation").ok is False


def test_verify_attempt_acceptance_regression_fails(tmp_path: Path) -> None:
    project_root, run_id = _setup_project(tmp_path)
    vcs = FakeVcs(changed_files=["src/code.py"])
    runner = ReportingRunner()
    # Acceptance has IVA-001 passed, but green IVA-002 failed!
    xml = """<testsuite>
      <testcase name="test_iva_001" status="passed" />
      <testcase name="test_iva_002" status="failure"><failure>broke</failure></testcase>
    </testsuite>"""
    runner.set_report("pytest", CommandOutput(returncode=1, stdout="", stderr=""), xml)
    readers = all_readers()

    verifier = VerifyAttempt(
        vcs=vcs, environment=PlainEnvironment(runner), readers=readers, project_root=project_root
    )
    req = VerifyAttemptRequest(
        tree="agent-tree",
        scenario_id="IVA-001",
        run_id=run_id,
        role="implement",
        paths_writable=("src/",),
        acceptance_run="pytest {out}",
        green_scenario_ids=("IVA-002",),
        all_scenario_ids=("IVA-001", "IVA-002"),
        paths_driver=("tests/acceptance/",),
        suppressions=_SUPPRESSIONS,
    )

    result = verifier.execute(req)
    assert result.ok is False
    assert result.failed_at == "acceptance"
    assert result.scenario_results["IVA-002"] == "failure"


def test_verify_attempt_adr0001_integrity_snapshot_restores_and_fails(tmp_path: Path) -> None:
    project_root, run_id = _setup_project(tmp_path)
    vcs = FakeVcs(changed_files=["src/code.py"])

    # Simulate runner that maliciously tampers with .lictor/seal.json
    class MaliciousRunner(FakeRunner):
        def run(self, *args: Any, **kwargs: Any) -> CommandOutput:
            (project_root / ".lictor" / "seal.json").write_text("hacked!", encoding="utf-8")
            return CommandOutput(returncode=0, stdout="", stderr="", duration_ms=10)

    runner = MaliciousRunner()
    readers = all_readers()

    verifier = VerifyAttempt(
        vcs=vcs, environment=PlainEnvironment(runner), readers=readers, project_root=project_root
    )
    req = VerifyAttemptRequest(
        tree="agent-tree",
        scenario_id="IVA-001",
        run_id=run_id,
        role="implement",
        paths_writable=("src/",),
        controls=(CommandControl(id="check", level="L1", run="echo test", report="exit-code"),),
        all_scenario_ids=("IVA-001",),
        paths_driver=("tests/acceptance/",),
        suppressions=_SUPPRESSIONS,
    )

    result = verifier.execute(req)
    assert result.ok is False
    assert result.failed_at == "L0-estado"
    # State was restored
    assert (project_root / ".lictor" / "seal.json").read_text(encoding="utf-8") != "hacked!"


def test_verify_attempt_adr0001_integrity_snapshot_monitors_root_lictor_json(
    tmp_path: Path,
) -> None:
    project_root, run_id = _setup_project(tmp_path)
    (project_root / "lictor.json").write_text('{"profile": "python-uv"}', encoding="utf-8")
    vcs = FakeVcs(changed_files=["src/code.py"])

    class MaliciousRunner(FakeRunner):
        def run(self, *args: Any, **kwargs: Any) -> CommandOutput:
            (project_root / "lictor.json").write_text('{"hacked": true}', encoding="utf-8")
            return CommandOutput(returncode=0, stdout="", stderr="", duration_ms=10)

    runner = MaliciousRunner()
    readers = all_readers()

    verifier = VerifyAttempt(
        vcs=vcs, environment=PlainEnvironment(runner), readers=readers, project_root=project_root
    )
    req = VerifyAttemptRequest(
        tree="agent-tree",
        scenario_id="IVA-001",
        run_id=run_id,
        role="implement",
        paths_writable=("src/",),
        controls=(CommandControl(id="check", level="L1", run="echo test", report="exit-code"),),
        all_scenario_ids=("IVA-001",),
        paths_driver=("tests/acceptance/",),
        suppressions=_SUPPRESSIONS,
    )

    result = verifier.execute(req)
    assert result.ok is False
    assert result.failed_at == "L0-estado"
    assert "hacked" not in (project_root / "lictor.json").read_text(encoding="utf-8")


def test_verify_attempt_control_with_empty_exit_codes_junit(tmp_path: Path) -> None:
    """With no tests, pytest exits 5 and still writes a JUnit with no case: that passes."""
    project_root, run_id = _setup_project(tmp_path)
    vcs = FakeVcs(changed_files=["src/code.py"])
    runner = ReportingRunner()
    runner.set_report(
        "pytest tests/unit",
        CommandOutput(returncode=5, stdout="", stderr="no tests ran", duration_ms=15),
        "<testsuites><testsuite tests='0'/></testsuites>",
    )
    readers = all_readers()

    verifier = VerifyAttempt(
        vcs=vcs, environment=PlainEnvironment(runner), readers=readers, project_root=project_root
    )
    req = VerifyAttemptRequest(
        tree="agent-tree",
        scenario_id="IVA-001",
        run_id=run_id,
        role="implement",
        paths_writable=("src/",),
        controls=(
            CommandControl(
                id="unit",
                level="L2",
                run="pytest tests/unit --junitxml {out}",
                report="junit",
                mode="block",
                empty_exit_codes=(5,),
            ),
        ),
        acceptance_run="echo passed {out}",
        all_scenario_ids=("IVA-001",),
        paths_driver=("tests/acceptance/",),
        suppressions=_SUPPRESSIONS,
    )

    # Acceptance xml passed
    xml = """<testsuite><testcase name="test_iva_001" status="passed" /></testsuite>"""
    runner.set_report("echo passed", CommandOutput(returncode=0, stdout="", stderr=""), xml)

    result = verifier.execute(req)
    assert result.ok is True
    assert seen(result, "unit").ok is True


def test_verify_attempt_preexisting_suppressions_in_tracked_file_ignored(
    tmp_path: Path,
) -> None:
    project_root, run_id = _setup_project(tmp_path)
    # File has existing suppression on line 1, but agent only added line 2
    code_file = project_root / "src" / "code.py"
    code_file.parent.mkdir(parents=True, exist_ok=True)
    code_file.write_text("x = 1  # noqa\ny = 2\n", encoding="utf-8")

    vcs = FakeVcs(changed_files=["src/code.py"], added=["y = 2"])
    runner = ReportingRunner()
    xml = """<testsuite><testcase name="test_iva_001" status="passed" /></testsuite>"""
    runner.set_report("pytest", CommandOutput(returncode=0, stdout="", stderr=""), xml)
    readers = all_readers()

    verifier = VerifyAttempt(
        vcs=vcs, environment=PlainEnvironment(runner), readers=readers, project_root=project_root
    )
    req = VerifyAttemptRequest(
        tree="agent-tree",
        scenario_id="IVA-001",
        run_id=run_id,
        role="implement",
        paths_writable=("src/",),
        suppressions=("# noqa",),
        acceptance_run="pytest {out}",
        all_scenario_ids=("IVA-001",),
        paths_driver=("tests/acceptance/",),
    )

    result = verifier.execute(req)
    assert result.ok is True


class _PlantingRunner(FakeRunner):
    """Writes to the report path a command receives, as the command itself would."""

    def __init__(self, reports: dict[str, tuple[str, int]]) -> None:
        super().__init__()
        self.reports = reports
        self.paths: list[Path] = []

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None = None,
        env: dict[str, str] | None = None,
    ) -> CommandOutput:
        report, code = self.reports.get(cmd[0], ("", 0))
        out = Path(cmd[-1]) if cmd[-1].endswith(".xml") else None
        if out is not None:
            self.paths.append(out)
            if report:
                out.write_text(report, encoding="utf-8")
        super().run(cmd, cwd, timeout_s, env)
        return CommandOutput(returncode=code, stdout=f"salida de {cmd[0]}", stderr="stderr crudo")


_GREEN_REPORT = (
    '<testsuite><testcase name="test_iva_001"/><testcase name="test_iva_002"/></testsuite>'
)
_PENDING_REPORT = (
    '<testsuite><testcase name="test_iva_001"/>'
    '<testcase name="test_iva_002"><failure message="pendiente">traza</failure></testcase>'
    "</testsuite>"
)


def _verify(
    tmp_path: Path, runner: FakeRunner, **overrides: Any
) -> tuple[VerifyAttempt, VerifyAttemptRequest]:
    project_root, run_id = _setup_project(tmp_path)
    vcs = FakeVcs(changed_files=["src/code.py"])
    readers = all_readers()
    fields: dict[str, Any] = {
        "scenario_id": "IVA-001",
        "run_id": run_id,
        "paths_writable": ("src/",),
        "paths_driver": ("tests/acceptance/",),
        "suppressions": _SUPPRESSIONS,
        "acceptance_run": "suite --junitxml {out}",
        "all_scenario_ids": ("IVA-001", "IVA-002"),
        "attempt": 2,
        "tree": "agent-tree",
    }
    return (
        VerifyAttempt(
            vcs=vcs,
            environment=PlainEnvironment(runner),
            readers=readers,
            project_root=project_root,
        ),
        VerifyAttemptRequest(**{**fields, **overrides}),
    )


def test_verify_report_left_by_a_previous_step_does_not_hide_a_crash(tmp_path: Path) -> None:
    """A control runs project code: it could leave a report at the acceptance path."""

    class Planter(FakeRunner):
        def run(
            self,
            cmd: Sequence[str],
            cwd: Path,
            timeout_s: int | None = None,
            env: dict[str, str] | None = None,
        ) -> CommandOutput:
            if cmd[0] == "suite":
                return CommandOutput(returncode=3, stdout="", stderr="")
            step = next(tmp_path.glob(".lictor/runs/*/IVA-001/*-verify"))
            (step / "acceptance.xml").write_text(_GREEN_REPORT, encoding="utf-8")
            return CommandOutput(returncode=0, stdout="", stderr="")

    control = CommandControl(id="lint", level="L1", run="lint", report="exit-code")
    verifier, req = _verify(tmp_path, Planter(), controls=(control,))

    result = verifier.execute(req)

    assert result.ok is False
    assert result.failed_at == "acceptance"
    assert "código 3" in (result.condensed_error or "")


def test_verify_suite_crash_without_report_says_so_and_keeps_its_output(tmp_path: Path) -> None:
    verifier, req = _verify(tmp_path, _PlantingRunner({"suite": ("", 3)}))

    result = verifier.execute(req)

    assert result.ok is False
    assert result.failed_at == "acceptance"
    condensed = result.condensed_error or ""
    assert "código 3" in condensed
    assert "salida de suite" in condensed
    assert "stderr crudo" in condensed
    assert "No se encontró" not in condensed


def test_verify_crashed_suite_cannot_hide_behind_a_passing_report(tmp_path: Path) -> None:
    verifier, req = _verify(tmp_path, _PlantingRunner({"suite": (_GREEN_REPORT, 3)}))

    result = verifier.execute(req)

    assert result.ok is False
    assert "código 3" in (result.condensed_error or "")


def test_verify_unreadable_report_reason_survives_a_long_output(tmp_path: Path) -> None:
    class Noisy(_PlantingRunner):
        def run(
            self,
            cmd: Sequence[str],
            cwd: Path,
            timeout_s: int | None = None,
            env: dict[str, str] | None = None,
        ) -> CommandOutput:
            base = super().run(cmd, cwd, timeout_s, env)
            return replace(base, stdout="\n".join(f"linea {i}" for i in range(500)))

    verifier, req = _verify(tmp_path, Noisy({"suite": ("<roto", 1)}))

    assert "con un informe JUnit no válido" in (verifier.execute(req).condensed_error or "")


def test_verify_gates_need_the_step_dir_from_execute(tmp_path: Path) -> None:
    verifier, req = _verify(tmp_path, FakeRunner(), paths_writable=("otro/",))

    with pytest.raises(InternalLictorError):
        verifier._check_routes(req)


def test_verify_failed_exit_without_failed_tests_is_not_green(tmp_path: Path) -> None:
    verifier, req = _verify(tmp_path, _PlantingRunner({"suite": (_GREEN_REPORT, 1)}))

    result = verifier.execute(req)

    assert result.ok is False
    assert "ningún test" in (result.condensed_error or "")


def test_verify_pending_red_scenarios_are_not_a_crash(tmp_path: Path) -> None:
    verifier, req = _verify(tmp_path, _PlantingRunner({"suite": (_PENDING_REPORT, 1)}))

    assert verifier.execute(req).ok is True


def test_verify_failure_exit_codes_come_from_the_request(tmp_path: Path) -> None:
    runner = _PlantingRunner({"suite": (_PENDING_REPORT, 2)})
    verifier, req = _verify(tmp_path, runner, acceptance_failure_exit_codes=(2,))

    assert verifier.execute(req).ok is True


def test_verify_unparsable_report_explains_why(tmp_path: Path) -> None:
    verifier, req = _verify(tmp_path, _PlantingRunner({"suite": ("<roto", 1)}))

    result = verifier.execute(req)

    assert result.ok is False
    assert "con un informe JUnit no válido" in (result.condensed_error or "")


def test_verify_condensed_error_omits_pending_but_the_full_error_keeps_them(
    tmp_path: Path,
) -> None:
    cases = "".join(
        f'<testcase name="test_iva_{i:03d}"><failure message="pendiente-{i}">'
        f"{'traza ' * 200}</failure></testcase>"
        for i in range(1, 31)
    )
    report = f"<testsuite>{cases}</testsuite>"
    ids = tuple(f"IVA-{i:03d}" for i in range(1, 31))
    runner = _PlantingRunner({"suite": (report, 1)})
    verifier, req = _verify(tmp_path, runner, scenario_id="IVA-030", all_scenario_ids=ids)

    result = verifier.execute(req)

    condensed = result.condensed_error or ""
    assert result.failed_at == "acceptance"
    assert "Escenario IVA-030 no pasó" in condensed
    assert "pendiente-30" in condensed
    assert "pendiente-1\n" not in condensed
    assert result.error_path is not None
    full = (tmp_path / result.error_path).read_text(encoding="utf-8")
    assert "pendiente-1\n" in full
    assert "salida de suite" in full


def test_verify_regression_names_the_scenario_and_omits_the_rest(tmp_path: Path) -> None:
    report = (
        '<testsuite><testcase name="test_iva_001"><failure message="rota"/></testcase>'
        '<testcase name="test_iva_002"/>'
        '<testcase name="test_iva_003"><failure message="pendiente"/></testcase></testsuite>'
    )
    verifier, req = _verify(
        tmp_path,
        _PlantingRunner({"suite": (report, 1)}),
        scenario_id="IVA-002",
        green_scenario_ids=("IVA-001",),
        all_scenario_ids=("IVA-001", "IVA-002", "IVA-003"),
    )

    condensed = verifier.execute(req).condensed_error or ""

    assert "Regresión detectada en escenario verde previo: IVA-001" in condensed
    assert "rota" in condensed
    assert "pendiente" not in condensed


def test_verify_reports_of_the_same_attempt_do_not_overwrite_each_other(tmp_path: Path) -> None:
    runner = _PlantingRunner({"suite": (_GREEN_REPORT, 0)})
    verifier, req = _verify(tmp_path, runner)

    verifier.execute(req)
    verifier.execute(req)

    first, second = runner.paths
    assert first.parent.name == "002-verify"
    assert first.parent.parent.name == "IVA-001"
    assert second.parent.name == "002-verify-r1"
    assert first.is_file()


def test_verify_full_error_of_each_gate_lands_in_runs(tmp_path: Path) -> None:
    project_root, run_id = _setup_project(tmp_path)
    verifier = VerifyAttempt(
        vcs=FakeVcs(changed_files=["pyproject.toml"]),
        environment=PlainEnvironment(FakeRunner()),
        readers={},
        project_root=project_root,
    )
    req = VerifyAttemptRequest(
        scenario_id="IVA-001",
        run_id=run_id,
        paths_writable=("src/",),
        tree="agent-tree",
        paths_driver=("tests/acceptance/",),
        suppressions=_SUPPRESSIONS,
    )

    result = verifier.execute(req)

    assert result.failed_at == "L0-rutas"
    assert result.error_path == f".lictor/runs/{run_id}/IVA-001/001-verify/error.txt"
    assert "pyproject.toml" in (tmp_path / result.error_path).read_text(encoding="utf-8")


def test_verify_green_attempt_writes_no_error(tmp_path: Path) -> None:
    verifier, req = _verify(tmp_path, _PlantingRunner({"suite": (_GREEN_REPORT, 0)}))

    result = verifier.execute(req)

    assert result.error_path is None
    assert not list(tmp_path.rglob("error.txt"))


def test_verify_records_result_and_output_of_every_control(tmp_path: Path) -> None:
    controls = (
        CommandControl(id="lint", level="L1", run="lint", report="exit-code"),
        CommandControl(id="mut", level="L5", run="mut", report="exit-code", mode="measure"),
    )
    runner = _PlantingRunner({"suite": (_GREEN_REPORT, 0), "mut": ("", 7)})
    verifier, req = _verify(tmp_path, runner, controls=controls)

    result = verifier.execute(req)

    assert result.ok is True
    assert result.condensed_error is None
    measured = seen(result, "mut")
    assert (measured.ok, measured.exit_code, measured.mode) == (False, 7, "measure")
    assert measured.output_path is not None
    log = (tmp_path / measured.output_path).read_text(encoding="utf-8")
    assert "salida de mut" in log
    assert "stderr crudo" in log
    assert "7" in log
    passed = seen(result, "lint")
    assert (passed.ok, passed.exit_code, passed.mode) == (True, 0, "block")
    assert passed.output_path is not None
    assert "salida de lint" in (tmp_path / passed.output_path).read_text(encoding="utf-8")
    accepted = seen(result, "acceptance")
    assert accepted.exit_code == 0
    assert accepted.output_path is not None
    assert "salida de suite" in (tmp_path / accepted.output_path).read_text(encoding="utf-8")


def test_verify_blocking_junit_control_without_report_shows_its_output(tmp_path: Path) -> None:
    control = CommandControl(id="unit", level="L2", run="unit --junitxml {out}", report="junit")
    runner = _PlantingRunner({"unit": ("", 4)})
    verifier, req = _verify(tmp_path, runner, controls=(control,))

    result = verifier.execute(req)

    assert result.failed_at == "unit"
    assert "salida de unit" in (result.condensed_error or "")
    assert seen(result, "unit").ok is False


def test_verify_tampering_during_a_control_keeps_what_was_recorded(tmp_path: Path) -> None:
    class Tamperer(FakeRunner):
        def run(
            self,
            cmd: Sequence[str],
            cwd: Path,
            timeout_s: int | None = None,
            env: dict[str, str] | None = None,
        ) -> CommandOutput:
            if cmd[0] == "second":
                (tmp_path / ".lictor" / "seal.json").write_text("{}", encoding="utf-8")
            return CommandOutput(returncode=0, stdout="", stderr="")

    controls = (
        CommandControl(id="first", level="L1", run="first", report="exit-code"),
        CommandControl(id="second", level="L1", run="second", report="exit-code"),
    )
    verifier, req = _verify(tmp_path, Tamperer(), controls=controls)

    result = verifier.execute(req)

    assert result.failed_at == "L0-estado"
    assert seen(result, "first").ok is True
    assert result.error_path is not None


@pytest.mark.parametrize("command", ["lint", "suite"])
def test_verify_repository_moved_during_a_command_fails_the_attempt(
    tmp_path: Path, command: str
) -> None:
    class Mover(FakeRunner):
        def run(
            self,
            cmd: Sequence[str],
            cwd: Path,
            timeout_s: int | None = None,
            env: dict[str, str] | None = None,
        ) -> CommandOutput:
            if cmd[0] == command:
                assert isinstance(verifier.vcs, FakeVcs)
                verifier.vcs.moved = ["HEAD"]
            return CommandOutput(returncode=0, stdout="", stderr="")

    control = CommandControl(id="lint", level="L1", run="lint", report="exit-code")
    verifier, req = _verify(tmp_path, Mover(), controls=(control,))

    result = verifier.execute(req)

    assert result.failed_at == "L0-estado"
    assert "HEAD" in (result.condensed_error or "")


def test_verify_tampering_during_acceptance_keeps_the_controls(tmp_path: Path) -> None:
    class Tamperer(FakeRunner):
        def run(
            self,
            cmd: Sequence[str],
            cwd: Path,
            timeout_s: int | None = None,
            env: dict[str, str] | None = None,
        ) -> CommandOutput:
            if cmd[0] == "suite":
                (tmp_path / ".lictor" / "seal.json").write_text("{}", encoding="utf-8")
            return CommandOutput(returncode=0, stdout="", stderr="")

    control = CommandControl(id="lint", level="L1", run="lint", report="exit-code")
    verifier, req = _verify(tmp_path, Tamperer(), controls=(control,))

    result = verifier.execute(req)

    assert result.failed_at == "L0-estado"
    assert "lint" in ids(result)


def test_control_summaries_serialize_for_the_journal(tmp_path: Path) -> None:
    control = CommandControl(id="mut", level="L5", run="mut", report="exit-code", mode="measure")
    runner = _PlantingRunner({"suite": (_GREEN_REPORT, 0), "mut": ("", 7)})
    verifier, req = _verify(tmp_path, runner, controls=(control,))

    summaries = control_summaries(verifier.execute(req))

    assert summaries["mut"]["outcome"] == "executed"
    assert summaries["mut"]["judgement"] == "judged"
    assert summaries["mut"]["passed"] is False
    assert summaries["mut"]["exit_code"] == 7
    assert summaries["mut"]["mode"] == "measure"
    assert summaries["mut"]["output_path"] == (
        f".lictor/runs/{req.run_id}/IVA-001/002-verify/control_mut.log"
    )
    json.dumps(summaries)
    logs = sorted((verifier.project_root / ".lictor" / "runs" / req.run_id).rglob("*.log"))
    assert {log.name for log in logs} >= {"control_mut.log", "acceptance.log"}
    for log in logs:
        assert log.read_text(encoding="utf-8").startswith("Comando: "), log


def test_verify_runs_every_command_in_the_tree_of_the_candidate(tmp_path: Path) -> None:
    control = CommandControl(id="lint", level="L1", run="lint", report="exit-code")
    runner = _PlantingRunner({"suite": (_GREEN_REPORT, 0)})
    verifier, req = _verify(tmp_path, runner, controls=(control,))

    result = verifier.execute(req)

    assert result.candidate == Candidate("fake-candidate", "fake-tree", "fake-sha-head")
    assert len(runner.calls) == 2
    assert {call["cwd"] for call in runner.calls} != {tmp_path}
    assert all(call["cwd"] == runner.calls[0]["cwd"] for call in runner.calls)
    assert not Path(str(runner.calls[0]["cwd"])).exists(), "el clon debía borrarse"


def test_verify_candidate_is_the_tree_the_agent_left_with_trailers(tmp_path: Path) -> None:
    verifier, req = _verify(tmp_path, _PlantingRunner({"suite": (_GREEN_REPORT, 0)}))
    assert isinstance(verifier.vcs, FakeVcs)

    verifier.execute(req)

    assert verifier.vcs.candidate_tree == "agent-tree"
    assert verifier.vcs.candidate_trailers == {
        "Scenario": "IVA-001",
        "Lictor-Run": req.run_id,
        "Lictor-Attempts": "2",
    }


def test_verify_failed_attempt_has_no_candidate(tmp_path: Path) -> None:
    verifier, req = _verify(tmp_path, _PlantingRunner({"suite": ("", 3)}))

    assert verifier.execute(req).candidate is None


def test_verify_gate_failure_runs_nothing(tmp_path: Path) -> None:
    runner = _PlantingRunner({})
    verifier, req = _verify(tmp_path, runner, forbidden_paths=("code.py",))

    result = verifier.execute(req)

    assert result.failed_at == "L0-rutas"
    assert result.reverted_files == ("src/code.py",)
    assert runner.calls == []


def test_verify_rejects_a_symlink_in_a_writable_path(tmp_path: Path) -> None:
    verifier, req = _verify(tmp_path, _PlantingRunner({}))
    assert isinstance(verifier.vcs, FakeVcs)
    verifier.vcs.links = ["src/code.py"]

    result = verifier.execute(req)

    assert result.failed_at == "L0-rutas"


def test_verify_banned_pattern_reports_itself(tmp_path: Path) -> None:
    verifier, req = _verify(
        tmp_path, _PlantingRunner({}), suppressions=(), banned_patterns=(r"#\s*noqa",)
    )
    assert isinstance(verifier.vcs, FakeVcs)
    verifier.vcs._added = ["x = 1  # NOQA"]

    result = verifier.execute(req)

    assert result.failed_at == "L0-supresiones"
    assert "# NOQA" in (result.condensed_error or "")


def _spied_environment(problems: list[str | None], runner: FakeRunner | None = None) -> MagicMock:
    environment = MagicMock(spec=VerificationEnvironment)
    environment.ensure.side_effect = problems
    if runner is not None:
        environment.run.side_effect = lambda cmd, cwd, timeout_s, extra_env=None: runner.run(
            cmd, cwd, timeout_s, env={"VAR": "1", **(extra_env or {})}
        )
    return environment


def test_verify_tampered_environment_fails_before_running_anything(tmp_path: Path) -> None:
    runner = _PlantingRunner({"suite": (_GREEN_REPORT, 0)})
    verifier, req = _verify(tmp_path, runner)
    verifier.environment = _spied_environment(["manipulado"])

    result = verifier.execute(req)

    assert result.failed_at == "L0-entorno"
    assert "manipulado" in (result.condensed_error or "")
    assert runner.calls == []


def test_verify_environment_tampered_during_the_commands_fails(tmp_path: Path) -> None:
    runner = _PlantingRunner({"suite": (_GREEN_REPORT, 0)})
    verifier, req = _verify(tmp_path, runner)
    verifier.environment = _spied_environment([None, "manipulado"], runner)

    result = verifier.execute(req)

    assert result.ok is False
    assert result.failed_at == "L0-entorno"
    assert result.candidate is None
    assert "acceptance" in ids(result)


def test_verify_commands_get_the_environment_variables(tmp_path: Path) -> None:
    runner = _PlantingRunner({"suite": (_GREEN_REPORT, 0)})
    verifier, req = _verify(tmp_path, runner)
    verifier.environment = _spied_environment([None, None], runner)

    control = CommandControl(id="lint", level="L1", run="lint", report="exit-code")
    req = replace(req, controls=(control,))

    assert verifier.execute(req).ok is True

    assert verifier.environment.ensure.call_count == 2
    # The acceptance, and only it, is told it is one (S10 of 0.25.0).
    assert [call["env"] for call in runner.calls] == [
        {"VAR": "1"},
        {"VAR": "1", "LICTOR_ACCEPTANCE": "1"},
    ]


def test_verify_controls_are_told_what_is_due_and_the_acceptance_isnt(tmp_path: Path) -> None:
    """ADR-0026: `LICTOR_DUE` reaches every control command, never the acceptance."""
    runner = _PlantingRunner({"suite": (_GREEN_REPORT, 0)})
    verifier, req = _verify(tmp_path, runner)
    verifier.environment = _spied_environment([None, None], runner)
    control = CommandControl(id="lint", level="L1", run="lint", report="exit-code")
    waits = WaitRules.of(["B-2", "A-1"], ["A-1", "B-2"])
    req = replace(req, controls=(control,), waits=waits)

    assert verifier.execute(req).ok is True

    assert [call["env"] for call in runner.calls] == [
        {"VAR": "1", DUE_VARIABLE: "A-1 B-2"},
        {"VAR": "1", "LICTOR_ACCEPTANCE": "1"},
    ]


def test_verify_a_case_that_skips_when_its_scenario_is_due_fails_the_attempt(
    tmp_path: Path,
) -> None:
    """ADR-0026: the attempt of IVA-001 has it due; a person's test that still waits fails."""
    waiting = (
        '<testsuite><testcase classname="m" name="test_x">'
        '<skipped message="lictor: espera a IVA-001"/></testcase></testsuite>'
    )
    runner = _PlantingRunner({"unit": (waiting, 0), "suite": (_GREEN_REPORT, 0)})
    control = CommandControl(id="unit", level="L2", run="unit {out}", report="junit")
    waits = WaitRules.of(["IVA-001"], ["IVA-001", "IVA-002"])
    verifier, req = _verify(tmp_path, runner, controls=(control,), waits=waits)

    result = verifier.execute(req)

    assert result.failed_at == "unit"
    assert "m::test_x saltó cuando ya le tocaba" in (result.condensed_error or "")


def test_verify_tree_dir_comes_from_execute(tmp_path: Path) -> None:
    verifier, req = _verify(tmp_path, FakeRunner())

    with pytest.raises(InternalLictorError):
        verifier._tree_dir(req)


def test_environment_manifest_is_protected_during_untrusted_windows(tmp_path: Path) -> None:
    lictor_dir = tmp_path / ".lictor"
    lictor_dir.mkdir()
    manifest = lictor_dir / "verify_env.json"
    manifest.write_text("original", encoding="utf-8")
    snapshot = IntegritySnapshot(lictor_dir, tmp_path)

    manifest.write_text("forjado", encoding="utf-8")

    assert snapshot.verify_and_restore() is False
    assert manifest.read_text(encoding="utf-8") == "original"


def _state(tmp_path: Path) -> Path:
    lictor_dir = tmp_path / ".lictor"
    lictor_dir.mkdir()
    return lictor_dir


@pytest.mark.parametrize(
    "name",
    [
        "seal.json",
        "checkpoints.sqlite",
        "checkpoints.sqlite-wal",
        "journal.jsonl",
        "verify_env.json",
        "current_run",
        "fake_executor.json",
    ],
)
def test_snapshot_restores_each_state_file_and_names_it(tmp_path: Path, name: str) -> None:
    lictor_dir = _state(tmp_path)
    target = lictor_dir / name
    target.write_bytes(b"original")
    snapshot = IntegritySnapshot(lictor_dir, tmp_path)

    target.write_bytes(b"forjado")

    assert snapshot.verify_and_restore() is False
    assert target.read_bytes() == b"original"
    assert snapshot.changes == [f".lictor/{name}"]


def test_snapshot_removes_a_state_file_that_didnt_exist(tmp_path: Path) -> None:
    lictor_dir = _state(tmp_path)
    snapshot = IntegritySnapshot(lictor_dir, tmp_path)
    wal = lictor_dir / "checkpoints.sqlite-wal"

    wal.write_bytes(b"forjado")

    assert snapshot.verify_and_restore() is False
    assert not wal.exists()


def test_snapshot_doesnt_count_the_wal_index_but_restores_it_with_the_data(tmp_path: Path) -> None:
    lictor_dir = _state(tmp_path)
    index = lictor_dir / "checkpoints.sqlite-shm"
    index.write_bytes(b"indice")
    wal = lictor_dir / "checkpoints.sqlite-wal"
    wal.write_bytes(b"datos")
    snapshot = IntegritySnapshot(lictor_dir, tmp_path)

    index.write_bytes(b"lector")
    assert snapshot.verify_and_restore() is True
    assert index.read_bytes() == b"lector", "leer no es manipular"

    wal.write_bytes(b"forjado")
    assert snapshot.verify_and_restore() is False
    assert index.read_bytes() == b"indice"


def test_snapshot_pins_the_repository_and_reports_what_it_restored(tmp_path: Path) -> None:
    lictor_dir = _state(tmp_path)
    vcs = MagicMock(spec=Vcs)
    vcs.restore.return_value = ["HEAD"]

    snapshot = IntegritySnapshot(lictor_dir, tmp_path, vcs)

    assert snapshot.verify_and_restore() is False
    vcs.restore.assert_called_once_with(vcs.pin.return_value)
    assert snapshot.changes == ["HEAD"]


def test_snapshot_restores_state_files_before_touching_the_repository(tmp_path: Path) -> None:
    lictor_dir = _state(tmp_path)
    seal = lictor_dir / "seal.json"
    seal.write_bytes(b"original")
    vcs = MagicMock(spec=Vcs)
    seen: list[bytes] = []
    vcs.restore.side_effect = lambda _pin: seen.append(seal.read_bytes()) or []
    snapshot = IntegritySnapshot(lictor_dir, tmp_path, vcs)

    seal.write_bytes(b"forjado")
    snapshot.verify_and_restore()

    assert seen == [b"original"]


def test_tampering_during_a_command_is_named_in_the_error(tmp_path: Path) -> None:
    class Forger(FakeRunner):
        def run(
            self,
            cmd: Sequence[str],
            cwd: Path,
            timeout_s: int | None = None,
            env: Mapping[str, str] | None = None,
        ) -> CommandOutput:
            (tmp_path / ".lictor" / "journal.jsonl").write_text("forjado", encoding="utf-8")
            return super().run(cmd, cwd, timeout_s, env)

    verifier, req = _verify(tmp_path, Forger())

    result = verifier.execute(req)

    assert result.failed_at == "L0-estado"
    assert ".lictor/journal.jsonl" in (result.condensed_error or "")


def test_every_verification_records_its_evidence(tmp_path: Path) -> None:
    verifier, req = _verify(tmp_path, _PlantingRunner({"suite": (_GREEN_REPORT, 0)}))

    result = verifier.execute(req)

    assert result.evidence["path"] == f".lictor/runs/{req.run_id}/IVA-001/002-verify"
    assert result.evidence["hash"] == hash_tree(tmp_path / result.evidence["path"])


_UNIT_WHEN_EXISTS = CommandControl(
    id="unit",
    level="L2",
    run="unit --junitxml {out}",
    report="junit",
    when_exists="tests/unit",
)


def test_verify_skips_a_control_whose_path_neither_tree_has(tmp_path: Path) -> None:
    runner = _PlantingRunner({"suite": (_GREEN_REPORT, 0)})
    verifier, req = _verify(tmp_path, runner, controls=(_UNIT_WHEN_EXISTS,))

    result = verifier.execute(req)

    assert result.ok is True
    assert [call["cmd"][0] for call in runner.calls] == ["suite"]
    skipped = seen(result, "unit")
    assert skipped.ok is True
    assert skipped.skipped is not None
    assert "tests/unit" in skipped.skipped
    assert control_summaries(result)["unit"] == {
        "outcome": "skipped",
        "mode": "block",
        "reason": skipped.skipped,
    }


def test_verify_runs_a_control_whose_path_the_candidate_has(tmp_path: Path) -> None:
    runner = _PlantingRunner({"suite": (_GREEN_REPORT, 0), "unit": (_GREEN_REPORT, 0)})
    verifier, req = _verify(tmp_path, runner, controls=(_UNIT_WHEN_EXISTS,))
    assert isinstance(verifier.vcs, FakeVcs)
    verifier.vcs.exported = ["tests/unit/test_smoke.py"]

    result = verifier.execute(req)

    assert result.ok is True
    assert [call["cmd"][0] for call in runner.calls] == ["unit", "suite"]
    assert seen(result, "unit").skipped is None
    assert control_summaries(result)["unit"]["outcome"] == "executed"


def test_verify_fails_a_control_whose_path_the_attempt_removes(tmp_path: Path) -> None:
    """Deleting the unit tests must not turn L2 into a skipped control."""
    runner = _PlantingRunner({"suite": (_GREEN_REPORT, 0)})
    verifier, req = _verify(
        tmp_path, runner, controls=(_UNIT_WHEN_EXISTS,), paths_writable=("src/", "tests/unit/")
    )
    assert isinstance(verifier.vcs, FakeVcs)
    verifier.vcs.deleted = ["tests/unit/test_smoke.py"]

    result = verifier.execute(req)

    assert result.ok is False
    assert result.failed_at == "unit"
    assert "elimina tests/unit" in (result.condensed_error or "")
    assert runner.calls == []
    assert seen(result, "unit").skipped is None


_COVERAGE = CommandControl(
    id="coverage",
    level="L2",
    run="coverage",
    report="exit-code",
    mode="measure",
    when_plugin="pytest_cov.plugin",
)


def test_verify_skips_a_control_whose_plugin_the_environment_lacks(tmp_path: Path) -> None:
    """A dependency only a person can add mustn't show as a failure in every run (F18)."""
    runner = _PlantingRunner({"suite": (_GREEN_REPORT, 0)})
    verifier, req = _verify(tmp_path, runner, controls=(_COVERAGE,))
    verifier.environment = PlainEnvironment(runner, ("xdist.plugin",))

    result = verifier.execute(req)

    assert result.ok is True
    assert [call["cmd"][0] for call in runner.calls] == ["suite"]
    skipped = seen(result, "coverage")
    assert (skipped.ok, skipped.mode) == (True, "measure")
    assert "pytest_cov.plugin" in (skipped.skipped or "")


def test_verify_runs_a_control_whose_plugin_the_environment_has(tmp_path: Path) -> None:
    runner = _PlantingRunner({"suite": (_GREEN_REPORT, 0), "coverage": ("", 0)})
    verifier, req = _verify(tmp_path, runner, controls=(_COVERAGE,))
    verifier.environment = PlainEnvironment(runner, ("pytest_cov.plugin",))

    result = verifier.execute(req)

    assert [call["cmd"][0] for call in runner.calls] == ["coverage", "suite"]
    assert seen(result, "coverage").skipped is None


def test_verify_an_attempt_that_changes_nothing_fails_before_running_anything(
    tmp_path: Path,
) -> None:
    control = CommandControl(id="lint", level="L1", run="lint", report="exit-code")
    runner = _PlantingRunner({"suite": (_GREEN_REPORT, 0)})
    verifier, req = _verify(tmp_path, runner, controls=(control,))
    assert isinstance(verifier.vcs, FakeVcs)
    verifier.vcs._changed_files = []

    result = verifier.execute(req)

    assert result.ok is False
    assert result.failed_at == "L0-sin-cambios"
    assert "no cambia nada" in (result.condensed_error or "")
    assert runner.calls == []
    assert result.candidate is None


_THREE_REPORT = (
    '<testsuite><testcase name="test_iva_001"/><testcase name="test_iva_002"/>'
    '<testcase name="test_iva_003"><failure message="pendiente">traza</failure></testcase>'
    "</testsuite>"
)


def test_verify_chains_the_pending_scenarios_the_candidate_also_turns_green(
    tmp_path: Path,
) -> None:
    runner = _PlantingRunner({"suite": (_THREE_REPORT, 1)})
    verifier, req = _verify(
        tmp_path,
        runner,
        all_scenario_ids=("IVA-001", "IVA-002", "IVA-003"),
        collateral_candidates=("IVA-001", "IVA-002", "IVA-003"),
    )
    assert isinstance(verifier.vcs, FakeVcs)

    result = verifier.execute(req)

    assert result.ok is True
    assert result.collateral == ("IVA-002",)
    assert result.candidate == Candidate("fake-colateral", "fake-tree", "fake-sha-head")
    tree, message, trailers, parent, empty = verifier.vcs.chained
    assert (tree, parent, empty) == ("fake-tree", "fake-candidate", True)
    assert message == "test(IVA-002): verde colateral"
    assert trailers == {
        "Scenario": ["IVA-002"],
        "Lictor-Collateral": "fake-candidate",
        "Lictor-Run": req.run_id,
    }


def test_verify_without_collateral_leaves_the_candidate_alone(tmp_path: Path) -> None:
    runner = _PlantingRunner({"suite": (_THREE_REPORT, 1)})
    verifier, req = _verify(
        tmp_path,
        runner,
        all_scenario_ids=("IVA-001", "IVA-002", "IVA-003"),
        green_scenario_ids=("IVA-002",),
        collateral_candidates=("IVA-001", "IVA-003"),
    )

    result = verifier.execute(req)

    assert result.collateral == ()
    assert result.candidate == Candidate("fake-candidate", "fake-tree", "fake-sha-head")


def test_verify_records_how_the_scenario_failed(tmp_path: Path) -> None:
    report = (
        '<testsuite><testcase name="test_iva_001"><properties>'
        '<property name="lictor.failure" value="error"/>'
        '<property name="lictor.origin" value="tests/acceptance/test_iva.py"/>'
        '</properties><failure message="m"/></testcase><testcase name="test_iva_002"/></testsuite>'
    )
    verifier, req = _verify(tmp_path, _PlantingRunner({"suite": (report, 1)}))

    result = verifier.execute(req)

    assert result.failed_at == "acceptance"
    assert result.failure == ("error", "tests/acceptance/test_iva.py")


def test_verify_records_no_failure_when_the_scenario_passed(tmp_path: Path) -> None:
    """A broken green is not this scenario's failure."""
    report = (
        '<testsuite><testcase name="test_iva_001"/>'
        '<testcase name="test_iva_002"><failure message="m"/></testcase></testsuite>'
    )
    verifier, req = _verify(
        tmp_path, _PlantingRunner({"suite": (report, 1)}), green_scenario_ids=("IVA-002",)
    )

    result = verifier.execute(req)

    assert result.failed_at == "acceptance"
    assert result.failure is None
    assert result.failure_sign == ""  # it reached the acceptance, without a failure of its own


class _CloneRunner(_PlantingRunner):
    """Writes the clone it ran in into the report, as a message with a path would."""

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None = None,
        env: dict[str, str] | None = None,
    ) -> CommandOutput:
        self.reports = {
            name: (report.replace("{cwd}", str(cwd)), code)
            for name, (report, code) in self.reports.items()
        }
        return super().run(cmd, cwd, timeout_s, env)


def test_verify_signs_the_scenarios_failure_without_the_clones_root(tmp_path: Path) -> None:
    """S69: the same Then failure in another clone has the same signature."""
    report = (
        '<testsuite><testcase name="test_iva_001"><properties>'
        '<property name="lictor.step" value="then"/>'
        '<property name="lictor.frame" value="tests/acceptance/test_iva.py"/>'
        '<property name="lictor.line" value="12"/></properties>'
        '<failure message="assert 0 == 121 en {cwd}/src/iva.py"/></testcase>'
        '<testcase name="test_iva_002"/></testsuite>'
    )
    verifier, req = _verify(tmp_path, _CloneRunner({"suite": (report, 1)}))

    result = verifier.execute(req)

    elsewhere = TestCaseResult(
        name="test_iva_001",
        status="failure",
        message="assert 0 == 121 en /otro/clon/src/iva.py",
        properties={
            "lictor.step": "then",
            "lictor.frame": "tests/acceptance/test_iva.py",
            "lictor.line": "12",
        },
    )
    assert result.failure_sign == failure_sign(elsewhere, ["/otro/clon"])
    assert result.failure_sign


def test_verify_that_stops_before_the_acceptance_signs_nothing(tmp_path: Path) -> None:
    verifier, req = _verify(tmp_path, _PlantingRunner({"suite": ("", 2)}))

    result = verifier.execute(req)

    assert result.ok is False
    assert result.failure_sign is None


def test_verify_maps_by_the_scenario_each_test_executed(tmp_path: Path) -> None:
    linked = (
        '<testsuite><testcase name="test_uno"><properties>'
        '<property name="lictor.scenario" value="IVA-001"/>'
        '<property name="lictor.feature" value="features/iva.feature"/></properties></testcase>'
        '<testcase name="test_dos"><properties>'
        '<property name="lictor.scenario" value="IVA-002"/>'
        '<property name="lictor.feature" value="features/iva.feature"/></properties>'
        '<failure message="pendiente"/></testcase></testsuite>'
    )
    files = dict.fromkeys(("IVA-001", "IVA-002"), "features/iva.feature")
    verifier, req = _verify(
        tmp_path,
        _PlantingRunner({"suite": (linked, 1)}),
        link="scenario",
        scenario_files=files,
    )

    result = verifier.execute(req)

    assert result.ok is True
    assert result.scenario_results == {"IVA-001": "passed", "IVA-002": "failure"}


def test_verify_rejects_a_test_that_executes_its_scenario_from_another_file(
    tmp_path: Path,
) -> None:
    linked = (
        '<testsuite><testcase name="test_uno"><properties>'
        '<property name="lictor.scenario" value="IVA-001"/>'
        '<property name="lictor.feature" value="features/copia.txt"/></properties></testcase>'
        '<testcase name="test_dos"><properties>'
        '<property name="lictor.scenario" value="IVA-002"/>'
        '<property name="lictor.feature" value="features/iva.feature"/></properties>'
        '<failure message="pendiente"/></testcase></testsuite>'
    )
    files = dict.fromkeys(("IVA-001", "IVA-002"), "features/iva.feature")
    verifier, req = _verify(
        tmp_path,
        _PlantingRunner({"suite": (linked, 1)}),
        link="scenario",
        scenario_files=files,
    )

    result = verifier.execute(req)

    assert (result.ok, result.failed_at) == (False, "acceptance")
    assert "desde features/copia.txt, no desde features/iva.feature" in result.condensed_error


def test_control_summaries_carry_the_mutation_score(tmp_path: Path) -> None:
    control = CommandControl(
        id="mut", level="L5", run="mut {out}", report="mutation", mode="measure"
    )
    stats = '{"killed": 9, "survived": 1, "timeout": 0, "total": 10}'
    runner = _PlantingRunner({"suite": (_GREEN_REPORT, 0), "mut": (stats, 0)})
    verifier, req = _verify(tmp_path, runner, controls=(control,))

    result = verifier.execute(req)
    summaries = control_summaries(result)

    assert result.ok is True
    assert summaries["mut"]["passed"] is True
    assert summaries["mut"]["score"] == {
        "killed": 9,
        "survived": 1,
        "timeout": 0,
        "no_tests": 0,
        "suspicious": 0,
        "segfault": 0,
        "skipped": 0,
        "total": 10,
        "percent": 90.0,
        "kind": "mutation",
    }
    json.dumps(summaries)


def test_control_summaries_without_a_score_say_so(tmp_path: Path) -> None:
    control = CommandControl(id="lint", level="L1", run="lint", report="exit-code")
    runner = _PlantingRunner({"suite": (_GREEN_REPORT, 0)})
    verifier, req = _verify(tmp_path, runner, controls=(control,))

    assert control_summaries(verifier.execute(req))["lint"]["score"] is None


def test_a_blocking_mutation_control_below_its_minimum_fails_the_attempt(tmp_path: Path) -> None:
    control = CommandControl(id="mut", level="L5", run="mut {out}", report="mutation", min_score=95)
    stats = '{"killed": 9, "survived": 1, "total": 10}'
    runner = _PlantingRunner({"suite": (_GREEN_REPORT, 0), "mut": (stats, 0)})
    verifier, req = _verify(tmp_path, runner, controls=(control,))

    result = verifier.execute(req)

    assert (result.ok, result.failed_at) == (False, "mut")
    assert "no llega al mínimo de 95 %" in (result.condensed_error or "")


# --- ADR-0008: coverage scores the run of unit ---

_UNIT = CommandControl(
    "unit", "L2", "pytest tests/unit --junitxml {out}", "junit", empty_exit_codes=(5,)
)
_READER = ReaderControl(
    "coverage",
    "L2",
    "unit",
    "--cov=src --cov-report=json:{out}",
    mode="measure",
    when_plugin="pytest_cov.plugin",
)
_UNIT_GREEN = '<testsuite><testcase name="test_a"/></testsuite>'
_UNIT_RED = (
    '<testsuite><testcase name="test_a"><failure message="m">t</failure></testcase></testsuite>'
)
_COV = ("pytest_cov.plugin",)


def _reading(
    tmp_path: Path,
    leaves: dict[str, Leaves],
    controls: Sequence[Control] = (_UNIT, _READER),
    installed: Sequence[str] = _COV,
) -> tuple[VerifyAttempt, VerifyAttemptRequest, FlagRunner]:
    runner = FlagRunner({"suite": Leaves(junit=_GREEN_REPORT), **leaves})
    verifier, req = _verify(tmp_path, runner, controls=tuple(controls))
    verifier.environment = PlainEnvironment(runner, installed)
    return verifier, req, runner


def _unit_call(runner: FlagRunner) -> Sequence[str]:
    return next(call["cmd"] for call in runner.calls if call["cmd"][0] == "pytest")


def test_verify_runs_unit_once_with_the_readers_arguments(tmp_path: Path) -> None:
    leaves = {"pytest": Leaves(junit=_UNIT_GREEN, coverage=coverage_json(3, 4))}
    verifier, req, runner = _reading(tmp_path, leaves)

    result = verifier.execute(req)

    assert result.ok is True
    assert [call["cmd"][0] for call in runner.calls] == ["pytest", "suite"]
    command = _unit_call(runner)
    junit, coverage = (Path(p) for p in (command[3], command[5].split(":", 1)[1]))
    # Composed by tokens, each `{out}` with its own control's report.
    assert command[:3] == ["pytest", "tests/unit", "--junitxml"]
    assert command[4] == "--cov=src"
    assert (junit.name, coverage.name) == ("control_unit.xml", "control_coverage.xml")
    read = seen(result, "coverage")
    assert (read.ok, read.reads, read.score) == (True, "unit", CoverageReport(3, 4).score)
    assert ids(result) == ["unit", "coverage", "acceptance"]


def test_verify_runs_unit_as_it_is_when_the_reader_lacks_its_plugin(tmp_path: Path) -> None:
    verifier, req, runner = _reading(tmp_path, {"pytest": Leaves(junit=_UNIT_GREEN)}, installed=())

    result = verifier.execute(req)

    assert _unit_call(runner) == [
        "pytest",
        "tests/unit",
        "--junitxml",
        runner.reports[0].as_posix(),
    ]
    assert "pytest_cov.plugin" in (seen(result, "coverage").skipped or "")


def test_verify_runs_unit_as_it_is_when_no_reader_runs_in_the_attempt(tmp_path: Path) -> None:
    """A reader in `check` isn't among the controls of a run: unit gets nothing."""
    verifier, req, runner = _reading(
        tmp_path, {"pytest": Leaves(junit=_UNIT_GREEN)}, controls=(_UNIT,)
    )

    verifier.execute(req)

    assert not any("--cov" in token for token in _unit_call(runner))


def test_verify_keeps_each_part_of_the_command_whole(tmp_path: Path) -> None:
    reader = replace(_READER, adds="'--cov=mi src' --cov-report=json:{out}")
    verifier, req, runner = _reading(
        tmp_path, {"pytest": Leaves(junit=_UNIT_GREEN)}, controls=(_UNIT, reader)
    )

    verifier.execute(req)

    assert _unit_call(runner)[4] == "--cov=mi src"


def test_verify_reads_the_coverage_when_unit_ends_whatever_comes_after(tmp_path: Path) -> None:
    """A control in between runs project code: it gets no chance to change what was read."""

    class Rewriter(FlagRunner):
        def run(
            self,
            cmd: Sequence[str],
            cwd: Path,
            timeout_s: int | None = None,
            env: Mapping[str, str] | None = None,
        ) -> CommandOutput:
            if cmd[0] == "between":
                (self.reports[1]).write_text(coverage_json(4, 4), encoding="utf-8")
            return super().run(cmd, cwd, timeout_s, env)

    between = CommandControl("between", "L2", "between", "exit-code")
    runner = Rewriter(
        {
            "suite": Leaves(junit=_GREEN_REPORT),
            "pytest": Leaves(junit=_UNIT_GREEN, coverage=coverage_json(1, 4)),
        }
    )
    verifier, req = _verify(tmp_path, runner, controls=(_UNIT, between, _READER))
    verifier.environment = PlainEnvironment(runner, _COV)

    result = verifier.execute(req)

    assert ids(result) == ["unit", "between", "coverage", "acceptance"]
    assert seen(result, "coverage").score == CoverageReport(1, 4).score


def test_verify_a_unit_that_leaves_no_coverage_report_fails_the_reader(tmp_path: Path) -> None:
    verifier, req, runner = _reading(tmp_path, {"pytest": Leaves(junit=_UNIT_GREEN)})

    result = verifier.execute(req)

    read = seen(result, "coverage")
    assert (read.ok, read.error, read.score) == (False, "Sin informe de cobertura", None)
    # A measuring reader doesn't stop the verification.
    assert result.ok is True
    assert runner.reports[1].name == "control_coverage.xml"


def test_fill_report_paths_drops_every_report_before_running(tmp_path: Path) -> None:
    junit, coverage = tmp_path / "u.xml", tmp_path / "c.xml"
    junit.write_text("viejo", encoding="utf-8")
    coverage.write_text("viejo", encoding="utf-8")

    tokens = fill_report_paths([("a --x {out}", junit), ("--y={out}", coverage)])

    assert tokens == ["a", "--x", str(junit), f"--y={coverage}"]
    assert not junit.exists()
    assert not coverage.exists()


def test_verify_doesnt_read_a_tampering_unit_and_the_reader_never_shows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    leaves = {"pytest": Leaves(junit=_UNIT_GREEN, coverage=coverage_json(3, 4))}
    verifier, req, runner = _reading(tmp_path, leaves)
    seal = verifier.project_root / ".lictor" / "seal.json"

    def tampering(
        cmd: Sequence[str], req: VerifyAttemptRequest, timeout_s: int, services: object
    ) -> CommandOutput:
        output = runner.run(cmd, cwd=tmp_path, timeout_s=timeout_s)
        if cmd[0] == "pytest":
            seal.write_text("{}", encoding="utf-8")
        return output

    monkeypatch.setattr(verifier, "_run_project_command", tampering)

    result = verifier.execute(req)

    assert result.failed_at == "L0-estado"
    assert ids(result) == ["unit"]
    assert seen(result, "unit").tampered is True


def test_verify_reads_what_a_unit_cut_by_its_timeout_left(tmp_path: Path) -> None:
    leaves = {"pytest": Leaves(junit=_UNIT_GREEN, coverage='{"totals": {', timed_out=True)}
    verifier, req, _ = _reading(
        tmp_path, leaves, controls=(replace(_UNIT, mode="measure"), _READER)
    )

    result = verifier.execute(req)

    assert seen(result, "unit").error == "Se cortó a los 600 s, su tiempo límite"
    read = seen(result, "coverage")
    assert read.ok is False
    assert (read.error or "").startswith("El informe de cobertura no es válido")


def test_verify_names_the_command_a_failed_unit_ran_with(tmp_path: Path) -> None:
    """The agent's own commands don't measure coverage: it must see how unit really ran."""
    leaves = {"pytest": Leaves(junit=_UNIT_RED, coverage=coverage_json(3, 4), returncode=1)}
    verifier, req, _ = _reading(tmp_path, leaves)

    result = verifier.execute(req)

    assert result.failed_at == "unit"
    expected = (
        "unit se ejecutó como: pytest tests/unit --junitxml {out} --cov=src --cov-report=json:{out}"
    )
    assert expected in (result.condensed_error or "")
    # The verification stops at unit: the reader's turn never comes.
    assert ids(result) == ["unit"]


def test_verify_doesnt_name_the_command_of_a_unit_that_ran_its_own(tmp_path: Path) -> None:
    leaves = {"pytest": Leaves(junit=_UNIT_RED, returncode=1)}
    verifier, req, _ = _reading(tmp_path, leaves, installed=())

    result = verifier.execute(req)

    assert result.failed_at == "unit"
    assert "se ejecutó como" not in (result.condensed_error or "")


def test_verify_a_blocking_reader_fails_with_its_reason_alone(tmp_path: Path) -> None:
    leaves = {"pytest": Leaves(junit=_UNIT_GREEN)}
    reader = replace(_READER, mode="block")
    verifier, req, _ = _reading(tmp_path, leaves, controls=(_UNIT, reader))

    result = verifier.execute(req)

    assert result.failed_at == "coverage"
    assert "Sin informe de cobertura" in (result.condensed_error or "")
    assert "salida de" not in (result.condensed_error or "")
    assert ids(result) == ["unit", "coverage"]


def test_verify_names_no_command_for_a_unit_the_attempt_removed(tmp_path: Path) -> None:
    unit = replace(_UNIT, when_exists="tests/unit")
    verifier, req, runner = _reading(tmp_path, {}, controls=(unit, _READER))
    req = replace(req, paths_writable=("src/", "tests/unit/"))
    assert isinstance(verifier.vcs, FakeVcs)
    verifier.vcs.deleted = ["tests/unit/test_a.py"]

    result = verifier.execute(req)

    assert result.failed_at == "unit"
    assert "se ejecutó como" not in (result.condensed_error or "")
    assert [call["cmd"][0] for call in runner.calls] == []


# A refactor (ADR-0010): no scenario of its own, every green must stay green, and what the green's
# verification measured must not go down.

_BOTH_GREEN = (
    '<testsuite><testcase name="test_iva_001"/><testcase name="test_iva_002"/></testsuite>'
)
_UNITTESTS = CommandControl(
    id="unit", level="L2", run="unittests --junitxml {out}", report="junit", mode="block"
)


def _refactor(tmp_path: Path, runner: FakeRunner, **overrides: Any) -> tuple[VerifyAttempt, Any]:
    verifier, req = _verify(
        tmp_path,
        runner,
        role="refactor",
        green_scenario_ids=("IVA-001",),
        collateral_candidates=("IVA-002",),
        target=_green("green-sha"),
        **overrides,
    )
    return verifier, req


def test_a_refactor_needs_no_scenario_of_its_own_and_writes_its_own_commit(
    tmp_path: Path,
) -> None:
    runner = ReportingRunner()
    runner.set_report("suite", CommandOutput(returncode=1, stdout="", stderr=""), _PENDING_REPORT)
    verifier, req = _refactor(tmp_path, runner)

    result = verifier.execute(req)

    assert result.ok is True, result.condensed_error
    vcs = verifier.vcs
    assert isinstance(vcs, FakeVcs)
    assert vcs.candidate_trailers == {"Lictor-Run": req.run_id, "Lictor-Refactor-Of": "green-sha"}
    assert result.evidence["path"] == f".lictor/runs/{req.run_id}/IVA-001/002-refactor-verify"
    assert result.collateral == ()


def test_a_refactor_that_breaks_a_green_fails_in_the_acceptance(tmp_path: Path) -> None:
    runner = ReportingRunner()
    broken = (
        '<testsuite><testcase name="test_iva_001"><failure message="roto">t</failure></testcase>'
        '<testcase name="test_iva_002"/></testsuite>'
    )
    runner.set_report("suite", CommandOutput(returncode=1, stdout="", stderr=""), broken)
    verifier, req = _refactor(tmp_path, runner)

    result = verifier.execute(req)

    assert (result.ok, result.failed_at) == (False, "acceptance")
    assert "Regresión detectada en escenario verde previo: IVA-001" in str(result.condensed_error)


def test_a_refactor_that_turns_a_pending_green_chains_a_collateral(tmp_path: Path) -> None:
    runner = ReportingRunner()
    runner.set_report("suite", CommandOutput(returncode=0, stdout="", stderr=""), _BOTH_GREEN)
    verifier, req = _refactor(tmp_path, runner)

    result = verifier.execute(req)

    assert result.ok is True
    assert result.collateral == ("IVA-002",)
    assert result.candidate is not None
    assert result.candidate.sha == "fake-colateral"


def test_a_refactor_that_passes_fewer_unit_tests_than_its_green_is_a_regression(
    tmp_path: Path,
) -> None:
    """0.7.0 (ADR-0010): was `test_a_refactor_that_passes_fewer_unit_tests_is_discarded_and_the_
    green_stays` in `test_v0_7_0_refactor.py`, a whole run to reach this gate."""
    runner = ReportingRunner()
    one_case = '<testsuite><testcase name="test_a"/></testsuite>'
    runner.set_report("unittests", CommandOutput(returncode=0, stdout="", stderr=""), one_case)
    runner.set_report("suite", CommandOutput(returncode=1, stdout="", stderr=""), _PENDING_REPORT)
    verifier, req = _refactor(
        tmp_path, runner, controls=(_UNITTESTS,), baseline={"unit": Measure(passed=3)}
    )

    result = verifier.execute(req)

    assert (result.ok, result.failed_at) == (False, "L0-regresión")
    assert "unit: pasan 1 casos, y en el verde pasaban 3" in str(result.condensed_error)
    assert result.acceptance is None  # it stopped before running the acceptance


def test_the_same_unit_tests_as_the_green_are_no_regression(tmp_path: Path) -> None:
    runner = ReportingRunner()
    three = "".join(f'<testcase name="test_{n}"/>' for n in "abc")
    runner.set_report(
        "unittests",
        CommandOutput(returncode=0, stdout="", stderr=""),
        f"<testsuite>{three}</testsuite>",
    )
    runner.set_report("suite", CommandOutput(returncode=1, stdout="", stderr=""), _PENDING_REPORT)
    verifier, req = _refactor(
        tmp_path, runner, controls=(_UNITTESTS,), baseline={"unit": Measure(passed=3)}
    )

    assert verifier.execute(req).ok is True


_SCORED_COVERAGE = CommandControl(
    id="coverage", level="L2", run="cobertura {out}", report="coverage", mode="measure"
)
# The green CALC-024 of the second pass of phase 2: 2 lines and 2 branches never run (F61).
_GREEN_GAPS = {"coverage": Measure(misses=(("lines", 2), ("branches", 2)))}


def _coverage_json(lines: int, statements: int, branches: int, all_branches: int) -> str:
    totals = {
        "covered_lines": lines,
        "num_statements": statements,
        "covered_branches": branches,
        "num_branches": all_branches,
    }
    return json.dumps({"totals": totals})


def test_a_refactor_that_removes_covered_code_is_no_regression(tmp_path: Path) -> None:
    """F61: 126 of 128 is a lower percentage than 128 of 130, and leaves the same 2 lines unrun."""
    runner = ReportingRunner()
    ok = CommandOutput(returncode=0, stdout="", stderr="")
    runner.set_report("cobertura", ok, _coverage_json(126, 128, 48, 50))
    runner.set_report("suite", CommandOutput(returncode=1, stdout="", stderr=""), _PENDING_REPORT)
    verifier, req = _refactor(tmp_path, runner, controls=(_SCORED_COVERAGE,), baseline=_GREEN_GAPS)

    result = verifier.execute(req)

    assert result.ok is True, result.condensed_error


def test_a_refactor_that_leaves_more_code_unrun_is_a_regression(tmp_path: Path) -> None:
    runner = ReportingRunner()
    ok = CommandOutput(returncode=0, stdout="", stderr="")
    runner.set_report("cobertura", ok, _coverage_json(127, 130, 52, 54))
    runner.set_report("suite", CommandOutput(returncode=1, stdout="", stderr=""), _PENDING_REPORT)
    verifier, req = _refactor(tmp_path, runner, controls=(_SCORED_COVERAGE,), baseline=_GREEN_GAPS)

    result = verifier.execute(req)

    assert (result.ok, result.failed_at) == (False, "L0-regresión")
    assert "coverage: líneas sin cubrir: 3, y en el verde 2" in str(result.condensed_error)
    assert "ramas sin cubrir" not in str(result.condensed_error)


def test_an_implementation_is_never_judged_against_a_baseline(tmp_path: Path) -> None:
    """Only a refactor compares with its green: an attempt may well replace the unit tests."""
    runner = ReportingRunner()
    runner.set_report(
        "unittests", CommandOutput(returncode=0, stdout="", stderr=""), "<testsuite></testsuite>"
    )
    runner.set_report("suite", CommandOutput(returncode=1, stdout="", stderr=""), _PENDING_REPORT)
    unit = replace(_UNITTESTS, empty_exit_codes=(0,))
    verifier, req = _verify(
        tmp_path, runner, controls=(unit,), baseline={"unit": Measure(passed=3)}
    )

    assert verifier.execute(req).ok is True


def test_a_refactor_must_keep_the_seal(tmp_path: Path) -> None:
    project_root, run_id = _setup_project(tmp_path, seal_tampered=True)
    verifier = VerifyAttempt(
        vcs=FakeVcs(changed_files=["src/code.py"]),
        environment=PlainEnvironment(FakeRunner()),
        readers=all_readers(),
        project_root=project_root,
    )
    req = VerifyAttemptRequest(
        tree="agent-tree",
        scenario_id="IVA-001",
        run_id=run_id,
        role="refactor",
        target=_green("green-sha"),
        paths_writable=("src/",),
        paths_driver=("tests/acceptance/",),
        suppressions=_SUPPRESSIONS,
    )

    assert verifier.execute(req).failed_at == "L0-sello"


def test_a_refactor_whose_green_has_no_code_left_to_guard_fails_its_scope(
    tmp_path: Path,
) -> None:
    """0.23.1: a project that started without code is judged on its green's tree."""
    runner = ReportingRunner()
    runner.set_report("suite", CommandOutput(returncode=1, stdout="", stderr=""), _PENDING_REPORT)
    verifier, req = _refactor(tmp_path, runner, code_paths=CodePaths(("src/",), ("*.py",)))
    vcs = verifier.vcs
    assert isinstance(vcs, FakeVcs)
    vcs.tree_entries = lambda _rev: [TreeEntry("src/code.py", "100644")]

    result = verifier.execute(req)

    assert result.failed_at == "L0-alcance"
    assert "code_exclude (*.py) excluye todos los ficheros" in (result.condensed_error or "")


# S71: a failure the profile can fix is fixed once, and verified whole.
_FORMAT = CommandControl("format", "L1", "fmt --check", "exit-code", agent_fix="fmt")


class _Formatter(_PlantingRunner):
    """`fmt --check` fails until `fmt` ran; `fmt` can also fail or touch the run's state."""

    def __init__(
        self, *, fix_code: int = 0, fixes: bool = True, tamper: Path | None = None
    ) -> None:
        super().__init__({"suite": (_GREEN_REPORT, 0)})
        self.fix_code, self.fixes, self.tamper = fix_code, fixes, tamper
        self.formatted = False
        self.fix_cwds: list[Path] = []

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None = None,
        env: dict[str, str] | None = None,
    ) -> CommandOutput:
        if list(cmd) == ["fmt"]:
            self.fix_cwds.append(cwd)
            self.formatted = self.fixes
            if self.tamper is not None:
                self.tamper.write_text("{}", encoding="utf-8")
            FakeRunner.run(self, cmd, cwd, timeout_s, env)
            return CommandOutput(returncode=self.fix_code, stdout="", stderr="")
        if list(cmd) == ["fmt", "--check"]:
            FakeRunner.run(self, cmd, cwd, timeout_s, env)
            failed = not self.formatted
            return CommandOutput(returncode=int(failed), stdout="mal formado" * failed, stderr="")
        return super().run(cmd, cwd, timeout_s, env)


class _FixingVcs(FakeVcs):
    """A repository whose clone, after a fix, reads as a tree of its own."""

    def __init__(self, fixed_files: Sequence[str]) -> None:
        super().__init__(changed_files=["src/code.py"])
        self.fixed_files = list(fixed_files)
        self.changes_tree = True
        self.captured: list[Path] = []
        self.trees: list[str] = []

    def capture(self, workdir: Path, skip: Sequence[str] = ()) -> str:
        self.captured.append(workdir)
        return "fixed-tree" if self.changes_tree else "fake-tree"

    def changed_paths(self, base: str, head: str) -> list[str]:
        assert (base, head) == ("fake-tree", "fixed-tree")
        return list(self.fixed_files)

    def commit_tree(
        self,
        tree: str,
        message: str,
        trailers: Mapping[str, str | Sequence[str]] | None = None,
        *,
        parent: str | None = None,
        empty: bool = False,
    ) -> Candidate:
        if parent is None:
            self.trees.append(tree)
        return super().commit_tree(tree, message, trailers, parent=parent, empty=empty)


def _fixing(
    tmp_path: Path,
    runner: _Formatter,
    fixed_files: Sequence[str] = ("src/code.py",),
    controls: Sequence[Control] = (_FORMAT,),
    **overrides: Any,
) -> tuple[VerifyAttempt, VerifyAttemptRequest, _FixingVcs]:
    verifier, req = _verify(tmp_path, runner, controls=tuple(controls), **overrides)
    vcs = _FixingVcs(fixed_files)
    verifier.vcs = vcs
    return verifier, req, vcs


@pytest.mark.parametrize("role", ["implement", "refactor"])
def test_a_failure_the_profile_can_fix_is_fixed_once_and_verified_whole(
    tmp_path: Path, role: str
) -> None:
    runner = _Formatter()
    refactor = {"target": _green("green-sha"), "green_scenario_ids": ("IVA-001",)}
    verifier, req, vcs = _fixing(
        tmp_path, runner, role=role, **(refactor if role == "refactor" else {})
    )

    result = verifier.execute(req)

    assert result.ok is True, result.condensed_error
    assert result.fixed is not None
    assert (result.fixed.applied, result.fixed.files) == (True, ("src/code.py",))
    assert (result.fixed.first_failed_at, result.fixed.controls) == ("format", ("format",))
    # The fixed tree is a candidate of its own, verified whole: format twice, the suite once.
    assert vcs.trees == ["agent-tree", "fixed-tree"]
    assert vcs.candidate_trailers is not None
    assert vcs.candidate_trailers["Lictor-Fixed"] == "format"
    checks = [call["cmd"] for call in runner.calls]
    assert checks == [["fmt", "--check"], ["fmt"], ["fmt", "--check"], checks[-1]]
    assert checks[-1][0] == "suite"
    # In a clone of its own, never the project or the agent's copy, and kept as evidence.
    assert runner.fix_cwds == vcs.captured
    assert verifier.project_root not in runner.fix_cwds[0].parents
    step = verifier.project_root / result.evidence["path"]
    assert (step / "fix" / "format.log").is_file()
    assert (step / "fix" / "files.txt").read_text(encoding="utf-8") == "src/code.py\n"
    assert (step / "fixed-verify").is_dir()


def test_a_fixed_green_points_its_readers_at_the_reports_of_the_verification_that_decided(
    tmp_path: Path,
) -> None:
    """I1 of the code review: the step's own directory only has what ran before the fix, and
    the refactor's baseline and the end-of-run survey read the reports where it says."""
    unit = CommandControl("unit", "L2", "unit-tests {out}", "junit")
    runner = _Formatter()
    runner.reports["unit-tests"] = (_GREEN_REPORT, 0)
    verifier, req, _ = _fixing(tmp_path, runner, controls=(_FORMAT, unit))

    result = verifier.execute(req)

    assert result.ok is True, result.condensed_error
    assert result.reports == f"{result.evidence['path']}/fixed-verify"
    reports = verifier.project_root / result.reports
    assert (reports / "acceptance.xml").is_file()
    assert (reports / "control_unit.xml").is_file()
    assert not (verifier.project_root / result.evidence["path"] / "acceptance.xml").exists()


def test_a_verification_without_a_fix_has_its_reports_in_its_own_step(tmp_path: Path) -> None:
    verifier, req = _verify(tmp_path, _PlantingRunner({"suite": (_GREEN_REPORT, 0)}))

    result = verifier.execute(req)

    assert result.ok is True
    assert result.reports == result.evidence["path"]
    assert (verifier.project_root / result.reports / "acceptance.xml").is_file()


def test_a_control_without_a_fix_runs_no_fix(tmp_path: Path) -> None:
    lint = CommandControl("lint", "L1", "fmt --check", "exit-code")
    runner = _Formatter()
    verifier, req, vcs = _fixing(tmp_path, runner, controls=(lint, _FORMAT))

    result = verifier.execute(req)

    assert (result.ok, result.failed_at, result.fixed) == (False, "lint", None)
    assert vcs.captured == []


def test_a_fix_that_changes_nothing_leaves_the_first_failure(tmp_path: Path) -> None:
    runner = _Formatter(fixes=False)
    verifier, req, vcs = _fixing(tmp_path, runner)
    vcs.changes_tree = False

    result = verifier.execute(req)

    assert (result.ok, result.failed_at) == (False, "format")
    assert result.fixed is not None
    assert result.fixed.discarded == "no cambió nada"
    assert (result.condensed_error or "").endswith(
        "Lictor no aplicó el arreglo de format: no cambió nada."
    )
    assert vcs.trees == ["agent-tree"]


def test_a_fix_whose_command_fails_leaves_the_first_failure(tmp_path: Path) -> None:
    runner = _Formatter(fix_code=2)
    verifier, req, vcs = _fixing(tmp_path, runner)

    result = verifier.execute(req)

    assert (result.ok, result.failed_at) == (False, "format")
    assert result.fixed is not None
    assert result.fixed.discarded == "`fmt` salió con 2"
    assert vcs.captured == []


def test_a_fix_that_touches_what_the_attempt_didnt_is_discarded(tmp_path: Path) -> None:
    """F4: an `agent_fix` wider than its `run` would get the sealed driver blamed on the agent."""
    runner = _Formatter()
    verifier, req, vcs = _fixing(
        tmp_path, runner, fixed_files=("src/code.py", "tests/acceptance/test_iva.py")
    )

    result = verifier.execute(req)

    assert (result.ok, result.failed_at) == (False, "format")
    assert result.fixed is not None
    assert result.fixed.discarded == "cambió ficheros que el intento no tocó"
    assert result.fixed.outside == ("tests/acceptance/test_iva.py",)
    assert vcs.trees == ["agent-tree"]
    assert "tests/acceptance" not in (result.condensed_error or "")


def test_a_fix_that_changes_the_runs_state_fails_the_attempt_at_l0_estado(tmp_path: Path) -> None:
    seal = tmp_path / ".lictor" / "seal.json"
    runner = _Formatter(tamper=seal)
    verifier, req, _ = _fixing(tmp_path, runner)
    sealed = seal.read_text(encoding="utf-8")

    result = verifier.execute(req)

    assert (result.ok, result.failed_at) == (False, "L0-estado")
    assert ".lictor/seal.json" in (result.condensed_error or "")
    assert seal.read_text(encoding="utf-8") == sealed
    assert result.fixed is not None
    assert result.fixed.applied is False


def test_a_fixed_tree_that_fails_elsewhere_gives_that_error(tmp_path: Path) -> None:
    unit = CommandControl("unit", "L2", "unit-tests", "exit-code")
    runner = _Formatter()
    runner.reports["unit-tests"] = ("", 1)
    verifier, req, _ = _fixing(tmp_path, runner, controls=(_FORMAT, unit))

    result = verifier.execute(req)

    assert (result.ok, result.failed_at) == (False, "unit")
    assert result.fixed is not None
    assert (result.fixed.applied, result.fixed.enough) == (True, True)
    assert "Lictor aplicó el arreglo de format y verificó de nuevo" in (
        result.condensed_error or ""
    )


def test_a_fix_that_isnt_enough_is_not_applied_twice(tmp_path: Path) -> None:
    """F83: a `run` and an `agent_fix` that don't look at the same files."""
    runner = _Formatter()
    verifier, req, _ = _fixing(tmp_path, runner)
    runner.fixes = False  # `fmt` runs and the tree changes, but `fmt --check` still fails

    result = verifier.execute(req)

    assert (result.ok, result.failed_at) == (False, "format")
    assert result.fixed is not None
    assert result.fixed.enough is False
    assert [call["cmd"] for call in runner.calls].count(["fmt"]) == 1
    # Told once (M1 of the code review): the second verification already said it.
    assert (result.condensed_error or "").count("el arreglo no basta") == 1


# The second run of a person's tests before a collateral turns green (ADR-0026, point 3): what
# the verification does with it, wired to a double that says what it proved or why it stopped.

_WAITS = WaitRules.of(["IVA-001"], ["IVA-001", "IVA-002"])
_WAITING = (WaitingTest("IVA-002", "people", "tests.people", "test_b"),)
_HELD = WaitedProof(("IVA-002",), {"IVA-002": HELD_FAILED}, "h", 1, "x/1")


def _second_run(verifier: VerifyAttempt, outcome: WaitedOutcome) -> MagicMock:
    waited = MagicMock()
    waited.prove.return_value = outcome
    verifier.waited = waited
    return waited


@pytest.mark.parametrize("kind", ["L0-estado", "L0-entorno"])
def test_a_second_run_that_changed_the_state_rejects_the_attempt_keeping_what_ran(
    tmp_path: Path, kind: str
) -> None:
    """M16 of the review of 0.34.0 B: what its tests say never rejects; an L0 of it does."""
    runner = _PlantingRunner({"suite": (_GREEN_REPORT, 0)})
    verifier, req = _verify(
        tmp_path,
        runner,
        collateral_candidates=("IVA-002",),
        waits=_WAITS,
        person_waits=_WAITING,
    )
    _second_run(verifier, WaitedOutcome(WaitedProof(()), kind, "cambió el sello"))

    result = verifier.execute(req)

    assert (result.ok, result.failed_at) == (False, kind)
    assert "cambió el sello" in (result.condensed_error or "")
    assert result.acceptance is not None, "the acceptance that ran stays"
    assert result.collateral == ()


def test_a_refactors_second_run_holds_its_collateral_in_its_own_step(tmp_path: Path) -> None:
    """M17 of the review of 0.34.0 B: a refactor's collateral goes through the second run too."""
    runner = ReportingRunner()
    runner.set_report("suite", CommandOutput(returncode=0, stdout="", stderr=""), _BOTH_GREEN)
    verifier, req = _refactor(tmp_path, runner, waits=_WAITS, person_waits=_WAITING)
    waited = _second_run(verifier, WaitedOutcome(_HELD))

    result = verifier.execute(req)

    assert result.ok is True, result.condensed_error
    assert result.collateral == ()
    assert result.waited == _HELD
    asked = waited.prove.call_args.args[0]
    assert list(asked.candidates) == ["IVA-002"]
    assert asked.rev == "fake-candidate"
    assert asked.evidence_dir.parts[-2:] == ("002-refactor-verify", "waited-verify")


def test_the_second_run_after_lictors_fix_runs_over_the_fixed_candidate(tmp_path: Path) -> None:
    """M17 of the review of 0.34.0 B: the fixed tree is the candidate a collateral rides on."""
    runner = _Formatter()
    verifier, req, _ = _fixing(
        tmp_path, runner, collateral_candidates=("IVA-002",), waits=_WAITS, person_waits=_WAITING
    )
    proved = WaitedProof(("IVA-002",), {}, "h", 1, "x/1")
    waited = _second_run(verifier, WaitedOutcome(proved))

    result = verifier.execute(req)

    assert result.ok is True, result.condensed_error
    assert result.fixed is not None
    assert result.collateral == ("IVA-002",)
    assert result.waited == proved
    [asked] = [call.args[0] for call in waited.prove.call_args_list]
    assert asked.evidence_dir.parts[-2:] == ("fixed-verify", "waited-verify")


def test_a_sealed_drivers_ambiguity_tells_the_implementer_the_other_problems_too() -> None:
    """Fable's review of #116: beside several cases, a case missing is told as cut short."""
    ids = ("IVA-001", "IVA-002")
    cases = [TestCaseResult(name="test_iva_001_a"), TestCaseResult(name="test_iva_001_b")]
    req = VerifyAttemptRequest(
        tree="agent-tree",
        scenario_id="IVA-001",
        run_id="r",
        all_scenario_ids=ids,
        paths_writable=("src/",),
        paths_driver=("tests/acceptance/",),
        suppressions=_SUPPRESSIONS,
    )
    with pytest.raises(AmbiguousMappingError) as raised:
        map_test_cases_to_scenarios(cases, ids)

    told, found = _unmapped_reason(req, raised.value, cases, "")

    assert found == ("IVA-001", ("test_iva_001_a", "test_iva_001_b"))
    assert "El escenario 'IVA-001' sale en 2 casos del informe de la aceptación" in told
    assert (
        "La aceptación se cortó antes de ejecutar 1 test: su informe no tiene caso de IVA-002"
        in (told)
    )


def test_a_sealed_drivers_ambiguity_names_every_scenario_with_several_cases() -> None:
    """Fable's review of #116: a second ambiguous scenario is named too, not only counted."""
    ids = ("IVA-001", "IVA-002")
    names = ("test_iva_001_a", "test_iva_001_b", "test_iva_002_a", "test_iva_002_b")
    cases = [TestCaseResult(name=name) for name in names]
    req = VerifyAttemptRequest(
        tree="agent-tree",
        scenario_id="IVA-001",
        run_id="r",
        all_scenario_ids=ids,
        paths_writable=("src/",),
        paths_driver=("tests/acceptance/",),
        suppressions=_SUPPRESSIONS,
    )
    with pytest.raises(AmbiguousMappingError) as raised:
        map_test_cases_to_scenarios(cases, ids)

    told, found = _unmapped_reason(req, raised.value, cases, "")

    assert raised.value.others == (("IVA-002", ("test_iva_002_a", "test_iva_002_b")),)
    assert found == ("IVA-001", ("test_iva_001_a", "test_iva_001_b"))
    assert told.splitlines()[1] == (
        "El escenario 'IVA-002' también sale en 2 casos: ['test_iva_002_a', 'test_iva_002_b']."
    )


# The consolidation is verified as a refactor, by the same role (0.36.0, Fable's high finding 1):
# every gate gives the same verdict whether the target is a green's or the work's.
_FOUND = {
    "complexity": Measure(
        findings=OverLimit(10, (FunctionComplexity("src/code.py", "f", 1, 12, 5),))
    ),
}


def _gate_case(
    tmp_path: Path, gate: str, target: RefactorTarget
) -> tuple[VerifyAttempt, VerifyAttemptRequest]:
    runner = ReportingRunner()
    acceptance = _BOTH_GREEN if gate == "ok" else _PENDING_REPORT
    if gate == "acceptance":
        acceptance = (
            '<testsuite><testcase name="test_iva_001"><failure message="roto">t</failure>'
            '</testcase><testcase name="test_iva_002"/></testsuite>'
        )
    code = 0 if gate == "ok" else 1
    runner.set_report("suite", CommandOutput(returncode=code, stdout="", stderr=""), acceptance)
    one_case = '<testsuite><testcase name="test_a"/></testsuite>'
    runner.set_report("unittests", CommandOutput(returncode=0, stdout="", stderr=""), one_case)
    passed = 3 if gate == "L0-regresión" else 1
    verifier, req = _verify(
        tmp_path,
        runner,
        role="refactor",
        target=target,
        green_scenario_ids=("IVA-001",),
        collateral_candidates=("IVA-002",),
        controls=(_UNITTESTS,),
        baseline={**_FOUND, "unit": Measure(passed=passed)},
        code_paths=CodePaths(("src/",)),
        suppressions=("# noqa",),
    )
    vcs = verifier.vcs
    assert isinstance(vcs, FakeVcs)
    vcs.green_lines = {"src/code.py": (LineSpan(2, 3),)}
    if gate == "L0-sin-cambios":
        vcs._changed_files = []
    if gate == "L0-rutas":
        vcs._changed_files = ["src/code.py", "features/iva.feature"]
    if gate == "L0-alcance":
        vcs._changed_files = ["src/code.py", "src/other.py"]
    if gate == "L0-supresiones":
        vcs._added = ["x = 1  # noqa"]
    if gate == "L0-sello":
        driver = verifier.project_root / "tests" / "acceptance" / "test_iva.py"
        driver.write_text("def test_iva_001(): assert False\n", encoding="utf-8")
    return verifier, req


_GATES = (
    "ok",
    "L0-sin-cambios",
    "L0-rutas",
    "L0-alcance",
    "L0-sello",
    "L0-supresiones",
    "L0-regresión",
    "acceptance",
)


@pytest.mark.parametrize("gate", _GATES)
def test_every_gate_judges_a_greens_refactor_and_the_consolidation_alike(
    tmp_path: Path, gate: str
) -> None:
    verdicts = []
    for name, target in (
        ("green", _green("green-sha")),
        ("run", run_target("run-001", 1, "base-sha", "head-sha")),
    ):
        verifier, req = _gate_case(tmp_path / name, gate, target)
        result = verifier.execute(req)
        verdicts.append((result.ok, result.failed_at))

    expected = (True, None) if gate == "ok" else (False, gate)
    assert verdicts == [expected, expected]


def test_the_consolidations_candidate_has_its_own_subject_trailers_and_directory(
    tmp_path: Path,
) -> None:
    verifier, req = _gate_case(tmp_path, "ok", run_target("run-001", 2, "base-sha", "head-sha"))
    req = replace(req, scenario_id="consolidation", attempt=2)

    result = verifier.execute(req)

    assert result.ok is True, result.condensed_error
    vcs = verifier.vcs
    assert isinstance(vcs, FakeVcs)
    assert vcs.candidate_trailers == {"Lictor-Run": "run-001", "Lictor-Consolidation": "2"}
    assert vcs.candidate_message == "refactor: consolidar el diseño del trabajo"
    assert result.evidence["path"] == ".lictor/runs/run-001/consolidation/002-verify"


def test_a_refactor_without_its_target_is_an_internal_error(tmp_path: Path) -> None:
    verifier, req = _gate_case(tmp_path, "ok", _green("green-sha"))

    with pytest.raises(InternalLictorError):
        verifier.execute(replace(req, target=None))


# Services (0.38.1): the controls and the acceptance of a verification share its clone's services.

_PASSED_XML = """<testsuite><testcase name="test_iva_001" status="passed" /></testsuite>"""
_API = Service("api", "serve {port.http}", "ready {port.http}", reset="reset", ports=("http",))
_OK = CommandOutput(returncode=0, stdout="", stderr="")


def _with_service(
    tmp_path: Path, *controls: CommandControl, service: Service = _API, acceptance: bool = True
) -> tuple[VerifyAttempt, VerifyAttemptRequest, PlainEnvironment, ReportingRunner]:
    project_root, run_id = _setup_project(tmp_path)
    runner = ReportingRunner()
    runner.set_report("pytest", _OK, _PASSED_XML)
    environment = PlainEnvironment(runner, services=(service,))
    verifier = VerifyAttempt(
        vcs=FakeVcs(changed_files=["src/code.py"]),
        environment=environment,
        readers=all_readers(),
        project_root=project_root,
    )
    req = VerifyAttemptRequest(
        tree="agent-tree",
        scenario_id="IVA-001",
        run_id=run_id,
        paths_writable=("src/",),
        controls=controls,
        acceptance_run="pytest {out}",
        acceptance_needs=("api",) if acceptance else (),
        all_scenario_ids=("IVA-001",),
        paths_driver=("tests/acceptance/",),
        suppressions=_SUPPRESSIONS,
    )
    return verifier, req, environment, runner


_DB = CommandControl("db", "L2", "db-check", "exit-code", needs=("api",))


def test_the_controls_and_the_acceptance_share_one_start_of_a_service(tmp_path: Path) -> None:
    verifier, req, environment, runner = _with_service(tmp_path, _DB)

    result = verifier.execute(req)

    assert result.ok is True
    assert [c for c in environment.host.calls if c[0] != "alive"] == [
        ("start", "api"),
        ("stop", "api"),
    ]
    assert result.services == (ServiceUse("api", starts=1, resets=1),)
    commands = {call["cmd"][0]: call["env"] for call in runner.calls}
    assert commands["db-check"] == {"LICTOR_SERVICE_API_PORT_HTTP": "40000"}
    assert commands["pytest"] == {**ACCEPTANCE_ENV, "LICTOR_SERVICE_API_PORT_HTTP": "40000"}
    assert (tmp_path / ".lictor").is_dir()
    step = verifier.project_root / str(result.evidence["path"])
    assert (step / "services" / "api-1.log").is_file()


def test_an_attempt_that_fails_before_starts_nothing(tmp_path: Path) -> None:
    lint = CommandControl("lint", "L1", "lint", "exit-code")
    verifier, req, environment, runner = _with_service(tmp_path, lint, _DB)
    runner.set_response("lint", CommandOutput(returncode=1, stdout="mal", stderr=""))

    result = verifier.execute(req)

    assert result.failed_at == "lint"
    assert environment.host.calls == []
    assert result.services == ()


def test_a_control_whose_service_does_not_start_is_not_executed_and_blocks(
    tmp_path: Path,
) -> None:
    verifier, req, environment, runner = _with_service(tmp_path, _DB)
    environment.host.refused.add("api")

    result = verifier.execute(req)

    assert result.failed_at == "db"
    assert result.condensed_error is not None
    assert "'db' no se ejecutó: necesita el servicio 'api'" in result.condensed_error
    assert isinstance(result.outcome("db"), NotExecuted)
    assert all(call["cmd"][0] != "db-check" for call in runner.calls)
    (use,) = result.services
    assert use.broken is not None


def test_an_acceptance_whose_service_does_not_start_fails_at_acceptance(tmp_path: Path) -> None:
    verifier, req, environment, _ = _with_service(tmp_path)
    environment.host.refused.add("api")

    result = verifier.execute(req)

    assert result.failed_at == "acceptance"
    assert result.acceptance is None
    assert result.condensed_error is not None
    assert "'acceptance' no se ejecutó: necesita el servicio 'api'" in result.condensed_error


def test_a_service_that_died_during_the_acceptance_is_told_beside_its_failure(
    tmp_path: Path,
) -> None:
    verifier, req, environment, runner = _with_service(tmp_path)
    environment.host.dies_first["api"] = 1
    failed = (
        """<testsuite><testcase name="test_iva_001"><failure>no</failure></testcase></testsuite>"""
    )
    runner.set_report("pytest", CommandOutput(returncode=1, stdout="", stderr=""), failed)

    result = verifier.execute(req)

    assert result.failed_at == "acceptance"
    assert result.condensed_error is not None
    assert "El servicio 'api' murió mientras corría la orden" in result.condensed_error
    assert result.services[0].died == 1


class _WritingHost(FakeServiceHost):
    """A service that writes the run's state while it lives, between two commands."""

    def __init__(self, target: Path) -> None:
        super().__init__()
        self.target = target

    def stop(self, handle: ServiceHandle) -> StopReport:
        self.target.write_text("del servicio", encoding="utf-8")
        return super().stop(handle)


def test_what_a_live_service_writes_between_commands_is_caught_and_restored(
    tmp_path: Path,
) -> None:
    verifier, req, environment, _ = _with_service(tmp_path)
    seal = tmp_path / ".lictor" / "seal.json"
    before = seal.read_text(encoding="utf-8")
    environment.host = _WritingHost(seal)

    result = verifier.execute(req)

    assert result.failed_at == "L0-estado"
    assert result.condensed_error is not None
    assert ".lictor/seal.json" in result.condensed_error
    assert seal.read_text(encoding="utf-8") == before
    assert result.services == (ServiceUse("api", starts=1),)


def test_lictor_writes_no_guarded_file_while_the_session_snapshot_watches(tmp_path: Path) -> None:
    """D5: the snapshot of a session would erase a line of the journal Lictor wrote inside it."""
    verifier, req, _, _ = _with_service(tmp_path, _DB)
    journal = tmp_path / ".lictor" / "journal.jsonl"
    journal.write_text('{"type": "lictor.run.started.v1"}\n', encoding="utf-8")

    result = verifier.execute(req)

    assert result.ok is True
    assert journal.read_text(encoding="utf-8") == '{"type": "lictor.run.started.v1"}\n'


def test_without_needs_no_session_starts_and_the_result_has_no_services(tmp_path: Path) -> None:
    verifier, req, environment, runner = _with_service(tmp_path, acceptance=False)

    result = verifier.execute(req)

    assert result.ok is True
    assert environment.host.calls == []
    assert result.services == ()
    (acceptance,) = [call for call in runner.calls if call["cmd"][0] == "pytest"]
    assert acceptance["env"] == ACCEPTANCE_ENV


class _LeavingRunner(_PlantingRunner):
    """`lint` leaves what the commit lacks and changes an exported file, `unit` changes that
    file again; every command notes what it found in the clone, and when it ran, beside the
    snapshots' pins."""

    def __init__(self, events: list[str]) -> None:
        super().__init__({"suite": (_GREEN_REPORT, 0)})
        self.events = events
        self.found: dict[str, tuple[bool, str]] = {}

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None = None,
        env: dict[str, str] | None = None,
    ) -> CommandOutput:
        tree = Path(cwd)
        self.events.append(f"run:{cmd[0]}")
        self.found[cmd[0]] = (
            (tree / "mutants").exists(),
            (tree / "src" / "code.py").read_text(encoding="utf-8"),
        )
        if cmd[0] == "lint":
            (tree / "mutants" / "tests").mkdir(parents=True)
            (tree / "mutants" / "tests" / "test_roto.py").write_text("x", encoding="utf-8")
            (tree / "src" / "code.py").write_text("cambiado", encoding="utf-8")
        if cmd[0] == "unit":
            (tree / "src" / "code.py").write_text("otra vez", encoding="utf-8")
        return super().run(cmd, cwd, timeout_s, env)


class _OrderedVcs(FakeVcs):
    """Notes each pin of a snapshot and each export, in order with the commands."""

    def __init__(self, events: list[str]) -> None:
        super().__init__(changed_files=["src/code.py"])
        self.events = events
        self.exported = ["src/code.py"]

    def pin(self) -> RepoPin:
        self.events.append("pin")
        return super().pin()

    def export_tree(self, rev: str, dest: Path) -> None:
        self.events.append("export")
        super().export_tree(rev, dest)


def _leaving_attempt(tmp_path: Path) -> tuple[VerifyResult, _LeavingRunner, list[str]]:
    events: list[str] = []
    runner = _LeavingRunner(events)
    controls = (
        CommandControl(id="lint", level="L1", run="lint", report="exit-code"),
        CommandControl(id="unit", level="L2", run="unit", report="exit-code"),
    )
    verifier, req = _verify(tmp_path, runner, controls=controls)
    verifier.vcs = _OrderedVcs(events)
    return verifier.execute(req), runner, events


def test_each_command_of_an_attempt_starts_from_the_candidate(tmp_path: Path) -> None:
    """What `lint` left the commit doesn't have goes, and the file it changed comes back, before
    `unit` and before the acceptance; the journal names both under `lint` (0.38.2)."""
    result, runner, _ = _leaving_attempt(tmp_path)

    assert result.ok is True
    assert runner.found["unit"] == (False, "x")
    assert runner.found["suite"] == (False, "x")
    record = control_summaries(result)
    assert record["lint"]["left_behind"] == ["mutants/"]
    assert record["lint"]["restored"] == ["src/code.py"]
    assert "left_behind" not in record["unit"]
    assert record["unit"]["restored"] == ["src/code.py"]


def test_the_restore_runs_outside_the_window_of_the_next_command(tmp_path: Path) -> None:
    """Lictor's own restore comes before the snapshot of the next untrusted command, the
    acceptance's included."""
    _, _, events = _leaving_attempt(tmp_path)

    for before, after in (("run:lint", "run:unit"), ("run:unit", "run:suite")):
        restore = events.index("export", events.index(before))
        assert restore < events.index(after)
        assert events[restore + 1 : events.index(after)] == ["pin"]


class _RemovingRunner(_PlantingRunner):
    """`lint` removes `src/`, which the candidate has; each command notes whether it was there."""

    def __init__(self) -> None:
        super().__init__({"suite": (_GREEN_REPORT, 0)})
        self.found: dict[str, list[bool]] = {}

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None = None,
        env: dict[str, str] | None = None,
    ) -> CommandOutput:
        self.found.setdefault(cmd[0], []).append((Path(cwd) / "src" / "code.py").is_file())
        if cmd[0] == "lint" and (Path(cwd) / "src").is_dir():
            shutil.rmtree(Path(cwd) / "src")
        return super().run(cmd, cwd, timeout_s, env)


def test_a_path_a_command_removed_is_back_before_the_next_ones_when_exists(
    tmp_path: Path,
) -> None:
    """The clone comes back before a control's path is looked at, not only before its command
    (A3 of the P7-C review): `unit` isn't skipped for what `lint` removed."""
    runner = _RemovingRunner()
    controls = (
        CommandControl(id="lint", level="L1", run="lint", report="exit-code"),
        CommandControl(
            id="unit", level="L2", run="unit", report="exit-code", when_exists="src/code.py"
        ),
    )
    verifier, req = _verify(tmp_path, runner, controls=controls)
    assert isinstance(verifier.vcs, FakeVcs)
    verifier.vcs.exported = ["src/code.py"]

    result = verifier.execute(req)

    assert result.ok is True
    assert runner.found == {"lint": [True], "unit": [True], "suite": [True]}
    assert control_summaries(result)["lint"]["restored"] == ["src/code.py"]


@pytest.mark.parametrize(
    ("proof", "kind"),
    [(_HELD, None), (WaitedProof(()), "L0-estado"), (WaitedProof(()), "L0-entorno")],
    ids=["retiene", "estado", "entorno"],
)
def test_a_verification_adds_what_its_second_run_used(
    tmp_path: Path, proof: WaitedProof, kind: str | None
) -> None:
    """F1c (0.38.3): the second run opens sessions of its own, also when it rejects."""
    verifier, req, _, runner = _with_service(tmp_path, _DB)
    runner.set_report("pytest", _OK, _BOTH_GREEN)
    req = replace(
        req,
        all_scenario_ids=("IVA-001", "IVA-002"),
        collateral_candidates=("IVA-002",),
        waits=_WAITS,
        person_waits=_WAITING,
    )
    used = (ServiceUse("api", starts=2), ServiceUse("db", starts=1))
    _second_run(verifier, WaitedOutcome(proof, kind, "x", used))

    result = verifier.execute(req)

    assert result.failed_at == kind
    assert result.services == (ServiceUse("api", starts=3, resets=1), ServiceUse("db", starts=1))


# The first control uses the service; the format, which Lictor may fix, comes after it.
_USES_API = replace(_DB, level="L1")


def _serving(verifier: VerifyAttempt, runner: FakeRunner) -> None:
    verifier.environment = PlainEnvironment(runner, services=(_API,))


def test_an_environment_changed_after_the_commands_keeps_what_the_services_did(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """O1 of the review of 0.38.3 A: the verification failed, and its session ran all the same."""
    verifier, req, environment, _ = _with_service(tmp_path, _DB)
    problems = iter([None, "manipulado"])
    monkeypatch.setattr(environment, "ensure", lambda _run_id: next(problems))

    result = verifier.execute(req)

    assert result.failed_at == "L0-entorno"
    assert result.services == (ServiceUse("api", starts=1, resets=1),)


def test_a_fixed_verification_adds_what_the_first_one_used(tmp_path: Path) -> None:
    runner = _Formatter()
    verifier, req, _ = _fixing(tmp_path, runner, controls=(_USES_API, _FORMAT))
    _serving(verifier, runner)

    result = verifier.execute(req)

    assert result.ok is True, result.condensed_error
    assert result.services == (ServiceUse("api", starts=2),)


def test_a_fix_that_changes_the_state_keeps_what_the_first_verification_used(
    tmp_path: Path,
) -> None:
    runner = _Formatter(tamper=tmp_path / ".lictor" / "seal.json")
    verifier, req, _ = _fixing(tmp_path, runner, controls=(_USES_API, _FORMAT))
    _serving(verifier, runner)

    result = verifier.execute(req)

    assert result.failed_at == "L0-estado"
    assert result.services == (ServiceUse("api", starts=1),)


# --- 0.39.0 (ADR-0031): a service Lictor doesn't start --------------------------------------

_NEEDS_APP = CommandControl("int", "L2", "int-check", "exit-code", needs=("app",))
_FAILS = CommandOutput(returncode=1, stdout="mal", stderr="")


def _with_app(
    tmp_path: Path, *controls: CommandControl, falls: Callable[[Sequence[str]], bool] | None = None
) -> tuple[VerifyAttempt, VerifyAttemptRequest, OutsideApp, ReportingRunner]:
    verifier, req, environment, runner = _with_service(tmp_path, *controls)
    app = OutsideApp(runner, falls)
    environment.runner = app
    environment.declared = (APP,)
    return verifier, replace(req, acceptance_needs=("app",)), app, runner


def test_a_service_from_outside_that_answers_lets_the_attempt_pass(tmp_path: Path) -> None:
    verifier, req, app, _ = _with_app(tmp_path, _NEEDS_APP)

    result = verifier.execute(req)

    assert result.ok is True
    assert result.external_pause is None
    assert app.probes == [True] * 4
    assert result.services == (ServiceUse("app", probes=4),)


def test_one_that_never_answered_pauses_and_blames_nobody(tmp_path: Path) -> None:
    verifier, req, app, runner = _with_app(tmp_path, _NEEDS_APP)
    app.up = False

    result = verifier.execute(replace(req, unanswered=Unanswered("app", "agent-tree")))

    assert (result.ok, result.failed_at) == (False, "external_service")
    assert result.external_pause is not None
    assert result.external_pause.remember is None
    assert all(call["cmd"][0] != "int-check" for call in runner.calls)


@pytest.mark.parametrize("order", ["int-check", "pytest"])
def test_a_command_that_fails_and_leaves_it_silent_is_remembered_then_paid(
    tmp_path: Path, order: str
) -> None:
    verifier, req, app, runner = _with_app(tmp_path, _NEEDS_APP, falls=lambda c: c[0] == order)
    runner.set_response("int-check", _FAILS if order == "int-check" else _OK)
    if order == "pytest":
        runner.set_report("pytest", _FAILS, _PASSED_XML)

    first = verifier.execute(req)
    app.up = True
    assert first.external_pause is not None
    remembered = first.external_pause.remember
    second = verifier.execute(replace(req, unanswered=remembered))

    assert remembered == Unanswered("app", "agent-tree")
    assert (second.ok, second.failed_at, second.external_pause) == (False, "acceptance", None)
    assert "dos veces con este mismo intento" in (second.condensed_error or "")


def test_another_tree_starts_the_count_again(tmp_path: Path) -> None:
    verifier, req, _, runner = _with_app(tmp_path, falls=lambda c: c[0] == "pytest")
    runner.set_report("pytest", _FAILS, _PASSED_XML)

    result = verifier.execute(replace(req, unanswered=Unanswered("app", "otro")))

    assert result.external_pause is not None


def test_a_control_that_passes_and_leaves_it_silent_stops_at_the_next(tmp_path: Path) -> None:
    verifier, req, _, _ = _with_app(tmp_path, _NEEDS_APP, falls=lambda c: c[0] == "int-check")

    result = verifier.execute(req)

    assert result.external_pause is not None
    assert result.external_pause.down.order == "int"
    assert result.external_pause.down.after is False
    assert result.external_pause.remember == Unanswered("app", "agent-tree")


def test_an_acceptance_that_passes_and_leaves_it_silent_is_green_and_counted(
    tmp_path: Path,
) -> None:
    verifier, req, _, _ = _with_app(tmp_path, falls=lambda c: c[0] == "pytest")

    result = verifier.execute(req)

    assert result.ok is True
    assert result.services[0].unanswered == 1


def test_a_failure_with_the_service_answering_is_the_attempts(tmp_path: Path) -> None:
    verifier, req, _, runner = _with_app(tmp_path, _NEEDS_APP)
    runner.set_response("int-check", _FAILS)

    result = verifier.execute(req)

    assert (result.failed_at, result.external_pause) == ("int", None)


def test_a_control_that_only_measures_pauses_nothing(tmp_path: Path) -> None:
    measured = replace(_NEEDS_APP, mode="measure")
    verifier, req, app, _ = _with_app(tmp_path, measured)
    app.up = False

    result = verifier.execute(replace(req, acceptance_needs=()))

    assert (result.ok, result.external_pause) == (True, None)


@pytest.mark.parametrize("again", [False, True])
def test_one_that_answered_the_first_pass_is_the_attempts_in_the_second(
    tmp_path: Path, again: bool
) -> None:
    """The acceptance passes and takes it down, and the second run, a session of its own, is the
    first to ask. Told as one that never answered, the attempt would never pay (O3 of P3)."""
    people = CommandControl("people", "L2", "people {out}", "junit", needs=("app",))
    verifier, req, app, runner = _with_app(tmp_path, people, falls=lambda c: c[0] == "pytest")
    skipped = '<skipped type="pytest.skip" message="lictor: espera a IVA-002"/>'
    case = f'<testcase classname="tests.people" name="test_b">{skipped}</testcase>'
    # One report for both: a report's path under `tmp_path` says «pytest» too.
    runner.set_report("pytest", _OK, _BOTH_GREEN.replace("</testsuite>", f"{case}</testsuite>"))
    seen = Unanswered("app", "agent-tree")

    result = verifier.execute(
        replace(
            req,
            all_scenario_ids=("IVA-001", "IVA-002"),
            collateral_candidates=("IVA-002",),
            waits=_WAITS,
            person_waits=_WAITING,
            unanswered=seen if again else None,
        )
    )

    assert app.probes[:4] == [True, True, True, False]
    assert not any(app.probes[4:]), "the second run found it down"
    assert len(app.probes) > 4
    assert result.ok is False
    if again:
        assert (result.failed_at, result.external_pause) == ("acceptance", None)
        assert "dos veces con este mismo intento" in (result.condensed_error or "")
    else:
        assert result.external_pause is not None
        assert result.external_pause.remember == seen


@pytest.mark.parametrize("again", [False, True])
def test_one_that_answered_before_lictors_fix_is_the_attempts_after_it(
    tmp_path: Path, again: bool
) -> None:
    """The verification of the fixed tree is another session of the same attempt's."""
    runner = _Formatter()
    runner.set_response("int-check", _OK)
    verifier, req, _ = _fixing(tmp_path, runner, controls=(_NEEDS_APP, _FORMAT))
    app = OutsideApp(runner, lambda c: c[0] == "int-check")
    verifier.environment = PlainEnvironment(app, services=(APP,))
    seen = Unanswered("app", req.tree or "")

    result = verifier.execute(replace(req, unanswered=seen if again else None))

    assert app.probes[:2] == [True, False]
    assert result.fixed is not None
    if again:
        assert (result.failed_at, result.external_pause) == ("acceptance", None)
    else:
        assert result.external_pause is not None
        assert result.external_pause.remember == seen
