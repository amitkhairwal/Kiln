"""instances and events

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-28 11:37:39.540522
"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "instances",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("label", sa.String(length=32), nullable=False),
        sa.Column("plan_id", sa.String(length=32), nullable=False),
        sa.Column("image", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="provisioning", nullable=False),
        sa.Column("container_id", sa.String(length=64), nullable=True),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status in ('provisioning', 'booting', 'running', 'shutting_down', "
            "'stopped', 'deleting', 'deleted', 'failed')",
            name="ck_instances_status",
        ),
        sa.ForeignKeyConstraint(
            ["plan_id"],
            ["plans.id"],
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_instances_status", "instances", ["status"], unique=False)
    op.create_index(
        "uq_instances_user_label",
        "instances",
        ["user_id", "label"],
        unique=True,
        postgresql_where=sa.text("status <> 'deleted'"),
    )
    op.create_table(
        "instance_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("instance_id", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("from_status", sa.String(length=16), nullable=True),
        sa.Column("to_status", sa.String(length=16), nullable=False),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["instance_id"], ["instances.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_instance_events_instance_id"), "instance_events", ["instance_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_instance_events_instance_id"), table_name="instance_events")
    op.drop_table("instance_events")
    op.drop_index(
        "uq_instances_user_label",
        table_name="instances",
        postgresql_where=sa.text("status <> 'deleted'"),
    )
    op.drop_index("ix_instances_status", table_name="instances")
    op.drop_table("instances")
