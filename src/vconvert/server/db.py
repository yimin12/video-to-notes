"""Persistence layer: Postgres via SQLAlchemy.

The Video row is the single source of truth for job state; note and
transcript text are stored in the DB (so the frontend needs no file
access) *and* written as files under /data/output for exports.
"""

from __future__ import annotations

import datetime as dt
import os

from sqlalchemy import Text, create_engine, func, text
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql+psycopg://vconvert:vconvert@localhost:5432/vconvert")

engine = create_engine(DATABASE_URL, pool_pre_ping=True)

STATUSES = ("downloading", "queued", "processing", "done", "failed")


class Base(DeclarativeBase):
    pass


class Video(Base):
    __tablename__ = "videos"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(default="")
    source: Mapped[str]                      # file path under /data/input, or URL
    folder: Mapped[str] = mapped_column(default="", index=True)  # e.g. "Course/Chapter 1"
    status: Mapped[str] = mapped_column(default="queued", index=True)
    stage: Mapped[str] = mapped_column(default="")         # human-readable step
    progress: Mapped[int] = mapped_column(default=0)        # 0-100
    language: Mapped[str] = mapped_column(default="")
    duration_seconds: Mapped[float] = mapped_column(default=0.0)
    error: Mapped[str] = mapped_column(Text, default="")
    note_md: Mapped[str] = mapped_column(Text, default="")
    transcript_md: Mapped[str] = mapped_column(Text, default="")
    origin_url: Mapped[str] = mapped_column(default="", index=True)  # canonical YouTube URL, "" for files
    created_at: Mapped[dt.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[dt.datetime] = mapped_column(
        server_default=func.now(), onupdate=func.now())

    def to_dict(self, full: bool = False) -> dict:
        d = {
            "id": self.id, "title": self.title, "source": self.source,
            "folder": self.folder,
            "status": self.status, "stage": self.stage, "progress": self.progress,
            "language": self.language, "duration_seconds": self.duration_seconds,
            "error": self.error,
            "origin_url": self.origin_url,
            "has_note": bool(self.note_md),
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }
        if full:
            d["note_md"] = self.note_md
            d["transcript_md"] = self.transcript_md
        return d


def init_db() -> None:
    Base.metadata.create_all(engine)
    with engine.begin() as conn:  # columns added after the first release
        conn.execute(text(
            "ALTER TABLE videos ADD COLUMN IF NOT EXISTS folder VARCHAR NOT NULL DEFAULT ''"))
        conn.execute(text(
            "ALTER TABLE videos ADD COLUMN IF NOT EXISTS origin_url VARCHAR NOT NULL DEFAULT ''"))


def session() -> Session:
    return Session(engine)
