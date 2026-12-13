"""Ticks: one row per scheduler tick by any runner (GitHub Actions, the PC), for staleness checks.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-13
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: Union[str, None] = "0007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")
TS = sa.DateTime(timezone=True)
JSONT = sa.JSON().with_variant(sa.dialects.postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "ticks",
        sa.Column("id", PK, primary_key=True),
        sa.Column("started_at", TS, nullable=False),
        sa.Column("finished_at", TS),
        sa.Column("runner", sa.String(64), nullable=False),
        sa.Column("holder", sa.String(128), nullable=False),
        sa.Column("phase", sa.String(32)),
        sa.Column("standby", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("ran", JSONT),
        sa.Column("error", sa.String(500)),
    )
    op.create_index("ix_ticks_started_at", "ticks", ["started_at"])


def downgrade() -> None:
    op.drop_index("ix_ticks_started_at", table_name="ticks")
    op.drop_table("ticks")
