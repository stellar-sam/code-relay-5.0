"""Mock ERP + mailbox + treasury, backed by JSON files.

The seed (data/seed) is read-only; all mutations go to data/runtime/state.json,
so `reset()` gives a clean demo. Server-side guards here are a second line of
defence behind TrueForge's Tool Approval: even an approved call is refused if
the batch changed after it was proposed or contains a blocked invoice.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import uuid
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent / "data"
SEED = BASE / "seed"
RUNTIME = Path(os.environ.get("MATCHWISE_RUNTIME", BASE / "runtime"))


class TransientERPError(RuntimeError):
    """Simulates a flaky ERP endpoint (HTTP 503). Callers should retry."""


class GuardError(PermissionError):
    """A safety rule refused the action."""


def _load(p: Path, default):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


class ERP:
    def __init__(self, chaos: bool | None = None):
        self.seed = _load(SEED / "erp.json", None)
        if self.seed is None:
            raise FileNotFoundError("Run `python data/generate.py` first")
        RUNTIME.mkdir(parents=True, exist_ok=True)
        self.state_path = RUNTIME / "state.json"
        self.state = _load(self.state_path, None) or self._fresh_state()
        self.chaos = (os.environ.get("MATCHWISE_CHAOS", "1") == "1") if chaos is None else chaos
        self._vendor = {v["vendor_id"]: v for v in self.seed["vendors"]}
        self._po = {p["po_number"]: p for p in self.seed["purchase_orders"]}

    @staticmethod
    def _fresh_state() -> dict:
        return {"holds": {}, "drafts": {}, "outbox": [], "batches": {}, "released": [],
                "fraud_alerts": [], "vendor_notes": {}, "processed_docs": [], "audit": [], "chaos_tripped": []}

    def reset(self) -> None:
        self.state = self._fresh_state()
        self._save()

    def _save(self) -> None:
        self.state_path.write_text(json.dumps(self.state, indent=1), encoding="utf-8")

    def _audit(self, action: str, **detail) -> None:
        self.state["audit"].append({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "action": action, **detail})
        self._save()

    # ---------------- read-only ----------------
    def list_inbox(self, week: str) -> list[dict]:
        d = SEED / "inbox" / week
        if not d.exists():
            raise ValueError(f"No inbox for {week!r}")
        done = set(self.state["processed_docs"])
        return [{"doc_id": p.stem, "bytes": p.stat().st_size, "processed": p.stem in done}
                for p in sorted(d.glob("*.txt"))]

    def get_invoice_document(self, doc_id: str) -> str:
        for p in (SEED / "inbox").glob(f"*/{doc_id}.txt"):
            return p.read_text(encoding="utf-8")
        raise ValueError(f"Unknown document {doc_id}")

    def export_open_items(self) -> dict:
        """Deliberately large: every vendor, PO, GRN and 6 months of payments."""
        s = self.seed
        vendors = [{k: v[k] for k in ("vendor_id", "name", "gstin", "bank_account", "ifsc", "payment_terms_days")}
                   for v in s["vendors"]]
        return {"policy": s["policy"], "vendors": vendors, "purchase_orders": s["purchase_orders"],
                "goods_receipts": s["goods_receipts"], "payment_history": s["payment_history"]}

    def get_purchase_order(self, po_number: str) -> dict:
        if po_number not in self._po:
            raise ValueError(f"PO {po_number} not found")
        return self._po[po_number]

    def get_goods_receipts(self, po_number: str) -> list[dict]:
        # Chaos: the first lookup of the castings PO times out once.
        if self.chaos and po_number not in self.state["chaos_tripped"] and self._po.get(po_number, {}).get("vendor_id") == "V12":
            self.state["chaos_tripped"].append(po_number)
            self._save()
            raise TransientERPError("503 Service Unavailable: ERP goods-receipt service timed out, retry later")
        return [g for g in self.seed["goods_receipts"] if g["po_number"] == po_number]

    def get_vendor(self, vendor_id: str) -> dict:
        v = self._vendor.get(vendor_id)
        if not v:
            raise ValueError(f"Vendor {vendor_id} not found")
        return {k: v[k] for k in v if k != "catalog"}

    def get_vendor_notes(self, vendor_id: str | None = None) -> dict:
        notes = self.state["vendor_notes"]
        return notes if vendor_id is None else {vendor_id: notes.get(vendor_id, {})}

    # ---------------- reversible writes ----------------
    def place_on_hold(self, doc_id: str, reason_code: str, reason: str) -> dict:
        self.state["holds"][doc_id] = {"code": reason_code, "reason": reason}
        if doc_id not in self.state["processed_docs"]:
            self.state["processed_docs"].append(doc_id)
        self._audit("hold", doc_id=doc_id, code=reason_code)
        return {"ok": True, "doc_id": doc_id, "status": "ON_HOLD"}

    def release_hold(self, doc_id: str) -> dict:
        self.state["holds"].pop(doc_id, None)
        self._audit("unhold", doc_id=doc_id)
        return {"ok": True}

    def draft_vendor_email(self, vendor_id: str, subject: str, body: str, doc_ids: list[str]) -> dict:
        v = self.get_vendor(vendor_id)
        draft_id = f"DRAFT-{uuid.uuid4().hex[:6].upper()}"
        self.state["drafts"][draft_id] = {"to": v["email"], "vendor_id": vendor_id, "subject": subject,
                                          "body": body, "doc_ids": doc_ids}
        self._audit("draft_email", draft_id=draft_id, vendor_id=vendor_id)
        return {"draft_id": draft_id, "to": v["email"]}

    def raise_fraud_alert(self, doc_id: str, vendor_id: str, detail: str) -> dict:
        alert = {"doc_id": doc_id, "vendor_id": vendor_id, "detail": detail,
                 "callback_number": self._vendor[vendor_id]["phone_on_file"]}
        self.state["fraud_alerts"].append(alert)
        self.place_on_hold(doc_id, "BLOCK_BANK_CHANGE", detail)
        return {"ok": True, "alert": alert}

    def add_vendor_note(self, vendor_id: str, key: str, value, source: str) -> dict:
        """Domain memory the matcher reads (e.g. learned rounding tolerance)."""
        self.state["vendor_notes"].setdefault(vendor_id, {})[key] = value
        self.state["vendor_notes"][vendor_id].setdefault("_sources", []).append(source)
        self._audit("vendor_note", vendor_id=vendor_id, key=key, value=value)
        return {"ok": True}

    def create_payment_batch(self, doc_ids: list[str], amounts: dict[str, float]) -> dict:
        blocked = [d for d in doc_ids if d in self.state["holds"]]
        if blocked:
            raise GuardError(f"Refusing batch: documents on hold {blocked}")
        if set(amounts) != set(doc_ids):
            raise GuardError("amounts must have exactly one entry per doc_id")
        total = round(sum(amounts.values()), 2)
        limit = self.seed["policy"]["batch_limit_inr"]
        if total > limit:
            raise GuardError(f"Batch total Rs {total:,.2f} exceeds limit Rs {limit:,.2f}; split the batch")
        fp = hashlib.sha256(json.dumps(sorted(amounts.items())).encode()).hexdigest()[:12]
        batch_id = f"BATCH-{fp[:6].upper()}"
        self.state["batches"][batch_id] = {"doc_ids": doc_ids, "amounts": amounts, "total": total,
                                           "fingerprint": fp, "status": "DRAFT"}
        self._audit("create_batch", batch_id=batch_id, total=total, count=len(doc_ids))
        return {"batch_id": batch_id, "total": total, "count": len(doc_ids), "fingerprint": fp, "status": "DRAFT"}

    # ---------------- irreversible (approval-gated in TrueForge) ----------------
    def release_payment_batch(self, batch_id: str, expected_total: float, fingerprint: str) -> dict:
        b = self.state["batches"].get(batch_id)
        if not b:
            raise GuardError(f"Unknown batch {batch_id}")
        if b["status"] != "DRAFT":
            raise GuardError(f"Batch {batch_id} already {b['status']}")
        if abs(b["total"] - expected_total) > 0.005 or b["fingerprint"] != fingerprint:
            raise GuardError("Batch changed after approval was requested (total/fingerprint mismatch)")
        held = [d for d in b["doc_ids"] if d in self.state["holds"]]
        if held:
            raise GuardError(f"Batch contains held documents {held}")
        b["status"] = "RELEASED"
        b["utr"] = f"UTRTEST{uuid.uuid4().int % 10**10:010d}"
        self.state["released"].append(batch_id)
        for d in b["doc_ids"]:
            if d not in self.state["processed_docs"]:
                self.state["processed_docs"].append(d)
        self._audit("release_batch", batch_id=batch_id, total=b["total"], utr=b["utr"])
        return {"ok": True, "batch_id": batch_id, "status": "RELEASED", "utr": b["utr"], "total": b["total"]}

    def send_vendor_email(self, draft_id: str) -> dict:
        d = self.state["drafts"].pop(draft_id, None)
        if not d:
            raise GuardError(f"Unknown or already-sent draft {draft_id}")
        self.state["outbox"].append({**d, "draft_id": draft_id, "sent_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
        self._audit("send_email", draft_id=draft_id, to=d["to"])
        return {"ok": True, "sent_to": d["to"]}

    def update_vendor_bank_details(self, vendor_id: str, new_account: str) -> dict:
        # Exposed only so it can be gated and audited; policy says never via email request.
        raise GuardError("Bank detail changes require the vendor-master maker-checker workflow, not the AP agent")
