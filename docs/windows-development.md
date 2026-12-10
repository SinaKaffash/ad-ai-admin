# Native Windows development and testing

Run commands in PowerShell from `D:\ai-ad-admin`. Docker, WSL, MinIO, and a public
HTTPS tunnel are not required for this development profile.

## 1. Your existing installation

The local configuration uses PostgreSQL database `ad_ops`, Redis on port 6379,
Ollama on port 11434 with `qwen3.5:9b`, private receipt files under `.local/storage`,
and a PostgreSQL polling worker. RabbitMQ is installed and running, but is bypassed
by `AD_OPS_TASK_BACKEND=local`. The worker runs scheduled response and publishing
work itself; do not also start Celery beat for this profile.

Your `.env` already contains the configuration and Telegram secret references.
**Do not overwrite it with an example file.** The example is for fresh installations.
The existing organization slug is `pilot`; its owner login is `owner@example.com`.
Use the password set when this owner was created. Passwords cannot be read back from
the database. The setup does not reset existing credentials.

## 2. Check dependencies after restarting Windows

```powershell
Set-Location D:\ai-ad-admin
python --version
node --version
Get-Service postgresql*, Redis, RabbitMQ -ErrorAction SilentlyContinue
Invoke-RestMethod http://127.0.0.1:11434/api/tags
```

Python 3.12/3.13 and Node 22 are supported by this repository. If a Windows service
is stopped, start it in an administrator PowerShell terminal using its actual name:

```powershell
Start-Service postgresql-x64-18
Start-Service Redis
Start-Service RabbitMQ
```

The launcher starts `ollama serve` if Ollama is not listening already. If the model
is missing on a fresh machine, run `ollama pull qwen3.5:9b`.

## 3. Install dependencies on a fresh checkout

Skip this section on an already functioning installation. The launcher prefers
`.venv\Scripts\python.exe` when present and otherwise uses `python` on PATH.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".\backend[dev]"
Push-Location frontend
npm ci
Pop-Location
```

If script execution is blocked, `Set-ExecutionPolicy -Scope Process Bypass` affects
only that terminal. Activate the same virtual environment when running maintenance
commands. Do not create an empty `.venv` and then launch before installing packages.

## 4. Configuration

Edit `.env` locally with `notepad .env`. Important non-secret settings are:

```dotenv
AD_OPS_ENVIRONMENT=development
AD_OPS_TASK_BACKEND=local
AD_OPS_OBJECT_STORAGE_BACKEND=local
AD_OPS_LOCAL_STORAGE_PATH=.local/storage
AD_OPS_PUBLIC_API_BASE_URL=http://127.0.0.1:8000
AD_OPS_AI_PROVIDER=ollama
AD_OPS_AI_MODEL=qwen3.5:9b
AD_OPS_OLLAMA_BASE_URL=http://127.0.0.1:11434
AD_OPS_AI_HTTP_TIMEOUT_SECONDS=120
AD_OPS_LOG_LEVEL=INFO
AD_OPS_SESSION_COOKIE_SECURE=false
AD_OPS_PRODUCTION_PUBLISHING_ENABLED=false
```

To change the local OpenAI-compatible primary model without editing code, run:

```powershell
.\scripts\set-local-primary-ai.ps1 -Model "gemma-3-27b-it" `
  -ChatCompletionsUrl "http://127.0.0.1:8002/v1/chat/completions"
```

The endpoint argument is optional when it is unchanged. The command writes only the relevant
non-secret `AD_OPS_AI_*` values to `.env`; restart the worker afterwards. It does not discover
or validate a server's model catalog, so use the exact model ID supported by your server.

To use the hosted OpenRouter provider, configure the existing secret reference and restart the
worker after changing these values:

```dotenv
AD_OPS_AI_PROVIDER=openrouter
AD_OPS_AI_MODEL=nvidia/nemotron-3-ultra-550b-a55b:free
AD_OPS_AI_API_KEY_SECRET_REF=env:OPENROUTER_API_KEY
AD_OPS_AI_TRUST_ENV=false
```

`AD_OPS_AI_TRUST_ENV=false` bypasses stale system proxy variables. Set it to `true` only when a
working, explicitly configured HTTPS proxy is required.

The database URL must use `postgresql+psycopg://` and a dedicated application
database. Keep existing database/Redis credentials and the three HMAC secrets.
URL-encode reserved characters in URL passwords. Telegram tokens stay in ignored
`.env`; the database stores `env:...` references. The launcher passes these variables
to child processes. For local launches, `.env` is authoritative for `AD_OPS_*` settings,
which prevents stale PowerShell model/provider variables from overriding recent edits.

## 5. Initialize schema and AI policy

```powershell
python -m alembic -c backend/alembic.ini upgrade head
python -m ad_ops.entrypoints.cli.seed_rbac
python -m ad_ops.entrypoints.cli.seed_local_ai --organization-slug pilot
```

The local Windows launcher also runs this Alembic upgrade before it starts API,
webhook, or worker processes. If it fails, resolve the migration failure before
starting the Telegram worker; do not rely on worker retry logs to detect schema drift.

For a development pilot that should send low-risk replies automatically, explicitly enable the
account rollout after the prompt exists:

```powershell
python -m ad_ops.entrypoints.cli.configure_autonomous_messaging `
  --organization-slug pilot --rollout-percentage 100
```

This creates an audit event, enables the organization and its active messaging accounts, and moves
existing `AI_DRAFT_ONLY` conversations to `AI_ACTIVE`. New conversations are `AI_ACTIVE` only when
the account has an enabled positive rollout. The policy gate still blocks commercial claims,
high-risk requests, low-confidence output, and non-allowlisted intents.

If the operator explicitly wants this local pilot to resume automation for every conversation that
was previously taken over by a human, use the audited opt-in release:

```powershell
python -m ad_ops.entrypoints.cli.configure_autonomous_messaging `
  --organization-slug pilot --rollout-percentage 100 --release-human-active
```

This releases current assignments and moves those conversations to `AI_ACTIVE`; use it only when
the operator has decided that human control is no longer required. A normal human takeover remains
the safest way to stop automatic replies for a specific customer.

These commands are repeatable. The development AI initializer creates and activates
a versioned prompt only when that organization has no decision prompt. It records
an audit event, preserves existing prompts, and does not enable automatic sending.
It refuses non-development environments.

On a fresh database only, create the owner **before** initializing the AI prompt:

```powershell
python -m ad_ops.entrypoints.cli.bootstrap_owner `
  --organization-slug pilot --organization-name "Pilot Organization" `
  --email owner@example.com --display-name "Pilot Owner"
```

This securely prompts for a password. Your current database already has this owner
and messaging account, so do not run bootstrap again for the same organization.

## 6. Start and open the platform

```powershell
.\scripts\start-local-windows.ps1
.\scripts\status-local-windows.ps1
```

Open these addresses, consistently using `127.0.0.1` rather than mixing it with
`localhost` because browser sessions are host-specific:

| Component | Address |
|---|---|
| Dashboard/login | http://127.0.0.1:3000/login |
| API and request schemas | http://127.0.0.1:8000/docs |
| API dependency readiness | http://127.0.0.1:8000/health/ready |
| Telegram webhook docs | http://127.0.0.1:8001/docs |

The launcher starts the webhook and polling bridge when
`AD_OPS_TELEGRAM_POLLING_ACCOUNT_ID` is set, as it is in your configuration.
Status reports both HTTP checks and guarded process records. A live PID alone does
not prove successful AI generation or Telegram delivery; inspect logs and drafts.

## 7. Follow logs

```powershell
# Follow every component; lines are labeled by filename.
.\scripts\show-local-logs.ps1

# Follow only one component.
.\scripts\show-local-logs.ps1 -Name worker -Tail 100
.\scripts\show-local-logs.ps1 -Name telegram-poller -Tail 100
.\scripts\show-local-logs.ps1 -Name api -Tail 100
.\scripts\show-local-logs.ps1 -Name frontend -Tail 100

# Print recent lines and return immediately.
.\scripts\show-local-logs.ps1 -Name api -NoFollow
```

Ctrl+C stops following logs, not the platform. Files are in `.local/logs`, split
into stdout/stderr. Python logging normally writes to stderr even for INFO records.
Backend records contain timestamp, level, logger, message, correlation ID, and safe
diagnostic fields. Exceptions expose their type rather than raw sensitive payloads.
An idle worker may be quiet. AI decisions and workflow/audit records are stored in
PostgreSQL; raw customer messages and model prompts are intentionally absent from logs.
Starting processes again can truncate their component log files; copy wanted logs
before restarting. An independently running Ollama uses its own service/app logs.

## 8. Test Telegram Business and AI drafts

1. In BotFather, enable Business/Secretary mode for your bot. Connect it through
   your Telegram account's bot/business settings and grant the required read/reply
   rights for the test chats. See Telegram's [connected business bots documentation](https://core.telegram.org/api/bots/connected-business-bots).
2. Keep the configured local polling bridge running. Telegram polling and a remote
   webhook cannot operate together; the existing bot has no remote webhook. See
   [getUpdates](https://core.telegram.org/bots/api#getupdates).
3. From another Telegram account, send a harmless test greeting or advertising
   request to the **connected account**. Direct `/start` messages to the bot are
   outside this Business-only adapter's supported update types.
4. Open the dashboard inbox. Allow the default 12-second quiet window, worker
   polling, and model inference time. Local CPU inference can take substantially
   longer than the quiet window.
5. With the rollout enabled, `AI_ACTIVE` conversations send policy-authorized replies
   automatically. `AI_DRAFT_ONLY` conversations still create reviewable drafts and require a
   dashboard send. No testing script sends Telegram messages for you.
6. Test an edit, deletion, and human takeover. Revisions/tombstones should appear,
   and takeover should invalidate pending AI responses. Test financial and manager
   approvals separately using synthetic data and manual authorized actions.

Ollama supplies schema-constrained JSON using its
[structured output API](https://docs.ollama.com/capabilities/structured-outputs).
The application validates output and safety rules before it becomes an actionable
decision. Malformed or unavailable AI output must go to human review.
Ollama 0.32.1 rejected the decision schema's large `maxLength` bounds during live
testing. The adapter omits only those bounds from sampler grammar; they remain in
the model instructions and are enforced by the application's Pydantic validation.

This local run is a development MVP, not a production certification. Production
publishing remains disabled; the dashboard principally exposes the inbox, while
commercial management endpoints are documented in the API and domain runbooks.

## 9. Stop, restart, and troubleshoot

```powershell
.\scripts\stop-local-windows.ps1
.\scripts\start-local-windows.ps1
```

Restart after editing `.env` or backend code. Next.js development mode reloads
frontend edits. Stop targets recorded application processes; PostgreSQL, Redis,
RabbitMQ and an already-running Ollama remain available.

| Symptom | Check |
|---|---|
| API readiness 503 | Check returned component statuses, Windows services, `.env` credentials and private storage path permissions. |
| Missing AI drafts | Confirm active prompt, Ollama model, worker process and worker error records. |
| Telegram polling failures | Check connectivity, bot token, duplicate pollers, remote webhook and webhook-secret agreement. A rejected local delivery is retried without acknowledging the update. |
| No conversation from `/start` | Send to the connected account; ordinary bot chats are unsupported here. |
| Login fails | Use `pilot`, `owner@example.com`, and the previously chosen password; use `127.0.0.1` consistently. |
| Port occupied | Use `netstat -ano` to identify its owner; the launcher will not replace an existing listener. |
| `spawn EPERM` | Check endpoint-security restrictions on Node child processes and stale development processes. |

Do not run migration downgrades or destructive database cleanup against `ad_ops`.
Integration tests and downgrade verification belong in a separate disposable database.

### Telegram connection recovery

Webhook `200 OK` and INFO records in `webhook.stderr.log` indicate successful
requests. Polling `ReadError`/`ConnectError` warnings indicate transport failures;
they do not establish that an outgoing message failed.

The poller logs `stage=get_updates` for Telegram failures and
`stage=deliver_webhook` for local delivery failures, with a safe error code,
HTTP status when available, consecutive failure count, retry delay, and diagnostic
hint. Each iteration has a correlation ID propagated to the local webhook.
Recovery produces an INFO record. Tokens, request URLs and message bodies are omitted.

Transient failures use exponential backoff with jitter (up to 60 seconds).
Telegram 429 `parameters.retry_after` and numeric HTTP `Retry-After` values are
respected even when longer. Authentication/configuration errors retry every 60
seconds: correct the token/secret or stop a duplicate poller/remove the remote
webhook through the authorized configuration workflow. Pending updates are not
acknowledged until local delivery succeeds; replay after interruption is handled
by webhook database idempotency. Malformed batches are retained for investigation.
See Telegram's [polling contract](https://core.telegram.org/bots/api#getupdates).

Telegram polling uses direct connections by default. To opt into HTTPX's standard
`HTTPS_PROXY`, `ALL_PROXY`, `NO_PROXY` and certificate environment settings, set
`AD_OPS_TELEGRAM_POLLING_TRUST_ENV=true`. The loopback webhook client always bypasses
proxies. If your network requires an HTTP proxy, also set
`HTTPS_PROXY=http://127.0.0.1:PORT` to your actual running proxy in the launch
environment or local `.env`, then restart. Stale proxy settings can themselves
cause `ConnectError`; enable this only with a working proxy. Outgoing Telegram
requests already honor the environment independently of this polling setting.
Do not copy an arbitrary port or disable TLS verification.
See [HTTPX environment settings](https://www.python-httpx.org/environment_variables/).
Polling allows a longer read timeout than Telegram's 20-second long poll while
connection establishment and local delivery use `AD_OPS_TELEGRAM_HTTP_TIMEOUT_SECONDS`.

## 10. Development checks

```powershell
python -m pytest backend/tests -m "not integration" -q
python -m ruff check --no-cache backend/src backend/tests backend/migrations
python -m ruff format --check --no-cache backend/src backend/tests backend/migrations
python -m mypy --config-file backend/pyproject.toml backend/src
Push-Location frontend
npm run lint
npm run typecheck
npm test
Pop-Location
```

The broader mypy invocation including tests currently reports existing test typing
errors; the source-only invocation is the application type check. To run database
tests, set `TEST_DATABASE_URL` privately to a disposable PostgreSQL database and run
`python -m pytest backend/tests/integration -q`.

## Validation on this machine, September 8, 2026

- Restarted API, webhook, worker, Telegram poller and dashboard. Dashboard, API
  readiness, webhook liveness and Ollama tags returned HTTP 200.
- Telegram `getMe` and `getWebhookInfo` succeeded; Business mode is enabled and
  there is no remote webhook. No outgoing Telegram test message was sent.
- Live Qwen provider output passed the complete decision validator for a greeting.
  A separate campaign request violated a cross-field rule, demonstrating why model
  output still needs validation and human fallback. This is not a model quality evaluation.
- 184 unit tests and 18 PostgreSQL integration tests passed. The integration
  database was disposable; migrations upgraded from empty, downgraded to base,
  and upgraded again successfully before it was removed.
- Backend Ruff lint/format and source-only mypy passed. Mypy including test files
  reports 66 existing errors in 12 test files.
- Frontend lint, typecheck and all 5 tests passed. A production frontend build was
  not run; this task uses the running development server and changes no frontend source.
- Simultaneous following of two log files was exercised successfully.
- Prompt initialization was run twice: first creation succeeded and the second
  preserved the existing prompt. Existing conversations remain draft-only.

The next manual acceptance step is a fresh inbound Telegram Business message,
followed by inspection of its draft in the inbox. The full real-account
inbound-to-draft-to-human-send flow has not been verified in this run.


### Telegram accepted an update but no AI reply arrived

HTTP 200 from the webhook confirms ingestion, not generation or delivery. The local
worker startup log reports its effective `ai_provider` and `ai_model`. For local Qwen,
set `AD_OPS_AI_PROVIDER=ollama`, `AD_OPS_AI_MODEL=qwen3.5:9b`, and
`AD_OPS_OLLAMA_BASE_URL=http://127.0.0.1:11434` in `.env`, then restart the worker.
For local launches, `.env` controls the `AD_OPS_*` provider and model settings. `AD_OPS_AI_TRUST_ENV=false` keeps Ollama requests independent
of system proxy settings. The installed model can be checked at `/api/tags`.

After the inbound quiet window, logs report `AI decision completed`, `AI reply policy
reviewed`, and `AI reply dispatch completed`. Inspect the safe error code or policy
reason when no send occurs. Model output and customer text are excluded from these logs.
Draft-only mode generates reviewable drafts but never automatically sends them; human,
paused and closed conversations do not generate replies. Account and organization
rollout gates still apply to AI-active conversations. When an authorized inbox release
moves a `HUMAN_ACTIVE` conversation to `AI_ACTIVE`, the latest unhandled inbound turn is
regenerated as a fresh, policy-checked batch; no stale draft is reused. Other mode or
provider changes do not replay cancelled historical batches, so send a fresh message
from another Telegram account to test those changes.

Polling timeouts occur before ingestion and are retried with backoff. A polling recovery
log means connectivity recovered; it does not establish that a response was sent.
The supported input is a Telegram Business message, not a direct chat with the bot.
