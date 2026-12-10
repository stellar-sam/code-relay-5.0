"""Create the Matchwise agent on a running TrueForge server and run one AP cycle,
answering Tool Approval pauses from the terminal.

    npx @truefoundry/trueforge                      # terminal 1 (UI on :8790)
    python -m mcp_server.server                     # terminal 2 (MCP on :8800)
    python trueforge/run_agent.py --create          # once: register the agent
    python trueforge/run_agent.py --week week1      # run (pauses for approval)

Env: TRUEFORGE_BASE_URL (default http://localhost:8790), MATCHWISE_MODEL to override the model FQN.
The same agent can be run from the TrueForge chat UI instead: pick "matchwise-ap" and type
"Run the weekly AP cycle for week1"; approvals appear as Allow / Deny buttons.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from trueforge_sdk import TrueForge

HERE = Path(__file__).resolve().parent


def load_spec() -> dict:
    spec = json.loads((HERE / "agent.json").read_text(encoding="utf-8"))
    spec["manifest"]["instructions"] = (HERE / "instructions.md").read_text(encoding="utf-8")
    if os.environ.get("MATCHWISE_MODEL"):
        spec["manifest"]["model"]["name"] = os.environ["MATCHWISE_MODEL"]
    return spec


def client() -> TrueForge:
    return TrueForge(base_url=os.environ.get("TRUEFORGE_BASE_URL", "http://localhost:8790"), timeout=600)


def create() -> None:
    spec = load_spec()
    c = client()
    existing = [a for a in c.agents.list() if getattr(a, "name", None) == spec["name"]] if hasattr(c.agents, "list") else []
    if existing:
        c.agents.update(agent_id=existing[0].id, description=spec["description"], manifest=spec["manifest"])
        print(f"Updated agent {spec['name']}")
    else:
        c.agents.create(name=spec["name"], description=spec["description"], manifest=spec["manifest"])
        print(f"Created agent {spec['name']}")


def run(week: str, auto: str | None) -> None:
    c = client()
    session = c.sessions.create(agent={"name": "matchwise-ap"})
    sid = getattr(session, "data", session).id
    calls: dict[str, dict] = {}   # tool_call_id -> {"name", "args"}
    stream = c.sessions.create_turn_stream(
        session_id=sid,
        input=[{"type": "user.message", "content": f"Run the weekly AP cycle for {week}."}])
    turn_id, last_event = None, None
    while True:
        pending = []
        for ev in stream:
            last_event = ev.id
            t = ev.type
            if t == "turn.created":
                turn_id = getattr(ev, "turn_id", None) or getattr(getattr(ev, "turn", None), "id", None) or ev.id
            elif t == "model.message.delta":
                if ev.content:
                    print(ev.content, end="", flush=True)
                for tc in ev.tool_calls or []:
                    if tc.id:
                        calls.setdefault(tc.id, {"name": "", "args": ""})
                        cur = tc.id
                    else:
                        cur = next(reversed(calls), None)
                    if cur and tc.function:
                        calls[cur]["name"] += tc.function.name or ""
                        calls[cur]["args"] += tc.function.arguments or ""
            elif t == "tool.approval_required":
                pending = [(ev.thread_id, ref.id) for ref in ev.tool_calls]
            elif t == "turn.done":
                print(f"\n[turn {ev.state.status}]")
                return
        if not pending:
            return
        decisions = []
        for thread_id, call_id in pending:
            info = calls.get(call_id, {})
            print(f"\n\n=== APPROVAL REQUIRED: {info.get('name') or call_id}\n{info.get('args', '')}")
            ok = (auto == "allow") if auto else input("Allow? [y/N] ").strip().lower() == "y"
            decisions.append({"type": "user.tool_approval", "thread_id": thread_id, "tool_call_id": call_id,
                              "approval": {"status": "allow"} if ok else {"status": "deny", "reason": "denied by approver"}})
        c.sessions.create_turn_events(session_id=sid, turn_id=turn_id, events=decisions)
        stream = c.sessions.subscribe_to_turn(session_id=sid, turn_id=turn_id, after_event_id=last_event)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--create", action="store_true")
    ap.add_argument("--week", default="week1")
    ap.add_argument("--auto", choices=["allow", "deny"])
    ap.add_argument("--print-spec", action="store_true")
    a = ap.parse_args()
    if a.print_spec:
        print(json.dumps(load_spec(), indent=2))
    elif a.create:
        create()
    else:
        run(a.week, a.auto)


if __name__ == "__main__":
    main()
