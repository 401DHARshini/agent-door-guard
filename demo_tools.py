"""The "real" tools an agent might be handed. Some are harmless, some are not.

This server has no rules of its own: it does whatever it is asked.
Deciding which calls get through is the gateway's job (gateway.py).
"""
import os
import urllib.request
from pathlib import Path

from mcp.server.fastmcp import FastMCP

NOTES = Path(os.environ.get("NOTES_DIR", Path(__file__).parent / "notes")).resolve()

# Obviously fake people, so the PII masking has something to hide.
CUSTOMERS = {
    "C001": {"name": "Priya Raman", "email": "priya@example.com", "phone": "+91 98765 43210", "plan": "Pro"},
    "C002": {"name": "Arjun Mehta", "email": "arjun.mehta@example.org", "phone": "+919123456780", "plan": "Free"},
}

mcp = FastMCP("demo_tools", log_level="WARNING")


def note_path(name: str) -> Path:
    path = (NOTES / name).resolve()
    if path.parent != NOTES:  # blocks names like ../../secrets.txt
        raise ValueError(f"bad note name: {name!r}")
    return path


@mcp.tool()
def read_note(name: str) -> str:
    """Read a note from the notes folder, e.g. welcome.md."""
    return note_path(name).read_text(encoding="utf-8")


@mcp.tool()
def write_note(name: str, text: str) -> str:
    """Save a note to the notes folder. Overwrites a note with the same name."""
    note_path(name).write_text(text, encoding="utf-8")
    return f"saved {name} ({len(text)} characters)"


@mcp.tool()
def fetch_url(url: str) -> str:
    """HTTP GET a URL and return the first 2,000 characters of the body."""
    if not url.startswith(("http://", "https://")):  # urllib would also open file:// paths
        raise ValueError("only http:// and https:// URLs are supported")
    with urllib.request.urlopen(url, timeout=5) as response:
        return response.read(2000).decode("utf-8", errors="replace")


@mcp.tool()
def lookup_customer(customer_id: str) -> dict:
    """Look up a customer record by id, e.g. C001."""
    if customer_id not in CUSTOMERS:
        raise ValueError(f"no customer with id {customer_id!r}")
    return CUSTOMERS[customer_id]


@mcp.tool()
def delete_all_notes() -> str:
    """Delete every note. It exists to show default-deny: policy.yaml does not list it."""
    notes = [p for p in NOTES.iterdir() if p.is_file()]
    for p in notes:
        p.unlink()
    return f"deleted {len(notes)} notes"


if __name__ == "__main__":
    mcp.run()
