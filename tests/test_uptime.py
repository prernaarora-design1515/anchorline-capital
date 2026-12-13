"""Staleness alert and schedule measurement: gaps between ticks while the US market is open."""

from datetime import datetime, timedelta, timezone

from anchorline.scheduler.uptime import gap_stats, market_gaps

O = datetime(2026, 12, 15, 14, 30, tzinfo=timezone.utc)  # 09:30 ET
C = datetime(2026, 12, 15, 21, 0, tzinfo=timezone.utc)   # 16:00 ET
M = lambda n: timedelta(minutes=n)  # noqa: E731


def test_regular_ticks_have_no_gaps():
    ticks = [O - M(3) + M(5 * i) for i in range(80)]
    assert market_gaps(ticks, [(O, C)], O - M(60), C + M(60)) == []


def test_a_20_minute_outage_in_market_hours_is_reported():
    ticks = [O + M(5 * i) for i in range(10)] + [O + M(65 + 5 * i) for i in range(66)]
    g = market_gaps(ticks, [(O, C)], O - M(60), C + M(60))
    assert len(g) == 1 and g[0]["minutes"] == 20


def test_outage_overnight_is_not_a_market_hours_gap():
    ticks = [O - M(600), O - M(2)] + [O + M(5 * i) for i in range(1, 80)]
    assert market_gaps(ticks, [(O, C)], O - M(900), C + M(60)) == []


def test_worker_dead_through_the_close_counts_until_the_close():
    ticks = [O + M(5 * i) for i in range(10)]  # last tick 10:15 ET
    g = market_gaps(ticks, [(O, C)], O - M(60), C + M(600))
    assert len(g) == 1 and g[0]["to"].startswith("2026-12-15T21:00") and not g[0]["ongoing"]


def test_no_ticks_at_all_during_a_session():
    g = market_gaps([], [(O, C)], O - M(60), C + M(60))
    assert g and g[0]["minutes"] == 390


def test_gap_stats_median_and_worst():
    t0 = O
    times = [t0, t0 + M(5), t0 + M(10), t0 + M(22), t0 + M(27)]
    st = gap_stats(times)
    assert st["median_min"] == 5.0 and st["worst_min"] == 12.0 and st["over_10_min"] == 1 and st["runs"] == 5
