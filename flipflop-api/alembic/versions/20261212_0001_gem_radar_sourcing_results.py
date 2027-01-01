"""Persist Gem Radar marketplace product-page sourcing evidence."""
from alembic import op
import sqlalchemy as sa


revision = "20261212_0001"
down_revision = "20261206_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "gem_radar_marketplace_sourcing_results",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("job_id", sa.String(length=255), nullable=False),
        sa.Column("marketplace", sa.String(length=40), nullable=False),
        sa.Column("marketplace_listing_id", sa.String(length=255), nullable=False),
        sa.Column("result_json", sa.JSON(), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint(
            "job_id", "marketplace", "marketplace_listing_id",
            name="uq_gem_radar_sourcing_job_market_listing",
        ),
    )
    op.create_index(
        "ix_gem_radar_marketplace_sourcing_results_job_id",
        "gem_radar_marketplace_sourcing_results",
        ["job_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_gem_radar_marketplace_sourcing_results_job_id", table_name="gem_radar_marketplace_sourcing_results")
    op.drop_table("gem_radar_marketplace_sourcing_results")
