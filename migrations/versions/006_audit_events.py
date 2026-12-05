"""add operator audit events

Revision ID: 006_audit_events
Revises: 005_price_catalogs
Create Date: 2026-08-28 00:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "006_audit_events"
down_revision: Union[str, None] = "005_price_catalogs"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "price_catalogs",
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
    )
    # Catalogs activated before this publication marker existed must become
    # immutable during deployment as well.
    op.execute(sa.text(
        "UPDATE price_catalogs SET activated_at = CURRENT_TIMESTAMP "
        "WHERE is_active = true AND activated_at IS NULL"
    ))
    op.create_table(
        "audit_events",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("detection_id", sa.String(), nullable=True),
        sa.Column("resource_type", sa.String(), nullable=False),
        sa.Column("resource_id", sa.String(), nullable=False),
        sa.Column("actor", sa.String(), nullable=False),
        sa.Column("action", sa.String(), nullable=False),
        sa.Column("field", sa.String(), nullable=False),
        sa.Column("previous_value", sa.JSON(), nullable=True),
        sa.Column("new_value", sa.JSON(), nullable=True),
        sa.Column("reason", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("actor <> ''", name=op.f("ck_audit_events_audit_event_actor_nonempty")),
        sa.CheckConstraint("action <> ''", name=op.f("ck_audit_events_audit_event_action_nonempty")),
        sa.CheckConstraint("field <> ''", name=op.f("ck_audit_events_audit_event_field_nonempty")),
        sa.CheckConstraint("resource_type <> ''", name=op.f("ck_audit_events_audit_event_resource_type_nonempty")),
        sa.CheckConstraint("resource_id <> ''", name=op.f("ck_audit_events_audit_event_resource_id_nonempty")),
        sa.ForeignKeyConstraint(
            ["detection_id"], ["detected_potholes.id"],
            name=op.f("fk_audit_events_detection_id_detected_potholes"), ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_events")),
    )
    op.create_index("ix_audit_events_detection_created", "audit_events", ["detection_id", "created_at"])
    op.create_index("ix_audit_events_resource_created", "audit_events", ["resource_type", "resource_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_audit_events_resource_created", table_name="audit_events")
    op.drop_index("ix_audit_events_detection_created", table_name="audit_events")
    op.drop_table("audit_events")
    op.drop_column("price_catalogs", "activated_at")
