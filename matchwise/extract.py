"""Invoice text -> structured fields.

In the TrueForge agent, the Extractor sub-agent does this with the LLM. This
deterministic parser is used by the offline simulator and as a validator: any
extraction (LLM or regex) must pass `validate()` before it reaches the matcher.
"""
from __future__ import annotations

import re


class ExtractionError(ValueError):
    pass


FIELD = {
    "vendor_name": r"Supplier\s*:\s*(.+)",
    "vendor_gstin": r"Supplier GSTIN\s*:\s*([0-9A-Z]{15})",
    "invoice_no": r"Invoice No\s*:\s*(\S+)",
    "invoice_date": r"Invoice Date\s*:\s*(\d{4}-\d{2}-\d{2})",
    "po_number": r"PO Reference\s*:\s*(PO-\d{4}-\d+)",
    "total": r"TOTAL \(INR\)\s*:\s*([\d.]+)",
    "bank_account": r"A/c\s+(\d{9,18})",
}
LINE = re.compile(r"^([A-Z0-9-]{3,})\s*\|\s*(.+?)\s*\|\s*(\d+)\s*\|\s*([\d.]+)\s*\|\s*(\d+)%\s*\|\s*([\d.]+)\s*$", re.M)


def parse(doc_id: str, text: str) -> dict:
    if "OCR quality: LOW" in text:
        raise ExtractionError(f"{doc_id}: low-quality scan, refusing to guess fields")
    out: dict = {"doc_id": doc_id}
    for k, pat in FIELD.items():
        m = re.search(pat, text)
        if not m:
            raise ExtractionError(f"{doc_id}: field '{k}' not found")
        out[k] = m.group(1).strip()
    out["total"] = float(out["total"])
    out["lines"] = [{"sku": m[0], "desc": m[1], "qty": int(m[2]), "unit_price": float(m[3]),
                     "gst_pct": int(m[4]), "amount": float(m[5])} for m in LINE.findall(text)]
    validate(out)
    return out


def validate(inv: dict) -> None:
    """Cheap self-checks that catch hallucinated or partial extractions."""
    if not inv.get("lines"):
        raise ExtractionError(f"{inv['doc_id']}: no line items")
    for ln in inv["lines"]:
        if abs(ln["qty"] * ln["unit_price"] - ln.get("amount", ln["qty"] * ln["unit_price"])) > 0.05:
            raise ExtractionError(f"{inv['doc_id']}: line {ln['sku']} qty x rate != amount")
    sub = sum(l["qty"] * l["unit_price"] for l in inv["lines"])
    if not (sub <= inv["total"] <= sub * 1.30):
        raise ExtractionError(f"{inv['doc_id']}: total {inv['total']} implausible for sub-total {sub:.2f}")
