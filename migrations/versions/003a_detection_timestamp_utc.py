"""harden detection ingestion claims and timestamps

Revision ID: 003a_detection_timestamp_utc
Revises: 003_detection_events
Create Date: 2026-08-28 00:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "003a_detection_timestamp_utc"
down_revision: Union[str, None] = "003_detection_events"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "detected_potholes",
        sa.Column("ingestion_claim_token", sa.String(), nullable=True),
    )
    op.add_column(
        "detected_potholes",
        sa.Column("ingestion_claimed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.alter_column(
        "detected_potholes",
        "detected_at",
        existing_type=sa.DateTime(),
        type_=sa.DateTime(timezone=True),
        existing_nullable=False,
        postgresql_using="detected_at AT TIME ZONE 'UTC'",
    )


def downgrade() -> None:
    op.alter_column(
        "detected_potholes",
        "detected_at",
        existing_type=sa.DateTime(timezone=True),
        type_=sa.DateTime(),
        existing_nullable=False,
        postgresql_using="detected_at AT TIME ZONE 'UTC'",
    )
    op.drop_column("detected_potholes", "ingestion_claimed_at")
    op.drop_column("detected_potholes", "ingestion_claim_token")
