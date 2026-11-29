"""Add a durable outbox for FlipFlop lifecycle events sent to Orbital."""

from alembic import op
import sqlalchemy as sa


revision = "20261128_orbital_tasks"
down_revision = "20261126_growth_dispatch"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "orbital_task_outbox",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("event_key", sa.String(length=240), nullable=False, unique=True),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("delivered_at", sa.DateTime(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("orbital_task_outbox")
