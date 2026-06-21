from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Annotated
from urllib.parse import urlencode
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from podscan.budget import (
    BudgetExceeded,
    accounting_month,
    estimate_cost,
    reserve_scan,
    usage_total,
)
from podscan.feed import FeedError, ParsedFeed, fetch_feed
from podscan.models import BudgetSetting, Episode, Podcast, Scan


router = APIRouter()
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")


def get_session(request: Request) -> Iterator[Session]:
    with request.app.state.session_factory() as session:
        yield session


def money_to_micros(value: str) -> int:
    try:
        amount = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError("Enter a valid monetary amount") from exc
    if amount < 0:
        raise ValueError("Monetary amounts cannot be negative")
    micros = amount * 1_000_000
    if micros != micros.to_integral_value():
        raise ValueError("Monetary amounts support at most six decimal places")
    return int(micros)


def upsert_feed(session: Session, parsed: ParsedFeed) -> Podcast:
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
        for episode in session.scalars(
            select(Episode).where(Episode.podcast_id == podcast.id)
        )
    }
    for item in parsed.episodes:
        episode = existing.get(item.source_key)
        if episode is None:
            episode = Episode(
                podcast=podcast,
                source_key=item.source_key,
                title=item.title,
            )
            session.add(episode)
        episode.title = item.title
        episode.description = item.description
        episode.published_at = item.published_at
        episode.image_url = item.image_url
        episode.audio_url = item.audio_url
        episode.duration_seconds = item.duration_seconds
    session.commit()
    return podcast


def budget_context(session: Session) -> dict[str, object]:
    setting = session.get(BudgetSetting, 1)
    if setting is None:
        raise RuntimeError("Budget settings were not initialized")
    month = accounting_month(datetime.now(UTC), setting.timezone)
    used = usage_total(session, month)
    return {
        "budget": setting,
        "used_micros": used,
        "remaining_micros": max(setting.monthly_limit_micros - used, 0),
    }


@router.get("/", response_class=HTMLResponse)
def dashboard(request: Request, session: Session = Depends(get_session)):
    podcasts = session.scalars(
        select(Podcast).options(selectinload(Podcast.episodes)).order_by(Podcast.title)
    ).all()
    return templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context={"podcasts": podcasts, "error": None, **budget_context(session)},
    )


@router.post("/podcasts")
async def add_podcast(
    request: Request,
    feed_url: Annotated[str, Form()],
    session: Session = Depends(get_session),
):
    try:
        podcast = upsert_feed(session, await fetch_feed(feed_url.strip()))
    except (FeedError, httpx.HTTPError) as exc:
        podcasts = session.scalars(
            select(Podcast).options(selectinload(Podcast.episodes)).order_by(Podcast.title)
        ).all()
        return templates.TemplateResponse(
            request=request,
            name="dashboard.html",
            context={"podcasts": podcasts, "error": str(exc), **budget_context(session)},
            status_code=422,
        )
    return RedirectResponse(f"/podcasts/{podcast.id}", status_code=303)


@router.post("/podcasts/{podcast_id}/refresh")
async def refresh_podcast(
    podcast_id: int,
    session: Session = Depends(get_session),
):
    podcast = session.get(Podcast, podcast_id)
    if podcast is None:
        raise HTTPException(status_code=404, detail="Podcast not found")
    try:
        upsert_feed(session, await fetch_feed(podcast.feed_url))
    except (FeedError, httpx.HTTPError) as exc:
        podcast.refresh_error = str(exc)
        session.commit()
    return RedirectResponse(f"/podcasts/{podcast_id}", status_code=303)


@router.get("/podcasts/{podcast_id}", response_class=HTMLResponse)
def podcast_detail(
    podcast_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    podcast = session.get(Podcast, podcast_id)
    if podcast is None:
        raise HTTPException(status_code=404, detail="Podcast not found")
    episodes = session.scalars(
        select(Episode)
        .where(Episode.podcast_id == podcast_id)
        .order_by(Episode.published_at.desc().nullslast())
    ).all()
    setting = session.get(BudgetSetting, 1)
    estimates = {
        episode.id: estimate_cost(
            episode.duration_seconds,
            setting.price_per_minute_micros,
        )
        for episode in episodes
        if episode.duration_seconds
    }
    return templates.TemplateResponse(
        request=request,
        name="podcast.html",
        context={
            "podcast": podcast,
            "episodes": episodes,
            "estimates": estimates,
            "error": None,
            **budget_context(session),
        },
    )


@router.get("/episodes/{episode_id}", response_class=HTMLResponse)
def episode_detail(
    episode_id: int,
    request: Request,
    error: str | None = None,
    session: Session = Depends(get_session),
):
    episode = session.scalar(
        select(Episode)
        .options(selectinload(Episode.podcast))
        .where(Episode.id == episode_id)
    )
    if episode is None:
        raise HTTPException(status_code=404, detail="Episode not found")
    scans = session.scalars(
        select(Scan)
        .where(Scan.episode_id == episode_id)
        .order_by(Scan.created_at.desc())
    ).all()
    setting = session.get(BudgetSetting, 1)
    estimate = (
        estimate_cost(episode.duration_seconds, setting.price_per_minute_micros)
        if episode.duration_seconds
        else None
    )
    return templates.TemplateResponse(
        request=request,
        name="episode.html",
        context={
            "episode": episode,
            "scans": scans,
            "estimate": estimate,
            "error": error,
            **budget_context(session),
        },
    )


@router.post("/episodes/{episode_id}/scans")
def start_scan(episode_id: int, session: Session = Depends(get_session)):
    episode = session.get(Episode, episode_id)
    if episode is None:
        raise HTTPException(status_code=404, detail="Episode not found")
    try:
        reserve_scan(session, episode, datetime.now(UTC))
    except (BudgetExceeded, ValueError) as exc:
        query = urlencode({"error": str(exc)})
        return RedirectResponse(f"/episodes/{episode_id}?{query}", status_code=303)
    return RedirectResponse(f"/episodes/{episode_id}", status_code=303)


@router.get("/scans/{scan_id}/status")
def scan_status(scan_id: int, session: Session = Depends(get_session)):
    scan = session.get(Scan, scan_id)
    if scan is None:
        raise HTTPException(status_code=404, detail="Scan not found")
    return JSONResponse(
        {"id": scan.id, "state": scan.state, "error": scan.error_message}
    )


@router.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, session: Session = Depends(get_session)):
    return templates.TemplateResponse(
        request=request,
        name="settings.html",
        context={
            "api_key_configured": bool(request.app.state.settings.assemblyai_api_key),
            "error": None,
            **budget_context(session),
        },
    )


@router.post("/settings")
def save_settings(
    monthly_limit: Annotated[str, Form()],
    price_per_minute: Annotated[str, Form()],
    currency: Annotated[str, Form()],
    timezone: Annotated[str, Form()],
    session: Session = Depends(get_session),
):
    normalized_currency = currency.strip().upper()
    normalized_timezone = timezone.strip()
    if len(normalized_currency) != 3:
        raise HTTPException(status_code=422, detail="Currency must have three letters")
    try:
        ZoneInfo(normalized_timezone)
        limit_micros = money_to_micros(monthly_limit)
        price_micros = money_to_micros(price_per_minute)
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    setting = session.get(BudgetSetting, 1)
    setting.monthly_limit_micros = limit_micros
    setting.price_per_minute_micros = price_micros
    setting.currency = normalized_currency
    setting.timezone = normalized_timezone
    session.commit()
    return RedirectResponse("/settings", status_code=303)

