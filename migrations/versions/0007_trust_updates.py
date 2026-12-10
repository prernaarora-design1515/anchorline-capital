"""M7 learning: one row per (source, closed trade) trust update, with before/after and the evidence.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-10
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: Union[str, None] = "0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")
TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "trust_updates",
        sa.Column("id", PK, primary_key=True),
        sa.Column("source_id", PK, sa.ForeignKey("sources.id"), nullable=False),
        sa.Column("trade_id", PK, sa.ForeignKey("trades.id"), nullable=False),
        sa.Column("trust_before", sa.Numeric(6, 4), nullable=False),
        sa.Column("trust_after", sa.Numeric(6, 4), nullable=False),
        sa.Column("trade_return", sa.Numeric(10, 6)),
        sa.Column("spy_return", sa.Numeric(10, 6)),
        sa.Column("excess_return", sa.Numeric(10, 6)),
        sa.Column("outcome", sa.Numeric(6, 4), nullable=False),  # 0 = wrong, 0.5 = flat, 1 = right
        sa.Column("weight", sa.Numeric(6, 4), nullable=False),  # this source's share of the credit
        sa.Column("event_type", sa.String(64)),
        sa.Column("method", sa.String(32), nullable=False),
        sa.Column("note", sa.Text()),
        sa.Column("created_at", TS, nullable=False),
        sa.UniqueConstraint("source_id", "trade_id", name="uq_trust_source_trade"),
    )


def downgrade() -> None:
    op.drop_table("trust_updates")
