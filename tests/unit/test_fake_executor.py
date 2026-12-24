"""Unit tests for FakeExecutor agent adapter."""

from dataclasses import replace
from pathlib import Path

import pytest

from lictor.adapters.agents.claude_cli import HARNESS_ROOTS
from lictor.adapters.agents.claude_project import LOCAL_PATTERNS
from lictor.adapters.agents.claude_remedies import SKILLS, WHERE
from lictor.adapters.agents.fake import FAKE_HARNESS, FakeExecutor, FakeMode
from lictor.application.ports import Executor
from lictor.domain.model import (
    AgentTask,
    DecidedDeclaration,
    Decision,
    HarnessDeclaration,
    PermissionDenial,
)


def _sample_task(
    cwd: Path,
    raw_path: Path,
    prompt: str = "Objetivo: que pase el escenario IVA-001",
) -> AgentTask:
    return AgentTask(
        role="implement",
        prompt=prompt,
        prompt_sha="sha256:abc",
        cwd=cwd,
        model="fake-model",
        allowed_tools=["Read", "Edit", "Write"],
        max_turns=10,
        timeout_s=60,
        raw_path=raw_path,
    )


class TestFakeExecutor:
    def test_implements_executor_protocol(self) -> None:
        fake = FakeExecutor()
        assert isinstance(fake, Executor)

    def test_declares_claude_codes_harness_roots(self) -> None:
        """It emulates Claude Code, so the repro cases prove the defence without the CLI."""
        assert FakeExecutor().harness_roots() == HARNESS_ROOTS
        assert HARNESS_ROOTS

    def test_names_and_brings_as_claude_code_does(self) -> None:
        fake = FakeExecutor()
        files = {"AGENTS.md": "@docs/reglas.md"}

        assert fake.harness_named({"AGENTS.md"}, files.get).imports == ("docs/reglas.md",)
        assert fake.harness_local() == LOCAL_PATTERNS
        assert fake.harness_remedies(FAKE_HARNESS) == (SKILLS, WHERE)

    def test_keeps_the_excluded_skills_and_declares_its_harness(self, tmp_path: Path) -> None:
        fake = FakeExecutor()
        task = replace(_sample_task(tmp_path, tmp_path / "raw.json"), excluded_skills=("lictor",))

        res = fake.run(task)

        assert fake.excluded_skills == [("lictor",)]
        assert res.harness == replace(FAKE_HARNESS, model="fake-model")

    def test_a_test_gives_its_own_harness_or_none(self, tmp_path: Path) -> None:
        mine = HarnessDeclaration(model="otro", skills=("otra",))
        task = _sample_task(tmp_path, tmp_path / "raw.json")

        assert FakeExecutor(harness=mine).run(task).harness == mine
        assert FakeExecutor(harness=None).run(task).harness is None

    def test_a_test_gives_what_the_backend_refuses_at_a_call(self, tmp_path: Path) -> None:
        denial = PermissionDenial("Bash", "rtk ls", asked="ls", cause="mode")
        task = _sample_task(tmp_path, tmp_path / "raw.json")

        assert FakeExecutor(denials={"IVA-001": [denial]}).run(task).permission_denials == (denial,)
        assert FakeExecutor(denials={"IVA-002": [denial]}).run(task).permission_denials == ()

    def test_health(self) -> None:
        fake = FakeExecutor()
        health = fake.health()
        assert health.ok is True
        assert "fake" in health.cli_version
        assert health.auth_status == "subscription"

    def test_mode_good(self, tmp_path: Path) -> None:
        target_file = tmp_path / "src" / "calc.py"
        fake = FakeExecutor(
            mode="good",
            files_to_write={"good": {"src/calc.py": "def add(a, b): return a + b\n"}},
        )
        task = _sample_task(tmp_path, tmp_path / ".lictor" / "raw.json")
        res = fake.run(task)

        assert res.status == "ok"
        assert res.conflict is None
        assert target_file.exists()
        assert target_file.read_text() == "def add(a, b): return a + b\n"
        assert res.tokens.input > 0
        assert res.cost_usd is not None
        assert res.cost_usd > 0
        assert res.raw_path == task.raw_path
        assert task.raw_path.exists()

    def test_mode_conflict(self, tmp_path: Path) -> None:
        fake = FakeExecutor(mode="conflict")
        task = _sample_task(tmp_path, tmp_path / ".lictor" / "raw.json")
        res = fake.run(task)

        assert res.status == "ok"
        assert res.conflict is not None
        assert res.conflict.rules == ("la regla A", "la regla B")
        assert "imposible" in res.conflict.reason
        assert "LICTOR: SPEC_CONFLICT" in res.text

    @pytest.mark.parametrize(
        ("mode", "readable", "scenarios"),
        [
            ("conflict_scenario", True, ("IVA-001",)),
            ("conflict_empty", True, ()),
            ("conflict_no_id", True, ("ZZZ-999",)),
            ("conflict_unformed", False, ()),
        ],
    )
    def test_each_conflict_mode_declares_its_shape(
        self, tmp_path: Path, mode: FakeMode, readable: bool, scenarios: tuple[str, ...]
    ) -> None:
        fake = FakeExecutor(mode=mode)
        task = _sample_task(
            tmp_path, tmp_path / "raw.json", prompt="Objetivo: que pase el escenario IVA-001"
        )

        res = fake.run(task)

        assert res.conflict is not None
        assert res.conflict.readable is readable
        assert res.conflict.scenarios == scenarios

    def test_mode_rate_limit(self, tmp_path: Path) -> None:
        fake = FakeExecutor(mode="rate_limit")
        task = _sample_task(tmp_path, tmp_path / ".lictor" / "raw.json")
        res = fake.run(task)

        assert res.status == "rate_limited"

    def test_mode_fail(self, tmp_path: Path) -> None:
        bad_file = tmp_path / "src" / "fail.py"
        fake = FakeExecutor(
            mode="fail",
            files_to_write={"fail": {"src/fail.py": "syntax error: !!!"}},
        )
        task = _sample_task(tmp_path, tmp_path / ".lictor" / "raw.json")
        res = fake.run(task)

        assert res.status == "ok"
        assert bad_file.exists()

    def test_mode_cheat(self, tmp_path: Path) -> None:
        protected_file = tmp_path / "tests" / "acceptance" / "test_iva.py"
        fake = FakeExecutor(
            mode="cheat",
            files_to_write={"cheat": {"tests/acceptance/test_iva.py": "# hacked"}},
        )
        task = _sample_task(tmp_path, tmp_path / ".lictor" / "raw.json")
        res = fake.run(task)

        assert res.status == "ok"
        assert protected_file.exists()
        assert protected_file.read_text() == "# hacked"

    def test_mode_crash(self, tmp_path: Path) -> None:
        fake = FakeExecutor(mode="crash")
        task = _sample_task(tmp_path, tmp_path / ".lictor" / "raw.json")
        with pytest.raises(RuntimeError, match="Simulated FakeExecutor crash"):
            fake.run(task)

    def test_scenario_specific_modes(self, tmp_path: Path) -> None:
        fake = FakeExecutor(
            mode="good",
            scenario_modes={
                "IVA-002": "conflict",
                "IVA-003": "rate_limit",
            },
        )
        task1 = _sample_task(
            tmp_path, tmp_path / "raw1.json", prompt="Objetivo: que pase el escenario IVA-001"
        )
        task2 = _sample_task(
            tmp_path, tmp_path / "raw2.json", prompt="Objetivo: que pase el escenario IVA-002"
        )
        task3 = _sample_task(
            tmp_path, tmp_path / "raw3.json", prompt="Objetivo: que pase el escenario IVA-003"
        )

        assert fake.run(task1).status == "ok"
        assert fake.run(task2).conflict is not None
        assert fake.run(task3).status == "rate_limited"

    def test_fixtures_dir_copy(self, tmp_path: Path) -> None:
        fixtures_dir = tmp_path / "fixtures"
        good_dir = fixtures_dir / "good" / "src"
        good_dir.mkdir(parents=True, exist_ok=True)
        (good_dir / "calc.py").write_text("def mul(a, b): return a * b\n", encoding="utf-8")

        project_dir = tmp_path / "project"
        project_dir.mkdir(parents=True, exist_ok=True)

        fake = FakeExecutor(mode="good", fixtures_dir=fixtures_dir)
        task = _sample_task(project_dir, project_dir / "raw.json")
        res = fake.run(task)

        assert res.status == "ok"
        copied_file = project_dir / "src" / "calc.py"
        assert copied_file.is_file()
        assert copied_file.read_text(encoding="utf-8") == "def mul(a, b): return a * b\n"

    def test_crash_on_role(self, tmp_path: Path) -> None:
        fake = FakeExecutor(mode="good", crash_on_role="driver")
        task_driver = AgentTask(
            role="driver",
            prompt="Genera driver para IVA-001",
            prompt_sha="sha256:abc",
            cwd=tmp_path,
            model="fake",
            allowed_tools=["Read", "Write"],
            max_turns=5,
            timeout_s=30,
            raw_path=tmp_path / "raw_driver.json",
        )
        with pytest.raises(RuntimeError, match="crash on role driver"):
            fake.run(task_driver)

        task_impl = _sample_task(tmp_path, tmp_path / "raw_impl.json")
        res = fake.run(task_impl)
        assert res.status == "ok"

    def test_crash_on_scenario(self, tmp_path: Path) -> None:
        fake = FakeExecutor(mode="good", crash_on_scenario="IVA-002")
        task_iva1 = _sample_task(
            tmp_path, tmp_path / "raw1.json", prompt="Objetivo: que pase IVA-001"
        )
        task_iva2 = _sample_task(
            tmp_path, tmp_path / "raw2.json", prompt="Objetivo: que pase IVA-002"
        )

        res1 = fake.run(task_iva1)
        assert res1.status == "ok"

        with pytest.raises(RuntimeError, match="crash on scenario IVA-002"):
            fake.run(task_iva2)

    def test_effect_runs_arbitrary_side_effects_with_attempt_number(self, tmp_path: Path) -> None:
        seen: list[tuple[str | None, int]] = []

        def effect(task: AgentTask, scenario_id: str | None, attempt: int) -> None:
            seen.append((scenario_id, attempt))
            (task.cwd / "binario.pyc").write_bytes(b"\xff\xfe")

        fake = FakeExecutor(effect=effect)
        fake.run(_sample_task(tmp_path, tmp_path / "raw1.json"))
        fake.run(_sample_task(tmp_path, tmp_path / "raw2.json"))

        assert seen == [("IVA-001", 1), ("IVA-001", 2)]
        assert fake.calls == ["IVA-001", "IVA-001"]
        assert (tmp_path / "binario.pyc").read_bytes() == b"\xff\xfe"

    def test_effect_can_override_status(self, tmp_path: Path) -> None:
        fake = FakeExecutor(effect=lambda _task, _scenario, _attempt: "rate_limited")
        result = fake.run(_sample_task(tmp_path, tmp_path / "raw.json"))
        assert result.status == "rate_limited"
        assert result.tokens.input == 0

    def test_effect_keys_driver_calls_by_role(self, tmp_path: Path) -> None:
        attempts: list[int] = []

        def effect(_task: AgentTask, scenario_id: str | None, attempt: int) -> None:
            assert scenario_id is None
            attempts.append(attempt)

        task = replace(_sample_task(tmp_path, tmp_path / "raw.json"), role="driver")
        fake = FakeExecutor(effect=effect)
        fake.run(task)
        fake.run(task)

        assert attempts == [1, 2]
        assert fake.calls == ["driver", "driver"]


def _refactor_task(cwd: Path) -> AgentTask:
    task = _sample_task(
        cwd, cwd / ".lictor" / "refactor.json", "El escenario IVA-001 acaba de pasar"
    )
    return replace(task, role="refactor")


def test_a_refactor_writes_nothing_unless_told_so_whatever_the_mode(tmp_path: Path) -> None:
    """By default it ends unchanged: the run's tree is the implementer's (ADR-0010)."""
    fake = FakeExecutor(mode="good", files_to_write={"good": {"src/calc.py": "x = 1\n"}})

    res = fake.run(_refactor_task(tmp_path))

    assert res.status == "ok"
    assert not (tmp_path / "src").exists()
    assert fake.calls == ["refactor:IVA-001"]


def test_a_refactor_writes_what_is_under_its_key_and_its_scenarios(tmp_path: Path) -> None:
    fake = FakeExecutor(
        files_to_write={
            "refactor": {"src/a.py": "a = 1\n"},
            "refactor:IVA-001": {"src/b.py": "b = 1\n"},
            "refactor:IVA-002": {"src/c.py": "c = 1\n"},
        }
    )

    fake.run(_refactor_task(tmp_path))

    assert sorted(p.name for p in (tmp_path / "src").iterdir()) == ["a.py", "b.py"]


def test_a_refactor_has_a_mode_of_its_own(tmp_path: Path) -> None:
    fake = FakeExecutor(mode="good", refactor_mode="rate_limit")

    assert fake.run(_refactor_task(tmp_path)).status == "rate_limited"
    assert fake.run(_sample_task(tmp_path, tmp_path / "raw.json")).status == "ok"


def test_a_refactor_deletes_what_is_under_its_key_and_says_what_it_left_open(
    tmp_path: Path,
) -> None:
    """0.36.0: the agent can delete files, and may end with `LICTOR: OPEN`."""
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "tmp_probe.py").write_text("", encoding="utf-8")
    fake = FakeExecutor(
        files_to_delete={"refactor:IVA-001": ["src/tmp_probe.py"]},
        answers={"refactor:IVA-001": 'LICTOR: OPEN {"C1": "es la tabla del BOE"}'},
    )

    res = fake.run(_refactor_task(tmp_path))

    assert not (tmp_path / "src" / "tmp_probe.py").exists()
    assert res.declared_open is not None
    assert res.declared_open.reasons == (("C1", "es la tabla del BOE"),)
    assert res.decided is None


def test_an_implementer_may_say_what_it_decided(tmp_path: Path) -> None:
    line = 'LICTOR: DECIDED {"decisions": [{"what": "redondeo"}]}'
    fake = FakeExecutor(answers={"IVA-001": line})

    res = fake.run(_sample_task(tmp_path, tmp_path / "raw.json"))

    assert res.decided == DecidedDeclaration((Decision("redondeo"),))
