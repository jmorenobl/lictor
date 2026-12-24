"""Unit tests for domain models (Tramo 2)."""

from pathlib import Path
from typing import cast

import pytest

from lictor.domain.entry_points import Entered, EntryFacts
from lictor.domain.errors import ExitCode, PreconditionError, SpecError
from lictor.domain.model import (
    AGENT_ROLES,
    GHERKIN_UNREAD_PROPERTY,
    INTERFACE_ENTRY_PROPERTY,
    AgentResult,
    AgentRole,
    AgentTask,
    CommandOutput,
    ConflictDeclaration,
    Event,
    GivenReport,
    Health,
    ModelChoice,
    MutationScore,
    RoleModels,
    Scenario,
    ScenarioId,
    Statement,
    StepCounts,
    TestCaseResult,
    Tokens,
    Totals,
    TreeChange,
    TurnLimits,
    UndefinedStep,
    role_text,
    statements_from_text,
    statements_text,
    step_property,
    undefined_steps_from_text,
)


def _set_attr(obj: object, name: str, val: object) -> None:
    setattr(obj, name, val)


class TestScenarioId:
    def test_valid_scenario_ids(self) -> None:
        sid1 = ScenarioId("IVA-001")
        assert sid1.value == "IVA-001"
        assert sid1.tag == "@IVA-001"
        assert sid1.normalized == "iva_001"
        assert str(sid1) == "IVA-001"

        sid2 = ScenarioId.from_tag("@AUTH-42")
        assert sid2.value == "AUTH-42"
        assert sid2.tag == "@AUTH-42"
        assert sid2.normalized == "auth_42"

        sid3 = ScenarioId("@CHECKOUT2-999")
        assert sid3.value == "CHECKOUT2-999"
        assert sid3.normalized == "checkout2_999"

    def test_invalid_scenario_ids_raise_value_error(self) -> None:
        invalid_ids = [
            "",
            "iva-001",
            "@iva-001",
            "123-1",
            "@123-1",
            "IVA_001",
            "@IVA_001",
            "@IVA",
            "IVA-",
            "@-001",
            "iva_001",
            "@IVA-001-extra",
        ]
        for item in invalid_ids:
            with pytest.raises(SpecError) as exc_info:
                ScenarioId(item)
            assert exc_info.value.exit_code == ExitCode.PRECONDITION
            assert isinstance(exc_info.value, (PreconditionError, ValueError))

            with pytest.raises(SpecError):
                ScenarioId.from_tag(item)

        with pytest.raises(SpecError, match="must be a string"):
            ScenarioId(123)  # type check violation in runtime

    def test_scenario_id_immutability_and_equality(self) -> None:
        sid1 = ScenarioId("IVA-001")
        sid2 = ScenarioId("IVA-001")
        sid3 = ScenarioId("IVA-002")
        assert sid1 == sid2
        assert sid1 != sid3
        assert hash(sid1) == hash(sid2)

        with pytest.raises((AttributeError, TypeError)):
            _set_attr(sid1, "value", "IVA-002")


class TestScenario:
    def test_scenario_creation_and_fields(self) -> None:
        sid = ScenarioId("IVA-001")
        sc = Scenario(id=sid, name="IVA general", file="features/iva.feature", line=3)
        assert sc.id == sid
        assert sc.name == "IVA general"
        assert sc.file == "features/iva.feature"
        assert sc.line == 3

    def test_scenario_with_string_id(self) -> None:
        sc = Scenario(id="IVA-001", name="IVA general", file="features/iva.feature", line=3)
        assert isinstance(sc.id, ScenarioId)
        assert sc.id.value == "IVA-001"

    def test_scenario_immutability(self) -> None:
        sc = Scenario(
            id=ScenarioId("IVA-001"),
            name="IVA general",
            file="features/iva.feature",
            line=3,
        )
        with pytest.raises((AttributeError, TypeError)):
            _set_attr(sc, "name", "Other")


class TestTokens:
    def test_tokens_defaults_and_addition(self) -> None:
        t0 = Tokens()
        assert t0.input == 0
        assert t0.output == 0
        assert t0.cache_read == 0
        assert t0.cache_write == 0

        t1 = Tokens(input=10, output=20, cache_read=30, cache_write=40)
        t2 = Tokens(input=1, output=2, cache_read=3, cache_write=4)
        t3 = t1 + t2

        assert t3.input == 11
        assert t3.output == 22
        assert t3.cache_read == 33
        assert t3.cache_write == 44

    def test_tokens_immutability(self) -> None:
        t = Tokens(input=5)
        with pytest.raises((AttributeError, TypeError)):
            _set_attr(t, "input", 10)


class TestTotals:
    def test_totals_accumulation(self) -> None:
        totals = Totals()
        assert totals.tokens == Tokens(0, 0, 0, 0)
        assert totals.cost_usd == 0.0
        assert totals.agent_duration_ms == 0
        assert totals.verify_duration_ms == 0

        totals = totals.add_agent(
            tokens=Tokens(input=100, output=50, cache_read=200, cache_write=10),
            cost_usd=0.05,
            duration_ms=1200,
        )
        assert totals.tokens.input == 100
        assert totals.tokens.output == 50
        assert totals.tokens.cache_read == 200
        assert totals.tokens.cache_write == 10
        assert totals.cost_usd == 0.05
        assert totals.agent_duration_ms == 1200
        assert totals.verify_duration_ms == 0

        totals = totals.add_verify(duration_ms=300)
        assert totals.verify_duration_ms == 300

        t_other = Totals(
            tokens=Tokens(input=50, output=25, cache_read=100, cache_write=5),
            cost_usd=0.02,
            agent_duration_ms=500,
            verify_duration_ms=100,
        )
        combined = totals + t_other
        assert combined.tokens.input == 150
        assert combined.tokens.output == 75
        assert round(combined.cost_usd, 4) == 0.07
        assert combined.agent_duration_ms == 1700
        assert combined.verify_duration_ms == 400


class TestAgentTaskAndResult:
    def test_agent_task_creation(self, tmp_path: Path) -> None:
        raw_path = tmp_path / "raw.json"
        task = AgentTask(
            role="implement",
            prompt="Implement IVA calculator",
            prompt_sha="sha256:abcdef",
            cwd=tmp_path,
            model="claude-3-5-sonnet",
            allowed_tools=["Read", "Edit", "Write"],
            max_turns=40,
            timeout_s=1800,
            raw_path=raw_path,
        )
        assert task.role == "implement"
        assert task.allowed_tools == ("Read", "Edit", "Write")

    def test_agent_result_creation_and_defaults(self, tmp_path: Path) -> None:
        raw_path = tmp_path / "raw.json"
        res = AgentResult(
            status="ok",
            conflict=None,
            text="Completed successfully",
            session_id="sess-123",
            turns=2,
            duration_ms=1500,
            tokens=Tokens(input=100, output=50),
            cost_usd=0.015,
            cost_kind="notional_subscription",
            raw_path=raw_path,
        )
        assert res.status == "ok"
        assert res.conflict is None
        assert res.cost_kind == "notional_subscription"
        assert res.tokens.input == 100

    def test_agent_result_conflict(self) -> None:
        declared = ConflictDeclaration("Contradiction in tax brackets", readable=False)
        res = AgentResult(
            status="ok",
            conflict=declared,
            text="LICTOR: SPEC_CONFLICT Contradiction in tax brackets",
        )
        assert res.conflict == declared


class TestHealth:
    def test_health_model(self) -> None:
        h1 = Health(ok=True, cli_version="2.1.312", auth_status="subscription")
        assert h1.ok is True
        assert h1.cli_version == "2.1.312"
        assert h1.auth_status == "subscription"
        assert h1.message is None

        h2 = Health(ok=False, cli_version="", auth_status="none", message="CLI not found")
        assert h2.ok is False
        assert h2.message == "CLI not found"


class TestEvent:
    def test_cloudevents_serialization(self) -> None:
        evt = Event(
            id="evt-1",
            type="lictor.agent.finished.v1",
            source="lictor/0.1.0",
            time="2026-10-30T12:00:00Z",
            runid="20261030-120000-a1b2",
            scenarioid="IVA-001",
            data={"status": "ok", "role": "implement"},
        )
        d = evt.to_dict()
        assert d["specversion"] == "1.0"
        assert d["id"] == "evt-1"
        assert d["type"] == "lictor.agent.finished.v1"
        assert d["source"] == "lictor/0.1.0"
        assert d["time"] == "2026-10-30T12:00:00Z"
        assert d["runid"] == "20261030-120000-a1b2"
        assert d["scenarioid"] == "IVA-001"
        assert d["data"] == {"status": "ok", "role": "implement"}

        restored = Event.from_dict(d)
        assert restored == evt


def test_scenario_spec_hash_defaults_to_empty() -> None:
    scenario = Scenario(id=ScenarioId("IVA-001"), name="General", file="f", line=1)
    assert scenario.spec_hash == ""
    hashed = Scenario(ScenarioId("IVA-001"), "G", "f", 1, spec_hash="sha256:x")
    assert hashed.spec_hash == "sha256:x"


def test_test_case_reads_the_properties_lictor_names() -> None:
    case = TestCaseResult(
        name="test_iva_001",
        properties={
            "lictor.failure": "not_implemented",
            "lictor.origin": "src/iva/__init__.py",
            "lictor.scenario": "IVA-001 lento",
            "lictor.feature": "features/iva.feature",
            "lictor.frame": "tests/acceptance/test_iva.py",
            "lictor.line": "41",
            "lictor.interface.calls": "3",
            "lictor.interface.altered": "12",
        },
    )

    assert case.failure_kind == "not_implemented"
    assert case.origin == "src/iva/__init__.py"
    assert case.scenario_tags == ("IVA-001", "lento")
    assert case.feature == "features/iva.feature"
    assert (case.frame, case.frame_line) == ("tests/acceptance/test_iva.py", 41)
    assert (case.interface_calls, case.interface_altered) == (3, 12)


def test_test_case_without_properties_reports_nothing() -> None:
    case = TestCaseResult(name="test_iva_001")
    assert (case.failure_kind, case.origin, case.scenario_tags, case.feature) == ("", "", (), "")
    assert (case.frame, case.interface_calls, case.interface_altered) == ("", 0, 0)
    assert case.frame_line is None


@pytest.mark.parametrize("value", ["-1", "1.5", "", " 2", "٣", "dos"])
def test_a_count_that_isn_t_a_plain_number_counts_as_nothing(value: str) -> None:
    case = TestCaseResult(name="t", properties={"lictor.interface.calls": value})

    assert case.interface_calls == 0


def test_command_output_is_not_timed_out_by_default() -> None:
    assert CommandOutput(returncode=0, stdout="", stderr="").timed_out is False


def test_mutation_score_starts_empty() -> None:
    assert MutationScore() == MutationScore(0, 0, 0, 0, 0, 0, 0, 0, 0.0)


def test_command_output_started_by_default() -> None:
    assert CommandOutput(returncode=0, stdout="", stderr="").started is True


def test_agent_result_has_no_cli_version_by_default() -> None:
    assert AgentResult(status="ok").cli_version == ""


def test_a_tree_change_tells_a_deleted_path() -> None:
    assert TreeChange("a.py", "000000", "100644").is_deleted is True
    assert TreeChange("a.py", "100644", "100644").is_deleted is False


def test_a_tree_change_tells_a_path_head_didnt_have() -> None:
    assert TreeChange("a.py", "100644", "000000").is_new is True
    assert TreeChange("a.py", "100644", "100644").is_new is False
    assert TreeChange("a.py", "000000", "100644").is_new is False


@pytest.mark.parametrize(
    ("value", "step"),
    [("given", "given"), ("when", "when"), ("then", "then"), ("", None), ("and", None)],
)
def test_a_case_names_the_step_its_failure_was_raised_in(value: str, step: str | None) -> None:
    assert TestCaseResult("t", properties={"lictor.step": value}).failed_step == step
    assert TestCaseResult("t").failed_step is None


def test_the_impostor_s_counts_split_by_step_and_what_no_step_holds() -> None:
    case = TestCaseResult(
        "t",
        properties={
            "lictor.interface.calls": "7",
            "lictor.interface.calls.given": "3",
            "lictor.interface.calls.when": "1",
            "lictor.interface.calls.then": "2",
            "lictor.interface.altered.then": "x",
            "lictor.interface.altered_none": "2",
        },
    )

    assert case.interface_by_step("calls") == StepCounts(given=3, when=1, then=2, outside=1)
    assert case.interface_by_step("altered") == StepCounts()
    assert case.interface_altered_none == 2


def test_a_total_below_its_steps_leaves_nothing_outside() -> None:
    case = TestCaseResult(
        "t",
        properties={"lictor.interface.calls": "1", "lictor.interface.calls.then": "2"},
    )

    assert case.interface_by_step("calls") == StepCounts(then=2)


def test_what_happened_from_the_when_on_leaves_the_givens_out() -> None:
    assert StepCounts(given=5, when=1, then=2, outside=9).from_when == 3
    assert step_property("lictor.interface.calls", "then") == "lictor.interface.calls.then"


def test_statements_read_back_as_they_were_written() -> None:
    chain = (
        Statement("tests/a.py", 10, frozenset({12, 15})),
        Statement("c:/tests/b.py", 3),
    )

    text = statements_text(chain)

    assert text == "tests/a.py:10:12,15;c:/tests/b.py:3:"
    assert statements_from_text(text) == chain


@pytest.mark.parametrize(
    ("text", "kept"),
    [
        ("a.py:1:;:2:;b.py:3:", 1),  # no path
        ("a.py:1:;b.py:٣:", 1),  # a digit that isn't ASCII
        ("a.py:1:;b.py:-3:", 1),
        ("a.py:1:;b.py", 1),
        ("", 0),
    ],
)
def test_statements_stop_at_the_first_not_said_whole(text: str, kept: int) -> None:
    assert len(statements_from_text(text)) == kept


@pytest.mark.parametrize(("role", "limit"), [("driver", 100), ("implement", 80), ("refactor", 40)])
def test_each_role_has_its_own_turn_limit(role: AgentRole, limit: int) -> None:
    assert TurnLimits().for_role(role) == limit


def test_a_role_takes_its_own_turn_limit_and_no_other() -> None:
    limits = TurnLimits(driver=7, implement=8, refactor=9)
    roles: tuple[AgentRole, ...] = ("driver", "implement", "refactor")

    assert [limits.for_role(role) for role in roles] == [7, 8, 9]


def test_a_role_takes_its_own_model_and_effort_and_no_other() -> None:
    models = RoleModels(
        driver=ModelChoice("m-d-1", "max"),
        implement=ModelChoice("m-i-1"),
        refactor=ModelChoice("m-r-1", "low"),
    )

    assert [models.for_role(role) for role in AGENT_ROLES] == [
        ModelChoice("m-d-1", "max"),
        ModelChoice("m-i-1", None),
        ModelChoice("m-r-1", "low"),
    ]


def test_a_role_is_named_by_its_text_and_an_unknown_one_by_itself() -> None:
    assert [role_text(role) for role in AGENT_ROLES] == ["driver", "implementación", "refactor"]
    assert role_text("otro") == "otro"


def test_a_case_reads_the_undefined_steps_of_its_scenario() -> None:
    case = TestCaseResult(
        "t", properties={"lictor.undefined_step": '[["Cuando", 47, "calculo"], ["Y", 48, "x"]]'}
    )

    assert case.undefined_steps == (
        UndefinedStep("Cuando", 47, "calculo"),
        UndefinedStep("Y", 48, "x"),
    )
    assert str(case.undefined_steps[0]) == "«Cuando calculo» (línea 47)"
    assert TestCaseResult("t").undefined_steps == ()


@pytest.mark.parametrize(
    "text", ["", "no json", "{}", '[["Cuando", "47", "x"]]', '[["Cuando", 47]]', "[3]"]
)
def test_undefined_steps_out_of_their_shape_are_none(text: str) -> None:
    assert undefined_steps_from_text(text) == ()


# What each value says of itself, read whole (mutation margin, 0.38.2).


def test_a_scenario_id_that_isnt_text_names_its_type() -> None:
    with pytest.raises(SpecError) as raised:
        ScenarioId(cast(str, 7))

    assert str(raised.value) == "Scenario ID must be a string, got int"


@pytest.mark.parametrize("value", ["@iva-1", "iva-1"])
def test_an_invalid_scenario_id_or_tag_is_named_in_its_error(value: str) -> None:
    with pytest.raises(SpecError) as raised:
        ScenarioId(value)

    assert str(raised.value) == f"Invalid scenario ID or tag: {value!r}"


def test_from_tag_takes_only_a_tag() -> None:
    with pytest.raises(SpecError) as raised:
        ScenarioId.from_tag("IVA-001")

    assert str(raised.value) == "Invalid scenario ID or tag: 'IVA-001'"
    assert ScenarioId.from_tag(" @IVA-001 ").value == "IVA-001"


def test_an_agent_call_keeps_the_verification_time_and_adds_no_unknown_cost() -> None:
    totals = Totals(cost_usd=2.0, verify_duration_ms=5).add_agent(Tokens(input=1), None, 3)

    assert totals == Totals(Tokens(input=1), 2.0, 3, 5)


def test_an_agent_task_holds_its_sequences_as_tuples_and_its_paths_as_paths() -> None:
    task = AgentTask(
        role="implement",
        prompt="p",
        prompt_sha="s",
        cwd=cast(Path, "copia"),
        model="m",
        allowed_tools=["Read"],
        max_turns=1,
        timeout_s=1,
        raw_path=cast(Path, "raw.jsonl"),
        due=["IVA-001"],
        excluded_skills=["lictor"],
    )

    assert task.allowed_tools == ("Read",)
    assert task.excluded_skills == ("lictor",)
    assert task.due == ("IVA-001",)
    assert task.cwd == Path("copia")
    assert task.raw_path == Path("raw.jsonl")


def test_a_given_report_without_properties_says_nothing() -> None:
    assert GivenReport.of({}) == GivenReport()
    assert TestCaseResult("t").given == GivenReport()


@pytest.mark.parametrize(
    "entries",
    ['["abc"]', '[["a", "b"]]', "[[1, 2, 3]]", '[["a", "b", 3]]', '{"a": 1}', "no es json"],
)
def test_only_whole_step_values_are_read(entries: str) -> None:
    case = TestCaseResult("t", properties={GHERKIN_UNREAD_PROPERTY: entries})

    assert case.gherkin_unread == ()


def test_a_reported_list_is_empty_when_the_plugin_didnt_report_it() -> None:
    case = TestCaseResult("t")

    assert case.interface_trace == ()
    assert case.gherkin_alterable == ()
    assert case.interface_entries(("given", "when", "then")) == ()


def test_interface_entries_split_the_libraries_by_comma() -> None:
    case = TestCaseResult(
        "t",
        properties={
            step_property(INTERFACE_ENTRY_PROPERTY, "when"): "b,a",
            step_property(INTERFACE_ENTRY_PROPERTY, "then"): "c, d",
        },
    )

    assert case.interface_entries(("when",)) == ("a", "b")
    assert case.interface_entries(("then",)) == (" d", "c")


def test_the_entry_points_a_test_reports_are_its_facts() -> None:
    case = TestCaseResult(
        "t",
        properties={
            "lictor.interface.entered": "-1::cli,2:when:api",
            "lictor.interface.last_step": "12",
            "lictor.interface.entries": "cli:envuelta,api:fija",
        },
    )

    entered = (Entered(-1, "", "cli"), Entered(2, "when", "api"))
    assert case.interface_entered == entered
    assert case.entry_facts() == EntryFacts(entered, 12)
    assert case.interface_entry_states == {"cli": "envuelta", "api": "fija"}


@pytest.mark.parametrize("last", ["-1", "", "x", "²", "1x"])
def test_a_test_whose_steps_never_began_has_facts_with_no_step(last: str) -> None:
    case = TestCaseResult("t", properties={"lictor.interface.last_step": last})

    assert case.entry_facts() == EntryFacts((), -1)


def test_a_test_nothing_observed_has_no_entry_facts() -> None:
    case = TestCaseResult("t", properties={"lictor.interface.entered": "0:when:cli"})

    assert case.entry_facts() is None
    assert (case.interface_last_step, case.interface_entry_states) == (-1, {})


def test_an_event_read_back_keeps_its_spec_version_and_absent_ids() -> None:
    base = {"id": "1", "source": "s", "type": "t", "time": "now"}

    assert Event.from_dict({**base, "data": ["x"]}) == Event("1", "t", "s", "now", {})
    assert Event.from_dict({**base, "data": {}, "specversion": "0.3"}).specversion == "0.3"
    read = Event.from_dict({**base, "data": {}, "runid": "r", "scenarioid": "IVA-001"})
    assert (read.runid, read.scenarioid) == ("r", "IVA-001")
