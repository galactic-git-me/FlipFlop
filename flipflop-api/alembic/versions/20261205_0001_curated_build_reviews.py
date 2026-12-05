"""persist sourced feedback for curated builds

Revision ID: 20261205_0001
Revises: current DEV migration heads
Create Date: 2026-12-05 00:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261205_0001"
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
    op.add_column(
        "curated_build_segments",
        sa.Column("reviews", sa.JSON(), nullable=False, server_default="[]"),
    )
    op.create_table(
        "curated_build_reviews",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("fingerprint", sa.String(length=255), nullable=False),
        sa.Column("cpu", sa.String(length=255), nullable=False),
        sa.Column("gpu", sa.String(length=255), nullable=False),
        sa.Column("source", sa.String(length=80), nullable=False),
        sa.Column("source_url", sa.String(length=2000), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("author", sa.String(length=255), nullable=True),
        sa.Column("rating", sa.Float(), nullable=True),
        sa.Column("screenshot_url", sa.String(length=2000), nullable=True),
        sa.Column("captured_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("metadata_json", sa.JSON(), nullable=False, server_default="{}"),
        sa.UniqueConstraint("fingerprint", "source_url", name="uq_curated_build_review_source"),
    )
    op.create_index("ix_curated_build_reviews_fingerprint", "curated_build_reviews", ["fingerprint"])


def downgrade() -> None:
    op.drop_index("ix_curated_build_reviews_fingerprint", table_name="curated_build_reviews")
    op.drop_table("curated_build_reviews")
    op.drop_column("curated_build_segments", "reviews")
