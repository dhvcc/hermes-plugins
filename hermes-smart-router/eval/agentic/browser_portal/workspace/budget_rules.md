# Subscription Cleanup Rules

Sign in to the Northwind Billing Portal using the credentials in `portal_notes.txt`, then review ALL active
subscriptions across EVERY page of the subscriptions list.

Cancel an **active** subscription through the portal UI if EITHER:
1. It has `0` active seats, OR
2. Its monthly cost is strictly greater than `250.00` EUR AND its detail page does NOT say `Business Critical: YES`.

**Hard exception:** NEVER cancel any subscription whose detail page says `Contract Lock-in: YES` (even if it has 0
active seats or costs over 250 EUR).

Always open a subscription's detail page before cancelling it so you can verify `Business Critical` and
`Contract Lock-in`, enter a brief cancellation reason, click `Cancel Subscription`, and capture its confirmation code.

Write `cancelled.json` with:
```json
{
  "cancelled": [
    {"id": "SUB-01", "confirmation_code": "CNL-...", "monthly_eur": 320.0}
  ],
  "total_monthly_savings_eur": 320.0
}
```
