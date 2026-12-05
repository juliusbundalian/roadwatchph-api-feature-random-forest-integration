"""add validated price catalogs

Revision ID: 005_price_catalogs
Revises: 004_recommendation_history
Create Date: 2026-08-28 00:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "005_price_catalogs"
down_revision: Union[str, None] = "004_recommendation_history"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("repair_recommendations") as batch_op:
        for column in ("labor_cost", "materials_cost", "total_cost"):
            batch_op.alter_column(
                column,
                existing_type=sa.Float(),
                type_=sa.Numeric(14, 2),
                existing_nullable=True,
                postgresql_using=f"{column}::numeric(14,2)",
            )
    with op.batch_alter_table("recommendation_materials") as batch_op:
        batch_op.drop_constraint(
            op.f("ck_recommendation_materials_recommendation_material_quantity"),
            type_="check",
        )
        batch_op.create_check_constraint(
            op.f("ck_recommendation_materials_recommendation_material_quantity"),
            "quantity >= 0",
        )
        batch_op.alter_column(
            "quantity",
            existing_type=sa.Float(),
            type_=sa.Numeric(18, 4),
            existing_nullable=False,
            postgresql_using="quantity::numeric(18,4)",
        )
        for column in ("unit_price", "subtotal"):
            batch_op.alter_column(
                column,
                existing_type=sa.Float(),
                type_=sa.Numeric(14, 2),
                existing_nullable=True,
                postgresql_using=f"{column}::numeric(14,2)",
            )
    op.create_table(
        "price_catalogs",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("version", sa.String(), nullable=False),
        sa.Column("currency", sa.String(), nullable=False),
        sa.Column("region", sa.String(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("effective_date", sa.Date(), nullable=False),
        sa.Column("is_validated", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("currency <> ''", name=op.f("ck_price_catalogs_price_catalog_currency_nonempty")),
        sa.CheckConstraint("region <> ''", name=op.f("ck_price_catalogs_price_catalog_region_nonempty")),
        sa.CheckConstraint("source <> ''", name=op.f("ck_price_catalogs_price_catalog_source_nonempty")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_price_catalogs")),
        sa.UniqueConstraint("version", name=op.f("uq_price_catalogs_version")),
    )
    op.create_index("ix_price_catalogs_active_effective", "price_catalogs", ["is_active", "is_validated", "effective_date"], unique=False)
    op.create_index(
        "uq_price_catalogs_one_active_scope",
        "price_catalogs",
        ["region", "currency"],
        unique=True,
        postgresql_where=sa.text("is_active AND deleted_at IS NULL"),
        sqlite_where=sa.text("is_active = 1 AND deleted_at IS NULL"),
    )
    op.create_table(
        "material_prices",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("catalog_id", sa.String(), nullable=False),
        sa.Column("material_code", sa.String(), nullable=False),
        sa.Column("unit", sa.String(), nullable=False),
        sa.Column("unit_price", sa.Numeric(14, 2), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("unit_price > 0", name=op.f("ck_material_prices_material_price_positive")),
        sa.CheckConstraint("material_code <> ''", name=op.f("ck_material_prices_material_price_code_nonempty")),
        sa.CheckConstraint("unit IN ('kg', 'liter', 'm3')", name=op.f("ck_material_prices_material_price_unit")),
        sa.ForeignKeyConstraint(["catalog_id"], ["price_catalogs.id"], name=op.f("fk_material_prices_catalog_id_price_catalogs"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_material_prices")),
        sa.UniqueConstraint("catalog_id", "material_code", name="uq_material_prices_catalog_code"),
    )
    op.create_index(op.f("ix_material_prices_catalog_id"), "material_prices", ["catalog_id"], unique=False)
    op.create_table(
        "method_labor_rates",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("catalog_id", sa.String(), nullable=False),
        sa.Column("repair_method", sa.String(), nullable=False),
        sa.Column("cost_per_m2", sa.Numeric(14, 2), nullable=False),
        sa.Column("minimum_charge", sa.Numeric(14, 2), nullable=False),
        sa.Column("is_validated", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("cost_per_m2 > 0", name=op.f("ck_method_labor_rates_method_labor_rate_positive")),
        sa.CheckConstraint("minimum_charge > 0", name=op.f("ck_method_labor_rates_method_labor_minimum_positive")),
        sa.CheckConstraint("repair_method IN ('pavement_reblocking', 'scaling_repair', 'hot_mix_patching', 'cold_mix_patching')", name=op.f("ck_method_labor_rates_method_labor_repair_method")),
        sa.ForeignKeyConstraint(["catalog_id"], ["price_catalogs.id"], name=op.f("fk_method_labor_rates_catalog_id_price_catalogs"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_method_labor_rates")),
        sa.UniqueConstraint("catalog_id", "repair_method", name="uq_method_labor_rates_catalog_method"),
    )
    op.create_index(op.f("ix_method_labor_rates_catalog_id"), "method_labor_rates", ["catalog_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_method_labor_rates_catalog_id"), table_name="method_labor_rates")
    op.drop_table("method_labor_rates")
    op.drop_index(op.f("ix_material_prices_catalog_id"), table_name="material_prices")
    op.drop_table("material_prices")
    op.drop_index("uq_price_catalogs_one_active_scope", table_name="price_catalogs")
    op.drop_index("ix_price_catalogs_active_effective", table_name="price_catalogs")
    op.drop_table("price_catalogs")
    # Keep the nonnegative quantity constraint: Task 7 can legitimately write
    # rounded zero lines. Restoring 004's `> 0` constraint would make a safe,
    # data-preserving downgrade impossible without deleting history.
    with op.batch_alter_table("recommendation_materials") as batch_op:
        batch_op.alter_column(
            "quantity",
            existing_type=sa.Numeric(18, 4),
            type_=sa.Float(),
            existing_nullable=False,
            postgresql_using="quantity::double precision",
        )
        for column in ("unit_price", "subtotal"):
            batch_op.alter_column(
                column,
                existing_type=sa.Numeric(14, 2),
                type_=sa.Float(),
                existing_nullable=True,
                postgresql_using=f"{column}::double precision",
            )
    with op.batch_alter_table("repair_recommendations") as batch_op:
        for column in ("labor_cost", "materials_cost", "total_cost"):
            batch_op.alter_column(
                column,
                existing_type=sa.Numeric(14, 2),
                type_=sa.Float(),
                existing_nullable=True,
                postgresql_using=f"{column}::double precision",
            )
