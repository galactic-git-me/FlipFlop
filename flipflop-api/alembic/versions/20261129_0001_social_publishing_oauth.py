"""Add OAuth credentials and state for live social publishing."""

from alembic import op
import sqlalchemy as sa


revision = "20261129_social_publish"
down_revision = "20261128_orbital_tasks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("growth_social_accounts", sa.Column("provider_account_id", sa.String(200), nullable=False, server_default=""))
    op.add_column("growth_social_accounts", sa.Column("access_token", sa.Text(), nullable=False, server_default=""))
    op.add_column("growth_social_accounts", sa.Column("refresh_token", sa.Text(), nullable=False, server_default=""))
    op.add_column("growth_social_accounts", sa.Column("token_expires_at", sa.DateTime(), nullable=True))
    op.add_column("growth_social_accounts", sa.Column("oauth_state_hash", sa.String(64), nullable=False, server_default=""))
    op.add_column("growth_social_accounts", sa.Column("oauth_state_expires_at", sa.DateTime(), nullable=True))
    op.add_column("growth_social_accounts", sa.Column("oauth_code_verifier", sa.Text(), nullable=False, server_default=""))


def downgrade() -> None:
    op.drop_column("growth_social_accounts", "oauth_code_verifier")
    op.drop_column("growth_social_accounts", "oauth_state_expires_at")
    op.drop_column("growth_social_accounts", "oauth_state_hash")
    op.drop_column("growth_social_accounts", "token_expires_at")
    op.drop_column("growth_social_accounts", "refresh_token")
    op.drop_column("growth_social_accounts", "access_token")
    op.drop_column("growth_social_accounts", "provider_account_id")
