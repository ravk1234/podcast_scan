from pathlib import Path
import socket

import pytest

from podscan.feed import FeedError, parse_duration, parse_feed, validate_public_url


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

