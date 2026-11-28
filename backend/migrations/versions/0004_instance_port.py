"""instance port

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-28 11:51:52.820972
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("instances", sa.Column("port", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("instances", "port")
