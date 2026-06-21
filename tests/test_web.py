from datetime import UTC, datetime

from fastapi.testclient import TestClient

from podscan.feed import ParsedEpisode, ParsedFeed
from podscan.main import create_app
from podscan.models import BudgetSetting, Episode, Podcast, Scan, ScanState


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
