"""Create initial database schema

Revision ID: 001_initial_schema
Revises: 
Create Date: 2026-07-21 09:45:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '001_initial_schema'
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Devices Table
    op.create_table(
        'devices',
        sa.Column('device_id', sa.String(), nullable=False),
        sa.Column('label', sa.String(), nullable=False),
        sa.Column('api_key_hash', sa.String(), nullable=False),
        sa.Column('registered_at', sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint('device_id', name=op.f('pk_devices')),
        sa.UniqueConstraint('api_key_hash', name=op.f('uq_devices_api_key_hash'))
    )
    op.create_index(op.f('ix_devices_device_id'), 'devices', ['device_id'], unique=False)

    # 2. Detected Potholes Table
    op.create_table(
        'detected_potholes',
        sa.Column('id', sa.String(), nullable=False),
        sa.Column('device_id', sa.String(), nullable=False),
        sa.Column('detected_at', sa.DateTime(), nullable=False),
        sa.Column('lat', sa.Float(), nullable=False),
        sa.Column('lng', sa.Float(), nullable=False),
        sa.Column('accuracy_m', sa.Float(), nullable=False),
        sa.Column('image_ref', sa.String(), nullable=False),
        sa.Column('model_version', sa.String(), nullable=False),
        sa.Column('status', sa.String(), nullable=True),
        sa.ForeignKeyConstraint(['device_id'], ['devices.device_id'], name=op.f('fk_detected_potholes_device_id_devices')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_detected_potholes'))
    )

    # 3. Pothole Info Table
    op.create_table(
        'pothole_info',
        sa.Column('detected_pothole_id', sa.String(), nullable=False),
        sa.Column('area_cm2', sa.Float(), nullable=False),
        sa.Column('diameter_cm', sa.Float(), nullable=False),
        sa.Column('depth_cm', sa.Float(), nullable=False),
        sa.Column('severity_class', sa.String(), nullable=False),
        sa.Column('segmentation_confidence', sa.Float(), nullable=False),
        sa.ForeignKeyConstraint(['detected_pothole_id'], ['detected_potholes.id'], name=op.f('fk_pothole_info_detected_pothole_id_detected_potholes')),
        sa.PrimaryKeyConstraint('detected_pothole_id', name=op.f('pk_pothole_info'))
    )

    # 4. Repair Predictions Table
    op.create_table(
        'repair_predictions',
        sa.Column('detected_pothole_id', sa.String(), nullable=False),
        sa.Column('repair_method', sa.String(), nullable=False),
        sa.Column('labor_cost', sa.Float(), nullable=False),
        sa.Column('materials_cost', sa.Float(), nullable=False),
        sa.Column('total_cost', sa.Float(), nullable=False),
        sa.Column('confidence', sa.Float(), nullable=False),
        sa.Column('predicted_at', sa.DateTime(), nullable=True),
        sa.Column('model_version', sa.String(), nullable=False),
        sa.ForeignKeyConstraint(['detected_pothole_id'], ['detected_potholes.id'], name=op.f('fk_repair_predictions_detected_pothole_id_detected_potholes')),
        sa.PrimaryKeyConstraint('detected_pothole_id', name=op.f('pk_repair_predictions'))
    )

    # 5. Materials Table
    op.create_table(
        'materials',
        sa.Column('id', sa.String(), nullable=False),
        sa.Column('name', sa.String(), nullable=False),
        sa.Column('unit_cost', sa.Float(), nullable=False),
        sa.Column('unit', sa.String(), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_materials')),
        sa.UniqueConstraint('name', name=op.f('uq_materials_name'))
    )

    # 6. Repair Materials Table
    op.create_table(
        'repair_materials',
        sa.Column('id', sa.String(), nullable=False),
        sa.Column('prediction_id', sa.String(), nullable=False),
        sa.Column('material_id', sa.String(), nullable=False),
        sa.Column('quantity', sa.Float(), nullable=False),
        sa.Column('subtotal', sa.Float(), nullable=False),
        sa.ForeignKeyConstraint(['material_id'], ['materials.id'], name=op.f('fk_repair_materials_material_id_materials')),
        sa.ForeignKeyConstraint(['prediction_id'], ['repair_predictions.detected_pothole_id'], name=op.f('fk_repair_materials_prediction_id_repair_predictions')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_repair_materials'))
    )

    # 7. Reports Table
    op.create_table(
        'reports',
        sa.Column('id', sa.String(), nullable=False),
        sa.Column('detected_pothole_id', sa.String(), nullable=False),
        sa.Column('pdf_url', sa.String(), nullable=False),
        sa.Column('status', sa.String(), nullable=True),
        sa.Column('generated_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['detected_pothole_id'], ['detected_potholes.id'], name=op.f('fk_reports_detected_pothole_id_detected_potholes')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_reports')),
        sa.UniqueConstraint('detected_pothole_id', name=op.f('uq_reports_detected_pothole_id'))
    )


def downgrade() -> None:
    op.drop_table('reports')
    op.drop_table('repair_materials')
    op.drop_table('materials')
    op.drop_table('repair_predictions')
    op.drop_table('pothole_info')
    op.drop_table('detected_potholes')
    op.drop_index(op.f('ix_devices_device_id'), table_name='devices')
    op.drop_table('devices')
