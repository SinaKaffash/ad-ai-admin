# Codex Implementation Prompts

Use these prompts in order. Start a new Codex task for each numbered prompt. Do not submit the entire file as one task.

Replace bracketed values only when needed. Keep `AGENTS.md` at the repository root before starting.

## Prompt 0 — Repository discovery and implementation plan

```text
Inspect this repository and read every applicable AGENTS.md. Do not modify application code yet.

Goal:
Produce a repository-grounded implementation plan for the Telegram-first AI advertising operations MVP described in the root AGENTS.md.

Required analysis:
- current directory structure, stack, dependencies, scripts, tests, and Docker setup
- existing conventions worth preserving
- missing foundations and technical risks
- proposed module boundaries and dependency direction
- phased implementation order with one verifiable milestone per phase
- decisions that truly require my input

Constraints:
- recommend a modular monolith, not microservices
- PostgreSQL remains the system of record
- deterministic code owns money, inventory, approval, and publishing
- Telegram Business connected bots are primary; do not implement Telethon
- do not invent company pricing, discount, receipt, or approval policies

Output:
Create docs/implementation-plan.md. Include acceptance criteria, expected files/modules, migrations, tests, failure behavior, and security checks for each milestone. Then summarize the plan and ask only the smallest set of blocking questions. Do not implement later phases.
```

## Prompt 1 — Bootstrap the monorepo

```text
Read AGENTS.md and docs/implementation-plan.md. Implement only the repository foundation.

Goal:
Create a locally runnable monorepo containing a FastAPI backend, Next.js TypeScript dashboard, Celery worker, PostgreSQL, Redis, RabbitMQ, and S3-compatible local object storage.

Success criteria:
- documented directory structure with backend domain boundaries
- Docker Compose starts dependencies and applications
- backend health and readiness endpoints distinguish process health from dependency readiness
- frontend has a minimal authenticated-dashboard shell placeholder, without fake business data
- Alembic is initialized
- environment configuration is validated at startup
- .env.example contains placeholders only
- structured logging includes request/correlation IDs
- tests cover health/configuration behavior
- README contains exact setup, migration, test, lint, and shutdown commands

Constraints:
- do not implement business tables or AI behavior yet
- do not add Kubernetes, pgvector, Telethon, or additional platforms
- pin compatible dependency ranges and explain any unusual dependency

Validation:
Run available backend tests, lint/type checks, frontend lint/type/build checks, and a Docker Compose configuration validation. Fix failures within scope. Report anything that cannot run.
```

## Prompt 2 — Organizations, identity, and RBAC

```text
Read AGENTS.md and inspect the current repository. Implement the organization, user, role, permission, and channel-scoped assignment foundation.

Goal:
Provide secure authentication and backend-enforced authorization for Owner, Operations Manager, Channel Manager, Finance Reviewer, Human Support Agent, Content Reviewer, and Auditor roles.

Success criteria:
- migrations and models for organizations, users, roles, permissions, role assignments, and resource assignments
- secure password hashing and session/token strategy appropriate to the existing architecture
- disabled-user and revoked-session handling
- authorization service used by API endpoints, not UI-only checks
- tenant scope cannot be supplied or overridden by untrusted request data
- audit events for login, failed login, role change, and sensitive access
- seed mechanism for development roles/permissions without production passwords
- tests for cross-tenant denial, missing permission, scoped permission, disabled user, and success cases
- OpenAPI contracts and concise documentation

Do not build catalog, messaging, or AI features. Use explicit authorization policies rather than scattered role-name conditionals.
```

## Prompt 3 — Channel catalog and versioned plans

```text
Implement the advertising catalog domain according to AGENTS.md.

Goal:
Authorized staff can manage channels, advertising plans, versioned prices, plan eligibility rules, and content constraints without rewriting historical commercial records.

Success criteria:
- normalized migrations/models and explicit lifecycle states
- prices use Decimal or integer minor units and include currency
- plan versions have validity periods and immutable published versions
- channel/account/organization ownership is enforced
- APIs support create draft, edit draft, publish version, retire, list current, and inspect history
- optimistic concurrency or an equivalent lost-update safeguard
- audit log entries for consequential changes
- tests for version selection by date, invalid intervals, authorization, tenant isolation, and immutable published versions

Do not implement AI recommendations or slot inventory in this task. Document assumptions instead of inventing business prices.
```

## Prompt 4 — Slot inventory and concurrency

```text
Implement slot inventory, holds, reservations, blocks, and explicit state transitions.

Goal:
Prevent two customers from acquiring the same advertising slot, including under concurrent requests and duplicate task delivery.

Success criteria:
- migrations/models for slots, holds, reservations, and blocks
- PostgreSQL-backed conflict prevention; Redis is not the authority
- atomic hold creation with configurable expiry
- idempotent hold release and reservation conversion
- valid transition policy with stable domain error codes
- APIs for availability search, hold, release, reserve, and block with authorization
- concurrency integration test proving only one conflicting hold succeeds
- tests for expired holds, retries, duplicate idempotency keys, tenant isolation, and invalid transitions

Use transactions and database constraints deliberately. Do not solve concurrency using application checks alone. Explain the chosen locking/constraint strategy in docs/inventory.md.
```

## Prompt 5 — Telegram Business webhook adapter

```text
Implement only the Telegram Business connected-bot integration behind the MessagingAdapter boundary.

Goal:
Securely ingest, normalize, deduplicate, and persist new, edited, and deleted business-chat messages, and support controlled outbound text replies.

Success criteria:
- messaging account and business connection persistence
- webhook secret verification and safe payload validation
- raw-event metadata sufficient for diagnosis without logging sensitive payloads unnecessarily
- unique external-event/message constraints
- message revision history for edits and tombstones for deletions
- Telegram-specific types do not leak into domain services
- outbound send uses business connection context and idempotency
- connection disabled/revoked state is handled
- the documented Telegram reply-window limitation is represented and produces a stable failure/escalation result
- fixture-based tests for new, duplicate, edited, deleted, malformed, and unauthorized webhook events
- mocked contract tests for outbound replies

Do not add Telethon. Do not call a real Telegram account in automated tests. Document the manual sandbox verification procedure separately.
```

## Prompt 6 — Unified inbox and human takeover backend

```text
Implement conversation projection, assignments, modes, and human takeover.

Goal:
Dashboard users can view assigned conversations and safely switch among AI_ACTIVE, AI_DRAFT_ONLY, HUMAN_ACTIVE, PAUSED, and CLOSED.

Success criteria:
- conversation/customer/message query APIs with pagination and secure tenant/resource filters
- explicit mode transition service
- takeover cancels pending AI responses and increments a conversation version atomically
- internal notes are never sent to customers or placed in model context unless explicitly allowed
- agent assignment and unread state
- audit events for viewing sensitive conversations, takeover, release, and mode changes
- tests proving pending responses cannot send after takeover or a newer message revision

Implement backend and a minimal functional Next.js inbox for this scope. Preserve established UI patterns. Test authorization and empty/loading/error states.
```

## Prompt 7 — Debounce and delayed-response engine

```text
Implement durable inbound aggregation and delayed outbound response scheduling without adding an LLM yet.

Goal:
Rapid customer messages are grouped, meaningful edits invalidate obsolete work, and scheduled replies send only when their conversation version is current.

Success criteria:
- persisted processing batch and pending response records
- configurable quiet window, default 12 seconds, maximum aggregation 45 seconds
- intent-category delay policy interface with working-hours and Asia/Tehran support
- no worker sleeps for human-scale delays
- last-moment checks for mode, message revision, conversation version, reply window, and cancellation
- idempotent dispatch through Celery
- retries with bounded exponential backoff and dead-letter/failure recording
- tests using controlled clocks for burst messages, edits, cancellation, out-of-hours behavior, duplicates, and retry exhaustion

Use placeholder/template responses in tests. Do not implement the LLM in this task.
```

## Prompt 8 — Commercial workflow

```text
Implement campaign requirements, quotations, discount requests, orders, receipt submission/review, and per-channel manager approvals.

Goal:
Provide the complete human-operated commercial workflow before AI autonomy.

Success criteria:
- explicit state machines and migrations for each aggregate
- quotations snapshot plan version, price, currency, discount, and expiry
- discount submission never equals discount approval
- receipt upload means received-for-review, never payment-confirmed
- finance review records reviewer, time, decision, reason, and expected/observed amount where available
- one approval per order/channel with independent decisions
- transactional outbox for notifications and downstream scheduling events
- private object storage with validated type/size and short-lived access
- APIs and dashboard views for sales, finance review, and approvals
- tests for unauthorized approval, duplicate decisions, stale quotations, partial multi-channel approval, rejected receipt, and idempotent retries

Do not add OCR, automatic payment approval, automatic manager approval, or publication.
```

## Prompt 9 — AI provider and structured decision runtime

```text
Implement an AI provider abstraction and a structured conversational decision pipeline in draft-only mode.

Goal:
Given compact approved context and a customer message batch, produce a schema-validated decision and Persian customer-response draft without executing consequential actions.

Required decision fields:
intent, confidence, extracted_requirements, missing_fields, next_action, requested_tool, requires_human, risk_level, customer_message.

Success criteria:
- provider interface decoupled from one model vendor
- Pydantic schema and strict validation
- prompt registry with immutable versions and rollback metadata
- system policy, account persona, workflow state, live tool facts, approved knowledge, recent messages, and older summary remain distinct context sections
- no raw receipts, secrets, or unrelated customer data enter prompts
- invalid/unsafe output fails closed into human review
- tracing stores model/config/prompt version, latency, token usage, tool decisions, and safe error metadata
- deterministic fake provider for tests
- eval fixtures for ordinary question, missing requirement, discount request, receipt acknowledgment, payment dispute, prompt injection, unavailable slot, and human request

Do not enable autonomous sending. Do not add unrestricted SQL or arbitrary mutation tools.
```

## Prompt 10 — Narrow AI tools and LangGraph workflow

```text
Implement the resumable conversation workflow and the minimum narrow AI tools required for plan discovery, requirements capture, quotation drafting, slot-hold requests, discount requests, receipt attachment, status lookup, and escalation.

Goal:
The graph can pause safely while awaiting customer, finance, or manager input and resume from persisted state without treating graph state as financial or inventory truth.

Success criteria:
- explicit graph states and transition tests
- PostgreSQL-backed checkpoints associated with organization/conversation/workflow versions
- graph nodes call application services through schema-validated tools
- every tool independently authenticates scope, authorization, preconditions, and idempotency
- live plans, prices, slots, payment, and approval states come from application services—not embeddings or prompt memory
- writes create controlled commands; the model cannot choose arbitrary prices/statuses
- bounded tool-loop and safe escalation on repeated failure or low confidence
- tests for pause/resume, duplicate resume event, stale checkpoint, tool rejection, and human takeover

Keep AI_DRAFT_ONLY as the default. Document the graph and its recovery behavior.
```

## Prompt 11 — Controlled autonomous messaging

```text
Enable autonomous sending only for the approved low-risk intent allowlist.

Initial allowlist:
- greeting
- approved FAQ answer
- collection of missing campaign requirements
- explanation of tool-returned plans
- receipt-received acknowledgment
- read-only order status

Goal:
Automatically send safe responses while all discounts, payments, approvals, disputes, custom pricing, and publication remain human-controlled.

Success criteria:
- policy gate evaluates intent, risk, confidence, conversation mode, tool evidence, and account-level feature flag
- account and organization kill switches
- percentage rollout or customer allowlist
- pending-send version checks remain enforced
- a validator catches unsupported price, availability, payment, or approval claims
- low-confidence and policy failures route to draft-only/human review
- audit trail explains why a message was automatically sent or blocked
- tests prove every forbidden category cannot auto-send
- metrics for autonomous rate, takeover, correction, latency, failure, and cost

Do not widen the allowlist. Provide an operator runbook for disabling automation immediately.
```

## Prompt 12 — Transactional publishing handoff

```text
Implement the scheduling and publishing handoff only after payment and every required channel approval are valid.

Goal:
Create idempotent publication jobs through the transactional outbox and a publishing adapter boundary.

Success criteria:
- advertisement and per-channel publication job models
- deterministic readiness service checks payment, approval, booking, content version, and schedule
- no LLM can bypass readiness checks
- outbox dispatcher and idempotent Celery consumer
- retries with backoff, platform error classification, reconciliation, and dead-letter visibility
- duplicate delivery cannot publish twice
- cancellation/rescheduling uses explicit authorized transitions
- mocked adapter tests plus integration tests for duplicate, partial approval, revoked approval, expired booking, and retry exhaustion

Keep actual production publication behind a disabled feature flag. Do not add Telethon unless a separately approved capability analysis proves it is required.
```

## Prompt 13 — Security and production-readiness review

```text
Perform a production-readiness review of the implemented MVP. Fix only clear in-scope defects; document larger redesigns instead of silently expanding scope.

Review:
- tenant isolation and object-level authorization
- authentication/session revocation
- webhook authenticity and replay
- secrets and sensitive log leakage
- prompt injection and tool authorization
- receipt upload security
- SQL/concurrency invariants
- idempotency and transactional outbox
- queue retries, poison messages, and dead letters
- audit completeness
- backup/restore and migration safety
- observability, alerts, runbooks, and kill switches
- dependency and container security

Required output:
- code fixes with regression tests for confirmed defects
- docs/production-readiness.md with severity, evidence, affected files, remediation, owner, and launch blocker status
- exact validation commands and results
- a go/no-go recommendation for a limited pilot, not for unrestricted production

Do not claim compliance certification or security guarantees. Distinguish tested facts from recommendations.
```

## Prompt 14 — Final pilot acceptance test

```text
Validate the MVP as a limited Telegram pilot from end to end.

Required scenario:
1. connected business account receives rapid and edited customer messages
2. messages are deduplicated and aggregated
3. AI extracts requirements and drafts or sends only an allowed response
4. plans and slots come from deterministic services
5. customer selects a plan and receives a temporary hold
6. quotation snapshots commercial terms
7. receipt is stored and marked awaiting review
8. finance reviewer approves it
9. each required channel manager decides independently
10. approved advertisement creates one idempotent scheduled publication job
11. human takeover cancels any pending AI response
12. audit trail reconstructs the complete case

Run automated checks and create docs/pilot-acceptance.md containing pass/fail evidence for every step, unresolved risks, rollback procedure, monitoring checklist, and a recommendation. Do not use real customer data or send to a production account unless explicitly authorized.
```

## Reusable bug-fix prompt

```text
Read all applicable AGENTS.md files. Diagnose and fix this specific failure:

[PASTE ERROR, EXPECTED BEHAVIOR, AND REPRODUCTION]

Requirements:
- reproduce or establish the failing path before editing
- identify the root cause, not only the symptom
- make the smallest coherent fix
- add a regression test that fails before and passes after the fix
- preserve tenant isolation, authorization, idempotency, and state-machine invariants
- run targeted validation and report exact results

Do not refactor unrelated code or weaken tests to make them pass. If the reported expectation conflicts with an invariant or existing contract, stop and explain the conflict.
```

## Reusable review prompt

```text
Review [FILES/PR/MODULE] against AGENTS.md. Do not modify files.

Prioritize concrete defects in:
- correctness and state transitions
- cross-tenant access and authorization
- money and slot concurrency
- duplicate delivery and idempotency
- transaction/outbox boundaries
- prompt/tool safety and data exposure
- queue failure recovery
- missing high-value tests

For each finding provide severity, evidence with file and line, impact, reproduction or failure scenario, and a focused remediation. Do not report stylistic preferences as defects. If no material findings exist, say so and list residual test gaps.
```

