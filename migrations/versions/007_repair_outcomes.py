"""add validated repair outcomes

Revision ID: 007_repair_outcomes
Revises: 006_audit_events
Create Date: 2026-08-29 00:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "007_repair_outcomes"
down_revision: Union[str, None] = "006_audit_events"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "repair_outcomes",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("detected_pothole_id", sa.String(), nullable=False),
        sa.Column("actual_method", sa.String(), nullable=False),
        sa.Column("actual_materials", sa.JSON(), nullable=False),
        sa.Column("actual_material_cost", sa.Numeric(14, 2), nullable=True),
        sa.Column("actual_labor_cost", sa.Numeric(14, 2), nullable=True),
        sa.Column("actual_total_cost", sa.Numeric(14, 2), nullable=True),
        sa.Column("completion_status", sa.String(), nullable=False),
        sa.Column("follow_up_condition", sa.String(), nullable=False),
        sa.Column("rework_required", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("validation_status", sa.String(), server_default="unreviewed", nullable=False),
        sa.Column("training_eligible", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("validated_by", sa.String(), nullable=True),
        sa.Column("validated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "actual_method IN ('pavement_reblocking', 'scaling_repair', "
            "'hot_mix_patching', 'cold_mix_patching')",
            name=op.f("ck_repair_outcomes_repair_outcome_actual_method"),
        ),
        sa.CheckConstraint(
            "completion_status IN ('completed', 'partial', 'failed')",
            name=op.f("ck_repair_outcomes_repair_outcome_completion_status"),
        ),
        sa.CheckConstraint(
            "validation_status IN ('unreviewed', 'validated')",
            name=op.f("ck_repair_outcomes_repair_outcome_validation_status"),
        ),
        sa.CheckConstraint(
            "actual_material_cost IS NULL OR actual_material_cost >= 0",
            name=op.f("ck_repair_outcomes_repair_outcome_material_cost"),
        ),
        sa.CheckConstraint(
            "actual_labor_cost IS NULL OR actual_labor_cost >= 0",
            name=op.f("ck_repair_outcomes_repair_outcome_labor_cost"),
        ),
        sa.CheckConstraint(
            "actual_total_cost IS NULL OR actual_total_cost >= 0",
            name=op.f("ck_repair_outcomes_repair_outcome_total_cost"),
        ),
        sa.CheckConstraint(
            "((actual_material_cost IS NOT NULL AND actual_labor_cost IS NOT NULL "
            "AND actual_total_cost = actual_material_cost + actual_labor_cost) OR "
            "((actual_material_cost IS NULL OR actual_labor_cost IS NULL) "
            "AND actual_total_cost IS NULL))",
            name=op.f("ck_repair_outcomes_repair_outcome_total_consistency"),
        ),
        sa.CheckConstraint(
            "follow_up_condition <> ''",
            name=op.f("ck_repair_outcomes_repair_outcome_follow_up_nonempty"),
        ),
        sa.CheckConstraint(
            "((validation_status = 'validated' AND training_eligible = true "
            "AND validated_by IS NOT NULL AND validated_at IS NOT NULL) OR "
            "(validation_status = 'unreviewed' AND training_eligible = false "
            "AND validated_by IS NULL AND validated_at IS NULL))",
            name=op.f("ck_repair_outcomes_repair_outcome_validation_consistency"),
        ),
        sa.ForeignKeyConstraint(
            ["detected_pothole_id"], ["detected_potholes.id"],
            name=op.f("fk_repair_outcomes_detected_pothole_id_detected_potholes"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_repair_outcomes")),
        sa.UniqueConstraint(
            "detected_pothole_id", name="uq_repair_outcomes_detected_pothole_id"
        ),
    )
    op.create_index(
        "ix_repair_outcomes_training", "repair_outcomes",
        ["training_eligible", "validation_status", "updated_at"], unique=False,
    )
    op.create_index(
        "ix_repair_outcomes_created", "repair_outcomes", ["created_at", "id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_repair_outcomes_created", table_name="repair_outcomes")
    op.drop_index("ix_repair_outcomes_training", table_name="repair_outcomes")
    op.drop_table("repair_outcomes")
