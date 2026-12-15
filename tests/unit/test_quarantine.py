from unittest.mock import MagicMock

from lictor.application.ports import Clock, EventLog
from lictor.application.usecases.quarantine import Quarantine, QuarantineRequest
from lictor.domain.model import Event, ScenarioId


def test_quarantine_emits_event() -> None:
    event_log = MagicMock(spec=EventLog)
    clock = MagicMock(spec=Clock)
    clock.now_iso.return_value = "2026-10-30T14:10:00Z"

    use_case = Quarantine(event_log=event_log, clock=clock)
    req = QuarantineRequest(
        scenario_id="IVA-002",
        run_id="20261030-140000-abcd",
        reason="intentos agotados",
        details="3 failed verification attempts",
    )

    result = use_case.execute(req)

    assert result.scenario_id == "IVA-002"
    assert result.reason == "intentos agotados"
    event_log.append.assert_called_once()
    event = event_log.append.call_args[0][0]
    assert isinstance(event, Event)
    assert event.type == "lictor.scenario.quarantined.v1"
    assert event.scenarioid == "IVA-002"
    assert event.data["reason"] == "intentos agotados"
    assert event.data["details"] == "3 failed verification attempts"
    assert event.data["last_error"] == "3 failed verification attempts"


def test_quarantine_event_without_details_and_from_a_scenario_id() -> None:
    event_log = MagicMock(spec=EventLog)
    clock = MagicMock(spec=Clock)
    clock.now_iso.return_value = "2026-10-30T14:10:00Z"
    req = QuarantineRequest(
        scenario_id=ScenarioId("IVA-002"), run_id="R7", reason="spec_conflict", details=None
    )

    result = Quarantine(event_log=event_log, clock=clock).execute(req)

    assert result.scenario_id == "IVA-002"
    event = event_log.append.call_args[0][0]
    assert (event.runid, event.scenarioid) == ("R7", "IVA-002")
    assert (event.data["details"], event.data["last_error"]) == ("", "")


def test_the_quarantine_event_records_whether_the_then_never_moved_from_the_red() -> None:
    """S69: a fact for the passes, the same whatever the reason."""
    event_log = MagicMock(spec=EventLog)
    clock = MagicMock(spec=Clock)
    clock.now_iso.return_value = "2026-10-30T14:10:00Z"
    use_case = Quarantine(event_log=event_log, clock=clock)

    use_case.execute(QuarantineRequest("IVA-001", "R7", "intentos agotados", "x", same_as_red=True))
    use_case.execute(QuarantineRequest("IVA-002", "R7", "intentos agotados", "x"))

    [same, moved] = [call.args[0] for call in event_log.append.call_args_list]
    assert same.data["same_as_red"] is True
    assert moved.data["same_as_red"] is False


def test_the_quarantine_event_keeps_the_idle_attempts_and_the_agents_answer() -> None:
    """0.36.0: the count and the answer go in the event; the report never reads `runs/`."""
    event_log = MagicMock(spec=EventLog)
    clock = MagicMock(spec=Clock)
    clock.now_iso.return_value = "2026-12-15T10:00:00Z"
    use_case = Quarantine(event_log=event_log, clock=clock)

    use_case.execute(
        QuarantineRequest("A-1", "R", "sin_cambios", "x", idle_attempts=2, answer="¿A o B?")
    )
    use_case.execute(QuarantineRequest("A-2", "R", "intentos agotados", "x"))

    [idle, plain] = [call.args[0] for call in event_log.append.call_args_list]
    assert (idle.data["idle_attempts"], idle.data["answer"]) == (2, "¿A o B?")
    assert "idle_attempts" not in plain.data
    assert "answer" not in plain.data
