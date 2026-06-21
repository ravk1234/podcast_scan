# Podscan MVP Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a local FastAPI dashboard that ingests podcast RSS feeds, transcribes selected episode audio with AssemblyAI, shows summaries and transcripts, and enforces a hard monthly budget.

**Architecture:** A single FastAPI process uses SQLAlchemy with SQLite for persistence, server-rendered Jinja templates for the dashboard, and an in-process asynchronous scan runner. RSS fetching, budgeting, and AssemblyAI access sit behind focused service interfaces so they can be tested without live network calls.

**Tech Stack:** Python 3.12, FastAPI, Uvicorn, SQLAlchemy 2, Alembic, Jinja2, HTTPX, feedparser, AssemblyAI Python SDK, pytest, pytest-asyncio, and Ruff.

---

## File Map

- `pyproject.toml`: package metadata, runtime dependencies, and test/lint configuration.
- `.env.example`: documented environment-variable names without secrets.
- `src/podscan/config.py`: environment-backed application settings.
- `src/podscan/db.py`: SQLAlchemy engine, sessions, and schema initialization.
- `src/podscan/models.py`: podcast, episode, scan, budget, and usage tables.
- `src/podscan/feed.py`: safe RSS retrieval and normalized feed parsing.
- `src/podscan/budget.py`: integer cost estimation and atomic reservation lifecycle.
- `src/podscan/assemblyai_client.py`: application-owned AssemblyAI adapter.
- `src/podscan/scans.py`: scan state machine, processing, and restart recovery.
- `src/podscan/web.py`: dashboard routes and dependency wiring.
- `src/podscan/main.py`: FastAPI application factory and lifespan worker.
- `src/podscan/templates/*.html`: server-rendered dashboard pages.
- `src/podscan/static/app.css`: responsive dashboard styling.
- `tests/`: unit, integration, and HTTP behavior tests.

### Task 1: Bootstrap the Package and Persistence Layer

**Files:**
- Create: `pyproject.toml`
- Create: `.env.example`
- Create: `src/podscan/__init__.py`
- Create: `src/podscan/config.py`
- Create: `src/podscan/db.py`
- Create: `src/podscan/models.py`
- Create: `tests/conftest.py`
- Create: `tests/test_models.py`

- [ ] **Step 1: Write the failing persistence test**

```python
# tests/test_models.py
from sqlalchemy import select

from podscan.models import BudgetSetting, Podcast


def test_schema_persists_podcast_and_default_budget(db_session):
    db_session.add(Podcast(feed_url="https://example.com/feed.xml", title="Example"))
    db_session.add(
        BudgetSetting(
            id=1,
            monthly_limit_micros=2_000_000,
            price_per_minute_micros=15_000,
            currency="USD",
            timezone="Asia/Calcutta",
        )
    )
    db_session.commit()

    assert db_session.scalar(select(Podcast)).title == "Example"
    assert db_session.get(BudgetSetting, 1).monthly_limit_micros == 2_000_000
```

- [ ] **Step 2: Run the test and verify RED**

Run: `python -m pytest tests/test_models.py -q`

Expected: FAIL because `podscan.models` does not exist.

- [ ] **Step 3: Add package configuration and dependencies**

```toml
# pyproject.toml
[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[project]
name = "podscan"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = [
  "alembic>=1.16,<2",
  "assemblyai>=0.44,<1",
  "fastapi>=0.115,<1",
  "feedparser>=6.0.11,<7",
  "httpx>=0.28,<1",
  "jinja2>=3.1,<4",
  "python-multipart>=0.0.20,<1",
  "sqlalchemy>=2.0.40,<3",
  "uvicorn[standard]>=0.34,<1",
]

[project.optional-dependencies]
dev = [
  "pytest>=8.3,<9",
  "pytest-asyncio>=0.26,<1",
  "ruff>=0.12,<1",
]

[tool.hatch.build.targets.wheel]
packages = ["src/podscan"]

[tool.pytest.ini_options]
testpaths = ["tests"]
asyncio_mode = "auto"

[tool.ruff]
line-length = 100
target-version = "py312"
```

```dotenv
# .env.example
ASSEMBLYAI_API_KEY=
DATABASE_URL=sqlite:///./podscan.db
APP_TIMEZONE=Asia/Calcutta
SCAN_POLL_SECONDS=5
```

- [ ] **Step 4: Implement settings, models, and database helpers**

```python
# src/podscan/config.py
from dataclasses import dataclass
import os


@dataclass(frozen=True)
class Settings:
    database_url: str = os.getenv("DATABASE_URL", "sqlite:///./podscan.db")
    assemblyai_api_key: str | None = os.getenv("ASSEMBLYAI_API_KEY")
    app_timezone: str = os.getenv("APP_TIMEZONE", "Asia/Calcutta")
    scan_poll_seconds: float = float(os.getenv("SCAN_POLL_SECONDS", "5"))


def get_settings() -> Settings:
    return Settings()
```

```python
# src/podscan/models.py
from datetime import datetime
from enum import StrEnum

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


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
    description: Mapped[str | None] = mapped_column(Text)
    image_url: Mapped[str | None] = mapped_column(String(2048))
    last_refreshed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    refresh_error: Mapped[str | None] = mapped_column(Text)
    episodes: Mapped[list["Episode"]] = relationship(
        back_populates="podcast", cascade="all, delete-orphan"
    )


class Episode(Base):
    __tablename__ = "episodes"
    __table_args__ = (Index("uq_episode_source", "podcast_id", "source_key", unique=True),)
    id: Mapped[int] = mapped_column(primary_key=True)
    podcast_id: Mapped[int] = mapped_column(ForeignKey("podcasts.id"))
    source_key: Mapped[str] = mapped_column(String(2048))
    title: Mapped[str] = mapped_column(String(1000))
    description: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    image_url: Mapped[str | None] = mapped_column(String(2048))
    audio_url: Mapped[str | None] = mapped_column(String(4096))
    duration_seconds: Mapped[int | None]
    podcast: Mapped[Podcast] = relationship(back_populates="episodes")
    scans: Mapped[list["Scan"]] = relationship(back_populates="episode")


class Scan(Base):
    __tablename__ = "scans"
    id: Mapped[int] = mapped_column(primary_key=True)
    episode_id: Mapped[int] = mapped_column(ForeignKey("episodes.id"), index=True)
    state: Mapped[str] = mapped_column(String(32), default=ScanState.queued)
    remote_id: Mapped[str | None] = mapped_column(String(200), unique=True)
    estimated_cost_micros: Mapped[int] = mapped_column(BigInteger)
    actual_cost_micros: Mapped[int | None] = mapped_column(BigInteger)
    transcript: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    episode: Mapped[Episode] = relationship(back_populates="scans")
    usage: Mapped["UsageEntry | None"] = relationship(back_populates="scan", uselist=False)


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
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    scan: Mapped[Scan] = relationship(back_populates="usage")
```

```python
# src/podscan/db.py
from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from podscan.models import Base


def build_session_factory(database_url: str) -> sessionmaker[Session]:
    kwargs = {"check_same_thread": False} if database_url.startswith("sqlite") else {}
    engine = create_engine(database_url, connect_args=kwargs)
    Base.metadata.create_all(engine)
    return sessionmaker(engine, expire_on_commit=False)


def session_dependency(factory: sessionmaker[Session]) -> Iterator[Session]:
    with factory() as session:
        yield session
```

```python
# tests/conftest.py
import pytest

from podscan.db import build_session_factory


@pytest.fixture
def db_session(tmp_path):
    factory = build_session_factory(f"sqlite:///{tmp_path / 'test.db'}")
    with factory() as session:
        yield session
```

- [ ] **Step 5: Run the persistence test and verify GREEN**

Run: `python -m pytest tests/test_models.py -q`

Expected: `1 passed`.

- [ ] **Step 6: Commit**

```bash
git add pyproject.toml .env.example src/podscan tests/conftest.py tests/test_models.py
git commit -m "feat: bootstrap Podscan persistence"
```

### Task 2: Safely Fetch and Parse Podcast Feeds

**Files:**
- Create: `src/podscan/feed.py`
- Create: `tests/test_feed.py`

- [ ] **Step 1: Write failing feed tests**

```python
# tests/test_feed.py
from pathlib import Path

import pytest

from podscan.feed import FeedError, parse_duration, parse_feed, validate_public_url


def test_rejects_private_feed_destination(monkeypatch):
    monkeypatch.setattr("socket.getaddrinfo", lambda *args: [(2, 1, 6, "", ("127.0.0.1", 0))])
    with pytest.raises(FeedError, match="public address"):
        validate_public_url("http://internal.test/feed")


def test_parses_podcast_episode_and_duration():
    xml = Path("tests/fixtures/feed.xml").read_bytes()
    result = parse_feed(xml, "https://example.com/feed.xml")
    assert result.title == "Example Show"
    assert result.episodes[0].source_key == "episode-1"
    assert result.episodes[0].audio_url == "https://cdn.example.com/episode-1.mp3"
    assert result.episodes[0].duration_seconds == 3723


@pytest.mark.parametrize(("value", "expected"), [("01:02:03", 3723), ("12:03", 723), ("90", 90)])
def test_parses_duration(value, expected):
    assert parse_duration(value) == expected
```

```xml
<!-- tests/fixtures/feed.xml -->
<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">
  <channel>
    <title>Example Show</title>
    <description>A useful show</description>
    <item>
      <guid>episode-1</guid>
      <title>First Episode</title>
      <description>Episode notes</description>
      <pubDate>Sat, 21 Jun 2026 10:00:00 GMT</pubDate>
      <itunes:duration>01:02:03</itunes:duration>
      <enclosure url="https://cdn.example.com/episode-1.mp3" type="audio/mpeg"/>
    </item>
  </channel>
</rss>
```

- [ ] **Step 2: Run tests and verify RED**

Run: `python -m pytest tests/test_feed.py -q`

Expected: FAIL because `podscan.feed` does not exist.

- [ ] **Step 3: Implement safe fetching and normalized parsing**

```python
# src/podscan/feed.py
from dataclasses import dataclass
from datetime import datetime
import ipaddress
import socket
from urllib.parse import urlparse

import feedparser
import httpx


class FeedError(ValueError):
    pass


@dataclass(frozen=True)
class ParsedEpisode:
    source_key: str
    title: str
    description: str | None
    published_at: datetime | None
    image_url: str | None
    audio_url: str | None
    duration_seconds: int | None


@dataclass(frozen=True)
class ParsedFeed:
    feed_url: str
    title: str
    description: str | None
    image_url: str | None
    episodes: list[ParsedEpisode]


def validate_public_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise FeedError("Feed URL must use HTTP or HTTPS")
    for info in socket.getaddrinfo(parsed.hostname, parsed.port or 443, type=socket.SOCK_STREAM):
        address = ipaddress.ip_address(info[4][0])
        if not address.is_global:
            raise FeedError("Feed URL must resolve to a public address")


def parse_duration(value: str | int | None) -> int | None:
    if value is None:
        return None
    parts = str(value).strip().split(":")
    try:
        numbers = [int(part) for part in parts]
    except ValueError:
        return None
    if len(numbers) == 3:
        return numbers[0] * 3600 + numbers[1] * 60 + numbers[2]
    if len(numbers) == 2:
        return numbers[0] * 60 + numbers[1]
    return numbers[0] if len(numbers) == 1 else None


def parse_feed(content: bytes, feed_url: str) -> ParsedFeed:
    parsed = feedparser.parse(content)
    if parsed.bozo and not parsed.entries:
        raise FeedError("The URL did not return a valid podcast feed")
    title = parsed.feed.get("title")
    if not title:
        raise FeedError("Podcast feed has no title")
    episodes = []
    for entry in parsed.entries:
        enclosures = entry.get("enclosures", [])
        audio_url = enclosures[0].get("href") if enclosures else None
        source_key = str(entry.get("id") or audio_url or "")
        if not source_key:
            continue
        published = entry.get("published_parsed")
        published_at = datetime(*published[:6]) if published else None
        episodes.append(
            ParsedEpisode(
                source_key=source_key,
                title=entry.get("title", "Untitled episode"),
                description=entry.get("summary"),
                published_at=published_at,
                image_url=(entry.get("image") or {}).get("href"),
                audio_url=audio_url,
                duration_seconds=parse_duration(entry.get("itunes_duration")),
            )
        )
    return ParsedFeed(
        feed_url=feed_url,
        title=title,
        description=parsed.feed.get("subtitle") or parsed.feed.get("description"),
        image_url=(parsed.feed.get("image") or {}).get("href"),
        episodes=episodes,
    )


async def fetch_feed(url: str) -> ParsedFeed:
    validate_public_url(url)
    async with httpx.AsyncClient(follow_redirects=False, timeout=15) as client:
        response = await client.get(url, headers={"User-Agent": "Podscan/0.1"})
        response.raise_for_status()
        if len(response.content) > 5_000_000:
            raise FeedError("Podcast feed is larger than 5 MB")
    return parse_feed(response.content, url)
```

- [ ] **Step 4: Run feed tests and verify GREEN**

Run: `python -m pytest tests/test_feed.py -q`

Expected: `5 passed`.

- [ ] **Step 5: Commit**

```bash
git add src/podscan/feed.py tests/test_feed.py tests/fixtures/feed.xml
git commit -m "feat: parse podcast RSS feeds safely"
```

### Task 3: Enforce the Hard Monthly Budget

**Files:**
- Create: `src/podscan/budget.py`
- Create: `tests/test_budget.py`

- [ ] **Step 1: Write failing budget tests**

```python
# tests/test_budget.py
from datetime import datetime

import pytest

from podscan.budget import BudgetExceeded, estimate_cost, reserve_scan
from podscan.models import BudgetSetting, Episode, Podcast, UsageEntry


def test_estimate_rounds_up_to_billable_minute():
    assert estimate_cost(duration_seconds=61, price_per_minute_micros=10_000) == 20_000


def test_reservation_rejects_amount_above_remaining_budget(db_session):
    podcast = Podcast(feed_url="https://example.com/feed", title="Show")
    episode = Episode(
        podcast=podcast,
        source_key="one",
        title="One",
        audio_url="https://cdn.example.com/one.mp3",
        duration_seconds=600,
    )
    db_session.add_all(
        [podcast, episode, BudgetSetting(id=1, monthly_limit_micros=50_000, price_per_minute_micros=10_000)]
    )
    db_session.commit()

    with pytest.raises(BudgetExceeded):
        reserve_scan(db_session, episode, now=datetime(2026, 6, 21))

    assert db_session.query(UsageEntry).count() == 0
```

- [ ] **Step 2: Run tests and verify RED**

Run: `python -m pytest tests/test_budget.py -q`

Expected: FAIL because `podscan.budget` does not exist.

- [ ] **Step 3: Implement estimation and atomic reservations**

```python
# src/podscan/budget.py
from datetime import datetime
from math import ceil

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from podscan.models import BudgetSetting, Episode, Scan, ScanState, UsageEntry, UsageType


class BudgetExceeded(ValueError):
    def __init__(self, required: int, remaining: int):
        super().__init__("Monthly budget is insufficient")
        self.required = required
        self.remaining = remaining


def estimate_cost(duration_seconds: int, price_per_minute_micros: int) -> int:
    return ceil(duration_seconds / 60) * price_per_minute_micros


def reserve_scan(session: Session, episode: Episode, now: datetime) -> Scan:
    if not episode.audio_url or not episode.duration_seconds:
        raise ValueError("Episode requires an audio URL and duration")
    setting = session.get(BudgetSetting, 1)
    if setting is None:
        raise ValueError("Budget settings are not configured")
    amount = estimate_cost(episode.duration_seconds, setting.price_per_minute_micros)
    month = now.strftime("%Y-%m")
    used = session.scalar(
        select(func.coalesce(func.sum(UsageEntry.amount_micros), 0)).where(
            UsageEntry.accounting_month == month
        )
    )
    remaining = max(setting.monthly_limit_micros - int(used), 0)
    if amount > remaining:
        raise BudgetExceeded(amount, remaining)
    active = session.scalar(
        select(Scan).where(
            Scan.episode_id == episode.id,
            Scan.state.in_([ScanState.queued, ScanState.transcribing, ScanState.summarizing]),
        )
    )
    if active:
        raise ValueError("Episode already has an active scan")
    scan = Scan(episode=episode, state=ScanState.queued, estimated_cost_micros=amount)
    session.add(scan)
    session.flush()
    session.add(
        UsageEntry(
            scan=scan,
            accounting_month=month,
            type=UsageType.reservation,
            amount_micros=amount,
        )
    )
    session.commit()
    return scan


def finalize_usage(scan: Scan) -> None:
    scan.usage.type = UsageType.actual
    scan.actual_cost_micros = scan.usage.amount_micros


def release_reservation(session: Session, scan: Scan) -> None:
    if scan.usage and scan.usage.type == UsageType.reservation:
        session.delete(scan.usage)
```

- [ ] **Step 4: Run budget tests and verify GREEN**

Run: `python -m pytest tests/test_budget.py -q`

Expected: `2 passed`.

- [ ] **Step 5: Commit**

```bash
git add src/podscan/budget.py tests/test_budget.py
git commit -m "feat: enforce monthly scan budget"
```

### Task 4: Integrate AssemblyAI Behind an Adapter

**Files:**
- Create: `src/podscan/assemblyai_client.py`
- Create: `tests/test_assemblyai_client.py`

- [ ] **Step 1: Write the failing adapter test**

```python
# tests/test_assemblyai_client.py
from types import SimpleNamespace

from podscan.assemblyai_client import AssemblyAIClient, RemoteState


def test_submit_uses_url_transcription_and_summary(monkeypatch):
    captured = {}

    class FakeTranscriber:
        def submit(self, audio_url, config):
            captured["url"] = audio_url
            captured["summarization"] = config.summarization
            return SimpleNamespace(id="remote-1")

    monkeypatch.setattr("assemblyai.Transcriber", FakeTranscriber)
    client = AssemblyAIClient("secret")

    assert client.submit("https://cdn.example.com/episode.mp3") == "remote-1"
    assert captured == {
        "url": "https://cdn.example.com/episode.mp3",
        "summarization": True,
    }


def test_get_maps_completed_transcript(monkeypatch):
    remote = SimpleNamespace(
        status="completed", text="Transcript", summary="- First point\n- Second point", error=None
    )
    monkeypatch.setattr("assemblyai.Transcript.get_by_id", lambda remote_id: remote)

    result = AssemblyAIClient("secret").get("remote-1")

    assert result.state is RemoteState.complete
    assert result.transcript == "Transcript"
```

- [ ] **Step 2: Run tests and verify RED**

Run: `python -m pytest tests/test_assemblyai_client.py -q`

Expected: FAIL because `podscan.assemblyai_client` does not exist.

- [ ] **Step 3: Implement the official SDK adapter**

```python
# src/podscan/assemblyai_client.py
from dataclasses import dataclass
from enum import StrEnum

import assemblyai as aai


class RemoteState(StrEnum):
    processing = "processing"
    complete = "complete"
    failed = "failed"


@dataclass(frozen=True)
class RemoteTranscript:
    state: RemoteState
    transcript: str | None = None
    summary: str | None = None
    error: str | None = None


class AssemblyAIClient:
    def __init__(self, api_key: str):
        aai.settings.api_key = api_key
        aai.settings.base_url = "https://api.assemblyai.com"

    def submit(self, audio_url: str) -> str:
        config = aai.TranscriptionConfig(
            speech_models=["universal-3-pro", "universal-2"],
            language_detection=True,
            speaker_labels=True,
            summarization=True,
            summary_model=aai.SummarizationModel.informative,
            summary_type=aai.SummarizationType.bullets,
        )
        return aai.Transcriber().submit(audio_url, config=config).id

    def get(self, remote_id: str) -> RemoteTranscript:
        transcript = aai.Transcript.get_by_id(remote_id)
        status = str(transcript.status)
        if status == "error":
            return RemoteTranscript(RemoteState.failed, error="AssemblyAI transcription failed")
        if status != "completed":
            return RemoteTranscript(RemoteState.processing)
        return RemoteTranscript(
            RemoteState.complete,
            transcript=transcript.text or "",
            summary=transcript.summary or "",
        )
```

- [ ] **Step 4: Run adapter tests and verify GREEN**

Run: `python -m pytest tests/test_assemblyai_client.py -q`

Expected: `2 passed` without a network call.

- [ ] **Step 5: Commit**

```bash
git add src/podscan/assemblyai_client.py tests/test_assemblyai_client.py
git commit -m "feat: add AssemblyAI transcription adapter"
```

### Task 5: Process and Recover Scan Jobs

**Files:**
- Create: `src/podscan/scans.py`
- Create: `tests/test_scans.py`

- [ ] **Step 1: Write failing scan lifecycle tests**

```python
# tests/test_scans.py
from podscan.assemblyai_client import RemoteState, RemoteTranscript
from podscan.models import ScanState
from podscan.scans import process_scan_once


class FakeAssemblyAI:
    def __init__(self):
        self.submitted = []

    def submit(self, audio_url):
        self.submitted.append(audio_url)
        return "remote-1"

    def get(self, remote_id):
        return RemoteTranscript(RemoteState.complete, "Transcript", "- Summary")


def test_scan_submits_then_completes(db_session, reserved_scan):
    client = FakeAssemblyAI()

    process_scan_once(db_session, reserved_scan.id, client)
    process_scan_once(db_session, reserved_scan.id, client)

    db_session.refresh(reserved_scan)
    assert reserved_scan.state == ScanState.complete
    assert reserved_scan.remote_id == "remote-1"
    assert reserved_scan.transcript == "Transcript"
    assert reserved_scan.usage.type == "actual"
```

Add a `reserved_scan` fixture to `tests/conftest.py` that creates a podcast, episode, budget setting, and calls `reserve_scan` with `datetime(2026, 6, 21)`.

- [ ] **Step 2: Run tests and verify RED**

Run: `python -m pytest tests/test_scans.py -q`

Expected: FAIL because `podscan.scans` does not exist.

- [ ] **Step 3: Implement one-step processing and recovery queries**

```python
# src/podscan/scans.py
import asyncio
from datetime import datetime
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from podscan.assemblyai_client import RemoteState, RemoteTranscript
from podscan.budget import finalize_usage, release_reservation
from podscan.models import Scan, ScanState


class TranscriptionClient(Protocol):
    def submit(self, audio_url: str) -> str:
        raise NotImplementedError

    def get(self, remote_id: str) -> RemoteTranscript:
        raise NotImplementedError


def process_scan_once(session: Session, scan_id: int, client: TranscriptionClient) -> None:
    scan = session.get(Scan, scan_id)
    if scan is None or scan.state in {ScanState.complete, ScanState.failed}:
        return
    try:
        if scan.remote_id is None:
            scan.remote_id = client.submit(scan.episode.audio_url)
            scan.state = ScanState.transcribing
            scan.started_at = datetime.utcnow()
            session.commit()
            return
        result = client.get(scan.remote_id)
        if result.state is RemoteState.processing:
            return
        if result.state is RemoteState.failed:
            scan.state = ScanState.failed
            scan.error_message = result.error
            scan.completed_at = datetime.utcnow()
            release_reservation(session, scan)
        else:
            scan.state = ScanState.summarizing
            session.flush()
            scan.transcript = result.transcript
            scan.summary = result.summary
            finalize_usage(scan)
            scan.state = ScanState.complete
            scan.completed_at = datetime.utcnow()
        session.commit()
    except Exception:
        session.rollback()
        scan = session.get(Scan, scan_id)
        scan.state = ScanState.failed
        scan.error_message = "The transcription service could not process this episode"
        scan.completed_at = datetime.utcnow()
        release_reservation(session, scan)
        session.commit()


async def scan_worker(
    factory: sessionmaker[Session], client: TranscriptionClient, poll_seconds: float
) -> None:
    while True:
        with factory() as session:
            ids = session.scalars(
                select(Scan.id).where(
                    Scan.state.in_([ScanState.queued, ScanState.transcribing, ScanState.summarizing])
                )
            ).all()
        for scan_id in ids:
            with factory() as session:
                await asyncio.to_thread(process_scan_once, session, scan_id, client)
        await asyncio.sleep(poll_seconds)
```

- [ ] **Step 4: Run scan tests and verify GREEN**

Run: `python -m pytest tests/test_scans.py -q`

Expected: scan lifecycle and failure/recovery tests pass.

- [ ] **Step 5: Commit**

```bash
git add src/podscan/scans.py tests/conftest.py tests/test_scans.py
git commit -m "feat: process and recover scan jobs"
```

### Task 6: Build the Dashboard Routes

**Files:**
- Create: `src/podscan/web.py`
- Create: `src/podscan/main.py`
- Create: `tests/test_web.py`

- [ ] **Step 1: Write failing HTTP workflow tests**

```python
# tests/test_web.py
from fastapi.testclient import TestClient

from podscan.main import create_app


def test_dashboard_adds_feed_and_lists_podcast(tmp_path, monkeypatch, parsed_feed):
    async def fake_fetch(url):
        return parsed_feed

    monkeypatch.setattr("podscan.web.fetch_feed", fake_fetch)
    app = create_app(database_url=f"sqlite:///{tmp_path / 'web.db'}", start_worker=False)
    client = TestClient(app)

    response = client.post(
        "/podcasts", data={"feed_url": "https://example.com/feed.xml"}, follow_redirects=True
    )

    assert response.status_code == 200
    assert "Example Show" in response.text


def test_over_budget_scan_returns_explanation(client_with_episode):
    response = client_with_episode.post("/episodes/1/scans", follow_redirects=True)
    assert response.status_code == 200
    assert "Monthly budget is insufficient" in response.text
```

- [ ] **Step 2: Run tests and verify RED**

Run: `python -m pytest tests/test_web.py -q`

Expected: FAIL because the app factory and routes do not exist.

- [ ] **Step 3: Implement route handlers and application factory**

```python
# src/podscan/web.py
from collections.abc import Iterator
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from podscan.budget import BudgetExceeded, estimate_cost, reserve_scan
from podscan.feed import FeedError, ParsedFeed, fetch_feed
from podscan.models import BudgetSetting, Episode, Podcast, Scan, UsageEntry


router = APIRouter()
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")


def get_session(request: Request) -> Iterator[Session]:
    with request.app.state.session_factory() as session:
        yield session


def _micros(value: str) -> int:
    try:
        amount = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError("Enter a valid monetary amount") from exc
    if amount < 0:
        raise ValueError("Monetary amounts cannot be negative")
    return int(amount * 1_000_000)


def _upsert_feed(session: Session, parsed: ParsedFeed) -> Podcast:
    podcast = session.scalar(select(Podcast).where(Podcast.feed_url == parsed.feed_url))
    if podcast is None:
        podcast = Podcast(feed_url=parsed.feed_url, title=parsed.title)
        session.add(podcast)
        session.flush()
    podcast.title = parsed.title
    podcast.description = parsed.description
    podcast.image_url = parsed.image_url
    podcast.last_refreshed_at = datetime.utcnow()
    podcast.refresh_error = None
    existing = {
        episode.source_key: episode
        for episode in session.scalars(select(Episode).where(Episode.podcast_id == podcast.id))
    }
    for item in parsed.episodes:
        episode = existing.get(item.source_key)
        if episode is None:
            episode = Episode(podcast=podcast, source_key=item.source_key, title=item.title)
            session.add(episode)
        episode.title = item.title
        episode.description = item.description
        episode.published_at = item.published_at
        episode.image_url = item.image_url
        episode.audio_url = item.audio_url
        episode.duration_seconds = item.duration_seconds
    session.commit()
    return podcast


def _budget_context(session: Session) -> dict[str, int | BudgetSetting]:
    setting = session.get(BudgetSetting, 1)
    month = datetime.utcnow().strftime("%Y-%m")
    used = int(
        session.scalar(
            select(func.coalesce(func.sum(UsageEntry.amount_micros), 0)).where(
                UsageEntry.accounting_month == month
            )
        )
    )
    return {"budget": setting, "used_micros": used, "remaining_micros": max(setting.monthly_limit_micros - used, 0)}


@router.get("/", response_class=HTMLResponse)
def dashboard(request: Request, session: Session = Depends(get_session)):
    podcasts = session.scalars(select(Podcast).order_by(Podcast.title)).all()
    return templates.TemplateResponse(
        request, "dashboard.html", {"podcasts": podcasts, **_budget_context(session)}
    )


@router.post("/podcasts")
async def add_podcast(
    request: Request,
    feed_url: Annotated[str, Form()],
    session: Session = Depends(get_session),
):
    try:
        podcast = _upsert_feed(session, await fetch_feed(feed_url.strip()))
    except (FeedError, httpx.HTTPError) as exc:
        podcasts = session.scalars(select(Podcast).order_by(Podcast.title)).all()
        return templates.TemplateResponse(
            request,
            "dashboard.html",
            {"podcasts": podcasts, "error": str(exc), **_budget_context(session)},
            status_code=422,
        )
    return RedirectResponse(f"/podcasts/{podcast.id}", status_code=303)


@router.post("/podcasts/{podcast_id}/refresh")
async def refresh_podcast(
    podcast_id: int, request: Request, session: Session = Depends(get_session)
):
    podcast = session.get(Podcast, podcast_id)
    if podcast is None:
        raise HTTPException(404)
    try:
        _upsert_feed(session, await fetch_feed(podcast.feed_url))
    except (FeedError, httpx.HTTPError) as exc:
        podcast.refresh_error = str(exc)
        session.commit()
    return RedirectResponse(f"/podcasts/{podcast_id}", status_code=303)


@router.get("/podcasts/{podcast_id}", response_class=HTMLResponse)
def podcast_detail(
    podcast_id: int, request: Request, session: Session = Depends(get_session)
):
    podcast = session.get(Podcast, podcast_id)
    if podcast is None:
        raise HTTPException(404)
    episodes = session.scalars(
        select(Episode)
        .where(Episode.podcast_id == podcast_id)
        .order_by(Episode.published_at.desc().nullslast())
    ).all()
    setting = session.get(BudgetSetting, 1)
    estimates = {
        episode.id: estimate_cost(episode.duration_seconds, setting.price_per_minute_micros)
        for episode in episodes
        if episode.duration_seconds
    }
    return templates.TemplateResponse(
        request,
        "podcast.html",
        {"podcast": podcast, "episodes": episodes, "estimates": estimates, **_budget_context(session)},
    )


@router.get("/episodes/{episode_id}", response_class=HTMLResponse)
def episode_detail(
    episode_id: int,
    request: Request,
    error: str | None = None,
    session: Session = Depends(get_session),
):
    episode = session.get(Episode, episode_id)
    if episode is None:
        raise HTTPException(404)
    scans = session.scalars(
        select(Scan).where(Scan.episode_id == episode_id).order_by(Scan.created_at.desc())
    ).all()
    setting = session.get(BudgetSetting, 1)
    estimate = (
        estimate_cost(episode.duration_seconds, setting.price_per_minute_micros)
        if episode.duration_seconds
        else None
    )
    return templates.TemplateResponse(
        request,
        "episode.html",
        {"episode": episode, "scans": scans, "estimate": estimate, "error": error, **_budget_context(session)},
    )


@router.post("/episodes/{episode_id}/scans")
def start_scan(episode_id: int, session: Session = Depends(get_session)):
    episode = session.get(Episode, episode_id)
    if episode is None:
        raise HTTPException(404)
    try:
        reserve_scan(session, episode, datetime.utcnow())
    except (BudgetExceeded, ValueError) as exc:
        return RedirectResponse(f"/episodes/{episode_id}?error={str(exc)}", status_code=303)
    return RedirectResponse(f"/episodes/{episode_id}", status_code=303)


@router.get("/scans/{scan_id}/status")
def scan_status(scan_id: int, session: Session = Depends(get_session)):
    scan = session.get(Scan, scan_id)
    if scan is None:
        raise HTTPException(404)
    return JSONResponse({"id": scan.id, "state": scan.state, "error": scan.error_message})


@router.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, session: Session = Depends(get_session)):
    return templates.TemplateResponse(
        request,
        "settings.html",
        {"api_key_configured": bool(request.app.state.settings.assemblyai_api_key), **_budget_context(session)},
    )


@router.post("/settings")
def save_settings(
    monthly_limit: Annotated[str, Form()],
    price_per_minute: Annotated[str, Form()],
    currency: Annotated[str, Form()],
    timezone: Annotated[str, Form()],
    session: Session = Depends(get_session),
):
    setting = session.get(BudgetSetting, 1)
    setting.monthly_limit_micros = _micros(monthly_limit)
    setting.price_per_minute_micros = _micros(price_per_minute)
    setting.currency = currency.strip().upper()
    setting.timezone = timezone.strip()
    session.commit()
    return RedirectResponse("/settings", status_code=303)
```

```python
# src/podscan/main.py
import asyncio
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from podscan.assemblyai_client import AssemblyAIClient
from podscan.config import Settings, get_settings
from podscan.db import build_session_factory
from podscan.models import BudgetSetting
from podscan.scans import scan_worker
from podscan.web import router


def create_app(database_url: str | None = None, start_worker: bool = True) -> FastAPI:
    settings = get_settings()
    if database_url:
        settings = Settings(
            database_url=database_url,
            assemblyai_api_key=settings.assemblyai_api_key,
            app_timezone=settings.app_timezone,
            scan_poll_seconds=settings.scan_poll_seconds,
        )
    factory = build_session_factory(settings.database_url)
    with factory() as session:
        if session.get(BudgetSetting, 1) is None:
            session.add(BudgetSetting(id=1, timezone=settings.app_timezone))
            session.commit()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        task = None
        if start_worker and settings.assemblyai_api_key:
            client = AssemblyAIClient(settings.assemblyai_api_key)
            task = asyncio.create_task(scan_worker(factory, client, settings.scan_poll_seconds))
        yield
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    app = FastAPI(title="Podscan", lifespan=lifespan)
    app.state.settings = settings
    app.state.session_factory = factory
    app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
    app.include_router(router)
    return app
```

- [ ] **Step 4: Run HTTP tests and verify GREEN**

Run: `python -m pytest tests/test_web.py -q`

Expected: add-feed, validation, budget rejection, and settings tests pass.

- [ ] **Step 5: Commit**

```bash
git add src/podscan/web.py src/podscan/main.py tests/test_web.py tests/conftest.py
git commit -m "feat: add Podscan dashboard routes"
```

### Task 7: Add Server-Rendered Dashboard Pages

**Files:**
- Create: `src/podscan/templates/base.html`
- Create: `src/podscan/templates/dashboard.html`
- Create: `src/podscan/templates/podcast.html`
- Create: `src/podscan/templates/episode.html`
- Create: `src/podscan/templates/settings.html`
- Create: `src/podscan/static/app.css`
- Modify: `tests/test_web.py`

- [ ] **Step 1: Add failing page-content assertions**

Add tests asserting that:

```python
assert "Budget remaining" in client.get("/").text
assert "Estimated cost" in client.get("/podcasts/1").text
assert 'data-scan-state="transcribing"' in client.get("/episodes/1").text
assert "ASSEMBLYAI_API_KEY configured" in client.get("/settings").text
```

- [ ] **Step 2: Run tests and verify RED**

Run: `python -m pytest tests/test_web.py -q`

Expected: FAIL because templates and their required content do not exist.

- [ ] **Step 3: Implement templates and polling**

```html
<!-- src/podscan/templates/base.html -->
<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{% block title %}Podscan{% endblock %}</title><link rel="stylesheet" href="{{ url_for('static', path='app.css') }}"></head><body>
<header class="topbar"><a class="brand" href="/">Podscan</a><span>Budget remaining: {{ '%.2f'|format(remaining_micros / 1000000) }} {{ budget.currency }}</span><a href="/settings">Settings</a></header>
<main>{% if error %}<div class="error" role="alert">{{ error }}</div>{% endif %}{% block content %}{% endblock %}</main></body></html>
```

```html
<!-- src/podscan/templates/dashboard.html -->
{% extends "base.html" %}{% block content %}<p class="eyebrow">Podcast intelligence</p><h1>Your podcasts, distilled.</h1>
<form class="panel form-row" action="/podcasts" method="post"><label for="feed_url">Podcast RSS URL</label><input id="feed_url" name="feed_url" type="url" required><button>Add podcast</button></form>
<section class="grid">{% for podcast in podcasts %}<article class="card"><h2><a href="/podcasts/{{ podcast.id }}">{{ podcast.title }}</a></h2><p>{{ podcast.description or 'No description' }}</p><small>{{ podcast.episodes|length }} episodes</small></article>{% else %}<p>No podcasts yet.</p>{% endfor %}</section>{% endblock %}
```

```html
<!-- src/podscan/templates/podcast.html -->
{% extends "base.html" %}{% block title %}{{ podcast.title }} · Podscan{% endblock %}{% block content %}<a href="/">← Podcasts</a><h1>{{ podcast.title }}</h1><p>{{ podcast.description or '' }}</p><form action="/podcasts/{{ podcast.id }}/refresh" method="post"><button>Refresh feed</button></form>
{% if podcast.refresh_error %}<div class="error">{{ podcast.refresh_error }}</div>{% endif %}<section>{% for episode in episodes %}<article class="episode-row"><div><h2><a href="/episodes/{{ episode.id }}">{{ episode.title }}</a></h2><small>{{ episode.published_at or 'Publication date unavailable' }}</small></div><div>{% if not episode.audio_url %}<span class="badge bad">No audio</span>{% elif not episode.duration_seconds %}<span class="badge bad">Duration unavailable</span>{% else %}<span>Estimated cost {{ '%.2f'|format(estimates[episode.id] / 1000000) }} {{ budget.currency }}</span>{% endif %}</div></article>{% else %}<p>No episodes found.</p>{% endfor %}</section>{% endblock %}
```

```html
<!-- src/podscan/templates/episode.html -->
{% extends "base.html" %}{% block title %}{{ episode.title }} · Podscan{% endblock %}{% block content %}<a href="/podcasts/{{ episode.podcast_id }}">← {{ episode.podcast.title }}</a><h1>{{ episode.title }}</h1>
{% set active = scans|selectattr('state', 'in', ['queued','transcribing','summarizing'])|list %}{% if episode.audio_url and episode.duration_seconds and not active %}<form action="/episodes/{{ episode.id }}/scans" method="post"><button>Scan episode · {{ '%.2f'|format(estimate / 1000000) }} {{ budget.currency }}</button></form>{% elif not episode.audio_url %}<div class="error">This episode has no audio URL.</div>{% elif not episode.duration_seconds %}<div class="error">Duration unavailable; hard budget enforcement requires it.</div>{% endif %}
{% if scans %}{% set latest = scans[0] %}<section class="panel"><span class="badge" data-scan-state="{{ latest.state }}" {% if latest.state in ['queued','transcribing','summarizing'] %}data-status-url="/scans/{{ latest.id }}/status"{% endif %}>{{ latest.state }}</span>{% if latest.summary %}<h2>Summary</h2><div class="summary">{{ latest.summary }}</div>{% endif %}{% if latest.transcript %}<h2>Transcript</h2><div class="transcript">{{ latest.transcript }}</div>{% endif %}{% if latest.error_message %}<div class="error">{{ latest.error_message }}</div>{% endif %}<p>Estimated cost: {{ '%.2f'|format(latest.estimated_cost_micros / 1000000) }} {{ budget.currency }}</p></section>{% endif %}
<h2>Scan history</h2><ul>{% for scan in scans %}<li>{{ scan.created_at }} — {{ scan.state }}</li>{% else %}<li>No scans yet.</li>{% endfor %}</ul>

<script>
  const statusNode = document.querySelector("[data-status-url]");
  if (statusNode) {
    const poll = async () => {
      const response = await fetch(statusNode.dataset.statusUrl, {headers: {Accept: "application/json"}});
      const result = await response.json();
      statusNode.textContent = result.state;
      statusNode.dataset.scanState = result.state;
      if (["queued", "transcribing", "summarizing"].includes(result.state)) {
        window.setTimeout(poll, 3000);
      } else {
        window.location.reload();
      }
    };
    window.setTimeout(poll, 1000);
  }
</script>
{% endblock %}
```

```html
<!-- src/podscan/templates/settings.html -->
{% extends "base.html" %}{% block title %}Settings · Podscan{% endblock %}{% block content %}<h1>Settings</h1><p>ASSEMBLYAI_API_KEY configured: <strong>{{ 'Yes' if api_key_configured else 'No' }}</strong></p><form class="panel settings-form" action="/settings" method="post"><label>Monthly limit<input name="monthly_limit" value="{{ budget.monthly_limit_micros / 1000000 }}" required></label><label>Price per audio minute<input name="price_per_minute" value="{{ budget.price_per_minute_micros / 1000000 }}" required></label><label>Currency<input name="currency" maxlength="3" value="{{ budget.currency }}" required></label><label>Timezone<input name="timezone" value="{{ budget.timezone }}" required></label><button>Save settings</button></form>{% endblock %}
```

```css
/* src/podscan/static/app.css */
:root{color-scheme:dark;--bg:#10120f;--panel:#1a1d18;--ink:#f3f0e7;--muted:#aaa99f;--accent:#c7f36b;--danger:#ff8b7d}*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 Inter,system-ui,sans-serif}a{color:inherit}.topbar{display:flex;gap:2rem;align-items:center;padding:1rem 4vw;border-bottom:1px solid #34372f}.brand{margin-right:auto;color:var(--accent);font-weight:800;text-decoration:none}main{width:min(1120px,92vw);margin:3rem auto}h1{font-size:clamp(2.3rem,6vw,5.5rem);line-height:.95;letter-spacing:-.04em}.eyebrow,small{color:var(--muted)}.panel,.card,.episode-row{background:var(--panel);border:1px solid #34372f;border-radius:14px;padding:1.25rem}.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:1rem;margin-top:2rem}.form-row,.episode-row{display:flex;gap:1rem;align-items:center}.episode-row{justify-content:space-between;margin:1rem 0}input,button{border-radius:9px;border:1px solid #4b5044;padding:.8rem 1rem;font:inherit}input{width:100%;background:#11130f;color:var(--ink)}button{background:var(--accent);color:#111;font-weight:800}input:focus-visible,button:focus-visible,a:focus-visible{outline:3px solid white;outline-offset:3px}.settings-form{display:grid;gap:1rem;max-width:560px}.settings-form label{display:grid;gap:.35rem}.badge{border-radius:999px;padding:.25rem .65rem;background:#3b4631}.bad,.error{color:var(--danger)}.error{border-left:4px solid var(--danger);background:#2a1917;padding:1rem;margin:1rem 0}.summary,.transcript{max-width:76ch;white-space:pre-wrap}.transcript{color:#d2d0c8}@media(max-width:760px){.grid{grid-template-columns:1fr}.topbar,.episode-row,.form-row{align-items:stretch;flex-direction:column}.brand{margin:0}}
```

- [ ] **Step 4: Run HTTP tests and verify GREEN**

Run: `python -m pytest tests/test_web.py -q`

Expected: all dashboard content assertions pass.

- [ ] **Step 5: Commit**

```bash
git add src/podscan/templates src/podscan/static tests/test_web.py
git commit -m "feat: render Podscan dashboard"
```

### Task 8: Add Database Migrations and Operational Documentation

**Files:**
- Create: `alembic.ini`
- Create: `alembic/env.py`
- Create: `alembic/versions/20260621_01_initial_schema.py`
- Modify: `README.md`
- Create: `tests/test_migrations.py`

- [ ] **Step 1: Write a failing migration smoke test**

```python
# tests/test_migrations.py
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect


def test_initial_migration_creates_all_tables(tmp_path):
    url = f"sqlite:///{tmp_path / 'migration.db'}"
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, "head")
    assert set(inspect(create_engine(url)).get_table_names()) == {
        "alembic_version",
        "budget_settings",
        "episodes",
        "podcasts",
        "scans",
        "usage_entries",
    }
```

- [ ] **Step 2: Run the migration test and verify RED**

Run: `python -m pytest tests/test_migrations.py -q`

Expected: FAIL because Alembic is not configured.

- [ ] **Step 3: Add the initial migration and README**

```ini
# alembic.ini
[alembic]
script_location = alembic
prepend_sys_path = .
sqlalchemy.url = sqlite:///./podscan.db
```

```python
# alembic/env.py
from alembic import context
from sqlalchemy import engine_from_config, pool

from podscan.models import Base


config = context.config
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(url=config.get_main_option("sqlalchemy.url"), target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section), prefix="sqlalchemy.", poolclass=pool.NullPool
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


run_migrations_offline() if context.is_offline_mode() else run_migrations_online()
```

```python
# alembic/versions/20260621_01_initial_schema.py
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20260621_01"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "podcasts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("feed_url", sa.String(2048), nullable=False, unique=True),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("image_url", sa.String(2048)),
        sa.Column("last_refreshed_at", sa.DateTime(timezone=True)),
        sa.Column("refresh_error", sa.Text()),
    )
    op.create_table(
        "budget_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("monthly_limit_micros", sa.BigInteger(), nullable=False),
        sa.Column("price_per_minute_micros", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("timezone", sa.String(64), nullable=False),
    )
    op.create_table(
        "episodes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("podcast_id", sa.Integer(), sa.ForeignKey("podcasts.id"), nullable=False),
        sa.Column("source_key", sa.String(2048), nullable=False),
        sa.Column("title", sa.String(1000), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        sa.Column("image_url", sa.String(2048)),
        sa.Column("audio_url", sa.String(4096)),
        sa.Column("duration_seconds", sa.Integer()),
    )
    op.create_index("uq_episode_source", "episodes", ["podcast_id", "source_key"], unique=True)
    op.create_table(
        "scans",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("episode_id", sa.Integer(), sa.ForeignKey("episodes.id"), nullable=False),
        sa.Column("state", sa.String(32), nullable=False),
        sa.Column("remote_id", sa.String(200), unique=True),
        sa.Column("estimated_cost_micros", sa.BigInteger(), nullable=False),
        sa.Column("actual_cost_micros", sa.BigInteger()),
        sa.Column("transcript", sa.Text()),
        sa.Column("summary", sa.Text()),
        sa.Column("error_message", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_scans_episode_id", "scans", ["episode_id"])
    op.create_table(
        "usage_entries",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("scan_id", sa.Integer(), sa.ForeignKey("scans.id"), nullable=False, unique=True),
        sa.Column("accounting_month", sa.String(7), nullable=False),
        sa.Column("type", sa.String(20), nullable=False),
        sa.Column("amount_micros", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_usage_entries_accounting_month", "usage_entries", ["accounting_month"])


def downgrade() -> None:
    op.drop_index("ix_usage_entries_accounting_month", table_name="usage_entries")
    op.drop_table("usage_entries")
    op.drop_index("ix_scans_episode_id", table_name="scans")
    op.drop_table("scans")
    op.drop_index("uq_episode_source", table_name="episodes")
    op.drop_table("episodes")
    op.drop_table("budget_settings")
    op.drop_table("podcasts")
```

Replace `README.md` with exact local setup instructions:

```markdown
# Podscan

Local podcast transcription and summary dashboard with hard monthly budget controls.

## Setup

1. Install Python 3.12.
2. Run `python -m venv .venv`.
3. Activate it and run `python -m pip install -e ".[dev]"`.
4. Copy `.env.example` to `.env` and set `ASSEMBLYAI_API_KEY` in your shell environment.
5. Run `alembic upgrade head`.
6. Start with `uvicorn podscan.main:create_app --factory --reload`.
7. Open `http://127.0.0.1:8000`.

## Verification

- Tests: `python -m pytest -q`
- Lint: `python -m ruff check .`
- Format check: `python -m ruff format --check .`

Podscan submits the RSS enclosure URL directly to AssemblyAI. Audio is not stored locally. Budget estimates round episode duration up to a whole minute and reserve that amount before submission.
```

- [ ] **Step 4: Run migration and full test suite**

Run: `python -m pytest -q`

Expected: all tests pass.

- [ ] **Step 5: Run lint and formatting checks**

Run: `python -m ruff check .`

Expected: no lint errors.

Run: `python -m ruff format --check .`

Expected: all files already formatted.

- [ ] **Step 6: Commit**

```bash
git add alembic.ini alembic README.md tests/test_migrations.py
git commit -m "docs: add migrations and local operations guide"
```

### Task 9: Verify the Complete Product Loop

**Files:**
- Modify only files required by failures found during verification.

- [ ] **Step 1: Install the project in a fresh virtual environment**

Run:

```bash
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
```

Expected: installation succeeds with no dependency conflicts.

- [ ] **Step 2: Run all automated verification**

Run:

```bash
.venv\Scripts\python -m pytest -q
.venv\Scripts\python -m ruff check .
.venv\Scripts\python -m ruff format --check .
```

Expected: tests pass and both Ruff commands exit successfully.

- [ ] **Step 3: Run the local dashboard smoke test**

Run: `.venv\Scripts\python -m uvicorn podscan.main:create_app --factory --host 127.0.0.1 --port 8000`

Verify in the browser:

1. Dashboard, settings, and feed forms render without console errors.
2. Adding a known public podcast feed creates the podcast and episodes.
3. An episode without duration has a disabled scan action.
4. A deliberately low monthly budget blocks a scan before any AssemblyAI request.
5. With a valid API key and sufficient budget, one short episode reaches `complete` and displays summary before transcript.
6. Restarting while a remote scan is active resumes polling using the persisted remote ID.

- [ ] **Step 4: Record final verification in the issue handoff**

Report the exact test count, lint results, smoke-test result, any AssemblyAI cost incurred, and any acceptance criterion that could not be tested because credentials or a suitable feed were unavailable.

- [ ] **Step 5: Commit verification-only fixes if needed**

```bash
git add src tests README.md
git commit -m "fix: address Podscan verification findings"
```
