"""Cascade catalogue variant deletion to configurator visibility rows."""

from alembic import op


revision = "20261129_catvis_cascade"
down_revision = "20261122_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Fail quickly rather than holding an exclusive request in the lock queue
    # while dashboard/catalogue readers are active.
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.drop_constraint(
        "configurator_catalogue_visibility_catalogue_variant_id_fkey",
        "configurator_catalogue_visibility",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "configurator_catalogue_visibility_catalogue_variant_id_fkey",
        "configurator_catalogue_visibility",
        "catalogue_variants",
        ["catalogue_variant_id"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    op.drop_constraint(
        "configurator_catalogue_visibility_catalogue_variant_id_fkey",
        "configurator_catalogue_visibility",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "configurator_catalogue_visibility_catalogue_variant_id_fkey",
        "configurator_catalogue_visibility",
        "catalogue_variants",
        ["catalogue_variant_id"],
        ["id"],
    )
