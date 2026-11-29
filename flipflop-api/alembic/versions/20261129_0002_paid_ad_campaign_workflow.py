"""Add draft paid campaign workflow and default-closed spend policy."""

from alembic import op
import sqlalchemy as sa


revision = "20261129_paid_ads"
down_revision = "20261129_social_publish"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "growth_paid_ad_spend_policy",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("daily_cap_minor", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("monthly_cap_minor", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("currency", sa.String(3), nullable=False, server_default="GBP"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("updated_by", sa.String(120), nullable=False, server_default="system"),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.execute("INSERT INTO growth_paid_ad_spend_policy (id) VALUES (1)")
    op.create_table(
        "growth_paid_ad_campaigns",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("provider", sa.String(40), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("objective", sa.String(40), nullable=False),
        sa.Column("destination_url", sa.String(2000), nullable=False),
        sa.Column("creative_copy", sa.Text(), nullable=False, server_default=""),
        sa.Column("daily_budget_minor", sa.Integer(), nullable=False),
        sa.Column("total_budget_minor", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False, server_default="GBP"),
        sa.Column("starts_at", sa.DateTime(), nullable=False),
        sa.Column("ends_at", sa.DateTime(), nullable=False),
        sa.Column("status", sa.String(40), nullable=False, server_default="draft"),
        sa.Column("idempotency_key", sa.String(120), nullable=False),
        sa.Column("created_by", sa.String(120), nullable=False),
        sa.Column("approved_by", sa.String(120), nullable=True),
        sa.Column("approved_at", sa.DateTime(), nullable=True),
        sa.Column("provider_campaign_id", sa.String(200), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("idempotency_key", name="uq_growth_paid_campaign_idempotency"),
    )
    op.create_index("ix_growth_paid_ad_campaigns_provider", "growth_paid_ad_campaigns", ["provider"])
    op.create_index("ix_growth_paid_ad_campaigns_status", "growth_paid_ad_campaigns", ["status"])


def downgrade() -> None:
    op.drop_index("ix_growth_paid_ad_campaigns_status", table_name="growth_paid_ad_campaigns")
    op.drop_index("ix_growth_paid_ad_campaigns_provider", table_name="growth_paid_ad_campaigns")
    op.drop_table("growth_paid_ad_campaigns")
    op.drop_table("growth_paid_ad_spend_policy")
