# Unified inbox and human control

The inbox is a projection over normalized messaging records. PostgreSQL owns customer identity,
conversation mode and version, active assignment history, per-user read receipts, internal notes,
and pending AI response state. API clients never provide an organization identifier; tenant scope
comes exclusively from the authenticated principal.

## Modes and transitions

Supported modes are `AI_ACTIVE`, `AI_DRAFT_ONLY`, `HUMAN_ACTIVE`, `PAUSED`, and `CLOSED`.
New conversations default to `AI_DRAFT_ONLY`; autonomous delivery requires an explicit controlled
transition to `AI_ACTIVE`.
Ordinary conversations may move among modes, but a closed conversation can only reopen under
human control. Entering `HUMAN_ACTIVE` must use the takeover endpoint so assignment and pending
response cancellation occur in the same locked transaction. Returning from human control to
`AI_ACTIVE` or `AI_DRAFT_ONLY` must use release, which also releases the active assignment.

Every meaningful inbound message revision or deletion advances `conversation.version`. A pending
AI response records that version plus its source message revision. Immediately before sending, a
worker must call `authorize_ai_send`; changed control, conversation version, source revision, or
source deletion makes the response stale. Takeover increments the version and changes every
pending or sending AI response to `CANCELLED` atomically.

## API

- `GET /v1/conversations` lists `mine`, `unassigned`, or `all`, with optional mode and UUID cursor.
- `GET /v1/conversations/{id}` returns paginated current message revisions and internal notes.
- `GET /v1/conversations/customers/{id}` returns a tenant-scoped customer projection.
- `PUT /v1/conversations/{id}/assignment` assigns an active organization member or releases it.
- `POST /v1/conversations/{id}/read` updates only the current user's read receipt.
- `POST /v1/conversations/{id}/notes` creates an internal note.
- `POST /v1/conversations/{id}/takeover` acquires human control and assigns the actor.
- `POST /v1/conversations/{id}/release` returns control to an AI mode.
- `PUT /v1/conversations/{id}/mode` performs other explicit mode transitions.

All reads require `conversation.read`; mutations require `conversation.manage` and CSRF
protection. Assignment targets must be enabled users with active organization membership. List,
conversation-detail, customer-detail, assignment, note, takeover, release, and mode actions are
audited without copying message or note content into the audit record.

Internal notes have no outbound path. They default to `allow_in_model_context=false`; the narrow
model-context repository query returns only notes explicitly opted in. Dashboard detail responses
show notes to authorized staff, while customer reply commands accept only their explicit text body.
