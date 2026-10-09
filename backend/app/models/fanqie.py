"""Durable workbench state and immutable chapter submission snapshots."""
import uuid

from sqlalchemy import Column, DateTime, ForeignKey, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.sql import func

from app.database import Base


class FanqieWorkbench(Base):
    __tablename__ = "fanqie_workbenches"

    project_id = Column(String(36), ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    state = Column(JSON, nullable=False, default=dict)
    revision = Column(Integer, nullable=False, default=0)
    run_status = Column(String(24), nullable=False, default="idle")
    mode = Column(String(24), nullable=False, default="generate")
    error = Column(Text, nullable=False, default="")
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


class FanqieQueueItem(Base):
    __tablename__ = "fanqie_queue_items"
    __table_args__ = (UniqueConstraint("project_id", "chapter_number", name="uq_fanqie_project_chapter"),)

    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    project_id = Column(String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    chapter_id = Column(String(36), ForeignKey("chapters.id", ondelete="SET NULL"))
    chapter_number = Column(Integer, nullable=False)
    title = Column(String(200), nullable=False)
    plan = Column(Text, nullable=False)
    content = Column(Text, nullable=False, default="")
    summary = Column(Text, nullable=False, default="")
    continuity = Column(Text, nullable=False, default="")
    content_hash = Column(String(64), nullable=False, default="")
    status = Column(String(24), nullable=False, default="pending")
    attempts = Column(Integer, nullable=False, default=0)
    remote_id = Column(String(80), nullable=False, default="")
    remote_status = Column(String(200), nullable=False, default="")
    error = Column(Text, nullable=False, default="")
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


class FanqieConnection(Base):
    __tablename__ = "fanqie_connections"

    user_id = Column(String(50), primary_key=True)
    encrypted_session = Column(Text, nullable=False)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())
