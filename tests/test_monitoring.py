from datetime import UTC, datetime

from sqlalchemy import select

from podscan.feed import ParsedEpisode, ParsedFeed
from podscan.models import EpisodeMatch, MatchState
from podscan.monitoring import create_candidates, match_episode, normalize_keywords
from podscan.podcasts import upsert_feed


def parsed_feed(*, title: str = "Episode one", audio_url: str | None = "https://example.com/episode.mp3") -> ParsedFeed:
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
