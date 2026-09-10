# Structured AI runtime (draft-only)

The AI runtime accepts an allowlisted `DecisionContext` and returns a strict
`ConversationalDecision`. It has no sender dependency and never executes a requested tool. Every
successful output is therefore only a Persian draft for staff review. A later workflow must still
check the recorded conversation version before using a draft.

## Decision contract

Provider output must contain exactly these fields: `intent`, `confidence`,
`extracted_requirements`, `missing_fields`, `next_action`, `requested_tool`, `requires_human`,
`risk_level`, and `customer_message`. Unknown fields, coercible-but-wrong types, out-of-range
confidence, unknown tools/actions, inconsistent tool selection, non-Persian customer text, and
unsafe payment/receipt claims are rejected. Rejection returns a fixed human-review decision; raw
provider output and exception messages are not retained.

`requested_tool` is an allowlisted decision value, not an invocation. The list is limited to
approved-knowledge lookup plus the service-backed operations documented in
[`resumable-ai-workflow.md`](resumable-ai-workflow.md). There is no SQL, publishing, payment
approval, advertisement approval, or arbitrary mutation tool.

## Context boundary

Provider requests retain eight independently serialized sections:

1. system policy;
2. account persona;
3. workflow state;
4. live tool facts;
5. approved knowledge passages;
6. recent messages;
7. summary of older history;
8. the current customer message batch.

The context is strict, bounded to 32,000 serialized characters, and rejects credential/token
fields, authorization values, private keys, signed/object URLs, card/bank fields, raw receipt
images, and image data URLs. Live prices, availability, payment state, and approval state belong
only in `live_tool_facts`; callers must obtain them from authoritative tenant-scoped application
tools, never embeddings or model memory. Context assembly from production repositories remains a
separate integration boundary and must preserve tenant scope.

For catalog questions, the runtime also retains a bounded (100-message), customer-authored channel
reference history outside provider context. A referential question such as «چقدر ممبر دارد؟» is
resolved only to the latest unambiguous channel name in that history, then the reply is rendered
directly from the account-scoped imported catalog. If no channel can be resolved, the assistant
asks for its name rather than guessing. Subscriber counts, views, links, topics, and tariffs never
come from model memory.

## Prompts and traces

Prompt content is versioned per organization. Activations are append-only events; a rollback is a
new activation with both the prior activation ID and a reason. PostgreSQL rejects updates or
deletes of prompt-version or activation rows.

Each run stores provider, model, configuration version, prompt version, latency, token counts,
requested tool, next action, conversation version, validated decision, outcome, and allowlisted
error code/type. It stores a SHA-256 context fingerprint instead of raw context or provider output.
No receipt data or secrets are recorded by the runtime.

The deterministic fake provider maps the exact current-batch section to fixed JSON and performs no
network calls. An optional OpenRouter adapter requests strict JSON Schema output when the selected
model supports it and otherwise relies on the same fail-closed Pydantic validation boundary.
Configure it with `AD_OPS_AI_PROVIDER=openrouter`, `AD_OPS_AI_MODEL`, and an `env:` secret
reference in `AD_OPS_AI_API_KEY_SECRET_REF`. Evaluation fixtures cover ordinary questions, missing campaign fields, discount
requests, receipt acknowledgment, payment disputes, prompt injection, unavailable slots, and
explicit human requests.

## Fail-closed behavior

Schema failures, unsupported claims, metadata mismatch, prompt injection, timeouts, and provider
errors produce `human_review_required` with a fixed safe Persian message. Autonomous sending still
passes through the independent policy gate and is disabled by default. The current milestone
intentionally provides no automated tool loop or prompt administration endpoint.
