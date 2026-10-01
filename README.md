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

For the existing configured machine, follow [the Windows development runbook](docs/windows-development.md).
It includes startup, login, Telegram/AI testing, log viewing, and troubleshooting.
Do not overwrite an existing `.env` with an example.

The complete local test path runs natively with PostgreSQL, Redis, Ollama, and Node.js installed
on Windows. It uses the durable PostgreSQL polling worker instead of RabbitMQ and private local
receipt storage instead of S3. Keep application tables out of the administrative `postgres`
database by creating a dedicated database, then configure the async SQLAlchemy driver explicitly:

### 1. Verify prerequisites

Open PowerShell in the repository root:

```powershell
python --version       # 3.12 or 3.13
node --version         # 22.x
psql --version
redis-cli --version
ollama --version
ollama list            # must contain qwen3.5:9b

Get-Service postgresql*, Redis, RabbitMQ -ErrorAction SilentlyContinue
Test-NetConnection 127.0.0.1 -Port 5432
Test-NetConnection 127.0.0.1 -Port 6379
Test-NetConnection 127.0.0.1 -Port 5672
```

PostgreSQL and Redis are required for this profile. RabbitMQ may remain running, but
`AD_OPS_TASK_BACKEND=local` bypasses it during native development.

### 2. Create the database and install dependencies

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
```

If PowerShell blocks virtual-environment activation, run
`Set-ExecutionPolicy -Scope Process Bypass` in that terminal and activate again. The setting
expires when the terminal closes.

### 3. Configure `.env`

Keep `.env` local; it is ignored by Git. Start from `.env.windows.example` and set at least:

```dotenv
AD_OPS_DATABASE_URL=postgresql+psycopg://postgres:YOUR_PASSWORD@127.0.0.1:5432/ad_ops
AD_OPS_REDIS_URL=redis://127.0.0.1:6379/0
AD_OPS_TASK_BACKEND=local
AD_OPS_OBJECT_STORAGE_BACKEND=local
AD_OPS_LOCAL_STORAGE_PATH=.local/storage
AD_OPS_PUBLIC_API_BASE_URL=http://127.0.0.1:8000
AD_OPS_AI_PROVIDER=openai_compatible
AD_OPS_AI_PRIMARY_CHAT_COMPLETIONS_URL=http://192.168.40.43:4000/v1/chat/completions
# Change this to another model offered by the first endpoint when needed.
AD_OPS_AI_PRIMARY_MODEL=openai/gpt-5-nano
AD_OPS_AI_PRIMARY_API_KEY_SECRET_REF=env:INTERNAL_LLM_API_KEY
AD_OPS_AI_SECONDARY_CHAT_COMPLETIONS_URL=http://127.0.0.1:8002/v1/chat/completions
# Change this to the exact model ID offered by the local endpoint when needed.
AD_OPS_AI_SECONDARY_MODEL=your-local-server-model-id
AD_OPS_AI_SECONDARY_API_KEY_SECRET_REF=env:PRIMARY_LLM_API_KEY
AD_OPS_AI_OPENROUTER_MODELS=nvidia/nemotron-3.5-lightning:free,nvidia/nemotron-3-ultra-550b-a55b:free,google/gemma-4-31b-it:free
AD_OPS_AI_FALLBACK_MODEL=qwen3.5:9b
# Optional: separate ordered OpenRouter lists for the ambiguity router and customer writer.
# AD_OPS_AI_ROUTING_OPENROUTER_MODELS=
# AD_OPS_AI_CUSTOMER_OPENROUTER_MODELS=
AD_OPS_OLLAMA_BASE_URL=http://127.0.0.1:11434
AD_OPS_SESSION_COOKIE_SECURE=false
AD_OPS_PRODUCTION_PUBLISHING_ENABLED=false
```

Generate three different development HMAC values instead of reusing a password:

```powershell
$bytes = New-Object byte[] 48
[Security.Cryptography.RandomNumberGenerator]::Fill($bytes)
[Convert]::ToBase64String($bytes)
```

Run that command three times for `AD_OPS_SESSION_HMAC_KEY`, `AD_OPS_AUDIT_HASH_KEY`, and
`AD_OPS_TELEGRAM_WEBHOOK_HMAC_KEY`. Never commit `.env` or paste its values into logs/issues.

For Telegram polling, configure secret references so the token is never stored in the database:

```dotenv
TELEGRAM_BOT_TOKEN_SANDBOX=replace-with-a-new-BotFather-token
TELEGRAM_WEBHOOK_SECRET_SANDBOX=replace-with-random-letters-digits-underscore-or-hyphen
AD_OPS_TELEGRAM_POLLING_ACCOUNT_ID=replace-with-messaging-account-uuid
AD_OPS_TELEGRAM_POLLING_TOKEN_SECRET_REF=env:TELEGRAM_BOT_TOKEN_SANDBOX
AD_OPS_TELEGRAM_POLLING_WEBHOOK_SECRET_REF=env:TELEGRAM_WEBHOOK_SECRET_SANDBOX
```

Revoke and regenerate any token that has been pasted into chat before real use.

### 4. Initialize application data

```powershell

python -m alembic -c backend/alembic.ini upgrade head
python -m ad_ops.entrypoints.cli.seed_rbac
# First run only; this prompts securely for the owner's password.
python -m ad_ops.entrypoints.cli.bootstrap_owner `
  --organization-slug pilot `
  --organization-name "Pilot Organization" `
  --email owner@example.com `
  --display-name "Pilot Owner"
python -m ad_ops.entrypoints.cli.seed_local_ai --organization-slug pilot
```

Create the organization/account through the API or existing seed flow, then attach the token
reference and webhook-secret digest to its messaging account:

```powershell
python -m ad_ops.entrypoints.cli.configure_telegram_account `
  YOUR_MESSAGING_ACCOUNT_UUID `
  env:TELEGRAM_BOT_TOKEN_SANDBOX
```

At the secure prompt, enter the same value as `TELEGRAM_WEBHOOK_SECRET_SANDBOX`, then place the
UUID in `AD_OPS_TELEGRAM_POLLING_ACCOUNT_ID`. In `@BotFather`, enable Business/Secretary Mode;
then connect the bot from the Telegram Business account and grant at least message-read and reply
rights. Telegram's official [Business Bots guide](https://core.telegram.org/bots/features#secretary-bots)
describes that account-side flow.

### 5. Start, inspect, and stop

```powershell
.\scripts\start-local-windows.ps1
.\scripts\status-local-windows.ps1

# Follow all logs. Ctrl+C only stops following; the platform keeps running.
.\scripts\show-local-logs.ps1

# Follow one component, or print recent lines once.
.\scripts\show-local-logs.ps1 -Name worker -Tail 100
.\scripts\show-local-logs.ps1 -Name telegram-poller -Tail 100
.\scripts\show-local-logs.ps1 -Name api -Tail 100 -NoFollow

.\scripts\stop-local-windows.ps1
```

Set `AD_OPS_TASK_BACKEND=local`, `AD_OPS_OBJECT_STORAGE_BACKEND=local`, and
`AD_OPS_AI_PROVIDER=openai_compatible` in `.env`. The default first attempt is
`http://192.168.40.43:4000/v1/chat/completions` using `openai/gpt-5-nano`; set
`INTERNAL_LLM_API_KEY` locally and change `AD_OPS_AI_PRIMARY_MODEL` to another model served by
that endpoint when required. The second attempt is
`http://127.0.0.1:8002/v1/chat/completions`, using its independently configurable
`AD_OPS_AI_SECONDARY_MODEL`. The first endpoint retries one malformed structured response before
failover; configure that bound with `AD_OPS_AI_PRIMARY_MALFORMED_RESPONSE_RETRIES`. Then set
`OPENROUTER_API_KEY` locally and edit the
comma-separated `AD_OPS_AI_OPENROUTER_MODELS` ordered list: any valid OpenRouter model ID can
be added, removed, or reordered, and its first entry is always tried first. Each API model is
tried once; timeouts, provider restrictions, invalid responses, and schema/safety rejections
advance to the next entry. Restart the local worker after changing the list. Install the
`AD_OPS_AI_FALLBACK_MODEL` (default `qwen3.5:9b`) in Ollama. It is used only after both
OpenAI-compatible endpoints and every OpenRouter model have failed. The startup script starts `ollama serve` when port 11434 is not already listening,
as well as the native worker, API, and dashboard.

To use different OpenRouter priorities for the small ambiguity router and the customer-facing
writer, set `AD_OPS_AI_ROUTING_OPENROUTER_MODELS` and/or
`AD_OPS_AI_CUSTOMER_OPENROUTER_MODELS`. When either is empty, that role uses the shared ordered
list. For Ollama, use `AD_OPS_AI_ROUTING_MODEL` and `AD_OPS_AI_CUSTOMER_MODEL` instead. Never
put local Ollama tags in an OpenRouter list.
When `AD_OPS_TELEGRAM_POLLING_ACCOUNT_ID` is set, it also starts the local webhook and a
development polling bridge for the four supported Telegram Business update types. This permits
local testing without an HTTPS tunnel; do not run the poller alongside a configured Telegram
webhook.

If `ad_ops` already exists, skip the `CREATE DATABASE` command. Open
<http://127.0.0.1:3000> for the dashboard and <http://127.0.0.1:8000/docs> for the API. Add
`-IncludeWebhook` to start the webhook on port 8001. Logs and guarded PID records are written
under ignored `.local/`; stop only those recorded processes with
`.\scripts\stop-local-windows.ps1`.

If the dashboard fails with `spawn EPERM`, close stale Node processes, ensure endpoint-security
software is not blocking child Node processes, remove `frontend/.next`, and retry from a normal
PowerShell terminal. Find port conflicts with `netstat -ano | findstr :3000` (and similarly for
ports 8000 and 8001).

The supplied PostgreSQL URL must therefore take the form
`postgresql+psycopg://postgres:<password>@127.0.0.1:5432/ad_ops`. A URL beginning with plain
`postgresql://` is rejected because this application uses SQLAlchemy's async engine.

RabbitMQ is not contacted when the task backend is `local`. The polling worker processes the same
durable response and publishing records every two seconds. Local receipt objects live under the
ignored `.local/storage` directory and are exposed only through short-lived signed links. These
two development backends are intentionally rejected for production object storage; use RabbitMQ,
Celery, and private S3-compatible storage for deployment.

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
