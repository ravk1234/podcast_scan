from datetime import UTC, datetime

import pytest

from podscan.budget import BudgetExceeded, estimate_cost, release_reservation, reserve_scan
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
        [
            podcast,
            episode,
            BudgetSetting(
                id=1,
                monthly_limit_micros=50_000,
                price_per_minute_micros=10_000,
                timezone="Asia/Calcutta",
            ),
        ]
    )
    db_session.commit()

    with pytest.raises(BudgetExceeded) as error:
        reserve_scan(db_session, episode, now=datetime(2026, 6, 21, tzinfo=UTC))

    assert error.value.required == 100_000
    assert error.value.remaining == 50_000
    assert db_session.query(UsageEntry).count() == 0


def test_release_deletes_only_reservation(db_session):
    podcast = Podcast(feed_url="https://example.com/feed", title="Show")
    episode = Episode(
        podcast=podcast,
        source_key="one",
        title="One",
        audio_url="https://cdn.example.com/one.mp3",
        duration_seconds=60,
    )
    db_session.add_all(
        [
            podcast,
            episode,
            BudgetSetting(id=1, monthly_limit_micros=100_000, price_per_minute_micros=10_000),
        ]
    )
    db_session.commit()
    scan = reserve_scan(db_session, episode, datetime(2026, 6, 21, tzinfo=UTC))

    release_reservation(db_session, scan)
    db_session.commit()

    assert db_session.query(UsageEntry).count() == 0
