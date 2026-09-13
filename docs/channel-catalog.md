# Channel catalog and versioned plans

## Ownership and authorization

Messaging accounts, channels, plans, and versions carry `organization_id`. Composite foreign
keys prevent a channel from referencing another tenant's account and prevent plans or versions
from crossing tenant boundaries. API request bodies never accept organization scope. Account
creation requires `account.manage`; channel creation requires organization-level
`channel.manage`; existing channel and catalog operations accept either an organization grant or
an exact `CHANNEL` resource grant.

Accounts are internal `TELEGRAM_BUSINESS` ownership records only. They contain no bot token,
connection secret, webhook, or Telegram payload. Those belong to the later messaging integration.

## Plan lifecycle and versioning

A plan is `ACTIVE` or `RETIRED`. A plan version is `DRAFT` or `PUBLISHED`:

- creating a plan creates version 1 as its sole draft;
- only drafts can be replaced through the edit endpoint;
- publishing locks the plan row, rejects overlapping published validity periods, and makes the
  version immutable;
- creating another draft copies the latest version into a new version number;
- retiring a plan records a timestamp and prevents new drafts or publication while retaining all
  historical versions.

Validity is a half-open UTC-aware interval: `valid_from <= at < valid_to`; a missing `valid_to`
means open-ended. Current lookup also respects the plan retirement timestamp. Clients send the
current `revision` for edits, publication, new-version creation, and retirement. Stale revisions
receive `REVISION_CONFLICT` and must be reloaded.

## Commercial representation

Prices are non-negative 64-bit integer minor units plus an uppercase three-letter currency code.
The API does not assume which currencies the company supports or how many minor digits each uses;
operators must supply already-normalized minor units under the organization's future commercial
policy. No prices, discounts, eligibility values, or content rules are seeded.

Eligibility rules are version-owned key/operator/value records. Operators are `EQUALS`, `IN`,
`GTE`, and `LTE`; only `IN` accepts multiple values. Content constraints are version-owned
key/value/unit records. Keys and values are deliberately policy-neutral strings until the company
defines its catalog vocabulary. Downstream code must treat unknown keys as ineligible rather than
guessing semantics.

## API

- `POST /v1/accounts`
- `POST /v1/channels`; `PATCH /v1/channels/{channel_id}`
- `POST /v1/channels/{channel_id}/plans`
- `POST /v1/plans/{plan_id}/versions`
- `PATCH /v1/plan-versions/{version_id}`
- `POST /v1/plan-versions/{version_id}/publish`
- `POST /v1/plans/{plan_id}/retire`
- `GET /v1/channels/{channel_id}/plans/current?at=...`
- `GET /v1/plans/{plan_id}/history`

All mutations require the existing session and CSRF protections. Consequential changes write an
audit event in the same PostgreSQL transaction. Stable failures distinguish missing resources,
invalid validity, overlap, immutable publication, retired state, and revision conflicts.

Slot inventory, quotation snapshots, AI recommendations, Telegram credentials, and automatic
interpretation of eligibility/content keys are outside this milestone.

## Channel packages

A channel package is an explicit, ordered group of active channels belonging to one messaging
account. Packages have normalized names and aliases for deterministic customer lookup, an
optimistic revision, and `ACTIVE` or `RETIRED` state. They do not carry an independent price or
discount: customer-facing totals are derived only from current published member-plan versions and
are shown only when every member has the same plan code in one currency.

Package reads are returned only when the caller has `catalog.read` for every member. Creation,
editing, and retirement require `catalog.manage` for every current and proposed member, and this
authorization is rechecked before idempotent replay. Availability requires `inventory.read` for
every active member and reports only exact slot intervals common to all members; it never creates a
hold or reservation.

- `GET /v1/packages`; `POST /v1/packages`
- `GET /v1/packages/{package_id}`; `PUT /v1/packages/{package_id}`
- `GET /v1/packages/{package_id}/availability?starts_at=...&ends_at=...`
