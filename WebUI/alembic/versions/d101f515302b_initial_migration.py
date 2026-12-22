"""Initial migration

Revision ID: d101f515302b
Revises: 
Create Date: 2026-04-17 23:10:29.995191

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd101f515302b'
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # The scenarios table pre-existed outside Alembic on the original dev
    # machine, so autogenerate left this migration empty. Create it here so
    # fresh databases can run the full chain (normalize_scenario_schema
    # expects the legacy columns below).
    op.create_table(
        "scenarios",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("is_enabled", sa.Boolean(), nullable=False),
        sa.Column("trigger_type", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("trigger_config", sa.Text(), nullable=True),
        sa.Column("schedule_hour", sa.Integer(), nullable=True),
        sa.Column("schedule_minute", sa.Integer(), nullable=True),
        sa.Column("action_config", sa.Text(), nullable=True),
        sa.Column("schedule_days", sa.String(length=64), nullable=True),
        sa.Column("action_type", sa.String(length=32), nullable=True),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("scenarios")
