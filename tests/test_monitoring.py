from datetime import UTC, datetime

from sqlalchemy import select

from podscan.db import build_session_factory
from podscan.feed import ParsedEpisode, ParsedFeed
from podscan.models import (
    BudgetSetting,
    Episode,
    EpisodeMatch,
    MatchState,
    Podcast,
    ScanTrigger,
    MonitorRun,
    MonitorRunState,
    MonitorSetting,
)
from podscan.monitoring import (
    create_candidates,
    match_episode,
    normalize_keywords,
    next_monitor_at,
    process_candidates,
    run_monitor,
    monitor_tick,
)
from podscan.podcasts import upsert_feed


def parsed_feed(
    *, title: str = "Episode one", audio_url: str | None = "https://example.com/episode.mp3"
) -> ParsedFeed:
    return ParsedFeed(
        feed_url="https://example.com/feed.xml",
        title="Example",
        description="A podcast",
        image_url=None,
        episodes=[
            ParsedEpisode(
                source_key="episode-1",
                title=title,
                description="Practical AI systems",
                published_at=datetime(2026, 6, 22, tzinfo=UTC),
                image_url=None,
                audio_url=audio_url,
                duration_seconds=600,
            )
        ],
    )


def test_upsert_feed_reports_only_new_episodes(db_session):
    first = upsert_feed(db_session, parsed_feed())
    db_session.commit()

    second = upsert_feed(db_session, parsed_feed(title="Updated title"))
    db_session.commit()

    assert len(first.new_episodes) == 1
    assert second.new_episodes == []
    assert second.podcast.episodes[0].title == "Updated title"


def test_normalize_and_match_keywords_are_case_insensitive():
    keywords = normalize_keywords(" Python \nAI\npython\n  data   science ")

    assert keywords == ["Python", "AI", "data science"]
    assert match_episode("A PYTHON show", "Practical data science", keywords) == [
        "Python",
        "data science",
    ]


def test_create_candidates_only_for_new_matching_episodes(db_session):
    ingestion = upsert_feed(db_session, parsed_feed())
    existing_episode = ingestion.new_episodes[0]
    db_session.commit()

    created = create_candidates(db_session, ingestion.new_episodes, ["AI"])
    db_session.commit()
    repeated = create_candidates(db_session, [], ["AI"])

    assert len(created) == 1
    assert created[0].state == MatchState.pending
    assert created[0].episode_id == existing_episode.id
    assert repeated == []
    assert len(db_session.scalars(select(EpisodeMatch)).all()) == 1


def test_candidate_without_transcribable_audio_is_ineligible(db_session):
    ingestion = upsert_feed(db_session, parsed_feed(audio_url=None))

    candidate = create_candidates(db_session, ingestion.new_episodes, ["AI"])[0]

    assert candidate.state == MatchState.ineligible
    assert "audio" in candidate.reason.lower()


def add_candidate(db_session, source_key: str, duration_seconds: int) -> EpisodeMatch:
    podcast = db_session.scalar(select(Podcast))
    if podcast is None:
        podcast = Podcast(feed_url="https://example.com/feed.xml", title="Example")
        db_session.add(podcast)
    episode = Episode(
        podcast=podcast,
        source_key=source_key,
        title=source_key,
        description="AI",
        audio_url=f"https://example.com/{source_key}.mp3",
        duration_seconds=duration_seconds,
    )
    candidate = EpisodeMatch(
        episode=episode,
        matched_keywords_json='["AI"]',
        state=MatchState.pending,
    )
    db_session.add(candidate)
    db_session.commit()
    return candidate


def configure_budget(db_session, monthly_limit: int, price_per_minute: int = 10_000):
    db_session.add(
        BudgetSetting(
            id=1,
            monthly_limit_micros=monthly_limit,
            price_per_minute_micros=price_per_minute,
            currency="USD",
            timezone="UTC",
        )
    )
    db_session.commit()


def test_process_candidates_queues_oldest_first_and_links_automatic_scan(db_session):
    configure_budget(db_session, monthly_limit=20_000)
    first = add_candidate(db_session, "first", 60)
    second = add_candidate(db_session, "second", 60)

    result = process_candidates(db_session, datetime(2026, 6, 22, tzinfo=UTC))

    assert result.queued == 2
    assert result.deferred == 0
    assert first.scan.trigger == ScanTrigger.automatic
    assert first.scan_id < second.scan_id
    assert first.state == MatchState.queued


def test_process_candidates_defers_fifo_tail_when_remaining_budget_is_exhausted(
    db_session,
):
    configure_budget(db_session, monthly_limit=10_000)
    first = add_candidate(db_session, "first", 60)
    second = add_candidate(db_session, "second", 60)

    result = process_candidates(db_session, datetime(2026, 6, 22, tzinfo=UTC))

    assert result.queued == 1
    assert result.deferred == 1
    assert first.state == MatchState.queued
    assert second.state == MatchState.deferred


def test_process_candidates_marks_episode_over_full_limit_ineligible(db_session):
    configure_budget(db_session, monthly_limit=10_000)
    impossible = add_candidate(db_session, "long", 120)
    eligible = add_candidate(db_session, "short", 60)

    result = process_candidates(db_session, datetime(2026, 6, 22, tzinfo=UTC))

    assert impossible.state == MatchState.ineligible
    assert "monthly limit" in impossible.reason.lower()
    assert eligible.state == MatchState.queued
    assert result.queued == 1


def test_deferred_candidate_retries_after_monthly_reset(db_session):
    configure_budget(db_session, monthly_limit=10_000)
    first = add_candidate(db_session, "first", 60)
    deferred = add_candidate(db_session, "deferred", 60)

    process_candidates(db_session, datetime(2026, 6, 30, tzinfo=UTC))
    result = process_candidates(db_session, datetime(2026, 7, 1, tzinfo=UTC))

    assert first.state == MatchState.queued
    assert deferred.state == MatchState.queued
    assert result.queued == 1


def test_next_monitor_at_uses_configured_timezone_and_next_day():
    before = next_monitor_at(datetime(2026, 6, 22, 2, 0, tzinfo=UTC), "Asia/Calcutta", "08:00")
    after = next_monitor_at(datetime(2026, 6, 22, 3, 0, tzinfo=UTC), "Asia/Calcutta", "08:00")

    assert before.isoformat() == "2026-06-22T08:00:00+05:30"
    assert after.isoformat() == "2026-06-23T08:00:00+05:30"


async def test_monitor_run_is_idempotent_per_local_date(tmp_path):
    factory = build_session_factory(f"sqlite:///{tmp_path / 'monitor.db'}")
    with factory() as session:
        session.add(
            BudgetSetting(
                id=1,
                monthly_limit_micros=100_000,
                price_per_minute_micros=10_000,
                currency="USD",
                timezone="Asia/Calcutta",
            )
        )
        session.add(MonitorSetting(id=1, enabled=True, keywords_text="AI", run_time_local="08:00"))
        session.add(Podcast(feed_url="https://example.com/feed.xml", title="Example"))
        session.commit()
    fetch_count = 0

    async def fetcher(_url: str) -> ParsedFeed:
        nonlocal fetch_count
        fetch_count += 1
        return parsed_feed()

    now = datetime(2026, 6, 22, 4, 0, tzinfo=UTC)
    first = await run_monitor(factory, fetcher, now)
    second = await run_monitor(factory, fetcher, now)

    assert first.id == second.id
    assert first.status == MonitorRunState.complete
    assert first.discovered_count == 1
    assert first.matched_count == 1
    assert first.queued_count == 1
    assert fetch_count == 1
    with factory() as session:
        assert len(session.scalars(select(MonitorRun)).all()) == 1


async def test_monitor_run_records_feed_errors_and_continues(tmp_path):
    factory = build_session_factory(f"sqlite:///{tmp_path / 'monitor-errors.db'}")
    with factory() as session:
        session.add(BudgetSetting(id=1, timezone="UTC"))
        session.add(MonitorSetting(id=1, enabled=True, keywords_text="AI"))
        session.add(Podcast(feed_url="https://example.com/broken.xml", title="Broken"))
        session.commit()

    async def fetcher(_url: str) -> ParsedFeed:
        raise ValueError("feed unavailable")

    run = await run_monitor(factory, fetcher, datetime(2026, 6, 22, tzinfo=UTC))

    assert run.status == MonitorRunState.complete
    assert "feed unavailable" in run.error_summary


async def test_monitor_tick_catches_up_only_after_scheduled_local_time(tmp_path):
    factory = build_session_factory(f"sqlite:///{tmp_path / 'scheduler.db'}")
    with factory() as session:
        session.add(BudgetSetting(id=1, timezone="Asia/Calcutta"))
        session.add(MonitorSetting(id=1, enabled=True, keywords_text="AI", run_time_local="08:00"))
        session.add(Podcast(feed_url="https://example.com/feed.xml", title="Example"))
        session.commit()
    calls = 0

    async def fetcher(_url: str) -> ParsedFeed:
        nonlocal calls
        calls += 1
        return parsed_feed()

    before = await monitor_tick(factory, fetcher, datetime(2026, 6, 22, 2, 29, tzinfo=UTC))
    after = await monitor_tick(factory, fetcher, datetime(2026, 6, 22, 2, 31, tzinfo=UTC))
    repeated = await monitor_tick(factory, fetcher, datetime(2026, 6, 22, 3, 0, tzinfo=UTC))

    assert before is None
    assert after is not None
    assert repeated.id == after.id
    assert calls == 1
