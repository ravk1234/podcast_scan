# Podscan

Local podcast transcription and summary dashboard with hard monthly budget controls.

## Setup

1. Install Python 3.12 or newer.
2. Run `python -m venv .venv`.
3. Activate it and run `python -m pip install -e ".[dev]"`.
4. Copy `.env.example` to `.env` and export `ASSEMBLYAI_API_KEY` in the shell that starts Podscan.
5. Run `alembic upgrade head`.
6. Start with `uvicorn podscan.main:create_app --factory --reload`.
7. Open `http://127.0.0.1:8000`.

## Verification

- Tests: `python -m pytest -q --basetemp=.tmp/pytest`
- Lint: `python -m ruff check .`
- Format check: `python -m ruff format --check .`

Podscan submits the RSS enclosure URL directly to AssemblyAI. Audio is not stored locally. Budget estimates round episode duration up to a whole minute and reserve that amount before submission. The reservation becomes recorded usage after successful transcription and is released after a failed transcription.

## Configuration

- `ASSEMBLYAI_API_KEY`: required to process scans.
- `DATABASE_URL`: defaults to `sqlite:///./podscan.db`.
- `APP_TIMEZONE`: defaults to `Asia/Calcutta` and defines monthly budget boundaries.
- `SCAN_POLL_SECONDS`: defaults to `5`.

The Settings page controls the monthly limit, currency, timezone, and assumed AssemblyAI price per audio minute. Update that price when your AssemblyAI pricing changes.

## Automated monitoring

In Settings, enable daily monitoring, enter one keyword per line, and choose a local run time.
Podscan refreshes all saved feeds and scans newly discovered episodes whose title or description
matches the watchlist. It does not backfill episodes that were already stored before monitoring.

Matches are queued oldest-first within the hard monthly budget. Temporarily unaffordable matches
are deferred and retried on later daily runs; episodes that can never fit the full monthly limit
are marked ineligible. The dashboard shows the latest run and provides an idempotent **Run now**
action. Keep the FastAPI process running for scheduled checks; startup performs one catch-up run
when today’s scheduled time was missed.

## Optional live smoke check

Use a short public-domain or owned podcast episode and a deliberately small but sufficient budget. Add its RSS feed, start one scan, confirm the state advances through transcription and summarization, then verify that the summary appears before the transcript and the reservation becomes recorded usage.
