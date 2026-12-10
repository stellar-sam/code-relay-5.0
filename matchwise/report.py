"""Final report: the artifact a finance controller acts on in under 2 minutes."""
from __future__ import annotations

import html
from datetime import datetime

LABEL = {
    "MATCHED": ("Ready to pay", "#1f7a4d"),
    "HOLD_PRICE": ("Price above PO", "#b26a00"),
    "HOLD_QTY": ("Billed > received", "#b26a00"),
    "HOLD_TOTAL": ("Total mismatch", "#b26a00"),
    "WAIT_GRN": ("Awaiting goods receipt", "#5a6b7b"),
    "BLOCK_DUPLICATE": ("Duplicate - blocked", "#b3261e"),
    "BLOCK_BANK_CHANGE": ("Bank change - possible fraud", "#b3261e"),
    "NEEDS_REVIEW": ("Needs a human", "#5a6b7b"),
}
ORDER = ["BLOCK_BANK_CHANGE", "BLOCK_DUPLICATE", "NEEDS_REVIEW", "HOLD_QTY", "HOLD_PRICE", "HOLD_TOTAL", "WAIT_GRN", "MATCHED"]


def inr(x: float) -> str:
    s = f"{x:,.2f}"
    whole, dec = s.split(".")
    digits = whole.replace(",", "")
    if len(digits) > 3:  # Indian grouping 12,34,567
        head, tail = digits[:-3], digits[-3:]
        head = ",".join([head[max(0, i - 2):i] for i in range(len(head), 0, -2)][::-1])
        whole = f"{head},{tail}"
    return f"Rs {whole}.{dec}"


def build(run: dict) -> tuple[str, str]:
    d = run["decisions"]
    batch = run.get("batch") or {}
    released = run.get("released")
    act = [x for x in d if x["decision"] in ("BLOCK_BANK_CHANGE", "NEEDS_REVIEW", "HOLD_QTY")]
    blocked_amt = sum(x["invoice_total"] for x in d if x["decision"].startswith("BLOCK"))
    headline = (f"{inr(batch.get('total', 0))} {'released' if released else 'ready to release'} across "
                f"{batch.get('count', 0)} invoices · {sum(1 for x in d if x['decision'] != 'MATCHED')} held · "
                f"{inr(blocked_amt)} stopped (fraud/duplicate)")

    md = [f"# AP run report - {run['week']}", "", f"**{headline}**", "",
          "## Do these now (under 2 minutes)"]
    for i, x in enumerate(sorted(act, key=lambda y: ORDER.index(y["decision"])), 1):
        md.append(f"{i}. **{x['doc_id']} · {x.get('vendor_name', '?')}** - {LABEL[x['decision']][0]}: {x['reasons'][0]}. *{x['next_action']}*")
    if not act:
        md.append("Nothing urgent.")
    md += ["", "## All invoices", "", "| Doc | Vendor | Amount | Status | Why |", "|---|---|---:|---|---|"]
    for x in sorted(d, key=lambda y: (ORDER.index(y["decision"]), y["doc_id"])):
        md.append(f"| {x['doc_id']} | {x.get('vendor_name', '?')} | {inr(x['invoice_total'])} | {LABEL[x['decision']][0]} | {'; '.join(x['reasons'])} |")
    md += ["", "## What the agent did", ""] + [f"- {e}" for e in run["log"]]
    if run.get("memory_notes"):
        md += ["", "## Learned for next run (memory)", ""] + [f"- {m}" for m in run["memory_notes"]]

    rows = "".join(
        f"<tr><td>{x['doc_id']}</td><td>{html.escape(x.get('vendor_name', '?'))}</td><td class=n>{inr(x['invoice_total'])}</td>"
        f"<td><span class=pill style='background:{LABEL[x['decision']][1]}'>{LABEL[x['decision']][0]}</span></td>"
        f"<td>{html.escape('; '.join(x['reasons']))}</td></tr>"
        for x in sorted(d, key=lambda y: (ORDER.index(y["decision"]), y["doc_id"])))
    todo = "".join(
        f"<li><b>{x['doc_id']} · {html.escape(x.get('vendor_name', '?'))}</b> — {LABEL[x['decision']][0]}: "
        f"{html.escape(x['reasons'][0])}<br><i>{html.escape(x['next_action'])}</i></li>"
        for x in sorted(act, key=lambda y: ORDER.index(y["decision"]))) or "<li>Nothing urgent.</li>"
    tiles = "".join(
        f"<div class=tile><div class=k>{LABEL[k][0]}</div><div class=v style='color:{LABEL[k][1]}'>{v['count']}</div>"
        f"<div class=s>{inr(v['invoice_total'])}</div></div>"
        for k, v in sorted(run["summary"].items(), key=lambda kv: ORDER.index(kv[0])))
    mem = "".join(f"<li>{html.escape(m)}</li>" for m in run.get("memory_notes", [])) or "<li>None</li>"
    log = "".join(f"<li>{html.escape(e)}</li>" for e in run["log"])
    page = f"""<!DOCTYPE html><html><head><meta charset=utf-8><title>Matchwise AP report {run['week']}</title>
<style>
body{{font:15px/1.45 system-ui,Segoe UI,sans-serif;margin:0;background:#f6f5f2;color:#1d232a}}
main{{max-width:1080px;margin:0 auto;padding:28px}}
h1{{font-size:22px;margin:0 0 4px}} h2{{font-size:16px;margin:26px 0 10px}}
.head{{background:#fff;border:1px solid #e4e1da;border-radius:10px;padding:18px 20px}}
.big{{font-size:19px;font-weight:600}} .muted{{color:#5a6570;font-size:13px}}
.tiles{{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:10px}}
.tile{{background:#fff;border:1px solid #e4e1da;border-radius:10px;padding:12px}}
.k{{font-size:12px;color:#5a6570}} .v{{font-size:26px;font-weight:700}} .s{{font-size:12px;color:#5a6570}}
.todo li{{background:#fff;border:1px solid #e4e1da;border-left:4px solid #b3261e;border-radius:8px;padding:10px 12px;margin:8px 0;list-style:none}}
.todo{{padding:0}} table{{width:100%;border-collapse:collapse;background:#fff;border:1px solid #e4e1da;border-radius:10px;overflow:hidden;font-size:13px}}
td,th{{padding:7px 9px;border-bottom:1px solid #eee;text-align:left;vertical-align:top}} th{{background:#efede8}} .n{{text-align:right;white-space:nowrap}}
.pill{{color:#fff;border-radius:99px;padding:2px 8px;font-size:12px;white-space:nowrap}}
</style></head><body><main>
<div class=head><h1>Accounts payable run · {run['week']}</h1>
<div class=big>{html.escape(headline)}</div>
<div class=muted>Batch {batch.get('batch_id', '-')} · fingerprint {batch.get('fingerprint', '-')} · approved by {html.escape(run.get('approver') or 'pending')} · {'UTR ' + released['utr'] if released else 'not released'} · generated {datetime.now():%d %b %Y %H:%M}</div></div>
<h2>Do these now</h2><ul class=todo>{todo}</ul>
<div class=tiles>{tiles}</div>
<h2>All invoices</h2><table><tr><th>Doc</th><th>Vendor</th><th>Amount</th><th>Status</th><th>Why</th></tr>{rows}</table>
<h2>Learned for next run</h2><ul>{mem}</ul>
<h2>Agent trace</h2><ol class=muted>{log}</ol>
<p class=muted>Synthetic data. Generated by Matchwise on TrueForge.</p>
</main></body></html>"""
    return "\n".join(md), page
