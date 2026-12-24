"""agent-door-guard: an MCP server that stands between an agent and its tools.

The agent connects only to this gateway. The gateway starts the real tool server
(demo_tools.py) as its own MCP client and forwards a call only when policy.yaml allows it.

    python gateway.py [path/to/policy.yaml]
"""
import json
import os
import sys
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

import anyio
from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from guard import decide, load_policy, mask, mask_args

HERE = Path(__file__).resolve().parent
POLICY_PATH = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else HERE / "policy.yaml"
POLICY = load_policy(POLICY_PATH)
AUDIT_LOG = POLICY_PATH.parent / POLICY["audit_log"]
MASK_ON = POLICY.get("mask_pii", True)

APPROVAL_FORM = {
    "type": "object",
    "properties": {"approve": {"type": "boolean", "title": "Allow this call?"}},
    "required": ["approve"],
}


@asynccontextmanager
async def connect_to_tools(_server):
    # Pass our environment on (the SDK default keeps only a few variables) so NOTES_DIR reaches demo_tools.
    params = StdioServerParameters(command=sys.executable, args=[str(HERE / "demo_tools.py")], env=dict(os.environ))
    async with stdio_client(params) as (read, write), ClientSession(read, write) as tools:
        await tools.initialize()
        yield tools


server = Server("agent-door-guard", lifespan=connect_to_tools)


def audit(tool: str, args: dict, decision: str, result: str) -> None:
    line = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "tool": tool,
        "args": mask_args(args) if MASK_ON else args,
        "decision": decision,
        "result": (mask(result) if MASK_ON else result)[:200],
    }
    with AUDIT_LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(line, ensure_ascii=False) + "\n")


def reply(text: str, is_error: bool) -> types.CallToolResult:
    return types.CallToolResult(content=[types.TextContent(type="text", text=text)], isError=is_error)


def refuse(tool: str, args: dict, decision: str, reason: str) -> types.CallToolResult:
    audit(tool, args, decision, reason)
    return reply(f"Blocked by agent-door-guard: {reason}", is_error=True)


async def ask_human(tool: str, args: dict) -> tuple[str, str]:
    """Return (decision, reason). Anything other than an explicit "yes" is a no."""
    ctx = server.request_context
    if not ctx.session.check_client_capability(types.ClientCapabilities(elicitation=types.ElicitationCapability())):
        return "denied_no_approval", f"{tool} needs a human yes, and this client cannot ask one"
    shown = ", ".join(f"{k}={v!r}" for k, v in args.items()) or "no arguments"
    message = f"Agent wants to call {tool} ({POLICY['tools'][tool]}) with {shown}. Allow?"
    try:
        answer = await ctx.session.elicit_form(message, APPROVAL_FORM, related_request_id=ctx.request_id)
    except Exception as e:  # the client failed to ask: fail closed
        return "denied_no_approval", f"could not ask a human about {tool} ({e})"
    if answer.action == "accept" and (answer.content or {}).get("approve") is True:
        return "approved_by_human", ""
    return "denied_by_human", f"a human did not approve {tool} ({answer.action})"


@server.list_tools()
async def list_tools() -> list[types.Tool]:
    tools = await server.request_context.lifespan_context.list_tools()
    shown = []
    for t in tools.tools:
        verdict = decide(POLICY, t.name)
        if verdict == "deny":
            continue
        note = f" Needs a human yes ({POLICY['tools'][t.name]})." if verdict == "ask" else ""
        # Only name, description and input schema pass through; results come back as masked text.
        shown.append(types.Tool(name=t.name, description=(t.description or "") + note, inputSchema=t.inputSchema))
    return shown


# validate_input=False: every attempt, even one with bad arguments, must reach our handler and the audit log.
# demo_tools still validates the arguments of calls we forward.
@server.call_tool(validate_input=False)
async def call_tool(tool: str, args: dict) -> types.CallToolResult:
    verdict = decide(POLICY, tool)
    if verdict == "deny":
        return refuse(tool, args, "denied_not_allowlisted", f"{tool} is not on the allowlist in policy.yaml")
    decision = "allowed"
    if verdict == "ask":
        decision, reason = await ask_human(tool, args)
        if decision != "approved_by_human":
            return refuse(tool, args, decision, reason)
    try:
        result = await server.request_context.lifespan_context.call_tool(tool, args)
        # shortcut: non-text content (images, resources) is dropped; add masking for it if a tool needs it.
        text = "\n".join(c.text for c in result.content if isinstance(c, types.TextContent))
        if result.isError:
            decision = "error"
    except Exception as e:  # the tool server crashed or went away: log it, never swallow it
        text, decision = f"{type(e).__name__}: {e}", "error"
    audit(tool, args, decision, text)
    return reply(mask(text) if MASK_ON else text, is_error=decision == "error")


async def main() -> None:
    AUDIT_LOG.touch()  # fail at startup, not mid-call, if the audit log cannot be written
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


if __name__ == "__main__":
    anyio.run(main)
