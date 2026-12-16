"""M4 scheduler: phases from the calendar, idempotent job runs, crash recovery, catch-up, watchdog, pacing."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from anchorline.db.models import EmailOut, JobRun, Trade
from anchorline.email.notify import notify_operator
from anchorline.execution.fake import weekday_sessions
from anchorline.scheduler.jobs import SkipJob, run_job
from anchorline.scheduler.loop import Scheduler, WorkerUnhealthy
from anchorline.scheduler.pacing import entry_days_left, pace
from anchorline.scheduler.plan import bucket_key, phase
from anchorline.scheduler.watchdog import supervise
from exechelp import Clock, World
from newshelp import make_db

ET = ZoneInfo("America/New_York")
HOLIDAYS = {date(2026, 12, 25)}


def et(d: date, hh: int, mm: int = 0) -> datetime:
    return datetime.combine(d, time(hh, mm), ET).astimezone(timezone.utc)


def cal(a, b):
    return weekday_sessions(a, b, HOLIDAYS)


TUE = date(2026, 12, 15)
TODAY = cal(TUE, TUE)[0]


# ------------------------------------------------------------------ plan
@pytest.mark.parametrize("hh,mm,expected", [(7, 59, "overnight"), (8, 0, "premarket"), (9, 30, "opening_wait"),
                                            (9, 44, "opening_wait"), (9, 45, "session"), (15, 29, "session"),
                                            (15, 30, "closing"), (16, 0, "after_close"), (17, 30, "overnight")])
def test_phases_follow_the_session(hh, mm, expected):
    assert phase(et(TUE, hh, mm), TODAY) == expected


def test_non_trading_day_is_overnight_all_day():
    assert phase(et(date(2026, 12, 25), 11), None) == "overnight"


def test_bucket_keys():
    assert bucket_key(et(TUE, 10, 1), 5) == bucket_key(et(TUE, 10, 4), 5) != bucket_key(et(TUE, 10, 5), 5)
    assert bucket_key(et(TUE, 10, 1), 5).startswith("2026-12-15T10:00ET")


# ------------------------------------------------------------------ job runs
def _now(clock):
    return clock


def test_job_runs_once_per_key_and_records_details():
    sf, clock, calls = make_db(), Clock(), []
    fn = lambda: calls.append(1) or {"n": 1}  # noqa: E731
    assert run_job(sf, "ingest", "k1", fn, now=clock).status == "ok"
    assert run_job(sf, "ingest", "k1", fn, now=clock).status == "done_before"
    assert calls == [1]
    with sf() as s:
        r = s.scalar(select(JobRun))
        assert r.status == "ok" and r.details["n"] == 1 and r.details["attempts"] == 1 and r.finished_at


def test_failed_job_is_retried_then_gives_up():
    sf, clock = make_db(), Clock()

    def boom():
        raise RuntimeError("broker down")

    assert [run_job(sf, "execute", "k", boom, now=clock).status for _ in range(4)] == ["error", "error", "error", "gave_up"]
    assert run_job(sf, "execute", "k", boom, now=clock).status == "done_before"


def test_crash_left_running_is_recovered_after_stale_period():
    sf, clock = make_db(), Clock()
    with sf() as s:
        s.add(JobRun(job_name="after_close", run_key="2026-12-15", started_at=clock(), status="running",
                     details={"attempts": 1}))
        s.commit()
    assert run_job(sf, "after_close", "2026-12-15", lambda: {}, now=clock).status == "running_elsewhere"
    clock.advance(minutes=25)
    assert run_job(sf, "after_close", "2026-12-15", lambda: {"ok": 1}, now=clock).status == "ok"
    with sf() as s:
        d = s.scalar(select(JobRun)).details
        assert d["recovered_from_crash"] is True and d["attempts"] == 2


def test_skip_job_is_recorded_as_skipped():
    sf, clock = make_db(), Clock()

    def no_keys():
        raise SkipJob("no GEMINI_API_KEY")

    o = run_job(sf, "signals", "k", no_keys, now=clock)
    assert o.status == "skipped" and o.details["reason"] == "no GEMINI_API_KEY"


# ------------------------------------------------------------------ scheduler ticks
class Recorder:
    def __init__(self):
        self.calls: list[str] = []
        self.fail: set[str] = set()

    def job(self, name):
        def fn():
            self.calls.append(name)
            if name in self.fail:
                raise RuntimeError(f"{name} failed")
            return {"job": name}
        return fn

    def jobs(self, names=("ingest", "inbox", "execute", "signals")):
        return {n: self.job(n) for n in names}


def sched(sf, clock, rec, tmp_path=None, holder="w1", **kw):
    return Scheduler(sf, rec.jobs(), sessions=cal, now=clock, holder=holder,
                     heartbeat_file=(tmp_path / "hb") if tmp_path else None,
                     after_close=lambda sd: rec.calls.append(f"after_close:{sd.date}") or {"session": str(sd.date)}, **kw)


def test_session_tick_runs_everything_in_order_and_is_idempotent(tmp_path):
    sf, clock, rec = make_db(), Clock(), Recorder()
    clock.t = et(TUE, 10, 0)
    s = sched(sf, clock, rec, tmp_path)
    rep = s.tick()
    assert rep.phase == "session" and rec.calls == ["ingest", "inbox", "execute", "signals"]
    s.tick()  # same minute: nothing re-runs
    assert len(rec.calls) == 4
    clock.advance(minutes=1)
    s.tick()  # execute is every minute, the others every 5
    assert rec.calls[4:] == ["execute"]
    assert (tmp_path / "hb").read_text(encoding="utf-8")


def test_premarket_builds_candidates_without_trading():
    sf, clock, rec = make_db(), Clock(), Recorder()
    clock.t = et(TUE, 8, 30)
    sched(sf, clock, rec).tick()
    assert "execute" not in rec.calls and {"ingest", "signals"} <= set(rec.calls)


def test_closing_phase_runs_exits_but_no_new_decisions():
    sf, clock, rec = make_db(), Clock(), Recorder()
    clock.t = et(TUE, 15, 45)
    sched(sf, clock, rec).tick()
    assert "execute" in rec.calls and "signals" not in rec.calls


def test_weekend_only_ingests_and_reads_mail():
    sf, clock, rec = make_db(), Clock(), Recorder()
    clock.t = et(date(2026, 12, 19), 11)
    sched(sf, clock, rec).tick()
    assert set(rec.calls) - {"ingest", "inbox"} == {"after_close:2026-12-18"}


def test_after_close_runs_once_and_is_caught_up_after_a_restart():
    sf, clock, rec = make_db(), Clock(), Recorder()
    clock.t = et(TUE, 15, 0)
    sched(sf, clock, rec).tick()
    assert not any(c.startswith("after_close") for c in rec.calls)
    # worker was down from 15:00 until 03:00 the next day; a NEW scheduler catches up Tuesday's after-close
    clock.t = et(date(2026, 12, 16), 3, 0)
    s2 = sched(sf, clock, rec, holder="w2")
    s2.tick()
    s2.tick()
    assert rec.calls.count("after_close:2026-12-15") == 1


def test_calendar_outage_keeps_exits_running():
    sf, clock, rec = make_db(), Clock(), Recorder()
    clock.t = et(TUE, 10, 0)

    def down(a, b):
        raise ConnectionError("alpaca down")

    s = Scheduler(sf, rec.jobs(), sessions=down, now=clock, holder="w1")
    rep = s.tick()
    assert rep.phase == "calendar_unknown" and "execute" in rec.calls and "signals" not in rec.calls


def test_second_scheduler_stands_by():
    sf, clock = make_db(), Clock()
    clock.t = et(TUE, 10, 0)
    a, b = Recorder(), Recorder()
    sched(sf, clock, a, holder="w1").tick()
    rep = sched(sf, clock, b, holder="w2").tick()
    assert rep.standby and b.calls == []


def test_repeated_failures_make_the_worker_exit_for_a_restart():
    sf, clock, rec = make_db(), Clock(), Recorder()
    rec.fail.add("execute")
    clock.t = et(TUE, 10, 0)
    s = sched(sf, clock, rec, max_error_ticks=3)
    s.tick()
    clock.advance(minutes=1)
    s.tick()
    clock.advance(minutes=1)
    with pytest.raises(WorkerUnhealthy, match="execute failed"):
        s.tick()


def test_one_failing_job_does_not_stop_the_others():
    sf, clock, rec = make_db(), Clock(), Recorder()
    rec.fail.add("ingest")
    clock.t = et(TUE, 10, 0)
    rep = sched(sf, clock, rec).tick()
    assert rec.calls == ["ingest", "inbox", "execute", "signals"] and [o.name for o in rep.errors] == ["ingest"]


# ------------------------------------------------------------------ catch-up with the real executor
def test_restart_after_outage_closes_overdue_trade_at_next_open():
    w = World()
    did = w.propose()
    w.cycle(2)
    assert w.trades()[0].status == "open"
    # worker dies Tue; comes back Fri 18 Dec 10:00 ET: the 3-session deadline (Thu) has passed
    w.clock.set_et(date(2026, 12, 18), 10, 0)
    s = Scheduler(w.sf, {"execute": lambda: w.broker.tick() or dict(w.executor().cycle().counts)},
                  sessions=w.broker.sessions, now=w.clock, holder="restarted")
    s.tick()
    w.clock.advance(minutes=1)
    s.tick()
    t = w.trades()[0]
    assert t.status == "closed" and t.exit_reason == "time_overdue" and w.broker.qty == {}


def test_final_day_entry_plans_a_same_day_exit():
    w = World()
    w.clock.set_et(date(2026, 12, 18), 10, 30)
    w.propose(planned=3)
    w.cycle(2)
    assert w.trades()[0].planned_exit_date == date(2026, 12, 18)
    w.clock.set_et(date(2026, 12, 18), 15, 1)
    w.cycle(2)
    assert w.trades()[0].status == "closed" and w.trades()[0].exit_reason == "planned"


# ------------------------------------------------------------------ pacing
def test_entry_days_left_counts_final_day_as_half():
    sessions = cal(date(2026, 12, 14), date(2026, 12, 31))
    assert entry_days_left(sessions, date(2026, 12, 14), date(2026, 12, 18), today_open=True) == 4.5
    assert entry_days_left(sessions, date(2026, 12, 17), date(2026, 12, 18), today_open=False) == 0.5


def _trades(sf, closed, open_):
    with sf() as s:
        for i in range(closed + open_):
            s.add(Trade(decision_id=1, ticker=f"T{i}", status="closed" if i < closed else "open", headline="h",
                        source_name="s", news_url="u", news_published_at=datetime.now(timezone.utc), thesis="t",
                        planned_exit_date=date(2026, 12, 18)))
        s.commit()


def test_pacing_reports_without_forcing():
    sf = make_db()
    _trades(sf, 5, 3)
    sessions = cal(date(2026, 12, 14), date(2026, 12, 31))
    with sf() as s:
        p = pace(s, sessions, date(2026, 12, 14), date(2026, 12, 18), max_per_day=6)
        assert p["needed_more_entries"] == 12 and p["entries_per_day_needed"] == pytest.approx(12 / 4.5, abs=0.01)
        assert p["status"] == "on_track" and "never lowers" in p["note"]
        late = pace(s, sessions, date(2026, 12, 17), date(2026, 12, 18), max_per_day=6, today_open=False)
        assert late["status"] == "behind"


# ------------------------------------------------------------------ watchdog
class FakeProc:
    def __init__(self, rc=None):
        self.rc, self.terminated = rc, False

    def poll(self):
        return self.rc

    def terminate(self):
        self.terminated = True
        self.rc = -15

    def wait(self, timeout=None):
        return self.rc

    def kill(self):
        self.rc = -9


def run_watchdog(tmp_path, procs, beats, rounds):
    hb = tmp_path / "hb"
    t = {"now": 1_000_000.0}
    started, notes, n = [], [], {"i": 0}

    def popen(cmd):
        p = procs[len(started)]
        started.append(p)
        return p

    def sleep(sec):
        t["now"] += sec
        if beats(t["now"]):
            hb.write_text("x")
            import os

            os.utime(hb, (t["now"], t["now"]))

    def stop():
        n["i"] += 1
        return n["i"] > rounds

    supervise(["worker"], heartbeat_file=hb, notify=lambda k, s, b: notes.append((k, s)), popen=popen, sleep=sleep,
              clock=lambda: t["now"], should_stop=stop, check_every=15, stall_after=300, start_grace=60)
    return started, notes


def test_watchdog_leaves_a_healthy_worker_alone(tmp_path):
    started, notes = run_watchdog(tmp_path, [FakeProc()], beats=lambda now: True, rounds=40)
    assert len(started) == 1 and notes == []


def test_watchdog_restarts_a_crashed_worker_and_emails(tmp_path):
    started, notes = run_watchdog(tmp_path, [FakeProc(rc=3), FakeProc()], beats=lambda now: True, rounds=5)
    assert len(started) == 2 and notes[0][0].startswith("watchdog:exit:") and "code 3" in notes[0][1]


def test_watchdog_restarts_a_stalled_worker(tmp_path):
    first = FakeProc()
    started, notes = run_watchdog(tmp_path, [first, FakeProc()], beats=lambda now: now < 1_000_100 or now > 1_000_420, rounds=40)
    assert first.terminated and len(started) == 2 and "stale" in notes[0][1]


# ------------------------------------------------------------------ operator email
def test_operator_alert_sent_once_and_only_to_configured_recipients():
    sf = make_db()
    sent = []

    class S:
        report_recipients = ["ops@example.test"]

    send = lambda st, to, subj, body, idempotency_key=None: sent.append((to, subj))  # noqa: E731
    assert notify_operator(sf, S(), key="k1", subject="restart", body="b", send=send) == "sent"
    assert notify_operator(sf, S(), key="k1", subject="restart", body="b", send=send) == "already_sent"
    assert sent == [(["ops@example.test"], "[Anchorline] restart")]


def test_operator_alert_without_recipients_is_stored_not_raised():
    sf = make_db()

    class S:
        report_recipients: list = []

    assert notify_operator(sf, S(), key="k2", subject="x", body="y") == "no_recipients"
    with sf() as s:
        assert s.scalar(select(EmailOut)).status == "failed"


def test_watchdog_with_real_processes_restarts_a_crash(tmp_path):
    import sys

    hb, marker = tmp_path / "hb", tmp_path / "starts"
    code = (f"import pathlib; p = pathlib.Path(r'{marker}'); p.write_text(p.read_text() + 'x' if p.exists() else 'x'); "
            f"pathlib.Path(r'{hb}').write_text('beat'); raise SystemExit(3)")
    n, notes = {"i": 0}, []

    def stop():
        n["i"] += 1
        return n["i"] > 12

    supervise([sys.executable, "-c", code], heartbeat_file=hb, notify=lambda k, s, b: notes.append(s),
              check_every=0.3, max_backoff=0.1, should_stop=stop)
    assert len(marker.read_text()) >= 2 and any("code 3" in s for s in notes)


def test_long_job_keeps_heartbeat_fresh_until_its_time_limit(tmp_path):
    """A slow but working job must not look like a stall to the watchdog; a stuck one still must."""
    import time as _t

    from anchorline.scheduler.loop import Scheduler

    hb = tmp_path / "hb"
    beats: list[str] = []

    class S(Scheduler):
        def _beat(self, ph):
            beats.append(ph)

    def slow():
        _t.sleep(0.5)
        return {}

    sch = S(None, {}, sessions=lambda a, b: [], now=lambda: None, heartbeat_file=hb,
            keepalive_seconds=0.05, job_max_seconds=10)
    import anchorline.scheduler.loop as L
    orig = L.run_job
    L.run_job = lambda sf, name, key, fn, now: fn()
    try:
        sch._run("signals", "k", slow, "session")
        assert beats.count("session:signals") >= 3  # kept alive while working
        beats.clear()
        sch.job_max_seconds = 0.1
        sch._run("signals", "k", slow, "session")
        assert beats.count("session:signals") <= 2  # stopped beating once over its limit
    finally:
        L.run_job = orig


def test_pc_backup_restart_notice_goes_to_the_system_mailbox_only_never_to_the_squad():
    sf = make_db()
    sent = []

    class S:
        report_recipients = ["squad_1@pg27.mesaschool.co", "System@Example.test"]
        mail_address = "system@example.test"

    send = lambda st, to, subj, body, idempotency_key=None: sent.append(to)  # noqa: E731
    assert notify_operator(sf, S(), key="w1", subject="restart", body="b", send=send, system_only=True) == "sent"
    assert sent == [["System@Example.test"]]
    assert notify_operator(sf, S(), key="w2", subject="unhealthy", body="b", send=send) == "sent"
    assert sent[-1] == ["squad_1@pg27.mesaschool.co", "System@Example.test"]  # real alerts still reach the squad


def test_system_only_never_adds_a_recipient():
    sf = make_db()

    class S:
        report_recipients = ["squad_1@pg27.mesaschool.co"]
        mail_address = "system@example.test"  # not on the list: nothing is sent, nothing added

    assert notify_operator(sf, S(), key="w3", subject="restart", body="b", system_only=True) == "no_recipients"


def test_supervise_wires_restart_notices_as_system_only():
    from pathlib import Path

    src = (Path(__file__).parents[1] / "src" / "anchorline" / "cli.py").read_text(encoding="utf-8")
    body = src[src.index("def supervise("):src.index('@cli.command("job-runs")')]
    assert "system_only=True" in body
