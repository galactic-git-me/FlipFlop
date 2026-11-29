"""Merge the DEV-base catalogue FK fix with the current migration line."""

from typing import Sequence, Union


revision: str = "20261129_catvis_merge"
down_revision: Union[str, Sequence[str], None] = (
    "20261129_paid_ads",
    "20261129_catvis_cascade",
)
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
