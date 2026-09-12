# TriagePilot Production Readiness Audit

> **Remediation update — 2026-08-30:** The original 43/100 audit is retained
> below as a point-in-time baseline. The code and single-host deployment
> baseline are now approximately **78/100**. The verdict remains
> **CONDITIONAL NO-GO** until the operational gates below are completed in the
> real hosting environment; source changes alone cannot prove backups, TLS,
> alert delivery, SMTP delivery, or production model capacity.

## Remediation status

### Resolved in this working tree

- Docker contexts exclude secrets, SQLite, uploads, and build artifacts;
  backend and frontend images build successfully and run as non-root users.
- The Compose baseline now includes PostgreSQL, shared Redis throttling,
  provisioned Ollama models, a one-shot migration job, a durable bounded
  triage worker, the Django API, and a same-origin Nginx-served frontend.
- Workflow fields are server-owned; generic updates are disabled; triage is
  staff-only; ticket creation/decision writes are transactional; reviewers are
  recorded; competing decisions return 409; closing a ticket cancels triage;
  deletes preserve audit rows and author snapshots.
- In-process daemon threads were replaced with lease-based database jobs,
  bounded worker concurrency, retry/backoff, stale-lease recovery, terminal
  failures, and cancellation.
- Customer and staff lists consume API pagination and show total counts.
- OTP/reset codes use cryptographic generation and SHA-256 keyed digests,
  attempt limits, account/IP throttles, atomic consumption, Django password
  validation, 15-minute access tokens, and password-change revocation of both
  refresh and access sessions. The logout cookie path now allows server-side
  blacklisting before deletion.
- Ticket/message/body limits, ticket/message/refresh throttles, PDF signature
  and size validation, prompt trust boundaries, and server-side citation
  allowlisting are enforced.
- Sample KB fallback is disabled by default in production, external fonts were
  removed, production media is not publicly served, and the frontend edge sets
  a restrictive CSP and security headers.
- RAG replacement is transactional and embedding dimensions are validated;
  workflow indexes, persistent audit actors, safe API errors, request IDs,
  JSON logs, and split liveness/readiness endpoints were added.
- Django/sqlparse/nanoid advisories were patched. CI now checks migrations,
  backend/frontend dependency audits, backend tests, frontend tests/lint/build,
  Compose validity, and both application image builds.
- A deploy/rollback/incident/backup-restore runbook was added at
  `docs/PRODUCTION_RUNBOOK.md`.

### Current verification evidence

- PostgreSQL 16 is now the default database in local development, CI, and
  Compose; SQLite is available only with the explicit `USE_SQLITE=True` legacy
  escape hatch. PostgreSQL-backed execution passes the full test suite.
- Django tests: **35/35 passing** (including auth, workflow, durable-job,
  pagination, prompt/citation, upload, soft-delete, and race-regression cases).
- Backend coverage: **72% overall**; `agent.py` 75%, `jobs.py` 81%,
  `views.py` 84%, and `models.py` 78%. RAG remains under-tested at 22%.
- `python manage.py check` and migration-drift check pass.
- Production deployment check passes except expected policy warnings for the
  deliberately fake verification secret and optional HSTS preload enrollment.
- `pip-audit -r requirements.txt`: no known vulnerabilities.
- Frontend: 3/3 tests, lint, production build, and full npm audit pass.
- `docker compose config --quiet` passes with the documented secret contract.
- Backend and frontend Docker images build; clean-context/non-root checks pass.

### Remaining go-live gates

1. Deploy behind real TLS using a secrets manager and encrypted managed storage;
   verify the public headers and cookie behavior from a browser.
2. Configure real SMTP, error/metric collection, and the alerts listed in the
   runbook; trigger each alert once and confirm delivery.
3. Enable encrypted PostgreSQL backups/PITR and complete a timed restore drill.
4. Obtain content-owner approval for the real knowledge base and remove the
   unrelated local PDF from the release/content store.
5. Run the stack against production-like PostgreSQL and provisioned Ollama,
   complete browser E2E plus a load/soak test, and size the worker/model host.
6. Review and commit the intended dirty working tree, tag an immutable release,
   and deploy that exact image digest.

---

## Original audit baseline (superseded by the remediation status above)

**Audit date:** 2026-08-29  
**Audited state:** local `main` working tree, including its existing uncommitted changes  
**Overall score:** **43/100**  
**Verdict:** **🔴 NO — Major production blockers exist**

## Executive summary

TriagePilot is a coherent product prototype: customers submit support tickets, a local Ollama model categorizes them and drafts a knowledge-backed response, and support staff approve, edit, or reject the proposal. The code has several unusually good foundations for a prototype—server-side object scoping, Argon2 password hashing, refresh-token rotation and reuse-family revocation, an immediate queue record before AI work starts, and CI that runs backend tests plus frontend lint/build.

It is not ready for real production traffic or real customer data. The most serious confirmed problems are:

1. The backend Docker image copies the local `.env`, development SQLite database, uploaded media, and collected static files into image layers because `backend/Dockerfile` uses `COPY . .` and there is no `backend/.dockerignore`.
2. Customers can write server-controlled workflow fields (`status`, `category`, `urgency`) through the default `ModelViewSet` update routes, and the supposedly staff-only triage action is available to any authenticated owner.
3. AI jobs run in unbounded daemon threads inside Gunicorn workers. Jobs are lost on restart, have no durable retries or concurrency control, and can exhaust the process/Ollama service.
4. The supplied deployment is incomplete and does not start as documented: Compose expects secrets in a root `.env`, only `backend/.env.example` exists, no frontend is deployed, Ollama models are not provisioned, and there is no reverse proxy/TLS configuration.
5. The triage UI renders only the first paginated page (10 rows). Once more than ten items await review, older work is invisible in the primary operator workflow.

The system should remain a modular monolith; microservices are not needed. A durable bounded worker, explicit workflow service/state transitions, production packaging, and operational controls are needed.

## 1. System understanding

### Product and users

- **Customers** register, verify email, submit tickets, view resolutions, send follow-ups, close tickets, and delete closed tickets.
- **Support staff/admins** see the global decision queue, inspect AI reasoning and sources, decide proposals, and reply in ticket threads.
- **Administrators** provision staff roles and upload PDF knowledge documents through Django admin.
- The repository also targets **demo evaluators**, per `PRODUCT.md`; this does not reduce the safeguards required if deployed with real accounts or tickets.

### Main features

- JWT login with access tokens in browser memory and refresh tokens in an httpOnly cookie.
- Customer self-registration, email OTP verification, and email-code password reset.
- Role- and owner-scoped ticket/decision APIs.
- Ticket creation followed by asynchronous AI categorization and response drafting.
- PDF extraction, chunking, Ollama embeddings, JSON-vector storage, and Python cosine search, with a static KB fallback.
- Human approve/reject/edit decision flow and customer-visible resolutions.
- Customer/staff follow-up messages and ticket close/delete operations.
- Django admin, CI, a backend Dockerfile, and a Compose definition for PostgreSQL/Ollama/backend.

### Architecture

```mermaid
flowchart LR
    C[Customer browser] -->|HTTPS / React SPA| FE[React + Vite frontend]
    S[Support staff browser] -->|HTTPS / React SPA| FE
    FE -->|JWT API requests| API[Django REST + Gunicorn]
    API -->|users, tickets, decisions, messages, tokens| PG[(PostgreSQL)]
    API -->|daemon thread per triage| AG[Agent pipeline]
    AG -->|categorize + draft| OL[Ollama llama3.2]
    AG -->|retrieve context| RAG[RAG search]
    RAG -->|embeddings| OL
    RAG -->|JSON vectors + chunks| PG
    A[Django admin] -->|PDF upload| API
    API -->|extract PDF / embed chunks| RAG
    API -->|OTP and reset mail| SMTP[SMTP]
    FE -->|font request| GF[Google Fonts]
```

### Component details and data flow

- **Frontend:** React 19, React Router, Axios, Tailwind CSS, and Framer Motion. `frontend/src/auth.js` holds access tokens only in memory. `frontend/src/api.js` attaches access tokens and silently rotates the refresh cookie. `ProtectedRoute` performs role-based UX gating; the backend remains the security boundary.
- **Backend:** One Django app (`tickets`) contains API views, serializers, models, AI orchestration, RAG logic, email helpers, and admin workflows. This modular-monolith shape is appropriate at the present scope, although domain transitions are too concentrated in view methods.
- **Database:** SQLite is the local fallback; Compose selects PostgreSQL. Django models store users/profiles, tickets, messages, decision logs, password-reset codes, token families, knowledge documents, and JSON embeddings.
- **Authentication:** Django `User` + `UserProfile`; Argon2id hashes; SimpleJWT access/refresh tokens; refresh rotation, blacklist, httpOnly cookie transport, and family-wide reuse response.
- **Background work:** There is no queue or worker. `triage_in_background` starts a daemon `threading.Thread` inside the web process.
- **Caching/queues/storage:** No Redis or shared cache is configured. DRF throttles therefore use per-process local memory. Uploaded PDFs use local disk. Ollama data and PostgreSQL have Compose volumes.
- **External integrations:** Ollama, PostgreSQL, SMTP, and Google Fonts. No third-party ticketing, payment, or financial integration is present.

## 2. Production blockers

| Severity | Issue | File | Why it blocks production | Required fix |
|---|---|---|---|---|
| 🔴 Critical | Docker build embeds local secrets and data | `backend/Dockerfile:9`; missing `backend/.dockerignore`; local `backend/.env`, `backend/db.sqlite3`, `backend/media/` | Secrets, local users/tickets, and documents become recoverable from image layers/registry | Add a restrictive `.dockerignore`, use runtime secret injection, rebuild from a clean context, and rotate any secret from an image that was shared |
| 🔴 Critical | Workflow fields are mass-assignable | `backend/tickets/serializers.py:20-24`; `backend/tickets/views.py:168-178` | A customer can PATCH their ticket to `approved`/`closed`, overwrite AI category/urgency, and undermine the human-approval invariant | Split create/read serializers or mark `status`, `category`, `urgency`, `resolution`, and ownership fields read-only; disable generic update routes unless explicitly required; add authorization tests |
| 🟠 High | Customer can call the expensive/restricted triage action | `backend/tickets/views.py:180-183,201-244` | Broken function-level authorization and an LLM resource-exhaustion path; README documents it as staff-only | Use action-specific `IsSupportStaff`, a shared distributed throttle, and a state/idempotency guard |
| 🔴 Critical | AI work is not durable or bounded | `backend/tickets/agent.py:287-313` | Deploys/crashes lose work; ticket bursts create unbounded threads and two inferences each; no retry/backoff/dead-letter path | Move triage to a durable queue/worker, enqueue with `transaction.on_commit`, key jobs by decision ID, cap concurrency, add retries/backoff/timeouts and stale-job recovery |
| 🔴 Critical | Deployment is incomplete/non-reproducible | `docker-compose.yml`; `backend/Dockerfile`; no frontend deployment | `docker compose config` fails without a root `.env`; frontend is absent; no TLS/proxy; Ollama models are not pulled; `ollama:latest` is mutable | Add root deployment env template/secret injection, frontend image or static hosting, reverse proxy/TLS, pinned images, model provisioning, persistent storage, and a documented release procedure |
| 🟠 High | Operator queue hides records after row 10 | `backend/backend/settings.py:47-48`; `frontend/src/pages/TriageQueue.jsx:17-20`; `TicketList.jsx:26-29` | Older pending tickets silently disappear from the primary UI and can starve indefinitely | Implement page/cursor navigation or infinite loading; show API `count`; add a queue test with more than 10 pending rows |
| 🟠 High | Ticket/decision transitions are race-prone and partially atomic | `backend/tickets/views.py:185-192,335-359`; `backend/tickets/agent.py:255-283` | Ticket creation can succeed without its queue row; two reviewers/retries can overwrite each other; ticket and decision triage writes can diverge | Create ticket+decision atomically, enqueue on commit, lock decision/ticket with `select_for_update`, return 409 on stale transitions, and atomically save triage output |
| 🟠 High | Authentication recovery controls are incomplete | `models.py:182-201,225-232`; `serializers.py:117,205-234`; `views.py:113-165`; `settings.py:49-55` | API password validators are bypassed; OTP verification/resend lacks shared brute-force controls; codes use non-cryptographic RNG/plaintext storage; password reset leaves existing sessions active | Call Django `validate_password`, generate with `secrets`, store a keyed hash, add per-account + per-IP shared throttles/attempt caps, make consume atomic, revoke sessions after reset, and shorten access-token life |
| 🟠 High | Known vulnerable dependencies are pinned | `backend/requirements.txt`; `frontend/package-lock.json` | `pip-audit` found Django 6.0.7 and sqlparse 0.5.5 advisories; `npm audit` found high-severity `nanoid` in the development toolchain | Upgrade to Django 6.0.8+, sqlparse 0.6.0+, and nanoid 3.3.18+ through the lockfile; keep audits in CI |
| 🟠 High | No production backup/restore and insufficient monitoring | No infrastructure/runbook files; `settings.py:238-259`; `urls.py:31-38` | Data loss cannot be recovered and a 3 AM failure cannot be diagnosed or alerted on reliably | Configure automated encrypted backups/PITR, run a restore drill, add structured/correlated logs, error tracking, metrics/alerts, and separate liveness/readiness endpoints |
| 🟠 High | Production content is sample/unverified | `backend/tickets/knowledge_base.py:13-305`; tracked PDF in `backend/media/kb_documents/` | The agent can propose fictional company policies, addresses, SLAs, and contacts, or content from an unrelated document | Remove sample KB from production, load approved/versioned content, validate citations against retrieved IDs, and add content-owner sign-off |
| 🟠 High | Current audited source is not a clean deployable revision | `git status`; untracked `backend/tickets/migrations/0016_passwordresetcode.py` | A deployment from `main` will not reproduce the audited app and may omit the reset-code table entirely | Commit/review all intended changes and migration, remove local-only artifacts, tag an immutable release, and deploy exactly that commit |

## 3. Detailed audit

### A. Architecture — 5/10

**Implemented well:** A modular monolith is appropriate; frontend/API/data/AI boundaries are understandable; PostgreSQL and Ollama are separable services; the queue row is intended to exist before inference.

**Confirmed risks:** The web tier owns daemon work (`agent.py:287-313`), domain state is implicit across `Ticket.status`, nullable `DecisionLog` fields, and message side effects, and the single Ollama service is both a throughput bottleneck and failure domain. Environment behavior is mixed between `python-dotenv`, Compose, dev defaults, and production conditionals.

**Fix:** Keep the monolith, but introduce a ticket-workflow service, an explicit decision/job state, a durable worker boundary, and one validated production settings profile. At 10x traffic, the present architecture fails first at Ollama/thread concurrency and queue visibility; it does not require microservices.

### B. Backend — 5/10

**Confirmed findings:**

- 🔴 **Critical:** Generic update routes plus writable workflow fields permit business-state tampering (`serializers.py:20-24`, `views.py:168`).
- 🟠 **High:** `perform_create` does not atomically create the ticket and mandatory decision (`views.py:185-192`).
- 🟠 **High:** `apply_triage` writes ticket and decision separately (`agent.py:272-283`).
- 🟠 **High:** `decide` has no lock, version, or already-decided check; last writer wins (`views.py:342-359`).
- 🟠 **High:** A staff message can set any `in_review` ticket to approved without recording a decision (`views.py:270-278`).
- 🟠 **High:** No request-level ticket creation limit, body length limit, or idempotency key exists; each create starts expensive AI work.
- 🟡 **Medium:** The three-follow-up rule is a count-then-create race and can be exceeded concurrently (`views.py:255-268`).
- 🟡 **Medium:** `TicketSerializer.get_resolution` performs a query per serialized ticket, including nested queue rows (`serializers.py:29-40`).
- 🟡 **Medium:** Retry returns raw exception text (`views.py:221-228`).

**Fix:** Use explicit command endpoints and serializers, a transaction/locking workflow service, bounded field sizes, idempotency keys for creation and decisions, optimized annotations/prefetching, and a standard safe exception envelope.

### C. Authentication — 6/10

**Implemented well:** Argon2id parameters meet a reasonable interactive baseline; refresh tokens are httpOnly/Secure in production/SameSite Strict; access tokens are memory-only; refresh rotation, blacklist, family reuse detection, inactive-user checking, and relevant tests exist.

**Confirmed findings:**

- 🟠 **High:** `min_length=8` is the only API password policy; Django's configured similarity/common/numeric validators are never called (`serializers.py:117,208`). The README claim that they apply is false.
- 🟠 **High:** Password reset does not revoke outstanding refresh families or already-issued one-hour access tokens (`serializers.py:225-234`, `settings.py:204-212`).
- 🟠 **High:** OTP/reset codes use `random.randint` and plaintext database fields; reset consumption is not locked/atomic (`models.py:182-201,225-232`).
- 🟠 **High:** Login/reset throttles use process-local cache, so limits multiply across workers and reset on restart; login has no per-account control.
- 🟡 **Medium:** Verification and resend reveal account existence/state and have no DRF throttle (`serializers.py:140-185`, `views.py:113-136`).
- 🟡 **Medium:** Registration/email delivery is synchronous and non-atomic: SMTP failure leaves a created but unusable account (`serializers.py:129-137`).
- 🔵 **Low:** Password reset endpoints are missing from `frontend/src/api.js` `PUBLIC_PATHS`, so a stale in-memory token can interfere with an otherwise public recovery flow.

**Fix:** Apply the blocker-table controls; use same-origin deployment plus explicit Origin/CSRF protection for cookie-authenticated refresh/logout; require real SMTP in production and move mail to a retryable outbox/job.

### D. Authorization — 4/10

**Implemented well:** Customer ticket querysets are owner-filtered and tested against IDOR; staff-only decision viewsets use a backend permission, not only UI routing; public registration cannot choose a role.

**Confirmed findings:**

- 🔴 **Critical:** Customers control workflow fields through PUT/PATCH.
- 🟠 **High:** Triage action lacks action-specific staff permission despite documentation saying “Staff.”
- 🟠 **High:** Message side effects provide an alternate unlogged approval transition.
- 🟡 **Medium:** Any support staff sees every customer's ticket and message. This is acceptable for a single support organization, but there is no tenant/team/assignment boundary; multi-tenancy is **not implemented**.

**Fix:** Centralize policies by action and transition; deny generic writes by default; if multi-tenancy is intended later, add tenant foreign keys and mandatory tenant filters before onboarding a second organization.

### E. Database — 5/10

**Implemented well:** ORM usage avoids injection-prone raw SQL; foreign keys are present; timestamps and choices are used; document chunks have a uniqueness constraint; migrations apply cleanly with no detected model drift.

**Confirmed findings:**

- 🟠 **High:** No uniqueness/invariant constraint enforces the assumed active decision per ticket; workflow states can contradict each other.
- 🟠 **High:** Cascading ticket/user deletion removes decision history, so the claimed audit trail is not immutable. `DecisionLog` also records no reviewer identity.
- 🟠 **High:** Ticket/decision/ingestion updates have unsafe transaction boundaries. `ingest_pdf` deletes valid chunks before all replacement embeddings succeed (`rag.py:243-262`).
- 🟡 **Medium:** Email uniqueness is application-only and case-insensitive; concurrent registrations can create duplicates and later `.get(email__iexact=...)` can raise `MultipleObjectsReturned`.
- 🟡 **Medium:** Queue/status/order fields lack workload indexes (`Ticket.created_at/status`, `DecisionLog.human_decision/created_at`, composite message ordering).
- 🟡 **Medium:** PostgreSQL behavior is not integration-tested; no pooler/connection-age policy is configured.
- 🟠 **High:** Backup, retention, PITR, and restore strategy are **not verified**.

**Fix:** Add reviewer/job state fields, check/unique constraints and indexes; use atomic replacement for chunks; add a functional unique constraint on normalized email after data cleanup; preserve or pseudonymize audit records rather than cascading them; test against PostgreSQL.

No money or ledger data is present, so financial precision/double-entry requirements are not applicable.

### F. API security — 5/10

**Positive evidence:** Django ORM parameterization, serializer choice validation, explicit CORS origins, React's escaped rendering, production Secure cookies/HTTPS redirect/HSTS/nosniff, and absence of dynamic command execution reduce SQL injection, XSS, CORS, and command-injection risk. No public URL-fetch or filesystem-path parameter was found, so SSRF/path traversal is not a confirmed public vector.

**Confirmed findings:**

- 🔴 **Critical:** Mass assignment/broken function authorization as described above.
- 🟠 **High:** No explicit field/global request limits appropriate to ticket/message/LLM input, and no ticket-creation rate control.
- 🟠 **High:** Prompt injection is unmitigated: ticket text is interpolated into instructions, and model-provided citation IDs are not checked against retrieved IDs (`agent.py:16-49,111-188`). Human review reduces but does not remove the risk.
- 🟡 **Medium:** Admin PDF uploads have no magic-byte/type/size/page limits and are synchronously parsed/embedded (`models.py:99-110`, `admin.py:23-35`).
- 🟡 **Medium:** Cookie-authenticated refresh/logout rely on SameSite rather than an explicit CSRF/origin control. This is safer than a cross-site cookie, but “no CSRF concern” is too strong.
- 🟡 **Medium:** No frontend Content Security Policy is configured; actual edge headers are **not verified** because no frontend host exists.
- 🔵 **Low:** API versioning is absent.

**Fix:** Enforce server-owned fields/action permissions, input caps and distributed rate limits; delimit user content, use structured model output, validate every category/action/citation against server-side allowlists, and keep all AI output pending human review; validate and asynchronously process PDFs; add CSP and explicit cookie-operation origin/CSRF protection.

### G. Frontend — 6/10

**Implemented well:** Tokens are not persisted to localStorage; API refresh is deduplicated within a tab and uses `navigator.locks` across supporting tabs; protected routes have role-aware loading; user/AI content is rendered as React text, not HTML; loading/error/empty states, reduced motion, focus styling, and a skip link exist; lint/build pass.

**Confirmed findings:**

- 🟠 **High:** No pagination controls for tickets or the staff queue.
- 🟠 **High:** No frontend unit/integration/E2E tests.
- 🟡 **Medium:** No error boundary; unexpected render failures can blank the application.
- 🟡 **Medium:** Polling every five seconds per open operator page increases API/query load and has no visibility/backoff behavior.
- 🟡 **Medium:** A non-supporting `navigator.locks` browser can race refresh rotation across tabs and trigger family revocation.
- 🟡 **Medium:** Google Fonts creates a third-party visitor request; privacy impact and consent are not documented.
- 🔵 **Low:** The mobile menu lacks focus trapping/background inertness.

**Fix:** Add pagination/infinite query handling first, then E2E tests for auth and all state transitions, an error boundary, polling backoff or server events, a cross-browser refresh strategy, and self-hosted fonts.

### H. Error handling — 4/10

| Failure | Current behavior | Production risk / fix |
|---|---|---|
| PostgreSQL unavailable | `/healthz/` returns 503; normal ORM endpoints fall into framework 500 handling | Split liveness/readiness, add safe standard 503 mapping and alerts; do not restart healthy processes solely because DB is down |
| Ollama unavailable | Initial triage stores `triage_error`, logs an exception, and requires manual retry | Good visibility foundation, but add durable retry/backoff/dead-letter/stale-job handling and safe public errors |
| Embedding service unavailable during search | `search_chunks` silently returns no semantic results and static KB may be used | Emit metric/log and make fallback explicit to reviewers; never silently use sample production content |
| SMTP unavailable | Registration/reset may return 500 after database state is already written | Use transactional outbox/queued mail and idempotent resend; require SMTP readiness |
| Worker/container restart | Daemon inference disappears and row looks “running” forever | Durable queue and heartbeat/lease recovery |
| Duplicate request | Duplicate tickets/messages or competing decisions can be created/applied | Idempotency keys, row locks, state versions, 409 conflicts |
| Unexpected exception | Django/DRF safe generic 500 with `DEBUG=False`, stdout log only | Add correlation ID, structured event, error tracker, and consistent response envelope |

Raw `str(exception)` is persisted and returned on retry. Replace it with an internal error code and sanitized staff message; keep detailed stack/context only in protected telemetry.

### I. Logging and observability — 2/10

The app logs timestamp, level, logger, and message to stdout and has a DB-checking health endpoint. There are no JSON logs, request/correlation IDs, error tracker, metrics, distributed traces, audit actor records, queue depth/age measures, performance monitoring, or alerts. Liveness and readiness are incorrectly combined, and readiness ignores Ollama/model/SMTP/worker status.

**3 AM answer:** **No.** An engineer might see a Python exception in container logs, but cannot reliably correlate it to a request/job/user-safe identifier, determine queue age or model saturation, or receive an alert before customers report it.

**Fix:** JSON logs with request/job IDs and redaction; Sentry-equivalent error capture; Prometheus/OpenTelemetry metrics for HTTP latency/error rate, DB pool, pending age, triage duration/failure/retry, worker concurrency, Ollama latency, and email failures; alerts with runbooks; immutable reviewer audit events.

### J. Testing — 4/10

**Executed evidence:** 16 Django tests pass. Coverage measured 58% overall. Important files are weakly protected: `agent.py` 29%, `rag.py` 22%, and `knowledge_base.py` 21%. Frontend has zero test files. Management commands named `test_*` are manual scripts, not automated tests.

**Good coverage:** queue-row visibility on AI failure, refresh cookie transport/rotation/family reuse/logout, cross-user read denial, staff queue access, unauthenticated denial, and basic password-reset behavior.

**Critical missing tests:** workflow-field mass assignment, update/delete/action permissions, registration/OTP brute force and validator enforcement, reset session revocation/concurrency, decision double-submit, transactional creation, retry races, message transitions/rate races, pagination over 10 rows, malformed/timeout model output, citation validation, RAG ingestion replacement failure, PDF limits, PostgreSQL integration, health failures, Docker smoke test, frontend auth/refresh/routes/forms, and full customer-to-staff E2E.

**Fix:** Add targeted tests before increasing raw coverage; run PostgreSQL and a deterministic fake Ollama in integration CI; enforce coverage on security/workflow modules; add Playwright/Cypress E2E plus component tests.

### K. Performance and scalability — 3/10

**Confirmed bottlenecks:** two serial LLM calls per normal ticket, one unbounded web-process thread per submission, a single Ollama service, Python full-table vector scans loading JSON embeddings (`rag.py:269-300`), N+1 resolution queries, five-second polling, missing workflow indexes, local file storage, and no cache.

- **At 10x:** Ollama queues implicitly in threads, web memory/thread count grows, old pending tickets disappear from UI, polling/N+1 queries rise, and restarts strand jobs.
- **At 100x:** web/LLM hosts exhaust CPU/memory/connections, JSON-vector scans dominate latency, local media and a single model host prevent horizontal scaling, and lack of backpressure causes cascading failure.

**Fix:** Durable bounded worker/backpressure first; pgvector with an appropriate index and server-side top-K query; remove N+1 queries; add workflow indexes and real UI pagination; cache only safe KB/query results; measure before tuning worker counts.

### L. Deployment and infrastructure — 2/10

**Implemented:** Backend Dockerfile, PostgreSQL/Ollama/backend Compose services, volumes, DB/backend health checks, Gunicorn, WhiteNoise, and GitHub Actions for test/lint/build.

**Confirmed gaps:** Compose cannot interpolate its required secret from the supplied backend env layout; frontend is not served; Ollama models are not pulled; mutable images are used; backend runs as root; no `.dockerignore`; shell-form CMD weakens signal forwarding; migrations run in every replica startup; no restart/resource/read-only policies; no reverse proxy/TLS; no deployment job/rollback; no production media strategy; no secrets manager; no graceful drain of AI jobs. `SECURE_PROXY_SSL_HEADER` is absent, so common TLS-terminating proxy deployments can redirect-loop unless configured carefully.

**Fix:** Build a non-root minimal image with clean context and exec entrypoint; run migrations once as a release job; pin images/digests; provision models; deploy the SPA and same-origin `/api` reverse proxy; configure proxy SSL awareness, TLS, resources, restarts, persistent/object storage, secrets, rollback, and smoke tests.

### M. Secrets and supply chain

- 🟢 `.env` is gitignored; no tracked private key or obvious real API token was found. The production secret fallback is rejected when `DEBUG=False`.
- 🔴 Docker context still includes the ignored `.env` and local data. Git ignore is not Docker ignore.
- 🟠 `pip-audit` found five advisories in two packages. Django's identified issue affects GeoDjango (not installed here), and the sqlparse attack paths require attacker-controlled SQL parsing (not exposed by this app), so direct reachability is low; known vulnerable pins still must be upgraded. See [PYSEC-2026-3717](https://osv.dev/vulnerability/PYSEC-2026-3717), [PYSEC-2026-3696](https://osv.dev/vulnerability/PYSEC-2026-3696), [PYSEC-2026-3697](https://osv.dev/vulnerability/PYSEC-2026-3697), [PYSEC-2026-3698](https://osv.dev/vulnerability/PYSEC-2026-3698), and [PYSEC-2026-3699](https://osv.dev/vulnerability/PYSEC-2026-3699).
- 🟡 `npm audit --omit=dev` found zero production vulnerabilities. Full audit found `nanoid` 3.3.17 through PostCSS, affected by a high-severity zero-size infinite-loop advisory; upgrade to 3.3.18+. See [GHSA-2v37-7h3g-55p8](https://github.com/advisories/GHSA-2v37-7h3g-55p8).
- 🟡 GitHub Actions use moving tags rather than commit SHAs, and CI does not audit dependencies or build/smoke-test containers.

### N. Data protection and privacy

Tickets, message bodies, usernames, and email addresses can contain personal or confidential data. Passwords are strongly hashed, but OTP/reset codes are plaintext. Encryption at rest, backup encryption, access logging, retention, export, legal deletion, breach response, and production TLS are **not verified**. Ticket deletion cascades away audit history; local DB/media can enter an image; console email can place OTPs in logs; raw AI/external errors may be persisted; Google Fonts receives visitor metadata.

**Fix:** Classify data, define retention/deletion and audit-preservation rules, encrypt managed DB/backups/storage, require TLS, redact logs, hash short-lived codes, restrict staff access by need, self-host fonts, and document restore/deletion procedures. Multi-tenant isolation is not applicable to the current single-organization model and is not implemented.

### O. Reliability and recovery — 3/10

The positive pattern is that a failed AI call leaves a visible decision row and RAG search can fall back when embedding search fails. The negative pattern is that recovery is manual and state is implicit. DB failure takes all APIs down; Ollama failure strands/requires retry; SMTP can leave partial auth state; process restart loses jobs; duplicate requests race; chunk ingestion can destroy the previous good index; health checks can cause restart cascades; backup restore is absent.

**Fix:** Durable jobs with leases/retries/dead letters, atomic workflows, idempotency, split health checks, graceful worker drain, non-destructive index replacement, backup/PITR with restore test, and failure-injection tests.

## 4. Production readiness matrix

| Category | Status | Score | Critical issues |
|---|---:|---:|---|
| Architecture | 🟡 | 5/10 | In-process background work; implicit workflow state |
| Backend | 🔴 | 5/10 | Mass assignment; races; partial transactions |
| Authentication | 🟡 | 6/10 | Validator bypass; weak OTP/reset lifecycle; session revocation |
| Authorization | 🔴 | 4/10 | Customer workflow mutation and triage access |
| Database | 🟡 | 5/10 | Missing invariants/audit actor; no restore proof |
| API Security | 🟡 | 5/10 | Resource abuse, prompt/citation trust, upload limits |
| Frontend | 🟡 | 6/10 | Queue pagination and test absence |
| Error Handling | 🔴 | 4/10 | Raw errors, partial failure, no durable recovery |
| Testing | 🔴 | 4/10 | Core AI/RAG/workflow and frontend largely untested |
| Observability | 🔴 | 2/10 | No correlation, metrics, error tracking, or alerts |
| Performance | 🔴 | 3/10 | Unbounded threads, single LLM, Python vector scan |
| Deployment | 🔴 | 2/10 | Secret/data image leak; incomplete non-starting stack |
| Reliability | 🔴 | 3/10 | Lost jobs, unsafe retries/transitions, no restore |
| Documentation | 🟡 | 6/10 | Strong overview but materially stale/incorrect claims |
| **Normalized overall** | **🔴** | **60/140 = 43/100** | **Major blockers** |

## 5. What is already good

### ✅ Production-quality foundations

- **Object-level read isolation:** `TicketViewSet.get_queryset` scopes customers at the ORM layer, and tests confirm User B cannot retrieve User A's ticket.
- **Refresh-token design:** httpOnly cookie transport, in-memory access token, rotation, blacklist, family reuse detection, and cross-tab coordination are thoughtful and materially reduce token theft/replay risk.
- **Password hashing:** Argon2id is first, with PBKDF2 retained for transparent migration.
- **Human visibility on AI failure:** Creating an empty decision before inference means model failure does not silently remove the ticket from staff visibility. This needs transaction/durable-job hardening, but the invariant is correct.
- **Safe rendering/data access defaults:** React text rendering avoids direct XSS sinks; Django ORM avoids raw user-built SQL; CORS is an allowlist rather than wildcard.
- **Basic production settings:** `DEBUG` and hosts are environment-driven; insecure production secret fallback fails closed; HTTPS redirect, HSTS, Secure cookies, and nosniff are enabled when not debugging.
- **Schema basics:** Foreign keys, timestamps, choices, migrations, and the document-chunk uniqueness constraint are sound starting points.
- **CI baseline:** Automated backend tests, frontend lint, and production build run on pushes/PRs.
- **Frontend usability/accessibility:** Useful loading/error/empty states, reduced-motion support, focus-visible styling, semantic elements, and skip navigation are present.

## 6. Prioritized fix plan

### Phase 1 — MUST FIX BEFORE PRODUCTION

| Priority | Task | Files | Change / why | Complexity | Dependencies |
|---:|---|---|---|---|---|
| P0 | Stop image secret/data leakage | `backend/Dockerfile`, new `.dockerignore` | Exclude `.env`, DB, media, caches/static; non-root build; rotate exposed secrets | S | None |
| P0 | Lock workflow authorization | `serializers.py`, `views.py`, tests | Read-only server fields; remove generic mutation; staff-only triage; prevent message approval bypass | M | Define transitions |
| P0 | Make state changes atomic/concurrency-safe | `views.py`, `agent.py`, `models.py`, migration | Transactions, row locks/versioning, 409 conflicts, reviewer identity, constraints | M-L | Workflow definition |
| P0 | Replace daemon threads | `agent.py`, deployment, new worker/task code | Durable queue, bounded concurrency, on-commit enqueue, retry/backoff/lease/dead-letter | L | Choose queue backend |
| P0 | Make deployment complete | Compose/Docker/frontend/proxy docs | Root secret contract, SPA hosting, TLS/proxy, pinned images, model pull, SMTP, volumes, release migrations, rollback | L | Worker architecture |
| P0 | Fix queue pagination | `TriageQueue.jsx`, `TicketList.jsx` | Consume `count/next/results`; pagination/infinite load; >10-row tests | M | None |
| P0 | Harden account recovery | `models.py`, `serializers.py`, `views.py`, settings, migration | Django validators, secure hashed codes, shared limits, atomic consume, session revocation, real email | L | Shared cache/queue |
| P0 | Patch dependencies | requirements/lockfiles/CI | Django 6.0.8+, sqlparse 0.6.0+, nanoid 3.3.18+; audit gate | S | Test suite |
| P0 | Approve production KB | `knowledge_base.py`, media/content process | Remove demo policies/unrelated PDF; version content; server-validate citations | M | Content owner |
| P0 | Establish recovery/monitoring minimum | infra/settings/runbooks | Backups/PITR + restore test; structured logs, IDs, error tracking, core metrics/alerts, split health | L | Deployment platform |
| P0 | Produce immutable release | Git | Commit/review migration and intended changes; clean tag; deploy exact SHA | S | All P0 code changes |

### Phase 2 — SHOULD FIX BEFORE PRODUCTION

| Priority | Task | Files | Change / why | Complexity | Dependencies |
|---:|---|---|---|---|---|
| P1 | Close high-value test gaps | backend tests, frontend tests, CI | PostgreSQL integration, auth/workflow races, RAG failure, Playwright E2E, Docker smoke | L | P0 behavior stable |
| P1 | Bound inputs/uploads | serializers/models/admin/proxy | Length/body/rate caps; PDF type/size/page validation; async ingestion | M | Worker |
| P1 | Optimize data access | serializers/querysets/models | Remove N+1; add workflow/composite indexes; measure queries | M | Migration |
| P1 | Replace JSON vector scan | `rag.py`, model/migration | pgvector top-K with vector index and dimension validation | L | PostgreSQL extension |
| P1 | Standardize errors | DRF settings/exception handler/frontend | Safe codes/messages, correlation ID, no raw external output | M | Observability |
| P1 | Define privacy lifecycle | policy + models/jobs | Retention, deletion/pseudonymization, audit preservation, encrypted storage/backups | M-L | Legal/product decision |
| P1 | Add idempotency | API/model/service | Idempotency keys for ticket create and decisions/messages as needed | M | Workflow service |
| P1 | Harden web edge | proxy/frontend/security settings | CSP, self-host fonts, explicit CSRF/origin checks, proxy SSL header | M | Hosting design |

### Phase 3 — POST-LAUNCH IMPROVEMENTS

| Priority | Task | Change / why | Complexity | Dependencies |
|---:|---|---|---|---|
| P2 | Server events/WebSocket updates | Replace polling after real metrics justify it | M-L | Stable API/worker |
| P2 | Assignment/team scoping | Add only if product becomes multi-team/multi-tenant | L | Product requirement |
| P2 | Advanced model evaluation | Golden datasets, prompt-injection tests, citation/quality metrics, model rollout gates | L | Approved content/telemetry |
| P2 | Performance tuning | Pooler/cache/autoscaling based on measured saturation, not assumption | M-L | Production metrics |
| P2 | Accessibility audit | Screen-reader/browser/device QA and mobile focus trapping | M | Stable frontend |

## 7. Verification evidence and limits

### Executed successfully

- `python manage.py check`: no issues.
- `python manage.py check --deploy`: one HSTS-preload warning only.
- `python manage.py makemigrations --check --dry-run`: no model drift in the current working tree.
- `python manage.py test -v 2`: **16/16 passed**.
- Coverage run: **58% overall**; AI/RAG modules 21–29%.
- `npm run lint`: passed.
- `npm run build`: passed; main JS bundle 463.75 kB (147.95 kB gzip).
- `npm audit --omit=dev`: zero production advisories; full audit: one high development advisory.
- `pip-audit -r requirements.txt`: five advisories across Django/sqlparse.
- `docker compose config`: failed because required `POSTGRES_PASSWORD` was not available from the documented/supplied root environment layout.
- Secret-pattern scan: no tracked private key or obvious real API token; local ignored `.env` contains secret-like assignments but values were not inspected/reproduced in this report.

### Not verified

- Live production-like PostgreSQL behavior, connection exhaustion, and migration rollback.
- Live Ollama model provisioning, load, model quality, GPU/CPU sizing, or failover.
- Real SMTP delivery/reputation/rate limits.
- A built container/image scan or deployed frontend/reverse proxy, because the supplied stack is incomplete and Compose does not configure.
- Load/soak/chaos tests, browser E2E, accessibility screen-reader testing.
- Backup restoration, disaster recovery, production TLS/headers, encryption at rest, secrets manager, or alert delivery.
- Legal authorization/accuracy of the tracked PDF and hardcoded KB content.

## 8. Final verdict

## Is this project production-ready?

**🔴 NO — Major production blockers exist**

1. **Top five fixes:** prevent Docker secret/data inclusion; close workflow authorization/mass-assignment gaps; move AI work to a durable bounded worker with atomic state transitions; complete a reproducible frontend/backend/Ollama/TLS/SMTP deployment; implement queue pagination plus backup/observability minimums.
2. **Biggest security risk:** the Docker image can embed ignored secrets and real local database/media, followed closely by client-controlled workflow fields.
3. **Biggest scalability risk:** unbounded per-ticket daemon threads feeding a single Ollama service, compounded by Python full-table vector scans.
4. **Biggest reliability risk:** process restarts silently lose in-flight triage jobs, with no durable retry or stale-job recovery.
5. **Biggest code-quality problem:** business state is an implicit, distributed state machine across view methods and nullable model fields, without one transition service, locks, or database invariants.
6. **First Staff Engineer action:** stop/restrict image publishing, add `.dockerignore`, determine whether any image containing local `.env`/DB/media was shared and rotate affected secrets; immediately follow with authorization tests and read-only workflow fields.
7. **Would I approve after blockers are fixed?** Conditionally yes, after the P0 changes pass PostgreSQL-backed integration/E2E tests, a production-like smoke/load test, dependency scans, and a successful backup restore drill. Approval cannot be given based only on code changes without those operational proofs.

**GO / NO-GO: NO-GO.** Change to GO only when every P0 blocker is resolved in a clean immutable release, the complete stack deploys from scratch with provisioned models and real email, security/workflow tests pass, known advisories are patched, monitoring alerts work, and a production backup has been restored successfully.
