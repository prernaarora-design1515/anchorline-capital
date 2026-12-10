"""M6 email instructions: one-off actions (sell a name / sell everything) ordered by authenticated email.

Policy changes themselves need no schema change: they are new rows in policy_versions (params JSON).

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-10
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: Union[str, None] = "0005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")
TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "pilot_actions",
        sa.Column("id", PK, primary_key=True),
        sa.Column("kind", sa.String(32), nullable=False),  # sell_ticker | sell_all
        sa.Column("ticker", sa.String(16)),
        sa.Column("email_in_id", PK, sa.ForeignKey("emails_in.id")),
        sa.Column("created_at", TS, nullable=False, index=True),
        sa.Column("note", sa.Text()),
    )


def downgrade() -> None:
    op.drop_table("pilot_actions")
