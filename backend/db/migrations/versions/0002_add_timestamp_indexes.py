"""Add indexes on timestamp columns for recency-sorted queries.

Revision ID: 0002_add_timestamp_indexes
Revises: 0001_baseline
Create Date: 2026-12-26
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0002_add_timestamp_indexes"
down_revision: Union[str, None] = "0001_baseline"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TIMESTAMP_INDEXES: list[tuple[str, str]] = [
    ("ix_predictions_timestamp", "predictions"),
    ("ix_alerts_timestamp", "alerts"),
    ("ix_crowd_reports_timestamp", "crowd_reports"),
    ("ix_river_gauges_timestamp", "river_gauges"),
    ("ix_road_statuses_timestamp", "road_statuses"),
]


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for index_name, table_name in _TIMESTAMP_INDEXES:
        existing_indexes = {idx["name"] for idx in inspector.get_indexes(table_name)}
        if index_name not in existing_indexes:
            op.create_index(index_name, table_name, ["timestamp"], unique=False)


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for index_name, table_name in reversed(_TIMESTAMP_INDEXES):
        existing_indexes = {idx["name"] for idx in inspector.get_indexes(table_name)}
        if index_name in existing_indexes:
            op.drop_index(index_name, table_name=table_name)
