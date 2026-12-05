"""add soft delete columns

Revision ID: 002_soft_delete
Revises: 001_initial_schema
Create Date: 2026-07-23 12:30:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = '002_soft_delete'
down_revision: Union[str, None] = '001_initial_schema'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('devices', sa.Column('deleted_at', sa.DateTime(), nullable=True))
    op.add_column('detected_potholes', sa.Column('deleted_at', sa.DateTime(), nullable=True))
    op.add_column('repair_predictions', sa.Column('deleted_at', sa.DateTime(), nullable=True))
    op.add_column('reports', sa.Column('deleted_at', sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column('reports', 'deleted_at')
    op.drop_column('repair_predictions', 'deleted_at')
    op.drop_column('detected_potholes', 'deleted_at')
    op.drop_column('devices', 'deleted_at')
