from datetime import UTC, datetime
from math import ceil
from threading import Lock
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from podscan.models import BudgetSetting, Episode, Scan, ScanState, UsageEntry, UsageType


_reservation_lock = Lock()


class BudgetExceeded(ValueError):
    def __init__(self, required: int, remaining: int):
        super().__init__("Monthly budget is insufficient")
        self.required = required
        self.remaining = remaining


def estimate_cost(duration_seconds: int, price_per_minute_micros: int) -> int:
    if duration_seconds <= 0 or price_per_minute_micros < 0:
        raise ValueError("Duration must be positive and price cannot be negative")
    return ceil(duration_seconds / 60) * price_per_minute_micros


def accounting_month(now: datetime, timezone: str) -> str:
    aware_now = now.replace(tzinfo=UTC) if now.tzinfo is None else now
    return aware_now.astimezone(ZoneInfo(timezone)).strftime("%Y-%m")


def usage_total(session: Session, month: str) -> int:
    return int(
        session.scalar(
            select(func.coalesce(func.sum(UsageEntry.amount_micros), 0)).where(
                UsageEntry.accounting_month == month
            )
        )
    )


def reserve_scan(session: Session, episode: Episode, now: datetime) -> Scan:
    if not episode.audio_url or not episode.duration_seconds:
        raise ValueError("Episode requires an audio URL and duration")
    with _reservation_lock:
        setting = session.get(BudgetSetting, 1)
        if setting is None:
            raise ValueError("Budget settings are not configured")
        amount = estimate_cost(episode.duration_seconds, setting.price_per_minute_micros)
        month = accounting_month(now, setting.timezone)
        remaining = max(setting.monthly_limit_micros - usage_total(session, month), 0)
        if amount > remaining:
            raise BudgetExceeded(amount, remaining)
        active = session.scalar(
            select(Scan).where(
                Scan.episode_id == episode.id,
                Scan.state.in_(
                    [ScanState.queued, ScanState.transcribing, ScanState.summarizing]
                ),
            )
        )
        if active:
            raise ValueError("Episode already has an active scan")
        scan = Scan(
            episode=episode,
            state=ScanState.queued,
            estimated_cost_micros=amount,
        )
        session.add(scan)
        session.flush()
        session.add(
            UsageEntry(
                scan=scan,
                accounting_month=month,
                type=UsageType.reservation,
                amount_micros=amount,
            )
        )
        session.commit()
        return scan


def finalize_usage(scan: Scan) -> None:
    if scan.usage is None:
        raise ValueError("Scan has no usage reservation")
    scan.usage.type = UsageType.actual
    scan.actual_cost_micros = scan.usage.amount_micros


def release_reservation(session: Session, scan: Scan) -> None:
    if scan.usage and scan.usage.type == UsageType.reservation:
        session.delete(scan.usage)

