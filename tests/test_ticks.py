"""Tick mode: one tick does the due work and exits; a database lease keeps two runners from working at once."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select

from anchorline.db.models import Heartbeat, Lease, Tick
from anchorline.execution.fake import weekday_sessions
from anchorline.scheduler.loop import LEASE, Scheduler
from anchorline.scheduler.plan import CADENCE, ORDER
from anchorline.scheduler.worker import last_tick
from exechelp import Clock
from newshelp import make_db

ET = ZoneInfo("America/New_York")
TUE = date(2026, 12, 15)


def et(d, hh, mm=0):
    return datetime.combine(d, time(hh, mm), ET).astimezone(timezone.utc)


def sched(sf, clock, jobs, holder, runner="github-actions"):
    return Scheduler(sf, jobs, sessions=lambda a, b: weekday_sessions(a, b, set()), now=clock, holder=holder,
                     runner=runner)


def test_tick_records_who_ticked_and_beats_with_market_sessions():
    sf, clock = make_db(), Clock()
    clock.set_et(TUE, 10, 0)
    rep = sched(sf, clock, {"execute": lambda: {}}, "gh:1").tick()
    assert rep.phase == "session" and not rep.standby
    with sf() as s:
        t = s.scalar(select(Tick))
        assert t.runner == "github-actions" and t.standby is False and t.ran == {"execute": "ok"}
        hb = s.get(Heartbeat, "worker")
        assert hb.details["runner"] == "github-actions"
        assert hb.details["sessions"] and hb.details["sessions"][0][0].startswith("2026-12-15T14:30")


def test_second_runner_waits_while_the_first_holds_the_lease():
    sf, clock = make_db(), Clock()
    clock.set_et(TUE, 10, 0)
    a, b = sched(sf, clock, {"execute": lambda: {}}, "pc:1", "pc"), sched(sf, clock, {"execute": lambda: {}}, "gh:2")
    assert not a.tick().standby  # a keeps the lease (not released)
    rb = b.tick()
    assert rb.standby and rb.outcomes == []
    with sf() as s:
        assert s.get(Heartbeat, "worker").details["runner"] == "pc"  # standby does not overwrite the heartbeat
        assert [t.standby for t in s.scalars(select(Tick).order_by(Tick.id))] == [False, True]
    a.release()
    clock.advance(minutes=1)
    assert not b.tick().standby


def test_lease_expires_if_a_runner_dies_mid_tick():
    sf, clock = make_db(), Clock()
    clock.set_et(TUE, 10, 0)
    dead = sched(sf, clock, {}, "gh:dead")
    assert dead._lease()
    other = sched(sf, clock, {"execute": lambda: {}}, "pc:1", "pc")
    assert other.tick().standby
    clock.advance(seconds=181)
    assert not other.tick().standby


def test_runner_that_loses_the_lease_stops_before_the_next_job():
    sf, clock = make_db(), Clock()
    clock.set_et(TUE, 10, 0)
    ran = []

    def steal():
        ran.append("ingest")
        with sf() as s:  # simulate another runner taking over (e.g. our lease expired during a long job)
            s.get(Lease, LEASE).holder = "intruder"
            s.commit()
        return {}

    rep = sched(sf, clock, {"ingest": steal, "execute": lambda: ran.append("execute") or {}}, "gh:1").tick()
    assert ran == ["ingest"]  # execute never ran: two runners can never trade at once
    assert [o.name for o in rep.outcomes] == ["ingest"]


def test_lease_is_renewed_while_a_long_tick_works():
    sf, clock = make_db(), Clock()
    clock.set_et(TUE, 10, 0)

    def slow():
        clock.advance(seconds=150)
        return {}

    s1 = sched(sf, clock, {"ingest": slow, "execute": slow}, "gh:1")
    s1.tick()
    with sf() as s:
        lease = s.get(Lease, LEASE)
        assert lease.holder == "gh:1"
        exp = lease.expires_at if lease.expires_at.tzinfo else lease.expires_at.replace(tzinfo=timezone.utc)
        assert exp > clock() - timedelta(seconds=150)  # renewed before execute, not left at the first expiry


def test_snapshot_runs_every_5_minutes_in_market_hours_and_hourly_otherwise():
    assert "snapshot" in ORDER and ORDER.index("execute") < ORDER.index("snapshot")
    c = CADENCE["snapshot"]
    assert c["session"] == c["opening_wait"] == c["closing"] == 5 and c["overnight"] == 60 and c["premarket"] == 60


def test_missed_ticks_catch_up_the_snapshot_once():
    sf, clock, calls = make_db(), Clock(), []
    clock.set_et(TUE, 10, 0)
    s1 = sched(sf, clock, {"snapshot": lambda: calls.append(1) or {}}, "gh:1")
    s1.tick()
    s1.tick()
    assert calls == [1]  # same 5-minute bucket: not repeated
    clock.advance(minutes=47)  # runner was down for a while
    s1.tick()
    assert calls == [1, 1]  # one catch-up run, not one per missed bucket


def test_last_tick_ignores_standby_ticks():
    sf, clock = make_db(), Clock()
    clock.set_et(TUE, 10, 0)
    a = sched(sf, clock, {}, "pc:1", "pc")
    a.tick()
    t0 = clock()
    clock.advance(minutes=3)
    sched(sf, clock, {}, "gh:2").tick()  # standby: a still holds the lease
    assert last_tick(sf) == t0


def test_standby_ticks_every_2_min_in_market_phases_while_github_is_silent():
    from anchorline.scheduler.worker import STANDBY_GRACE, standby_grace

    now = datetime(2026, 12, 14, 15, 0, tzinfo=timezone.utc)
    assert standby_grace(True, None, now) == 120  # GitHub never seen
    assert standby_grace(True, now - timedelta(minutes=25), now) == 120  # GitHub silent for 25 min
    assert standby_grace(True, now - timedelta(minutes=6), now) == STANDBY_GRACE["active"]  # GitHub alive: wait politely
    assert standby_grace(False, None, now) == STANDBY_GRACE["overnight"]  # overnight unchanged (lets Neon sleep)


def test_primary_last_seen_counts_any_github_tick_including_standby():
    from anchorline.scheduler.worker import primary_last_seen

    sf = make_db()
    t0 = datetime(2026, 12, 14, 14, 0, tzinfo=timezone.utc)
    assert primary_last_seen(sf) is None
    with sf() as s:
        s.add(Tick(started_at=t0, finished_at=t0, runner="pc-HOST", holder="h", phase="session", standby=False, ran={}))
        s.add(Tick(started_at=t0 + timedelta(minutes=1), finished_at=t0, runner="github-actions", holder="g",
                   phase="session", standby=True, ran={}))
        s.commit()
    assert primary_last_seen(sf) == t0 + timedelta(minutes=1)


class _Rep:
    def __init__(self, phase, errors=()):
        self.phase, self.standby, self.outcomes, self.errors = phase, False, [], list(errors)


class _FakeSched:
    def __init__(self, phases):
        self.phases, self.ticks, self.releases = list(phases), 0, 0

    def tick(self):
        self.ticks += 1
        p = self.phases.pop(0)
        if p == "boom":
            raise RuntimeError("database briefly unreachable")
        return _Rep(p)

    def release(self):
        self.releases += 1

    def current_phase(self):
        return "session"


def _run_loop(monkeypatch, phases, minutes):
    import anchorline.scheduler.worker as w

    fake = _FakeSched(phases)
    monkeypatch.setattr(w, "build_scheduler", lambda *a, **k: fake)
    monkeypatch.setattr("anchorline.db.engine.make_engine", lambda url: type("E", (), {"dispose": lambda self: None})())
    now = [0.0]
    slept = []

    def sleep(sec):
        slept.append(sec)
        now[0] += sec

    settings = type("S", (), {"alpaca_base_url": "https://paper-api.alpaca.markets", "sqlalchemy_url": "sqlite://"})()
    assert w.run_loop(settings, minutes=minutes, sleep=sleep, clock=lambda: now[0]) == 0
    return fake, slept


def test_loop_ticks_every_2_min_in_market_phases_and_15_min_overnight(monkeypatch):
    fake, slept = _run_loop(monkeypatch, ["session"] * 4 + ["overnight"] * 3, minutes=40)
    assert slept[:4] == [120, 120, 120, 120] and set(slept[4:]) == {900}
    assert fake.releases == fake.ticks  # lease handed back after every tick


def test_loop_survives_a_failing_tick_and_stops_at_its_time_budget(monkeypatch):
    fake, slept = _run_loop(monkeypatch, ["session", "boom", "session", "session", "session", "session"], minutes=9)
    assert fake.ticks == 5 and sum(slept) <= 9 * 60  # kept going after the error, never past the budget


def test_workflow_chains_itself_and_never_depends_on_cron_alone():
    from pathlib import Path

    y = (Path(__file__).parents[1] / ".github" / "workflows" / "tick.yml").read_text(encoding="utf-8")
    assert "gh workflow run tick.yml" in y and "actions: write" in y
    # After the pilot the loop must not run, or the free database never sleeps (17 Dec quota incident).
    assert y.count("-le 20261219") >= 2 and "Pilot over: no ticks" in y
    assert "cancel-in-progress: false" in y and "group: anchorline-tick" in y
    assert "anchorline.cli loop --minutes 330" in y and "timeout-minutes: 350" in y
    assert y.index("Queue the next run") < y.index("Tick loop")  # successor queued before the long loop starts
    assert "secrets." in y and "API_SECRET_KEY: ${{ secrets." in y  # secrets only from Actions secrets


def test_nothing_keeps_the_free_database_awake_after_the_pilot():
    """17 Dec incident: a worker that never stops used up Neon's free 100 compute-hours. After the pilot the
    GitHub loop (see the workflow test) and the PC worker/supervisor must stop on their own."""
    from datetime import datetime, timezone

    from typer.testing import CliRunner

    from anchorline import cli as climod
    from anchorline.scheduler.worker import pilot_over

    assert not pilot_over(datetime(2026, 12, 18, 21, 0, tzinfo=timezone.utc))
    assert not pilot_over(datetime(2026, 12, 19, 23, 59, tzinfo=timezone.utc))
    assert pilot_over(datetime(2026, 12, 20, 0, 0, tzinfo=timezone.utc))

    import anchorline.scheduler.worker as w
    orig = w.pilot_over
    w.pilot_over = lambda now=None: True
    try:
        for cmd in (["worker", "--standby"], ["supervise"]):
            r = CliRunner().invoke(climod.cli, cmd)
            assert r.exit_code == 0 and "Pilot over" in r.output, (cmd, r.exit_code, r.output)
    finally:
        w.pilot_over = orig
