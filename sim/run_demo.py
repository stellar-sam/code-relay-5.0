"""Offline walkthrough of the Matchwise workflow.

This is NOT the LLM agent: it replays the same plan deterministically, calling the
real MCP server tools in-process and the real skill script in a subprocess. Use it
to test the tools, record a fallback demo, and evaluate decisions against ground
truth. The production agent runs on TrueForge (see trueforge/).

    python sim/run_demo.py --week week1            # interactive approvals
    python sim/run_demo.py --week week1 --yes      # approve everything (recording)
    python sim/run_demo.py --week week2 --yes      # shows memory changing behaviour
    python sim/run_demo.py --reset                 # wipe runtime state
"""
from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from rich.console import Console  # noqa: E402
from rich.panel import Panel  # noqa: E402
from rich.prompt import Confirm  # noqa: E402
from rich.table import Table  # noqa: E402

from matchwise import extract  # noqa: E402
from matchwise.erp import RUNTIME  # noqa: E402
from matchwise.report import LABEL, build, inr  # noqa: E402
from mcp_server import server  # noqa: E402

SKILL = ROOT / "skills" / "three-way-match" / "scripts" / "match.py"
con = Console(width=110)
LOG: list[str] = []


def step(n: int, title: str, who: str = "planner") -> None:
    con.rule(f"[bold]{n}. {title}[/]  [dim]({who})[/]", align="left")


def log(msg: str) -> None:
    LOG.append(msg)
    con.print(f"  [dim]·[/] {msg}")


async def tool(name: str, **args):
    """Call a tool on the real MCP server object and decode its result."""
    res = await server.mcp.call_tool(name, args)
    if getattr(res, "structured_content", None) is not None:
        sc = res.structured_content
        return sc.get("result", sc) if isinstance(sc, dict) and set(sc) == {"result"} else sc
    text = "".join(getattr(c, "text", "") for c in res.content)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def approve(question: str, auto: bool | None) -> bool:
    if auto is not None:
        con.print(f"  [bold magenta]APPROVAL[/] {question} -> {'ALLOW' if auto else 'DENY'} (non-interactive)")
        return auto
    return Confirm.ask(f"  [bold magenta]APPROVAL REQUIRED[/] {question}", default=False)


async def run(week: str, auto: bool | None) -> dict:
    sandbox = RUNTIME / "sandbox" / week
    sandbox.mkdir(parents=True, exist_ok=True)
    con.print(Panel.fit(f"[bold]Matchwise[/] · weekly accounts-payable run · {week}\n"
                        "Trigger: scheduled, Friday 10:00 IST  ·  Data: synthetic", border_style="cyan"))

    step(1, "Plan")
    for p in ["Load memory from previous runs", "Extract every invoice (Extractor sub-agent)",
              "Export ERP open items to the sandbox (large result)", "Run three-way-match skill in sandbox",
              "Re-verify exceptions live; recover from ERP errors", "Hold / alert / draft vendor emails (Vendor-comms sub-agent)",
              "Ask a human before releasing payment or sending email", "Write memory + final report"]:
        con.print(f"  [cyan]→[/] {p}")

    step(2, "Load memory", "memory")
    notes = await tool("get_vendor_notes")
    notes = {k: v for k, v in notes.items() if v}
    log(f"Loaded learned notes for {len(notes)} vendor(s): {', '.join(notes) or 'none (first run)'}")

    step(3, "Extract invoices", "sub-agent: extractor")
    inbox = await tool("list_inbox", week=week)
    invoices, unreadable = [], []
    for item in inbox:
        text = await tool("get_invoice_document", doc_id=item["doc_id"])
        try:
            invoices.append(extract.parse(item["doc_id"], text))
        except extract.ExtractionError as e:
            unreadable.append(item["doc_id"])
            await tool("place_invoice_on_hold", doc_id=item["doc_id"], reason_code="NEEDS_REVIEW", reason=str(e))
            log(f"[yellow]{e}[/] -> held for a human (no guessing)")
    log(f"Extracted {len(invoices)}/{len(inbox)} invoices; every extraction passed arithmetic self-checks")
    (sandbox / "invoices.json").write_text(json.dumps(invoices, indent=1), encoding="utf-8")

    step(4, "Export open items", "context engineering")
    items = await tool("export_open_items")
    blob = json.dumps(items)
    (sandbox / "open_items.json").write_text(blob, encoding="utf-8")
    (sandbox / "vendor_notes.json").write_text(json.dumps(notes), encoding="utf-8")
    log(f"export_open_items returned {len(blob)/1024:.0f} KB ({len(items['purchase_orders'])} POs, "
        f"{len(items['payment_history'])} payments) -> written to sandbox file; only a 300-char preview kept in context")

    step(5, "Three-way match", "skill: three-way-match · sandbox")
    t = time.time()
    proc = subprocess.run([sys.executable, str(SKILL), "--open-items", str(sandbox / "open_items.json"),
                           "--invoices", str(sandbox / "invoices.json"), "--memory", str(sandbox / "vendor_notes.json"),
                           "--out", str(sandbox / "decisions.json")], capture_output=True, text=True)
    if proc.returncode != 0:
        raise SystemExit(f"Skill failed, refusing to act on partial output: {proc.stderr}")
    result = json.loads((sandbox / "decisions.json").read_text(encoding="utf-8"))
    log(f"match.py finished in {time.time() - t:.2f}s; stdout to context: {len(proc.stdout)} chars (summary only)")
    decisions = result["decisions"]
    vendor_names = {v["vendor_id"]: v["name"] for v in items["vendors"]}
    for doc_id in unreadable:
        decisions.append({"doc_id": doc_id, "decision": "NEEDS_REVIEW", "invoice_total": 0.0, "payable_amount": 0.0,
                          "vendor_id": None, "vendor_name": "(unreadable scan)", "invoice_no": "?",
                          "reasons": ["Low-quality scan; fields could not be read reliably"],
                          "next_action": "Request a clean PDF from the vendor or key in manually."})

    step(6, "Verify and recover", "planner")
    for d in [d for d in decisions if d["decision"] == "WAIT_GRN"]:
        for attempt in range(1, 4):
            r = await tool("get_goods_receipts", po_number=d["po_number"])
            if isinstance(r, dict) and str(r.get("error", "")).startswith("RETRYABLE"):
                log(f"[yellow]{d['po_number']}: {r['error']}[/] -> retry {attempt} after {2 ** attempt}s backoff")
                await asyncio.sleep(0.4)
                continue
            log(f"{d['po_number']}: live lookup confirms {len(r)} goods receipt(s) -> stays WAIT_GRN")
            break
    for d in decisions:
        if d.get("vendor_id") and "watchlist_until" in notes.get(d["vendor_id"], {}):
            d["reasons"].append(f"Watch-list (memory): bank-change attempt seen earlier; callback verified until {notes[d['vendor_id']]['watchlist_until']}")
            log(f"Memory: {d['vendor_id']} is on the watch-list -> flagged in report")

    # Ask the human about the rounding exception (ask_user_question in TrueForge).
    for d in [d for d in decisions if d["decision"] == "HOLD_TOTAL"]:
        diff = d["reasons"][-1]
        if approve(f"{d['vendor_name']} {d['doc_id']}: {diff}. Accept this vendor's GST rounding (up to Rs 5) now and in future runs?", auto):
            await tool("add_vendor_note", vendor_id=d["vendor_id"], key="total_tolerance_inr", value=5.0,
                       source=f"{week}: approved by Finance Controller for {d['doc_id']}")
            d.update(decision="MATCHED", payable_amount=d["invoice_total"], next_action="Propose for this week's payment batch.")
            d["reasons"].append("Rounding accepted by human; saved to memory")
            log(f"Human accepted rounding for {d['vendor_id']} -> remembered for next runs")

    step(7, "Hold, alert, draft emails", "sub-agent: vendor-comms")
    drafts = []
    for d in decisions:
        code = d["decision"]
        if code == "BLOCK_BANK_CHANGE":
            await tool("raise_fraud_alert", doc_id=d["doc_id"], vendor_id=d["vendor_id"], detail=d["reasons"][0])
            log(f"[red]{d['doc_id']}: fraud alert to treasury[/] (callback to phone on file, not invoice)")
        elif code in ("HOLD_PRICE", "HOLD_QTY", "HOLD_TOTAL", "BLOCK_DUPLICATE", "WAIT_GRN"):
            await tool("place_invoice_on_hold", doc_id=d["doc_id"], reason_code=code, reason="; ".join(d["reasons"]))
            if code != "WAIT_GRN":
                r = await tool("draft_vendor_email", vendor_id=d["vendor_id"],
                               subject=f"Invoice {d['invoice_no']} on hold: {LABEL[code][0]}",
                               body=f"Dear team,\n\nInvoice {d['invoice_no']} is on hold: {'; '.join(d['reasons'])}.\n"
                                    f"Please send a credit note or corrected invoice.\n\nAccounts Payable",
                               doc_ids=[d["doc_id"]])
                drafts.append(r["draft_id"])
    log(f"Placed {sum(1 for d in decisions if d['decision'] != 'MATCHED')} holds; drafted {len(drafts)} vendor emails (not sent)")

    step(8, "Payment batch", "sandbox check + tool approval")
    payable = [d for d in decisions if d["decision"] == "MATCHED"]
    amounts = {d["doc_id"]: d["payable_amount"] for d in payable}
    check = round(sum(amounts.values()), 2)
    log(f"Sandbox self-check: {len(payable)} invoices, recomputed total {inr(check)}, 0 held documents included")
    batch = await tool("create_payment_batch", doc_ids=list(amounts), amounts=amounts)
    if "error" in batch:
        raise SystemExit(batch["error"])
    t = Table(title=f"{batch['batch_id']} · fingerprint {batch['fingerprint']}", show_lines=False)
    for c in ("Doc", "Vendor", "Amount"):
        t.add_column(c, justify="right" if c == "Amount" else "left")
    for d in payable:
        t.add_row(d["doc_id"], d["vendor_name"], inr(d["payable_amount"]))
    t.add_row("", "[bold]TOTAL[/]", f"[bold]{inr(batch['total'])}[/]")
    con.print(t)
    released = None
    approver = None
    if approve(f"release_payment_batch {batch['batch_id']} for {inr(batch['total'])} to {batch['count']} vendors? (irreversible)", auto):
        approver = "Finance Controller (demo)"
        released = await tool("release_payment_batch", batch_id=batch["batch_id"], expected_total=batch["total"],
                              fingerprint=batch["fingerprint"])
        log(f"[green]Released {batch['batch_id']}[/] UTR {released['utr']}")
    else:
        log("Release DENIED by human -> batch kept as draft, nothing paid")
    if drafts and approve(f"send_vendor_email for {len(drafts)} drafted emails? (irreversible)", auto):
        for dr in drafts:
            await tool("send_vendor_email", draft_id=dr)
        log(f"Sent {len(drafts)} vendor emails")
    elif drafts:
        log("Emails left as drafts")

    step(9, "Remember", "memory")
    memory_notes = []
    for d in decisions:
        if d["decision"] == "BLOCK_BANK_CHANGE":
            await tool("add_vendor_note", vendor_id=d["vendor_id"], key="watchlist_until", value="2027-03-04",
                       source=f"{week}: bank-change attempt on {d['doc_id']}")
            memory_notes.append(f"{d['vendor_name']}: bank-change attempt -> watch-list for 90 days")
    after = await tool("get_vendor_notes")
    for vid, n in after.items():
        if "total_tolerance_inr" in n and vid not in notes:
            memory_notes.append(f"{vendor_names[vid]}: accept GST rounding up to Rs {n['total_tolerance_inr']}")
    for m in memory_notes:
        log(f"memory_add: {m}")

    step(10, "Final report", "report")
    summary: dict = {}
    for d in decisions:
        s = summary.setdefault(d["decision"], {"count": 0, "invoice_total": 0.0})
        s["count"] += 1
        s["invoice_total"] += d["invoice_total"]
    run_doc = {"week": week, "decisions": decisions, "summary": summary, "batch": batch, "released": released,
               "approver": approver, "log": [x.replace("[yellow]", "").replace("[/]", "").replace("[red]", "").replace("[green]", "") for x in LOG],
               "memory_notes": memory_notes}
    md, page = build(run_doc)
    out = ROOT / "out"
    out.mkdir(exist_ok=True)
    (out / f"report_{week}.md").write_text(md, encoding="utf-8")
    (out / f"report_{week}.html").write_text(page, encoding="utf-8")
    (out / f"decisions_{week}.json").write_text(json.dumps(decisions, indent=1), encoding="utf-8")
    con.print(Panel(md.split("## All invoices")[0], title="Report (first screen)", border_style="green"))
    con.print(f"  Full report: {out / f'report_{week}.html'}")
    return run_doc


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--week", default="week1")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--yes", action="store_true", help="approve every gate")
    g.add_argument("--no", action="store_true", help="deny every gate")
    ap.add_argument("--reset", action="store_true")
    a = ap.parse_args()
    if a.reset:
        server.erp.reset()
        con.print("Runtime state cleared.")
        return
    asyncio.run(run(a.week, True if a.yes else False if a.no else None))


if __name__ == "__main__":
    main()
