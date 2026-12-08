"""Add organization provider credentials and governance policies.

Revision ID: 20261207_0019
Revises: 20261206_0018
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261207_0019"
down_revision: str | None = "20261206_0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "organization_provider_credentials",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("label", sa.String(length=100), nullable=False),
        sa.Column("encrypted_api_key", sa.String(length=2_048), nullable=False),
        sa.Column("encryption_key_version", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("last_tested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_test_status", sa.String(length=32), nullable=True),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=True),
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
            "provider IN ('openai', 'anthropic')", name="provider_credential_provider"
        ),
        sa.CheckConstraint("status IN ('active', 'disabled')", name="provider_credential_status"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "organization_id", "provider", "label", name="uq_organization_provider_credential"
        ),
    )
    op.create_index(
        "ix_organization_provider_credentials_organization_id",
        "organization_provider_credentials",
        ["organization_id"],
    )
    op.create_index(
        "ix_organization_provider_credentials_provider",
        "organization_provider_credentials",
        ["provider"],
    )
    op.create_index(
        "ix_organization_provider_credentials_status",
        "organization_provider_credentials",
        ["status"],
    )
    op.create_table(
        "organization_governance_policies",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("allowed_providers", sa.JSON(), nullable=False),
        sa.Column("allowed_models", sa.JSON(), nullable=False),
        sa.Column("allowed_regions", sa.JSON(), nullable=False),
        sa.Column("minimum_quality", sa.Numeric(4, 3), nullable=False),
        sa.Column("metadata_retention_days", sa.Integer(), nullable=False),
        sa.Column("prompt_retention_enabled", sa.Boolean(), nullable=False),
        sa.Column("credential_mode", sa.String(length=32), nullable=False),
        sa.Column("updated_by_user_id", sa.Uuid(), nullable=True),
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
            "minimum_quality >= 0 AND minimum_quality <= 1", name="governance_quality"
        ),
        sa.CheckConstraint(
            "metadata_retention_days >= 1 AND metadata_retention_days <= 3650",
            name="governance_retention",
        ),
        sa.CheckConstraint(
            "credential_mode IN ('platform_only', 'customer_preferred', 'customer_only')",
            name="governance_credential_mode",
        ),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["updated_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", name="uq_organization_governance_policy"),
    )
    op.create_index(
        "ix_organization_governance_policies_organization_id",
        "organization_governance_policies",
        ["organization_id"],
    )
    op.create_index(
        "ix_organization_governance_policies_updated_by_user_id",
        "organization_governance_policies",
        ["updated_by_user_id"],
    )
    op.add_column("usage_records", sa.Column("provider_account_id", sa.Uuid(), nullable=True))
    op.add_column(
        "usage_records",
        sa.Column(
            "credential_source", sa.String(length=32), server_default="platform", nullable=False
        ),
    )
    op.create_foreign_key(
        "fk_usage_records_provider_account_id_organization_provider_credentials",
        "usage_records",
        "organization_provider_credentials",
        ["provider_account_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_usage_records_provider_account_id", "usage_records", ["provider_account_id"]
    )


def downgrade() -> None:
    op.drop_column("usage_records", "credential_source")
    op.drop_column("usage_records", "provider_account_id")
    op.drop_table("organization_governance_policies")
    op.drop_table("organization_provider_credentials")
