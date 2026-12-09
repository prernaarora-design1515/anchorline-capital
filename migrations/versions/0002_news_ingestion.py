"""M1 news ingestion: news_items audit fields, source health, tickers, instruments, fetch runs.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-09
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: Union[str, None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")
JSONT = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")
TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    # batch mode so the same migration works on SQLite (tests) and Postgres (Neon).
    with op.batch_alter_table("sources") as b:
        b.add_column(sa.Column("last_attempt_at", TS, nullable=True))
        b.add_column(sa.Column("consecutive_failures", sa.Integer(), nullable=False, server_default="0"))
        b.add_column(sa.Column("last_items_new", sa.Integer(), nullable=True))

    with op.batch_alter_table("news_items") as b:
        b.add_column(sa.Column("canonical_url", sa.Text(), nullable=True))
        b.add_column(sa.Column("content_hash", sa.String(64), nullable=True))
        b.add_column(sa.Column("scope", sa.String(16), nullable=False, server_default="company"))
        b.add_column(sa.Column("status", sa.String(16), nullable=False, server_default="accepted"))
        b.add_column(sa.Column("reject_reason", sa.String(64), nullable=True))
        b.add_column(sa.Column("published_at_raw", sa.String(64), nullable=True))
        b.add_column(sa.Column("meta", JSONT, nullable=True))
        b.alter_column("published_at", existing_type=TS, nullable=True)
        b.create_unique_constraint("uq_news_source_external_id", ["source_id", "external_id"])
        b.create_index("ix_news_items_canonical_url", ["canonical_url"])
        b.create_index("ix_news_items_content_hash", ["content_hash"])
        b.create_index("ix_news_items_status", ["status"])

    op.create_table(
        "news_item_tickers",
        sa.Column("id", PK, primary_key=True),
        sa.Column("news_item_id", PK, sa.ForeignKey("news_items.id"), nullable=False),
        sa.Column("symbol", sa.String(16), nullable=False),
        sa.Column("cik", sa.String(10), nullable=True),
        sa.Column("eligible", sa.Boolean(), nullable=True),
        sa.Column("ineligible_reason", sa.String(64), nullable=True),
        sa.UniqueConstraint("news_item_id", "symbol", name="uq_news_item_ticker"),
    )
    op.create_index("ix_news_item_tickers_news_item_id", "news_item_tickers", ["news_item_id"])
    op.create_index("ix_news_item_tickers_symbol", "news_item_tickers", ["symbol"])

    op.create_table(
        "instruments",
        sa.Column("id", PK, primary_key=True),
        sa.Column("symbol", sa.String(16), nullable=False),
        sa.Column("as_of", sa.Date(), nullable=False),
        sa.Column("cik", sa.String(10), nullable=True),
        sa.Column("name", sa.Text(), nullable=True),
        sa.Column("exchange", sa.String(16), nullable=True),
        sa.Column("asset_class", sa.String(16), nullable=True),
        sa.Column("status", sa.String(16), nullable=True),
        sa.Column("alpaca_tradable", sa.Boolean(), nullable=True),
        sa.Column("last_close", sa.Numeric(18, 6), nullable=True),
        sa.Column("adv20_usd", sa.Numeric(20, 2), nullable=True),
        sa.Column("eligible", sa.Boolean(), nullable=True),
        sa.Column("reason", sa.String(64), nullable=True),
        sa.Column("checked_at", TS, nullable=False),
        sa.UniqueConstraint("symbol", "as_of", name="uq_instrument_symbol_day"),
    )
    op.create_index("ix_instruments_symbol", "instruments", ["symbol"])

    op.create_table(
        "source_fetch_runs",
        sa.Column("id", PK, primary_key=True),
        sa.Column("source_id", PK, sa.ForeignKey("sources.id"), nullable=False),
        sa.Column("started_at", TS, nullable=False),
        sa.Column("finished_at", TS, nullable=True),
        sa.Column("ok", sa.Boolean(), nullable=False),
        sa.Column("skipped", sa.Boolean(), nullable=False),
        sa.Column("items_seen", sa.Integer(), nullable=False),
        sa.Column("items_new", sa.Integer(), nullable=False),
        sa.Column("items_dup", sa.Integer(), nullable=False),
        sa.Column("items_rejected", sa.Integer(), nullable=False),
        sa.Column("items_malformed", sa.Integer(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
    )
    op.create_index("ix_source_fetch_runs_source_id", "source_fetch_runs", ["source_id"])


def downgrade() -> None:
    op.drop_table("source_fetch_runs")
    op.drop_table("instruments")
    op.drop_table("news_item_tickers")
    with op.batch_alter_table("news_items") as b:
        b.drop_index("ix_news_items_status")
        b.drop_index("ix_news_items_content_hash")
        b.drop_index("ix_news_items_canonical_url")
        b.drop_constraint("uq_news_source_external_id", type_="unique")
        b.alter_column("published_at", existing_type=TS, nullable=False)
        for c in ("meta", "published_at_raw", "reject_reason", "status", "scope", "content_hash", "canonical_url"):
            b.drop_column(c)
    with op.batch_alter_table("sources") as b:
        for c in ("last_items_new", "consecutive_failures", "last_attempt_at"):
            b.drop_column(c)
