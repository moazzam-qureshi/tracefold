"""Read-only demo. Fictional order, payment processor and support handbook."""

import json
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

app = FastMCP("shop", log_level="CRITICAL")
read = ToolAnnotations(readOnlyHint=True, destructiveHint=False)


def lookup(source, key):
    with Path("audit.jsonl").open("a") as log:
        print(json.dumps([source, key]), file=log)
    return json.loads(Path("snapshot.json").read_text())[source][key]


@app.tool(annotations=read)
def payment_for_order(order: str) -> dict:
    """Start with an order ID (ORD-...). Find its payment ID."""
    return lookup("orders", order)


@app.tool(annotations=read)
def latest_attempt(payment: str) -> dict:
    """Use a payment ID (PAY-...) to find the latest attempt ID. Does not accept order IDs."""
    return lookup("payments", payment)


@app.tool(annotations=read)
def bank_code(attempt: str) -> dict:
    """Use an attempt ID (ATT-...) to get the bank decline code. Never pass an order or payment ID."""
    return lookup("attempts", attempt)


@app.tool(annotations=read)
def explain_code(code: str) -> dict:
    """Use only a bank code (D...) to get the exact reason and fix from the support handbook."""
    return lookup("handbook", code)


if __name__ == "__main__":
    app.run(transport="stdio")
