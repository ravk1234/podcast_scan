# Automated Monitoring Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add opt-in daily podcast monitoring that matches newly discovered episodes against global keywords and automatically transcribes matches within the hard monthly budget.

**Architecture:** A shared podcast ingestion service will persist feed data and return newly created episodes. A monitoring service will create durable match/run records, process candidates FIFO through the existing budget reservation API, and an in-process scheduler will run it once per local date with startup catch-up.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy 2, Alembic, Jinja2, asyncio, pytest, and Ruff.

---

### Task 1: Monitoring Schema and Migration

**Files:**
- Modify: `src/podscan/models.py`
- Create: `alembic/versions/20260622_02_automated_monitoring.py`
- Modify: `tests/test_models.py`
- Modify: `tests/test_migrations.py`

- [ ] Write failing tests proving defaults for `MonitorSetting`, persisted `EpisodeMatch` and `MonitorRun` states, `Episode.discovered_at`, and `Scan.trigger`.
- [ ] Run `python -m pytest tests/test_models.py tests/test_migrations.py -q`; expect failures for missing models/columns.
- [ ] Add `MonitorSetting(id=1, enabled=False, keywords_text="", run_time_local="08:00")`.
- [ ] Add `EpisodeMatch(episode_id unique, matched_keywords_json, state, scan_id unique nullable, reason, detected_at, updated_at)` with states `pending`, `deferred`, `queued`, `complete`, `failed`, `ineligible`.
- [ ] Add `MonitorRun(local_date unique, status, started_at, completed_at, discovered_count, matched_count, queued_count, deferred_count, error_summary)`.
- [ ] Add `Episode.discovered_at` and `Scan.trigger` defaulting to `manual`; write a reversible migration with safe server defaults for existing rows.
- [ ] Run the focused tests; expect PASS.
- [ ] Commit with `feat: add automated monitoring schema`.

### Task 2: Shared Feed Ingestion and Keyword Matching

**Files:**
- Create: `src/podscan/podcasts.py`
- Create: `src/podscan/monitoring.py`
- Modify: `src/podscan/web.py`
- Create: `tests/test_monitoring.py`
- Modify: `tests/test_web.py`

- [ ] Write failing tests proving feed upsert returns only newly inserted episodes, existing episodes are never backfilled, keyword matching is case-insensitive across normalized title/description, and duplicate/blank keywords are removed.
- [ ] Run `python -m pytest tests/test_monitoring.py tests/test_web.py -q`; expect missing service failures.
- [ ] Move `upsert_feed` from `web.py` into `podcasts.py` with result type `IngestionResult(podcast, new_episodes)`; keep manual routes behavior-compatible.
- [ ] Implement `normalize_keywords(text) -> list[str]`, requiring 1-100 unique terms of 1-100 characters when monitoring is enabled.
- [ ] Implement `match_episode(episode, keywords) -> list[str]` using Unicode `casefold`, collapsed whitespace, and substring matching over RSS title plus description.
- [ ] Implement candidate creation only for `new_episodes`; missing audio or duration creates `ineligible`, otherwise matched episodes create `pending`.
- [ ] Run focused tests; expect PASS.
- [ ] Commit with `feat: match new podcast episodes for monitoring`.

### Task 3: FIFO Monitor Runs and Budget Deferral

**Files:**
- Modify: `src/podscan/monitoring.py`
- Modify: `src/podscan/budget.py`
- Modify: `tests/test_monitoring.py`

- [ ] Write failing tests for oldest-first queueing, over-total-limit ineligibility, remaining-budget deferral that stops the FIFO queue, automatic scan trigger, and deferred retry after a later monthly reset.
- [ ] Run `python -m pytest tests/test_monitoring.py -q`; expect missing orchestration behavior.
- [ ] Implement `process_candidates(session, now)` ordered by `detected_at, id`.
- [ ] If estimate exceeds the full monthly limit, mark the candidate `ineligible`; if it only exceeds remaining budget, mark it `deferred` and stop processing later candidates.
- [ ] Reserve eligible episodes using the existing atomic budget service, set `scan.trigger="automatic"`, link the match to the scan, and set `queued`.
- [ ] Implement `run_monitor(factory, fetcher, now)` as an idempotent local-date run: refresh feeds independently, create candidates for new episodes, process backlog, persist counts/errors, and return the existing run on duplicate invocation.
- [ ] Run focused tests; expect PASS.
- [ ] Commit with `feat: run budget-aware podcast monitoring`.

### Task 4: Daily Scheduler and Scan Outcome Integration

**Files:**
- Modify: `src/podscan/monitoring.py`
- Modify: `src/podscan/scans.py`
- Modify: `src/podscan/main.py`
- Modify: `tests/test_monitoring.py`
- Modify: `tests/test_scans.py`

- [ ] Write failing tests for next-run calculation, startup catch-up only after a missed 08:00 run, one run per local date, clean cancellation, and match state updates when automatic scans complete/fail.
- [ ] Run focused tests; expect failures for scheduler/outcome behavior.
- [ ] Implement `monitor_scheduler` with injected clock/sleep hooks, application timezone, and no replay of multiple missed days.
- [ ] Start the scheduler only when monitoring is enabled and AssemblyAI is configured; retain the existing scan worker.
- [ ] Update automatic matches to `complete` or `failed` when their linked scan reaches a terminal state; never automatically retry failed paid work.
- [ ] Run focused tests; expect PASS.
- [ ] Commit with `feat: schedule daily podcast monitoring`.

### Task 5: Settings, Run Now, and Dashboard

**Files:**
- Modify: `src/podscan/web.py`
- Modify: `src/podscan/templates/settings.html`
- Modify: `src/podscan/templates/dashboard.html`
- Modify: `src/podscan/templates/podcast.html`
- Modify: `src/podscan/static/app.css`
- Modify: `tests/test_web.py`

- [ ] Write failing HTTP tests for opt-in validation, keyword/time persistence, API-key gating, idempotent `POST /monitor/run`, and dashboard display of last/next run plus matched/deferred/ineligible states.
- [ ] Run `python -m pytest tests/test_web.py -q`; expect failures for missing routes/UI.
- [ ] Extend Settings with enable checkbox, newline keyword textarea, and `HH:MM` daily time; reject enabled monitoring without API key or keywords.
- [ ] Add `POST /monitor/run`; execute the same idempotent service and treat it as today's run.
- [ ] Show monitoring status and last run counts on the dashboard; show keyword/state badges beside affected episodes.
- [ ] Run HTTP tests; expect PASS.
- [ ] Commit with `feat: add automated monitoring dashboard`.

### Task 6: Documentation and Verification

**Files:**
- Modify: `README.md`

- [ ] Document opt-in behavior, 08:00 default, new-episode-only matching, Run now semantics, FIFO budget deferral, and dashboard-only delivery.
- [ ] Run `python -m pytest -q --basetemp=.tmp/pytest-final`; expect all tests PASS without warnings.
- [ ] Run `python -m ruff check .`; expect no errors.
- [ ] Run `python -m ruff format --check .`; expect all files formatted.
- [ ] Run a local Uvicorn smoke test and verify dashboard/settings return HTTP 200.
- [ ] Commit with `docs: explain automated monitoring`.

