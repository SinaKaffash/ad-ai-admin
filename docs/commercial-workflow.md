# Human-operated commercial workflow

The commercial workflow is deliberately deterministic and human-operated. It does not invoke an
LLM, inspect receipt contents with OCR, approve money automatically, approve channels
automatically, or create publication work.

## State flow

```text
requirements READY
  -> discount PENDING -> APPROVED | REJECTED
  -> quotation ISSUED -> ACCEPTED (only before expiry)
  -> order AWAITING_RECEIPT
  -> receipt AWAITING_REVIEW
  -> finance APPROVED -> PAID_PENDING_APPROVAL
       | REJECTED     -> AWAITING_RECEIPT
  -> channel approvals PENDING -> APPROVED | REJECTED (one per channel)
  -> order PARTIALLY_APPROVED | APPROVED | REJECTED
```

Quotation lines copy the published plan-version ID, channel, name, exact integer price, currency,
applied discount, and final amount. Order lines copy those terms again, so later catalog changes
cannot alter historical commercial records. A discount request is always created as `PENDING`; a
separately authorized reviewer records its decision.

Receipt submission validates a PDF/PNG/JPEG signature, declared MIME type, and configured size
limit before writing an encrypted private S3 object. Database state becomes `AWAITING_REVIEW`, not
paid. Finance review records reviewer, timestamp, decision reason, expected amount, optional
observed amount, and currency. Access uses an authorized, short-lived signed URL; API responses do
not expose object keys. Malware scanning is not implemented in this milestone; private storage plus
finance-authorized, time-limited access is the quarantine boundary and the absence of scanning
remains a pilot risk.

Each order gets one approval row for each distinct quotation channel. Decisions are independently
locked and permission-checked. Duplicate decisions are rejected. Any rejection rejects the order;
some approvals yield `PARTIALLY_APPROVED`; all approvals yield `APPROVED`.

Every transition writes append-only transition history and a tenant-owned `notification_outbox`
record in the same PostgreSQL transaction. Outbox payloads contain internal IDs only. Consumers
must use the outbox idempotency key when notification and downstream scheduling adapters are added.

Receipt settings:

- `AD_OPS_RECEIPT_MAX_BYTES` (default 5 MiB, maximum 20 MiB)
- `AD_OPS_RECEIPT_ACCESS_TTL_SECONDS` (default 300, maximum 900)
