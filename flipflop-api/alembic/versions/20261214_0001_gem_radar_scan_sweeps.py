"""Persist configured scan plans and retailer-task outcomes.

Revision ID: 20261214_0001
Revises: 20261212_0001
"""
from alembic import op
import sqlalchemy as sa


revision = "20261214_0001"
down_revision = "20261212_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "gem_radar_scan_sweeps",
        sa.Column("id", sa.String(length=120), primary_key=True),
        sa.Column("environment", sa.String(length=8), nullable=False),
        sa.Column("run_by", sa.String(length=20), nullable=False),
        sa.Column("extension_version", sa.String(length=80), nullable=True),
        sa.Column("planned_pairs", sa.JSON(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_table(
        "gem_radar_scan_pair_outcomes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("sweep_id", sa.String(length=120), sa.ForeignKey("gem_radar_scan_sweeps.id", ondelete="CASCADE"), nullable=False),
        sa.Column("search_id", sa.String(length=255), nullable=False),
        sa.Column("search_run_id", sa.String(length=255), nullable=True),
        sa.Column("marketplace", sa.String(length=40), nullable=False),
        sa.Column("condition", sa.String(length=20), nullable=False, server_default=""),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column("listing_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("api_accepted_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("api_rejected_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("dropped_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("api_submission_status", sa.String(length=20), nullable=False),
        sa.Column("error_message", sa.String(length=2000), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "sweep_id", "search_id", "marketplace", "condition",
            name="uq_gem_radar_scan_pair_outcome",
        ),
    )
    op.create_index(
        "ix_gem_radar_scan_pair_outcomes_sweep_id",
        "gem_radar_scan_pair_outcomes",
        ["sweep_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_gem_radar_scan_pair_outcomes_sweep_id", table_name="gem_radar_scan_pair_outcomes")
    op.drop_table("gem_radar_scan_pair_outcomes")
    op.drop_table("gem_radar_scan_sweeps")
