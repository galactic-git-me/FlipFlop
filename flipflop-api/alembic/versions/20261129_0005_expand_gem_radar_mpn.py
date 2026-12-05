"""Expand Gem Radar manufacturer part numbers for vendor-provided aliases."""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261129_expand_mpn"
down_revision: Union[str, Sequence[str], None] = (
    "20260921_0003",
    "20261012_0002",
    "20261030_0001",
    "20261030_dev_browser",
    "20261031_0001",
    "20261126_growth_dispatch",
)
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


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
