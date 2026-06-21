from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utc_now() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class ScanState(StrEnum):
    queued = "queued"
    transcribing = "transcribing"
    summarizing = "summarizing"
    complete = "complete"
    failed = "failed"


class UsageType(StrEnum):
    reservation = "reservation"
    actual = "actual"


class Podcast(Base):
    __tablename__ = "podcasts"

    id: Mapped[int] = mapped_column(primary_key=True)
    feed_url: Mapped[str] = mapped_column(String(2048), unique=True)
    title: Mapped[str] = mapped_column(String(500))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    image_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    last_refreshed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    refresh_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    episodes: Mapped[list["Episode"]] = relationship(
        back_populates="podcast", cascade="all, delete-orphan"
    )


class Episode(Base):
    __tablename__ = "episodes"
    __table_args__ = (Index("uq_episode_source", "podcast_id", "source_key", unique=True),)

    id: Mapped[int] = mapped_column(primary_key=True)
    podcast_id: Mapped[int] = mapped_column(ForeignKey("podcasts.id"), index=True)
    source_key: Mapped[str] = mapped_column(String(4096))
    title: Mapped[str] = mapped_column(String(1000))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    image_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    audio_url: Mapped[str | None] = mapped_column(String(4096), nullable=True)
    duration_seconds: Mapped[int | None] = mapped_column(nullable=True)
    podcast: Mapped[Podcast] = relationship(back_populates="episodes")
    scans: Mapped[list["Scan"]] = relationship(
        back_populates="episode", cascade="all, delete-orphan"
    )


class Scan(Base):
    __tablename__ = "scans"

    id: Mapped[int] = mapped_column(primary_key=True)
    episode_id: Mapped[int] = mapped_column(ForeignKey("episodes.id"), index=True)
    state: Mapped[str] = mapped_column(String(32), default=ScanState.queued)
    remote_id: Mapped[str | None] = mapped_column(String(200), unique=True, nullable=True)
    estimated_cost_micros: Mapped[int] = mapped_column(BigInteger)
    actual_cost_micros: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    transcript: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    episode: Mapped[Episode] = relationship(back_populates="scans")
    usage: Mapped["UsageEntry | None"] = relationship(
        back_populates="scan", uselist=False, cascade="all, delete-orphan"
    )


class BudgetSetting(Base):
    __tablename__ = "budget_settings"

    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    monthly_limit_micros: Mapped[int] = mapped_column(BigInteger, default=0)
    price_per_minute_micros: Mapped[int] = mapped_column(BigInteger, default=0)
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Calcutta")


class UsageEntry(Base):
    __tablename__ = "usage_entries"

    id: Mapped[int] = mapped_column(primary_key=True)
    scan_id: Mapped[int] = mapped_column(ForeignKey("scans.id"), unique=True)
    accounting_month: Mapped[str] = mapped_column(String(7), index=True)
    type: Mapped[str] = mapped_column(String(20))
    amount_micros: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    scan: Mapped[Scan] = relationship(back_populates="usage")

