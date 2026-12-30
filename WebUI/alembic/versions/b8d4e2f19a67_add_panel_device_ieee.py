"""add_panel_device_ieee

Revision ID: b8d4e2f19a67
Revises: e5f2a9c47b13
Create Date: 2026-12-30 23:30:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'b8d4e2f19a67'
down_revision: str | Sequence[str] | None = 'e5f2a9c47b13'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('panels', sa.Column('device_ieee', sa.String(length=32), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('panels', 'device_ieee')