from datetime import UTC, datetime

from fastapi.testclient import TestClient

from podscan.feed import ParsedEpisode, ParsedFeed
from podscan.main import create_app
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
    ScanState,
)


def sample_feed() -> ParsedFeed:
    return ParsedFeed(
        feed_url="https://example.com/feed.xml",
        title="Example Show",
        description="A useful show",
        image_url=None,
        episodes=[
            ParsedEpisode(
                source_key="episode-1",
                title="First Episode",
                description="Episode notes",
                published_at=datetime(2026, 6, 21, tzinfo=UTC),
                image_url=None,
                audio_url="https://cdn.example.com/episode-1.mp3",
                duration_seconds=600,
            )
        ],
    )


def test_dashboard_adds_feed_and_lists_podcast(tmp_path, monkeypatch):
    async def fake_fetch(url):
        assert url == "https://example.com/feed.xml"
        return sample_feed()

    monkeypatch.setattr("podscan.web.fetch_feed", fake_fetch)
    app = create_app(database_url=f"sqlite:///{tmp_path / 'web.db'}", start_worker=False)
    client = TestClient(app)

    response = client.post(
        "/podcasts",
        data={"feed_url": "https://example.com/feed.xml"},
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert "Example Show" in response.text
    assert "First Episode" in response.text


def test_over_budget_scan_returns_explanation(tmp_path):
    app = create_app(database_url=f"sqlite:///{tmp_path / 'budget.db'}", start_worker=False)
    with app.state.session_factory() as session:
        setting = session.get(BudgetSetting, 1)
        setting.monthly_limit_micros = 50_000
        setting.price_per_minute_micros = 10_000
        podcast = Podcast(feed_url="https://example.com/feed", title="Show")
        episode = Episode(
            podcast=podcast,
            source_key="one",
            title="One",
            audio_url="https://cdn.example.com/one.mp3",
            duration_seconds=600,
        )
        session.add(podcast)
        session.commit()
        episode_id = episode.id

    response = TestClient(app).post(
        f"/episodes/{episode_id}/scans",
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert "Monthly budget is insufficient" in response.text


def test_settings_store_decimal_money_as_micros(tmp_path):
    app = create_app(database_url=f"sqlite:///{tmp_path / 'settings.db'}", start_worker=False)
    client = TestClient(app)

    response = client.post(
        "/settings",
        data={
            "monthly_limit": "12.50",
            "price_per_minute": "0.015",
            "currency": "usd",
            "timezone": "Asia/Calcutta",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    with app.state.session_factory() as session:
        setting = session.get(BudgetSetting, 1)
        assert setting.monthly_limit_micros == 12_500_000
        assert setting.price_per_minute_micros == 15_000
        assert setting.currency == "USD"


def test_dashboard_pages_expose_budget_cost_and_scan_state(tmp_path):
    app = create_app(database_url=f"sqlite:///{tmp_path / 'pages.db'}", start_worker=False)
    with app.state.session_factory() as session:
        setting = session.get(BudgetSetting, 1)
        setting.monthly_limit_micros = 1_000_000
        setting.price_per_minute_micros = 10_000
        podcast = Podcast(feed_url="https://example.com/feed", title="Show")
        episode = Episode(
            podcast=podcast,
            source_key="one",
            title="One",
            audio_url="https://cdn.example.com/one.mp3",
            duration_seconds=600,
        )
        scan = Scan(
            episode=episode,
            state=ScanState.transcribing,
            remote_id="remote-1",
            estimated_cost_micros=100_000,
        )
        session.add_all([podcast, scan])
        session.commit()
        podcast_id, episode_id = podcast.id, episode.id

    client = TestClient(app)

    assert "Budget remaining" in client.get("/").text
    assert "Estimated cost" in client.get(f"/podcasts/{podcast_id}").text
    assert 'data-scan-state="transcribing"' in client.get(f"/episodes/{episode_id}").text
    assert "ASSEMBLYAI_API_KEY configured" in client.get("/settings").text


def test_settings_enable_monitoring_with_keywords_and_schedule(tmp_path, monkeypatch):
    monkeypatch.setenv("ASSEMBLYAI_API_KEY", "test-key")
    app = create_app(
        database_url=f"sqlite:///{tmp_path / 'monitor-settings.db'}", start_worker=False
    )

    response = TestClient(app).post(
        "/settings",
        data={
            "monthly_limit": "10",
            "price_per_minute": "0.01",
            "currency": "USD",
            "timezone": "Asia/Calcutta",
            "monitor_enabled": "on",
            "keywords": "AI\nPython\nai",
            "run_time_local": "09:30",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    with app.state.session_factory() as session:
        setting = session.get(MonitorSetting, 1)
        assert setting.enabled is True
        assert setting.keywords_text == "AI\nPython"
        assert setting.run_time_local == "09:30"


def test_settings_reject_monitoring_without_api_key(tmp_path, monkeypatch):
    monkeypatch.delenv("ASSEMBLYAI_API_KEY", raising=False)
    app = create_app(database_url=f"sqlite:///{tmp_path / 'no-key.db'}", start_worker=False)
    response = TestClient(app).post(
        "/settings",
        data={
            "monthly_limit": "10",
            "price_per_minute": "0.01",
            "currency": "USD",
            "timezone": "UTC",
            "monitor_enabled": "on",
            "keywords": "AI",
            "run_time_local": "08:00",
        },
    )

    assert response.status_code == 422
    assert "ASSEMBLYAI_API_KEY" in response.text


def test_manual_refresh_creates_candidate_for_new_matching_episode(tmp_path, monkeypatch):
    async def fake_fetch(_url):
        return sample_feed()

    monkeypatch.setattr("podscan.web.fetch_feed", fake_fetch)
    app = create_app(
        database_url=f"sqlite:///{tmp_path / 'refresh-monitor.db'}", start_worker=False
    )
    with app.state.session_factory() as session:
        monitor = session.get(MonitorSetting, 1)
        monitor.enabled = True
        monitor.keywords_text = "notes"
        podcast = Podcast(feed_url="https://example.com/feed.xml", title="Example")
        session.add(podcast)
        session.commit()
        podcast_id = podcast.id

    response = TestClient(app).post(f"/podcasts/{podcast_id}/refresh", follow_redirects=False)

    assert response.status_code == 303
    with app.state.session_factory() as session:
        match = session.query(EpisodeMatch).one()
        assert match.state == MatchState.pending


def test_dashboard_shows_latest_monitor_run(tmp_path):
    app = create_app(database_url=f"sqlite:///{tmp_path / 'run-dashboard.db'}", start_worker=False)
    with app.state.session_factory() as session:
        session.add(
            MonitorRun(
                local_date="2026-06-22",
                status=MonitorRunState.complete,
                discovered_count=3,
                matched_count=2,
                queued_count=1,
                deferred_count=1,
            )
        )
        monitor = session.get(MonitorSetting, 1)
        monitor.enabled = True
        monitor.keywords_text = "AI"
        session.commit()

    response = TestClient(app).get("/")

    assert "Latest monitoring run" in response.text
    assert "2 matched" in response.text
    assert "Next scheduled run" in response.text


def test_run_now_executes_todays_monitoring_run(tmp_path, monkeypatch):
    monkeypatch.setenv("ASSEMBLYAI_API_KEY", "test-key")

    async def fake_fetch(_url):
        return sample_feed()

    monkeypatch.setattr("podscan.web.fetch_feed", fake_fetch)
    app = create_app(database_url=f"sqlite:///{tmp_path / 'run-now.db'}", start_worker=False)
    with app.state.session_factory() as session:
        budget = session.get(BudgetSetting, 1)
        budget.monthly_limit_micros = 1_000_000
        budget.price_per_minute_micros = 10_000
        monitor = session.get(MonitorSetting, 1)
        monitor.enabled = True
        monitor.keywords_text = "notes"
        session.add(Podcast(feed_url="https://example.com/feed.xml", title="Example"))
        session.commit()

    response = TestClient(app).post("/monitor/run", follow_redirects=False)
    repeated = TestClient(app).post("/monitor/run", follow_redirects=False)

    assert response.status_code == 303
    assert repeated.status_code == 303
    with app.state.session_factory() as session:
        run = session.query(MonitorRun).one()
        assert run.matched_count == 1
        assert run.queued_count == 1
