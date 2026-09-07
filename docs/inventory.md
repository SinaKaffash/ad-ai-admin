# Slot inventory and concurrency

## Inventory unit and ownership

An inventory slot is one pre-defined, indivisible channel interval. This milestone prevents
multiple claims of the same slot; it does not infer that separately-created overlapping intervals
conflict. Slot generation policy and recurring schedules remain an operations decision.

Slots, holds, reservations, blocks, and claims carry `organization_id`. Composite foreign keys
enforce that slots belong to a channel in the same organization and that every hold, reservation,
block, and claim belongs to its slot's organization. API bodies never accept tenant scope.

`holder_reference` is an internal UUID reserved for a future customer, campaign, quotation, or
order reference. It deliberately has no foreign key until the owning commercial domain exists.

## PostgreSQL conflict strategy

`slot_claims` has `slot_id` as its primary key, so PostgreSQL can store at most one authoritative
claim for a slot. The claim identifies exactly one `HOLD`, `RESERVATION`, or `BLOCK`.

Every claim-changing transaction locks in the same order—`inventory_slots` first, then the
current hold when needed—using `SELECT ... FOR UPDATE`. The consistent order prevents deadlocks.
Under concurrent hold attempts:

1. one transaction obtains the slot lock;
2. it expires any stale hold and inserts the unique claim;
3. the competing transaction waits, then observes the committed claim and receives
   `SLOT_UNAVAILABLE`;
4. the primary key remains a final database backstop if a code path ever attempts two claims.

Redis is not read or written by inventory. PostgreSQL state, constraints, and row locks are the
only authority.

## Expiry, transitions, and idempotency

Hold duration is configured with `AD_OPS_INVENTORY_HOLD_TTL_SECONDS` (default 900, allowed range
60–86400 seconds). Holds use `ACTIVE -> RELEASED`, `ACTIVE -> EXPIRED`, or `ACTIVE -> CONVERTED`.
Reservation conversion atomically changes the hold to `CONVERTED`, creates one reservation, and
changes the existing claim from `HOLD` to `RESERVATION`. Released and expired holds remove their
claim. Release is repeat-safe; conversion returns the existing reservation on retry.

Hold, reservation, and block commands require an `Idempotency-Key`. The organization-scoped key
and a deterministic request hash are stored. An exact retry returns the prior result; reuse for a
different request returns `IDEMPOTENCY_KEY_REUSED`. Hold expiry is evaluated against PostgreSQL
records while holding the slot lock—no time-dependent partial index or Redis expiry is trusted.

Blocks are explicit `ACTIVE` records that claim a whole slot. Block-release and reservation
cancellation workflows are intentionally deferred because their authorization and downstream
order semantics are not yet defined.

## API and authorization

- `POST /v1/channels/{channel_id}/slots`
- `GET /v1/channels/{channel_id}/slots/availability?starts_at=...&ends_at=...`
- `POST /v1/slots/{slot_id}/holds`
- `POST /v1/holds/{hold_id}/release`
- `POST /v1/holds/{hold_id}/reservations`
- `POST /v1/slots/{slot_id}/blocks`

Availability requires `inventory.read`. Mutations require `inventory.manage`; either an
organization-wide grant or the exact channel assignment may satisfy the policy. Mutations retain
the existing session/CSRF protections and write their audit event in the same transaction.

Stable transition errors include `SLOT_UNAVAILABLE`, `SLOT_RETIRED`, `HOLD_EXPIRED`,
`HOLD_RELEASED`, `HOLD_ALREADY_CONVERTED`, `HOLD_NOT_ACTIVE`, `IDEMPOTENCY_KEY_REUSED`, and
`REVISION_CONFLICT` where revisioned resources apply.
