"""Add immutable replay-safe financial ledger.

Revision ID: 20261207_0020
Revises: 20261207_0019
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261207_0020"
down_revision: str | None = "20261207_0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "financial_ledger_entries",
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("usage_record_id", sa.Uuid(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=255), nullable=False),
        sa.Column("entry_type", sa.String(length=64), nullable=False),
        sa.Column("direction", sa.String(length=16), nullable=False),
        sa.Column("amount_usd", sa.Numeric(18, 8), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("external_reference", sa.String(length=255), nullable=True),
        sa.Column("entry_metadata", sa.JSON(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "entry_type IN ('provider_cost', 'allowance_debit', 'customer_charge', "
            "'credit', 'refund', 'reconciliation_adjustment')",
            name="financial_ledger_entry_type",
        ),
        sa.CheckConstraint(
            "direction IN ('debit', 'credit')",
            name="financial_ledger_direction",
        ),
        sa.CheckConstraint("amount_usd >= 0", name="financial_ledger_non_negative_amount"),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["usage_record_id"],
            ["usage_records.id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key"),
    )
    op.create_index(
        "ix_financial_ledger_entries_client_id",
        "financial_ledger_entries",
        ["client_id"],
    )
    op.create_index(
        "ix_financial_ledger_entries_usage_record_id",
        "financial_ledger_entries",
        ["usage_record_id"],
    )
    op.create_index(
        "ix_financial_ledger_entries_entry_type",
        "financial_ledger_entries",
        ["entry_type"],
    )
    op.create_index(
        "ix_financial_ledger_entries_external_reference",
        "financial_ledger_entries",
        ["external_reference"],
    )
    op.create_index(
        "ix_financial_ledger_entries_created_at",
        "financial_ledger_entries",
        ["created_at"],
    )
    op.create_index(
        "ix_financial_ledger_client_created",
        "financial_ledger_entries",
        ["client_id", "created_at"],
    )
    op.execute(
        """
        CREATE FUNCTION reject_financial_ledger_mutation() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'financial ledger entries are immutable';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER financial_ledger_entries_immutable
        BEFORE UPDATE OR DELETE ON financial_ledger_entries
        FOR EACH ROW EXECUTE FUNCTION reject_financial_ledger_mutation();
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS financial_ledger_entries_immutable "
        "ON financial_ledger_entries"
    )
    op.execute("DROP FUNCTION IF EXISTS reject_financial_ledger_mutation()")
    op.drop_table("financial_ledger_entries")
