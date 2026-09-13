# TriagePilot

A human-in-the-loop support-ticket triage system: a locally-hosted LLM reads each incoming ticket, retrieves evidence from a RAG knowledge base, and proposes a categorized action — but nothing reaches a customer until a support operator approves, edits, or rejects it.

## Overview

Most "AI support" demos are a chatbot bolted onto a document index: fast to build, but they can't show their work and there's no gate before a wrong answer reaches a customer. TriagePilot inverts that. The agent's output is a *proposal*, not a reply — it lands in a staff queue alongside its reasoning, its confidence, and the exact knowledge-base passages it cited, and an operator has to act on it before anything is sent.

The engineering problem underneath that framing is what makes the project interesting:

- **The agent must never be a single point of failure for visibility.** A ticket has to appear in the staff queue the instant it's submitted, whether the LLM call that follows succeeds, times out, or throws — otherwise a flaky model silently drops tickets on the floor. That invariant is enforced structurally (see [Business Logic](#business-logic)) and is the one thing the test suite exists to protect.
- **Retrieval distinguishes missing evidence from infrastructure failure.** PostgreSQL combines exact pgvector distance with indexed full-text search, fuses the rankings, and preserves stable evidence snapshots; an embedder outage is retried instead of masquerading as no match.
- **A synchronous request can't wait on local LLM inference.** Categorization plus response drafting is two sequential Ollama calls, so creation writes a durable database job that a bounded worker leases, retries with backoff, and recovers after restarts.

## Key Features

**Implemented**
- Two-role auth: customers submit and track tickets; staff/admin work the triage queue. Enforced in JWT claims and DRF permission classes, not just the UI.
- Email OTP verification on signup (6-digit code, 10-minute expiry, 60-second resend cooldown); sign-in is blocked until the email is confirmed.
- JWT access/refresh auth with automatic refresh-on-expiry and refresh-token rotation.
- Ticket submission that never blocks on the AI agent — the ticket is queryable and visible in the staff queue immediately, before triage finishes.
- LLM-driven triage: category, urgency, and confidence metadata; uncertain categories still search globally, while critical tickets and evidence-free replies are force-escalated in application code.
- Hybrid RAG search over ingested PDFs: exact pgvector retrieval plus PostgreSQL full-text search, reciprocal-rank fusion, MMR diversification, and overlap deduplication. The demo fallback is enabled only in development by default.
- Agent-drafted replies with cited sources, or an escalation with a stated reason, for staff to approve / edit / reject.
- Full audit trail per ticket (`DecisionLog`): the agent's reasoning, its proposed action, its sources, the human's decision, and any edit — plus the error, if the agent run failed.
- Manual re-triage endpoint for tickets whose first run errored.
- Customer/staff follow-up messaging on a resolved ticket, with a 3-in-a-row rate limit on unanswered customer messages.
- Ticket closing (by its owner) and deletion (owner or staff, closed tickets only).
- Django admin workflow for uploading a PDF straight into the RAG index (extract → chunk → embed → store on save).

**Specified but not built** (see [PRODUCT.md](PRODUCT.md)): a dedicated escalation view, confidence display in the queue UI, search/filter over historical tickets, and a metrics dashboard (deflection rate, time-to-resolution, override rate). None of these are represented in the UI.

**Production boundary:** Docker/Compose, CI, durable jobs, and frontend tests are implemented. A real launch still requires provider TLS/secrets, approved KB content, monitoring alerts, and a proven backup restore; see [the runbook](docs/PRODUCTION_RUNBOOK.md) and [readiness audit](PRODUCTION_READINESS_AUDIT.md).

## Tech Stack

| Layer | Technology | Purpose |
|---|---|---|
| Frontend | React 19, Vite, React Router 7 | SPA shell, client-side routing |
| Frontend | Tailwind CSS v4, framer-motion, lucide-react | Styling, motion, icons |
| Frontend | axios, jwt-decode, react-hook-form | API client, JWT decoding, form handling |
| Backend | Django 6, Django REST Framework | API server, ORM, serialization |
| Backend | djangorestframework-simplejwt | JWT issuance, refresh, blacklisting |
| Backend | django-cors-headers | Cross-origin requests from the Vite dev server |
| AI / RAG | Ollama (`llama3.2` for reasoning, `mxbai-embed-large` for embeddings) | Local LLM inference and text embedding, no external API key needed |
| AI / RAG | pypdf | PDF text extraction for KB ingestion |
| Database | PostgreSQL 16 | Tickets, decisions, users, durable jobs, and vector chunks |
| Testing | Django `TestCase` + DRF `APIClient`, `unittest.mock` | Backend integration tests |
| Infrastructure | Docker Compose, Gunicorn, Nginx, PostgreSQL, Redis | Same-origin SPA/API, shared throttling, durable jobs, and production-like single-host deployment |

## System Architecture

```text
                     ┌─────────────────────────┐
                     │   React SPA (Vite)      │
                     │  customer & staff UIs    │
                     └────────────┬─────────────┘
                                  │ HTTP (JWT bearer), proxied
                                  │ /api → :8000 in dev
                                  ▼
                     ┌─────────────────────────┐
                     │   Django REST API        │
                     │  auth · tickets · queue   │
                     └──┬───────────────┬────────┘
                         │               │
        creates row,     │               │ durable leased job
        returns 201      │               │ (bounded worker)
                         ▼               ▼
              ┌────────────────┐   ┌───────────────────────┐
              │  PostgreSQL     │   │  Agent pipeline        │
              │  Ticket /       │◄──┤  (tickets/agent.py)    │
              │  DecisionLog /  │   │  categorize → search KB │
              │  DocumentChunk  │   │  → draft or escalate    │
              └────────────────┘   └──────────┬──────────────┘
                                               │
                                               ▼
                                   ┌───────────────────────┐
                                   │  Ollama (local)         │
                                   │  llama3.2 (chat)         │
                                   │  mxbai-embed-large (embed)│
                                   └───────────────────────┘
```

**React SPA** — role-gated routing (`ProtectedRoute`) sends customers to `/tickets` and staff to `/triage`; a decoded JWT claim drives the split, re-checked (and silently refreshed) on every protected navigation.

**Django REST API** — a single `tickets` app exposing auth, ticket CRUD, and the decision queue behind DRF permission classes that scope querysets per role.

**Agent pipeline** (`tickets/agent.py`, `tickets/jobs.py`) — two sequential Ollama calls: one to categorize + score confidence, one to draft a reply or escalate using retrieved KB context. A separate worker leases one durable `TriageJob` at a time, providing backpressure, retry/backoff, and stale-lease recovery.

**RAG index** (`tickets/rag.py`, `tickets/knowledge_base.py`) — validated PDFs uploaded via Django admin are extracted, recursively chunked with heading-aware overlap, embedded, and atomically stored as normalized vectors; search is a Python cosine scan. Static demo articles are not used in production unless explicitly enabled.

## Project Structure

```text
Triage-Pilot/
├── backend/
│   ├── backend/            # Django project: settings, root urls, WSGI/ASGI
│   ├── tickets/             # the one Django app — all domain logic lives here
│   │   ├── models.py         # Ticket, DecisionLog, DocumentChunk, KnowledgeDocument,
│   │   │                     # TicketMessage, UserProfile
│   │   ├── views.py          # TicketViewSet, DecisionLogViewSet, auth views
│   │   ├── serializers.py    # DRF serializers, incl. JWT claim + OTP serializers
│   │   ├── agent.py          # LLM prompts, Ollama calls, triage orchestration
│   │   ├── rag.py            # PDF extraction, chunking, embedding, similarity search
│   │   ├── knowledge_base.py  # search entry point + static KB fallback articles
│   │   ├── otp.py             # OTP email delivery
│   │   ├── permissions.py     # IsAdmin / IsAgent DRF permission classes
│   │   ├── signals.py         # auto-creates a UserProfile on User creation
│   │   ├── admin.py           # KnowledgeDocument admin (upload → auto-ingest)
│   │   ├── management/commands/ # ingest_pdf, seed_tickets, ad-hoc test/debug commands
│   │   └── tests.py           # the real automated test suite
│   ├── test_*.py             # standalone manual pipeline scripts (need a live Ollama)
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── pages/            # Landing, Login, TicketList/Detail, NewTicket,
│   │   │                     # TriageQueue, DecisionDetail
│   │   ├── components/        # Layout, ProtectedRoute, MessageThread, ui primitives
│   │   ├── api.js             # axios instance, public-path allowlist for JWT attach
│   │   └── auth.js             # role decoding from the JWT
│   └── vite.config.js         # dev-server proxy: /api → localhost:8000
├── docs/                    # day-by-day build notes from initial development
├── PRODUCT.md               # product scope, audience, and what's explicitly not built
└── AGENTS.md
```

## How the System Works

### Ticket submission and triage

```mermaid
sequenceDiagram
    participant C as Customer (SPA)
    participant API as Django API
    participant DB as PostgreSQL
    participant Worker as durable triage worker
    participant Ollama as Ollama (local LLM)

    C->>API: POST /api/tickets/ {subject, body}
    API->>DB: create Ticket (status=pending)
    API->>DB: atomically create Ticket + DecisionLog + TriageJob
    API-->>C: 201 Created (ticket now visible to staff)
    Worker->>DB: lease queued job
    Worker->>Ollama: categorize (category, urgency, confidence)
    Worker->>DB: search active approved knowledge base globally (category is a boost)
    alt retrieval unavailable
        Worker->>DB: requeue job with backoff
    else no evidence or critical ticket
        Worker->>DB: save policy-enforced escalation
    else evidence available
        Worker->>Ollama: draft reply or escalate, with KB context
        Worker->>DB: validate citations/claims and snapshot exact evidence
    end
    Worker->>DB: atomically finish ticket + decision + job
```

The `DecisionLog` row is created **before** the agent runs, in the same request that creates the ticket. The staff queue is a list of `DecisionLog` rows, so if this were created only on success, a slow, crashed, or Ollama-down triage run would make the ticket invisible to staff with nothing to retry. This ordering is the one behavior [`tickets/tests.py`](backend/tickets/tests.py) is written to protect.

### Human decision

1. Staff opens a pending item in the triage queue and sees the ticket text beside the agent's reasoning, its proposed action, and the KB sources it cited.
2. `POST /api/decisions/{id}/decide/` with `approved`, `rejected`, or `edited` (+ `edited_action` text).
3. The ticket's status flips to `approved` or `rejected`; an approved or edited decision becomes the ticket's customer-facing `resolution`.
4. A retry is available via `POST /api/tickets/{id}/triage/` for any decision that hasn't been decided by a human yet.

### Follow-up thread

A resolved ticket keeps a lightweight message thread (`TicketMessage`) — it does not re-invoke the agent or create a new `DecisionLog`. A staff reply on an `in_review` ticket resolves it back to `approved`; a customer reply on an `approved` ticket reopens it to `in_review`. Customers are capped at 3 consecutive unanswered messages.

## Authentication & Security

- **Registration** (`POST /api/register/`) always creates a `customer` account — there's no way to self-register as staff. It creates the `User` immediately (unverified) and emails a 6-digit OTP.
- **Password hashing**: Argon2id (`tickets.hashers.TriagePilotArgon2PasswordHasher`, `argon2-cffi`) is first in `PASSWORD_HASHERS`, so every new or changed password hashes there; Django's `PBKDF2` hasher stays listed after it so existing users' hashes keep verifying until they next change password. The standard Django validators (similarity, minimum length, common-password, all-numeric) still apply on registration.
- **Email OTP verification**: `POST /api/verify-otp/` checks the code against a 10-minute expiry window; `POST /api/resend-otp/` reissues one, gated by a 60-second cooldown tracked per-user (`otp_last_sent_at`).
- **Sign-in is blocked pre-verification**: `CustomTokenObtainPairSerializer` raises a validation error with `code: "email_not_verified"` if `profile.email_verified` is false, even with correct credentials.
- **JWT via SimpleJWT**: access tokens live 15 minutes, refresh tokens 7 days, with rotation, blacklisting, and password-change revocation. The custom serializer embeds `role` in the access token so the frontend can route without an extra API call.
- **Refresh token reuse detection**: rotation + one-shot use is SimpleJWT's blacklist doing its job; `TokenFamily` (`tickets/models.py`) links every `OutstandingToken` to the `family_id` it was issued under at login. If a refresh token is replayed after already being rotated — `CookieTokenRefreshSerializer` sees its jti already blacklisted — every `OutstandingToken` sharing that family gets blacklisted too, not just the replayed one, since the server can no longer tell the legitimate holder from whoever replayed it.
- **Storage**: the refresh token lives in an httpOnly, `SameSite=Strict` cookie scoped to `/api/` so refresh and logout can rotate/blacklist it (`secure` in production) — never reachable from JS. The access token lives only in memory on the client, never `localStorage`.
- **Authorization**: `IsSupportStaff` / `IsAgent` / `IsAdmin` DRF permission classes gate staff-only endpoints; `TicketViewSet.get_queryset` additionally scopes customers to their own tickets at the ORM level, so role checks aren't just a UI concern.
- **CORS**: `django-cors-headers`, allowlisting `http://localhost:5173` with credentials enabled — a single, explicit dev origin, not a wildcard.
- **Rate limiting**: login/account, registration, OTP, reset, refresh, ticket creation, triage retry, and messages have distinct DRF scopes backed by shared Redis in production.
- **Input validation**: DRF serializers validate all write paths (registration email uniqueness, OTP format, decision payload shape).
- **Secrets**: `SECRET_KEY` and `DEBUG` are read from the environment (`backend/.env`, loaded via `python-dotenv`) with dev-only fallbacks, so nothing real has to live in `settings.py`.

Known gaps are tracked in the [readiness audit](PRODUCTION_READINESS_AUDIT.md); the main remaining gates are operational verification, RAG scale/testing, email outbox durability, and idempotent ticket creation.

## Database

PostgreSQL is the default in development, CI, and Compose. SQLite is retained only as an explicit legacy escape hatch with `USE_SQLITE=True`.

```mermaid
erDiagram
    User ||--o| UserProfile : has
    User ||--o{ Ticket : submits
    User ||--o{ TicketMessage : sends
    Ticket ||--o{ DecisionLog : "has 1+ (retries)"
    Ticket ||--o{ TicketMessage : "follow-up thread"
    KnowledgeDocument ||--o{ DocumentChunk : "ingests into"
    DecisionLog ||--o{ CitationSnapshot : "retains evidence"

    UserProfile {
        string role "customer/staff/admin"
        bool email_verified
        string otp_code
        datetime otp_expires_at
    }
    Ticket {
        string subject
        text body
        string category
        string urgency
        string status
    }
    DecisionLog {
        text agent_reasoning
        text proposed_action
        string human_decision
        json sources_used
        text edited_action
        text triage_error
    }
    DocumentChunk {
        string document_name
        int page
        string section
        vector vector_embedding "1024 dimensions"
        json embedding "temporary migration copy"
    }
```

**Notable constraints and design choices**

- `UserProfile` is a strict `OneToOne` with `User`, auto-created via a `post_save` signal (`tickets/signals.py`) — every user is guaranteed a profile, no defensive `getattr` needed at the model layer (views still use `getattr(user, 'profile', None)` defensively since a profile could be missing on legacy data).
- `DocumentChunk` has a stable source/version/chunk identity and a foreign key to `KnowledgeDocument`; re-ingestion replaces the searchable version only after every new embedding succeeds.
- `TriageJob.state` explicitly records queued/running/succeeded/failed/cancelled; `DecisionLog.triage_error` is a sanitized terminal-failure message, not the job state machine.
- `Ticket.created_by` is nullable to tolerate tickets not tied to a user (seed data), but the API always sets it from the authenticated requester.
- `vector_embedding` is the PostgreSQL pgvector read path. The old JSON embedding remains temporarily dual-written so deployment can validate and later remove it without a flag-day migration.

## API

All endpoints are prefixed `/api/`. All ticket/decision endpoints require a JWT bearer token.

| Method | Endpoint | Description | Auth |
|---|---|---|---|
| POST | `/token/` | Sign in, returns access + refresh JWT (role embedded) | Public |
| POST | `/token/refresh/` | Exchange a refresh token for a new access token | Public |
| POST | `/register/` | Create a customer account, sends OTP email | Public |
| POST | `/verify-otp/` | Confirm the emailed OTP code | Public |
| POST | `/resend-otp/` | Reissue an OTP (60s cooldown) | Public |
| GET | `/tickets/` | List tickets — own tickets for customers, all for staff | Required |
| POST | `/tickets/` | Submit a ticket; triggers background triage | Required |
| GET | `/tickets/{id}/` | Ticket detail, incl. resolution if decided | Required |
| DELETE | `/tickets/{id}/` | Delete a **closed** ticket (owner or staff) | Required |
| POST | `/tickets/{id}/triage/` | Retry the agent for a not-yet-decided ticket | Staff |
| GET | `/tickets/{id}/messages/` | Follow-up thread | Required |
| POST | `/tickets/{id}/messages/` | Post a follow-up (rate-limited for customers) | Required |
| POST | `/tickets/{id}/close/` | Close own ticket | Owner only |
| GET | `/decisions/?status=pending` | Triage queue (undecided + reopened items) | Staff |
| GET | `/decisions/{id}/` | Decision detail with full ticket context | Staff |
| POST | `/decisions/{id}/decide/` | Approve / reject / edit a proposal | Staff |

**Example — deciding a ticket:**

```json
POST /api/decisions/42/decide/
{
  "decision": "edited",
  "edited_action": "Your refund was processed on the 12th; it can take 3-5 business days to appear."
}
```

## Business Logic

- **The visibility invariant**: a `DecisionLog` exists for a ticket from the moment it's created, independent of whether the agent ever completes. This is the one rule the backend test suite exists to verify — see [`TriageVisibilityTests`](backend/tickets/tests.py).
- **Evidence gate**: classification confidence is metadata, not a retrieval switch. The system searches globally with category as a boost, then force-escalates zero evidence, replies without validated citations, malformed decisions, unsupported factual values, and every critical ticket.
- **Retry is decision-gated, not state-gated**: `POST /tickets/{id}/triage/` refuses to re-run once a human has recorded a decision (`decision.human_decision` is set), so a retry can't silently overwrite a human's call — but it *is* allowed to reuse the same `DecisionLog` row rather than creating a new one, keeping one log per ticket per open decision.
- **Follow-up reopening is bidirectional**: a staff reply resolves an `in_review` ticket back to `approved`; a customer reply on an `approved` ticket reopens it to `in_review`. The pending-queue filter (`status=pending`) matches both never-decided decisions and this reopened state, so a customer follow-up always resurfaces the ticket for staff.
- **Deletion is closed-tickets-only**: `perform_destroy` raises `PermissionDenied` for any ticket not already in `closed` status, for either owner or staff.
- **KB citation discipline**: application code validates every cited ID against the bounded prompt context and stores immutable focused and generation-context snapshots with the document version.

## Error Handling

- **Validation errors**: DRF serializer `ValidationError`s return `400` with a field-keyed error body (e.g. duplicate email on registration, invalid/expired OTP, missing `edited_action` when `decision: "edited"`).
- **Authentication errors**: an invalid/expired JWT returns `401`; the frontend interceptor omits the `Authorization` header entirely on public auth routes so a stale token can't produce a false `401` on login.
- **Authorization errors**: staff-only endpoints return `403` via DRF permission classes; ticket-close returns an explicit `403` with `{"detail": "Only the ticket owner can close it."}` when the caller isn't the owner.
- **Not found**: DRF's default `404` for an unmatched or out-of-scope object id (a customer requesting another customer's ticket 404s rather than 403s, since `get_queryset` already filters it out).
- **Conflict-shaped errors**: re-deciding an already-decided ticket, or closing an already-closed one, return `400` with a descriptive `detail` message rather than a generic error.
- **Rate limiting**: exceeding the follow-up message cap returns `429` with `{"detail": "Please wait for a staff reply before sending more follow-ups."}`.
- **Agent/inference failures**: detailed errors stay in correlated JSON logs. The job retries with backoff and exposes only a stable sanitized failure after its attempts are exhausted; manual retry queues a new asynchronous attempt and returns `202`.

## Testing

**Backend** — Django's test runner (`TestCase` + DRF's `APIClient`), with the LLM call mocked out so tests run without Ollama:

```bash
cd backend
python manage.py test
```

The suite covers auth/token recovery, role boundaries, workflow integrity, durable job retry/cancellation, pagination, soft-delete audit preservation, prompt/citation safety, and PDF validation without requiring Ollama.

Also present, run independently and requiring a live Ollama instance (manual/exploratory, not part of the automated suite):

```bash
python test_triage_pipeline.py       # run seeded tickets through the full pipeline
python test_confidence_threshold.py  # exercise the low-confidence auto-escalation path
python test_rag_chunking.py          # offline self-check of the chunking logic — no Ollama needed
```

**Frontend** — `npm test`, `npm run lint`, and `npm run build` run locally and in CI. The current unit test protects durable triage-state rendering; browser E2E remains a go-live gate.

## Local Development

### Prerequisites

- Python 3.13
- Node.js (for Vite 8 / React 19 — Node 20+ recommended)
- [Ollama](https://ollama.com), with the models the agent uses pulled locally:
  ```bash
  ollama pull llama3.2
  ollama pull mxbai-embed-large
  ```

### Installation

```bash
# Backend
cd backend
python -m venv env
env\Scripts\activate        # Windows; use `source env/bin/activate` on macOS/Linux
pip install -r requirements.txt

# Frontend
cd ../frontend
npm install
```

### Environment Variables

Backend reads from `backend/.env` (loaded via `python-dotenv`). Only email delivery is externally configurable; everything else has a working local default.

| Variable | Purpose | Required |
|---|---|---|
| `EMAIL_HOST_USER` | SMTP username for sending OTP emails | No — omit to print emails to the console instead |
| `EMAIL_HOST_PASSWORD` | SMTP password | No — same fallback as above |
| `DEFAULT_FROM_EMAIL` | From-address for outgoing mail | No — defaults to `TriagePilot <no-reply@triagepilot.local>` |
| `EMAIL_HOST` | SMTP host | No — defaults to `smtp.gmail.com` |
| `EMAIL_PORT` | SMTP port | No — defaults to `587` |
| `EMAIL_USE_TLS` | Use TLS for SMTP | No — defaults to `true` |
| `VITE_API_URL` (frontend) | Override the API base URL | No — defaults to the Vite dev proxy (`/api` → `localhost:8000`) |

Without `EMAIL_HOST_USER`/`EMAIL_HOST_PASSWORD` set, OTP codes print to the Django console (`EmailBackend` = console) — sufficient for local development.

### Database Setup

```bash
cd backend
python manage.py migrate
python manage.py seed_tickets      # optional: sample tickets for local testing
```

To populate the RAG index with real documents instead of the static fallback KB:

```bash
python manage.py ingest_pdf docs/refund-policy.pdf --category billing
```

(or upload a PDF through `/admin/` under **Knowledge Documents** — ingestion runs automatically on save.)

### Running the Application

Four processes, each in its own terminal:

```bash
# 1. Ollama (if not already running as a service)
ollama serve

# 2. Django API
cd backend
python manage.py runserver

# 3. React dev server
cd frontend
npm run dev

# 4. (optional) create a staff account via Django admin
cd backend
python manage.py createsuperuser
# then set role = 'staff' or 'admin' for that user in /admin/
```

The SPA runs at `http://localhost:5173` and proxies `/api` to `http://127.0.0.1:8000`.

## Docker

Copy `.env.example` to `.env`, replace every `change-me` value, then run:

```bash
docker compose up --build
```

The stack provisions PostgreSQL, Redis, both Ollama models, a one-shot migration
job, API, durable triage worker, and the Nginx-served frontend on port 80.
Application images run as non-root users and exclude local secrets/data.

## Deployment

Compose is a reproducible single-host baseline. A real deployment must terminate
TLS at a trusted edge, inject secrets, use encrypted storage/backups, configure
SMTP and monitoring, and complete the verification gates in
[`docs/PRODUCTION_RUNBOOK.md`](docs/PRODUCTION_RUNBOOK.md).

## Engineering Decisions

- **`DecisionLog` is created before triage runs, not after.** The alternative — creating it on success — is simpler, but means a crashed or slow agent makes the ticket invisible to the one queue that's supposed to catch it. The trade-off is a small amount of extra state-machine reasoning (`triage_error` as an implicit status field) in exchange for that invariant.
- **A database-backed worker rather than in-process threads.** `TriageJob` provides one idempotent row per decision, leases, retry/backoff, cancellation, and restart recovery without adding a second task datastore. Redis is reserved for shared throttling.
- **Vector migration is compatibility-safe.** PostgreSQL reads exact pgvector distance and indexed full text; JSON vectors are dual-written temporarily for rollback/backfill validation. Approximate HNSW indexing waits for corpus and latency measurements.
- **Static KB articles are development fixtures.** They make a fresh local clone demonstrable, but production defaults to escalation until approved content has been ingested.
- **Role is embedded in the JWT rather than fetched separately.** One extra claim on token issuance means the frontend can route (`ProtectedRoute`) without an additional round-trip on every page load — at the cost of the claim going stale until the next token refresh if an admin changes a user's role mid-session.
- **Customer signup requires email verification; staff accounts don't self-register at all.** Support-staff provisioning is inherently a trusted, admin-mediated action (Django admin), so OTP friction is spent only where it matters — the public signup surface.

## Security Considerations

Implemented: Argon2id password hashing (PBKDF2 kept for existing hashes), JWT auth with refresh rotation + blacklisting + family-based reuse detection, the refresh token in an httpOnly/SameSite=Strict cookie with the access token kept in-memory client-side only, role-scoped querysets (not just permission checks), explicit CORS allowlist, DRF serializer-level input validation on every write path, login/register throttling on top of the follow-up message rate limit, and `SECRET_KEY`/`DEBUG` read from the environment.

Production uses a shared Redis cache for auth/write throttles. Refresh/logout cookie operations enforce trusted origins in addition to SameSite, workflow fields are server-owned, PDF uploads are bounded/validated, and model citations are checked against retrieved IDs. Provider-level TLS, secrets, monitoring, and restore proof remain deployment responsibilities.

## Performance & Scalability

**Current implementation:**
- Pagination is on by default for all list endpoints (`PageNumberPagination`, page size 10).
- Triage runs off the request thread so ticket submission stays fast regardless of LLM latency.
- PostgreSQL retrieves 20 exact pgvector and 20 indexed lexical candidates, then applies reciprocal-rank fusion, MMR, and overlap/section deduplication.

**Explicit scaling boundaries:**
- Vector search is exact. Add HNSW only when the evaluation corpus and measured production latency justify approximate retrieval.
- Triage concurrency is explicitly bounded by worker replicas; scale them only after measuring Ollama saturation and queue age.
- SQLite keeps a Python compatibility scan for tests and legacy local use; production retrieval requires PostgreSQL.

## Future Improvements

Prioritized by what would most change the project's production-readiness, not by size:

1. Run and expand the versioned RAG benchmark against approved production documents; tune thresholds and candidate counts from measurements.
2. Add browser E2E and PostgreSQL/Ollama integration/load tests; evaluate cross-encoder reranking and HNSW only if those measurements justify them.
3. Add ticket idempotency keys and an asynchronous transactional email outbox.
4. Build the confidence-signaling and metrics-dashboard surfaces specified in [PRODUCT.md](PRODUCT.md).

## Screenshots / Demo

Not available — no screenshots are checked into the repository and no live deployment exists yet.

## Author

Gandib Paudel
