# Production-readiness review

Review date: 2026-09-07. Scope: the repository MVP through migration
`0013_production_readiness`; this is an engineering review, not a compliance certification or a
security guarantee.

## Recommendation

**NO-GO as currently configured for a limited pilot involving real customer data.** A limited,
invite-only pilot can move to **conditional GO** after every item marked `YES` in the launch-blocker
column is closed and revalidated. Keep autonomous messaging, receipt intake, and production
publishing disabled until their conditional blockers are closed. Unrestricted production was not
assessed and is not recommended.

The strongest implemented controls are fail-closed commercial/publishing workflows, application-
level tenant scoping, PostgreSQL inventory serialization, strict AI schemas and tools, private
receipt objects, session revocation checks, webhook authentication, and disabled-by-default
automation/publication. The main launch gaps are operational: no tested backup/restore path, no
real PostgreSQL integration or migration rehearsal in this environment, no backend/container
vulnerability scan, no receipt malware control, no production ingress/TLS deployment, and no
exported metrics/alerts/error reporting.

## Confirmed findings and remediation register

`Tested` means exercised by an automated check in this review. `Inspected` means supported by code
or configuration inspection but not by a live dependency or deployment exercise.

| ID | Severity | Status / evidence | Affected files | Remediation | Owner | Launch blocker |
|---|---|---|---|---|---|---|
| PR-01 | High | Open; inspected. Named volumes exist, but there is no backup job, retention policy, encrypted off-site copy, restore script, RPO/RTO, or completed restore drill. | `compose.yaml`, operations docs | Define RPO/RTO; automate encrypted PostgreSQL and object-store backups; restore into an isolated environment; record row/object reconciliation evidence. | Platform/DBA | YES |
| PR-02 | High | Open; inspected. Receipt objects are private, size/signature checked, and SSE requested, but uploads are immediately reviewable without malware scanning or quarantine. | `receipt_storage.py`, `orders/service.py` | Add quarantine state, malware scanner, clean-only promotion, scanner-failure policy, and retention/deletion workflow. Until then disable receipt upload for real files. | Security + backend | YES when receipt intake is enabled |
| PR-03 | High | Open; inspected. Compose binds UI/API/webhook only to loopback but contains no production TLS ingress, trusted-host policy, webhook source controls, request-rate controls, or edge body limits. | `compose.yaml`, deployment environment | Deploy behind an authenticated TLS edge/WAF or private access gateway; restrict hosts and webhook route; set edge request/rate limits; test forwarded-client-IP trust. | Platform | YES |
| PR-04 | High | Open; inspected. Readiness exists and audit rows are durable, but metrics are process-local and no exporter, traces, error reporter, dashboards, alerts, or paging tests are wired. | `autonomy_metrics.py`, `readiness.py`, worker/API entry points | Export bounded metrics; add queue age/depth, dead-letter, outbox age, auth failure, webhook rejection, booking conflict, receipt scan, and send/publication ambiguity alerts; test alert delivery. | SRE/backend | YES for autonomous messaging; recommended for human-only pilot |
| PR-05 | High | Open; tested only for npm. `npm audit --json` reported zero vulnerabilities across 414 dependencies. Backend dependencies use ranges and have no reproducible lock; `pip-audit` and Bandit are unavailable. Container images use version tags rather than verified digests and no image scan ran. | `backend/pyproject.toml`, Dockerfiles, `frontend/package-lock.json`, `compose.yaml` | Produce a reviewed backend lock/SBOM, run vulnerability and static scans in CI, pin base images by digest with an update process, and fail builds on agreed severities. | Security/platform | YES |
| PR-06 | High | Open in this environment. 168 unit tests pass, but 18 PostgreSQL integration tests skip because `TEST_DATABASE_URL` is unset. Docker is unavailable, so live empty-database upgrade, rollback/forward, concurrency, and Compose smoke tests did not run. Offline upgrade/downgrade SQL generation passes. | `backend/tests/integration`, migrations, `compose.yaml` | Run all integration tests on PostgreSQL 16, rehearse `base -> head`, `head -> 0012 -> head`, and perform the documented smoke flow in CI/staging. | Backend/release | YES |
| PR-07 | High | Intentional open boundary; inspected/tested fail-closed behavior. Production publishing has no network adapter. The default sandbox is network-free and the production placeholder returns a permanent failure. | `infrastructure/publishing.py`, `worker/app.py` | Keep the flag false. A separately approved adapter/security analysis and reconciliation contract are required before piloting production publication. | Product/security/backend | YES only for publication pilot |
| PR-08 | Medium | Open; inspected. Tenant filters and composite tenant FKs are pervasive, but all processes share one database credential and PostgreSQL row-level security is absent. A compromised application process can cross tenant boundaries at SQL level. | persistence modules, migrations, `compose.yaml` | Threat-model database compromise; consider least-privilege process roles and RLS with transaction-scoped tenant context. Treat as a documented redesign, not an ad-hoc patch. | Security/DBA | No for tightly controlled pilot |
| PR-09 | Medium | Open; inspected. Audit events cover authentication, permissioned mutations, sensitive receipt reads, AI decisions/sends, and publication transitions. The table is not database-immutable and there is no retention/export/integrity policy. | `audit/persistence.py`, domain persistence modules | Add append-only DB permissions or tamper-evident export, retention/legal policy, clock monitoring, and alerting for audit pipeline failure. | Security/DBA | No, with restricted DB access |
| PR-10 | Medium | Open; inspected. Commercial notification-outbox rows are committed atomically, but no dispatcher/consumer or age/failure monitor exists. Publishing has a dispatcher, retry states, reconciliation, and dead-letter query. | `orders/persistence.py`, `publishing/*`, worker | Either implement the commercial notification dispatcher with idempotent consumers and monitoring or explicitly disable downstream expectations for the pilot. | Backend | No if no downstream notification relies on it |
| PR-11 | Medium | Open; inspected. Invalid Celery payloads and repeated broker-enqueue failures rely on Celery logs/backend; there is no unified poison-message store or operator replay workflow. Domain retry exhaustion is durable for AI responses and publications. | `worker/app.py`, queue persistence | Validate task envelopes before UUID conversion, record poison deliveries, expose queue/outbox age and replay controls, and document RabbitMQ DLX policy. | Backend/SRE | No for supervised low-volume pilot |
| PR-12 | Medium | Open; inspected. Secrets are represented as `SecretStr`, Telegram tokens are secret references, logs omit exception messages, and a pattern scan found only synthetic test URLs. Compose still injects infrastructure secrets as environment variables. | config/secrets/logging, `compose.yaml` | Use an orchestrator secret store or mounted secret files, define rotation and access policies, and test redaction against real client-library failure shapes. | Platform/security | No for isolated pilot with restricted host access |
| PR-13 | Medium | Open; inspected. Backend and frontend run as non-root users, but containers are not read-only, capabilities are not dropped, images are not digest-pinned, and seccomp/resource limits are not specified. | Dockerfiles, `compose.yaml` | Add read-only filesystems and explicit writable mounts where feasible, drop capabilities, enable no-new-privileges, set resource limits, and scan/sign images. | Platform | No after PR-05 scan and isolated deployment |
| PR-14 | Medium | Open; inspected. A failed receipt DB attach can leave a private orphan object; repeated conflicting idempotency requests can increase orphan count. | `orders/service.py`, object storage | Add staged-object lifecycle expiry and a reconciler that removes unreferenced objects after a safety window. | Backend/storage | No; monitor bucket and limit upload access |
| PR-15 | Medium | Open; inspected. There is no administrator workflow to revoke all sessions for a user or rotate session HMAC keys with overlap. Individual logout, expiry, user disable, organization disable, and revoked-session checks work. | identity service/persistence | Add authorized bulk session revocation and a documented key-rotation/session-invalidation procedure. | Identity/backend | No for small invite-only pilot |
| PR-16 | Low | Open; inspected. CSP and HSTS are not defined because TLS/nonce behavior belongs at the missing production edge. Baseline anti-framing, MIME-sniffing, referrer, permissions, and no-store API headers are now present. | `http_app.py`, `frontend/next.config.ts` | Define and test CSP with Next.js nonce/static requirements and set HSTS only at the HTTPS edge. | Frontend/platform | No; part of PR-03 |

## Defects fixed during this review

| Fix | Risk removed | Regression evidence |
|---|---|---|
| Bounded streaming reads for webhook and receipt bodies | Chunked/no-`Content-Length` requests can no longer force complete application buffering before the configured limit is enforced. | `test_bounded_body_rejects_chunked_payload_before_full_buffering`; existing receipt signature/size tests |
| Webhook replay collision detection | Reusing an account/update ID with different bytes now returns `TELEGRAM_WEBHOOK_REPLAY_CONFLICT` instead of silently accepting the conflicting replay. | `test_reused_update_id_with_different_payload_is_rejected` (PostgreSQL integration test; not executed here) |
| Interrupted-send reconciliation | Stale autonomous `SENDING` responses fail closed to human control; stale manual `PENDING` attempts become `UNKNOWN`. Neither path is automatically resent, and both are audited. | `test_stuck_send_recovery_is_committed`; `test_interrupted_send_is_failed_closed_and_handed_to_human` covers both records (integration test present but not executable here) |
| Production transport validation | Production settings now require certificate-verifying PostgreSQL TLS, AMQPS, Redis TLS, HTTPS object storage/Telegram, and secure cookies. | production configuration tests |
| HTTP surface hardening | Production OpenAPI/docs are disabled; API responses and dashboard pages receive baseline anti-framing/sniffing/referrer headers. | health/security-header tests and successful Next.js production build |

## Control-area assessment

- **Tenant isolation/object authorization — inspected and partly tested:** request schemas do not
  accept tenant IDs; services derive organization scope from the session; public object lookups are
  tenant-filtered and consequential mutations re-check RBAC. Child tables without
  `organization_id` are linked through enforced parents. Cross-tenant integration coverage exists,
  but live PostgreSQL execution remains part of PR-06. Database-compromise isolation is PR-08.
- **Authentication/session revocation — tested:** Argon2id is configured with 64 MiB memory and
  time cost 3; opaque session/CSRF values are HMAC-digested at rest; cookies are HTTP-only where
  appropriate and `SameSite=Strict`; revoked, expired, disabled-user, and disabled-organization
  state is checked on each request. Gaps are recorded in PR-15.
- **Webhook authenticity/replay — inspected and partly tested:** per-account secret digests are
  constant-time checked before JSON parsing, body size is bounded, account/update IDs are unique,
  and conflicting replay payloads are rejected. Live collision coverage awaits PR-06.
- **Secrets/log leakage — inspected/tested:** settings hide secret values; token references rather
  than Telegram credentials are stored; structured logs redact sensitive field names and record
  only exception types. Pattern scan found no production-looking credential, only synthetic test
  connection strings. Operational secret delivery remains PR-12.
- **Prompt injection/tool authorization — tested:** provider output and context use strict schemas,
  source sections remain distinct, sensitive keys/value patterns are rejected, tool names are a
  closed enum, workflow/tenant/session scope is checked, and application services re-check RBAC.
  No AI publishing or approval tool exists. Prompt-injection and forbidden-claim evals pass.
- **Receipt security — tested/inspected:** bounded streaming, signature/declaration matching,
  private ACL, SSE request, tenant-derived object keys, short signed access, and audited material
  reads are present. Malware/quarantine and orphan cleanup remain PR-02/PR-14.
- **SQL/concurrency — inspected with tests present:** money uses integers; catalog terms are
  versioned; inventory uses PostgreSQL locks/advisory locks and a single slot-claim PK; publication
  readiness locks authoritative rows. Concurrency tests exist but were not executable here.
- **Idempotency/outbox — tested/inspected:** webhook events, replies, holds/reservations, commercial
  commands, workflows, and publications have stable constraints or advisory locking. Publishing
  state and outbox commit together and duplicate consumption is tested. PR-10 covers the dormant
  commercial notification outbox.
- **Retries/poison/dead letters — tested/inspected:** capped backoff and terminal failure records
  exist; ambiguous send/publication outcomes are never blindly retried; interrupted sends now fail
  closed. PR-11 covers broker-level poison visibility and replay operations.
- **Audit completeness — inspected:** material receipt reads and consequential mutations are
  audited with safe identifiers/reasons. PR-09 covers immutability, retention, and export.
- **Backup/migrations — partially tested:** offline upgrade/downgrade generation succeeds. No backup
  system or live restore/migration drill exists; PR-01 and PR-06 block launch.
- **Observability/runbooks/kill switches — inspected:** safe JSON logs, correlation IDs, dependency
  readiness, automation kill switches, publication default-off, and an autonomy disable runbook
  exist. Exported telemetry and alerts remain PR-04.
- **Dependencies/containers — partially tested:** npm audit, lint, typecheck, tests, and production
  build pass. Backend and image scans did not run; hardening gaps are PR-05/PR-13.

## Exact validation evidence

Commands were run from the indicated directory on 2026-09-07.

| Directory | Command | Result |
|---|---|---|
| `backend` | `python -m ruff format --check src tests migrations` | Passed; 163 files already formatted |
| `backend` | `python -m ruff check src tests migrations` | Passed |
| `backend` | `python -m mypy src/ad_ops` | Passed; 102 source files |
| `backend` | `python -m pytest tests/unit -q` | Passed; 168 tests |
| `backend` | `python -m pytest -q` | Passed; 168 tests, 18 skipped because `TEST_DATABASE_URL` is not configured |
| `backend` | `python -m alembic upgrade head --sql` | Passed; generated the transactional PostgreSQL upgrade chain through `0013_production_readiness` |
| `backend` | `python -m alembic downgrade head:0012_transactional_publishing --sql` | Passed; generated the focused `0013 -> 0012` downgrade SQL |
| `backend` | `python -m pip_audit --format json` | Not run: module `pip_audit` is not installed |
| `backend` | `python -m bandit -r src -f json` | Not run: module `bandit` is not installed |
| `frontend` | `npm audit --json` | Passed; 0 known vulnerabilities reported, 414 dependencies examined |
| `frontend` | `npm test` | Passed; 3 tests |
| `frontend` | `npm run lint` | Passed |
| `frontend` | `npm run typecheck` | Passed |
| `frontend` | `npm run build` | Passed outside the filesystem sandbox; static routes `/` and `/_not-found` built |
| repository | `rg -n --hidden -g '!.git/**' -g '!frontend/node_modules/**' -g '!frontend/.next/**' -e 'AKIA[0-9A-Z]{16}' -e '-----BEGIN (RSA \|EC \|OPENSSH )?PRIVATE KEY-----' -e '(postgresql\|amqps?)://[^[:space:]]+:[^[:space:]@]+@' .` | No access-key/private-key pattern matched; four synthetic AMQP test URLs matched |
| repository | `docker compose config` and container/image scans | Not run: Docker executable is unavailable |

Offline Alembic generation used these non-production placeholder settings; it did not connect to a
database and is not a substitute for the PR-06 live rehearsal:

```powershell
Set-Location backend
$env:AD_OPS_DATABASE_URL='postgresql+psycopg://ad_ops:test@localhost:5432/ad_ops'
$env:AD_OPS_RABBITMQ_URL='amqp://ad_ops:test@localhost:5672//'
$env:AD_OPS_REDIS_URL='redis://localhost:6379/0'
$env:AD_OPS_S3_ENDPOINT_URL='http://localhost:9000'
$env:AD_OPS_S3_BUCKET='ad-ops-private'
$env:AD_OPS_S3_ACCESS_KEY='test-access'
$env:AD_OPS_S3_SECRET_KEY='test-secret'
$env:AD_OPS_SESSION_HMAC_KEY='0123456789abcdef0123456789abcdef'
$env:AD_OPS_AUDIT_HASH_KEY='0123456789abcdef0123456789abcdef'
$env:AD_OPS_TELEGRAM_WEBHOOK_HMAC_KEY='0123456789abcdef0123456789abcdef'
python -m alembic upgrade head --sql
python -m alembic downgrade head:0012_transactional_publishing --sql
```

For a release candidate with Docker/PostgreSQL available:

```powershell
docker compose config
docker compose up --build -d
docker compose exec api alembic upgrade head
docker compose exec api python -m pytest -q
docker compose exec postgres pg_dump -Fc -U ad_ops ad_ops -f /tmp/ad_ops.dump
# Restore only into a separately created disposable database, then reconcile row/object counts.
```

Do not run a destructive restore against the pilot database. Record tool versions, image digests,
scan output, migration duration, backup checksum, restore duration, and reconciliation counts in
the release evidence.

## Conditional pilot gate

Minimum conditions for changing this review from NO-GO to conditional GO:

1. Close PR-01, PR-03, PR-05, and PR-06 with captured evidence.
2. Close PR-02 or disable receipt upload and finance review for the pilot.
3. Keep production publication disabled unless PR-07 is separately approved and closed.
4. Keep organizations/accounts at autonomous messaging disabled, or close PR-04 and complete the
   kill-switch/alert drill before enabling a very small allowlist.
5. Restrict the pilot to named staff and customers, document support/on-call ownership, establish
   data retention/deletion terms, and obtain product/privacy approval for the selected data set.
