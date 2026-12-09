"""Copy every table from one database to another, preserving IDs, relationships and timestamps.

Used once to move the M1 evidence from local SQLite to Neon. Safety:
- the target must already be migrated to the same Alembic revision as the source;
- every target data table must be EMPTY, otherwise we refuse (never overwrite or merge), EXCEPT when the
  target already holds exactly the source's rows (same primary keys in every table): then it is reported
  as already copied and nothing is written, so a retry is safe;
- the copy runs in ONE transaction: on any error nothing is written.
After the copy, Postgres id sequences are moved past the copied ids, and counts are compared.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import func, select, text
from sqlalchemy.engine import Engine

from anchorline.db.models import Base

BATCH = 500


class CopyRefused(RuntimeError):
    pass


class AlreadyCopied(RuntimeError):
    """The target already holds exactly the source's rows; nothing was written."""


def _keys(conn, t) -> set:
    pk = list(t.primary_key.columns)
    return {tuple(r) for r in conn.execute(select(*pk))}


def identical_keys(src: Engine, dst: Engine) -> bool:
    with src.connect() as a, dst.connect() as b:
        return all(_keys(a, t) == _keys(b, t) for t in Base.metadata.sorted_tables)


@dataclass
class TableCount:
    table: str
    source: int
    target: int

    @property
    def ok(self) -> bool:
        return self.source == self.target


def _revision(engine: Engine) -> str | None:
    with engine.connect() as c:
        try:
            return c.execute(text("SELECT version_num FROM alembic_version")).scalar()
        except Exception:  # noqa: BLE001
            return None


def _utc(row: dict) -> dict:
    # SQLite hands back naive datetimes; they were written as UTC. Make that explicit so Postgres
    # timestamptz does not reinterpret them in the session time zone.
    return {k: (v.replace(tzinfo=timezone.utc) if isinstance(v, datetime) and v.tzinfo is None else v)
            for k, v in row.items()}


def counts(src: Engine, dst: Engine) -> list[TableCount]:
    out = []
    with src.connect() as a, dst.connect() as b:
        for t in Base.metadata.sorted_tables:
            out.append(TableCount(t.name, a.scalar(select(func.count()).select_from(t)),
                                  b.scalar(select(func.count()).select_from(t))))
    return out


def copy_all(src: Engine, dst: Engine) -> list[TableCount]:
    rs, rd = _revision(src), _revision(dst)
    if rs is None or rs != rd:
        raise CopyRefused(f"schema revisions differ (source={rs}, target={rd}); run `anchorline migrate` on the target")
    with dst.connect() as c:
        busy = [t.name for t in Base.metadata.sorted_tables if c.scalar(select(func.count()).select_from(t))]
    if busy and identical_keys(src, dst):
        raise AlreadyCopied("target already holds exactly the source rows; nothing written")
    if busy:
        raise CopyRefused(f"target tables are not empty: {', '.join(busy)}. Refusing to overwrite or merge.")

    with src.connect() as a, dst.begin() as b:  # one transaction on the target
        for t in Base.metadata.sorted_tables:  # parents before children (foreign keys)
            rows = [_utc(dict(r._mapping)) for r in a.execute(select(t))]
            for i in range(0, len(rows), BATCH):
                b.execute(t.insert(), rows[i : i + BATCH])
        if dst.dialect.name == "postgresql":
            for t in Base.metadata.sorted_tables:
                if "id" in t.c and t.c.id.autoincrement is not False and t.c.id.primary_key:
                    b.execute(text(
                        f"SELECT setval(pg_get_serial_sequence('{t.name}', 'id'), "
                        f"COALESCE((SELECT MAX(id) FROM {t.name}), 0) + 1, false)"
                    ))
    return counts(src, dst)
