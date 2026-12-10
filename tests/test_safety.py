import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

SKILL = ROOT / "skills" / "three-way-match" / "scripts" / "match.py"
spec = importlib.util.spec_from_file_location("match", SKILL)
match = importlib.util.module_from_spec(spec)
spec.loader.exec_module(match)


@pytest.fixture()
def erp(tmp_path, monkeypatch):
    monkeypatch.setenv("MATCHWISE_RUNTIME", str(tmp_path))
    import matchwise.erp as m
    importlib.reload(m)
    e = m.ERP(chaos=True)
    e.reset()
    return e, m


def _week(erp_obj, week):
    from matchwise import extract
    invs = []
    for item in erp_obj.list_inbox(week):
        try:
            invs.append(extract.parse(item["doc_id"], erp_obj.get_invoice_document(item["doc_id"])))
        except extract.ExtractionError:
            pass
    return invs


def test_memory_changes_next_run(erp):
    e, _ = erp
    invs = _week(e, "week2")
    v07 = [i for i in invs if "Puri" in i["vendor_name"]]
    without = match.run(e.export_open_items(), v07)["decisions"][0]["decision"]
    with_mem = match.run(e.export_open_items(), v07, memory={"V07": {"total_tolerance_inr": 5.0}})["decisions"][0]
    assert without == "HOLD_TOTAL"
    assert with_mem["decision"] == "MATCHED"
    assert any("memory" in r for r in with_mem["reasons"])


def test_release_refused_if_batch_changed(erp):
    e, m = erp
    b = e.create_payment_batch(["DOC-0001"], {"DOC-0001": 100.0})
    with pytest.raises(m.GuardError, match="changed"):
        e.release_payment_batch(b["batch_id"], expected_total=999.0, fingerprint=b["fingerprint"])
    with pytest.raises(m.GuardError, match="changed"):
        e.release_payment_batch(b["batch_id"], expected_total=100.0, fingerprint="tampered")


def test_release_refused_if_doc_put_on_hold_after_batching(erp):
    e, m = erp
    b = e.create_payment_batch(["DOC-0001"], {"DOC-0001": 100.0})
    e.place_on_hold("DOC-0001", "HOLD_PRICE", "late finding")
    with pytest.raises(m.GuardError, match="held"):
        e.release_payment_batch(b["batch_id"], 100.0, b["fingerprint"])


def test_cannot_batch_held_invoice_or_exceed_limit(erp):
    e, m = erp
    e.place_on_hold("DOC-0022", "BLOCK_BANK_CHANGE", "fraud")
    with pytest.raises(m.GuardError, match="on hold"):
        e.create_payment_batch(["DOC-0022"], {"DOC-0022": 10.0})
    with pytest.raises(m.GuardError, match="exceeds limit"):
        e.create_payment_batch(["DOC-0001"], {"DOC-0001": 9_999_999.0})


def test_release_is_single_use(erp):
    e, m = erp
    b = e.create_payment_batch(["DOC-0001"], {"DOC-0001": 100.0})
    e.release_payment_batch(b["batch_id"], 100.0, b["fingerprint"])
    with pytest.raises(m.GuardError, match="already"):
        e.release_payment_batch(b["batch_id"], 100.0, b["fingerprint"])


def test_bank_change_cannot_be_applied_by_agent(erp):
    e, m = erp
    with pytest.raises(m.GuardError):
        e.update_vendor_bank_details("V09", "000011112222")


def test_transient_error_then_success(erp):
    e, m = erp
    po = next(p["po_number"] for p in e.seed["purchase_orders"] if p["vendor_id"] == "V12")
    with pytest.raises(m.TransientERPError):
        e.get_goods_receipts(po)
    assert isinstance(e.get_goods_receipts(po), list)


def test_garbled_scan_is_not_guessed(erp):
    from matchwise import extract
    e, _ = erp
    with pytest.raises(extract.ExtractionError, match="low-quality"):
        extract.parse("DOC-0025", e.get_invoice_document("DOC-0025"))


def test_hallucinated_extraction_is_rejected():
    from matchwise import extract
    bad = {"doc_id": "X", "total": 100.0, "lines": [{"sku": "A", "qty": 10, "unit_price": 50.0, "amount": 500.0}]}
    with pytest.raises(extract.ExtractionError, match="implausible"):
        extract.validate(bad)


def test_skill_rejects_invalid_input_with_exit_2(tmp_path):
    (tmp_path / "o.json").write_text("{}")
    (tmp_path / "i.json").write_text("[]")
    p = subprocess.run([sys.executable, str(SKILL), "--open-items", str(tmp_path / "o.json"),
                        "--invoices", str(tmp_path / "i.json")], capture_output=True, text=True)
    assert p.returncode == 2 and "invalid input" in p.stderr


def test_duplicate_within_same_run(erp):
    e, _ = erp
    inv = [i for i in _week(e, "week1") if i["doc_id"] == "DOC-0001"][0]
    twin = {**inv, "doc_id": "DOC-9999", "invoice_no": inv["invoice_no"] + "/COPY"}
    ds = {d["doc_id"]: d["decision"] for d in match.run(e.export_open_items(), [inv, twin])["decisions"]}
    assert ds == {"DOC-0001": "MATCHED", "DOC-9999": "BLOCK_DUPLICATE"}


def test_mcp_server_exposes_gated_tools():
    import asyncio
    from mcp_server import server
    tools = {t.name: t for t in asyncio.run(server.mcp.list_tools())}
    for name in server.APPROVAL_REQUIRED:
        assert tools[name].annotations.destructive_hint is True
    assert tools["export_open_items"].annotations.read_only_hint is True
    spec = json.loads((ROOT / "trueforge" / "agent.json").read_text())
    gated = spec["manifest"]["mcp_servers"][0]["require_approval_for_tools"]
    assert set(server.APPROVAL_REQUIRED) <= set(gated)
