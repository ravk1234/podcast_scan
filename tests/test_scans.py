from datetime import UTC, datetime

from podscan.assemblyai_client import RemoteState, RemoteTranscript
from podscan.budget import reserve_scan
from podscan.models import (
    BudgetSetting,
    Episode,
    EpisodeMatch,
    MatchState,
    Podcast,
    ScanState,
    UsageEntry,
)
from podscan.scans import process_scan_once


class FakeAssemblyAI:
    def __init__(self, result=None):
        self.submitted = []
        self.result = result or RemoteTranscript(
            RemoteState.complete,
            "Transcript",
            "- Summary",
        )

    def submit(self, audio_url):
        self.submitted.append(audio_url)
        return "remote-1"

    def get(self, remote_id):
        assert remote_id == "remote-1"
        return self.result


def make_reserved_scan(db_session):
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
            BudgetSetting(
                id=1,
                monthly_limit_micros=100_000,
                price_per_minute_micros=10_000,
            ),
        ]
    )
    db_session.commit()
    return reserve_scan(db_session, episode, datetime(2026, 6, 21, tzinfo=UTC))


def test_scan_submits_then_completes(db_session):
    scan = make_reserved_scan(db_session)
    client = FakeAssemblyAI()

    process_scan_once(db_session, scan.id, client)
    process_scan_once(db_session, scan.id, client)

    db_session.refresh(scan)
    assert scan.state == ScanState.summarizing

    process_scan_once(db_session, scan.id, client)

    db_session.refresh(scan)
    assert scan.state == ScanState.complete
    assert scan.remote_id == "remote-1"
    assert scan.transcript == "Transcript"
    assert scan.usage.type == "actual"


def test_failed_scan_releases_reservation(db_session):
    scan = make_reserved_scan(db_session)
    client = FakeAssemblyAI(RemoteTranscript(RemoteState.failed, error="Safe failure"))

    process_scan_once(db_session, scan.id, client)
    process_scan_once(db_session, scan.id, client)

    db_session.refresh(scan)
    assert scan.state == ScanState.failed
    assert scan.error_message == "Safe failure"
    assert db_session.query(UsageEntry).count() == 0


def test_scan_outcome_updates_linked_monitor_match(db_session):
    scan = make_reserved_scan(db_session)
    match = EpisodeMatch(
        episode=scan.episode,
        scan=scan,
        matched_keywords_json='["AI"]',
        state=MatchState.queued,
    )
    db_session.add(match)
    db_session.commit()
    client = FakeAssemblyAI()

    process_scan_once(db_session, scan.id, client)
    process_scan_once(db_session, scan.id, client)
    process_scan_once(db_session, scan.id, client)

    db_session.refresh(match)
    assert match.state == MatchState.complete


def test_failed_scan_updates_linked_monitor_match(db_session):
    scan = make_reserved_scan(db_session)
    match = EpisodeMatch(
        episode=scan.episode,
        scan=scan,
        matched_keywords_json='["AI"]',
        state=MatchState.queued,
    )
    db_session.add(match)
    db_session.commit()
    client = FakeAssemblyAI(RemoteTranscript(RemoteState.failed, error="Safe failure"))

    process_scan_once(db_session, scan.id, client)
    process_scan_once(db_session, scan.id, client)

    db_session.refresh(match)
    assert match.state == MatchState.failed
    assert match.reason == "Safe failure"
