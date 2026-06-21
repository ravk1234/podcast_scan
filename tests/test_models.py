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

