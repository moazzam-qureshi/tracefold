"""Standalone MCP server; uses the MCP SDK, not Tracefold."""

import json
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

app = FastMCP("projects")
read = ToolAnnotations(readOnlyHint=True, destructiveHint=False)


@app.tool(annotations=read)
def current_build() -> dict:
    """Get the identifier of the currently selected build."""
    return {"build": json.loads(Path("builds.json").read_text())["current"]}


@app.tool(annotations=read)
def build_status(build: str) -> dict:
    """Look up one build by its build identifier. Returns status and release."""
    return json.loads(Path("builds.json").read_text())["builds"][build]


@app.tool(annotations=ToolAnnotations(readOnlyHint=False))
def deploy(build: str) -> dict:
    """Not a read and never allowed by the preview."""
    raise PermissionError("This example cannot deploy.")


if __name__ == "__main__":
    app.run(transport="stdio")
