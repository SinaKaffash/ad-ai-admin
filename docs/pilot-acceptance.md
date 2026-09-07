# Final pilot acceptance

Validation date: 2026-09-07  
Scope: limited Telegram Business pilot, using synthetic fixtures and local sandbox components only  
Verdict: **FAIL / NO-GO**

## Executive result

The application and PostgreSQL integration suites pass after correcting the Windows async
database runner, an inbox RBAC query, and nondeterministic integration-test assertions. All 186
backend tests pass against an isolated local PostgreSQL 18 database; backend lint, formatting,
and source type checks pass; frontend tests, lint, type checks, and production build pass; and a
live migration `base -> head -> 0012 -> head` succeeds.

This is not sufficient evidence for a Telegram pilot. No production account or real customer data
was used, as required, but Docker is unavailable in the validation environment. Consequently the
complete deployed path through Telegram webhook HTTP delivery, RabbitMQ/Celery, Redis, and private
S3-compatible receipt storage was not exercised. There is also no automated, case-centric audit
reconstruction proving that one case can be followed across every domain. Steps 7 and 12 therefore
fail final acceptance. Production publishing and autonomous messaging must remain disabled.

## Test data and safety

- Telegram updates came only from the synthetic JSON fixtures under
  `backend/tests/fixtures/telegram`.
- Users, organizations, channels, prices, receipts, and advertisement content were synthetic.
- Receipt tests used fake/in-memory object storage; no customer receipt was uploaded.
- Publishing tests used the network-free sandbox adapter; no Telegram post was created.
- The PostgreSQL databases listened only on `127.0.0.1:55432` and contained disposable test data.
- No production credential, account, customer, model endpoint, or network publishing adapter was
  configured.

## Required scenario evidence

`PASS` means the required application behavior was exercised at the strongest locally available
boundary. `FAIL` means the final pilot behavior was not demonstrated end to end, even if component
tests passed.

| Step | Result | Evidence | Gap or observation |
|---:|:---:|---|---|
| 1. Connected account receives rapid and edited messages | PASS | `test_fixtures_create_revisions_tombstone_and_deduplicate`, `test_burst_extends_one_durable_batch_but_stops_at_hard_deadline`, and all Telegram adapter fixture tests passed against PostgreSQL. Edits create revisions and advance conversation state. | Synthetic Telegram Business payloads were used; no live sandbox account was authorized. |
| 2. Messages are deduplicated and aggregated | PASS | The persistence tests proved duplicate `(account_id, update_id)` delivery returns the original event, conflicting reuse is rejected, and three rapid messages form one durable batch capped at 45 seconds. `test_new_then_duplicate_fixture_is_idempotent` also passed. | Broker redelivery was simulated at the application boundary, not through RabbitMQ. |
| 3. AI extracts requirements and drafts or sends only an allowed response | PASS | The deterministic decision eval suite, strict-schema tests, unsafe-claim/provider-failure tests, autonomy allowlist tests, and final-send guard tests passed. Unknown, unsafe, stale, disabled, or low-confidence decisions fail closed to draft/human review. | A deterministic fake provider was used. Autonomous messaging remains disabled by default and was not sent over Telegram. |
| 4. Plans and slots come from deterministic services | PASS | Catalog eligibility/versioning tests, inventory authorization/idempotency tests, workflow tool-boundary tests, and `test_tool_rejection_is_safe_and_price_cannot_be_selected_by_model` passed. The model cannot supply a price or mutate availability. | No deployed API/worker smoke test was possible. |
| 5. Customer selects a plan and receives a temporary hold | PASS | PostgreSQL tests `test_only_one_of_two_concurrent_conflicting_holds_succeeds` and `test_repository_idempotency_and_expired_hold_replacement` passed. They prove one winner under conflict, idempotent retry, expiry, and replacement. | PostgreSQL 18 was used; the supported baseline starts at PostgreSQL 16, but version 16 was not separately exercised. |
| 6. Quotation snapshots commercial terms | PASS | `test_full_workflow_snapshots_rejects_receipt_and_approves_channels_independently` passed and asserted stored quotation line prices/currency remain `1000 IRR` and `2000 IRR` while the approved discount produces the expected total. | None at the PostgreSQL application boundary. |
| 7. Receipt is stored and marked awaiting review | **FAIL** | The commercial PostgreSQL test proved the receipt record starts as `AWAITING_REVIEW`; storage unit tests proved MIME/signature/size validation, private ACL, encryption request, tenant-derived key, and short-lived access. | No real S3-compatible store was available, so object creation and database attachment were not demonstrated in one run. Malware scanning/quarantine and orphan cleanup are also not implemented. |
| 8. Finance reviewer approves it | PASS | The full commercial PostgreSQL test proved a rejected receipt returns the order to receipt collection and a separately submitted receipt can be manually approved with reviewer, expected amount, observed amount, currency, reason, and timestamp. | Authorization is covered by service tests; no dashboard/API smoke was run. |
| 9. Each required channel manager decides independently | PASS | The commercial PostgreSQL test proved unauthorized review is denied, the first channel approval yields `PARTIALLY_APPROVED`, duplicate decisions are rejected, and the second independent approval yields `APPROVED`. Publishing readiness tests reject pending or revoked approval. | The fixture uses one authorized reviewer for two channel-scoped decisions; distinct real manager sessions were not smoke-tested. |
| 10. Approved advertisement creates one idempotent scheduled publication job | PASS | `test_job_and_outbox_are_idempotent` passed against PostgreSQL and proved one job/outbox handoff for duplicate scheduling. Consumer tests proved duplicate queue delivery publishes once; revoked readiness, expiry, retries, ambiguity, reconciliation, and dead-letter behavior passed. | No RabbitMQ dispatch occurred and the production Telegram publishing adapter is intentionally absent. This pass covers safe job creation, not real publication. |
| 11. Human takeover cancels pending AI response | PASS | `test_takeover_atomically_cancels_pending_response` passed against PostgreSQL: takeover increments conversation version, assigns the actor, cancels the pending response, and makes final-send authorization fail. Stale edited-message and workflow-resume tests also passed. | None at the PostgreSQL application boundary. |
| 12. Audit trail reconstructs the complete case | **FAIL** | Code inspection and tests show durable webhook events/message revisions, commercial transitions/outbox rows, AI decision/send events, takeover events, publication transitions, and material receipt-read audit events. Audit reads are tenant/permission scoped. | There is no acceptance test or case-timeline query that follows one synthetic case through all 11 preceding steps and asserts ordered, linked, complete events. Correlation/causation continuity across all domains is therefore unproven. Audit rows also lack database-enforced append-only/tamper-evident storage and an export/retention policy. |

Result: **10 passed, 2 failed**. Both failures block a final pilot claim because the requested
scenario is conjunctive.

## Defects found and corrected during validation

1. Online Alembic and async PostgreSQL tests could not run on Windows because psycopg rejects the
   default Proactor event loop. The migration runner and test harness now select the compatible
   Windows selector loop.
2. Conversation permission checks constructed an invalid SQLAlchemy `Exists.join(...)` expression.
   The query now joins inside a real `SELECT` wrapped by `EXISTS`, restoring backend-enforced inbox
   authorization and takeover.
3. The conflicting Telegram replay fixture accidentally reused the same synthetic payload hash,
   so it could not prove conflict rejection. Its fingerprint now includes the changed message.
4. Three PostgreSQL tests depended on detached ORM instances, invalid slot timestamps, or unordered
   row order. The assertions now respect database invariants and deterministic ordering.

No schema change was required.

## Automated validation record

Commands ran on 2026-09-07 from the repository root unless another directory is shown.

| Check | Result |
|---|---|
| `TEST_DATABASE_URL=postgresql+psycopg://...@127.0.0.1:55432/pilot_acceptance_test python -m pytest backend/tests -q` | PASS — 186 passed in 22.14 seconds; no skips |
| `python -m ruff check --no-cache backend/src backend/tests backend/migrations` | PASS |
| `python -m ruff format --check --no-cache backend/src backend/tests backend/migrations` | PASS — 163 files already formatted |
| `python -m mypy --config-file backend/pyproject.toml backend/src/ad_ops` | PASS — 102 source files |
| Online Alembic `upgrade head`, `downgrade 0012_transactional_publishing`, `upgrade head`, `current` against an empty local database | PASS — current revision `0013_production_readiness (head)` |
| `npm test` from `frontend` | PASS — 3 passed |
| `npm run lint` from `frontend` | PASS |
| `npm run typecheck` from `frontend` | PASS |
| `npm run build` from `frontend` | PASS — `/` and `/_not-found` generated |
| `docker compose config`, Compose startup, dependency readiness, Celery/RabbitMQ/Redis/S3 smoke, and live Telegram sandbox | NOT RUN — Docker executable and authorized Telegram sandbox account were unavailable |

The first sandboxed frontend build failed with `spawn EPERM`; rerunning the same build with
permission to spawn Next.js workers passed. An initial full strict mypy run including tests exposed
pre-existing test-typing debt (61 errors); the configured production source-package check passed.

## Unresolved risks

1. The deployed multi-process path has not been exercised. Queue routing, retries, Redis debounce,
   S3 behavior, process restarts, and readiness under real dependencies may differ from fakes.
2. There is no case-centric audit reconstruction contract or completeness assertion.
3. Receipt malware scanning/quarantine, retention/deletion, and orphan-object reconciliation are
   absent. Do not accept real receipt files until this is resolved or explicitly risk-accepted.
4. No backup/restore drill, RPO/RTO evidence, or destructive migration rollback rehearsal exists.
5. Metrics are process-local; queue/outbox age, dead letters, rejected webhooks, receipt failures,
   audit gaps, and kill-switch state have no proven exporter/alerts/paging path.
6. Production Telegram publication is deliberately unavailable. Enabling the flag without a
   separately reviewed adapter fails closed; it does not complete the pilot scenario.
7. No production TLS ingress/WAF, dependency/container scan, backend lock/SBOM, or image-digest
   pinning was validated here.
8. Full strict typing of the test tree currently reports 61 errors. Runtime tests pass, but this
   weakens refactor safety in test code.

## Rollback procedure

### Pilot incident containment

1. Disable organization-level and account-level autonomous messaging. Confirm both values from
   authoritative storage; do not rely on a UI-only indication.
2. Put affected conversations in `HUMAN_ACTIVE` or `PAUSED`. This increments conversation versions
   and cancels pending AI sends. Verify cancelled/stale counts before resuming workers.
3. Keep `AD_OPS_PRODUCTION_PUBLISHING_ENABLED=false`. Stop publication outbox dispatch/consumer
   processes if publication state is uncertain. Do not retry `RECONCILING` or ambiguous jobs.
4. Stop webhook ingress only if duplicate/unsafe processing continues; preserve PostgreSQL,
   RabbitMQ, object storage, and logs for reconciliation.
5. Reconcile pending response IDs, outbox IDs, publication job IDs, external Telegram IDs, and
   audit/correlation IDs before any manual resend or publication.

### Deployment rollback

1. Record the active application version, migration revision, queue depth, oldest outbox age, and a
   database backup checksum before changing the release.
2. Deploy the last validated application artifact. This acceptance change adds no migration, so no
   database downgrade is needed to roll it back.
3. If reverting the existing `0013_production_readiness` migration is independently required,
   stop writers, back up first, run `alembic downgrade 0012_transactional_publishing`, and verify
   schema/version and interrupted-send state before starting the prior artifact. Never restore over
   the pilot database; restore only into a separately created database and reconcile first.
4. Start API/webhook processes before workers, confirm readiness, then start scheduler/workers with
   autonomy and production publishing still disabled.
5. Run the synthetic smoke case and compare counts/state transitions before admitting pilot traffic.

## Monitoring checklist

- [ ] API and webhook liveness are healthy; PostgreSQL, RabbitMQ, Redis, and object storage readiness
  are all healthy.
- [ ] Webhook authentication failures, payload-limit failures, replay conflicts, duplicate ratio,
  and ingest latency are within the agreed thresholds.
- [ ] No open processing batch is older than its 45-second hard deadline.
- [ ] Pending AI responses are current-version, due work is draining, and no `SENDING` record exceeds
  the configured recovery timeout.
- [ ] Organization/account autonomy switches and rollout/allowlist values match the approved pilot
  configuration; kill-switch changes alert immediately.
- [ ] Inventory conflict rate, active-hold age, expired-hold cleanup, and booking/slot mismatch are
  visible.
- [ ] Receipt upload failures, awaiting-review age, private-object access, and orphan-object count are
  reviewed; real receipt intake stays disabled until the security decision is recorded.
- [ ] Finance-review and per-channel approval queues have named owners and age thresholds.
- [ ] Commercial and publishing outbox depth/oldest age are bounded; repeated delivery remains
  idempotent.
- [ ] Publication `RETRY_WAIT`, `RECONCILING`, and `DEAD_LETTER` states page an operator; ambiguous
  outcomes are never automatically retried.
- [ ] Audit volume and required event classes are present for each synthetic case, timestamps are
  sane, and correlation/causation identifiers can be followed across services.
- [ ] Structured logs contain correlation IDs and no receipt contents, credentials, signed URLs,
  customer secrets, or raw model prompts.
- [ ] Backup age/checksum and the date/result of the latest isolated restore drill meet approved
  RPO/RTO.

## Recommendation and next gate

**NO-GO for the final Telegram pilot.** Keep autonomous messaging, real receipt intake, and
production publishing disabled.

The next bounded task is to add one disposable Compose/staging acceptance test that drives a
synthetic Telegram webhook through RabbitMQ/Celery and Redis, uploads a synthetic receipt to
private MinIO, executes finance and two separately scoped channel-manager decisions, creates and
consumes exactly one sandbox publication job, performs takeover cancellation, and asserts a single
ordered case timeline. Re-run it after a backup/restore drill and monitoring/kill-switch alert
test. A conditional pilot GO requires all 12 steps to pass with captured staging evidence.
