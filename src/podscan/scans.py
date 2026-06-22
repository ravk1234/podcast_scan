import asyncio
from datetime import UTC, datetime
import logging
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from podscan.assemblyai_client import RemoteState, RemoteTranscript
from podscan.budget import finalize_usage, release_reservation
from podscan.models import MatchState, Scan, ScanState


logger = logging.getLogger(__name__)


def update_monitor_match(scan: Scan) -> None:
    match = scan.monitor_match
    if match is None:
        return
    if scan.state == ScanState.complete:
        match.state = MatchState.complete
        match.reason = None
    elif scan.state == ScanState.failed:
        match.state = MatchState.failed
        match.reason = scan.error_message


class TranscriptionClient(Protocol):
    def submit(self, audio_url: str) -> str: ...

    def get(self, remote_id: str) -> RemoteTranscript: ...


def process_scan_once(session: Session, scan_id: int, client: TranscriptionClient) -> None:
    scan = session.get(Scan, scan_id)
    if scan is None or scan.state in {ScanState.complete, ScanState.failed}:
        return
    try:
        if scan.state == ScanState.summarizing:
            finalize_usage(scan)
            scan.state = ScanState.complete
            scan.completed_at = datetime.now(UTC)
            update_monitor_match(scan)
            session.commit()
            return
        if scan.remote_id is None:
            if not scan.episode.audio_url:
                raise ValueError("Episode has no audio URL")
            scan.remote_id = client.submit(scan.episode.audio_url)
            scan.state = ScanState.transcribing
            scan.started_at = datetime.now(UTC)
            session.commit()
            return
        result = client.get(scan.remote_id)
        if result.state is RemoteState.processing:
            return
        if result.state is RemoteState.failed:
            scan.state = ScanState.failed
            scan.error_message = result.error or "AssemblyAI transcription failed"
            scan.completed_at = datetime.now(UTC)
            release_reservation(session, scan)
            update_monitor_match(scan)
        else:
            scan.transcript = result.transcript
            scan.summary = result.summary
            scan.state = ScanState.summarizing
        session.commit()
    except Exception:
        logger.exception("Scan %s failed", scan_id)
        session.rollback()
        scan = session.get(Scan, scan_id)
        if scan is None:
            return
        scan.state = ScanState.failed
        scan.error_message = "The transcription service could not process this episode"
        scan.completed_at = datetime.now(UTC)
        release_reservation(session, scan)
        update_monitor_match(scan)
        session.commit()


async def scan_worker(
    factory: sessionmaker[Session],
    client: TranscriptionClient,
    poll_seconds: float,
) -> None:
    while True:
        with factory() as session:
            scan_ids = session.scalars(
                select(Scan.id).where(
                    Scan.state.in_(
                        [ScanState.queued, ScanState.transcribing, ScanState.summarizing]
                    )
                )
            ).all()
        for scan_id in scan_ids:
            with factory() as session:
                await asyncio.to_thread(process_scan_once, session, scan_id, client)
        await asyncio.sleep(poll_seconds)
