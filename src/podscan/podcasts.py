from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from podscan.feed import ParsedFeed
from podscan.models import Episode, Podcast


@dataclass(frozen=True)
class IngestionResult:
    podcast: Podcast
    new_episodes: list[Episode]


def upsert_feed(session: Session, parsed: ParsedFeed) -> IngestionResult:
    podcast = session.scalar(select(Podcast).where(Podcast.feed_url == parsed.feed_url))
    if podcast is None:
        podcast = Podcast(feed_url=parsed.feed_url, title=parsed.title)
        session.add(podcast)
        session.flush()
    podcast.title = parsed.title
    podcast.description = parsed.description
    podcast.image_url = parsed.image_url
    podcast.last_refreshed_at = datetime.now(UTC)
    podcast.refresh_error = None
    existing = {
        episode.source_key: episode
        for episode in session.scalars(select(Episode).where(Episode.podcast_id == podcast.id))
    }
    new_episodes: list[Episode] = []
    for item in parsed.episodes:
        episode = existing.get(item.source_key)
        if episode is None:
            episode = Episode(podcast=podcast, source_key=item.source_key, title=item.title)
            session.add(episode)
            new_episodes.append(episode)
        episode.title = item.title
        episode.description = item.description
        episode.published_at = item.published_at
        episode.image_url = item.image_url
        episode.audio_url = item.audio_url
        episode.duration_seconds = item.duration_seconds
    session.flush()
    return IngestionResult(podcast=podcast, new_episodes=new_episodes)
