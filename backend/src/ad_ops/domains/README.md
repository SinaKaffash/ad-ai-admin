# Domain boundary

This directory is reserved for the domain-oriented modules used by the application:

`identity`, `organizations`, `accounts`, `channels`, `catalog`, `inventory`,
`conversations`, `ai_runtime`, `quotations`, `discounts`, `orders`, `payments`,
`approvals`, `advertisements`, `publishing`, `notifications`, and `audit`.

The bootstrap intentionally creates no business-domain packages or tables. When a domain is
introduced, its rules and ports remain independent of FastAPI, Celery, Telegram, SQLAlchemy,
and model-provider SDKs. Entry points call application services; infrastructure implements the
ports owned by the application/domain boundary.

