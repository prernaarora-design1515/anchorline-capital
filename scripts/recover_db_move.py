"""One-off recovery after the Neon project hit its free compute quota (17 Dec 2026).

The old database is locked until Neon's next billing period. The worker now uses a NEW free
Neon project. This script prepares it so the worker carries on exactly where it stopped:

  1. hold both worker leases, so no tick acts on a half-prepared database;
  2. bump id sequences far above the old ones, so new client_order_ids (al-d<id>-entry)
     can never collide with orders already at Alpaca;
  3. after `anchorline ingest` has refetched the last 72 h of news, record each of tonight's
     bracket entries (found at Alpaca by client_order_id) as a decision + pending trade + entry
     order, linked to the newest accepted news item for that ticker before the fill. The normal
     executor then adopts the fill and bracket legs from the broker (open -> protected -> sold by
     the deadline; APP -> closed by its stop);
  4. release the leases.

Reads Alpaca only (GET). Places no orders. Prints no secrets.
Usage:  python scripts/recover_db_move.py hold | adopt | release
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx
from dotenv import dotenv_values
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from anchorline.db.models import Decision, Lease, NewsItem, NewsItemTicker, Order, Source, Trade

ENV = dotenv_values(".env")
HOLDER = "db-move-recovery"
NOTE = ("Recorded again on 17 Dec 2026 after the database moved to a new free Neon project (the old one hit "
        "its monthly compute quota and is locked until next month). The original AI thesis is in the old "
        "database; this trade was opened because of the news linked here.")


def engine():
    url = ENV["DATABASE_URL"].replace("postgresql://", "postgresql+psycopg://", 1).replace("postgres://", "postgresql+psycopg://", 1)
    return create_engine(url, connect_args={"connect_timeout": 20})


def alpaca(path, **params):
    base = ENV["ALPACA_BASE_URL"].rstrip("/").removesuffix("/v2")
    assert base == "https://paper-api.alpaca.markets", "paper only"
    h = {"APCA-API-KEY-ID": ENV["ALPACA_API_KEY_ID"], "APCA-API-SECRET-KEY": ENV["ALPACA_API_SECRET_KEY"]}
    r = httpx.get(base + path, headers=h, params=params, timeout=20)
    r.raise_for_status()
    return r.json()


def hold():
    exp = datetime.now(timezone.utc) + timedelta(minutes=30)
    with Session(engine()) as s:
        for name in ("scheduler", "trading"):
            row = s.get(Lease, name)
            if row:
                row.holder, row.expires_at = HOLDER, exp
            else:
                s.add(Lease(name=name, holder=HOLDER, expires_at=exp))
        s.commit()
        if s.bind.dialect.name == "postgresql":
            for tbl in ("decisions", "trades", "orders"):
                s.execute(text(f"SELECT setval(pg_get_serial_sequence('{tbl}', 'id'), 100000, false)"))
            s.commit()
    print("leases held for 30 min; id sequences start at 100000")


def release():
    with Session(engine()) as s:
        for name in ("scheduler", "trading"):
            row = s.get(Lease, name)
            if row and row.holder == HOLDER:
                s.delete(row)
        s.commit()
    print("leases released")


def adopt():
    orders = alpaca("/v2/orders", status="all", limit=100, after="2026-12-14T00:00:00Z", nested="true")
    entries = [o for o in orders if o["client_order_id"].startswith("al-d") and o["client_order_id"].endswith("-entry")
               and o["side"] == "buy" and o["status"] == "filled"]
    with Session(engine()) as s:
        for o in sorted(entries, key=lambda x: x["filled_at"]):
            cid, sym = o["client_order_id"], o["symbol"]
            if s.scalar(select(Order).where(Order.client_order_id == cid)):
                print(f"{sym}: already recorded, skipped")
                continue
            filled = datetime.fromisoformat(o["filled_at"].replace("Z", "+00:00"))
            sub = datetime.fromisoformat(o["submitted_at"].replace("Z", "+00:00"))
            q = (select(NewsItem, Source).join(NewsItemTicker, NewsItemTicker.news_item_id == NewsItem.id)
                 .join(Source, Source.id == NewsItem.source_id)
                 .where(NewsItemTicker.symbol == sym, NewsItem.status == "accepted", NewsItem.published_at <= sub)
                 .order_by(NewsItem.published_at.desc()))
            hit = s.execute(q).first()
            if not hit:
                print(f"{sym}: NO news item found; not recorded (worker will treat it as unexplained)")
                continue
            n, src = hit
            legs = o.get("legs") or []
            stop = next((Decimal(l["stop_price"]) for l in legs if l.get("stop_price")), None)
            tgt = next((Decimal(l["limit_price"]) for l in legs if l.get("limit_price")), None)
            d = Decision(ticker=sym, stage="risk", action="buy", status="approved", reason=NOTE, thesis=NOTE,
                         planned_holding_days=3, stop_price=stop, take_profit_price=tgt,
                         news_item_ids={"ids": [n.id]}, mode="live", created_at=sub,
                         payload={"recovered_from_client_order_id": cid})
            s.add(d)
            s.flush()
            t = Trade(decision_id=d.id, ticker=sym, status="pending_entry", headline=n.headline,
                      source_name=src.name, news_url=n.url, news_published_at=n.published_at, thesis=NOTE,
                      planned_exit_date=filled.date(), stop_price=stop, take_profit_price=tgt,
                      dry_run=False, created_at=sub, updated_at=sub)
            s.add(t)
            s.flush()
            s.add(Order(client_order_id=cid, broker_order_id=o["id"], trade_id=t.id, decision_id=d.id, ticker=sym,
                        side="buy", order_type="limit", time_in_force=o["time_in_force"], order_class="bracket",
                        qty=Decimal(o["qty"]), limit_price=Decimal(o["limit_price"]), status="new",
                        submitted_at=sub, purpose="entry"))
            s.commit()
            print(f"{sym}: recorded; news '{n.headline[:90]}' ({src.name}, {n.published_at:%d %b %H:%M} UTC)")


if __name__ == "__main__":
    {"hold": hold, "adopt": adopt, "release": release}[sys.argv[1]]()
