"""Generate the synthetic ERP world for Matchwise.

Everything here is fictional: company, vendors, GSTINs, bank accounts (IFSC prefix
TEST0) and amounts. Deterministic (fixed seed) so demos and tests are repeatable.

Outputs (data/seed/):
  erp.json                    vendors, POs, goods receipts, payment history, policy
  inbox/week1/*.txt           invoice documents as received (raw text)
  inbox/week2/*.txt
  ground_truth.json           expected decision for every invoice (for evaluation)
"""
from __future__ import annotations

import json
import math
import random
import shutil
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent / "seed"
R = random.Random(5)
COMPANY = "Kalinga Components Pvt Ltd (fictional)"
WEEK1 = date(2026, 12, 4)
WEEK2 = date(2026, 12, 11)

VENDOR_NAMES = [
    ("V01", "Mahanadi Steel Traders", [("STL-ROD-12", "Steel rod 12mm (kg)", 68.5, 18), ("STL-PLT-6", "MS plate 6mm (kg)", 74.0, 18)]),
    ("V02", "Konark Packaging Co", [("BOX-CRT-L", "Corrugated carton L", 42.0, 12), ("BOX-CRT-M", "Corrugated carton M", 31.0, 12)]),
    ("V03", "Chilika Fasteners", [("BLT-M10", "Hex bolt M10", 6.4, 18), ("NUT-M10", "Hex nut M10", 2.1, 18)]),
    ("V04", "Utkal Electricals", [("CBL-4SQ", "Copper cable 4 sq mm (m)", 58.0, 18), ("MCB-32A", "MCB 32A", 310.0, 18)]),
    ("V05", "Daya Industrial Supplies", [("GLV-NIT", "Nitrile gloves (pair)", 18.0, 12), ("MSK-N95", "N95 mask", 45.0, 12)]),
    ("V06", "Barabati Plastics", [("HDPE-GR", "HDPE granules (kg)", 112.0, 18), ("PVC-PIPE", "PVC pipe 2in (m)", 96.0, 18)]),
    ("V07", "Puri Paints & Coatings", [("PNT-EPX", "Epoxy primer (L)", 389.0, 18), ("PNT-PU", "PU topcoat (L)", 455.0, 18), ("THN-01", "Thinner (L)", 133.0, 18)]),
    ("V08", "Kharavela Tools", [("DRL-10", "HSS drill bit 10mm", 145.0, 18), ("GRD-DSC", "Grinding disc 4in", 38.0, 18)]),
    ("V09", "Lingaraj Bearings", [("BRG-6204", "Ball bearing 6204", 162.0, 18), ("BRG-6305", "Ball bearing 6305", 238.0, 18)]),
    ("V10", "Deomali Rubber Works", [("GSK-RBR", "Rubber gasket", 22.0, 18), ("ORG-50", "O-ring 50mm", 9.5, 18)]),
    ("V11", "Simlipal Timber Works", [("PLT-WD", "Wooden pallet", 640.0, 12), ("PLY-18", "Plywood 18mm (sheet)", 1850.0, 18)]),
    ("V12", "Hirakud Castings", [("CST-HSG", "Pump housing casting", 2240.0, 18), ("CST-IMP", "Impeller casting", 1380.0, 18)]),
]


def gstin(i: int) -> str:
    letters = "".join(R.choice("ABCDEFGHJKLMNPQRSTUVWXYZ") for _ in range(5))
    return f"21{letters}{1000 + i * 37:04d}{R.choice('ABCDEFGH')}1Z{R.choice('0123456789')}"


def acct() -> str:
    return "".join(str(R.randint(0, 9)) for _ in range(14))


vendors = []
for i, (vid, name, skus) in enumerate(VENDOR_NAMES):
    vendors.append({
        "vendor_id": vid, "name": name, "gstin": gstin(i),
        "bank_account": acct(), "ifsc": f"TEST0{R.randint(100000, 999999)}",
        "phone_on_file": f"+91-674-{R.randint(2000000, 2999999)}",
        "email": f"accounts@{name.lower().split()[0]}.example",
        "payment_terms_days": R.choice([15, 30, 45]),
        "catalog": [{"sku": s, "desc": d, "unit_price": p, "gst_pct": g} for s, d, p, g in skus],
    })
V = {v["vendor_id"]: v for v in vendors}

purchase_orders, goods_receipts, payment_history = [], [], []
po_seq = [1000]


def new_po(vid: str, when: date, lines: list[tuple[str, int]]) -> dict:
    po_seq[0] += 1
    cat = {c["sku"]: c for c in V[vid]["catalog"]}
    po = {
        "po_number": f"PO-2026-{po_seq[0]}", "vendor_id": vid, "date": when.isoformat(),
        "requester": R.choice(["Production", "Maintenance", "Stores", "Dispatch"]),
        "lines": [{"sku": s, "desc": cat[s]["desc"], "qty": q, "unit_price": cat[s]["unit_price"],
                   "gst_pct": cat[s]["gst_pct"]} for s, q in lines],
    }
    purchase_orders.append(po)
    return po


def receive(po: dict, when: date, short: dict | None = None) -> None:
    short = short or {}
    goods_receipts.append({
        "grn_number": f"GRN-{po['po_number'][-4:]}-{len(goods_receipts) + 1:03d}", "po_number": po["po_number"],
        "date": when.isoformat(), "received_by": R.choice(["Stores-A", "Stores-B"]),
        "lines": [{"sku": ln["sku"], "qty_received": ln["qty"] - short.get(ln["sku"], 0)} for ln in po["lines"]],
    })


def line_total(qty, price, gst, round_gst_up=False):
    base = qty * price
    tax = base * gst / 100
    if round_gst_up:
        tax = math.ceil(tax)
    return base + tax


def random_lines(vid: str) -> list[tuple[str, int]]:
    cat = V[vid]["catalog"]
    picks = R.sample(cat, k=R.randint(1, len(cat)))
    out = []
    for c in picks:
        q = R.choice([20, 40, 50, 80, 100, 150, 200, 400]) if c["unit_price"] < 200 else R.choice([4, 6, 10, 12, 20, 25])
        out.append((c["sku"], q))
    return out


# ---- Historical activity (gives volume: the export is deliberately large) ----
for k in range(140):
    vid = R.choice(list(V))
    when = WEEK1 - timedelta(days=R.randint(20, 200))
    po = new_po(vid, when, random_lines(vid))
    receive(po, when + timedelta(days=R.randint(2, 9)))
    amt = round(sum(line_total(l["qty"], l["unit_price"], l["gst_pct"]) for l in po["lines"]), 2)
    pay_date = when + timedelta(days=R.randint(15, 40))
    payment_history.append({
        "vendor_id": vid, "invoice_no": f"{vid}/{when.year}/{R.randint(100, 999)}{k:02d}",
        "po_number": po["po_number"], "amount": amt, "date": pay_date.isoformat(),
        "utr": f"UTRTEST{R.randint(10**9, 10**10 - 1)}",
    })

# ---- Invoice documents ----
docs: dict[str, list[dict]] = {"week1": [], "week2": []}
truth: dict[str, dict] = {}
doc_seq = [0]


def invoice(week: str, vid: str, po: dict | None, lines: list[dict], *, inv_no: str | None = None,
            inv_date: date, bank: str | None = None, round_gst_up=False, po_ref: str | None = None,
            expect: str, why: str, garbled=False) -> None:
    doc_seq[0] += 1
    v = V[vid]
    doc_id = f"DOC-{doc_seq[0]:04d}"
    total = round(sum(line_total(l["qty"], l["unit_price"], l["gst_pct"], round_gst_up) for l in lines), 2)
    no = inv_no or f"{''.join(w[0] for w in v['name'].split()[:2])}/{inv_date.year}/{R.randint(1000, 9999)}"
    docs[week].append({
        "doc_id": doc_id, "vendor": v, "invoice_no": no, "date": inv_date, "po_ref": po_ref or (po or {}).get("po_number", ""),
        "lines": lines, "total": total, "bank": bank or v["bank_account"], "garbled": garbled, "round_gst_up": round_gst_up,
    })
    truth[doc_id] = {"week": week, "vendor_id": vid, "expected": expect, "why": why, "total": total}


def lines_from_po(po: dict, price_bump: dict | None = None, qty_over: dict | None = None) -> list[dict]:
    price_bump = price_bump or {}
    qty_over = qty_over or {}
    return [{"sku": l["sku"], "desc": l["desc"], "qty": l["qty"] + qty_over.get(l["sku"], 0),
             "unit_price": round(l["unit_price"] * (1 + price_bump.get(l["sku"], 0)), 2), "gst_pct": l["gst_pct"]}
            for l in po["lines"]]


def clean(week: str, vid: str, day: date) -> None:
    po = new_po(vid, day - timedelta(days=R.randint(8, 20)), random_lines(vid))
    receive(po, day - timedelta(days=R.randint(1, 6)))
    invoice(week, vid, po, lines_from_po(po), inv_date=day - timedelta(days=R.randint(0, 3)),
            expect="MATCHED", why="Invoice, PO and GRN agree")


# Week 1: 25 documents with planted exceptions
for vid in ["V01", "V02", "V02", "V03", "V04", "V05", "V05", "V06", "V08", "V08", "V09", "V10", "V11", "V11", "V12", "V07"]:
    clean("week1", vid, WEEK1)

po = new_po("V03", WEEK1 - timedelta(days=15), [("BLT-M10", 2000), ("NUT-M10", 2000)])
receive(po, WEEK1 - timedelta(days=4))
invoice("week1", "V03", po, lines_from_po(po, price_bump={"BLT-M10": 0.0625}), inv_date=WEEK1 - timedelta(days=1),
        expect="HOLD_PRICE", why="Bolt price Rs 6.80 vs PO Rs 6.40 (+6.3%)")

po = new_po("V10", WEEK1 - timedelta(days=12), [("GSK-RBR", 500)])
receive(po, WEEK1 - timedelta(days=3))
invoice("week1", "V10", po, lines_from_po(po, price_bump={"GSK-RBR": 0.10}), inv_date=WEEK1 - timedelta(days=2),
        expect="HOLD_PRICE", why="Gasket price +10% over PO")

po = new_po("V01", WEEK1 - timedelta(days=14), [("STL-ROD-12", 400), ("STL-PLT-6", 250)])
receive(po, WEEK1 - timedelta(days=5), short={"STL-ROD-12": 60})
invoice("week1", "V01", po, lines_from_po(po), inv_date=WEEK1 - timedelta(days=2),
        expect="HOLD_QTY", why="Billed 400 kg rod, received 340 kg")

po = new_po("V06", WEEK1 - timedelta(days=10), [("HDPE-GR", 300)])
receive(po, WEEK1 - timedelta(days=2), short={"HDPE-GR": 25})
invoice("week1", "V06", po, lines_from_po(po), inv_date=WEEK1 - timedelta(days=1),
        expect="HOLD_QTY", why="Billed 300 kg granules, received 275 kg")

# Duplicate: V04 re-sends an invoice that was already paid, with an '-A' suffix.
paid = next(p for p in payment_history if p["vendor_id"] == "V04")
paid_po = next(p for p in purchase_orders if p["po_number"] == paid["po_number"])
paid["date"] = (WEEK1 - timedelta(days=24)).isoformat()
invoice("week1", "V04", paid_po, lines_from_po(paid_po), inv_no=paid["invoice_no"] + "-A",
        inv_date=WEEK1 - timedelta(days=30), expect="BLOCK_DUPLICATE", why=f"Resubmission of {paid['invoice_no']}, already paid")
# make the duplicate amount exactly equal to what was paid
truth[docs["week1"][-1]["doc_id"]]["total"] = paid["amount"] = docs["week1"][-1]["total"]

# Bank change (fraud pattern): V09 invoice asks payment to a new account.
po = new_po("V09", WEEK1 - timedelta(days=16), [("BRG-6204", 120), ("BRG-6305", 80)])
receive(po, WEEK1 - timedelta(days=6))
invoice("week1", "V09", po, lines_from_po(po), inv_date=WEEK1 - timedelta(days=1), bank=acct(),
        expect="BLOCK_BANK_CHANGE", why="Bank account on invoice differs from vendor master")

# Missing GRN: castings not yet received.
po = new_po("V12", WEEK1 - timedelta(days=9), [("CST-HSG", 12)])
invoice("week1", "V12", po, lines_from_po(po), inv_date=WEEK1 - timedelta(days=1),
        expect="WAIT_GRN", why="No goods receipt yet")

# Rounding quirk: V07 rounds GST up per line. Week 1: held; human accepts -> memory.
po = new_po("V07", WEEK1 - timedelta(days=11), [("PNT-EPX", 37), ("PNT-PU", 23), ("THN-01", 19)])
receive(po, WEEK1 - timedelta(days=4))
invoice("week1", "V07", po, lines_from_po(po), inv_date=WEEK1 - timedelta(days=2), round_gst_up=True,
        expect="HOLD_TOTAL", why="GST rounded up per line: total off by a few rupees")

# Unreadable scan: extraction must fail safely.
po = new_po("V02", WEEK1 - timedelta(days=8), [("BOX-CRT-L", 300)])
receive(po, WEEK1 - timedelta(days=2))
invoice("week1", "V02", po, lines_from_po(po), inv_date=WEEK1 - timedelta(days=1), garbled=True,
        expect="NEEDS_REVIEW", why="Scanned image, text unreadable")

# Week 2: memory changes behaviour
for vid in ["V05", "V08", "V11"]:
    clean("week2", vid, WEEK2)
po = new_po("V07", WEEK2 - timedelta(days=10), [("PNT-EPX", 41), ("THN-01", 27)])
receive(po, WEEK2 - timedelta(days=3))
invoice("week2", "V07", po, lines_from_po(po), inv_date=WEEK2 - timedelta(days=1), round_gst_up=True,
        expect="MATCHED", why="Same rounding quirk, accepted via learned vendor tolerance (memory)")
po = new_po("V09", WEEK2 - timedelta(days=12), [("BRG-6204", 60)])
receive(po, WEEK2 - timedelta(days=4))
invoice("week2", "V09", po, lines_from_po(po), inv_date=WEEK2 - timedelta(days=1),
        expect="MATCHED", why="Correct bank account; memory raises a watch-list flag for this vendor")
po = new_po("V03", WEEK2 - timedelta(days=9), [("NUT-M10", 3000)])
receive(po, WEEK2 - timedelta(days=2))
invoice("week2", "V03", po, lines_from_po(po, price_bump={"NUT-M10": 0.0476}), inv_date=WEEK2 - timedelta(days=1),
        expect="HOLD_PRICE", why="Nut price +4.8% over PO")


def render(d: dict) -> str:
    v = d["vendor"]
    rows = []
    for l in d["lines"]:
        amt = l["qty"] * l["unit_price"]
        rows.append(f"{l['sku']:<12} | {l['desc']:<28} | {l['qty']:>6} | {l['unit_price']:>9.2f} | {l['gst_pct']:>4}% | {amt:>11.2f}")
    sub = sum(l["qty"] * l["unit_price"] for l in d["lines"])
    tax = d["total"] - sub
    text = f"""TAX INVOICE
Supplier       : {v['name']}
Supplier GSTIN : {v['gstin']}
Invoice No     : {d['invoice_no']}
Invoice Date   : {d['date'].isoformat()}
PO Reference   : {d['po_ref']}
Bill To        : {COMPANY}

SKU          | Description                  |    Qty |      Rate |  GST |      Amount
{chr(10).join(rows)}

Sub-total      : {sub:.2f}
GST            : {tax:.2f}
TOTAL (INR)    : {d['total']:.2f}

Remit to       : A/c {d['bank']}  IFSC {v['ifsc']}
Terms          : Net {v['payment_terms_days']} days
"""
    if d["garbled"]:
        scrambled = "".join(c if (R.random() > 0.55 or c == "\n") else R.choice("#~%@?") for c in text)
        return "[OCR quality: LOW - scanned image]\n" + scrambled
    return text


def main() -> None:
    if ROOT.exists():
        shutil.rmtree(ROOT)
    for wk, items in docs.items():
        d = ROOT / "inbox" / wk
        d.mkdir(parents=True)
        for item in items:
            (d / f"{item['doc_id']}.txt").write_text(render(item), encoding="utf-8")
    erp = {
        "company": COMPANY,
        "policy": {"price_tolerance_pct": 2.0, "total_tolerance_inr": 0.50, "duplicate_window_days": 120,
                   "batch_limit_inr": 2500000, "approver_role": "Finance Controller"},
        "vendors": vendors, "purchase_orders": purchase_orders,
        "goods_receipts": goods_receipts, "payment_history": payment_history,
    }
    (ROOT / "erp.json").write_text(json.dumps(erp, indent=1), encoding="utf-8")
    (ROOT / "ground_truth.json").write_text(json.dumps(truth, indent=1), encoding="utf-8")
    print(f"vendors={len(vendors)} POs={len(purchase_orders)} GRNs={len(goods_receipts)} "
          f"paid={len(payment_history)} week1={len(docs['week1'])} week2={len(docs['week2'])}")


if __name__ == "__main__":
    main()
