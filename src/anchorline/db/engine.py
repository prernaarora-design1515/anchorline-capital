"""Engine factories.

- Worker: a small persistent pool on the DIRECT Postgres host (advisory locks need a real session).
- Web (serverless): NullPool on the POOLED host, so each invocation borrows a pooler connection
  and returns it at once; no idle connections pile up across Vercel instances.
"""

from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool


def make_engine(url: str, *, serverless: bool = False, connect_timeout: int = 10) -> Engine:
    kwargs: dict = {"pool_pre_ping": True, "future": True}
    if url.startswith("postgresql"):
        kwargs["connect_args"] = {"connect_timeout": connect_timeout}
        if serverless:
            # The pooler runs PgBouncer in transaction mode: disable server-side prepared statements.
            kwargs["connect_args"]["prepare_threshold"] = None
    if serverless:
        kwargs["poolclass"] = NullPool
        kwargs.pop("pool_pre_ping")
    elif url.startswith("postgresql"):
        kwargs.update(pool_size=5, max_overflow=2, pool_recycle=300)
    return create_engine(url, **kwargs)


def make_session_factory(engine: Engine) -> sessionmaker:
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)
