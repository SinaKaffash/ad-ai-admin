# Telegram-first AI advertising operations MVP: implementation plan

## 1. Repository baseline

This plan is grounded in repository commit `2ea7667` (`first commit`) as inspected on 2026-09-07. The repository currently contains only:

- `AGENTS.md`: product boundary, architecture, security, data, concurrency, AI, and delivery rules.
- `CODEX_PROMPTS.md`: an ordered series of implementation tasks from bootstrap through pilot acceptance.

There are no application directories, language or package manifests, lockfiles, migrations, tests, CI workflows, Dockerfiles, Compose files, environment examples, or runtime scripts. There are no more-specific `AGENTS.md` files. Consequently, there is no implemented stack or code style to infer beyond the root instructions, and no application code is modified by this planning task.

Conventions already established and worth preserving:

- Deliver one bounded, independently verifiable milestone at a time, in the order in `CODEX_PROMPTS.md` unless a prerequisite forces a documented adjustment.
- Use a domain-oriented modular monolith with separately runnable API, webhook, worker, and scheduler processes.
- Keep deterministic application services authoritative for money, prices, inventory, discounts, payment review, approvals, and publishing.
- Keep Telegram payloads behind a `MessagingAdapter`; domain and application code use internal identifiers.
- Use explicit state transitions, tenant-scoped repositories, PostgreSQL transactions/constraints, idempotency, and a transactional outbox at side-effect boundaries.
- Default automation to draft-only and fail closed when authorization, state, evidence, or AI validation is uncertain.

## 2. Target architecture

### 2.1 Deployment shape

Build one repository and one backend codebase, not microservices. The same backend package is started through four entry points:

1. `api`: staff-facing REST API.
2. `webhook`: narrow Telegram webhook ingress, separable for scaling and exposure.
3. `worker`: Celery task consumers.
4. `scheduler`: Celery Beat or an equivalent scheduler that enqueues due durable work; it does not hold business truth.

The Next.js dashboard is a separate deployable UI. PostgreSQL 16+ is the system of record. RabbitMQ carries Celery work. Redis is limited to cache, rate limiting, debounce hints, and short-lived coordination. S3-compatible storage contains private receipt/content objects. Local development uses Docker Compose; production deployment remains outside MVP scope.

### 2.2 Proposed repository layout

```text
.
|-- AGENTS.md
|-- CODEX_PROMPTS.md
|-- README.md
|-- .env.example
|-- compose.yaml
|-- docs/
|   |-- implementation-plan.md
|   |-- architecture.md
|   |-- inventory.md
|   |-- telegram-sandbox.md
|   |-- ai-workflow.md
|   |-- automation-runbook.md
|   |-- production-readiness.md
|   `-- pilot-acceptance.md
|-- backend/
|   |-- pyproject.toml
|   |-- alembic.ini
|   |-- migrations/
|   |-- src/ad_ops/
|   |   |-- entrypoints/{api,webhook,worker,scheduler}/
|   |   |-- shared/                 # small shared kernel only
|   |   |-- infrastructure/         # DB/session, config, logging, queue, storage
|   |   `-- domains/
|   |       |-- identity/
|   |       |-- organizations/
|   |       |-- accounts/
|   |       |-- channels/
|   |       |-- catalog/
|   |       |-- inventory/
|   |       |-- conversations/
|   |       |-- ai_runtime/
|   |       |-- quotations/
|   |       |-- discounts/
|   |       |-- orders/
|   |       |-- payments/
|   |       |-- approvals/
|   |       |-- advertisements/
|   |       |-- publishing/
|   |       |-- notifications/
|   |       `-- audit/
|   `-- tests/{unit,integration,contract,fixtures}/
|-- frontend/
|   |-- package.json
|   |-- next.config.*
|   |-- src/app/
|   |-- src/features/
|   |-- src/lib/
|   `-- tests/
`-- scripts/                        # thin developer/CI helpers only
```

Each backend domain should normally contain `domain.py` or a small `domain/` package, `service.py`/`application/`, `ports.py`, and adapters under `infrastructure/` only when needed. Do not generate identical empty layers for every domain. Cross-domain calls go through explicit application interfaces; they do not reach into another domain's ORM model or tables as an informal API.

### 2.3 Dependency direction and transaction ownership

```text
FastAPI/Celery entry points
          |
          v
application services and authorization policies
          |
          v
domain rules + repository/adapter ports
          ^
          |
SQLAlchemy, Telegram, LLM, S3, Redis, RabbitMQ adapters
```

- Domain code imports only standard-library types and deliberately chosen shared value objects. It never imports FastAPI, Celery, Telegram libraries, an LLM SDK, or ORM infrastructure.
- Entry points authenticate, validate transport input, establish request context, and call application services. They do not contain state-transition rules.
- The application service performing a state change owns its PostgreSQL transaction. It writes domain state, audit data required for that action, and outbox records atomically.
- Queue messages contain internal IDs, organization ID, correlation/causation IDs, an event/schema version, and an idempotency key—not full customer or receipt payloads.
- Tenant identity is derived from the authenticated principal or verified connection, never accepted as an authoritative request-body field.
- A minimal shared kernel may contain IDs, UTC clock interfaces, `Money`, stable error types, idempotency metadata, and transaction protocols. Business policy stays in its owning domain.

### 2.4 Initial state and data rules

- Use UUID/UUIDv7-compatible internal identifiers and separate external identifiers. Never use a Telegram ID as a primary key.
- Use timezone-aware UTC `timestamptz`; convert schedules through an organization IANA timezone, defaulting to `Asia/Tehran` only when unset.
- Store money as integer minor units plus ISO currency where currencies have conventional minor units. If the actual business requires nonstandard precision, decide that before catalog migrations; never use `float`.
- Prefer database foreign keys, unique constraints, check constraints, and explicit transition methods over controller-level checks.
- Put `organization_id` directly on tenant-owned tables unless an enforced parent relationship is intentionally used and tenant-scoped joins are unavoidable. Repositories still require organization scope in every operation.
- Use stable machine error codes with safe messages. Preserve internal details in redacted structured logs and failure records, not API responses.

## 3. Missing foundations and principal risks

| Gap/risk | Why it matters | Planned control |
|---|---|---|
| No repository/tooling baseline | Nothing currently runs or validates changes | Phase 1 establishes pinned toolchains, lockfiles, Compose, health checks, lint/type/test commands, and CI-ready scripts |
| Tenant isolation | One missing predicate can expose another organization's data | Request-scoped principal, mandatory organization-aware repositories, object-level policy checks, cross-tenant negative tests, and audit of sensitive reads |
| Authentication choice is undecided | Session/revocation schema and frontend integration differ for local auth versus an IdP | Resolve before Phase 2; do not improvise production credentials or token storage |
| PostgreSQL inventory concurrency | Application-only availability checks permit double sale | Use row locks plus database constraints in one transaction; prove behavior with concurrent PostgreSQL integration tests |
| Expiring holds | A partial index cannot safely use current time as a changing predicate | Lock the slot/allocation row, transition stale holds explicitly, then create/convert allocation; scheduler cleanup improves visibility but is not the correctness boundary |
| Duplicate/reordered Telegram events | Webhooks and queues are at-least-once and edits/deletes can race | Persist raw event envelope first, unique platform/account/conversation/event keys, revision ordering rules, idempotent projections, retry-safe sends |
| Telegram API behavior changes | Connected-business update and reply limitations are external contracts | Verify against current official Telegram Bot API docs during Phase 5, isolate version-specific behavior, and use fixtures/mocked contract tests |
| Long transaction/outbox gaps | A committed order without its follow-up event can stall forever | Write outbox rows in the business transaction; idempotent dispatcher/consumer and reconciliation jobs |
| Sensitive receipt and chat data | Logs, object URLs, and prompts can leak personal/financial data | Private objects, content sniffing and limits, short-lived authorization, metadata-only queues, centralized redaction, prompt allowlisting |
| AI authority confusion | Fluent output can be mistaken for commercial truth | Structured decisions, narrow service tools, evidence-bound claim validator, policy gate, and fail-closed draft/human routes |
| Policy details are intentionally absent | Invented discounts, payment rules, or approval rules would violate the product boundary | Model configurable states/permissions without seeded company rules; require organization-supplied policy data before those workflows are enabled |
| Iranian timezone/calendar expectations | UTC storage is clear, but display calendar, locale, and work-week behavior are not | Keep IANA timezone logic independent from presentation; resolve display/calendar requirements before polishing scheduling UI |
| Audit volume and integrity | Material reads plus mutations can grow rapidly and contain sensitive content | Append-oriented audit schema, structured redacted diffs, retention/export decision before pilot, restricted auditor access |

## 4. Phased implementation plan

The phases below align with Prompts 1–14 in `CODEX_PROMPTS.md`. Each phase produces one milestone that can be accepted before beginning the next. A phase must not seed fabricated business data or implement a later phase's behavior.

### Phase 1 — Runnable monorepo foundation

**Milestone:** A clean checkout can start the FastAPI API/webhook process, Celery worker/scheduler, Next.js dashboard, PostgreSQL, RabbitMQ, Redis, and S3-compatible local storage; health/readiness and documented checks work without business features.

**Expected files/modules:** root `README.md`, `.env.example`, `.gitignore`, `compose.yaml`; backend `pyproject.toml`, lockfile, `alembic.ini`, `migrations/`, configuration/logging/database/queue/storage infrastructure, four entry points, health routes and tests; frontend strict TypeScript/App Router shell, lint/type/build configuration; optional CI workflow after local commands are stable.

**Migrations:** Alembic baseline with no business tables. Validate upgrade on an empty PostgreSQL database. Avoid an artificial "initial schema" migration that later hides ownership of tables.

**Acceptance criteria:**

- Supported Python and Node versions, compatible dependency ranges, lockfiles, and every setup/run/test/lint/type/migration/shutdown command are documented.
- Liveness reports only process health. Readiness independently reports PostgreSQL, RabbitMQ, Redis, and object-store dependencies with safe component status and non-2xx when required dependencies are unavailable.
- Configuration validation fails at startup for missing/invalid required settings. `.env.example` contains placeholders only.
- Logs are structured and propagate/generated correlation IDs without logging secrets.
- The dashboard renders an authenticated-shell placeholder without fake customers, prices, metrics, or workflows.
- `docker compose config`, backend unit tests/lint/type checks, frontend lint/type/build, migration upgrade, and a minimal service smoke test pass.

**Tests:** config acceptance/rejection, liveness independent of dependencies, readiness success/failure, correlation ID propagation, secret-redaction unit tests, frontend empty shell, Compose config validation.

**Failure/security behavior:** fail startup on malformed security-sensitive configuration; readiness failures expose no credentials/connection strings; containers run non-root where practical, use health checks, and do not publish PostgreSQL/RabbitMQ/Redis/S3 ports beyond local development needs. No default production secrets.

### Phase 2 — Organizations, identity, and RBAC

**Milestone:** An authenticated user can access a protected probe only when an explicit tenant/resource authorization policy permits it; cross-tenant, revoked, disabled, and insufficient-scope requests are denied and audited.

**Expected files/modules:** `identity`, `organizations`, and `audit` domain/application/repository code; authentication middleware/dependencies; policy-based authorization service; session/key adapter selected from the approved auth decision; seed command for role/permission definitions; OpenAPI and RBAC docs; minimal frontend sign-in/session handling.

**Migrations:** organizations, users/identities, roles, permissions, role-permissions, organization memberships/role assignments, channel/resource assignments (nullable target reference or explicit scoped assignment design), sessions/refresh credentials if locally owned, audit events. Add unique normalized login identity constraints, revocation/disabled timestamps, FKs, and tenant indexes.

**Acceptance criteria:** predefined roles map to explicit permissions without endpoint role-name conditionals; organization scope comes only from the principal; passwords, if used, are memory-hard hashed; sessions can be revoked; development seeds contain no password; material authentication and authorization events are auditable.

**Tests:** login success/failure, disabled user, revoked session, missing permission, resource-scoped allow/deny, cross-tenant object probing, role mutation authorization, duplicate seed idempotency, audit creation and redaction.

**Failure/security behavior:** return generic authentication failures and stable `AUTHENTICATION_REQUIRED`, `SESSION_REVOKED`, `PERMISSION_DENIED`, or `RESOURCE_NOT_FOUND` semantics without cross-tenant enumeration. Rate-limit login and sensitive endpoints. Never put bearer/session secrets in logs or audit payloads.

### Phase 3 — Accounts, channels, and versioned catalog

**Milestone:** Authorized staff can create a channel and take an advertising plan version from draft to published; a date-based read returns immutable, tenant-correct commercial terms.

**Expected files/modules:** `accounts` for internal messaging account identity only, `channels`, `catalog`; value objects for money/currency and validity intervals; thin CRUD/lifecycle endpoints and dashboard catalog views; catalog history documentation.

**Migrations:** messaging account shell (without Telegram credential payloads), channels, plans, plan versions, price components, eligibility rules, content constraints. Include lifecycle checks, revision number, validity bounds, optimistic concurrency version, publication metadata, and tenant/index constraints.

**Acceptance criteria:** draft create/edit, publish, retire, current-at-date, and history APIs work; published versions are immutable; historical IDs remain resolvable; overlapping/invalid effective intervals follow an explicit non-overlap rule; prices are exact and carry currency; no sample price or discount policy is invented.

**Tests:** selection immediately before/at/after validity boundaries, invalid/overlapping intervals, concurrent draft update/lost-update rejection, immutable published version, tenant isolation, resource assignment authorization, exact-money serialization.

**Failure/security behavior:** stable stale-version and invalid-interval errors; a referenced published version is never edited/deleted; API never trusts organization/channel ownership from the request body. Audit all publication/retirement and price/constraint changes.

### Phase 4 — Slot inventory and concurrency

**Milestone:** Under a real concurrent PostgreSQL test, exactly one of two conflicting hold requests succeeds, and retries with the same idempotency key return the original result.

**Expected files/modules:** `inventory` domain with slot, hold, reservation/booking, and block state machines; repository and transactional service; availability/hold/release/reserve/block APIs; expiry/reconciliation task; `docs/inventory.md` describing lock and constraint strategy.

**Migrations:** slots, holds, reservations/bookings, blocks, command idempotency records as appropriate. Use foreign keys/checks, expiry timestamps, transition metadata, and database-backed conflict protection. The concrete design should favor a lockable discrete slot row with one active allocation constraint; if arbitrary time ranges are required, use PostgreSQL range types and an exclusion constraint after documenting extension/operational impact.

**Acceptance criteria:** availability is calculated from PostgreSQL state; hold creation is atomic and has configurable expiry; stale holds are transitioned while holding the relevant DB lock; release and hold-to-reservation conversion are idempotent; invalid transitions return stable codes; Redis loss cannot permit conflicting ownership.

**Tests:** two-transaction conflict race, duplicate idempotency key with same and different payloads, expired hold replacement, double release, reserve-after-expiry, block conflict, invalid transitions, tenant/resource authorization. Tests must use PostgreSQL, not SQLite, for constraint/concurrency claims.

**Failure/security behavior:** contention returns a retriable/conflict result without leaking the competing customer; transaction rollback leaves no partial hold; idempotency-key payload mismatch is rejected; scheduler failure may leave a stale row visible but cannot permit double allocation. Audit holds, blocks, releases, reservations, and override attempts.

### Phase 5 — Telegram Business messaging adapter

**Milestone:** Signed fixture webhooks for new, edited, and deleted connected-business messages persist one normalized history, duplicates are harmless, and a mocked outbound reply carries the correct business connection context.

**Expected files/modules:** `accounts` connection lifecycle, `conversations` inbound message primitives, `MessagingAdapter` port, Telegram adapter/webhook schemas/client, webhook entry point, outbound idempotency records, fixtures, `docs/telegram-sandbox.md`.

**Migrations:** messaging connections with encrypted-secret references and enabled/revoked state; inbound event envelopes; external conversations/customers mapping; messages, message revisions, deletion tombstones; outbound message attempts/idempotency. Unique constraints cover platform, account/connection, conversation, external event/message/revision identifiers as required by observed update semantics.

**Acceptance criteria:** verify the configured webhook secret before processing; persist the inbound envelope before acknowledging; normalize Telegram-specific shapes at the adapter boundary; preserve edits and deletion tombstones; handle disabled/revoked connections; represent the current Telegram Business reply limitation as deterministic eligibility and stable escalation failure; do not add Telethon or real-account automated tests.

**Tests:** authorized/unauthorized/malformed webhook, new/duplicate/edit/delete, edit/delete before projection, duplicate queue delivery, revoked connection, outbound timeout/retry/idempotency, reply-ineligible result, payload/log redaction. Use official Bot API behavior current at implementation time and record fixture/API-version provenance.

**Failure/security behavior:** reject unauthorized payloads before durable business processing; acknowledge already-persisted duplicates; retry transient processing without duplicating revisions or sends; quarantine/record permanently invalid events safely. Never log webhook secrets, full message bodies by default, or bot tokens.

### Phase 6 — Unified inbox and human takeover

**Milestone:** An authorized assignee can inspect a paginated conversation and atomically take it over; every older pending AI response becomes unsendable.

**Expected files/modules:** `conversations` customer/conversation projection, assignment/unread/query services, explicit mode transition service, sensitive-read audit policy, API endpoints, functional Next.js inbox and conversation view.

**Migrations:** customers, conversations, agent assignments, unread/read markers, internal notes, mode-transition history, conversation version; pending-response cancellation reference if introduced now, otherwise a minimal durable cancellation/version record.

**Acceptance criteria:** modes are exactly `AI_ACTIVE`, `AI_DRAFT_ONLY`, `HUMAN_ACTIVE`, `PAUSED`, `CLOSED` with enumerated allowed transitions; takeover increments version and cancels pending sends in one transaction; internal notes are typed separately and excluded from outbound/model contexts by default; list/detail access respects organization and resource assignment.

**Tests:** pagination/cursor isolation, empty/loading/error UI, scoped assignment, cross-tenant denial, every allowed/forbidden transition, concurrent takeover, sensitive-view audit, internal-note exclusion, older pending response rejected after takeover or revision.

**Failure/security behavior:** transition conflicts return current safe state/version; unauthorized objects do not reveal existence; UI state never substitutes for backend authorization. Failed audit persistence for a transactionally required material action aborts that action.

### Phase 7 — Durable debounce and delayed-response engine

**Milestone:** A clock-controlled test proves a burst is grouped after 12 seconds, never beyond 45 seconds, and a stale/edit-invalidated/taken-over scheduled response cannot send.

**Expected files/modules:** conversation processing-batch and pending-response services, delay policy port, worker/scheduler tasks, outbox dispatcher foundation, controlled clock, placeholder response generator, retry/dead-letter records.

**Migrations:** processing batches, batch-message membership, pending responses with `not_before`, source conversation version/revision, status and cancellation reason; outbox, delivery attempt, and terminal failure/dead-letter tables (or clearly owned equivalents).

**Acceptance criteria:** default quiet window 12 seconds and hard maximum aggregation 45 seconds are configurable within bounds; delays use intent category, organization working hours/timezone, tempo, and complexity through deterministic policy; workers schedule/resume rather than sleep; last-moment mode/version/revision/reply-eligibility checks are mandatory; delivery is idempotent with bounded exponential backoff.

**Tests:** rapid burst, continuous messages hitting maximum, meaningful edit, duplicate delivery, takeover/cancellation, out-of-hours calculation including timezone/DST behavior, stale version, retry then success, retry exhaustion/dead letter, scheduler restart recovery.

**Failure/security behavior:** dependency outage retains durable work and exposes an operational failure; terminal failures route to operator visibility/human handling, never silent drop. Queue payloads remain minimal and redacted. Redis loss may reduce debounce efficiency but cannot lose persisted messages or authorize a send.

### Phase 8 — Human-operated commercial workflow

**Milestone:** A synthetic multi-channel order proceeds through requirement capture, quotation snapshot, receipt awaiting manual review, finance decision, and independent channel decisions, with no automatic payment or approval.

**Expected files/modules:** `quotations`, `discounts`, `orders`, `payments`, `approvals`, `notifications`, object-storage adapter, explicit state machines, APIs and dashboard queues/views for sales/finance/managers.

**Migrations:** campaign requirements; quotation and immutable line snapshots; discount requests/decisions; orders/order lines/channel links; receipt metadata and review decisions; per-order-channel approvals; workflow transition histories; notification outbox records. Store reviewer/actor, timestamps, reason, expected/observed exact amounts where applicable, version, and organization ownership.

**Acceptance criteria:** quotations snapshot plan version, exact price/currency/discount, terms and expiry; discounts are requests until an authorized decision; upload status is `AWAITING_REVIEW`, never payment confirmation; one approval exists per required order/channel and decisions remain independent; all consequential state plus outbox is atomic; objects are private, validated, and accessed only through short-lived authorization.

**Tests:** happy path, invalid/stale quotation, unauthorized/duplicate discount decision, receipt type/size/spoof validation, rejected receipt, finance amount mismatch recording, unauthorized approval, duplicate/conflicting decision, partial multi-channel approval, tenant isolation, outbox rollback and retry idempotency.

**Failure/security behavior:** missing organization policy blocks the relevant transition with a configuration-required result; it never creates a default discount/payment/approval rule. Malware scanning, if unavailable in MVP, must quarantine uploads until the chosen control permits review and be recorded as a pilot risk. Do not expose private object keys/URLs, raw receipts in logs, or receipt contents to the AI.

### Phase 9 — Structured AI runtime in draft-only mode

**Milestone:** A deterministic fake provider passes the required evaluation fixtures and produces a strictly validated, auditable draft; invalid or unsafe output creates human review and executes nothing.

**Expected files/modules:** `ai_runtime` decision schema, provider port/adapters, prompt registry, context builder/redactor, draft service, safe trace metadata, evaluation fixtures/runner. LangGraph is not introduced yet unless resumability is already demonstrably necessary.

**Migrations:** immutable prompt versions and activation/rollback metadata; AI runs/traces with provider/model/config versions, safe token/latency/error metadata, input context references/hashes as privacy permits; draft decision/result records linked to conversation version.

**Acceptance criteria:** required decision fields are strict Pydantic/JSON Schema output; customer text is separate from executable decision data; context sections remain distinct and allowlisted; prices/slots/payment/approval facts are never retrieved from embeddings or model memory; invalid schema, unsupported claims, prompt injection, or provider failure routes to human review; autonomous sending remains disabled.

**Tests:** deterministic fixtures for ordinary question, missing requirement, discount request, receipt acknowledgment, dispute, prompt injection, unavailable slot, and human request; schema extras/types/ranges; secret/receipt/unrelated-customer exclusion; provider timeout/rate limit/malformed output; stale conversation version.

**Failure/security behavior:** fail closed without tool execution or customer send; store safe diagnostics rather than raw secrets/prompts; bound prompt size, provider retries, spend, and latency. Treat model output as untrusted input throughout.

### Phase 10 — Narrow tools and resumable workflow

**Milestone:** A persisted draft-only workflow pauses for a human/customer dependency and resumes exactly once; stale or duplicate resumes cannot repeat a write tool.

**Expected files/modules:** narrow read/command tool schemas and adapters to application services; explicit workflow states; LangGraph adapter only for resumable orchestration; PostgreSQL checkpoint repository; `docs/ai-workflow.md` with graph, authority boundaries, and recovery procedure.

**Migrations:** workflow instances, versioned/checksummed checkpoints, pause/resume events, tool invocations/results with idempotency and safe metadata. Financial/inventory truth remains in owning domain tables, never checkpoint blobs.

**Acceptance criteria:** tools cover only plan discovery, requirements capture, quotation drafting, hold request, discount request, receipt attachment reference, status lookup, and escalation; every call independently checks tenant, permission, preconditions, current version, and idempotency; live facts come from owning services; bounded tool loop escalates on repeated failure/low confidence; default remains `AI_DRAFT_ONLY`.

**Tests:** pause/resume, duplicate resume, stale/tampered checkpoint, unauthorized/cross-tenant tool, idempotency payload mismatch, service rejection, bounded-loop exhaustion, takeover mid-workflow, recovery after worker restart.

**Failure/security behavior:** checkpoint failure cannot mutate business truth; a tool rejection becomes structured non-authority/evidence for the model and human route, not a bypass. Never offer arbitrary SQL, arbitrary status mutation, free-form price input, or raw object access.

### Phase 11 — Controlled autonomous messaging

**Milestone:** Only the fixed low-risk allowlist can pass an evidence-aware policy gate for an enabled pilot account; a test matrix proves all forbidden commercial categories remain draft/human-only.

**Expected files/modules:** deterministic automation policy gate, claim validator, account/organization feature flags and kill switches, rollout/allowlist service, audit explanations, automation metrics, `docs/automation-runbook.md`.

**Migrations:** automation configuration/version, rollout assignment, policy decisions, kill-switch state and audit metadata. Avoid storing a second source of truth for conversation state or commercial facts.

**Acceptance criteria:** initial allowlist is limited to greeting, approved FAQ, missing-requirement collection, explanation of tool-returned plans, receipt-received acknowledgment, and read-only order status; gate checks intent/risk/confidence/mode/evidence/account flag/current version; unsupported price, availability, payment, or approval claims are blocked; organization and account kill switches take immediate effect; last-moment checks remain mandatory.

**Tests:** allowlisted successes with evidence; discounts, payments, approvals, disputes, custom price, hold/reservation, and publication cannot auto-send; false price/availability/status claim; low confidence; missing/stale evidence; kill switch; rollout exclusion; duplicate dispatch; takeover race.

**Failure/security behavior:** uncertainty, validator error, or metrics/audit precondition failure routes to draft/human; never widen the allowlist implicitly. Runbook includes immediate disable, queue containment, draft preservation, verification, and re-enable authorization.

### Phase 12 — Transactional publishing handoff

**Milestone:** An eligible synthetic order creates exactly one disabled/sandbox publication job through the outbox; duplicates, partial/revoked approval, invalid payment, or expired booking cannot publish.

**Expected files/modules:** `advertisements`, `publishing`, deterministic readiness service, `PublishingAdapter` port and non-production/mock Telegram implementation, publication scheduler/consumer/reconciler, dashboard job/dead-letter visibility.

**Migrations:** advertisements and immutable content versions; per-channel publication jobs/attempts; schedule/cancel/reschedule transitions; external publication identifiers; readiness evidence/version; outbox integration and reconciliation state.

**Acceptance criteria:** readiness transaction verifies payment, every channel approval, current booking, content version, schedule, authorization, and feature flag; no LLM entry point exists to bypass it; job creation and outbox event are atomic; consumers are idempotent; retries classify transient/permanent/ambiguous errors; cancellation/rescheduling are explicit authorized transitions; production publishing defaults disabled.

**Tests:** ready path with mock, duplicate event/consumer, partial/revoked approval, rejected/reversed payment state as policy defines, expired booking, stale content, cancellation/reschedule race, ambiguous timeout plus reconciliation, retry exhaustion. Contract tests do not contact a real Telegram account.

**Failure/security behavior:** ambiguous publish results reconcile before retry to prevent duplicate posts; permanent failure/dead letter requires operator action and is audited; credentials stay in secret storage/reference form. Do not implement Telethon.

### Phase 13 — Security and production-readiness review

**Milestone:** `docs/production-readiness.md` provides evidence-backed launch blockers and a limited-pilot go/no-go decision, and every confirmed in-scope critical/high defect has a regression test and fix or an explicit no-go blocker.

**Expected files/modules:** focused fixes only, regression tests, dependency/container scan configuration as justified, operations/security runbooks, production-readiness report with severity/evidence/owner/status.

**Migrations:** only narrowly required corrective migrations; rehearse upgrade from empty and prior schema, and downgrade/forward recovery where safe. Never combine unrelated schema redesign with the review.

**Acceptance criteria:** review tenant/object authorization, revocation, webhook replay, secrets/logs, prompt/tool safety, receipt storage, SQL/concurrency, idempotency/outbox, poison work/dead letters, audit, backup/restore, migration safety, observability/alerts, kill switches, dependencies, and container posture; distinguish tested evidence from recommendation; do not claim certification.

**Tests/checks:** full unit/integration/contract/eval suites; backend lint/type/security checks; frontend lint/type/build; migration rehearsal; Compose validation/smoke; dependency/container scans; restore drill and operational exercises where environment permits. Record exact commands, versions, dates, and unavailable checks.

**Failure/security behavior:** any unresolved tenant escape, double-booking, payment/approval bypass, unauthorized publish, secret exposure, or unrecoverable migration is a pilot no-go. Lower risks have explicit owner, remediation, monitoring, and acceptance decision.

### Phase 14 — Limited-pilot acceptance

**Milestone:** `docs/pilot-acceptance.md` records pass/fail evidence for all twelve steps in the repository's required synthetic end-to-end scenario and gives a rollback-aware limited-pilot recommendation.

**Expected files/modules:** end-to-end fixtures/harness, trace/audit assertions, monitoring checklist, rollback procedure, acceptance report. Use synthetic tenants/customers and sandbox/mocked publication unless a separate authorization permits a real Telegram sandbox.

**Migrations:** none expected. Any discovered schema defect returns to its owning phase as a focused migration with regression coverage.

**Acceptance criteria:** demonstrate connected-account ingestion of rapid/edit messages; dedupe/aggregation; permitted AI draft/send; deterministic plan/slot lookup; temporary hold; quotation snapshot; receipt awaiting review; finance approval; independent channel decisions; one idempotent scheduled publication job; takeover cancellation; reconstructable audit trail.

**Tests/checks:** run the full validated command set plus the end-to-end scenario; capture correlation IDs, state transitions, outbox/job IDs, and redacted audit evidence for each step; execute kill-switch and rollback drills; verify alerts/metrics and absence of real customer data.

**Failure/security behavior:** any failed invariant produces a failed step and no-go/conditional recommendation rather than a manual pass. Do not contact production or use real credentials/data without explicit authorization.

## 5. Cross-phase verification standard

Every phase is complete only when its targeted unit and PostgreSQL integration tests pass, authorization and tenant-negative cases exist, API schemas/docs match behavior, migrations succeed from an empty database and the prior milestone, relevant lint/type/build checks pass, and a minimal smoke path is exercised. Duplicate and concurrency tests are required where the phase introduces side effects. Failures must use stable codes and safe messages; partial database state and silent queue loss are unacceptable.

For schema changes, each migration should be owned by the introducing domain, include indexes/constraints explicitly, and be reviewed for lock duration and rollback/data-backfill behavior. Destructive migrations use expand/backfill/contract stages and are not expected during initial greenfield phases.

## 6. Decisions requiring owner input

No decision blocks this planning deliverable or Phase 1. The smallest decisions that materially affect later integrity, security, or public behavior are:

1. **Authentication authority (required before Phase 2):** use a managed identity provider, or have this application own email/password authentication and revocable sessions? The recommended default for a small controlled pilot is application-owned server-side opaque sessions in secure cookies, unless an existing company IdP must be integrated. This choice changes identity/session schema, secret handling, and frontend flow.
2. **Commercial and review policy package (required before enabling Phases 3/8):** provide supported currencies and monetary precision, quotation expiry semantics, who may request/approve discounts and applicable limits, accepted receipt media/size and malware-review expectations, finance decision rules, and channel approval assignment/revocation rules. The implementation can model configuration and explicit states, but must not invent these values.
3. **Pilot Telegram/operations package (required before manual Phase 5 verification and Phase 11/12 enablement):** identify a non-production Telegram Business account/bot and secret-management method, approved working hours/timezone/calendar presentation, audit/data retention requirements, object-storage environment, and the authorized low-risk rollout population. Automated tests will continue to use fixtures/mocks.

These can be answered just before their stated phase. Until then, implement only neutral infrastructure and keep affected features disabled/fail-closed.

## 7. Immediate next bounded task

Run Prompt 1 from `CODEX_PROMPTS.md`: implement only Phase 1, the runnable monorepo foundation. Do not create business tables, Telegram behavior, AI behavior, or placeholder commercial data during bootstrap.
