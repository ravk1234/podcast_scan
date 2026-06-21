from dataclasses import dataclass
from datetime import UTC, datetime
import ipaddress
import socket
from urllib.parse import urljoin, urlparse

import feedparser
import httpx


class FeedError(ValueError):
    pass


@dataclass(frozen=True)
class ParsedEpisode:
    source_key: str
    title: str
    description: str | None
    published_at: datetime | None
    image_url: str | None
    audio_url: str | None
    duration_seconds: int | None


@dataclass(frozen=True)
class ParsedFeed:
    feed_url: str
    title: str
    description: str | None
    image_url: str | None
    episodes: list[ParsedEpisode]


def validate_public_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise FeedError("Feed URL must use HTTP or HTTPS")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        addresses = socket.getaddrinfo(parsed.hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise FeedError("Feed host could not be resolved") from exc
    if not addresses:
        raise FeedError("Feed host could not be resolved")
    for info in addresses:
        if not ipaddress.ip_address(info[4][0]).is_global:
            raise FeedError("Feed URL must resolve to a public address")


def parse_duration(value: str | int | None) -> int | None:
    if value is None:
        return None
    parts = str(value).strip().split(":")
    try:
        numbers = [int(part) for part in parts]
    except ValueError:
        return None
    if any(number < 0 for number in numbers):
        return None
    if len(numbers) == 3:
        return numbers[0] * 3600 + numbers[1] * 60 + numbers[2]
    if len(numbers) == 2:
        return numbers[0] * 60 + numbers[1]
    return numbers[0] if len(numbers) == 1 else None


def _image_url(value: object) -> str | None:
    return value.get("href") if isinstance(value, dict) else None


def parse_feed(content: bytes, feed_url: str) -> ParsedFeed:
    parsed = feedparser.parse(content)
    if parsed.bozo and not parsed.entries:
        raise FeedError("The URL did not return a valid podcast feed")
    title = parsed.feed.get("title")
    if not title:
        raise FeedError("Podcast feed has no title")
    episodes: list[ParsedEpisode] = []
    for entry in parsed.entries:
        enclosures = entry.get("enclosures", [])
        audio_url = enclosures[0].get("href") if enclosures else None
        source_key = str(entry.get("id") or audio_url or "")
        if not source_key:
            continue
        published = entry.get("published_parsed")
        published_at = datetime(*published[:6], tzinfo=UTC) if published else None
        episodes.append(
            ParsedEpisode(
                source_key=source_key,
                title=entry.get("title", "Untitled episode"),
                description=entry.get("summary"),
                published_at=published_at,
                image_url=_image_url(entry.get("image")),
                audio_url=audio_url,
                duration_seconds=parse_duration(entry.get("itunes_duration")),
            )
        )
    return ParsedFeed(
        feed_url=feed_url,
        title=title,
        description=parsed.feed.get("subtitle") or parsed.feed.get("description"),
        image_url=_image_url(parsed.feed.get("image")),
        episodes=episodes,
    )


async def fetch_feed(url: str) -> ParsedFeed:
    current_url = url
    async with httpx.AsyncClient(follow_redirects=False, timeout=15) as client:
        for redirect_count in range(4):
            validate_public_url(current_url)
            response = await client.get(current_url, headers={"User-Agent": "Podscan/0.1"})
            if response.is_redirect:
                if redirect_count == 3 or "location" not in response.headers:
                    raise FeedError("Podcast feed redirected too many times")
                current_url = urljoin(current_url, response.headers["location"])
                continue
            response.raise_for_status()
            if len(response.content) > 5_000_000:
                raise FeedError("Podcast feed is larger than 5 MB")
            return parse_feed(response.content, url)
    raise FeedError("Podcast feed could not be fetched")

