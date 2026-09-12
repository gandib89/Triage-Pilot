# TriagePilot Production Runbook

This runbook defines the minimum release, recovery, and incident procedures.
It does not replace provider-level TLS, encrypted storage, monitoring, or
backup configuration.

## Release prerequisites

- Deploy an immutable reviewed commit; never deploy a developer working tree.
- Copy `.env.example` to the deployment secret store and replace every
  `change-me` value. Keep the resulting values out of Git and image layers.
- Set the public HTTPS host in `ALLOWED_HOSTS`, `CORS_ALLOWED_ORIGINS`, and
  `CSRF_TRUSTED_ORIGINS`; set `SECURE_SSL_REDIRECT=true` and
  `COOKIE_SECURE=true` behind the TLS proxy.
- Use private, encrypted PostgreSQL and object/block storage. Restrict database,
  Redis, Ollama, and backend ports to the private network.
- Upload only content approved by its policy owner. Static demo KB content is
  disabled by default outside development.
- Configure external uptime/error/metric collection before accepting traffic.

## Deploy

1. Build and scan both application images from the reviewed commit.
2. Start PostgreSQL, Redis, and Ollama. Provision both models and wait for their
   health checks.
3. Run `python manage.py migrate --noinput` once as a release job.
4. Start one worker, the backend replicas, and the frontend proxy.
5. Verify `/livez/` on each backend and `/readyz/` through the private network.
6. Create a synthetic customer ticket, wait for durable triage to complete,
   approve it as a test staff user, and verify customer visibility.
7. Check logs for a shared `request_id`, then enable public traffic gradually.

The bundled Compose stack is a reproducible single-host baseline, not a
multi-host high-availability platform. TLS should terminate at a managed load
balancer or an explicitly configured HTTPS edge in front of it.

## Rollback

1. Stop public traffic and workers before rolling application code back.
2. Roll back to the last known-good image digest. Do not reverse a migration
   unless its migration file explicitly supports reversal and was tested.
3. If the schema is forward-compatible, keep it and roll back application
   images only. Otherwise restore the pre-release database snapshot.
4. Re-run the synthetic ticket workflow before restoring traffic.

## Backups and restore drills

- Enable provider-managed encrypted PostgreSQL backups with point-in-time
  recovery. Target at least daily full backups and continuous WAL retention;
  choose retention from the product's privacy policy.
- Back up the knowledge-document store separately. Redis and generated
  embeddings are rebuildable; PostgreSQL ticket/decision/message data is not.
- Take a named pre-release snapshot before every schema change.
- Once per quarter, restore into an isolated network, run migrations and
  `python manage.py check`, compare record counts, and complete the synthetic
  customer-to-staff workflow. Record restore duration and recovered timestamp.
- Never mark backup readiness complete until a restore drill has succeeded.

## Monitoring and alerts

Collect JSON application logs and metrics without ticket bodies, passwords,
tokens, OTPs, or reset codes. Alert on:

- backend readiness failure for 5 minutes;
- HTTP 5xx rate above 2% for 5 minutes;
- oldest queued triage job above 10 minutes or failed jobs above zero;
- no worker heartbeat/job claim while the queue is non-empty;
- Ollama error rate or latency saturation;
- PostgreSQL storage, connections, replication lag, and backup failure;
- SMTP delivery failures and abnormal auth-throttle volume.

Every alert must link to this runbook and identify the deployment commit/image.

## Incident triage

1. Use the response `X-Request-ID` to locate the matching JSON log event.
2. Check `/livez/` before restarting a process; check `/readyz/` to identify a
   database or model dependency outage.
3. For Ollama outages, leave jobs queued. The worker retries with backoff and
   recovers expired leases; do not repeatedly use the manual retry action.
4. For a suspected refresh-token replay, existing code revokes that login
   family. For credential compromise, reset the password to revoke all sessions.
5. Preserve logs and snapshots for security incidents, rotate affected secrets,
   and follow the organization's breach-notification policy.

## Capacity and maintenance

- Increase worker replicas only after measuring Ollama capacity. One worker
  processes one job at a time and provides explicit backpressure.
- Watch queue age, not only queue length. Scale the model host before web
  replicas when triage latency rises.
- JSON-vector search remains a medium-term scaling limit. Move to pgvector and
  a server-side top-K index before the chunk table grows substantially.
- Patch dependencies monthly and immediately for reachable critical issues.
