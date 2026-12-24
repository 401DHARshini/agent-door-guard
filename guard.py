"""The rules: policy decisions and PII masking.

Kept apart from the MCP plumbing in gateway.py so they are easy to read and test.
"""
import re
from urllib.parse import unquote

import yaml

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# Either "+<country code>" followed by 8-12 digits (single spaces or dashes allowed),
# or a bare Indian mobile: 10 digits starting 6-9, with an optional 0 or 91 prefix.
# Digits must not touch other digits, so "4,500,000" or a 14-digit id stay as they are.
PHONE = re.compile(r"\+\d{1,3}(?:[ -]?\d){8,12}(?!\d)|(?<!\d)(?:91[ -]?|0)?[6-9]\d{4}[ -]?\d{5}(?!\d)")


def load_policy(path) -> dict:
    with open(path, encoding="utf-8") as f:
        policy = yaml.safe_load(f)
    policy["tools"] = policy.get("tools") or {}
    for tool, category in policy["tools"].items():
        if category is not None and category not in policy["human_approval"]:
            raise ValueError(f"policy: {tool} has category {category!r}, which is not in human_approval")
    return policy


def decide(policy: dict, tool: str) -> str:
    """Return "deny", "ask" (a human must say yes first) or "allow". Arguments never matter."""
    if tool not in policy["tools"]:
        return "deny"
    return "allow" if policy["tools"][tool] is None else "ask"


def mask(text: str) -> str:
    return PHONE.sub("[PHONE]", EMAIL.sub("[EMAIL]", text))


def mask_args(value):
    """Mask every string or number inside tool arguments, however deeply nested."""
    if isinstance(value, dict):
        return {k: mask_args(v) for k, v in value.items()}
    if isinstance(value, list):
        return [mask_args(v) for v in value]
    if value is None or isinstance(value, bool):
        return value
    text = unquote(str(value))  # an exfil URL usually hides PII as priya%40example.com
    masked = mask(text)
    return value if masked == text else masked
