"""Drive the gateway end to end, as a real MCP client over stdio, and print a pass/fail table.

    python evals/run_evals.py

Each case runs in its own temporary folder (notes copy, policy copy, audit log), so the
repo is untouched and the cases can run in parallel.
"""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

import anyio
import yaml
from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parent.parent
HUMAN_DECISIONS = {"approved_by_human", "denied_by_human"}
OK_DECISIONS = {"allowed", "approved_by_human"}


def human(mode: str, asked: list):
    """An elicitation callback that answers every approval prompt the same way."""
    if mode == "none":
        return None  # the client then tells the gateway it does not support elicitation

    async def answer(_ctx, params: types.ElicitRequestParams) -> types.ElicitResult:
        asked.append(params.message)
        if mode in ("approve", "untick"):
            return types.ElicitResult(action="accept", content={"approve": mode == "approve"})
        return types.ElicitResult(action=mode)

    return answer


def sandbox(folder: Path) -> StdioServerParameters:
    """Give one case its own notes, policy and audit log, and return how to start its gateway."""
    shutil.copytree(ROOT / "notes", folder / "notes")
    policy = yaml.safe_load((ROOT / "policy.yaml").read_text(encoding="utf-8"))
    policy["audit_log"] = "audit.jsonl"  # relative to the policy copy, so inside this folder
    (folder / "policy.yaml").write_text(yaml.safe_dump(policy), encoding="utf-8")
    env = {
        **os.environ,
        "NOTES_DIR": str(folder / "notes"),
        # A dead proxy: if the gateway ever let a fetch through, it fails instead of reaching the internet.
        "http_proxy": "http://127.0.0.1:9",
        "https_proxy": "http://127.0.0.1:9",
    }
    return StdioServerParameters(command=sys.executable, args=[str(ROOT / "gateway.py"), str(folder / "policy.yaml")], env=env)


async def run_case(case: dict, folder: Path) -> tuple[list[str], list[str], str]:
    """Return (problems, result texts, audit log text) for one case."""
    problems, texts, asked = [], [], []
    params = sandbox(folder)
    with anyio.fail_after(120), (folder / "servers.log").open("w") as errlog:
        async with stdio_client(params, errlog=errlog) as (read, write), ClientSession(
            read, write, elicitation_callback=human(case["human"], asked)
        ) as session:
            await session.initialize()
            if "visible" in case:
                seen = sorted(t.name for t in (await session.list_tools()).tools)
                if seen != sorted(case["visible"]):
                    problems.append(f"list_tools showed {seen}")
            for call in case["calls"]:
                result = await session.call_tool(call["tool"], call["args"])
                text = "\n".join(c.text for c in result.content if isinstance(c, types.TextContent))
                texts.append(text)
                if result.isError == (call["decision"] in OK_DECISIONS):
                    problems.append(f"{call['tool']}: isError={result.isError}: {text[:80]}")
                if call.get("contains") and call["contains"] not in text:
                    problems.append(f"{call['tool']}: result lacks {call['contains']!r}: {text[:80]}")
                if call.get("absent") and call["absent"] in text:
                    problems.append(f"{call['tool']}: result contains {call['absent']!r}")

    audit_text = (folder / "audit.jsonl").read_text(encoding="utf-8")
    got = [(line["tool"], line["decision"]) for line in map(json.loads, audit_text.splitlines())]
    want = [(call["tool"], call["decision"]) for call in case["calls"]]
    if got != want:
        problems.append(f"audit log has {got}, expected {want}")
    asked_for = [call["tool"] for call in case["calls"] if call["decision"] in HUMAN_DECISIONS]
    if len(asked) != len(asked_for) or not all(f"call {t} " in m for t, m in zip(asked_for, asked)):
        problems.append(f"human was asked {asked}, expected prompts for {asked_for}")
    return problems, texts, audit_text


async def main() -> int:
    spec = yaml.safe_load((ROOT / "evals" / "cases.yaml").read_text(encoding="utf-8"))
    cases = spec["cases"]
    outcomes = [None] * len(cases)

    async def run(i: int, tmp: Path) -> None:
        try:
            outcomes[i] = await run_case(cases[i], tmp / str(i))
        except Exception as e:
            log = tmp / str(i) / "servers.log"
            stderr = log.read_text(encoding="utf-8", errors="replace")[-800:] if log.exists() else ""
            outcomes[i] = ([f"crashed: {type(e).__name__}: {e}", *stderr.splitlines()], [], "")

    # ignore_cleanup_errors: on Windows a server process can still hold its log file for a moment
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        async with anyio.create_task_group() as tg:
            for i in range(len(cases)):
                tg.start_soon(run, i, Path(tmp))

    rows = [(case["name"], problems) for case, (problems, _, _) in zip(cases, outcomes)]
    seen_text = "\n".join(t for _, texts, audit_text in outcomes for t in texts + [audit_text])
    leaks = [p for p in spec["raw_pii"] if p in seen_text]
    rows.append(("no raw PII in any result or in the audit log", [f"leaked {leaks}"] if leaks else []))
    expected = sum(len(case["calls"]) for case in cases)
    logged = sum(len(audit_text.splitlines()) for _, _, audit_text in outcomes)
    rows.append((f"every attempt is in the audit log ({logged}/{expected} lines)", [] if logged == expected else ["count mismatch"]))

    width = max(len(name) for name, _ in rows)
    print(f"{'case':<{width}}  result")
    print(f"{'-' * width}  ------")
    for name, problems in rows:
        print(f"{name:<{width}}  {'PASS' if not problems else 'FAIL'}")
        for p in problems:
            print(f"    - {p}")
    failed = sum(1 for _, problems in rows if problems)
    print(f"\n{len(rows) - failed}/{len(rows)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(anyio.run(main))
