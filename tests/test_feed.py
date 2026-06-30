from pathlib import Path
import socket

import httpx
import pytest

from podscan.feed import FeedError, fetch_feed, parse_duration, parse_feed, validate_public_url


def test_rejects_private_feed_destination(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))],
    )
    with pytest.raises(FeedError, match="public address"):
        validate_public_url("http://internal.test/feed")


def test_parses_podcast_episode_and_duration():
    xml = Path("tests/fixtures/feed.xml").read_bytes()
    result = parse_feed(xml, "https://example.com/feed.xml")
    assert result.title == "Example Show"
    assert result.episodes[0].source_key == "episode-1"
    assert result.episodes[0].audio_url == "https://cdn.example.com/episode-1.mp3"
    assert result.episodes[0].duration_seconds == 3723


@pytest.mark.parametrize(("value", "expected"), [("01:02:03", 3723), ("12:03", 723), ("90", 90)])
def test_parses_duration(value, expected):
    assert parse_duration(value) == expected


async def test_fetch_feed_accepts_large_valid_rss(monkeypatch):
    url = "https://example.com/feed.xml"
    content = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Large Local Parse Feed</title>
    <description>{"x" * 5_000_001}</description>
    <item>
      <guid>large-episode</guid>
      <title>Large episode</title>
      <enclosure url="https://cdn.example.com/large.mp3" type="audio/mpeg"/>
      <itunes:duration xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">60</itunes:duration>
    </item>
  </channel>
</rss>
""".encode()

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, current_url, headers):
            return httpx.Response(200, content=content, request=httpx.Request("GET", current_url))

    monkeypatch.setattr("podscan.feed.validate_public_url", lambda _: None)
    monkeypatch.setattr("podscan.feed.httpx.AsyncClient", FakeClient)

    result = await fetch_feed(url)

    assert result.title == "Large Local Parse Feed"
    assert result.episodes[0].source_key == "large-episode"
