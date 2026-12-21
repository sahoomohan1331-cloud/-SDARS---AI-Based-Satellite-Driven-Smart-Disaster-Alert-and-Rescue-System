"""Idempotent baseline schema matching ORION SQLAlchemy models.

Revision ID: 0001_baseline
Revises:
Create Date: 2026-12-21
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0001_baseline"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _ensure_column(inspector: sa.Inspector, table_name: str, column: sa.Column) -> None:
    existing_cols = {col["name"] for col in inspector.get_columns(table_name)}
    if column.name not in existing_cols:
        op.add_column(table_name, column)


def _ensure_index(inspector: sa.Inspector, table_name: str, index_name: str, cols: list[str], unique: bool = False) -> None:
    existing_indexes = {idx["name"] for idx in inspector.get_indexes(table_name)}
    if index_name not in existing_indexes:
        op.create_index(index_name, table_name, cols, unique=unique)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "predictions" not in tables:
        op.create_table(
            "predictions",
            sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
            sa.Column("timestamp", sa.DateTime(timezone=True), nullable=True),
            sa.Column("location_name", sa.String(), nullable=True),
            sa.Column("latitude", sa.Float(), nullable=True),
            sa.Column("longitude", sa.Float(), nullable=True),
            sa.Column("overall_risk", sa.String(), nullable=True),
            sa.Column("primary_threat", sa.String(), nullable=True),
            sa.Column("pre_override_risk_level", sa.String(length=20), nullable=True),
            sa.Column("override_applied", sa.Boolean(), nullable=True),
            sa.Column("model_source", sa.String(length=40), nullable=True),
            sa.Column("raw_hazard_confidence", sa.Float(), nullable=True),
            sa.Column("weather_data", sa.JSON(), nullable=True),
            sa.Column("risk_scores", sa.JSON(), nullable=True),
        )
        op.create_index("ix_predictions_id", "predictions", ["id"], unique=False)
    else:
        _ensure_column(inspector, "predictions", sa.Column("pre_override_risk_level", sa.String(length=20), nullable=True))
        _ensure_column(inspector, "predictions", sa.Column("override_applied", sa.Boolean(), nullable=True, server_default=sa.false()))
        _ensure_column(inspector, "predictions", sa.Column("model_source", sa.String(length=40), nullable=True))
        _ensure_column(inspector, "predictions", sa.Column("raw_hazard_confidence", sa.Float(), nullable=True))
        _ensure_index(inspector, "predictions", "ix_predictions_id", ["id"])

    if "alerts" not in tables:
        op.create_table(
            "alerts",
            sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
            sa.Column("prediction_id", sa.Integer(), sa.ForeignKey("predictions.id"), nullable=True),
            sa.Column("timestamp", sa.DateTime(timezone=True), nullable=True),
            sa.Column("alert_type", sa.String(), nullable=True),
            sa.Column("severity", sa.String(), nullable=True),
            sa.Column("recipient", sa.String(), nullable=True),
            sa.Column("message", sa.String(), nullable=True),
            sa.Column("status", sa.String(), nullable=True),
        )
        op.create_index("ix_alerts_id", "alerts", ["id"], unique=False)

    if "zones" not in tables:
        op.create_table(
            "zones",
            sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
            sa.Column("name", sa.String(), nullable=True),
            sa.Column("coordinates", sa.JSON(), nullable=True),
            sa.Column("severity_threshold", sa.String(), nullable=True),
            sa.Column("notification_channels", sa.JSON(), nullable=True),
            sa.Column("recipient_emails", sa.JSON(), nullable=True),
            sa.Column("user_id", sa.String(), nullable=True),
            sa.Column("owner_id", sa.Integer(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("is_active", sa.Integer(), nullable=True),
        )
        op.create_index("ix_zones_id", "zones", ["id"], unique=False)
    else:
        _ensure_column(inspector, "zones", sa.Column("owner_id", sa.Integer(), nullable=True))
        _ensure_index(inspector, "zones", "ix_zones_id", ["id"])

    if "users" not in tables:
        op.create_table(
            "users",
            sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
            sa.Column("email", sa.String(), nullable=True),
            sa.Column("is_verified", sa.Integer(), nullable=True),
            sa.Column("otp_code", sa.String(), nullable=True),
            sa.Column("otp_expiry", sa.DateTime(timezone=True), nullable=True),
            sa.Column("otp_attempts", sa.Integer(), nullable=True),
            sa.Column("subscribed_zones", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("ix_users_id", "users", ["id"], unique=False)
        op.create_index("ix_users_email", "users", ["email"], unique=True)
    else:
        _ensure_column(inspector, "users", sa.Column("otp_attempts", sa.Integer(), nullable=True, server_default="0"))
        _ensure_index(inspector, "users", "ix_users_id", ["id"])
        _ensure_index(inspector, "users", "ix_users_email", ["email"], unique=True)

    if "system_settings" not in tables:
        op.create_table(
            "system_settings",
            sa.Column("key", sa.String(), primary_key=True, nullable=False),
            sa.Column("value", sa.JSON(), nullable=True),
            sa.Column("description", sa.String(), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        )

    if "crowd_reports" not in tables:
        op.create_table(
            "crowd_reports",
            sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
            sa.Column("timestamp", sa.DateTime(timezone=True), nullable=True),
            sa.Column("latitude", sa.Float(), nullable=True),
            sa.Column("longitude", sa.Float(), nullable=True),
            sa.Column("location_name", sa.String(), nullable=True),
            sa.Column("report_type", sa.String(), nullable=True),
            sa.Column("description", sa.String(), nullable=True),
            sa.Column("severity", sa.String(), nullable=True),
            sa.Column("reporter_id", sa.String(), nullable=True),
            sa.Column("is_verified", sa.Integer(), nullable=True),
            sa.Column("photo_url", sa.String(), nullable=True),
        )
        op.create_index("ix_crowd_reports_id", "crowd_reports", ["id"], unique=False)

    if "river_gauges" not in tables:
        op.create_table(
            "river_gauges",
            sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
            sa.Column("timestamp", sa.DateTime(timezone=True), nullable=True),
            sa.Column("station_name", sa.String(), nullable=True),
            sa.Column("latitude", sa.Float(), nullable=True),
            sa.Column("longitude", sa.Float(), nullable=True),
            sa.Column("water_level_m", sa.Float(), nullable=True),
            sa.Column("danger_level_m", sa.Float(), nullable=True),
            sa.Column("flow_rate", sa.Float(), nullable=True),
            sa.Column("status", sa.String(), nullable=True),
        )
        op.create_index("ix_river_gauges_id", "river_gauges", ["id"], unique=False)

    if "resources" not in tables:
        op.create_table(
            "resources",
            sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
            sa.Column("name", sa.String(), nullable=True),
            sa.Column("resource_type", sa.String(), nullable=True),
            sa.Column("latitude", sa.Float(), nullable=True),
            sa.Column("longitude", sa.Float(), nullable=True),
            sa.Column("capacity", sa.Integer(), nullable=True),
            sa.Column("current_occupancy", sa.Integer(), nullable=True),
            sa.Column("status", sa.String(), nullable=True),
            sa.Column("contact_info", sa.String(), nullable=True),
            sa.Column("last_updated", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("ix_resources_id", "resources", ["id"], unique=False)

    if "historical_disasters" not in tables:
        op.create_table(
            "historical_disasters",
            sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
            sa.Column("disaster_name", sa.String(), nullable=True),
            sa.Column("disaster_type", sa.String(), nullable=True),
            sa.Column("location_name", sa.String(), nullable=True),
            sa.Column("country", sa.String(), nullable=True),
            sa.Column("latitude", sa.Float(), nullable=True),
            sa.Column("longitude", sa.Float(), nullable=True),
            sa.Column("year", sa.Integer(), nullable=True),
            sa.Column("severity", sa.String(), nullable=True),
            sa.Column("casualties", sa.Integer(), nullable=True),
            sa.Column("economic_loss_usd_m", sa.Float(), nullable=True),
            sa.Column("description", sa.String(), nullable=True),
        )
        op.create_index("ix_historical_disasters_id", "historical_disasters", ["id"], unique=False)

    if "road_statuses" not in tables:
        op.create_table(
            "road_statuses",
            sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
            sa.Column("road_id", sa.String(), nullable=True),
            sa.Column("name", sa.String(), nullable=True),
            sa.Column("latitude", sa.Float(), nullable=True),
            sa.Column("longitude", sa.Float(), nullable=True),
            sa.Column("status", sa.String(), nullable=True),
            sa.Column("reason", sa.String(), nullable=True),
            sa.Column("detour", sa.String(), nullable=True),
            sa.Column("source", sa.String(), nullable=True),
            sa.Column("timestamp", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("ix_road_statuses_id", "road_statuses", ["id"], unique=False)
        op.create_index("ix_road_statuses_road_id", "road_statuses", ["road_id"], unique=True)

    if "command_dispatches" not in tables:
        op.create_table(
            "command_dispatches",
            sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
            sa.Column("dispatch_id", sa.String(), nullable=False),
            sa.Column("action_type", sa.String(), nullable=False),
            sa.Column("target_zone", sa.String(), nullable=False),
            sa.Column("latitude", sa.Float(), nullable=False),
            sa.Column("longitude", sa.Float(), nullable=False),
            sa.Column("commander_id", sa.String(), nullable=True),
            sa.Column("notes", sa.String(), nullable=True),
            sa.Column("status", sa.String(), nullable=True),
            sa.Column("timestamp", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("ix_command_dispatches_id", "command_dispatches", ["id"], unique=False)
        op.create_index("ix_command_dispatches_dispatch_id", "command_dispatches", ["dispatch_id"], unique=True)
        op.create_index("ix_command_dispatches_timestamp", "command_dispatches", ["timestamp"], unique=False)

    if "command_counters" not in tables:
        op.create_table(
            "command_counters",
            sa.Column("key", sa.String(), primary_key=True, nullable=False),
            sa.Column("value", sa.Integer(), nullable=False),
        )

    if "audit_log" not in tables:
        op.create_table(
            "audit_log",
            sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
            sa.Column("timestamp", sa.DateTime(timezone=True), nullable=True),
            sa.Column("actor_id", sa.Integer(), nullable=True),
            sa.Column("actor_email", sa.String(), nullable=True),
            sa.Column("actor_role", sa.String(), nullable=True),
            sa.Column("action", sa.String(), nullable=False),
            sa.Column("target_type", sa.String(), nullable=True),
            sa.Column("target_id", sa.String(), nullable=True),
            sa.Column("details", sa.JSON(), nullable=True),
            sa.Column("ip_address", sa.String(), nullable=True),
            sa.Column("status", sa.String(), nullable=True),
        )
        op.create_index("ix_audit_log_id", "audit_log", ["id"], unique=False)
        op.create_index("ix_audit_log_timestamp", "audit_log", ["timestamp"], unique=False)
        op.create_index("ix_audit_log_action", "audit_log", ["action"], unique=False)


def downgrade() -> None:
    for table_name in (
        "audit_log",
        "command_counters",
        "command_dispatches",
        "road_statuses",
        "historical_disasters",
        "resources",
        "river_gauges",
        "crowd_reports",
        "system_settings",
        "users",
        "zones",
        "alerts",
        "predictions",
    ):
        op.drop_table(table_name)
