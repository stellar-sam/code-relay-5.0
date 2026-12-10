"""Matchwise ERP MCP server (streamable HTTP).

Run:  python -m mcp_server.server            -> http://127.0.0.1:8800/mcp
Register it in TrueForge: Settings -> Connectors -> Add MCP Server -> that URL.

Tool annotations mark read-only / destructive tools; the agent spec ALSO gates the
irreversible tools by literal name (require_approval_for_tools), so approval does
not depend on how the harness interprets annotations.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mcp.server.mcpserver import MCPServer  # noqa: E402
from mcp.types import ToolAnnotations  # noqa: E402

from matchwise.erp import ERP, GuardError, TransientERPError  # noqa: E402

READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
IRREVERSIBLE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True)

APPROVAL_REQUIRED = ["release_payment_batch", "send_vendor_email", "update_vendor_bank_details"]

mcp = MCPServer(
    name="matchwise-erp",
    instructions=(
        "Mock ERP for accounts payable (synthetic data). Read tools are safe. "
        "release_payment_batch, send_vendor_email and update_vendor_bank_details are irreversible "
        "and must only run after explicit human approval. Errors starting with 'RETRYABLE' are transient."
    ),
)
erp = ERP()


def _call(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except TransientERPError as e:
        return {"error": f"RETRYABLE: {e}"}
    except GuardError as e:
        return {"error": f"REFUSED_BY_POLICY: {e}"}
    except ValueError as e:
        return {"error": f"NOT_FOUND: {e}"}


# ---------- read-only ----------
@mcp.tool(annotations=READ)
def list_inbox(week: str = "week1") -> list | dict:
    """List invoice documents received for an AP run ('week1' or 'week2')."""
    return _call(erp.list_inbox, week)


@mcp.tool(annotations=READ)
def get_invoice_document(doc_id: str) -> str | dict:
    """Return the raw text of one invoice document, exactly as received."""
    return _call(erp.get_invoice_document, doc_id)


@mcp.tool(annotations=READ)
def export_open_items() -> dict:
    """Bulk export of vendor master, all purchase orders, goods receipts and 6 months of
    payment history. LARGE (~130 KB): save to a file and process it in the sandbox with the
    three-way-match skill instead of reading it into context."""
    return erp.export_open_items()


@mcp.tool(annotations=READ)
def get_purchase_order(po_number: str) -> dict:
    """Fetch one purchase order with its lines and agreed unit prices."""
    return _call(erp.get_purchase_order, po_number)


@mcp.tool(annotations=READ)
def get_goods_receipts(po_number: str) -> list | dict:
    """Live goods-receipt lookup for a PO (fresher than the bulk export). May return RETRYABLE."""
    return _call(erp.get_goods_receipts, po_number)


@mcp.tool(annotations=READ)
def get_vendor(vendor_id: str) -> dict:
    """Vendor master record, including the bank account and phone number on file."""
    return _call(erp.get_vendor, vendor_id)


@mcp.tool(annotations=READ)
def get_vendor_notes(vendor_id: str | None = None) -> dict:
    """Learned per-vendor notes from previous runs (tolerances, watch-list flags)."""
    return erp.get_vendor_notes(vendor_id)


# ---------- reversible writes (no approval needed) ----------
@mcp.tool(annotations=WRITE)
def place_invoice_on_hold(doc_id: str, reason_code: str, reason: str) -> dict:
    """Put an invoice on hold so it cannot be paid. Reversible."""
    return _call(erp.place_on_hold, doc_id, reason_code, reason)


@mcp.tool(annotations=WRITE)
def raise_fraud_alert(doc_id: str, vendor_id: str, detail: str) -> dict:
    """Hold the invoice and alert treasury with the vendor's phone number on file for a callback."""
    return _call(erp.raise_fraud_alert, doc_id, vendor_id, detail)


@mcp.tool(annotations=WRITE)
def draft_vendor_email(vendor_id: str, subject: str, body: str, doc_ids: list[str]) -> dict:
    """Create an email DRAFT to a vendor. Nothing is sent until send_vendor_email is approved."""
    return _call(erp.draft_vendor_email, vendor_id, subject, body, doc_ids)


@mcp.tool(annotations=WRITE)
def add_vendor_note(vendor_id: str, key: str, value: float | str | bool, source: str) -> dict:
    """Remember a vendor-specific fact for future runs, e.g. key='total_tolerance_inr'."""
    return _call(erp.add_vendor_note, vendor_id, key, value, source)


@mcp.tool(annotations=WRITE)
def create_payment_batch(doc_ids: list[str], amounts: dict[str, float]) -> dict:
    """Create a DRAFT payment batch. Returns batch_id, total and fingerprint needed for release."""
    return _call(erp.create_payment_batch, doc_ids, amounts)


# ---------- irreversible: gated by TrueForge Tool Approval ----------
@mcp.tool(annotations=IRREVERSIBLE)
def release_payment_batch(batch_id: str, expected_total: float, fingerprint: str) -> dict:
    """IRREVERSIBLE. Send the batch to the bank. Requires human approval. Refused if the batch
    changed since it was created (total/fingerprint must match)."""
    return _call(erp.release_payment_batch, batch_id, expected_total, fingerprint)


@mcp.tool(annotations=IRREVERSIBLE)
def send_vendor_email(draft_id: str) -> dict:
    """IRREVERSIBLE. Send a previously drafted vendor email. Requires human approval."""
    return _call(erp.send_vendor_email, draft_id)


@mcp.tool(annotations=IRREVERSIBLE)
def update_vendor_bank_details(vendor_id: str, new_account: str) -> dict:
    """IRREVERSIBLE and always refused here: bank changes go through maker-checker, never the agent."""
    return _call(erp.update_vendor_bank_details, vendor_id, new_account)


if __name__ == "__main__":
    import anyio

    port = int(os.environ.get("MATCHWISE_PORT", "8800"))
    print(f"matchwise-erp MCP on http://127.0.0.1:{port}/mcp  (approval-gated: {json.dumps(APPROVAL_REQUIRED)})")
    anyio.run(lambda: mcp.run_streamable_http_async(host="127.0.0.1", port=port))
