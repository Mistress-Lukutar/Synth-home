"""add_device_aliases_table

Revision ID: a9c1f4b6d2e7
Revises: 7b3e9d24c1a8
Create Date: 2026-12-23 00:00:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'a9c1f4b6d2e7'
down_revision: str | Sequence[str] | None = '7b3e9d24c1a8'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'device_aliases',
        sa.Column('ieee_addr', sa.String(length=32), nullable=False),
        sa.Column('name', sa.String(length=128), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('ieee_addr'),
        if_not_exists=True,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('device_aliases')