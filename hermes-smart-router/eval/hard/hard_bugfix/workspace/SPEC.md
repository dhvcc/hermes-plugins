# PayCore Engineering Specification & Incident Reports

## Spec Requirements
1. **Money & Split Allocation (`paycore/money.py`)**
   - `convert(amount, from_ccy, to_ccy, rates)`: uses `Decimal` with `ROUND_HALF_EVEN` to 2 decimal places (`0.01`).
   - `allocate_split(total, weights)`: splits a `Decimal` total across integer weights with exact penny conservation (`sum(parts) == total`).
     Remainder cents (after floor-truncating each share to `0.01`) are distributed `+0.01` each to the shares with the largest fractional remainders (ties broken by lowest index).
2. **Idempotency Store (`paycore/idempotency.py`)**
   - Strictly tenant-isolated: identical `request_id` from different `tenant_id` values MUST NOT collide or return another tenant's response.
   - Concurrency-safe: if multiple threads call `execute_once(tenant_id, request_id, fn)` simultaneously for the same `(tenant_id, request_id)`, `fn` MUST execute at most once and all callers receive its result.
   - If `fn()` raises an exception, the key must NOT stay permanently stuck as in-progress or failed (subsequent retries may run `fn` again).
3. **Ledger & Cache (`paycore/ledger.py`)**
   - Double-entry transfers (`post_transfer(tx_id, debit_acct, credit_acct, amount)`): debit account balance cannot go below `Decimal('0.00')` unless `allow_overdraft=True`.
   - On validation failure or overdraft rollback, BOTH ledger entries AND `_balance_cache` must remain completely unchanged (no poisoned cache!).
   - Partial refunds (`refund(orig_tx_id, refund_tx_id, amount)`): cumulative refunds for an original transaction MUST NOT exceed the original transaction's amount.
4. **Webhook Verifier (`paycore/webhook.py`)**
   - HTTP header lookup for `X-PayCore-Signature` and `X-PayCore-Timestamp` MUST be case-insensitive.
   - Reject timestamps outside `±300` seconds of current UTC epoch (`now_utc`, NOT local naive time).
   - Replay protection: once a valid `(tenant_id, event_id)` is accepted, any duplicate delivery of the same `(tenant_id, event_id)` must raise `ReplayError`, while the same `event_id` for a *different* tenant is allowed.
   - Invalid signatures must NOT poison the replay cache.
5. **Retry Queue (`paycore/retry.py`)**
   - Never mutate the caller's `job` dict or `job["headers"]` dict in place when injecting `X-Attempt`.
   - HTTP `429` (Too Many Requests) and `5xx` are retryable; other `4xx` are non-retryable.
   - If a `429` response includes a numeric `Retry-After` header, wait at least `float(Retry-After)` seconds before the next attempt (via the injected `sleep` function).

## Open Production Incidents
- **INC-401**: Customers report duplicate charges during double-click bursts AND one enterprise tenant briefly saw another tenant's cached receipt payload when both used `req-001`.
- **INC-402**: After a declined overdraft transfer, `get_balance()` kept reporting the decremented balance until restart. Also finance caught a double partial refund exceeding the original charge, and 3-way invoice splits lose 1 cent on EUR settlements.
- **INC-403**: Partner webhooks over HTTP/2 (lowercased headers) fail signature verification, and partner API `429` bursts drop jobs immediately while corrupting caller header dicts.
