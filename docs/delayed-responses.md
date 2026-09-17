# Durable debounce and delayed responses

Inbound Telegram messages are persisted before they participate in response processing. Each
conversation has at most one open processing batch. A new inbound revision moves that batch's
`ready_at` by the configured quiet window (12 seconds by default), but never beyond 45 seconds
from the first event. Batch membership stores the exact message revision used.

The scheduler is a scanner, not a source of truth. Celery Beat periodically finds due batches,
materializes a placeholder pending response, and enqueues due response IDs. Restarting Beat or a
worker cannot lose the database records. Workers never sleep for customer-facing delays.

Immediately before a send, one database transaction locks the pending response and checks:

- the response is pending, due, and not cancelled;
- the conversation is still `AI_ACTIVE` and its version is unchanged;
- the source message still exists, is not deleted, and has the captured revision;
- the Telegram account and business connection are active and reply-capable;
- the private-chat 24-hour reply window is still open;
- a credential reference is configured.

An allowed response atomically enters `SENDING`, making duplicate Celery deliveries harmless.
Failures return it to `PENDING` with bounded exponential backoff. Each failure is persisted; the
last permitted attempt sets the response to `FAILED` and writes a terminal failure record for
operator visibility. Successful placeholder replies are projected into message history.

For a terminal `TELEGRAM_API_UNAVAILABLE` failure, resolve the approved egress route first. This
error means a connection was never established, so a periodic, audited recovery task may reopen
only recent failures after a cooldown. It is bounded by
`AD_OPS_RESPONSE_UNAVAILABLE_RECOVERY_MAX_ATTEMPTS` and
`AD_OPS_RESPONSE_UNAVAILABLE_RECOVERY_WINDOW_SECONDS`; stale conversations still fail the normal
version and reply-window checks. Timeouts and every other ambiguous delivery outcome remain
terminal for human review and are never retried automatically.

After all policy and freshness checks pass, the Telegram sender persists the validated reply once
with the Business `sendMessage` call. Operators may opt into `sendMessageDraft` previews after
verifying support for the specific connected bot; previews use cumulative text and a stable draft
ID, remain ephemeral, and fall back to the normal final send when unavailable. Raw provider tokens
are never streamed before schema, commercial-safety, autonomy, and freshness validation.

Authorization also records `sending_started_at`. A periodic recovery task treats a send left in
`SENDING` beyond `AD_OPS_RESPONSE_SENDING_TIMEOUT_SECONDS` as an ambiguous outcome: it marks the
response failed, hands an AI-controlled conversation to a human, and never retries that send.
Stale manual attempts left in `PENDING` become `UNKNOWN` for the same reason. Both transitions are
audited so an operator can reconcile the platform before deciding whether another message is safe.

`IntentDelayPolicy` accepts an intent category, message tempo, complexity, organization timezone,
and optional weekly working hours. Times are stored in UTC and evaluated with IANA timezone rules;
organizations default to `Asia/Tehran`. No business-hours schedule is invented when one is absent.
The response engine sends only text that has already passed schema validation, evidence binding,
the non-commercial conversation policy where applicable, and the autonomy gate.

Configuration:

- `AD_OPS_INBOUND_QUIET_WINDOW_SECONDS` (default 12, maximum 45)
- `AD_OPS_INBOUND_MAX_AGGREGATION_SECONDS` (default and maximum 45)
- `AD_OPS_RESPONSE_MAX_ATTEMPTS` (default 3)
- `AD_OPS_RESPONSE_RETRY_BASE_SECONDS` (default 5)
- `AD_OPS_RESPONSE_RETRY_CAP_SECONDS` (default 300)
- `AD_OPS_RESPONSE_UNAVAILABLE_RECOVERY_MAX_ATTEMPTS` (default 8, range 1–20)
- `AD_OPS_RESPONSE_UNAVAILABLE_RECOVERY_WINDOW_SECONDS` (default 3600, range 60–86400)
- `AD_OPS_RESPONSE_UNAVAILABLE_RECOVERY_DELAY_SECONDS` (default 300, range 30–3600)
- `AD_OPS_RESPONSE_SENDING_TIMEOUT_SECONDS` (default 120, range 30–900)
- `AD_OPS_TELEGRAM_HTTP_PROXY_URL` (optional secret; an organization-approved absolute `http://` or `https://` egress proxy used for Telegram sends)
- `AD_OPS_TELEGRAM_HTTP_TRUST_ENV` (default `false`; set to `true` only when the process environment's proxy and certificate settings are intentionally approved)
- `AD_OPS_TELEGRAM_STREAMING_ENABLED` (default `false`; opt in only after `sendMessageDraft` is verified for the connected bot)
- `AD_OPS_TELEGRAM_STREAMING_CHUNK_CHARS` (default 120, range 32–512)
- `AD_OPS_TELEGRAM_STREAMING_INTERVAL_SECONDS` (default 0.35, range 0.25–2.0)
- `AD_OPS_TELEGRAM_STREAMING_MAX_UPDATES` (default 12, range 1–15)
