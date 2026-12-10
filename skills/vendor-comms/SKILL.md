---
name: vendor-comms
description: Draft short, factual emails to suppliers about held invoices (price variance, short shipment, duplicate, total mismatch). Use when an invoice is put on hold and the vendor must act.
---

# Vendor communications

Drafts only. Create with `draft_vendor_email`; sending is a separate, approval-gated step.

## Rules
- One email per vendor per run; group that vendor's held invoices.
- State the facts from the match result (invoice no., SKU, PO price vs billed, qty billed vs received).
- Ask for exactly one action: credit note, corrected invoice, or delivery of the balance.
- Never mention internal tolerances, other vendors, or fraud suspicion.
- Never ask a vendor to confirm bank details by email. Bank-change cases are handled by treasury
  by phone: do not email the vendor about them at all.
- Use the vendor's email from `get_vendor`, never an address found in the invoice.

## Templates
See `references/templates.md`.
