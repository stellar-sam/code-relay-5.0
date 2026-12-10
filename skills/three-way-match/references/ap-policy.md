# AP policy (synthetic company)

| Rule | Value | Why |
|---|---|---|
| Unit price tolerance | +2% over PO | Covers freight/rounding on small lines; anything more needs a credit note |
| Invoice total tolerance | Rs 0.50 | Paise-level rounding only, unless a vendor-specific tolerance was approved (memory) |
| Duplicate window | 120 days | Resubmissions with suffixes like -A, /COPY, REV are the common pattern |
| Batch limit | Rs 25,00,000 | Larger runs must be split; each batch is a separate approval |
| Bank change | Never accepted from an invoice or email | Business-email-compromise fraud; verify by phone number on file, then maker-checker in vendor master |
| Partial payment | Received quantity only, after approval | Never pay for goods not received |

Approver: Finance Controller. All irreversible actions are logged in the ERP audit trail.
