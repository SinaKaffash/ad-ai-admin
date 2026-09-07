# Transactional publishing handoff

Publication is a deterministic application workflow. The AI runtime has no publication tool and
cannot create, cancel, reschedule, or deliver a publication job.

## Readiness boundary

`PublishingService.schedule` requires an authenticated principal with `publishing.manage`. Its
PostgreSQL transaction locks and verifies the advertisement and order, then requires:

- at least one manually approved receipt for the order;
- an approved approval record for every channel represented by the order lines;
- the requested channel to belong to the order;
- an active slot reservation whose `holder_reference` is the order ID;
- an open, unexpired slot for that channel covering the requested schedule;
- the advertisement's current immutable content version to be approved; and
- a timezone-aware future schedule.

The same checks run again under locks immediately before delivery. Revoked approval, payment,
booking, content, or schedule evidence moves the job to `DEAD_LETTER` without calling an adapter.
Readiness evidence, including the order version and feature-flag value, is snapshotted on the job.

## Outbox and duplicate safety

The `publication_jobs` and `publishing_outbox` inserts commit atomically. The dispatcher locks one
due outbox row, enqueues its stable job ID, and marks it dispatched. A crash may enqueue the same
job more than once; the consumer's locked state transition from `PENDING`/`RETRY_WAIT` to
`PUBLISHING` ensures only one delivery is authorized. The adapter receives the stable idempotency
key `publication:{job_id}`.

Known transient platform failures use capped exponential backoff. Permanent failures and retry
exhaustion become dead letters. A timeout or other ambiguous result becomes `RECONCILING`; it is
never blindly republished. Reconciliation either records the already-created external publication
or dead-letters the job for operator investigation.

## State changes and visibility

Cancellation and rescheduling are explicit CSRF-protected, permission-checked transitions.
Cancellation is rejected once delivery could already have reached the platform. Rescheduling
re-runs readiness and creates a new generation-specific outbox event. Every transition is retained
in `publication_transitions` and mirrored to the audit log. Operators with `publishing.read` can
query `GET /v1/publication-jobs/dead-letters`.

The API also exposes advertisement/content creation and approval, scheduling, cancellation, and
rescheduling under `/v1`. Tenant identity always comes from the authenticated principal.

## Production safety

`AD_OPS_PRODUCTION_PUBLISHING_ENABLED` defaults to `false`. With the default, workers use the
network-free `SandboxPublishingAdapter`. If the flag is enabled before a reviewed production
adapter is installed, `UnavailableProductionPublishingAdapter` fails closed and the job becomes a
visible dead letter. No Telethon dependency or production Telegram publication path is included.
