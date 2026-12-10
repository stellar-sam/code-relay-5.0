---
name: three-way-match
description: Match supplier invoices against purchase orders and goods receipts, detect duplicates and bank-account changes, and propose a payment batch. Use for any accounts-payable invoice check.
---

# Three-way match

Deterministic matching beats LLM judgement for money. Never decide a match "by reading";
always run the script and act on its output.

## Run
```bash
python /opt/tfy/skills/three-way-match/scripts/match.py \
  --open-items /tmp/ap/open_items.json \
  --invoices   /tmp/ap/invoices.json \
  --memory     /tmp/ap/vendor_notes.json \
  --out        /tmp/ap/decisions.json
```
- stdout is a short summary (counts per decision + proposed batch with `fingerprint`). Full
  per-invoice detail is in `decisions.json`: read it with code, not into context.
- Exit 0: results (exceptions are normal results). Exit 2: invalid input → stop and report.

## Inputs
- `open_items.json`: output of the `export_open_items` tool, unchanged.
- `invoices.json`: array from the Extractor: `doc_id, vendor_gstin, invoice_no, invoice_date,
  po_number, bank_account, total, lines[{sku, qty, unit_price, gst_pct}]`.
- `vendor_notes.json`: output of `get_vendor_notes` (learned tolerances). Optional.

## Decisions (first rule that fires wins)
| Code | Meaning | Agent action |
|---|---|---|
| BLOCK_BANK_CHANGE | bank a/c on invoice ≠ vendor master | `raise_fraud_alert`; never pay |
| BLOCK_DUPLICATE | same invoice no. (after normalising suffixes) or same amount+PO already paid/billed | hold, email vendor |
| NEEDS_REVIEW | unknown vendor/PO or SKU not on PO | hold for a human |
| WAIT_GRN | no goods receipt | hold, re-check live with `get_goods_receipts` |
| HOLD_QTY | billed qty > received qty | hold; payable = received qty only |
| HOLD_PRICE | unit price > PO price + tolerance (2%) | hold, ask for credit note |
| HOLD_TOTAL | stated total ≠ computed total beyond tolerance | hold or ask human about rounding |
| MATCHED | all agree | include in batch |

See `references/ap-policy.md` for tolerances and the reasoning behind each rule.
