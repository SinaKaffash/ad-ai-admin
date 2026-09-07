# Telegram Business adapter

The Telegram integration is isolated behind `MessagingAdapter`. Webhook Pydantic models exist
only in infrastructure; application services receive normalized connection, message, edit, and
deletion events. PostgreSQL is authoritative for update deduplication, message revisions,
tombstones, connection state, and outbound idempotency.

## Security and failure behavior

- The webhook URL is `POST /webhooks/telegram/{messaging_account_id}`. The
  `X-Telegram-Bot-Api-Secret-Token` header is HMAC-verified before JSON is parsed.
- Only a SHA-256 payload fingerprint, byte count, event kind, update ID, account, and receipt time
  plus external connection/chat/message identifiers are retained as raw-event diagnostic metadata.
  Full Telegram payloads are not logged or stored.
- Bot tokens are not stored in PostgreSQL. An account stores an `env:VARIABLE_NAME` reference;
  the process resolves that variable only when sending.
- A repeated Telegram `update_id` for the same account is acknowledged as a duplicate. Message
  identity is also unique per account/conversation/external message ID. Edits append revisions;
  deletes set a tombstone and never erase revision history.
- A disabled account or revoked connection cannot send. Replies require Telegram's `can_reply`
  right, a private chat, and an inbound message within the last 24 hours. Failed eligibility is
  persisted as `ESCALATED` with a stable code, including `TELEGRAM_REPLY_WINDOW_CLOSED`.
- Staff replies require backend `conversation.manage`, CSRF protection, and an idempotency key.
  Telegram does not provide a send idempotency key: a network/server ambiguity is persisted as
  `UNKNOWN` and returns `TELEGRAM_SEND_OUTCOME_UNKNOWN`; it must be reviewed rather than retried.

## Manual sandbox verification

1. Create a Telegram bot in the Telegram test/sandbox account and enable Business Mode in
   BotFather. Connect it to a Telegram Business account with reply rights.
2. Create an organization and messaging account through the existing authenticated API. Generate
   a random webhook secret matching `[A-Za-z0-9_-]{1,256}`.
3. Put the bot token in a local, uncommitted environment variable, for example
   `TELEGRAM_BOT_TOKEN_SANDBOX`, and set `TELEGRAM_WEBHOOK_HMAC_KEY` in the local `.env`.
4. Configure the account (the webhook secret prompt is hidden):

   ```powershell
   cd backend
   python -m ad_ops.entrypoints.cli.configure_telegram_account <account-uuid> env:TELEGRAM_BOT_TOKEN_SANDBOX
   ```

5. Expose the webhook process over an HTTPS tunnel and call Telegram `setWebhook` with
   `https://<host>/webhooks/telegram/<account-uuid>`, the same `secret_token`, and allowed updates
   `business_connection`, `business_message`, `edited_business_message`, and
   `deleted_business_messages`. Do not paste the token or secret into logs or committed scripts.
6. Send, edit, and delete a message in the connected private business chat. Confirm one webhook
   event per update, appended revisions, and a deletion tombstone in PostgreSQL. Replay one captured
   request (with sensitive content removed after use) and confirm `duplicate: true`.
7. Send a reply through `POST /v1/conversations/{id}/replies` with an authorized session, CSRF
   header, and `Idempotency-Key`. Confirm Telegram receives it once and the attempt becomes `SENT`.
8. Remove reply rights or disconnect the bot and verify a subsequent connection update prevents
   sending. To exercise the local window guard without waiting, use disposable sandbox data whose
   `latest_inbound_at` is older than 24 hours and confirm the escalation response.

Automated tests always mock Telegram HTTP; they never call a real bot or account.
