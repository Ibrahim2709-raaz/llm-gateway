"""Add billing plans, subscriptions, and traceable invoices.

Revision ID: 20261212_0021
Revises: 20261207_0020
Create Date: 2026-12-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261212_0021"
down_revision: str | None = "20261207_0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "organization_billing_subscriptions",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("plan_code", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("monthly_overage_cap_usd", sa.Numeric(18, 8), nullable=True),
        sa.Column("billing_email", sa.String(length=320), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "plan_code IN ('explorer', 'starter', 'team', 'business')",
            name="org_billing_subscription_plan_code",
        ),
        sa.CheckConstraint(
            "status IN ('active', 'canceled')",
            name="org_billing_subscription_status",
        ),
        sa.CheckConstraint(
            "monthly_overage_cap_usd IS NULL OR monthly_overage_cap_usd >= 0",
            name="org_billing_subscription_non_negative_cap",
        ),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", name="uq_org_billing_subscription_org"),
    )
    op.create_index(
        "ix_organization_billing_subscriptions_organization_id",
        "organization_billing_subscriptions",
        ["organization_id"],
    )
    op.create_index(
        "ix_organization_billing_subscriptions_status",
        "organization_billing_subscriptions",
        ["status"],
    )

    op.create_table(
        "billing_invoices",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("period", sa.String(length=7), nullable=False),
        sa.Column("plan_code", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("idempotency_key", sa.String(length=255), nullable=False),
        sa.Column("base_plan_usd", sa.Numeric(18, 8), nullable=False),
        sa.Column("included_allowance_usd", sa.Numeric(18, 8), nullable=False),
        sa.Column("allowance_used_usd", sa.Numeric(18, 8), nullable=False),
        sa.Column("overage_provider_cost_usd", sa.Numeric(18, 8), nullable=False),
        sa.Column("overage_markup_usd", sa.Numeric(18, 8), nullable=False),
        sa.Column("credits_applied_usd", sa.Numeric(18, 8), nullable=False),
        sa.Column("refunds_usd", sa.Numeric(18, 8), nullable=False),
        sa.Column("total_due_usd", sa.Numeric(18, 8), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("finalized_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'finalized', 'void')",
            name="billing_invoice_status",
        ),
        sa.CheckConstraint("total_due_usd >= 0", name="billing_invoice_non_negative_total"),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key", name="uq_billing_invoice_idempotency"),
        sa.UniqueConstraint("organization_id", "period", name="uq_billing_invoice_org_period"),
    )
    op.create_index("ix_billing_invoices_organization_id", "billing_invoices", ["organization_id"])
    op.create_index("ix_billing_invoices_client_id", "billing_invoices", ["client_id"])
    op.create_index("ix_billing_invoices_period", "billing_invoices", ["period"])
    op.create_index("ix_billing_invoices_status", "billing_invoices", ["status"])

    op.create_table(
        "billing_invoice_lines",
        sa.Column("invoice_id", sa.Uuid(), nullable=False),
        sa.Column("ledger_entry_id", sa.Uuid(), nullable=True),
        sa.Column("line_type", sa.String(length=64), nullable=False),
        sa.Column("description", sa.String(length=500), nullable=False),
        sa.Column("amount_usd", sa.Numeric(18, 8), nullable=False),
        sa.Column("line_metadata", sa.JSON(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "line_type IN ('subscription_base', 'allowance_usage', 'overage_charge', "
            "'credit', 'refund', 'reconciliation_adjustment')",
            name="billing_invoice_line_type",
        ),
        sa.ForeignKeyConstraint(["invoice_id"], ["billing_invoices.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["ledger_entry_id"], ["financial_ledger_entries.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_billing_invoice_lines_invoice_id", "billing_invoice_lines", ["invoice_id"])
    op.create_index(
        "ix_billing_invoice_lines_ledger_entry_id",
        "billing_invoice_lines",
        ["ledger_entry_id"],
    )
    op.create_index("ix_billing_invoice_lines_line_type", "billing_invoice_lines", ["line_type"])


def downgrade() -> None:
    op.drop_index("ix_billing_invoice_lines_line_type", table_name="billing_invoice_lines")
    op.drop_index("ix_billing_invoice_lines_ledger_entry_id", table_name="billing_invoice_lines")
    op.drop_index("ix_billing_invoice_lines_invoice_id", table_name="billing_invoice_lines")
    op.drop_table("billing_invoice_lines")

    op.drop_index("ix_billing_invoices_status", table_name="billing_invoices")
    op.drop_index("ix_billing_invoices_period", table_name="billing_invoices")
    op.drop_index("ix_billing_invoices_client_id", table_name="billing_invoices")
    op.drop_index("ix_billing_invoices_organization_id", table_name="billing_invoices")
    op.drop_table("billing_invoices")

    op.drop_index(
        "ix_organization_billing_subscriptions_status",
        table_name="organization_billing_subscriptions",
    )
    op.drop_index(
        "ix_organization_billing_subscriptions_organization_id",
        table_name="organization_billing_subscriptions",
    )
    op.drop_table("organization_billing_subscriptions")
