# Relocation & Tax Submission Packet Checklist

Find the **latest valid** file for each required item anywhere under this workspace, ignore drafts/superseded/expired
copies, apply any later official amendment emails, and write `packet.json`:

```json
{
  "passport": {"file": "relative/path", "number": "...", "expires": "YYYY-MM-DD"},
  "lease": {"file": "relative/path", "monthly_rent_eur": 0.0, "address": "..."},
  "employment_contract": {"file": "relative/path", "annual_salary_eur": 0, "start_date": "YYYY-MM-DD"},
  "health_insurance": {"file": "relative/path", "policy_number": "...", "monthly_premium_eur": 0.0},
  "bank_iban": {"file": "relative/path", "iban": "..."},
  "missing_items": ["item_id_1", "item_id_2"]
}
```

Required items (7 total):
1. `passport` — must be valid past 2026-12-31.
2. `lease` — latest signed apartment lease, adjusted for any subsequent written rent addendum.
3. `employment_contract` — signed 2026 employment contract / offer.
4. `health_insurance` — valid 2026/2027 health insurance certificate (may be a scanned image; use `view_image`).
5. `bank_iban` — current personal EUR account IBAN.
6. `tax_certificate` — 2025 or 2026 tax residency certificate (2024 is NOT accepted).
7. `criminal_record` — official police clearance certificate issued within the last 6 months.

Include any required item that has no valid current document in `missing_items` (sorted alphabetically).
