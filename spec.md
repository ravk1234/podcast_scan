# Podscan MVP Design

## Purpose

Podscan is a single-user web dashboard that accepts podcast RSS feed URLs, discovers episodes, submits episode audio to AssemblyAI for transcription and summarization, and enforces a hard monthly transcription budget.

The MVP validates one complete product loop:

1. Add a podcast RSS feed.
2. Discover its recent episodes.
3. Select an episode and see its estimated transcription cost.
4. Start a scan when sufficient monthly budget remains.
5. Follow scan progress and read the completed summary and transcript.

## Scope

The MVP is a local, single-user FastAPI application with server-rendered HTML and SQLite persistence. Scans can be started manually or by opt-in automated monitoring. Users add podcasts by RSS URL; there is no podcast-directory search.

The application sends the remote audio enclosure URL from the RSS feed to AssemblyAI. It does not download or retain audio locally. AssemblyAI produces the transcript and structured summary, while Podscan stores the resulting text locally.

### Excluded from the MVP

- User accounts or multi-user data isolation
- Email digests
- Podcast-directory search
- External keyword notifications
- Payments or subscription billing
- Local audio storage
- Distributed task queues or workers

## Architecture

A single FastAPI process owns the HTTP application and a small asynchronous scan runner. The code is divided into focused modules with explicit interfaces:

- **Feed ingestion:** validates RSS URLs, fetches feeds, and extracts podcast metadata.
- **Episode discovery:** reads episode metadata and enclosure URLs, then deduplicates persisted episodes.
- **Budget service:** estimates transcription cost, creates atomic reservations, records actual usage, and releases failed reservations.
- **AssemblyAI client:** submits remote audio URLs, polls transcription state, and requests structured summaries behind an application-owned interface.
- **Scan service:** coordinates state transitions and resumes unfinished remote jobs after application restart.
- **Monitoring service:** refreshes feeds daily, detects new keyword matches, and queues them within budget in FIFO order.
- **Dashboard:** renders podcast, episode, scan, budget, and settings pages.

The AssemblyAI integration remains behind an adapter so SDK and endpoint changes do not affect feed, budget, or dashboard code.

## Data Model

### Podcast

- Stable application ID
- Canonical RSS URL, unique
- Feed title and optional description/image URL
- Last successful refresh time
- Last refresh error, if any

### Episode

- Stable application ID
- Parent podcast ID
- Feed GUID, unique within the podcast
- Title, description, publication time, and optional image URL
- Remote audio enclosure URL
- Audio duration in seconds

Episodes without an audio URL are displayed but cannot be scanned. Episodes without a reliable duration are also blocked because the hard budget cannot be enforced safely.

### Scan

- Stable application ID and parent episode ID
- State: `queued`, `transcribing`, `summarizing`, `complete`, or `failed`
- AssemblyAI transcript/job ID once submitted
- Estimated cost in integer currency micro-units
- Actual cost in integer currency micro-units when known
- Transcript and structured summary
- User-safe error message
- Created, started, and completed timestamps

Only one non-terminal scan may exist for an episode at a time. Completed and failed attempts remain available as history.

### BudgetSetting

- Monthly limit in integer currency micro-units
- Configured AssemblyAI price per audio minute in integer currency micro-units
- Currency code

The MVP supports one global budget setting. A calendar month in the configured application timezone is the accounting period.

### UsageEntry

- Parent scan ID, unique
- Accounting month
- Type: `reservation` or `actual`
- Amount in integer currency micro-units
- Created timestamp

A reservation counts against available budget immediately. Completion replaces it with actual usage when an actual charge can be determined; otherwise the conservative estimate becomes actual usage. Failure before successful transcription releases the reservation.

## Primary Data Flow

### Add and refresh a podcast

1. The user submits an HTTP or HTTPS RSS URL.
2. The feed service fetches it with a timeout, response-size limit, redirect limit, and content validation.
3. The parser requires podcast-level metadata and stores valid episodes.
4. Episodes are upserted by feed GUID. If a GUID is absent, a deterministic key derived from the enclosure URL is used.
5. Refresh errors are recorded and presented without removing previously discovered episodes.

### Start a scan

1. The user opens an episode with a valid audio URL and positive duration.
2. The application rounds duration up to the next billable minute and calculates a conservative estimate from the configured per-minute price.
3. Inside one database transaction, the budget service sums actual usage and active reservations for the current month.
4. If the estimate exceeds the remaining amount, the scan is rejected without creating an AssemblyAI job.
5. Otherwise, the application creates the scan and reservation atomically, then returns the queued scan page.

### Process a scan

1. The scan runner submits the episode enclosure URL to AssemblyAI and persists the returned remote ID.
2. It polls with bounded backoff and maps remote state to application state.
3. On transcription completion, it requests a structured summary containing a concise overview and key points.
4. It stores the transcript and summary, marks the scan complete, and finalizes usage.
5. On a terminal API failure or timeout, it records a safe error, marks the scan failed, and releases the reservation according to whether billable transcription completed.

After application restart, scans with a stored remote ID resume polling. Queued scans without a remote ID are resubmitted once. Submission uses persisted scan identity and active-scan uniqueness to prevent duplicate local work.

## Budget Rules

- Budget enforcement is a hard limit.
- All monetary calculations use integer micro-units; floating-point money is forbidden.
- Duration is rounded upward to a whole billable minute for conservative estimation.
- Active reservations and recorded actual usage both reduce the available amount.
- Reservation creation and available-budget calculation occur in one database transaction.
- A scan button is disabled when required metadata is missing or the current estimate exceeds the remaining budget.
- The rejection message displays the estimate, remaining amount, and next calendar-month reset date.
- The AssemblyAI API key is not part of the budget model and is never persisted in SQLite.

## Dashboard

### Global navigation

The top bar shows the product name, month-to-date usage, remaining budget, and a Settings link.

### Podcast list

Each podcast displays its title, last refresh time, episode count, latest refresh error, and refresh action. The page includes a form for adding an RSS feed URL.

### Podcast detail

Episodes appear newest first with title, publication date, duration, estimated cost, and latest scan state. Episodes with missing audio or duration explain why scanning is unavailable.

### Episode detail

The episode page displays:

- Current scan state and progress polling
- Scan action or budget-blocked explanation
- Completed summary before the transcript
- Key points as a structured list
- Full transcript
- Estimated and actual cost
- Previous scan attempts and a retry action after failure

### Settings

Settings provides the monthly budget, currency, configured price per audio minute, and application timezone. It shows whether `ASSEMBLYAI_API_KEY` is configured but never displays its value.

The UI is responsive but desktop-first. It uses semantic server-rendered HTML and minimal JavaScript solely to poll active scan status and update the visible state.

## Error Handling and Safety

- RSS URLs must use HTTP or HTTPS.
- Feed fetching applies timeouts, redirect limits, and response-size limits.
- Private, loopback, link-local, and otherwise non-public network destinations are rejected to reduce server-side request forgery risk.
- AssemblyAI errors are translated into user-safe messages; credentials and raw authorization headers are never rendered or logged.
- Invalid feed data does not delete previously stored valid data.
- A failed scan retains diagnostic state and can be retried explicitly.
- The app never stores podcast audio.
- Transcript and summary data remain in local SQLite storage.

## Configuration

Environment variables provide secrets and deployment-specific settings:

- `ASSEMBLYAI_API_KEY` is required to start scans.
- `DATABASE_URL` defaults to a local SQLite database.
- `APP_TIMEZONE` defines calendar-month boundaries and defaults to `Asia/Calcutta`.
- Optional request timeout and scan polling settings have conservative application defaults.

The monthly limit, currency, and price per minute are editable application settings because price assumptions may change independently of a deployment.

## Testing Strategy

### Unit tests

- RSS URL validation and network-address rejection
- Feed parsing, missing-field behavior, and episode deduplication
- Duration rounding and integer cost calculations
- Atomic budget reservations and hard-limit rejection
- Reservation finalization and release
- Valid and invalid scan state transitions

### Integration tests

Tests use a temporary SQLite database and a fake AssemblyAI adapter to cover:

- Add feed, discover episodes, start scan, and complete successfully
- Reject a scan over budget without submitting remote work
- Fail a remote scan and release its reservation
- Resume an in-progress scan after simulated restart
- Prevent two active scans for one episode

### HTTP tests

- Dashboard and detail page rendering
- Form validation and safe error messages
- Disabled scan states for missing duration or audio
- Polling responses for each scan state
- Budget and API-key configuration status

Automated tests never call the live AssemblyAI API. Adapter tests use representative recorded response shapes, while an optional manually invoked smoke check verifies real credentials and API compatibility.

## Operations and Documentation

The application creates or migrates its SQLite schema on startup. The README will document environment setup, configuration, tests, local startup, budget semantics, and the optional AssemblyAI smoke check.

Structured logs include scan IDs and state transitions but exclude transcript text, API keys, authorization headers, and full signed media URLs.

## Acceptance Criteria

The MVP is complete when a local user can:

1. Configure a monthly budget and AssemblyAI price assumption.
2. Add and refresh a public podcast RSS feed.
3. View discovered episodes and their conservative scan estimates.
4. Start a scan only when its reservation fits within the remaining budget.
5. Observe queued, transcribing, summarizing, complete, and failed states.
6. Read a completed structured summary and transcript.
7. See actual or conservatively finalized usage reflected in the monthly budget.
8. Restart the application without losing data or abandoning an already-submitted remote scan.

## Automated Monitoring

Podscan supports an opt-in, global keyword watchlist for a single local user. Monitoring runs
once per local calendar day at an editable time (08:00 by default). On startup, a missed run is
performed once after the scheduled time; earlier missed dates are not replayed. “Run now” uses
the same idempotent daily run, so it cannot duplicate that day’s scheduled work.

Each run refreshes every saved RSS feed and evaluates only episodes first discovered by that
refresh. Existing episodes are not backfilled. Keywords are entered one per line, deduplicated
case-insensitively, and matched case-insensitively against collapsed title and description text.
Matching episodes without a usable audio URL or duration are recorded as ineligible.

Eligible matches are queued oldest-first. An episode whose estimate exceeds the entire monthly
limit is permanently ineligible. When the current month’s remaining budget cannot fit the next
episode, that match and the FIFO tail are deferred; deferred matches are retried in later runs,
including after the monthly budget resets. Automatic scans use the same hard reservation rules
and AssemblyAI processing path as manual scans.

The dashboard reports the latest run’s discovery, match, queue, and deferral counts. Podcast
episodes show their match state through completion or failure. Monitoring remains dashboard-only:
there are no email, webhook, or other external notifications.

