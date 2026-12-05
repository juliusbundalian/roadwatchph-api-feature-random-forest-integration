"""add immutable repair recommendation history

Revision ID: 004_recommendation_history
Revises: 003a_detection_timestamp_utc
Create Date: 2026-08-28 00:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "004_recommendation_history"
down_revision: Union[str, None] = "003a_detection_timestamp_utc"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "recommendation_jobs", sa.Column("claim_token", sa.String(), nullable=True)
    )
    op.create_table(
        "repair_recommendations",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("detected_pothole_id", sa.String(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("repair_method", sa.String(), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("alternative_scores", sa.JSON(), nullable=False),
        sa.Column("explanations", sa.JSON(), nullable=False),
        sa.Column("rule_version", sa.String(), nullable=True),
        sa.Column("model_version", sa.String(), nullable=True),
        sa.Column("training_source", sa.String(), nullable=True),
        sa.Column("formula_version", sa.String(), nullable=True),
        sa.Column("catalog_version", sa.String(), nullable=True),
        sa.Column("labor_cost", sa.Float(), nullable=True),
        sa.Column("materials_cost", sa.Float(), nullable=True),
        sa.Column("total_cost", sa.Float(), nullable=True),
        sa.Column("cost_status", sa.String(), server_default="unavailable", nullable=False),
        sa.Column("failure_reason", sa.String(), nullable=True),
        sa.Column("is_current", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('preliminary', 'needs_review')", name=op.f("ck_repair_recommendations_recommendation_status")),
        sa.CheckConstraint("cost_status IN ('unavailable', 'available')", name=op.f("ck_repair_recommendations_recommendation_cost_status")),
        sa.CheckConstraint("confidence IS NULL OR (confidence >= 0 AND confidence <= 1)", name=op.f("ck_repair_recommendations_recommendation_confidence")),
        sa.ForeignKeyConstraint(["detected_pothole_id"], ["detected_potholes.id"], name=op.f("fk_repair_recommendations_detected_pothole_id_detected_potholes"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_repair_recommendations")),
        sa.UniqueConstraint("detected_pothole_id", "version", name="uq_repair_recommendations_detection_version"),
    )
    op.create_index(
        "ix_repair_recommendations_detection_current",
        "repair_recommendations",
        ["detected_pothole_id", "is_current", "created_at"],
        unique=False,
    )
    op.create_index(
        "uq_repair_recommendations_one_current",
        "repair_recommendations",
        ["detected_pothole_id"],
        unique=True,
        postgresql_where=sa.text("is_current AND deleted_at IS NULL"),
        sqlite_where=sa.text("is_current = 1 AND deleted_at IS NULL"),
    )
    op.create_table(
        "recommendation_materials",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("recommendation_id", sa.String(), nullable=False),
        sa.Column("material_code", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("unit", sa.String(), nullable=False),
        sa.Column("quantity", sa.Float(), nullable=False),
        sa.Column("unit_price", sa.Float(), nullable=True),
        sa.Column("subtotal", sa.Float(), nullable=True),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_recommendation_materials_recommendation_material_quantity")),
        sa.CheckConstraint("unit_price IS NULL OR unit_price > 0", name=op.f("ck_recommendation_materials_recommendation_material_unit_price")),
        sa.CheckConstraint("subtotal IS NULL OR subtotal >= 0", name=op.f("ck_recommendation_materials_recommendation_material_subtotal")),
        sa.ForeignKeyConstraint(["recommendation_id"], ["repair_recommendations.id"], name=op.f("fk_recommendation_materials_recommendation_id_repair_recommendations"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recommendation_materials")),
        sa.UniqueConstraint("recommendation_id", "material_code", name="uq_recommendation_materials_recommendation_code"),
    )
    op.create_index(op.f("ix_recommendation_materials_recommendation_id"), "recommendation_materials", ["recommendation_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_recommendation_materials_recommendation_id"), table_name="recommendation_materials")
    op.drop_table("recommendation_materials")
    op.drop_index("uq_repair_recommendations_one_current", table_name="repair_recommendations")
    op.drop_index("ix_repair_recommendations_detection_current", table_name="repair_recommendations")
    op.drop_table("repair_recommendations")
    op.drop_column("recommendation_jobs", "claim_token")
