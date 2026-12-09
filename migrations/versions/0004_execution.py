"""M3 risk and execution: risk results, trade protection fields, alerts, leases, sectors.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-09
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: Union[str, None] = "0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")
JSONT = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")
TS = sa.DateTime(timezone=True)
MONEY = sa.Numeric(18, 6)


def upgrade() -> None:
    op.create_table(
        "alerts",
        sa.Column("id", PK, primary_key=True),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("dedup_key", sa.String(160), nullable=False),
        sa.Column("kind", sa.String(48), nullable=False),
        sa.Column("severity", sa.String(8), nullable=False, server_default="warn"),
        sa.Column("ticker", sa.String(16), nullable=True),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("details", JSONT, nullable=True),
        sa.UniqueConstraint("dedup_key", name="uq_alert_dedup"),
    )
    op.create_index("ix_alerts_created_at", "alerts", ["created_at"])
    op.create_table(
        "leases",
        sa.Column("name", sa.String(64), primary_key=True),
        sa.Column("holder", sa.String(128), nullable=False),
        sa.Column("expires_at", TS, nullable=False),
    )
    with op.batch_alter_table("instruments") as b:
        b.add_column(sa.Column("sector", sa.String(48), nullable=True))
    with op.batch_alter_table("decisions") as b:
        b.add_column(sa.Column("risk", JSONT, nullable=True))
        b.add_column(sa.Column("risk_at", TS, nullable=True))
    with op.batch_alter_table("trades") as b:
        b.add_column(sa.Column("stop_price", MONEY, nullable=True))
        b.add_column(sa.Column("take_profit_price", MONEY, nullable=True))
        b.add_column(sa.Column("policy_version_id", PK, nullable=True))
        b.add_column(sa.Column("exit_attempts", sa.Integer(), nullable=False, server_default="0"))
        b.add_column(sa.Column("protect_attempts", sa.Integer(), nullable=False, server_default="0"))
        b.add_column(sa.Column("current_qty", MONEY, nullable=True))
        b.add_column(sa.Column("dry_run", sa.Boolean(), nullable=False, server_default=sa.false()))
        b.add_column(sa.Column("updated_at", TS, nullable=True))
        b.create_foreign_key("fk_trades_policy_version_id", "policy_versions", ["policy_version_id"], ["id"])
    with op.batch_alter_table("orders") as b:
        b.add_column(sa.Column("purpose", sa.String(16), nullable=True))
        b.add_column(sa.Column("parent_id", PK, nullable=True))
        b.add_column(sa.Column("error", sa.Text(), nullable=True))
        b.create_foreign_key("fk_orders_parent_id", "orders", ["parent_id"], ["id"])


def downgrade() -> None:
    with op.batch_alter_table("orders") as b:
        b.drop_constraint("fk_orders_parent_id", type_="foreignkey")
        for c in ("error", "parent_id", "purpose"):
            b.drop_column(c)
    with op.batch_alter_table("trades") as b:
        b.drop_constraint("fk_trades_policy_version_id", type_="foreignkey")
        for c in ("updated_at", "dry_run", "current_qty", "protect_attempts", "exit_attempts", "policy_version_id",
                  "take_profit_price", "stop_price"):
            b.drop_column(c)
    with op.batch_alter_table("decisions") as b:
        b.drop_column("risk_at")
        b.drop_column("risk")
    with op.batch_alter_table("instruments") as b:
        b.drop_column("sector")
    op.drop_table("leases")
    op.drop_index("ix_alerts_created_at", table_name="alerts")
    op.drop_table("alerts")
