from sqlalchemy import select

from podscan.models import (
    BudgetSetting,
    Episode,
    EpisodeMatch,
    MatchState,
    MonitorRun,
    MonitorRunState,
    MonitorSetting,
    Podcast,
    Scan,
    ScanTrigger,
)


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


def test_monitoring_models_persist_defaults_and_relationships(db_session):
    podcast = Podcast(feed_url="https://example.com/feed.xml", title="Example")
    episode = Episode(podcast=podcast, source_key="one", title="One")
    scan = Scan(episode=episode, estimated_cost_micros=10_000)
    match = EpisodeMatch(
        episode=episode,
        matched_keywords_json='["python"]',
        state=MatchState.pending,
    )
    run = MonitorRun(local_date="2026-06-22", status=MonitorRunState.running)
    setting = MonitorSetting(id=1)
    db_session.add_all([podcast, scan, match, run, setting])
    db_session.commit()

    assert setting.enabled is False
    assert setting.keywords_text == ""
    assert setting.run_time_local == "08:00"
    assert episode.discovered_at is not None
    assert scan.trigger == ScanTrigger.manual
    assert match.episode_id == episode.id
    assert run.discovered_count == 0
