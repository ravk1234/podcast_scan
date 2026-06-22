import json
import re

from sqlalchemy.orm import Session

from podscan.models import Episode, EpisodeMatch, MatchState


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
