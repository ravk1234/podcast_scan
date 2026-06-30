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
from podscan.feed import FeedError, fetch_feed
from podscan.models import (
    BudgetSetting,
    Episode,
    MonitorRun,
    MonitorSetting,
    Podcast,
    Scan,
)
from podscan.monitoring import (
    create_candidates,
    next_monitor_at,
    normalize_keywords,
    run_monitor,
)
from podscan.podcasts import upsert_feed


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


def create_monitor_candidates(session: Session, episodes: list[Episode]) -> None:
    setting = session.get(MonitorSetting, 1)
    if setting is not None and setting.enabled:
        create_candidates(session, episodes, normalize_keywords(setting.keywords_text))


@router.get("/", response_class=HTMLResponse)
def dashboard(request: Request, session: Session = Depends(get_session)):
    podcasts = session.scalars(
        select(Podcast).options(selectinload(Podcast.episodes)).order_by(Podcast.title)
    ).all()
    latest_run = session.scalar(select(MonitorRun).order_by(MonitorRun.started_at.desc()))
    monitor = session.get(MonitorSetting, 1)
    budget = session.get(BudgetSetting, 1)
    next_run = (
        next_monitor_at(datetime.now(UTC), budget.timezone, monitor.run_time_local)
        if monitor.enabled
        else None
    )
    return templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context={
            "podcasts": podcasts,
            "latest_run": latest_run,
            "monitor": monitor,
            "next_run": next_run,
            "error": None,
            **budget_context(session),
        },
    )


@router.post("/podcasts")
async def add_podcast(
    request: Request,
    feed_url: Annotated[str, Form()],
    session: Session = Depends(get_session),
):
    try:
        result = upsert_feed(session, await fetch_feed(feed_url.strip()))
        create_monitor_candidates(session, result.new_episodes)
        session.commit()
    except (FeedError, httpx.HTTPError) as exc:
        podcasts = session.scalars(
            select(Podcast).options(selectinload(Podcast.episodes)).order_by(Podcast.title)
        ).all()
        return templates.TemplateResponse(
            request=request,
            name="dashboard.html",
            context={
                "podcasts": podcasts,
                "latest_run": session.scalar(
                    select(MonitorRun).order_by(MonitorRun.started_at.desc())
                ),
                "monitor": session.get(MonitorSetting, 1),
                "next_run": None,
                "error": str(exc),
                **budget_context(session),
            },
            status_code=422,
        )
    return RedirectResponse(f"/podcasts/{result.podcast.id}", status_code=303)


@router.post("/podcasts/{podcast_id}/refresh")
async def refresh_podcast(
    podcast_id: int,
    session: Session = Depends(get_session),
):
    podcast = session.get(Podcast, podcast_id)
    if podcast is None:
        raise HTTPException(status_code=404, detail="Podcast not found")
    try:
        result = upsert_feed(session, await fetch_feed(podcast.feed_url))
        create_monitor_candidates(session, result.new_episodes)
        session.commit()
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
        .options(selectinload(Episode.monitor_match))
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
        select(Episode).options(selectinload(Episode.podcast)).where(Episode.id == episode_id)
    )
    if episode is None:
        raise HTTPException(status_code=404, detail="Episode not found")
    scans = session.scalars(
        select(Scan).where(Scan.episode_id == episode_id).order_by(Scan.created_at.desc())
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
    return JSONResponse({"id": scan.id, "state": scan.state, "error": scan.error_message})


@router.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, session: Session = Depends(get_session)):
    return templates.TemplateResponse(
        request=request,
        name="settings.html",
        context={
            "api_key_configured": bool(request.app.state.settings.assemblyai_api_key),
            "monitor": session.get(MonitorSetting, 1),
            "error": None,
            **budget_context(session),
        },
    )


@router.post("/settings")
def save_settings(
    request: Request,
    monthly_limit: Annotated[str, Form()],
    price_per_minute: Annotated[str, Form()],
    currency: Annotated[str, Form()],
    timezone: Annotated[str, Form()],
    monitor_enabled: Annotated[str | None, Form()] = None,
    keywords: Annotated[str, Form()] = "",
    run_time_local: Annotated[str, Form()] = "08:00",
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
        normalized_keywords = normalize_keywords(keywords)
        normalized_run_time = datetime.strptime(run_time_local, "%H:%M").strftime("%H:%M")
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    monitoring_enabled = monitor_enabled is not None
    if monitoring_enabled and not request.app.state.settings.assemblyai_api_key:
        raise HTTPException(
            status_code=422,
            detail="ASSEMBLYAI_API_KEY is required to enable monitoring",
        )
    if monitoring_enabled and not normalized_keywords:
        raise HTTPException(status_code=422, detail="Add at least one monitoring keyword")
    setting = session.get(BudgetSetting, 1)
    setting.monthly_limit_micros = limit_micros
    setting.price_per_minute_micros = price_micros
    setting.currency = normalized_currency
    setting.timezone = normalized_timezone
    monitor = session.get(MonitorSetting, 1)
    monitor.enabled = monitoring_enabled
    monitor.keywords_text = "\n".join(normalized_keywords)
    monitor.run_time_local = normalized_run_time
    session.commit()
    return RedirectResponse("/settings", status_code=303)


@router.post("/monitor/run")
async def run_monitor_now(request: Request):
    if not request.app.state.settings.assemblyai_api_key:
        raise HTTPException(status_code=422, detail="ASSEMBLYAI_API_KEY is not configured")
    with request.app.state.session_factory() as session:
        setting = session.get(MonitorSetting, 1)
        if setting is None or not setting.enabled:
            raise HTTPException(status_code=422, detail="Monitoring is not enabled")
    await run_monitor(request.app.state.session_factory, fetch_feed)
    return RedirectResponse("/", status_code=303)
