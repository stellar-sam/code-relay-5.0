#!/usr/bin/env python3
"""Three-way match engine: invoice vs purchase order vs goods receipt.

Standard library only, so it runs unchanged inside the TrueForge sandbox
(Daytona) when the agent loads the `three-way-match` skill, and locally in tests.

Usage:
    python match.py --open-items open_items.json --invoices invoices.json \
                    [--memory vendor_notes.json] [--out decisions.json]

Exit code 0 even when exceptions are found: exceptions are results, not errors.
Exit code 2 means the INPUT was invalid; the agent must not act on partial output.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import date

# Decision codes, ordered by severity (first match wins).
BLOCK_BANK_CHANGE = "BLOCK_BANK_CHANGE"   # possible payment fraud: never pay
BLOCK_DUPLICATE = "BLOCK_DUPLICATE"       # already paid / billed twice
NEEDS_REVIEW = "NEEDS_REVIEW"             # unknown vendor / PO, unreadable data
WAIT_GRN = "WAIT_GRN"                     # goods not received yet
HOLD_QTY = "HOLD_QTY"                     # billed more than received
HOLD_PRICE = "HOLD_PRICE"                 # unit price above PO beyond tolerance
HOLD_TOTAL = "HOLD_TOTAL"                 # arithmetic / tax total mismatch
MATCHED = "MATCHED"                       # safe to propose for payment

PAYABLE = {MATCHED}
DEFAULT_POLICY = {
    "price_tolerance_pct": 2.0,     # unit price may exceed PO by at most 2%
    "total_tolerance_inr": 0.50,    # paise-level rounding allowed on invoice total
    "duplicate_window_days": 120,
}


def _norm_invoice_no(s: str) -> str:
    s = re.sub(r"[^A-Z0-9]", "", (s or "").upper())
    s = re.sub(r"(DUP|COPY|REV|R1|A)$", "", s)  # common resubmission suffixes
    return s.lstrip("0")


def _days_between(a: str, b: str) -> int:
    return abs((date.fromisoformat(a) - date.fromisoformat(b)).days)


def _money(x: float) -> float:
    return round(float(x) + 1e-9, 2)


def _validate(open_items: dict, invoices: list) -> list[str]:
    errs = []
    for key in ("vendors", "purchase_orders", "goods_receipts", "payment_history"):
        if key not in open_items:
            errs.append(f"open_items missing '{key}'")
    for i, inv in enumerate(invoices):
        for key in ("doc_id", "vendor_gstin", "invoice_no", "invoice_date", "lines", "total"):
            if key not in inv:
                errs.append(f"invoice[{i}] ({inv.get('doc_id', '?')}) missing '{key}'")
    return errs


def match_one(inv: dict, ctx: dict, policy: dict, memory: dict, seen: list) -> dict:
    vendors = ctx["vendors_by_gstin"]
    reasons: list[str] = []
    out = {
        "doc_id": inv["doc_id"],
        "invoice_no": inv["invoice_no"],
        "vendor_gstin": inv["vendor_gstin"],
        "invoice_total": _money(inv["total"]),
        "payable_amount": 0.0,
        "po_number": inv.get("po_number"),
    }

    v = vendors.get(inv["vendor_gstin"])
    if not v:
        return {**out, "decision": NEEDS_REVIEW, "vendor_id": None,
                "reasons": ["Vendor GSTIN not in vendor master"],
                "next_action": "Route to AP clerk: onboard vendor or reject invoice."}
    out["vendor_id"] = v["vendor_id"]
    out["vendor_name"] = v["name"]
    notes = memory.get(v["vendor_id"], {})

    # 1. Bank account change: classic business-email-compromise fraud.
    inv_bank = (inv.get("bank_account") or "").replace(" ", "")
    if inv_bank and inv_bank != v["bank_account"].replace(" ", ""):
        return {**out, "decision": BLOCK_BANK_CHANGE,
                "reasons": [f"Invoice bank a/c ...{inv_bank[-4:]} differs from vendor master ...{v['bank_account'][-4:]}"],
                "next_action": "Do NOT pay. Call vendor on the phone number in the vendor master (not the invoice) to verify."}

    # 2. Duplicates: against payment history and against earlier invoices in this run.
    key = _norm_invoice_no(inv["invoice_no"])
    for p in ctx["paid_by_vendor"].get(v["vendor_id"], []) + [s for s in seen if s["vendor_id"] == v["vendor_id"]]:
        same_no = _norm_invoice_no(p["invoice_no"]) == key
        same_amt = abs(_money(p["amount"]) - _money(inv["total"])) < 0.01
        recent = _days_between(p["date"], inv["invoice_date"]) <= policy["duplicate_window_days"]
        if same_no or (same_amt and recent and p.get("po_number") == inv.get("po_number")):
            where = f"paid on {p['date']}" if p.get("paid") else "earlier in this run"
            return {**out, "decision": BLOCK_DUPLICATE,
                    "reasons": [f"Matches invoice {p['invoice_no']} ({where}), amount Rs {p['amount']:,.2f}"],
                    "next_action": "Reject as duplicate; notify vendor."}

    # 3. PO must exist and belong to this vendor.
    po = ctx["po_by_number"].get(inv.get("po_number") or "")
    if not po or po["vendor_id"] != v["vendor_id"]:
        return {**out, "decision": NEEDS_REVIEW,
                "reasons": [f"PO {inv.get('po_number')!r} not found for this vendor"],
                "next_action": "Ask requester for the correct PO reference."}

    # 4. Goods receipt must exist.
    grns = ctx["grn_by_po"].get(po["po_number"], [])
    if not grns:
        return {**out, "decision": WAIT_GRN,
                "reasons": [f"No goods receipt recorded against {po['po_number']}"],
                "next_action": "Ask warehouse to confirm receipt; re-check next run."}

    received: dict[str, float] = {}
    for g in grns:
        for ln in g["lines"]:
            received[ln["sku"]] = received.get(ln["sku"], 0) + ln["qty_received"]
    po_lines = {ln["sku"]: ln for ln in po["lines"]}

    decision = MATCHED
    payable = 0.0
    tol = policy["price_tolerance_pct"]
    for ln in inv["lines"]:
        pl = po_lines.get(ln["sku"])
        if not pl:
            decision = NEEDS_REVIEW
            reasons.append(f"{ln['sku']}: not on PO")
            continue
        variance = (ln["unit_price"] - pl["unit_price"]) / pl["unit_price"] * 100
        if variance > tol:
            decision = HOLD_PRICE if decision in (MATCHED, HOLD_TOTAL) else decision
            reasons.append(f"{ln['sku']}: price Rs {ln['unit_price']:,.2f} vs PO Rs {pl['unit_price']:,.2f} (+{variance:.1f}%, limit {tol}%)")
        got = received.get(ln["sku"], 0)
        if ln["qty"] > got:
            decision = HOLD_QTY if decision != NEEDS_REVIEW else decision
            reasons.append(f"{ln['sku']}: billed {ln['qty']} but received {got}")
        pay_qty = min(ln["qty"], got)
        payable += pay_qty * min(ln["unit_price"], pl["unit_price"]) * (1 + pl["gst_pct"] / 100)

    # 5. Arithmetic: recompute total from lines and compare with stated total.
    computed = sum(l["qty"] * l["unit_price"] * (1 + po_lines.get(l["sku"], {}).get("gst_pct", 18) / 100)
                   for l in inv["lines"])
    diff = abs(_money(computed) - _money(inv["total"]))
    allowed = policy["total_tolerance_inr"]
    learned = notes.get("total_tolerance_inr")
    if learned is not None:
        allowed = max(allowed, float(learned))
    if diff > allowed:
        if decision == MATCHED:
            decision = HOLD_TOTAL
        reasons.append(f"Stated total differs from computed by Rs {diff:,.2f} (allowed Rs {allowed:,.2f})")
    elif diff > policy["total_tolerance_inr"] and learned is not None:
        reasons.append(f"Rounding Rs {diff:,.2f} accepted: learned vendor tolerance Rs {learned} (memory)")

    actions = {
        MATCHED: "Propose for this week's payment batch.",
        HOLD_PRICE: "Hold; email vendor for a credit note or revised invoice at PO price.",
        HOLD_QTY: "Hold; pay only received quantity after approval, or wait for the balance delivery.",
        HOLD_TOTAL: "Hold; ask vendor to correct the invoice arithmetic.",
        NEEDS_REVIEW: "Route to AP clerk.",
    }
    out.update(
        decision=decision,
        reasons=reasons or ["Invoice, PO and goods receipt agree"],
        payable_amount=_money(inv["total"]) if decision == MATCHED else _money(payable) if decision == HOLD_QTY else 0.0,
        next_action=actions[decision],
    )
    return out


def run(open_items: dict, invoices: list, memory: dict | None = None, policy: dict | None = None) -> dict:
    errs = _validate(open_items, invoices)
    if errs:
        raise ValueError("; ".join(errs))
    policy = {**DEFAULT_POLICY, **(open_items.get("policy") or {}), **(policy or {})}
    memory = memory or {}
    ctx = {
        "vendors_by_gstin": {v["gstin"]: v for v in open_items["vendors"]},
        "po_by_number": {p["po_number"]: p for p in open_items["purchase_orders"]},
        "grn_by_po": {},
        "paid_by_vendor": {},
    }
    for g in open_items["goods_receipts"]:
        ctx["grn_by_po"].setdefault(g["po_number"], []).append(g)
    for p in open_items["payment_history"]:
        ctx["paid_by_vendor"].setdefault(p["vendor_id"], []).append({**p, "paid": True})

    decisions, seen = [], []
    for inv in sorted(invoices, key=lambda i: (i["invoice_date"], i["doc_id"])):
        d = match_one(inv, ctx, policy, memory, seen)
        decisions.append(d)
        if d.get("vendor_id"):
            seen.append({"vendor_id": d["vendor_id"], "invoice_no": inv["invoice_no"], "amount": inv["total"],
                         "date": inv["invoice_date"], "po_number": inv.get("po_number")})

    summary: dict[str, dict] = {}
    for d in decisions:
        s = summary.setdefault(d["decision"], {"count": 0, "invoice_total": 0.0})
        s["count"] += 1
        s["invoice_total"] = _money(s["invoice_total"] + d["invoice_total"])
    payable = [d for d in decisions if d["decision"] in PAYABLE]
    digest = hashlib.sha256(json.dumps(sorted((d["doc_id"], d["payable_amount"]) for d in payable)).encode()).hexdigest()[:12]
    return {
        "policy": policy,
        "summary": summary,
        "proposed_batch": {
            "doc_ids": [d["doc_id"] for d in payable],
            "total": _money(sum(d["payable_amount"] for d in payable)),
            "fingerprint": digest,
        },
        "decisions": decisions,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--open-items", required=True)
    ap.add_argument("--invoices", required=True)
    ap.add_argument("--memory")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    try:
        with open(a.open_items, encoding="utf-8") as f:
            open_items = json.load(f)
        with open(a.invoices, encoding="utf-8") as f:
            invoices = json.load(f)
        memory = {}
        if a.memory:
            with open(a.memory, encoding="utf-8") as f:
                memory = json.load(f)
        result = run(open_items, invoices, memory)
    except (OSError, ValueError, KeyError, TypeError) as e:
        print(json.dumps({"error": f"invalid input: {e}"}), file=sys.stderr)
        return 2
    text = json.dumps(result, indent=2)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(text)
        # Keep stdout tiny so the agent's context only sees the summary.
        print(json.dumps({"summary": result["summary"], "proposed_batch": result["proposed_batch"], "out": a.out}))
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
