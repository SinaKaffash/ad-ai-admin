# AI Advertising Operations Platform

Production-oriented, Telegram-first advertising operations MVP. The repository is a
domain-oriented modular monolith. The current implementation includes organizations, secure
sessions, policy-based RBAC, versioned channel catalog, PostgreSQL-authoritative slot inventory,
Telegram Business messaging, human-controlled commercial workflows, and a structured AI
decision runtime with an optional OpenRouter adapter and policy-gated delivery.

## Services

| Service | Local address | Purpose |
|---|---|---|
| Dashboard | <http://127.0.0.1:3000> | Authenticated inbox using the existing session cookie |
| API | <http://127.0.0.1:8000/docs> | Staff API process and health endpoints |
| Webhook | <http://127.0.0.1:8001/docs> | Isolated Telegram Business webhook process |
| MinIO console | <http://127.0.0.1:9001> | Local private object-store administration |

PostgreSQL, RabbitMQ, Redis, and the MinIO data endpoint are reachable by containers on the
internal Compose network. They are intentionally not published to the host. The API, webhook,
worker, and scheduler use the same backend package and validated configuration.

See [docs/architecture.md](docs/architecture.md) for the dependency direction and repository
map, and [docs/implementation-plan.md](docs/implementation-plan.md) for later milestones.

## Prerequisites

- Docker Engine with Docker Compose v2
- For host-side validation: Python 3.12 or 3.13 and Node.js 22 with npm 10

Dependency ranges in `backend/pyproject.toml` are bounded to compatible major versions. The
frontend uses exact versions and `package-lock.json`. `psycopg[binary]` is used so supported
developer/CI systems do not need PostgreSQL build headers; production can revisit the binary
distribution during the security review. `boto3` is included now only to probe the S3-compatible
bucket. `kombu` is explicit because readiness checks RabbitMQ directly even though Celery also
depends on it. ESLint stays on the latest 9.x patch because the current Next.js React lint plugin
fails under ESLint 10; `npm audit` remains clean, and the pin should be revisited when that plugin
declares and passes ESLint 10 compatibility.

## Docker Compose setup

From the repository root in PowerShell:

```powershell
Copy-Item .env.example .env
notepad .env
docker compose config
docker compose up --build -d
docker compose ps
docker compose exec api alembic upgrade head
```

Replace every `replace-with-...` value before `docker compose up`. Compose refuses to render if
required values are absent. The MinIO initializer creates a private bucket; it does not make the
bucket public.

Check the running processes:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health/live
Invoke-RestMethod http://127.0.0.1:8000/health/ready
Invoke-RestMethod http://127.0.0.1:8001/health/live
Invoke-WebRequest http://127.0.0.1:3000/ -UseBasicParsing
```

Initialize RBAC and securely provision the first organization owner:

```powershell
docker compose exec api python -m ad_ops.entrypoints.cli.seed_rbac
docker compose exec -it api python -m ad_ops.entrypoints.cli.bootstrap_owner --organization-slug pilot --organization-name "Pilot Organization" --email owner@example.com --display-name "Pilot Owner"
```

The RBAC seed contains definitions only and is idempotent. The owner command prompts twice for a
password so no password is committed, placed in an environment variable, or retained in shell
history. See [docs/identity-rbac.md](docs/identity-rbac.md) for session, CSRF, tenant, role, and
permission behavior.

Channel ownership, plan lifecycle, versioned prices, and catalog endpoints are documented in
[docs/channel-catalog.md](docs/channel-catalog.md).

PostgreSQL slot claims, expiring holds, reservations, blocks, and concurrency behavior are
documented in [docs/inventory.md](docs/inventory.md).

Telegram webhook security, message revisions, outbound reply behavior, credential setup, and the
manual sandbox procedure are documented in
[docs/telegram-business.md](docs/telegram-business.md).

Inbox projection, assignment, unread state, internal-note isolation, conversation modes, and
human takeover are documented in [docs/unified-inbox.md](docs/unified-inbox.md).

The vendor-neutral, strict, fail-closed AI decision contract, context privacy boundary, immutable
prompt registry, safe traces, and deterministic eval suite are documented in
[docs/ai-runtime.md](docs/ai-runtime.md). It does not send messages or execute requested tools.

The persisted LangGraph state machine, narrow application-service tools, pause/resume recovery,
and duplicate/stale-event behavior are documented in
[docs/resumable-ai-workflow.md](docs/resumable-ai-workflow.md). New conversations remain
`AI_DRAFT_ONLY` unless an authorized workflow explicitly changes their mode.

The closed low-risk autonomous-send allowlist, evidence gate, rollout controls, last-moment checks,
metrics, and emergency kill-switch runbook are documented in
[docs/controlled-autonomous-messaging.md](docs/controlled-autonomous-messaging.md). Automation is
disabled at both organization and account levels by default.

Liveness proves only that the HTTP process responds. Readiness returns HTTP `503` and a safe
per-component status when PostgreSQL, RabbitMQ, Redis, or object storage is unavailable.

View logs and shut down:

```powershell
docker compose logs -f api webhook worker scheduler frontend
docker compose down
```

To also remove local development volumes and all their data, use the explicitly destructive
command `docker compose down --volumes` only when that data is no longer needed.

## Host-side backend development

The backend reads settings prefixed with `AD_OPS_`. Tests build isolated settings and need no
running dependencies. Runtime and migration commands need reachable PostgreSQL, RabbitMQ, Redis,
and S3-compatible endpoints.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".\backend[dev]"
python -m pytest backend/tests
ruff check --no-cache backend/src backend/tests backend/migrations
ruff format --check --no-cache backend/src backend/tests backend/migrations
mypy --config-file backend/pyproject.toml backend/src backend/tests
```

To run an entry point on the host, first set all required `AD_OPS_...` variables to endpoints the
host can reach. The Compose dependencies are intentionally internal by default.

```powershell
python -m ad_ops.entrypoints.windows_server api --host 127.0.0.1 --port 8000
python -m ad_ops.entrypoints.windows_server webhook --host 127.0.0.1 --port 8001
celery -A ad_ops.entrypoints.worker.app:celery_app worker --loglevel=INFO
celery -A ad_ops.entrypoints.worker.app:celery_app beat --loglevel=INFO
```

Run migrations from the API container, where configuration and network routing are already
present:

```powershell
docker compose exec api alembic current
docker compose exec api alembic upgrade head
docker compose exec api alembic downgrade base
docker compose exec api alembic upgrade head
```

Migration `0001_foundation` is the intentionally empty baseline. `0002_identity_rbac` owns
organization and access-control schema, `0003_channel_catalog` owns channel/catalog schema, and
`0004_slot_inventory` owns slot claims and lifecycle records, and
`0005_telegram_business_messaging` owns Telegram connection, event, conversation, revision, and
outbound-attempt records. `0006_unified_inbox` adds customers, assignments, reads, notes, modes,
versions, and pending-response send guards. `0007_durable_response_engine` adds processing batches,
revision membership, retry/dead-letter records, and delayed-response delivery state. The workflow
is documented in [`docs/delayed-responses.md`](docs/delayed-responses.md).
`0008_commercial_workflow` adds the human-operated sales, finance, channel-approval,
transition-history, and notification-outbox records documented in
[`docs/commercial-workflow.md`](docs/commercial-workflow.md). `0009_structured_ai_runtime` adds
immutable prompt versions, activation/rollback history, and safe draft-decision traces; publishing
tables remain absent, and no live model provider is configured.
`0010_resumable_ai_workflow` adds tenant-associated LangGraph checkpoints, idempotent resume events,
requirements-command idempotency, and the draft-only conversation default.
`0011_controlled_autonomy` adds opt-in organization/account controls, stable customer rollout,
durable autonomy decisions, and the policy-gated pending-response states.
`0012_transactional_publishing` adds advertisements, immutable content versions, per-channel
publication jobs and attempts, explicit transitions, and the publication outbox described in
[`docs/publishing.md`](docs/publishing.md). Production delivery is disabled by default.
`0013_production_readiness` records the start time of an authorized AI send so interrupted worker
deliveries can be reconciled without an unsafe resend. The security review and launch blockers are
tracked in [`docs/production-readiness.md`](docs/production-readiness.md).

## Native Windows test setup (no Docker)

The API and dashboard can be tested natively with PostgreSQL and Redis installed as Windows
services. Keep application tables out of the administrative `postgres` database by creating a
dedicated database, then configure the async SQLAlchemy driver explicitly:

```powershell
psql -h 127.0.0.1 -U postgres -d postgres -W -c "CREATE DATABASE ad_ops;"
Copy-Item .env.windows.example .env
notepad .env

python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".\backend[dev]"
Set-Location frontend
npm ci
Set-Location ..

python -m alembic -c backend/alembic.ini upgrade head
python -m ad_ops.entrypoints.cli.seed_rbac
.\scripts\start-local-windows.ps1
```

If `ad_ops` already exists, skip the `CREATE DATABASE` command. Open
<http://127.0.0.1:3000> for the dashboard and <http://127.0.0.1:8000/docs> for the API. Add
`-IncludeWebhook` to start the webhook on port 8001. Logs and guarded PID records are written
under ignored `.local/`; stop only those recorded processes with
`.\scripts\stop-local-windows.ps1`.

The supplied PostgreSQL URL must therefore take the form
`postgresql+psycopg://postgres:<password>@127.0.0.1:5432/ad_ops`. A URL beginning with plain
`postgresql://` is rejected because this application uses SQLAlchemy's async engine.

RabbitMQ and S3-compatible storage are still required for workers, receipt uploads, publishing
jobs, and a fully green `/health/ready` response. Without them, the API, authentication, catalog,
inventory, inbox, and dashboard remain usable for focused local testing, while readiness reports
the missing dependencies honestly. Do not start Celery until a native RabbitMQ service is
configured.

## Frontend development and validation

```powershell
Set-Location frontend
npm ci
npm run dev
npm run lint
npm run typecheck
npm run build
Set-Location ..
```

The dashboard renders only backend conversation data and contains no fake operational records.
Open `/login` to create an application-owned session using an organization slug, email, and
password. Unauthenticated dashboard visits redirect there automatically; the sidebar exposes
the active organization and a CSRF-protected sign-out action.

## Configuration and logs

Backend startup validates dependency URL schemes, S3 bucket format, readiness timeout, log
level, HMAC key length, cookie security, Telegram endpoint security, and production-safe
object-store settings. Connection
URLs and access keys are represented as secrets. Production mode rejects placeholder credentials,
non-secure session cookies, and non-HTTPS object storage.

Logs are one JSON object per line and include `correlation_id`. An inbound
`X-Correlation-ID` is retained only if it matches a conservative character/length policy;
otherwise the API generates a UUID. Known secret fields are redacted. Health responses never
include endpoint, credential, or exception details.
