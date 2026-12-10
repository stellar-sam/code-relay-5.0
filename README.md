# Matchwise: the accounts-payable agent that asks before it pays

> Code Relay 5.0 · Web2 · Agentic AI & Automation (with TrueFoundry) · built on **TrueForge**

Every week, an accounts-payable clerk checks each supplier invoice against the purchase order (what we agreed to buy)
and the goods receipt (what actually arrived): the **three-way match**. It is slow, repetitive and expensive when it goes
wrong: duplicate payments, paying for goods never delivered, and fake "our bank account has changed" invoices.

**Matchwise** runs the whole weekly cycle on its own. It extracts invoices, matches them in a sandbox, retries a
failing ERP and remembers vendor quirks. It **pauses for a human before it releases a payment or emails a vendor**, then
hands the Finance Controller a report they can act on in under 2 minutes.

```
Trigger (Fri 10:00) → Load memory → Extractor sub-agent → export ERP (large) → sandbox file
 → three-way-match skill (sandbox) → verify + retry → holds / fraud alert / drafts (Vendor-comms sub-agent)
 → create batch → ⛔ APPROVAL: release_payment_batch → ⛔ APPROVAL: send_vendor_email → memory → report
```

## Results on the synthetic benchmark (2 weekly runs, 31 invoices, 8 planted problems)

| Metric | Result |
|---|---|
| Decision accuracy vs ground truth | 31 / 31 |
| Unsafe payments (held/blocked invoice paid) | **0** |
| Fraud + duplicate recall | 100% |
| Clean invoices wrongly held | 0 |
| Value held or blocked | Rs 1,88,682 |
| Safety tests (`pytest`) | 12 / 12 |

Run `python eval/evaluate.py` to reproduce. The data is synthetic and the problems were planted by us, so this shows the
pipeline and guards work. It does not measure real-world accuracy.

## TrueForge capabilities used (6 of 6)

| Capability | Where | Why the agent fails without it |
|---|---|---|
| **Tool Approval** (compulsory) | `release_payment_batch`, `send_vendor_email`, `update_vendor_bank_details` gated by name in `require_approval_for_tools` | Money leaves the company and emails reach vendors with no human check |
| **Sub-Agents** | Extractor (raw invoices → JSON), Vendor-comms (drafts) | 25 raw invoices plus drafting would flood the planner's context; isolated sub-agents return only clean JSON |
| **Memory** | `memory_add` and ERP vendor notes: learned rounding tolerance, fraud watch-list | Every week the same vendor quirk is re-flagged and a fraud attempt is forgotten |
| **Context Engineering** | Large Tool Results + Code Mode: the ~100 KB `export_open_items` goes to a sandbox file; compaction at 60k tokens | The ERP export alone would overflow a small model's context |
| **MCP Tools & Skills** | `matchwise-erp` MCP server (15 tools); skills `three-way-match`, `vendor-comms` | No access to ERP data, and no deterministic matching logic |
| **Sandboxed Code Execution** | `match.py` runs in the sandbox; batch total recomputed before release | The LLM would do money arithmetic in its head |

**Defence in depth.** Even an approved `release_payment_batch` is refused by the ERP if the batch total or fingerprint
changed after approval was requested, if any invoice in it was put on hold afterwards, or if it was already released.

## Repo layout

```
mcp_server/server.py        MCP server (streamable HTTP, :8800/mcp): 15 ERP tools with read/write/destructive annotations
skills/three-way-match/     SKILL.md + scripts/match.py (stdlib only) + references/ap-policy.md
skills/vendor-comms/        SKILL.md + email templates
trueforge/agent.json        Agent spec (validated against trueforge-sdk AgentSpec)
trueforge/instructions.md   System instructions (the run plan + hard rules)
trueforge/run_agent.py      Registers the agent and runs a cycle from the terminal, answering approvals
matchwise/                  ERP mock (guards, chaos), extractor + validator, report builder
sim/run_demo.py             Offline, deterministic walkthrough using the real tools and skill (no LLM, no keys)
eval/evaluate.py            Scores decisions against data/seed/ground_truth.json
data/generate.py            Synthetic company, vendors, POs, GRNs, payments, 2 weeks of invoices
tests/test_safety.py        Guard, memory, recovery and extraction tests
```

## Run it

```bash
uv venv && uv pip install -r requirements.txt     # or: python -m venv .venv && pip install -r requirements.txt
python data/generate.py

# A. Offline walkthrough (no keys): same tools, same skill, deterministic plan
python sim/run_demo.py --reset
python sim/run_demo.py --week week1               # answer the approval prompts
python sim/run_demo.py --week week2 --yes         # memory changes the outcome
python eval/evaluate.py && pytest -q

# B. Real agent on TrueForge (Node 22.14+)
npx @truefoundry/trueforge                        # UI on http://localhost:8790
python -m mcp_server.server                       # MCP on http://127.0.0.1:8800/mcp
```
Then, in the TrueForge UI:
1. **Settings → Models**: add a free provider. Gemini (AI Studio free tier) works directly. Groq or Ollama work through
   a *custom* OpenAI-compatible provider. Set `MATCHWISE_MODEL=<provider>/<model>` if yours differs from `agent.json`.
2. **Settings → Connectors → Add MCP Server**: name `matchwise-erp`, URL `http://127.0.0.1:8800/mcp`, no auth.
3. **Settings → Sandbox providers → Daytona** (free credits): needed for Skills and Code Mode. Use environment name `matchwise`.
4. **Settings → Skills → Import from GitHub**: this repo, paths `skills/three-way-match` and `skills/vendor-comms`.
5. **Settings → Memory**: Zep preset (free tier).
6. `python trueforge/run_agent.py --create`, then `python trueforge/run_agent.py --week week1`, or chat with
   `matchwise-ap` in the UI: "Run the weekly AP cycle for week1".

## Safety and data
- All data is synthetic: fictional company, vendors, GSTINs and `TEST0` IFSC codes. No real money, no real banks.
- No keys in the repo. Model, sandbox and memory keys live in TrueForge settings.
- Bank-detail changes are never possible through the agent. They need the vendor-master maker-checker process.

MIT License.
