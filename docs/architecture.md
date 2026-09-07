# Foundation architecture

The MVP is a modular monolith. `backend/src/ad_ops` is one Python package run through four
process entry points: staff API, Telegram webhook ingress, Celery worker, and Celery scheduler.
The dashboard is a Next.js application. PostgreSQL is the system of record; RabbitMQ carries
Celery work; Redis is non-authoritative short-lived infrastructure; S3-compatible storage holds
private objects.

## Dependency direction

Entry points call application services. Application services coordinate domain rules and ports.
Infrastructure implements those ports. Domain code must not import FastAPI, Celery, Telegram,
SQLAlchemy, or model-provider SDKs. The identity, organizations, audit, catalog, and inventory
modules preserve that direction: application services depend on ports, while SQLAlchemy remains
in persistence adapters and FastAPI remains in entry points.

## Repository map

```text
backend/
  migrations/                 Alembic chain through production-readiness hardening
  src/ad_ops/
    entrypoints/
      api/                     staff HTTP process
      webhook/                 public webhook HTTP process
      worker/                  Celery application
      scheduler/               scheduler boundary marker
    infrastructure/           config, logs, dependency probes, persistence adapters
    shared/                    intentionally minimal shared kernel
    domains/                   identity, organizations, audit, catalog, and inventory boundaries
  tests/                       unit tests plus opt-in PostgreSQL integration tests
frontend/
  src/app/                     strict Next.js App Router inbox
compose.yaml                   local applications and dependencies
```

Health endpoints are exposed by both HTTP processes. `/health/live` checks only whether the
process can answer. `/health/ready` actively checks PostgreSQL, RabbitMQ, Redis, and the private
object-storage bucket and returns `503` when any required dependency is unavailable.
