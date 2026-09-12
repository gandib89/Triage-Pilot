# TriagePilot production hardening audit — 2026-09-12

## Scope and verdict

**Not ready for production approval. Keep the hand-rolled inference pipeline; rebuild its workflow/lease coordination boundary, and patch authentication and deployment in place. No agent framework is warranted.**

This is a fresh audit of the actual working tree based on commit `194631f`, including substantial pre-existing uncommitted changes. The older root `PRODUCTION_READINESS_AUDIT.md` contains a historical baseline and remediation claims; it is not verification of the current implementation. None of those earlier changes were made during this audit. This report's Phase 1 baseline was written before this session's hardening edits. Any later edits are recorded separately below.

Read: settings, all URL registrations, views, serializers, models, admin, auth helpers, agent, retrieval, jobs/worker, logging, migrations, automated tests, frontend request/auth/rendering paths, Dockerfiles, Compose, CI and runbook. Tests used an isolated disposable SQLite test database, synthetic users/tickets and mocked inference. Existing local databases, real tickets and credentials were not used.

### What the agent actually does

`TicketViewSet.perform_create` atomically creates a ticket, empty decision and durable job. A worker leases the job, calls classification, optionally embeds/searches the KB, then calls drafting. It writes a proposal and moves the ticket into review. The decision endpoint records a staff decision; `TicketSerializer.get_resolution` exposes approved/edited text to the customer.

There is **no model-selected tool dispatcher, shell execution, arbitrary network tool, refund action, or automatic outbound support reply** in the inspected runtime. Retrieval is a fixed function call. Email functions serve signup/password recovery. Thus prompt injection can corrupt classification, retrieval selection and draft content, but no code path was found allowing ticket text alone to invoke privileged tools or set `human_decision`.

## Phase 1 — Security findings

Priorities: P0 = resolve before accepting real production traffic; P1 = resolve before broad rollout; P2 = planned improvement. Evidence marked “reproduced” was exercised locally; concurrency/hosting conclusions marked “inspection” still need deployment-specific tests.

### S1 — P0: OTP and reset attempt limits do not persist (reproduced)

`views.py:140` wraps OTP validation in `transaction.atomic()`. `verify_otp` increments the counter, then `VerifyOTPSerializer.validate` raises a validation exception inside that transaction. The write rolls back. `PasswordResetConfirmSerializer.save` at `serializers.py:352` does the same for reset codes. Both API probes returned 400 while the stored failure counter remained **zero**. The existing tests only check rejection, not persistent exhaustion.

**Patch in place:** commit failed-attempt updates under row lock, then raise the API error outside that transaction; serialize code issuance/consumption on the user and test exhaustion and concurrent attempts. Retain keyed digests, cryptographic codes and expiry.

**Attack prevented:** guessing six-digit verification/reset codes without exhausting their intended attempt budget. Auth behavior change: awaiting approval.

### S2 — P0: Abuse controls can be bypassed (identity behavior reproduced; proxy inspected)

`frontend/nginx.conf:22` appends incoming `X-Forwarded-For`; DRF has no `NUM_PROXIES` configuration. Changing an attacker-supplied prefix changes `LoginRateThrottle.get_ident` even with the same source address. `_IdentityAnonThrottle` keys on **IP plus identity**, so `LoginAccountRateThrottle` is not an account-wide limiter. Public register/reset views retain JWT authentication and use `AnonRateThrottle`, which skips authenticated users: a valid customer token avoids those anonymous-only limits. OTP subclasses override the key function, so that particular skip does not apply to them.

Redis shares throttle state but does not make DRF's read/modify/write limiter atomic. Creation/retry are user-limited (10/hour and 10/minute), but there is no queue admission ceiling, global inference budget or edge limit. Public readiness endpoints can also perform dependency checks repeatedly if directly exposed. [DRF documents these identity and concurrency limitations](https://www.django-rest-framework.org/api-guide/throttling/).

**Patch in place:** establish trusted proxy identity, overwrite untrusted headers, use account-wide and IP-wide budgets including authenticated requests, then enforce queue admission and edge budgets. The proxy chain must be defined before its trust settings are changed.

**Attack prevented:** credential/code guessing, mail flooding and resource exhaustion by evading per-IP or anonymous limits. Proxy/auth/admission changes await approval.

### S3 — P0: Human approval is an API boundary, not a universal invariant (inspection)

Good: workflow fields are read-only; generic ticket updates are disabled; decision mutation is staff-only; customer querysets enforce ownership. `apply_triage` never approves. Customer resolution requires a human decision. Staff messages cannot approve an undecided proposal.

However, `admin.py:47-49` registers unrestricted model editors for tickets/decisions/messages. A principal with the relevant Django admin model permissions can fabricate or change an approved decision without the endpoint's reviewer, completion and single-use checks. There are no corresponding database invariants or immutable proposal revisions. This is privileged administrative access, **not a demonstrated customer escalation**. Database administrators remain outside an application-enforced trust boundary.

**Rebuild the transition boundary:** one explicit service for proposal completion, human review, closure and cancellation; use it from API/admin, make evidence read-only, and add invariants after checking existing data. Keep the views and Django auth.

**Attack prevented:** publishing or rewriting a decision through an alternate mutation path that bypasses review provenance. Behavior/schema/admin changes await approval.

### S4 — P0: Approval can publish stale work or reopen closed tickets (partly reproduced)

`views.py:379` checks only prior human decision, `triage_error` and nonempty proposal. A completed proposal can be requeued while its old text remains; the endpoint does not require the job to have succeeded or match a proposal revision. The frontend disables review while running, but callers can bypass that UI. A probe also approved a closed ticket successfully and changed it back to `approved`.

`apply_triage` locks ticket then decision; `decide` locks decision (and joins ticket) then ticket. This inconsistent lock order can deadlock under PostgreSQL contention (inspection, not reproduced). Human review must refer to the exact content the reviewer saw, rather than whichever proposal is current when the request wins the lock.

**Rebuild alongside S3:** revision-bound approval, uniform lock order, explicit allowed states, terminal closure and atomic cancellation.

**Attack prevented:** stale-approval/retry races and replayed review requests publishing unintended content. Awaiting approval.

### S5 — P1: Prompt injection remains possible; output contracts are permissive (inspection)

`agent.py:16,116` interpolates ticket/KB text into a single user message. Delimiters can be included in attacker text; the instruction to ignore embedded commands is guidance, not isolation. `parse_response` coerces confidence, substitutes enums and does not validate reasoning type; `parse_decision_response` accepts mistyped fields and crashes on valid non-object JSON. Syntax repair can mask malformed replies. No-KB and critical-ticket escalation rules are prompt-only. An “escalate” result can still contain draft text, and `apply_triage` discards the action type, choosing whichever text is nonempty.

Citation IDs are filtered against retrieved IDs, which is useful, but citations inside the drafted prose are unchecked and citation filtering does not prove the response is supported. Approved customer responses include KB excerpts via `citation_details`; there is no public/internal KB visibility flag. A malicious ticket can try to induce disclosure of retrieved internal content to a reviewer who may then approve it. No live-model attack success rate was measured.

**Patch inference in place:** strict bounded output schemas, separate instruction/data messages, deterministic routing policy, explicit action type and customer-safe evidence policy. Store proposal/source versions through S3 rather than inventing a second state machine. Add an adversarial evaluation set; do not claim sanitization eliminates prompt injection.

**Attack prevented:** model-output smuggling, fabricated evidence and instruction-driven unsafe drafts reaching review without validation. Policy/action schema changes await approval; validation/tests are permitted hardening.

### S6 — P1: Exception logs can contain ticket data and model output (inspection)

`parse_response` includes raw response text in a raised error; `call_ollama` interpolates external exception text. `jobs.execute_job` logs full chained exceptions and `JSONFormatter` serializes them unchanged. API error responses are generic, but backend JSON logs can contain model-echoed PII or credentials. Request IDs do not carry into the job; worker messages use IDs in text. Manual scripts and management test commands print ticket/draft content, and development console email prints codes. Production SMTP/cache startup checks are useful but can be explicitly disabled.

**Patch in place:** render exception class and stack locations without exception values, source lines or locals; keep operational messages free of content. Restrict manual diagnostics to synthetic data and control log access/retention. This does not redact an arbitrary unsafe message a future caller explicitly logs.

**Attack prevented:** ticket/model content exfiltration into broader-access exception logs. Exception-format hardening and tests may proceed now.

### S7 — P0: Supplied deployment does not establish secure HTTPS (inspection)

Django production defaults enable redirect/HSTS/secure cookies, with an allowlisted CORS policy. But Compose sets `SECURE_SSL_REDIRECT` and `COOKIE_SECURE` to false by default, publishes HTTP port 80, and enables trust of the proxy SSL header. Nginx overwrites that header with its own `$scheme`; an upstream TLS terminator forwarding HTTP would therefore be reported as HTTP. Simply following the runbook's instruction to enable redirects can create a redirect loop. The backend liveness probe also uses HTTP without a secure header and may fail when redirects are enabled. TLS termination and exact health routing are not verified.

**Patch deployment in place:** explicit local/production configurations, tested trusted HTTPS edge, secure cookies, host/origin checks and private health probes. Preserve private Redis/Ollama/backend connectivity. No runtime endpoint lets the model choose `OLLAMA_HOST`; it is operator-controlled, so no model SSRF path was found.

**Attack prevented:** interception of credentials/tokens and spoofed transport trust. Deployment behavior changes await approval.

### S8 — P1: Session and account integrity have concurrency gaps (inspection)

Refresh rotation validates/blacklists/creates descendants without a transaction locking the original session. Concurrent uses can both pass the blacklist check and obtain successors. Browser Web Locks serialize cooperating tabs, not attacker requests. Family revocation is sequential and can race new descendants. Password reset issuance does not lock the user as consumption does; email uniqueness is serializer-only, so concurrent registrations can share an email and recovery chooses the first user. Account existence can be disclosed by signup responses and reset mail timing/errors. Origin checks allow missing Origin; no complete CSRF exploit was demonstrated, and Strict cookies plus CORS are meaningful protections.

**Patch auth in place:** atomic rotation/replay handling and code issuance, enforce normalized email uniqueness after data cleanup, test browser cookie/origin behavior and account revocation. No replacement identity platform is justified.

**Attack prevented:** refresh replay races and ambiguous recovery ownership. Auth/schema changes await approval.

### S9 — P1: Known dependency vulnerabilities (fresh scans)

`pip-audit -r requirements.txt` found **five advisories in two packages**:

| Pin | Advisories | Proposed patched version | Reachability |
|---|---|---|---|
| DRF 3.17.1 | PYSEC-2026-3827 / GHSA-2m8g-3cmr-wg3w; PYSEC-2026-3828 / GHSA-g47c-3xmw-q6m2 | 3.17.2 | JSON/form request-size bypass is relevant to API parsing; AdminRenderer disclosure path is not configured in this application |
| pypdf 6.15.0 | PYSEC-2026-3910, 3911, 3913 (GHSA-23w6-3w8w-8484, GHSA-763m-79hh-57f2, GHSA-jp53-mhqp-8xcg) | 6.16.1 | XForm text extraction is used by ingestion; outline/writing paths were not found in application code |

The existing `DATA_UPLOAD_MAX_MEMORY_SIZE` is not sufficient for affected DRF parsing. Nginx's default body ceiling mitigates the supplied edge, but direct backend traffic needs protection too. [DRF body-size advisory](https://github.com/encode/django-rest-framework/security/advisories/GHSA-2m8g-3cmr-wg3w), [DRF AdminRenderer advisory](https://github.com/encode/django-rest-framework/security/advisories/GHSA-g47c-3xmw-q6m2), [pypdf extraction advisory](https://github.com/py-pdf/pypdf/security/advisories/GHSA-763m-79hh-57f2).

`npm audit --json` found **two moderate affected package entries, one advisory**, Vitest and `@vitest/mocker` 4.1.10: [GHSA-82fw-gwwq-j7x9](https://github.com/advisories/GHSA-82fw-gwwq-j7x9), fixed in 4.1.11. No production frontend dependency advisory was reported. CI's `--audit-level=high` permits this moderate finding.

**Patch dependencies in place:** targeted upgrades and fresh scans/tests. Dev-only Vitest may proceed now; runtime Python upgrades are included in the approval plan because parser behavior changes. Do not use broad `audit fix --force`.

**Attack prevented:** known request/PDF resource-exhaustion paths and test-server arbitrary file reads.

### S10 — P1: Input/upload and privacy boundaries need completion (inspection)

Ticket subject/body and messages have useful field bounds; ORM use avoids user-built SQL. React renders customer and model content as text; no `dangerouslySetInnerHTML`, arbitrary script evaluation or raw HTML ticket sink was found. Keeping text escaped is preferable to destructively stripping markup from tickets.

Edited decisions and several auth strings lack explicit application limits. Throttles assume `request.data` is an object, so a JSON array can cause an AttributeError before serializer validation. PDF checks enforce size/signature in admin validation, not parser CPU/memory/page limits; model `save()` does not automatically run those validators. PDF ingestion runs synchronously inside admin requests. A compressed hostile document can exhaust resources despite a small upload.

**Patch validation in place; rebuild ingestion execution only if large/untrusted PDFs are required:** bound fields and JSON shape, explicit edge upload budgets, isolated bounded parsing jobs, page/chunk ceilings. Define which KB excerpts customers may receive and set ticket/log/media retention.

**Attack prevented:** malformed-request errors, storage/parser exhaustion and accidental internal-document disclosure. Validation is permitted; ingestion architecture/privacy policy await approval.

### S11 — Secrets status (inspection; historical exposure unverified)

Settings externalize DB/SMTP/LLM endpoint configuration. The hardcoded development Django key is rejected in production by prefix check. Empty/short/arbitrary placeholder production keys are not rejected. Local `backend/.env` and SQLite are ignored; only `backend/.env.example` is tracked among env files. Both Docker contexts exclude env/data files. No actual local secret values were printed or sent to external services. No Ollama authentication is configured; network privacy is its boundary.

The latest commit title claims previously leaked secrets/DB were untracked, but that title alone does not prove exposure or rotation; available `.env` path history did not substantiate it. Historical images, remote clones, backup contents and rotations were not inspected. Treat prior exposure as unresolved evidence, not as a verified leak or a clean bill of health.

**Patch in place:** reject empty/short/known placeholder production keys; verify earlier exposure and rotate affected credentials if confirmed; use deployment-managed secrets and encrypted backups.

**Attack prevented:** signing-token forgery with weak configuration and continued use of exposed credentials. Validation may proceed; external rotation requires concrete deployment access.

## Endpoint authorization inventory

| Surface | Authentication/authorization | Abuse controls / caveats |
|---|---|---|
| POST `/api/token/` | Public credentials; unverified profiles rejected | Login IP + IP/username throttles; S1/S2/S8 |
| POST `/api/token/refresh/` | Public view, signed refresh cookie required | Rotation, blacklist/family, origin allowlist, throttle; S8 |
| POST `/api/logout/` | Public; acts on supplied signed cookie | Origin check; no explicit throttle; existing access JWT lasts up to 15 minutes |
| POST register, verify-otp, resend-otp, password-reset, password-reset/confirm | Intentionally public recovery/signup | Hashed codes/expiry/password validators; S1/S2/S8 |
| GET list/detail tickets | JWT; customer owns ticket, staff/admin sees all nondeleted tickets | Paginated list; no general read throttle |
| POST tickets | JWT; server assigns owner and creates queued job | Ticket-create throttle; clients cannot assign workflow fields |
| DELETE ticket | Same object scope, only closed tickets | Soft deletion; staff can delete any closed ticket, customers their own |
| POST ticket triage | Staff/admin role from DB profile | Retry throttle; S4 and queue issues |
| GET/POST ticket messages | Same object scope | POST throttle and customer consecutive-message cap; GET unpaginated; closed/deleted recheck gaps |
| POST ticket close | Authenticated owner only, including staff only if owner | Locked close and job cancellation; later decide can undo closure |
| GET list/detail decisions | Staff/admin role | Read-only viewset; no customer access |
| POST decision decide | Staff/admin role | Reviewer stored; single-use check; S3/S4 |
| PUT/PATCH tickets and generic decision writes | Not exposed | Method restrictions/read-only viewset |
| Router root, HEAD/OPTIONS | DRF defaults/view permissions | No extra mutation route found |
| `/admin/` | Django session, is_staff and model permissions; CSRF | Separate from profile support role; model edits bypass workflow |
| `/livez/`, `/readyz/`, `/healthz/` | Public Django views, not DRF | Health/readiness; keep dependency probes private |
| Media/static | Media served by Django only in DEBUG; static public | Production original-document download/storage not implemented |

Single-organization model: staff can read all customers' tickets. No tenant/team partition exists; do not deploy as a multi-tenant service without a separate authorization design.

## Architecture, quality and production readiness

### A1 — P0: Queue ownership is not enforced; terminal leases can strand jobs

`jobs.py:46` recovers expired running jobs only while attempts are below max. A crashed final attempt remains `running` forever (**reproduced**). `execute_job(job_id)` does not verify running state, worker ID or lease generation before executing or committing. A stale worker can overwrite a later owner's result/state; an exception handler can requeue a concurrently cancelled job. No heartbeat extends a legitimately long run. HTTP timeouts are useful but are not an end-to-end deadline for streaming/slow-progress I/O, retrieval and inference combined.

**Rebuild this piece with S3/S4:** keep the small database-backed queue but introduce claim tokens/fencing, conditional writes, expired-final-attempt failure, coherent lock ordering, terminal cancellation and bounded run deadlines. This is a focused coordination redesign, not a framework migration. A managed queue becomes reasonable only if operational scale demands it. Attack prevented: stale/duplicate executions corrupting proposals or bypassing cancellation.

### A2 — P1: Failure modes are visible but not reliably classified

LLM errors retry with backoff (normally 10s then 20s, three attempts). An empty decision exists before inference, which preserves staff visibility. But permanent malformed-output failures and transient outages are treated alike. JSON decoding of the second response can produce an apparently successful escalation; embedding failure silently becomes “no matches.” Final API text can still promise automatic retries after attempts are exhausted. Model confidence/action/version/duration are not persisted as structured evidence.

**Patch in place:** typed failure outcomes, bounded transient retries, distinct retrieval-unavailable state, truthful terminal messages and minimal timing/model metadata. Routing semantics require approval.

### A3 — P1: Observability exists only in part

JSON logs, request IDs, job IDs in messages, liveness and model/DB readiness exist. There are no implemented latency/failure/queue-age metrics, durable worker heartbeat, alert integration or error tracker. Readiness does not check Redis/worker; public frontend health paths do not proxy backend readiness. Runbook alert instructions are not deployed collectors. Failed request logging after middleware resets its context can lose correlation; jobs do not inherit request IDs.

**Patch in place:** structured start/finish/failure events and timings, queue-age/failure metrics and heartbeat, redacted error tracking, a verified alert and synthetic ticket check. External monitoring setup awaits deployment details.

### A4 — P1: Deployment is partly reproducible, operational guarantees are unproven

Positive: digest-pinned base/service images, non-root application containers, `npm ci`, one-shot migrations, Compose DB/Redis/Ollama/model initialization/worker/frontend, CI tests/audits/container builds. Gaps: no persistent backend media volume; original uploaded PDFs disappear on container replacement while chunks remain in DB. Models use mutable `latest` tags, Python transitive dependencies are not fully locked/hashes enforced, CI action refs are moving tags and Node differs between CI (20) and build image (22). Worker shutdown grace (70s) is shorter than two chat calls plus embedding timeouts. No resources/admission budgets, deployed rollback automation, image vulnerability scan or backup-restore proof. Existing uncommitted files cannot be reproduced by checking out HEAD.

**Patch in place:** persistent private media, release/model locks, aligned CI/build runtimes, smoke test including HTTPS and graceful job recovery, resource ceilings, immutable release and restore drill. Schema/hosting changes await approval.

### A5 — P1/P2: Scalability needs measurement and targeted changes

One worker serializes jobs; more workers multiply pressure on one Ollama host. API submission is fast but queue length is unbounded. Retrieval loads filtered JSON vectors into Python and sorts all matches. Message GET is unpaginated; repeated follow-ups grow response size. Ticket serializers query owner/citation data without complete preloading. Admin ingestion monopolizes a web worker and performs external embedding inside its request transaction.

**Patch** admission limits, pagination and query loading first. **Rebuild retrieval storage/query only at measured scale:** pgvector top-K/index with a migrated embedding column and explicit model version. Do not prematurely replace the whole RAG layer. Move ingestion off web workers before processing sizable untrusted corpora.

### A6 — P1: Tests cover happy paths more than boundaries

35 backend tests passed; frontend has three state-helper tests. No current numeric coverage claim is made: the old report's coverage figures are stale. Backend tests use mocks and `TestCase`, not real simultaneous transactions. CI uses PostgreSQL but does not exercise contention. Missing: persisted attempt exhaustion, simultaneous refresh/reset/review, stale worker fencing, closure/retry races, strict malformed output, adversarial model/KB fixtures, no-evidence policy, timeout distinctions, health dependencies, PDF resource ceilings and browser customer-to-reviewer E2E.

**Patch tests in place:** prioritize security invariants and PostgreSQL `TransactionTestCase` concurrency tests, then a fake-Ollama HTTP integration suite and a browser review flow. Keep prompt-quality evaluation separate from deterministic authorization proofs.

### A7 — P2: Organization and debt

Agent functions are small and understandable; extraction/chunking/search are separated. The structural tangle is state spread across views/jobs/agent/models, not inference orchestration. `permissions.py` duplicates the active support permission, RAG docstrings still claim SQLite despite PostgreSQL defaults, old audit claims conflict, and manual `test_*` commands are not automated regression coverage. Action type is erased in persistence; source details are reconstructed from mutable KB rows so reingestion can break historical citations.

**Patch** stale docs/unused helpers and separate test modules as they grow. **Rebuild** only transition ownership and versioned review evidence as above.

## Verification record — Phase 1

- Existing backend suite: **35/35 passed**, isolated SQLite, dotenv disabled, synthetic settings.
- Five synthetic audit probes confirmed: signup counter rollback; reset counter rollback; closed-ticket approval; final-attempt stale lease stuck running; spoofed forwarding prefix changes throttle identity. Probe assertions checked the observed defect, not desired secure behavior.
- `makemigrations --check --dry-run`: no drift.
- Frontend: **3/3 tests passed**, lint passed, production build passed.
- Fresh dependency scans: Python five advisories/two packages; npm one advisory/two moderate dev package entries.
- Docker daemon available; only unrelated containers were running. They were not used or modified. No current production stack, PostgreSQL concurrency run, live Ollama/SMTP test, browser E2E, container build/scan, TLS probe, soak test or restore drill was performed.
- Current source/ignore rules checked; full historical secret/image forensic review and actual credential rotation status remain unverified.

## Phase 2 — Recommendation and approval plan

Effort estimates are engineering days including focused tests, not delivery guarantees.

| Order | Decision / scope | Why and trade-off | Effort | Authorization |
|---|---|---|---|---|
| 1 | Patch exception-log privacy; add regression tests; patch dev-only Vitest | Low runtime risk; loses unsafe exception text while retaining failure class/stack locations | 0.5–1 | Permitted now |
| 2 | Patch recovery, refresh concurrency, abuse limits and runtime dependency pins (S1/S2/S8/S9) | Closes likely account/availability attacks; changes lockout and parser behavior, may need email-data cleanup | 2–4 | Awaiting go-ahead |
| 3 | Rebuild workflow/lease coordination and versioned evidence (S3/S4/A1) | One review invariant across API/admin/worker; schema migration and concurrency tests carry most risk | 3–5 | Awaiting go-ahead |
| 4 | Patch inference contracts and deterministic policy (S5/A2); keep fixed pipeline | Preserves visibility; stricter failures/escalation may increase human workload | 1–2 | Awaiting go-ahead for policy/schema |
| 5 | Patch HTTPS/proxy/media/releases/metrics and bounded ingestion (S7/S10/A3/A4) | Makes deployment testable; requires actual hosting topology and operational verification | 2–4 plus deployment | Awaiting go-ahead |
| 6 | Patch query/pagination/debt; rebuild vector search only if measurements justify it (A5–A7) | Avoids speculative infrastructure while addressing real load bottlenecks | 1–3; vector migration extra | Later, after capacity evidence |

Approval requested is for rows 2–5, including focused workflow/evidence migrations and admin restrictions. It is **not** permission to replace the entire application or introduce a heavyweight agent framework. This pause is required by the user's instruction to wait before auth, schema or other behavior changes, not by an external skill or automatic approval block.

Release acceptance: security regression suite plus PostgreSQL contention tests; fresh advisories resolved or explicitly assessed; synthetic end-to-end review with unavailable/malicious model output; worker crash/recovery/cancellation proof; real HTTPS/cookie/header probe; media persistence and backup restore; observable queue age/failures with delivered alerts. No production approval based solely on passing unit tests.

## Permitted hardening execution record

Only the following changes were made after recording Phase 1:

1. `backend/tickets/logging.py`: exception output contains type and stack locations, excluding exception values/chains, source lines and locals. **Attack prevented:** model/provider errors copying sensitive ticket or credential text into exception logs. Operational log messages remain the caller's responsibility; manual diagnostics are not sanitized by this change. The JSON `exception` field is now an object rather than a string, so any external collector expecting the old schema must adapt.
2. `backend/tickets/test_security_hardening.py`: three regression tests cover chained-exception privacy, request correlation, and a mocked malicious model attempting to approve/publish its own draft. **Attack guarded against:** loss of the server-enforced human-review boundary despite attacker-controlled output. This is a deterministic code-boundary test, not a live-model injection benchmark.
3. `frontend/package.json` and lockfile: pinned dev-only Vitest to 4.1.11 with its related dependency updates. **Attack prevented:** the known Vitest mock-server file-read vulnerability. Installed with lifecycle scripts disabled; production frontend bundle hashes remained identical.

Post-hardening verification: **38/38 backend tests passed** on isolated SQLite; **3/3 frontend tests passed**; lint and build passed; fresh full npm audit reports **zero vulnerabilities**. Python pins were not changed, so their **five advisories remain open**. `check --deploy` with synthetic production settings reported only HSTS-preload warning W021; SMTP/shared-cache requirements were explicitly disabled for that static check, so it proves neither dependency availability nor the real production configuration. HSTS preload enrollment is not required to resolve this audit.

A current tracked-file high-confidence secret-pattern scan found no matches; this does not cover arbitrary passwords, full Git history or previously published images. No auth, workflow, schema, model-policy or deployment settings were changed. Existing uncommitted work was preserved. Rows 2–5 of the approval plan remain pending the user's go-ahead.
