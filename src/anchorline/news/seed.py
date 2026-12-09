"""Source rows and starting trust. Idempotent; never overwrites a learned trust_score (M7 owns it)."""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from anchorline.db.models import Source as SourceRow
from anchorline.news.sources import ALL_SOURCES


def seed_sources(session: Session) -> dict[str, SourceRow]:
    rows: dict[str, SourceRow] = {}
    for cls in ALL_SOURCES:
        row = session.scalar(select(SourceRow).where(SourceRow.key == cls.key))
        prior = Decimal(str(cls.trust_prior))
        if row is None:
            row = SourceRow(
                key=cls.key, name=cls.name, kind=cls.kind, base_url=cls.base_url,
                trust_prior=prior, trust_score=prior, trust_reason=cls.trust_reason, enabled=True,
                consecutive_failures=0,
            )
            session.add(row)
        else:
            # Descriptive fields follow the code; trust_score is left alone.
            row.name, row.kind, row.base_url = cls.name, cls.kind, cls.base_url
            row.trust_prior, row.trust_reason = prior, cls.trust_reason
        rows[cls.key] = row
    session.flush()
    return rows
