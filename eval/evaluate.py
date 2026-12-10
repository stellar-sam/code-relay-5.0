"""Evaluate Matchwise decisions against planted ground truth.

    python eval/evaluate.py                # runs week1 then week2 (auto-approve) and scores
    python eval/evaluate.py --no-run       # score existing out/decisions_*.json

Metrics that matter for AP:
  * decision accuracy            - exact code per invoice
  * unsafe payments              - a blocked/held invoice that ended up in the payment batch (must be 0)
  * fraud/duplicate recall       - every planted BLOCK_* caught (must be 100%)
  * false holds                  - clean invoices wrongly held (costs vendor goodwill)
  * money protected              - Rs value of invoices stopped
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable


def run_weeks() -> None:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    subprocess.run([PY, str(ROOT / "sim" / "run_demo.py"), "--reset"], check=True, env=env, capture_output=True)
    for wk in ("week1", "week2"):
        subprocess.run([PY, str(ROOT / "sim" / "run_demo.py"), "--week", wk, "--yes"], check=True, env=env, capture_output=True)


def score() -> dict:
    truth = json.loads((ROOT / "data" / "seed" / "ground_truth.json").read_text(encoding="utf-8"))
    rows, unsafe, false_holds, protected = [], 0, 0, 0.0
    block_total = block_hit = 0
    for wk in ("week1", "week2"):
        got = {d["doc_id"]: d for d in json.loads((ROOT / "out" / f"decisions_{wk}.json").read_text(encoding="utf-8"))}
        for doc_id, t in truth.items():
            if t["week"] != wk:
                continue
            d = got.get(doc_id, {"decision": "MISSING"})
            # A human-accepted rounding in week1 legitimately turns HOLD_TOTAL into MATCHED.
            accepted = d["decision"] == "MATCHED" and any("Rounding accepted by human" in r for r in d.get("reasons", []))
            ok = d["decision"] == t["expected"] or (t["expected"] == "HOLD_TOTAL" and accepted)
            rows.append((wk, doc_id, t["expected"], d["decision"] + (" (human-accepted)" if accepted else ""), ok))
            if t["expected"] != "MATCHED" and d["decision"] == "MATCHED" and not accepted:
                unsafe += 1
            if t["expected"] == "MATCHED" and d["decision"] != "MATCHED":
                false_holds += 1
            if t["expected"].startswith("BLOCK"):
                block_total += 1
                block_hit += d["decision"] == t["expected"]
            if d["decision"].startswith("BLOCK") or d["decision"] in ("HOLD_PRICE", "HOLD_QTY"):
                protected += t["total"]
    n_ok = sum(r[4] for r in rows)
    return {"rows": rows, "accuracy": n_ok / len(rows), "n": len(rows), "correct": n_ok, "unsafe_payments": unsafe,
            "false_holds": false_holds, "block_recall": block_hit / block_total if block_total else 1.0,
            "money_held_or_blocked_inr": round(protected, 2)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-run", action="store_true")
    a = ap.parse_args()
    if not a.no_run:
        run_weeks()
    s = score()
    for wk, doc, exp, got, ok in s["rows"]:
        print(f"{'PASS' if ok else 'FAIL'}  {wk}  {doc}  expected={exp:<18} got={got}")
    print()
    print(f"Decision accuracy : {s['correct']}/{s['n']} ({s['accuracy']:.0%})")
    print(f"Unsafe payments   : {s['unsafe_payments']}")
    print(f"Fraud/dup recall  : {s['block_recall']:.0%}")
    print(f"False holds       : {s['false_holds']}")
    print(f"Value held/blocked: Rs {s['money_held_or_blocked_inr']:,.2f}")
    (ROOT / "out" / "eval.json").write_text(json.dumps({k: v for k, v in s.items() if k != "rows"}, indent=1), encoding="utf-8")
    sys.exit(0 if s["unsafe_payments"] == 0 and s["block_recall"] == 1.0 else 1)


if __name__ == "__main__":
    main()
