"""How long each control took across a run's verifications (S14)."""

from lictor.domain.durations import ControlDurations, Durations

_SECOND = 1000


def test_each_control_has_its_runs_median_p95_and_max() -> None:
    durations = Durations()
    for seconds in (1, 2, 3, 4, 5, 6, 7, 8, 9, 100):
        durations.add("unit", seconds * _SECOND)
    durations.add("lint", 2 * _SECOND)

    assert durations.stats() == [
        ControlDurations("lint", 1, 2 * _SECOND, 2 * _SECOND, 2 * _SECOND),
        ControlDurations("unit", 10, 5 * _SECOND, 100 * _SECOND, 100 * _SECOND),
    ]


def test_the_p95_is_the_nearest_rank() -> None:
    durations = Durations()
    for ms in range(1, 101):
        durations.add("unit", ms)

    [unit] = durations.stats()
    assert (unit.median_ms, unit.p95_ms, unit.max_ms) == (50, 95, 100)


def test_the_table_names_each_control_in_seconds_and_nothing_says_so() -> None:
    durations = Durations()
    durations.add("acceptance", 61 * _SECOND)
    durations.add("unit", 3 * _SECOND)

    assert durations.lines() == [
        "| Control | Ejecuciones | Mediana | p95 | Máximo |",
        "|---|---|---|---|---|",
        "| acceptance | 1 | 1 min 1 s | 1 min 1 s | 1 min 1 s |",
        "| unit | 1 | 3 s | 3 s | 3 s |",
    ]
    assert Durations().lines() == ["- *Ningún control ejecutado.*"]
