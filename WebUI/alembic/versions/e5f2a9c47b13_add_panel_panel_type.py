"""add_panel_panel_type

Revision ID: e5f2a9c47b13
Revises: c41e8a7f52d9
Create Date: 2026-12-30 12:00:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'e5f2a9c47b13'
down_revision: str | Sequence[str] | None = 'c41e8a7f52d9'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('panels', sa.Column('panel_type', sa.String(length=16), server_default=sa.text("'graph'"), nullable=False))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('panels', 'panel_type')