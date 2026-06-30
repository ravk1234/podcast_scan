import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from podscan.budget import BudgetExceeded, estimate_cost, reserve_scan
from podscan.feed import ParsedFeed
from podscan.models import (
    BudgetSetting,
    Episode,
    EpisodeMatch,
    MatchState,
    MonitorRun,
    MonitorRunState,
    MonitorSetting,
    Podcast,
    ScanTrigger,
)
from podscan.podcasts import upsert_feed


@dataclass(frozen=True)
class CandidateResult:
    queued: int = 0
    deferred: int = 0


def normalize_keywords(value: str) -> list[str]:
    keywords: list[str] = []
    seen: set[str] = set()
    for line in value.splitlines():
        keyword = " ".join(line.split())
        if not keyword:
            continue
        if len(keyword) > 100:
            raise ValueError("Keywords cannot exceed 100 characters")
        folded = keyword.casefold()
        if folded not in seen:
            keywords.append(keyword)
            seen.add(folded)
    if len(keywords) > 100:
        raise ValueError("At most 100 keywords are allowed")
    return keywords


def match_episode(title: str, description: str | None, keywords: list[str]) -> list[str]:
    haystack = re.sub(r"\s+", " ", f"{title} {description or ''}").casefold()
    return [keyword for keyword in keywords if keyword.casefold() in haystack]


def create_candidates(
    session: Session, new_episodes: list[Episode], keywords: list[str]
) -> list[EpisodeMatch]:
    created: list[EpisodeMatch] = []
    for episode in new_episodes:
        matched = match_episode(episode.title, episode.description, keywords)
        if not matched or episode.monitor_match is not None:
            continue
        if not episode.audio_url:
            state = MatchState.ineligible
            reason = "Episode has no audio URL"
        elif not episode.duration_seconds:
            state = MatchState.ineligible
            reason = "Episode duration is unavailable"
        else:
            state = MatchState.pending
            reason = None
        candidate = EpisodeMatch(
            episode=episode,
            matched_keywords_json=json.dumps(matched),
            state=state,
            reason=reason,
        )
        session.add(candidate)
        created.append(candidate)
    session.flush()
    return created


def process_candidates(session: Session, now: datetime) -> CandidateResult:
    setting = session.get(BudgetSetting, 1)
    if setting is None:
        raise ValueError("Budget settings are not configured")
    candidates = session.scalars(
        select(EpisodeMatch)
        .options(selectinload(EpisodeMatch.episode))
        .where(EpisodeMatch.state.in_([MatchState.pending, MatchState.deferred]))
        .order_by(EpisodeMatch.detected_at, EpisodeMatch.id)
    ).all()
    queued = 0
    deferred = 0
    budget_exhausted = False
    for candidate in candidates:
        amount = estimate_cost(
            candidate.episode.duration_seconds,
            setting.price_per_minute_micros,
        )
        if amount > setting.monthly_limit_micros:
            candidate.state = MatchState.ineligible
            candidate.reason = "Estimated cost exceeds the full monthly limit"
            session.commit()
            continue
        if budget_exhausted:
            candidate.state = MatchState.deferred
            candidate.reason = "Deferred until monthly budget is available"
            deferred += 1
            continue
        try:
            scan = reserve_scan(session, candidate.episode, now)
        except BudgetExceeded:
            candidate.state = MatchState.deferred
            candidate.reason = "Deferred until monthly budget is available"
            deferred += 1
            budget_exhausted = True
            continue
        scan.trigger = ScanTrigger.automatic
        candidate.scan = scan
        candidate.state = MatchState.queued
        candidate.reason = None
        session.commit()
        queued += 1
    session.commit()
    return CandidateResult(queued=queued, deferred=deferred)


async def run_monitor(
    session_factory,
    fetcher: Callable[[str], Awaitable[ParsedFeed]],
    now: datetime | None = None,
) -> MonitorRun:
    current = now or datetime.now(UTC)
    with session_factory() as session:
        budget = session.get(BudgetSetting, 1)
        setting = session.get(MonitorSetting, 1)
        if budget is None or setting is None:
            raise ValueError("Monitoring settings are not configured")
        local_date = current.astimezone(ZoneInfo(budget.timezone)).date().isoformat()
        existing = session.scalar(select(MonitorRun).where(MonitorRun.local_date == local_date))
        if existing is not None:
            return existing
        run = MonitorRun(local_date=local_date, status=MonitorRunState.running)
        session.add(run)
        session.commit()

        keywords = normalize_keywords(setting.keywords_text)
        podcasts = session.scalars(select(Podcast).order_by(Podcast.id)).all()
        errors: list[str] = []
        for podcast in podcasts:
            try:
                result = upsert_feed(session, await fetcher(podcast.feed_url))
                candidates = create_candidates(session, result.new_episodes, keywords)
                run.discovered_count += len(result.new_episodes)
                run.matched_count += len(candidates)
                session.commit()
            except Exception as exc:
                session.rollback()
                refreshed = session.get(Podcast, podcast.id)
                message = str(exc)
                refreshed.refresh_error = message
                errors.append(f"{podcast.title}: {message}")
                session.commit()

        try:
            processed = process_candidates(session, current)
            run.queued_count = processed.queued
            run.deferred_count = processed.deferred
            run.status = MonitorRunState.complete
        except Exception as exc:
            session.rollback()
            run = session.get(MonitorRun, run.id)
            run.status = MonitorRunState.failed
            errors.append(str(exc))
        run.error_summary = "\n".join(errors) or None
        run.completed_at = datetime.now(UTC)
        session.commit()
        return run


async def monitor_tick(
    session_factory,
    fetcher: Callable[[str], Awaitable[ParsedFeed]],
    now: datetime | None = None,
) -> MonitorRun | None:
    current = now or datetime.now(UTC)
    with session_factory() as session:
        budget = session.get(BudgetSetting, 1)
        setting = session.get(MonitorSetting, 1)
        if budget is None or setting is None or not setting.enabled:
            return None
        local_now = current.astimezone(ZoneInfo(budget.timezone))
        scheduled_hour, scheduled_minute = map(int, setting.run_time_local.split(":"))
        scheduled = local_now.replace(
            hour=scheduled_hour,
            minute=scheduled_minute,
            second=0,
            microsecond=0,
        )
        if local_now < scheduled:
            return None
    return await run_monitor(session_factory, fetcher, current)


def next_monitor_at(now: datetime, timezone: str, run_time_local: str) -> datetime:
    local_now = now.astimezone(ZoneInfo(timezone))
    hour, minute = map(int, run_time_local.split(":"))
    scheduled = local_now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if scheduled <= local_now:
        scheduled += timedelta(days=1)
    return scheduled


async def monitor_scheduler(
    session_factory,
    fetcher: Callable[[str], Awaitable[ParsedFeed]],
    poll_seconds: float = 60,
    now_provider: Callable[[], datetime] = lambda: datetime.now(UTC),
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    while True:
        await monitor_tick(session_factory, fetcher, now_provider())
        await sleep(poll_seconds)
