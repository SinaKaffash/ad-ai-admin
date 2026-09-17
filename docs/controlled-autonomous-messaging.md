# Controlled autonomous messaging

Autonomous delivery is opt-in and limited to seven low-risk intents. New and migrated organizations
and accounts have automation disabled, account rollout is zero percent, and conversations still
default to `AI_DRAFT_ONLY`.

## Authorization path

1. Inbound messages are persisted and debounced as before. Materialization creates an
   `AWAITING_POLICY` response; placeholder text is never sendable.
2. The structured provider produces a validated decision and trace. Application tools reduce live
   results to `ToolEvidence`: a source kind/version and customer-safe text, never a raw receipt,
   credential, or unrestricted tool payload.
3. `AutonomousMessagingService` locks and loads the pending response, organization, account,
   conversation, and customer from PostgreSQL. Model output cannot set these controls.
4. `AutonomyPolicyGate` evaluates the closed intent allowlist, low risk, confidence of at least
   0.85, `AI_ACTIVE` mode, current conversation version, both feature flags, rollout eligibility,
   action shape, evidence, and response claims.
5. An allowed response becomes `PENDING`. A policy failure becomes `DRAFT_ONLY`; high-risk or
   explicit-human output becomes `HUMAN_REVIEW`. Every result records policy version, reason codes,
   rollout bucket, safe evidence references, latency, and cost.
6. Immediately before Telegram delivery, dispatch again locks state and checks the conversation
   version and mode, account/connection eligibility, both kill switches, source revision, and the
   persisted `auto_send` decision. A failed check makes the response stale and records a safe audit
   reason.

The only autonomous intents in policy version `autonomy-v2` are:

- greeting;
- clarification using application-approved conversational replies (including invitations to ask);
- an approved FAQ answer;
- collection of missing campaign requirements;
- explanation of plans returned by the eligible-plans service;
- slot availability returned by the inventory service;
- receipt-received acknowledgment (never receipt or payment validation);
- read-only order status.

FAQ, plan, receipt, and status messages must exactly match customer-safe text emitted by the
corresponding application service. This prevents the model from adding an unsupported price,
availability, payment, or approval claim. Slot availability may be sent only when its exact
customer-safe text is backed by current inventory-service evidence. Discounts, payment
decisions/disputes, approvals, custom pricing, holds, publication, and all unknown intents remain
draft-only or human-reviewed.

Conversational turns such as «یه سوال دارم» use `intent=clarification`, `next_action=answer`
and no tool. This intent accepts only the application-owned texts in `CONVERSATIONAL_REPLIES`;
it cannot be used to bypass evidence checks for factual answers. Runtime instructions include
this contract for existing prompt versions too.

For a low-risk informational question blocked only by missing/mismatched evidence or an invalid
action/claim, the service substitutes an approved clarification or an honest information-unavailable
reply. It re-evaluates the replacement under the same database lock. The original model decision
remains in its trace; authorization records include `SAFE_CLARIFICATION_SUBSTITUTED` and the
original block reasons. The unsupported answer is never sent and no requested tool is executed.
Kill switches, rollout, tenant scope, conversation mode/version, confidence, and human-review gates
cannot be bypassed by substitution. Older reviewed drafts are not automatically replayed.

## Rollout controls

All three conditions are required:

- `organizations.autonomous_messaging_enabled = true`;
- `messaging_accounts.autonomous_messaging_enabled = true`;
- the customer is explicitly allowlisted, or its stable tenant/account/customer hash bucket is
  below `messaging_accounts.autonomous_rollout_percentage`.

The stable bucket prevents a customer moving in and out of a percentage cohort between messages.
The allowlist is tenant/account/customer constrained. A zero-percent rollout plus selected customer
rows is the recommended pilot configuration. Changing a flag does not make an `AI_DRAFT_ONLY`
conversation active; that existing authorized mode transition is separate.

## Audit and metrics

`ai_autonomy_decisions` is the durable explanation for every reviewed response. Audit events record
authorization, policy blocks, last-moment dispatch blocks, successful sends, and terminal delivery
failure without customer text or raw evidence. The bounded metrics recorder exposes:

- `autonomy.rate` and evaluation counts by disposition;
- autonomous sends, takeovers, corrections, and failures;
- cumulative model latency and cost in configured minor units.

The host metrics exporter should scrape/translate the recorder snapshot. Delivery calls the send
and failure hooks directly. Human-takeover and operator-correction entry points must call their
dedicated hooks when those UI actions are wired to the exporter; tenant and customer IDs must not
be metric labels. The existing `CONVERSATION_TAKEN_OVER` audit event remains the durable takeover
count source meanwhile.

## Immediate-disable runbook

If unsafe behavior, incorrect evidence, elevated correction rate, or unexplained cost is observed:

1. Disable the organization switch first. This blocks already-pending messages at the final dispatch
   check; no worker restart is required.
2. If the incident is account-specific, also disable that account and set rollout to zero.
3. Put affected conversations into `AI_DRAFT_ONLY` or use human takeover. These transitions increment
   conversation versions and cancel pending sends.
4. Confirm no due response can pass dispatch, then inspect `AI_AUTONOMOUS_SEND_BLOCKED` and
   `AI_AUTONOMOUS_DISPATCH_BLOCKED` audit events by response ID.
5. Preserve the decision rows and traces for incident review. Do not delete or rewrite them.

Emergency SQL must be run by a database operator in a transaction against an exact, verified UUID:

```sql
BEGIN;
UPDATE organizations
SET autonomous_messaging_enabled = FALSE
WHERE id = '<verified-organization-uuid>';
COMMIT;
```

For one account:

```sql
BEGIN;
UPDATE messaging_accounts
SET autonomous_messaging_enabled = FALSE,
    autonomous_rollout_percentage = 0
WHERE organization_id = '<verified-organization-uuid>'
  AND id = '<verified-account-uuid>';
COMMIT;
```

Verify the affected row count is exactly one. These statements are an operator break-glass path,
not an AI tool; no SQL capability is exposed to the model.

## Recovery

Fix evidence generation or policy code before re-enabling. Start with organization enabled, account
enabled, rollout zero, and a small customer allowlist. Review audit reasons and correction metrics,
then increase percentage deliberately. Responses blocked or made stale are never revived; generate
a new decision against the current conversation version.
