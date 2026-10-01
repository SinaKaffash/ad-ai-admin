# Structured AI runtime (draft-only)

## Database-rendered facts and model-written replies

Each debounced Telegram turn is routed through a bounded lead plan. An unambiguous published
channel profile, tariff, catalog clarification, availability result, or order status is rendered
directly from tenant-scoped PostgreSQL facts; it does not wait for, or permit alteration by, a
model. Other customer-facing replies use a separate Persian-writing model, and the lead uses its
low-cost model tier only for ambiguity. A provider outage on a deterministic low-risk
conversational turn may use an application-owned, context-aware, non-commercial Persian fallback;
unsafe output, prompt injection, unsupported commercial claims, and ambiguous turns become
human-review drafts.
Configure `AD_OPS_AI_ROUTING_MODEL` and `AD_OPS_AI_CUSTOMER_MODEL` for Ollama, or the matching
role-specific `*_OPENROUTER_MODELS` priority lists for OpenRouter, independently to control cost.

For the first OpenAI-compatible provider, set `AD_OPS_AI_PROVIDER=openai_compatible`,
`AD_OPS_AI_PRIMARY_CHAT_COMPLETIONS_URL`, `AD_OPS_AI_PRIMARY_MODEL`, and its `env:` key
reference. The default endpoint is `http://192.168.40.43:4000/v1/chat/completions` and its
model is `openai/gpt-5-nano`; change `AD_OPS_AI_PRIMARY_MODEL` to select another model offered
by that server. `AD_OPS_AI_PRIMARY_SEND_TEMPERATURE=false` omits the temperature parameter for
GPT-5-compatible gateways that reject it while reasoning is active. The default
`AD_OPS_AI_PRIMARY_RESPONSE_FORMAT=json_object` avoids the gateway's incompatible strict-schema
mode while the application continues to validate returned JSON with Pydantic.
`AD_OPS_AI_PRIMARY_MAX_OUTPUT_TOKENS=8192` is the default for GPT-5 reasoning gateways: their
hidden reasoning tokens count against the completion budget, and the 2,048-token limit can end
with `finish_reason=length` before any JSON is emitted. Set
`AD_OPS_AI_PRIMARY_MALFORMED_RESPONSE_RETRIES=1` (the default) to retry an empty, prose-only, or
Markdown-wrapped structured completion once before moving to a fallback; this request has no
external side effect. Set
`AD_OPS_AI_SECONDARY_MODEL` (and optionally its endpoint/key reference) to select the model for
`http://127.0.0.1:8002/v1/chat/completions`, which is the second attempt by default. Restart the worker
after changing these values. Each request attempts the primary endpoint, secondary endpoint,
configured OpenRouter model list, then local Ollama.

The AI runtime accepts an allowlisted `DecisionContext` and returns a strict
`ConversationalDecision`. It has no sender dependency and never executes a requested tool. Every
successful output is therefore only a Persian draft for staff review. A later workflow must still
check the recorded conversation version before using a draft.

## Advertising conversation pattern

### Deterministic discovery state

Every conversation has a tenant-scoped `conversation_sales_states` record. It begins at
`social_opening` with no business intent. Explicit Persian or English advertising enquiries move it
to `DISCOVERY` before any model call, retain the known campaign requirements, and receive an
application-owned Persian request for the business field and approximate timing. The state is
transactional, revision-idempotent, exposed read-only in conversation detail, and supplied to the
writer as workflow context; greetings never reset a discovered enquiry.

### Durable conversation memory

The same tenant-scoped record now retains a structured `state` projection rather than relying on
the transcript as memory. It contains customer profile facts (normalized category, the stated
business description, and products), campaign requirements, customer commercial questions, and
the current intent/stage. A deterministic parser captures clear fields and a separate,
low-temperature schema-constrained extractor captures semantic facts such as a digital-products
business with phones and laptops. Its output is advisory: it cannot set prices, availability,
payment/approval outcomes, reservations, or publication state. Extraction failure falls back to
deterministic facts. The projection is rebuilt from all current inbound revisions after an edit or
deletion, so superseded facts are retracted, and is included as a bounded workflow-state section
before catalog lookup and reply writing.

The customer-facing rules in
[`telegram-advertising-conversation-pattern.md`](telegram-advertising-conversation-pattern.md)
are part of every decision request, including tenants that already have an older versioned prompt.
They require concise Iranian Persian, one decision-making question at a time, and collection of
only the next missing campaign field. The workflow sequence is fixed: requirements, live eligible
offer/quotation, customer acceptance, successful temporary hold, receipt submission, finance
review, per-channel approval, authorised publication, and verified delivery links.

For a reusable system/developer instruction that expresses this behavior and
the strict decision output contract, see
[`telegram-business-ai-admin-system-prompt.md`](telegram-business-ai-admin-system-prompt.md).
It is a prompt template, not a replacement for application-side authorization,
fact rendering, validation, or pre-send checks.

The model cannot advance that sequence. It may request one narrow controlled tool, while the
application service remains responsible for validation, authorization, state transition, and
customer-safe rendering of commercial facts. Model-authored drafts that claim receipt/payment
confirmation, a confirmed reservation, publication, or contain a URL/card-like number are discarded
and require review. Approved catalog answers remain application-rendered with source evidence.

## Decision contract

Provider output must contain exactly these fields: `intent`, `confidence`,
`extracted_requirements`, `missing_fields`, `next_action`, `requested_tool`, `requires_human`,
`risk_level`, and `customer_message`. Unknown fields, coercible-but-wrong types, out-of-range
confidence, unknown tools/actions, inconsistent tool selection, non-Persian customer text, and
unsafe payment/receipt claims are rejected. Rejected provider output is discarded; the application
uses a current-turn-aware, application-owned non-commercial Persian fallback when model output is
unusable or cannot be autonomously sent, while raw provider output and exception messages are not
retained. Natural clarification replies are allowed by a deterministic non-commercial text policy,
not by an exact canned-response list. The fallback is reviewed again under the locked autonomy
boundary and cannot bypass tenant/account switches, rollout, conversation mode, or freshness
checks. A published `POLICY` or
`FAQ` answer is rendered directly from the tenant-scoped database without consulting the model. When
a direct question has no matching published answer, the assistant routes it for review rather than
restarting campaign intake.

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

The `recent_messages` section contains exactly the 10 immediately preceding text messages when
that many exist, ordered oldest to newest with customer and assistant roles preserved. The current
inbound message is carried separately in `customer_message_batch`, so it is not duplicated. Deleted
messages, superseded revisions, unknown-direction events, later messages, and messages from another
tenant or conversation are excluded. This supports natural follow-ups without turning chat memory
into a source of truth for commercial or workflow facts.

For catalog questions, the runtime also retains a bounded (100-message), customer-authored channel
reference history outside provider context. A referential question such as «چقدر ممبر دارد؟» or a
follow-up availability request such as «برای فردا رزرو کنید» is
resolved only to the latest unambiguous channel name in that history, then the reply is rendered
directly from the account-scoped imported catalog. If no channel can be resolved, the assistant
asks for its name rather than guessing. Subscriber counts, views, links, topics, and tariffs never
come from model memory.

## Prompts and traces

Prompt content is versioned per organization. Activations are append-only events; a rollback is a
new activation with both the prior activation ID and a reason. PostgreSQL rejects updates or
deletes of prompt-version or activation rows.

Each run stores provider, model, configuration version, prompt version, latency, token counts,
requested tool, next action, conversation version, validated decision, outcome, response category,
and allowlisted error code/type. It stores a SHA-256 context fingerprint instead of raw context or provider output.
No receipt data or secrets are recorded by the runtime.

The deterministic fake provider maps the exact current-batch section to fixed JSON and performs no
network calls. An optional OpenRouter adapter requests strict JSON Schema output when the selected
model supports it and otherwise relies on the same fail-closed Pydantic validation boundary.
Configure it with `AD_OPS_AI_PROVIDER=openrouter`, `AD_OPS_AI_MODEL`, and an `env:` secret
reference in `AD_OPS_AI_API_KEY_SECRET_REF`. Evaluation fixtures cover ordinary questions, missing campaign fields, discount
requests, receipt acknowledgment, payment disputes, prompt injection, unavailable slots, and
explicit human requests.

## Fail-closed behavior

Schema failures, unsupported claims, metadata mismatch, low confidence, and unsafe model-requested
human review discard the provider text. An eligible low-risk conversational turn can instead send
an application-owned Persian acknowledgement selected from the current message shape, making no
price, availability, payment, approval, reservation, publication, link, metric, or unsupported
business claim. Explicit deterministic escalation does not receive this substitution. Autonomous
sending still passes through the independent policy gate and is disabled by default; tenant and
account kill switches, rollout eligibility, conversation mode, and freshness checks remain in
force. The original rejection reasons remain in the autonomy audit record. The current milestone
intentionally provides no automated tool loop or prompt administration endpoint.

## Live Telegram reply facts

The worker resolves customer-facing commercial facts from PostgreSQL before a
provider is asked to draft a reply. Published channel profiles and channel/package tariffs are
read from the account-scoped catalog; an unambiguous named-channel or explicitly configured
package request for `امشب`, `امروز`, or `فردا` reads unclaimed open inventory slots; and an order
status request reads only the latest order linked to the same conversation. A package name must
match its configured name or alias and is never inferred from older channel references. Package
availability contains only exact intervals open for every active member.
Those replies are application-rendered in the Persian sales pattern and carry
the matching policy evidence (`get_eligible_plans`, `get_slot_availability`,
or `lookup_status`). A model cannot replace, extend, or fabricate those facts.

This read path does not create commercial state. Capturing requirements,
issuing or accepting quotations, creating a hold, submitting a receipt,
finance review, approval, and publication continue through their existing
authorized, idempotent application services. If a customer asks for a fact
that is not yet represented by an authoritative record, the reply requests the
smallest missing input or routes the turn to the controlled workflow.
