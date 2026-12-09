"""M5 daily report: one row per report with the frozen facts it was built from.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-09
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: Union[str, None] = "0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")
JSONT = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")
TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "reports",
        sa.Column("id", PK, primary_key=True),
        sa.Column("report_key", sa.String(64), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("report_date", sa.Date(), nullable=False),
        sa.Column("window_start", TS, nullable=False),
        sa.Column("window_end", TS, nullable=False),
        sa.Column("facts", JSONT, nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("summary_source", sa.String(16), nullable=False),
        sa.Column("email_out_id", PK, sa.ForeignKey("emails_out.id"), nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.UniqueConstraint("report_key", name="uq_report_key"),
    )
    op.create_index("ix_reports_window_end", "reports", ["window_end"])


def downgrade() -> None:
    op.drop_index("ix_reports_window_end", table_name="reports")
    op.drop_table("reports")
