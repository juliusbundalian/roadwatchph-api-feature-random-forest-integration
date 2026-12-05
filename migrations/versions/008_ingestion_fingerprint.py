"""add write-once ingestion fingerprint

Revision ID: 008_ingestion_fingerprint
Revises: 007_repair_outcomes
Create Date: 2026-08-29 00:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "008_ingestion_fingerprint"
down_revision: Union[str, None] = "007_repair_outcomes"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "detected_potholes",
        sa.Column("ingestion_fingerprint", sa.String(length=64), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("detected_potholes", "ingestion_fingerprint")
