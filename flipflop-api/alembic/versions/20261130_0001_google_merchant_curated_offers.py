"""Track automatic Merchant Center submissions for curated Playbook offers."""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261130_0001"
down_revision: Union[str, None] = "20261126_growth_dispatch"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "google_merchant_curated_listings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("curated_build_id", sa.String(length=80), nullable=False),
        sa.Column("offer_id", sa.String(length=100), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False, server_default="sync_pending"),
        sa.Column("listing_url", sa.String(length=1000), nullable=True),
        sa.Column("last_payload_hash", sa.String(length=64), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(), nullable=True),
        sa.Column("last_error", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("curated_build_id", name="uq_google_merchant_curated_build"),
        sa.UniqueConstraint("offer_id", name="uq_google_merchant_curated_offer"),
    )


def downgrade() -> None:
    op.drop_table("google_merchant_curated_listings")

