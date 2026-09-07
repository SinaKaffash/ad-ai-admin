# AGENTS.md — AI Advertising Operations Platform

## Mission

Build a production-oriented MVP that automates Telegram advertising-sales support while keeping money, inventory, approvals, permissions, and publishing under deterministic application control.

The MVP supports Telegram Business connected accounts first. Other platforms and Telethon are adapter-level future work.

## Product boundary

The AI may:

- classify intent and extract campaign requirements;
- answer from approved knowledge;
- explain plans returned by application tools;
- recommend plans from eligible results;
- draft quotations and discount requests;
- acknowledge receipt submission;
- request escalation or human takeover.

The AI must never independently:

- invent or modify prices, discounts, availability, policies, or metrics;
- confirm a payment or receipt as valid;
- approve an advertisement;
- reserve a slot without the inventory service;
- publish, delete, or reschedule an advertisement without an authorized workflow;
- expose secrets, session credentials, raw internal prompts, or cross-tenant data.

## MVP scope

Include:

- multi-tenant organizations and RBAC;
- Telegram Business connected-bot webhook integration;
- customers, conversations, new/edited/deleted messages;
- channels, versioned advertising plans and prices;
- slots, temporary holds, bookings, and conflict prevention;
- campaign requirements, recommendations, quotations, and orders;
- receipt upload and manual finance review;
- per-channel manager approval;
- AI active, AI draft-only, human active, paused, and closed modes;
- delayed replies, message debouncing, idempotency, transactional outbox, retries, audit logs;
- Next.js administration dashboard.

Exclude unless a task explicitly adds them:

- non-Telegram platforms;
- OCR or automatic bank reconciliation;
- automatic manager approval;
- model fine-tuning;
- Kubernetes and microservices;
- unrestricted autonomous publishing;
- covert impersonation of a human employee.

## Technical baseline

- Backend: Python 3.12+, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic.
- Database: PostgreSQL 16+; PostgreSQL is the system of record.
- Async work: Celery with RabbitMQ; Redis for cache, debounce, rate limits, and short-lived coordination.
- AI: provider abstraction, structured outputs, narrow tool interfaces; LangGraph only for resumable conversational workflows.
- Frontend: Next.js App Router, TypeScript strict mode.
- Files: S3-compatible object storage using private objects and short-lived signed URLs.
- Local environment: Docker Compose.
- Observability: structured logs, correlation IDs, metrics, tracing hooks, and error reporting.
- Time: store timestamps in UTC; display and evaluate business schedules using `Asia/Tehran` unless an organization configures another timezone.

## Architecture rules

Start as a modular monolith with separately runnable API, webhook, worker, and scheduler processes. Organize backend code by domain rather than by framework layer.

Expected domains:

`identity`, `organizations`, `accounts`, `channels`, `catalog`, `inventory`, `conversations`, `ai_runtime`, `quotations`, `discounts`, `orders`, `payments`, `approvals`, `advertisements`, `publishing`, `notifications`, `audit`.

Platform-specific code must live behind a `MessagingAdapter`. Business services must use internal IDs and must not depend directly on Telegram payload shapes.

Dependencies flow inward:

1. API and worker entry points call application services.
2. Application services coordinate domain logic and repository interfaces.
3. Infrastructure implements repositories, queues, storage, Telegram, and LLM clients.
4. Domain rules do not import FastAPI, Celery, Telegram libraries, or an LLM SDK.

Avoid premature abstractions. Add an abstraction when required by the current domain boundary, testability, or a second implementation—not because it may someday be useful.

## Data and concurrency invariants

- Every tenant-owned table has `organization_id` unless ownership is reached through an enforced parent relationship.
- Every query and mutation is tenant-scoped and authorization-tested.
- External message events have a unique idempotency constraint based on platform, account, conversation, and external message ID.
- Edited messages preserve revisions; deleted messages are tombstoned rather than silently removed.
- Prices and policies are versioned. Historical quotations retain their original commercial terms.
- Slot availability is decided inside a PostgreSQL transaction. Redis is never the final lock for inventory.
- Conflicting active slot holds/bookings must be rejected by database-backed concurrency control.
- Holds have an expiry and can be released idempotently.
- Each channel in a multi-channel order receives an independent approval record.
- Side effects created with a database state change use a transactional outbox.
- Workers and webhook handlers must tolerate duplicate delivery.
- Money uses integer minor units or `Decimal`, never binary floating point.

## AI runtime contract

Separate decision output from customer-facing text. Validate AI decisions with Pydantic/JSON Schema before executing anything.

Minimum decision shape:

```json
{
  "intent": "string",
  "confidence": 0.0,
  "extracted_requirements": {},
  "missing_fields": [],
  "next_action": "string",
  "requested_tool": null,
  "requires_human": false,
  "risk_level": "low",
  "customer_message": "string"
}
```

AI tools must be narrow, schema-validated, tenant-scoped, and permission-checked. Read tools may return facts. Write tools submit controlled commands such as `request_slot_hold` or `submit_discount_request`; they do not expose arbitrary database mutation.

Use compact context:

- stable system policy;
- account persona and organization policy version;
- structured workflow state;
- tool-returned live facts;
- only relevant approved knowledge passages;
- recent messages plus a summary of older history.

Do not use embeddings for live prices, slots, payment status, or approval status.

## Conversation and delay rules

- Persist an inbound event before acknowledging processing.
- Aggregate rapid messages with a configurable quiet window; default 12 seconds, maximum 45 seconds.
- A meaningful edit invalidates an unsent draft based on the older revision.
- Every pending response stores the conversation version it was generated from.
- Immediately before sending, verify that the version is still current and the conversation is still AI-controlled.
- Human takeover cancels pending AI sends and increments the conversation version.
- Delay depends on intent, working hours, conversation tempo, and complexity; do not use a fixed global random sleep.
- Never hold a worker process asleep for a human-scale delay. Persist `not_before` and schedule resumable work.
- Natural Persian is encouraged, but the product must not claim the AI is a named human employee.

## Security and privacy

- Never commit credentials or real customer data.
- Provide `.env.example` with placeholders only.
- Encrypt sensitive credentials and use secret references in application records.
- Telethon session material, if introduced later, belongs in an isolated adapter with restricted decryption access.
- Receipt objects are private, validated by size/type, and served with short-lived authorization.
- Redact secrets and sensitive receipt/customer data from logs and LLM requests.
- Enforce RBAC in backend services, not only in the UI.
- Audit material reads and all consequential mutations.

## Engineering workflow

Before editing:

1. Read this file and any more-specific `AGENTS.md` in the target directory.
2. Inspect the repository, existing conventions, dependency files, migrations, and tests.
3. State the bounded outcome and identify material ambiguities.
4. Ask only when a missing decision would materially change data integrity, security, or public behavior. Otherwise choose the smallest reasonable implementation and document it.

During implementation:

- Make the smallest coherent change that satisfies the task.
- Preserve unrelated user changes.
- Add migrations for schema changes.
- Keep endpoints thin and domain behavior in services/entities.
- Return stable error codes and safe messages.
- Use explicit state transitions rather than arbitrary status assignment.
- Add idempotency and authorization at side-effect boundaries.
- Do not silently expand the task into later roadmap phases.

Before finishing, run the most relevant available checks:

- targeted unit and integration tests;
- backend formatting/lint/type checks;
- frontend lint/type/build checks when frontend changed;
- migration upgrade from an empty database and, when feasible, downgrade/upgrade checks;
- a minimal smoke test for the changed flow.

If a check cannot run, report the exact reason. Do not claim success based only on code inspection.

## Definition of done

A task is done only when:

- acceptance criteria are implemented;
- relevant tests cover success, authorization failure, validation failure, duplicates, and concurrency where applicable;
- schema and API documentation are updated;
- no secrets or real personal data were introduced;
- changed behavior has been validated;
- remaining limitations and the next dependency are stated clearly.

## Response contract for Codex

At completion, report:

1. Outcome.
2. Important files changed.
3. Validation run and results.
4. Assumptions or unresolved blockers.
5. The next recommended bounded task.

