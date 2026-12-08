"""Persist Phase 2 price-alert email delivery state.

Revision ID: 20261206_0001
Revises: 20261205_0001
"""
from alembic import op
import sqlalchemy as sa


revision = "20261206_0001"
down_revision = "20261205_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("price_alert_events", sa.Column("email_delivery_status", sa.String(length=20), nullable=True))
    op.add_column(
        "price_alert_events",
        sa.Column("email_delivery_attempts", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column("price_alert_events", sa.Column("email_delivery_next_attempt_at", sa.DateTime(), nullable=True))
    op.add_column("price_alert_events", sa.Column("email_delivery_claimed_at", sa.DateTime(), nullable=True))
    op.add_column("price_alert_events", sa.Column("email_delivery_sent_at", sa.DateTime(), nullable=True))
    op.add_column("price_alert_events", sa.Column("email_delivery_last_error", sa.String(length=1000), nullable=True))
    op.create_index(
        "ix_price_alert_events_email_delivery_retry",
        "price_alert_events",
        ["email_delivery_status", "email_delivery_next_attempt_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_price_alert_events_email_delivery_retry", table_name="price_alert_events")
    op.drop_column("price_alert_events", "email_delivery_last_error")
    op.drop_column("price_alert_events", "email_delivery_sent_at")
    op.drop_column("price_alert_events", "email_delivery_claimed_at")
    op.drop_column("price_alert_events", "email_delivery_next_attempt_at")
    op.drop_column("price_alert_events", "email_delivery_attempts")
    op.drop_column("price_alert_events", "email_delivery_status")
