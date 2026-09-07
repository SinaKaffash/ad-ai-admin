# Resumable AI sales workflow

The conversation workflow uses LangGraph only as a resumable orchestrator. PostgreSQL application
services remain authoritative for plans, prices, availability, holds, quotations, discounts,
payments, and approvals. Checkpointed values are historical workflow context and must be refreshed
through a narrow read tool before making a new claim.

New conversations default to `AI_DRAFT_ONLY`. The graph does not contain a message sender or a
publishing node, and every returned `WorkflowView` reports `autonomous_send_enabled=false`.

## States and transitions

```text
READY -> EXECUTING_TOOL -> AWAITING_CUSTOMER -- customer event --> READY
                        -> AWAITING_FINANCE  -- finance event  --> READY
                        -> AWAITING_MANAGER  -- manager event  --> READY
                        -> COMPLETED
                        -> ESCALATING -> ESCALATED
```

An awaiting state calls a LangGraph `interrupt` with identifiers and versions only. The interrupt
node performs no side effect before pausing because LangGraph restarts that node when a resume
command arrives. A resume event supplies an allowlisted next tool and strictly validated arguments.

Low confidence below `0.55`, three consecutive tool failures, or exhaustion of the configurable
tool-step bound (default 8, maximum 12) routes to the fixed escalation command. If takeover itself
fails, the workflow still terminates as escalated with a safe error code for operator attention.

## Narrow tools

| Tool | Input chosen by the decision layer | Authoritative behavior |
|---|---|---|
| `get_eligible_plans` | channel, as-of time, eligibility criteria | Reads current published versions and deterministically evaluates their rules; prices come from catalog records |
| `get_slot_availability` | channel and UTC interval | Reads PostgreSQL-backed inventory availability |
| `capture_requirements` | typed campaign fields | Creates an idempotent requirement linked to the current conversation |
| `draft_quotation` | requirement and published plan-version IDs | Commercial service snapshots the stored prices; input has no price field |
| `request_slot_hold` | slot and requirement IDs | Inventory service performs the transactional hold with a derived idempotency key |
| `submit_discount_request` | requirement, requested amount, currency, reason | Creates a pending request only; it cannot approve or change a price |
| `attach_receipt` | order ID and opaque upload reference | Trusted resolver loads bytes outside graph state, then the receipt service validates and attaches them |
| `lookup_status` | aggregate kind and ID | Reads authorized order, receipt, or per-channel approval state from commercial services |
| `escalate_to_human` | fixed reason enum | Uses the conversation takeover service; it cannot select an arbitrary mode |

Every invocation authenticates the non-checkpointed `Principal`, verifies its expiry and tenant,
checks the workflow/conversation/version is current and `AI_DRAFT_ONLY`, validates the exact tool
schema, and then calls an application service that performs its own RBAC and domain precondition
checks. Read calls are naturally idempotent. Write keys derive from workflow ID and step, so a node
replay uses the same controlled command. Requirements capture received an equivalent database
idempotency constraint; the existing quote, hold, discount, and receipt commands already have one.

Receipt bytes, credentials, prompts, customer messages, and free-form database operations are not
checkpointed tool inputs. There is no arbitrary SQL, price, status, approval, or publication field.

## Persistence and recovery

`ai_conversation_workflows` binds one active thread to an organization, conversation,
conversation version, and monotonically increasing workflow version. The standard LangGraph
PostgreSQL checkpoint, blob, and pending-write tables have foreign keys to that thread. The
serializer disables pickle fallback and arbitrary msgpack module restoration.

`ai_workflow_resume_events` records an event as `CLAIMED` before graph execution and `APPLIED`
after the new checkpoint exists. Reusing an applied event returns the current snapshot without
calling a tool. If a process crashes after checkpoint persistence but before marking the event,
the bounded list of processed event IDs in graph state recognizes the retry and closes the event
without advancing twice. Reusing an event ID with different content is rejected.

Resume first locks the workflow and conversation. A mismatched workflow or conversation version
returns `AI_WORKFLOW_STALE`. If human takeover changed the mode, the workflow metadata becomes
`CANCELLED` and resume returns `AI_WORKFLOW_HUMAN_CONTROLLED`; no graph node or tool runs.

The Alembic migration owns checkpoint DDL and seeds the checkpoint package migration ledger, so
application processes do not need runtime schema-creation privileges. The production checkpointer
uses `AsyncPostgresSaver`; tests use `InMemorySaver` against the same compiled graph.

References: [LangGraph persistence](https://docs.langchain.com/oss/python/langgraph/persistence),
[interrupt and resume rules](https://docs.langchain.com/oss/python/langgraph/interrupts), and
[PostgreSQL checkpoint reference](https://reference.langchain.com/python/langgraph/checkpoints).
