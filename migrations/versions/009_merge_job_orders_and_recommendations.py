"""merge deployed job orders with recommendation history

Revision ID: 009_merge_job_orders_recs
Revises: 003_job_orders, 008_ingestion_fingerprint
Create Date: 2026-08-31 00:00:00.000000
"""
from typing import Sequence, Union


revision: str = "009_merge_job_orders_recs"
down_revision: Union[str, Sequence[str], None] = (
    "003_job_orders",
    "008_ingestion_fingerprint",
)
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
