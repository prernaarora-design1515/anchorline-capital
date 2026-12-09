"""M2 signal engine: decision detail columns, llm_usage detail, signal_runs.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-09
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: Union[str, None] = "0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")
JSONT = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")
TS = sa.DateTime(timezone=True)
MONEY = sa.Numeric(18, 6)


def upgrade() -> None:
    op.create_table(
        "signal_runs",
        sa.Column("id", PK, primary_key=True),
        sa.Column("started_at", TS, nullable=False),
        sa.Column("finished_at", TS, nullable=True),
        sa.Column("mode", sa.String(8), nullable=False, server_default="live"),
        sa.Column("ok", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("counts", JSONT, nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
    )
    op.create_index("ix_signal_runs_started_at", "signal_runs", ["started_at"])

    with op.batch_alter_table("decisions") as b:
        b.add_column(sa.Column("mode", sa.String(8), nullable=False, server_default="live"))
        b.add_column(sa.Column("dedup_group", sa.String(64), nullable=True))
        b.add_column(sa.Column("stage_detail", JSONT, nullable=True))
        b.add_column(sa.Column("market_context", JSONT, nullable=True))
        b.add_column(sa.Column("components", JSONT, nullable=True))
        b.add_column(sa.Column("reference_price", MONEY, nullable=True))
        b.add_column(sa.Column("stop_loss_pct", sa.Numeric(8, 4), nullable=True))
        b.add_column(sa.Column("take_profit_pct", sa.Numeric(8, 4), nullable=True))
        b.add_column(sa.Column("catalyst", sa.String(32), nullable=True))
        b.add_column(sa.Column("priced_in", sa.String(8), nullable=True))
        b.add_column(sa.Column("conflicts", sa.Text(), nullable=True))
        b.add_column(sa.Column("model", sa.String(64), nullable=True))
        b.add_column(sa.Column("prompt_version", sa.String(16), nullable=True))
        b.add_column(sa.Column("llm_raw", sa.Text(), nullable=True))
        b.add_column(sa.Column("validation_error", sa.Text(), nullable=True))
        b.add_column(sa.Column("run_id", PK, sa.ForeignKey("signal_runs.id", name="fk_decisions_run_id"), nullable=True))
        b.create_index("ix_decisions_dedup_group", ["dedup_group"])
        b.create_unique_constraint("uq_decision_candidate", ["ticker", "dedup_group", "mode"])

    with op.batch_alter_table("llm_usage") as b:
        b.add_column(sa.Column("thoughts_tokens", sa.Integer(), nullable=False, server_default="0"))
        b.add_column(sa.Column("latency_ms", sa.Integer(), nullable=True))
        b.add_column(sa.Column("prompt_version", sa.String(16), nullable=True))
        b.add_column(sa.Column("price_in_per_mtok", sa.Numeric(10, 4), nullable=True))
        b.add_column(sa.Column("price_out_per_mtok", sa.Numeric(10, 4), nullable=True))
        b.add_column(sa.Column("request_hash", sa.String(64), nullable=True))
        b.add_column(sa.Column("run_id", PK, sa.ForeignKey("signal_runs.id", name="fk_llm_usage_run_id"), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("llm_usage") as b:
        for c in ("run_id", "request_hash", "price_out_per_mtok", "price_in_per_mtok", "prompt_version",
                  "latency_ms", "thoughts_tokens"):
            b.drop_column(c)
    with op.batch_alter_table("decisions") as b:
        b.drop_constraint("uq_decision_candidate", type_="unique")
        b.drop_index("ix_decisions_dedup_group")
        for c in ("run_id", "validation_error", "llm_raw", "prompt_version", "model", "conflicts", "priced_in",
                  "catalyst", "take_profit_pct", "stop_loss_pct", "reference_price", "components",
                  "market_context", "stage_detail", "dedup_group", "mode"):
            b.drop_column(c)
    op.drop_index("ix_signal_runs_started_at", "signal_runs")
    op.drop_table("signal_runs")
