"""Expand Gem Radar manufacturer part numbers for vendor-provided aliases."""

from alembic import op
import sqlalchemy as sa


revision = "20261129_expand_mpn"
down_revision = "20261129_catvis_merge"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Never let this metadata-only widening queue behind live scan readers and
    # stall the shared DEV database. Retry once active transactions clear.
    op.execute("SET LOCAL lock_timeout = '1s'")
    op.alter_column(
        "gem_radar_listing_observations",
        "mpn",
        existing_type=sa.String(length=100),
        type_=sa.String(length=500),
        existing_nullable=True,
    )


def downgrade() -> None:
    connection = op.get_bind()
    oversized = connection.execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM gem_radar_listing_observations WHERE length(mpn) > 100)"
    )).scalar()
    if oversized:
        raise RuntimeError("Cannot shrink MPN to 100 characters while longer values exist")
    op.alter_column(
        "gem_radar_listing_observations",
        "mpn",
        existing_type=sa.String(length=500),
        type_=sa.String(length=100),
        existing_nullable=True,
    )
