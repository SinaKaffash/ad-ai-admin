"""Versioned public content; internal notes are never part of a published payload."""

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from ad_ops.infrastructure.database import Base


class ContentRecord(Base):
    __tablename__ = "catalog_content"
    __table_args__ = (
        UniqueConstraint("id", "organization_id"),
        ForeignKeyConstraint(
            ["channel_id", "organization_id"], ["channels.id", "channels.organization_id"]
        ),
        CheckConstraint("kind IN ('PROFILE','FAQ','POLICY')", name="ck_content_kind"),
        Index(
            "uq_channel_profile",
            "channel_id",
            unique=True,
            postgresql_where=text("kind = 'PROFILE'"),
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    channel_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    kind: Mapped[str] = mapped_column(String(16))
    revision: Mapped[int] = mapped_column(Integer, default=1)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    internal_notes: Mapped[str] = mapped_column(Text, default="")


class ContentVersionRecord(Base):
    __tablename__ = "catalog_content_versions"
    __table_args__ = (
        UniqueConstraint("id", "organization_id"),
        UniqueConstraint("content_id", "version"),
        ForeignKeyConstraint(
            ["content_id", "organization_id"],
            ["catalog_content.id", "catalog_content.organization_id"],
        ),
        CheckConstraint("state IN ('DRAFT','PUBLISHED')", name="ck_content_version_state"),
        Index(
            "uq_content_draft", "content_id", unique=True, postgresql_where=text("state = 'DRAFT'")
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    content_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    version: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(16), default="DRAFT")
    payload: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PlanSupersessionRecord(Base):
    __tablename__ = "plan_supersessions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["version_id", "organization_id"],
            ["advertising_plan_versions.id", "advertising_plan_versions.organization_id"],
        ),
        ForeignKeyConstraint(
            ["replacement_id", "organization_id"],
            ["advertising_plan_versions.id", "advertising_plan_versions.organization_id"],
        ),
    )
    version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    replacement_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    effective_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class CatalogCommandRecord(Base):
    __tablename__ = "catalog_commands"
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    key: Mapped[str] = mapped_column(String(160), primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    result: Mapped[dict] = mapped_column(JSONB)
