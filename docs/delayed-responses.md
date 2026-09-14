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

After all policy and freshness checks pass, the Telegram sender previews the already-validated
reply with `sendMessageDraft` using cumulative text and one stable draft ID per response. Updates
are bounded and paced below Telegram's documented per-peer live-draft limits. The preview is
ephemeral; the complete reply is persisted exactly once with the existing Business
`sendMessage` call. A rejected, unavailable, or unsupported draft is non-fatal and falls back to
the normal final send. Raw provider tokens are never streamed before schema, commercial-safety,
autonomy, and freshness validation.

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
- `AD_OPS_RESPONSE_SENDING_TIMEOUT_SECONDS` (default 120, range 30–900)
- `AD_OPS_TELEGRAM_STREAMING_ENABLED` (default `true`)
- `AD_OPS_TELEGRAM_STREAMING_CHUNK_CHARS` (default 120, range 32–512)
- `AD_OPS_TELEGRAM_STREAMING_INTERVAL_SECONDS` (default 0.35, range 0.25–2.0)
- `AD_OPS_TELEGRAM_STREAMING_MAX_UPDATES` (default 12, range 1–15)
