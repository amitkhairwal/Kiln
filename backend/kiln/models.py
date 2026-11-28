from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from kiln.db import Base

# Where an instance can be, and which moves are legal, lives in kiln/states.py.
STATUSES = (
    "provisioning",
    "booting",
    "running",
    "shutting_down",
    "stopped",
    "deleting",
    "deleted",
    "failed",
)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class ApiKey(Base):
    __tablename__ = "api_keys"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(64))
    # First characters of the key, only so people can tell their keys apart in a list.
    prefix: Mapped[str] = mapped_column(String(12))
    # SHA-256 of the full key. The key itself is never stored.
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Plan(Base):
    __tablename__ = "plans"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    label: Mapped[str] = mapped_column(String(64))
    cpu_millis: Mapped[int]  # 1000 = one full core
    memory_mb: Mapped[int]
    # Money is whole micro-dollars (1_000_000 = $1) so hourly rates need no floats.
    hourly_micro_usd: Mapped[int]
    monthly_cap_micro_usd: Mapped[int]


class Instance(Base):
    __tablename__ = "instances"
    __table_args__ = (
        CheckConstraint(
            "status in (" + ", ".join(f"'{s}'" for s in STATUSES) + ")", name="ck_instances_status"
        ),
        # A label is unique per user, but a deleted instance gives its label back.
        Index(
            "uq_instances_user_label",
            "user_id",
            "label",
            unique=True,
            postgresql_where=text("status <> 'deleted'"),
        ),
        Index("ix_instances_status", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    label: Mapped[str] = mapped_column(String(32))
    plan_id: Mapped[str] = mapped_column(ForeignKey("plans.id"))
    image: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), server_default="provisioning")
    container_id: Mapped[str | None] = mapped_column(String(64))
    failure_reason: Mapped[str | None] = mapped_column(Text)
    # Host port that reaches the instance while it runs. Docker chooses it, see driver.Observed.
    port: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    # Last time the worker compared this row with Docker.
    checked_at: Mapped[datetime | None]
    deleted_at: Mapped[datetime | None]


class InstanceEvent(Base):
    """Append-only history. Every status change writes one row, nothing is updated or removed."""

    __tablename__ = "instance_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    instance_id: Mapped[int] = mapped_column(
        ForeignKey("instances.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    from_status: Mapped[str | None] = mapped_column(String(16))
    to_status: Mapped[str] = mapped_column(String(16))
    detail: Mapped[str | None] = mapped_column(Text)


class IdempotencyKey(Base):
    """What a POST /instances answered, kept so a retry with the same key gets the same answer."""

    __tablename__ = "idempotency_keys"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    key: Mapped[str] = mapped_column(String(255), primary_key=True)
    # Hash of the request body, to catch a key being reused for a different request.
    request_hash: Mapped[str] = mapped_column(String(64))
    response: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
