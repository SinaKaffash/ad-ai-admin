# Identity, sessions, and RBAC

## Authentication strategy

The pilot uses application-owned opaque sessions. A successful login sets:

- `ad_ops_session`: random 256-bit-equivalent URL-safe token, `HttpOnly`, `SameSite=Strict`,
  `Secure` outside local HTTP development.
- `ad_ops_csrf`: a separate random token, `SameSite=Strict`; authenticated mutations require
  the same value in `X-CSRF-Token`.

Only HMAC-SHA-256 digests of both values are stored. Passwords use Argon2id with a 64 MiB memory
cost, three iterations, four lanes, and random salts. Login always selects an organization by
slug and requires the user to have an active organization or resource assignment there. Session
validation rechecks expiry, revocation, user disablement, and organization disablement.

Redis limits failed login attempts by a keyed hash of organization/email/client address. Redis
is coordination only; PostgreSQL remains authoritative for identities and sessions. If the
limiter cannot establish whether a login is allowed, login fails closed with
`AUTH_RATE_LIMIT_UNAVAILABLE`.

## Tenant and authorization rules

The authenticated session supplies `organization_id`; request bodies cannot provide or override
it. Application services recheck permissions inside the unit of work performing a protected
mutation. An organization role applies across that organization. A resource assignment applies
only when the policy is evaluated with the exact resource type and ID. It never grants an
organization-wide permission.

Phase 2 permits only `CHANNEL` resource scopes. The `resource_id` is an internal UUID without a
foreign key because the channel table intentionally belongs to Phase 3. Do not expose
channel-scoped assignment creation in an operator flow until the channel service can verify the
target exists in the same organization.

## System roles

The exact permission codes are defined in
`backend/src/ad_ops/domains/identity/permissions.py`; the idempotent mappings live in
`identity/seed.py`.

| Role | Conservative Phase 2 authority |
|---|---|
| Owner | All registered permissions; workflow services will still enforce state transitions |
| Operations Manager | Operational reads/writes, excluding role assignment, finance decisions, channel approval decisions, publication mutation, and audit reads |
| Channel Manager | Assigned-channel catalog/inventory reads and management, channel approval decisions, advertisement and publication reads |
| Finance Reviewer | Organization, order, and payment reads; manual payment review |
| Human Support Agent | Assigned-channel context, conversations, quotations, discount requests, and order reads |
| Content Reviewer | Assigned-channel/order context and advertisement review |
| Auditor | Organization and audit reads only |

Role checks use permission codes, never role-name conditionals. Later domains may add permission
codes, but they must update the seed mapping explicitly and add authorization tests.

## Provisioning

Migrate and seed role definitions first:

```powershell
docker compose exec api alembic upgrade head
docker compose exec api python -m ad_ops.entrypoints.cli.seed_rbac
```

The seed is idempotent and creates no organization, user, or password. Bootstrap the first owner
through an interactive prompt; no password appears in arguments, environment, repository data,
or shell history:

```powershell
docker compose exec -it api python -m ad_ops.entrypoints.cli.bootstrap_owner `
  --organization-slug pilot `
  --organization-name "Pilot Organization" `
  --email owner@example.com `
  --display-name "Pilot Owner"
```

After login, an owner can create another user and grant an organization role. Channel-scoped
grants are supported by the policy service and schema but are intentionally absent from the
public role-grant request until Phase 3 can validate the target channel.

## API surface

- `POST /v1/auth/login`
- `POST /v1/auth/logout`
- `GET /v1/auth/me`
- `GET /v1/organizations/current`
- `GET /v1/identity/roles`
- `POST /v1/identity/users`
- `POST /v1/identity/role-assignments`
- `GET /v1/audit/events`

## Dashboard sign-in

The Next.js dashboard provides `/login` for organization-scoped email/password sign-in. A
successful login stores only the backend-issued cookies; the password is not persisted by the
frontend. The workspace verifies the session through `GET /v1/auth/me`, redirects expired or
missing sessions to `/login`, and signs out through the CSRF-protected logout endpoint.

OpenAPI is served from `/docs`. Authentication failures use safe stable codes; invalid credentials
do not reveal whether the organization or user exists. Login identifiers and client metadata are
keyed hashes in audit/session records. Successful login, failed/denied login, logout, user
creation, role grant, owner bootstrap, and audit-event reads are audited.

## Current limitations

- There is no password reset, email verification, MFA, role-revocation API, or organization
  invitation flow yet. These are pilot launch decisions, not safe assumptions.
- A user record is global so one identity may later receive assignments in multiple organizations;
  every authorization decision remains scoped to the session organization.
- PostgreSQL integration tests require a disposable database supplied as `TEST_DATABASE_URL`.
  Unit tests exercise policy behavior without substituting SQLite for PostgreSQL semantics.
