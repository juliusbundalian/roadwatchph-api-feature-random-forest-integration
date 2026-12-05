"""add detection event provenance and durable recommendation jobs

Revision ID: 003_detection_events
Revises: 002_soft_delete
Create Date: 2026-08-28 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "003_detection_events"
down_revision: Union[str, None] = "002_soft_delete"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "detected_potholes", sa.Column("client_event_id", sa.String(), nullable=True)
    )
    op.add_column(
        "detected_potholes", sa.Column("scene_id", sa.String(), nullable=True)
    )
    op.add_column(
        "detected_potholes", sa.Column("antenna_lat", sa.Float(), nullable=True)
    )
    op.add_column(
        "detected_potholes", sa.Column("antenna_lng", sa.Float(), nullable=True)
    )
    op.add_column(
        "detected_potholes", sa.Column("gps_fix_age_ms", sa.Integer(), nullable=True)
    )
    op.add_column(
        "detected_potholes", sa.Column("gps_quality", sa.String(), nullable=True)
    )
    op.add_column(
        "detected_potholes", sa.Column("satellite_count", sa.Integer(), nullable=True)
    )
    op.add_column(
        "detected_potholes", sa.Column("hdop", sa.Float(), nullable=True)
    )
    op.add_column(
        "detected_potholes", sa.Column("heading_deg", sa.Float(), nullable=True)
    )
    op.add_column(
        "detected_potholes",
        sa.Column("pothole_offset_east_m", sa.Float(), nullable=True),
    )
    op.add_column(
        "detected_potholes",
        sa.Column("pothole_offset_north_m", sa.Float(), nullable=True),
    )
    op.add_column(
        "detected_potholes",
        sa.Column("coordinates_corrected", sa.Boolean(), nullable=True),
    )
    op.add_column(
        "detected_potholes", sa.Column("surface_type", sa.String(), nullable=True)
    )
    op.add_column(
        "detected_potholes", sa.Column("surface_source", sa.String(), nullable=True)
    )
    op.add_column(
        "detected_potholes", sa.Column("evidence_sha256", sa.String(), nullable=True)
    )
    op.add_column(
        "detected_potholes",
        sa.Column(
            "ingestion_status",
            sa.String(),
            nullable=False,
            server_default="received",
        ),
    )
    op.add_column(
        "detected_potholes",
        sa.Column(
            "measurement_status",
            sa.String(),
            nullable=False,
            server_default="pending",
        ),
    )
    op.add_column(
        "detected_potholes",
        sa.Column(
            "recommendation_status",
            sa.String(),
            nullable=False,
            server_default="pending",
        ),
    )
    op.add_column(
        "detected_potholes",
        sa.Column(
            "repair_status",
            sa.String(),
            nullable=False,
            server_default="unrepaired",
        ),
    )
    op.create_unique_constraint(
        "uq_detection_device_client_event",
        "detected_potholes",
        ["device_id", "client_event_id"],
    )

    op.add_column(
        "pothole_info", sa.Column("severity_level", sa.String(), nullable=True)
    )
    op.add_column(
        "pothole_info", sa.Column("edge_severity_level", sa.String(), nullable=True)
    )
    op.add_column(
        "pothole_info", sa.Column("max_depth_cm", sa.Float(), nullable=True)
    )
    op.add_column(
        "pothole_info", sa.Column("measurement_confidence", sa.Float(), nullable=True)
    )
    op.add_column(
        "pothole_info", sa.Column("calibration_version", sa.String(), nullable=True)
    )
    op.add_column(
        "pothole_info", sa.Column("depth_model_version", sa.String(), nullable=True)
    )
    op.add_column(
        "pothole_info", sa.Column("measurement_method", sa.String(), nullable=True)
    )

    op.create_table(
        "recommendation_jobs",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("detected_pothole_id", sa.String(), nullable=False),
        sa.Column("state", sa.String(), server_default="pending", nullable=False),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "next_attempt_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["detected_pothole_id"],
            ["detected_potholes.id"],
            name=op.f(
                "fk_recommendation_jobs_detected_pothole_id_detected_potholes"
            ),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recommendation_jobs")),
        sa.UniqueConstraint(
            "detected_pothole_id",
            name=op.f("uq_recommendation_jobs_detected_pothole_id"),
        ),
    )
    op.create_index(
        "ix_recommendation_jobs_due",
        "recommendation_jobs",
        ["state", "next_attempt_at", "lease_expires_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_table("recommendation_jobs")

    op.drop_column("pothole_info", "measurement_method")
    op.drop_column("pothole_info", "depth_model_version")
    op.drop_column("pothole_info", "calibration_version")
    op.drop_column("pothole_info", "measurement_confidence")
    op.drop_column("pothole_info", "max_depth_cm")
    op.drop_column("pothole_info", "edge_severity_level")
    op.drop_column("pothole_info", "severity_level")

    op.drop_constraint(
        "uq_detection_device_client_event",
        "detected_potholes",
        type_="unique",
    )
    op.drop_column("detected_potholes", "repair_status")
    op.drop_column("detected_potholes", "recommendation_status")
    op.drop_column("detected_potholes", "measurement_status")
    op.drop_column("detected_potholes", "ingestion_status")
    op.drop_column("detected_potholes", "evidence_sha256")
    op.drop_column("detected_potholes", "surface_source")
    op.drop_column("detected_potholes", "surface_type")
    op.drop_column("detected_potholes", "coordinates_corrected")
    op.drop_column("detected_potholes", "pothole_offset_north_m")
    op.drop_column("detected_potholes", "pothole_offset_east_m")
    op.drop_column("detected_potholes", "heading_deg")
    op.drop_column("detected_potholes", "hdop")
    op.drop_column("detected_potholes", "satellite_count")
    op.drop_column("detected_potholes", "gps_quality")
    op.drop_column("detected_potholes", "gps_fix_age_ms")
    op.drop_column("detected_potholes", "antenna_lng")
    op.drop_column("detected_potholes", "antenna_lat")
    op.drop_column("detected_potholes", "scene_id")
    op.drop_column("detected_potholes", "client_event_id")
